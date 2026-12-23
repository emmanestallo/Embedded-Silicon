"""The three folders: work area, verification folder and EMIR folder, end to end against the stubs, and setup files of
version 1, which had one work directory."""
import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import FAKE_CMD, FAKE_VCD2VEC, FAKE_XA, HERE, OUT_FOLDERS, ROOT, VCD, WorkDir  # noqa: E402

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


SPF = "LPE_RUNS/mycell_20261223/mycell_rcbest_125C.pwr.spf"           # what the stub writes, see Area
MADE_BY_STUB = ["LPE_RUNS", "LPE_RUNS/mycell_20261223"]


def golden(name):
    with open(os.path.join(HERE, "golden", name), "rb") as fh:
        return fh.read()


class Area(WorkDir):
    """self.area: a work area that holds the verification folder with the folders of the CDL and GDS files; self.s: the
    setup of the flow in it, EMIR folder `emir_mycell`."""

    def setUp(self):
        super(Area, self).setUp()
        self.area = self.path("workareas", "me")
        self.verif, self.emir = os.path.join(self.area, "verification"), os.path.join(self.area, "emir_mycell")
        for name in OUT_FOLDERS:
            os.makedirs(os.path.join(self.verif, name))
        for name, value in (("FAKE_XCALIBRE_LPE_OUT", ""), ("FAKE_XCALIBRE_LPE_DATE", "20261223"),
                            ("FAKE_VCD2VEC_TRACE", self.path("vec.jsonl")), ("FAKE_XA_TRACE", self.path("xa.jsonl"))):
            os.environ[name] = value                          # restored by the patch of WorkDir
        self.s = s = Setup(Extraction(workdir=self.area, xcalibre=FAKE_CMD, lib="mylib", cell="mycell"),
                           os.path.join(self.area, "emirtool.json"))
        s.extraction.target_pwra = True                     # the EM/IR flow; test_cfg_switch.py has the default
        s.sig.vih, s.sig.voh, s.sig.scope = "0.9", "0.9", "tb.dut.u1"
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

    def dirs(self, top=None):
        top = top or self.verif
        return sorted(os.path.relpath(os.path.join(d, n), top) for d, names, _ in os.walk(top) for n in names)

    def go(self, steps):
        """Summary line of a run of the steps, as the command line does it; self.results: their results."""
        E.write_cfg(self.s.extraction) if "lpe" in steps else None
        jobs = P.build_run(self.s, steps, overwrite=P.targets(self.s, steps))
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
    def test_whole_flow(self):
        self.s.save()
        rc, out = self.emir_py("--prep", "--steps", "cdl,gds,lpe")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertEqual(self.dirs(), sorted(MADE_BY_STUB + list(OUT_FOLDERS)))           # EMIRTool made none
        self.assertEqual([(c["step"], c["cwd"]) for c in self.trace()], [
            ("cdl", self.verif), ("gds", self.verif), ("lpe", self.verif)])
        self.assertEqual(self.trace()[-1]["cfg"].encode(), golden("emir.cfg"))
        self.assertFalse(os.path.exists(self.emir))
        self.assertEqual(self.files(), sorted([
            "emirtool.json", "verification/CDLOUT/mycell.cdl", "verification/STREAMOUT/mycell.gds",
            "verification/emir.cfg", "verification/" + SPF] + ["emirtool_runs/prep/mycell/" + n for n in (
                "cdl.console.log", "gds.console.log", "lpe.console.log", "run.json")]))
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

    def test_config_file_at_the_top_of_the_work_area(self):
        """xcalibre is started in the verification folder and emir.cfg stays at the top of the work area (engineer's
        statement of 2026-12-23): the field Config file is seen from the verification folder."""
        self.s.extraction.cfg_file = "../emir.cfg"
        steps = ["cdl", "gds", "lpe"]
        self.assertEqual(P.validate(self.s, steps)[0], [])
        self.s.save()
        rc, out = self.emir_py("--prep", "--steps", ",".join(steps))
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertEqual(self.read("workareas/me/emir.cfg"), golden("emir.cfg"))
        self.assertEqual([f for f in self.files() if os.path.basename(f) == "emir.cfg"], ["emir.cfg"])
        calls = self.trace()
        self.assertEqual([(c["step"], c["cwd"]) for c in calls], [(s, self.verif) for s in steps])
        self.assertEqual(["-cfg" in c["argv"] for c in calls], [False, False, True])
        self.assertEqual(calls[-1]["argv"][-2:], ["-cfg", "../emir.cfg"])
        self.assertEqual(calls[-1]["cfg"].encode(), golden("emir.cfg"))           # the stub found it there

    def test_the_six_steps_in_one_chain(self):
        self.by_hand()
        self.assertEqual(P.validate(self.s)[0], [])
        self.assertEqual(self.go(list(P.STEPS)), "PREP PASS: 6 of 6 steps ok")
        self.assertEqual(P.confirmations(self.s), [])         # every file is known as the tool's own
        self.assertEqual([f.state for f in P.file_texts(self.s)], ["same"] * 3)
        self.assertEqual(self.go(list(P.STEPS)), "PREP PASS: 6 of 6 steps ok")
        self.assertEqual(self.dirs(), sorted(MADE_BY_STUB + list(OUT_FOLDERS)))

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
        self.assertIn("verification folder: %s (does not exist)"
                      % os.path.join(self.area, "v2"), out)
        for option in ("--workarea", "--workdir"):
            _, out = self.emir_py("--print", option, "../workareas/me", cwd=other)
            self.assertIn("work area: %s (exists)" % self.area, out)


class Defaults(WorkDir):
    """The engineer's case of 2026-12-23: the tool is started inside the work area, no folder option, defaults only."""

    def test_files_of_the_extraction(self):
        self.install()
        os.environ.update(FAKE_XCALIBRE_LPE_OUT="", FAKE_XCALIBRE_LPE_DATE="20261223")
        area, verif = self.path("area"), self.path("area", "verification")
        for name in OUT_FOLDERS:
            os.makedirs(os.path.join(verif, name))

        def emir_py(*args):
            p = subprocess.run(EMIR + list(args), cwd=area, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, timeout=60)
            self.assertEqual((p.returncode, p.stderr), (0, ""), p.stdout)
            return p.stdout.splitlines()
        names = ["--lib", "mylib", "--cell", "mycell"]
        names += ["--target-pwra", "yes"]
        out = emir_py("--print", *names)
        for step in ("cdl", "gds", "lpe"):
            start = "%s (in %s): xcalibre -%s " % (step, verif, step)
            self.assertEqual(len([x for x in out if x.startswith(start)]), 1, out)
        self.assertEqual(os.listdir(area), ["verification"])               # --print writes nothing
        s = Setup(Extraction(workdir=area, lib="mylib", cell="mycell"))
        s.extraction.target_pwra = True
        s.save(os.path.join(area, "emirtool.json"))
        for args in (names, ["--overwrite"]):                              # with and without the names on the command
            self.assertEqual(emir_py("--prep", *args)[-1], "PREP PASS: 3 of 3 steps ok")
        self.assertEqual([(c["step"], c["cwd"]) for c in self.trace()],
                         [(step, verif) for step in ("cdl", "gds", "lpe")] * 2)
        self.assertEqual(sorted(os.listdir(area)), ["emirtool.json", "emirtool_runs", "verification"])
        self.assertEqual(sorted(os.path.relpath(os.path.join(d, n), area) for d, _, found in os.walk(verif)
                                for n in found),
                         ["verification/CDLOUT/mycell.cdl",
                          "verification/" + SPF, "verification/STREAMOUT/mycell.gds", "verification/emir.cfg"])


class Rules(Area):
    def test_verification_folder(self):
        os.rename(self.verif, self.verif + ".away")
        for step in ("cdl", "gds"):
            problems = P.validate(self.s, [step])[0]
            self.assertEqual([p.field for p in problems], ["verif_dir"])
            self.assertEqual(problems[0].text, "verif_dir: the verification folder %s does not exist: "
                             "`xcalibre -config` makes it and is run outside EMIRTool; or correct Work area or "
                             "Verification folder" % self.verif)
        self.assertIn("verif_dir", self.fields(["lpe"]))
        self.assertIn("verif_dir", [p.field for p in E.validate_cfg(self.s.extraction)[0]])
        self.assertEqual(P.folders(self.s)[1][2], "does not exist")
        self.put("file", b"x")
        for name in ("file", ""):
            self.s.extraction.verif_dir = name
            self.assertEqual(self.fields(["cdl"]), ["verif_dir"])

    def test_nothing_is_made_without_the_verification_folder(self):
        self.s.save()
        shutil.rmtree(self.verif)
        for option in ("--print", "--prep", "--write-cfg"):
            rc, out = self.emir_py(option, *([] if option == "--write-cfg" else ["--steps", "cdl,gds,lpe"]))
            self.assertEqual(rc, 1, out)
            text = "problem: verif_dir: the verification folder %s does not exist: `xcalibre -config` makes it"
            self.assertEqual(len([x for x in out if x.startswith(text % self.verif)]), 1, out)
            self.assertEqual((self.files(), self.dirs(self.area)), (["emirtool.json"], []), option)
        self.assertEqual(self.trace(), [])

    def test_missing_output_folder_is_a_warning(self):
        """Whether the wrapper makes the folder is not known: the run starts, the checks of the step decide. The stub
        does not make it and ends with exit code 1."""
        folder = os.path.join(self.verif, "CDLOUT")
        os.rmdir(folder)
        self.s.save()
        text = "cdl_file: the folder %s does not exist. EMIRTool does not create it" % folder
        rc, out = self.emir_py("--print", "--steps", "cdl,gds,lpe")
        self.assertEqual((rc, len([x for x in out if x.startswith("warning: " + text)])), (0, 1), out)
        self.assertFalse([x for x in out if x.startswith("problem: ")])
        rc, out = self.emir_py("--prep", "--steps", "cdl,gds,lpe")
        self.assertEqual((rc, out[-1].split(" -- ")[0]),
                         (1, "PREP FAIL: cdl failed: cdl.exit got 1 expected 0"), out)
        self.assertEqual(self.dirs(), ["STREAMOUT"])
        self.assertEqual([c["step"] for c in self.trace()], ["cdl"])
        warned = lambda steps: [w.field for w in P.validate(self.s, steps)[1] if "EMIRTool does not create" in w.text]
        self.assertEqual((warned(["gds"]), warned(["cdl", "gds"])), ([], ["cdl_file"]))
        self.s.extraction.spf_file = "spf/{cell}.spf"
        self.assertEqual(warned(["cdl", "gds", "lpe"]), ["cdl_file", "spf_file"])
        self.s.extraction.spf_file = "s*/{cell}.spf"          # which folder is meant is known after the step
        self.assertEqual(warned(["cdl", "gds", "lpe"]), ["cdl_file"])

    def test_missing_folder_of_the_config_file_is_a_problem(self):
        ex = self.s.extraction
        ex.cfg_file = "cfg/emir.cfg"
        for found in (P.validate(self.s, ["cdl", "gds", "lpe"])[0], E.validate_cfg(ex)[0]):
            self.assertEqual([p.field for p in found], ["cfg_file"])
            self.assertIn("the folder %s does not exist" % os.path.join(self.verif, "cfg"), found[0].text)
        with self.assertRaises(core.FlowError):
            E.write_cfg(ex)
        self.assertEqual(self.dirs(), sorted(OUT_FOLDERS))
        os.mkdir(os.path.join(self.verif, "cfg"))
        self.assertEqual(self.go(["cdl", "gds", "lpe"]), "PREP PASS: 3 of 3 steps ok")

    def test_no_file_of_the_tool_makes_a_folder_there(self):
        """The EMIR folder, the files of the internal steps, the vector file, the deck and the output of the run."""
        self.by_hand()
        s, new = self.s, "../verification/new/"
        for steps, section, name, value, field in (
                (["subckt"], "subckt", "subckt_file", new + "x", "subckt.subckt_file"),
                (["sig"], "sig", "sig_file", new + "x", "sig.sig_file"),
                (["sig", "vec"], "vec", "vec_file", new + "x", "vec.vec_file"),
                (["sig"], "run", "rundir", "verification/new", "run.rundir")):
            old = getattr(getattr(s, section), name)
            setattr(getattr(s, section), name, value)
            texts = [p.text for p in P.validate(s, steps)[0] if p.field == field]
            self.assertEqual(len(texts), 1, field)
            self.assertIn("EMIRTool makes no folder in the verification folder", texts[0])
            setattr(getattr(s, section), name, old)
        for name, value in (("deck_file", new + "x.sp"), ("output", new + "{run}")):
            old = getattr(s.run, name)
            setattr(s.run, name, value)
            texts = [p.text for p in xarun.validate(s)[0] if p.field == "run." + name]
            self.assertEqual(len(texts), 1, name)
            self.assertIn("EMIRTool makes no folder in the verification folder", texts[0])
            setattr(s.run, name, old)
        os.symlink(self.verif, os.path.join(self.area, "link"))              # by another name of the folder
        self.assertIn("makes no folder", E.no_new_folder(s.extraction, os.path.join(self.area, "link", "new")))
        self.assertEqual(E.no_new_folder(s.extraction, os.path.join(self.area, "verification2")), "")
        s.extraction.verif_dir = "."                                         # one work directory
        self.assertEqual(E.no_new_folder(s.extraction, os.path.join(self.area, "new")), "")

    def test_removed_step(self):
        """--steps with the removed step is a usage error; an old setup file is noted once and saved without it."""
        self.s.save()
        for steps in ("config", "cdl,config"):
            p = subprocess.run(EMIR + ["--prep", "--steps", steps], cwd=self.area, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
            self.assertEqual((p.returncode, p.stdout), (2, ""))
            self.assertIn("the step config was removed in version 0.4.0: the verification folder is expected to exist",
                          p.stderr)
        d = json.loads(self.read("workareas/me/emirtool.json"))
        self.assertNotIn("config", d)
        d["config"] = {"selected": True, "tech": "mynode"}
        self.put("emirtool.json", json.dumps(d).encode())
        rc, out = self.emir_py("--prep", "--steps", "cdl,gds,lpe")           # writes the cfg hash: the file is saved
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertEqual([x for x in out if "removed" in x], [
            "note: setup %s: the step config was removed in version 0.4.0: the verification folder is expected to exist"
            % os.path.join(self.area, "emirtool.json")])
        self.assertNotIn("config", json.loads(self.read("workareas/me/emirtool.json")))

    def test_empty_emir_folder(self):
        self.by_hand()
        self.assertEqual(self.go(["cdl", "gds", "lpe"]), "PREP PASS: 3 of 3 steps ok")
        self.s.run.rundir = ""
        for step in ("subckt", "sig", "vec"):
            self.assertIn("run.rundir", self.fields([step]), step)
        for steps in (["cdl"], ["gds"], ["lpe"], ["cdl", "gds", "lpe"]):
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

    def test_ciw_lines_hold_the_absolute_path(self):
        self.assertIn('"%s"' % os.path.join(self.emir, "mycell.pins.sig"), P.ciw_lines(self.s)[1])

    def test_step_commands(self):
        """The internal steps start in the work area and name the files from there."""
        self.assertEqual([a for a in P.step_command(self.s, "subckt") if a.startswith(("--cdl", "--spf", "--out"))], [
            "--cdl=verification/CDLOUT/mycell.cdl",
            "--spf=verification/LPE_RUNS/mycell_%s/mycell_rcbest_125C.pwr.spf" % ("[0-9]" * 8),
            "--out=emir_mycell/I0.subckt"])
        self.assertEqual([P.step_dir(self.s, s) for s in P.STEPS],
                         [self.verif] * 3 + [self.area] * 2 + [self.emir])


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
             "config": {"tech": "mynode", "cdslib": "../cds.lib", "config_output": ".config"},      # removed in 0.4.0
             "vec": {"vcd2vec": "vcd2vec", "vcd_file": "{cell}.vcd"},
             "run": dict({"rundir": "", "mode": "emir", "tran_step": "10n", "tran_stop": "2.5u",
                          "models": "models.list", "supplies": [["VSS", "0", False], ["VDD", "0.9", True]]}, **run)}
        self.write("top/emirtool.json", json.dumps(d).encode())
        return Setup.load(self.path("top", "emirtool.json"))

    def test_one_directory(self):
        s = self.load("work")
        work = self.path("top", "work")
        self.assertEqual((s.extraction.verif_dir, s.run.rundir), (".", "."))
        self.assertEqual([core.command_line(P.step_command(s, x)) for x in ("cdl", "vec")], [
            "xcalibre -cdl -lib mylib -cell mycell -view schematic -s ./CDLOUT/mycell.cdl",
            "vcd2vec -nvcd mycell.vcd -nsig mycell.sig -nvec mycell.vec"])
        argv = P.step_command(s, "subckt")
        for word in ("--cdl=./CDLOUT/mycell.cdl", "--spf=LPE_RUNS/mycell_%s/mycell_rcbest_125C.pwr.spf" % ("[0-9]" * 8),
                     "--out=I0.subckt"):
            self.assertIn(word, argv)
        self.assertEqual([P.step_dir(s, x) for x in P.STEPS], [work] * 6)
        self.assertEqual((E.run_dir(s.extraction), xarun.run_dir(s)), (
            os.path.join(work, "emirtool_runs/prep/mycell"), os.path.join(work, "emirtool_runs/xa/mycell/emir")))
        s.extraction.spf_file = "mycell.pwr.spf"
        for name in ("CDLOUT/mycell.cdl", "mycell.pwr.spf"):
            self.write("top/work/" + name, b".SUBCKT mycell A B VDD VSS\n.ENDS\n")
        self.assertEqual((D.rundir(s), D.deck_path(s)), (work, os.path.join(work, "mycell_emir.sp")))
        for mode in ("initial", "emir"):
            s.run.mode, s.run.use_vec = mode, True
            self.assertEqual(D.deck_text(s).encode(), golden(mode + ".sp"))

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

    def test_saved_as_version_4(self):
        s = self.load("work", rundir="sim")
        s.save()
        d = json.loads(self.read("top/emirtool.json"))
        self.assertEqual((d["version"], d["extraction"]["workdir"], d["extraction"]["verif_dir"]), (4, "work", "."))
        back = Setup.load(s.path)
        for name in ("extraction", "subckt", "sig", "vec", "run"):
            self.assertEqual(getattr(back, name), getattr(s, name), name)


if __name__ == "__main__":
    unittest.main()
