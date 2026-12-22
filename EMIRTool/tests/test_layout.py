"""The three folders: work area, verification folder and EMIR folder, end to end against the stubs, and setup files of
version 1, which had one work directory."""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import FAKE_CMD, FAKE_VCD2VEC, FAKE_XA, HERE, ROOT, VCD, WorkDir  # noqa: E402

from emirtool import core, xarun  # noqa: E402
from emirtool import deck as D  # noqa: E402
from emirtool import extract as E  # noqa: E402
from emirtool import prep as P  # noqa: E402
from emirtool import runner as R  # noqa: E402
from emirtool.setup import Extraction, Setup  # noqa: E402

EMIR = [sys.executable, os.path.join(ROOT, "emir.py")]
HAND_MADE = {"models.list": b"x\n", "rules.tcl": b"x\n", "mycell.vcd": VCD,
             "mycell.pins.sig": b"#in A\n#in VDD\n#in VSS\n#out B<3:0>\n",
             "xa.cfg": b"set_ra_option -pwra 1 -ratcl ra.ratcl\n",
             "ra.ratcl": b"temp 125\nsource rules.tcl\n  swin 1n 2n\nlast 1\n"}


def golden(name):
    with open(os.path.join(HERE, "golden", name), "rb") as fh:
        return fh.read()


class Area(WorkDir):
    """self.area: a work area that holds cds.lib only; self.s: the setup of the flow in it, EMIR folder
    `emir_mycell`."""

    def setUp(self):
        super(Area, self).setUp()
        self.area = self.path("workareas", "me")
        self.verif, self.emir = os.path.join(self.area, "verification"), os.path.join(self.area, "emir_mycell")
        self.put("cds.lib", b"x\n")
        for name, value in (("FAKE_XCALIBRE_LPE_OUT", "mycell.pwr.spf"), ("FAKE_XCALIBRE_CONFIG_OUT", ""),
                            ("FAKE_VCD2VEC_TRACE", self.path("vec.jsonl")), ("FAKE_XA_TRACE", self.path("xa.jsonl"))):
            os.environ[name] = value                          # restored by the patch of WorkDir
        self.s = s = Setup(Extraction(workdir=self.area, xcalibre=FAKE_CMD, lib="mylib", cell="mycell"),
                           os.path.join(self.area, "emirtool.json"))
        s.config.tech, s.sig.vih, s.sig.voh, s.sig.scope = "mynode", "0.9", "0.9", "tb.dut.u1"
        s.vec.vcd2vec, s.vec.vcd_file = FAKE_VCD2VEC, "{cell}.vcd"
        r = s.run
        r.rundir, r.xa, r.tran_step, r.tran_stop = "emir_mycell", FAKE_XA, "10n", "2.5u"
        r.models, r.done_text, r.use_vec = "models.list", "run complete", True
        r.supplies = [["VSS", "0", False], ["VDD", "0.9", True]]
        for step in P.STEPS:
            P.set_step(s, step, True)

    def put(self, name, data):
        return self.write(os.path.join("workareas", "me", name), data)

    def by_hand(self):
        for name, data in HAND_MADE.items():
            self.put("emir_mycell/" + name, data)

    def cwds(self, name):
        return [json.loads(x)["cwd"] for x in self.read(name).decode().splitlines()]

    def files(self):
        return sorted(os.path.relpath(os.path.join(d, f), self.area) for d, _, names in os.walk(self.area)
                      for f in names)

    def go(self, steps):
        """Summary line of a run of the steps, as the command line does it; self.results: their results."""
        P.write_cfg(self.s, steps) if "lpe" in steps else None
        jobs = P.build_run(self.s, steps)
        self.results = R.JobRunner(output_events=False).run_all(jobs, chain=True)
        return P.summary(jobs, self.results)[1]

    def fields(self, steps):
        return [p.field for p in P.validate(self.s, steps)[0]]

    def emir_py(self, *args, **kw):
        p = subprocess.run(EMIR + list(args), cwd=kw.get("cwd", self.area), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertNotIn("Traceback", p.stderr)
        return p.returncode, p.stdout.splitlines()


class Flow(Area):
    def test_whole_flow_from_an_empty_work_area(self):
        self.s.save()
        self.assertEqual(os.listdir(self.area).count("verification"), 0)
        rc, out = self.emir_py("--prep", "--steps", "config,cdl,gds,lpe")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 4 of 4 steps ok"), out)
        self.assertTrue(any(x.startswith("PASS config.folder") and "made by this step" in x for x in out), out)
        self.assertEqual([(c["step"], c["cwd"]) for c in self.trace()], [
            ("config", self.area), ("cdl", self.verif), ("gds", self.verif), ("lpe", self.verif)])
        self.assertEqual(self.trace()[-1]["cfg"].encode(), golden("emir.cfg"))
        self.assertFalse(os.path.exists(self.emir))
        self.assertEqual(self.files(), sorted([
            "cds.lib", "emirtool.json", "verification/CDLOUT/mycell.cdl", "verification/STREAMOUT/mycell.gds",
            "verification/emir.cfg", "verification/mycell.pwr.spf"] + ["emirtool_runs/prep/mycell/" + n for n in (
                "config.console.log", "cdl.console.log", "gds.console.log", "lpe.console.log", "run.json")]))
        self.by_hand()
        before = set(self.files())
        rc, out = self.emir_py("--prep", "--steps", "subckt,sig,vec")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        for mode, n in (("initial", 3), ("emir", 4)):
            rc, out = self.emir_py("--run", "--mode", mode)
            self.assertEqual((rc, out[-1]), (0, "RUN PASS: %d of %d checks ok" % (n, n)), out)
            self.assertEqual(self.read("workareas/me/emir_mycell/mycell_%s.sp" % mode), golden("layout_%s.sp" % mode))
        self.assertEqual(self.cwds("vec.jsonl") + self.cwds("xa.jsonl"), [self.emir] * 3)
        new = set(f for f in self.files() if f not in before)
        self.assertEqual(set(f for f in new if not f.startswith("emirtool_runs/")), set("emir_mycell/" + n for n in (
            "I0.subckt", "mycell.sig", "mycell.vec", "mycell_initial.sp", "mycell_emir.sp",
            "initial/mycell/run001/xa.log", "emir/mycell/run001/xa.log", "emir/mycell/run001/xa-VDD.rasim1")))
        self.assertIn("emirtool_runs/written.json", new)
        self.assertIn("emirtool_runs/xa/mycell/emir/run.json", new)
        ledger = json.loads(self.read("workareas/me/emirtool_runs/written.json"))
        self.assertEqual(sorted(ledger), ["emir_mycell/" + n for n in (
            "I0.subckt", "mycell.sig", "mycell_emir.sp", "mycell_initial.sp")])
        record = json.loads(self.read("workareas/me/emirtool_runs/xa/mycell/emir/run.json"))
        self.assertEqual(record["steps"][0]["cwd"], self.emir)
        argv = json.loads(self.read("xa.jsonl").decode().splitlines()[-1])["argv"]
        self.assertEqual(argv[-5:], ["mycell_emir.sp", "-o", "emir/mycell/run001/xa", "-c", "xa.cfg"])

    def test_the_seven_steps_in_one_chain(self):
        self.by_hand()
        self.assertEqual(P.validate(self.s)[0], [])
        self.assertEqual(self.go(list(P.STEPS)), "PREP PASS: 7 of 7 steps ok")
        self.assertEqual(P.confirmations(self.s), [])         # every file is known as the tool's own
        self.assertEqual([f.state for f in P.file_texts(self.s)], ["same"] * 3)
        self.assertEqual(self.go(list(P.STEPS)), "PREP PASS: 7 of 7 steps ok")
        self.assertIn("there before", self.results[0].checks[1].got)

    def test_emir_folder_is_made_by_the_first_file(self):
        """The raw pin file and the VCD file lie elsewhere; nothing exists in the EMIR folder yet."""
        self.s.sig.sig_raw = self.write("in/pins", HAND_MADE["mycell.pins.sig"])
        self.s.vec.vcd_file = self.write("in/v.vcd", VCD)
        self.assertEqual(self.go(["sig", "vec"]), "PREP PASS: 2 of 2 steps ok")
        self.assertEqual(sorted(os.listdir(self.emir)), ["mycell.sig", "mycell.vec"])

    def test_tool_started_elsewhere(self):
        """Relative folders are seen from the work area, not from the directory the tool was started in."""
        self.by_hand()
        self.s.save()
        other = self.path("elsewhere")
        os.makedirs(os.path.join(other, "emir_mycell"))
        args = [self.s.path, "--print-run", "--mode", "emir"]
        for extra in ([], ["--rundir", "emir_mycell"], ["--rundir", self.emir]):
            _, out = self.emir_py(*(args + extra), cwd=other)
            self.assertIn("EMIR folder: %s (exists)" % self.emir, out)
            self.assertIn("deck: %s (absent)" % os.path.join(self.emir, "mycell_emir.sp"), out)
        _, out = self.emir_py(self.s.path, "--print", "--verif-dir", "v2", cwd=other)
        self.assertIn("verification folder: %s (not there: Technology config makes it)"
                      % os.path.join(self.area, "v2"), out)
        for option in ("--workarea", "--workdir"):
            _, out = self.emir_py("--print", option, "../workareas/me", cwd=other)
            self.assertIn("work area: %s (exists)" % self.area, out)


class Rules(Area):
    def test_verification_folder(self):
        title = "the step Technology config makes it"
        for step in ("cdl", "gds"):
            problems = P.validate(self.s, [step])[0]
            self.assertEqual([p.field for p in problems], ["verif_dir"])
            self.assertIn(title, problems[0].text)
        self.assertIn("verif_dir", self.fields(["lpe"]))
        self.assertEqual(self.fields(["config", "cdl", "gds", "lpe"]), [])
        self.assertEqual(self.go(["config", "cdl"]), "PREP PASS: 2 of 2 steps ok")
        self.assertEqual(self.fields(["cdl", "gds"]), [])
        self.s.extraction.verif_dir = "cds.lib"
        self.assertEqual(self.fields(["cdl"]), ["verif_dir"])
        self.s.extraction.verif_dir = ""
        self.assertEqual(self.fields(["config"]), ["verif_dir"])
        self.assertEqual(self.fields(["cdl"]), ["verif_dir"])

    def test_empty_emir_folder(self):
        self.by_hand()
        self.assertEqual(self.go(["config", "cdl", "gds", "lpe"]), "PREP PASS: 4 of 4 steps ok")
        self.s.run.rundir = ""
        for step in ("subckt", "sig", "vec"):
            self.assertIn("run.rundir", self.fields([step]), step)
        for steps in (["config"], ["cdl"], ["gds"], ["lpe"], ["config", "cdl", "gds", "lpe"]):
            self.assertEqual(self.fields(steps), [])
        self.assertEqual([p.field for p in xarun.validate(self.s)[0]].count("run.rundir"), 1)
        self.assertEqual((xarun.plan(self.s).deck_text, xarun.confirmations(self.s)), ("", []))
        self.assertEqual([f.state for f in P.file_texts(self.s, ["sig"])],
                         ["no text yet: run.rundir is empty: name the EMIR folder of this run (--rundir DIR)"])
        self.s.save()
        rc, out = self.emir_py("--print-run")
        self.assertEqual((rc, out[-1]), (1, "EMIR folder: not named"))
        self.s.run.rundir = "gone"                            # the run needs the folder, a step makes it
        self.assertEqual([p.field for p in xarun.validate(self.s)[0]][0], "run.rundir")
        self.assertNotIn("run.rundir", self.fields(["subckt"]))

    def test_config_checks(self):
        def config(do="", before=False):
            os.environ["FAKE_XCALIBRE"] = do
            if os.path.isdir(self.verif) and not before:
                os.rmdir(self.verif)
            text = self.go(["config"])
            return text, [(c.name, c.state) for c in self.results[0].checks], self.results[0].checks[1].got
        exit_ok, folder = ("config.exit", "PASS"), "config.folder"
        text, checks, got = config()
        self.assertEqual((text, checks), ("PREP PASS: 1 of 1 steps ok", [exit_ok, (folder, "PASS")]))
        self.assertEqual(got, self.verif + ", made by this step")
        self.assertEqual(config(before=True)[2], self.verif + ", there before")
        text, checks, _ = config("no-folder")
        self.assertEqual(checks, [exit_ok, (folder, "FAIL")])
        self.assertTrue(text.startswith("PREP FAIL: config failed: config.folder got no folder " + self.verif), text)
        self.assertFalse(os.path.exists(self.verif))          # the tool does not make it either
        self.s.config.config_output = ".config"
        self.assertEqual(config()[1], [exit_ok, (folder, "PASS"), ("config.file", "FAIL"), ("config.fresh", "SKIP")])
        os.environ["FAKE_XCALIBRE_CONFIG_OUT"] = "verification/.config"
        self.assertEqual([s for _, s in config()[1]], ["PASS"] * 4)

    def test_cdslib(self):
        def places():
            return [p.text for p in P.validate(self.s, ["config"])[0]]
        self.assertEqual(places(), [])                        # ../cds.lib from the folder that is not there yet
        self.s.config.cdslib = "cds.lib"                      # from the work area
        self.assertEqual(places(), [])
        self.assertEqual(P.step_files(self.s, "config")[0].path, os.path.join(self.area, "cds.lib"))
        self.s.config.cdslib = "../cds.lib"
        os.unlink(os.path.join(self.area, "cds.lib"))
        text = places()[0]
        self.assertIn(os.path.join(self.area, "cds.lib"), text)
        self.assertIn(os.path.join(os.path.dirname(self.area), "cds.lib"), text)
        self.write("workareas/cds.lib", b"x\n")
        self.assertEqual(places(), [])
        argv = P.step_command(self.s, "config")
        self.assertEqual(argv[argv.index("-cdslib") + 1], "../cds.lib")

    def test_ciw_lines_hold_the_absolute_path(self):
        self.assertIn('"%s"' % os.path.join(self.emir, "mycell.pins.sig"), P.ciw_lines(self.s)[1])

    def test_config_written_during_the_chain(self):
        """The wrapper itself puts a file of that name into the new folder: it is not replaced without force."""
        os.environ["FAKE_XCALIBRE_CONFIG_OUT"] = "verification/emir.cfg"
        self.assertIn("lpe not_started: %s/emir.cfg exists and was not written by this tool" % self.verif,
                      self.go(["config", "cdl", "gds", "lpe"]))
        self.assertEqual(self.read("workareas/me/verification/emir.cfg"), b"tech mynode\n")

    def test_step_commands(self):
        """The internal steps start in the work area and name the files from there."""
        self.assertEqual([a for a in P.step_command(self.s, "subckt") if a.startswith(("--cdl", "--spf", "--out"))], [
            "--cdl=verification/CDLOUT/mycell.cdl", "--spf=verification/mycell.pwr.spf",
            "--out=emir_mycell/I0.subckt"])
        self.assertEqual([P.step_dir(self.s, s) for s in P.STEPS],
                         [self.area] + [self.verif] * 3 + [self.area] * 2 + [self.emir])


class SeenFrom(WorkDir):
    def test_cases(self):
        area, base = self.path("a"), self.path("a", "emir")
        os.makedirs(base)
        os.makedirs(self.path("a", "verification"))
        for path, want in (("a/emir/x", "x"), ("a/emir", "."), ("a/verification/x", "../verification/x"),
                           ("a/x", "../x"), ("a/emir2/x", "../emir2/x"), ("b/x", self.path("b/x")),
                           ("ab/x", self.path("ab/x"))):
            self.assertEqual(core.seen_from(base, self.path(path), area), want)
        self.assertEqual(core.seen_from(base, self.path("a/x")), self.path("a/x"))
        self.assertEqual(core.seen_from(self.path("b"), self.path("a/x"), area), self.path("a/x"))

    def test_link(self):
        """An EMIR folder that is a link to another disk: `..` would leave the work area."""
        area = self.path("a")
        os.makedirs(self.path("disk", "run"))
        os.makedirs(os.path.join(area, "verification"))
        os.symlink(self.path("disk", "run"), os.path.join(area, "emir"))
        path = os.path.join(area, "verification", "x")
        self.assertEqual(core.seen_from(os.path.join(area, "emir"), path, area), path)
        self.assertEqual(core.seen_from(os.path.join(area, "emir"), os.path.join(area, "emir", "x"), area), "x")


class Version1(WorkDir):
    """Setup files of 0.1.0 and 0.2.0: one work directory, the run directory seen from the setup file."""

    def load(self, workdir=".", **run):
        d = {"version": 1, "extraction": {"workdir": workdir, "xcalibre": "xcalibre", "lib": "mylib", "cell": "mycell"},
             "config": {"tech": "mynode", "cdslib": "../cds.lib", "config_output": ".config"},
             "vec": {"vcd2vec": "vcd2vec", "vcd_file": "{cell}.vcd"},
             "run": dict({"rundir": "", "mode": "emir", "tran_step": "10n", "tran_stop": "2.5u",
                          "models": "models.list", "supplies": [["VSS", "0", False], ["VDD", "0.9", True]]}, **run)}
        self.write("top/emirtool.json", json.dumps(d).encode())
        return Setup.load(self.path("top", "emirtool.json"))

    def test_one_directory(self):
        s = self.load("work")
        work = self.path("top", "work")
        self.assertEqual((s.extraction.verif_dir, s.run.rundir), (".", "."))
        self.assertEqual([core.command_line(P.step_command(s, x)) for x in ("config", "cdl", "vec")], [
            "xcalibre -config -tech mynode -cdslib ../cds.lib",
            "xcalibre -cdl -lib mylib -cell mycell -view schematic -s ./CDLOUT/mycell.cdl",
            "vcd2vec -nvcd mycell.vcd -nsig mycell.sig -nvec mycell.vec"])
        argv = P.step_command(s, "subckt")
        for word in ("--cdl=./CDLOUT/mycell.cdl", "--spf=mycell.pwr.spf", "--out=I0.subckt"):
            self.assertIn(word, argv)
        self.assertEqual([P.step_dir(s, x) for x in P.STEPS], [work] * 7)
        self.assertEqual((E.run_dir(s.extraction), xarun.run_dir(s)), (
            os.path.join(work, "emirtool_runs/prep/mycell"), os.path.join(work, "emirtool_runs/xa/mycell/emir")))
        for name in ("CDLOUT/mycell.cdl", "mycell.pwr.spf"):
            self.write("top/work/" + name, b".SUBCKT mycell A B VDD VSS\n.ENDS\n")
        self.assertEqual((D.rundir(s), D.deck_path(s)), (work, os.path.join(work, "mycell_emir.sp")))
        for mode in ("initial", "emir"):
            s.run.mode, s.run.use_vec = mode, True
            self.assertEqual(D.deck_text(s).encode(), golden(mode + ".sp"))
        self.assertEqual([i.path for i in P.step_files(s, "config")],
                         [self.path("top", "cds.lib"), os.path.join(work, ".config")])

    def test_run_directory_of_its_own(self):
        """It was seen from the setup file; the files of the preprocessing stay in the work directory."""
        for rundir in ("sim", self.path("top", "sim")):
            s = self.load("work", rundir=rundir)
            self.assertEqual(D.rundir(s), self.path("top", "sim"))
            self.assertEqual([D.path_of(s, w) for w in ("netlist", "instance", "vector")], [
                self.path("top", "work", n) for n in ("CDLOUT/mycell.cdl", "I0.subckt", "mycell.vec")])
            self.assertIn(".include %s\n.include %s\n" % tuple(self.path("top", "work", n) for n in (
                "CDLOUT/mycell.cdl", "I0.subckt")), self.deck(s))
            self.assertEqual(P.step_files(s, "sig")[0].path, self.path("top", "work", "mycell.pins.sig"))
        s = self.load(".", rundir="sim")
        self.assertEqual((s.run.rundir, s.subckt.subckt_file), ("sim", "../I0.subckt"))

    def deck(self, s):
        for name in ("CDLOUT/mycell.cdl", "mycell.pwr.spf"):
            self.write("top/work/" + name, b".SUBCKT mycell A B VDD VSS\n.ENDS\n")
        return D.deck_text(s)

    def test_saved_as_version_2(self):
        s = self.load("work", rundir="sim")
        s.save()
        d = json.loads(self.read("top/emirtool.json"))
        self.assertEqual((d["version"], d["extraction"]["workdir"], d["extraction"]["verif_dir"]), (2, "work", "."))
        back = Setup.load(s.path)
        for name in ("extraction", "config", "subckt", "sig", "vec", "run"):
            self.assertEqual(getattr(back, name), getattr(s, name), name)


if __name__ == "__main__":
    unittest.main()
