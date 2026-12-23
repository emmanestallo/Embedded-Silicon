"""The window (emirtool.gui): offscreen Qt, synthetic names, the stubs in tests/ as the external commands.

Run:  cd EMIRTool && QT_QPA_PLATFORM=offscreen python3 -m unittest tests/test_gui.py
Asserts on the Setup object, widget state and files, not on pixels. Qt messages, exceptions raised in slots and
everything written to sys.stderr during a test are collected; a test fails when any appeared. Without a Qt binding
every test is skipped. test_forms_fit_the_default_size and test_room_for_names_commands_and_keys depend on the fonts.
"""
import atexit
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from contextlib import redirect_stderr
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import FAKE_CMD, GOLDEN, ROOT, FlowDir, alive, wait_for  # noqa: E402

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_CFG = tempfile.TemporaryDirectory(prefix="emir gui cfg ")
atexit.register(_CFG.cleanup)
os.environ["XDG_CONFIG_HOME"] = _CFG.name            # the theme must not touch the user's settings

try:
    from PyQt5 import QtCore, QtTest, QtWidgets
    QT_ERROR = None
except Exception as e:
    QT_ERROR = e

from emirtool import core, subckt, xarun  # noqa: E402
from emirtool import deck as D  # noqa: E402
from emirtool import extract as E  # noqa: E402
from emirtool import prep as P  # noqa: E402
from emirtool import vcd2vec as V  # noqa: E402
from emirtool import xa as XA  # noqa: E402
from emirtool import xcalibre as X  # noqa: E402
from emirtool.setup import Setup  # noqa: E402

# messages of the offscreen platform plugin itself
IGNORED_QT = ("This plugin does not support propagateSizeHints()", "This plugin does not support raise()",
              "This plugin does not support grabbing the keyboard")
APP = None
FLOW_CFG = [[k, "YES" if k == X.PWRA_KEY else v] for k, v in X.cfg_defaults()]          # the table of ready()


def setUpModule():
    global APP
    if QT_ERROR is not None:
        raise unittest.SkipTest("no Qt binding: %s" % QT_ERROR)
    QtCore.QSettings.setPath(QtCore.QSettings.Format.NativeFormat, QtCore.QSettings.Scope.UserScope, _CFG.name)
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
    APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test_gui"])
    from emirtool.gui import theme
    theme.apply(APP, "dark", persist=False)


def spin(cond, timeout=20.0):
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        APP.processEvents()
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out")


class GuiBase(FlowDir):
    def setUp(self):
        super(GuiBase, self).setUp()
        self.noise = []
        self.stderr = io.StringIO()
        redirect = redirect_stderr(self.stderr)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        old = QtCore.qInstallMessageHandler(self._qt_message)
        self.addCleanup(QtCore.qInstallMessageHandler, old)
        hook, sys.excepthook = sys.excepthook, self._exception
        self.addCleanup(setattr, sys, "excepthook", hook)
        self.asked = []                              # (title, text) of the questions
        self.answers = []                            # keys to answer with, in order
        self.shown = []                              # (title, text) of the text dialogs
        self.notes = []                              # their notes, same order
        self.file = ""                               # what the file dialog returns
        self.win = None
        self.setup_path = self.path("emirtool.json")

    def tearDown(self):
        if self.win is not None:
            if self.win.running:
                self.answers = ["stop"]
            if self.win.isVisible():
                self.win.close()
            self.win.deleteLater()
            APP.sendPostedEvents(None, 0)
            APP.processEvents()
        self.assertEqual((self.noise, self.stderr.getvalue()), ([], ""))
        super(GuiBase, self).tearDown()

    def _qt_message(self, mode, context, message):
        if not any(m in message for m in IGNORED_QT):
            self.noise.append(message)

    def _exception(self, tp, val, tb):
        self.noise.append("".join(traceback.format_exception(tp, val, tb)))

    def open(self, **overrides):
        """The window on emirtool.json of the work directory, dialogs replaced."""
        from emirtool.gui.app import open_setup
        from emirtool.gui.mainwindow import MainWindow
        w = self.win = MainWindow(open_setup(self.setup_path, overrides))

        def ask(title, text, choices):
            self.asked.append((title, text))
            key = self.answers.pop(0)
            self.assertIn(key, [k for k, _ in choices])
            return key
        w.ask = ask
        w.choose_file = lambda title, start, directory=False: self.file
        w.show_text = lambda title, text, note="": (self.shown.append((title, text)), self.notes.append(note))
        w.show()
        APP.processEvents()
        return w

    def ready(self, **overrides):
        """A window whose setup can run with the stub."""
        return self.open(**dict({"xcalibre": FAKE_CMD, "lib": "mylib", "cell": "mycell",
                                 "verif_dir": ".",
                                 "target_pwra": True, "spf_file": "./{cell}.pwr.spf"}, **overrides))

    def flow(self, *steps, **run):
        """A window on the complete setup of the flow: `steps` are checked, run: fields of the Run tab."""
        for step in P.STEPS:
            P.set_step(self.s, step, step in steps)
        self.s.apply(dict(("run." + k, v) for k, v in run.items()))
        self.s.save(self.setup_path)
        return self.open()

    def on_run_tab(self, **run):
        """... with the files of the preprocessing in place, on the Run tab."""
        self.extracted()
        w = self.flow(**dict({"mode": "emir"}, **run))
        w.tabs.setCurrentIndex(1)
        return w

    def type(self, field, text):
        """Go to a field and replace its text with the keyboard."""
        self.win.jump(field)
        edit = self.field(field)
        edit.selectAll()
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key.Key_Delete)
        QtTest.QTest.keyClicks(edit, text)
        self.settle()

    def settle(self):
        """What the timer does shortly after an edit."""
        if self.win._refresh_timer.isActive():
            self.win.refresh()

    def field(self, name):
        """The widget of a field, the one on screen when there are several."""
        found = self.win.binder.widgets[name]
        return next((w for w in found if w.isVisible()), found[0])

    def check_step(self, step, on):
        self.win.prep.table.item(P.STEPS.index(step), 0).setCheckState(
            QtCore.Qt.CheckState.Checked if on else QtCore.Qt.CheckState.Unchecked)
        self.settle()

    def preview(self, step):
        self.win.prep.select(step)
        return self.win.prep.previews[step]

    def run_to_end(self):
        self.win.panel.run_btn.click()
        self.assertTrue(self.win.running, self.win.statusBar().currentMessage())
        spin(lambda: not self.win.running)

    def rows(self):
        """(first column, status, result) of the table on screen."""
        t = self.win.panel.tables[self.win.current()]
        return [tuple(t.item(r, c).text() for c in (0, t.first, t.first + 2)) for r in range(t.rowCount())]

    def status(self):
        return self.win.statusBar().currentMessage()

    def badge(self):
        return self.win.badge.text()

    def saved(self):
        spin(lambda: not self.win._dirty)
        return json.loads(self.read("emirtool.json"))["extraction"]

    def cfg_text(self):
        """The text the button Text… shows."""
        self.win.prep.cfg.buttons["Text…"].click()
        self.assertEqual(self.shown[-1][0], "Config file")
        return self.shown[-1][1]

    def pwra_row(self, value):
        """Set TARGET_PWRA with a key on its cell in the config table."""
        w = self.win
        w.tabs.setCurrentIndex(0)
        w.prep.select("lpe")
        t, row = w.prep.cfg.table, [p[0] for p in w.setup.extraction.cfg].index(X.PWRA_KEY)
        if t.item(row, 1).text() != value:
            t.setCurrentCell(row, 1)
            t.setFocus()
            QtTest.QTest.keyClick(t, QtCore.Qt.Key.Key_Space)
            self.settle()
        self.assertEqual(t.item(row, 1).text(), value)

    def pairs(self):
        """The cfg table as shown."""
        t = self.win.prep.cfg.table
        return [[t.item(r, 0).text(), t.item(r, 1).text()] for r in range(t.rowCount())]


class Form(GuiBase):
    """The Preprocessing tab and what both tabs share."""

    def test_default_window(self):
        w = self.open()
        ex = w.setup.extraction
        self.assertEqual([w.tabs.tabText(k) for k in range(w.tabs.count())], ["Preprocessing", "Run",
                                                                                  "Results", "Files"])
        t = w.prep.table
        self.assertEqual([t.item(r, 0).text() for r in range(t.rowCount())], [P.TITLES[s] for s in P.STEPS])
        self.assertEqual([s for r, s in enumerate(P.STEPS) if t.item(r, 0).checkState()
                          == QtCore.Qt.CheckState.Checked], list(X.STEPS))
        for step in X.STEPS:
            self.assertEqual(self.preview(step).text(), E.command_line(E.step_command(ex, step)))
        with open(GOLDEN) as fh:
            self.assertEqual(self.cfg_text(), fh.read().replace("TARGET_PWRA: YES", "TARGET_PWRA: NO"))
        self.assertEqual(self.pairs(), X.cfg_defaults())
        self.assertEqual(self.field("workdir").text(), self.d)
        time.sleep(0.6)
        APP.processEvents()
        self.assertFalse(os.path.exists(self.setup_path))                 # nothing written before the first edit
        self.assertFalse(os.path.exists(self.path("emirtool_runs")))

    def test_steps(self):
        """Checking a step changes the setup, selecting it shows its form."""
        w = self.ready()
        for step in P.STEPS:
            on = not P.step_on(w.setup, step)
            self.check_step(step, on)
            self.assertEqual(P.step_on(w.setup, step), on, step)
            w.prep.select(step)
            visible = [s for s in P.STEPS if w.prep.pages[s].isVisible()]
            self.assertEqual((w.prep.step(), visible), (step, [step]))
            self.assertTrue(w.prep.previews[step].isVisible())
        self.assertEqual(P.selected_steps(w.setup), ["subckt", "sig", "vec"])
        self.assertEqual(P.selected_steps(Setup.load(self.setup_path)) if w.save() else [],
                         ["subckt", "sig", "vec"])

    def test_every_field_has_a_widget_and_writes_its_setting(self):
        w = self.ready()
        d = json.loads(w.setup.dumps(self.d))
        hidden = {"extraction.steps", "extraction.extra_args", "extraction.cfg", "extraction.cfg_written_sha256"}
        want = set()
        for section in ("extraction", "subckt", "sig", "vec", "run"):
            for name in d[section]:
                if name != "selected" and "%s.%s" % (section, name) not in hidden:
                    want.add(name if section == "extraction" else "%s.%s" % (section, name))
        want |= set("extra_args:" + s for s in X.STEPS)
        self.assertEqual(set(w.binder.widgets), want)
        self.assertEqual([len(w.binder.widgets["xcalibre"])], [3])
        w.jump("run.temp")
        self.field("run.use_vec").click()
        self.assertTrue(w.setup.run.use_vec)
        self.settle()
        kinds = {}
        for key, widgets in sorted(w.binder.widgets.items()):
            kind = type(widgets[0]).__name__
            kinds[kind] = kinds.get(kind, 0) + 1
            if kind in ("FieldEdit", "PickEdit", "TextBox"):
                self.type(key, "x_" + key.replace(":", "").replace(".", "_"))
                got = w.setup.get(key)
                if key == "workdir":
                    self.assertTrue(os.path.isabs(got), key)
                    got = os.path.basename(got)
                self.assertEqual(got, "x_" + key.replace(":", "").replace(".", "_"), key)
        self.assertEqual(kinds, {"FieldEdit": len(want) - 14, "PickEdit": 3, "TextBox": 6, "CheckField": 1,
                                 "ChoiceField": 1,
                                 "RadioField": 1, "RowsField": 2})      # the last four: below and in RunTab
        w.jump("run.temp")
        self.field("run.model_syntax").setCurrentIndex(1)
        self.field("run.model_syntax").activated.emit(1)
        self.assertEqual(w.setup.run.model_syntax, "spice")
        self.assertEqual(json.loads(w.setup.dumps(self.d))["sig"]["scope"], "x_sig_scope")

    def test_corner_has_a_list(self):
        w = self.ready()
        w.jump("corner")
        self.assertEqual(self.field("corner").names, ["rcbest", "rcworst", "typical"])
        self.field("corner")._picked("typical")
        self.assertEqual(w.setup.extraction.corner, "typical")
        self.type("corner", "slow")                                       # any other text is accepted, with a warning
        self.assertEqual(w.setup.extraction.corner, "slow")
        self.assertEqual([i.field for i in P.validate(w.setup)[1] if i.field == "corner"], ["corner"])
        self.assertEqual([i.field for i in P.validate(w.setup)[0]], [])

    def test_texts_come_from_the_registries(self):
        w = self.open()
        entries = [(s, s.field if s.section == "extraction" else "%s.%s" % (s.section, s.field))
                   for s in X.SWITCHES + V.SWITCHES if s.field]
        entries += [(d, "sig." + d.field) for d in V.parameters()]
        for s, key in entries:
            tip = w.binder.widgets[key][0].toolTip()
            for text in (s.name, s.note, s.source, "; checked" if s.verified else "unchecked", "Setting: " + key):
                self.assertIn(text, tip)
        for key, widgets in w.binder.widgets.items():
            self.assertIn("Setting: " + key, widgets[0].toolTip())
        self.assertEqual(sorted(w.prep.inputs), ["cdl_file", "gds_file"])

    def test_one_command_field_in_three_forms(self):
        w = self.ready()
        w.prep.select("cdl")
        self.type("xcalibre", "wrapper -x")
        self.assertEqual([e.text() for e in w.binder.widgets["xcalibre"]], ["wrapper -x"] * 3)
        self.assertTrue(self.preview("gds").text().startswith("wrapper -x -gds"))

    def test_previews_equal_the_backend(self):
        w = self.flow(*P.STEPS)
        self.extracted()
        w.refresh()
        for step in P.STEPS:
            shown, ok = self.preview(step).text(), w.prep.previews[step].copy_btn.isEnabled()
            want = P.file_texts(w.setup, [step])[0].text.rstrip("\n") if step in P.INTERNAL else core.command_line(
                P.step_command(w.setup, step))
            self.assertEqual((shown, ok), (want, True), step)
        self.assertIn("#in A\n#out B[[3:0]]", self.preview("sig").text())
        self.assertEqual(w.prep.ciw.text(), "\n".join(P.ciw_lines(w.setup)))
        self.assertEqual(w.prep.removed.full_text(), "VSS, VDD (supplies of the Run tab)")
        os.unlink(self.path("mycell.pins.sig"))
        w.refresh()
        self.assertIn("no text yet", self.preview("sig").text())
        self.assertFalse(w.prep.previews["sig"].copy_btn.isEnabled())

    def test_instance_file_lines(self):
        w = self.ready()

        def lines():
            w.prep.select("subckt")
            w.refresh()
            return [(lab.full_text(), bool(lab.property("good")), bool(lab.property("error")))
                    for lab in w.prep.sources.values()]
        self.assertIn("cannot be read", lines()[0][0])
        self.assertEqual(lines()[2], ("not compared", False, False))
        self.extracted()
        self.assertEqual(lines(), [("4 pins", True, False)] * 2 + [("same pins in the same order", True, False)])
        self.write("mycell.pwr.spf", b".SUBCKT mycell B A VDD VSS\n")
        self.assertEqual(lines()[2], ("position 1: CDL A, SPF B", False, True))

    def test_scope_picker(self):
        from emirtool.gui.prep_tab import ScopeDialog
        w = self.ready()
        w.prep.select("sig")
        seen = []

        def pick(scopes):
            dlg = ScopeDialog(scopes, w)
            seen.append([s[0] for s in scopes])
            dlg.filter.setText("DUT.U")
            self.assertEqual(dlg.list.count(), 2)
            dlg.list.setCurrentRow(1)
            path = dlg.path()
            dlg.filter.setText("nothing")
            self.assertEqual((dlg.path(), dlg.ok.isEnabled()), ("", False))
            return path
        w.pick_scope = pick
        w.prep.pick_btn.click()                                           # no VCD file, dialog cancelled
        self.assertEqual((seen, w.setup.sig.scope), ([], ""))
        self.file = self.path("mycell.vcd")
        w.prep.pick_btn.click()
        self.assertEqual(seen, [["tb", "tb.dut", "tb.dut.u1", "tb.dut.u2"]])
        self.assertEqual((w.setup.vec.vcd_file, w.setup.sig.scope, self.field("sig.scope").text()),
                         (self.file, "tb.dut.u2", "tb.dut.u2"))        # absolute without an EMIR folder
        self.type("run.rundir", ".")
        self.file = self.write("x.vcd", b"no header\n")
        self.type("vec.vcd_file", "x.vcd")
        w.prep.pick_btn.click()
        self.assertIn("no scopes", self.status())

    def test_forms_fit_the_default_size(self):
        """At 1200 x 820 no page scrolls sideways, only Signal file scrolls down, no label or button is cut."""
        from emirtool.gui import theme
        from emirtool.gui.widgets import ElidedLabel
        w = self.flow("cdl")
        self.addCleanup(theme.apply, APP, "dark", False)
        for name in ("dark", "light"):
            theme.apply(APP, name, persist=False)
            self.assertEqual((w.width(), w.height()), (1200, 820))
            pages = [(s, w.prep.pages[s]) for s in P.STEPS] + [("run", w.run_tab.page)]
            for step, page in pages + [("lpe", w.prep.pages["lpe"])]:         # the extraction in both states
                if step == "lpe":
                    self.pwra_row("NO" if w.setup.extraction.target_pwra else "YES")
                w.tabs.setCurrentIndex(step == "run")
                if step != "run":
                    w.prep.select(step)
                APP.processEvents()
                self.assertEqual(page.horizontalScrollBar().maximum(), 0, step)
                if step not in ("sig", "run"):
                    self.assertEqual(page.verticalScrollBar().maximum(), 0, step)
                for lab in w.findChildren(QtWidgets.QLabel) + w.findChildren(QtWidgets.QAbstractButton):
                    if lab.isVisible() and not isinstance(lab, ElidedLabel) and not (
                            isinstance(lab, QtWidgets.QLabel) and lab.wordWrap()):
                        self.assertGreaterEqual(lab.width(), lab.minimumSizeHint().width(), (step, lab.text()))
        w.resize(760, 480)
        for step in P.STEPS:
            w.tabs.setCurrentIndex(0)
            w.prep.select(step)
            APP.processEvents()
        self.assertEqual((w.width(), w.height()), (760, 480))             # the window can be that small
        self.assertTrue(w.panel.run_btn.isVisible() and w.panel.log.height() >= 50)

    def test_room_for_names_commands_and_keys(self):
        """At 1200 x 820, measured with the fonts in use."""
        w = self.ready(xcalibre="xcalibre")
        table = w.prep.cfg.table

        def shown(field):
            """Characters a line edit shows: its contents without 2 px at each side."""
            edit = self.field(field)
            opt = QtWidgets.QStyleOptionFrame()
            edit.initStyleOption(opt)
            inner = edit.style().subElementRect(QtWidgets.QStyle.SubElement.SE_LineEditContents, opt, edit)
            return (inner.width() - 4 - edit.textMargins().right()) // edit.fontMetrics().horizontalAdvance("0")
        self.assertGreaterEqual(shown("lib"), 18)
        self.assertGreaterEqual(shown("cell"), 18)
        self.assertGreaterEqual(shown("xcalibre"), 40)
        self.type("lib", "library_12ch")
        self.type("cell", "cell_with_20_letters")
        for step in X.STEPS:
            edit = self.preview(step).edit
            APP.processEvents()
            self.assertEqual(edit.verticalScrollBar().maximum(), 0, step)            # nothing hidden
        fm = table.fontMetrics()
        self.assertGreaterEqual(table.columnWidth(0), max(fm.boundingRect(k.name).width() for k in X.CFG_KEYS) + 6)
        self.assertGreaterEqual(table.columnWidth(1), fm.boundingRect("RES NODE").width() + 6)
        t = w.panel.tables["prep"]
        self.assertGreaterEqual(t.viewport().height(), len(P.STEPS) * t.rowHeight(0))   # all steps without scrolling

    def test_config_text_button(self):
        os.mkdir(self.path("sub"))
        w = self.ready(cfg_file="sub/{cell}.cfg")
        self.assertEqual(self.cfg_text(), E.cfg_text(w.setup.extraction))
        self.assertIn(self.path("sub/mycell.cfg"), self.notes[-1])
        w.show_commands()
        self.assertTrue(self.shown[-1][1].endswith(E.cfg_text(w.setup.extraction)))
        self.type("cfg_file", "")                                         # still shown, with the reason
        self.assertEqual(self.cfg_text(), E.cfg_text(w.setup.extraction))
        self.assertIn("cfg_file is empty", self.notes[-1])

    def test_edits_reach_the_setup_and_the_file(self):
        w = self.ready()
        ex = w.setup.extraction
        for field, text in (("lib", "other_lib"), ("cell", "c2"), ("res", ""), ("cap", "1e-15"), ("temp", "-40"),
                            ("cdl_file", "x/{cell}.cdl"), ("spf_file", "*.spf")):
            self.type(field, text)
            self.assertEqual(getattr(ex, field), text)
        self.type("extra_args:lpe", "-x 1")
        self.check_step("gds", False)
        self.assertEqual((ex.extra_args["lpe"], ex.steps["gds"]), ("-x 1", False))
        shown = self.preview("lpe").text()
        self.assertIn("-s x/c2.cdl", shown)
        self.assertNotIn("-res", shown.split())
        self.assertTrue(shown.endswith("-cfg emir.cfg -x 1"))
        d = self.saved()
        self.assertEqual((d["lib"], d["cell"], d["temp"], d["steps"]["gds"], d["extra_args"]["lpe"]),
                         ("other_lib", "c2", "-40", False, "-x 1"))
        self.assertEqual(Setup.load(self.setup_path).extraction, ex)
        self.preview("cdl").copy_btn.click()
        self.assertEqual(QtWidgets.QApplication.clipboard().text(), w.prep.previews["cdl"].text())

    def test_work_directory(self):
        w = self.ready()
        os.mkdir(self.path("sub"))
        self.type("workdir", "sub")
        self.assertEqual(w.setup.extraction.workdir, self.path("sub"))
        self.field("workdir").editingFinished.emit()
        self.assertEqual(self.field("workdir").text(), self.path("sub"))
        self.assertEqual(self.saved()["workdir"], "sub")
        self.type("workdir", "")
        self.assertIn("workdir", [p.field for p in w.problems])
        self.assertEqual(self.saved()["workdir"], "")
        self.file = self.d
        w.browse_btn.click()
        self.settle()
        self.assertEqual((w.setup.extraction.workdir, w.problems), (self.d, []))
        w.tabs.setCurrentIndex(1)                                         # the design row belongs to both tabs
        self.assertTrue(all(self.field(f).isVisible() for f in ("workdir", "lib", "cell")))

    def test_design_block(self):
        """The three folder fields write their settings; states and previews follow."""
        w = self.flow("cdl")
        states = w.folder_states
        self.assertEqual(sorted(states), ["lib_dir", "run.rundir", "verif_dir", "workdir"])
        def shown():
            return [states[k].full_text() for k in ("workdir", "verif_dir", "lib_dir", "run.rundir")]
        self.assertEqual(shown(), ["exists", "exists", "does not exist", "exists"])
        self.type("verif_dir", "verification")
        self.type("run.rundir", "emir_mycell")
        ex, run = w.setup.extraction, w.setup.run
        self.assertEqual((ex.workdir, ex.verif_dir, run.rundir), (self.d, "verification", "emir_mycell"))
        self.assertEqual(shown(), ["exists", "does not exist", "does not exist", "not there: made with its first file"])
        self.assertIn(self.path("emir_mycell"), states["run.rundir"].toolTip())
        self.assertEqual([p.field for p in w.problems], ["verif_dir"])
        self.assertIn("`xcalibre -config` makes it and is run outside EMIRTool", w.problems[0].text)
        self.assertTrue(self.field("verif_dir").property("error"))
        os.makedirs(self.path("verification", "CDLOUT"))
        w.refresh()
        self.assertEqual(w.problems, [])
        w.prep.select("cdl")
        self.assertEqual(w.prep.forms["cdl"].states["cdl_file"].path.full_text(),
                         self.path("verification", "CDLOUT", "mycell.cdl"))
        self.run_to_end()
        self.assertEqual(states["verif_dir"].full_text(), "exists")
        self.assertEqual([c["cwd"] for c in self.trace()], [self.path("verification")])
        w.tabs.setCurrentIndex(1)
        self.assertIn(".include ../verification/CDLOUT/mycell.cdl\n.include I0.subckt", w.run_tab.deck.text())
        self.assertEqual([p.field for p in w.problems][0], "run.rundir")
        os.mkdir(self.path("emir_mycell"))
        w.refresh()
        self.assertNotIn("run.rundir", [p.field for p in w.problems])
        self.type("run.rundir", "")
        self.assertEqual(states["run.rundir"].full_text(), "not named")
        self.assertEqual([p.field for p in w.problems], ["run.rundir"] + [p.field for p in w.problems][1:])
        self.assertEqual(self.field("run.rundir").placeholderText(), "a folder beside the verification folder")
        self.assertTrue(all(self.field(f).isVisible() for f in ("workdir", "verif_dir", "lib_dir", "run.rundir", "lib",
                                                                "cell")))
        self.assertEqual(json.loads(w.setup.dumps(self.d))["run"]["rundir"], "")

    LIBS = {"mylib": {"mycell": "schematic layout", "bias": "schematic layout", "MyCell_tb": ""}, "lib2": {"inv": ""}}

    def lists(self):
        """(names, line below) of Library and Cell."""
        return [(self.field(k).names, self.win.list_states[k].full_text()) for k in ("lib", "cell")]

    def test_lists_of_library_and_cell(self):
        self.libs(self.LIBS)
        w = self.ready()
        cells = (["bias", "mycell", "MyCell_tb"], "3 cells")
        self.assertEqual(self.lists(), [(["lib2", "mylib"], "2 libraries"), cells])
        self.assertEqual([i.field for i in w.warnings], ["workdir"])
        self.type("lib", "lib2")                                          # the cell list follows, the cell stays
        self.assertEqual(self.lists()[1], (["inv"], "1 cell"))
        self.assertEqual((w.setup.extraction.lib, w.setup.extraction.cell, self.field("cell").text()),
                         ("lib2", "mycell", "mycell"))
        self.assertEqual([i.field for i in w.warnings], ["workdir", "cell"])
        self.assertEqual(w.problems, [])
        self.type("lib", "my_new_lib")                                    # not in the list: kept and saved
        self.assertEqual(self.lists()[1], ([], "library not found"))
        self.assertEqual((self.saved()["lib"], self.field("lib").text(), w.problems), ("my_new_lib", "my_new_lib", []))
        self.type("lib_dir", "gone")
        self.assertEqual(self.lists(), [([], "folder does not exist"), ([], "no libraries folder")])
        self.assertEqual([i.field for i in w.warnings], ["workdir"])
        self.type("lib_dir", "")
        self.assertEqual(self.lists(), [([], "no libraries folder is named")] * 2)
        self.assertEqual(w.folder_states["lib_dir"].full_text(), "not named: no lists")

    def test_lists_are_read_when_needed(self):
        """At the start, for another folder and when a list is opened; not for a key or an edit of another field."""
        from emirtool import libscan
        self.libs(self.LIBS)
        with mock.patch.object(libscan, "listing", side_effect=libscan.listing) as read:
            w = self.ready()
            self.assertEqual(read.call_count, 2)
            self.type("res", "12")
            edit = self.field("cell")
            w.jump("cell")
            QtTest.QTest.keyClicks(edit, "my")
            self.settle()
            w.refresh()
            self.assertEqual(read.call_count, 2)
            os.mkdir(self.path("versic_libs", "new_lib"))
            w.refresh()
            self.assertEqual(self.lists()[0][1], "2 libraries")
            self.field("lib").open_list()
            self.assertEqual((read.call_count, self.lists()[0]), (3, (["lib2", "mylib", "new_lib"], "3 libraries")))
            self.field("lib").matches.popup().hide()
            os.mkdir(self.path("versic_libs", "mylib", "new_cell"))
            edit.open_list()
            self.assertEqual((read.call_count, self.lists()[1][1]), (4, "4 cells"))
            edit.matches.popup().hide()
            self.type("workdir", os.path.dirname(self.d))
            self.assertEqual(self.lists()[0], ([], "folder does not exist"))

    def test_drop_down(self):
        self.libs(self.LIBS)
        w = self.ready()
        w.jump("cell")
        edit, popup = self.field("cell"), self.field("cell").matches.popup()

        def offered():
            model = popup.model()
            return [model.index(r, 0).data() for r in range(model.rowCount())] if popup.isVisible() else None
        key = QtCore.Qt.Key
        QtTest.QTest.mouseClick(edit, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(edit.width() - 8, 8))
        self.assertEqual((offered(), popup.currentIndex().data()), (["bias", "mycell", "MyCell_tb"], "mycell"))
        QtTest.QTest.keyClick(popup, key.Key_Down)                        # moving over the list changes nothing
        self.assertEqual((popup.currentIndex().data(), edit.text()), ("MyCell_tb", "mycell"))
        QtTest.QTest.keyClick(popup, key.Key_Escape)
        self.assertEqual((offered(), edit.text(), w.setup.extraction.cell), (None, "mycell", "mycell"))
        QtTest.QTest.keyClick(edit, key.Key_Down)                         # the key opens it as well
        QtTest.QTest.keyClick(popup, key.Key_Up)
        QtTest.QTest.keyClick(popup, key.Key_Return)
        self.assertEqual((offered(), edit.text(), w.setup.extraction.cell), (None, "bias", "bias"))
        edit.selectAll()
        QtTest.QTest.keyClicks(edit, "CELL")                              # contains, in any case
        self.assertEqual(offered(), ["mycell", "MyCell_tb"])
        QtTest.QTest.keyClick(popup, key.Key_Underscore)                  # typing goes on while the list is open
        self.assertEqual((offered(), edit.text(), w.setup.extraction.cell), (["MyCell_tb"], "CELL_", "CELL_"))
        edit.selectAll()
        QtTest.QTest.keyClicks(edit, "MYCELL")
        popup.hide()
        self.field("lib").setFocus()                                      # left: no entry replaces the text
        APP.processEvents()
        self.assertEqual((edit.text(), w.setup.extraction.cell), ("MYCELL", "MYCELL"))
        name = "a_cell_with_a_name_of_more_than_forty_letters"               # wider than the field: not cut
        self.libs({"mylib": {name: ""}})
        edit.open_list()
        self.assertGreater(popup.fontMetrics().horizontalAdvance(name), edit.width())
        self.assertGreaterEqual(popup.viewport().width(), popup.fontMetrics().horizontalAdvance(name) + 6)
        popup.hide()
        w.jump("cell")
        QtTest.QTest.keyClicks(edit, "nothing")
        self.assertIsNone(offered())
        QtTest.QTest.keyClick(edit, key.Key_Down)
        popup.clicked.emit(popup.model().index(0, 0))                     # a click, as Qt reports it
        self.assertEqual((edit.text(), w.setup.extraction.cell), (name, name))

    def test_existing_setup_and_overrides(self):
        self.ex.corner = "slow"
        self.ex.steps["cdl"] = False
        self.ex.cfg = [["NUM_CORES", "4"], ["SHORT_PINS", "YES"]]
        Setup(self.ex).save(self.setup_path)
        before = self.read("emirtool.json")
        w = self.open(cell="from_cli")
        self.assertEqual((self.field("corner").text(), self.field("cell").text()), ("slow", "from_cli"))
        self.assertEqual(w.prep.table.item(0, 0).checkState(), QtCore.Qt.CheckState.Unchecked)
        self.assertEqual(self.pairs(), [["NUM_CORES", "4"], ["SHORT_PINS", "YES"]])
        self.assertEqual(w.path_label.full_text(), self.setup_path)
        time.sleep(0.6)
        APP.processEvents()
        self.assertEqual(self.read("emirtool.json"), before)
        self.type("temp", "25")
        self.assertEqual(self.saved()["cell"], "from_cli")                # saved with the next edit

    def test_removed_step_is_noted_once(self):
        """A setup file of 0.2.0 to 0.3.4 with the step config checked: one line in the log, the section is dropped."""
        self.ready()
        d = json.loads(self.read("emirtool.json")) if os.path.exists(self.setup_path) else {
            "version": 2, "extraction": {"workdir": "."}}
        d["config"] = {"selected": True, "tech": "mynode"}
        self.write("emirtool.json", json.dumps(d).encode())
        w = self.open()
        self.type("temp", "25")
        w.refresh()
        self.assertEqual([x for x in w.panel.log.lines() if "removed" in x], [
            "note: setup %s: the step config was removed in version 0.4.0: the verification folder is expected to exist"
            % self.setup_path])
        self.saved()
        self.assertNotIn("config", json.loads(self.read("emirtool.json")))

    def test_corrupt_setup(self):
        from emirtool.gui.app import main
        self.write("emirtool.json", b"{ broken")
        n = len(APP.topLevelWidgets())
        self.assertEqual(main(self.setup_path), 2)
        self.assertIn("emirtool.json is not valid JSON", self.stderr.getvalue())
        self.stderr.truncate(0)
        self.stderr.seek(0)
        self.assertEqual((len(APP.topLevelWidgets()), self.read("emirtool.json")), (n, b"{ broken"))

    def test_problems(self):
        w = self.ready()
        run, cell = w.panel.run_btn, self.field("cell")
        self.assertEqual((self.badge(), run.isEnabled()), ("No problems, 1 warning", True))    # blank in the path
        self.type("cell", "")
        self.assertEqual((self.badge(), run.isEnabled()), ("1 problem, 1 warning", False))
        self.assertTrue(cell.property("error") and w.badge.property("problems"))
        self.assertIn("Problem: cell is empty", cell.toolTip())
        self.type("res", "10k")
        self.type("extra_args:gds", "'")
        self.assertEqual(self.badge(), "3 problems, 1 warning")
        self.assertTrue(self.field("extra_args:gds").property("error"))
        self.assertIn("no command", self.preview("gds").text())
        self.assertFalse(w.prep.previews["gds"].copy_btn.isEnabled())
        w.badge.click()
        items = w._problems_dialog.list
        self.assertEqual((items.count(), w._problems_dialog.windowTitle()), (4, "Problems: Preprocessing"))
        row = [p.field for p in w.problems].index("res")                  # a jump selects the step and the field
        items.itemDoubleClicked.emit(items.item(row))
        self.assertEqual(w.prep.step(), "lpe")
        self.assertTrue(self.field("res").isVisible() and w.focusWidget() is self.field("res"))
        for f, text in (("res", "1"), ("extra_args:gds", ""), ("cell", "c")):
            self.type(f, text)
        self.assertEqual((self.badge(), run.isEnabled(), items.count()), ("No problems, 1 warning", True, 1))
        self.assertFalse(cell.property("error"))
        for step in X.STEPS:
            self.check_step(step, False)
        self.assertEqual([p.field for p in w.problems], ["steps"])
        self.assertTrue(w.prep.table.property("error"))
        for field in ("steps", "cfg", "cfg:3", "cell", "extra_args:lpe", "run.supplies:0", "run.windows", "unknown"):
            w.jump(field)                                                 # every kind of Issue.field is accepted
        self.assertEqual(w.prep.cfg.table.currentRow(), 3)
        self.field("xcalibre")
        w.prep.select("sig")
        w.jump("xcalibre")
        self.assertTrue(self.field("xcalibre").isVisible())

    def test_problems_of_the_current_tab_only(self):
        w = self.ready()
        run = w.panel.run_btn
        self.assertEqual((w.problems, run.isEnabled(), run.text()), ([], True, "Run steps"))
        QtTest.QTest.keyClick(w, QtCore.Qt.Key.Key_2, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((w.tabs.currentIndex(), run.text(), run.isEnabled()), (1, "Run XA", False))
        fields = [p.field for p in w.problems]
        self.assertIn("run.tran_step", fields)                            # an unfinished Run tab ...
        self.assertTrue(self.field("run.tran_step").property("error"))
        w.badge.click()
        self.assertEqual(w._problems_dialog.windowTitle(), "Problems: Run")
        QtTest.QTest.keyClick(w, QtCore.Qt.Key.Key_1, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((w.tabs.currentIndex(), w.problems, run.isEnabled()), (0, [], True))  # ... blocks nothing
        self.assertFalse(w.binder.widgets["run.tran_step"][0].property("error"))
        w.tabs.setCurrentIndex(1)
        w.jump("subckt.subckt_file")                                      # a file of the other tab
        self.assertEqual((w.current(), w.prep.step()), ("prep", "subckt"))
        w.jump("run.temp")
        self.assertEqual((w.current(), w.focusWidget()), ("run", self.field("run.temp")))
        self.assertTrue(w.focusWidget().isVisible())
        w.jump("run.probes")                                              # in the folded section
        self.assertTrue(self.field("run.probes").isVisible())

    def test_command_not_found(self):
        w = self.ready(xcalibre="no-such-xcalibre")
        self.assertEqual([p.field for p in w.problems], ["xcalibre"])
        self.assertIn("alias", self.field("xcalibre").toolTip())
        self.assertFalse(w.panel.run_btn.isEnabled())

    def test_theme_and_commands(self):
        from emirtool.gui import theme
        w = self.ready()
        self.assertEqual((theme.current(), w.theme_btn.text()), ("dark", "Light theme"))
        w.theme_btn.click()
        self.assertEqual((theme.current(), w.theme_btn.text()), ("light", "Dark theme"))
        theme._state["name"] = None
        self.assertEqual(theme.current(), "light")                        # remembered
        w.theme_btn.click()
        self.assertEqual(theme.current(), "dark")
        self.check_step("gds", False)
        self.assertEqual(w.panel.commands_btn.text(), "Commands\u2026")
        w.panel.commands_btn.click()
        title, text = self.shown[0]
        ex = w.setup.extraction
        for s in ("cdl", "lpe"):
            self.assertIn("# %s, started in %s\n%s\n" % (P.TITLES[s], self.d, E.command_line(E.step_command(ex, s))),
                          text)
        self.assertNotIn("-gds", text)
        self.assertTrue(text.endswith(E.cfg_text(ex)))

    def test_refresh_follows_the_edits_and_the_files(self):
        w = self.ready()
        w.jump("cell")
        edit = self.field("cell")
        edit.selectAll()
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key.Key_Delete)
        self.assertEqual(w.problems, [])                                  # not while typing
        spin(lambda: [p.field for p in w.problems] == ["cell"], 5)        # but soon after
        w.prep.select("gds")
        QtTest.QTest.keyClicks(edit, "mycell")
        self.settle()
        w.prep.select("cdl")
        self.assertEqual(w.prep.forms["cdl"].states["cdl_file"].state.text(), "not there yet")
        self.extracted()
        w.tabs.setCurrentIndex(1)
        w.tabs.setCurrentIndex(0)                                         # shown again: the file is there now
        self.assertIn("exists, modified", w.prep.forms["cdl"].states["cdl_file"].state.text())

    def test_typing_does_not_wait_for_files(self):
        """A 64 MiB SPF file without a .SUBCKT line; the file changes again and again while the user types."""
        w = self.on_run_tab()
        path = self.path("mycell.pwr.spf")
        with open(path, "wb") as fh:
            for _ in range(64):
                fh.write(b"C1 a b 1e-15 *\n" * (1 << 16) + b"* 45678\n" * (1 << 13))
        self.assertGreaterEqual(os.path.getsize(path), 64 << 20)
        w.jump("run.done_text")
        edit, slowest = self.field("run.done_text"), 0.0
        for _ in range(20):
            os.utime(path)
            t0 = time.perf_counter()
            QtTest.QTest.keyClicks(edit, "x")
            APP.processEvents()
            slowest = max(slowest, time.perf_counter() - t0)
        t0 = time.perf_counter()
        w.refresh()
        refresh = time.perf_counter() - t0
        self.assertTrue(w.setup.run.done_text.endswith("x" * 20))
        self.assertIn("in the first %d MiB" % (subckt.QUICK >> 20), " ".join(i.text for i in w.warnings))
        if os.environ.get("EMIRTOOL_TIMES"):
            sys.__stdout__.write("slowest edit %.1f ms, refresh after it %.1f ms\n" % (slowest * 1e3, refresh * 1e3))
        self.assertLess(slowest, 0.050)
        self.assertLess(refresh, 0.5)


class CfgTable(GuiBase):
    def press(self, name):
        self.win.prep.cfg.buttons[name].click()
        self.settle()

    def commit(self):
        self.win._commit()
        self.settle()

    def state(self):
        return self.win.prep.cfg.state.text()

    def edit_cell(self, row, col, text):
        """Type into a cell and leave its editor open."""
        self.win.prep.select("lpe")
        t = self.win.prep.cfg.table
        t.setCurrentCell(row, col)
        t.editItem(t.item(row, col))
        editor, = t.editors()
        editor.selectAll()
        QtTest.QTest.keyClicks(editor, text)

    def test_yes_no_switch(self):
        w = self.ready()
        w.prep.select("lpe")
        t, cfg = w.prep.cfg.table, w.setup.extraction.cfg
        t.setCurrentCell(1, 1)
        t.setFocus()
        QtTest.QTest.keyClick(t, QtCore.Qt.Key.Key_Space)
        self.assertEqual((cfg[1], t.item(1, 1).text()), (["TARGET_PWRA", "NO"], "NO"))
        self.assertIn("TARGET_PWRA: NO\n", self.cfg_text())
        rect = t.visualItemRect(t.item(1, 1))                             # one click on the box
        QtTest.QTest.mouseClick(t.viewport(), QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                QtCore.QPoint(rect.left() + 9, rect.center().y()))
        self.assertEqual(cfg[1], ["TARGET_PWRA", "YES"])
        self.assertEqual(self.saved()["cfg"], FLOW_CFG)

    def on_screen(self):
        """(result fields shown, the line on the use of the file, the preview passes it)"""
        passed = X.CFG_SWITCH in self.preview("lpe").text().split()
        return [k for k in E.RESULTS if self.field(k).isVisible()], self.win.prep.cfg.use.text(), passed

    def test_switch_is_the_row(self):
        """The row of the table is the only control; the form shows the field that applies and whether the file is
        passed."""
        off = (["spf_plain_file"], "not passed: TARGET_PWRA is NO", False)
        on = (["spf_file"], "passed in the run: -cfg emir.cfg", True)
        w = self.ready(target_pwra=False)
        self.assertEqual(self.on_screen(), off)
        self.assertEqual(self.state(), "not there yet")
        form = w.prep.pages["lpe"].findChildren(QtWidgets.QAbstractButton)
        self.assertEqual([b.text() for b in form if b.isCheckable()], [])
        self.pwra_row("YES")
        self.assertEqual(self.on_screen(), on)
        self.assertEqual(self.saved()["cfg"], FLOW_CFG)
        self.pwra_row("NO")
        self.assertEqual(self.on_screen(), off)
        self.type("spf_plain_file", "x/{cell}.spf")
        self.assertEqual((w.setup.extraction.spf_plain_file, w.setup.extraction.spf_file),
                         ("x/{cell}.spf", "./{cell}.pwr.spf"))
        self.type("extra_args:lpe", "-cfg my.cfg")
        self.assertEqual(self.on_screen(), (off[0], "not written: -cfg is in Extra arguments", True))
        self.pwra_row("YES")
        self.assertEqual([p.field for p in w.problems], ["extra_args:lpe"])

    def test_row_missing_or_misspelled(self):
        w = self.ready(target_pwra=False)
        row = [p[0] for p in w.setup.extraction.cfg].index(X.PWRA_KEY)
        w.prep.select("lpe")
        w.prep.cfg.select(row)
        self.press("Remove")
        self.assertEqual(self.on_screen()[1], "not passed: there is no row TARGET_PWRA: YES")
        self.assertEqual(w.problems, [])
        self.press("Add")
        editor, = w.prep.cfg.table.editors()
        QtTest.QTest.keyClicks(editor, "TARGET_PWRA")
        self.commit()
        at = w.prep.cfg.table.currentRow()
        self.edit_cell(at, 1, "yes")                                      # free text as long as it is not YES or NO
        self.commit()
        self.assertEqual([p.text for p in w.problems], ["cfg: TARGET_PWRA wants YES or NO, got 'yes'"])
        self.assertEqual(self.on_screen()[1], "not passed: TARGET_PWRA is not YES")
        self.edit_cell(at, 1, "YES")
        self.commit()
        self.assertEqual((w.problems, self.on_screen()[0]), ([], ["spf_file"]))

    def test_way_from_the_missing_power_spf_to_the_row(self):
        """The problem of the instance file names the row, and a double click on it goes there."""
        w = self.ready(target_pwra=False)
        self.extracted()
        os.unlink(self.path("mycell.pwr.spf"))
        for step in P.STEPS:
            self.check_step(step, step == "subckt")
        text, = [p.text for p in w.problems if p.field == "spf_file"]
        self.assertIn("set TARGET_PWRA to YES in the config table", text)
        w.jump("spf_file")
        t = w.prep.cfg.table
        self.assertEqual((w.prep.step(), t.item(t.currentRow(), 0).text()), ("lpe", "TARGET_PWRA"))

    def test_values_keys_and_errors(self):
        w = self.ready()
        t, cfg = w.prep.cfg.table, w.setup.extraction.cfg
        self.edit_cell(0, 1, "0")
        self.commit()
        self.assertEqual((cfg[0][1], [p.field for p in w.problems]), ("0", ["cfg:0"]))
        self.assertTrue(t.property("error"))
        self.assertIn("Problem: cfg: NUM_CORES wants a whole number", t.item(0, 1).toolTip())
        self.edit_cell(0, 1, "8")
        self.commit()
        self.assertEqual((w.problems, t.property("error")), ([], False))
        self.assertNotIn("Problem", t.item(0, 0).toolTip())
        self.edit_cell(3, 0, "EM_EXTRACTION")                             # a duplicate; now a YES/NO key with text
        self.commit()
        self.assertEqual([p.field for p in w.problems], ["cfg:3", "cfg"])
        self.assertTrue(t.item(3, 1).flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        self.edit_cell(3, 1, "NO")
        self.commit()
        self.assertTrue(t.item(3, 1).flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable)

    def test_open_editor_survives_a_refresh(self):
        w = self.ready()
        self.edit_cell(0, 1, "12")
        w.refresh()
        self.commit()
        self.assertEqual(w.setup.extraction.cfg[0], ["NUM_CORES", "12"])

    def test_add_remove_reorder_defaults(self):
        w = self.ready()
        t = w.prep.cfg.table
        t.setCurrentCell(0, 0)
        w.prep.select("lpe")
        w.prep.cfg.buttons["Add"].click()
        editor, = t.editors()
        QtTest.QTest.keyClicks(editor, "X_NEW")
        self.commit()
        self.edit_cell(1, 1, "abc")
        self.commit()
        want = [list(pair) for pair in FLOW_CFG]
        want.insert(1, ["X_NEW", "abc"])
        self.assertEqual((w.setup.extraction.cfg, self.pairs()), (want, want))
        self.assertIn("X_NEW is not in the registry", "".join(map(str, w.warnings)))
        self.press("Up")
        want.insert(0, want.pop(1))
        self.assertEqual((self.pairs(), t.currentRow()), (want, 0))
        self.press("Up")                                                  # already first
        self.press("Down")
        self.press("Down")
        want.insert(2, want.pop(0))
        self.assertEqual((w.setup.extraction.cfg, t.currentRow()), (want, 2))
        self.press("Remove")
        del want[2]
        self.assertEqual((self.pairs(), want), (want, FLOW_CFG))
        t.setCurrentCell(0, 0)
        self.press("Remove")
        self.answers = ["no", "yes"]
        self.press("Defaults")
        self.assertEqual(len(self.pairs()), 15)
        self.press("Defaults")
        self.assertEqual(self.pairs(), X.cfg_defaults())

    def test_load_file(self):
        w = self.ready()
        self.file = self.write("bad.cfg", b"NUM_CORES: 4\nno colon here\n\nSHORT_PINS:\n")
        self.press("Load file\u2026")
        self.assertEqual(self.pairs(), FLOW_CFG)
        self.assertIn("line 2 is not KEY: VALUE", self.shown[0][1])
        self.assertIn("line 4", self.shown[0][1])
        self.file = self.write("empty.cfg", b"\n")
        self.press("Load file\u2026")
        self.assertEqual(self.pairs(), FLOW_CFG)
        self.file = self.write("good.cfg", b"NUM_CORES: 4\r\nX_NEW: a b\r\n")
        self.press("Load file\u2026")
        self.assertEqual(w.setup.extraction.cfg, [["NUM_CORES", "4"], ["X_NEW", "a b"]])
        self.file = self.path("none.cfg")
        self.press("Load file\u2026")
        self.assertIn("cannot read", w.statusBar().currentMessage())
        self.file = ""                                                    # dialog cancelled
        self.press("Load file\u2026")
        self.assertEqual(len(self.pairs()), 2)

    def test_write_file_and_state_line(self):
        from emirtool.gui.cfg_panel import CFG_STATE_TEXT as TEXT
        w = self.ready()
        w.prep.select("lpe")
        self.assertEqual((self.state(), w.prep.cfg.path.full_text()), (TEXT["absent"], self.path("emir.cfg")))
        self.press("Write file")
        self.assertEqual(self.state(), TEXT["same"])
        with open(GOLDEN, "rb") as fh:
            self.assertEqual(self.read("emir.cfg"), fh.read())
        self.assertEqual(self.saved()["cfg_written_sha256"], w.setup.extraction.cfg_written_sha256)
        self.edit_cell(0, 1, "8")
        self.press("Write file")                                          # takes the open cell; own file: no question
        self.assertTrue(self.read("emir.cfg").startswith(b"NUM_CORES: 8\n"))
        self.edit_cell(0, 1, "9")
        self.commit()
        self.assertEqual(self.state(), TEXT["owned"])
        self.write("emir.cfg", b"NUM_CORES: 2\n")
        w.refresh()
        self.assertEqual(self.state(), TEXT["foreign"])
        self.answers = ["cancel", "overwrite"]
        self.press("Write file")
        self.assertEqual(self.read("emir.cfg"), b"NUM_CORES: 2\n")
        self.press("Write file")
        self.assertEqual((self.state(), len(self.asked)), (TEXT["same"], 2))
        self.edit_cell(0, 1, "x")
        self.press("Write file")
        self.assertIn("config file not written", w.statusBar().currentMessage())
        self.assertTrue(self.read("emir.cfg").startswith(b"NUM_CORES: 9\n"))


class Runs(GuiBase):
    def test_passing_run(self):
        w = self.ready()
        self.run_to_end()
        self.assertEqual(self.rows(), [(P.TITLES[s], "ok", "4 of 4 checks passed") for s in X.STEPS])
        log = w.panel.log.lines()
        for line in ("[cdl] " + self.preview("cdl").text(), "[lpe] fake_xcalibre: step lpe",
                     "PASS cdl.exit got 0 expected 0", "PREP PASS: 3 of 3 steps ok"):
            self.assertIn(line, log)
        self.assertEqual(log[-1], w.statusBar().currentMessage())
        self.assertFalse(w.statusBar().property("error"))
        run = json.loads(self.read("emirtool_runs/prep/mycell/run.json"))
        self.assertEqual((run["result"], run["setup"]), ("ok", self.setup_path))
        self.assertEqual((w.panel.run_btn.isEnabled(), w.panel.stop_btn.isEnabled()), (True, False))
        self.assertEqual(Setup.load(self.setup_path).extraction, w.setup.extraction)
        w.prep.select("lpe")
        self.assertIn("exists, modified", w.prep.inputs["cdl_file"].state.text())
        self.assertEqual([w.prep.status.get(s) for s in P.STEPS[:4]], ["ok", "ok", "ok", None])
        self.assertEqual(w.prep.table.item(1, 1).text(), "ok")
        table = w.panel.tables["prep"]
        table.itemDoubleClicked.emit(table.item(1, 0))
        title, text = self.shown[-1]
        self.assertEqual(title, "GDS stream")
        self.assertIn("PASS gds.header got 00060002 expected 00060002", text)
        self.assertIn("fake_xcalibre: step gds", text)
        self.assertEqual(self.asked, [])
        self.check_step("cdl", False)                                       # the second run has its own rows
        self.check_step("gds", False)
        self.answers = ["overwrite"]
        self.run_to_end()
        self.assertEqual(self.rows(), [("Parasitic extraction", "ok", "4 of 4 checks passed")])
        self.assertEqual(w.prep.status["cdl"], "ok")                      # of its last run in this session

    def test_failing_run(self):
        os.environ["FAKE_XCALIBRE"] = "exit-cdl=3"
        w = self.ready()
        self.run_to_end()
        self.assertEqual([r[1] for r in self.rows()], ["failed", "skipped", "skipped"])
        self.assertEqual(self.rows()[0][2], "cdl.exit got 3 expected 0")
        self.assertTrue(w.statusBar().property("error"))
        self.assertTrue(w.statusBar().currentMessage().startswith("PREP FAIL: cdl failed: "))
        w.show_entry("prep", "gds")
        self.assertIn("the command was not started", self.shown[-1][1])

    def test_unverified_run(self):
        w = self.ready(spf_file="")
        self.run_to_end()
        self.assertEqual([r[1] for r in self.rows()], ["ok", "ok", "unverified"])
        self.assertTrue(w.statusBar().currentMessage().startswith("PREP UNVERIFIED: "))
        self.assertFalse(w.statusBar().property("error"))

    def test_empty_log_shows_its_hint(self):
        view = self.open().panel.log.viewport()
        image = view.grab().toImage()
        back = image.pixel(image.width() - 3, image.height() - 3)
        inked = sum(image.pixel(x, y) != back for x in range(0, 200) for y in range(image.height()))
        self.assertGreater(inked, 100)                                    # text, not only a cursor

    def test_log_follows_the_end(self):
        w = self.ready()
        bar = w.panel.log.verticalScrollBar()
        for _ in range(3):
            w.log(*["line " + "x" * 300] * 40)
            APP.processEvents()
            self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(5)                                                   # the user reads further up
        w.log("one", "two")
        APP.processEvents()
        self.assertEqual(bar.value(), 5)
        w.log(*["y"] * 6000)
        self.assertEqual(len(w.panel.log.lines()), 5000)

    def test_existing_result_files(self):
        """The question names each file with step, size and time. Cancel leaves everything, Overwrite runs."""
        w = self.ready()
        files = ("CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds", "mycell.pwr.spf")
        for name in files:
            os.utime(self.write(name, b"old"), (10 ** 9, 10 ** 9))
        w.refresh()
        self.assertFalse([i for i in w.warnings if i.field != "workdir"])                # no standing warning
        self.answers = ["cancel", "overwrite"]
        w.panel.run_btn.click()
        title, text = self.asked[0]
        self.assertEqual(title, "Files to delete before the run")
        self.assertTrue(text.startswith("xcalibre does not rewrite an existing file. "))
        for step, name in zip(("CDL netlist", "GDS stream", "Parasitic extraction"), files):
            self.assertRegex(text, r"\n%s: %s\n3 bytes, modified 2001-09-0" % (step, name))
        self.assertEqual((w.running, self.trace(), [self.read(n) for n in files]), ("", [], [b"old"] * 3))
        self.assertEqual(self.status(), "Cancelled: nothing was deleted or started")
        self.assertFalse(os.path.exists(self.path("emir.cfg")))
        self.run_to_end()
        self.assertTrue(w.statusBar().currentMessage().startswith("PREP PASS: 3 of 3"))
        self.assertNotIn(b"old", [self.read(n) for n in files])
        log = "\n".join(w.panel.log.lines())
        for step, name in zip(("cdl", "gds", "lpe"), files):
            self.assertEqual(log.count("[%s] [EMIRTool] deleted before the start: %s (3 bytes" % (
                step, self.path(name))), 1)

    def test_existing_result_and_foreign_config(self):
        """Two questions, each with its own list; Cancel in the second starts nothing and writes nothing."""
        w = self.ready()
        self.write("emir.cfg", b"mine\n")
        self.write("CDLOUT/mycell.cdl", b"old")
        self.answers = ["run", "cancel"]
        w.run()
        self.assertEqual([t for t, _ in self.asked], ["Confirm before the run", "Files to delete before the run"])
        self.assertNotIn("mycell.cdl", self.asked[0][1])
        self.assertEqual((self.read("emir.cfg"), self.read("CDLOUT/mycell.cdl"), self.trace()), (b"mine\n", b"old", []))

    def test_folder_in_the_place_of_a_result(self):
        w = self.ready()
        os.mkdir(self.path("STREAMOUT/mycell.gds"))
        w.run()
        self.assertIn("mycell.gds is a folder and is not deleted", self.status())
        self.assertEqual((self.asked, self.trace(), w.running), ([], [], ""))

    def test_plain_extraction(self):
        """The default: a hand-made emir.cfg is neither asked about nor touched."""
        os.environ["FAKE_XCALIBRE_LPE_OUT"] = "mycell.spf"
        self.write("emir.cfg", b"mine\n")
        w = self.ready(target_pwra=False, spf_plain_file="{cell}.spf")
        self.run_to_end()
        self.assertEqual([r[1:] for r in self.rows()], [("ok", "4 of 4 checks passed")] * 2
                         + [("ok", "3 of 3 checks passed")])
        self.assertEqual((self.asked, self.read("emir.cfg")), ([], b"mine\n"))
        self.assertNotIn(X.CFG_SWITCH, self.trace()[2]["argv"])
        self.assertFalse([x for x in w.panel.log.lines() if x.startswith("config file:")])

    def test_foreign_config(self):
        w = self.ready()
        mine = b"NUM_CORES: 2\nX_MINE: 1\n"
        self.write("emir.cfg", mine)
        self.answers = ["cancel", "run"]
        w.panel.run_btn.click()
        self.assertEqual((w.running, self.trace(), self.read("emir.cfg")), ("", [], mine))
        self.assertIn(self.path("emir.cfg"), self.asked[0][1])
        self.assertEqual(self.status(), "Cancelled: nothing was started")
        self.run_to_end()
        self.assertEqual([r[1] for r in self.rows()], ["ok"] * 3)
        self.assertEqual((self.answers, self.trace()[2]["cfg"]), ([], E.cfg_text(w.setup.extraction)))

    def test_a_loaded_config_file_is_not_asked_for(self):
        """After Load file the file is the text of the table: the run does not ask."""
        w = self.ready()
        self.file = self.write("emir.cfg", b"NUM_CORES: 2\nTARGET_PWRA: YES\n")
        w.prep.cfg.buttons["Load file\u2026"].click()
        self.run_to_end()
        self.assertEqual((self.asked, self.trace()[2]["cfg"]), ([], "NUM_CORES: 2\nTARGET_PWRA: YES\n"))

    def test_all_foreign_files_are_one_question(self):
        self.extracted()
        for name in ("emir.cfg", "I0.subckt", "mycell.sig"):
            self.write(name, b"mine\n")
        self.flow("cdl", "gds", "lpe", "subckt", "sig")
        for name in ("CDLOUT/mycell.cdl", "mycell.pwr.spf"):              # a question of its own, see test_overwrite.py
            os.unlink(self.path(name))
        self.answers = ["cancel", "run"]
        self.win.run()
        for name in ("emir.cfg", "I0.subckt", "mycell.sig"):
            self.assertIn(self.path(name), self.asked[0][1])
            self.assertEqual(self.read(name), b"mine\n")
        self.assertEqual(self.trace(), [])
        self.run_to_end()
        self.assertEqual((len(self.asked), [r[1] for r in self.rows()]), (2, ["ok"] * 5))
        self.assertEqual(self.read("I0.subckt"), b"XI0 A B VDD VSS mycell\n")

    def test_stop(self):
        os.environ["FAKE_XCALIBRE"] = "sleep=30"
        w = self.ready()
        w.panel.run_btn.click()
        call = wait_for(self.trace)[0]
        spin(lambda: w.panel.tables["prep"].state["cdl"] == "running")
        self.assertEqual((w.panel.run_btn.isEnabled(), w.panel.stop_btn.isEnabled()), (False, True))
        w.run()                                                           # Ctrl+R during a run does nothing
        w.show_entry("prep", "cdl")
        self.assertIn("CDL netlist: running", self.shown[-1][1])
        spin(lambda: w.panel.tables["prep"].item(0, 2).text() > "0.0 s")           # elapsed ticks
        w.panel.stop_btn.click()
        spin(lambda: not w.running)
        self.assertEqual([r[1] for r in self.rows()], ["cancelled"] * 3)
        self.assertFalse(alive(call["pid"]))
        self.assertEqual(len(self.trace()), 1)
        self.assertTrue(w.panel.run_btn.isEnabled())

    def test_close_during_a_run(self):
        os.environ["FAKE_XCALIBRE"] = "sleep=30,spawn-child"
        w = self.ready()
        w.run()
        call = wait_for(self.trace)[0]
        self.answers = ["wait", "stop"]
        self.assertFalse(w.close())
        self.assertTrue(w.running and w.isVisible() and alive(call["pid"]))
        self.assertTrue(w.close())
        self.assertFalse(w.isVisible() or w.running or alive(call["pid"]))
        wait_for(lambda: not alive(call["child"]))
        run = json.loads(self.read("emirtool_runs/prep/mycell/run.json"))
        self.assertEqual(run["result"], "cancelled")

    def test_errors_on_the_way_are_shown(self):
        w = self.ready()
        real, P.build_run = P.build_run, None
        try:
            w.run()
        finally:
            P.build_run = real
        self.assertIn("run not started", w.statusBar().currentMessage())
        self.assertIn("TypeError", "\n".join(w.panel.log.lines()))
        self.assertTrue(w.statusBar().property("error") and w.panel.run_btn.isEnabled())
        w.setup.path = self.path("emir.cfg", "x.json")                    # emir.cfg is a file: cannot be written
        w.run()
        self.assertIn("setup not saved", w.statusBar().currentMessage())
        self.assertFalse(w.running)
        self.answers = ["keep", "close"]
        self.assertFalse(w.close())
        self.assertTrue(w.close())

    def test_close_saves_a_pending_edit(self):
        w = self.ready()
        self.type("cell", "last")
        self.assertTrue(w.close())
        self.assertEqual(Setup.load(self.setup_path).extraction.cell, "last")


class RunTab(GuiBase):
    """The Run tab against tests/fake_xa.py."""

    def test_preview_is_the_plan(self):
        w = self.on_run_tab(windows=[["9n", "10n"]])
        tab, plan = w.run_tab, xarun.plan(w.setup)
        self.assertEqual((tab.deck.text(), tab.command.text()),
                         (plan.deck_text.rstrip("\n"), core.command_line(plan.argv)))
        self.assertEqual(tab.notes.text().split("\n"), xarun.notes(w.setup, plan))
        self.assertEqual(self.field("run.netlist").placeholderText(), "CDLOUT/mycell.cdl")
        self.assertEqual(tab.instance.full_text(), "XI0")
        self.assertIn(XA.RATCL_WINDOWS.name + " 1n 2n", tab.ratcl_lines.text())
        self.assertIn("ra.ratcl", tab.in_force.full_text())
        self.assertIn("exists", tab.states["run.xa_cfg"].state.text())
        self.assertEqual((self.badge(), w.panel.run_btn.isEnabled()), ("No problems, 1 warning", True))
        self.assertEqual(w.panel.commands_btn.text(), "Deck\u2026")
        w.panel.commands_btn.click()
        self.assertEqual(self.shown[-1][0], "Deck")
        self.assertTrue(self.shown[-1][1].endswith(plan.deck_text))
        self.type("run.temp", "-40")
        self.assertIn("\n.temp -40\n", tab.deck.text())
        self.assertEqual(os.listdir(self.d).count("mycell_emir.sp"), 0)   # a view writes nothing

    def test_mode(self):
        w = self.on_run_tab(windows=[["9n", "10n"]])
        tab, radio = w.run_tab, self.field("run.mode")
        initial, emir = self.path("mycell_initial.sp"), self.path("mycell_emir.sp")
        self.assertTrue(radio.buttons["emir"].isChecked() and tab.windows.isEnabled())
        self.assertIn("becomes", tab.change.text())
        self.assertEqual(tab.deck_state.path.full_text(), emir)
        radio.buttons["initial"].click()
        self.settle()
        self.assertEqual((w.setup.run.mode, tab.windows.isEnabled()), ("initial", False))
        self.assertEqual(tab.deck_state.path.full_text(), initial)
        self.assertEqual(tab.deck.text(), D.deck_text(w.setup).rstrip("\n"))
        self.assertTrue(self.field("run.expect_initial").isVisible())
        self.assertFalse(self.field("run.expect_emir").isVisible())
        radio.buttons["emir"].click()
        self.settle()
        self.assertTrue(tab.windows.isEnabled() and self.field("run.expect_emir").isVisible())

    def test_tables(self):
        w = self.on_run_tab()
        run, supplies, windows = w.setup.run, w.run_tab.supplies, w.run_tab.windows
        supplies.table.setCurrentCell(1, 0)
        supplies.add_btn.click()
        QtTest.QTest.keyClicks(supplies.table.editors()[0], "VDD2")
        w._commit()
        self.assertEqual(run.supplies, [["VSS", "0", False], ["VDD", "0.9", True], ["VDD2", "", False]])
        self.settle()
        self.assertIn("run.supplies:2", [p.field for p in w.problems])
        self.assertTrue(supplies.table.property("error"))
        self.assertIn("Problem", supplies.table.item(2, 1).toolTip())
        supplies.table.item(2, 1).setText("1.8")
        supplies.table.item(2, 2).setCheckState(QtCore.Qt.CheckState.Checked)
        self.assertEqual(run.supplies[2], ["VDD2", "1.8", True])
        self.settle()
        self.assertFalse(supplies.table.property("error"))
        supplies.table.setCurrentCell(2, 0)
        supplies.remove_btn.click()
        self.assertEqual(run.supplies, [["VSS", "0", False], ["VDD", "0.9", True]])
        self.assertEqual(run.windows, [])
        windows.add_btn.click()
        w._commit()
        self.assertEqual(run.windows, [["", ""]])
        w.run_tab.from_file.click()
        self.settle()
        self.assertEqual((run.windows, w.problems), ([["1n", "2n"]], []))
        self.assertEqual(windows.table.item(0, 1).text(), "2n")
        self.write("ra.ratcl", b"temp 1\n")
        w.run_tab.from_file.click()
        self.assertIn("windows not loaded", self.status())
        self.assertEqual(run.windows, [["1n", "2n"]])

    def test_browse(self):
        w = self.on_run_tab()
        os.makedirs(self.path("sim"))
        self.file = self.path("sim")
        w.binder.browse("workdir", "x", True)
        self.assertEqual((w.setup.extraction.workdir, self.field("workdir").text()), (self.path("sim"),) * 2)
        self.file = self.d
        w.binder.browse("workdir", "x", True)
        self.type("run.rundir", "sim")
        self.file = self.write("sim/my.list", b"x\n")
        w.binder.browse("run.models", "x")
        self.assertEqual(w.setup.run.models, "my.list")                   # seen from the EMIR folder
        self.file = ""
        w.binder.browse("run.models", "x")
        self.assertEqual(w.setup.run.models, "my.list")

    def test_passing_runs(self):
        w = self.on_run_tab(windows=[["9n", "10n"]])
        self.run_to_end()
        self.assertEqual(self.rows(), [("EM/IR run", "ok", "4 of 4 checks passed")])
        self.assertEqual(self.status(), "RUN PASS: 4 of 4 checks ok")
        self.assertIn(b"\n  swin 9n 10n\n", self.read("ra.ratcl"))
        self.assertEqual(w.last_output, self.path("emir/mycell/run001"))
        self.assertIn("`swin 9n 10n` stays", w.run_tab.change.text())
        self.field("run.mode").buttons["initial"].click()
        self.run_to_end()                                                 # newest first
        t = w.panel.tables["run"]
        self.assertEqual([r[0] for r in self.rows()], ["Initial run", "EM/IR run"])
        self.assertEqual([t.item(r, 1).text() for r in (0, 1)], ["initial/mycell/run001", "emir/mycell/run001"])
        self.assertEqual(w.last_output, self.path("initial/mycell/run001"))
        t.itemDoubleClicked.emit(t.item(1, 0))
        self.assertIn(self.path("emir/mycell/run001"), self.shown[-1][0])
        self.assertIn("PASS xa.done", self.shown[-1][1])
        w.tabs.setCurrentIndex(0)                                         # the other tab keeps its own table
        self.assertEqual((self.rows(), w.panel.stack.currentWidget() is t), ([], False))

    def test_failing_and_unverified_run(self):
        w = self.on_run_tab()
        os.environ["FAKE_XA"] = "exit=2"
        self.run_to_end()
        self.assertEqual((self.rows()[0][1], bool(w.statusBar().property("error"))), ("failed", True))
        self.assertTrue(self.status().startswith("RUN FAIL: xa.exit got 2 expected 0"))
        os.environ["FAKE_XA"] = ""
        self.type("run.done_text", "")
        self.run_to_end()
        self.assertEqual([r[1] for r in self.rows()], ["unverified", "failed"])
        self.assertTrue(self.status().startswith("RUN UNVERIFIED: "))

    def test_one_chain_at_a_time_and_stop(self):
        os.environ["FAKE_XA"] = "sleep=30"
        w = self.on_run_tab()
        w.panel.run_btn.click()
        spin(lambda: self.rows() and self.rows()[0][1] == "running")
        self.assertIn("Running XA", self.status())
        call = wait_for(lambda: self.lines("xa.jsonl"))[0]
        w.tabs.setCurrentIndex(0)
        self.check_step("cdl", True)
        self.assertEqual((w.problems, w.panel.run_btn.isEnabled(), w.panel.stop_btn.isEnabled()), ([], False, True))
        w.run()                                                           # Ctrl+R on the other tab
        self.assertEqual(self.trace(), [])
        w.panel.stop_btn.click()
        spin(lambda: not w.running)
        self.assertTrue(w.panel.run_btn.isEnabled())
        w.tabs.setCurrentIndex(1)
        self.assertEqual(self.rows()[0][1], "cancelled")
        if "pid" in call:
            self.assertFalse(alive(call["pid"]))

    def test_preprocessing_disables_the_run_tab(self):
        os.environ["FAKE_XCALIBRE"] = "sleep=30"
        self.extracted()
        w = self.flow("gds")
        w.run()
        self.assertIn("Running the preprocessing", self.status())
        w.tabs.setCurrentIndex(1)
        self.assertEqual((w.problems, w.panel.run_btn.isEnabled()), ([], False))
        w.stop()
        spin(lambda: not w.running)
        self.assertTrue(w.panel.run_btn.isEnabled())

    def asks(self, text):
        """The run asks with `text`; Cancel starts and writes nothing, Run anyway runs."""
        w, before = self.win, sorted(os.listdir(self.d))
        self.answers = ["cancel", "run"]
        w.panel.run_btn.click()
        self.assertEqual((w.running, self.lines("xa.jsonl"), self.rows()), ("", [], []))
        self.assertIn(text, self.asked[-1][1])
        self.assertEqual(sorted(set(os.listdir(self.d)) - {"emirtool.json"}), sorted(set(before) - {"emirtool.json"}))
        self.run_to_end()
        self.assertEqual((self.rows()[0][1], len(self.asked)), ("ok", 2))

    def test_question_foreign_deck(self):
        self.write("mycell_emir.sp", b"* mine\n")
        w = self.on_run_tab()
        self.asks(self.path("mycell_emir.sp"))
        self.assertEqual(self.read("mycell_emir.sp").decode(), D.deck_text(w.setup))

    def test_question_output_in_use(self):
        self.write("out/old.txt", b"x")
        self.on_run_tab(output="out")
        self.asks(self.path("out"))

    def test_question_instance_and_spf(self):
        self.on_run_tab()
        self.write("mycell.pwr.spf", b".SUBCKT mycell B A VDD VSS\n")
        self.asks("differ from the power SPF file, back-annotation will fail")

    def test_question_instance_and_netlist(self):
        self.on_run_tab()
        self.write("CDLOUT/mycell.cdl", b".SUBCKT mycell A VDD B VSS\n.ENDS\n")
        self.asks("differ from the netlist, the instance connects the wrong nets")

    def test_output_folder(self):
        w = self.on_run_tab()
        self.assertEqual(w.panel.folder_btn.text(), "Output folder")
        w.panel.folder_btn.click()
        self.assertEqual(self.status(), "No XA run in this session yet")
        w.tabs.setCurrentIndex(0)
        w.panel.folder_btn.click()
        self.assertEqual(self.status(), "No preprocessing run of this cell yet")

    def test_folder_on_linux(self):
        """xdg-open with the original environment, not Qt; without it the status bar names the folder."""
        w = self.on_run_tab()
        w.last_output = self.path("CDLOUT")
        saved = {"_EMIRTOOL_PLATFORM": "linux", "LD_LIBRARY_PATH": "/own:/a", "PATH": self.path("bin"),
                 "EMIRTOOL_SAVED_ENV": json.dumps({"LD_LIBRARY_PATH": "/a", "QT_PLUGIN_PATH": "/p"})}
        with mock.patch.dict(os.environ, saved):
            w.panel.folder_btn.click()
            self.assertEqual(self.status(), "Folder: %s" % self.path("CDLOUT"))
            w.message("")
            os.chmod(self.write("bin/xdg-open", b'#!/bin/sh\necho "$1|$LD_LIBRARY_PATH|$QT_PLUGIN_PATH|'
                                                b'$EMIRTOOL_SAVED_ENV|" > "$FAKE_XA_TRACE"\n'), 0o755)
            w.panel.folder_btn.click()
            spin(lambda: os.path.exists(self.path("xa.jsonl")) and self.read("xa.jsonl").endswith(b"\n"))
        self.assertEqual(self.read("xa.jsonl").decode(), "%s|/a|/p||\n" % self.path("CDLOUT"))
        self.assertEqual(self.status(), "")


class Entry(GuiBase):
    def test_slot_exception_outside_app_main(self):
        """PyQt5 aborts on it with the default sys.excepthook; gui/qt.py replaces that one and no other."""
        code = ("import sys\n%sfrom emirtool.gui.qt import QtCore\napp = QtCore.QCoreApplication([])\n"
                "QtCore.QTimer.singleShot(0, lambda: 1 // 0)\nQtCore.QTimer.singleShot(50, app.quit)\n"
                "app.exec_()\nprint('goes on')\n")
        for own, text in (("", "ZeroDivisionError"), ("sys.excepthook = lambda *a: print('own')\n", "own")):
            p = subprocess.run([sys.executable, "-c", code % own], cwd=ROOT, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, universal_newlines=True)
            self.assertEqual((p.returncode, p.stdout.splitlines()[-1]), (0, "goes on"), p.stdout)
            self.assertIn(text, p.stdout)

    def test_main_shows_slot_exceptions(self):
        """app.main opens the window, an exception in a slot goes to its status bar and log, the exit code is 0."""
        from emirtool.gui import app
        from emirtool.gui.mainwindow import MainWindow
        seen = {}

        def look():
            w = next(x for x in APP.topLevelWidgets() if isinstance(x, MainWindow) and x.isVisible())
            QtCore.QTimer.singleShot(0, lambda: 1 // 0)

            def finish():
                seen["status"], seen["log"] = w.statusBar().currentMessage(), w.panel.log.toPlainText()
                w.close()
                APP.quit()
            QtCore.QTimer.singleShot(200, finish)
        QtCore.QTimer.singleShot(100, look)
        self.assertEqual(app.main(self.setup_path, {"cell": "c"}, "light"), 0)
        self.assertIn("unexpected error", seen["status"])
        self.assertIn("ZeroDivisionError", seen["log"])
        from emirtool.gui import theme
        theme.apply(APP, "dark", persist=False)


if __name__ == "__main__":
    unittest.main()
