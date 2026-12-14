"""
window.py -- WaveViewer(QMainWindow): menus, toolbar, graph tabs, calculator row, docks (results, runs,
trace table, measurements), status bar with the busy indicator, shortcuts, session and reload.

Public API (used by the setup window and `hspice.py --view`):
    v = WaveViewer(); v.open_paths([...]); v.set_output(dir, stem); v.reload(); d = v.state();
    v.restore_state(d); v.set_specs({name: (lo, hi, unit)}); v.stateChanged (debounced)
    v.set_saved_state(d or None); v.restore_saved_plots()

The viewer starts without plots. The setup window hands it the viewer state of the setup it loaded
(set_saved_state); File > Restore Saved Plots applies that state. Without one (the standalone viewer,
`hspice.py --view`) the action is disabled.
"""
import copy
import json
import math
import os
import sys

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from ...results.dataset import Waveform, WaveError, display_name
from ...units import parse_eng
from ...wavemath import FUNCTIONS, GROUPS, evaluate, table_resolver
from . import compute as C
from . import dialogs as D
from . import style
from .browser import Browser, COMPLEX_KINDS
from .loading import Source, TaskRunner, files_signature, BIG_FILE
from .model import (Session, Trace, MAX_FAMILY_TRACES, MODE_LABELS, analysis_base, graph_title, STEM_KINDS,
                    RECON_KINDS, HARMONIC_KINDS, NOISE_KINDS, LOGX_KINDS, PN_KINDS, EXTRA_TITLES, state_has_plots)
from .plotarea import GraphView, MIME, eng
from .special import (SpectrumGraphView, EyeGraphView, SmithView, PolarView, HistogramView, MeasuresView, TextView)
from .style import E
from .tracetable import TraceTable, MeasurementList

FFT_BACKGROUND = 1 << 18
ENVELOPE_BACKGROUND = 2000000
CARRIER_KEYS = ("hertz", "carrier", "f0", "fosc", "fc", "frequency", "freq")


def _kind_labels():
    """Kind labels of the waveform reader (postfile._SUFFIX), when it provides them."""
    try:
        from ...results import postfile
        for v in getattr(postfile, "_SUFFIX", {}).values():
            EXTRA_TITLES.setdefault(v[0], v[1].split(" (")[0])
    except Exception:                       # the labels are cosmetic
        pass


_kind_labels()


class WaveViewer(QtWidgets.QMainWindow):
    stateChanged = QtCore.Signal()

    def __init__(self, parent=None):
        super(WaveViewer, self).__init__(parent)
        self.setWindowTitle("HSPICETool waveform viewer")
        self.resize(1500, 900)
        self.session = Session()
        self.ctx = C.DataContext()
        self.sources = []
        self.runset = None
        self.selected = None
        self.views = {}                     # graph id -> view widget
        self._cache = {}                    # (graph id, trace id) -> (key, TraceResult)
        self._env = {}
        self._spec = {}
        self._eye = {}
        self._pending = set()
        self._freq_wait = None              # status readout of frequency_vs_sweep waiting for background results
        self._meas_rows = {}
        self._sig = None
        self._closing = False
        self._last_measure = None
        self.warnings = []
        self._saved_state = None            # viewer state of the loaded setup (Restore Saved Plots), or None
        self.runner = TaskRunner(self)
        self.runner.busy.connect(self._busy)
        self._build()
        self._state_timer = QtCore.QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.setInterval(400)
        self._state_timer.timeout.connect(self.stateChanged.emit)
        self._auto = QtCore.QTimer(self)
        self._auto.setInterval(2000)
        self._auto.timeout.connect(self._poll)
        style.subscribe(self.restyle)
        self.restyle()

    # ================================================================== UI construction
    def _build(self):
        central = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        lay.addWidget(self.tabs, 1)
        self.measures_view = MeasuresView(self)
        self.tabs.addTab(self.measures_view, "Measures")
        self._no_close(self.measures_view)
        lay.addWidget(self._build_calculator())
        self.setCentralWidget(central)

        self.browser = Browser(self)
        self.dock_browser = self._dock("Results", self.browser, E.LeftDockWidgetArea, "browser")
        self.runs = QtWidgets.QListWidget()
        self.runs.itemChanged.connect(self._run_toggled)
        self.dock_runs = self._dock("Runs", self.runs, E.LeftDockWidgetArea, "runs")
        self.table = TraceTable(self)
        self.dock_table = self._dock("Traces", self.table, E.BottomDockWidgetArea, "traces")
        self.measurements = MeasurementList(self)
        self.dock_meas = self._dock("Measurements", self.measurements, E.BottomDockWidgetArea, "measurements")
        self.splitDockWidget(self.dock_table, self.dock_meas, E.Horizontal)
        self.splitDockWidget(self.dock_browser, self.dock_runs, E.Vertical)
        self.resizeDocks([self.dock_browser], [300], E.Horizontal)
        self.resizeDocks([self.dock_table, self.dock_meas], [900, 450], E.Horizontal)
        self.resizeDocks([self.dock_table], [250], E.Vertical)
        self.resizeDocks([self.dock_browser, self.dock_runs], [620, 140], E.Vertical)

        sb = self.statusBar()
        self.status_label = QtWidgets.QLabel("")
        sb.addWidget(self.status_label, 1)
        self.busy_label = QtWidgets.QLabel("")
        self.busy_label.setObjectName("busy")
        self.busy_bar = QtWidgets.QProgressBar()
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setFixedWidth(90)
        self.busy_cancel = QtWidgets.QToolButton()
        self.busy_cancel.setText("Cancel")
        self.busy_cancel.clicked.connect(self.runner.cancel_all)
        for w in (self.busy_label, self.busy_bar, self.busy_cancel):
            sb.addPermanentWidget(w)
            w.hide()
        self.mouse_label = QtWidgets.QLabel("")
        sb.addPermanentWidget(self.mouse_label)
        self._build_actions()
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._tab_changed)

    def _no_close(self, w):
        b = self.tabs.tabBar().tabButton(self.tabs.indexOf(w), E.TabRightSide)
        if b is not None:
            b.resize(0, 0)
            b.hide()

    def _dock(self, title, widget, area, key):
        d = QtWidgets.QDockWidget(title, self)
        d.setObjectName("dock_" + key)
        d.setWidget(widget)
        self.addDockWidget(area, d)
        d._panel_key = key
        self._watch_panel(d)
        return d

    def _watch_panel(self, d):
        d.visibilityChanged.connect(lambda vis, k=d._panel_key, me=self: me._panel_changed_safe(k, vis))

    def _panel_changed_safe(self, key, vis):
        try:
            self._panel_changed(key, vis)
        except RuntimeError:            # the window is being deleted
            pass

    def _panel_changed(self, key, vis):
        if self._closing or not self.isVisible():
            return
        self.session.panels[key] = bool(vis)
        self._changed()

    def _build_calculator(self):
        w = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(w)
        row.setContentsMargins(6, 4, 6, 4)
        fx = QtWidgets.QToolButton()
        fx.setText("ƒx")
        fx.setToolTip("Insert a function")
        fx.setPopupMode(E.InstantPopup)
        fx.setMenu(self._function_menu())
        row.addWidget(fx)
        self.calc = QtWidgets.QLineEdit()
        self.calc.setObjectName("calc")
        self.calc.setPlaceholderText("Calculator: e.g. db20(v(out)/v(in)), bw(v(out)), risetime(v(out)) — Enter evaluates "
                                     "on the analysis of the active graph")
        self.calc.returnPressed.connect(self.evaluate_calc)
        self.calc.installEventFilter(self)
        self._completer_model = QtCore.QStringListModel()
        comp = QtWidgets.QCompleter(self._completer_model, self.calc)
        comp.setCaseSensitivity(E.CaseInsensitive)
        comp.setCompletionMode(E.PopupCompletion)
        self.calc.setCompleter(comp)
        row.addWidget(self.calc, 1)
        ev = QtWidgets.QPushButton("Evaluate")
        ev.clicked.connect(self.evaluate_calc)
        row.addWidget(ev)
        self.overlay_box = QtWidgets.QCheckBox("Overlay")
        self.overlay_box.setToolTip("New traces join the active strip instead of a new strip")
        self.overlay_box.toggled.connect(self._overlay)
        row.addWidget(self.overlay_box)
        self.calc_msg = QtWidgets.QLabel("")
        self.calc_msg.setObjectName("calcOk")
        self.calc_msg.setMaximumWidth(520)
        self.calc_msg.setSizePolicy(E.Ignored, E.Preferred)
        row.addWidget(self.calc_msg)
        self.btn_vs_sweep = QtWidgets.QPushButton("Plot vs Sweep")
        self.btn_vs_sweep.setProperty("secondary", True)
        self.btn_vs_sweep.clicked.connect(lambda: self._last_measure is not None and self.plot_vs_sweep(self._last_measure))
        self.btn_hist = QtWidgets.QPushButton("Histogram")
        self.btn_hist.setProperty("secondary", True)
        self.btn_hist.clicked.connect(lambda: self._last_measure is not None and self.histogram_of(self._last_measure))
        for b in (self.btn_vs_sweep, self.btn_hist):
            b.hide()
            row.addWidget(b)
        self._hist_pos = None
        return w

    def _function_menu(self):
        menu = QtWidgets.QMenu(self)
        subs = dict((g, menu.addMenu(g)) for g in GROUPS)
        for name, info in FUNCTIONS.items():
            if info.alias_of is not None:
                continue
            a = subs[info.group].addAction(info.signature)
            a.setToolTip("%s\n%s" % (info.signature, info.doc))
            a.setStatusTip(info.doc)
            a.hovered.connect(lambda info=info: self.status("%s — %s" % (info.signature, info.doc)))
            a.triggered.connect(lambda _=False, n=name: self._insert_function(n))
        for m in subs.values():
            m.setToolTipsVisible(True)
        return menu

    def _insert_function(self, name):
        t = self.calc.text()
        sel = t[self.calc.selectionStart():self.calc.selectionStart() + len(self.calc.selectedText())] \
            if self.calc.hasSelectedText() else ""
        txt = "%s(%s)" % (name, sel)
        if sel:
            s0 = self.calc.selectionStart()
            self.calc.setText(t[:s0] + txt + t[s0 + len(sel):])
        else:
            self.calc.insert(txt)
            if not sel:
                self.calc.cursorBackward(False, 1)
        self.calc.setFocus()

    def _act(self, menu, text, slot, key=None, checkable=False, checked=False, tip=None):
        a = style.QAction(text, self)
        if key:
            a.setShortcut(QtGui.QKeySequence(key))
            a.setShortcutContext(E.WindowShortcut)
        if checkable:
            a.setCheckable(True)
            a.setChecked(checked)
            a.toggled.connect(slot)
        else:
            a.triggered.connect(lambda _=False: slot())
        if tip:
            a.setToolTip(tip)
            a.setStatusTip(tip)
        menu.addAction(a)
        self.addAction(a)
        return a

    def _build_actions(self):
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self._act(f, "Open File…", self._open_file, "Ctrl+O")
        self._act(f, "Open Directory…", self._open_dir, "Ctrl+Shift+O")
        self._act(f, "Reload", self.reload, "F5")
        self.a_auto = self._act(f, "Auto-reload (every 2 s while files change)", self.set_auto_reload, checkable=True)
        f.addSeparator()
        self._act(f, "Export CSV…", self.export_csv)
        self._act(f, "Save PNG…", lambda: self.save_image("png"))
        self._act(f, "Save SVG…", lambda: self.save_image("svg"))
        self._act(f, "Copy Image", self.copy_image, "Ctrl+Shift+C")
        f.addSeparator()
        self._act(f, "Save Session…", self.save_session, "Ctrl+S")
        self._act(f, "Load Session…", self.load_session)
        self.a_restore_saved = self._act(f, "Restore Saved Plots", self.restore_saved_plots)
        self._update_restore_action()
        f.addSeparator()
        self._act(f, "Close Window", self.close, "Ctrl+W")

        g = mb.addMenu("&Graph")
        self._act(g, "Fit", lambda: self._gv("fit"), "F")
        self._act(g, "Fit Y (Active Strip)", lambda: self._gv_active("fit_y"))
        self._act(g, "Zoom In", lambda: self._gv_zoom(0.5), "+")
        self._act(g, "Zoom In", lambda: self._gv_zoom(0.5), "=")
        self._act(g, "Zoom Out", lambda: self._gv_zoom(2.0), "-")
        self._act(g, "Zoom to Cursors A–B", lambda: self._gv("zoom_to_cursors"), "Z")
        self._act(g, "Previous Zoom", lambda: self._gv("prev_zoom"), "Shift+F")
        self._act(g, "Previous Zoom", lambda: self._gv("prev_zoom"), "[")
        self._act(g, "Next Zoom", lambda: self._gv("next_zoom"), "]")
        g.addSeparator()
        self._act(g, "Log X", self.toggle_logx, "X")
        self._act(g, "Log Y (Active Strip)", self.toggle_logy, "Y")
        self._act(g, "Grid", self.toggle_grid, "G")
        self._act(g, "Sample Points", self.toggle_points, "P")
        g.addSeparator()
        self._act(g, "Cursor A at the Mouse", lambda: self._cursor("A"), "A")
        self._act(g, "Cursor B at the Mouse", lambda: self._cursor("B"), "B")
        self._act(g, "Clear Cursors", self.clear_cursors, "Esc")
        self.a_snap = self._act(g, "Snap Cursors to Samples of the Selected Trace", self._snap, checkable=True)
        g.addSeparator()
        self._act(g, "Merge All Strips", self.merge_all)
        self._act(g, "One Strip per Trace", self.split_all)

        self.trace_menu_bar = mb.addMenu("&Trace")
        self.trace_menu_bar.aboutToShow.connect(self._fill_trace_menu)
        self._act(self.trace_menu_bar, "Delete Trace", self.delete_selected, "Del")

        t = mb.addMenu("T&ools")
        self._act(t, "Spectrum of the Selected Trace…", lambda: self.spectrum_dialog(self.selected))
        self._act(t, "Eye Diagram of the Selected Trace…", lambda: self.eye_dialog(self.selected))
        self._act(t, "S-Parameter Overview", self.sparam_overview_any)
        self._act(t, "Integrated Jitter Between Cursors…", lambda: self.jitter_dialog())
        t.addSeparator()
        self._act(t, "LNA Noise Summary", lambda: self.lna_summary(),
                  tip="NFmin, NF, S21 and G_AS of a .LIN noise table against the sweep variable, with the minimum")
        self._act(t, "Noise Circles on Smith Chart…", lambda: self.noise_circles_dialog())

        v = mb.addMenu("&View")
        for d in (self.dock_browser, self.dock_runs, self.dock_table, self.dock_meas):
            a = d.toggleViewAction()
            v.addAction(a)
        self.dock_table.toggleViewAction().setShortcut(QtGui.QKeySequence("T"))
        v.addSeparator()
        self._act(v, "Toggle Light/Dark Theme", self.toggle_theme, "Ctrl+Shift+L")

        tb = self.addToolBar("Graph")
        tb.setObjectName("toolbar")
        tb.setMovable(False)
        for txt, fn, tip in (("Fit", lambda: self._gv("fit"), "Show all data (F)"),
                             ("−", lambda: self._gv_zoom(2.0), "Zoom out (-)"),
                             ("+", lambda: self._gv_zoom(0.5), "Zoom in (+)"),
                             ("A–B", lambda: self._gv("zoom_to_cursors"), "Zoom to cursors A–B (Z)"),
                             ("◀", lambda: self._gv("prev_zoom"), "Previous zoom (Shift+F)"),
                             ("▶", lambda: self._gv("next_zoom"), "Next zoom (])"),
                             ("A", lambda: self._cursor("A", toggle=True), "Cursor A (a at the mouse)"),
                             ("B", lambda: self._cursor("B", toggle=True), "Cursor B (b at the mouse)"),
                             ("✕ cursors", self.clear_cursors, "Clear cursors (Esc)"),
                             ("log X", self.toggle_logx, "Logarithmic x axis (X)"),
                             ("log Y", self.toggle_logy, "Logarithmic y axis of the active strip (Y)"),
                             ("Grid", self.toggle_grid, "Grid (G)"),
                             ("Points", self.toggle_points, "Sample points (P)"),
                             ("Reload", self.reload, "Re-read all results (F5)"),
                             ("CSV", self.export_csv, "Export the visible traces as CSV"),
                             ("PNG", lambda: self.save_image("png"), "Save the graph as PNG (2×)")):
            a = tb.addAction(txt)
            a.setToolTip(tip)
            a.triggered.connect(lambda _=False, fn=fn: fn())
        self.a_auto_tb = tb.addAction("Auto-reload")
        self.a_auto_tb.setCheckable(True)
        self.a_auto_tb.setToolTip("Reload every 2 s while a result file changes (watch a running simulation)")
        self.a_auto_tb.toggled.connect(self.a_auto.setChecked)
        self.a_auto.toggled.connect(self.a_auto_tb.setChecked)

    # ================================================================== theme
    def restyle(self):
        if self._closing:
            return
        self.setStyleSheet(style.viewer_qss())
        for v in self.views.values():
            if hasattr(v, "restyle"):
                v.restyle()
        if self.ctx.datasets:
            self.browser.set_data(self.ctx)
        self._refresh_runs()
        self.table.set_graph(self.current_view() if isinstance(self.current_view(), GraphView) else None)

    def toggle_theme(self):
        style.toggle(QtWidgets.QApplication.instance())

    # ================================================================== public API
    def open_paths(self, paths):
        """Open waveform/measure/Touchstone files, run directories or output directories (added to the sources)."""
        known = set(s.path for s in self.sources)
        for p in paths:
            s = Source.from_path(str(p))
            if s.path not in known:
                self.sources.append(s)
                known.add(s.path)
        self._load()

    def set_output(self, output_dir, stem):
        """Show every run of one netlist (all run sub-directories of output_dir)."""
        self.sources = [Source("output", output_dir, stem)]
        self._load()

    def open_datasets(self, datasets, label="memory"):
        """In-memory datasets (tests, demos)."""
        self.sources.append(Source("memory", label=label, datasets=list(datasets)))
        self._load()

    def open_demo(self, version=0, mc=True):
        from . import demo
        s = Source("demo", label="demo", factory=lambda v: demo.demo_datasets(v, mc=mc))
        s.version = version
        self.sources.append(s)
        self._load()
        return s

    def reload(self):
        """Re-read every source and redraw the same plots (traces re-bound by run, analysis and signal)."""
        self._load(reload=True)

    def state(self):
        for v in self.views.values():
            if isinstance(v, GraphView):
                v._store_view()
        d = self.session.state()
        d["panels"] = dict(self.session.panels)
        return d

    def restore_state(self, d):
        """Tolerant restore: traces whose data are missing stay listed as pending until a reload brings them."""
        self.session = Session.from_state(d)
        self.session.note_runs(self.ctx.labels())
        self._cache.clear()
        self._env.clear()
        self._spec.clear()
        self._eye.clear()
        self.overlay_box.setChecked(self.session.overlay)
        self.a_snap.setChecked(self.session.snap)
        for key, dock in (("browser", self.dock_browser), ("runs", self.dock_runs), ("traces", self.dock_table),
                          ("measurements", self.dock_meas)):
            dock.setVisible(self.session.panels.get(key, True))
        self._rebuild_tabs()
        self._refresh_runs()
        self.refresh_measurements()
        self.measures_view.refresh()
        self._changed()

    def set_saved_state(self, d):
        """The viewer state of the loaded setup (a Session.state() dict), offered by File > Restore Saved Plots; the
        action is enabled only when the state holds plots (model.state_has_plots). None or {}: nothing to restore."""
        self._saved_state = copy.deepcopy(d) if state_has_plots(d) else None
        self._update_restore_action()

    def _update_restore_action(self):
        a = getattr(self, "a_restore_saved", None)
        if a is None:
            return
        a.setEnabled(self._saved_state is not None)
        tip = ("Show the graphs, traces, cursors and measurements stored in the setup file when the setup was loaded "
               "(they replace the current plots)" if self._saved_state is not None else
               "No saved plots: the setup window has not loaded a setup with plots (Load Saved Setup), or the viewer "
               "runs alone")
        a.setToolTip(tip)
        a.setStatusTip(tip)

    def restore_saved_plots(self):
        """Apply the saved viewer state (set_saved_state), keeping the current spec limits; False when there is none."""
        if self._saved_state is None:
            self.status("No saved plots to restore.")
            return False
        d = copy.deepcopy(self._saved_state)
        d["specs"] = copy.deepcopy(self.session.specs)       # the limits of the current setup, not the stored ones
        self.restore_state(d)
        self.status("Saved plots restored: %d graph(s)." % len(self.session.graphs))
        return True

    def set_specs(self, specs):
        """Spec limits {measure: (lo, hi, unit)} (lo/hi None for an open side)."""
        self.session.specs = {}
        for k, v in (specs or {}).items():
            v = list(v) + [None, None, ""]
            self.session.specs[str(k)] = [v[0], v[1], v[2] or ""]
        self.measures_view.refresh()
        for v in self.views.values():
            if isinstance(v, HistogramView):
                v.render()
        self._changed()

    # ================================================================== loading
    def _load(self, reload=False):
        if self._closing:
            return
        big = sum(s.total_size() for s in self.sources) > BIG_FILE
        if big:
            srcs = list(self.sources)
            self.runner.submit(lambda cancel: [s.load(cancel) for s in srcs],
                               lambda res: self._loaded(res, reload), self._load_failed, "loading results")
        else:
            self._loaded([s.load() for s in self.sources], reload)

    def _load_failed(self, msg):
        self.status("Loading failed: %s" % msg, error=True)

    def _loaded(self, results, reload=False):
        if self._closing:
            return
        datasets, warns, runset = [], [], None
        for r in results:
            datasets += r.datasets
            warns += r.warnings
            runset = r.runset or runset
        old_x = {}
        for gid, v in self.views.items():
            if isinstance(v, GraphView):
                old_x[gid] = v.view_x()
        self.ctx.set(datasets)
        self.runset = runset
        self.warnings = warns
        self.session.note_runs(self.ctx.labels())
        self._cache.clear()
        self._env.clear()
        self._spec.clear()
        self._eye.clear()
        self.browser.set_data(self.ctx)
        self._update_completer()
        self._refresh_runs()
        self.measures_view.refresh()
        self.refresh_measurements()
        if not self.views or not reload:
            self._rebuild_tabs()
        else:
            for gid, v in list(self.views.items()):
                if isinstance(v, GraphView):
                    v.render()
                    self._keep_or_fit(v, old_x.get(gid))
                elif hasattr(v, "render"):
                    v.render()
                elif isinstance(v, TextView):
                    v.load()
        self._sync_table()
        self._sig = files_signature(self.sources)
        n = len(datasets)
        msg = "%d run%s loaded" % (n, "" if n == 1 else "s")
        if warns:
            msg += " · %d warning%s (hover a run in the results tree)" % (len(warns), "" if len(warns) == 1 else "s")
        self.status(msg)
        self.setWindowTitle("HSPICETool waveform viewer — %s" % (", ".join(self.ctx.labels()[:4]) +
                                                                (" …" if n > 4 else "") if n else "no data"))

    def _keep_or_fit(self, v, old):
        """After a reload: keep the x window when it still overlaps the data, else fit."""
        if not v.strips:
            return
        bx, _ = v.data_bounds()
        if bx is None:
            return
        if old is not None:
            a, b = v.vx(old[0]), v.vx(old[1])
            if a is not None and b is not None and a < bx[1] and b > bx[0]:
                return
        v.fit(push=True)

    def set_auto_reload(self, on):
        if on:
            self._sig = files_signature(self.sources)
            self._auto.start()
        else:
            self._auto.stop()

    def _poll(self):
        if self.runner.tasks:
            return
        sig = files_signature(self.sources)
        if sig != self._sig:
            self.reload()

    def _busy(self, label):
        on = bool(label)
        self.busy_label.setText(label + "…" if on else "")
        for w in (self.busy_label, self.busy_bar, self.busy_cancel):
            w.setVisible(on)

    # ================================================================== results of traces
    def _result_key(self, graph, t):
        p = graph.params if graph.kind in ("spectrum", "eye") else {}
        return (self.ctx.generation, t.kind, t.dataset, t.analysis, t.source, t.x_source, t.mode,
                tuple(t.members) if t.members is not None else None, tuple(t.runs or ()),
                json.dumps(t.opts, sort_keys=True), graph.kind, json.dumps(p, sort_keys=True, default=str))

    def result(self, graph, t):
        """TraceResult of trace t in graph (cached; heavy work goes to the thread pool)."""
        key = self._result_key(graph, t)
        ck = (graph.id, t.id)
        hit = self._cache.get(ck)
        if hit is not None and hit[0] == key:
            return hit[1]
        if self._heavy(graph, t):
            pend = C.TraceResult("pending", "loading in the background…")
            self._cache[ck] = (key, pend)
            if ck not in self._pending:
                self._pending.add(ck)
                self.runner.submit(lambda cancel: self._compute(graph, t),
                                   lambda res, ck=ck, key=key, g=graph: self._bg_result(ck, key, res, g),
                                   lambda msg, ck=ck: self._bg_failed(ck, msg), "computing %s" % t.label)
            return pend
        res = self._compute(graph, t)
        self._cache[ck] = (key, res)
        self._fix_slots(t, res)
        return res

    def _bg_result(self, ck, key, res, graph):
        self._pending.discard(ck)
        self._cache[ck] = (key, res)
        t = self.session.locate(ck[1])[2]
        if t is not None:
            self._fix_slots(t, res)
        v = self.views.get(graph.id)
        if v is not None:
            v.render(fit_new=True) if isinstance(v, GraphView) else v.render()
            if isinstance(v, GraphView) and v.graph.xrange is None:
                v.fit()
        self._sync_table()
        self._frequency_arrived(ck)

    def _bg_failed(self, ck, msg):
        self._pending.discard(ck)
        self._frequency_arrived(ck, msg)

    def _heavy(self, graph, t):
        """True when the data must come from a large file not yet in memory, or the FFT is large."""
        tab = self.ctx.table(t.dataset, t.analysis)
        if tab is None:
            return False
        if graph.kind == "spectrum":
            n = int(graph.params.get("n") or 0)
            if n > FFT_BACKGROUND:
                return True
        info = getattr(tab, "info", None)
        path = info.get("path") if isinstance(info, dict) else None
        if not path:
            return False
        blocks = getattr(tab, "_blocks", [])
        loaded = all(getattr(b, "_x", None) is not None for b in blocks)
        try:
            big = os.path.getsize(path) > BIG_FILE
        except OSError:
            big = False
        return big and not loaded

    def _fix_slots(self, t, res):
        if res.ok and not t.run_color and self.session.locate(t.id)[0] is not None:
            n = len(res.curves)
            self.session.set_slot_count(t, n if 1 < n <= MAX_FAMILY_TRACES else 1)

    def _compute(self, graph, t):
        res = C.evaluate_trace(t, self.ctx)
        if not res.ok or graph.kind not in ("spectrum", "eye"):
            return res
        p = graph.params
        c = res.curves[0]
        try:
            if graph.kind == "spectrum":
                info = C.spectrum(c.wave, int(p.get("n") or 0), p.get("window", "hann"), p.get("x1"), p.get("x2"),
                                  p.get("scale", "dBV"))
                self._spec[(graph.id, t.id)] = info
                w = Waveform(info["f"], info["y"], name="spectrum(%s)" % t.label, unit=info["yunit"],
                             xname="frequency", xunit="Hz")
                return C.TraceResult("ok", "", [C.Curve(t.dataset, None, "", w, w)])
            period = float(p["period"])
            x, y = c.x, c.y
            tt, vv, nseg = C.eye_fold(x, y, period, float(p.get("offset") or 0.0), int(p.get("nui") or 1))
            m = C.eye_metrics(x, y, period, float(p.get("offset") or 0.0), p.get("threshold"))
            self._eye[(graph.id, t.id)] = {"metrics": m, "segments": nseg, "period": period, "unit": c.unit}
            w = Waveform(tt, vv, name=t.label, unit=c.unit, xname="time", xunit="s")
            return C.TraceResult("ok", "", [C.Curve(t.dataset, None, "", w, w)])
        except (WaveError, ValueError, KeyError) as e:
            return C.TraceResult("error", str(e))

    def spectrum_info(self, graph, t):
        self.result(graph, t)
        return self._spec.get((graph.id, t.id))

    def eye_info(self, graph, t):
        self.result(graph, t)
        return self._eye.get((graph.id, t.id))

    def envelope(self, graph, t):
        key = (graph.id, t.id, self.ctx.generation, tuple(t.members) if t.members is not None else None, graph.logx)
        if key in self._env:
            return self._env[key]
        res = self.result(graph, t)
        if not res.ok:
            return None
        npts = sum(c.x.size for c in res.curves)
        if npts > ENVELOPE_BACKGROUND:
            self._env[key] = None
            curves, logx = res.curves, graph.logx
            self.runner.submit(lambda cancel: C.envelope(curves, logx=logx),
                               lambda env, key=key, g=graph: self._env_done(key, env, g), None, "family statistics")
            return None
        env = C.envelope(res.curves, logx=graph.logx)
        self._env[key] = env
        return env

    def _env_done(self, key, env, graph):
        self._env[key] = env
        v = self.views.get(graph.id)
        if isinstance(v, GraphView):
            for sw in v.strips:
                sw.sigs = {}
            v.render()

    def histogram_values(self, graph):
        p = graph.params
        if p.get("source") == "scalar":
            ds = self.ctx.get(p.get("dataset"))
            if ds is None:
                return None
            v = ds.scalars.get(p.get("name"))
            if v is None:
                return None
            arr = np.asarray(v if isinstance(v, (list, tuple, np.ndarray)) else [v], dtype=float)
            spec = self.session.specs.get(p.get("name"), [None, None, ""])
            return arr, "%s · %s" % (p.get("name"), p.get("dataset")), spec[2] or getattr(v, "unit", ""), spec[0], spec[1]
        if p.get("source") == "measurement":
            rows = C.evaluate_measure(p["expr"], self.ctx, p["analysis"], p.get("runs") or self.ctx.runs_with(p["analysis"]))
            vals = [r.value if r.ok else np.nan for r in rows]
            unit = p.get("unit") or next((r.unit for r in rows if r.ok), "")
            spec = self.session.specs.get(p["expr"], [None, None, ""])
            return np.asarray(vals, dtype=float), p["expr"], unit, spec[0], spec[1]
        return None

    # ================================================================== tabs and views
    def _make_view(self, g):
        if g.kind == "spectrum":
            return SpectrumGraphView(self, g)
        if g.kind == "eye":
            return EyeGraphView(self, g)
        if g.kind == "smith":
            return SmithView(self, g)
        if g.kind == "polar":
            return PolarView(self, g)
        if g.kind == "histogram":
            return HistogramView(self, g)
        return GraphView(self, g)

    def _tab_title(self, g):
        n = len(g.traces())
        return "%s (%d)" % (g.title, n) if n and g.kind not in ("histogram",) else g.title

    def _rebuild_tabs(self):
        cur = self.session.active_graph
        self.tabs.blockSignals(True)
        for gid, v in list(self.views.items()):
            i = self.tabs.indexOf(v)
            if i >= 0:
                self.tabs.removeTab(i)
            v.setParent(None)
            v.deleteLater()
        self.views = {}
        for g in self.session.graphs:
            v = self._make_view(g)
            self.views[g.id] = v
            self.tabs.insertTab(self.tabs.count() - 1, v, self._tab_title(g))
        self.tabs.blockSignals(False)
        if self.session.graphs:
            self.tabs.setCurrentIndex(min(cur, len(self.session.graphs) - 1))
        self._sync_table()

    def _show_graph(self, g, structure=True, fit=False):
        """Create or update the view of graph g, make it current."""
        v = self.views.get(g.id)
        if v is None:
            v = self._make_view(g)
            self.views[g.id] = v
            self.tabs.insertTab(self.tabs.count() - 1, v, self._tab_title(g))
        else:
            if structure and isinstance(v, GraphView):
                v.rebuild()
            else:
                v.render()
            self.tabs.setTabText(self.tabs.indexOf(v), self._tab_title(g))
        self.tabs.setCurrentWidget(v)
        self.session.active_graph = self.session.graphs.index(g)
        if fit and isinstance(v, GraphView):
            v.fit()
        self._sync_table()
        self._changed()
        return v

    def current_view(self):
        return self.tabs.currentWidget()

    def current_graph(self):
        v = self.current_view()
        return getattr(v, "graph", None)

    def _tab_changed(self, i):
        g = self.current_graph()
        if g is not None and g in self.session.graphs:
            self.session.active_graph = self.session.graphs.index(g)
        self._sync_table()
        self._update_completer()
        self._changed()

    def _close_tab(self, i):
        w = self.tabs.widget(i)
        if w is self.measures_view:
            return
        g = getattr(w, "graph", None)
        if isinstance(w, TextView):
            self.tabs.removeTab(i)
            w.deleteLater()
            return
        if g is not None:
            self.session.remove_graph(g.id)
            self.views.pop(g.id, None)
            for k in [k for k in self._cache if k[0] == g.id]:
                del self._cache[k]
        self.tabs.removeTab(i)
        w.deleteLater()
        self._sync_table()
        self._changed()

    def _sync_table(self):
        v = self.current_view()
        self.table.set_graph(v if isinstance(v, GraphView) else None)
        g = self.current_graph()
        if g is not None and g.id in self.views:
            i = self.tabs.indexOf(self.views[g.id])
            if i >= 0:
                self.tabs.setTabText(i, self._tab_title(g))

    def _changed(self):
        if not self._closing:
            self._state_timer.start()

    # ================================================================== graph creation
    def _xkey(self, table):
        base = analysis_base(table.analysis)
        if base in PN_KINDS:
            return "offset frequency"
        if C.is_time_axis(table.xname, table.xunit):
            return "time"
        if C.is_freq_axis_name(table.xname, table.xunit):
            return "frequency"
        return table.xname.lower()

    def _logx_default(self, table):
        base = analysis_base(table.analysis)
        if base in LOGX_KINDS:
            return True
        if base in STEM_KINDS or not C.is_freq_axis_name(table.xname, table.xunit):
            return False
        try:
            x = table.x(0)
        except Exception:
            return False
        pos = x[np.isfinite(x)]
        return bool(pos.size and pos.min() > 0 and pos.max() / pos.min() > 100.0)

    def _graph_title(self, dataset, analysis):
        """graph_title, and for a derived table (compute.derived_table) '<analysis> vs <sweep>' or
        '<analysis> at <x> vs <sweep>'."""
        base, sep, spec = str(analysis).partition("@")
        if not sep:
            return graph_title(analysis)
        tab = self.ctx.table(dataset, analysis)
        sweep = tab.xname if tab is not None else "sweep"
        if spec.startswith("at="):
            src = self.ctx.table(dataset, base)
            return "%s at %s vs %s" % (graph_title(base), eng(float(spec[3:]), src.xunit if src is not None else "",
                                                              5), sweep)
        return "%s vs %s" % (graph_title(base), sweep)

    def _effective_analysis(self, dataset, analysis):
        """A swept table with one x point per member is plotted against its sweep variable ('<analysis>@points')."""
        if "@" in str(analysis):
            return analysis
        tab = self.ctx.table(dataset, analysis)
        if tab is not None and C.single_point_members(tab):
            return analysis + "@points"
        return analysis

    def graph_for(self, dataset, analysis):
        """The sweep graph of an analysis (created on first use)."""
        title = self._graph_title(dataset, analysis)
        g = self.session.find_graph("sweep", analysis=analysis, title=title)
        if g is not None:
            return g
        tab = self.ctx.table(dataset, analysis)
        xkey = self._xkey(tab) if tab is not None else analysis
        logx = self._logx_default(tab) if tab is not None else analysis_base(analysis) in LOGX_KINDS
        params = {"stem": True} if analysis_base(analysis) in STEM_KINDS else {}
        return self.session.add_graph("sweep", analysis, title, xkey, logx, params)

    def _default_mode(self, analysis, name, dataset=None):
        tab = self.ctx.table(dataset, analysis) if dataset is not None else None
        if C.power_ratio(name, analysis, tab):
            return "db10"                    # .LIN NFMIN, NF, G_AS ... as power ratios: shown as 10·log10
        if analysis_base(analysis) in STEM_KINDS and name.lower().startswith("p("):
            return "dbm"
        return "db20"

    def _new_strip_logy(self, g, idx, t):
        """Noise strips start with a log y axis (not for dB quantities such as phnoise or nf)."""
        if idx < 0 or len(g.strips[idx].traces) != 1:
            return
        if analysis_base(g.analysis) in NOISE_KINDS:
            unit = C.infer_unit(t.source, "", t.analysis)
            tab = self.ctx.table(t.dataset, t.analysis)
            if tab is not None:
                st = tab.resolve(t.source)
                unit = C.infer_unit(t.source, tab.units.get(st, "") if st else "", t.analysis)
            if not C.is_db_unit(unit):
                g.strips[idx].logy = True

    def _where(self, where):
        if where == "default":
            return "active" if self.session.overlay else "new"
        return where

    def plot_signals(self, payload, where="default", run_color=False, members=None, mode=None):
        """Plot signals [{dataset, analysis, name}] in their analysis' graph; returns the traces."""
        out = []
        by_an = {}
        for p in payload:
            a = self._effective_analysis(p["dataset"], p["analysis"])
            by_an.setdefault(a, []).append(dict(p, analysis=a))
        g = None
        for analysis, items in by_an.items():
            g = self.graph_for(items[0]["dataset"], analysis)
            w = self._where(where)
            strip = None
            for p in items:
                t = Trace(dataset=p["dataset"], analysis=analysis, source=p["name"], kind="signal",
                          mode=mode or self._default_mode(analysis, p["name"], p["dataset"]), run_color=run_color,
                          members=members,
                          markers="@" in analysis)          # values against a sweep: one marker per member
                if strip is None:
                    strip = self.session.add_trace(g, t, w)
                    self._new_strip_logy(g, strip, t)
                else:
                    self.session.add_trace(g, t, strip)
                out.append(t)
            self.select_trace(out[-1].id, render=False)
            self._show_graph(g)
            note = self._f0_note(items[0]["dataset"], analysis)
            if note:
                self.status("%s · %s" % (graph_title(analysis), note))
        return out

    def _f0_note(self, dataset, analysis):
        """'f0 = 1 GHz · 87 harmonics' (compute.harmonic_summary; the first tooltip line when the short text is empty,
        e.g. 'f0 per member: …') of a harmonic table, '' otherwise; for a swept one the frequency-vs-sweep action is
        named ('… · Plot Frequency vs vcont… in the context menu', compute.frequency_action_text)."""
        try:
            tab = self.ctx.table(dataset, analysis)
            s = C.harmonic_summary(tab, load=True)
            action = C.frequency_action_text(tab)
        except Exception:                     # the note is informative only
            return ""
        if s is None:
            return ""
        note = s[0] or s[1].split("\n")[0]
        return "%s · %s in the context menu" % (note, action) if action else note

    def drop_signals(self, gview, where, payload):
        try:
            items = json.loads(payload)
        except ValueError:
            return
        if not items:
            return
        g = gview.graph
        if g.kind in ("sweep",) and all(p["analysis"] == g.analysis for p in items):
            strip = None if where == "new" else where
            for p in items:
                t = Trace(dataset=p["dataset"], analysis=p["analysis"], source=p["name"],
                          mode=self._default_mode(p["analysis"], p["name"], p["dataset"]))
                idx = self.session.add_trace(g, t, "new" if strip is None else strip)
                if strip is None:
                    self._new_strip_logy(g, idx, t)
                    strip = idx
            self._show_graph(g)
        elif g.kind in ("smith", "polar"):
            for p in items:
                self.session.add_trace(g, Trace(dataset=p["dataset"], analysis=p["analysis"], source=p["name"]), 0
                                       if g.strips else "new")
            self._show_graph(g)
        else:
            self.plot_signals(items, "new")

    def plot_for_all_runs(self, payload):
        out = []
        for p in payload:
            p = dict(p, analysis=self._effective_analysis(p["dataset"], p["analysis"]))
            runs = [lb for lb in self.ctx.labels() if self.ctx.table(lb, p["analysis"]) is not None
                    and self.ctx.table(lb, p["analysis"]).has(p["name"])]
            if not runs:
                continue
            g = self.graph_for(runs[0], p["analysis"])
            group = self.session.new_id("grp")
            strip = None
            for lb in runs:
                t = Trace(dataset=lb, analysis=p["analysis"], source=p["name"], run_color=True, group=group,
                          mode=self._default_mode(p["analysis"], p["name"], lb))
                strip = self.session.add_trace(g, t, self._where("default") if strip is None else strip)
                out.append(t)
            self._show_graph(g)
        return out

    def family_members(self, trace_id):
        t = self.session.locate(trace_id)[2]
        if t is None:
            return
        tab = self.ctx.table(t.dataset, t.analysis)
        if tab is None or tab.n_members() < 2:
            self.status("%s is not swept" % t.label)
            return
        r = D.FamilyMembersDialog(self, tab, t).run()
        if r is not None:
            self.apply_members(trace_id, r["members"], r["envelope"])

    def apply_members(self, trace_id, members, envelope=False):
        g, _, t = self.session.locate(trace_id)
        if t is None:
            return
        t.members = members
        t.envelope = bool(envelope)
        self._show_graph(g, structure=False)

    def bode(self, p):
        g = self.graph_for(p["dataset"], p["analysis"])
        t1 = Trace(dataset=p["dataset"], analysis=p["analysis"], source=p["name"], mode="db20")
        t2 = Trace(dataset=p["dataset"], analysis=p["analysis"], source=p["name"], mode="phase")
        self.session.add_trace(g, t1, "new")
        self.session.add_trace(g, t2, "new")
        t2.slots = list(t1.slots)
        self.select_trace(t1.id, render=False)
        self._show_graph(g)
        return t1, t2

    def rf_plot(self, payload, kind):
        g = self.session.find_graph(kind) or self.session.add_graph(
            kind, payload[0]["analysis"], "Smith chart" if kind == "smith" else "Polar", "frequency")
        if self.ctx.table(payload[0]["dataset"], payload[0]["analysis"]) is not None:
            g.xkey = self._xkey(self.ctx.table(payload[0]["dataset"], payload[0]["analysis"]))
        for p in payload:
            self.session.add_trace(g, Trace(dataset=p["dataset"], analysis=p["analysis"], source=p["name"]),
                                   0 if g.strips else "new")
        self._show_graph(g)
        return g

    def sparam_overview(self, dataset, analysis):
        tab = self.ctx.table(dataset, analysis)
        if tab is None:
            return None
        names = [n for n in tab.names if n.lower().startswith("s")]
        g = self.graph_for(dataset, analysis)
        strip = None
        for n in names:
            t = Trace(dataset=dataset, analysis=analysis, source=n, mode="db20")
            strip = self.session.add_trace(g, t, "new" if strip is None else strip)
        self._show_graph(g)
        return g

    def sparam_overview_any(self):
        for lb in self.ctx.labels():
            for t in self.ctx.get(lb).tables:
                if analysis_base(t.analysis) in ("sparam", "lin") or any(n.lower() == "s11" for n in t.names):
                    return self.sparam_overview(lb, t.analysis)
        self.status("No S-parameter results are loaded.")

    def use_as_x(self, p):
        y, ok = QtWidgets.QInputDialog.getText(self, "X-Y graph", "y signal or expression against %s:"
                                               % display_name(p["name"]))
        if ok and y.strip():
            return self.xy_plot(p["dataset"], p["analysis"], y.strip(), C.expression_name(p["name"]))

    def xy_plot(self, dataset, analysis, y, x, runs=None):
        title = "X-Y · %s" % x
        g = self.session.find_graph("xy", analysis=analysis, title=title) or self.session.add_graph(
            "xy", analysis, title, "xy:" + x)
        strip = None
        for lb in (runs or [dataset]):
            t = Trace(dataset=lb, analysis=analysis, source=y, kind="expr", x_source=x, run_color=bool(runs))
            strip = self.session.add_trace(g, t, "new" if strip is None else strip)
        self._show_graph(g, fit=True)
        return g

    def plot_against(self, trace_id):
        t = self.session.locate(trace_id)[2]
        if t is None:
            return
        tab = self.ctx.table(t.dataset, t.analysis)
        names = [C.expression_name(n) for n in tab.names] if tab is not None else []
        r = D.PlotAgainstDialog(self, t.label, names).run()
        if r is None:
            return
        runs = [lb for lb in self.ctx.runs_with(t.analysis)] if r["all_runs"] else None
        return self.xy_plot(t.dataset, t.analysis, self._expr_source(t), r["x"], runs)

    @staticmethod
    def _expr_source(t):
        """The y expression of an X-Y curve made from trace t: a stored signal name in its expression form
        (compute.expression_name: `v(op` -> `v(op)`), an expression as typed."""
        return C.expression_name(t.source) if t.kind == "signal" else t.source

    # ---------------------------------------------------------------- spectrum, eye, histogram, HB, jitter
    def _base_trace(self, trace_id=None, payload=None):
        if trace_id is not None:
            t = self.session.locate(trace_id)[2]
            if t is not None:
                return Trace(dataset=t.dataset, analysis=t.analysis, source=t.source, kind=t.kind if t.kind in (
                    "signal", "expr") else "signal", members=[t.members[0]] if t.members else
                    ([0] if self._members(t) > 1 else None), mode=t.mode)
        if payload:
            p = payload[0]
            tab = self.ctx.table(p["dataset"], p["analysis"])
            return Trace(dataset=p["dataset"], analysis=p["analysis"], source=p["name"],
                         members=[0] if tab is not None and tab.n_members() > 1 else None)
        return None

    def _members(self, t):
        tab = self.ctx.table(t.dataset, t.analysis)
        return tab.n_members() if tab is not None else 0

    def _window_default(self, xkey):
        s = self.session
        a, b = s.cursor(xkey, "A"), s.cursor(xkey, "B")
        if a is not None and b is not None and a != b:
            return min(a, b), max(a, b)
        v = self.current_view()
        if isinstance(v, GraphView) and v.graph.xkey == xkey and v.strips:
            return tuple(v.view_x())
        return None, None

    def spectrum_dialog(self, trace_id=None, payload=None):
        bt = self._base_trace(trace_id, payload)
        if bt is None:
            self.status("Select a time-domain trace first.")
            return
        x1, x2 = self._window_default("time")
        r = D.SpectrumDialog(self, bt.label, x1, x2).run()
        if r is None:
            return
        return self.add_spectrum(bt, r)

    def add_spectrum(self, base, params):
        g = self.session.add_graph("spectrum", base.analysis, "Spectrum · %s" % base.label, "spectrum", False,
                                   dict(params))
        self.session.add_trace(g, base, "new")
        v = self._show_graph(g)
        v.fit()
        return g

    def eye_dialog(self, trace_id=None, payload=None):
        bt = self._base_trace(trace_id, payload)
        if bt is None:
            self.status("Select a transient trace first.")
            return

        def freq():
            res = C.evaluate_trace(bt, self.ctx)
            if not res.ok:
                raise WaveError(res.message)
            return float(FUNCTIONS["frequency"].fn(res.curves[0].wave))
        r = D.EyeDialog(self, bt.label, freq_fn=freq).run()
        if r is None:
            return
        return self.add_eye(bt, r)

    def add_eye(self, base, params):
        g = self.session.add_graph("eye", base.analysis, "Eye · %s" % base.label, "eye", False, dict(params))
        self.session.add_trace(g, base, "new")
        v = self._show_graph(g)
        v.fit()
        return g

    def histogram_scalar(self, dataset, name, scatter=False):
        g = self.session.add_graph("histogram", "", "Histogram · %s" % name, "hist",
                                   params={"source": "scalar", "dataset": dataset, "name": name, "scatter": scatter})
        return self._show_graph(g)

    def histogram_of(self, index):
        m = self.session.measurements[index]
        runs = [lb for lb in self.ctx.runs_with(m["analysis"]) if lb not in self.session.hidden_runs]
        g = self.session.add_graph("histogram", m["analysis"], "Histogram · %s" % (m.get("label") or m["expr"]), "hist",
                                   params={"source": "measurement", "expr": m["expr"], "analysis": m["analysis"],
                                           "runs": runs, "unit": m.get("unit")})
        return self._show_graph(g)

    def plot_vs_sweep(self, index):
        m = self.session.measurements[index]
        runs = [lb for lb in self.ctx.runs_with(m["analysis"]) if lb not in self.session.hidden_runs]
        if not runs:
            self.status("No run has %s results." % m["analysis"])
            return None
        tab = self.ctx.table(runs[0], m["analysis"])
        by_run = len(runs) > 1 or tab.n_members() < 2
        if by_run:
            xkey, title = "sweep:run", "%s vs run" % (m.get("label") or m["expr"])
            t = Trace(dataset=runs[0], analysis=m["analysis"], source=m["expr"], kind="measure", runs=runs)
        else:
            xkey = "sweep:%s" % (tab.sweep_name or "member")
            title = "%s vs %s" % (m.get("label") or m["expr"], tab.sweep_name or "member")
            t = Trace(dataset=runs[0], analysis=m["analysis"], source=m["expr"], kind="measure")
        g = self.session.add_graph("sweep", m["analysis"], title, xkey, False)
        t.markers = True
        self.session.add_trace(g, t, "new")
        v = self._show_graph(g)
        v.fit()
        return g

    def reconstruct(self, trace_id):
        """Real time waveform over two periods of the lowest non-zero frequency (compute.hb_reconstruct); HB kinds only
        (RECON_KINDS: the peak-phasor convention is verified for .hb0 only)."""
        t = self.session.locate(trace_id)[2]
        if t is None or not self._recon_ok(t.analysis):
            return None
        title = "HB time · %s" % t.shown_source
        g = self.session.find_graph("sweep", title=title) or self.session.add_graph("sweep", t.analysis, title, "time")
        nt = Trace(dataset=t.dataset, analysis=t.analysis, source=t.source, kind="recon", members=t.members,
                   opts={"periods": 2})
        self.session.add_trace(g, nt, "new")
        v = self._show_graph(g)
        v.fit()
        return g

    def harmonic_vs_sweep(self, trace_id=None, payload=None, index=None, mode=None):
        bt = self._base_trace(trace_id, payload)
        if bt is None:
            return None
        tab = self.ctx.table(bt.dataset, bt.analysis)
        if tab is None or tab.n_members() < 2:
            self.status("%s is not swept (.HB or .SN with a SWEEP)" % bt.shown_source)
            return None
        if index is None:
            r = D.HarmonicDialog(self, bt.shown_source, list(tab.x(0)), tab.sweep_name).run()
            if r is None:
                return None
            index, mode = r["index"], r["mode"]
        title = "%s harmonics vs %s" % (graph_title(bt.analysis), tab.sweep_name or "sweep")
        xkey = "sweep:%s" % (tab.sweep_name or "member")
        g = self.session.find_graph("sweep", title=title) or self.session.add_graph("sweep", bt.analysis, title, xkey)
        t = Trace(dataset=bt.dataset, analysis=bt.analysis, source=bt.source, kind="harmonic",
                  opts={"index": int(index)}, mode=mode or "db20", markers=True)
        self.session.add_trace(g, t, "active" if g.strips else "new")
        v = self._show_graph(g)
        v.fit()
        return g

    def frequency_vs_sweep(self, dataset, analysis, harmonic=None):
        """Frequency of harmonic k (1 = the fundamental f0, 2 = the second harmonic …) of a swept harmonic table
        against its sweep variable (compute.frequency_action_text says when it is offered): one 'hfreq' trace 'H<k>'
        per run in the graph 'Frequency vs <sweep>' of the table, all harmonics in one strip. harmonic None asks in a
        dialog (1 … the highest n0 of the table). Every visible run with the same analysis swept over the same
        variable gets a curve (run colour, line style per harmonic); the others are named in the status line. A
        harmonic already plotted for a run is not added again. Status line: lowest and highest frequency over the
        sweep with their sweep values (compute.frequency_readout). Returns the graph or None."""
        tab = self.ctx.table(dataset, analysis)
        if C.frequency_action_text(tab) is None:
            self.status("%s of %s: the frequency vs sweep needs swept harmonic results with the index column n0 "
                        "(.HBOSC, .SNOSC or .HB with a SWEEP)" % (analysis, dataset), error=True)
            return None
        top = C.highest_harmonic(tab, load=True)
        if top is None or top < 1:
            self.status("%s of %s: no harmonic above DC (highest n0 %s)" % (analysis, dataset, top), error=True)
            return None
        if harmonic is None:
            r = D.HarmonicFrequencyDialog(self, "%s · %s" % (graph_title(analysis), dataset), tab.sweep_name,
                                          top).run()
            if r is None:
                return None
            harmonic = r["harmonic"]
        k = int(harmonic)
        if not 1 <= k <= top:
            self.status("Harmonic %d is not available in %s of %s: choose 1 … %d (the highest harmonic index n0)"
                        % (k, analysis, dataset, top), error=True)
            return None
        sweep = tab.sweep_name or ""
        runs, skipped = [dataset], []
        for lb in self.ctx.labels():
            if lb == dataset or lb in self.session.hidden_runs:
                continue
            other = self.ctx.table(lb, analysis)
            if other is None:
                skipped.append("%s (no %s results)" % (lb, analysis))
            elif C.frequency_action_text(other) is None:
                skipped.append("%s (not swept, or no n0)" % lb)
            elif (other.sweep_name or "").strip().lower() != sweep.strip().lower():
                skipped.append("%s (swept over %s)" % (lb, other.sweep_name))
            else:
                runs.append(lb)
        multi = len(runs) > 1
        title = "Frequency vs %s" % (sweep or "sweep")
        g = self.session.find_graph("sweep", analysis=analysis, title=title) or self.session.add_graph(
            "sweep", analysis, title, "sweep:%s" % (sweep or "member"))
        traces = []
        for lb in runs:
            t = next((x for x in g.traces() if x.kind == "hfreq" and x.dataset == lb
                      and int(x.opts.get("harmonic", 0)) == k), None)
            if t is None:
                src = self.ctx.table(lb, analysis).resolve("n0") or "n0"
                t = Trace(dataset=lb, analysis=analysis, source=src, kind="hfreq", opts={"harmonic": k}, markers=True,
                          run_color=multi, dash=("solid", "dashed", "dotted")[(k - 1) % 3] if multi else "auto")
                self.session.add_trace(g, t, 0 if g.strips else "new")
            traces.append(t)
        self.select_trace(traces[0].id, render=False)
        v = self._show_graph(g)
        v.fit()
        w = {"graph": g.id, "ids": [t.id for t in traces], "k": k, "sweep": sweep, "unit": C.table_sweep_unit(tab),
             "multi": multi, "title": title, "skipped": skipped, "failed": {}}
        self._freq_wait = None
        self._frequency_status(w)
        return g

    def _frequency_status(self, w):
        """Status line of frequency_vs_sweep from the current results of its traces (w: graph id, trace ids, harmonic,
        sweep name and unit, multi, title, skipped runs, failed {trace id: message}): the min/max/range readout of
        the computed series (compute.frequency_readout), the runs still computed in the background, notes, skipped
        runs. While a result is pending, w is kept in self._freq_wait and the line is rewritten when it arrives."""
        g = self.session.graph(w["graph"])
        series, notes, pending = [], [], []
        for tid in w["ids"]:
            t = g.find(tid) if g is not None else None
            if t is None:
                continue
            if tid in w["failed"]:
                notes.append("%s: %s" % (t.dataset, w["failed"][tid]))
                continue
            res = self.result(g, t)
            if res.status == "pending":
                pending.append(t.dataset)
            elif res.ok:
                series.append((t.dataset, res.curves[0].x, res.curves[0].y))
            if res.message and res.status != "pending":
                notes.append(res.message)
        parts = [w["title"]]
        if series:
            parts.append(C.frequency_readout(w["k"], series, w["sweep"], w["unit"], multi=w["multi"]))
        if pending:
            parts.append("loading in the background: %s" % ", ".join(pending))
        parts += notes
        if w["skipped"]:
            parts.append("skipped: %s" % ", ".join(w["skipped"]))
        w["text"] = " · ".join(parts)
        self.status(w["text"])
        self._freq_wait = w if pending else None

    def _frequency_arrived(self, ck, error=None):
        """A background result of trace ck arrived (or failed with error): rewrite the frequency readout of
        frequency_vs_sweep if it waits for this trace and its line has not been replaced by another message."""
        w = self._freq_wait
        if w is None or ck[0] != w["graph"] or ck[1] not in w["ids"]:
            return
        if self.status_label.text() != w["text"]:
            self._freq_wait = None
            return
        if error is not None:
            w["failed"][ck[1]] = "computing failed: %s" % error
        self._frequency_status(w)

    def carrier_of(self, dataset):
        """Default carrier of the jitter dialog: a scalar named in CARRIER_KEYS, else the f0 column of the first
        harmonic table (HARMONIC_KINDS: the oscillation frequency of .HBOSC / .SNOSC; member 0 when swept)."""
        ds = self.ctx.get(dataset)
        if ds is None:
            return None
        low = dict((k.lower(), v) for k, v in ds.scalars.items())
        for k in CARRIER_KEYS:
            v = low.get(k)
            try:
                if v is not None and float(v) > 0:
                    return float(v)
            except (TypeError, ValueError):
                continue
        for tab in ds.tables:
            vals = C.harmonic_f0(tab, load=True) if analysis_base(tab.analysis) in HARMONIC_KINDS else None
            if vals and np.isfinite(vals[0]) and vals[0] > 0:
                return float(vals[0])
        return None

    def jitter_dialog(self, gview=None):
        gview = gview or self.current_view()
        if not isinstance(gview, GraphView) or analysis_base(gview.graph.analysis) not in PN_KINDS:
            self.status("Open a phase-noise graph (L(f) in dBc/Hz) first.")
            return None
        t = self.session.locate(self.selected)[2] if self.selected else None
        if t is None or gview.graph.find(t.id) is None:
            ts = gview.graph.traces()
            t = ts[0] if ts else None
        if t is None:
            return None
        a, b = self.session.cursor(gview.graph.xkey, "A"), self.session.cursor(gview.graph.xkey, "B")
        r = D.JitterDialog(self, self.carrier_of(t.dataset), min(a, b) if a is not None and b is not None else None,
                           max(a, b) if a is not None and b is not None else None).run()
        if r is None:
            return None
        return self.add_jitter(t, r["f0"], r["f1"], r["f2"])

    def add_jitter(self, t, f0, f1, f2):
        """Append the integrated RMS jitter of trace t (L(f) in dBc/Hz) over f1 … f2 to the measurements."""
        expr = C.jitter_expression(t.shown_source, f1, f2, f0)
        label = "jitter rms(%s, %s … %s)" % (t.shown_source, eng(f1, "Hz", 4), eng(f2, "Hz", 4))
        tip = "%s\nf0 = %s\n%s" % (C.JITTER_FORMULA, eng(f0, "Hz", 6), expr)
        idx = self.session.add_measurement(expr, t.analysis, label=label, tooltip=tip, unit="s")
        self.refresh_measurements(highlight=idx)
        self._changed()
        return idx

    # ---------------------------------------------------------------- two-port noise (.LIN noisecalc=1)
    def vs_sweep_at_dialog(self, p, x=None):
        """Plot a signal of a swept table against the sweep variable at one x (frequency) of every member."""
        tab = self.ctx.table(p["dataset"], p["analysis"])
        if tab is None:
            return None
        if x is None:
            a = self.session.cursor(self._xkey(tab), "A")
            default = a if a is not None else float(tab.x(0)[0])
            txt, ok = QtWidgets.QInputDialog.getText(self, "Plot vs sweep", "%s of %s at %s =" % (
                display_name(p["name"]), tab.sweep_name or "the sweep", tab.xname),
                text=eng(default, "", 6).replace(" ", ""))
            if not ok:
                return None
            try:
                x = parse_eng(txt.strip())
            except ValueError:
                self.status("Not a number: %s" % txt, error=True)
                return None
        return self.plot_signals([dict(p, analysis="%s@at=%r" % (p["analysis"], float(x)))], "new")

    def _lna_source(self, dataset=None, analysis=None):
        if dataset is not None and analysis is not None:
            return dataset, analysis
        t = self.session.locate(self.selected)[2] if self.selected else None
        if t is not None:
            base = t.analysis.partition("@")[0]
            tab = self.ctx.table(t.dataset, base)
            if tab is not None and "nfmin" in C.lna_names(tab):
                return t.dataset, base
        for lb in self.ctx.labels():
            for tab in self.ctx.get(lb).tables:
                if "nfmin" in C.lna_names(tab):
                    return lb, tab.analysis
        return None, None

    def lna_summary(self, dataset=None, analysis=None):
        """LNA noise summary of a .LIN noisecalc=1 table: one graph against the sweep variable (frequency when
        unswept or with several frequency points per member) with NFmin, NF [dB10] and S21, G_AS [dB], and the
        measurements min NFmin, its location, NF, Rn and |Γopt| there (one row per run)."""
        dataset, analysis = self._lna_source(dataset, analysis)
        if dataset is None:
            self.status("No .LIN noise results (nfmin) are loaded: add the noise-figure analysis and its probes.")
            return None
        tab = self.ctx.table(dataset, analysis)
        names = C.lna_names(tab)
        runs = [lb for lb in self.ctx.runs_with(analysis) if lb not in self.session.hidden_runs] or [dataset]
        an_plot = self._effective_analysis(dataset, analysis)
        dtab = self.ctx.table(dataset, an_plot)
        runs = [lb for lb in runs if self.ctx.table(lb, an_plot) is not None] or [dataset]   # same table shape
        title = "LNA noise · %s" % (dtab.xname if "@" in an_plot else analysis)
        g = self.session.add_graph("sweep", an_plot, title, self._xkey(dtab), self._logx_default(dtab), {})
        hints = []
        multi = len(runs) > 1
        for strip_roles in ((("nfmin", "nfmin"), ("nf", "nf")), (("s21db", "s21(db)"), ("g_as", "g_as"))):
            idx = None
            for role, probe in strip_roles:
                if role == "s21db" and role not in names and "s21" in names:
                    role = "s21"
                if role not in names:
                    hints.append(probe)
                    continue
                for lb in runs:
                    t = Trace(dataset=lb, analysis=an_plot, source=names[role], kind="signal", run_color=multi,
                              mode=self._default_mode(an_plot, names[role], lb), markers="@" in an_plot)
                    idx = self.session.add_trace(g, t, "new" if idx is None else idx)
        for key, label, unit in C.LNA_ITEMS:
            sw = tab.sweep_name if tab.n_members() > 1 else "frequency"
            self.session.add_measurement(C.LNA_PREFIX + key, analysis, label=label.format(x=sw or "member"),
                                         tooltip="LNA noise summary of %s (%s): %s" % (analysis, dataset, label.format(
                                             x=sw or "member")))
        self.refresh_measurements()
        v = self._show_graph(g)
        v.fit()
        try:
            s = C.lna_summary(tab)
            if "@" in an_plot or tab.n_members() == 1:
                v.place_cursor("A", s["at"])
        except WaveError:
            pass
        if hints:
            self.status("LNA summary: not in the results: %s (add .PROBE AC %s)" % (", ".join(hints),
                                                                                    " ".join(hints)))
        else:
            self.status("LNA noise summary of %s: minimum NFmin marked by cursor A" % dataset)
        return g

    def noise_circles_dialog(self, dataset=None, analysis=None, params=None):
        """Smith chart of Γopt with constant-NF circles (compute.noise_circles) at one frequency and member."""
        dataset, analysis = self._lna_source(dataset, analysis)
        if dataset is None:
            self.status("No .LIN noise results (nfmin, rn, gamma_opt) are loaded.")
            return None
        tab = self.ctx.table(dataset, analysis)
        names = C.lna_names(tab)
        missing = [r for r in ("nfmin", "rn", "gamma_opt") if r not in names]
        if missing:
            self.status("Noise circles need nfmin, rn and gamma_opt: add .PROBE AC %s"
                        % " ".join("gamma_opt(m) gamma_opt(p)" if r == "gamma_opt" else r for r in missing), error=True)
            return None
        gsrc, why = C.gamma_opt_source(tab)
        if gsrc is None:                     # e.g. only |Γopt| stored (gamma_op(mag): the phase is not in the file
            self.status("Noise circles: %s" % why, error=True)
            return None
        if params is None:
            try:
                s = C.lna_summary(tab)
                m0, f0 = s["member"], s["freq"]
            except WaveError:
                m0, f0 = 0, float(tab.x(0)[0])
            a = self.session.cursor(self._xkey(tab), "A")
            if a is not None and tab.n_members() >= 1 and tab.x(m0).size > 1:
                f0 = a
            labels = [tab.member_label(m) or str(m) for m in range(tab.n_members())]
            params = D.NoiseCircleDialog(self, labels, m0, f0).run()
            if params is None:
                return None
        g = self.session.find_graph("smith", title="Noise circles · %s" % dataset)
        if g is None:
            g = self.session.add_graph("smith", analysis, "Noise circles · %s" % dataset, "frequency")
            an_plot = self._effective_analysis(dataset, analysis)
            self.session.add_trace(g, Trace(dataset=dataset, analysis=an_plot, source=gsrc), "new")
        g.params["noise"] = {"dataset": dataset, "analysis": analysis, "member": int(params["member"]),
                             "freq": float(params["freq"]), "levels": [float(x) for x in params["levels"]]}
        return self._show_graph(g)

    # ================================================================== trace actions
    def select_trace(self, tid, render=True):
        self.selected = tid
        if render:
            v = self.current_view()
            if isinstance(v, GraphView):
                v.render()
                v.update_cursors()
            elif hasattr(v, "render"):
                v.render()
            self._sync_table()
            t = self.session.locate(tid)[2] if tid else None
            if t is not None:
                res = self.result(self.session.locate(tid)[0], t)
                n = sum(c.x.size for c in res.curves) if res.ok else 0
                note = self._f0_note(t.dataset, t.analysis)
                self.status("%s · %s · %s · %d points%s" % (t.label, t.dataset, t.analysis, n,
                                                            (" · " + note) if note else ""))

    def solo_trace(self, tid):
        self.session.solo(tid)
        self._rerender(tid)

    def toggle_visible(self, tid):
        t = self.session.locate(tid)[2]
        if t is not None:
            t.visible = not t.visible
            self._rerender(tid)

    def rename_trace(self, tid, text):
        t = self.session.locate(tid)[2]
        if t is not None:
            t.name = text or None
            self._rerender(tid)

    def set_mode(self, tid, mode):
        t = self.session.locate(tid)[2]
        if t is not None:
            t.mode = mode
            self._rerender(tid, fit_y=True)

    def delete_trace(self, tid):
        g, _, _ = self.session.locate(tid)
        if g is None:
            return
        self.session.remove_trace(tid)
        self._cache.pop((g.id, tid), None)
        if self.selected == tid:
            self.selected = None
        self._show_graph(g)

    def delete_selected(self):
        if self.selected:
            self.delete_trace(self.selected)

    def move_trace(self, tid, where):
        g, _, _ = self.session.locate(tid)
        if g is None:
            return
        self.session.move_trace(tid, where)
        self._show_graph(g)

    def style_trace(self, tid):
        g, _, t = self.session.locate(tid)
        if t is None:
            return
        r = D.TraceStyleDialog(self, t).run()
        if r is not None:
            self.apply_style(tid, r)

    def apply_style(self, tid, r):
        g, _, t = self.session.locate(tid)
        if t is None:
            return
        t.color = r.get("color")
        if r.get("slot") is not None and t.slots and not t.color:
            t.slots[0] = int(r["slot"]) + 8 * (t.slots[0] // 8)
        t.width = float(r.get("width", t.width))
        t.dash = r.get("dash", t.dash)
        t.markers = bool(r.get("markers", t.markers))
        self._rerender(tid)

    def _rerender(self, tid, fit_y=False):
        g, i, _ = self.session.locate(tid)
        if g is None:
            return
        v = self.views.get(g.id)
        if isinstance(v, GraphView):
            v.render()
            if fit_y:
                v.fit_y(i)
        elif v is not None:
            v.render()
        self._sync_table()
        self._changed()

    def trace_menu(self, menu, tid):
        g, i, t = self.session.locate(tid)
        if t is None:
            menu.addAction("(no trace selected)").setEnabled(False)
            return
        res = self.result(g, t)
        cplx = res.ok and res.curves and res.curves[0].is_complex and not res.curves[0].xy
        base = analysis_base(t.analysis)
        hfreq = t.kind == "hfreq"                    # a frequency in Hz per member: no spectrum modes or actions
        ratio = (not cplx) and C.power_ratio(t.source, t.analysis, self.ctx.table(t.dataset, t.analysis))
        if (cplx or base in STEM_KINDS or ratio) and not hfreq:
            grp = QtWidgets.QActionGroup(menu) if hasattr(QtWidgets, "QActionGroup") else QtGui.QActionGroup(menu)
            modes = ("db20", "mag", "phase", "real", "imag", "gd") if cplx else ()
            if base in STEM_KINDS:
                modes = ("db20", "mag", "phase", "dbm")
            if ratio:
                modes = ("db10", "ratio")            # .LIN power ratio: 10·log10 or as written
            for m in modes:
                a = menu.addAction(MODE_LABELS[m] + (" (dBV)" if m == "db20" and base in STEM_KINDS else ""))
                a.setCheckable(True)
                a.setChecked(t.mode == m)
                grp.addAction(a)
                a.triggered.connect(lambda _=False, m=m: self.set_mode(tid, m))
            menu.addSeparator()
        menu.addAction("Style…", lambda: self.style_trace(tid))
        menu.addAction("Plot Against…", lambda: self.plot_against(tid))
        menu.addAction("Show" if not t.visible else "Hide", lambda: self.toggle_visible(tid))
        menu.addAction("Solo", lambda: self.solo_trace(tid))
        menu.addAction("Rename…", lambda: self._rename_dialog(tid))
        menu.addAction("Move to New Strip", lambda: self.move_trace(tid, "new"))
        if g.strips and len(g.strips) > 1:
            sub = menu.addMenu("Move to Strip")
            for k in range(len(g.strips)):
                if k != i:
                    sub.addAction("Strip %d" % (k + 1), lambda k=k: self.move_trace(tid, k))
        if self._members(t) > 1 and not hfreq:
            menu.addAction("Family Members…", lambda: self.family_members(tid))
            if g.kind == "sweep" and base not in STEM_KINDS and "@" not in t.analysis:
                menu.addAction("Plot vs Sweep at Frequency…", lambda: self.vs_sweep_at_dialog(
                    {"dataset": t.dataset, "analysis": t.analysis, "name": t.source}))
        menu.addSeparator()
        if g.kind == "sweep" and base not in STEM_KINDS and not cplx:
            menu.addAction("Spectrum…", lambda: self.spectrum_dialog(tid))
            menu.addAction("Eye Diagram…", lambda: self.eye_dialog(tid))
        if cplx and base not in STEM_KINDS:
            menu.addAction("Smith Chart", lambda: self.rf_plot([self._payload(t)], "smith"))
            menu.addAction("Polar", lambda: self.rf_plot([self._payload(t)], "polar"))
        if base in STEM_KINDS:
            if base in RECON_KINDS and not hfreq:    # not for the SN spectrum: its time waveform is in the .sn#
                a = menu.addAction("Reconstruct Time Waveform", lambda: self.reconstruct(tid))
                a.setToolTip("x(t) = Re Σ A_k·exp(j2π·f_k·t), the DC term taken once, over two periods of the lowest "
                             "non-zero frequency. Assumes the A_k are peak amplitudes (compute.hb_reconstruct).")
                menu.setToolTipsVisible(True)
            if self._members(t) > 1 and not hfreq:
                menu.addAction("Plot Harmonic vs Sweep…", lambda: self.harmonic_vs_sweep(tid))
            fa = C.frequency_action_text(self.ctx.table(t.dataset, t.analysis))
            if fa:
                menu.addAction(fa, lambda: self.frequency_vs_sweep(t.dataset, t.analysis))
        menu.addSeparator()
        menu.addAction("Delete", lambda: self.delete_trace(tid))

    def _payload(self, t):
        return {"dataset": t.dataset, "analysis": t.analysis, "name": t.source}

    def _rename_dialog(self, tid):
        t = self.session.locate(tid)[2]
        if t is None:
            return
        txt, ok = QtWidgets.QInputDialog.getText(self, "Rename trace", "Name:", text=t.label)
        if ok:
            self.rename_trace(tid, txt.strip())

    def _fill_trace_menu(self):
        m = self.trace_menu_bar
        m.clear()
        self.trace_menu(m, self.selected)

    # ================================================================== browser actions
    def browser_menu(self, menu, payload, d):
        typ = d.get("type")
        if typ == "signal" and payload:
            p0 = payload[0]
            base = analysis_base(p0["analysis"])
            menu.addAction("Plot in New Strip", lambda: self.plot_signals(payload, "new"))
            menu.addAction("Plot in Active Strip", lambda: self.plot_signals(payload, "active"))
            menu.addAction("Plot for All Runs", lambda: self.plot_for_all_runs(payload))
            tab = self.ctx.table(p0["dataset"], p0["analysis"])
            if tab is not None and tab.n_members() > 1:
                if C.single_point_members(tab):
                    menu.addAction("Plot vs Sweep", lambda: self.plot_signals(payload, "new"))
                else:
                    menu.addAction("Plot Family Members…", lambda: self._plot_family(p0))
                    if base not in STEM_KINDS:
                        menu.addAction("Plot vs Sweep at Frequency…", lambda: self.vs_sweep_at_dialog(p0))
            menu.addAction("Use as X (X-Y graph)…", lambda: self.use_as_x(p0))
            if self.selected:
                st = self.session.locate(self.selected)[2]
                if st is not None and st.analysis == p0["analysis"] and st.dataset == p0["dataset"]:
                    menu.addAction("Plot %s Against This" % st.label,
                                   lambda: self.xy_plot(st.dataset, st.analysis, self._expr_source(st),
                                                        C.expression_name(p0["name"])))
            menu.addSeparator()
            cplx = self.browser.table_is_complex(p0["dataset"], p0["analysis"], p0["name"])
            if cplx and base not in STEM_KINDS:
                menu.addAction("Bode (dB + phase strips)", lambda: self.bode(p0))
                menu.addAction("Smith Chart", lambda: self.rf_plot(payload, "smith"))
                menu.addAction("Polar", lambda: self.rf_plot(payload, "polar"))
            if base in STEM_KINDS:
                if base in RECON_KINDS:
                    menu.addAction("Reconstruct Time Waveform", lambda: self._recon_payload(p0)).setToolTip(
                        "x(t) = Re Σ A_k·exp(j2π·f_k·t), DC once; A_k taken as peak amplitudes")
                if tab is not None and tab.n_members() > 1:
                    menu.addAction("Plot Harmonic vs Sweep…", lambda: self.harmonic_vs_sweep(payload=[p0]))
                fa = C.frequency_action_text(tab)
                if fa:
                    menu.addAction(fa, lambda: self.frequency_vs_sweep(p0["dataset"], p0["analysis"]))
            if not cplx and base not in STEM_KINDS:
                menu.addAction("Spectrum…", lambda: self.spectrum_dialog(payload=[p0]))
                menu.addAction("Eye Diagram…", lambda: self.eye_dialog(payload=[p0]))
            menu.addSeparator()
            menu.addAction("Copy Name", lambda: QtWidgets.QApplication.clipboard().setText(
                "\n".join(display_name(p["name"]) for p in payload)))
        elif typ == "analysis":
            tab = self.ctx.table(d["dataset"], d["analysis"])
            if tab is not None and any(n.lower() == "s11" for n in tab.names):
                menu.addAction("S-Parameter Overview", lambda: self.sparam_overview(d["dataset"], d["analysis"]))
            if tab is not None and "nfmin" in C.lna_names(tab):
                menu.addAction("LNA Noise Summary", lambda: self.lna_summary(d["dataset"], d["analysis"]))
                menu.addAction("Noise Circles on Smith Chart…",
                               lambda: self.noise_circles_dialog(d["dataset"], d["analysis"]))
            fa = C.frequency_action_text(tab)
            if fa:
                menu.addAction(fa, lambda: self.frequency_vs_sweep(d["dataset"], d["analysis"]))
        elif typ == "scalar":
            if d.get("swept"):
                menu.addAction("Histogram", lambda: self.histogram_scalar(d["dataset"], d["name"]))
                menu.addAction("Values vs Sample Index", lambda: self.histogram_scalar(d["dataset"], d["name"], True))
            menu.addAction("Copy Name", lambda: QtWidgets.QApplication.clipboard().setText(d["name"]))
        elif typ == "file":
            menu.addAction("Open", lambda: self.open_text(d["path"]))
            menu.addAction("Copy Path", lambda: QtWidgets.QApplication.clipboard().setText(d["path"]))
        elif typ == "dataset":
            hidden = d["dataset"] in self.session.hidden_runs
            menu.addAction("Show Run" if hidden else "Hide Run", lambda: self.run_hidden(d["dataset"], not hidden))

    def _plot_family(self, p):
        ts = self.plot_signals([p], "new")
        if ts:
            self.family_members(ts[0].id)

    def _recon_ok(self, analysis):
        if analysis_base(analysis) in RECON_KINDS:
            return True
        self.status("Time reconstruction is offered for harmonic-balance results only; the Shooting Newton time "
                    "waveform is in the .sn# file.")
        return False

    def _recon_payload(self, p):
        if not self._recon_ok(p["analysis"]):
            return None
        tab = self.ctx.table(p["dataset"], p["analysis"])
        t = Trace(dataset=p["dataset"], analysis=p["analysis"], source=p["name"], kind="recon",
                  members=[tab.n_members() - 1] if tab is not None and tab.n_members() > 1 else None)
        title = "HB time · %s" % display_name(p["name"])
        g = self.session.find_graph("sweep", title=title) or self.session.add_graph("sweep", p["analysis"], title, "time")
        self.session.add_trace(g, t, "new")
        v = self._show_graph(g)
        v.fit()
        return g

    def open_text(self, path):
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, TextView) and w.path == path:
                self.tabs.setCurrentIndex(i)
                return w
        w = TextView(self, path)
        self.tabs.insertTab(self.tabs.count() - 1, w, os.path.basename(path))
        self.tabs.setCurrentWidget(w)
        return w

    # ================================================================== runs panel
    def _refresh_runs(self):
        self.runs.blockSignals(True)
        self.runs.clear()
        for lb in self.ctx.labels():
            it = QtWidgets.QListWidgetItem(lb)
            it.setFlags(E.ItemIsEnabled | E.ItemIsUserCheckable | E.ItemIsSelectable)
            it.setCheckState(E.Unchecked if lb in self.session.hidden_runs else E.Checked)
            pm = QtGui.QPixmap(14, 14)
            pm.fill(style.qcolor(style.trace_color(self.session.run_slot(lb))))
            it.setIcon(QtGui.QIcon(pm))
            it.setData(E.UserRole, lb)
            self.runs.addItem(it)
        self.runs.blockSignals(False)

    def _run_toggled(self, item):
        lb = item.data(E.UserRole)
        self.run_hidden(lb, item.checkState() != E.Checked)

    def run_hidden(self, label, hidden=True):
        hs = set(self.session.hidden_runs)
        if hidden:
            hs.add(label)
        else:
            hs.discard(label)
        self.session.hidden_runs = sorted(hs)
        for v in self.views.values():
            if isinstance(v, GraphView):
                v.render()
            elif hasattr(v, "render"):
                v.render()
        self._refresh_runs()
        self._sync_table()
        self._changed()

    # ================================================================== graph commands
    def _gv(self, method):
        v = self.current_view()
        if v is not None and hasattr(v, method):
            getattr(v, method)()

    def _gv_active(self, method):
        v = self.current_view()
        if isinstance(v, GraphView):
            getattr(v, method)(v.graph.active)

    def _gv_zoom(self, factor):
        v = self.current_view()
        if isinstance(v, GraphView):
            v.zoom(factor, v.mouse_x if v.hover_x is not None else None)

    def toggle_logx(self):
        v = self.current_view()
        if isinstance(v, GraphView):
            v.set_logx(not v.graph.logx)
            self._changed()

    def toggle_logy(self, index=None):
        v = self.current_view()
        if isinstance(v, GraphView) and v.strips:
            i = v.graph.active if index is None else index
            v.set_logy(i, not v.graph.strips[i].logy)
            self._changed()

    def toggle_grid(self):
        v = self.current_view()
        if isinstance(v, GraphView):
            v.set_grid(not v.graph.grid)
            self._changed()

    def toggle_points(self):
        v = self.current_view()
        if isinstance(v, GraphView):
            v.set_points(not v.graph.points)
            self._changed()

    def _cursor(self, which, toggle=False):
        v = self.current_view()
        if not isinstance(v, GraphView):
            return
        if toggle and self.session.cursor(v.graph.xkey, which) is not None:
            self.session.set_cursor(v.graph.xkey, which, None)
            v.update_cursors()
            self.cursors_changed(v)
            return
        v.place_cursor(which, v.mouse_x if (v.hover_x is not None and not toggle) else None)

    def clear_cursors(self):
        v = self.current_view()
        if isinstance(v, GraphView):
            v.clear_cursors()
        elif v is not None and getattr(v, "graph", None) is not None:
            self.session.clear_cursors(v.graph.xkey)
            v.update_cursors()

    def _snap(self, on):
        self.session.snap = bool(on)
        self._changed()

    def _overlay(self, on):
        self.session.overlay = bool(on)
        self._changed()

    def merge_all(self):
        v = self.current_view()
        if isinstance(v, GraphView):
            self.session.merge_all(v.graph)
            self._show_graph(v.graph)

    def split_all(self):
        v = self.current_view()
        if isinstance(v, GraphView):
            self.session.split_all(v.graph)
            self._show_graph(v.graph)

    def plot_menu(self, gview, index, pos):
        menu = QtWidgets.QMenu(self)
        g = gview.graph
        menu.addAction("Fit", gview.fit)
        menu.addAction("Previous Zoom", gview.prev_zoom)
        menu.addAction("Zoom to Cursors A–B", gview.zoom_to_cursors)
        menu.addAction("Log X", self.toggle_logx)
        menu.addAction("Log Y (this strip)", lambda: self.toggle_logy(index))
        menu.addAction("Fit Y (this strip)", lambda: gview.fit_y(index))
        menu.addAction("Horizontal Cursors (this strip)", lambda: gview.toggle_hcursors(index))
        menu.addSeparator()
        if index > 0:
            menu.addAction("Merge with Strip Above", lambda: self._merge(g, index, -1))
        if index < len(g.strips) - 1:
            menu.addAction("Merge with Strip Below", lambda: self._merge(g, index, 1))
        menu.addAction("Delete Strip", lambda: self._delete_strip(g, index))
        if analysis_base(g.analysis) in PN_KINDS:
            menu.addSeparator()
            a = menu.addAction("Integrated Jitter Between Cursors…", lambda: self.jitter_dialog(gview))
            a.setToolTip(C.JITTER_FORMULA)
        if g.kind == "spectrum":
            menu.addAction("Spectrum Settings…", lambda: self._respectrum(g))
        if g.kind == "eye":
            menu.addAction("Eye Settings…", lambda: self._re_eye(g))
        if self.selected and g.find(self.selected) is not None:
            menu.addSeparator()
            sub = menu.addMenu("Trace")
            self.trace_menu(sub, self.selected)
        style.exec_(menu, pos)

    def _respectrum(self, g):
        p = g.params
        r = D.SpectrumDialog(self, g.title, p.get("x1"), p.get("x2"), p).run()
        if r is not None:
            g.params.update(r)
            self._show_graph(g, structure=False)

    def _re_eye(self, g):
        p = g.params
        r = D.EyeDialog(self, g.title, p.get("period"), p.get("offset"), p.get("nui", 1), p.get("threshold")).run()
        if r is not None:
            g.params.update(r)
            v = self._show_graph(g, structure=False)
            v.fit()

    def _merge(self, g, index, direction):
        self.session.merge_strip(g, index, direction)
        self._show_graph(g)

    def _delete_strip(self, g, index):
        self.session.delete_strip(g, index)
        self._show_graph(g)

    # ================================================================== view callbacks
    def view_changed(self, view):
        if view is self.current_view():
            self.table.refresh()
            if isinstance(view, GraphView) and view.strips:
                x = view.view_x()
                self.mouse_label.setText("x %s … %s · %d traces" % (eng(x[0], view._xunit(), 4),
                                                                   eng(x[1], view._xunit(), 4),
                                                                   len(view.graph.traces())))
        self._changed()

    def cursors_changed(self, view):
        xk = getattr(getattr(view, "graph", None), "xkey", None)
        for v in self.views.values():
            if v is not view and getattr(getattr(v, "graph", None), "xkey", None) == xk:
                v.update_cursors()
        self.table.update_values()
        self._changed()

    def hover_changed(self, view, x):
        if view is self.current_view():
            self.table.update_values()
            if x is not None and isinstance(view, GraphView):
                self.mouse_label.setText("x %s" % eng(x, view._xunit(), 6))

    def status(self, text, error=False):
        self.status_label.setText(text)

    # ================================================================== calculator
    def eventFilter(self, obj, ev):
        if obj is self.calc and ev.type() == E.KeyPress:
            k = ev.key()
            h = self.session.history
            if k in (E.Key_Up, E.Key_Down) and h:
                if self._hist_pos is None:
                    self._hist_pos = len(h)
                self._hist_pos += -1 if k == E.Key_Up else 1
                self._hist_pos = max(0, min(len(h), self._hist_pos))
                self.calc.setText(h[self._hist_pos] if self._hist_pos < len(h) else "")
                return True
            if k == E.Key_Escape:
                self.calc.clear()
                self._hist_pos = None
                return True
        return super(WaveViewer, self).eventFilter(obj, ev)

    def _calc_analysis(self):
        g = self.current_graph()
        if g is not None and g.analysis and g.kind in ("sweep", "xy", "smith", "polar"):
            if g.kind == "sweep" and any(t.kind == "measure" for t in g.traces()):
                pass
            else:
                return g.analysis
        for lb in self.ctx.labels():
            ds = self.ctx.get(lb)
            if ds.tables:
                return ds.tables[0].analysis
        return None

    def _update_completer(self):
        an = self._calc_analysis()
        names = set()
        if an:
            for lb in self.ctx.runs_with(an):
                names.update(C.expression_name(n) for n in self.ctx.table(lb, an).names)
        names.update(n for n, i in FUNCTIONS.items() if i.alias_of is None)
        self._completer_model.setStringList(sorted(names, key=str.lower))

    def calc_error(self, msg):
        self.calc_msg.setObjectName("calcError")
        self.calc_msg.setText(msg)
        self.calc_msg.setToolTip(msg)
        self.calc_msg.style().polish(self.calc_msg)

    def calc_ok(self, msg):
        self.calc_msg.setObjectName("calcOk")
        self.calc_msg.setText(msg)
        self.calc_msg.setToolTip(msg)
        self.calc_msg.style().polish(self.calc_msg)

    def evaluate_calc(self, expr=None):
        """Evaluate the calculator expression on the analysis of the active graph, for every visible run."""
        expr = (expr if isinstance(expr, str) else self.calc.text()).strip()
        if not expr:
            return None
        self.session.push_history(expr)
        self._hist_pos = None
        an = self._calc_analysis()
        if an is None:
            self.calc_error("No results are loaded.")
            return None
        runs = [lb for lb in self.ctx.runs_with(an) if lb not in self.session.hidden_runs]
        if not runs:
            self.calc_error("No visible run has %s results." % an)
            return None
        first, err = None, None
        for lb in runs:
            try:
                first = evaluate(expr, table_resolver(self.ctx.table(lb, an), 0))
                break
            except WaveError as e:
                err = str(e)
        if first is None:
            self.calc_error(err or "cannot evaluate")
            return None
        self.btn_vs_sweep.hide()
        self.btn_hist.hide()
        if isinstance(first, Waveform):
            g = self.current_graph()
            if g is None or g.kind not in ("sweep", "xy") or g.analysis != an or any(
                    t.kind == "measure" for t in g.traces()):
                g = self.graph_for(runs[0], an)
            if first.xy and g.kind != "xy":
                title = "X-Y · %s" % expr
                g = self.session.add_graph("xy", an, title, "xy:" + expr)
            w = self._where("default")
            strip = None
            multi = len(runs) > 1
            for lb in runs:
                t = Trace(dataset=lb, analysis=an, source=expr, kind="expr", run_color=multi)
                strip = self.session.add_trace(g, t, w if strip is None else strip)
            self._show_graph(g)
            self.calc_ok("%s → trace%s" % (expr, "s for %d runs" % len(runs) if multi else ""))
            return "wave"
        idx = self.session.add_measurement(expr, an)
        self._last_measure = idx
        rows = self.refresh_measurements(highlight=idx)
        nvals = sum(1 for r in rows if r.ok)
        if nvals > 1:
            self.btn_vs_sweep.show()
            self.btn_hist.show()
        r0 = next((r for r in rows if r.ok), None)
        self.calc_ok("%s = %s%s" % (expr, r0.text() if r0 else "—", (" (%d values)" % nvals) if nvals > 1 else ""))
        self._changed()
        return "scalar"

    def edit_expression(self, text):
        self.calc.setText(text)
        self.calc.setFocus()

    def measurement_rows(self):
        out = []
        for i, m in enumerate(self.session.measurements):
            runs = [lb for lb in self.ctx.runs_with(m["analysis"]) if lb not in self.session.hidden_runs]
            rows = C.evaluate_measure(m["expr"], self.ctx, m["analysis"], runs) if runs else []
            if m.get("unit"):
                for r in rows:
                    r.unit = m["unit"]
            out.append((i, m, rows))
        return out

    def refresh_measurements(self, highlight=None):
        data = self.measurement_rows()
        self._meas_rows = dict((i, rows) for i, m, rows in data)
        self.measurements.set_rows(data, highlight)
        return self._meas_rows.get(highlight, [])

    def delete_measurement(self, idx):
        if 0 <= idx < len(self.session.measurements):
            del self.session.measurements[idx]
            self.refresh_measurements()
            self._changed()

    def clear_measurements(self):
        self.session.measurements = []
        self.refresh_measurements()
        self._changed()

    # ================================================================== files, export, session
    def _open_file(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Open results", "",
                                                          "Results (*.tr* *.ac* *.sw* *.m[tsa]* *.s*p *.hb* *.pn* *.lis "
                                                          "*.csv);;All files (*)")
        if paths:
            self.open_paths(paths)

    def _open_dir(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Open a run or output directory")
        if d:
            self.open_paths([d])

    def export_waves(self, window=True):
        """Waveforms of the visible traces of the current graph (display values), clipped to the x window."""
        v = self.current_view()
        if not hasattr(v, "visible_curves"):
            return []
        xr = v.view_x() if (window and isinstance(v, GraphView)) else None
        out = []
        for t, c in v.visible_curves():
            x, y = c.x, c.y
            if xr is not None:
                sel = (x >= xr[0]) & (x <= xr[1])
                x, y = x[sel], y[sel]
            name = t.label + (c.mlabel or "") + ((" " + c.run) if len(self.session.run_slots) > 1 else "")
            out.append(Waveform(x, y, name=name, unit=c.unit, xname=c.xname, xunit=c.xunit))
        return out

    def export_csv(self, path=None, window=True):
        waves = self.export_waves(window)
        if not waves:
            self.status("Nothing to export: the graph has no visible traces.")
            return None
        if path is None:
            r = D.ExportCsvDialog(self, "traces.csv").run()
            if r is None:
                return None
            path, window = r["path"], r["window"]
            waves = self.export_waves(window)
        from ...results.collect import export_csv
        export_csv(path, waves)
        self.status("%d traces written to %s" % (len(waves), path))
        return path

    def _image(self):
        v = self.current_view()
        if hasattr(v, "grab_image"):
            return v.grab_image(2.0)
        return None

    def save_image(self, fmt="png", path=None):
        v = self.current_view()
        if v is None:
            return None
        if path is None:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save graph", "graph.%s" % fmt,
                                                            "%s (*.%s)" % (fmt.upper(), fmt))
            if not path:
                return None
        if fmt == "svg":
            try:
                from pyqtgraph.Qt import QtSvg
                QtSvg.QSvgGenerator
            except (ImportError, AttributeError):
                QtSvg = None
            if QtSvg is None:
                if isinstance(v, GraphView) and v.strips:
                    v.write_svg(path)
                    self.status("Saved %s (QtSvg missing: curves, grid and labels written by the viewer)" % path)
                    return path
                self.status("SVG export of this graph needs the QtSvg module of the Qt binding.", error=True)
                return None
            gen = QtSvg.QSvgGenerator()
            gen.setFileName(path)
            gen.setSize(v.size())
            gen.setViewBox(QtCore.QRect(0, 0, v.width(), v.height()))
            gen.setTitle(getattr(getattr(v, "graph", None), "title", "graph"))
            p = QtGui.QPainter(gen)
            v.render(p)
            p.end()
        else:
            img = self._image()
            if img is None or not img.save(path):
                self.status("Could not write %s" % path, error=True)
                return None
        self.status("Saved %s" % path)
        return path

    def copy_image(self):
        img = self._image()
        if img is not None:
            QtWidgets.QApplication.clipboard().setImage(img)
            self.status("Graph copied to the clipboard.")

    def save_session(self, path=None):
        if path is None:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save session", "session.json", "JSON (*.json)")
            if not path:
                return None
        tmp = path + ".tmp_session"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state(), fh, indent=1, sort_keys=True)
        os.replace(tmp, path)
        self.status("Session saved to %s" % path)
        return path

    def load_session(self, path=None):
        if path is None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load session", "", "JSON (*.json)")
            if not path:
                return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError) as e:
            self.status("Cannot read the session: %s" % e, error=True)
            return
        self.restore_state(d)

    # ================================================================== closing
    def showEvent(self, ev):
        super(WaveViewer, self).showEvent(ev)
        if self._closing:
            # shown again after Close Window: the setup window keeps this object and shows it with its Waveforms
            # button. Without this the window stayed in its closing state and ignored Reload, F5, auto-reload
            # and every state change. The results may have changed while it was closed: read them again.
            self._closing = False
            for d in (self.dock_browser, self.dock_runs, self.dock_table, self.dock_meas):
                self._watch_panel(d)
            if self.a_auto.isChecked():
                self.set_auto_reload(True)
            if self.sources:
                self.reload()
        if not getattr(self, "_shown_once", False):          # dock sizes apply only once the window is laid out
            self._shown_once = True
            self.resizeDocks([self.dock_table, self.dock_meas], [250, 250], E.Vertical)
            self.resizeDocks([self.dock_browser], [300], E.Horizontal)

    def closeEvent(self, ev):
        self._closing = True
        for d in (self.dock_browser, self.dock_runs, self.dock_table, self.dock_meas):
            try:
                d.visibilityChanged.disconnect()
            except (TypeError, RuntimeError):
                pass
        self._auto.stop()
        self._state_timer.stop()
        self.runner.cancel_all()
        super(WaveViewer, self).closeEvent(ev)


# ============================================================================ entry point
def _selftest(win, app):
    """Build on demo data, render one frame, check a few computed values; prints PASS/FAIL."""
    from . import demo
    problems = []
    tr = win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}], "new")
    v = win.current_view()
    v.fit()
    app.processEvents()
    img = win.grab()
    if img.isNull() or img.width() < 100:
        problems.append("window did not render")
    res = win.result(v.graph, tr[0])
    if not res.ok:
        problems.append("v(out) did not evaluate: %s" % res.message)
    else:
        y = C.value_at(res.curves[0], 50e-9)
        ref = float(demo.rc_step(50e-9, demo.CORNERS[0][2]))
        if abs(y - ref) > 1e-3:
            problems.append("v(out) at 50 ns = %g, expected %g" % (y, ref))
    ok = not problems
    print("viewer selftest %s%s" % ("PASS" if ok else "FAIL", "" if ok else ": " + "; ".join(problems)))
    return 0 if ok else 1


def main(argv=None):
    """`hspice.py --view <paths…>`, `--demo`, `--selftest`: creates the QApplication, applies the theme."""
    argv = list(sys.argv[1:] if argv is None else argv)
    demo_mode = "--demo" in argv
    selftest = "--selftest" in argv
    theme_name = None
    paths = []
    for a in argv:
        if a in ("--demo", "--selftest", "--view"):
            continue
        if a.startswith("--theme="):
            theme_name = a.split("=", 1)[1]
            continue
        paths.append(a)
    Qt = QtCore.Qt
    app = QtWidgets.QApplication.instance()
    if app is None:
        if hasattr(Qt, "AA_EnableHighDpiScaling"):            # Qt 5 only, and only before the application exists
            QtWidgets.QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
            QtWidgets.QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
        app = QtWidgets.QApplication(sys.argv[:1])
    style.apply(app, theme_name, persist=not selftest)
    style.configure_pyqtgraph()
    win = WaveViewer()
    if demo_mode or selftest:
        win.open_demo()
    if paths:
        win.open_paths(paths)
    win.show()
    if selftest:
        app.processEvents()
        rc = _selftest(win, app)
        win.close()
        win.deleteLater()
        app.processEvents()
        return rc
    return style.exec_(app)
