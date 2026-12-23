"""The switch of the config file: the row TARGET_PWRA of the config table. Off, which is the default, the extraction
runs without the config file and writes the SPF file; on, the config file is written and passed and the result is the
power SPF file (engineer's statements of 2026-12-23; the stub follows them)."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import GOLDEN  # noqa: E402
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
SET_ROW = "set TARGET_PWRA to YES in the config table (--target-pwra yes)"
ADD_ROW = "add the row TARGET_PWRA: YES to the config table (--target-pwra yes)"


class Base(Area):
    """The setup of the flow with the default config table; only the extraction is selected."""

    def setUp(self):
        super(Base, self).setUp()
        self.ex = self.s.extraction
        self.ex.cfg = X.cfg_defaults()
        for step in P.INTERNAL + ("vec",):
            P.set_step(self.s, step, False)

    def row(self, value):
        """Set the row in the table, None removes it."""
        self.ex.cfg = [[k, v if k != X.PWRA_KEY else value] for k, v in X.cfg_defaults()
                       if k != X.PWRA_KEY or value is not None]

    def go(self, steps):
        if self.ex.target_pwra:
            return super(Base, self).go(steps)
        jobs = P.build_run(self.s, steps, overwrite=P.targets(self.s, steps))
        self.results = R.JobRunner(output_events=False).run_all(jobs, chain=True)
        return P.summary(jobs, self.results)[1]

    def verif_files(self):
        return sorted(f[len("verification/"):] for f in self.files() if f.startswith("verification/"))

    def lpe(self):
        return [(c.name, c.state) for c in self.results[-1].checks]

    def texts(self, field, found):
        return [i.text for i in found if i.field == field]


class Off(Base):
    def test_default(self):
        """No -cfg, no config file, the SPF file is checked."""
        self.assertFalse(Extraction().target_pwra)
        self.s.save()
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertEqual(dict(self.ex.cfg)["POWER_EXTRACT"], "YES")       # it does not switch the file on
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
        self.assertEqual([x for x in out if x.startswith("cfg file")], ["cfg file not passed: TARGET_PWRA is NO"])
        self.assertEqual(len([x for x in out if x.startswith("SPF file: spf_plain_file: no file matches")]), 1)
        self.assertFalse([x for x in out if x.startswith(("power SPF file", "NUM_CORES"))])

    def test_hand_made_config_file(self):
        """Never asked about, read or changed, even when it or its folder could not be used."""
        self.put("verification/emir.cfg", MINE)
        for name in ("emir.cfg", "no/such/folder/emir.cfg", "{day}.cfg", ""):
            self.ex.cfg_file = name
            problems, warnings = P.validate(self.s, THREE)
            self.assertEqual((problems, [w for w in warnings if w.field != "workdir"]), ([], []), name)
            self.assertEqual(P.confirmations(self.s, THREE), [], name)
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertEqual(self.read("workareas/me/verification/emir.cfg"), MINE)
        os.environ["FAKE_XCALIBRE"] = "edit-cfg"              # somebody edits it during the run
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")

    def test_other_rows_are_not_checked(self):
        self.ex.cfg = [["NUM_CORES", "many"], ["X", ""], [X.PWRA_KEY, "NO"]]
        self.assertEqual(P.validate(self.s, THREE)[0], [])
        self.ex.cfg[2][1] = "YES"
        self.assertEqual([p.field for p in P.validate(self.s, THREE)[0]], ["cfg:0", "cfg:1"])

    def test_missing_row(self):
        self.row(None)
        self.assertEqual(E.cfg_use(self.ex), "not passed: there is no row TARGET_PWRA: YES")
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertEqual(len(self.ex.cfg), 15)                # nothing adds it
        self.assertIn(ADD_ROW, self.texts("spf_file", P.validate(self.s, ["subckt"])[0])[0])

    def test_other_values_are_a_problem(self):
        """Only YES and NO are read; any other spelling blocks the run in place of being taken for one of them."""
        for value in ("yes", "Yes", "no", "YES ", "1", ""):
            self.row(value)
            self.assertFalse(self.ex.target_pwra)
            text, = [p.text for p in P.validate(self.s, THREE)[0]]
            self.assertTrue(text.startswith("cfg: TARGET_PWRA "), text)
            self.assertEqual(E.cfg_use(self.ex), "not passed: TARGET_PWRA is not YES")
            with self.assertRaises(E.ExtractError):           # nor is it written
                E.write_cfg(self.ex)
        self.ex.cfg = X.cfg_defaults() + [[X.PWRA_KEY, "YES"]]
        self.assertEqual([p.field for p in P.validate(self.s, THREE)[0]], ["cfg"])        # given twice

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
    def test_defaults(self):
        """The default table with nothing but the switch changed is the engineer's file, byte for byte."""
        table = dict(X.cfg_defaults())
        self.assertEqual((table[X.PWRA_KEY], table["POWER_EXTRACT"]), ("NO", "YES"))
        self.ex.target_pwra = True
        with open(GOLDEN) as fh:
            text = fh.read()
        self.assertEqual((E.cfg_text(self.ex), len(text.splitlines())), (text, 16))
        self.assertIn("\nTARGET_PWRA: YES\nPOWER_EXTRACT: YES\n", text)

    def test_the_other_key_decides_nothing(self):
        """POWER_EXTRACT, the switch of 0.8.0, is written as it stands; no combination gives a warning."""
        self.ex.cfg = [[k, {X.PWRA_KEY: "YES", "POWER_EXTRACT": "NO"}.get(k, v)] for k, v in X.cfg_defaults()]
        problems, warnings = P.validate(self.s, THREE)
        self.assertEqual((problems, [w for w in warnings if w.field.startswith(("cfg", "spf"))]), ([], []))
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertEqual(self.trace()[-1]["argv"][-2:], ["-cfg", "emir.cfg"])
        self.assertIn("\nTARGET_PWRA: YES\nPOWER_EXTRACT: NO\n", self.trace()[-1]["cfg"])

    def test_former_option(self):
        self.s.save()
        self.assertEqual(self.emir_py("--print", "--power-extract", "yes"), (2, []))            # usage error
        self.assertEqual(self.emir_py("--print", "--target-pwra", "yes")[0], 0)

    def test_row_and_option(self):
        self.s.save()
        rc, out = self.emir_py("--prep", "--target-pwra", "yes")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertIn("PASS lpe.cfg", "\n".join(out))
        self.assertFalse(Setup.load(self.s.path).extraction.target_pwra)              # an override is not saved
        self.row("YES")
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        for call in (self.trace()[2], self.trace()[5]):
            self.assertEqual(call["argv"][-2:], ["-cfg", "emir.cfg"])
            with open(GOLDEN) as fh:
                self.assertEqual(call["cfg"], fh.read())      # the 16 lines of before
        self.assertEqual(self.verif_files(), sorted(["CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds", SPF, "emir.cfg"]))
        self.assertEqual([n for n, _ in self.lpe()], ["lpe.exit", "lpe.cfg", "lpe.output", "lpe.fresh"])
        self.s.save()
        rc, out = self.emir_py("--print", "--target-pwra", "no")
        self.assertIn("cfg file not passed: TARGET_PWRA is NO", out)
        rc, out = self.emir_py("--print")
        self.assertIn("cfg file passed in the run: -cfg emir.cfg", out)

    def test_option_on_a_table_without_the_row(self):
        self.row(None)
        self.s.save()
        rc, out = self.emir_py("--print", "--target-pwra", "yes")
        self.assertEqual((rc, out[-1]), (0, "TARGET_PWRA: YES"), out)
        rc, out = self.emir_py("--print", "--target-pwra", "no")
        self.assertIn("cfg file not passed: there is no row TARGET_PWRA: YES", out)

    def test_hand_made_config_file(self):
        self.put("verification/emir.cfg", MINE)
        self.s.save()
        rc, out = self.emir_py("--prep", "--target-pwra", "yes")
        self.assertEqual((rc, self.trace()), (1, []))
        self.assertTrue([x for x in out if x.startswith("needs --force: ")][0].endswith("without confirmation"))
        self.assertEqual(self.read("workareas/me/verification/emir.cfg"), MINE)

    def test_write_cfg_in_either_state(self):
        self.s.save()
        for option, value in ((["--target-pwra", "yes"], "YES"), ([], "NO")):
            rc, out = self.emir_py("--write-cfg", *option)
            self.assertEqual((rc, out[-1]), (0, "CFG PASS: 16 keys in " + os.path.join(self.verif, "emir.cfg")))
            with open(GOLDEN) as fh:
                self.assertEqual(self.read("workareas/me/verification/emir.cfg").decode(),
                                 fh.read().replace("TARGET_PWRA: YES", "TARGET_PWRA: " + value))

    def test_registry(self):
        self.assertEqual([k.name for k in X.CFG_KEYS if k.default == "NO"],
                         [X.PWRA_KEY, "POWER_REDUCTION", "SHORT_PINS", "REDUCTION", "MERGE_VIA_NODES"])


class CfgAmongTheExtraArguments(Base):
    def setUp(self):
        super(CfgAmongTheExtraArguments, self).setUp()
        self.ex.extra_args["lpe"] = "-cfg x.cfg"
        self.put("verification/x.cfg", MINE)

    def test_twice(self):
        self.row("YES")
        self.s.save()
        text, = self.texts("extra_args:lpe", P.validate(self.s, THREE)[0])
        self.assertIn("-cfg would be given twice", text)
        self.assertIn("Remove it from the extra arguments, or set TARGET_PWRA to NO in the config table", text)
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
        self.assertNotIn("emir.cfg", self.verif_files())
        self.assertEqual(E.cfg_use(self.ex), "not written: -cfg is in Extra arguments")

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
        """After an extraction without the config file the later steps name the row."""
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.by_hand()
        self.s.save()
        for args in (["--print", "--steps", "subckt"], ["--prep", "--steps", "subckt"], ["--print-run"], ["--run"]):
            rc, out = self.emir_py(*args)
            self.assertEqual(rc, 1)
            text, = [x for x in out if x.startswith("problem: spf_file: ")]
            self.assertIn(SET_ROW + " and run the step Parasitic extraction", text)
        self.assertIn(SET_ROW, [t for n, _, t in P.instance_info(self.s) if n == "SPF definition"][0])
        self.assertIn(SET_ROW, self.texts("spf_file", xarun.validate(self.s)[0])[0])

    def test_chain_with_the_instance_file(self):
        """The extraction of the run writes no power SPF file: one must be there, and is named."""
        steps = THREE + ["subckt"]
        self.assertIn(SET_ROW, self.texts("spf_file", P.validate(self.s, steps)[0])[0])
        self.put("verification/" + SPF, b".SUBCKT mycell A B VDD VSS\n.ENDS\n")
        problems, warnings = P.validate(self.s, steps)
        self.assertEqual(problems, [])
        self.assertIn("step subckt uses the existing one " + os.path.join(self.verif, SPF),
                      self.texts("spf_file", warnings)[0])
        self.row("YES")
        self.assertEqual(self.texts("spf_file", sum(P.validate(self.s, steps), [])), [])


class Overwrite(Base):
    def test_only_the_file_of_the_field_that_applies(self):
        for value, target, other in (("NO", PLAIN, SPF), ("YES", SPF, PLAIN)):
            self.row(value)
            for name in (SPF, PLAIN):
                self.put("verification/" + name, b"old")
            self.assertEqual([t.path for t in P.targets(self.s, THREE) if t.step == "lpe"],
                             [os.path.join(self.verif, target)])
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
            self.assertNotEqual(self.read("workareas/me/verification/" + target), b"old")
            self.assertEqual(self.read("workareas/me/verification/" + other), b"old")


class OlderSetup(Base):
    def write_old(self, version, cfg):
        self.s.save()
        d = json.loads(self.read("workareas/me/emirtool.json"))
        d["version"] = version
        if cfg is None:
            del d["extraction"]["cfg"]
        else:
            d["extraction"]["cfg"] = cfg
        self.put("emirtool.json", json.dumps(d).encode())

    def test_versions_1_and_2(self):
        full = [[k, "YES" if k == X.PWRA_KEY else v] for k, v in X.cfg_defaults()]
        for version in (1, 2):
            for cfg, want, how in ((full, X.cfg_defaults(), SET_ROW), (None, X.cfg_defaults(), SET_ROW),
                                   ([["NUM_CORES", "8"]], [["NUM_CORES", "8"]], ADD_ROW)):
                self.write_old(version, cfg)
                s = Setup.load(self.s.path)
                self.assertEqual((s.extraction.cfg, s.extraction.target_pwra), (want, False))
                self.saved_with(s, "the config file is passed only with TARGET_PWRA: YES, which was only the default "
                                   "until now: it is off after this update. To get the power SPF file, " + how)

    def saved_with(self, s, note):
        """One note, again at the next load, until the file is saved with the new version."""
        self.assertEqual(s.notes, ["setup %s: %s" % (self.s.path, note)])
        self.assertEqual(Setup.load(self.s.path).notes, s.notes)
        s.save()
        self.assertEqual(json.loads(self.read("workareas/me/emirtool.json"))["version"], 4)
        again = Setup.load(self.s.path)
        self.assertEqual((again.extraction.cfg, again.notes), (s.extraction.cfg, []))

    def test_other_key_of_versions_1_and_2_is_left(self):
        for version in (1, 2):
            self.write_old(version, [["TARGET_PWRA", "YES"], ["POWER_EXTRACT", "NO"]])
            self.assertEqual(Setup.load(self.s.path).extraction.cfg, [["TARGET_PWRA", "NO"], ["POWER_EXTRACT", "NO"]])

    def test_version_3(self):
        """0.8.0: POWER_EXTRACT was the switch. Its state goes to TARGET_PWRA, and its row becomes YES."""
        pwra, old, cores = "TARGET_PWRA", "POWER_EXTRACT", ["NUM_CORES", "8"]
        both = [cores, [pwra, "YES"], [old, "YES"]]
        off = [cores, [pwra, "NO"], [old, "YES"]]
        for cfg, want in ((both, both),                                                 # on
                          ([cores, [pwra, "YES"], [old, "NO"]], off),                   # the default of 0.8.0
                          ([cores, [pwra, "NO"], [old, "YES"]], both),
                          ([cores, [pwra, "NO"], [old, "NO"]], off),
                          ([cores, [old, "YES"]], [cores, [old, "YES"], [pwra, "YES"]]),       # the row is added
                          ([cores, [old, "NO"]], [cores, [old, "YES"]]),                       # not needed: off
                          ([cores, [pwra, "YES"]], [cores, [pwra, "NO"]]),                     # no row was off
                          ([cores, [pwra, "YES"], [old, "yes"]], off),                         # a problem in 0.8.0
                          (None, X.cfg_defaults())):                                           # no table: its default
            self.write_old(3, cfg)
            s, on = Setup.load(self.s.path), [pwra, "YES"] in want
            self.assertEqual((s.extraction.cfg, s.extraction.target_pwra), (want, on), cfg)
            self.saved_with(s, "the switch of the config file is now the row TARGET_PWRA, no longer POWER_EXTRACT. Its "
                               "state is carried over: %s" % ("YES, the config file is passed" if on else
                                                              "NO, the config file is not passed"))

    def test_version_4_is_kept(self):
        for pwra in ("YES", "NO"):
            for old in ("YES", "NO"):
                cfg = [["TARGET_PWRA", pwra], ["POWER_EXTRACT", old]]
                self.write_old(4, cfg)
                s = Setup.load(self.s.path)
                self.assertEqual((s.extraction.cfg, s.notes), (cfg, []))

    def test_file_that_was_written_before_is_known(self):
        """The emir.cfg of an older version is the text of the table again after the row is set back to YES."""
        self.row("YES")
        E.write_cfg(self.ex)
        self.write_old(2, self.ex.cfg)
        s = Setup.load(self.s.path)
        self.assertEqual(E.cfg_state(s.extraction), "owned")
        s.extraction.target_pwra = True
        self.assertEqual((E.cfg_state(s.extraction), P.confirmations(s, THREE)), ("same", []))


del Area                                                      # its own tests run in test_layout.py

if __name__ == "__main__":
    unittest.main()
