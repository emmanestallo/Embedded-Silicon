"""
runpanel.py -- run bar, run table and log under the tabs, and the problems dialog. No process and no verdict here:
the window feeds the panel with the events of runner.JobRunner.
"""
import os
import time

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .widgets import LogView, button, hint, make_table, text_item

Qt = QtCore.Qt

__all__ = ["RunPanel", "ProblemsDialog", "STATUS_COLOR", "tail_text"]

# status -> theme colour token
STATUS_COLOR = {"queued": "dimFG", "running": "info", "ok": "success", "failed": "error", "not_started": "error",
                "unverified": "warning", "cancelled": "warning", "skipped": "warning"}
STATUS_TEXT = {"not_started": "not started"}
COLS = ("Step", "Status", "Elapsed", "Result")
_TAIL_BYTES = 256 * 1024


def _fmt_elapsed(s):
    if s < 60:
        return "%.1f s" % max(0.0, s)
    m, sec = divmod(int(round(s)), 60)
    h, m = divmod(m, 60)
    return "%d:%02d:%02d" % (h, m, sec) if h else "%d:%02d" % (m, sec)


def tail_text(path, lines=200):
    """The last lines of a text file, from at most its last 256 KiB (a console log can be long)."""
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        fh.seek(max(0, size - _TAIL_BYTES))
        text = fh.read().decode("utf-8", "replace")
    return "\n".join(text.splitlines()[-lines:])


class RunPanel(QtWidgets.QWidget):
    rowActivated = QtCore.Signal(str)                # step

    def __init__(self, color_fn, parent=None):
        super(RunPanel, self).__init__(parent)
        self.color = color_fn
        self.rows = {}                               # step -> row
        self.state = {}                              # step -> status
        self.started = {}                            # step -> monotonic start time while running
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 2)
        lay.setSpacing(3)
        bar = QtWidgets.QHBoxLayout()
        self.run_btn = button("Run", secondary=False, tip="Write the config file and run the selected steps (Ctrl+R)")
        self.stop_btn = button("Stop", tip="Stop the running step and drop the waiting ones (Ctrl+.)")
        self.commands_btn = button("Commands…", tip="Show the commands of the selected steps and the config text")
        self.folder_btn = button("Run folder", tip="Open the directory with run.json and the console logs")
        for b in (self.run_btn, self.stop_btn, self.commands_btn, self.folder_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        self.stop_btn.setEnabled(False)
        lay.addLayout(bar)
        self.table = make_table(list(COLS), len(COLS) - 1, 3)
        self.table.setMaximumHeight(self.table.minimumHeight())
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        for c, w in ((0, 110), (1, 100), (2, 80)):
            self.table.setColumnWidth(c, w)
        self.table.itemDoubleClicked.connect(lambda it: self.rowActivated.emit(self.step_of(it.row())))
        lay.addWidget(self.table)
        self.log = LogView()
        self.log.setMinimumHeight(56)
        lay.addWidget(self.log, 1)
        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(500)
        self._tick.timeout.connect(self.update_elapsed)

    def step_of(self, row):
        return next((s for s, r in self.rows.items() if r == row), "")

    def begin(self, steps):
        """One queued row per (step, title) of a new run."""
        self.table.setRowCount(0)
        self.rows, self.state, self.started = {}, {}, {}
        self.table.setRowCount(len(steps))
        for row, (step, title) in enumerate(steps):
            self.rows[step] = row
            for c in range(len(COLS)):
                self.table.setItem(row, c, text_item(title if c == 0 else "", tip="Double-click: checks and console "
                                                                                  "log of the step"))
            self.set_status(step, "queued")

    def set_status(self, step, status, result=None):
        row = self.rows[step]
        self.state[step] = status
        self.table.item(row, 1).setText(STATUS_TEXT.get(status, status))
        self._color(step)
        if status == "running":
            self.started[step] = time.monotonic()
            self.update_elapsed()
            self._tick.start()
        if result is not None:
            self.started.pop(step, None)
            passed = sum(1 for c in result.checks if c.state == "PASS")
            text = result.first_error or "%d of %d checks passed" % (passed, len(result.checks))
            self.table.item(row, 2).setText(_fmt_elapsed(result.elapsed_s))
            self.table.item(row, 3).setText(text)
            self.table.item(row, 3).setToolTip(text)
        if not self.started:
            self._tick.stop()

    def update_elapsed(self):
        for step, t0 in self.started.items():
            self.table.item(self.rows[step], 2).setText(_fmt_elapsed(time.monotonic() - t0))

    def _color(self, step):
        brush = QtGui.QBrush(QtGui.QColor(self.color(STATUS_COLOR[self.state[step]])))
        self.table.item(self.rows[step], 1).setData(Qt.ItemDataRole.ForegroundRole, brush)

    def recolor(self):
        for step in self.state:
            self._color(step)


class ProblemsDialog(QtWidgets.QDialog):
    """Problems and warnings; a double-click calls jump(field). Stays open and follows the edits."""

    def __init__(self, jump, parent=None):
        super(ProblemsDialog, self).__init__(parent)
        self.setWindowTitle("Problems")
        self.resize(720, 280)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(hint("Problems block the run, warnings do not. Double-click a line to go to its field."))
        self.list = QtWidgets.QListWidget()
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(lambda it: jump(it.data(Qt.ItemDataRole.UserRole)))
        lay.addWidget(self.list, 1)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Close", self.close))
        lay.addLayout(row)

    def show_issues(self, problems, warnings):
        self.list.clear()
        for kind, issues in (("Problem", problems), ("Warning", warnings)):
            for i in issues:
                it = QtWidgets.QListWidgetItem("%s: %s" % (kind, i.text))
                it.setData(Qt.ItemDataRole.UserRole, i.field)
                self.list.addItem(it)
        if not self.list.count():
            self.list.addItem("No problems")
