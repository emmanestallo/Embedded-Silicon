"""The switch of the config file, Extraction.target_pwra. Off, which is the default, the extraction runs without the
config file and writes the SPF file; on, the config file is passed and the result is the power SPF file (engineer's
statements of 2026-12-23; the stub follows them). Where the file lies and that the tool leaves it alone is in
test_cfg_place.py."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import CFG  # noqa: E402
from test_layout import SPF, Area  # noqa: E402

from emirtool import extract as E  # noqa: E402
from emirtool import prep as P  # noqa: E402
from emirtool import runner as R  # noqa: E402
from emirtool import xarun  # noqa: E402
from emirtool import xcalibre as X  # noqa: E402
from emirtool.setup import Extraction, Setup  # noqa: E402

THREE = ["cdl", "gds", "lpe"]
PLAIN = SPF.replace(".pwr.spf", ".spf")
MINE = b"X_MINE: 1\n"
SWITCH_ON = 'check "Give the config file (power SPF file)" in the step Parasitic extraction (--target-pwra yes)'
OFF = "config file: not passed, the switch is off (--target-pwra no); text emir.cfg; path %s; not written by EMIRTool"


class Base(Area):
    """The setup of the flow with the switch as in a new setup; only the extraction is selected."""

    def setUp(self):
        super(Base, self).setUp()
        self.ex = self.s.extraction
        self.ex.target_pwra = Extraction().target_pwra
        for step in P.INTERNAL + ("vec",):
            P.set_step(self.s, step, False)

    def verif_files(self):
        return sorted(f[len("verification/"):] for f in self.files() if f.startswith("verification/"))

    def lpe(self):
        return [(c.name, c.state) for c in self.results[-1].checks]

    def texts(self, field, found):
        return [i.text for i in found if i.field == field]


class Off(Base):
    def test_default(self):
        """No -cfg, the config file at the top is not used, the SPF file is checked."""
        self.assertFalse(Extraction().target_pwra)
        self.s.save()
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertNotIn("-cfg", self.trace()[-1]["argv"])
        self.assertEqual(self.verif_files(), sorted(["CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds", PLAIN]))
        self.assertEqual([x.split(" got ")[0] for x in out if " lpe." in x],
                         ["PASS lpe.exit", "PASS lpe.output", "PASS lpe.fresh"])
        self.assertIn("PASS lpe.output got %s, 58 bytes" % PLAIN, "\n".join(out))
        self.assertIsNone(json.loads(self.read("workareas/me/emirtool_runs/prep/mycell/run.json"))["cfg"])

    def test_print(self):
        self.s.save()
        rc, out = self.emir_py("--print")
        self.assertEqual(rc, 0)
        self.assertTrue([x for x in out if x.startswith("lpe (in ")][0].endswith("-temp 125 -inc lvs_vconn"), out)
        self.assertEqual([x for x in out if x.startswith("cfg file")], [])
        self.assertEqual([x for x in out if x.startswith("config file")], [OFF % os.path.join(self.area, "emir.cfg")])
        self.assertEqual(len([x for x in out if x.startswith("SPF file: spf_plain_file: no file matches")]), 1)
        self.assertFalse([x for x in out if x.startswith("power SPF file")])

    def test_the_field_is_not_looked_at(self):
        """No problem and no warning, even when the file or its folder is not there or the name could not be used."""
        self.put("verification/emir.cfg", MINE)
        for name in ("emir.cfg", "none.cfg", "no/such/folder/emir.cfg", "verification", "{day}.cfg", ""):
            self.ex.cfg_file = name
            problems, warnings = P.validate(self.s, THREE)
            self.assertEqual((problems, [w for w in warnings if w.field != "workdir"]), ([], []), name)
            self.assertEqual(P.confirmations(self.s, THREE), [], name)
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
            self.assertTrue(E.cfg_use(self.ex).startswith("not passed, the switch is off"), name)
        os.environ["FAKE_XCALIBRE"] = "edit-cfg"              # somebody edits it during the run
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertEqual(self.read("workareas/me/verification/emir.cfg"), MINE)

    def test_result_field(self):
        """Same placeholders and rules as the power SPF field."""
        self.ex.corner, self.ex.temp = "rcworst", "-40"
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertIn("LPE_RUNS/mycell_20261223/mycell_rcworst_m40C.spf", self.verif_files())
        self.ex.temp = "27.5"
        self.assertIn("in the name of the SPF file is not known, {temp} in spf_plain_file is used as typed",
                      self.texts("temp", P.validate(self.s, THREE)[1])[0])
        self.ex.spf_plain_file = "{day}"
        self.assertIn("unknown placeholder", self.texts("spf_plain_file", P.validate(self.s, THREE)[0])[0])
        self.ex.spf_plain_file = "LPE_RUNS/{cell}_{date}/*.spf"
        self.assertIn("spf_plain_file holds a wildcard", self.texts("spf_plain_file", P.validate(self.s, THREE)[1])[0])
        self.ex.spf_plain_file = ""
        self.assertIn("SPF file (spf_plain_file) is not", self.texts("spf_plain_file", P.validate(self.s, THREE)[1])[0])
        self.assertTrue(self.go(THREE).startswith("PREP UNVERIFIED: lpe unverified: SPF file (spf_plain_file) is not"))

    def test_nothing_written(self):
        os.environ["FAKE_XCALIBRE"] = "no-output-lpe"
        self.assertIn("lpe.output got no file matching LPE_RUNS/mycell_<yyyymmdd>/mycell_rcbest_125C.spf expected",
                      self.go(THREE))


class On(Base):
    def test_former_option(self):
        self.s.save()
        self.assertEqual(self.emir_py("--print", "--power-extract", "yes"), (2, []))            # usage error
        self.assertEqual(self.emir_py("--print", "--target-pwra", "yes")[0], 0)

    def test_setting_and_option(self):
        self.s.save()
        rc, out = self.emir_py("--prep", "--target-pwra", "yes")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertIn("PASS lpe.cfg", "\n".join(out))
        self.assertFalse(Setup.load(self.s.path).extraction.target_pwra)              # an override is not saved
        self.ex.target_pwra = True
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        for call in (self.trace()[2], self.trace()[5]):
            self.assertEqual(call["argv"][-2:], ["-cfg", "emir.cfg"])
            self.assertEqual(call["cfg"].encode(), CFG)
        self.assertEqual(self.verif_files(), sorted(["CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds", SPF]))
        self.assertEqual([n for n, _ in self.lpe()], ["lpe.exit", "lpe.cfg", "lpe.output", "lpe.fresh"])
        self.s.save()
        self.assertTrue(Setup.load(self.s.path).extraction.target_pwra)
        path = os.path.join(self.area, "emir.cfg")
        self.assertIn(OFF % path, self.emir_py("--print", "--target-pwra", "no")[1])
        self.assertIn("config file: passed; text emir.cfg; path %s (exists); not written by EMIRTool" % path,
                      self.emir_py("--print")[1])


class CfgAmongTheExtraArguments(Base):
    def setUp(self):
        super(CfgAmongTheExtraArguments, self).setUp()
        self.ex.extra_args["lpe"] = "-cfg x.cfg"
        self.put("x.cfg", MINE)                               # the model of the stub, for any -cfg

    def test_twice(self):
        self.ex.target_pwra = True
        self.s.save()
        text, = self.texts("extra_args:lpe", P.validate(self.s, THREE)[0])
        self.assertIn("-cfg would be given twice", text)
        self.assertIn("Remove it from the extra arguments, or switch the check box off (--target-pwra no)", text)
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, out[-1], self.trace()), (1, "PREP FAIL: not started, 1 problem(s)", []))

    def test_either_result(self):
        """Passed as typed; the file of either field is accepted, nothing is looked for or deleted before."""
        for result in ("", "mycell_rcbest_125C.spf"):         # the stub: .pwr.spf with -cfg, then .spf
            os.environ["FAKE_XCALIBRE_LPE_OUT"] = result
            self.assertEqual(P.validate(self.s, THREE)[0], [])
            self.assertIn("which file xcalibre will write is not known",
                          self.texts("extra_args:lpe", P.validate(self.s, THREE)[1])[0])
            self.assertEqual([t.step for t in P.targets(self.s, THREE)], [] if not result else ["cdl", "gds"])
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
            self.assertEqual(self.trace()[-1]["argv"][-2:], ["-cfg", "x.cfg"])
            self.assertEqual(self.trace()[-1]["cfg"].encode(), MINE)
        self.assertEqual([f for f in self.verif_files() if f.startswith("LPE")], [SPF, PLAIN])
        self.assertTrue(E.cfg_use(self.ex).startswith("not passed, -cfg is in Extra arguments; text emir.cfg; path "))

    def test_existing_files(self):
        self.put("verification/" + SPF, b"old")
        self.put("verification/" + PLAIN, b"old")
        text = self.go(THREE)
        self.assertIn("PREP FAIL: lpe failed: lpe.fresh got unchanged: ", text)
        self.assertIn("(xcalibre does not rewrite an existing file, delete it before the run)", text)
        self.assertEqual([self.read("workareas/me/verification/" + n) for n in (SPF, PLAIN)], [b"old"] * 2)

    def test_quotes_and_similar_words(self):
        for text, given in (("-x '-cfg'", True), ("-cfgx a", False), ("-x 'a -cfg b'", False), ("'", False),
                            ("", False)):
            self.ex.extra_args["lpe"] = text
            self.assertEqual(E.cfg_given(self.ex), given, text)


class AfterTheExtraction(Base):
    def test_no_power_spf(self):
        """After an extraction without the config file the later steps name the switch."""
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.by_hand()
        self.s.save()
        for args in (["--print", "--steps", "subckt"], ["--prep", "--steps", "subckt"], ["--print-run"], ["--run"]):
            rc, out = self.emir_py(*args)
            self.assertEqual(rc, 1)
            text, = [x for x in out if x.startswith("problem: spf_file: ")]
            self.assertIn(SWITCH_ON + " and run that step", text)
        self.assertIn(SWITCH_ON, [t for n, _, t in P.instance_info(self.s) if n == "SPF definition"][0])
        self.assertIn(SWITCH_ON, self.texts("spf_file", xarun.validate(self.s)[0])[0])

    def test_chain_with_the_instance_file(self):
        """The extraction of the run writes no power SPF file: one must be there, and is named."""
        steps = THREE + ["subckt"]
        self.assertIn(SWITCH_ON, self.texts("spf_file", P.validate(self.s, steps)[0])[0])
        self.put("verification/" + SPF, b".SUBCKT mycell A B VDD VSS\n.ENDS\n")
        problems, warnings = P.validate(self.s, steps)
        self.assertEqual(problems, [])
        self.assertIn("step subckt uses the existing one " + os.path.join(self.verif, SPF),
                      self.texts("spf_file", warnings)[0])
        self.ex.target_pwra = True
        self.assertEqual(self.texts("spf_file", sum(P.validate(self.s, steps), [])), [])


class Overwrite(Base):
    def test_only_the_file_of_the_field_that_applies(self):
        for on, target, other in ((False, PLAIN, SPF), (True, SPF, PLAIN)):
            self.ex.target_pwra = on
            for name in (SPF, PLAIN):
                self.put("verification/" + name, b"old")
            self.assertEqual([t.path for t in P.targets(self.s, THREE) if t.step == "lpe"],
                             [os.path.join(self.verif, target)])
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
            self.assertNotEqual(self.read("workareas/me/verification/" + target), b"old")
            self.assertEqual(self.read("workareas/me/verification/" + other), b"old")


class OlderSetup(Base):
    """The state of the switch in setup files of version 1 to 4, which held a config table."""

    def write_old(self, version, cfg):
        self.s.save()
        d = json.loads(self.read("workareas/me/emirtool.json"))
        d["version"] = version
        del d["extraction"]["target_pwra"]
        if cfg is not None:
            d["extraction"].update(cfg=cfg, cfg_written_sha256="0" * 64)
        self.put("emirtool.json", json.dumps(d).encode())

    def check(self, version, cfg, on):
        """Loads with the switch as told and one note, again at the next load, until the file is saved."""
        self.write_old(version, cfg)
        s = Setup.load(self.s.path)
        self.assertEqual((s.extraction.target_pwra, s.extraction.cfg_file), (on, "emir.cfg"), (version, cfg))
        note, = s.notes
        self.assertTrue(note.startswith(
            "setup %s: the config table was removed in version 0.14.0: EMIRTool no longer writes the config file and "
            "expects it at the top of the work area. The switch \"Give the config file (power SPF file)\" is %s" % (
                self.s.path, "on" if on else "off")), note)
        self.assertEqual("up to version 0.7.0 every extraction got the file" in note, version < 3)
        self.assertEqual("emirtool.json.before-0.14.0" in note, cfg is not None)
        self.assertEqual(Setup.load(self.s.path).notes, s.notes)
        s.save()
        d = json.loads(self.read("workareas/me/emirtool.json"))
        self.assertEqual((d["version"], d["extraction"]["target_pwra"]), (5, on))
        self.assertFalse(set(d["extraction"]) & {"cfg", "cfg_written_sha256"})
        again = Setup.load(self.s.path)
        self.assertEqual((again.extraction, again.notes), (s.extraction, []))

    def test_versions_1_and_2(self):
        """Off: every extraction got the config file, and YES was only the default."""
        for version in (1, 2):
            for cfg in ([["TARGET_PWRA", "YES"], ["POWER_EXTRACT", "YES"]], [["NUM_CORES", "8"]], [], None):
                self.check(version, cfg, False)

    def test_version_3(self):
        """0.8.0: POWER_EXTRACT was the switch."""
        pwra, old, cores = "TARGET_PWRA", "POWER_EXTRACT", ["NUM_CORES", "8"]
        for cfg, on in (([cores, [pwra, "YES"], [old, "YES"]], True),
                        ([cores, [pwra, "YES"], [old, "NO"]], False),         # the default of 0.8.0
                        ([cores, [pwra, "NO"], [old, "YES"]], True),
                        ([cores, [pwra, "NO"], [old, "NO"]], False),
                        ([cores, [old, "YES"]], True),
                        ([cores, [pwra, "YES"]], False),                      # no row was off
                        ([cores, [pwra, "YES"], [old, "yes"]], False),        # a problem in 0.8.0
                        (None, False)):                                       # no table: its default
            self.check(3, cfg, on)

    def test_version_4(self):
        for cfg, on in (([["TARGET_PWRA", "YES"], ["POWER_EXTRACT", "NO"]], True),
                        ([["POWER_EXTRACT", "NO"], ["TARGET_PWRA", "YES"]], True),
                        ([["TARGET_PWRA", "NO"], ["POWER_EXTRACT", "YES"]], False),
                        ([["TARGET_PWRA", "yes"]], False), ([["TARGET_PWRA", "NO"], ["TARGET_PWRA", "YES"]], True),
                        ([["POWER_EXTRACT", "YES"]], False), ([], False), (None, False)):
            self.check(4, cfg, on)

    def test_stray_switch_in_an_old_file(self):
        """No version up to 4 stored it: the table decides."""
        self.write_old(4, [["TARGET_PWRA", "NO"]])
        d = json.loads(self.read("workareas/me/emirtool.json"))
        d["extraction"]["target_pwra"] = True
        self.put("emirtool.json", json.dumps(d).encode())
        self.assertFalse(Setup.load(self.s.path).extraction.target_pwra)


del Area                                                      # its own tests run in test_layout.py

if __name__ == "__main__":
    unittest.main()
