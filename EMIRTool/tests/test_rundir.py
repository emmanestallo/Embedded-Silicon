"""The EMIR folder with the placeholders {cell} and {lib}: one setup file for every block folder emir_runs/<cell>.

The window tests are offscreen, as in test_gui.py, and skipped without a Qt binding; the others need none."""
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

import test_gui
from common import ROOT, FlowDir
from test_gui import GuiBase

from emirtool import blockfiles as F
from emirtool import core, results, xarun
from emirtool import deck as D
from emirtool import prep as P
from emirtool import runner as R
from emirtool.setup import Setup

DEFAULT = "emir_runs/{cell}"
NO_CELL = "run.rundir: {cell} has no value: choose the cell (--cell NAME)"
RUN, RESULTS, FILES = 1, 3, 4
IN_FOLDER = ("subckt", "sig", "vec")                  # the steps with files in the EMIR folder


class Blocks(object):
    """Mixin of FlowDir: the engineer's layout, the folders `verification` and `emir_runs/<block>` in the work area."""

    def layout(self, *cells):
        self.s.extraction.verif_dir = "verification"
        self.s.run.rundir, self.s.run.mode = DEFAULT, "emir"
        os.makedirs(self.path("verification"), exist_ok=True)
        for cell in cells:
            self.block(cell)

    def block(self, cell):
        """The input files of a block and what the preprocessing of its cell leaves."""
        for name in ("xa.cfg", "models.list", "rules.tcl", "ra.ratcl"):
            self.write("emir_runs/%s/%s" % (cell, name), self.read(name))
        pins = b".SUBCKT %s A B VDD VSS\n.ENDS\n" % cell.encode()
        self.write("emir_runs/%s/I0.subckt" % cell, b"XI0 A B VDD VSS %s\n" % cell.encode())
        self.write("verification/CDLOUT/%s.cdl" % cell, pins)
        self.write("verification/%s.pwr.spf" % cell, b"*|DSPF 1.0\n" + pins)

    def emir(self, *parts):
        return self.path("emir_runs", *parts)


class Folder(Blocks, FlowDir):
    def set(self, rundir, **design):
        self.s.apply(dict(design, **{"run.rundir": rundir}))

    def own(self, issues):
        return [i.text for i in issues if i.field == "run.rundir"]

    def test_expansion(self):
        self.s.extraction.lib = "mylib"
        for text, want in ((DEFAULT, "emir_runs/blk_a"), ("{lib}/{cell}", "mylib/blk_a"), ("{cell}", "blk_a"),
                           ("{lib}_{cell}/{cell}", "mylib_blk_a/blk_a"), ("sim", "sim"), (".", ""),
                           (self.path("x", "{cell}"), "x/blk_a"), (self.path("x"), "x"), ("../{cell}/..", "..")):
            self.set(text, cell="blk_a")
            self.assertEqual(D.rundir(self.s), os.path.normpath(self.path(want)), text)
            self.assertEqual(self.s.run.rundir, text)
        with mock.patch.dict(os.environ, {"HOME": self.path("home")}):
            self.set("~/{cell}")
            self.assertEqual(D.rundir(self.s), self.path("home", "blk_a"))
            self.set("{cell}", cell="~")                                  # `~` of a value is a plain character
            self.assertEqual(D.rundir(self.s), self.path("~"))
        self.set("{cell}", cell="{lib}")                                  # a value is not expanded again
        self.assertEqual(D.rundir(self.s), self.path("{lib}"))

    def refused(self, text):
        """The one problem on run.rundir, in every view and without an exception out of any."""
        with self.assertRaises(core.FlowError) as e:
            D.rundir(self.s)
        self.assertEqual(str(e.exception), text)
        for steps in [[step] for step in IN_FOLDER] + [list(IN_FOLDER), list(P.STEPS)]:
            self.assertEqual(self.own(P.validate(self.s, steps)[0]), [text], steps)
            with self.assertRaises(core.FlowError):
                P.build_run(self.s, steps)
        self.assertEqual(self.own(xarun.validate(self.s)[0]), [text])
        with self.assertRaisesRegex(core.FlowError, re.escape(text)):
            xarun.prepare(self.s, True)
        plan = xarun.plan(self.s)
        self.assertEqual((plan.rundir, plan.argv, plan.deck_text, plan.errors), ("", [], "", [text]))
        self.assertEqual(xarun.confirmations(self.s), [])
        with self.assertRaisesRegex(core.FlowError, re.escape(text)):
            results.default_folder(self.s)
        self.assertEqual(P.folders(self.s)[-1], ("run.rundir", "", "not named: " + text.partition(": ")[2]))
        for step in P.STEPS:
            P.step_files(self.s, step)
        self.assertEqual([t.text for t in P.file_texts(self.s, ["subckt", "sig"])], [None, None])

    def test_other_braces(self):
        for text, why in (("emir_runs/{mode}", "unknown placeholder '{mode}'"),
                          ("{run}", "unknown placeholder '{run}'"), ("x{}", "unknown placeholder '{}'"),
                          ("x/{cell", "stray brace '{'"), ("{cell}}", "stray brace '}'")):
            self.set(text)
            self.refused("run.rundir: %s (allowed: {cell}, {lib})" % why)

    def test_empty_name(self):
        """Never the folder emir_runs itself or the work area."""
        self.layout("mycell")
        for cell in ("", "  "):
            for text in (DEFAULT, "{cell}", self.emir("{cell}"), "{lib}/{cell}"):
                self.set(text, cell=cell)
                self.refused(NO_CELL)
        self.set("{lib}/{cell}", cell="mycell", lib="")
        self.refused("run.rundir: {lib} has no value: choose the library (--lib NAME)")
        self.set(DEFAULT)                                                 # the library is not used
        self.assertEqual(self.own(xarun.validate(self.s)[0]), [])
        self.set("emir_runs/mycell", cell="")
        self.assertEqual(D.rundir(self.s), self.emir("mycell"))

    def test_name_that_leaves_the_folder(self):
        for name in ("..", ".", "../x", "a/b", "/abs", "a/", "../../etc"):
            self.set(DEFAULT, cell=name, lib="mylib")
            self.refused("run.rundir: the cell '%s' is not the name of one folder" % name)
            self.set("{lib}/{cell}", cell="mycell", lib=name)
            self.refused("run.rundir: the library '%s' is not the name of one folder" % name)
        for name in ("..a", "a..b", "a.b"):
            self.set(DEFAULT, cell=name)
            self.assertEqual(D.rundir(self.s), self.emir(name))

    def test_expanded_folder_passes_the_checks_of_a_typed_one(self):
        """The same cases with the folder typed and with the folder from the cell: the same issues."""
        self.layout("mycell")
        self.write("emir_runs/file", b"x\n")
        for name, state, run, step in (
                ("mycell", "exists", [], []),
                ("gone", "not there: made with its first file", ["the EMIR folder %s does not exist"], []),
                ("file", "not a folder", ["%s is not a folder"], ["%s is not a folder"]),
                ("a b", "not there: made with its first file", ["the EMIR folder %s does not exist"], [])):
            for text, cell in ((DEFAULT, name), ("emir_runs/" + name, "mycell")):
                self.set(text, cell=cell)
                path = self.emir(name)
                self.assertEqual(P.folders(self.s)[-1], ("run.rundir", path, state))
                problems, warnings = xarun.validate(self.s)
                self.assertEqual(self.own(problems), ["run.rundir: " + t % path for t in run], text)
                white = ["run.rundir holds white space: %r" % ("emir_runs/" + name)] if " " in name else []
                self.assertEqual(self.own(warnings), white)
                problems, warnings = P.validate(self.s, ["sig"])
                self.assertEqual((self.own(problems), self.own(warnings)), (
                    ["run.rundir: " + t % path for t in step], white))
        for text, cell in ((DEFAULT, "a\nb"), ("emir_runs/a\nb", "mycell")):
            self.set(text, cell=cell)
            for problems in (xarun.validate(self.s)[0], P.validate(self.s, ["vec"])[0]):
                self.assertEqual(self.own(problems), [
                    "run.rundir holds a line break or control character: %r" % self.emir("a\nb")])
        for text in ("verification/{cell}", "verification/mycell"):
            self.set(text, cell="mycell")
            found = self.own(P.validate(self.s, ["sig"])[0])
            self.assertEqual(len(found), 1)
            self.assertIn("%s does not exist, and EMIRTool makes no folder in the verification folder"
                          % self.path("verification", "mycell"), found[0])

    def test_everything_follows_the_cell(self):
        self.layout("mycell", "blk_a")
        for cell in ("mycell", "blk_a"):
            self.s.extraction.cell = cell
            os.makedirs(self.emir(cell, "emir", cell, "run001"))
            self.assertEqual(xarun.validate(self.s)[0], [])
            plan = xarun.plan(self.s)
            self.assertEqual((plan.rundir, plan.deck_path, plan.output, plan.errors), (
                self.emir(cell), self.emir(cell, cell + "_emir.sp"), self.emir(cell, "emir", cell, "run002"), []))
            self.assertIn(".include ../../verification/CDLOUT/%s.cdl\n.include I0.subckt\n" % cell, plan.deck_text)
            self.assertEqual(results.default_folder(self.s), self.emir(cell, "emir", cell, "run001"))
            self.assertEqual(P.step_dir(self.s, "vec"), self.emir(cell))
            self.assertIn("--out=emir_runs/%s/I0.subckt" % cell, P.step_command(self.s, "subckt"))
            job = xarun.build_job(self.s, xarun.prepare(self.s))
            self.assertEqual(R.JobRunner().run_all([job])[0].status, "ok")
        self.assertEqual([c["cwd"] for c in self.lines("xa.jsonl")], [self.emir("mycell"), self.emir("blk_a")])
        self.assertEqual(self.s.run.rundir, DEFAULT)

    def test_step_makes_the_folder_of_the_cell(self):
        self.layout()
        self.s.extraction.cell = "blk_a"
        self.s.vec.vcd_file, self.s.sig.sig_file = self.path("mycell.vcd"), self.write("x.sig", b"x\n")
        self.assertEqual(P.validate(self.s, ["vec"])[0], [])
        self.assertFalse(os.path.exists(self.emir()))
        self.assertEqual([r.status for r in R.JobRunner().run_all(P.build_run(self.s, ["vec"]), chain=True)], ["ok"])
        self.assertEqual(os.listdir(self.emir()), ["blk_a"])
        self.assertEqual([c["cwd"] for c in self.lines("vec.jsonl")], [self.emir("blk_a")])


class SetupFile(FlowDir):
    def load(self, d):
        self.write("emirtool.json", json.dumps(d).encode())
        return Setup.load(self.path("emirtool.json"))

    def test_default(self):
        new = Setup.new(self.path("emirtool.json"))
        self.assertEqual(new.run.rundir, DEFAULT)
        new.extraction.cell = "blk_a"
        self.assertEqual(D.rundir(new), os.path.join(F.root_of(self.d), "blk_a"))      # the folder of the tab Files

    def test_round_trip(self):
        self.s.extraction.lib = "mylib"
        for text in (DEFAULT, "{lib}/{cell}", self.path("x", "{cell}"), "sim", ""):
            self.s.run.rundir = text
            back = Setup.load(self.s.save())
            self.assertEqual(back.run.rundir, text)
            back.save()
            self.assertEqual(json.loads(self.read("emirtool.json"))["run"]["rundir"], text)

    def test_empty_stays_not_named(self):
        for version in (2, 3, 4):
            s = self.load({"version": version, "extraction": {"cell": "mycell"}, "run": {"rundir": ""}})
            self.assertEqual(s.run.rundir, "")
            self.assertEqual(P.folders(s)[-1], ("run.rundir", "", "not named"))
            self.assertIn("run.rundir is empty", str(xarun.validate(s)[0]))

    def test_file_without_the_key(self):
        """Only a file edited by hand: every version that writes 2 to 4 writes the key."""
        for version in (2, 3, 4):
            for run in ({}, {"run": None}, {"run": {"temp": "25"}}, {"run": {"rundir": None}}):
                self.assertEqual(self.load(dict({"version": version}, **run)).run.rundir, DEFAULT)

    def test_version_1(self):
        """An absent or empty run directory was the work directory, whatever the default is now."""
        for work in (".", "work"):
            folder = os.path.normpath(self.path(work))
            for run in ({}, {"run": None}, {"run": {}}, {"run": {"rundir": None}}, {"run": {"rundir": ""}}):
                for version in ({"version": 1}, {}):
                    s = self.load(dict(version, extraction={"workdir": work, "cell": "mycell"}, **run))
                    self.assertEqual((s.run.rundir, D.rundir(s)), (".", folder), run)
                    self.assertEqual((s.subckt.subckt_file, s.vec.vec_file), ("I0.subckt", "{cell}.vec"))
            s = self.load({"version": 1, "extraction": {"workdir": work, "cell": "mycell"}, "run": {"rundir": "sim"}})
            self.assertEqual(D.rundir(s), self.path("sim"))


class CommandLine(Blocks, FlowDir):
    def emir_py(self, *args):
        p = subprocess.run([sys.executable, os.path.join(ROOT, "emir.py")] + list(args), cwd=self.d,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(p.stderr, "")
        return p.returncode, p.stdout.splitlines()

    def test_option(self):
        self.layout("mycell", "blk_a")
        self.s.run.rundir = "sim"
        self.s.save()
        before = self.read("emirtool.json")
        rc, out = self.emir_py("--run", "--rundir", DEFAULT, "--cell", "blk_a")
        self.assertEqual(rc, 0, out)
        self.assertTrue(out[-1].startswith("RUN PASS: "), out)
        self.assertEqual([c["cwd"] for c in self.lines("xa.jsonl")], [self.emir("blk_a")])
        rc, out = self.emir_py("--print-run", "--rundir", DEFAULT, "--cell", "mycell")
        self.assertEqual(rc, 0, out)
        self.assertIn("EMIR folder: %s (exists)" % self.emir("mycell"), out)
        self.assertEqual(self.read("emirtool.json"), before)              # an override is not saved

    def test_problems(self):
        self.layout("mycell")
        self.s.save()
        for args, text in ((["--cell", ""], NO_CELL),
                           (["--cell", "a/b"], "run.rundir: the cell 'a/b' is not the name of one folder"),
                           (["--cell", "blk_a"], "run.rundir: the EMIR folder %s does not exist" % self.emir("blk_a")),
                           (["--rundir", "{mode}"],
                            "run.rundir: unknown placeholder '{mode}' (allowed: {cell}, {lib})")):
            for mode in ("--print-run", "--run"):
                rc, out = self.emir_py(mode, *args)
                self.assertEqual((rc, out.count("problem: " + text)), (1, 1), out)
        rc, out = self.emir_py("--print", "--steps", "subckt,sig,vec", "--cell", "")
        self.assertEqual((rc, out.count("problem: " + NO_CELL)), (1, 1), out)
        self.assertEqual(self.emir_py("--results", "--cell", "")[0], 1)
        self.assertEqual(self.lines("xa.jsonl"), [])

    def test_new_setup(self):
        os.makedirs(self.emir("blk_a"))
        rc, out = self.emir_py("--print-run", "--cell", "blk_a")
        self.assertIn("EMIR folder: %s (exists)" % self.emir("blk_a"), out)
        rc, out = self.emir_py("--print-run")
        self.assertIn("EMIR folder: not named: {cell} has no value: choose the cell (--cell NAME)", out)

    def test_help(self):
        text = " ".join(" ".join(self.emir_py("--help")[1]).split())
        self.assertIn("{cell} and {lib} are replaced", text)
        self.assertIn(DEFAULT, text)


class Window(Blocks, GuiBase):
    @classmethod
    def setUpClass(cls):
        super(Window, cls).setUpClass()
        test_gui.setUpModule()                                            # SkipTest without a Qt binding

    def hint(self):
        """The line under the field and the path in its tooltip."""
        lab = self.win.folder_states["run.rundir"]
        return lab.full_text(), lab.toolTip().split("\n")[0]

    def test_folder_follows_the_cell(self):
        """One setup for two blocks: type the placeholder once, then pick the cell."""
        self.layout("mycell", "blk_a")
        self.libs({"mylib": {"mycell": "layout", "blk_a": "layout", "blk_b": "layout"}})
        for cell in ("mycell", "blk_a"):
            self.write("emir_runs/%s/emir/%s/run001/xa-NETA_irms.ascii" % (cell, cell), b"x")
        w = self.flow(rundir="", mode="emir")
        w.tabs.setCurrentIndex(RUN)
        self.assertEqual(self.hint()[0], "not named")
        self.type("run.rundir", DEFAULT)
        for cell in ("mycell", "blk_a"):
            w.tabs.setCurrentIndex(RUN)
            self.field("cell")._picked(cell)                              # an entry of the list of Cell
            self.settle()
            self.assertEqual((w.problems, self.hint()), ([], ("exists", self.emir(cell))))
            self.assertEqual((self.field("run.rundir").text(), w.setup.run.rundir), (DEFAULT, DEFAULT))
            tab = w.run_tab
            self.assertIn("deck of %s\n" % cell, tab.deck.text())
            self.assertIn(".include ../../verification/CDLOUT/%s.cdl\n.include I0.subckt\n" % cell, tab.deck.text())
            self.assertIn("Output directory: %s\n" % self.emir(cell, "emir", cell, "run002"), tab.notes.text())
            self.assertIn(" %s_emir.sp -o emir/%s/run002/xa -c xa.cfg" % (cell, cell), tab.command.text())
            self.assertEqual(tab.states["run.ratcl"].path.full_text(), self.emir(cell, "ra.ratcl"))
            w.tabs.setCurrentIndex(FILES)
            self.assertIs(w.files.tree.currentItem(), w.files.tree.blocks[cell])
            w.tabs.setCurrentIndex(RESULTS)
            w.results.last_btn.click()
            self.assertEqual(w.results.view.folder.text(), self.emir(cell, "emir", cell, "run001"))
        self.saved()
        self.assertEqual(json.loads(self.read("emirtool.json"))["run"]["rundir"], DEFAULT)

    def test_run_starts_in_the_folder_of_the_cell(self):
        self.layout("mycell", "blk_a")
        w = self.flow(rundir=DEFAULT, mode="emir")
        w.tabs.setCurrentIndex(RUN)
        self.type("cell", "blk_a")
        self.assertEqual(w.problems, [])
        self.run_to_end()
        self.assertIn("RUN PASS", self.status())
        self.assertEqual([c["cwd"] for c in self.lines("xa.jsonl")], [self.emir("blk_a")])
        self.assertTrue(os.path.isfile(self.emir("blk_a", "blk_a_emir.sp")))
        self.assertFalse(os.path.exists(self.emir("mycell", "emir")))

    def test_cell_without_a_folder(self):
        self.layout("mycell")
        w = self.flow(rundir=DEFAULT, mode="emir")
        w.tabs.setCurrentIndex(RUN)
        self.type("cell", "blk_b")
        self.assertIn("run.rundir: the EMIR folder %s does not exist" % self.emir("blk_b"),
                      [p.text for p in w.problems])
        self.assertEqual(self.hint(), ("not there: made with its first file", self.emir("blk_b")))
        self.assertTrue(self.field("run.rundir").property("error"))
        for cell, text in (("", NO_CELL), ("..", "run.rundir: the cell '..' is not the name of one folder")):
            self.type("cell", cell)
            self.assertEqual([p.text for p in w.problems if p.field == "run.rundir"], [text])
            self.assertEqual(self.hint()[0], "not named: " + text.partition(": ")[2])
            self.assertFalse(w.panel.run_btn.isEnabled())
            for k in (0, RESULTS, FILES, RUN):                            # no tab raises
                w.tabs.setCurrentIndex(k)
        self.assertEqual(sorted(os.listdir(self.emir())), ["mycell"])

    def test_new_setup(self):
        self.open()
        self.assertEqual(self.field("run.rundir").text(), DEFAULT)
        self.assertEqual(self.hint()[0], "not named: " + NO_CELL.partition(": ")[2])
        os.makedirs(self.emir("blk_a"))
        self.type("cell", "blk_a")
        self.assertEqual(self.hint(), ("exists", self.emir("blk_a")))
        tip = self.field("run.rundir").toolTip()
        for text in ("{cell} and {lib} are replaced", "Default: %s" % DEFAULT, "command line: --rundir"):
            self.assertIn(text, tip)


if __name__ == "__main__":
    unittest.main()
