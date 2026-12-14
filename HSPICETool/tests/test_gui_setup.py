"""Tests of the setup window (hspicetool.gui): offscreen Qt, synthetic netlists, tests/fake_hspice.py.

Run:  cd HSPICETool && PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 -m unittest tests.test_gui_setup -v
Asserts on the Setup object, widget state and files, not on pixels. Qt messages, exceptions raised in
slots and everything written to sys.stderr during the module are collected; the last test fails when
any appeared.
"""
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("PYQTGRAPH_QT_LIB", "PyQt5")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_CFG = tempfile.TemporaryDirectory(prefix="hsp gui cfg ")
os.environ["XDG_CONFIG_HOME"] = _CFG.name          # theme persistence must not touch the user's settings

try:
    from pyqtgraph.Qt import QtCore, QtWidgets
    QT_ERROR = None
except Exception as e:                               # no Qt binding: every test is skipped
    QT_ERROR = e

from hspicetool import analyses as an  # noqa: E402
from hspicetool import deck  # noqa: E402
from hspicetool import setup as S  # noqa: E402
from hspicetool.analyses import Sweep  # noqa: E402

FAKE_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(os.path.join(HERE, "fake_hspice.py")))
LAUNCHER = os.path.join(ROOT, "hspice.py")

NETLIST = """* gui test amplifier
.param vdd=0.8 ibias=10u wn=1u
vsup vdd 0 dc 'vdd'
vin in 0 dc 0.4 ac 1
rsrc in a 50
x1 a out vdd 0 amp
rload out 0 10k
.subckt amp inp outp vp vn
m1 n1 inp vn vn nch w=wn l=0.1u
x2 n1 outp vn core
.ends amp
.subckt core a b c
r1 a n1 1k
c1 n1 c 1p
r2 n1 b 1k
.ends core
.tran 1n 5n
.end
"""
LIB1 = ".lib tt\n.model nch nmos level=1\n.endl tt\n.lib ss\n.model nch nmos level=1\n.endl ss\n" \
       ".lib ff\n.model nch nmos level=1\n.endl ff\n"
LIB2 = ".lib res_typ\n.endl\n.lib res_slow\n.endl\n"

# Qt messages that the offscreen platform plugin itself emits (not caused by this code)
IGNORED_QT = ("This plugin does not support propagateSizeHints()",
              "This plugin does not support raise()",
              "This plugin does not support grabbing the keyboard")

CAPTURE = {"qt": [], "exc": [], "stderr": []}
_ORIG = {}
APP = None


class _Tee(object):
    def __init__(self, stream):
        self.stream = stream

    def write(self, s):
        CAPTURE["stderr"].append(s)
        return self.stream.write(s)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, k):
        return getattr(self.stream, k)


def _qt_handler(mode, context, message):
    if not any(m in message for m in IGNORED_QT):
        CAPTURE["qt"].append(message)


def _excepthook(tp, val, tb):
    import traceback
    CAPTURE["exc"].append("".join(traceback.format_exception(tp, val, tb)))


def setUpModule():
    global APP
    if QT_ERROR is not None:
        return
    QtCore.QSettings.setPath(QtCore.QSettings.Format.NativeFormat, QtCore.QSettings.Scope.UserScope, _CFG.name)
    APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test_gui_setup"])
    from hspicetool.gui import theme
    theme.apply(APP, "dark", persist=False)
    _ORIG["handler"] = QtCore.qInstallMessageHandler(_qt_handler)
    _ORIG["hook"] = sys.excepthook
    sys.excepthook = _excepthook
    _ORIG["stderr"] = sys.stderr
    sys.stderr = _Tee(sys.stderr)


def tearDownModule():
    if QT_ERROR is not None:
        return
    sys.stderr = _ORIG.get("stderr", sys.stderr)
    sys.excepthook = _ORIG.get("hook", sys.__excepthook__)
    QtCore.qInstallMessageHandler(_ORIG.get("handler"))


def mainwindow_bool(v):
    from hspicetool.gui.mainwindow import _as_bool
    return _as_bool(v)


def spin(cond, timeout=30.0):
    """Process events until cond() is true; returns cond()."""
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        APP.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    APP.processEvents()
    return cond()


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


@unittest.skipIf(QT_ERROR is not None, "Qt binding not importable: %s" % QT_ERROR)
class GuiBase(unittest.TestCase):
    def setUp(self):
        QtCore.QSettings("EmbeddedSilicon", "HSPICETool").remove("setup_window")   # window preferences
        self._td = tempfile.TemporaryDirectory(prefix="hsp gui ")
        self.d = self._td.name
        self.nl = write(os.path.join(self.d, "my amp.sp"), NETLIST)
        os.makedirs(os.path.join(self.d, "models"))
        self.lib1 = write(os.path.join(self.d, "models", "core.lib"), LIB1)
        self.lib2 = write(os.path.join(self.d, "models", "res.lib"), LIB2)
        self.setup_path = S.default_setup_path(self.nl)
        self.wins = []

    def tearDown(self):
        for w in self.wins:
            try:
                w.ask = lambda *a, **k: "stop"
                if w.runner is not None:
                    w.runner.cancel_all()
                    spin(lambda: not w.runner.busy(), 15)
                w.close()
                w.deleteLater()
            except RuntimeError:
                pass
        APP.processEvents()
        self._td.cleanup()

    def open(self, setup_path=None, restore=False):
        """The setup window as `hspice.py <netlist>` opens it (empty setup); restore=True as with --restore (the saved
        setup file loaded), which the tests about a saved setup use."""
        from hspicetool.gui.mainwindow import MainWindow
        kw = {"restore": True} if restore else {}
        w = MainWindow(self.nl, setup_path=setup_path, **kw) if setup_path else MainWindow(self.nl, **kw)
        self.wins.append(w)
        w.show()
        self.assertTrue(w.wait_idle(), "background work did not finish")
        self.assertIsNotNone(w.netlist)
        return w

    def free(self, w):
        """Close and delete a window now (each window kept to the end costs memory in the shared test process)."""
        w.ask = lambda *a, **k: "stop"
        w.close()
        w.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        APP.processEvents()
        if w in self.wins:
            self.wins.remove(w)

    def full_setup(self):
        """2 model files, 3 corners x 2 temps, variables, TRAN + AC + NOISE + Monte Carlo, HB + HBNOISE,
        probes, measures with specs, options, extra lines."""
        s = S.Setup.new(self.nl)
        m1 = s.add_model(self.lib1, "lib", "tt")
        m2 = s.add_model(self.lib2, "lib", "res_typ")
        s.corners = [S.Corner("tt", True, {}, [27.0, 85.0]),
                     S.Corner("ss", True, {m1.id: "ss", m2.id: "res_slow"}, [-40.0, 125.0], {"vdd": "0.72"}),
                     S.Corner("ff", True, {m1.id: "ff", m2.id: "-"}, [-40.0, 27.0])]
        s.params = [S.Param("vdd", "0.8"), S.Param("ibias", "12u"), S.Param("newvar", "3", False)]
        s.add_analysis("TRAN", {"tstep": "10p", "tstop": "5n"}, Sweep("monte", count="9"))
        s.add_analysis("AC", {"fsweep": "DEC 10 1k 10G"})
        s.add_analysis("NOISE", {"output": "v(out)", "input": "vin"})
        s.add_analysis("HB", {"tones": "1G", "nharms": "8"})
        s.add_analysis("HBNOISE", {"output": "v(out)", "insrc": "rsrc", "fsweep": "LIN 11 0.9g 1.1g"})
        s.monte.seed = "17"
        s.monte.split_jobs = 3
        s.probes = [S.Probe("TRAN", "v(out)"), S.Probe("AC", "vdb(out) vp(out)"), S.Probe("HB", "v(out)[1]")]
        s.measures = [S.Measure("tdelay", "TRAN", "TRIG v(in) VAL=0.4 RISE=1 TARG v(out) VAL=0.4 FALL=1", True,
                                "", "100p", "s"),
                      S.Measure("gain_dc", "AC", "FIND vdb(out) AT=1k", True, "40", "", "dB")]
        s.options.values["RUNLVL"] = "5"
        s.options.values["NOMOD"] = ""
        s.options.raw_lines = [".OPTION INGOLD=2"]
        s.extra_lines = "* stimulus\n.IC v(out)=0\n"
        s.simulator.parallel_jobs = 2
        return s


class Persistence(GuiBase):
    def test_no_file_until_change_then_autosave(self):
        w = self.open()
        self.assertFalse(os.path.exists(self.setup_path), "a setup file was written without a change")
        w.main_tab.add("TRAN")
        self.assertTrue(w.wait_idle())
        self.assertTrue(os.path.exists(self.setup_path), "no autosave after a change")
        s = S.Setup.load(self.setup_path)
        self.assertEqual([a.type for a in s.analyses], ["TRAN"])
        with open(self.nl, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), NETLIST)                    # the netlist is never written

    def test_round_trip_every_tab(self):
        s = self.full_setup()
        s.save(self.setup_path)
        expected = s.to_json(os.path.dirname(self.setup_path))
        w = self.open(restore=True)
        # every tab shows the setup
        self.assertEqual(w.main_tab.list.count(), 3)
        self.assertEqual(w.rf_tab.list.count(), 2)
        ct = w.corners_tab
        self.assertEqual(ct.models.rowCount(), 2)
        self.assertEqual(ct.corners.rowCount(), 3)
        self.assertEqual(ct.corners.columnCount(), 2 + 2 + 2)
        self.assertEqual(ct.corners.item(1, ct._col_temps()).text(), "-40 125")
        self.assertEqual(ct.corners.item(1, ct._col_temps() + 1).text(), "vdd=0.72")
        self.assertEqual(ct.corners.cellWidget(2, 3).currentText(), "(omit)")
        self.assertEqual(ct.corners.cellWidget(1, 2).currentText(), "ss")
        self.assertEqual(w.variables_tab.table.rowCount(), 3)
        self.assertEqual(w.variables_tab.table.item(2, 3).text(), "new (not in the netlist)")
        self.assertEqual(w.variables_tab.seed.text(), "17")
        self.assertEqual(w.variables_tab.split.value(), 3)
        self.assertEqual(w.outputs_tab.probes.rowCount(), 3)
        self.assertEqual(w.outputs_tab.meas.rowCount(), 2)
        self.assertEqual(w.outputs_tab.meas.item(0, w.outputs_tab.M_MAX).text(), "100p")
        self.assertEqual(w.options_tab.common["RUNLVL"].currentData(), "5")
        self.assertIn("NOMOD", w.options_tab.more.text())
        self.assertEqual(w.options_tab.extra.toPlainText(), s.extra_lines)
        self.assertEqual(w.options_tab.parallel.value(), 2)
        self.assertEqual(w.setup.to_json(os.path.dirname(self.setup_path)), expected)
        self.assertEqual(w.problems(), [], w.problems())
        # one edit through the UI, autosave, reopen: identical setup and widgets
        ct.set_cell(0, ct._col_temps(), "27, 85, 105")
        self.assertTrue(w.wait_idle())
        self.assertEqual(w.setup.corners[0].temps, [27.0, 85.0, 105.0])
        w.close()
        expected["corners"][0]["temps"] = [27.0, 85.0, 105.0]
        w2 = self.open(restore=True)
        self.assertEqual(w2.setup.to_json(os.path.dirname(self.setup_path)), expected)
        self.assertEqual(w2.corners_tab.corners.item(0, w2.corners_tab._col_temps()).text(), "27 85 105")
        self.assertEqual(w2.rf_tab.list.count(), 2)
        self.assertIn("hb", w2.rf_tab.list.item(0).text())


    def test_setup_path_argument(self):
        """A setup file given explicitly is loaded and autosaved instead of <netlist>.hspicetool.json."""
        custom = os.path.join(self.d, "setups", "corner study.json")
        s = S.Setup.new(self.nl)
        s.add_analysis("AC", {"fsweep": "DEC 10 1k 1G"})
        s.save(custom)
        w = self.open(custom)
        self.assertEqual(w.setup_path, custom)
        self.assertEqual([e.type for e in w.setup.analyses], ["AC"])
        w.setup.params = [S.Param("vdd", "0.9")]
        w.changed("params")
        self.assertTrue(w.wait_idle())
        self.assertEqual([p.value_text for p in S.Setup.load(custom).params], ["0.9"])
        self.assertFalse(os.path.exists(self.setup_path))           # the default file is not touched
        self.free(w)


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


class StartState(GuiBase):
    """The window starts with an empty setup; the saved one is loaded only on request (--restore, --setup FILE, Setup >
    Load Saved Setup), and protected by <setup file>.bak before the first write of a session that did not load it."""

    def saved(self):
        s = self.full_setup()
        s.save(self.setup_path)
        return s, read_bytes(self.setup_path)

    def assert_empty_window(self, w):
        self.assertEqual((w.setup.analyses, w.setup.probes, w.setup.measures, w.setup.corners), ([], [], [], []))
        self.assertEqual((w.main_tab.list.count(), w.rf_tab.list.count(), w.outputs_tab.probes.rowCount(),
                          w.corners_tab.corners.rowCount()), (0, 0, 0, 0))
        self.assertTrue(w.setup_is_empty())

    def test_default_start_is_empty_and_writes_nothing(self):
        _, before = self.saved()
        w = self.open()
        self.assert_empty_window(w)
        log = w.log_window.view.toPlainText()
        self.assertIn("the saved setup %s (modified " % self.setup_path, log)
        self.assertIn("Load Saved Setup (Ctrl+L)", log)
        self.assertIn("--restore", log)
        self.assertIn("Saved setup my amp.sp.hspicetool.json (modified ", w.statusBar().currentMessage())
        self.assertTrue(w.a_load_saved.isEnabled())
        self.assertEqual(w.a_load_saved.shortcut().toString(), "Ctrl+L")
        self.assertIn(w.a_load_saved, w.menuBar().actions()[0].menu().actions())
        self.free(w)                                                # open and close without an edit
        self.assertEqual(read_bytes(self.setup_path), before)
        self.assertFalse(os.path.exists(self.setup_path + ".bak"))
        w = self.open(restore=True)                                 # --restore: loaded, as before
        self.assertEqual([e.type for e in w.setup.analyses], ["TRAN", "AC", "NOISE", "HB", "HBNOISE"])
        self.assertEqual(w.main_tab.list.count(), 3)
        self.assertNotIn("not loaded", w.log_window.view.toPlainText())
        self.free(w)
        self.assertEqual(read_bytes(self.setup_path), before)

    def test_first_edit_backs_up_the_saved_setup(self):
        _, before = self.saved()
        bak = self.setup_path + ".bak"
        w = self.open()
        w.main_tab.add("TRAN")
        self.assertTrue(w.wait_idle())
        self.assertEqual(read_bytes(bak), before)
        self.assertEqual([e.type for e in S.Setup.load(self.setup_path).analyses], ["TRAN"])
        self.assertIn("it was copied to %s before the first save" % bak, w.log_window.view.toPlainText())
        w.main_tab.add("AC")                                        # one backup per session: the first write only
        self.assertTrue(w.wait_idle())
        self.assertEqual(read_bytes(bak), before)
        self.free(w)
        second = read_bytes(self.setup_path)
        w = self.open()                                             # the next session replaces the backup
        w.main_tab.add("OP")
        self.assertTrue(w.wait_idle())
        self.assertEqual(read_bytes(bak), second)
        self.assertEqual([e.type for e in S.Setup.load(self.setup_path).analyses], ["OP"])
        self.free(w)
        w = self.open(restore=True)                                 # a session that loaded the file makes no backup
        w.main_tab.add("DC")
        self.assertTrue(w.wait_idle())
        self.assertEqual(read_bytes(bak), second)
        self.assertEqual([e.type for e in S.Setup.load(self.setup_path).analyses], ["OP", "DC"])

    def test_load_saved_setup(self):
        s, before = self.saved()
        base = os.path.dirname(self.setup_path)
        want = s.to_json(base)
        asks = []
        # before the first write: the setup file; an empty window is replaced without a question
        w = self.open()
        w.ask = lambda *a: asks.append(a) or "load"
        self.assertEqual(w.saved_setup_source(), self.setup_path)
        self.assertTrue(w.load_saved_setup())
        self.assertEqual(asks, [])
        self.assertEqual(w.setup.to_json(base), want)
        self.assertEqual((w.main_tab.list.count(), w.rf_tab.list.count(), w.corners_tab.corners.rowCount(),
                          w.outputs_tab.probes.rowCount()), (3, 2, 3, 3))
        self.assertTrue(w.wait_idle())
        self.assertEqual(w.problems(), [], w.problems())
        self.assertEqual(read_bytes(self.setup_path), before)       # loading writes nothing
        self.assertIn("loaded the saved setup %s" % self.setup_path, w.log_window.view.toPlainText())
        w.variables_tab.add_param("vx", "1")                        # now as --restore: an edit, no backup
        self.assertTrue(w.wait_idle())
        self.assertFalse(os.path.exists(self.setup_path + ".bak"))
        self.assertIsNone(w.saved_setup_source())                   # loaded and overwritten: nothing left to load
        self.assertFalse(w.a_load_saved.isEnabled())
        self.assertFalse(w.load_saved_setup())
        self.assertIn("Nothing to load", w.statusBar().currentMessage())
        self.assertEqual(asks, [])
        self.free(w)
        # after the first write: the .bak; a non-empty window asks first
        s.save(self.setup_path)
        w = self.open()
        w.main_tab.add("AC")
        self.assertTrue(w.wait_idle())
        bak = self.setup_path + ".bak"
        self.assertEqual(read_bytes(bak), before)
        self.assertEqual(w.saved_setup_source(), bak)
        self.assertTrue(w.a_load_saved.isEnabled())
        w.ask = lambda *a: asks.append(a) or "cancel"
        self.assertFalse(w.load_saved_setup())
        self.assertEqual(len(asks), 1)
        self.assertEqual([e.type for e in w.setup.analyses], ["AC"])
        w.ask = lambda *a: asks.append(a) or "load"
        self.a_load_saved_trigger(w)
        self.assertEqual(len(asks), 2)
        self.assertIn(bak, asks[-1][1])
        self.assertEqual(w.setup.to_json(base), want)
        self.assertEqual(read_bytes(self.setup_path), before)       # the setup file holds the saved setup again
        self.assertIn("restored from %s" % bak, w.log_window.view.toPlainText())
        self.assertEqual(w.saved_setup_source(), self.setup_path)   # as a --restore start
        self.free(w)
        self.assertEqual(read_bytes(self.setup_path), before)

    def a_load_saved_trigger(self, w):
        w.a_load_saved.trigger()
        self.assertTrue(w.wait_idle())

    def test_nothing_to_load(self):
        w = self.open()
        self.assertIsNone(w.saved_setup_source())
        self.assertFalse(w.a_load_saved.isEnabled())
        w.ask = lambda *a: self.fail("no question when there is nothing to load")
        self.assertFalse(w.load_saved_setup())
        self.assertIn("Nothing to load", w.statusBar().currentMessage())
        w.main_tab.add("OP")                                       # the session's own file is not a saved setup
        self.assertTrue(w.wait_idle())
        self.assertTrue(os.path.exists(self.setup_path))
        self.assertFalse(os.path.exists(self.setup_path + ".bak"))
        self.assertIsNone(w.saved_setup_source())
        self.assertFalse(w.a_load_saved.isEnabled())

    def test_generated_deck_refused(self):
        """MainWindow on a deck written by HSPICETool: NetlistError naming the run and the netlist, nothing written."""
        from hspicetool.gui.mainwindow import MainWindow
        from hspicetool.netlist import NetlistError, scan
        s = S.Setup.new(self.nl)
        s.add_analysis("OP")
        run = deck.expand_runs(s)[0]
        dk = str(deck.write_run(s, scan(self.nl), run)[0])
        before = sorted(os.listdir(os.path.dirname(dk)))
        for kw in ({}, {"restore": True}, {"setup_path": os.path.join(self.d, "x.json")}):
            with self.assertRaises(NetlistError) as cm:
                MainWindow(dk, **kw)
            msg = str(cm.exception)
            self.assertIn("%s is a deck written by HSPICETool for run nominal_27C, not a netlist" % dk, msg)
            self.assertIn("generated from %s; open that netlist instead" % self.nl, msg)
        self.assertEqual(sorted(os.listdir(os.path.dirname(dk))), before)
        self.assertFalse(os.path.exists(os.path.join(self.d, "x.json")))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(dk), "output")))


class Analyses(GuiBase):
    def test_every_definition_through_the_add_menu(self):
        w = self.open()
        for tab, other in ((w.main_tab, "rf"), (w.rf_tab, "main")):
            keys = [a.data() for a in tab.add_menu.actions() if a.data()]
            self.assertEqual(sorted(keys), sorted(d.key for d in an.defs(tab.tab)))
            self.assertFalse(set(keys) & {d.key for d in an.defs(other)}, "definitions of the other tab listed")
            for act in [a for a in tab.add_menu.actions() if a.data()]:
                act.trigger()
                form = tab.form
                self.assertIsNotNone(form, act.data())
                self.assertEqual(form.d.key, act.data())
                ctx = w.analysis_context()
                self.assertEqual(form.preview_text(), "\n".join(an.emit(form.entry, ctx)), act.data())
                self.assertEqual(form.message_lines(), an.validate(form.entry, ctx), act.data())
                if form.d.unchecked:
                    self.assertIsNotNone(form.unchecked)
                req = [f for f in form.d.fields if f.required and f.kind not in ("choice", "bool")
                       and form.value_text(f.name)]
                if req:
                    f = req[0]
                    form.set_value(f.name, "")
                    self.assertEqual(form.entry.values[f.name], "")
                    self.assertIn("%s is required" % f.label, form.message_lines(), act.data())
                    self.assertEqual(form.preview_text(), "\n".join(an.emit(form.entry, w.analysis_context())))
        self.assertTrue(w.wait_idle())
        main_ids = {w.main_tab.list.item(i).data(QtCore.Qt.ItemDataRole.UserRole)
                    for i in range(w.main_tab.list.count())}
        rf_ids = {w.rf_tab.list.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(w.rf_tab.list.count())}
        self.assertEqual(len(main_ids), len(an.defs("main")))
        self.assertEqual(len(rf_ids), len(an.defs("rf")))
        for e in w.setup.analyses:
            self.assertIn(e.id, main_ids if an.get(e.type).tab == "main" else rf_ids)

    def test_noise_figure_entry_adds_default_probes(self):
        w = self.open()
        w.rf_tab.add("LINNF")
        self.assertTrue(w.wait_idle())
        want = "nfmin nf rn gamma_opt(m) gamma_opt(p) g_as s21(db) s11(db) s22(db) k_stability_factor"
        self.assertEqual([(p.analysis_keyword, p.expr) for p in w.setup.probes], [("AC", want)])
        self.assertIn(".PROBE AC " + want, w.outputs_tab.p_preview.toPlainText())
        w.rf_tab.add("LINNF")                                             # a second entry adds no duplicate
        self.assertEqual(len(w.setup.probes), 1)
        labels = [w.rf_tab.form.sweep.kind.itemText(i) for i in range(w.rf_tab.form.sweep.kind.count())]
        self.assertEqual(labels, ["None", "Bias or parameter sweep", "Data (.DATA block)"])

    def test_required_field_disables_run(self):
        w = self.open()
        w.main_tab.add("TRAN")
        self.assertTrue(w.wait_idle())
        self.assertTrue(w.panel.run_btn.isEnabled(), w.problems())
        form = w.main_tab.form
        form.set_value("tstop", "")
        self.assertIn("Stop time is required", form.message_lines())
        self.assertTrue(form.widgets["tstop"].property("error"))
        self.assertTrue(w.wait_idle())
        self.assertFalse(w.panel.run_btn.isEnabled())
        self.assertTrue(any("Stop time is required" in p["text"] for p in w.problems()))
        self.assertTrue(w.jump_to_problem(w.problems()[0]["text"]))
        form.set_value("tstop", "20n")
        self.assertTrue(w.wait_idle())
        self.assertTrue(w.panel.run_btn.isEnabled())
        self.assertEqual(w.setup.analyses[0].values["tstop"], "20n")

    def test_duplicate_delete_undo_reorder_sweep(self):
        w = self.open()
        t = w.main_tab
        a = t.add("TRAN")
        t.add("AC")
        t.select(a.id)
        c = t.duplicate()
        self.assertEqual([e.type for e in w.setup.analyses], ["TRAN", "TRAN", "AC"])
        t.select(c.id)
        t.delete()
        self.assertEqual(len(w.setup.analyses), 2)
        t.undo_delete()
        self.assertEqual([e.id for e in w.setup.analyses], [a.id, c.id, w.setup.analyses[2].id])
        # reorder as a drop would leave the list
        it = t.list.takeItem(2)
        t.list.insertItem(0, it)
        t._reordered()
        self.assertEqual([e.type for e in w.setup.analyses], ["AC", "TRAN", "TRAN"])
        # Monte Carlo through the sweep editor
        t.select(a.id)
        sw = t.form.sweep
        sw.kind.setCurrentIndex(sw.kind.findData("monte"))
        sw.count.setText("20")
        sw._edited()
        self.assertEqual(w.setup.analyses[1].sweep.kind, "monte")
        self.assertIn("SWEEP MONTE=20", t.form.preview_text())
        e = w.variables_tab.jump_to_monte()
        self.assertEqual(e.type, "AC")
        self.assertIs(w.tabs.currentWidget(), w.main_tab)

    def test_rf_insert_source(self):
        w = self.open()
        w.rf_tab.insert_source(0)
        self.assertIn(an.SOURCE_TEMPLATES[0][1], w.setup.extra_lines)
        self.assertIn(an.SOURCE_TEMPLATES[0][1], w.options_tab.extra.toPlainText())
        self.assertEqual(w.tabs.currentIndex(), 5)


class Corners(GuiBase):
    def test_columns_follow_model_files_and_run_count(self):
        s = S.Setup.new(self.nl)
        m1 = s.add_model(self.lib1, "lib", "tt")
        s.corners = [S.Corner("tt", True, {}, [27.0]), S.Corner("ss", True, {m1.id: "ss"}, [-40.0, 125.0])]
        s.add_analysis("TRAN", {}, Sweep("monte", count="9"))
        s.save(self.setup_path)
        w = self.open(restore=True)
        ct = w.corners_tab
        self.assertEqual(ct.corners.columnCount(), 5)
        m2 = ct.add_model_path(self.lib2, "lib", "res_typ")
        self.assertEqual(ct.corners.columnCount(), 6)
        self.assertEqual(ct.corners.item(1, ct._col_temps()).text(), "-40 125")
        self.assertEqual(ct.corners.cellWidget(1, 2).currentText(), "ss")
        self.assertEqual(ct.corners.cellWidget(1, 3).currentText(), "(default)")
        ct.corners.cellWidget(1, 3).setEditText("res_slow")
        self.assertEqual(w.setup.corners[1].sections[m2.id], "res_slow")
        ct.remove_models([0])
        self.assertEqual(ct.corners.columnCount(), 5)
        self.assertEqual(ct.corners.item(1, ct._col_temps()).text(), "-40 125")
        self.assertEqual(ct.corners.cellWidget(1, 2).currentText(), "res_slow")
        self.assertEqual(dict(w.setup.corners[1].sections), {m2.id: "res_slow"})
        # sections were read in the background
        self.assertTrue(spin(lambda: ct.sections_of(self.lib2) == ["res_typ", "res_slow"]))
        # run count equals expand_runs, with and without the Monte Carlo split
        w.variables_tab.split.setValue(3)
        self.assertTrue(w.wait_idle())
        base, full = len(deck.expand_runs(w.setup, split_monte=False)), len(deck.expand_runs(w.setup))
        self.assertEqual((base, full), (3, 9))
        self.assertIn("= %d runs" % base, ct.summary.text())
        self.assertIn("(%d with Monte Carlo split ×3)" % full, ct.summary.text())
        ct.set_cell(0, ct._col_temps(), "27 abc")
        self.assertEqual(w.setup.corners[0].temps, [27.0])              # invalid text is not taken
        self.assertIn("Problem", ct.corners.item(0, ct._col_temps()).toolTip())
        from hspicetool.gui.corners_tab import TypicalSetDialog
        dlg = TypicalSetDialog(w.setup.models, ct.sections_of, w)
        ct.add_corners(dlg.corners())
        # names compare case-insensitively (as run labels do): TT and SS exist as tt and ss already
        self.assertEqual([c.name for c in w.setup.corners][-5:], ["TT_2", "SS_2", "FF", "SF", "FS"])
        self.assertEqual(dict(w.setup.corners[-4].sections), {})     # res.lib has no ss-like section
        from hspicetool.gui.corners_tab import guess_section
        self.assertEqual(guess_section("SS", ["tt_lib", "ss_lib", "ff_lib"]), "ss_lib")
        self.assertEqual(guess_section("TT", ["mos_tt", "mos_ss"]), "mos_tt")
        self.assertEqual(guess_section("FS", ["fsx", "tt"]), "")
        self.assertIn("= %d runs" % len(deck.expand_runs(w.setup, split_monte=False)), ct.summary.text())


class Browser(GuiBase):
    def test_hierarchy_and_expressions(self):
        from hspicetool.gui.pickers import NetlistBrowser
        w = self.open()
        dlg = NetlistBrowser(w.netlist, "probe", w)
        self.assertIsNotNone(dlg.find("x1.x2.n1"))
        self.assertIn(("node", "x1.x2.n1"), dlg.all_paths())
        dlg.select_paths(["x1.x2.n1"])
        self.assertEqual(dlg.expressions(), ["v(x1.x2.n1)"])
        dlg.select_paths(["a", "out"])
        self.assertEqual(dlg.expressions(), ["v(a,out)"])
        dlg.select_paths(["out", "a"])
        self.assertEqual(dlg.expressions(), ["v(out,a)"])
        dlg.select_paths(["rload", "x1.m1"])
        self.assertEqual(dlg.expressions(), ["i(rload)", "i(x1.m1)"])
        dlg.filter.setText("n1")
        top = [dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())]
        self.assertTrue(next(t for t in top if t.text(0) == "rload").isHidden())
        self.assertFalse(next(t for t in top if t.text(0) == "x1").isHidden())     # x1.n1 matches
        w.main_tab.add("TRAN")
        w.outputs_tab.add_probes(["v(x1.x2.n1)", "v(a,out)"], "TRAN")
        self.assertEqual([p.expr for p in w.setup.probes], ["v(x1.x2.n1)", "v(a,out)"])
        self.assertTrue(w.wait_idle())
        self.assertIn(".PROBE TRAN v(x1.x2.n1) v(a,out)", w.outputs_tab.p_preview.toPlainText())
        src = NetlistBrowser(w.netlist, "source", w)
        self.assertEqual(sorted(p for _, p in src.all_paths()), ["vin", "vsup"])
        prm = NetlistBrowser(w.netlist, "param", w)
        self.assertEqual(sorted(p for _, p in prm.all_paths()), ["ibias", "vdd", "wn"])


class Outputs(GuiBase):
    def test_keywords_templates_and_measure_preview(self):
        w = self.open()
        w.main_tab.add("TRAN")
        w.main_tab.add("AC")
        o = w.outputs_tab
        self.assertEqual(o.probe_keywords(), ["AC", "TRAN"])
        self.assertNotIn("HB", o.measure_keywords())
        o.add_measure_template(an.MEASURE_TEMPLATES["TRAN"][0][1], "TRAN", an.MEASURE_TEMPLATES["TRAN"][0][0])
        m = w.setup.measures[0]
        self.assertTrue(len(m.name) <= 16 and m.name[0].isalpha(), m.name)
        o.meas.item(0, o.M_MAX).setText("2n")
        o.meas.item(0, o.M_MIN).setText("oops")
        self.assertEqual((m.spec_min, m.spec_max), ("", "2n"))
        self.assertEqual(o.specs(), {m.name: (None, 2e-9, "")})
        self.assertTrue(w.wait_idle())
        o.meas.selectRow(0)
        self.assertTrue(o.m_preview.toPlainText().startswith(".MEASURE TRAN %s TRIG" % m.name),
                        o.m_preview.toPlainText())
        o._fill_menu(o.p_menu, an.PROBE_TEMPLATES, o.add_probe)
        acts = [a for a in o.p_menu.actions() if a.isEnabled() and not a.menu()]
        self.assertTrue(acts)
        acts[0].trigger()
        self.assertEqual(len(w.setup.probes), 1)

    def test_bare_hertz_probe_problem_jumps_to_outputs(self):
        s = S.Setup.new(self.nl)
        s.add_analysis("SNOSC", {"oscnode": "out"})
        s.probes = [S.Probe("SN", "v(out)")]
        s.save(self.setup_path)
        w = self.open(restore=True)
        self.assertEqual(w.problems(), [])
        self.assertTrue(any("no .PROBE SNFD output" in n["text"] for n in w._check["notes"]), w._check["notes"])
        w.outputs_tab.add_probes(["v(out)[1] hertz"], "SNFD")
        self.assertTrue(w.wait_idle())
        texts = [p["text"] for p in w.problems()]
        self.assertEqual(len(texts), 1, texts)
        self.assertTrue(texts[0].startswith(".PROBE SNFD hertz: hertz needs a harmonic index"), texts[0])
        self.assertFalse(any("no .PROBE SNFD output" in n["text"] for n in w._check["notes"]))
        self.assertFalse(w.panel.run_btn.isEnabled())
        dlg = w.show_problems()
        self.assertEqual(dlg.list.item(0).data(QtCore.Qt.ItemDataRole.UserRole), texts[0])
        dlg.close()
        w.show_tab("analyses")
        self.assertTrue(w.jump_to_problem(texts[0]))
        self.assertEqual(w.tabs.currentIndex(), list(w.tab_widgets).index("outputs"))


class Deck(GuiBase):
    def test_deck_dialog_text_is_build_deck(self):
        s = self.full_setup()
        s.save(self.setup_path)
        w = self.open(restore=True)
        runs = deck.expand_runs(w.setup)
        dlg = w.show_deck(select=runs[4].label)
        self.assertEqual(dlg.sel.currentText(), runs[4].label)
        self.assertEqual(dlg.deck_text(), deck.build_deck(w.setup, w.netlist, runs[4], timestamp=False).text)
        dlg.sel.setCurrentIndex(0)
        self.assertEqual(dlg.deck_text(), deck.build_deck(w.setup, w.netlist, runs[0], timestamp=False).text)
        dlg.close()
        rep = w.first_deck_report()
        self.assertTrue(any(".tran" in str(c).lower() for c in rep), [str(c) for c in rep])
        self.assertIn(".TRAN", w.options_tab.report.toPlainText().upper())


class Running(GuiBase):
    def _setup(self, extra, corners, parallel=1):
        s = S.Setup.new(self.nl)
        s.corners = corners
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "5n"})
        s.simulator.command = FAKE_CMD
        s.simulator.parallel_jobs = parallel
        s.extra_lines = extra
        s.save(self.setup_path)
        return s

    def test_six_runs_two_parallel(self):
        corners = [S.Corner(n, True, {}, [27.0, 85.0]) for n in ("tt", "ss", "ff")]
        self._setup("* FAKE: sleep 0.4\n", corners, parallel=2)
        w = self.open(restore=True)
        self.assertTrue(w.panel.run_btn.isEnabled(), w.problems())
        seen = set()
        self.assertTrue(w.run())
        ok = spin(lambda: (seen.update(w.panel.state.values()) or getattr(w, "last_summary", None)), 90)
        self.assertTrue(ok, "the run did not finish")
        self.assertEqual(w.last_summary, "PASS: 6/6 runs ok")
        self.assertIn("running", seen)
        self.assertEqual(sorted(w.panel.state.values()), ["ok"] * 6)
        self.assertIn("PASS: 6/6 runs ok", w.log_window.view.toPlainText())
        self.assertIn("PASS: 6/6 runs ok", w.statusBar().currentMessage())
        for r in deck.expand_runs(w.setup):
            self.assertTrue(os.path.isfile(os.path.join(self.d, "output", r.label, "my_amp.lis")), r.label)
        self.assertEqual(w.runner.max_parallel, 2)
        self.assertTrue(w.panel.run_btn.isEnabled())

    def test_summary_once_when_events_wait_in_one_poll(self):
        """All `finished` events of a batch handled in one poll (the runner already holds every result when the first
        is handled): the summary is logged once, after the last job's line, and the viewer is opened once."""
        corners = [S.Corner(n, True, {}, [27.0]) for n in ("tt", "ss", "ff")]
        self._setup("", corners, parallel=3)
        w = self.open(restore=True)
        opened = []
        w.open_waveforms = lambda after_run=False: opened.append(after_run)
        w.panel.open_after.setChecked(True)
        w._poll.stop()
        w._poll.start = lambda *a: None                 # no timer-driven polling: events stay in the queue
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: w.runner is not None and not w.runner.busy(), 60), "the jobs did not finish")
        self.assertEqual(len(w._batch), 3)
        self.assertNotIn("PASS:", w.log_window.view.toPlainText())
        w._poll_runners()
        lines = w.log_window.view.toPlainText().splitlines()
        self.assertEqual([x for x in lines if x.startswith("PASS:")], ["PASS: 3/3 runs ok"], lines[-12:])
        self.assertEqual(lines[-1], "PASS: 3/3 runs ok")
        self.assertEqual(sum(1 for x in lines if x.startswith("[") and " ok in " in x), 3)
        self.assertEqual(opened, [True])
        self.assertEqual(w.last_summary, "PASS: 3/3 runs ok")
        w._poll_runners()                               # nothing left: no second summary
        self.assertEqual(w.log_window.view.toPlainText().count("PASS:"), 1)
        self.assertEqual(opened, [True])

    def test_gmid_summary_once_when_events_wait_in_one_poll(self):
        """The gm/Id tab decides 'done' from the handled `finished` events as well (one summary line)."""
        w, _tool = gmid_stub_window(self, temps=[27.0, 85.0])
        g = w.gmid_tab
        w._poll.stop()
        w._poll.start = lambda *a: None
        self.assertTrue(g.characterize())
        self.assertTrue(spin(lambda: g.runner is not None and len(g._jobs) >= 2 and not g.runner.busy(), 60),
                        w.log_window.view.toPlainText()[-1500:])
        self.assertNotIn("PASS: gm/Id", w.log_window.view.toPlainText())
        w._poll_runners()
        text = w.log_window.view.toPlainText()
        self.assertEqual(text.count("PASS: gm/Id"), 1, text[-1500:])
        self.assertTrue(text.splitlines()[-1].startswith("PASS: gm/Id %d/%d runs ok" % (len(g._jobs), len(g._jobs))))

    def test_two_decks_per_run(self):
        """A repeated .TRAN: one run-table row per deck part, the run fails when one part fails, the job count in the
        corners summary, the deck dialog shows both decks, the part row's listing is the part's."""
        s = self._setup("* FAKE: fail-deck my_amp__p2.sp\n", [])
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "10n"})
        s.save(self.setup_path)
        w = self.open(restore=True)
        self.assertIn("2 simulator jobs (2 decks per run", w.corners_tab.summary.text())
        dlg = w.show_deck()
        self.assertIn("* ==== deck 2 of 2: my_amp__p2.sp (TRAN) ====", dlg.deck_text())
        dlg.close()
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: getattr(w, "last_summary", None), 60))
        self.assertEqual(w.last_summary, "FAIL: 1 of 1 runs failed (1 of 2 jobs failed)")
        self.assertEqual(w.panel.status_of("nominal_27C"), "ok")
        self.assertEqual(w.panel.status_of("nominal_27C [TRAN #2]"), "failed")
        self.assertEqual(w.lis_path("nominal_27C [TRAN #2]"),
                         os.path.join(self.d, "output", "nominal_27C", "my_amp__p2.lis"))
        self.assertEqual(w.lis_path("nominal_27C"), os.path.join(self.d, "output", "nominal_27C", "my_amp.lis"))

    def test_failed_run_and_stop(self):
        self._setup("* FAKE: fail\n", [])
        w = self.open(restore=True)
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: getattr(w, "last_summary", None), 60))
        self.assertEqual(w.last_summary, "FAIL: 1 of 1 runs failed")
        self.assertEqual(w.panel.status_of("nominal_27C"), "failed")
        self.assertIn("fake failure", w.panel.cell("nominal_27C", 5))
        self.assertEqual(w.panel.cell("nominal_27C", 3), "1")
        # stop a long run
        w.setup.extra_lines = "* FAKE: sleep 30\n"
        w.changed("extra")
        self.assertTrue(w.wait_idle())
        w.last_summary = None
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: w.panel.state.get("nominal_27C") == "running", 30))
        w.ask = lambda *a, **k: "wait"
        w.close()
        self.assertTrue(w.isVisible(), "closed although the user chose to keep waiting")
        t0 = time.monotonic()
        self.assertTrue(w.stop())
        self.assertTrue(spin(lambda: w.last_summary, 30))
        self.assertLess(time.monotonic() - t0, 15)
        self.assertEqual(w.panel.status_of("nominal_27C"), "cancelled")
        self.assertEqual(w.last_summary, "FAIL: 1 of 1 runs failed")


    def test_stop_and_close_kills_what_ignores_sigterm(self):
        """'Stop and close' while a run ignores SIGTERM: SIGTERM, the grace time (shortened here to 0.5 s) under a
        modal message, then SIGKILL, all before the window has closed; the simulator process is gone."""
        trace = os.path.join(self.d, "trace.txt")
        self._setup("* FAKE: ignore-term\n* FAKE: sleep 30\n", [])
        w = self.open(restore=True)
        old = os.environ.get("FAKE_HSPICE_TRACE")
        os.environ["FAKE_HSPICE_TRACE"] = trace                    # the stub writes 'start <pid> <time>'
        try:
            self.assertTrue(w.run())
            self.assertTrue(spin(lambda: w.panel.state.get("nominal_27C") == "running" and os.path.exists(trace),
                                 30))
        finally:
            if old is None:
                del os.environ["FAKE_HSPICE_TRACE"]
            else:
                os.environ["FAKE_HSPICE_TRACE"] = old
        time.sleep(0.5)                                             # the stub has set SIG_IGN by now
        with open(trace) as fh:
            pid = int(fh.read().split()[1])
        self.assertTrue(_alive_pid(pid))
        w.runner.term_timeout = 0.5
        seen = []
        spy = QtCore.QTimer()
        spy.timeout.connect(lambda: seen.extend(x.labelText() for x in APP.topLevelWidgets()
                                                if isinstance(x, QtWidgets.QProgressDialog) and x.isVisible()))
        spy.start(50)
        w.ask = lambda *a, **k: "stop"
        t0 = time.monotonic()
        w.close()
        dt = time.monotonic() - t0
        spy.stop()
        self.assertFalse(w.isVisible())
        self.assertFalse(_alive_pid(pid), "the simulator that ignores SIGTERM survived 'Stop and close'")
        self.assertGreaterEqual(dt, 0.45)
        self.assertLess(dt, 4.0)
        self.assertTrue(any(t.startswith("Stopping simulations") for t in seen), seen)
        self.assertFalse(w.runner.busy())
        self.assertIn("were killed", w.log_window.view.toPlainText())


def _alive_pid(pid):
    """True while pid exists and is not a zombie (Linux /proc)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open("/proc/%d/stat" % pid) as fh:
            return fh.read().split(")")[-1].split()[0] not in ("Z", "X")
    except OSError:
        return False


def gmid_stub_window(case, temps=(27.0,)):
    """Setup window on a gm/Id testbench with a stub GMIDTool (gmid_char.py prints one line), validated and ready
    for characterize() (one gm/Id run per temperature of the one corner); returns (window, tool directory)."""
    tool = os.path.join(case.d, "GMIDTool")
    os.makedirs(os.path.join(tool, "gui_qt"))
    write(os.path.join(tool, "gmid_char.py"), "import sys\nprint('stub gmid_char', sys.argv[1])\n")
    write(case.nl, "* gm/Id testbench\n.param vdd=0.8 vgs=0.4 vds=0.4 lch=0.1u\nvg g 0 'vgs'\n"
                   "vd d 0 'vds'\nmn d g 0 0 nch w=1u l=lch\n.end\n")
    s = S.Setup.new(case.nl)
    s.simulator.command = sys.executable
    s.corners = [S.Corner("tt", True, {}, list(temps))]
    s.gmid = {"gmidtool_path": tool}
    s.save(case.setup_path)
    w = case.open(restore=True)
    g = w.gmid_tab
    g.suggest()
    g.tool.setText(tool)
    g._edited()
    msgs = [m for m in g.validate() if not m.startswith("note:")]
    case.assertEqual(msgs, [])
    return w, tool


class PlaceBeside(unittest.TestCase):
    """runpanel.place_beside: pure arithmetic of the first position of the log window (no Qt window)."""

    def setUp(self):
        if QT_ERROR is not None:
            self.skipTest("Qt binding not importable")
        from hspicetool.gui.runpanel import place_beside
        self.place = place_beside

    def test_right_left_offset_and_clamp(self):
        screen = (0, 0, 1920, 1080)
        self.assertEqual(self.place((100, 50, 862, 730), (862, 730), screen), (962, 50))       # right
        self.assertEqual(self.place((1000, 50, 862, 730), (862, 730), screen), (138, 50))      # left
        self.assertEqual(self.place((500, 50, 862, 730), (862, 730), screen), (540, 90))       # neither: offset
        self.assertEqual(self.place((1500, 600, 862, 730), (862, 730), screen), (638, 350))    # left, y on screen
        self.assertEqual(self.place((500, 600, 862, 730), (862, 730), screen), (540, 350))     # offset, y on screen
        self.assertEqual(self.place((950, 0, 1000, 700), (1000, 700), screen), (920, 40))      # offset, x on screen
        self.assertEqual(self.place((0, 0, 1000, 760), (1000, 760), (0, 0, 800, 600)), (0, 0))  # larger than the screen
        self.assertEqual(self.place((100, 700, 862, 730), (862, 730), screen), (962, 350))     # right, y on screen
        two = (1920, 0, 1920, 1080)                                                             # second screen
        self.assertEqual(self.place((2000, 100, 800, 600), (800, 600), two), (2800, 100))


class LogWindowTests(GuiBase):
    """The log in its own top-level window: hidden at start, opened by a run (size of the setup window, no focus),
    keeps the user's geometry, Log button, Clear, gm/Id runs, closing."""

    def _setup(self, extra=""):
        s = S.Setup.new(self.nl)
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "5n"})
        s.simulator.command = FAKE_CMD
        s.extra_lines = extra
        s.save(self.setup_path)

    def _run(self, w):
        w.last_summary = None
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: w.last_summary, 60), "the run did not finish")

    def test_hidden_at_start_and_collects_lines(self):
        from hspicetool.gui.runpanel import LogWindow
        from hspicetool.gui.widgets import LogView, Section
        w = self.open()
        lw = w.log_window
        self.assertIsInstance(lw, LogWindow)
        self.assertFalse(lw.isVisible())
        self.assertIsNone(lw.parent())
        self.assertTrue(lw.isWindow())
        self.assertEqual([x.head.text() for x in w.findChildren(Section)
                          if x.head.text() == "Log"], [])                # no "Log" section in the window
        self.assertEqual(w.findChildren(LogView), [])                  # no second copy of the log in the window
        self.assertEqual(lw.windowTitle(), "HSPICE log — my amp.sp")
        self.assertIn("netlist my amp.sp: 5 top-level instances", lw.view.toPlainText())
        w.log("a line while hidden")
        self.assertEqual(lw.view.lines()[-1], "a line while hidden")
        self.assertFalse(lw.isVisible())

    def test_run_opens_it_with_the_window_size_without_focus(self):
        self._setup()
        w = self.open(restore=True)
        w.resize(1010, 770)                                            # not the 860 x 700 default
        APP.processEvents()
        size = w.size()
        lw = w.log_window
        activated = []
        lw.activateWindow = lambda: activated.append(True)
        self.assertTrue(lw.testAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self._run(w)
        self.assertTrue(lw.isVisible())
        self.assertIsNone(lw.parent())
        self.assertIsNone(lw.windowHandle().transientParent())
        self.assertEqual(lw.size(), size)
        self.assertEqual(activated, [], "a run must not give the log window the keyboard focus")
        text = lw.view.toPlainText()
        self.assertIn("running 1 deck(s), 1 at a time", text)
        self.assertIn("PASS: 1/1 runs ok", text)
        from hspicetool.gui.runpanel import place_beside
        fg, fl = w.frameGeometry(), lw.frameGeometry()
        av = QtWidgets.QApplication.primaryScreen().availableGeometry()
        self.assertEqual((fl.x(), fl.y()), place_beside((fg.x(), fg.y(), fg.width(), fg.height()),
                                                        (fl.width(), fl.height()),
                                                        (av.x(), av.y(), av.width(), av.height())))

    def test_refused_run_does_not_open_it(self):
        w = self.open()                                                # empty setup: no enabled analysis
        self.assertTrue(w.problems())
        self.assertTrue(w.run())
        self.assertTrue(w.wait_idle())
        self.assertIn("not started", w.log_window.view.toPlainText())
        self.assertFalse(w.log_window.isVisible())
        self.assertTrue(w._problems_dialog.isVisible())
        w._problems_dialog.close()

    def test_keeps_the_user_geometry_across_close_and_reopen(self):
        self._setup()
        w = self.open(restore=True)
        lw = w.log_window
        self._run(w)
        self.assertTrue(lw.isVisible())
        lw.resize(640, 420)
        lw.move(30, 20)
        APP.processEvents()
        lw.close()
        APP.processEvents()
        self.assertFalse(lw.isVisible())
        self.assertIn("PASS: 1/1 runs ok", lw.view.toPlainText())     # closing only hides it
        w.resize(990, 750)
        APP.processEvents()
        self._run(w)
        self.assertTrue(lw.isVisible())
        self.assertEqual((lw.width(), lw.height()), (640, 420))
        self.assertEqual((lw.x(), lw.y()), (30, 20))
        self.assertEqual(lw.view.toPlainText().count("PASS: 1/1 runs ok"), 2)
        lw.showMinimized()                                             # minimized -> restored
        APP.processEvents()
        self.assertTrue(lw.isMinimized())
        self.assertIs(w.show_log(), lw)
        self.assertFalse(lw.isMinimized())
        self.assertEqual((lw.width(), lw.height()), (640, 420))

    def test_log_button_and_clear(self):
        w = self.open()
        lw = w.log_window
        activated = []
        lw.activateWindow = lambda: activated.append(True)
        self.assertEqual(w.panel.log_btn.text(), "Log")
        self.assertTrue(w.panel.log_btn.toolTip())
        w.panel.log_btn.click()
        self.assertTrue(lw.isVisible())
        self.assertEqual(lw.size(), w.size())
        self.assertEqual(activated, [True])                            # an explicit action may take the focus
        self.assertTrue(lw.view.toPlainText())
        lw.clear_btn.click()
        self.assertEqual(lw.view.toPlainText(), "")
        w.log("after clear")
        self.assertEqual(lw.view.lines(), ["after clear"])

    def test_gmid_run_opens_it(self):
        w, _tool = gmid_stub_window(self)
        self.assertFalse(w.log_window.isVisible())
        self.assertTrue(w.gmid_tab.characterize())
        self.assertTrue(spin(lambda: "PASS: gm/Id 1/1 runs ok" in w.log_window.view.toPlainText(), 60),
                        w.log_window.view.toPlainText()[-1500:])
        self.assertTrue(w.log_window.isVisible())

    def test_closing_the_window_closes_it(self):
        self._setup("* FAKE: sleep 30\n")
        w = self.open(restore=True)
        lw = w.log_window
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: w.panel.state.get("nominal_27C") == "running", 30))
        self.assertTrue(lw.isVisible())
        geo = lw.geometry()
        w.ask = lambda *a, **k: "wait"                                 # refused close: everything stays
        w.close()
        self.assertTrue(w.isVisible())
        self.assertTrue(lw.isVisible())
        self.assertEqual(lw.geometry(), geo)
        w.runner.term_timeout = 1.0
        w.ask = lambda *a, **k: "stop"
        w.close()
        self.assertFalse(w.isVisible())
        self.assertFalse(lw.isVisible())
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        APP.processEvents()
        w.log("a line after the close")                                 # the deleted log window is not an error
        self.assertIsNone(w.show_log())
        visible = [x for x in APP.topLevelWidgets() if x.isVisible() and "HSPICE log" in x.windowTitle()]
        self.assertEqual(visible, [])


class Viewer(GuiBase):
    def test_open_waveforms_after_demo_run(self):
        try:
            from hspicetool.gui.viewer import WaveViewer  # noqa: F401
        except Exception as e:
            self.skipTest("viewer package not importable yet: %s" % e)
        s = S.Setup.new(self.nl)
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "5n"})
        s.simulator.command = FAKE_CMD
        s.extra_lines = "* FAKE: demo\n"
        s.measures = [S.Measure("trise", "TRAN", "TRIG v(out) VAL=0.1 RISE=1 TARG v(out) VAL=0.9 RISE=1", True,
                                "", "5u", "s")]
        s.save(self.setup_path)
        w = self.open(restore=True)
        w.panel.open_after.setChecked(True)
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: getattr(w, "last_summary", None), 60))
        self.assertEqual(w.last_summary, "PASS: 1/1 runs ok")
        v = w.viewer(create=False)
        self.assertIsNotNone(v, w.log_window.view.toPlainText()[-2000:])
        self.assertTrue(v.isVisible())
        run_dir = os.path.join(self.d, "output", "nominal_27C")
        self.assertTrue(os.path.isfile(os.path.join(run_dir, "my_amp.tr0")), os.listdir(run_dir))
        if hasattr(v, "ctx"):
            self.assertIn("nominal_27C", v.ctx.labels())
        self.assertIn("trise", v.session.specs if hasattr(v, "session") else {"trise": 1})
        self.assertIs(w.open_lis("nominal_27C"), v)                # the listing opens in the viewer's text tab
        v.stateChanged.emit()
        self.assertTrue(w.wait_idle())
        self.assertEqual(w.setup.viewer, {}, "opening the viewer (no plot yet) is not an edit")
        self.assertTrue(v.plot_signals([{"dataset": "nominal_27C", "analysis": "tran", "name": "v(out)"}], "new"))
        v.stateChanged.emit()
        self.assertTrue(w.wait_idle())
        self.assertEqual(w.setup.viewer, v.state())
        self.assertEqual(S.Setup.load(self.setup_path).viewer, v.state())
        v.close()

    def test_waveforms_button_reloads_after_a_rerun(self):
        """With 'open when the run finishes' off, the Waveforms button must re-read the results of a rerun
        (a viewer opened before the rerun showed the old result files)."""
        try:
            from hspicetool.gui.viewer import WaveViewer  # noqa: F401
        except Exception as e:
            self.skipTest("viewer package not importable yet: %s" % e)
        s = S.Setup.new(self.nl)
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "5n"})
        s.simulator.command = FAKE_CMD
        s.extra_lines = "* FAKE: demo\n"
        s.save(self.setup_path)
        w = self.open(restore=True)
        w.panel.open_after.setChecked(False)
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: getattr(w, "last_summary", None), 60))
        v = w.open_waveforms()                                     # first opening: loads, no reload needed
        self.assertIsNotNone(v, w.log_window.view.toPlainText()[-2000:])
        calls = []
        real = v.reload
        v.reload = lambda: (calls.append(1), real())[1]
        w.open_waveforms()
        self.assertEqual(calls, [], "no run since the viewer loaded: the button only raises the window")
        w.last_summary = None
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: getattr(w, "last_summary", None), 60))
        self.assertEqual(calls, [], "'open when the run finishes' is off")
        w.open_waveforms()
        self.assertEqual(calls, [1], "the Waveforms button after a rerun must reload")
        w.open_waveforms()
        self.assertEqual(calls, [1])
        self.assertTrue(w.wait_idle())
        v.close()

    def test_viewer_opens_without_plots_and_restores_saved_plots(self):
        """The viewer of a window whose loaded setup carries plots opens with none; File > Restore Saved Plots brings
        them back; opening the viewer alone does not overwrite them in the file. Without a saved state (an empty start,
        the standalone viewer) the action is disabled; Load Saved Setup enables it."""
        try:
            from hspicetool.gui.viewer import WaveViewer
        except Exception as e:
            self.skipTest("viewer package not importable yet: %s" % e)
        s = S.Setup.new(self.nl)
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "5n"})
        s.simulator.command = FAKE_CMD
        s.extra_lines = "* FAKE: demo\n"
        s.save(self.setup_path)
        w = self.open(restore=True)
        w.panel.open_after.setChecked(False)
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: getattr(w, "last_summary", None), 60))
        v = w.open_waveforms()
        self.assertIsNotNone(v, w.log_window.view.toPlainText()[-2000:])
        self.assertFalse(v.a_restore_saved.isEnabled())            # the loaded setup had no plots
        v.plot_signals([{"dataset": "nominal_27C", "analysis": "tran", "name": "v(out)"}], "new")
        v.stateChanged.emit()
        self.assertTrue(w.wait_idle())
        saved = S.Setup.load(self.setup_path).viewer
        self.assertEqual(len(saved["graphs"]), 1)
        self.free(w)
        # a new session with --restore: the setup carries the plots, the viewer opens without them
        w = self.open(restore=True)
        v = w.open_waveforms()
        self.assertTrue(spin(lambda: "nominal_27C" in v.ctx.labels(), 10))
        self.assertEqual((v.session.graphs, v.session.measurements, len(v.views)), ([], [], 0))
        self.assertEqual(v.state()["cursors"], {})
        self.assertTrue(v.a_restore_saved.isEnabled())
        v.stateChanged.emit()                                       # the empty viewer state is not stored
        self.assertTrue(w.wait_idle())
        self.assertEqual(S.Setup.load(self.setup_path).viewer, saved)
        self.assertTrue(v.restore_saved_plots())
        self.assertEqual(len(v.session.graphs), 1)
        self.assertEqual([(t.dataset, t.source) for t in v.session.all_traces()], [("nominal_27C", "v(out)")])
        self.assertTrue(w.wait_idle())
        v.reload()                                                  # plots survive a reload within the session
        self.assertEqual(len(v.session.graphs), 1)
        self.free(w)
        # an empty start: nothing to restore until Load Saved Setup
        w = self.open()
        v = w.open_waveforms()
        self.assertFalse(v.a_restore_saved.isEnabled())
        self.assertFalse(v.restore_saved_plots())
        self.assertEqual(v.session.graphs, [])
        w.ask = lambda *a: "load"
        self.assertTrue(w.load_saved_setup())
        self.assertTrue(v.a_restore_saved.isEnabled())
        self.assertEqual(v.session.graphs, [])                     # loading the setup does not plot by itself
        v.a_restore_saved.trigger()
        self.assertEqual(len(v.session.graphs), 1)
        self.free(w)
        sv = WaveViewer()                                           # the standalone viewer (--view)
        self.assertFalse(sv.a_restore_saved.isEnabled())
        self.assertEqual(sv.session.graphs, [])
        sv.close()
        sv.deleteLater()


    def test_viewer_reads_results_again_after_close_and_reopen(self):
        """The setup window keeps the viewer object. A viewer closed and shown again with the Waveforms button
        must leave its closing state: it used to ignore Reload, F5 and the reload after a rerun from then on."""
        try:
            from hspicetool.gui.viewer import WaveViewer  # noqa: F401
        except Exception as e:
            self.skipTest("viewer package not importable yet: %s" % e)
        s = S.Setup.new(self.nl)
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "5n"})
        s.simulator.command = FAKE_CMD
        s.extra_lines = "* FAKE: demo\n"
        s.save(self.setup_path)
        w = self.open(restore=True)
        w.panel.open_after.setChecked(False)
        self.assertTrue(w.run())
        self.assertTrue(spin(lambda: getattr(w, "last_summary", None), 60))
        v = w.open_waveforms()
        self.assertIsNotNone(v, w.log_window.view.toPlainText()[-2000:])
        self.assertTrue(spin(lambda: "nominal_27C" in v.ctx.labels(), 30))
        v.close()
        self.assertFalse(v.isVisible())
        loads = []
        real = v._loaded
        v._loaded = lambda results, reload=False: (loads.append(reload), real(results, reload))[1]
        self.assertIs(w.open_waveforms(), v)                       # no run in between: only shown again
        self.assertTrue(v.isVisible())
        self.assertFalse(v._closing, "the reopened viewer is still in its closing state")
        self.assertTrue(spin(lambda: loads, 30), "the reopened viewer did not read the results again")
        n = len(loads)
        v.reload()                                                 # Reload / F5 work again
        self.assertTrue(spin(lambda: len(loads) > n, 30), "Reload is ignored after close and reopen")
        self.assertTrue(w.wait_idle())
        v.close()


class Misc(GuiBase):
    def test_theme_toggle_persists(self):
        from hspicetool.gui import theme
        w = self.open()
        before = theme.current()
        w.toggle_theme()
        after = theme.current()
        self.assertNotEqual(before, after)
        self.assertEqual(QtCore.QSettings("EmbeddedSilicon", "HSPICETool").value("theme"), after)
        self.assertIn(theme.THEMES[after]["warning"], w.styleSheet())
        w.toggle_theme()
        self.assertEqual(theme.current(), before)
        theme.apply(APP, "dark", persist=False)

    def test_preferences_persist(self):
        """Open-on-finish check box and window geometry are kept in QSettings (test-only location)."""
        from hspicetool.gui.mainwindow import KEY_GEOMETRY, KEY_OPEN_AFTER, MainWindow
        cfg = QtCore.QSettings("EmbeddedSilicon", "HSPICETool")
        self.assertTrue(cfg.fileName().startswith(_CFG.name), cfg.fileName())   # never the user's file
        probe = MainWindow(self.nl)                                           # a geometry to restore
        self.assertTrue(probe.wait_idle())
        probe.resize(930, 740)
        cfg.setValue(KEY_GEOMETRY, probe.saveGeometry())
        cfg.setValue(KEY_OPEN_AFTER, True)
        cfg.sync()
        self.free(probe)
        w = self.open()
        self.assertTrue(w.panel.open_after.isChecked())                       # restored
        self.assertEqual((w.width(), w.height()), (930, 740))
        w.panel.open_after.setChecked(False)                                   # saved on toggle
        self.assertFalse(mainwindow_bool(QtCore.QSettings("EmbeddedSilicon", "HSPICETool").value(KEY_OPEN_AFTER)))
        w.resize(900, 720)
        w.close()                                                              # saved on close
        APP.processEvents()
        geo = QtCore.QSettings("EmbeddedSilicon", "HSPICETool").value(KEY_GEOMETRY)
        self.free(w)
        probe = MainWindow(self.nl)
        self.assertTrue(probe.wait_idle())
        self.assertTrue(probe.restoreGeometry(geo))
        self.assertEqual((probe.width(), probe.height()), (900, 720))
        self.free(probe)

    def test_netlist_change_rescans(self):
        w = self.open()
        self.assertNotIn("newp", w.netlist.params)
        write(self.nl, NETLIST.replace(".param vdd=0.8", ".param newp=1 vdd=0.8"))
        self.assertTrue(spin(lambda: "newp" in w.netlist.params, 10), "no automatic rescan (mtime poll)")
        from hspicetool.gui.pickers import NetlistBrowser
        self.assertIn(("param", "newp"), NetlistBrowser(w.netlist, "param", w).all_paths())
        self.assertFalse(os.path.exists(self.setup_path))           # a rescan is not a setup change

    def test_variables_import_and_gmid(self):
        w = self.open()
        n = w.variables_tab.import_params([("vdd", "0.8"), ("wn", "1u")])
        self.assertEqual(n, 2)
        self.assertEqual([p.name for p in w.setup.params], ["vdd", "wn"])
        self.assertEqual(w.variables_tab.table.item(0, 3).text(), "netlist: 0.8")
        w.variables_tab.add_param("brandnew", "1")
        self.assertEqual(w.variables_tab.table.item(2, 3).text(), "new (not in the netlist)")
        g = w.gmid_tab
        self.assertFalse(w.setup.gmid)                             # suggestion only, nothing stored
        g.L.setText("0.1 0.2")
        g._edited()
        self.assertEqual(w.setup.gmid["L"], "0.1 0.2")
        self.assertIn("gate = vgs", g.findChildren(QtWidgets.QLabel)[-1].text() + "".join(
            lab.text() for lab in g.findChildren(QtWidgets.QLabel)))

    def test_gmid_names_by_use(self):
        write(self.nl, "* gm/Id testbench without .PARAM\nvdd vdd 0 dc vvdd\nvgn gn 0 dc vvgs\nvdn dn 0 dc vvds\n"
                       "xmn dn gn 0 0 nch_dev l=len_n w=1u nf=nf\n.end\n")
        s = S.Setup.new(self.nl)
        s.params = [S.Param("nf", "2")]
        s.save(self.setup_path)
        w = self.open(restore=True)
        g = w.gmid_tab
        self.assertEqual([g.p_vgs.itemText(k) for k in range(g.p_vgs.count())],
                         ["vvdd", "vvgs", "vvds", "len_n", "nf"])
        self.assertEqual((g.p_L.currentText(), g.p_vgs.currentText(), g.p_vds.currentText(), g.p_vdd.currentText()),
                         ("len_n", "vvgs", "vvds", "vvdd"))
        self.assertEqual(g.devices.item(0, 4).text(), "2")                # nf from the design variable
        self.assertFalse([m for m in g.validate() if "does not occur" in m or "nf" in m])
        g.suggest()
        self.assertEqual(w.setup.gmid["devices"][0]["nf"], "2")

    def test_gmid_characterize_with_stub_tool(self):
        w, tool = gmid_stub_window(self)
        g = w.gmid_tab
        self.assertTrue(g.characterize())
        self.assertTrue(spin(lambda: "PASS: gm/Id 1/1 runs ok" in w.log_window.view.toPlainText(), 60),
                        w.log_window.view.toPlainText()[-1500:])
        self.assertIn("stub gmid_char", w.log_window.view.toPlainText())
        argv, cwd = g.explorer_argv()
        self.assertEqual(cwd, tool)
        self.assertTrue(argv[-1].endswith("luts"))

    def test_launcher_starts_and_closes(self):
        env = dict(os.environ, PYQTGRAPH_QT_LIB="PyQt5", QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=_CFG.name,
                   PYTHONDONTWRITEBYTECODE="1")
        code = ("import sys, runpy\n"
                "from pyqtgraph.Qt import QtCore, QtWidgets\n"
                "app = QtWidgets.QApplication(sys.argv[:1])\n"
                "QtCore.QTimer.singleShot(1500, app.closeAllWindows)\n"
                "sys.argv = [%r, %r]\n"
                "runpy.run_path(%r, run_name='__main__')\n" % (LAUNCHER, self.nl, LAUNCHER))
        p = subprocess.run([sys.executable, "-c", code], cwd=self.d, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
        err = "\n".join(ln for ln in p.stderr.splitlines() if not any(m in ln for m in IGNORED_QT))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(err, "")
        self.assertFalse(os.path.exists(self.setup_path))


@unittest.skipIf(QT_ERROR is not None, "Qt binding not importable")
class ZZNoMessages(unittest.TestCase):
    """Runs last (classes are loaded in name order): nothing on stderr, no Qt warning, no slot exception."""

    def test_no_qt_warning_or_traceback(self):
        APP.processEvents()
        self.assertEqual(CAPTURE["exc"], [], "".join(CAPTURE["exc"]))
        self.assertEqual(CAPTURE["qt"], [])
        self.assertEqual("".join(CAPTURE["stderr"]).strip(), "")


if __name__ == "__main__":
    unittest.main()
