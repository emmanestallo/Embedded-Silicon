"""
results_tab.py -- the Results tab: files of the result folder on the left with the state of the loading and the selected
row, the map with the worst rows in the middle, layers and legend on the right.

One table is in memory at a time (self.data, a mapdata.Loaded), and that of the partner file only while the shapes are
made. Reading runs in a background.Task, one at a time; a QTimer looks at it. asciimap.py and mapdata.py bring numpy in
and are imported when the tab is shown for the first time, so the window opens without it.
"""
import os

from .. import mapview as M
from .. import results as R
from ..background import Task
from ..core import FlowError
from . import theme
from .mapwidget import MapWidget
from .qt import QtCore, QtGui, QtWidgets, Signal
from .widgets import ChoiceField, ElidedLabel, FieldEdit, Preview, button, flag, hint, make_table, scroll_page, \
    shortcut, text_item, tool_button

Qt = QtCore.Qt

__all__ = ["ResultsTab", "LayerTable", "Legend"]

POLL_MS = 30
NEAR = 3                                          # pixels: tolerance of a click
STOP_S = 15.0                                     # longest wait for a thread when the window closes
KINDS = {R.EM: "EM", R.IRD: "IR drop"}
SCALE = 1000                                      # of the progress bar
CHECK_TITLE = "Check of the result files"
NO_PARTNER = "none"
GREY = "A resistor of the partner file without an IR-drop row"
PARTNER_TIP = "A second table of the same net, joined by the names of the resistors. It adds what the selected one " \
              "lacks: an EM file gives an IR-drop map the shapes of the resistors, the IR-drop file gives an EM " \
              "table without x2 and y2 the ends of its wires."


def _size(n):
    for unit in ("B", "kB", "MB"):
        if n < 1000 or unit == "MB":
            return "%d B" % n if unit == "B" else "%.1f %s" % (n, unit)
        n /= 1000.0


def _name(text):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("name")
    return lab


def _number(text):
    it = text_item(text)
    it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
    return it


def _shrinks(preview):
    """In a low window a text gives up lines, down to one."""
    preview.edit.setMinimumHeight(preview.copy_btn.sizeHint().height())
    return preview


def _read_only(table):
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setTabKeyNavigation(False)
    table.setWordWrap(False)
    return table


class _Box(QtWidgets.QStyledItemDelegate):
    """The check box of a selected row on the plain background: the selection has the colour of a checked box."""

    def initStyleOption(self, option, index):
        super(_Box, self).initStyleOption(option, index)
        option.state &= ~QtWidgets.QStyle.StateFlag.State_Selected


class LayerTable(QtWidgets.QTableWidget):
    """The layers: check box `Visible`, name, rows. The selected rows are the highlighted layers. A click on the box
    does not select; a click on the only selected layer, on the empty area, or the key Esc takes the highlight off."""
    edited = Signal()

    def __init__(self, parent=None):
        super(LayerTable, self).__init__(parent)
        self.setObjectName("layers")
        self.ids = []                             # layer id of each row
        _read_only(make_table(["Visible", "Layer", "Rows"], 1, 2, self))
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setShowGrid(False)
        self.setColumnWidth(0, 54)
        self.setItemDelegateForColumn(0, _Box(self))
        self.setColumnWidth(2, 84)
        self.itemChanged.connect(lambda _it: self.edited.emit())
        self.itemSelectionChanged.connect(self.edited.emit)

    def set_layers(self, rows):
        """rows: [(id, name, count)] in the order to show; all visible, none highlighted."""
        old = self.blockSignals(True)
        self.setRowCount(0)
        self.setRowCount(len(rows))
        self.ids = [r[0] for r in rows]
        for k, (_, name, count) in enumerate(rows):
            box = text_item("", tip="Show or hide the layer")
            box.setFlags(box.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            box.setCheckState(Qt.CheckState.Checked)
            self.setItem(k, 0, box)
            self.setItem(k, 1, text_item(name, tip="%s\nClick: highlight only this layer. Ctrl+click: add or take off "
                                                   "a layer." % name))
            self.setItem(k, 2, _number(format(count, ",")))
        self.blockSignals(old)

    def visible(self):
        """Ids of the visible layers."""
        return [i for k, i in enumerate(self.ids) if self.item(k, 0).checkState() == Qt.CheckState.Checked]

    def selected(self):
        """Ids of the selected rows, visible or not."""
        return [self.ids[k] for k in sorted(i.row() for i in self.selectionModel().selectedRows(1))]

    def show_all(self, on):
        old = self.blockSignals(True)
        for k in range(self.rowCount()):
            self.item(k, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.blockSignals(old)
        self.edited.emit()

    def selectionCommand(self, index, ev=None):
        if index.isValid() and index.column() == 0 and isinstance(ev, QtGui.QMouseEvent):
            return QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
        return super(LayerTable, self).selectionCommand(index, ev)

    def mousePressEvent(self, ev):
        at = self.indexAt(ev.pos())
        if (ev.button() == Qt.MouseButton.LeftButton and ev.modifiers() == Qt.KeyboardModifier.NoModifier
                and at.isValid() and at.column() > 0 and self.selected() == [self.ids[at.row()]]):
            self.clearSelection()
        else:
            super(LayerTable, self).mousePressEvent(ev)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key.Key_Escape:
            self.clearSelection()
        else:
            super(LayerTable, self).keyPressEvent(ev)


class Legend(QtWidgets.QWidget):
    """The colours of the levels, the worst on top, with a number of rows each, and the colour of the other layers. With
    an IR-drop table and its partner also the number of resistors without a row, which have the same colour."""

    def __init__(self, parent=None):
        super(Legend, self).__init__(parent)
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(1)
        grid.setColumnStretch(1, 1)
        self.rows = {}                            # level -> label with the number of rows
        for k in range(len(M.LEVEL_COLORS), 0, -1):
            row = len(M.LEVEL_COLORS) - k
            name, color = M.LEVEL_COLORS[k - 1]
            self._swatch(color, grid, row).setToolTip("Level %d: %s" % (k, name))
            grid.addWidget(QtWidgets.QLabel("10, limit reached" if k == 10 else str(k)), row, 1)
            self.rows[k] = QtWidgets.QLabel("")
            grid.addWidget(self.rows[k], row, 2, Qt.AlignmentFlag.AlignRight)
        last, grey = len(M.LEVEL_COLORS), M.DIMMED[theme.colors()["dark"]]
        self.other = self._swatch(grey, grid, last)
        grid.addWidget(QtWidgets.QLabel("layers not highlighted"), last, 1, 1, 2)
        self.unrated = self._swatch(grey, grid, last + 1), QtWidgets.QLabel("no IR-drop row"), QtWidgets.QLabel("")
        self.unrated[0].setToolTip("Resistors of the partner file without a row in the IR-drop table")
        grid.addWidget(self.unrated[1], last + 1, 1)
        grid.addWidget(self.unrated[2], last + 1, 2, Qt.AlignmentFlag.AlignRight)
        self.set_counts(None)

    @staticmethod
    def _swatch(color, grid, row):
        lab = QtWidgets.QLabel()
        lab.setFixedSize(26, 13)
        Legend._fill(lab, color)
        grid.addWidget(lab, row, 0)
        return lab

    @staticmethod
    def _fill(lab, color):
        pixmap = QtGui.QPixmap(lab.size())
        pixmap.fill(QtGui.QColor(color))
        lab.setPixmap(pixmap)

    def recolor(self):
        for lab in (self.other, self.unrated[0]):
            self._fill(lab, M.DIMMED[theme.colors()["dark"]])

    def set_counts(self, counts, unrated=False):
        """counts[level], None for no table; unrated: show counts[0], the resistors without a row."""
        for k, lab in self.rows.items():
            lab.setText("" if counts is None else format(counts[k], ","))
        self.unrated[2].setText(format(counts[0], ",") if unrated else "")
        for lab in self.unrated:
            lab.setVisible(unrated)


class LegendPage(QtWidgets.QScrollArea):
    """The legend at its full height where there is room, otherwise it scrolls, the worst levels in view first."""

    def __init__(self, legend, parent=None):
        super(LegendPage, self).__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Maximum)
        self.setWidget(legend)

    def sizeHint(self):
        return self.widget().sizeHint()

    def minimumSizeHint(self):
        """Three levels."""
        return QtCore.QSize(0, 3 * (self.widget().rows[10].sizeHint().height() + 1))

    def eventFilter(self, watched, ev):
        if watched is self.widget() and ev.type() == QtCore.QEvent.Type.LayoutRequest:
            self.updateGeometry()                 # the line for the resistors without a row came or went
        return super(LegendPage, self).eventFilter(watched, ev)


class MapSplitter(QtWidgets.QSplitter):
    """The map above the worst rows. In a high window the lower part keeps its height, in a low one its share, so that
    both give up room. The user's own division counts from then on."""

    def __init__(self, upper, lower, height, whole, parent=None):
        """height: that of the lower part when both together have `whole` or more."""
        super(MapSplitter, self).__init__(Qt.Orientation.Vertical, parent)
        self.setChildrenCollapsible(False)
        self.addWidget(upper)
        self.addWidget(lower)
        self.lower, self.whole = height, whole
        self.splitterMoved.connect(self._moved)

    def _moved(self, _pos, _index):
        self.lower, self.whole = self.sizes()[1], sum(self.sizes())

    def resizeEvent(self, ev):
        super(MapSplitter, self).resizeEvent(ev)
        room = self.height() - self.handleWidth()
        lower = min(self.lower, self.lower * room // self.whole)
        self.setSizes([room - lower, lower])


class ResultsTab(QtWidgets.QWidget):
    def __init__(self, setup, services, parent=None):
        """services: the window (choose_file, show_text, message, log, report_error)."""
        super(ResultsTab, self).__init__(parent)
        self.setup, self.services = setup, services
        self.ready = None                         # None: not shown yet; False: no numpy
        self.found = None                         # results.Found of the folder that was read
        self.data = None                          # mapdata.Loaded of the table in memory
        self.task, self._done = None, None        # background.Task that runs, and what gets it at its end
        self.at, self.step = [], 0                # rows at the clicked point; which one is shown
        self._where = ""                          # what the rows of self.at are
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
        for part in (self._left(), self._middle(), self._right()):
            self.split.addWidget(part)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setStretchFactor(2, 0)
        self.split.setSizes([300, 650, 226])
        inner.addWidget(self.split, 1)
        for keys, slot in ((("F",), self.map.fit), (("+", "="), lambda: self.map.zoom(1 / 1.5)),
                           (("-",), lambda: self.map.zoom(1.5))):
            for key in keys:
                shortcut(key, self, slot).setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._look)
        self._show_buttons()

    # ================================================================ construction
    def _folder_row(self):
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.folder = FieldEdit("Folder with the result files (.ascii) of an EM/IR run. Return reads its file names.")
        self.folder.returnPressed.connect(self.read_folder)
        lab = QtWidgets.QLabel("Result folder")
        lab.setBuddy(self.folder)
        row.addWidget(lab)
        row.addWidget(self.folder, 1)
        self.browse_btn = tool_button("Browse…", self.browse, "Choose the result folder", True)
        self.last_btn = tool_button("Last run", self.last_run, "The output folder of the last run of the tab Run", True)
        self.read_btn = tool_button("Read folder", self.read_folder, "List the result files of the folder", True)
        self.check_btn = tool_button(
            "Check result files", self.check_files, "Read every file of the folder once and report columns, rows and "
            "notes. Command line: --results", True)
        for b in (self.browse_btn, self.last_btn, self.read_btn, self.check_btn):
            row.addWidget(b)
        return row

    def _left(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(4)
        self.files = _read_only(make_table(["Net", "Analysis", "Kind", "Size"], 0, 1))
        for c, w in ((1, 64), (2, 58), (3, 68)):
            self.files.setColumnWidth(c, w)
        self.files.itemSelectionChanged.connect(self._show_buttons)
        self.files.currentCellChanged.connect(lambda row, _c, old, _o: self._file_chosen() if row != old else None)
        self.files.itemDoubleClicked.connect(lambda _it: self.load())
        lay.addWidget(self.files, 2)
        self.unknown_title = hint("", False)      # one line: with a wrapped label the scroll area does not shrink
        lay.addWidget(self.unknown_title)
        self.unknown = _shrinks(Preview(3, copy_tip="Copy the names and reasons"))
        lay.addWidget(self.unknown)
        self._show_unknown([])
        row = QtWidgets.QHBoxLayout()
        self.partner = ChoiceField([NO_PARTNER], PARTNER_TIP)
        self.partners = [None]                    # results.Result of each entry
        lab = QtWidgets.QLabel("Partner file")
        lab.setBuddy(self.partner)
        row.addWidget(lab)
        row.addWidget(self.partner, 1)
        lay.addLayout(row)
        row = QtWidgets.QHBoxLayout()
        self.load_btn = button("Load", self.load, False, "Read the selected file and show its map")
        self.cancel_btn = button("Cancel", self.cancel, tip="Stop reading")
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, SCALE)
        self.bar.setTextVisible(False)
        row.addWidget(self.load_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.bar, 1)
        lay.addLayout(row)
        self.state = _shrinks(Preview(7, copy_tip="Copy the text"))
        lay.addWidget(self.state)
        head = QtWidgets.QHBoxLayout()
        self.where = ElidedLabel("Selected row")
        self.where.setObjectName("name")
        head.addWidget(self.where, 1)
        self.back_btn = tool_button("Previous", lambda: self.walk(-1), "The row before it at this point", True)
        self.next_btn = tool_button("Next", lambda: self.walk(1), "The next row at this point", True)
        head.addWidget(self.back_btn)
        head.addWidget(self.next_btn)
        lay.addLayout(head)
        self.details = _read_only(make_table(["Field", "Value", "Unit"], 1, 1))
        self.details.setColumnWidth(0, 104)
        self.details.setColumnWidth(2, 48)
        lay.addWidget(self.details, 3)
        page = scroll_page(box)                   # when even the smallest heights do not fit, with a large font
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page.setMinimumWidth(270)
        return page

    def _middle(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(4, 0, 4, 0)
        lay.setSpacing(4)
        bar = QtWidgets.QHBoxLayout()
        self.title = ElidedLabel("Map")
        self.title.setObjectName("name")
        bar.addWidget(self.title, 1)
        self.cursor = hint("", False)
        bar.addWidget(self.cursor)
        self.map = MapWidget()
        self.fit_btn = tool_button("Fit", self.map.fit, "Show everything (F)", True)
        self.in_btn = tool_button("+", lambda: self.map.zoom(1 / 1.5), "Zoom in (+)", True)
        self.out_btn = tool_button("−", lambda: self.map.zoom(1.5), "Zoom out (-)", True)
        for b in (self.fit_btn, self.in_btn, self.out_btn):
            bar.addWidget(b)
        lay.addLayout(bar)
        self.map.setToolTip("")
        self.map.clicked.connect(self._clicked)
        self.map.pointed.connect(self._pointed)
        self.map.failed.connect(lambda text: self.services.report_error("the map could not be drawn", tb_text=text))
        below = QtWidgets.QWidget()
        low = QtWidgets.QVBoxLayout(below)
        low.setContentsMargins(0, 2, 0, 0)
        low.setSpacing(4)
        self.worst_title = _name("Worst rows")
        low.addWidget(self.worst_title)
        self.worst = _read_only(make_table(["Worst rows"], 0, 1))
        self.worst.setMinimumHeight(self.worst.minimumHeight() + self.worst.horizontalScrollBar().sizeHint().height())
        self.worst.cellClicked.connect(lambda row, _c: self._worst_chosen(row))
        self.worst.currentCellChanged.connect(lambda row, _c, old, _o: self._worst_chosen(row) if row != old else None)
        low.addWidget(self.worst, 1)
        self.map.setMinimumHeight(120)            # room for a larger font below it in the smallest window
        self.high = MapSplitter(self.map, below, 150, 540)
        lay.addWidget(self.high, 1)
        return box

    def _right(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(4, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(_name("Layers"))
        lay.addWidget(hint("Click a layer to highlight it, Ctrl+click for more. Click it again to end."))
        self.layers = LayerTable()
        self.layers.edited.connect(self._layers_changed)
        lay.addWidget(self.layers, 1)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        self.all_btn = tool_button("All visible", lambda: self.layers.show_all(True), "Check every layer", True)
        self.none_btn = tool_button("None visible", lambda: self.layers.show_all(False), "Uncheck every layer", True)
        for b in (self.all_btn, self.none_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_name("Violation level"))
        self.legend_of = ElidedLabel("")
        self.legend_of.setObjectName("hint")
        lay.addWidget(self.legend_of)
        self.legend = Legend()
        self.legend_page = LegendPage(self.legend)
        lay.addWidget(self.legend_page)
        box.setMinimumWidth(200)
        return box

    # ================================================================ the folder
    def shown(self):
        """The tab comes to the front. The first time: is numpy there, and the folder of the last run."""
        if self.ready is None:
            from ..asciimap import need_numpy
            try:
                need_numpy()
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
            self._fill(R.default_folder(self.setup))
        except (FlowError, OSError) as e:
            self._list(None)
            self._say("No result folder: %s" % e)

    def browse(self):
        path = self.services.choose_file("Result folder", self.folder.text() or self.setup.extraction.workdir,
                                         directory=True)
        if path:
            self._fill(path)

    def _fill(self, path):
        self.folder.set_value(path)
        self.read_folder()

    def read_folder(self):
        """The files of the folder into the table; only names and sizes are read."""
        path = self.folder.text().strip()
        if not path:
            self._list(None)
            self._say("The result folder is empty: enter it, or press Last run.", True)
            return
        path = os.path.join(self.setup.extraction.workdir, os.path.expanduser(path))
        try:
            self._list(R.find(path))
        except FlowError as e:
            self._list(None)
            self._say(str(e), True)
            return
        n = len(self.found.files)
        self.services.message("%d result file%s in %s" % (n, "" if n == 1 else "s", path))
        if not n:
            self._say("No result file (.ascii) in %s." % path, True)
        elif self.data is None and self.task is None:
            self._say("Select a file and press Load, or double-click it.")

    def _list(self, found):
        self.found = found
        files = found.files if found else []
        old = self.files.blockSignals(True)
        self.files.setRowCount(0)
        self.files.setRowCount(len(files))
        for k, r in enumerate(files):
            for c, it in enumerate((text_item(r.net or "(all nets)", tip=r.path), text_item(r.analysis),
                                    text_item(KINDS[r.kind]), _number(_size(r.size)))):
                self.files.setItem(k, c, it)
        if files:
            self.files.setCurrentCell(0, 0)
        self.files.blockSignals(old)
        self._show_unknown(found.unknown if found else [])
        self._file_chosen()

    def _show_unknown(self, unknown):
        self.unknown_title.setText("%d file%s not recognised:" % (len(unknown), "" if len(unknown) == 1 else "s"))
        self.unknown.set_text("\n".join("%s: %s" % (os.path.basename(p), why) for p, why in unknown))
        self.unknown_title.setVisible(bool(unknown))
        self.unknown.setVisible(bool(unknown))

    def _file_chosen(self):
        """Fill the list of the partner files for the selected row. The default: for an IR-drop file the first EM file;
        for an EM file the IR-drop file when the header says that x2 or y2 is missing, else none."""
        row, found, default = self.files.currentRow(), [], 0
        if self.found is not None and 0 <= row < len(self.found.files):
            result = self.found.files[row]
            found = R.partners(self.found.files, result)
            if found and result.kind == R.EM:
                from ..mapdata import lacks_ends
                try:
                    default = 0 if lacks_ends(result) else len(found)
                except FlowError:                 # Load says what is wrong with the file
                    default = len(found)
        self.partners = found + [None]
        self.partner.clear()
        self.partner.addItems(["%s (%s)" % (r.analysis, KINDS[r.kind]) for r in found] + [NO_PARTNER])
        for k, r in enumerate(found):
            self.partner.setItemData(k, r.path, Qt.ItemDataRole.ToolTipRole)
        self.partner.setCurrentIndex(default)
        self.partner.setEnabled(bool(found))
        self._show_buttons()

    # ================================================================ background work
    def _say(self, text, error=False):
        """The text below the files: state of the loading, notices, errors."""
        self.state.set_text(text)
        self.state.edit.verticalScrollBar().setValue(0)
        flag(self.state.edit, "error", error)

    def _show_buttons(self):
        busy = self.task is not None
        self.load_btn.setEnabled(not busy and self.files.currentRow() >= 0)
        self.check_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)

    def _start(self, work, done, text):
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
        from ..asciimap import Cancelled
        if isinstance(task.error, Cancelled):
            self._say("Cancelled. %s" % ("No table is loaded." if self.data is None else "The loaded map stays."))
            self.services.message("Cancelled")
        elif task.error is not None:
            known = isinstance(task.error, (FlowError, OSError, MemoryError))
            text = str(task.error) or type(task.error).__name__
            self._say(text, True)
            self.services.report_error("results not read", text, "" if known else task.trace)
        else:
            done(task.value)

    def cancel(self):
        if self.task is not None:
            self.task.cancel()

    def load(self):
        """Read the selected file and its partner; the table in memory is freed first."""
        row = self.files.currentRow()
        if self.task is not None or row < 0:
            return
        result, partner = self.found.files[row], self.partners[self.partner.currentIndex()]
        self._forget()
        wait = self.map.work.join                 # a picture that is still computed holds the old shapes

        def work(task):
            from ..mapdata import load
            wait()
            return load(result, task.progress, task, partner)
        self._start(work, self._loaded, "Loading %s…" % " and ".join(
            os.path.basename(r.path) for r in (result, partner) if r))

    def _forget(self):
        self.data = None
        self.map.clear()
        self._select([], "")
        self.layers.set_layers([])
        self._show_counts()
        self.title.set_full_text("Map")
        self._fill_worst()

    def _loaded(self, data):
        from .. import mapdata
        self.data = data
        self.layers.set_layers([(i, data.names[i], sum(data.counts[i][1:])) for i in data.layers])
        self.title.set_full_text(os.path.basename(data.result.path))
        self._fill_worst()
        self.map.set_map(data.shapes, data.box)
        self._show_counts()
        self._say(mapdata.summary_text(data))
        self.services.message("Loaded %s: %s rows" % (os.path.basename(data.result.path), format(data.table.rows, ",")))

    def check_files(self):
        """The check of the command line (--results) for the folder; its text goes into a dialog."""
        path = self.folder.text().strip()
        if self.task is not None:
            return
        if not path:
            self.read_folder()                    # says what is missing
            return
        path = os.path.join(self.setup.extraction.workdir, os.path.expanduser(path))

        def work(task):
            lines = []
            R.check(path, lines.append, task.progress, task)
            return lines
        self._start(work, self._checked, "Checking the result files…")

    def _checked(self, lines):
        good = lines[-1].startswith("RESULTS PASS")
        self._say(lines[-1], not good)
        self.services.log(*lines)
        self.services.message(lines[-1], error=not good)
        self.services.show_text(CHECK_TITLE, "\n".join(lines), "Every result file was read once. The last line is the "
                                                               "verdict; ? marks a title that is not confirmed.")

    def stop(self):
        """Before the window closes: end the threads. The reader looks at the request after each part of the file."""
        self._timer.stop()
        task, self.task, self._done = self.task, None, None
        if task is not None:
            task.cancel()
            task.join(STOP_S)
        self.map.stop(STOP_S)

    # ================================================================ layers
    def _shown(self):
        """(visible layers, highlighted ones or None for all visible)."""
        visible, chosen = self.layers.visible(), self.layers.selected()
        return visible, [i for i in chosen if i in visible] if chosen else None

    def _layers_changed(self):
        if self.data is not None:
            self.map.set_layers(*self._shown())
            self._show_counts()

    def _show_counts(self):
        if self.data is None:
            self.legend.set_counts(None)
            self.legend_of.set_full_text("rows of the highlighted layers")
            return
        visible, highlight = self._shown()
        ids = visible if highlight is None else highlight
        counts = [self.data.counts[i] for i in ids]
        self.legend.set_counts([sum(c) for c in zip(*counts)] if counts else [0] * (len(M.LEVEL_COLORS) + 1),
                               self.data.shapes.owner is not None)
        names = [self.data.names[i] for i in ids]
        self.legend_of.set_full_text("rows of all visible layers" if highlight is None else
                                     "rows of " + (", ".join(names) or "no layer"))

    # ================================================================ rows
    def _pointed(self, at):
        self.cursor.setText("" if at is None else "x %.3f um   y %.3f um" % tuple(v / float(R.DBU_PER_UM) for v in at))

    def _clicked(self, x, y, scale):
        if self.data is None:
            return
        from ..mapdata import grey_at, rows_at
        visible, highlight = self._shown()
        rows = rows_at(self.data, (x, y), NEAR * scale, visible, highlight)
        old = self.worst.blockSignals(True)       # the selection there is another row now
        self.worst.setCurrentCell(-1, -1)
        self.worst.blockSignals(old)
        self._select(rows, "at this point")
        grey = None if rows else grey_at(self.data, (x, y), NEAR * scale, visible)
        if grey:
            self.where.set_full_text(GREY)
            self.map.set_mark(grey)

    def _fill_worst(self):
        """The list of the worst rows, with all fields."""
        t, data = self.worst, self.data
        old = t.blockSignals(True)
        t.clear()
        t.setRowCount(0)
        if data is None:
            t.setColumnCount(0)
            self.worst_title.setText("Worst rows")
        else:
            fields = data.table.fields
            titles = ["Net"] + [f.title + (" (%s)" % f.unit if f.unit and "(%s)" % f.unit not in f.title else "")
                                for f in fields]
            t.setColumnCount(len(titles))
            t.setHorizontalHeaderLabels(titles)
            t.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
            t.setRowCount(len(data.worst))
            for k, (row, texts) in enumerate(zip(data.worst, data.texts)):
                t.setItem(k, 0, text_item(data.table.nets[int(data.table.data["net"][row])] or "(no net)"))
                for c, f in enumerate(fields):
                    t.setItem(k, c + 1, text_item(texts.get(f.column, "")))
            t.resizeColumnsToContents()
            self.worst_title.setText("%d worst rows of %s" % (len(data.worst), format(data.table.rows, ",")))
        t.blockSignals(old)

    def _worst_chosen(self, k):
        if self.data is not None and 0 <= k < len(self.data.worst):
            from ..mapdata import row_box
            row = self.data.worst[k]
            self._select([row], "worst row %d" % (k + 1))
            self.map.show_box(row_box(self.data.shapes, row))

    def _select(self, rows, where):
        """Rows to step through, the first one is shown."""
        self.at, self.step, self._where = rows, 0, where
        self._show_row()

    def walk(self, by):
        """Another one of the rows at the point."""
        if self.at:
            self.step = (self.step + by) % len(self.at)
            self._show_row()

    def _show_row(self):
        """Mark and fields of the row in question."""
        n = len(self.at)
        self.back_btn.setEnabled(n > 1)
        self.next_btn.setEnabled(n > 1)
        self.details.setRowCount(0)
        if not n:
            self.map.set_mark(None)
            self.where.set_full_text("No row %s" % self._where if self._where else "Selected row")
            return
        from ..mapdata import field_rows, row_box
        row = self.at[self.step]
        self.where.set_full_text("Selected: %s" % self._where if n == 1 and self._where != "at this point" else
                                 "Row %d of %d %s" % (self.step + 1, n, self._where))
        self.map.set_mark(row_box(self.data.shapes, row))
        try:
            fields = field_rows(self.data.table, row)
        except FlowError as e:
            self._say(str(e), True)
            return
        self.details.setRowCount(len(fields))
        for k, texts in enumerate(fields):
            for c, text in enumerate(texts):
                self.details.setItem(k, c, text_item(text, tip=text))

    # ================================================================ theme
    def recolor(self):
        self.legend.recolor()
        self.map.repaint_map()
        self.map.update()
