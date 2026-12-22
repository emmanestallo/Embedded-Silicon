"""The preprocessing chain: instance file, signal file, VCD scopes, vector file, technology config."""
import gzip
import io
import json
import os
import unittest

from common import FlowDir, WorkDir

from emirtool import core, internal, signals, subckt
from emirtool import extract as E
from emirtool import prep as P
from emirtool import runner as R

ALL = ["config", "cdl", "gds", "lpe", "subckt", "sig", "vec"]


class Readers(WorkDir):
    def test_definitions(self):
        """Continuation lines, comments between them, parameters, `$` comments, case, CR LF, no final line break."""
        text = (b"* .SUBCKT no A\n.subcktx no A\n.SUBCKT one A\n* note\n\n+ B<1>\n  + B<0> W = 1u X\n.ENDS\n"
                b".subckt two C D $ E\r\n+ F\r\nR1 A B 1\n+ junk\n.SUBCKT three\n.SUBCKT")
        self.assertEqual(list(subckt.definitions(io.BytesIO(text))),
                         [("one", ["A", "B<1>", "B<0>"]), ("two", ["C", "D"]), ("three", []), ("", [])])
        self.assertEqual(list(subckt.definitions(io.BytesIO(b""))), [])
        many = ["P%d" % k for k in range(30000)]                          # one line longer than a read chunk
        data = (".SUBCKT big " + " ".join(many) + "\n+ LAST\n").encode()
        self.assertEqual(list(subckt.definitions(io.BytesIO(data))), [("big", many + ["LAST"])])

    def test_cdl_pins(self):
        path = self.write("a.cdl", gzip.compress(b".SUBCKT sub X\n.ENDS\n.SUBCKT mycell A\n+ B\n.ENDS\n"))
        self.assertEqual(subckt.cdl_pins(path, "mycell"), ["A", "B"])
        for data, text in ((b".SUBCKT mycell A\n.SUBCKT mycell A\n", "2 definitions of mycell"),
                           (b".SUBCKT MYCELL A\n", "no definitions of mycell in .* \\(MYCELL differs only in case"),
                           (b"", "no definitions of mycell"), (b"\x1f\x8bbroken", "cannot be read")):
            with self.assertRaisesRegex(core.FlowError, text):
                subckt.cdl_pins(self.write("b.cdl", data), "mycell")
        with self.assertRaisesRegex(core.FlowError, "cannot be read"):
            subckt.cdl_pins(self.path("none"), "mycell")

    def test_spf_reader_stops_at_the_first_definition(self):
        class Short(io.BytesIO):
            def readline(self, *a):
                line = super(Short, self).readline(*a)
                if b"FAR" in line:
                    raise AssertionError("read too far")
                return line
        data = b"*|DSPF 1.3\n.SUBCKT mycell A\n+ B\n*|GROUND_NET 0\nR1 A B 1\n" + b"R2 A B 1\n" * 10 + b"FAR\n"
        self.assertEqual(next(subckt.definitions(Short(data))), ("mycell", ["A", "B"]))
        with self.assertRaisesRegex(core.FlowError, "no .SUBCKT line"):
            subckt.spf_definition(self.write("x.spf", b"R1 a b 1\n"))

    def test_compare(self):
        same = subckt.compare_pins
        self.assertEqual(same(["A", "B"], ["A", "B"]), "")
        self.assertEqual(same(["A", "B", "C"], ["A", "C", "B"]), "position 2: CDL B, SPF C")
        self.assertEqual(same(["A", "b"], ["A", "B"]), "position 2: CDL b, SPF B; the names differ only in case")
        self.assertEqual(same(["A"], ["A", "B"]), "position 2: CDL (none), SPF B; missing in CDL: B")
        text = same(["P%d" % k for k in range(7)], ["Z"])
        self.assertIn("missing in SPF: P0, P1, P2, P3, P4 and 2 more; missing in CDL: Z", text)

    def test_instance_text(self):
        self.assertEqual(subckt.instance_text("XI0", ["CK", "D"], "mycell"), "XI0 CK D mycell\n")
        pins = ["PIN%03d" % k for k in range(100)]
        text = subckt.instance_text("XI0", pins, "mycell")
        lines = text.splitlines()
        self.assertTrue(max(map(len, lines)) <= 120 and all(x.startswith("+ ") for x in lines[1:]))
        self.assertEqual(text.replace("\n+", "").split(), ["XI0"] + pins + ["mycell"])


class Signals(WorkDir):
    V = {"vih": "0.9", "vil": "0", "voh": "0.8", "vol": "0", "trise": "1e-11", "tfall": "2e-11", "slope": "3e-11",
         "scope": "tb.u1"}

    def test_transform(self):
        raw = "#vih 5\r\n\n#in A\n#in VDD\n#out B<3:0>\n#out C<2>\n; note VDD\n#inout VSS\n#in D<1:0>\n\n"
        res = signals.transform(raw, self.V, {"VDD", "VSS"})
        self.assertEqual(res.text, "#vih 0.9\n#vil 0\n#voh 0.8\n#vol 0\n\n#trise 1e-11\n#tfall 2e-11\n#slope 3e-11\n\n"
                                   "#scope tb.u1\n\n#in A\n#out B[[3:0]]\n#out C<2>\n; note VDD\n#in D[[1:0]]\n")
        self.assertEqual((res.pins, res.kept, res.supplies, res.buses, res.single, res.other), (6, 4, 2, 2, 1, 1))
        self.assertEqual(signals.transform(res.text, self.V, {"VDD", "VSS"}).text, res.text)      # idempotent

    def test_make(self):
        self.write("raw", b"#in A\n#in VDD\n#out Q<1>\n")
        checks, notes = signals.make("raw", "out.sig", self.V, ["VDD"], base=self.d)
        self.assertEqual([c.line() for c in checks[:2]],
                         ["PASS sig.raw got 3 pin lines expected pin lines",
                          "PASS sig.pins got 2 kept, 1 supplies removed, 0 buses converted expected a pin kept"])
        self.assertEqual((checks[2].state, notes), ("PASS", ["note: 1 pin line(s) with a single index <n> left as "
                                                             "they are"]))
        for data, states in ((b"text\n", ["FAIL", "FAIL", "SKIP"]), (b"#in VDD\n", ["PASS", "FAIL", "SKIP"]),
                             (b"\xff\xfe", ["FAIL", "SKIP", "SKIP"])):
            self.write("raw", data)
            checks, _ = signals.make("raw", "other.sig", self.V, ["VDD"], base=self.d)
            self.assertEqual([c.state for c in checks], states)
        self.assertFalse(os.path.exists(self.path("other.sig")))
        self.assertEqual(signals.make("none", "o", self.V, [], base=self.d)[0][0].state, "FAIL")

    def test_ciw_lines(self):
        self.assertEqual(signals.ciw_lines("get_pins.il", "mylib", "mycell", '/a/"b'),
                         ['load("get_pins.il")', 'get_pins("mylib" "mycell" "/a/\\"b")'])


class Vcd(WorkDir):
    def test_scopes(self):
        from common import VCD
        want = [("tb", "module"), ("tb.dut", "module"), ("tb.dut.u1", "begin"), ("tb.dut.u2", "module")]
        self.assertEqual(signals.vcd_scopes(self.write("a.vcd", VCD)), want)
        self.assertEqual(signals.vcd_scopes(self.write("a.gz", gzip.compress(VCD))), want)

    def test_nothing_is_read_behind_the_header(self):
        class Guard(io.BytesIO):
            def readline(self, *a):
                line = super(Guard, self).readline(*a)
                if line.startswith(b"#0"):
                    raise AssertionError("the body was read")
                return line

            def read(self, *a):
                raise AssertionError("read() is not bounded")
        head = b"$scope module tb $end\n$upscope $end\n$enddefinitions $end\n"
        self.assertEqual(signals.read_scopes(Guard(head + b"#0\n1!\n")), [("tb", "module")])
        with self.assertRaises(AssertionError):                           # the guard works
            signals.read_scopes(Guard(b"$scope module tb $end\n#0\n"))

    def test_malformed(self):
        for data, text in ((b"", "is empty"), (b"$scope module tb $end\n", "ends before"), (b"#0\n", "not a VCD"),
                           (b"$scope module", "ends inside"), (b"$upscope $end $enddefinitions", "without an open"),
                           (b"$scope tb $end", "a type and a name")):
            with self.assertRaisesRegex(core.FlowError, text, msg=data):
                signals.vcd_scopes(self.write("x.vcd", data))
        word = b"$comment " + b"x" * 200000 + b" $end\n$enddefinitions $end\n"
        self.assertEqual(signals.vcd_scopes(self.write("x.vcd", word)), [])


class Chain(FlowDir):
    def go(self, steps=None, force=False):
        steps = P.selected_steps(self.s, steps)
        if "lpe" in steps:
            E.write_cfg(self.ex, force)
        jobs = P.build_run(self.s, steps, "", force)
        self.results = R.JobRunner().run_all(jobs, chain=True)
        return P.summary(jobs, self.results)[1]

    def failed(self, step, check, text, steps, **kw):
        out = self.go(steps, **kw)
        self.assertTrue(out.startswith("PREP FAIL: %s failed: %s got " % (step, check)), out)
        self.assertIn(text, out)

    def test_all_steps(self):
        self.assertEqual(self.go(ALL), "PREP PASS: 7 of 7 steps ok")
        self.assertEqual([c.name for r in self.results for c in r.checks if c.name[:3] in ("con", "sub", "sig", "vec")],
                         ["config.exit", "config.folder", "config.file", "config.fresh", "subckt.cdl", "subckt.spf",
                          "subckt.pins", "subckt.file", "sig.raw", "sig.pins", "sig.file", "vec.exit", "vec.file",
                          "vec.fresh"])
        self.assertEqual(self.trace()[0]["argv"], ["-config", "-tech", "mynode", "-cdslib", "cds.lib"])
        self.assertEqual(self.read("I0.subckt"), b"XI0 A B VDD VSS mycell\n")
        call = self.lines("vec.jsonl")[0]
        self.assertEqual(call["argv"], ["-nvcd", "mycell.vcd", "-nsig", "mycell.sig", "-nvec", "mycell.vec"])
        self.assertTrue(call["sig"].endswith("#scope tb.dut.u1\n\n#in A\n#out B[[3:0]]\n"))
        self.assertEqual(self.go(ALL), "PREP PASS: 7 of 7 steps ok")      # its own files are replaced
        d = json.loads(self.read("emirtool_runs/prep/mycell/run.json"))
        self.assertEqual([s["status"] for s in d["steps"]], ["ok"] * 7)

    def test_default_selection(self):
        self.assertEqual(P.selected_steps(self.s), ["cdl", "gds", "lpe"])
        P.set_step(self.s, "sig", True)
        P.set_step(self.s, "gds", False)
        self.assertEqual(P.selected_steps(self.s), ["cdl", "lpe", "sig"])
        with self.assertRaises(core.FlowError):
            P.selected_steps(self.s, ["drc"])

    def test_subckt_failures(self):
        self.extracted()
        os.unlink(self.path("I0.subckt"))
        cdl = b".SUBCKT mycell A B VDD VSS\n"
        for spf, check, text in (
                (b".SUBCKT mycell B A VDD VSS\n", "subckt.pins", "position 1: CDL A, SPF B expected"),
                (b".SUBCKT mycell A VDD VSS\n", "subckt.pins", "missing in SPF: B"),
                (b".SUBCKT mycell a B VDD VSS\n", "subckt.pins", "differ only in case"),
                (b".SUBCKT MyCell A B VDD VSS\n", "subckt.spf", "MyCell, differs only in case"),
                (b".SUBCKT other A B VDD VSS\n", "subckt.spf", "other expected .SUBCKT mycell"),
                (b"* none\n", "subckt.spf", "no .SUBCKT line")):
            self.write("mycell.pwr.spf", spf)
            self.failed("subckt", check, text, ["subckt"])
            self.assertFalse(os.path.exists(self.path("I0.subckt")))
        self.write("mycell.pwr.spf", gzip.compress(cdl))
        self.assertEqual(self.go(["subckt"]), "PREP PASS: 1 of 1 steps ok")
        self.write("CDLOUT/mycell.cdl", cdl * 2)
        self.failed("subckt", "subckt.cdl", "2 definitions", ["subckt"])
        os.environ["FAKE_XCALIBRE"] = "swap-pins"
        self.failed("subckt", "subckt.pins", "position 1: CDL A, SPF B", ["cdl", "gds", "lpe", "subckt", "sig"])
        self.assertEqual(self.results[-1].status, "skipped")

    def test_external_step_failures(self):
        for do, check in (("exit-config=2", "config.exit"), ("no-output-config", "config.file"),
                          ("empty-config", "config.file")):
            os.environ["FAKE_XCALIBRE"] = do
            if os.path.exists(self.path(".config")):
                os.unlink(self.path(".config"))
            self.failed("config", check, "", ["config"])
        self.write(".config", b"old")
        os.environ["FAKE_XCALIBRE"] = "stale-config"
        self.failed("config", "config.fresh", "unchanged", ["config"])
        os.environ["FAKE_XCALIBRE"] = ""
        self.s.config.config_output = ""
        self.assertEqual(self.go(["config"]), "PREP PASS: 1 of 1 steps ok")
        self.assertEqual([c.name for c in self.results[0].checks], ["config.exit", "config.folder"])
        for do, check in (("exit=1", "vec.exit"), ("no-output", "vec.file"), ("empty", "vec.file")):
            os.environ["FAKE_VCD2VEC"] = do
            if os.path.exists(self.path("mycell.vec")):
                os.unlink(self.path("mycell.vec"))
            self.failed("vec", check, "", ["sig", "vec"])
        self.write("mycell.vec", b"old")
        os.environ["FAKE_VCD2VEC"] = "no-output"
        self.failed("vec", "vec.fresh", "unchanged", ["sig", "vec"])
        self.write("mycell.pins.sig", b"#in VDD\n")
        self.failed("sig", "sig.pins", "0 kept, 1 supplies removed", ["sig"])

    def test_foreign_files(self):
        self.extracted()
        self.write("I0.subckt", b"mine\n")
        self.write("mycell.sig", b"mine\n")
        asked = P.confirmations(self.s, ["subckt", "sig"])
        self.assertEqual([i.field for i in asked], ["subckt.subckt_file", "sig.sig_file"])
        self.assertIn("subckt.subckt_file", [w.field for w in P.validate(self.s, ["subckt"])[1]])
        self.failed("subckt", "subckt.file", "not written by this tool", ["subckt"])
        self.failed("sig", "sig.file", "not written by this tool", ["sig"])
        self.assertEqual((self.read("I0.subckt"), self.read("mycell.sig")), (b"mine\n", b"mine\n"))
        self.assertEqual(self.go(["subckt", "sig"], force=True), "PREP PASS: 2 of 2 steps ok")
        self.assertEqual(P.confirmations(self.s, ["subckt", "sig"]), [])
        self.s.subckt.instance = "XTOP"                                   # its own file by now
        self.assertEqual(self.go(["subckt"]), "PREP PASS: 1 of 1 steps ok")

    def test_instance_info(self):
        self.assertEqual([(n, s) for n, s, _ in P.instance_info(self.s)],
                         [("CDL definition", False), ("SPF definition", False), ("Comparison", None)])
        self.extracted()
        self.assertEqual(P.instance_info(self.s), [
            ("CDL definition", True, "4 pins"), ("SPF definition", True, "4 pins"),
            ("Comparison", True, "same pins in the same order")])
        self.write("mycell.pwr.spf", b".SUBCKT mycell B A VDD VSS\n")
        self.assertEqual(P.instance_info(self.s)[2], ("Comparison", False, "position 1: CDL A, SPF B"))
        self.write("mycell.pwr.spf", b".SUBCKT other A\n")
        self.assertIn("is other, not mycell", P.instance_info(self.s)[1][2])

    def test_views(self):
        texts = P.file_texts(self.s, ALL)
        self.assertEqual([(t.step, t.state) for t in texts][::2], [("lpe", "absent"), ("sig", "absent")])
        self.assertIsNone(texts[1].text)
        self.extracted()
        self.assertEqual(P.file_texts(self.s, ["subckt"])[0].text, "XI0 A B VDD VSS mycell\n")
        self.assertEqual(P.file_texts(self.s, ["subckt"])[0].state, "same")
        rows = [(f.field, f.role, f.state[:6]) for f in P.step_files(self.s, "vec")]
        self.assertEqual(rows, [("vec.vcd_file", "input", "exists"), ("sig.sig_file", "input", "not th"),
                                ("vec.vec_file", "output", "exists")])
        for step in ALL:
            self.assertTrue(P.step_files(self.s, step))
            self.assertTrue(P.step_command(self.s, step))
        self.assertEqual(P.ciw_lines(self.s)[1],
                         'get_pins("mylib" "mycell" "%s")' % self.path("mycell.pins.sig"))


class Rules(FlowDir):
    def check(self, kind, steps, field, text, **changes):
        """The change gives an issue of that kind (0 problem, 1 warning) at the field; the setup is restored."""
        old = {}
        for key, value in changes.items():
            section, name = key.split("__")
            obj = getattr(self.s, section)
            old[key] = getattr(obj, name)
            setattr(obj, name, value)
        found = P.validate(self.s, steps)
        for key, value in old.items():
            section, name = key.split("__")
            setattr(getattr(self.s, section), name, value)
        self.assertTrue(any(i.field == field and text in i.text for i in found[kind]), (field, text, found))

    def test_good(self):
        self.assertEqual(P.validate(self.s, ALL)[0], [])
        self.assertEqual([w.field for w in P.validate(self.s, ALL)[1]], ["workdir"])            # blank in the path

    def test_config(self):
        self.check(0, ["config"], "config.tech", "empty", config__tech="")
        self.check(0, ["config"], "config.tech", "white space", config__tech="a b")
        self.check(0, ["config"], "config.cdslib", "does not exist", config__cdslib="../none.lib")
        self.check(0, ["config"], "config.config_output", "same file", config__config_output="cds.lib")
        self.check(0, ["config"], "xcalibre", "not found on PATH", extraction__xcalibre="no-such-tool")
        self.check(0, ["config"], "config.extra_args", "quotes", config__extra_args="'")
        self.assertEqual([i.field for i in P.validate(self.s, ["config"])[1]], ["workdir"])

    def test_subckt(self):
        self.check(0, ["subckt"], "cdl_file", "does not exist and step cdl is not selected")
        self.check(0, ["subckt"], "spf_file", "no file matches")
        self.check(0, ["lpe", "cdl", "gds", "subckt"], "spf_file", "step subckt reads", extraction__spf_file="")
        self.extracted()
        self.assertEqual(P.validate(self.s, ["subckt"])[0], [])
        self.write("mycell.2.spf", b"x")
        self.check(0, ["subckt"], "spf_file", "2 files match mycell*.spf: mycell.2.spf, mycell.pwr.spf",
                   extraction__spf_file="{cell}*.spf")
        for bad in ("", "I0", "X I", "X'0"):
            self.check(0, ["subckt"], "subckt.instance", "must start with X", subckt__instance=bad)
        self.check(0, ["subckt"], "subckt.subckt_file", "same file", subckt__subckt_file="mycell.vcd")
        self.check(0, ["subckt"], "cell", "empty", extraction__cell="", extraction__spf_file="mycell.pwr.spf",
                   extraction__cdl_file="CDLOUT/mycell.cdl")

    def test_sig(self):
        self.check(0, ["sig"], "sig.sig_raw", "get it from Virtuoso", sig__sig_raw="none")
        self.check(0, ["sig"], "sig.sig_file", "same file", sig__sig_file="./{cell}.pins.sig")
        for f in ("vih", "vil", "voh", "vol", "trise", "tfall", "slope", "scope"):
            self.check(0, ["sig"], "sig." + f, "empty", **{"sig__" + f: ""})
        self.check(0, ["sig"], "sig.vih", "not a number", sig__vih="high")
        self.check(0, ["sig"], "sig.slope", "above 0", sig__slope="0")
        self.check(0, ["sig"], "sig.scope", "white space", sig__scope="tb u1")
        self.check(1, ["sig"], "sig.vih", "not above", sig__vih="0")

    def test_vec(self):
        self.check(0, ["sig", "vec"], "vec.vcd_file", "empty", vec__vcd_file="")
        self.check(0, ["sig", "vec"], "vec.vcd_file", "does not exist", vec__vcd_file="none")
        self.check(0, ["vec"], "sig.sig_file", "step sig is not selected")
        self.check(0, ["sig", "vec"], "vec.vcd2vec", "not found on PATH", vec__vcd2vec="no-such-tool")
        self.check(0, ["sig", "vec"], "vec.vec_file", "same file", vec__vec_file="mycell.vcd")
        self.check(0, ["sig", "vec"], "vec.vec_file", "unknown placeholder", vec__vec_file="{x}")


class Internal(FlowDir):
    def test_report_is_required(self):
        """A child that ends without a report fails, whatever its exit code."""
        judge = P._ReportJudge("sig", self.path("none.json"))
        self.assertEqual(judge.judge(0)[0], "failed")
        path = self.write("r.json", b'[["sig.raw", "PASS", "1", "1"]]')
        self.assertEqual(P._ReportJudge("sig", path).judge(0)[0], "ok")
        self.assertEqual(P._ReportJudge("sig", path).judge(-9)[0], "failed")

    def test_values_that_look_like_options(self):
        argv = internal.command("make-sig", [("vil", "-0.1"), ("raw", "a b")])
        self.assertEqual(argv[-3:], ["make-sig", "--vil=-0.1", "--raw=a b"])

    def test_ledger(self):
        """Ownership is per path; without the ledger a file counts as foreign."""
        a, b = self.path("a"), self.path("b")
        core.write_owned(self.d, a, b"1")
        core.write_owned(self.d, b, b"2")
        self.assertEqual([core.owned_state(self.d, p, b"3") for p in (a, b)], ["owned", "owned"])
        self.write("a", b"edited")
        with self.assertRaises(core.ForeignFileError):
            core.write_owned(self.d, a, b"3")
        os.unlink(self.path("emirtool_runs", "written.json"))
        self.assertEqual(core.owned_state(self.d, b, b"3"), "foreign")
        self.assertEqual(core.owned_state(self.d, b, b"2"), "same")

    def test_spice_numbers(self):
        for text, value in (("10n", "1e-8"), ("2.5u", "2.5e-6"), ("1M", "1e-3"), ("1MEG", "1e6"), ("1megHz", "1e6"),
                            ("10ns", "1e-8"), ("3", "3"), ("1e-11", "1e-11"), ("1.5k", "1500")):
            self.assertEqual(core.spice_number(text), core.Decimal(value), text)
        for text in ("", "n", "1 n", "nan", "1n2", "--1"):
            self.assertIsNone(core.spice_number(text), text)


if __name__ == "__main__":
    unittest.main()
