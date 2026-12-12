"""
runpanel.py -- run bar, run table, log, deck preview dialog, text dialog, problems dialog.

The run table shows one row per run: label, status (queued / running / ok / failed / cancelled /
not started, as text and colour), elapsed time, errors, warnings and the first error line.
The deck dialog shows the deck text of the chosen run as deck.build_deck(...) makes it (timestamp=False, so
the text is reproducible; deck.deck_preview: every deck part one after another, each under a comment
header naming its file, when the run has several), its rewrite report and its problems. The run table has
one row per simulator job (one per deck part of a run).
"""
import time

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from ..deck import deck_preview
from .widgets import LogView, Section, button, combo, hint, make_table, text_item

Qt = QtCore.Qt

__all__ = ["RunPanel", "DeckDialog", "TextDialog", "ProblemsDialog", "STATUS_COLOR"]

# status -> theme colour token
STATUS_COLOR = {"queued": "dimFG", "running": "info", "ok": "success", "failed": "error", "cancelled": "warning",
                "not_started": "error", "writing": "dimFG"}
STATUS_TEXT = {"not_started": "not started"}
COLS = ("Run", "Status", "Elapsed", "Errors", "Warnings", "First error")


def _fmt_elapsed(s):
    if s is None:
        return ""
    s = max(0.0, float(s))
    if s < 10:
        return "%.1f s" % s
    if s < 60:
        return "%.0f s" % s
    m, sec = divmod(int(round(s)), 60)
    if m < 60:
        return "%d:%02d" % (m, sec)
    h, m = divmod(m, 60)
    return "%d:%02d:%02d" % (h, m, sec)


class RunPanel(QtWidgets.QWidget):
    """Bar (Run, Stop, Deck…, Waveforms, Output folder, open-on-finish) + run table + log."""
    rowActivated = QtCore.Signal(str)
    contextAction = QtCore.Signal(str, str)        # action ('folder' | 'deck' | 'rerun' | 'lis'), label

    def __init__(self, color_fn, parent=None):
        super(RunPanel, self).__init__(parent)
        self.color = color_fn
        self.rows = {}                 # label -> row
        self.started = {}              # label -> monotonic start time
        self.state = {}                # label -> status
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 2)
        lay.setSpacing(3)
        bar = QtWidgets.QHBoxLayout()
        self.run_btn = button("Run", secondary=False)
        self.run_btn.setToolTip("Write the decks and run them (Ctrl+R)")
        self.stop_btn = button("Stop", tip="Stop the running simulations (Ctrl+.)")
        self.deck_btn = button("Deck…", tip="Show the deck of a run (Ctrl+D)")
        self.wave_btn = button("Waveforms", tip="Open the waveform viewer on output/ (Ctrl+W)")
        self.folder_btn = button("Output folder", tip="Open <netlist dir>/output")
        self.open_after = QtWidgets.QCheckBox("Open waveforms when the run finishes")
        for w in (self.run_btn, self.stop_btn, self.deck_btn, self.wave_btn, self.folder_btn):
            bar.addWidget(w)
        bar.addWidget(self.open_after)
        bar.addStretch(1)
        self.stop_btn.setEnabled(False)
        lay.addLayout(bar)

        self.table = make_table(list(COLS), stretch=5, min_rows=1, fit=False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        for c, w in ((0, 170), (1, 90), (2, 64), (3, 52), (4, 66)):
            self.table.setColumnWidth(c, w)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.itemDoubleClicked.connect(lambda it: self.rowActivated.emit(self.label_of(it.row())))
        self.table_section = Section("Runs", self.table, expanded=False)
        self.summary = QtWidgets.QLabel("")
        self.table_section.add_header_widget(self.summary)
        lay.addWidget(self.table_section, 1)

        self.log = LogView()
        self.log.setMinimumHeight(60)
        self.log_section = Section("Log", self.log, expanded=False)
        self.clear_btn = QtWidgets.QToolButton()
        self.clear_btn.setText("Clear")
        self.clear_btn.clicked.connect(self.log.clear)
        self.log_section.extra.addStretch(1)
        self.log_section.add_header_widget(self.clear_btn)
        lay.addWidget(self.log_section, 1)
        self._lay = lay
        lay.addStretch(0)
        for sec in (self.table_section, self.log_section):
            sec.toggled.connect(lambda _on: self._stretch())
        self._stretch()
        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self.update_elapsed)

    def _stretch(self):
        """Only open sections take the free height, so a closed one sits right under the one above."""
        lay = self._lay
        t, g = self.table_section.expanded(), self.log_section.expanded()
        lay.setStretchFactor(self.table_section, 1 if t else 0)
        lay.setStretchFactor(self.log_section, 1 if g else 0)
        lay.setStretch(lay.count() - 1, 0 if (t or g) else 1)

    # ---- table
    def label_of(self, row):
        it = self.table.item(row, 0)
        return it.text() if it is not None else ""

    def clear(self):
        self.table.setRowCount(0)
        self.rows, self.started, self.state = {}, {}, {}
        self.summary.setText("")

    def add_run(self, label, status="queued"):
        if label in self.rows:
            r = self.rows[label]
        else:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.rows[label] = r
            for c in range(len(COLS)):
                self.table.setItem(r, c, text_item("", False))
            self.table.item(r, 0).setText(label)
        for c in (2, 3, 4, 5):
            self.table.item(r, c).setText("")
        self.started.pop(label, None)
        self.set_status(label, status)
        return r

    def set_status(self, label, status, result=None):
        r = self.rows.get(label)
        if r is None:
            r = self.add_run(label, status)
        self.state[label] = status
        it = self.table.item(r, 1)
        it.setText(STATUS_TEXT.get(status, status))
        it.setData(Qt.ItemDataRole.ForegroundRole, QtGui.QBrush(QtGui.QColor(self.color(STATUS_COLOR.get(status,
                                                                                                        "fg")))))
        if status == "running":
            self.started[label] = time.monotonic()
            if not self._tick.isActive():
                self._tick.start()
        if result is not None:
            self.table.item(r, 2).setText(_fmt_elapsed(result.elapsed_s))
            self.table.item(r, 3).setText(str(result.n_errors))
            self.table.item(r, 4).setText(str(result.n_warnings))
            fe = result.first_error or ""
            self.table.item(r, 5).setText(fe)
            self.table.item(r, 5).setToolTip(fe)
            self.started.pop(label, None)
        if not any(s == "running" for s in self.state.values()):
            self._tick.stop()

    def status_of(self, label):
        r = self.rows.get(label)
        return self.table.item(r, 1).text() if r is not None else None

    def cell(self, label, col):
        r = self.rows.get(label)
        return self.table.item(r, col).text() if r is not None else None

    def update_elapsed(self):
        now = time.monotonic()
        for label, t0 in self.started.items():
            r = self.rows.get(label)
            if r is not None:
                self.table.item(r, 2).setText(_fmt_elapsed(now - t0))

    def recolor(self):
        for label, st in self.state.items():
            r = self.rows[label]
            self.table.item(r, 1).setData(Qt.ItemDataRole.ForegroundRole,
                                          QtGui.QBrush(QtGui.QColor(self.color(STATUS_COLOR.get(st, "fg")))))

    def _menu(self, pos):
        it = self.table.itemAt(pos)
        if it is None:
            return
        label = self.label_of(it.row())
        m = QtWidgets.QMenu(self)
        for key, text in (("lis", "Open listing (.lis)"), ("folder", "Open folder"), ("deck", "Show deck"),
                          ("rerun", "Rerun this run")):
            a = m.addAction(text)
            a.triggered.connect(lambda _c=False, k=key: self.contextAction.emit(k, label))
        from .widgets import exec_
        exec_(m, self.table.viewport().mapToGlobal(pos))


class TextDialog(QtWidgets.QDialog):
    """Read-only text (a listing) with a Copy button."""

    def __init__(self, title, text, parent=None, note=""):
        super(TextDialog, self).__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 560)
        lay = QtWidgets.QVBoxLayout(self)
        if note:
            lay.addWidget(hint(note))
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setPlainText(text)
        lay.addWidget(self.text, 1)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Copy", lambda: QtWidgets.QApplication.clipboard().setText(self.text.toPlainText())))
        row.addWidget(button("Close", self.accept))
        lay.addLayout(row)


class DeckDialog(QtWidgets.QDialog):
    """Run selector + the deck text of that run as build_deck returns it, its report and problems."""

    def __init__(self, runs, build, parent=None, select=None):
        """runs: [RunSpec]; build(run) -> DeckResult."""
        super(DeckDialog, self).__init__(parent)
        self.setWindowTitle("Deck")
        self.resize(820, 640)
        self.runs, self.build = list(runs), build
        self.result = None
        lay = QtWidgets.QVBoxLayout(self)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Run"))
        self.sel = combo([r.label for r in self.runs])
        self.sel.setMinimumContentsLength(24)
        row.addWidget(self.sel, 1)
        self.copy_btn = button("Copy", self.copy, tip="Copy the deck text")
        row.addWidget(self.copy_btn)
        lay.addLayout(row)
        split = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        split.addWidget(self.text)
        self.info = QtWidgets.QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        split.addWidget(self.info)
        split.setSizes([460, 140])
        lay.addWidget(split, 1)
        lay.addWidget(hint("The deck as written for the run, without the '* generated <time>' line that the "
                           "written file carries. A run whose setup repeats an analysis type has several decks, "
                           "shown one after another."))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)
        self.sel.currentIndexChanged.connect(self.show_run)
        if select is not None:
            labels = [r.label for r in self.runs]
            if select in labels:
                self.sel.setCurrentIndex(labels.index(select))
        self.show_run(self.sel.currentIndex())

    def show_run(self, i):
        if not 0 <= i < len(self.runs):
            self.text.setPlainText("(no run: every corner is disabled)")
            self.info.setPlainText("")
            return
        try:
            self.result = self.build(self.runs[i])
        except Exception as e:
            self.result = None
            self.text.setPlainText("")
            self.info.setPlainText("cannot build the deck: %s" % e)
            return
        self.text.setPlainText(deck_preview(self.result))
        info = []
        if self.result.problems:
            info.append("Problems (the run will not start):")
            info += ["  " + p for p in self.result.problems]
        if self.result.notes:
            info.append("Notes:")
            info += ["  " + n for n in self.result.notes]
        info.append("Netlist rewrite report:")
        info += ["  " + str(c) for c in self.result.report] or ["  (no change)"]
        self.info.setPlainText("\n".join(info))

    def deck_text(self):
        return self.text.toPlainText()

    def copy(self):
        QtWidgets.QApplication.clipboard().setText(deck_preview(self.result) if self.result is not None else "")


class ProblemsDialog(QtWidgets.QDialog):
    """List of deck problems; double-click calls jump(problem)."""

    def __init__(self, problems, jump, parent=None):
        super(ProblemsDialog, self).__init__(parent)
        self.setWindowTitle("Problems")
        self.resize(640, 360)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(hint("Problems of the decks over all runs. Double-click a line to go to the setting."))
        self.list = QtWidgets.QListWidget()
        self.list.setWordWrap(True)
        for p in problems:
            runs = p.get("runs", [])
            text = p["text"] + (("   [%s]" % (runs[0] if len(runs) == 1 else "%d runs" % len(runs))) if runs else "")
            it = QtWidgets.QListWidgetItem(text)
            it.setToolTip(", ".join(runs))
            it.setData(Qt.ItemDataRole.UserRole, p["text"])
            self.list.addItem(it)
        if not problems:
            self.list.addItem("No problem: the decks of all runs are complete.")
        self.list.itemDoubleClicked.connect(lambda it: (jump(it.data(Qt.ItemDataRole.UserRole))
                                                        if it.data(Qt.ItemDataRole.UserRole) else None))
        lay.addWidget(self.list, 1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
