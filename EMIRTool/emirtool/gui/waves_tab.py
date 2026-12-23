"""
waves_tab.py -- the Waves tab: waveform files and their signals on the left, the plot with two cursors and what the
signals do between them on the right. The times of the cursors become a row of the time windows on the tab Run.

Reading runs in a background.Task; a QTimer looks at it. The header comes first, so the signals of a large file are
listed at once, then the checked signals. The plot on screen stays until the new one is complete. Files, units and
checks come from waves.py; the arithmetic of the curves from wavefile.py. The tab writes nothing but the window row,
through the setup.
"""
import copy
import os

from .. import wavefile as W
from .. import waves as V
from .. import waveshape
from ..background import Task
from ..core import FlowError
from .plotwidget import SERIES, PlotWidget, Trace, color
from .qt import QtCore, QtGui, QtWidgets
from .results_parts import MapSplitter
from .widgets import ElidedLabel, FieldEdit, Preview, button, flag, hint, make_table, scroll_page, shortcut, \
    text_item, tool_button

Qt = QtCore.Qt

__all__ = ["WavesTab"]

POLL_MS = 30
STOP_S = 15.0                                     # longest wait for a thread when the window closes
SCALE = 1000                                      # of the progress bar
SHOWN = 500                                       # signals in the list; the filter finds the others
CHECK_TITLE, SHAPE_TITLE = "Check of the waveform file", "Shape of the waveform file"
MOUSE = "Click: move a cursor. Drag: set both. Shift+drag: zoom. Ctrl+drag: move. Wheel: zoom."


def _size(n):
    for unit in ("B", "kB", "MB"):
        if n < 1000 or unit == "MB":
            return "%d B" % n if unit == "B" else "%.1f %s" % (n, unit)
        n /= 1000.0


def _right(text, tip=""):
    it = text_item(text, tip=tip)
    it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
    return it


def _read_only(table):
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setTabKeyNavigation(False)
    table.setWordWrap(False)
    return table


class Readout(QtWidgets.QTableWidget):
    """The values at and between the cursors, one signal per row. The six numbers share the width, within limits, with
    the name."""

    def __init__(self, parent=None):
        super(Readout, self).__init__(parent)
        _read_only(make_table(["Signal", "At 1", "At 2", "Min", "Max", "Average", "RMS"], 0, 1, self))

    def resizeEvent(self, ev):
        super(Readout, self).resizeEvent(ev)
        wide = max(60, min(92, (self.viewport().width() - 110) // 6))
        for c in range(1, 7):
            self.setColumnWidth(c, wide)


class WavesTab(QtWidgets.QWidget):
    def __init__(self, setup, services, parent=None):
        """services: the window (binder, choose_file, show_text, message, log, report_error)."""
        super(WavesTab, self).__init__(parent)
        self.setup, self.services = setup, services
        self.ready = None                         # None: not shown yet; False: no numpy
        self.files = []                           # waves.File of the folder that was read
        self.head = None                          # Header of the file whose signals are listed
        self.path = ""                            # that file
        self.chosen = {}                          # index of a checked signal -> its place in SERIES
        self.found = []                           # the supply currents of the file
        self.data = None                          # waves.Loaded on the plot
        self.task, self._done, self._ending = None, None, []     # running task, what gets it, replaced tasks
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 4)
        lay.setSpacing(6)
        self.missing = QtWidgets.QLabel("")
        self.missing.setObjectName("err")
        self.missing.setWordWrap(True)
        self.missing.hide()
        lay.addWidget(self.missing)
        self.body = QtWidgets.QWidget()
        lay.addWidget(self.body, 1)
        inner = QtWidgets.QVBoxLayout(self.body)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(6)
        inner.addLayout(self._folder_row())
        self.split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self._left())
        self.split.addWidget(self._right_side())
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([300, 880])
        inner.addWidget(self.split, 1)
        for keys, slot in ((("F",), self.plot.fit), (("+", "="), lambda: self.plot.zoom(1 / 1.5)),
                           (("-",), lambda: self.plot.zoom(1.5))):
            for key in keys:
                shortcut(key, self.plot, slot).setContext(Qt.ShortcutContext.WidgetShortcut)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._look)
        self._show_values()
        self._show_buttons()

    # ================================================================ construction
    def _folder_row(self):
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.folder = FieldEdit("Folder with the text waveform files (.out) of a run. Return reads its file names.")
        self.folder.returnPressed.connect(self.read_folder)
        lab = QtWidgets.QLabel("Waveform folder")
        lab.setBuddy(self.folder)
        row.addWidget(lab)
        row.addWidget(self.folder, 1)
        self.browse_btn = tool_button("Browse…", self.browse, "Choose the folder", True)
        self.last_btn = tool_button("Last run", self.last_run, "The output folder of the last run of the tab Run", True)
        self.read_btn = tool_button("Read folder", self.read_folder, "List the waveform files of the folder", True)
        self.check_btn = tool_button(
            "Check waveform file", self.check_file, "Compare header, times and units of the selected file with the "
            "setup. Command line: --waves", True)
        self.shape_btn = tool_button(
            "Describe file", self.describe, "Show what kinds of lines the selected file has, to report its "
            "layout. Command line: --describe", True)
        for b in (self.browse_btn, self.last_btn, self.read_btn, self.check_btn, self.shape_btn):
            row.addWidget(b)
        return row

    def _left(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(4)
        self.table = _read_only(make_table(["File", "Size", "Modified"], 0, 1))
        self.table.setColumnWidth(1, 68)
        self.table.setColumnWidth(2, 96)
        self.table.itemSelectionChanged.connect(self._show_buttons)
        self.table.itemDoubleClicked.connect(lambda _it: self.load())
        lay.addWidget(self.table, 1)
        row = QtWidgets.QHBoxLayout()
        self.load_btn = button("Load", self.load, False, "List the signals of the selected file and plot the currents "
                                                         "of the supplies")
        self.cancel_btn = button("Cancel", self.cancel, tip="Stop reading")
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, SCALE)
        self.bar.setTextVisible(False)
        row.addWidget(self.load_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.bar, 1)
        lay.addLayout(row)
        self.state = Preview(6, copy_tip="Copy the text")
        self.state.edit.setMinimumHeight(self.state.copy_btn.sizeHint().height())     # gives up lines in a low window
        lay.addWidget(self.state)
        row = QtWidgets.QHBoxLayout()
        self.filter = FieldEdit("Show the signals whose name fits: * and ? are wildcards, a text without them may "
                                "stand anywhere, upper and lower case are the same.", "for example i(v*) or vdd")
        self.filter.textEdited.connect(lambda _t: self._fill_signals())
        lab = QtWidgets.QLabel("Signals")
        lab.setObjectName("name")
        lab.setBuddy(self.filter)
        row.addWidget(lab)
        row.addWidget(self.filter, 1)
        self.plot_btn = button("Plot", self.read_chosen, tip="Read the checked signals and plot them")
        row.addWidget(self.plot_btn)
        lay.addLayout(row)
        self.signals = _read_only(make_table(["Plot", "Name", "Kind"], 1, 2))
        self.signals.setColumnWidth(0, 40)
        self.signals.setColumnWidth(2, 60)
        self.signals.itemChanged.connect(self._checked_changed)
        lay.addWidget(self.signals, 3)
        self.count = hint("", False)
        lay.addWidget(self.count)
        page = scroll_page(box)                   # when even the smallest heights do not fit, with a large font
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page.setMinimumWidth(270)
        return page

    def _right_side(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(4, 0, 0, 0)
        lay.setSpacing(4)
        bar = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel("Plot")
        self.title.setObjectName("name")
        bar.addWidget(self.title)
        self.mouse = ElidedLabel(MOUSE)
        self.mouse.setObjectName("hint")
        bar.addWidget(self.mouse, 1)
        self.plot = PlotWidget()
        self.fit_btn = tool_button("Fit", self.plot.fit, "Show the whole transient (F)", True)
        self.in_btn = tool_button("+", lambda: self.plot.zoom(1 / 1.5), "Zoom in (+)", True)
        self.out_btn = tool_button("−", lambda: self.plot.zoom(1.5), "Zoom out (-)", True)
        for b in (self.fit_btn, self.in_btn, self.out_btn):
            bar.addWidget(b)
        lay.addLayout(bar)
        self.plot.setMinimumHeight(110)
        self.plot.setAccessibleName("Plot")
        self.plot.moved.connect(self._show_values)
        below = QtWidgets.QWidget()
        low = QtWidgets.QVBoxLayout(below)
        low.setContentsMargins(0, 2, 0, 0)
        low.setSpacing(4)
        row = QtWidgets.QHBoxLayout()
        self.times = ElidedLabel("")
        self.times.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.times, 1)
        self.peak_btn = tool_button("Peak", self.peak, "Put cursor 1 on the largest absolute value in view, of the "
                                                       "current selected below or else of the first one", True)
        self.window_btn = button("Add window to Time windows", self.add_window, False,
                                 "Add the times between the cursors as a row to the table Time windows on the tab Run")
        row.addWidget(self.peak_btn)
        row.addWidget(self.window_btn)
        low.addLayout(row)
        self.values = Readout()
        low.addWidget(self.values, 1)
        self.high = MapSplitter(self.plot, below, 150, 540)
        lay.addWidget(self.high, 1)
        return box

    # ================================================================ the folder
    def shown(self):
        """The tab comes to the front. The first time: is numpy there, and the folder of the last run."""
        if self.ready is None:
            try:
                W.need_numpy()
                self.ready = True
            except FlowError as e:
                self.ready = False
                self.missing.setText("%s." % (str(e)[0].upper() + str(e)[1:]))
                self.missing.show()
                self.body.setEnabled(False)
        if self.ready and not self.folder.text():
            self.last_run()

    def last_run(self):
        """The output folder of the last run into the field, and its files into the table."""
        try:
            folder, files = V.last_files(self.setup)
        except (FlowError, OSError) as e:
            self._list([])
            self._say("No waveform folder: %s" % e)
            return
        self.folder.set_value(folder)
        self._listed(folder, files)

    def browse(self):
        path = self.services.choose_file("Waveform folder", self.folder.text() or self.setup.extraction.workdir,
                                         directory=True)
        if path:
            self.folder.set_value(path)
            self.read_folder()

    def read_folder(self):
        """The files of the folder into the table; only names, sizes and times are read."""
        path = self.folder.text().strip()
        if not path:
            self._list([])
            self._say("The waveform folder is empty: enter it, or press Last run.", True)
            return
        path = os.path.join(self.setup.extraction.workdir, os.path.expanduser(path))
        try:
            self._listed(path, V.find(path))
        except FlowError as e:
            self._list([])
            self._say(str(e), True)

    def _listed(self, path, files):
        self._list(files)
        self.services.message("%d waveform file%s in %s" % (len(files), "" if len(files) == 1 else "s", path))
        if not files:
            self._say("No text waveform file (%s) in %s. Check the box Text waveform file on the tab Run and start the "
                      "initial run; the binary files cannot be read." % (V.PATTERN, path), True)
        elif self.data is None and self.task is None:
            self._say("Select a file and press Load, or double-click it.%s" % (
                " The parts of a split file are not put together." if len(files) > 1 else ""))

    def _list(self, files):
        self.files = files
        old = self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(files))
        for k, f in enumerate(files):
            for c, it in enumerate((text_item(os.path.basename(f.path), tip=f.path), _right(_size(f.size)),
                                    text_item(f.modified[5:16], tip=f.modified))):
                self.table.setItem(k, c, it)
        if files:
            self.table.setCurrentCell(0, 0)
        self.table.blockSignals(old)
        self._show_buttons()

    def _selected(self):
        """Path of the selected file or ''."""
        row = self.table.currentRow()
        return self.files[row].path if 0 <= row < len(self.files) else ""

    # ================================================================ background work
    def _say(self, text, error=False):
        """The text below the files: state of the loading, notices, errors."""
        self.state.set_text(text)
        self.state.edit.verticalScrollBar().setValue(0)
        flag(self.state.edit, "error", error)

    def _show_buttons(self):
        busy, selected = self.task is not None, bool(self._selected())
        self.load_btn.setEnabled(selected)
        self.shape_btn.setEnabled(selected)
        self.check_btn.setEnabled(selected and not busy)
        self.cancel_btn.setEnabled(busy)
        self.plot_btn.setEnabled(bool(self.chosen))

    def _start(self, work, done, text):
        """Run work in a thread. A task that still runs is given up: its result is not looked at."""
        self.cancel()
        self._ending = [t for t in self._ending if not t.finished()] + ([self.task] if self.task is not None else [])
        self._done = done
        self.bar.setValue(0)
        self._say(text)
        self.task = Task(work)
        self._timer.start()
        self._show_buttons()

    def _look(self):
        """Progress of the task, or its end."""
        task = self.task
        if not task.finished():
            self.bar.setValue(int(task.share * SCALE))
            return
        done = self._done
        self._timer.stop()
        self.task = self._done = None
        self.bar.setValue(0)
        self._show_buttons()
        if isinstance(task.error, W.Cancelled):
            self._say("Cancelled. %s" % ("No signal is plotted." if self.data is None else "The plot still shows %s."
                                         % os.path.basename(self.data.path)))
            self.services.message("Cancelled")
        elif task.error is not None:
            known = isinstance(task.error, (FlowError, OSError, MemoryError))
            text = str(task.error) or type(task.error).__name__
            self._say(text, True)
            self.services.report_error("waveforms not read", text, "" if known else task.trace)
        else:
            done(task.value)

    def cancel(self):
        if self.task is not None:
            self.task.cancel()

    def stop(self):
        """Before the window closes: end the threads. The reader looks at the request after each part of the file."""
        self._timer.stop()
        tasks, self.task, self._done, self._ending = self._ending + [self.task], None, None, []
        for task in (t for t in tasks if t is not None):
            task.cancel()
            task.join(STOP_S)

    # ================================================================ loading
    def load(self):
        """The signals of the selected file into the list, then the curves of the supply currents."""
        path = self._selected()
        if path:
            self._start(lambda task: W.header(path), lambda head: self._headed(path, head),
                        "Loading %s…" % os.path.basename(path))

    def _headed(self, path, head):
        self.path, self.head = path, head
        self.found = V.supply_currents(self.setup, head.signals)
        self.chosen = dict((s.index, k) for k, s in enumerate(self.found[:len(SERIES)]))
        self._fill_signals()
        self._show_buttons()
        if self.chosen:
            self.read_chosen()
            return
        self._say("%s: %s, none of them the current of a supply of the setup. Check signals below and press Plot."
                  % (os.path.basename(path), V.signal_count(head)))

    def read_chosen(self):
        """Read the checked signals, those that are in memory excepted."""
        if not self.chosen:
            return
        path, setup, old, wanted = self.path, copy.deepcopy(self.setup), self.data, sorted(self.chosen)
        self._start(lambda task: V.load(setup, path, wanted, task.progress, task, old), self._loaded,
                    "Reading %d signal%s of %s…" % (len(wanted), "" if len(wanted) == 1 else "s", os.path.basename(path)))

    def _loaded(self, data):
        same = self.data is not None and (self.data.path, self.data.signature) == (data.path, data.signature)
        self.data = data
        self.title.setText(os.path.basename(data.path))
        self.title.setToolTip(data.path)
        self._draw(same)
        failed = [c for c in data.units.checks if c.state == "FAIL"]
        self._say(V.summary_text(data, self.found), bool(failed))
        self.services.message("Loaded %s: %d signal%s" % (os.path.basename(data.path), len(self.plot.traces),
                                                          "" if len(self.plot.traces) == 1 else "s"))

    def _draw(self, keep):
        """The checked signals that are in memory into the plot."""
        data = self.data
        w, u = data.waves, data.units
        traces = [Trace(s.name, s.kind, self.chosen[s.index], w.curves[s.index],
                        u.volt if s.kind == "v" and u.volt is not None else 1.0)
                  for s in w.header.signals if s.index in self.chosen and s.index in w.curves]
        self.plot.set_plot(sorted(traces, key=lambda t: t.color), w.first, w.last, u.time,
                           u.volt_name if u.volt is None else "V", keep)
        self._show_values()

    # ================================================================ signals
    def _fill_signals(self):
        """The signals that fit the filter, the checked ones first."""
        signals = self.head.signals if self.head else []
        fit = V.matching(signals, self.filter.text())
        rows = [s for s in signals if s.index in self.chosen] + [s for s in fit if s.index not in self.chosen]
        t = self.signals
        old = t.blockSignals(True)
        t.setRowCount(0)
        t.setRowCount(min(len(rows), max(SHOWN, len(self.chosen))))
        for k in range(t.rowCount()):
            s = rows[k]
            box = text_item("", tip="Plot this signal")
            box.setFlags(box.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            box.setCheckState(Qt.CheckState.Checked if s.index in self.chosen else Qt.CheckState.Unchecked)
            box.setData(Qt.ItemDataRole.UserRole, s.index)
            t.setItem(k, 0, box)
            t.setItem(k, 1, text_item(s.name, tip=s.name))
            t.setItem(k, 2, text_item(W.KINDS[s.kind]))
        t.blockSignals(old)
        text = "%d of %d signals fit" % (len(fit), len(signals)) if self.filter.text().strip() else \
            "%d signals" % len(signals)
        self.count.setText("" if not signals else text + (
            ", the first %d are shown" % t.rowCount() if t.rowCount() < len(rows) else ""))

    def _checked_changed(self, it):
        if it.column():
            return
        index = it.data(Qt.ItemDataRole.UserRole)
        if it.checkState() != Qt.CheckState.Checked:
            self.chosen.pop(index, None)
        elif index not in self.chosen:
            free = [k for k in range(len(SERIES)) if k not in self.chosen.values()]
            if not free:
                old = self.signals.blockSignals(True)
                it.setCheckState(Qt.CheckState.Unchecked)
                self.signals.blockSignals(old)
                self.services.message("At most %d signals are plotted: uncheck one first" % len(SERIES), error=True)
                return
            self.chosen[index] = free[0]
        self._show_buttons()
        if self.data is not None and self.data.path == self.path:      # one that is in memory comes and goes at once
            self._draw(True)

    # ================================================================ cursors
    def _show_values(self):
        """Times of the cursors and the values of every plotted signal."""
        data, (a, b), t = self.data, self.plot.cursors, self.values
        traces = self.plot.traces
        if data is None or a is None and b is None:
            self.times.set_full_text("No cursor: click into the plot." if traces else "")
        else:
            texts = ["t%d = %s" % (k, V.shown_time(data, x)) for k, x in ((1, a), (2, b)) if x is not None]
            if len(texts) == 2:
                texts.append("t2 − t1 = %s" % V.shown_time(data, b - a))
            self.times.set_full_text("    ".join(texts))
        chosen = t.currentRow()
        t.setRowCount(len(traces))
        for k, trace in enumerate(traces):
            curve = trace.curve
            at = [curve.value(x) if curve is not None and x is not None else None for x in (a, b)]
            stats = curve.stats(a, b) if curve is not None and a is not None and b is not None else None
            values = at + list(stats or (None,) * 4)
            name = text_item(trace.name, tip=trace.name)
            name.setIcon(self._swatch(trace.color))
            t.setItem(k, 0, name)
            for c, v in enumerate(values, 1):
                t.setItem(k, c, _right(*("", "") if v is None else ("%.4g" % (v * trace.scale),
                                                                     "%.9g" % (v * trace.scale))))
        if 0 <= chosen < len(traces):
            t.setCurrentCell(chosen, 0)
        self.peak_btn.setEnabled(any(x.kind == "i" for x in traces))
        self.window_btn.setEnabled(a is not None and b is not None)

    @staticmethod
    def _swatch(place):
        pixmap = QtGui.QPixmap(12, 12)
        pixmap.fill(QtGui.QColor(color(place)))
        return QtGui.QIcon(pixmap)

    def peak(self):
        """Cursor 1 on the largest absolute value of a current in view."""
        traces, row = self.plot.traces, self.values.currentRow()
        chosen = [t for t in traces[row:row + 1] if row >= 0 and t.kind == "i"] or [t for t in traces if t.kind == "i"]
        found = chosen[0].curve.peak(*self.plot.view) if chosen and chosen[0].curve is not None else None
        if found is None:
            self.services.message("No current with a value in view", error=True)
            return
        self.plot.set_cursor(0, found[0])
        self.services.message("Peak of %s: %.5g (%s) at %s" % (chosen[0].name, found[1], V.NO_UNIT,
                                                               V.shown_time(self.data, found[0])))

    def add_window(self):
        """The times of the cursors as a row of run.windows; the table of the tab Run shows it at once."""
        a, b = self.plot.cursors
        if self.data is None or a is None or b is None:
            return
        binder = self.services.binder
        binder.commit()                           # a cell that is still being edited there
        try:
            row, warnings = V.window_row(self.setup, self.data, a, b)
        except FlowError as e:
            self.services.report_error("window not added", e)
            return
        rows = [list(w) for w in self.setup.run.windows] + [row]
        binder.edit("run.windows", rows)
        self.services.message("Time windows on the tab Run: row %d added, %s to %s%s" % (
            len(rows), row[0], row[1], "; " + "; ".join(warnings) if warnings else ""))

    # ================================================================ check and shape
    def check_file(self):
        """The check of the command line (--waves) for the selected file; its text goes into a dialog."""
        path, setup = self._selected(), copy.deepcopy(self.setup)
        if not path or self.task is not None:
            return

        def work(task):
            lines = []
            V.check(setup, path, lines.append, task.progress, task)
            return lines
        self._start(work, self._checked, "Checking %s…" % os.path.basename(path))

    def _checked(self, lines):
        good = lines[-1].startswith("WAVES PASS")
        self._say(lines[-1], not good)
        self.services.log(*lines)
        self.services.message(lines[-1], error=not good)
        self.services.show_text(CHECK_TITLE, "\n".join(lines), "The file was read once. The last line is the verdict. "
                                "This text is for your own screen: it has paths, signal names, values and parts of lines. "
                                "To report a file that does not fit, pass on the text of Describe file and the name of "
                                "the failed check with its line number, not the FAIL line itself.")

    def describe(self):
        path = self._selected()
        if not path:
            return
        try:
            lines = waveshape.describe(path)
        except FlowError as e:
            self.services.report_error("file not described", e)
            return
        self.services.show_text(SHAPE_TITLE, "\n".join(lines), waveshape.SHOWN)

    # ================================================================ theme
    def recolor(self):
        self.plot.update()
        self._show_values()
