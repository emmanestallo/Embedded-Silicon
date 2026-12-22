"""
runpanel.py -- run bar, run tables (one per tab) and log under the tabs, and the problems dialog. No process
and no verdict here: the window feeds the panel with the events of runner.JobRunner.
"""
import os
import time

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .widgets import LogView, button, hint, make_table, text_item

Qt = QtCore.Qt

__all__ = ["RunTable", "RunPanel", "ProblemsDialog", "STATUS_COLOR", "tail_text"]

# status -> theme colour token
STATUS_COLOR = {"queued": "dimFG", "running": "info", "ok": "success", "failed": "error", "not_started": "error",
                "unverified": "warning", "cancelled": "warning", "skipped": "warning"}
STATUS_TEXT = {"not_started": "not started"}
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


class RunTable(QtWidgets.QTableWidget):
    """One row per job: titles, status, elapsed time, result. Rows are named by a key."""
    rowActivated = QtCore.Signal(str)                # key

    def __init__(self, titles, widths, color_fn, parent=None):
        super(RunTable, self).__init__(parent)
        self.color = color_fn
        self.keys = []                               # key of each row
        self.state = {}                              # key -> status
        self.started = {}                            # key -> monotonic start time while running
        self.first = len(titles)                     # column of the status
        make_table(list(titles) + ["Status", "Elapsed", "Result"], self.first + 2, 3, self)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setTabKeyNavigation(False)
        self.setWordWrap(False)                      # a long text is cut with dots, not at a word
        for c, w in enumerate(list(widths) + [84, 64]):
            self.setColumnWidth(c, w)
        self.itemDoubleClicked.connect(lambda it: self.rowActivated.emit(self.keys[it.row()]))

    def clear_rows(self):
        self.setRowCount(0)
        self.keys, self.state, self.started = [], {}, {}

    def add(self, key, titles, row=None):
        """A queued row, at the end or before `row`."""
        row = len(self.keys) if row is None else row
        self.insertRow(row)
        self.keys.insert(row, key)
        for c in range(self.columnCount()):
            text = titles[c] if c < self.first else ""
            self.setItem(row, c, text_item(text, tip="\n".join([text] * bool(text)
                                                               + ["Double-click: checks and console log"])))
        self.set_status(key, "queued")

    def set_status(self, key, status, result=None):
        row = self.keys.index(key)
        self.state[key] = status
        self.item(row, self.first).setText(STATUS_TEXT.get(status, status))
        self._color(key)
        if status == "running":
            self.started[key] = time.monotonic()
            self.update_elapsed()
        if result is not None:
            self.started.pop(key, None)
            passed = sum(1 for c in result.checks if c.state == "PASS")
            text = result.first_error or "%d of %d checks passed" % (passed, len(result.checks))
            self.item(row, self.first + 1).setText(_fmt_elapsed(result.elapsed_s))
            self.item(row, self.first + 2).setText(text)
            self.item(row, self.first + 2).setToolTip(text)

    def update_elapsed(self):
        for key, t0 in self.started.items():
            self.item(self.keys.index(key), self.first + 1).setText(_fmt_elapsed(time.monotonic() - t0))

    def _color(self, key):
        brush = QtGui.QBrush(QtGui.QColor(self.color(STATUS_COLOR[self.state[key]])))
        self.item(self.keys.index(key), self.first).setData(Qt.ItemDataRole.ForegroundRole, brush)

    def recolor(self):
        for key in self.state:
            self._color(key)


class RunPanel(QtWidgets.QWidget):
    """Buttons, the table of the current tab ('prep' or 'run') and the log both share."""
    TEXTS = {
        "prep": ("Run steps", "Run the checked steps from top to bottom (Ctrl+R)", "Commands…",
                 "Show the commands of the checked steps and the files EMIRTool writes for them",
                 "Run folder", "Open the directory with run.json and the console logs"),
        "run": ("Run XA", "Write the deck and start the run (Ctrl+R)", "Deck…",
                "Show the deck, the command and what the run changes",
                "Output folder", "Open the output directory of the last run"),
    }

    def __init__(self, color_fn, parent=None):
        super(RunPanel, self).__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 2)
        lay.setSpacing(4)
        bar = QtWidgets.QHBoxLayout()
        self.run_btn = button("", secondary=False)
        self.stop_btn = button("Stop", tip="Stop the running job and drop the waiting ones (Ctrl+.)")
        self.commands_btn = button("")
        self.folder_btn = button("")
        for b in (self.run_btn, self.stop_btn, self.commands_btn, self.folder_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        self.stop_btn.setEnabled(False)
        lay.addLayout(bar)
        self.tables = {"prep": RunTable(["Step"], [132], color_fn),
                       "run": RunTable(["Run", "Output directory"], [84, 150], color_fn)}
        self.stack = QtWidgets.QStackedWidget()
        for table in self.tables.values():
            self.stack.addWidget(table)
        self.stack.setMinimumWidth(200)
        self.log = LogView()
        self.log.setMinimumSize(200, 56)
        split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.stack)
        split.addWidget(self.log)
        split.setSizes([620, 560])
        lay.addWidget(split, 1)
        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(500)
        self._tick.timeout.connect(self._update_elapsed)
        self._tick.start()
        self.show_tab("prep")

    def show_tab(self, which):
        run, run_tip, view, view_tip, folder, folder_tip = self.TEXTS[which]
        for b, text, tip in ((self.run_btn, run, run_tip), (self.commands_btn, view, view_tip),
                             (self.folder_btn, folder, folder_tip)):
            b.setText(text)
            b.setToolTip(tip)
        self.stack.setCurrentWidget(self.tables[which])

    def _update_elapsed(self):
        for table in self.tables.values():
            table.update_elapsed()

    def recolor(self):
        for table in self.tables.values():
            table.recolor()


class ProblemsDialog(QtWidgets.QDialog):
    """Problems and warnings; a double-click calls jump(field). Stays open and follows the edits."""

    def __init__(self, jump, parent=None):
        super(ProblemsDialog, self).__init__(parent)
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

    def show_issues(self, problems, warnings, title):
        self.setWindowTitle("Problems: %s" % title)
        self.list.clear()
        for kind, issues in (("Problem", problems), ("Warning", warnings)):
            for i in issues:
                it = QtWidgets.QListWidgetItem("%s: %s" % (kind, i.text))
                it.setData(Qt.ItemDataRole.UserRole, i.field)
                self.list.addItem(it)
        if not self.list.count():
            self.list.addItem("No problems")
