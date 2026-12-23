"""
widgets.py -- small Qt building blocks (no setup or command logic here).

FieldEdit, PickEdit, TextBox, CheckField, ChoiceField, RadioField, RowsField
               editors of one setup field, all with edited(value), set_value(value) and set_problem(text): the
               property error=true turns them red, the tooltip explains why
EditTable      table whose open cell editor can be taken over
FileState      path of a file and its state on one line
Section        titled block that can be folded away
ElidedLabel    one-line label elided in the middle, full text in the tooltip
Preview        read-only, wrapped, selectable monospace text with a Copy button
LogView        read-only console, capped at LOG_MAX_LINES lines
TextDialog     read-only text with a Copy button
helpers        exec_ shim, shortcut, flag, labels, buttons, tables
"""
from .qt import QtCore, QtGui, QtWidgets, Signal

Qt = QtCore.Qt
LOG_MAX_LINES = 5000
ROW_HEIGHT = 22

__all__ = ["exec_", "flag", "shortcut", "hint", "button", "tool_button", "scroll_page", "make_table", "text_item",
           "set_problem", "FieldEdit", "PickEdit", "TextBox", "CheckField", "ChoiceField", "RadioField", "EditTable",
           "RowsField", "FileState", "Section", "ElidedLabel", "Preview", "LogView", "TextDialog", "LOG_MAX_LINES",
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
    """Line edit of one setup field; `edited` is the user's edit, set_value is not."""
    edited = Signal(object)

    def __init__(self, tip="", placeholder="", parent=None):
        super(FieldEdit, self).__init__(parent)
        self.textEdited.connect(self.edited.emit)
        self.tip = tip
        self.setPlaceholderText(placeholder)
        self.setMinimumWidth(56)
        set_problem(self, "", tip)

    def sizeHint(self):
        """Narrow, so that the stretch factors of the layout alone share the width out."""
        return QtCore.QSize(self.minimumWidth(), super(FieldEdit, self).sizeHint().height())

    def set_value(self, text):
        if text != self.text():
            self.setText(text)
            self.setCursorPosition(0)

    def set_problem(self, text):
        """Problem of the field; a text that is wider than the field is repeated in the tooltip."""
        wide = self.fontMetrics().boundingRect(self.text()).width() > self.width() - 14
        set_problem(self, text, "\n\n".join(t for t in (self.text() if wide else "", self.tip) if t))


def draw_arrow(w):
    """The arrow of a drop-down at the right end of a widget, in the colour of its text."""
    p = QtGui.QPainter(w)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    p.setPen(QtGui.QPen(w.palette().color(QtGui.QPalette.ColorRole.Text), 1.4))
    x, y = w.width() - 13, w.height() / 2.0
    p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x - 4, y - 2), QtCore.QPointF(x, y + 2),
                                    QtCore.QPointF(x + 4, y - 2)]))
    p.end()


class PickEdit(FieldEdit):
    """Editable drop-down: a line edit with a list of names. Typing shows the names that contain the text (any case);
    the arrow, or the key Down, shows all of them. Any text is accepted. An editable QComboBox is not used: when it is
    left, it replaces the text by an entry that differs from it in case only."""
    ARROW = 18                                      # width of the arrow at the right end

    def __init__(self, opening=lambda: None, tip="", placeholder="", parent=None):
        super(PickEdit, self).__init__(tip, placeholder, parent)
        self.opening = opening
        self.setTextMargins(0, 0, self.ARROW - 4, 0)
        self.setMouseTracking(True)
        self.names = []
        self.model = QtCore.QStringListModel(self)
        self.matches = QtWidgets.QCompleter(self.model, self)     # not setCompleter: that would put a name into the
        self.matches.setWidget(self)                              # field while the user only moves over the list
        self.matches.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.matches.setFilterMode(Qt.MatchFlag.MatchContains)
        self.matches.setMaxVisibleItems(16)
        self.matches.popup().setUniformItemSizes(True)
        self.matches.activated[str].connect(self._picked)
        self.textEdited.connect(self._filter)

    def set_names(self, names):
        names = list(names)
        if names != self.names:
            self.names = names
            self.model.setStringList(names)

    def _show(self, prefix):
        """Open the list with the names that contain prefix; wide enough for the longest name."""
        popup = self.matches.popup()
        self.matches.setCompletionPrefix(prefix)
        if not self.matches.completionCount():
            popup.hide()
            return
        widest = popup.fontMetrics().horizontalAdvance(max(self.names, key=len)) + 34
        self.matches.complete(QtCore.QRect(0, 0, max(self.width(), min(widest, 600)), self.height()))

    def _filter(self, text):
        if text and [n for n in self.names if text.lower() in n.lower()] != [text]:
            self._show(text)
        else:
            self.matches.popup().hide()

    def open_list(self):
        """The whole list, read again, at the name that is entered."""
        self.opening()
        self.setFocus()
        self._show("")
        if self.text() in self.names:
            popup = self.matches.popup()
            popup.setCurrentIndex(self.matches.completionModel().index(self.names.index(self.text()), 0))
            popup.scrollTo(popup.currentIndex())

    def _picked(self, name):
        self.setText(name)
        self.edited.emit(name)

    def _on_arrow(self, ev):
        return ev.pos().x() >= self.width() - self.ARROW

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self._on_arrow(ev):
            self.open_list()
        else:
            super(PickEdit, self).mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        self.setCursor(Qt.CursorShape.ArrowCursor if self._on_arrow(ev) else Qt.CursorShape.IBeamCursor)
        super(PickEdit, self).mouseMoveEvent(ev)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key.Key_Down and not self.matches.popup().isVisible():
            self.open_list()
        else:
            super(PickEdit, self).keyPressEvent(ev)

    def paintEvent(self, ev):
        super(PickEdit, self).paintEvent(ev)
        draw_arrow(self)


class TextBox(QtWidgets.QPlainTextEdit):
    """Small multi-line edit of `lines` lines."""
    edited = Signal(object)

    def __init__(self, tip="", placeholder="", lines=3, parent=None):
        super(TextBox, self).__init__(parent)
        self.tip = tip
        self.setTabChangesFocus(True)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText(placeholder)
        self.setFixedHeight(int(lines * QtGui.QFontMetrics(self.font()).lineSpacing() + 14))
        self.setMinimumWidth(56)
        self.setObjectName("field")
        self.textChanged.connect(lambda: self.edited.emit(self.toPlainText()))
        set_problem(self, "", tip)

    def set_value(self, text):
        if text != self.toPlainText():
            old = self.blockSignals(True)
            self.setPlainText(text)
            self.blockSignals(old)

    def set_problem(self, text):
        set_problem(self, text, self.tip)


class CheckField(QtWidgets.QCheckBox):
    edited = Signal(object)

    def __init__(self, text, tip="", parent=None):
        super(CheckField, self).__init__(text, parent)
        self.tip = tip
        self.toggled.connect(self.edited.emit)
        set_problem(self, "", tip)

    def set_value(self, on):
        old = self.blockSignals(True)
        self.setChecked(bool(on))
        self.blockSignals(old)

    def set_problem(self, text):
        set_problem(self, text, self.tip)


class ChoiceField(QtWidgets.QComboBox):
    """One of a few words. The mouse wheel scrolls the form, not the choice."""
    edited = Signal(object)

    def __init__(self, choices, tip="", parent=None):
        super(ChoiceField, self).__init__(parent)
        self.tip = tip
        self.addItems(choices)
        self.activated.connect(lambda _=0: self.edited.emit(self.currentText()))
        set_problem(self, "", tip)

    def wheelEvent(self, ev):
        ev.ignore()

    def paintEvent(self, ev):
        """The style sheet removes the arrow of the style: draw one, in the colour of the text."""
        super(ChoiceField, self).paintEvent(ev)
        draw_arrow(self)

    def set_value(self, text):
        if self.findText(text) < 0:                    # a hand-edited setup: shown, and reported as a problem
            self.addItem(text)
        self.setCurrentIndex(self.findText(text))

    def set_problem(self, text):
        set_problem(self, text, self.tip)


class RadioField(QtWidgets.QWidget):
    """One of [(value, title, explanation)] as radio buttons."""
    edited = Signal(object)

    def __init__(self, choices, tip="", parent=None):
        super(RadioField, self).__init__(parent)
        self.tip = tip
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        self.group = QtWidgets.QButtonGroup(self)
        self.buttons = {}
        for row, (value, title, text) in enumerate(choices):
            b = self.buttons[value] = QtWidgets.QRadioButton(title)
            b.setObjectName("mode")
            self.group.addButton(b)
            grid.addWidget(b, row, 0)
            grid.addWidget(hint(text), row, 1)
            b.clicked.connect(lambda _=False, v=value: self.edited.emit(v))
        set_problem(self, "", tip)

    def set_value(self, value):
        if value in self.buttons:
            self.buttons[value].setChecked(True)

    def set_problem(self, text):
        set_problem(self, text, self.tip)


class EditTable(QtWidgets.QTableWidget):
    def editors(self):
        """Open cell editors (a closed one stays a hidden child until the event loop deletes it)."""
        return [e for e in self.viewport().findChildren(QtWidgets.QLineEdit) if not e.isHidden()]

    def commit(self):
        """Close an open cell editor and keep its text."""
        for editor in self.editors():
            self.commitData(editor)
            self.closeEditor(editor, QtWidgets.QAbstractItemDelegate.EndEditHint.NoHint)


class RowsField(QtWidgets.QWidget):
    """Table of a setup field that is a list of rows, with Add and Remove. columns: [(title, new value), ...]; a bool
    as new value makes a check box column."""
    edited = Signal(object)

    def __init__(self, columns, tip="", rows=3, error_color=lambda: "red", parent=None):
        super(RowsField, self).__init__(parent)
        self.columns, self.tip, self.error_color = columns, tip, error_color
        self.values = []
        self.setToolTip(tip)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.table = make_table([c[0] for c in columns], len(columns) - 1, rows, EditTable())
        self.table.setMaximumHeight(self.table.minimumHeight())
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setTabKeyNavigation(False)
        self.table.itemChanged.connect(self._item_changed)
        lay.addWidget(self.table, 1)
        self.side = QtWidgets.QVBoxLayout()
        self.side.setSpacing(4)
        lay.addLayout(self.side)
        self.add_btn = self.add_button("Add", self.add, "Add a row below the selected one")
        self.remove_btn = self.add_button("Remove", self.remove, "Remove the selected row")
        self.side.addStretch(1)

    def add_button(self, text, slot, tip):
        b = tool_button(text, slot, tip, True)
        b.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        count = self.side.count()
        self.side.insertWidget(count - 1 if count and self.side.itemAt(count - 1).spacerItem() else count, b)
        return b

    def set_value(self, rows):
        self.values = [list(r) for r in rows]
        old = self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(self.values):
            for c, value in enumerate(row):
                it = text_item("" if isinstance(value, bool) else value, not isinstance(value, bool))
                if isinstance(value, bool):
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)
                self.table.setItem(r, c, it)
        self.table.blockSignals(old)

    def _item_changed(self, it):
        old = self.values[it.row()][it.column()]
        new = it.checkState() == Qt.CheckState.Checked if isinstance(old, bool) else it.text().strip()
        if new != old:
            self.values[it.row()][it.column()] = new
            self.edited.emit([list(r) for r in self.values])

    def commit(self):
        self.table.commit()

    def replace(self, rows, select=-1):
        self.set_value(rows)
        if 0 <= select < len(rows):
            self.table.setCurrentCell(select, 0)
        self.edited.emit([list(r) for r in self.values])

    def add(self):
        self.commit()
        row = self.table.currentRow() + 1 if self.table.currentRow() >= 0 else len(self.values)
        self.replace(self.values[:row] + [[c[1] for c in self.columns]] + self.values[row:], row)
        self.table.editItem(self.table.item(row, 0))

    def remove(self):
        self.commit()
        row = self.table.currentRow()
        if row >= 0:
            self.replace(self.values[:row] + self.values[row + 1:], min(row, len(self.values) - 2))

    def set_problem(self, text, rows=None):
        """text: problem of the whole field; rows: {row index: problem}."""
        rows = rows or {}
        set_problem(self.table, "\n".join([text] * bool(text) + [rows[k] for k in sorted(rows)]), self.tip)
        old = self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            for c in range(self.table.columnCount()):
                it = self.table.item(r, c)
                why = "Problem: " + rows[r] if r in rows else ""
                if it is not None and it.toolTip() != why:       # touching a cell would reset its open editor
                    it.setToolTip(why)
                    it.setData(Qt.ItemDataRole.ForegroundRole,
                               QtGui.QBrush(QtGui.QColor(self.error_color())) if why else None)
        self.table.blockSignals(old)


class ElidedLabel(QtWidgets.QLabel):
    """One-line label elided in the middle, or as MODE says; the full text is in the tooltip."""
    MODE = Qt.TextElideMode.ElideMiddle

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
        self.setText(self.fontMetrics().elidedText(self._full, self.MODE, max(20, self.width() - 2)))


class FileState(QtWidgets.QWidget):
    """Path of a file, elided in the middle, and its state beside it or, for a long path or state, below it."""

    def __init__(self, below=False, parent=None):
        super(FileState, self).__init__(parent)
        lay = QtWidgets.QVBoxLayout(self) if below else QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 2)
        lay.setSpacing(0 if below else 10)
        self.path = ElidedLabel()
        self.path.setObjectName("hint")
        self.state = hint("", False)
        lay.addWidget(self.path, 1)
        lay.addWidget(self.state)

    def show_file(self, path, state):
        self.path.set_full_text(path)
        self.state.setText(state)


class Section(QtWidgets.QWidget):
    """A widget under a title button that folds it away."""

    def __init__(self, title, widget, is_open=False, parent=None):
        super(Section, self).__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.head = tool_button(title)
        self.head.setObjectName("fold")
        self.head.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.head.setCheckable(True)
        self.body = widget
        lay.addWidget(self.head)
        lay.addWidget(widget)
        self.head.toggled.connect(self._show)
        self.head.setChecked(is_open)
        self._show(is_open)

    def _show(self, on):
        self.head.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on)

    def open(self):
        self.head.setChecked(True)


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
            bar = self.edit.verticalScrollBar()
            at = bar.value()
            self.edit.setPlainText(text)
            bar.setValue(at)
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


class NameDialog(QtWidgets.QDialog):
    """One line of text. error: why the last answer was refused."""

    def __init__(self, title, text, value="", error="", ok="OK", parent=None):
        super(NameDialog, self).__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        lay = QtWidgets.QVBoxLayout(self)
        label = QtWidgets.QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        lay.addWidget(label)
        self.edit = QtWidgets.QLineEdit(value)
        self.edit.selectAll()
        lay.addWidget(self.edit)
        self.error = QtWidgets.QLabel(error)
        self.error.setObjectName("err")
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        self.error.setVisible(bool(error))
        lay.addWidget(self.error)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.ok_btn, self.cancel_btn = button(ok, self.accept), button("Cancel", self.reject)
        self.ok_btn.setDefault(True)
        row.addWidget(self.ok_btn)
        row.addWidget(self.cancel_btn)
        lay.addLayout(row)
        self.edit.setFocus()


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
