"""
widgets.py -- small Qt building blocks of the setup window (no setup or deck logic here).

CheckedEdit / EngEdit   line edits that turn red (property error=true) and explain why in the tooltip
PathEdit                path field with a browse button
ElidedLabel             one-line label elided in the middle, full text in the tooltip
Section                 collapsible section with a header button
LogView                 read-only console, capped at LOG_MAX_LINES lines
Spinner                 tiny text spinner for background work
Tasks                   runs a function in a worker thread and delivers the result in the GUI thread
helpers                 exec_ shim, shortcut, flag, tables, combos, scroll pages
"""
import os
import re
import threading
import traceback

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import analyses as an
from ..units import parse_eng

Qt = QtCore.Qt
LOG_MAX_LINES = 5000
ROLE = Qt.ItemDataRole.UserRole

__all__ = ["exec_", "flag", "shortcut", "CheckedEdit", "EngEdit", "PathEdit", "ElidedLabel", "Section",
           "LogView", "Spinner", "Tasks", "check_eng", "check_int", "make_table", "check_item", "text_item",
           "combo", "set_combo_text", "combo_value", "scroll_page", "fit_table", "fit_text", "hint", "err_label", "title_label",
           "button", "tool_button", "LOG_MAX_LINES", "ROLE"]


# ======================================================================== helpers
def exec_(obj, *args):
    """QDialog.exec / QMenu.exec across PyQt5 (exec_) and PyQt6 (exec)."""
    fn = getattr(obj, "exec", None) or getattr(obj, "exec_")
    return fn(*args)


def flag(w, name, on):
    """Set a bool style property and restyle the widget only when it changes."""
    if bool(w.property(name)) != bool(on):
        w.setProperty(name, bool(on))
        st = w.style()
        st.unpolish(w)
        st.polish(w)
        w.update()


def shortcut(seq, parent, slot, context=None):
    cls = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut
    sc = cls(QtGui.QKeySequence(seq), parent)
    sc.activated.connect(slot)
    if context is not None:
        sc.setContext(context)
    return sc


def hint(text="", wrap=True):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(wrap)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lab


def err_label(text=""):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("err")
    lab.setWordWrap(True)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lab


def title_label(text):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("title")
    return lab


def button(text, slot=None, secondary=True, tip=""):
    b = QtWidgets.QPushButton(text)
    if secondary:
        b.setProperty("secondary", True)
    if tip:
        b.setToolTip(tip)
    if slot is not None:
        b.clicked.connect(lambda _=False: slot())
    return b


def tool_button(text, slot=None, tip=""):
    b = QtWidgets.QToolButton()
    b.setText(text)
    if tip:
        b.setToolTip(tip)
    if slot is not None:
        b.clicked.connect(lambda _=False: slot())
    return b


def scroll_page(widget):
    """widget inside a frameless, resizable scroll area (tabs scroll instead of clipping)."""
    sa = QtWidgets.QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    sa.setWidget(widget)
    return sa


def combo(items=(), editable=False, data=None):
    cb = QtWidgets.QComboBox()
    cb.setEditable(editable)
    for i, it in enumerate(items):
        cb.addItem(it, data[i] if data is not None else it)
    cb.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    cb.setMinimumContentsLength(4)
    return cb


def set_combo_text(cb, text, data=None):
    """Select the item whose data (or text) equals the value; editable combos take any text."""
    key = text if data is None else data
    for i in range(cb.count()):
        d = cb.itemData(i)
        if (d if d is not None else cb.itemText(i)) == key:
            cb.setCurrentIndex(i)
            if cb.isEditable():
                cb.setEditText(cb.itemText(i))
            return True
    if cb.isEditable():
        cb.setEditText(text)
        return True
    return False


def combo_value(cb, display_map=None):
    """Value of a combo: item data of the current item, or the edited text of an editable combo."""
    if cb.isEditable():
        t = cb.currentText()
        i = cb.findText(t)
        if i >= 0 and cb.itemData(i) is not None:
            return cb.itemData(i)
        if display_map and t in display_map:
            return display_map[t]
        return t
    d = cb.currentData()
    return d if d is not None else cb.currentText()


def fit_table(t, min_rows=2, max_rows=8):
    """Fixed height for min_rows..max_rows rows (more rows scroll), so tables do not eat the page."""
    n = max(min_rows, min(max_rows, t.rowCount()))
    hh = t.horizontalHeader()
    # the header's size hint can be smaller before the style sheet is applied: take the larger value
    head = max(hh.sizeHint().height(), hh.height() if hh.isVisible() else 0, t.fontMetrics().height() + 12)
    sb = max(12, t.horizontalScrollBar().sizeHint().height())
    t.setFixedHeight(head + n * t.verticalHeader().defaultSectionSize() + 2 * t.frameWidth() + sb + 4)


def fit_text(edit, min_lines=1, max_lines=4):
    """Fixed height of a QPlainTextEdit for its current number of lines (min..max)."""
    n = max(min_lines, min(max_lines, edit.document().blockCount()))
    fm = edit.fontMetrics()
    edit.setFixedHeight(int(n * fm.lineSpacing() + 2 * edit.frameWidth() + 2 * edit.document().documentMargin()
                            + 10))


def make_table(headers, stretch=None, min_rows=4, max_rows=8, fit=True):
    t = QtWidgets.QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(26)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
    t.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
                      | QtWidgets.QAbstractItemView.EditTrigger.EditKeyPressed
                      | QtWidgets.QAbstractItemView.EditTrigger.AnyKeyPressed)
    hh = t.horizontalHeader()
    hh.setHighlightSections(False)
    hh.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
    if stretch is not None:
        hh.setSectionResizeMode(stretch, QtWidgets.QHeaderView.ResizeMode.Stretch)
    if fit:
        def refit(*_a):
            try:
                fit_table(t, min_rows, max_rows)
            except RuntimeError:            # the table is being destroyed
                pass
        t.model().rowsInserted.connect(refit)
        t.model().rowsRemoved.connect(refit)
        t.model().modelReset.connect(refit)
        refit()
    else:
        t.setMinimumHeight(26 * (min_rows + 1) + 4)
    t.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
    t.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
    return t


def check_item(checked, tip=""):
    it = QtWidgets.QTableWidgetItem("")
    it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
    it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
    if tip:
        it.setToolTip(tip)
    return it


def text_item(text, editable=True, tip=""):
    it = QtWidgets.QTableWidgetItem(text)
    f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
    if editable:
        f |= Qt.ItemFlag.ItemIsEditable
    it.setFlags(f)
    if tip:
        it.setToolTip(tip)
    return it


def is_checked(item):
    return item is not None and item.checkState() == Qt.CheckState.Checked


# ======================================================================== input checks (format only)


def check_eng(text, allow_empty=True, allow_param=True):
    """None when text is an engineering number (or a parameter name / quoted expression)."""
    t = (text or "").strip()
    if not t:
        return None if allow_empty else "a value is required"
    if allow_param:                     # the deck writer's own rule (names, quoted expressions, numbers)
        return an.number_problem(t)
    try:
        parse_eng(t)
        return None
    except ValueError:
        return "%r is not a number such as 1.5, 2e-9, 10p, 3meg" % t


def check_int(text, allow_empty=True, lo=None, hi=None):
    t = (text or "").strip()
    if not t:
        return None if allow_empty else "a value is required"
    if not re.match(r"^[+-]?\d+$", t):
        return "%r is not an integer" % t
    v = int(t)
    if lo is not None and v < lo or hi is not None and v > hi:
        return "%d is outside %s..%s" % (v, lo, hi)
    return None


# ======================================================================== line edits
class CheckedEdit(QtWidgets.QLineEdit):
    """Line edit with an optional format check: red border and tooltip text while invalid.

    `edited(text)` is emitted for every user edit (not for setText).
    """
    edited = QtCore.Signal(str)

    def __init__(self, text="", check=None, placeholder="", tip="", parent=None):
        super(CheckedEdit, self).__init__(parent)
        self._check = check
        self._tip = tip
        self._msg = None
        if placeholder:
            self.setPlaceholderText(placeholder)
        self.setToolTip(tip)
        self.setText(text)
        self.textEdited.connect(self._on_edit)

    def setText(self, text):
        super(CheckedEdit, self).setText(text or "")
        self.revalidate()

    def set_check(self, check):
        self._check = check
        self.revalidate()

    def revalidate(self):
        self.set_error(self._check(self.text()) if self._check else None)

    def set_error(self, msg):
        self._msg = msg or None
        flag(self, "error", bool(msg))
        tip = self._tip
        if msg:
            tip = (tip + "\n\n" if tip else "") + "Problem: " + msg
        self.setToolTip(tip)

    def set_tip(self, tip):
        self._tip = tip
        self.set_error(self._msg)

    def error(self):
        return self._msg

    def valid(self):
        return self._msg is None

    def _on_edit(self, text):
        self.revalidate()
        self.edited.emit(text)


class EngEdit(CheckedEdit):
    """Engineering-notation field: 20u 1.5m 440mV 100n 3meg (M = milli, meg = 1e6)."""

    def __init__(self, text="", allow_empty=True, allow_param=True, placeholder="", tip="", parent=None):
        super(EngEdit, self).__init__(text, lambda t: check_eng(t, allow_empty, allow_param), placeholder,
                                      tip, parent)


class PathEdit(QtWidgets.QWidget):
    """Path field + browse button. `changed(path)` after editing finished or a browse."""
    changed = QtCore.Signal(str)

    def __init__(self, path="", mode="file", caption="Choose a file", filter_="All files (*)", parent=None):
        super(PathEdit, self).__init__(parent)
        self.mode, self.caption, self.filter = mode, caption, filter_
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.edit = QtWidgets.QLineEdit(path)
        self.edit.setToolTip(path)
        self.btn = tool_button("Browse…", self.browse, "Choose with a file dialog")
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.btn)
        self.edit.editingFinished.connect(self._finished)
        self._last = path

    def text(self):
        return self.edit.text().strip()

    def setText(self, path):
        self.edit.setText(path or "")
        self.edit.setToolTip(path or "")
        self._last = path or ""

    def _finished(self):
        t = self.text()
        if t != self._last:
            self._last = t
            self.edit.setToolTip(t)
            self.changed.emit(t)

    def browse(self):
        start = self.text() or os.getcwd()
        if self.mode == "dir":
            p = QtWidgets.QFileDialog.getExistingDirectory(self, self.caption, start)
        else:
            p = QtWidgets.QFileDialog.getOpenFileName(self, self.caption, start, self.filter)
            p = p[0] if isinstance(p, tuple) else p
        if p:
            self.setText(p)
            self.changed.emit(p)


class ElidedLabel(QtWidgets.QLabel):
    """One-line label elided in the middle; the full text is in the tooltip."""

    def __init__(self, text="", parent=None):
        super(ElidedLabel, self).__init__(parent)
        self._full = ""
        self.setMinimumWidth(40)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._elide()

    def full_text(self):
        return self._full

    def resizeEvent(self, ev):
        super(ElidedLabel, self).resizeEvent(ev)
        self._elide()

    def _elide(self):
        fm = self.fontMetrics()
        super(ElidedLabel, self).setText(fm.elidedText(self._full, Qt.TextElideMode.ElideMiddle,
                                                       max(20, self.width() - 2)))


class Section(QtWidgets.QWidget):
    """Collapsible section: a header button with an arrow and the body below it."""
    toggled = QtCore.Signal(bool)

    def __init__(self, title, body, expanded=True, parent=None):
        super(Section, self).__init__(parent)
        self.body = body
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.head = QtWidgets.QToolButton()
        self.head.setText(title)
        self.head.setCheckable(True)
        self.head.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.head.setStyleSheet("QToolButton { font-weight: bold; border: none; }")
        self.head.toggled.connect(self.set_expanded)
        row.addWidget(self.head)
        self.extra = QtWidgets.QHBoxLayout()
        self.extra.setContentsMargins(0, 0, 0, 0)
        row.addLayout(self.extra)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(body, 1)
        self.head.setChecked(expanded)
        self.set_expanded(expanded)

    def set_title(self, title):
        self.head.setText(title)

    def add_header_widget(self, w):
        self.extra.addWidget(w)

    def set_expanded(self, on):
        if self.head.isChecked() != bool(on):
            self.head.setChecked(bool(on))
            return
        self.head.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(bool(on))
        self.toggled.emit(bool(on))

    def expanded(self):
        return self.head.isChecked()


class LogView(QtWidgets.QPlainTextEdit):
    """Read-only console capped at LOG_MAX_LINES lines (oldest lines drop out)."""

    def __init__(self, parent=None):
        super(LogView, self).__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(LOG_MAX_LINES)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText("Simulator console output and tool messages appear here.")

    def add(self, text):
        for line in str(text).splitlines() or [""]:
            self.appendPlainText(line)

    def lines(self):
        return self.toPlainText().splitlines()


class Spinner(QtWidgets.QLabel):
    """Text spinner for background work; stop(text) shows a final symbol."""
    FRAMES = "|/-\\"

    def __init__(self, parent=None):
        super(Spinner, self).__init__(parent)
        self._i = 0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._tick)
        self.setFixedWidth(18)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def start(self, tip="working…"):
        self.setToolTip(tip)
        self._timer.start()
        self._tick()

    def stop(self, text="", tip=""):
        self._timer.stop()
        self.setText(text)
        self.setToolTip(tip)

    def running(self):
        return self._timer.isActive()

    def _tick(self):
        self._i = (self._i + 1) % len(self.FRAMES)
        self.setText(self.FRAMES[self._i])


# ======================================================================== background work
class Tasks(QtCore.QObject):
    """run(fn, on_done, on_error): fn() in a daemon thread; callbacks in the GUI thread.

    on_error(exc, traceback_text); without on_error the `failed` signal carries (title, text).
    """
    _done = QtCore.Signal(object)
    failed = QtCore.Signal(str, str)

    def __init__(self, parent=None):
        super(Tasks, self).__init__(parent)
        self.pending = 0
        self._done.connect(self._deliver)

    def run(self, fn, on_done=None, on_error=None, title="background task"):
        self.pending += 1

        def work():
            try:
                res = (True, fn())
            except Exception as e:                       # delivered to the GUI thread
                res = (False, (e, traceback.format_exc()))
            try:
                self._done.emit((res, on_done, on_error, title))
            except RuntimeError:                         # the window is gone
                pass
        threading.Thread(target=work, name="hspicetool-" + title.replace(" ", "-"), daemon=True).start()

    def _deliver(self, payload):
        (ok, value), on_done, on_error, title = payload
        self.pending -= 1
        try:
            if ok:
                if on_done is not None:
                    on_done(value)
            elif on_error is not None:
                on_error(value[0], value[1])
            else:
                self.failed.emit("%s: %s" % (title, value[0]), value[1])
        except Exception as e:                           # a callback must not kill the event loop
            self.failed.emit("%s: %s" % (title, e), traceback.format_exc())
