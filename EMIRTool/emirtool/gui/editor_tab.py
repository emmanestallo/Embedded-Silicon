"""
editor_tab.py -- the tab with the text files of the block folders: blocks and files on the left, a plain-text editor on
the right. blockfiles.py reads and writes; here are the widgets and the questions.

One file is open at a time. Its text is dropped only after Save or Discard, or once the new text has been read: when a
file cannot be read again, the editor keeps what it shows. All work is done in the GUI thread (files of at most 2 MiB).

The window calls set_root, select_block, set_busy, shown, save and confirm_close. While a question is open they do
nothing, except set_busy, because the timers of the window go on. The signals saved, created and renamed name every file
that was written, made or renamed.
Texts for the status bar go to the window at once when the engineer did something here. What set_root and shown have to
say is kept, and the window asks for it with news(): it may have something more important on its status bar.
"""
import os
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import replace

from .. import blockfiles as F
from .. import core
from ..core import FlowError
from . import theme
from .qt import QtCore, QtGui, QtWidgets, Signal
from .widgets import ElidedLabel, button, flag, hint, shortcut, tool_button

Qt = QtCore.Qt

__all__ = ["EditorTab", "Editor", "FileTree"]

CR = "\u240d"                                     # shown for a carriage return: a Qt text document cannot hold one
TAB_WIDTH = 8                                     # characters
PATH = Qt.ItemDataRole.UserRole                   # of a tree item: path of the file, None for a block
FOLDER = Qt.ItemDataRole.UserRole + 1             # of the item of a block: path of the folder


def _several(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _first_upper(text):
    return text[:1].upper() + text[1:]


# ======================================================================== the editor
class _Gutter(QtWidgets.QWidget):
    """The line numbers, painted by the editor."""

    def __init__(self, editor):
        super(_Gutter, self).__init__(editor)
        self.editor = editor

    def paintEvent(self, ev):
        self.editor.paint_numbers(self, ev.rect())


class Editor(QtWidgets.QPlainTextEdit):
    """Plain text with line numbers. set_text() and text() keep every character, which toPlainText() does not: it turns
    a no-break space into a blank."""

    def __init__(self, parent=None):
        super(Editor, self).__init__(parent)
        self.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        self.wrap(False)
        self.setTabChangesFocus(False)
        self._returns = False                     # the text holds carriage returns, shown as CR
        self._line = -1
        self.gutter = _Gutter(self)
        self.blockCountChanged.connect(lambda _n: self._place_gutter())
        self.updateRequest.connect(self._scroll_gutter)
        self.cursorPositionChanged.connect(self._mark_line)
        self._place_gutter()

    # ------------------------------------------------ text
    def set_text(self, text):
        """Show a text, without undo history and unmodified. False when the editor cannot hold it exactly."""
        self._returns = "\r" in text
        self.setPlainText(text.replace("\r", CR))
        return self.text() == text

    def text(self):
        text = self.document().toRawText().replace("\u2029", "\n")
        return text.replace(CR, "\r") if self._returns else text

    def place(self):
        """(line, column, scroll position), both counted from 0."""
        c = self.textCursor()
        return c.blockNumber(), c.positionInBlock(), self.verticalScrollBar().value()

    def go(self, line, column, scroll):
        """Back to a place(), or to the nearest one a shorter text has."""
        block = self.document().findBlockByNumber(min(line, self.blockCount() - 1))
        cursor = self.textCursor()
        cursor.setPosition(block.position() + min(column, block.length() - 1))
        self.setTextCursor(cursor)
        self.verticalScrollBar().setValue(scroll)

    def wrap(self, on):
        mode = QtWidgets.QPlainTextEdit.LineWrapMode
        self.setLineWrapMode(mode.WidgetWidth if on else mode.NoWrap)

    def lock(self, on):
        """Read-only, with a cursor that still moves."""
        self.setReadOnly(on)
        if on:
            self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                         | Qt.TextInteractionFlag.TextSelectableByKeyboard)

    # ------------------------------------------------ line numbers
    def _advance(self):
        return self.fontMetrics().horizontalAdvance("0")

    def _place_gutter(self):
        width = self._advance() * max(3, len(str(self.blockCount()))) + 14
        self.setViewportMargins(width, 0, 0, 0)
        r = self.contentsRect()
        self.gutter.setGeometry(r.left(), r.top(), width, r.height())
        self.gutter.update()

    def _scroll_gutter(self, rect, dy):
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())

    def _mark_line(self):
        line = self.textCursor().blockNumber()
        if line != self._line:
            self._line = line
            self.gutter.update()

    def resizeEvent(self, ev):
        super(Editor, self).resizeEvent(ev)
        self._place_gutter()

    def changeEvent(self, ev):
        """The style sheet of a theme sets the font."""
        super(Editor, self).changeEvent(ev)
        if ev.type() in (QtCore.QEvent.Type.FontChange, QtCore.QEvent.Type.StyleChange) and hasattr(self, "gutter"):
            self.setTabStopDistance(TAB_WIDTH * self._advance())
            self._place_gutter()

    def paintEvent(self, ev):
        """The style sheet leaves the colour of selected text to Qt: white, on light blue in the light theme."""
        role, color = QtGui.QPalette.ColorRole.HighlightedText, QtGui.QColor(theme.colors()["editorFG"])
        if self.palette().color(role) != color:
            palette = self.palette()
            palette.setColor(role, color)
            self.setPalette(palette)
        super(Editor, self).paintEvent(ev)

    def paint_numbers(self, gutter, rect):
        """The colours are read here, so that a change of the theme needs no call."""
        colors = theme.colors()
        p = QtGui.QPainter(gutter)
        p.fillRect(rect, QtGui.QColor(colors["sidebar"]))
        p.setFont(self.font())
        block, line = self.firstVisibleBlock(), self.textCursor().blockNumber()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        while block.isValid() and top <= rect.bottom():
            height = self.blockBoundingRect(block).height()
            if block.isVisible() and top + height >= rect.top():
                number = block.blockNumber()
                p.setPen(QtGui.QColor(colors["gutterActiveFG" if number == line else "gutterFG"]))
                p.drawText(QtCore.QRectF(0, top, gutter.width() - 7, self.fontMetrics().height()),
                           int(Qt.AlignmentFlag.AlignRight), str(number + 1))
            top += height
            block = block.next()
        p.end()


# ======================================================================== the tree
class _Dim(QtWidgets.QStyledItemDelegate):
    """Files that are not shown as text, in the dim colour of the theme (the style sheet has none for tree items)."""

    def initStyleOption(self, option, index):
        super(_Dim, self).initStyleOption(option, index)
        if not index.flags() & Qt.ItemFlag.ItemIsEnabled:
            option.palette.setColor(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Text,
                                    QtGui.QColor(theme.colors()["dimFG"]))


class FileTree(QtWidgets.QTreeWidget):
    """Blocks with their files. chosen(path): a file was clicked, or Return was pressed on it; the arrow keys only
    move."""
    chosen = Signal(str)

    def __init__(self, parent=None):
        super(FileTree, self).__init__(parent)
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        self.setItemDelegate(_Dim(self))
        self.blocks, self.files = {}, {}          # name -> item, path -> item
        self.itemClicked.connect(lambda it, _c: self._choose(it))

    def _choose(self, item):
        if item is not None and item.data(0, PATH) and not item.isDisabled():
            self.chosen.emit(item.data(0, PATH))

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._choose(self.currentItem())
        else:
            super(FileTree, self).keyPressEvent(ev)

    def show_blocks(self, blocks):
        """Replace the content; expanded blocks stay so."""
        expanded = [name for name, it in self.blocks.items() if it.isExpanded()]
        self.clear()
        self.blocks, self.files = OrderedDict(), {}
        for block in blocks:
            top = QtWidgets.QTreeWidgetItem()
            self.blocks[block.name] = top
            n = len(block.editable())
            top.setText(0, "%s (%d)" % (F.printable(block.name), n))
            top.setData(0, FOLDER, block.path)
            top.setToolTip(0, block.why or "%s\n%s, %d not shown as text" % (
                F.printable(block.path), _several(n, "text file"), len(block.files) - n))
            top.setDisabled(bool(block.why))
            for f in block.files:
                it = QtWidgets.QTreeWidgetItem()
                it.setText(0, F.printable(f.name) + (" (link)" if f.link else ""))
                it.setData(0, PATH, f.path)
                it.setToolTip(0, "\n".join(t for t in (
                    "Not shown as text: " + f.why if f.why else "", F.printable(f.path),
                    "link to " + F.printable(f.link) if f.link else "") if t))
                it.setDisabled(bool(f.why))
                self.files[f.path] = it
                top.addChild(it)
        self.addTopLevelItems(list(self.blocks.values()))
        for name in expanded:
            if name in self.blocks:
                self.blocks[name].setExpanded(True)

    def select(self, item):
        self.setCurrentItem(item)
        self.scrollToItem(item)

    def chosen_paths(self):
        """(folder of the block, path of the file or None) of the selected item; (None, None) without one."""
        item = next(iter(self.selectedItems()), None)
        if item is None:
            return None, None
        return (item.parent() or item).data(0, FOLDER), item.data(0, PATH)

    def select_paths(self, folder, path):
        """Select a file, or else the block, that is still listed."""
        item = self.files.get(path) or next((it for it in self.blocks.values() if it.data(0, FOLDER) == folder), None)
        if item is not None:
            self.select(item)


# ======================================================================== the find bar
class _FindField(QtWidgets.QLineEdit):
    go = Signal(bool)                             # Return: forward, Shift+Return: backward

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.go.emit(not ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        else:
            super(_FindField, self).keyPressEvent(ev)


# ======================================================================== the tab
class EditorTab(QtWidgets.QWidget):
    saved = Signal(str, int)                      # a file was written: its path and size in bytes
    created = Signal(str)                         # a new file: its path
    renamed = Signal(str, str)                    # old and new path
    settled = Signal()                            # nothing is unsaved any more, and set_root asked for another folder

    def __init__(self, services, parent=None):
        """services: the window; services.ask(title, text, [(key, button text), ...]) -> key,
        services.ask_text(title, text, value, error, button text) -> text or None and, if there is one,
        services.message(text, error) are used."""
        super(EditorTab, self).__init__(parent)
        self.services = services
        self.root = None                          # folder on the left, absolute; None: not set
        self.wanted = None                        # folder set_root asked for; another one after Cancel
        self.path, self.state = None, None        # of the open file
        self.locked = ""                          # why the open file cannot be edited
        self._lossy = False                       # the editor cannot hold the text of the open file exactly
        self._kept = None                         # signature on disk for which `Keep mine` was answered
        self._asking = False
        self._busy = ()                           # folders a run works in, without links
        self.last_message, self.last_error = "", False
        self._quiet, self._unseen = False, False  # see news()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 4)
        lay.setSpacing(6)
        lay.addLayout(self._folder_row())
        self.split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self._left())
        self.split.addWidget(self._right())
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([270, 900])
        lay.addWidget(self.split, 1)
        self._keys = ((QtGui.QKeySequence("Ctrl+S"), self.save), (QtGui.QKeySequence("Ctrl+F"), self.open_find),
                      (QtGui.QKeySequence("F3"), self.find_next),
                      (QtGui.QKeySequence("Shift+F3"), lambda: self.find_next(False)))
        shortcut("Ctrl+N", self, self.new_file)   # work while the tab is on screen, wherever the focus is
        shortcut("F2", self, self.rename_file)
        with self._quietly():
            self._scan()
        self._show_file()

    # ================================================================ construction
    def _folder_row(self):
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QtWidgets.QLabel("Block folders in"))
        self.root_label = ElidedLabel("")
        self.root_label.setObjectName("name")
        row.addWidget(self.root_label, 1)
        self.new_btn = tool_button("New file…", self.new_file, "", True)
        self.rename_btn = tool_button("Rename…", self.rename_file, "", True)
        row.addWidget(self.new_btn)
        row.addWidget(self.rename_btn)
        self.rescan_btn = tool_button("Rescan", self.rescan, "Read the block folders and their file names again", True)
        row.addWidget(self.rescan_btn)
        return row

    def _left(self):
        self.stack = QtWidgets.QStackedWidget()
        self.tree = FileTree()
        self.tree.chosen.connect(self.open_file)
        self.tree.itemSelectionChanged.connect(self._show_actions)
        self.empty = hint("")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.empty.setMargin(8)
        self.stack.addWidget(self.tree)
        self.stack.addWidget(self.empty)
        self.stack.setMinimumWidth(180)
        return self.stack

    def _right(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(4, 0, 0, 0)
        lay.setSpacing(4)
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(6)
        self.name = ElidedLabel("")
        self.name.setObjectName("name")
        head.addWidget(self.name, 1)
        self.mark = QtWidgets.QLabel("modified")
        self.mark.setObjectName("err")
        head.addWidget(self.mark)
        self.wrap_box = QtWidgets.QCheckBox("Wrap lines")
        self.wrap_box.setToolTip("Show long lines on several rows. The file is not changed.")
        head.addWidget(self.wrap_box)
        self.find_btn = button("Find", self.open_find, tip="Search in the file (Ctrl+F)")
        self.revert_btn = button("Revert", self.revert, tip="Read the file from disk again")
        self.save_btn = button("Save", self.save, False, "Write the file (Ctrl+S)")
        for b in (self.find_btn, self.revert_btn, self.save_btn):
            head.addWidget(b)
        lay.addLayout(head)
        self.notice = QtWidgets.QLabel("")
        self.notice.setObjectName("err")
        self.notice.setWordWrap(True)
        lay.addWidget(self.notice)
        self.edit = Editor()
        self.edit.setPlaceholderText("Select a file on the left.")
        self.edit.document().modificationChanged.connect(lambda _on: self._show_marks())
        self.edit.cursorPositionChanged.connect(self._show_position)
        self.wrap_box.toggled.connect(self.edit.wrap)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self._find_bar())
        foot = QtWidgets.QHBoxLayout()
        self.position = hint("", False)
        self.kind = hint("", False)
        foot.addWidget(self.position)
        foot.addStretch(1)
        foot.addWidget(self.kind)
        lay.addLayout(foot)
        return box

    def _find_bar(self):
        self.find_bar = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self.find_bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.find_field = _FindField()
        self.find_field.setPlaceholderText("Find")
        self.find_field.setToolTip("Return: next, Shift+Return: previous, Esc: close")
        self.find_field.go.connect(self.find_next)
        self.find_field.textChanged.connect(lambda _t: flag(self.find_field, "error", False))
        row.addWidget(self.find_field, 1)
        self.case_box = QtWidgets.QCheckBox("Match case")
        row.addWidget(self.case_box)
        row.addWidget(tool_button("Previous", lambda: self.find_next(False), "Shift+F3", True))
        row.addWidget(tool_button("Next", self.find_next, "F3", True))
        row.addWidget(tool_button("Close", self.close_find, "Esc", True))
        self.find_bar.hide()
        return self.find_bar

    # ================================================================ keys
    def event(self, ev):
        """The window has a Ctrl+S of its own. Taking the ShortcutOverride of a key makes Qt deliver it to
        keyPressEvent, and no shortcut of the window sees it, as long as the focus is in this tab."""
        if ev.type() == QtCore.QEvent.Type.ShortcutOverride and self._slot(ev) is not None:
            ev.accept()
            return True
        return super(EditorTab, self).event(ev)

    def _slot(self, ev):
        key = QtGui.QKeySequence(int(ev.modifiers() & ~Qt.KeyboardModifier.KeypadModifier) | ev.key())
        return next((slot for seq, slot in self._keys if seq == key), None)

    def keyPressEvent(self, ev):
        slot = self._slot(ev)
        if slot is not None:
            slot()
        elif ev.key() == Qt.Key.Key_Escape and self.find_bar.isVisible():
            self.close_find()
        else:
            super(EditorTab, self).keyPressEvent(ev)

    # ================================================================ messages, questions, display
    def _say(self, text, error=False):
        """The result of the last action, for the status bar of the window."""
        self.last_message, self.last_error, self._unseen = text, error, self._quiet
        send = getattr(self.services, "message", None)
        if send is not None and not self._quiet:
            send(text, error)

    @contextmanager
    def _quietly(self):
        self._quiet = True
        try:
            yield
        finally:
            self._quiet = False

    def news(self):
        """What set_root or shown said since the last call, '' for nothing; last_error belongs to it."""
        unseen, self._unseen = self._unseen, False
        return self.last_message if unseen else ""

    def _ask(self, title, text, choices):
        return self._wait_for(self.services.ask, title, text, choices)

    def _wait_for(self, question, *args):
        self._asking = True
        try:
            return question(*args)
        finally:
            self._asking = False

    def short_name(self, path=None):
        """<block>/<file> of the open file."""
        path = path or self.path
        return F.printable(os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path)))

    def _show_file(self):
        """Everything around the text, after another file or state."""
        is_open = self.path is not None
        self.name.set_full_text(self.short_name() if is_open else "No file is open")
        self.name.setToolTip(F.printable(self.path) if is_open else "")
        self.edit.lock(not is_open or bool(self.locked))
        self.notice.setText("Read-only: %s." % self.locked if self.locked else "")
        self.notice.setVisible(bool(self.locked))
        self.kind.setText(self.state.title() if is_open else "")
        self.kind.setToolTip("%s stands for a carriage return (CR). Every line ends as in the file; a new line ends "
                             "with LF." % CR if is_open and self.state.newline == F.MIXED else "")
        self.find_btn.setEnabled(is_open)
        self.revert_btn.setEnabled(is_open)
        self._show_marks()
        self._show_position()

    def _show_marks(self):
        on = self.has_unsaved()
        self.mark.setVisible(on)
        self.save_btn.setEnabled(on and not self.locked)

    def _show_actions(self):
        """New file and Rename, for the selected item."""
        folder, path = self.tree.chosen_paths()
        why = self._no_new_file()
        self.new_btn.setEnabled(not why)
        self.new_btn.setToolTip(_first_upper(why) or "Create an empty file in the block %s (Ctrl+N)" % F.printable(
            os.path.basename(folder)))
        why = self._no_rename()
        self.rename_btn.setEnabled(not why)
        self.rename_btn.setToolTip(_first_upper(why) or "Give %s another name (F2)" % self.short_name(path))

    def _show_position(self):
        line, column, _ = self.edit.place()
        self.position.setText("Line %d, column %d" % (line + 1, column + 1) if self.path is not None else "")

    # ================================================================ the folder
    def set_root(self, path):
        """Show the block folders of another folder; None: not set. Never asks: with unsaved text the old folder stays
        and the result is False. rescan() then asks, and the next call after the text was saved changes the folder.
        Cheap for the current folder."""
        if self._asking:
            return False
        path = os.path.abspath(path) if path else None
        waiting, self.wanted = self.wanted, path
        with self._quietly():
            if path == self.root:
                if self.root is not None and os.path.isdir(path) == (self.stack.currentWidget() is self.empty):
                    self._scan()                  # it has appeared, or gone
                elif waiting != path:
                    self._say("Showing %s" % F.printable(path or "no folder"))
            elif not self.has_unsaved():
                self._change_root()
            elif waiting != path:
                self._still_showing()
        return path == self.root

    def _still_showing(self):
        old, new = (F.printable(p or "no folder") for p in (self.root, self.wanted))
        self._say("Still showing %s: %s is not saved. Rescan changes to %s." % (old, self.short_name(), new))

    def _change_root(self):
        """To the folder set_root asked for; the open file is closed."""
        self.root = self.wanted
        self.path = self.state = self._kept = None
        self.locked, self._lossy = "", False
        self.edit.set_text("")
        self.close_find()
        self._show_file()
        self._scan()

    def rescan(self):
        """Read the folders again. The open file stays open with its unsaved text; it is read again when it was changed
        on disk and not here. The folder set_root asked for is shown now, after the question about unsaved text."""
        if self._asking:
            return False
        if self.wanted != self.root:
            if not self._may_leave("showing another folder"):
                self._still_showing()
                return False
            self._change_root()
            return True
        self._scan()
        self._look_at_disk()
        return True

    def _scan(self):
        chosen = self.tree.chosen_paths()
        found, why = None, "No folder with the block folders is set."
        if self.root is not None:
            try:
                found = F.scan(self.root)
                why = "" if found.blocks else "The folder %s holds no block folder yet." % F.printable(self.root)
            except FlowError as e:
                why = "%s%s." % (_first_upper(F.printable(str(e))), "" if os.path.lexists(self.root) else " yet")
        self.root_label.set_full_text(F.printable(self.root or ""))
        self.tree.show_blocks(found.blocks if found else ())
        self.empty.setText(why + "\n\nEach folder in it is a block. Its text files are listed here; press Rescan after "
                                 "adding one." if why else "")
        self.stack.setCurrentWidget(self.empty if why else self.tree)
        self._say(why or "%s, %s" % (_several(len(found.blocks), "block"), _several(
            sum(len(b.editable()) for b in found.blocks), "text file")))
        self.tree.select_paths(*chosen)
        self._select_open()
        self._show_actions()

    def _select_open(self):
        if self.path in self.tree.files:
            self.tree.select(self.tree.files[self.path])

    def select_block(self, name):
        """Expand a block and, when no file is open, select it; False when there is none of that name."""
        item = self.tree.blocks.get(name)
        if item is None:
            return False
        item.setExpanded(True)
        current = self.tree.currentItem()
        if self.path is None and (current is None or current.parent() is not item):
            self.tree.select(item)
        return True

    # ================================================================ new files and new names
    def set_busy(self, folders):
        """The folders an active run works in: the files of their blocks keep their names until it has ended."""
        folders = tuple(os.path.realpath(f) for f in folders)
        if folders != self._busy:
            self._busy = folders
            self._show_actions()

    def _no_new_file(self):
        """Why there can be no new file now, '' when there can."""
        return "" if self.tree.chosen_paths()[0] else "select a block, or a file of it: the new file goes there"

    def _no_rename(self):
        """Why the selected file cannot be renamed now, '' when it can. A grey file cannot be selected."""
        folder, path = self.tree.chosen_paths()
        if path is None:
            return "select a file to rename it"
        if any(core.inside(f, os.path.realpath(folder)) for f in self._busy):
            return "the active run works in the block %s: rename its files after the run" % F.printable(
                os.path.basename(folder))
        return ""

    def _name(self, title, text, value, ok, action):
        """Ask for a name until action(name) takes it; its result, None after Cancel."""
        error = ""
        while True:
            value = self._wait_for(self.services.ask_text, title, text, value, error, ok)
            if value is None:
                return None
            try:
                return action(value)
            except F.NameRefused as e:
                error = _first_upper(F.printable(str(e))) + "."

    def new_file(self):
        """An empty file in the selected block, open in the editor; False when there is none."""
        if self._asking:
            return False
        why = self._no_new_file()
        if why:
            self._say("Not created: %s" % why, True)
            return False
        if self.wanted != self.root:              # the next file that is shown would change the folder
            self._still_showing()
            return False
        folder = self.tree.chosen_paths()[0]
        if not self._may_leave("creating a file"):
            return False
        try:
            path = self._name("New file", "Name of the new file in the block %s:" % F.printable(
                os.path.basename(folder)), "", "Create", lambda name: F.create(folder, name))
        except FlowError as e:
            self._say("Not created: %s" % F.printable(str(e)), True)
            return False
        if path is None:
            return False
        self.created.emit(path)
        with self._quietly():
            self._scan()
        try:
            text, state = F.read(path)
        except FlowError as e:
            self._say("created %s, not opened: %s" % (self.short_name(path), F.printable(str(e))), True)
            return False
        self._show_text(path, text, state)
        self._select_open()
        self.edit.setFocus()
        self._say("created %s" % self.short_name())
        return True

    def rename_file(self):
        """Another name for the selected file; the open file keeps its unsaved text. False when it has its old name."""
        if self._asking:
            return False
        why = self._no_rename()
        if why:
            self._say("Not renamed: %s" % why, True)
            return False
        path = self.tree.chosen_paths()[1]
        is_open = path == self.path
        if is_open and not self._look_at_disk():
            return False
        old = self.short_name(path)
        try:
            new = self._name("Rename", "New name of %s:" % old, os.path.basename(path), "Rename",
                             lambda name: F.rename(path, name))
        except FlowError as e:
            if is_open and isinstance(e, F.GoneError):
                self._gone()
            else:
                self._say("Not renamed: %s" % F.printable(str(e)), True)
            return False
        if new is None:
            return False
        if is_open:                               # the rename is no change by another program
            self.path, self._kept = new, F.carry(self._kept, new)
            self.state = replace(self.state, signature=F.carry(self.state.signature, new))
            self._show_file()
        with self._quietly():
            self._scan()
        self.tree.select_paths(None, new)
        self._say("renamed %s to %s" % (old, F.printable(os.path.basename(new))))
        self.renamed.emit(path, new)
        return True

    # ================================================================ the open file
    def has_unsaved(self):
        return self.path is not None and self.edit.document().isModified()

    def confirm_close(self):
        """True when the window may close: nothing is modified, or Save worked, or Discard was chosen."""
        return not self._asking and self._may_leave("closing the window")

    def _may_leave(self, what):
        """Ask before the modified text is dropped. After Discard it is still there: the caller drops it."""
        if not self.has_unsaved():
            return True
        key = self._ask("Unsaved changes", "%s is modified. Save it before %s?" % (self.short_name(), what),
                        [("save", "Save"), ("discard", "Discard"), ("cancel", "Cancel")])
        if key == "save":
            self.save()
            return not self.has_unsaved()
        return key == "discard"

    def open_file(self, path):
        """A file was chosen in the tree. False when it is not shown now."""
        if self._asking:
            return False
        if path == self.path:
            self._look_at_disk()
            return True
        if not self._may_leave("opening %s" % self.short_name(path)):
            self._select_open()
            return False
        try:
            text, state = F.read(path)
        except FlowError as e:
            self._say("Not opened: %s" % F.printable(str(e)), True)
            self._select_open()
            return False
        self._show_text(path, text, state)
        self._say("opened %s, %d bytes" % (self.short_name(), state.signature[1]))
        return True

    def _show_text(self, path, text, state):
        place = self.edit.place() if path == self.path else (0, 0, 0)
        self.path, self.state, self._kept = path, state, None
        self._lossy = not self.edit.set_text(text)
        self.edit.go(*place)
        self._lock()
        self._settle()

    def _settle(self):
        if self.wanted != self.root:
            self.settled.emit()

    def _lock(self):
        self.locked = "the file holds characters this editor cannot keep" if self._lossy else F.read_only(self.path)
        self._show_file()

    def _reload(self, note):
        """The text on disk into the editor; the old text stays when it cannot be read."""
        try:
            text, state = F.read(self.path)
        except F.GoneError:
            self._gone()
        except FlowError as e:
            self._say("Not read again, the editor keeps its text: %s" % F.printable(str(e)), True)
        else:
            self._show_text(self.path, text, state)
            self._say("%s: %s" % (note, self.short_name()))
            return True
        return False

    def _gone(self):
        """The text exists in the editor only: it counts as modified."""
        self._lock()
        if not self.locked:
            self.edit.document().setModified(True)
        self._say("%s was deleted on disk. The editor keeps its text%s." % (
            self.short_name(), "" if self.locked else ", Save creates the file again"), True)

    def shown(self):
        """The tab comes to the front, or other programs may have run: was the open file changed on disk?"""
        if not self._asking:
            with self._quietly():
                self._look_at_disk()

    def _look_at_disk(self):
        """False when the file is gone or cannot be read."""
        if self.path is None:
            return True
        try:
            F.check(self.path, self.state)
        except F.GoneError:
            self._gone()
            return False
        except F.ChangedError as e:
            if not self.has_unsaved():
                return self._reload("reloaded: changed on disk")
            elif e.signature != self._kept:
                key = self._ask("Changed on disk", "%s was changed by another program, and it is modified here."
                                % self.short_name(), [("reload", "Reload (lose my changes)"), ("keep", "Keep mine")])
                if key == "reload":
                    return self._reload("reloaded: changed on disk")
                else:
                    self._kept = e.signature
                    self._say("%s: your text is kept and not saved. Save asks before it overwrites the file."
                              % self.short_name())
        except FlowError as e:
            self._say(F.printable(str(e)), True)
            return False
        return True

    def save(self):
        """Write the open file; True when the text on disk is the one in the editor."""
        if self._asking:
            return False
        if self.path is None:
            self._say("No file is open")
            return False
        if self.locked:
            self._say("Not saved: %s: %s" % (self.short_name(), self.locked), True)
            return False
        if not self.has_unsaved():
            self._say("No changes to save in %s" % self.short_name())
            return True
        try:
            state = self._write()
        except FlowError as e:
            self._say("Not saved: %s" % F.printable(str(e)), True)
            return False
        if state is None:
            return False
        self.state, self._kept = state, None
        self.edit.document().setModified(False)
        self._show_file()
        self._say("saved %s, %d bytes" % (self.short_name(), state.signature[1]))
        self.saved.emit(self.path, state.signature[1])
        self._settle()
        return True

    def _write(self):
        """New State of the file, None when the engineer did not want it written."""
        text = self.edit.text()
        try:
            return F.write(self.path, text, self.state)
        except F.GoneError:
            key = self._ask("File deleted", "%s was deleted on disk. Create it again with the text of the editor?"
                            % self.short_name(), [("create", "Create"), ("cancel", "Cancel")])
        except F.ChangedError as e:
            key = self._ask("Changed on disk", "%s was changed by another program since it was opened here. Overwrite "
                            "it with the text of the editor?" % self.short_name(),
                            [("overwrite", "Overwrite"), ("reload", "Reload (lose my changes)"),
                             ("cancel", "Keep mine, do not save")])
            self._kept = e.signature
        if key in ("create", "overwrite"):
            return F.write(self.path, text, self.state, force=True)
        if key == "reload":
            self._reload("reloaded: changed on disk")
        else:
            self._say("Not saved: %s" % self.short_name())
        return None

    def revert(self):
        """The text on disk again; False when it is not shown."""
        if self._asking or self.path is None:
            return False
        if self.has_unsaved() and self._ask(
                "Revert", "Read %s from disk again and lose the changes?" % self.short_name(),
                [("revert", "Revert"), ("cancel", "Cancel")]) != "revert":
            return False
        return self._reload("read again")

    # ================================================================ find
    def open_find(self):
        if self.path is None:
            return
        chosen = self.edit.textCursor().selectedText()
        if chosen and "\u2029" not in chosen:
            self.find_field.setText(chosen)
        self.find_bar.show()
        self.find_field.setFocus()
        self.find_field.selectAll()

    def close_find(self):
        if not self.find_bar.isHidden():
            self.find_bar.hide()
            self.edit.setFocus()

    def find_next(self, forward=True):
        """Select the next or previous match, beyond the end of the text from its other end; False when none."""
        text = self.find_field.text()
        if self.path is None:
            return False
        if not text:
            self.open_find()
            return False
        flags = QtGui.QTextDocument.FindFlags()
        if not forward:
            flags |= QtGui.QTextDocument.FindFlag.FindBackward
        if self.case_box.isChecked():
            flags |= QtGui.QTextDocument.FindFlag.FindCaseSensitively
        note = ""
        if not self.edit.find(text, flags):
            cursor = self.edit.textCursor()       # not moved in the widget: without a match the view stays
            cursor.movePosition(QtGui.QTextCursor.MoveOperation.Start if forward else
                                QtGui.QTextCursor.MoveOperation.End)
            cursor = self.edit.document().find(text, cursor, flags)
            if cursor.isNull():
                flag(self.find_field, "error", True)
                self._say("Not found: %s" % text, True)
                return False
            self.edit.setTextCursor(cursor)
            note = ", continued from the %s" % ("top" if forward else "end")
        flag(self.find_field, "error", False)
        self._say("Found in line %d%s" % (self.edit.textCursor().blockNumber() + 1, note))
        return True
