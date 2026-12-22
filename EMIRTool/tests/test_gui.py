"""The window (emirtool.gui): offscreen Qt, synthetic names, tests/fake_xcalibre.py as the wrapper.

Run:  cd EMIRTool && PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 -m unittest tests/test_gui.py
Asserts on the Setup object, widget state and files, not on pixels. Qt messages, exceptions raised in slots and
everything written to sys.stderr during a test are collected; a test fails when any appeared. Without a Qt binding
every test is skipped.
"""
import atexit
import io
import json
import os
import sys
import tempfile
import time
import traceback
import unittest
from contextlib import redirect_stderr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import FAKE_CMD, GOLDEN, WorkDir, alive, wait_for  # noqa: E402

os.environ.setdefault("PYQTGRAPH_QT_LIB", "PyQt5")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_CFG = tempfile.TemporaryDirectory(prefix="emir gui cfg ")
atexit.register(_CFG.cleanup)
os.environ["XDG_CONFIG_HOME"] = _CFG.name            # the theme must not touch the user's settings

try:
    from pyqtgraph.Qt import QtCore, QtTest, QtWidgets
    QT_ERROR = None
except Exception as e:
    QT_ERROR = e

from emirtool import extract as E  # noqa: E402
from emirtool import xcalibre as X  # noqa: E402
from emirtool.setup import Setup  # noqa: E402

# messages of the offscreen platform plugin itself
IGNORED_QT = ("This plugin does not support propagateSizeHints()", "This plugin does not support raise()",
              "This plugin does not support grabbing the keyboard")
APP = None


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


class GuiBase(WorkDir):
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
                                 "lpe_output": "{cell}.spf"}, **overrides))

    def type(self, field, text):
        """Replace the text of a field with the keyboard."""
        edit = self.win.tab.fields[field]
        edit.selectAll()
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key.Key_Delete)
        QtTest.QTest.keyClicks(edit, text)

    def run_to_end(self):
        self.win.panel.run_btn.click()
        self.assertTrue(self.win.running, self.win.statusBar().currentMessage())
        spin(lambda: not self.win.running)

    def rows(self):
        t = self.win.panel.table
        return [tuple(t.item(r, c).text() for c in (0, 1, 3)) for r in range(t.rowCount())]

    def badge(self):
        return self.win.badge.text()

    def saved(self):
        spin(lambda: not self.win._dirty)
        return json.loads(self.read("emirtool.json"))["extraction"]

    def cfg_text(self):
        """The text the button Text… shows."""
        self.win.tab.cfg.buttons["Text…"].click()
        self.assertEqual(self.shown[-1][0], "LPE config file")
        return self.shown[-1][1]

    def pairs(self):
        """The cfg table as shown."""
        t = self.win.tab.cfg.table
        return [[t.item(r, 0).text(), t.item(r, 1).text()] for r in range(t.rowCount())]


class Form(GuiBase):
    def test_default_window(self):
        w = self.open()
        ex = w.setup.extraction
        for step in X.STEPS:
            self.assertEqual(w.tab.previews[step].text(), E.command_line(E.step_command(ex, step)))
            self.assertTrue(w.tab.checks[step].isChecked())
        with open(GOLDEN) as fh:
            self.assertEqual(self.cfg_text(), fh.read())
        self.assertEqual(self.pairs(), X.cfg_defaults())
        self.assertEqual(w.tab.fields["workdir"].text(), self.d)
        time.sleep(0.6)
        APP.processEvents()
        self.assertEqual(os.listdir(self.d), [])                          # nothing written before the first edit

    def test_every_field_has_one_widget_with_registry_texts(self):
        w = self.open()
        registry = set(s.field for s in X.SWITCHES if s.field)
        self.assertEqual(set(w.tab.fields), registry | {"workdir", "xcalibre", "lpe_output"}
                         | set("extra_args:" + s for s in X.STEPS))
        for s in X.SWITCHES:
            if s.field:
                tip = w.tab.fields[s.field].toolTip()
                for text in (s.name + " (", s.note, s.source, "unchecked"):
                    self.assertIn(text, tip)
        self.assertEqual(sorted(w.tab.inputs), ["cdl_file", "gds_file"])

    def test_form_fits_the_default_size(self):
        """Nothing of the form scrolls at 1200 x 820."""
        w = self.open()
        area = w.tabs.widget(0)
        self.assertEqual((w.width(), w.height()), (1200, 820))
        self.assertEqual((area.verticalScrollBar().maximum(), area.horizontalScrollBar().maximum()), (0, 0))
        self.assertEqual(w.tab.cfg.table.verticalScrollBar().maximum(), 0)

    def test_room_for_names_commands_and_keys(self):
        """At 1200 x 820, measured with the fonts in use."""
        w = self.ready(xcalibre="xcalibre")
        tab, table = w.tab, w.tab.cfg.table

        def shown(field):
            """Characters a line edit shows: its contents without 2 px at each side."""
            edit = tab.fields[field]
            opt = QtWidgets.QStyleOptionFrame()
            edit.initStyleOption(opt)
            inner = edit.style().subElementRect(QtWidgets.QStyle.SubElement.SE_LineEditContents, opt, edit)
            return (inner.width() - 4) // edit.fontMetrics().horizontalAdvance("0")
        self.assertGreaterEqual(shown("lib"), 24)
        self.assertGreaterEqual(shown("cell"), 24)
        self.assertGreaterEqual(shown("xcalibre"), 12)

        def lines(step):
            edit = tab.previews[step].edit
            return edit.document().documentLayout().documentSize().height(), edit.verticalScrollBar().maximum()
        for step in X.STEPS:                                              # height of a plain text document: in lines
            self.assertLessEqual(lines(step)[0], 2, step)
        self.type("lib", "library_12ch")
        self.type("cell", "cell_with_20_letters")
        for step in X.STEPS:
            self.assertEqual(lines(step)[1], 0, step)                     # nothing hidden
        log = w.panel.log
        w.log(*["line " + "x" * 300] * 40)                                # wider than the view: with a scroll bar
        APP.processEvents()
        count = log.blockCount() - log.firstVisibleBlock().blockNumber()  # the view stands at the end
        self.assertGreaterEqual(count, 3)

        fm = table.fontMetrics()
        self.assertGreaterEqual(table.columnWidth(0), max(fm.boundingRect(k.name).width() for k in X.CFG_KEYS) + 6)
        self.assertGreaterEqual(table.columnWidth(1), fm.boundingRect("RES NODE").width() + 6)

    def test_config_text_button(self):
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
                            ("cdl_file", "x/{cell}.cdl"), ("lpe_output", "*.spf")):
            self.type(field, text)
            self.assertEqual(getattr(ex, field), text)
        self.type("extra_args:lpe", "-x 1")
        w.tab.checks["gds"].click()
        self.assertEqual((ex.extra_args["lpe"], ex.steps["gds"]), ("-x 1", False))
        self.assertIn("-s x/c2.cdl", w.tab.previews["lpe"].text())
        self.assertNotIn("-res", w.tab.previews["lpe"].text().split())
        self.assertTrue(w.tab.previews["lpe"].text().endswith("-cfg emir.cfg -x 1"))
        d = self.saved()
        self.assertEqual((d["lib"], d["cell"], d["temp"], d["steps"]["gds"], d["extra_args"]["lpe"]),
                         ("other_lib", "c2", "-40", False, "-x 1"))
        self.assertEqual(Setup.load(self.setup_path).extraction, ex)
        w.tab.previews["cdl"].copy_btn.click()
        self.assertEqual(QtWidgets.QApplication.clipboard().text(), w.tab.previews["cdl"].text())

    def test_work_directory(self):
        w = self.ready()
        os.mkdir(self.path("sub"))
        self.type("workdir", "sub")
        self.assertEqual(w.setup.extraction.workdir, self.path("sub"))
        w.tab.fields["workdir"].editingFinished.emit()
        self.assertEqual(w.tab.fields["workdir"].text(), self.path("sub"))
        self.assertEqual(self.saved()["workdir"], "sub")
        self.type("workdir", "")
        self.assertIn("workdir", [p.field for p in w.problems])
        self.assertEqual(self.saved()["workdir"], "")
        self.file = self.d
        w.tab.browse_workdir()
        self.assertEqual((w.setup.extraction.workdir, w.problems), (self.d, []))

    def test_existing_setup_and_overrides(self):
        self.ex.corner = "slow"
        self.ex.steps["cdl"] = False
        self.ex.cfg = [["NUM_CORES", "4"], ["SHORT_PINS", "YES"]]
        Setup(self.ex).save(self.setup_path)
        before = self.read("emirtool.json")
        w = self.open(cell="from_cli")
        self.assertEqual((w.tab.fields["corner"].text(), w.tab.fields["cell"].text()), ("slow", "from_cli"))
        self.assertFalse(w.tab.checks["cdl"].isChecked())
        self.assertEqual(self.pairs(), [["NUM_CORES", "4"], ["SHORT_PINS", "YES"]])
        self.assertEqual(w.path_label.full_text(), self.setup_path)
        time.sleep(0.6)
        APP.processEvents()
        self.assertEqual(self.read("emirtool.json"), before)
        self.type("temp", "25")
        self.assertEqual(self.saved()["cell"], "from_cli")                # saved with the next edit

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
        run, cell = w.panel.run_btn, w.tab.fields["cell"]
        self.assertEqual((self.badge(), run.isEnabled()), ("No problems, 1 warning", True))    # blank in the path
        self.type("cell", "")
        self.assertEqual((self.badge(), run.isEnabled()), ("1 problem, 1 warning", False))
        self.assertTrue(cell.property("error") and w.badge.property("problems"))
        self.assertIn("Problem: cell is empty", cell.toolTip())
        self.type("res", "10k")
        self.type("extra_args:gds", "'")
        self.assertEqual(self.badge(), "3 problems, 1 warning")
        self.assertTrue(w.tab.fields["extra_args:gds"].property("error"))
        self.assertIn("no command", w.tab.previews["gds"].text())
        self.assertFalse(w.tab.previews["gds"].copy_btn.isEnabled())
        w.badge.click()
        items = w._problems_dialog.list
        self.assertEqual(items.count(), 4)
        focus = []
        w.tab.focus_field = focus.append
        row = [p.field for p in w.problems].index("cell")
        items.itemDoubleClicked.emit(items.item(row))
        self.assertEqual(focus, ["cell"])
        del w.tab.focus_field
        for f, text in (("res", "1"), ("extra_args:gds", ""), ("cell", "c")):
            self.type(f, text)
        self.assertEqual((self.badge(), run.isEnabled(), items.count()), ("No problems, 1 warning", True, 1))
        self.assertFalse(cell.property("error"))
        for step in X.STEPS:
            w.tab.checks[step].click()
        self.assertEqual([p.field for p in w.problems], ["steps"])
        self.assertTrue(w.tab.checks["cdl"].property("error"))
        for field in ("steps", "cfg", "cfg:3", "cell", "extra_args:lpe", "unknown"):
            w.jump(field)                                                 # every kind of Issue.field is accepted
        self.assertEqual(w.tab.cfg.table.currentRow(), 3)

    def test_command_not_found(self):
        w = self.ready(xcalibre="no-such-xcalibre")
        self.assertEqual([p.field for p in w.problems], ["xcalibre"])
        self.assertIn("alias", w.tab.fields["xcalibre"].toolTip())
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
        w.tab.checks["gds"].click()
        w.panel.commands_btn.click()
        title, text = self.shown[0]
        ex = w.setup.extraction
        lines = [E.command_line(E.step_command(ex, s)) for s in ("cdl", "lpe")]
        self.assertIn("\n".join(lines), text)
        self.assertNotIn("-gds", text)
        self.assertTrue(text.endswith(E.cfg_text(ex)))


class CfgTable(GuiBase):
    def press(self, name):
        self.win.tab.cfg.buttons[name].click()

    def state(self):
        return self.win.tab.cfg.state.text()

    def edit_cell(self, row, col, text):
        """Type into a cell and leave its editor open."""
        t = self.win.tab.cfg.table
        t.setCurrentCell(row, col)
        t.editItem(t.item(row, col))
        editor, = t.editors()
        editor.selectAll()
        QtTest.QTest.keyClicks(editor, text)

    def test_yes_no_switch(self):
        w = self.ready()
        t, cfg = w.tab.cfg.table, w.setup.extraction.cfg
        t.setCurrentCell(1, 1)
        t.setFocus()
        QtTest.QTest.keyClick(t, QtCore.Qt.Key.Key_Space)
        self.assertEqual((cfg[1], t.item(1, 1).text()), (["TARGET_PWRA", "NO"], "NO"))
        self.assertIn("TARGET_PWRA: NO\n", self.cfg_text())
        rect = t.visualItemRect(t.item(1, 1))                             # one click on the box
        QtTest.QTest.mouseClick(t.viewport(), QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                QtCore.QPoint(rect.left() + 9, rect.center().y()))
        self.assertEqual(cfg[1], ["TARGET_PWRA", "YES"])
        self.assertEqual(self.saved()["cfg"], X.cfg_defaults())

    def test_values_keys_and_errors(self):
        w = self.ready()
        t, cfg = w.tab.cfg.table, w.setup.extraction.cfg
        self.edit_cell(0, 1, "0")
        w.tab.commit()
        self.assertEqual((cfg[0][1], [p.field for p in w.problems]), ("0", ["cfg:0"]))
        self.assertTrue(t.property("error"))
        self.assertIn("Problem: cfg: NUM_CORES wants a whole number", t.item(0, 1).toolTip())
        self.edit_cell(0, 1, "8")
        w.tab.commit()
        self.assertEqual((w.problems, t.property("error")), ([], False))
        self.assertNotIn("Problem", t.item(0, 0).toolTip())
        self.edit_cell(3, 0, "EM_EXTRACTION")                             # a duplicate; now a YES/NO key with text
        w.tab.commit()
        self.assertEqual([p.field for p in w.problems], ["cfg:3", "cfg"])
        self.assertTrue(t.item(3, 1).flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        self.edit_cell(3, 1, "NO")
        w.tab.commit()
        self.assertTrue(t.item(3, 1).flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable)

    def test_open_editor_survives_a_refresh(self):
        w = self.ready()
        self.edit_cell(0, 1, "12")
        w.refresh()
        w.tab.commit()
        self.assertEqual(w.setup.extraction.cfg[0], ["NUM_CORES", "12"])

    def test_add_remove_reorder_defaults(self):
        w = self.ready()
        t = w.tab.cfg.table
        t.setCurrentCell(0, 0)
        self.press("Add")
        editor, = t.editors()
        QtTest.QTest.keyClicks(editor, "X_NEW")
        w.tab.commit()
        self.edit_cell(1, 1, "abc")
        w.tab.commit()
        want = X.cfg_defaults()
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
        self.assertEqual((self.pairs(), want), (want, X.cfg_defaults()))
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
        self.assertEqual(self.pairs(), X.cfg_defaults())
        self.assertIn("line 2 is not KEY: VALUE", self.shown[0][1])
        self.assertIn("line 4", self.shown[0][1])
        self.file = self.write("empty.cfg", b"\n")
        self.press("Load file\u2026")
        self.assertEqual(self.pairs(), X.cfg_defaults())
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
        from emirtool.gui.extract_tab import CFG_STATE_TEXT as TEXT
        w = self.ready()
        self.assertEqual((self.state(), w.tab.cfg.path.full_text()), (TEXT["absent"], self.path("emir.cfg")))
        self.press("Write file")
        self.assertEqual(self.state(), TEXT["same"])
        with open(GOLDEN, "rb") as fh:
            self.assertEqual(self.read("emir.cfg"), fh.read())
        self.assertEqual(self.saved()["cfg_written_sha256"], w.setup.extraction.cfg_written_sha256)
        self.edit_cell(0, 1, "8")
        self.press("Write file")                                          # takes the open cell; own file: no question
        self.assertTrue(self.read("emir.cfg").startswith(b"NUM_CORES: 8\n"))
        self.edit_cell(0, 1, "9")
        w.tab.commit()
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
        self.assertEqual(self.rows(), [(X.STEP_TITLES[s], "ok", "4 of 4 checks passed") for s in X.STEPS])
        log = w.panel.log.lines()
        for line in ("[cdl] " + w.tab.previews["cdl"].text(), "[lpe] fake_xcalibre: step lpe",
                     "PASS cdl.exit got 0 expected 0", "EXTRACT PASS: 3 of 3 steps ok"):
            self.assertIn(line, log)
        self.assertEqual(log[-1], w.statusBar().currentMessage())
        self.assertFalse(w.statusBar().property("error"))
        run = json.loads(self.read("emirtool_runs/extract/mycell/run.json"))
        self.assertEqual((run["result"], run["setup"]), ("ok", self.setup_path))
        self.assertEqual((w.panel.run_btn.isEnabled(), w.panel.stop_btn.isEnabled()), (True, False))
        self.assertEqual(Setup.load(self.setup_path).extraction, w.setup.extraction)
        self.assertIn("exists, modified", w.tab.inputs["cdl_file"][1].text())
        w.panel.table.itemDoubleClicked.emit(w.panel.table.item(1, 0))
        title, text = self.shown[-1]
        self.assertEqual(title, "GDS export")
        self.assertIn("PASS gds.header got 00060002 expected 00060002", text)
        self.assertIn("fake_xcalibre: step gds", text)
        self.assertEqual(self.asked, [])
        w.tab.checks["cdl"].click()                                       # the second run has its own rows
        w.tab.checks["gds"].click()
        self.run_to_end()
        self.assertEqual(self.rows(), [("LPE run", "ok", "4 of 4 checks passed")])

    def test_failing_run(self):
        os.environ["FAKE_XCALIBRE"] = "exit-cdl=3"
        w = self.ready()
        self.run_to_end()
        self.assertEqual([r[1] for r in self.rows()], ["failed", "skipped", "skipped"])
        self.assertEqual(self.rows()[0][2], "cdl.exit got 3 expected 0")
        self.assertTrue(w.statusBar().property("error"))
        self.assertTrue(w.statusBar().currentMessage().startswith("EXTRACT FAIL: cdl failed: "))
        w.show_step("gds")
        self.assertIn("the command was not started", self.shown[-1][1])

    def test_unverified_run(self):
        w = self.ready(lpe_output="")
        self.run_to_end()
        self.assertEqual([r[1] for r in self.rows()], ["ok", "ok", "unverified"])
        self.assertTrue(w.statusBar().currentMessage().startswith("EXTRACT UNVERIFIED: "))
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

    def test_foreign_config(self):
        w = self.ready()
        mine = b"NUM_CORES: 2\nX_MINE: 1\n"
        self.write("emir.cfg", mine)
        self.answers = ["cancel", "load", "overwrite"]
        w.panel.run_btn.click()
        self.assertEqual((w.running, self.trace(), self.read("emir.cfg")), (False, [], mine))
        self.assertIn(self.path("emir.cfg"), self.asked[0][1])
        w.panel.run_btn.click()
        self.assertEqual((w.running, self.pairs()), (False, [["NUM_CORES", "2"], ["X_MINE", "1"]]))
        w._save_timer.stop()
        w.tab.cfg._replace(X.cfg_defaults())
        self.run_to_end()
        self.assertEqual([r[1] for r in self.rows()], ["ok"] * 3)
        self.assertEqual((self.answers, self.trace()[2]["cfg"]), ([], E.cfg_text(w.setup.extraction)))

    def test_load_question_with_the_same_file_text(self):
        """After 'load' the file is the text of the table: the next run does not ask again."""
        w = self.ready()
        self.write("emir.cfg", b"NUM_CORES: 2\n")
        self.answers = ["load"]
        w.run()
        self.run_to_end()
        self.assertEqual((len(self.asked), self.trace()[2]["cfg"]), (1, "NUM_CORES: 2\n"))

    def test_stop(self):
        os.environ["FAKE_XCALIBRE"] = "sleep=30"
        w = self.ready()
        w.panel.run_btn.click()
        call = wait_for(self.trace)[0]
        spin(lambda: w.panel.state["cdl"] == "running")
        self.assertEqual((w.panel.run_btn.isEnabled(), w.panel.stop_btn.isEnabled()), (False, True))
        w.run()                                                           # Ctrl+R during a run does nothing
        w.show_step("cdl")
        self.assertIn("CDL export: running", self.shown[-1][1])
        spin(lambda: w.panel.table.item(0, 2).text() > "0.0 s")           # elapsed ticks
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
        run = json.loads(self.read("emirtool_runs/extract/mycell/run.json"))
        self.assertEqual(run["result"], "cancelled")

    def test_errors_on_the_way_are_shown(self):
        w = self.ready()
        real, E.build_run = E.build_run, None
        try:
            w.run()
        finally:
            E.build_run = real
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


class Entry(GuiBase):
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
