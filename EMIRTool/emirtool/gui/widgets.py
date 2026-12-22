"""
widgets.py -- small Qt building blocks (no setup, command or cfg logic here).

FieldEdit      line edit that turns red (property error=true) and explains why in the tooltip
ElidedLabel    one-line label elided in the middle, full text in the tooltip
Preview        read-only, wrapped, selectable monospace text with a Copy button
LogView        read-only console, capped at LOG_MAX_LINES lines
TextDialog     read-only text with a Copy button
helpers        exec_ shim, shortcut, flag, labels, buttons, tables
"""
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
LOG_MAX_LINES = 5000
ROW_HEIGHT = 22

__all__ = ["exec_", "flag", "shortcut", "hint", "button", "tool_button", "scroll_page", "make_table", "text_item",
           "set_problem", "FieldEdit", "ElidedLabel", "Preview", "LogView", "TextDialog", "LOG_MAX_LINES",
           "ROW_HEIGHT"]


# ======================================================================== helpers
def exec_(obj, *args):
    """QDialog.exec / QApplication.exec across PyQt5 (exec_) and PyQt6 (exec)."""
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


def set_problem(w, text, tip=""):
    """Error look and tooltip of a widget: `tip`, then the problem (none for an empty text)."""
    flag(w, "error", bool(text))
    w.setToolTip("\n\n".join(t for t in (tip, "Problem: " + text if text else "") if t))


def shortcut(seq, parent, slot):
    cls = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut
    sc = cls(QtGui.QKeySequence(seq), parent)
    sc.activated.connect(slot)
    return sc


def hint(text="", wrap=True):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(wrap)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lab


def button(text, slot=None, secondary=True, tip=""):
    b = QtWidgets.QPushButton(text)
    if secondary:
        b.setProperty("secondary", True)
    b.setToolTip(tip)
    if slot is not None:
        b.clicked.connect(lambda _=False: slot())
    return b


def tool_button(text, slot=None, tip="", secondary=False):
    b = QtWidgets.QToolButton()
    b.setText(text)
    b.setFocusPolicy(Qt.FocusPolicy.StrongFocus)          # reachable with Tab, as every other control
    if secondary:
        b.setProperty("secondary", True)
    b.setToolTip(tip)
    if slot is not None:
        b.clicked.connect(lambda _=False: slot())
    return b


def scroll_page(widget):
    """widget inside a frameless, resizable scroll area (a small window scrolls instead of clipping)."""
    sa = QtWidgets.QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    sa.setWidget(widget)
    return sa


def make_table(headers, stretch, rows, table=None):
    """Table with whole-row selection and a minimum height for `rows` rows; column `stretch` takes the free width."""
    t = table or QtWidgets.QTableWidget()
    t.setColumnCount(len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setMinimumSectionSize(ROW_HEIGHT)
    t.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    hh = t.horizontalHeader()
    hh.setHighlightSections(False)
    hh.setFixedHeight(ROW_HEIGHT + 2)
    hh.setSectionResizeMode(stretch, QtWidgets.QHeaderView.ResizeMode.Stretch)
    t.setMinimumHeight(ROW_HEIGHT * (rows + 1) + 2 + 2 * t.frameWidth())
    t.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
    return t


def text_item(text, editable=False, tip=""):
    it = QtWidgets.QTableWidgetItem(text)
    f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
    if editable:
        f |= Qt.ItemFlag.ItemIsEditable
    it.setFlags(f)
    it.setToolTip(tip)
    return it


# ======================================================================== widgets
class FieldEdit(QtWidgets.QLineEdit):
    """Line edit of one setup field; `textEdited` is the user's edit, setText is not."""

    def __init__(self, tip="", placeholder="", parent=None):
        super(FieldEdit, self).__init__(parent)
        self.tip = tip
        self.setPlaceholderText(placeholder)
        self.setMinimumWidth(56)
        set_problem(self, "", tip)

    def sizeHint(self):
        """Narrow, so that the stretch factors of the layout alone share the width out."""
        return QtCore.QSize(self.minimumWidth(), super(FieldEdit, self).sizeHint().height())

    def set_problem(self, text):
        """Problem of the field; a text that is wider than the field is repeated in the tooltip."""
        wide = self.fontMetrics().boundingRect(self.text()).width() > self.width() - 14
        set_problem(self, text, "\n\n".join(t for t in (self.text() if wide else "", self.tip) if t))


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
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle,
                                                   max(20, self.width() - 2)))


class Preview(QtWidgets.QWidget):
    """Read-only text of the generator; `lines` fixes the height, None lets it grow."""

    def __init__(self, lines=None, wrap=True, copy_tip="", parent=None):
        super(Preview, self).__init__(parent)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.edit = QtWidgets.QPlainTextEdit()
        self.edit.setReadOnly(True)
        self.edit.setTabChangesFocus(True)
        mode = QtWidgets.QPlainTextEdit.LineWrapMode
        self.edit.setLineWrapMode(mode.WidgetWidth if wrap else mode.NoWrap)
        self.edit.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        if wrap:
            self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.edit.document().setDocumentMargin(2)
        if lines:
            self.edit.setFixedHeight(int(lines * QtGui.QFontMetrics(self.font()).lineSpacing() + 8))
        lay.addWidget(self.edit, 1)
        self.copy_btn = tool_button("Copy", self.copy, copy_tip, True)
        lay.addWidget(self.copy_btn, 0, Qt.AlignmentFlag.AlignTop)

    def set_text(self, text, ok=True):
        """ok=False: the text is a message, there is nothing to copy."""
        if text != self.edit.toPlainText():             # keeps a selection the user made
            self.edit.setPlainText(text)
        self.copy_btn.setEnabled(ok)

    def text(self):
        return self.edit.toPlainText()

    def copy(self):
        QtWidgets.QApplication.clipboard().setText(self.text())


class LogView(QtWidgets.QPlainTextEdit):
    """Read-only console capped at LOG_MAX_LINES lines (the oldest lines drop out)."""

    def __init__(self, parent=None):
        super(LogView, self).__init__(parent)
        self.setReadOnly(True)
        self.setTabChangesFocus(True)
        self.setMaximumBlockCount(LOG_MAX_LINES)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText("Commands, console output, checks and messages of the tool appear here.")
        self.document().setDocumentMargin(2)        # after the placeholder: set before, Qt does not draw that text
        self._follow = True                         # the last line is in view: keep it there
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        bar.rangeChanged.connect(self._range_changed)

    def _scrolled(self, value):
        self._follow = value >= self.verticalScrollBar().maximum()

    def _range_changed(self, low, high):
        if self._follow:
            self.verticalScrollBar().setValue(high)

    def add(self, lines):
        """Append lines in one step (one call per line would be slow for a chatty command). The view follows the
        end unless the user has scrolled up."""
        if lines:
            follow = self._follow
            self.appendPlainText("\n".join(lines[-LOG_MAX_LINES:]))
            if follow:
                self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
                self._follow = True

    def lines(self):
        return self.toPlainText().splitlines()


class TextDialog(QtWidgets.QDialog):
    """Read-only text with a Copy button."""

    def __init__(self, title, text, parent=None, note=""):
        super(TextDialog, self).__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 480)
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
