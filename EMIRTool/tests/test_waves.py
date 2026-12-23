"""Waveforms for the time windows without the window: files, signals, units, the row, the check, Describe file, and the
deck line that asks for the text file. All waveform files are synthetic, in a layout that is not confirmed."""
import gzip
import json
import os
import re
import subprocess
import sys
import unittest

import wavefiles as F
from common import ROOT, FlowDir, WorkDir
from test_results import EMIR, python
from test_xarun import RunDir, golden

from emirtool import deck as D
from emirtool import wavefile as W
from emirtool import waves as V
from emirtool import waveshape, xarun
from emirtool import xa as XA
from emirtool.core import FlowError

try:
    W.need_numpy()
except FlowError:
    pass
LINE = '.option xa_cmd="set_waveform_option -format out"'


# ======================================================================== the deck
class Deck(RunDir):
    def test_box_off_is_the_old_deck(self):
        """Byte for byte the deck of 0.14.0, but for the version."""
        self.s.run.use_vec = True
        for mode in ("initial", "emir"):
            self.s.run.mode = mode
            text = D.deck_text(self.s)
            self.assertEqual(text.encode(), golden(mode + ".sp"))
            self.assertNotIn("set_waveform_option", text)

    def test_box_on(self):
        self.s.run.use_vec, self.s.run.wave_text, self.s.run.mode = True, True, "initial"
        text = D.deck_text(self.s)
        self.assertEqual(text.encode(), golden("initial_out.sp"))
        self.assertEqual(text, golden("initial.sp").decode() + "\n" + LINE + "\n")
        self.s.run.extra_lines = ".ic v(A)=0"
        self.assertTrue(D.deck_text(self.s).endswith("\n\n%s\n\n.ic v(A)=0\n" % LINE))

    def test_last_setting_of_the_format(self):
        """Of several settings in a netlist the last one is in force: the line stands behind every `post`."""
        self.s.run.wave_text = True
        for mode in ("initial", "emir"):
            self.s.run.mode = mode
            text = D.deck_text(self.s)
            found = XA.wave_settings(text)
            self.assertEqual([x[1:] for x in found], [(".options POST=1", "post"), (LINE, "out")])
            self.assertEqual(text.split("\n")[found[-1][0] - 1], LINE)

    def test_the_stub_writes_the_file(self):
        self.s.run.mode = "initial"
        self.go()
        self.assertFalse(os.path.exists(os.path.join(self.start.output, "xa.out")))
        self.s.run.wave_text = True
        self.assertTrue(self.go()[0].startswith("RUN PASS"))
        self.assertEqual(W.header(os.path.join(self.start.output, "xa.out")).count("i"), 3)
        d = self.record()
        self.assertEqual((d["tran_stop"], d["wave_text"]), ("2.5u", True))

    def test_settings_that_are_found(self):
        post, cmd = "post", '.option xa_cmd="set_waveform_option %s"'
        for text, want in (("", []), (".option post", [(1, post)]), (".options POST=1", [(1, post)]),
                           (".opt x=1 post = 2", [(1, post)]), (".option x=1\n+ post=fsdb", [(2, post)]),
                           ("* .option post", []), (".option ab=1 $ post", []), (".option post_version=9601", []),
                           (".option xpost=1", []), (".param post=1", []), (".option post=1\n+ x=2", [(1, post)]),
                           (LINE + "\n\n" + LINE, [(1, "out"), (3, "out")]), (cmd % "-size 5", [(1, None)]),
                           (cmd % "-format wdf -size 5", [(1, "wdf")]), (cmd % "-size 5 -format", [(1, "")]),
                           (cmd % "-size 5\n* note\n+ -format wdf", [(1, "wdf")]), (cmd % "-formatted x", [(1, None)]),
                           (cmd % "-size 5" + "\n+ post=1", [(1, None), (2, post)]),
                           (cmd % "-size 5; set_waveform_option -format psf", [(1, None), (1, "psf")])):
            self.assertEqual([(n, value) for n, _, value in XA.wave_settings(text)], want, text)

    def issues(self):
        problems, warnings = xarun.validate(self.s)
        return [(i.field, i.text) for i in problems], [(i.field, i.text) for i in warnings]

    def test_a_later_setting_is_a_problem(self):
        run = self.s.run
        run.mode, run.extra_lines = "initial", ".ic v(A)=0\n.options post=2"
        self.assertEqual(self.issues()[0], [])                         # the box is off
        run.wave_text = True
        [(field, text)] = self.issues()[0]
        self.assertEqual(field, "run.extra_lines")
        self.assertIn("line 2 sets the waveform format behind the line of run.wave_text", text)
        self.assertTrue(text.endswith(": .options post=2"))
        run.extra_lines, run.header = "", run.header + "\n.options post=2\n.option xa_cmd=\"set_waveform_option -flush 1\""
        self.assertEqual(self.issues()[0], [])                         # above the line: it does not count

    def test_command_without_a_format(self):
        """-size alone sets no format: a warning with the same words in both places, never a problem."""
        run = self.s.run
        run.mode, run.wave_text = "initial", True
        said = ("holds set_waveform_option without -format. The manual does not say whether the format of the deck line, "
                "out, then stays in force: look for the .out file after the run")
        self.write("xa.cfg", b"set_waveform_option -size 5\n")
        run.extra_lines = '.ic v(A)=0\n.option xa_cmd="set_waveform_option -size 2G"'
        problems, warnings = self.issues()
        self.assertEqual(problems, [])
        self.assertEqual([w for w in warnings if "wave" in w[1]], [
            ("run.extra_lines", "run.extra_lines: line 2 " + said),
            ("run.xa_cfg", "run.xa_cfg: %s %s" % (self.path("xa.cfg"), said))])
        run.wave_text = False
        self.assertEqual([w for w in self.issues()[1] if "wave" in w[1]], [])
        run.wave_text = True
        self.write("xa.cfg", b"set_waveform_option -size 5 -format out\n")
        run.extra_lines = '.option xa_cmd="set_waveform_option -size 2G -format out"'
        self.assertEqual((self.issues()[0], [w for w in self.issues()[1] if "wave" in w[1]]), ([], []))
        run.extra_lines = '.option xa_cmd="set_waveform_option -size 2G -format fsdb"'
        [(field, text)] = self.issues()[0]
        self.assertIn("line 1 sets the waveform format", text)

    def test_warnings(self):
        run = self.s.run
        run.mode = "initial"

        def fields():
            return [w for w in self.issues()[1] if "wave" in w[1]]
        self.write("xa.cfg", b"set_waveform_option -format fsdb\nset_waveform_option \\\n -size 5 -format wdf # -format out\n")
        run.extra_args = "-wavefmt fsdb"
        self.assertEqual(fields(), [])
        run.wave_text = True
        (f1, t1), (f2, t2) = fields()
        self.assertEqual((f1, f2), ("run.extra_args", "run.xa_cfg"))
        self.assertIn("holds -wavefmt: it wins over", t1)
        self.assertIn("sets `set_waveform_option -format wdf`: it wins over", t2)
        run.extra_args = "-mt 4"
        self.write("xa.cfg", b"#set_waveform_option -format fsdb\n")
        self.assertEqual(fields(), [])
        self.write("xa.cfg", b"set_ra_option -pwra 1 -ratcl ra.ratcl\nset_waveform_option -format out\n")
        self.assertEqual(fields(), [])                                 # the same format
        run.mode = "emir"
        [(field, text)] = fields()
        self.assertEqual(field, "run.wave_text")
        self.assertIn("is on in an EM/IR run: it is meant for the initial run", text)
        self.assertEqual(self.issues()[0], [])                         # warnings do not block

    def test_setup_file(self):
        """Off in a file that does not know the field; kept in one that does."""
        from emirtool.setup import Setup
        self.s.run.wave_text = True
        self.s.save()
        self.assertTrue(Setup.load(self.s.path).run.wave_text)
        d = json.loads(self.read("emirtool.json"))
        del d["run"]["wave_text"]
        self.write("emirtool.json", json.dumps(d).encode())
        s = Setup.load(self.s.path)
        self.assertEqual((s.run.wave_text, s.notes), (False, []))


# ======================================================================== files, signals, units, window
class Waves(FlowDir):
    def out(self, data=None, name="out/xa.out"):
        return self.write(name, (F.supply_run() if data is None else data).encode())

    def record(self, folder, mode="initial", state="finished", code=0, stop="2.5u"):
        d = {"output": self.path(folder), "state": state, "steps": [{"returncode": code}]}
        if stop:
            d["tran_stop"] = stop
        self.write("emirtool_runs/xa/mycell/%s/run.json" % mode, json.dumps(d).encode())


class Files(Waves):
    def test_find(self):
        for k, name in enumerate(("xa.out", "xa.out.1", "xb.out", "xa.log", "xa.fsdb", "xa.out.gz")):
            path = self.write("out/" + name, b"12345")
            os.utime(path, (100 + k // 2, 100 + k // 2))
        os.mkdir(self.path("out", "dir.out"))
        found = V.find(self.path("out"))
        self.assertEqual([os.path.basename(f.path) for f in found], ["xa.out.gz", "xb.out", "xa.out", "xa.out.1"])
        self.assertEqual((found[0].size, V.find(self.path("CDLOUT"))), (5, []))
        with self.assertRaisesRegex(FlowError, "cannot be read"):
            V.find(self.path("none"))

    def test_last_run(self):
        self.s.run.output = "{mode}/{cell}/{run}"
        with self.assertRaisesRegex(FlowError, "no run folder"):
            V.last_files(self.s)
        os.makedirs(self.path("emir/mycell/run002"))
        self.s.run.mode = "emir"
        self.assertEqual(V.last_files(self.s), (self.path("emir/mycell/run002"), []))
        self.out(name="initial/mycell/run001/xa.out")
        folder, files = V.last_files(self.s)                           # the run with the waveforms is the initial one
        self.assertEqual((folder, len(files)), (self.path("initial/mycell/run001"), 1))
        self.out(name="emir/mycell/run002/xa.out")
        self.assertEqual(V.last_files(self.s)[0], self.path("emir/mycell/run002"))

    def test_facts(self):
        self.assertEqual(V.run_facts(self.s, self.path("out")), ("2.5u", "the setup", ""))
        self.record("out", stop="5u")
        self.assertEqual(V.run_facts(self.s, self.path("out")), ("5u", "the run", ""))
        self.assertEqual(V.run_facts(self.s, self.path("other")), ("2.5u", "the setup", ""))
        self.record("out", "emir", stop=None)
        os.unlink(self.path("emirtool_runs/xa/mycell/initial/run.json"))
        self.assertEqual(V.run_facts(self.s, self.path("out"))[:2], ("2.5u", "the setup"))      # a record of 0.14.0
        self.record("out", state="running", code=None)
        self.assertEqual(V.run_facts(self.s, self.path("out"))[2], "the run has not ended")
        self.record("out", code=3)
        self.assertIn("did not end with the exit code 0", V.run_facts(self.s, self.path("out"))[2])
        self.write("emirtool_runs/xa/mycell/initial/run.json", b"[]")
        self.assertEqual(V.run_facts(self.s, self.path("out"))[2], "")

    def test_supply_signals(self):
        S = W.Signal
        signals = [S("v(VDD)", 1, "v"), S("ISUB(xi0.vdd)", 2, "i"), S("i(VVDD)", 3, "i"), S("i(vvddx)", 4, "i"),
                   S("i(vvss)", 5, "i"), S("i(vvdd)", 6, "v"), S("v(vss)", 7, "v"), S("isub(xi1.vdd)", 8, "i")]
        self.assertEqual([s.index for s in V.supply_currents(self.s, signals)], [5, 3, 2])
        self.assertEqual(V.references(self.s, signals), [(signals[0], 0.9)])
        self.assertEqual(V.supply_currents(self.s, []), [])

    def test_wildcards(self):
        signals = [W.Signal(n, k, "v") for k, n in enumerate(("v(a)", "v(ab)", "i(VDD)", "v(b[1])", "x.y"))]

        def names(pattern):
            return [s.name for s in V.matching(signals, pattern)]
        self.assertEqual(names(""), [s.name for s in signals])
        self.assertEqual(names("A"), ["v(a)", "v(ab)"])
        self.assertEqual(names("v(?)"), ["v(a)"])
        self.assertEqual(names("*vdd*"), ["i(VDD)"])
        self.assertEqual((names("v(b[1])"), names("*[1]*"), names("x?y"), names("v*b")), (
            ["v(b[1])"], ["v(b[1])"], ["x.y"], []))


class Units(unittest.TestCase):
    def test_time_unit(self):
        from decimal import Decimal
        stop = Decimal("2.5e-6")
        for last, fit in ((2500, ["ns"]), (2.5, ["us"]), (2.5e-6, ["s"]), (2.5e6, ["ps"]), (2500 * 1.0099, ["ns"]),
                          (2500 * 1.011, []), (1250, []), (0, [])):
            self.assertEqual(V.time_units(last, stop), fit, last)
        self.assertEqual(V.time_units(2500, None), [])
        self.assertEqual(V.time_units(2500, stop, (("a", -9), ("b", -9.001))), ["a", "b"])       # two fit

    def test_time_text(self):
        from decimal import Decimal
        for text, want in (("0", "0"), ("0.0000012500", "1.25u"), ("1e-9", "1n"), ("0.0000009994", "999.4n"),
                           ("2.5", "2.5"), ("0.02", "20m"), ("1e-16", "0.1f"), ("1.2e-6", "1.2u"), ("0.0001", "100u")):
            self.assertEqual(V.time_text(Decimal(text)), want)
            self.assertEqual(V.core.spice_number(want), Decimal(text))


@unittest.skipIf(W.np is None, "no numpy")
class Judge(Waves):
    def load(self, path=None, indices=(4,), **kw):
        return V.load(self.s, path or self.out(), indices, **kw)

    def states(self, data):
        return dict((c.name, c.state) for c in data.units.checks)

    def test_all_confirmed(self):
        d = self.load()
        self.assertEqual((d.units.time, d.units.time_name, d.units.volt, d.units.volt_name), (1e-9, "ns", 1.0, "V"))
        self.assertEqual(set(self.states(d).values()), {"PASS"})
        self.assertEqual(sorted(d.waves.curves), [2, 4])               # v(vdd) is read for the check of the voltage
        t, v = d.waves.curves[4].peak(0, 2500)
        self.assertEqual((round(t, 9), round(v, 9)), (1700, -0.14))

    def test_other_units(self):
        path = self.out(F.supply_run(volt=1e-3))                       # the values are in mV
        d = self.load(path)
        self.assertEqual((d.units.volt_name, d.units.volt), ("mV", 1e-3))
        self.s.run.supplies[1][1] = "0.8"
        d = self.load(path)
        self.assertEqual((d.units.volt, d.units.volt_name, self.states(d)["waves.voltage"]), (
            None, "unit not confirmed", "FAIL"))
        self.s.run.supplies[1][1] = "x"
        self.assertEqual(self.states(self.load(path))["waves.voltage"], "SKIP")

    def test_not_complete(self):
        """No unit, although the last time would fit one."""
        path = self.out()
        for state, code in (("running", None), ("finished", 1)):
            self.record("out", state=state, code=code)
            d = self.load(path)
            self.assertEqual((d.units.time, self.states(d)["waves.complete"], self.states(d)["waves.stop"]), (
                None, "FAIL", "FAIL"))
        self.record("out")
        self.assertEqual(self.load(path).units.time_name, "ns")
        d = self.load(self.out(F.supply_run() + "2500001"))
        self.assertEqual((d.waves.partial, d.units.time, d.units.time_name), (True, None, "units of the file"))

    def test_no_unit_fits(self):
        d = self.load(self.out(F.supply_run(1200)))
        self.assertEqual((d.units.time, self.states(d)["waves.complete"], self.states(d)["waves.stop"]), (
            None, "PASS", "FAIL"))
        with self.assertRaisesRegex(FlowError, "the time unit of the file is not confirmed: FAIL waves.stop"):
            V.window_row(self.s, d, 100, 200)

    def test_curves_are_used_again(self):
        path = self.out()
        first = self.load(path)
        second = V.load(self.s, path, [4, 5], old=first)
        self.assertIs(second.waves.curves[4], first.waves.curves[4])
        self.assertEqual(sorted(second.waves.curves), [2, 4, 5])
        self.assertEqual(sorted(V.load(self.s, path, [5], old=second).waves.curves), [2, 5])
        third = V.load(self.s, self.out(F.supply_run() + "\n"), [4], old=second)
        self.assertIsNot(third.waves.curves[4], first.waves.curves[4])      # the file is another one

    def test_window_row(self):
        d, run = self.load(), self.s.run
        self.assertEqual(V.window_row(self.s, d, 640.004, 560), (["560n", "640n"], []))
        self.assertEqual(V.window_row(self.s, d, 1234.5678, 1244.5678)[0], ["1.23457u", "1.24457u"])
        self.assertEqual(V.window_row(self.s, d, 0, 2500)[0], ["0", "2.5u"])
        run.windows = [["500n", "600n"], ["560n", "640n"]]
        with self.assertRaisesRegex(FlowError, "560n 640n is there already, as row 2"):
            V.window_row(self.s, d, 560, 640)
        row, warnings = V.window_row(self.s, d, 520, 700)
        self.assertEqual((row, warnings), (["520n", "700n"], ["row 3 starts before the end of an earlier one"]))
        self.assertEqual(len(run.windows), 2)                          # the table is the window's business
        with self.assertRaisesRegex(FlowError, "both cursors"):
            V.window_row(self.s, d, 700, 700)
        run.tran_stop = "2u"
        with self.assertRaisesRegex(FlowError, "1.9u 2.1u ends after the stop time of the setup, 2u"):
            V.window_row(self.s, d, 1900, 2100)

    def test_row_outside_the_run(self):
        """The record of the run counts too, when the setup was changed since."""
        self.record("out")
        d = self.load()
        self.s.run.tran_stop = "9u"
        d.facts = d.facts._replace(stop="1u")
        with self.assertRaisesRegex(FlowError, "ends after the stop time of the run, 1u"):
            V.window_row(self.s, d, 900, 1100)


@unittest.skipIf(W.np is None, "no numpy")
class Check(Waves):
    def emir(self, *args):
        self.s.save()
        p = subprocess.run(EMIR + list(args), cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        self.assertEqual(p.stderr, "")
        return p.returncode, p.stdout.splitlines()

    def test_pass(self):
        self.record("out")
        path = self.out()
        rc, out = self.emir("--waves", path)
        self.assertEqual((rc, out[-1]), (0, "WAVES PASS: 3 voltages and 3 currents, 501 times, time in ns"), out)
        for line in ("waveform file: " + path,
                     "PASS waves.times got 501, each larger than the one before expected two or more",
                     "PASS waves.stop got last time 2500 in units of the file, ns fits expected the stop time of the "
                     "run, 2.5u, in one unit within 1 %",
                     "PASS waves.voltage got V fits expected v(vdd) = 0.9 V in one of V, mV, uV within 1 %",
                     "PASS waves.supply got i(vvss), i(vvdd), isub(xi0.vdd) expected currents of the supplies of the "
                     "setup", "  largest |i(vvdd)|: 0.14, with its sign -0.14 (unit not confirmed) at 1.7us"):
            self.assertIn(line, out)
        self.assertEqual([x for x in out if x.startswith(("FAIL", "SKIP"))], [])

    def test_folder_and_last_run(self):
        os.utime(self.out("nonsense\n", "initial/mycell/run001/xa.out.1"), (5, 5))
        self.out(name="initial/mycell/run001/xa.out")
        self.s.run.output = "{mode}/{cell}/{run}"
        for args in (["--waves"], ["--waves", "initial/mycell/run001"], ["emirtool.json", "--waves"]):
            rc, out = self.emir(*args)
            self.assertEqual((rc, out[-1][:10]), (0, "WAVES PASS"), out)
            self.assertIn("checked: the newest one; the parts of a split file are not put together", out)

    def test_fail(self):
        for data, text in ((F.supply_run(1200), "FAIL waves.stop got last time 1200"),
                           (F.supply_run() + "9", "FAIL waves.complete got the last line has no end"),
                           (F.supply_run(volt=0.7), "FAIL waves.voltage got 1.28571 in units of the file, no unit fits"),
                           ("TIME v(a)\n0 1\n", "line 1: a line that is not known"),
                           (F.supply_run() + "x\n", "neither a time nor an index")):
            rc, out = self.emir("--waves", self.out(data))
            self.assertEqual((rc, out[-1][:12], text in out[-1]), (1, "WAVES FAIL: ", True), out[-1])
            self.assertTrue([x for x in out if x.startswith("FAIL ")])
        os.mkdir(self.path("empty"))
        for path, text in (("empty", "no waveform file (*.out*) in"), ("none.out", "cannot be read")):
            rc, out = self.emir("--waves", path)
            self.assertEqual((rc, text in out[-1]), (1, True), out)
        self.assertIn("no run folder", self.emir("--waves")[1][-1])

    def test_not_checked(self):
        """Without the supply voltage in the file the check says so."""
        rc, out = self.emir("--waves", self.out(F.supply_run().replace("v(vdd)", "v(other)")))
        self.assertEqual((rc, out[-1][-33:]), (0, "in ns; not checked: waves.voltage"), out)


class WithoutNumpy(Waves):
    def test_no_numpy(self):
        """Describe file, the signals and the deck line work; --waves says what is missing."""
        path = self.out()
        self.s.run.wave_text = True
        self.s.save()
        code = "import emirtool.cli as C\nsys.exit(C.main(sys.argv[1:]))"
        want = "numpy, which cannot be imported in Python %d.%d.%d (ImportError: blocked: numpy)" % sys.version_info[:3]
        for args, rc, text in ((["--describe", path], 0, "keyword .index"), (["--unchecked"], 0, "layout of the text"),
                               (["--waves", path], 1, "WAVES FAIL: the waveforms need " + want),
                               (["--print-run"], None, LINE)):
            got = python(["numpy", "PyQt5"], code, *args, cwd=self.d)
            self.assertEqual((got[2], text in got[1]), ("", True), got)
            if rc is not None:
                self.assertEqual(got[0], rc)
        got = python(["numpy"], "from emirtool.wavefile import header\nprint(len(header(sys.argv[1]).signals))", path)
        self.assertEqual(got, (0, "6\n", ""))


# ======================================================================== Describe file
class Describe(WorkDir):
    SECRETS = ("secretnet", "topsecret", "837465", "0.4711", "xSecret")

    def shape(self, data, name="secretnet.out"):
        out = waveshape.describe(self.write(name, data if isinstance(data, bytes) else data.encode()))
        for line in out:
            for word in self.SECRETS + (self.d, os.path.basename(self.d)):
                self.assertNotIn(word.lower(), line.lower())
        return out

    def test_expected_layout(self):
        data = F.text([("v(secretnet)", 1, "v"), ("i(topsecret)", 2, "i")],
                      [(0, [(1, 837465), (2, -837465)]), (837465, [(1, 0.4711)])])
        want = ["content: text, ASCII", "lines looked at: 11, all of the file", "1 x comment (;)",
                "1 x keyword .time_resolution + 1 number", "1 x keyword .voltage_resolution + 1 number",
                "1 x keyword .current_resolution + 1 number", "2 x keyword .index + text + integer + letter",
                "1 x 1 number", "2 x 2 numbers", "1 x 1 number", "1 x 2 numbers", "constants of the format:",
                "  .time_resolution 0.001", "  .voltage_resolution 0.000001", "  .current_resolution 0.000001"]
        self.assertEqual(self.shape(data)[2:], want)
        self.assertEqual(self.shape(gzip.compress(data.encode()))[2:], want)
        self.assertIn("packed (gzip)", self.shape(gzip.compress(data.encode()))[1])

    def test_other_layouts(self):
        out = self.shape("#HEADER secretnet\n.subckt topsecret 5\nTIME v(secretnet) i(xSecret)\n0.4711 837465 1e-9\n"
                         "0.4711 837465 2ns\n.probe\n\n.top.secretnet 837465\n.Secretnet 1\nv = 0.4711\n// xSecret\n")
        self.assertEqual(out[4:], [
            "1 x comment (#)", "1 x keyword .subckt + text + integer", "1 x 3 x text", "1 x 3 numbers",
            "1 x number + integer + number with letters", "1 x keyword .probe", "1 x empty line",
            "2 x text + integer", "1 x letter + text + number", "1 x comment (//)"])

    def test_what_is_shown_in_full(self):
        """A keyword line with one number, and the keyword of any other: the first line of the text says so."""
        path = self.write("a.out", b".secretnet 424242\n.othernet topsecret 837465\n.thirdnet 1 2\nxSecret 0.4711\n")
        out = waveshape.describe(path)
        self.assertEqual(out[0], "Shape of the file. Shown in full: keyword lines with one number (.word 0.001); of other "
                                 "keyword lines the keyword. Nothing else of the text, only kinds of words and counts. "
                                 "Read it before you pass it on: a name that looks like a keyword is shown too.")
        self.assertEqual(out[4:], ["1 x keyword .secretnet + 1 number", "1 x keyword .othernet + text + integer",
                                   "1 x keyword .thirdnet + 2 x integer", "1 x text + number", "constants of the format:",
                                   "  .secretnet 424242"])

    def test_many_runs(self):
        out = self.shape("837465\n1 837465\n" * 1500)
        self.assertIn("lines looked at: 2000 (the first ones)", out)
        self.assertEqual(out[-3:], ["... 1940 more runs; all lines by shape:", "  1000 x 1 number", "  1000 x 2 numbers"])

    def test_any_content(self):
        for data, text in ((b"", "content: none"), (b"\x00\x01secretnet" * 90, "content: binary"),
                           (bytes(range(256)) * 9, "content: binary"), ("µ secretnet\n".encode(), "not ASCII"),
                           (gzip.compress(b"secretnet 837465\n" * 9000)[:-9], "content: text"),
                           (b"\x1f\x8bsecretnet", "content: none; the packed data cannot be read further"),
                           (b"topsecret" * 20000, "3 x text"), (b"5 6\r\n7 8\r\n", "with CR LF at the end: 2")):
            self.assertIn(text, "\n".join(self.shape(data)))
        with self.assertRaisesRegex(FlowError, "the file cannot be read"):
            waveshape.describe(self.path("none"))

    def test_command_line(self):
        path = self.write("a.out", F.supply_run(200).encode())
        p = subprocess.run(EMIR + ["--describe", path], cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        self.assertEqual((p.returncode, p.stderr, p.stdout.splitlines()), (0, "", waveshape.describe(path)))
        p = subprocess.run(EMIR + ["--describe", "none"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout, bool(re.match("error: the file cannot be read", p.stderr))),
                         (1, "", True))


if __name__ == "__main__":
    unittest.main()
