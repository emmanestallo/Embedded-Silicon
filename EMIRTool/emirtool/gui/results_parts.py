"""
results_parts.py -- the parts of the results viewer (results_view.py): the list of the layers, the legend, the division
of map and rows, and small labels and items.
"""
from .. import mapview as M
from . import theme
from .qt import QtCore, QtGui, QtWidgets, Signal
from .widgets import ChoiceField, ElidedLabel, draw_arrow, make_table, text_item

Qt = QtCore.Qt
LAYERS_TIP = "Click a layer to highlight it, Ctrl+click for more, Shift+click for a range. Click it again, or press " \
             "Esc, to end."

__all__ = ["LayerTable", "Legend", "LegendPage", "MapSplitter", "LoadButton", "FitLabel", "EndElided", "name_label",
           "number_item", "read_only", "size_text", "LAYERS_TIP"]


def size_text(n):
    for unit in ("B", "kB", "MB"):
        if n < 1000 or unit == "MB":
            return "%d B" % n if unit == "B" else "%.1f %s" % (n, unit)
        n /= 1000.0


def name_label(text):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("name")
    return lab


def number_item(text):
    it = text_item(text)
    it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
    return it


def read_only(table):
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setTabKeyNavigation(False)
    table.setWordWrap(False)
    return table


class EndElided(ElidedLabel):
    """Elided at its end: the first words count."""
    MODE = Qt.TextElideMode.ElideRight


class FitLabel(ElidedLabel):
    """Takes the width of its text, at most `most` pixels, and is elided where there is less room, down to `least`.
    keep: it does not get narrower with another text, so that its neighbours stay where they are. Without a text it
    takes no room."""

    def __init__(self, name, least, most, keep=False, parent=None):
        self.least, self.most, self.keep, self._widest = least, most, keep, 0
        super(FitLabel, self).__init__("", parent)
        self.setObjectName(name)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Preferred)

    def set_full_text(self, text):
        super(FitLabel, self).set_full_text(text)
        self.ensurePolished()                     # the font of the style sheet
        width = self.fontMetrics().horizontalAdvance(text) + 4 if text else 0
        self._widest = max(width, self._widest if self.keep and text else 0)
        self.setMinimumWidth(min(self.least, self._widest))
        self.updateGeometry()

    def sizeHint(self):
        return QtCore.QSize(min(self.most, self._widest), super(FitLabel, self).sizeHint().height())


class PathChoice(ChoiceField):
    """A list of paths: one too long for the field loses its middle, not its end, which tells two runs apart."""

    def shown_text(self):
        """(text drawn in the closed field, option of the style to draw it with)."""
        opt = QtWidgets.QStyleOptionComboBox()
        self.initStyleOption(opt)
        style = QtWidgets.QStyle
        room = self.style().subControlRect(style.ComplexControl.CC_ComboBox, opt,
                                           style.SubControl.SC_ComboBoxEditField, self).width() - 2
        opt.currentText = self.fontMetrics().elidedText(opt.currentText, QtCore.Qt.TextElideMode.ElideMiddle, room)
        return opt.currentText, opt

    def paintEvent(self, _event):
        p, opt = QtWidgets.QStylePainter(self), self.shown_text()[1]
        p.drawComplexControl(QtWidgets.QStyle.ComplexControl.CC_ComboBox, opt)
        p.drawControl(QtWidgets.QStyle.ControlElement.CE_ComboBoxLabel, opt)
        p.end()
        draw_arrow(self)


class LoadButton(QtWidgets.QPushButton):
    """Load, and Cancel while a table is read. The second press of a double click does nothing: it would cancel what the
    first one has started."""
    LOAD, CANCEL = "Load", "Cancel"

    def __init__(self, slot, parent=None):
        super(LoadButton, self).__init__(self.CANCEL, parent)
        self.ensurePolished()
        self.setMinimumWidth(self.sizeHint().width())        # the same width with both texts
        self.show_busy(False)
        self.clicked.connect(lambda _=False: slot())

    def show_busy(self, busy):
        self.setText(self.CANCEL if busy else self.LOAD)
        self.setToolTip("Stop reading (Esc)" if busy else
                        "Read the selected table and show its map (double-click or Return in the list)")

    def mouseDoubleClickEvent(self, ev):
        ev.accept()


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
        read_only(make_table(["Visible", "Layer", "Rows"], 1, 2, self))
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
            self.setItem(k, 1, text_item(name, tip="%s\n%s" % (name, LAYERS_TIP)))
            self.setItem(k, 2, number_item(format(count, ",")))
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
    an IR-drop table and the shapes of an EM table also the number of resistors without a row, in the same colour."""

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
        self.unrated[0].setToolTip("Resistors of the EM table without a row in the IR-drop table")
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
