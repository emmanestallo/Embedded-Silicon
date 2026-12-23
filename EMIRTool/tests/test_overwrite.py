"""Result files that are there before a run. The wrapper does not rewrite an existing file (engineer's statement of
2026-12-23), and so does the stub: the tool asks, and deletes a confirmed file right before the step that writes it."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_layout import SPF, Area  # noqa: E402

from emirtool import core  # noqa: E402
from emirtool import extract as E  # noqa: E402
from emirtool import prep as P  # noqa: E402
from emirtool import runner as R  # noqa: E402

THREE = ["cdl", "gds", "lpe"]
FILES = ["CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds", SPF]
HINT = "(xcalibre does not rewrite an existing file, Overwrite or --overwrite deletes it first)"


class Base(Area):
    def setUp(self):
        super(Base, self).setUp()
        for step in P.INTERNAL + ("vec",):
            P.set_step(self.s, step, False)

    def full(self, name):
        return os.path.join(self.verif, name)

    def old_files(self, names=FILES):
        """Results of a run on 2001-09-09, 3 bytes each."""
        for name in names:
            os.utime(self.put("verification/" + name, b"old"), (10 ** 9, 10 ** 9))

    def is_old(self, names=FILES):
        """Which of the files are those of old_files()."""
        return [os.path.isfile(self.full(n)) and os.stat(self.full(n)).st_mtime == 10 ** 9 for n in names]

    def record(self):
        return json.loads(self.read("workareas/me/emirtool_runs/prep/mycell/run.json"))["steps"]

    def jobs(self, steps, overwrite):
        return P.build_run(self.s, steps, overwrite=overwrite)

    def run_jobs(self, jobs):
        results = R.JobRunner(output_events=False).run_all(jobs, chain=True)
        return [r.status for r in results], P.summary(jobs, results)[1]


class CommandLine(Base):
    def setUp(self):
        super(CommandLine, self).setUp()
        self.s.save()

    def test_without_the_option_nothing_starts(self):
        self.old_files()
        for args in ([], ["--force"]):                        # --force does not imply it
            rc, out = self.emir_py("--prep", *args)
            self.assertEqual(rc, 1)
            self.assertEqual([x.split(", modified ")[0] for x in out if x.startswith("needs ")],
                             ["needs --overwrite: %s (3 bytes" % self.full(n) for n in FILES])
            self.assertEqual(out[-1], "PREP FAIL: not started, xcalibre does not rewrite an existing file, and 3 files "
                                      "are already there (--overwrite deletes them first)")
            self.assertEqual((self.trace(), self.is_old()), ([], [True] * 3))
        self.assertFalse(os.path.exists(os.path.join(self.area, "emirtool_runs")))

    def test_with_the_option(self):
        self.old_files()
        rc, out = self.emir_py("--prep", "--overwrite")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertEqual(self.is_old(), [False] * 3)
        for step, name in zip(self.record(), FILES):
            deleted, = step["deleted"]
            self.assertEqual((deleted["path"], deleted["size"]), (self.full(name), 3))
            self.assertRegex(deleted["modified"], r"^2001-09-0\d \d\d:\d\d:\d\d$")
            line = "[EMIRTool] deleted before the start: %s (3 bytes, modified %s)" % (
                deleted["path"], deleted["modified"])
            log = self.read("workareas/me/emirtool_runs/prep/mycell/%s.console.log" % step["step"]).decode()
            self.assertEqual(log.splitlines()[0], line)
            self.assertIn("[%s] %s" % (step["step"], line), out)
        self.assertNotIn("deleted", json.dumps(self.first_run_record()))

    def first_run_record(self):
        for name in FILES:
            os.unlink(self.full(name))
        self.assertEqual(self.emir_py("--prep")[0], 0)
        return self.record()

    def test_print(self):
        self.assertFalse([x for x in self.emir_py("--print")[1] if "--overwrite" in x])
        self.old_files()
        rc, out = self.emir_py("--print")
        self.assertEqual([x.split(" (3 bytes")[0] for x in out if "--prep needs --overwrite" in x],
                         ["%s: %s exists" % (s, self.full(n)) for s, n in zip(THREE, FILES)])
        self.assertEqual((rc, [x for x in out if x.startswith("warning: ") and "exist" in x]), (0, []))
        self.assertEqual(len([x for x in self.emir_py("--print", "--steps", "gds")[1] if "needs --overwrite" in x]), 1)

    def test_force_and_overwrite_do_not_imply_each_other(self):
        """An instance file of somebody else beside the old results: both are named at once."""
        P.set_step(self.s, "subckt", True)
        self.s.save()
        self.old_files()
        self.put("emir_mycell/I0.subckt", b"mine\n")
        rc, out = self.emir_py("--prep", "--overwrite")
        self.assertEqual((rc, self.is_old(), self.trace()), (1, [True] * 3, []))
        self.assertIn("(--force replaces it)", out[-1])
        self.assertFalse([x for x in out if x.startswith("needs --overwrite")])
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, len([x for x in out if x.startswith("needs --")])), (1, 4))
        self.assertEqual(self.read("workareas/me/emir_mycell/I0.subckt"), b"mine\n")
        self.assertEqual(self.emir_py("--prep", "--overwrite", "--force")[0], 0)

    def test_usage(self):
        for args in (["--print"], ["--run"], ["--print-run"]):
            self.assertEqual(self.emir_py("--overwrite", *args)[0], 2)

    def test_folder_in_the_place_of_a_file(self):
        os.mkdir(self.full(FILES[0]))
        for args in ([], ["--overwrite"]):
            rc, out = self.emir_py("--prep", *args)
            self.assertEqual((rc, self.trace()), (1, []))
            self.assertIn("PREP FAIL: not started, %s is a folder and is not deleted" % self.full(FILES[0]), out[-1])
        self.assertTrue(os.path.isdir(self.full(FILES[0])))


class Steps(Base):
    def test_only_the_file_of_the_step(self):
        """Step lpe alone: other dates, corners and the SPF of a run without the config file are no targets."""
        others = [SPF.replace("20261223", "20261222"), SPF.replace("rcbest", "rcworst"), SPF.replace(".pwr", "")]
        self.old_files(FILES + others)
        found = P.targets(self.s, ["lpe"])
        self.assertEqual([(t.step, t.path) for t in found], [("lpe", self.full(SPF))])
        self.assertEqual(self.go(["lpe"]), "PREP PASS: 1 of 1 steps ok")
        self.assertEqual(self.is_old(FILES + others), [True, True, False, True, True, True])

    def test_an_earlier_step_fails(self):
        self.old_files()
        for scenario, rest in (("no-output-cdl", [False, True, True]), ("exit-gds=3", [False, False, True])):
            os.environ["FAKE_XCALIBRE"] = scenario
            self.assertIn("PREP FAIL: %s failed" % ("cdl" if "cdl" in scenario else "gds"), self.go(THREE))
            self.assertEqual(self.is_old(), rest)

    def test_links(self):
        """The link goes, not the file it leads to; a link to nothing is left alone."""
        elsewhere = self.write("elsewhere.cdl", b"kept")
        os.symlink(elsewhere, self.full(FILES[0]))
        found, = P.targets(self.s, ["cdl"])
        self.assertEqual((found.link, found.size, found.detail()[:14]), (True, 4, "link, 4 bytes,"))
        self.assertEqual(self.go(["cdl"]), "PREP PASS: 1 of 1 steps ok")
        self.assertFalse(os.path.islink(self.full(FILES[0])))
        self.assertEqual(self.read("elsewhere.cdl"), b"kept")
        os.symlink(self.path("nothing"), self.full(FILES[1]))
        self.assertIn("is a link that leads nowhere and is not deleted", P.targets(self.s, ["gds"])[0].refusal())
        self.assertIn("PREP FAIL: gds not_started: ", self.go(["gds"]))
        self.assertTrue(os.path.islink(self.full(FILES[1])))

    @unittest.skipIf(os.geteuid() == 0, "root may delete everything")
    def test_file_that_cannot_be_deleted(self):
        self.old_files()
        folder = self.full("STREAMOUT")
        os.chmod(folder, 0o555)
        self.addCleanup(os.chmod, folder, 0o755)
        text = self.go(THREE)
        self.assertIn("PREP FAIL: gds not_started: %s cannot be deleted (" % self.full(FILES[1]), text)
        self.assertEqual((self.is_old(), [c["step"] for c in self.trace()]), ([False, True, True], ["cdl"]))

    def test_file_that_appears_or_changes_after_the_question(self):
        self.old_files(FILES[:1])
        jobs = self.jobs(THREE, P.targets(self.s, THREE))
        self.old_files(FILES[1:2])
        states, text = self.run_jobs(jobs)
        self.assertEqual(states, ["ok", "not_started", "skipped"])
        self.assertIn("%s exists (3 bytes, modified 2001" % self.full(FILES[1]), text)
        self.assertIn("its deletion was not confirmed for this run", text)
        self.assertEqual(self.is_old(FILES[1:2]), [True])
        found = P.targets(self.s, ["gds"])
        self.put("verification/" + FILES[1], b"a new result")
        self.assertEqual(self.run_jobs(self.jobs(["gds"], found))[0], ["not_started"])
        self.assertEqual(self.read("workareas/me/verification/" + FILES[1]), b"a new result")

    def test_nothing_is_deleted_for_a_step_that_does_not_start(self):
        self.old_files()
        jobs = self.jobs(["lpe"], P.targets(self.s, ["lpe"]))
        os.unlink(os.path.join(self.area, "emir.cfg"))        # moved away meanwhile
        self.assertEqual((self.run_jobs(jobs)[0], self.is_old()), (["not_started"], [True] * 3))

    def test_next_date(self):
        """The file of the day before is no target; one confirmed before midnight stays."""
        self.old_files()
        found = P.targets(self.s, ["lpe"])
        jobs = self.jobs(["lpe"], found)
        os.environ.update(_EMIRTOOL_DATE="20261224", FAKE_XCALIBRE_LPE_DATE="20261224")
        self.assertEqual((len(found), P.targets(self.s, ["lpe"])), (1, []))
        self.assertEqual(self.run_jobs(jobs), (["ok"], "PREP PASS: 1 of 1 steps ok"))
        self.assertEqual(self.is_old(), [True] * 3)
        self.assertTrue(os.path.isfile(self.full(SPF.replace("20261223", "20261224"))))

    def test_today(self):
        del os.environ["_EMIRTOOL_DATE"]                      # restored by the patch of WorkDir
        self.assertRegex(E.today(), r"^20\d{6}$")

    def test_wildcard(self):
        """Which file the wrapper writes is not known: a warning, nothing is deleted, the check fails."""
        self.old_files()
        self.s.extraction.spf_file = "LPE_RUNS/{cell}_{date}/*.pwr.spf"
        text, = [w.text for w in P.validate(self.s, THREE)[1] if w.field == "spf_file"]
        self.assertIn("neither named before the run nor deleted. xcalibre does not rewrite an existing file", text)
        self.assertEqual([t.step for t in P.targets(self.s, THREE)], ["cdl", "gds"])
        self.assertIn("PREP FAIL: lpe failed: lpe.fresh got unchanged: %s (xcalibre does not rewrite an "
                      "existing file, delete it before the run) expected" % SPF, self.go(THREE))
        self.assertEqual(self.is_old(), [False, False, True])
        self.s.extraction.spf_file = "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf"
        self.assertEqual([w for w in P.validate(self.s, THREE)[1] if w.field == "spf_file"], [])

    def test_empty_fields(self):
        ex = self.s.extraction
        ex.cdl_file = ex.gds_file = ex.spf_file = ""
        self.assertEqual(P.targets(self.s, THREE), [])

    def test_hint_of_the_exports(self):
        """An unchanged file after the step, although the tool made way for it."""
        self.old_files()
        for step, name in zip(THREE[:2], FILES):
            judge = E.Judge(self.s.extraction, step)
            judge.old = {self.full(name): core.signature(self.full(name))}
            fresh = [c for c in judge.judge(0)[2] if c.name == step + ".fresh"][0]
            self.assertEqual((fresh.state, fresh.got), ("FAIL", "unchanged: %s %s" % (name, HINT)))


del Area                                                      # its own tests run in test_layout.py

if __name__ == "__main__":
    unittest.main()
