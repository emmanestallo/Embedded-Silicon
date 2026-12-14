"""
mainwindow.py -- the setup window: header, tabs, run bar, run table, status bar; the log window beside it.

The window holds one Setup object (self.setup), the single source of truth: tabs edit it and
call changed(what); the window autosaves it (debounced 500 ms, atomic) to
<netlist>.hspicetool.json (or the setup_path given), re-checks the decks of all runs in a worker thread (problems badge,
Run button) and tells the other tabs. Nothing here writes HSPICE text: decks come from
deck.build_deck / deck.write_run, statements from analyses.emit. A run is one simulator job per deck part
(deck.analysis_parts); the run table has one row per job and a run passes only when all its parts pass.

The log (self.log_window, runpanel.LogWindow) is a separate top-level window without a Qt parent. log() writes
into it at any time, also while it is hidden; show_log() opens it when a batch of simulator jobs is submitted
(main runs here, gm/Id runs in gmid_tab) and from the run bar's Log button. The first show of a session gives it
the window's current size, beside the window; afterwards it keeps the geometry the user gives it (not stored in
QSettings). Closing the setup window closes and deletes it.

Background work (netlist scan, deck checks, deck writing, listing reads) runs through
widgets.Tasks; simulator processes through runner.JobRunner, whose event queue a QTimer polls.

Per-user preferences (not part of the setup file) live in QSettings('EmbeddedSilicon', 'HSPICETool'):
the window geometry and the "Open waveforms when the run finishes" check box.

Start state. The window starts with an empty setup (Setup.new): a saved setup file is only reported (log and
status line). It is loaded at start with restore=True (`hspice.py --restore`) or an explicit setup_path
(`--setup FILE`), and later with Setup > Load Saved Setup (Ctrl+L). A session that did not load the file writes
nothing until the first edit, and copies the file to <setup file>.bak before that first write. Load Saved
Setup loads the setup as it was on disk when the window started: the setup file while this session has not
written it, afterwards the .bak this session made (copied back over the setup file); then the window is in the
state of a --restore start. The waveform viewer opens without plots; the viewer state of the loaded setup is
kept (self._saved_viewer) for the viewer's File > Restore Saved Plots. Opening the viewer is not an edit: its
state is stored in setup.viewer once it holds a plot in this session.

A netlist that is a deck written by HSPICETool (deck.generated_deck_info) is refused with NetlistError before
anything is read or written.
"""
import copy
import os
import re
import shutil
import time
import weakref
from collections import OrderedDict

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import analyses as an
from .. import deck
from .. import runner as runner_mod
from ..netlist import NetlistError, scan
from ..setup import Setup, SetupError, default_setup_path
from . import theme
from .analysis_tab import AnalysisTab
from .corners_tab import CornersTab
from .gmid_tab import GmidTab
from .options_tab import OptionsTab
from .outputs_tab import OutputsTab
from .pickers import NetlistBrowser
from .runpanel import DeckDialog, LogWindow, ProblemsDialog, RunPanel, TextDialog
from .variables_tab import VariablesTab
from .viewer.model import state_has_plots          # Qt-free; the viewer window itself is imported on first use
from .widgets import ElidedLabel, Tasks, exec_, flag, scroll_page, shortcut, tool_button

Qt = QtCore.Qt

__all__ = ["MainWindow", "check_decks"]

AUTOSAVE_MS = 500
CHECK_MS = 300
POLL_MS = 100
NETLIST_POLL_MS = 2000
LIS_MAX_BYTES = 4 * 1024 * 1024
TAB_KEYS = ("analyses", "rf", "corners", "variables", "outputs", "options", "gmid")
TAB_TITLES = ("Analyses", "RF Analyses", "Models && Corners", "Variables", "Outputs", "Options", "gm/Id")
SETTINGS_ORG, SETTINGS_APP = "EmbeddedSilicon", "HSPICETool"
KEY_GEOMETRY = "setup_window/geometry"
KEY_OPEN_AFTER = "setup_window/open_waveforms_after_run"
BACKUP_SUFFIX = ".bak"                     # <setup file>.bak: the saved setup before this session's first write
LOAD_SAVED_KEY = "Ctrl+L"

EXTRA_QSS = """
QLabel#warn {{ color: {warning}; }}
QLabel#summary {{ color: {fg}; font-weight: bold; }}
QLabel#name {{ color: {titleFG}; font-weight: bold; }}
QPushButton::menu-indicator {{ image: none; width: 0px; }}
QToolButton#badge {{ border: 1px solid {widgetBorder}; padding: 2px 8px; }}
QToolButton#badge[problems="true"] {{ color: {error}; border: 1px solid {error}; }}
QToolButton#badge[problems="false"] {{ color: {success}; }}
"""


def _settings():
    return QtCore.QSettings(SETTINGS_ORG, SETTINGS_APP)


def _as_bool(v):
    """QSettings returns 'true'/'false' strings from INI files and bools from other back ends."""
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes")
    return bool(v)


def check_decks(setup, netlist):
    """Build the deck of every run (no file written): problems with their runs, notes, first DeckResult."""
    out = {"problems": [], "notes": [], "first": None, "runs": []}
    if netlist is None:
        out["problems"].append({"text": "the netlist has not been read", "runs": []})
        return out
    runs = deck.expand_runs(setup)
    out["runs"] = [r.label for r in runs]
    probs, notes = OrderedDict(), OrderedDict()
    if not runs:
        probs["no run: every corner is disabled"] = []
    for r in runs:
        res = deck.build_deck(setup, netlist, r, timestamp=False)
        if out["first"] is None:
            out["first"] = res
        for p in res.problems:
            probs.setdefault(p, []).append(r.label)
        for n in res.notes:
            notes.setdefault(n, []).append(r.label)
    out["problems"] = [{"text": t, "runs": l} for t, l in probs.items()]
    out["notes"] = [{"text": t, "runs": l} for t, l in notes.items()]
    return out


def _write_decks(setup, netlist, labels=None):
    """Worker-thread part of Run: build every deck; write them only when no deck has a problem."""
    runs = deck.expand_runs(setup)
    if labels is not None:
        runs = [r for r in runs if r.label in labels]
    if not runs:
        return {"problems": [{"text": "no run: every corner is disabled", "runs": []}]}
    built = [(r, deck.build_deck(setup, netlist, r)) for r in runs]
    probs = OrderedDict()
    for r, res in built:
        for p in res.problems:
            probs.setdefault(p, []).append(r.label)
    if probs:
        return {"problems": [{"text": t, "runs": l} for t, l in probs.items()]}
    written = []                             # (run, DeckPart, path): one simulator job per part
    for r, res in built:
        paths = deck.write_run(setup, netlist, r, deck=res)
        written += [(r, part, str(path)) for part, path in zip(res.parts, paths)]
    return {"problems": [], "written": written}


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, netlist_path, parent=None, setup_path=None, restore=False):
        """restore=True or an explicit setup_path: load the setup file at start; otherwise start empty.
        Raises NetlistError when netlist_path is a deck written by HSPICETool (nothing is read or written)."""
        path = os.path.abspath(str(netlist_path))
        origin = deck.generated_deck_info(path)
        if origin is not None:
            raise NetlistError(deck.generated_deck_message(origin))
        super(MainWindow, self).__init__(parent)
        self.netlist_path = path
        self.setup_path = (os.path.abspath(str(setup_path)) if setup_path
                           else default_setup_path(self.netlist_path))
        self.netlist = None
        self._nl_stamp = None
        self._scanning = False
        self._loading = True
        self._dirty = False
        self._broken_setup = None
        self._loaded = False               # the setup in the window came from the setup file
        self._backup_pending = False       # copy the setup file to .bak before the first write of this session
        self._backup_made = False          # this session made the .bak (Load Saved Setup reads it once written)
        self._written = False              # this session has written the setup file
        self._saved_viewer = {}            # viewer state of the loaded setup (Restore Saved Plots)
        self._viewer_touched = False       # the viewer held a plot in this session: its state is stored
        self._pending_msgs = []
        self._start_msg = None             # (status line, log line) about the setup file at start
        self._check_gen = 0
        self._check = None                 # result of check_decks for the current setup
        self._checking = False
        self.runner = None
        self._stopping = False             # stop_and_wait is running (a second close is ignored)
        self._batch = {}                   # job id -> job label (run-table row) of the current run batch
        self._batch_run = {}               # job id -> run label (a run has one job per deck part)
        self._batch_open = set()           # job ids of the batch whose `finished` event is not handled yet
        self._job_rows = {}                # job label -> (run label, deck stem of the part)
        self._watched = []                 # [(JobRunner, callback)]
        self._last_event = 0.0
        self._viewer = None
        self._viewer_output = False
        self._viewer_stale = False         # a run finished after the viewer last read the results
        self._problems_dialog = None
        self.dialogs = []                  # non-modal dialogs kept alive
        self.ask = self._ask_dialog        # replaceable (tests): ask(title, text, choices) -> choice key
        self.tasks = Tasks(self)
        self.tasks.failed.connect(lambda title, tb: self.report_error(title, None, tb))
        self.setWindowTitle("HSPICE — %s" % os.path.basename(self.netlist_path))
        self.resize(860, 700)
        self.setMinimumSize(700, 520)
        # top-level, no Qt parent (not glued above this window); log() writes into it from here on
        self.log_window = LogWindow("HSPICE log — %s" % os.path.basename(self.netlist_path))

        self.setup = self._load_setup(bool(restore) or bool(setup_path))
        self._build()
        self._restore_preferences()
        self._loading = False
        self._apply_extra_style()
        ref = weakref.ref(self)

        def on_theme(name, ref=ref):
            w = ref()
            if w is not None:
                try:
                    w._theme_changed(name)
                except RuntimeError:            # the C++ window is gone
                    pass
        self._theme_cb = on_theme
        theme.on_change(on_theme)

        self._save_timer = QtCore.QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(AUTOSAVE_MS)
        self._save_timer.timeout.connect(self.save)
        self._check_timer = QtCore.QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.setInterval(CHECK_MS)
        self._check_timer.timeout.connect(self.check)
        self._poll = QtCore.QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._poll_runners)
        self._nl_timer = QtCore.QTimer(self)
        self._nl_timer.setInterval(NETLIST_POLL_MS)
        self._nl_timer.timeout.connect(self._check_netlist_file)
        self._nl_timer.start()
        for w in self.setup.warnings:
            self.log("setup: %s" % w)
        self.rescan()

    # ================================================================ construction
    def _load_setup(self, restore):
        """The setup shown at start: the setup file when restore (as before), else a new empty setup."""
        exists = os.path.isfile(self.setup_path)
        if not restore:
            s = Setup.new(self.netlist_path)
            if exists:
                self._backup_pending = True
                when = _mtime_text(self.setup_path)
                self._start_msg = (
                    "Empty setup. Saved setup %s (modified %s) not loaded: Setup > Load Saved Setup (%s)."
                    % (os.path.basename(self.setup_path), when, LOAD_SAVED_KEY),
                    "the window starts with an empty setup; the saved setup %s (modified %s) is not loaded: "
                    "Setup > Load Saved Setup (%s) loads it, or start with --restore; it is copied to %s before the "
                    "first save" % (self.setup_path, when, LOAD_SAVED_KEY, self._bak_path()))
            return s
        try:
            s = Setup.load_or_new(self.netlist_path, self.setup_path)
            self._loaded = exists
        except SetupError as e:
            self._broken_setup = self.setup_path
            self._pending_msgs = ["%s; a new setup is used, the broken file is copied aside before the first "
                                  "save" % e]
            s = Setup.new(self.netlist_path)
        if s.netlist and os.path.abspath(s.netlist) != self.netlist_path:
            s.warnings.append("the setup was made for %s; using %s" % (s.netlist, self.netlist_path))
        s.netlist = self.netlist_path
        self._saved_viewer = copy.deepcopy(s.viewer) if self._loaded else {}
        return s

    def _bak_path(self):
        return self.setup_path + BACKUP_SUFFIX

    def _build(self):
        central = QtWidgets.QWidget()
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(6, 6, 6, 0)
        root.setSpacing(4)

        head = QtWidgets.QHBoxLayout()
        self.name_label = QtWidgets.QLabel(os.path.basename(self.netlist_path))
        self.name_label.setObjectName("name")
        self.path_label = ElidedLabel(self.netlist_path)
        self.path_label.setObjectName("hint")
        self.rescan_btn = tool_button("Rescan", self.rescan, "Read the netlist again (also automatic when the "
                                                             "file changes)")
        self.theme_btn = tool_button("", self.toggle_theme, "Switch between the light and the dark theme")
        self.badge = QtWidgets.QToolButton()
        self.badge.setObjectName("badge")
        self.badge.setText("checking…")
        self.badge.setToolTip("Problems of the decks over all runs; click to list them")
        self.badge.clicked.connect(self.show_problems)
        head.addWidget(self.name_label)
        head.addWidget(self.path_label, 1)
        head.addWidget(self.rescan_btn)
        head.addWidget(self.theme_btn)
        head.addWidget(self.badge)
        root.addLayout(head)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setUsesScrollButtons(True)
        self.main_tab = AnalysisTab(self, "main")
        self.rf_tab = AnalysisTab(self, "rf")
        self.corners_tab = CornersTab(self)
        self.variables_tab = VariablesTab(self)
        self.outputs_tab = OutputsTab(self)
        self.options_tab = OptionsTab(self)
        self.gmid_tab = GmidTab(self)
        self.tab_widgets = OrderedDict(zip(TAB_KEYS, (self.main_tab, self.rf_tab, self.corners_tab,
                                                     self.variables_tab, self.outputs_tab, self.options_tab,
                                                     self.gmid_tab)))
        for key, title in zip(TAB_KEYS, TAB_TITLES):
            w = self.tab_widgets[key]
            self.tabs.addTab(w if key in ("analyses", "rf") else scroll_page(w), title)

        self.panel = RunPanel(self.color)
        self.panel.run_btn.clicked.connect(lambda _c=False: self.run())
        self.panel.stop_btn.clicked.connect(lambda _c=False: self.stop())
        self.panel.deck_btn.clicked.connect(lambda _c=False: self.show_deck())
        self.panel.wave_btn.clicked.connect(lambda _c=False: self.open_waveforms())
        self.panel.folder_btn.clicked.connect(lambda _c=False: self.open_folder())
        self.panel.log_btn.clicked.connect(lambda _c=False: self.show_log(activate=True))
        self.panel.rowActivated.connect(self.open_lis)
        self.panel.contextAction.connect(self._run_context)
        self.panel.table_section.toggled.connect(lambda _on: self._fit_panel())

        self.split = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.tabs)
        self.split.addWidget(self.panel)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        root.addWidget(self.split, 1)
        self.setCentralWidget(central)

        self.statusBar().messageChanged.connect(lambda m: flag(self.statusBar(), "error", False) if not m else None)
        self.state_label = QtWidgets.QLabel("ready")
        self.statusBar().addPermanentWidget(self.state_label)
        if self._start_msg is not None:
            self.status(self._start_msg[0])
            self.log(self._start_msg[1])
        else:
            self.status("Setup: %s" % (self.setup_path if self._loaded else
                                       "new (saved on the first change to %s)" % os.path.basename(self.setup_path)))
        for m in self._pending_msgs:
            self.report_error(m)

        menu = self.menuBar().addMenu("&Setup")
        act_cls = getattr(QtGui, "QAction", None) or QtWidgets.QAction
        self.a_load_saved = act_cls("Load Saved Setup", self)
        self.a_load_saved.setShortcut(QtGui.QKeySequence(LOAD_SAVED_KEY))
        self.a_load_saved.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.a_load_saved.triggered.connect(lambda _c=False: self.load_saved_setup())
        menu.addAction(self.a_load_saved)
        self.addAction(self.a_load_saved)
        self._update_load_action()

        shortcut("Ctrl+R", self, lambda: self.run())
        shortcut("Ctrl+.", self, self.stop)
        shortcut("Ctrl+D", self, lambda: self.show_deck())
        shortcut("Ctrl+W", self, lambda: self.open_waveforms())
        shortcut("Ctrl+S", self, self.save)
        self._update_theme_button()
        self._fit_panel()
        self._update_run_state()

    def _restore_preferences(self):
        """Window geometry and the open-on-finish check box from QSettings (missing or unreadable: defaults)."""
        try:
            st = _settings()
            geo = st.value(KEY_GEOMETRY)
            if isinstance(geo, QtCore.QByteArray) and not geo.isEmpty():
                self.restoreGeometry(geo)
            self.panel.open_after.setChecked(_as_bool(st.value(KEY_OPEN_AFTER, False)))
        except Exception as e:
            self.log("note: the window preferences cannot be read: %s" % e)
        self.panel.open_after.toggled.connect(self._save_open_after)

    def _save_open_after(self, on):
        try:
            st = _settings()
            st.setValue(KEY_OPEN_AFTER, bool(on))
            st.sync()
        except Exception as e:
            self.log("note: the preference cannot be saved: %s" % e)

    def _save_geometry(self):
        try:
            st = _settings()
            st.setValue(KEY_GEOMETRY, self.saveGeometry())
            st.sync()
        except Exception as e:
            self.log("note: the window geometry cannot be saved: %s" % e)

    def _fit_panel(self):
        """Give the bottom panel the run table's space when the table is open, only the bar's when it is closed."""
        p = self.panel
        sec = p.table_section
        is_open = sec.expanded()
        sec.layout().invalidate()                        # the size hint must reflect the hidden body now
        sec.updateGeometry()                             # drops the cached size hint of the layout item
        p.layout().invalidate()
        p.layout().activate()
        p.setMaximumHeight(16777215 if is_open else p.minimumSizeHint().height())
        total = self.split.height()
        if is_open:
            h = min(max(170, total * 33 // 100), max(120, total // 2))
            self.split.setSizes([max(200, total - h), h])
        else:
            self.split.setSizes([max(1, total - p.maximumHeight()), p.maximumHeight()])

    # ================================================================ helpers for the tabs
    def color(self, token):
        return theme.colors().get(token, "#888888")

    def status(self, text, error=False):
        self.statusBar().showMessage(text, 15000 if not error else 30000)
        flag(self.statusBar(), "error", error)

    def log(self, text):
        """One or more lines into the log window, shown or hidden."""
        try:
            self.log_window.view.add(text)
        except RuntimeError:                   # the log window was deleted with the closed setup window
            pass

    def show_log(self, activate=False):
        """Open the log window: hidden -> shown (first time with this window's current size, beside it), minimized ->
        restored, visible -> raised. It takes the keyboard focus only with activate=True (the Log button), so the
        shortcuts of this window (Ctrl+. = Stop) keep working when a run opens it. Returns the window or None."""
        try:
            self.log_window.present(self, activate)
        except RuntimeError:
            return None
        return self.log_window

    def report_error(self, what, exc=None, tb=None):
        """One line in the status bar, the full text in the log (never a traceback dialog)."""
        line = what if exc is None else "%s: %s" % (what, exc)
        self.status(line, error=True)
        self.log("error: " + line)
        if tb:
            self.log(tb.rstrip())

    def netlist_dir(self):
        return os.path.dirname(self.netlist_path)

    def snapshot(self):
        return copy.deepcopy(self.setup)

    def analysis_context(self):
        names = [p.name for p in self.setup.params if p.enabled]
        for c in self.setup.corners:
            names += list(c.params)
        return an.Context(self.setup.analyses, self.netlist, self.setup.extra_lines, None, tuple(names))

    def enabled_types(self):
        return {e.type.upper() for e in self.setup.analyses if e.enabled}

    def first_deck_text(self):
        return self._check["first"].text if self._check and self._check.get("first") else ""

    def first_deck_report(self):
        return self._check["first"].report if self._check and self._check.get("first") else None

    def problems(self):
        return list(self._check["problems"]) if self._check else []

    def pick(self, mode, parent=None):
        if self.netlist is None:
            self.status("The netlist has not been read yet.", error=True)
            return None
        return NetlistBrowser.pick(parent or self, self.netlist, mode)

    def show_tab(self, key, focus=None):
        i = TAB_KEYS.index(key)
        self.tabs.setCurrentIndex(i)
        if key == "options" and focus == "extra":
            self.options_tab.focus_extra()
        elif key == "outputs" and focus in ("probes", "measures"):
            (self.outputs_tab.probes if focus == "probes" else self.outputs_tab.meas).setFocus()

    def show_analysis(self, eid):
        e = next((x for x in self.setup.analyses if x.id == eid), None)
        if e is None:
            return False
        try:
            key = "rf" if an.get(e.type).tab == "rf" else "analyses"
        except KeyError:
            key = "analyses"
        self.show_tab(key)
        return self.tab_widgets[key].select(eid)

    # ================================================================ change propagation
    def changed(self, what, source=None):
        """The setup was edited: autosave, re-check the decks, tell the other tabs."""
        if self._loading:
            return
        self._dirty = True
        self._save_timer.start()
        self._notify(what, source)

    def _notify(self, what, source=None):
        for tab in self.tab_widgets.values():
            if tab is source:
                continue
            try:
                tab.on_setup_changed(what)
            except Exception as e:
                self.report_error("refresh of %s failed" % type(tab).__name__, e)
        if what not in ("viewer", "deck", "gmid"):
            self._check_timer.start()
            self.badge.setText("checking…")

    def save(self):
        if not self._dirty:
            return True
        try:
            if self._broken_setup and os.path.exists(self._broken_setup):
                n, dst = 1, self._broken_setup + ".broken"
                while os.path.exists(dst):
                    n += 1
                    dst = "%s.broken%d" % (self._broken_setup, n)
                shutil.copy2(self._broken_setup, dst)
                self.log("the unreadable setup file was copied to %s" % dst)
            self._broken_setup = None
            if self._backup_pending and os.path.isfile(self.setup_path):
                _copy_atomic(self.setup_path, self._bak_path())
                self._backup_made = True
                self.log("the saved setup was not loaded in this session; it was copied to %s before the first save"
                         % self._bak_path())
            self._backup_pending = False
            self.setup.save(self.setup_path)
        except Exception as e:
            self.report_error("cannot save the setup %s" % self.setup_path, e)
            return False
        self._dirty = False
        if not self._written:
            self._written = True
            self._update_load_action()
        return True

    # ================================================================ Load Saved Setup
    def saved_setup_source(self):
        """The file that holds the setup as it was on disk when the window started: the setup file while this
        session has not written it, afterwards the .bak this session made; None when there is none."""
        if not self._written:
            return self.setup_path if os.path.isfile(self.setup_path) else None
        bak = self._bak_path()
        return bak if self._backup_made and os.path.isfile(bak) else None

    def _update_load_action(self):
        src = self.saved_setup_source()
        self.a_load_saved.setEnabled(src is not None)
        tip = ("Replace the setup in the window by the saved setup %s (modified %s)" % (src, _mtime_text(src))
               if src is not None else "No saved setup to load: %s did not exist when the window started, or this "
               "session loaded it and has saved its edits since" % self.setup_path)
        self.a_load_saved.setToolTip(tip)
        self.a_load_saved.setStatusTip(tip)

    def setup_is_empty(self):
        """True when the setup equals a new one (a viewer state without plots counts as empty)."""
        base = os.path.dirname(self.setup_path)
        cur = self.setup.to_json(base)
        if not state_has_plots(cur.get("viewer")):
            cur["viewer"] = {}
        return cur == Setup.new(self.netlist_path).to_json(base)

    def load_saved_setup(self):
        """Setup > Load Saved Setup: replace the setup by the one saved on disk at the window start (see
        saved_setup_source); asks first when the current setup is not empty. Returns True when loaded."""
        src = self.saved_setup_source()
        self._update_load_action()
        if src is None:
            self.status("Nothing to load: there was no saved setup %s when the window started, or this session "
                        "loaded it and has saved its edits since." % os.path.basename(self.setup_path))
            return False
        if not self.setup_is_empty():
            ans = self.ask("Load Saved Setup",
                           "Replace the current setup by the saved setup %s (modified %s)? The current settings "
                           "are lost." % (src, _mtime_text(src)),
                           [("load", "Load Saved Setup"), ("cancel", "Cancel")])
            if ans != "load":
                self.status("The saved setup was not loaded.")
                return False
        try:
            s = Setup.load(src)
        except SetupError as e:
            self.report_error("cannot load the saved setup", e)
            return False
        if src != self.setup_path:                 # the .bak: the setup file again holds the saved setup
            try:
                _copy_atomic(src, self.setup_path)
            except OSError as e:
                self.report_error("cannot restore %s from %s" % (self.setup_path, src), e)
                return False
            self.log("the setup file %s was restored from %s" % (self.setup_path, src))
        if s.netlist and os.path.abspath(s.netlist) != self.netlist_path:
            s.warnings.append("the setup was made for %s; using %s" % (s.netlist, self.netlist_path))
        s.netlist = self.netlist_path
        self._save_timer.stop()                    # an edit still waiting for its autosave is dropped
        self._dirty = False
        self._loading = True
        try:
            self.setup = s
            self._notify("all")
        finally:
            self._loading = False
        # from here on exactly the state of a window started with --restore
        self._loaded, self._written, self._backup_pending, self._broken_setup = True, False, False, None
        self._saved_viewer = copy.deepcopy(s.viewer)
        self._viewer_touched = False
        v = self.viewer(create=False)
        if v is not None:
            v.set_saved_state(self._saved_viewer)
        for w in s.warnings:
            self.log("setup: %s" % w)
        self.log("loaded the saved setup %s" % self.setup_path)
        self.status("Setup: %s (saved setup loaded)" % self.setup_path)
        self._update_load_action()
        return True

    def flush_save(self):
        self._save_timer.stop()
        return self.save()

    # ================================================================ netlist
    def _stamp(self):
        try:
            st = os.stat(self.netlist_path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _check_netlist_file(self):
        st = self._stamp()
        if not self._scanning and st is not None and st != self._nl_stamp:
            self.log("the netlist changed on disk; reading it again")
            self.rescan()

    def rescan(self):
        if self._scanning:
            return
        self._scanning = True
        self.rescan_btn.setEnabled(False)
        stamp = self._stamp()
        path = self.netlist_path
        self.tasks.run(lambda: scan(path), lambda nl: self._scanned(nl, stamp), self._scan_failed,
                       title="netlist scan")

    def _scanned(self, nl, stamp):
        self._scanning = False
        self.rescan_btn.setEnabled(True)
        self._nl_stamp = stamp
        self.netlist = nl
        n_inst = len(nl.instances) + sum(len(d.instances) for d in nl.subckts.values())
        self.log("netlist %s: %d top-level instances, %d subcircuits, %d nodes, %d parameters"
                 % (os.path.basename(nl.path), len(nl.instances), len(nl.subckts), len(nl.nodes), len(nl.params)))
        for (wf, wl, wt) in nl.warnings:
            self.log("netlist %s:%d: %s" % (os.path.basename(wf), wl, wt))
        self.path_label.setToolTip("%s\n%d instances in total" % (self.netlist_path, n_inst))
        self._notify("netlist")

    def _scan_failed(self, e, tb):
        self._scanning = False
        self.rescan_btn.setEnabled(True)
        self._nl_stamp = self._stamp()
        self.report_error("cannot read the netlist", e)
        self._notify("netlist")

    # ================================================================ deck check (problems badge)
    def check(self):
        self._check_gen += 1
        gen = self._check_gen
        snap, nl = self.snapshot(), self.netlist
        self._checking = True
        self.tasks.run(lambda: check_decks(snap, nl), lambda res: self._checked(gen, res),
                       lambda e, tb: self._check_failed(gen, e, tb), title="deck check")

    def _checked(self, gen, res):
        if gen != self._check_gen:
            return
        self._checking = False
        self._check = res
        n = len(res["problems"])
        self.badge.setText("✓ No problems" if n == 0 else "⚠ %d problem%s" % (n, "" if n == 1 else "s"))
        flag(self.badge, "problems", n > 0)
        tip = "\n".join("• " + p["text"] for p in res["problems"][:12]) or "The decks of all runs are complete."
        if res["notes"]:
            tip += "\n\nNotes:\n" + "\n".join("• " + x["text"] for x in res["notes"][:6])
        self.badge.setToolTip(tip + "\n\nClick to list them.")
        if self._problems_dialog is not None and self._problems_dialog.isVisible():
            self.show_problems()
        self._update_run_state()
        self._notify("deck")

    def _check_failed(self, gen, e, tb):
        if gen != self._check_gen:
            return
        self._checking = False
        self._check = {"problems": [{"text": "the decks cannot be built: %s" % e, "runs": []}], "notes": [],
                       "first": None, "runs": []}
        self.report_error("deck check failed", e, tb)
        self.badge.setText("⚠ check failed")
        flag(self.badge, "problems", True)
        self._update_run_state()

    def show_problems(self):
        probs = self.problems()
        notes = [{"text": "note: " + n["text"], "runs": n["runs"]} for n in (self._check or {}).get("notes", [])]
        if self._problems_dialog is not None:
            self._problems_dialog.close()
        self._problems_dialog = ProblemsDialog(probs + notes, self.jump_to_problem, self)
        self._problems_dialog.show()
        return self._problems_dialog

    def jump_to_problem(self, text):
        """Go to the tab (and analysis) a problem text is about; False when unknown."""
        m = re.match(r"^([A-Z][A-Z0-9]*)(?: #(\d+))?: ", text)
        if m and m.group(1) in an.REGISTRY:
            same = [e for e in self.setup.analyses if e.enabled and e.type.upper() == m.group(1)]
            idx = int(m.group(2) or 1) - 1
            if 0 <= idx < len(same):
                return self.show_analysis(same[idx].id)
        low = text.lower()
        if text.startswith(".PROBE"):
            self.show_tab("outputs", "probes")
        elif ".measure" in low[:40]:
            self.show_tab("outputs", "measures")
        elif low.startswith(("model file", "model library", "corner ", "no run")):
            self.show_tab("corners")
        elif low.startswith("parameter"):
            self.show_tab("variables")
        elif "extra lines" in low:
            self.show_tab("options", "extra")
        elif low.startswith("no enabled analysis"):
            self.show_tab("analyses")
        elif ".alter" in low or ":" in text and "--" in text:
            self.show_tab("options")
        else:
            return False
        return True

    def _update_run_state(self):
        running = self.runner is not None and self.runner.busy()
        probs = self.problems()
        ok = self.netlist is not None and self._check is not None and not probs
        p = self.panel
        p.run_btn.setEnabled(ok and not running)
        if running:
            p.run_btn.setToolTip("Simulations are running")
        elif probs:
            p.run_btn.setToolTip("Fix the problems first (%d):\n" % len(probs)
                                 + "\n".join("• " + x["text"] for x in probs[:8]))
        elif self.netlist is None:
            p.run_btn.setToolTip("The netlist has not been read")
        else:
            p.run_btn.setToolTip("Write the decks and run them (Ctrl+R)")
        p.stop_btn.setEnabled(running)

    # ================================================================ running
    def run(self, labels=None):
        """Write the decks of all runs (or the given labels) and start them; False when not started."""
        if self.runner is not None and self.runner.busy():
            self.status("Simulations are already running.")
            return False
        if self.netlist is None:
            self.report_error("not started: the netlist has not been read")
            return False
        self.flush_save()
        snap, nl = self.snapshot(), self.netlist
        self.state_label.setText("writing decks…")
        self.panel.run_btn.setEnabled(False)
        self.tasks.run(lambda: _write_decks(snap, nl, labels), lambda res: self._decks_written(res, snap, labels),
                       lambda e, tb: self._run_failed("cannot write the decks", e, tb), title="deck writing")
        return True

    def _run_failed(self, what, e, tb=None):
        self.report_error(what, e, tb)
        self.state_label.setText("not started")
        self._update_run_state()

    def _decks_written(self, res, snap, labels):
        if res["problems"]:
            n = len(res["problems"])
            self.status("Not started: %d problem%s in the decks" % (n, "" if n == 1 else "s"), error=True)
            self.log("not started, %d problem(s):" % n)
            for p in res["problems"]:
                self.log("  %s  [%s]" % (p["text"], ", ".join(p["runs"][:4]) + (" …" if len(p["runs"]) > 4 else "")))
            self.state_label.setText("not started")
            self._check = dict(self._check or {}, problems=res["problems"])
            self.show_problems()
            self._update_run_state()
            return
        try:
            jobs = [(run, part, runner_mod.hspice_job(snap.simulator, path, deck.job_label(run.label, part)))
                    for run, part, path in res["written"]]
        except ValueError as e:
            self._run_failed("not started", e)
            return
        self.runner = runner_mod.JobRunner(snap.simulator.parallel_jobs)
        self._batch = {}
        self._batch_run = {}
        self._batch_open = set()
        if labels is None:
            self.panel.clear()
        self.panel.table_section.set_expanded(True)
        for run, part, job in jobs:
            self.panel.add_run(job.label, "queued")
            self._batch[job.id] = job.label
            self._batch_run[job.id] = run.label
            self._batch_open.add(job.id)
            self._job_rows[job.label] = (run.label, part.stem)
        self.log("running %d deck(s), %d at a time: %s" % (len(jobs), self.runner.max_parallel,
                                                           " ".join(jobs[0][2].argv) if jobs else ""))
        self._run_t0 = time.monotonic()
        for _, _, job in jobs:
            self.runner.submit(job)
        self.watch_runner(self.runner, self._run_event)
        self.show_log()
        self._update_run_state()
        self._update_state_label()

    def watch_runner(self, runner, callback):
        self._watched = [(r, cb) for r, cb in self._watched if r is not runner] + [(runner, callback)]
        self._last_event = time.monotonic()
        if not self._poll.isActive():
            self._poll.start()

    def _poll_runners(self):
        import queue
        now = time.monotonic()
        for r, cb in list(self._watched):
            while True:
                try:
                    ev = r.events.get_nowait()
                except queue.Empty:
                    break
                self._last_event = now
                try:
                    cb(ev)
                except Exception as e:
                    import traceback
                    self.report_error("run event handling failed", e, traceback.format_exc())
        if not any(r.busy() for r, _ in self._watched) and now - self._last_event > 2.0:
            self._poll.stop()

    def _run_event(self, ev):
        label = self._batch.get(ev.job_id)
        if label is None:
            return
        if ev.kind == "queued":
            self.panel.set_status(label, "queued")
        elif ev.kind == "started":
            self.panel.set_status(label, "running")
            self.log("[%s] started: %s" % (label, ev.text))
        elif ev.kind == "output":
            self.log("[%s] %s" % (label, ev.text) if len(self._batch) > 1 else ev.text)
        elif ev.kind == "finished":
            r = ev.result
            self.panel.set_status(label, r.status, r)
            line = "[%s] %s in %.1f s, %d error(s), %d warning(s)" % (label, r.status, r.elapsed_s, r.n_errors,
                                                                      r.n_warnings)
            if r.status != "ok" and r.first_error:
                line += ": " + r.first_error
            self.log(line)
            self._update_state_label()
            # done when the last `finished` event is handled, not when the runner holds every result: several
            # events can wait in one poll, and the summary must come once, after the last job's line
            if ev.job_id in self._batch_open:
                self._batch_open.discard(ev.job_id)
                if not self._batch_open:
                    self._batch_done()

    def _update_state_label(self):
        if not self._batch or self.runner is None:
            return
        res = [self.runner.result(j) for j in self._batch]
        done = sum(1 for x in res if x is not None)
        running = self.runner.running_count()
        if done < len(res):
            self.state_label.setText("running %d/%d (%d active)" % (done, len(res), running))
        else:
            ok = sum(1 for x in res if x.status == "ok")
            self.state_label.setText("%d/%d ok" % (ok, len(res)))

    def _batch_done(self):
        res = [self.runner.result(j) for j in self._batch]
        run_ok = OrderedDict()                 # a run passes only when every one of its decks (parts) passed
        for j, x in zip(self._batch, res):
            lab = self._batch_run.get(j, self._batch[j])
            run_ok[lab] = run_ok.get(lab, True) and x.status == "ok"
        bad = sum(1 for ok in run_ok.values() if not ok)
        extra = ""
        if len(res) != len(run_ok):
            bad_jobs = sum(1 for x in res if x.status != "ok")
            extra = " (%d of %d jobs failed)" % (bad_jobs, len(res)) if bad else " (%d jobs)" % len(res)
        line = ("PASS: %d/%d runs ok%s" % (len(run_ok), len(run_ok), extra) if not bad
                else "FAIL: %d of %d runs failed%s" % (bad, len(run_ok), extra))
        self.last_summary = line
        self.status(line, error=bool(bad))
        self.log(line)
        self.panel.summary.setText(line)
        self._update_run_state()
        self._update_state_label()
        self._viewer_stale = True
        if self.panel.open_after.isChecked():
            self.open_waveforms(after_run=True)

    def stop(self):
        stopped = False
        if self.runner is not None and self.runner.busy():
            self.runner.cancel_all()
            stopped = True
        if stopped:
            self.status("Stopping the simulations…")
            self.log("stop requested")
        return stopped

    def _run_context(self, action, label):
        base = self._job_rows.get(label, (label, None))[0]      # a row is one job: one part of a run
        if action == "lis":
            self.open_lis(label)
        elif action == "folder":
            self.open_folder(deck.run_dir(self.netlist_path, base))
        elif action == "deck":
            self.show_deck(select=base)
        elif action == "rerun":
            self.run(labels=[base])

    # ================================================================ deck dialog, folders, listings
    def show_deck(self, select=None, modal=False):
        if self.netlist is None:
            self.status("The netlist has not been read yet.", error=True)
            return None
        snap, nl = self.snapshot(), self.netlist
        try:
            runs = deck.expand_runs(snap)
        except Exception as e:
            self.report_error("cannot list the runs", e)
            return None
        dlg = DeckDialog(runs, lambda r: deck.build_deck(snap, nl, r, timestamp=False), self, select)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.dialogs = [d for d in self.dialogs if _alive(d)] + [dlg]
        if modal:
            exec_(dlg)
        else:
            dlg.show()
        return dlg

    def open_folder(self, path=None):
        path = path or deck.output_root(self.netlist_path)
        if not os.path.isdir(path):
            self.status("No results yet: %s does not exist." % path)
            return False
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))
        return True

    def lis_path(self, label):
        """Listing of a run-table row (a job: the run label for part 1, '<run> [TRAN #2]' for part 2 ...)."""
        base, stem = self._job_rows.get(label, (label, None))
        return os.path.join(deck.run_dir(self.netlist_path, base), (stem or deck.deck_stem(self.netlist_path)) + ".lis")

    def open_lis(self, label):
        path = self.lis_path(label)
        if not os.path.isfile(path):
            self.status("No listing for %s: %s does not exist." % (label, path), error=True)
            return None
        v = self.open_waveforms()            # the viewer's text tab when the viewer offers one
        if v is not None and hasattr(v, "open_text"):
            try:
                v.open_text(path)
                return v
            except Exception as e:
                self.report_error("the viewer cannot show the listing", e)

        def read():
            size = os.path.getsize(path)
            with open(path, "rb") as fh:
                if size > LIS_MAX_BYTES:
                    fh.seek(size - LIS_MAX_BYTES)
                data = fh.read()
            return data.decode("utf-8", errors="replace"), size

        def show(res):
            text, size = res
            note = ("Last %d MB of %.1f MB shown." % (LIS_MAX_BYTES // 2 ** 20, size / 2.0 ** 20)
                    if size > LIS_MAX_BYTES else path)
            dlg = TextDialog("Listing %s" % label, text, self, note)
            dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.dialogs = [d for d in self.dialogs if _alive(d)] + [dlg]
            dlg.show()
        self.tasks.run(read, show, lambda e, tb: self.report_error("cannot read %s" % path, e), title="read listing")
        return path

    # ================================================================ waveform viewer
    def viewer(self, create=True):
        """The waveform viewer window (lazy import); None when it cannot be opened."""
        if self._viewer is not None:
            try:
                self._viewer.isVisible()
                return self._viewer
            except RuntimeError:
                self._viewer = None
                self._viewer_output = False
        if not create:
            return None
        try:
            from .viewer import WaveViewer
        except Exception as e:
            import traceback
            self.report_error("the waveform viewer cannot be loaded", e, traceback.format_exc())
            return None
        try:
            v = WaveViewer(parent=None)
            v.stateChanged.connect(self._viewer_state)
            v.set_saved_state(self._saved_viewer)       # File > Restore Saved Plots
        except Exception as e:
            import traceback
            self.report_error("the waveform viewer cannot be opened", e, traceback.format_exc())
            return None
        self._viewer = v
        self._viewer_output = False
        return v

    def open_waveforms(self, after_run=False):
        out = deck.output_root(self.netlist_path)
        if not os.path.isdir(out):
            self.status("No results yet: run the simulations first (%s does not exist)." % out)
            return None
        v = self.viewer()
        if v is None:
            return None
        try:
            if not self._viewer_output:
                v.set_output(out, deck.deck_stem(self.netlist_path))     # no plots: Restore Saved Plots brings them
                self._viewer_output = True
            elif after_run or self._viewer_stale:
                v.reload()                 # also for the Waveforms button after a rerun: never show the old results
            self._viewer_stale = False
            v.set_specs(self.outputs_tab.specs())
            v.show()
            v.raise_()
            v.activateWindow()
        except Exception as e:
            import traceback
            self.report_error("the waveform viewer failed", e, traceback.format_exc())
        return v

    def _viewer_state(self, *_args):
        v = self._viewer
        if v is None:
            return
        try:
            st = v.state()
        except Exception as e:
            self.report_error("cannot read the viewer state", e)
            return
        if isinstance(st, dict) and st != self.setup.viewer:
            if not self._viewer_touched:
                if not state_has_plots(st):
                    return                 # opening the viewer is not an edit (and keeps the saved plots on disk)
                self._viewer_touched = True
            self.setup.viewer = st
            self.changed("viewer")

    # ================================================================ theme
    def toggle_theme(self):
        try:
            theme.toggle(QtWidgets.QApplication.instance())
        except Exception as e:
            self.report_error("cannot switch the theme", e)

    def _update_theme_button(self):
        cur = theme.current()
        self.theme_btn.setText("☀ Light" if cur == "dark" else "☾ Dark")
        self.theme_btn.setToolTip("Switch to the %s theme" % ("light" if cur == "dark" else "dark"))

    def _apply_extra_style(self):
        c = {k: v for k, v in theme.colors().items() if isinstance(v, str)}
        self.setStyleSheet(EXTRA_QSS.format(**c))

    def _theme_changed(self, name):
        self._apply_extra_style()
        self._update_theme_button()
        self.panel.recolor()
        for key in ("corners", "variables", "outputs"):
            self.tab_widgets[key].on_setup_changed("all")

    # ================================================================ closing
    def _ask_dialog(self, title, text, choices):
        """choices: [(key, button text)]; returns the key of the clicked button (last = Escape)."""
        mb = QtWidgets.QMessageBox(self)
        mb.setWindowTitle(title)
        mb.setText(text)
        btns = {}
        for key, label in choices:
            btns[mb.addButton(label, QtWidgets.QMessageBox.ButtonRole.ActionRole)] = key
        mb.setEscapeButton(list(btns)[-1])
        exec_(mb)
        return btns.get(mb.clickedButton(), choices[-1][0])

    def busy(self):
        return (self.runner is not None and self.runner.busy()) or self.gmid_tab.busy()

    def stop_and_wait(self):
        """Stop the simulations and gm/Id jobs before the window closes and the program exits: SIGTERM to every
        process group, a bounded wait (the runners' grace time, 5 s by default) under a modal 'Stopping
        simulations…' message, then SIGKILL to what is left (runner.stop_runners). Returns the number killed."""
        runners = [r for r in (self.runner, self.gmid_tab.runner) if r is not None and r.busy()]
        if not runners:
            return 0
        grace = max(r.term_timeout for r in runners)
        dlg = QtWidgets.QProgressDialog("Stopping simulations… (at most %g s)" % grace, None, 0, 0, self)
        dlg.setWindowTitle("Stopping simulations")
        dlg.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.show()
        app = QtWidgets.QApplication.instance()
        self._stopping = True
        self._poll.stop()                  # the window closes: no run events (and no viewer opened after the batch)
        app.processEvents()
        try:
            killed = runner_mod.stop_runners(runners, grace, app.processEvents)
        finally:
            self._stopping = False
            dlg.close()
            dlg.deleteLater()
        if killed:
            self.log("stopped on close: %d process(es) did not end on SIGTERM within %g s and were killed"
                     % (killed, grace))
        return killed

    def closeEvent(self, ev):
        if self._stopping:                             # a second close while the runs are being stopped
            ev.ignore()
            return
        if self.busy():
            ans = self.ask("Simulations are running",
                           "Simulations are still running. Stop them and close the window, or keep waiting?",
                           [("stop", "Stop and close"), ("wait", "Keep waiting")])
            if ans != "stop":
                ev.ignore()
                return
            self.stop_and_wait()
        self.flush_save()
        self._save_geometry()
        self._nl_timer.stop()
        self._poll.stop()
        if self._viewer is not None:
            try:
                self._viewer.close()
            except RuntimeError:
                pass
        try:                                           # no Qt parent: it would outlive the window otherwise
            self.log_window.close()
            self.log_window.deleteLater()
        except RuntimeError:                           # a second close: already deleted
            pass
        try:
            theme._callbacks.remove(self._theme_cb)
        except (ValueError, AttributeError):
            pass
        super(MainWindow, self).closeEvent(ev)

    # ================================================================ tests
    def wait_idle(self, timeout=20.0):
        """Process events until no background task or check is pending (tests and scripts)."""
        app = QtWidgets.QApplication.instance()
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            app.processEvents()
            if (self.tasks.pending == 0 and not self._check_timer.isActive() and not self._save_timer.isActive()
                    and not self._scanning):
                app.processEvents()
                if self.tasks.pending == 0 and not self._check_timer.isActive():
                    return True
            time.sleep(0.01)
        return False


def _mtime_text(path):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))
    except (OSError, TypeError, ValueError):
        return "unknown"


def _copy_atomic(src, dst):
    """Copy src to dst (bytes and times) through a temporary file in dst's directory and an atomic rename."""
    tmp = "%s.%d.tmp" % (dst, os.getpid())
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _alive(w):
    try:
        w.isVisible()
        return True
    except RuntimeError:
        return False
