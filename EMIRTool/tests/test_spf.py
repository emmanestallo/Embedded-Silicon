"""The power SPF file: the pattern of its field, the rule for several matches, the judge of the LPE step and the readers
of the file. Folder and name of the file are the engineer's statement of 2026-12-23; the stub follows it."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import WorkDir  # noqa: E402
from test_layout import OUT_FOLDERS, Area  # noqa: E402

from emirtool import core, xarun  # noqa: E402
from emirtool import deck as D  # noqa: E402
from emirtool import extract as E  # noqa: E402
from emirtool import prep as P  # noqa: E402

THREE = ["cdl", "gds", "lpe"]
EXACT = "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf"     # the default
WIDE = "LPE_RUNS/{cell}_{date}/*.pwr.spf"
DEFINITION = b".SUBCKT mycell %s VDD VSS\n.ENDS\n"


def spf(date="20261223", corner="rcbest", temp="125"):
    return "LPE_RUNS/mycell_%s/mycell_%s_%sC.pwr.spf" % (date, corner, temp)


class SpfArea(Area):
    def old(self, name, age, pins=b"A B"):
        """A result in the verification folder, modified `age` seconds before 2026-12-01."""
        path = self.put("verification/" + name, DEFINITION % pins)
        os.utime(path, (1796083200 - age,) * 2)
        return path

    def date(self, text):
        os.environ.update(FAKE_XCALIBRE_LPE_DATE=text, _EMIRTOOL_DATE=text)      # restored by the patch of WorkDir

    def lpe(self):
        return dict((c.name, (c.state, c.got)) for c in self.results[-1].checks)

    def warnings(self, found):
        return [w.text for w in found[1] if w.field == "spf_file"]


class Pattern(SpfArea):
    def test_date(self):
        """Eight digits, and not the folder of a cell whose name starts with the same letters."""
        for name in ("mycell_20261223", "mycell_core_20261223", "mycell_2026122", "mycell_202612230", "mycell_2026122x",
                     "mycell_20261223_1", "mycell", "xmycell_20261223"):
            self.put("verification/LPE_RUNS/%s/a.spf" % name, b"x")
        self.s.extraction.spf_file = "LPE_RUNS/{cell}_{date}/*.spf"
        self.assertEqual([os.path.relpath(p, self.verif) for p in E.spf_files(self.s.extraction)],
                         ["LPE_RUNS/mycell_20261223/a.spf"])

    def test_placeholders_of_this_field_only(self):
        ex = self.s.extraction
        ex.mode = "a[b]*"
        ex.spf_file = "{cell}{lib}{date}{corner}{temp}{mode}"
        self.assertEqual(E.spf_pattern(ex), "mycellmylib" + "[0-9]" * 8 + "rcbest125a[[]b][*]")
        self.assertEqual(E.spf_text(ex), "mycellmylib<yyyymmdd>rcbest125a[b]*")
        for name in ("date", "corner", "temp", "mode"):
            for field in ("cdl_file", "cfg_file"):
                old = getattr(ex, field)
                setattr(ex, field, "CDLOUT/{%s}" % name)
                self.assertEqual([p.text for p in P.validate(self.s, ["lpe"])[0] if p.field == field],
                                 ["%s: unknown placeholder '{%s}' (allowed: {cell}, {lib})" % (field, name)])
                setattr(ex, field, old)
        ex.spf_file = "{day}.spf"
        self.assertEqual([p.text for p in P.validate(self.s, THREE)[0]],
                         ["spf_file: unknown placeholder '{day}' (allowed: {cell}, {lib}, {corner}, {temp}, {mode}, "
                          "{date})"])
        with self.assertRaisesRegex(core.FlowError, "^spf_file: unknown placeholder '{day}'"):
            P.step_command(self.s, "subckt")

    def test_temperature_in_the_name(self):
        ex = self.s.extraction
        self.assertEqual(ex.spf_file, EXACT)
        for temp, name in (("125", "125C"), ("-40", "m40C"), ("0", "0C"), ("27.5", "27.5C"), ("1e2", "1e2C"),
                           ("-4.5", "-4.5C")):
            ex.temp = temp
            self.assertTrue(E.spf_pattern(ex).endswith("/mycell_rcbest_%s.pwr.spf" % name), (temp, E.spf_pattern(ex)))
            for found in (P.validate(self.s, THREE), P.validate(self.s, ["subckt"]), xarun.validate(self.s)):
                texts = [w.text for w in found[1] if w.field == "temp"]
                self.assertEqual(texts, [] if temp in ("125", "-40", "0") else [
                    "temp is no whole number: how %r is spelled in the name of the power SPF file is not known, {temp} "
                    "in spf_file is used as typed" % temp])
        ex.spf_file = WIDE
        self.assertEqual([w.field for w in P.validate(self.s, THREE)[1] if w.field == "temp"], [])

    def test_corner_values(self):
        ex = self.s.extraction
        for corner in ("rcbest", "rcworst", "typical"):
            ex.corner = corner
            self.assertEqual([w.text for w in P.validate(self.s, THREE)[1] if w.field == "corner"], [])
        ex.corner = "slow"
        problems, warnings = P.validate(self.s, THREE)
        self.assertEqual((problems, [w.text for w in warnings if w.field == "corner"]),
                         ([], ["corner: 'slow' is none of the known values rcbest, rcworst, typical"]))

    def test_folder_that_the_wrapper_makes(self):
        """No warning about the missing run folder, and a date in the file name only is no error."""
        self.assertEqual(self.warnings(P.validate(self.s, THREE)), [])
        self.s.extraction.spf_file = "spf/{cell}_{date}.spf"
        self.assertEqual(len(self.warnings(P.validate(self.s, THREE))), 1)
        self.assertIn("the folder %s does not exist" % os.path.join(self.verif, "spf"),
                      self.warnings(P.validate(self.s, THREE))[0])


class Rule(SpfArea):
    def state(self, step="lpe"):
        return next((os.path.relpath(f.path, self.verif), f.state) for f in P.step_files(self.s, step)
                    if f.field == "spf_file")

    def test_no_file(self):
        self.assertEqual(self.state(), ("LPE_RUNS/mycell_<yyyymmdd>/mycell_rcbest_125C.pwr.spf", "not there yet"))
        self.assertIn("no file matches LPE_RUNS/mycell_<yyyymmdd>/mycell_rcbest_125C.pwr.spf; run the step Parasitic "
                      "extraction, whose config file must hold TARGET_PWRA: YES; step lpe is not selected",
                      "\n".join(p.text for p in P.validate(self.s, ["subckt"])[0]))
        self.assertTrue(D.spf_file(self.s).endswith(
            "/verification/LPE_RUNS/mycell_<yyyymmdd>/mycell_rcbest_125C.pwr.spf"))

    def test_one_and_two_dates(self):
        self.old(spf("20261130"), 100)
        self.assertRegex(self.state()[1], r"^exists, modified \d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.old(spf("20261201"), 0)
        self.old(spf("20261202"), 200)                        # the time of the file counts, not the name of the folder
        for step in ("lpe", "subckt"):
            name, state = self.state(step)
            self.assertEqual(name, spf("20261201"))
            self.assertTrue(state.endswith("; 2 more in other folders"), state)
        for steps in (THREE, ["subckt"]):
            self.assertEqual(self.warnings(P.validate(self.s, steps)), [])
        self.assertEqual(self.warnings(xarun.validate(self.s)), [])

    def test_two_corners_in_one_folder(self):
        self.s.extraction.spf_file = WIDE
        self.old(spf(corner="rcbest"), 100)
        self.old(spf(corner="rcworst"), 0)
        self.old(spf("20261130"), 200)
        for found in (P.validate(self.s, THREE), P.validate(self.s, ["subckt"]), xarun.validate(self.s)):
            text = self.warnings(found)[0]                    # with the step lpe also that its file is not known
            self.assertRegex(text, r"^spf_file: 2 files match in one folder, the newest is used: %s, modified \S+ \S+; "
                             r"not used: %s\. The placeholders \{corner\}, \{temp\}, \{mode\} in the field Power SPF "
                             r"file make the pattern exact$" % (spf(corner="rcworst"), spf(corner="rcbest")))
        self.s.extraction.spf_file = EXACT                    # the corner of the form, although it is the older file
        self.assertEqual(self.state()[0], spf(corner="rcbest"))
        for found in (P.validate(self.s, THREE), P.validate(self.s, ["subckt"]), xarun.validate(self.s)):
            self.assertEqual(self.warnings(found), [])
        self.old(spf(corner="typical"), -100)
        for corner in ("rcworst", "rcbest", "typical"):
            self.s.extraction.corner = corner
            self.assertEqual(self.state()[0], spf(corner=corner))
            self.assertEqual(self.warnings(xarun.validate(self.s)), [])

    def test_spf_without_the_config_file(self):
        """<cell>_<corner>_<temp>C.spf of a run without -cfg lies in the same folder and is never the power SPF."""
        self.old(spf().replace(".pwr.spf", ".spf"), -100)
        self.assertEqual(self.state()[1], "not there yet")
        self.old(spf(), 0)
        for pattern in (EXACT, WIDE):
            self.s.extraction.spf_file = pattern
            self.assertEqual(self.state()[0], spf())
            self.assertEqual(self.warnings(xarun.validate(self.s)), [])

    def test_same_time(self):
        for name in ("20261129", "20261201", "20261130"):
            self.old(spf(name), 0)
        self.assertEqual(self.state()[0], spf("20261201"))

    def test_against_a_plain_search(self):
        """newest() on random sets of files against sorting by (time, path)."""
        rnd = random.Random(1)
        self.assertIsNone(core.newest({}))
        for _ in range(300):
            found = dict(("/%s/%s" % (rnd.choice("abc"), rnd.choice("abcdef")), (rnd.randrange(3), 1, 1, 1))
                         for _ in range(rnd.randint(1, 8)))
            got = core.newest(found)
            order = sorted((sig[0], p) for p, sig in found.items())
            self.assertEqual(got.path, order[-1][1])
            rest = sorted(p for _, p in order[:-1])
            self.assertEqual(sorted(got.beside + got.elsewhere), rest)
            self.assertEqual(got.beside, [p for p in rest if p[:2] == got.path[:2]])


class JudgeLpe(SpfArea):
    def test_first_and_second_run_of_a_day(self):
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        first = self.lpe()
        self.assertRegex(first["lpe.output"][1], r"^%s, 58 bytes, modified \S+ \S+$" % spf())
        self.assertEqual(first["lpe.fresh"], ("PASS", "1 new or rewritten"))
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertEqual(self.lpe()["lpe.fresh"], ("PASS", "1 new or rewritten"))

    def test_later_day(self):
        self.old(spf("20261130"), 0)
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertIn(spf("20261223") + ", 58 bytes", self.lpe()["lpe.output"][1])
        self.assertEqual(self.lpe()["lpe.fresh"], ("PASS", "1 new or rewritten, 1 unchanged of earlier runs"))

    def test_other_corner_in_the_same_folder(self):
        self.old(spf(corner="rcworst"), 0)
        for pattern, text in ((WIDE, "1 new or rewritten, 1 unchanged of earlier runs"),
                              (EXACT, "1 new or rewritten")):
            self.s.extraction.spf_file = pattern
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
            self.assertIn(spf(), self.lpe()["lpe.output"][1])
            self.assertEqual(self.lpe()["lpe.fresh"], ("PASS", text))

    def test_nothing_written(self):
        os.environ["FAKE_XCALIBRE"] = "no-output-lpe"
        self.assertIn("PREP FAIL: lpe failed: lpe.output got no file matching LPE_RUNS/mycell_<yyyymmdd>/"
                      "mycell_rcbest_125C.pwr.spf",
                      self.go(THREE))
        self.old(spf("20261130"), 0)
        self.assertIn("PREP FAIL: lpe failed: lpe.fresh got unchanged: %s (" % spf("20261130"), self.go(THREE))
        self.assertEqual(self.lpe()["lpe.output"], ("SKIP", "no new file"))

    def test_empty_result(self):
        self.old(spf("20261130"), 0)
        os.environ["FAKE_XCALIBRE"] = "empty-lpe"
        self.assertIn("PREP FAIL: lpe failed: lpe.output got empty: %s expected" % spf(), self.go(THREE))

    def test_older_file_that_would_be_read(self):
        """The step wrote its file, but the rule still picks one of an earlier run: a stale result must not pass."""
        self.old(spf("20261130"), -10 ** 9)
        self.assertIn("lpe.fresh got 1 new or rewritten, but %s is modified later" % spf("20261130"), self.go(THREE))

    def test_temperatures_and_corners_of_one_day(self):
        """The step finds its own file among the others of the folder."""
        ex = self.s.extraction
        for corner, temp, name in (("rcbest", "125", "125"), ("rcbest", "-40", "m40"), ("rcworst", "0", "0")):
            ex.corner, ex.temp = corner, temp
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
            self.assertTrue(self.lpe()["lpe.output"][1].startswith(spf(corner=corner, temp=name) + ","))
            self.assertEqual(self.lpe()["lpe.fresh"], ("PASS", "1 new or rewritten"))
        self.assertEqual(sorted(os.listdir(os.path.join(self.verif, "LPE_RUNS", "mycell_20261223"))), [
            "mycell_rcbest_125C.pwr.spf", "mycell_rcbest_m40C.pwr.spf", "mycell_rcworst_0C.pwr.spf"])


class Readers(SpfArea):
    def test_the_file_of_the_later_day(self):
        """Step subckt, --print, --print-run, the deck and the run take the new file as soon as it is there."""
        self.by_hand()
        self.s.save()
        steps = ["--steps", "cdl,gds,lpe,subckt"]
        line = "power SPF file: " + os.path.join(self.verif, "%s") + " (exists, modified "
        rc, out = self.emir_py("--print", *steps)
        self.assertIn("power SPF file: spf_file: no file matches LPE_RUNS/mycell_<yyyymmdd>/"
                      "mycell_rcbest_125C.pwr.spf; run the step Parasitic extraction, whose config file must "
                      "hold TARGET_PWRA: YES", out)
        os.environ["FAKE_XCALIBRE"] = "swap-pins"             # the older file has another pin order
        self.date("20261201")
        rc, out = self.emir_py("--prep", *steps)
        self.assertIn("PREP FAIL: subckt failed: subckt.pins", out[-1])
        os.environ["FAKE_XCALIBRE"] = ""
        self.date("20261223")
        rc, out = self.emir_py("--prep", *steps + ["--force", "--overwrite"])
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 4 of 4 steps ok"), out)
        self.assertIn("PASS subckt.spf got mycell, 4 pins in verification/%s, modified " % spf(), "\n".join(out))
        log = self.read("workareas/me/emirtool_runs/prep/mycell/subckt.console.log").decode()
        self.assertIn(line % spf(), log)
        rc, out = self.emir_py("--prep", "--steps", "sig,vec")
        for args in (["--print"] + steps, ["--print-run"], ["--run"]):
            rc, out = self.emir_py(*args)
            self.assertEqual(rc, 0, out)
            shown = [x for x in out if x.startswith("power SPF file: ")]
            self.assertEqual(len(shown), 1, out)
            self.assertTrue(shown[0].startswith(line % spf()), shown)
            self.assertTrue(shown[0].endswith("; 1 more in other folders)"), shown)
        deck = self.read("workareas/me/emir_mycell/mycell_%s.sp" % self.s.run.mode).decode()
        self.assertIn("../verification/%s" % spf(), deck)
        self.assertNotIn("mycell_20261201", deck)

    def test_two_runs_in_the_work_area(self):
        """The three steps twice, on two dates; EMIRTool makes no folder in the verification folder."""
        self.s.save()
        for date in ("20261223", "20261224"):
            self.date(date)
            rc, out = self.emir_py("--prep", "--overwrite", "--steps", ",".join(THREE))
            self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
            self.assertFalse([x for x in out if x.startswith("warning: spf_file")])
        self.assertEqual(self.dirs(), sorted(["LPE_RUNS", "LPE_RUNS/mycell_20261223", "LPE_RUNS/mycell_20261224"]
                                             + list(OUT_FOLDERS)))
        self.assertIn("PASS lpe.fresh got 1 new or rewritten, 1 unchanged of earlier runs expected written by this "
                      "step", out)


class ByHand(WorkDir):
    def test_warning_of_the_step(self):
        from emirtool import subckt
        self.write("c.cdl", DEFINITION % b"A B")
        for name, t in (("a.spf", 2), ("b.spf", 1)):
            os.utime(self.write(name, DEFINITION % b"A B"), (t, t))
        checks, notes = subckt.make("mycell", "c.cdl", "*.spf", "XI0", "I0", base=self.d)
        self.assertEqual([c.state for c in checks], ["PASS"] * 4)
        self.assertTrue(checks[1].got.endswith(", the newest of 2 matches in its folder"), checks[1].got)
        self.assertTrue(notes[0].startswith("power SPF file: %s (exists, modified " % self.path("a.spf")))
        self.assertIn("warning: power SPF file: 2 files match in one folder, the newest is used: a.spf", notes[1])


del Area                                                      # its own tests run in test_layout.py

if __name__ == "__main__":
    unittest.main()
