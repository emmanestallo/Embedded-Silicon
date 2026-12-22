"""The XA run: deck, RA Tcl edit, command file, environment, checks before the start, judge."""
import gzip
import json
import os
import stat
import unittest
from unittest import mock

from common import HERE, FlowDir, wait_for

from emirtool import core, subckt, xarun
from emirtool import deck as D
from emirtool import runner as R


def golden(name):
    with open(os.path.join(HERE, "golden", name), "rb") as fh:
        return fh.read()


class RunDir(FlowDir):
    def setUp(self):
        super(RunDir, self).setUp()
        self.extracted()
        self.s.run.mode = "emir"

    def go(self, force=False, before=None):
        """(final line, JobResult) of a run as the CLI does it."""
        self.start = xarun.prepare(self.s, force)
        if before:
            before()
        job = xarun.build_job(self.s, self.start, self.s.path)
        self.job, res = job, R.JobRunner().run_all([job])[0]
        return xarun.summary(job, res)[1], res

    def record(self):
        return json.loads(self.read("emirtool_runs/xa/mycell/%s/run.json" % self.s.run.mode))


class Deck(RunDir):
    def test_golden(self):
        self.s.run.use_vec = True
        for mode in ("initial", "emir"):
            self.s.run.mode = mode
            self.assertEqual(D.deck_text(self.s).encode(), golden(mode + ".sp"))
            self.assertEqual(D.deck_text(self.s), D.deck_text(self.s))
            self.go()
            self.assertEqual(self.read("mycell_%s.sp" % mode), golden(mode + ".sp"))

    def test_variants(self):
        r = self.s.run
        text = D.deck_text(self.s)
        self.assertNotIn("vec", text)                                     # use_vec is off
        r.model_syntax, r.extra_lines, r.probes, r.header = "spice", ".ic v(A)=0\n\n", "", ""
        r.supplies = [["VDD", "0.9", True], ["AVDD", "1.8", True], ["VSS", "0", False]]
        text = D.deck_text(self.s)
        self.assertIn("mycell\n\n.temp 125\n.tran 10n 2.5u\n\n.include models.list\n\n.option", text)
        self.assertTrue(text.endswith("\n\n.ic v(A)=0\n"))
        self.assertEqual([x for x in text.split("\n") if "VDD" in x], [
            '.option xa_cmd="set_powernet_option -supply_node XI0.VDD"',
            '.option xa_cmd="set_powernet_option -supply_node XI0.AVDD"',
            '.option xa_cmd="set_ra_net -selectnet VDD"', '.option xa_cmd="set_ra_net -selectnet AVDD"',
            '.option xa_cmd="set_ra_net_type -pwnet VDD"', '.option xa_cmd="set_ra_net_type -pwnet AVDD"',
            "vvdd VDD 0 dc=0.9", "vavdd AVDD 0 dc=1.8",
            ".probe tran isub(XI0.VDD)", ".probe tran isub(XI0.AVDD)"])
        self.assertTrue(any("accumulate" in w.text for w in xarun.validate(self.s)[1]))

    def test_paths_seen_from_the_run_directory(self):
        os.mkdir(self.path("sim"))
        self.s.run.rundir, self.s.subckt.subckt_file = self.path("sim"), "../I0.subckt"
        text = D.deck_text(self.s)
        self.assertIn(".include %s\n.include %s\n" % (self.path("CDLOUT/mycell.cdl"), self.path("I0.subckt")), text)
        self.assertIn("include models.list\n", text)
        self.s.run.rundir, self.s.run.netlist = ".", "net/{cell}.cdl"
        self.assertIn(".include net/mycell.cdl\n", D.deck_text(self.s))


class RaTclFile(RunDir):
    W = [["9n", "10n"], ["40n", "42n"]]

    def test_only_the_line_changes(self):
        for end in (b"\n", b"\r\n"):
            data = end.join([b"# swin 5n 6n", b"temp 125 ", b"\t swin 1n 2n", b"x \xb5\xff", b"", b"swinger 1", b"end"])
            path = self.write("t.tcl", data)
            os.chmod(path, 0o640)
            old, new, backup = xarun.edit_windows(path, self.W)
            self.assertEqual((old, new, backup), ("\t swin 1n 2n", "\t swin 9n 10n 40n 42n", path + ".emirtool.bak"))
            self.assertEqual(self.read("t.tcl"), data.replace(b"swin 1n 2n", b"swin 9n 10n 40n 42n"))
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
            self.assertEqual(self.read("t.tcl.emirtool.bak"), data)
            xarun.edit_windows(path, [["1n", "3n"]])
            self.assertEqual(self.read("t.tcl.emirtool.bak"), data)       # the first state stays
            os.unlink(backup)

    def test_same_line_and_link(self):
        path = self.write("t.tcl", b"swin 9n 10n 40n 42n")
        os.utime(path, (1, 1))
        self.assertEqual(xarun.edit_windows(path, self.W)[2], "")
        self.assertEqual((os.stat(path).st_mtime, os.path.exists(path + ".emirtool.bak")), (1, False))
        os.symlink(path, self.path("link.tcl"))
        xarun.edit_windows(self.path("link.tcl"), [["1n", "2n"]])
        self.assertTrue(os.path.islink(self.path("link.tcl")))
        self.assertEqual(self.read("t.tcl"), b"swin 1n 2n")

    def test_what_counts_as_the_line(self):
        path = self.write("t.tcl", b"# a comment \\\nswin 1n 2n\nswin 3n 4n ;# note\n")
        self.assertEqual(xarun.read_ratcl(path).windows, ["swin 3n 4n ;# note"])
        xarun.edit_windows(path, [["1n", "9n"]])
        self.assertEqual(self.read("t.tcl"), b"# a comment \\\nswin 1n 2n\nswin 1n 9n ;# note\n")
        for data, text in ((b"#swin 1n 2n\n", "no active"), (b"", "no active"),
                           (b"swin 1n 2n\nswin 3n 4n\n", "2 active `swin` lines"),
                           (b"swin 1n \\\n 2n\n", "goes on in the next line")):
            with self.assertRaisesRegex(core.FlowError, text):
                xarun.edit_windows(self.write("t.tcl", data), self.W)
            self.assertEqual(self.read("t.tcl"), data)

    def test_read(self):
        info = xarun.read_ratcl(self.write("t.tcl", b'temp 25\ntemp 110 ;# x\nsource "a/b.tcl"\n#source c\n'))
        self.assertEqual((info.windows, info.temps, info.sources), ([], ["25", "110"], ["a/b.tcl"]))
        with self.assertRaises(core.FlowError):
            xarun.read_ratcl(self.path("none"))


class CommandFile(RunDir):
    def test_read(self):
        text = (b"#set_ra_option -sigra 1\nset_ra_option -pwra 1 -ratcl a.tcl # set_ra_option -pwra 0\n"
                b"set_ra_option \\\n -static_pwra on\nset_ra_option -pwra off\nset_ra_optional -pwra 1\n"
                b"set_ra_option -sigra\n")
        got = xarun.read_xa_cfg(self.write("c.cfg", text))
        self.assertEqual(got, {"-pwra": "off", "-ratcl": "a.tcl", "-static_pwra": "on", "-sigra": ""})
        self.assertEqual(xarun.analyses_on(got), ["-static_pwra"])
        self.assertEqual(xarun.read_xa_cfg(self.write("c.cfg", b"")), {})


class Environment(unittest.TestCase):
    def test_expansion(self):
        env = xarun.environment("A=/x\n\n# note\nB=${A}/lib:$HOME_X\nA=$A/y\nC=a b=c", {"HOME_X": "/h"})
        self.assertEqual(list(env.items()), [("A", "/x/y"), ("B", "/x/lib:/h"), ("C", "a b=c")])
        for text, why in (("A=$NOPE", "line 1: unknown variable NOPE"), ("B=1\nA=${C}", "line 2: unknown variable C"),
                          ("export A=1", "not NAME=VALUE"), ("A", "not NAME=VALUE"), ("A=$(ls)", "only \\$NAME"),
                          ("A=1$", "only \\$NAME"), ("A=${B", "only \\$NAME")):
            with self.assertRaisesRegex(core.FlowError, why):
                xarun.environment(text, {})


class Rules(RunDir):
    def check(self, kind, field, text, **changes):
        """The change gives an issue of that kind (0 problem, 1 warning) at the field; the setup is restored."""
        old = dict((k, getattr(self.s.run, k)) for k in changes)
        for k, v in changes.items():
            setattr(self.s.run, k, v)
        found = xarun.validate(self.s)
        for k, v in old.items():
            setattr(self.s.run, k, v)
        self.assertTrue(any(i.field == field and text in i.text for i in found[kind]), (field, text, found))

    def test_good(self):
        self.s.run.windows = [["9n", "10n"], ["40n", "42n"]]
        self.assertEqual(xarun.validate(self.s)[0], [])
        self.assertEqual([w.field for w in xarun.validate(self.s)[1]], ["workdir"])
        self.s.run.mode = "initial"
        self.assertEqual([(w.field, "initial run needs none" in w.text) for w in xarun.validate(self.s)[1]],
                         [("workdir", False), ("run.xa_cfg", True)])

    def test_values(self):
        for field, text, bad in (
                ("mode", "initial or emir", "x"), ("rundir", "does not exist", self.path("none")),
                ("rundir", "is empty", ""), ("rundir", "not a folder", "xa.cfg"),
                ("xa", "not found on PATH", "no-such-xa"), ("xa", "empty", ""), ("format", "quotes", "'"),
                ("extra_args", "quotes", '"'), ("deck_file", "empty", ""), ("deck_file", "placeholder", "{run}.sp"),
                ("deck_file", "same file", "models.list"), ("deck_file", "same file", "ra.ratcl"),
                ("output", "unknown placeholder", "{x}"), ("output", "EMIR folder itself", "."),
                ("output", "empty", ""), ("xa_cfg", "does not exist", "none.cfg"),
                ("ratcl", "does not exist", "none.tcl"), ("temp", "not a number", "hot"), ("temp", "empty", ""),
                ("tran_step", "empty", ""), ("tran_step", "above 0", "0"), ("tran_stop", "empty", ""),
                ("tran_stop", "above 0", "x"), ("tran_stop", "below run.tran_step", "1n"),
                ("models", "empty", ""), ("models", "does not exist", "none"),
                ("model_syntax", "spectre or spice", "x"), ("header", "control", "a\x07"),
                ("done_text", "line break", "a\nb"), ("env", "unknown variable", "A=$_N_"),
                ("expect_emir", "output directory", "/abs/*"), ("expect_emir", "placeholder", "{x}*"),
                ("supplies", "no supply", []), ("supplies", "no net is marked", [["VDD", "1", False]])):
            self.check(0, "run." + field, text, **{field: bad})
        self.check(0, "run.vec_mode", "not a word", use_vec=True, vec_mode="a b")
        self.check(0, "run.netlist", "does not exist", netlist="none.cdl")
        for row, text in ((["VDD", "", True], "is empty"), (["VDD", "high", True], "not a number"),
                          (["", "0", True], "not a net name"), (["V DD", "0", True], "not a net name"),
                          (["vss", "0", True], "same source name vvss")):
            self.check(0, "run.supplies:1", text, supplies=[["VSS", "0", False], row])

    def test_warnings(self):
        self.check(1, "run.format", "empty", format="")
        self.check(1, "run.done_text", "unverified", done_text="")
        self.check(1, "run.expect_emir", "no result file", expect_emir=" ")
        self.check(1, "run.env", "quotes", env='A="x"')
        self.check(1, "run.supplies", "AVDD is no pin of mycell", supplies=[["AVDD", "1", True]])
        self.write("I0.subckt", b"* by hand\nXI1 A B VDD VSS mycell\n")
        self.check(1, "subckt.instance", "run step subckt again")
        self.write("I0.subckt", b"XI0 A\n+ B VDD VSS mycell\n")
        self.assertEqual([w.field for w in xarun.validate(self.s)[1]], ["workdir", "run.windows"])
        self.write("mycell.pwr.spf", b"* no definition\n")
        self.check(1, "spf_file", "are not compared: no complete .SUBCKT line in /")
        self.write("mycell.pwr.spf", b".SUBCKT other A B VDD VSS\n")
        self.check(1, "spf_file", "the first definition in the power SPF file is other")
        self.write("CDLOUT/mycell.cdl", b".SUBCKT x A\n")
        self.check(1, "cdl_file", "no definitions of mycell")

    def test_files_of_the_preprocessing(self):
        for name, field in (("CDLOUT/mycell.cdl", "cdl_file"), ("I0.subckt", "subckt.subckt_file"),
                            ("mycell.pwr.spf", "spf_file"), ("mycell.vec", "vec.vec_file")):
            data = self.read(name)
            os.unlink(self.path(name))
            self.check(0, field, "no file" if field == "spf_file" else "does not exist", use_vec=True)
            self.write(name, data)
        self.ex.spf_file = ""
        self.check(0, "spf_file", "is not set")
        self.ex.spf_file = "{cell}.pwr.spf"
        os.mkdir(self.path("sim"))                        # absolute paths, the work directory has a blank
        self.check(0, "cdl_file", "no blank or quote", rundir=self.path("sim"))
        for name in ("a b.list", "a'b.list"):
            self.write(name, b"x")
            self.check(0, "run.models", "no blank or quote", models=name)

    def test_windows(self):
        for rows, text in (([["2n", "1n"]], "not after its start"), ([["1n", "1n"]], "not after its start"),
                           ([["", "1n"]], "not a pair"), ([["-1n", "1n"]], "not a pair")):
            self.check(0, "run.windows:0", text, windows=rows)
        self.check(1, "run.windows:1", "before the end", windows=[["1n", "5n"], ["4n", "6n"]])
        self.check(1, "run.windows:1", "before the end", windows=[["9n", "10n"], ["1n", "2n"]])
        self.check(1, "run.windows:0", "after run.tran_stop", windows=[["1n", "3u"]])
        self.check(1, "run.windows", "in force is: swin 1n 2n", windows=[])
        w = [["1n", "5n"]]
        for data, text in ((b"temp 125\n", "no active `swin` line"), (b"swin 1n 2n\n" * 2, "2 active")):
            self.write("ra.ratcl", data)
            self.check(0, "run.ratcl", text, windows=w)
        self.write("ra.ratcl", b"temp 110\nsource gone.tcl\nswin 1n 2n\n")
        self.check(1, "run.temp", "has `temp 110`", windows=w)
        self.check(1, "run.ratcl", "gone.tcl is not found", windows=w)
        os.chmod(self.path("ra.ratcl"), 0o444)
        if not os.access(self.path("ra.ratcl"), os.W_OK):                 # not for root
            self.check(0, "run.ratcl", "write-protected", windows=w)

    def test_command_file(self):
        for data in (b"#set_ra_option -pwra 1\n", b"set_ra_option -pwra 1\nset_ra_option -pwra 0\n", b""):
            self.write("xa.cfg", data)
            self.check(0, "run.xa_cfg", "none of -pwra, -sigra, -static_pwra on")
        for data in (b"set_ra_option -static_pwra yes -ratcl ra.ratcl\n",
                     b"set_ra_option -sigra true -ratcl ./ra.ratcl"):
            self.write("xa.cfg", data)
            self.assertEqual([i.field for i in sum(xarun.validate(self.s), [])], ["workdir", "run.windows"])
        self.write("xa.cfg", b"set_ra_option -pwra 1 -ratcl other.tcl\n")
        self.check(1, "run.ratcl", "reads other.tcl")
        self.write("xa.cfg", b"set_ra_option -ratcl {other.tcl ra.ratcl} -pwra 1\n")
        self.assertEqual([i.field for i in sum(xarun.validate(self.s), [])], ["workdir", "run.windows"])
        self.write("xa.cfg", b"set_ra_option -pwra 1\n")
        self.check(1, "run.ratcl", "names no file")
        self.write("xa.cfg", b"set_ra_option -pwra 1 -sigra maybe\n")
        self.check(1, "run.xa_cfg", "'maybe', which is read as off")


class InstanceFile(RunDir):
    """The pin order of the instance file against both of its sources: asked before the run, never only a warning."""

    def asked(self, spf=None, cdl=None, inst=None):
        for name, data in (("mycell.pwr.spf", spf), ("CDLOUT/mycell.cdl", cdl), ("I0.subckt", inst)):
            if data:
                self.write(name, data)
        return [i.text for i in xarun.confirmations(self.s)]

    def test_equal(self):
        self.assertEqual(self.asked(inst=b"* note\n\nXI0 A B\n+ VDD VSS mycell m = 2\nR1 A B 1\n"), [])
        self.assertEqual(self.asked(b"*|DSPF\n.SUBCKT mycell A B\n+ VDD VSS\n",
                                    b".subckt mycell A B VDD VSS w=1\n"), [])

    def test_spf_differs(self):
        text, = self.asked(spf=b".SUBCKT mycell B A VDD VSS\n")
        self.assertIn("differ from the power SPF file, back-annotation will fail (position 1: instance file A, power "
                      "SPF file B)", text)
        with self.assertRaisesRegex(core.ForeignFileError, "back-annotation will fail"):
            xarun.prepare(self.s)
        self.assertFalse(os.path.exists(self.path("mycell_emir.sp")))
        self.assertEqual(self.go(force=True)[0], "RUN PASS: 4 of 4 checks ok")

    def test_netlist_differs(self):
        text, = self.asked(cdl=b".SUBCKT mycell A VDD B VSS\n.ENDS\n")
        self.assertIn("differ from the netlist, the instance connects the wrong nets (position 2: instance file B, "
                      "netlist VDD)", text)
        self.assertEqual(len(self.asked(inst=b"XI0 A mycell\n")), 2)
        self.write("other.cdl", b".SUBCKT mycell A\n")
        self.s.run.netlist = "other.cdl"
        self.assertEqual(len(self.asked()), 1)                            # only the SPF file differs now


class Reads(RunDir):
    def test_each_file_is_read_once(self):
        names, real = [], open

        def counting(path, *a, **k):
            names.append(os.path.basename(str(path)))
            return real(path, *a, **k)
        self.s.run.windows = [["9n", "10n"]]
        with mock.patch("builtins.open", counting):
            for _ in range(3):
                xarun.validate(self.s)
                xarun.confirmations(self.s)
        for name in ("xa.cfg", "ra.ratcl", "I0.subckt"):
            self.assertEqual(names.count(name), 1, name)
        for name in ("mycell.pwr.spf", "mycell.cdl"):                     # the gzip test opens the file as well
            self.assertEqual(names.count(name), 2, name)
        self.write("xa.cfg", b"# nothing\n")                              # a changed file is read again
        self.assertIn("run.xa_cfg", [p.field for p in xarun.validate(self.s)[0]])

    def test_a_failed_read_is_kept_until_the_file_changes(self):
        calls = []

        def read(path):
            calls.append(path)
            raise core.FlowError("no good")
        path = self.write("x", b"1")
        for _ in range(3):
            with self.assertRaisesRegex(core.FlowError, "no good"):
                core.once(read, path)
        self.assertEqual(len(calls), 1)
        self.write("x", b"12")
        self.assertRaises(core.FlowError, core.once, read, path)
        self.assertEqual(len(calls), 2)

    def test_search_in_the_spf_file_is_limited(self):
        with mock.patch.object(subckt, "QUICK", 1 << 20):
            for tail, good in ((b"", False), (b"\n.SUBCKT mycell A\n", False)):
                path = self.write("big.spf", b"* filling\n" * 110000 + tail)
                with self.assertRaisesRegex(core.FlowError, "in the first 1 MiB of /"):
                    subckt.spf_quick(path)
            self.assertEqual(subckt.spf_definition(path), ("mycell", ["A"]))       # the step has no limit
            path = self.write("edge.spf", b"* x\n.SUBCKT mycell" + b" A" * (1 << 19) + b"\n+ B\n")
            with self.assertRaisesRegex(core.FlowError, "no complete"):            # cut inside the statement
                subckt.spf_quick(path)
        path = self.write("a.spf", gzip.compress(b"*|x .SUBCKT no\n  .subckt mycell A\n* c\n+ B\n"))
        self.assertEqual(subckt.spf_quick(path), ("mycell", ["A", "B"]))

    def test_windows_in(self):
        self.assertEqual(xarun.windows_in(self.path("ra.ratcl")), [["1n", "2n"]])
        self.assertEqual(xarun.windows_in(self.write("t", b"swin {1n 2n 3n 4n} ;# 5n\n")), [["1n", "2n"], ["3n", "4n"]])
        for data in (b"", b"swin\n", b"swin 1n\n", b"swin $a $b\n", b"swin 1n 2n\n" * 2):
            with self.assertRaises(core.FlowError, msg=data):
                xarun.windows_in(self.write("t", data))


class Runs(RunDir):
    def test_pass_and_record(self):
        self.s.run.windows = [["9n", "10n"], ["40n", "42n"]]
        self.s.run.env = "TOOLHOME=/opt/t\nTOOLLIB=$TOOLHOME/lib"
        os.environ.pop("XA_SSL2", None)
        out, res = self.go()
        self.assertEqual(out, "RUN PASS: 4 of 4 checks ok")
        self.assertEqual([c.name for c in res.checks], ["xa.exit", "xa.log", "xa.done", "xa.result"])
        call = self.lines("xa.jsonl")[0]
        self.assertEqual(call["argv"], ["-nspectre", "mycell_emir.sp", "-o", "emir/mycell/run001/xa", "-c", "xa.cfg"])
        self.assertEqual((call["cwd"], call["env"]["TOOLLIB"]), (self.d, "/opt/t/lib"))
        self.assertIn("  swin 9n 10n 40n 42n\n", call["ratcl"])
        d = self.record()
        self.assertEqual((d["result"], d["mode"], d["env_set"], d["XA_SSL2"]),
                         ("ok", "emir", ["TOOLHOME", "TOOLLIB"], "unset"))
        self.assertEqual(d["deck"], {"path": self.path("mycell_emir.sp"),
                                     "sha256": core.sha256(self.read("mycell_emir.sp"))})
        self.assertEqual((d["windows"]["old"], d["windows"]["new"]), ("  swin 1n 2n", "  swin 9n 10n 40n 42n"))
        self.assertNotIn("/opt/t", json.dumps(d))                         # names only, no values
        self.go()
        self.assertEqual(self.start.output, self.path("emir/mycell/run002"))

    def test_two_runs_at_the_same_time(self):
        """Another run takes the number between the choice of the directory and its creation."""
        real, calls = xarun.output_dir, []

        def taken(setup):
            path = real(setup)
            if not calls and os.path.exists(self.path("mycell_emir.sp")):     # the checks are over
                calls.append(path)
                os.makedirs(path)
            return path
        with mock.patch.object(xarun, "output_dir", taken):
            start = xarun.prepare(self.s)
        self.assertEqual(start.output, self.path("emir/mycell/run002"))

    def test_failing_checks(self):
        for do, line in (("exit=3", "xa.exit got 3"), ("no-log", "xa.log got no file"),
                         ("empty-log", "xa.log got empty"),
                         ("no-done", "xa.done got not found"), ("long-log", "xa.done got not found"),
                         ("no-rasim", "xa.result got 0 file(s), none written by this run")):
            os.environ["FAKE_XA"] = do
            out, _ = self.go()
            self.assertTrue(out.startswith("RUN FAIL: " + line), out)
            self.assertTrue(out.endswith(self.path("emirtool_runs/xa/mycell/emir/xa.console.log")), out)
        self.assertEqual(self.record()["result"], "failed")

    def test_stale_files(self):
        self.s.run.output = "out"
        self.go()
        os.environ["FAKE_XA"] = "old-log"
        with self.assertRaisesRegex(core.ForeignFileError, "already holds files"):
            self.go()
        self.assertEqual([i.field for i in xarun.confirmations(self.s)], ["run.output"])
        out, res = self.go(force=True)
        self.assertTrue(out.startswith("RUN FAIL: xa.log got unchanged since before the run"), out)
        self.assertEqual(res.checks[2].state, "SKIP")                     # the text of the old log does not count
        os.environ["FAKE_XA"] = "no-rasim"
        self.assertIn("xa.result got 1 file(s), none written by this run", self.go(force=True)[0])

    def test_unverified(self):
        self.s.run.mode, self.s.run.done_text = "initial", ""
        out, res = self.go()
        self.assertTrue(out.startswith("RUN UNVERIFIED: run.done_text is not set"), out)
        self.assertEqual([c.state for c in res.checks], ["PASS", "PASS", "SKIP"])
        self.s.run.done_text = "run complete"
        self.assertEqual(self.go()[0], "RUN PASS: 3 of 3 checks ok")
        self.assertIn(b"swin 1n 2n", self.read("ra.ratcl"))

    def test_nothing_is_written_before_the_checks(self):
        self.write("mycell_emir.sp", b"by hand\n")
        self.s.run.windows = [["9n", "10n"]]
        before = sorted(os.listdir(self.d))
        self.assertEqual([i.field for i in xarun.confirmations(self.s)], ["run.deck_file"])
        with self.assertRaisesRegex(core.ForeignFileError, "not written by this tool"):
            xarun.prepare(self.s)
        self.s.run.tran_stop = ""
        with self.assertRaisesRegex(core.FlowError, "tran_stop is empty"):
            xarun.prepare(self.s, True)
        xarun.plan(self.s)
        self.assertEqual((sorted(os.listdir(self.d)), self.read("mycell_emir.sp")), (before, b"by hand\n"))
        self.assertIn(b"swin 1n 2n", self.read("ra.ratcl"))
        self.s.run.tran_stop = "2.5u"
        self.assertEqual(self.go(force=True)[0], "RUN PASS: 4 of 4 checks ok")
        self.s.run.temp = "110"
        self.assertEqual(xarun.confirmations(self.s), [])                 # its own deck by now

    def test_deck_changed_after_it_was_written(self):
        out, res = self.go(before=lambda: self.write("mycell_emir.sp", b"x"))
        self.assertEqual(res.status, "not_started")
        self.assertIn("was changed after it was written", out)

    def test_stop(self):
        os.environ["FAKE_XA"] = "sleep=30"
        job = xarun.build_job(self.s, xarun.prepare(self.s))
        r = R.JobRunner()
        r.submit(job)
        wait_for(lambda: self.lines("xa.jsonl"))
        r.cancel_all()
        self.assertTrue(r.wait(job.id, 20))
        self.assertEqual(self.record()["result"], "cancelled")

    def test_plan(self):
        p = xarun.plan(self.s)
        self.assertEqual((p.errors, p.deck_state, p.windows), ([], "absent", ()))
        self.s.run.windows = [["3n", "4n"]]
        self.assertEqual(xarun.plan(self.s).windows, ("  swin 1n 2n", "  swin 3n 4n"))
        self.s.run.output, self.s.run.env = "{x}", "A=$_N_"
        p = xarun.plan(self.s)
        self.assertEqual(len(p.errors), 2)
        self.assertTrue(p.deck_text and p.xa_cfg and not p.argv)


if __name__ == "__main__":
    unittest.main()
