"""Tests of hspicetool.deck: run expansion, deck text (golden structure checks), write_run."""
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool import deck as D  # noqa: E402
from hspicetool import netlist as N  # noqa: E402
from hspicetool import setup as S  # noqa: E402
from hspicetool.analyses import Sweep  # noqa: E402

NETLIST = """Two-stage amplifier test bench
* schematic-only netlist with a few stray controls
.param vdd=0.8 wn=1u
+ ln=0.1u lp=0.1u
.include 'blocks/bias.inc'
.option post=1 runlvl=5 accurate
.subckt inv in out vdd vss
mp out in vdd vdd zz_pfet l=lp w='2*wn'
mn out in vss vss zz_nfet l=ln w=wn
.ends inv
vdd vdd 0 'vdd'
vin in 0 dc 0.4 ac 1 pulse(0 0.8 1n 10p 10p 5n 10n)
ibias vdd nb 10u
xbias nb vdd 0 bias
m1 out in 0 0 zz_nfet l=ln w=wn m=2
x1 out out2 vdd 0 inv
cl out2 0 10f
.tran 1p 1n
.end
"""
BIAS = """.subckt bias nb vdd vss
mb nb nb vss vss zz_nfet l=1u w=1u
.ends bias
"""
BLOCKS = ["title", "temperature", "model files", "parameters", "netlist", "extra lines", "options",
          "analyses", "probes", "measures"]


def make_tree(d):
    os.makedirs(os.path.join(d, "blocks"))
    os.makedirs(os.path.join(d, "models"))
    with open(os.path.join(d, "amp.sp"), "w") as fh:
        fh.write(NETLIST)
    with open(os.path.join(d, "blocks", "bias.inc"), "w") as fh:
        fh.write(BIAS)
    with open(os.path.join(d, "models", "zz.lib"), "w") as fh:
        fh.write(".lib tt\n.model zz_nfet nmos\n.endl tt\n.lib ss\n.endl ss\n.lib ff\n.endl ff\n")
    with open(os.path.join(d, "models", "extra.inc"), "w") as fh:
        fh.write("* extra models\n")
    return os.path.join(d, "amp.sp")


def golden_setup(nl_path, d):
    s = S.Setup.new(nl_path)
    lib = s.add_model(os.path.join(d, "models", "zz.lib"), "lib", "tt")
    s.add_model(os.path.join(d, "models", "extra.inc"), "include")
    s.corners = [S.Corner("tt", True, {}, [27.0, 85.0]),
                 S.Corner("ss", True, {lib.id: "ss"}, [-40.0, 125.0], {"vdd": "0.72"}),
                 S.Corner("ff", True, {lib.id: "ff"}, [-40.0, 125.0], {"vdd": "0.88", "wn": "2u"})]
    s.params = [S.Param("wn", "1.5u"), S.Param("cload", "10f")]
    s.options.values["runlvl"] = "6"
    s.monte.seed = "7"
    s.monte.split_jobs = 3
    s.add_analysis("TRAN", {"tstep": "1p", "tstop": "20n"}, Sweep("monte", count="100"))
    s.add_analysis("AC", {"fsweep": "DEC 10 1k 10G"})
    s.add_analysis("NOISE", {"output": "v(out2)", "input": "vin"})
    s.add_analysis("OP")
    s.probes = [S.Probe("TRAN", "v(out) v(out2)"), S.Probe("AC", "vdb(out2)"), S.Probe("TRAN", "i(vdd)")]
    s.measures = [S.Measure("tdel", "TRAN", "TRIG v(in) VAL=0.4 RISE=1 TARG v(out2) VAL=0.4 RISE=1"),
                  S.Measure("gain", "AC", "FIND vdb(out2) AT=1k")]
    return s


def code_lines(text):
    return [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("*")]


class Golden(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.d = self._td.name
        self.nl_path = make_tree(self.d)
        self.nl = N.scan(self.nl_path)
        self.s = golden_setup(self.nl_path, self.d)

    def tearDown(self):
        self._td.cleanup()

    def test_runs_and_decks(self):
        runs = D.expand_runs(self.s)
        self.assertEqual(len(runs), 3 * 2 * 3)                 # corners x temps x Monte chunks
        labels = [r.label for r in runs]
        self.assertEqual(len(set(labels)), len(labels))
        self.assertIn("ss_m40C__mc1-34", labels)
        self.assertIn("ff_125C__mc68-100", labels)
        chunks = {}
        for run in runs:
            res = D.build_deck(self.s, self.nl, run, timestamp=False)
            self.assertEqual(res.problems, [], (run.label, res.problems))
            text = res.text
            lines = text.splitlines()
            # 1. title line first
            self.assertEqual(lines[0], "* Two-stage amplifier test bench | HSPICETool %s" % run.label)
            # block order
            pos = [0] + [next(i for i, l in enumerate(lines) if l.startswith("* ---- " + b)) for b in BLOCKS[1:]]
            self.assertEqual(pos, sorted(pos), run.label)
            # exactly one .END, as the last line
            code = code_lines(text)
            self.assertEqual([l for l in code if l.strip().lower().startswith(".end")
                              and not l.strip().lower().startswith((".ends", ".endl", ".enddata"))], [".END"])
            self.assertEqual(lines[-1], ".END")
            # no uncommented stripped statement: one .TRAN (ours), no .option post from the netlist
            self.assertEqual(sum(1 for l in code if l.lower().startswith(".tran")), 1)
            self.assertFalse([l for l in code if l.lower().startswith(".option") and "post=1" in l.lower()])
            self.assertIn("*HSPICETool* .tran 1p 1n", lines)
            self.assertIn(".option accurate", lines)            # keys the tool does not set stay
            self.assertNotIn("runlvl=5", " ".join(code))       # runlvl is set by the setup
            # .TEMP
            self.assertIn(".TEMP %s" % D.fmt_temp(run.temp), lines)
            # absolute include / lib paths
            for l in code:
                m = re.match(r"(?i)^\.(include|inc|lib)\s+'([^']*)'", l)
                if m:
                    self.assertTrue(os.path.isabs(m.group(2)), l)
                    self.assertTrue(os.path.exists(m.group(2)), l)
            self.assertIn(".include '%s'" % os.path.join(self.d, "blocks", "bias.inc"), lines)
            sec = {"tt": "tt", "ss": "ss", "ff": "ff"}[run.corner_name]
            self.assertIn(".LIB '%s' %s" % (os.path.join(self.d, "models", "zz.lib"), sec), lines)
            self.assertIn(".INCLUDE '%s'" % os.path.join(self.d, "models", "extra.inc"), lines)
            # parameters: tool params dropped from the netlist .param, corner wins
            netparam = [l for l in code if l.startswith(".param ")]      # the netlist's own (lower case)
            self.assertEqual(netparam, [".param ln=0.1u lp=0.1u"] if run.corner_name != "tt"
                             else [".param vdd=0.8 ln=0.1u lp=0.1u"])
            params = [l for l in code if l.startswith(".PARAM ")]
            if run.corner_name == "ff":
                self.assertIn(".PARAM wn=2u", params)
                self.assertNotIn(".PARAM wn=1.5u", params)
                self.assertIn(".PARAM vdd=0.88", params)
                self.assertLess(params.index(".PARAM wn=2u"), params.index(".PARAM cload=10f"))  # user order
                self.assertIn("* wn: corner value replaces 1.5u", lines)
            else:
                self.assertIn(".PARAM wn=1.5u", params)
            self.assertEqual(len([p for p in params if p.startswith(".PARAM wn=")]), 1)
            # analyses, probes, measures
            self.assertIn(".AC DEC 10 1k 10G", lines)
            self.assertIn(".NOISE v(out2) vin", lines)
            self.assertIn(".OP", lines)
            self.assertIn(".PROBE TRAN v(out) v(out2) i(vdd)", lines)
            self.assertIn(".PROBE AC vdb(out2)", lines)
            self.assertIn(".MEASURE TRAN tdel TRIG v(in) VAL=0.4 RISE=1 TARG v(out2) VAL=0.4 RISE=1", lines)
            self.assertIn(".OPTION POST=2 POST_VERSION=2001 runlvl=6 SEED=7", lines)
            tran = [l for l in code if l.startswith(".TRAN")][0]
            m = re.search(r"SWEEP MONTE=(\d+) firstrun=(\d+)$", tran)
            self.assertIsNotNone(m, tran)
            n, first = int(m.group(1)), int(m.group(2))
            self.assertEqual(run.monte_chunk, (first, n))
            chunks.setdefault((run.corner_name, run.temp), []).extend(range(first, first + n))
            self.assertTrue(all(len(l) <= 1000 for l in lines))
        self.assertEqual(len(chunks), 6)
        for key, samples in chunks.items():
            self.assertEqual(sorted(samples), list(range(1, 101)), key)

    def test_deterministic(self):
        run = D.expand_runs(self.s)[0]
        a = D.build_deck(self.s, self.nl, run, timestamp=False).text
        b = D.build_deck(self.s, N.scan(self.nl_path), run, timestamp=False).text
        self.assertEqual(a, b)
        c = D.build_deck(self.s, self.nl, run, timestamp=True).text
        diff = [x for x in zip(a.splitlines(), c.splitlines()[:1] + c.splitlines()[2:]) if x[0] != x[1]]
        self.assertEqual(diff, [])
        self.assertTrue(c.splitlines()[1].startswith("* generated "))

    def test_write_run_removes_only_previous_results(self):
        run = D.expand_runs(self.s)[0]
        rd = D.run_dir(self.nl_path, run.label)
        os.makedirs(os.path.join(rd, "amp.keepdir"))
        rf = ("amp.printhb0", "amp.hb0", "amp.hr0", "amp.snpn0", "amp.printsnpn0", "amp.mb0", "amp.mp0",
              "amp.s2p", "amp.S2P0", "amp.p2d0", "amp.snft1", "amp.printjt0", "amp.ic0", "amp.sc0")
        for name in ("amp.lis", "amp.tr0", "amp.ms0_D.csv", "amp.console.log", "notes.txt", "amp",
                     "ampx.tr0") + rf:
            with open(os.path.join(rd, name), "w") as fh:
                fh.write("old")
        p = D.write_run(self.s, self.nl, run)
        self.assertEqual(str(p), os.path.join(self.d, "output", run.label, "amp.sp"))
        self.assertEqual(sorted(os.listdir(rd)), ["amp", "amp.keepdir", "amp.sp", "ampx.tr0", "notes.txt"])
        with open(p) as fh:
            self.assertTrue(fh.read().endswith(".END\n"))


class Labels(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(D.temp_label(-40), "m40")
        self.assertEqual(D.temp_label(27.5), "27p5")
        self.assertEqual(D.temp_label(-0.25), "m0p25")
        s = S.Setup.new("/x/a.sp")
        self.assertEqual([r.label for r in D.expand_runs(s)], ["nominal_27C"])
        s.corners = [S.Corner("a b", True, temps=[27.0]), S.Corner("a_b", True, temps=[27.0]),
                     S.Corner("x/y", True, temps=[27.5, -40.0]), S.Corner("off", False)]
        self.assertEqual([r.label for r in D.expand_runs(s)],
                         ["a_b_27C", "a_b_27C_2", "x_y_27p5C", "x_y_m40C"])
        s.corners = [S.Corner("off", False)]
        self.assertEqual(D.expand_runs(s), [])

    def test_monte_plan(self):
        s = S.Setup.new("/x/a.sp")
        s.add_analysis("TRAN", {}, Sweep("monte", count="10"))
        s.monte.split_jobs = 4
        self.assertEqual(D.monte_plan(s)[0], [(1, 3), (4, 3), (7, 2), (9, 2)])
        s.monte.split_jobs = 20
        self.assertEqual(len(D.monte_plan(s)[0]), 10)
        s.add_analysis("AC", {}, Sweep("monte", count="12"))
        chunks, note = D.monte_plan(s)
        self.assertIsNone(chunks)
        self.assertIn("different sample counts", note)
        s.analyses[1].sweep = Sweep("monte", list="1:5")
        self.assertIn("plain sample counts", D.monte_plan(s)[1])


class Problems(unittest.TestCase):
    def test_problems(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = make_tree(d)
            with open(p, "a") as fh:
                fh.write("")
            nl = N.scan(p)
            s = S.Setup.new(p)
            run = D.expand_runs(s)[0]
            probs = D.build_deck(s, nl, run, timestamp=False).problems
            self.assertIn("no enabled analysis", probs)
            s.add_analysis("TRAN")
            lib = s.add_model(os.path.join(d, "models", "missing.lib"), "lib", "")
            s.add_model(os.path.join(d, "models", "it's.inc"), "include")
            s.corners = [S.Corner("c1", True, {"m9": "ss"}, [27.0]),
                         S.Corner("c2", True, {lib.id: "ss"}, [27.0])]
            s.models[0].enabled = True
            s.params = [S.Param("1bad", "1"), S.Param("ok", "2*x")]
            s.measures = [S.Measure("Gain", "AC", "MAX vdb(out)"), S.Measure("gain", "TRAN", "MAX v(out)"),
                          S.Measure("averyveryverylongname", "TRAN", "MAX v(out)")]
            s.probes = [S.Probe("NOISE", "onoise"), S.Probe("BOGUS", "v(a)")]
            runs = D.expand_runs(s)
            r1 = D.build_deck(s, nl, runs[0], timestamp=False)
            txt = "\n".join(r1.problems)
            for needle in ("model file not found", "single quote", "model id 'm9'", "needs a section",
                           "'1bad' is not a valid identifier", "duplicate .MEASURE name gain",
                           ".MEASURE AC: unknown" if False else "no enabled analysis for it",
                           ".PROBE NOISE: no enabled analysis", ".PROBE BOGUS: unknown"):
                self.assertIn(needle, txt)
            self.assertTrue(any("longer than 16" in n for n in r1.notes))
            self.assertIn(".PARAM ok='2*x'", r1.text.splitlines())
            s.models[0].enabled = False
            r2 = D.build_deck(s, nl, D.expand_runs(s)[1], timestamp=False)
            self.assertTrue(any("disabled model file" in x for x in r2.problems))

    def test_rf_notes_are_not_problems(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.param sel=1\n.if (sel == 1)\nr1 a 0 1\n.endif\nv1 a 0 hb 1 0 1 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("HB", {"tones": "1g", "nharms": "5"})
            s.add_analysis("SENS", {"outputs": "v(a)"})
            s.probes = [S.Probe("HB", "v(a)[1]"), S.Probe("HB", "lx7(m1)")]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertEqual(res.problems, [])
            txt = "\n".join(res.notes)
            for want in (".SENS", "element-template", ".IF/.ELSE"):
                self.assertIn(want, txt)
            self.assertIn(".PROBE HB v(a)[1] lx7(m1)", res.text.splitlines())

    def test_extra_end_with_comment_is_problem(self):
        # item 3: '.END comment' in the extra lines would cut the deck before the analyses
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\nr1 a 0 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            for line, bad in ((".END  end of extras", True), (".end", True), ("  .End\t", True),
                              (".ENDS sub", False), (".ENDL tt", False), (".ENDDATA", False), (".ENDIF", False),
                              ("+ .end", False), ("* .end", False)):
                s.extra_lines = "r2 a 0 1\n%s\n" % line
                res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
                self.assertEqual(any(".END" in x for x in res.problems), bad, line)
                if bad:
                    self.assertIn("*HSPICETool* " + line.rstrip(), res.text.splitlines())

    def test_params_before_body_and_use_before_definition(self):
        # item 4: one definition per name, before the body; note when a tool value uses a body-only name
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.param vdd=0.8 rb=1k\n.param ib='vdd/rb'\nr1 a 0 rb\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.params = [S.Param("vdd", "0.9"), S.Param("w2", "'2*rb'"), S.Param("vdd", "1.0")]
            s.corners = [S.Corner("ss", True, {}, [27.0], {"vdd": "0.72", "extra": "3"})]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            lines = res.text.splitlines()
            ip = lines.index("* ---- parameters ----")
            ib = next(i for i, l in enumerate(lines) if l.startswith("* ---- netlist"))
            self.assertLess(ip, ib)
            block = lines[ip + 1:ib]
            self.assertEqual(block, ["* vdd: corner value replaces 0.9", ".PARAM vdd=0.72", ".PARAM w2='2*rb'",
                                     ".PARAM extra=3"])
            self.assertEqual(sum(1 for l in lines if re.match(r"(?i)^\.param\s+vdd=", l)), 1)
            self.assertIn(".param rb=1k", lines)                     # netlist keeps its own other params
            self.assertTrue(any("defined twice" in x for x in res.problems))
            self.assertTrue(any("w2" in n and "rb" in n and "sa p.49" in n for n in res.notes), res.notes)
            self.assertFalse(any("parameter vdd" in n for n in res.notes))

    def test_options_after_user_lines(self):
        # item 7: the last .OPTION wins, so the tool's line comes after body, models and extra lines
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.option post=1 accurate\nr1 a 0 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.extra_lines = ".option measform=1\n"
            lines = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False).text.splitlines()
            tool = lines.index(".OPTION POST=2 POST_VERSION=2001")
            for other in (".option accurate", ".option measform=1"):
                self.assertLess(lines.index(other), tool)
            self.assertEqual(lines[tool + 1], "* ---- analyses ----")
            s.strip_netlist_controls = False
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertIn(".option post=1 accurate", res.text.splitlines())
            self.assertTrue(any("not stripped" in n and "comes later" in n for n in res.notes))

    def test_body_lines_never_wrapped(self):
        # item 9: a long netlist line with a $ comment stays exactly as written
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            long_line = "x1 " + " ".join("n%d" % i for i in range(250)) + " sub $ comment words here"
            with open(p, "w") as fh:
                fh.write("t\n%s\n.end\n" % long_line)
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.extra_lines = long_line.replace("x1", "x2") + "\n"
            lines = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False).text.splitlines()
            self.assertIn(long_line, lines)
            self.assertIn(long_line.replace("x1", "x2"), lines)
            self.assertFalse(any(l.startswith("+ ") and "comment" in l for l in lines))

    def test_long_path_note(self):
        # item 10: a path over 256 characters after making it absolute gets a note
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            sub = os.path.join(d, *(["a" * 60] * 4))
            os.makedirs(sub)
            rel = os.path.relpath(os.path.join(sub, "m.inc"), d)
            with open(os.path.join(sub, "m.inc"), "w") as fh:
                fh.write("* m\n")
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.include '%s'\nr1 a 0 1\n.end\n" % rel)
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertTrue(any("256" in n and "m.inc" in n for n in res.notes), res.notes)
            self.assertEqual(res.problems, [])

    def test_param_number_checks(self):
        # item 12: exponent + scale letter and µ are problems; names and expressions stay valid
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\nr1 a 0 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.params = [S.Param("a", "1e-9n"), S.Param("b", "2µ"), S.Param("c", "'1e-9*k'"), S.Param("d", "vdd"),
                        S.Param("e", "1.5e-6"), S.Param("f", "2u"), S.Param("g", "1d-3")]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            txt = "\n".join(res.problems)
            self.assertIn("parameter a", txt)
            self.assertIn("parameter b", txt)
            for ok in ("parameter c", "parameter d", "parameter e", "parameter f", "parameter g"):
                self.assertNotIn(ok, txt)

    def test_alter_and_long_lines(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\nr1 a 0 1\n.alter\nr1 a 0 2\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.add_analysis("DC", {"var1": "TEMP", "start1": "0", "stop1": "100", "step1": "10"})
            s.probes = [S.Probe("DC", " ".join("v(node_%d)" % i for i in range(300)))]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertTrue(any(".ALTER" in x for x in res.problems))
            lines = res.text.splitlines()
            self.assertTrue(all(len(l) <= 1000 for l in lines))
            i = next(i for i, l in enumerate(lines) if l.startswith(".PROBE DC"))
            self.assertTrue(lines[i + 1].startswith("+ "))


if __name__ == "__main__":
    unittest.main()
