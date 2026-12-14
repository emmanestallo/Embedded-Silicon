"""
plotarea.py -- a graph tab: a stack of strips sharing a linked x axis, with engineering axes, zoom/pan,
hover readout, cursors A/B, horizontal cursors, legend chips and drop targets.

GraphView(host, graph) draws a model.Graph. The host (the WaveViewer window) supplies the data and
receives the user's actions; the methods it must provide are listed in GraphView.__doc__.

Coordinates: pyqtgraph works in view coordinates, which are log10 of the data on log axes. vx()/dx()
convert x, vy()/dy() convert y. Every value shown to the user is in data units.
"""
import math
import os

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from ...units import format_eng, format_value
from . import compute as C
from . import style
from .model import MAX_FAMILY_TRACES, MODE_LABELS
from .style import E

MIME = "application/x-hspicetool-signals"
AXIS_W = 70
HOVER_PX = 8
LONG_TRACE = 20000                 # antialias below this many points
BUNDLE_ALPHA = 0.30
STEM_RANGE = 160.0                 # dB shown below the highest harmonic


def drop_item(pi, it):
    """Remove an item from a plot. A PlotDataItem with clip-to-view would look for a ViewBox after removal and find
    the PlotWidget instead (pyqtgraph raises in that case), so clipping is switched off first."""
    if isinstance(it, pg.PlotDataItem) and it.opts.get("clipToView"):
        it.opts["clipToView"] = False
        it.opts["autoDownsample"] = False
    pi.removeItem(it)


def add_item(pi, it):
    """Add an item to a plot; clip-to-view and auto downsampling are switched on only afterwards, because
    ViewBox.addItem puts the item into the scene before parenting it, and a clipping PlotDataItem would then
    take the PlotWidget for its view."""
    pi.addItem(it)
    if getattr(it, "_clip", False):
        it.opts["autoDownsampleFactor"] = 1.0      # min/max per pixel column: lossless for the eye, 5x fewer lines
        it.setClipToView(True)
        it.setDownsampling(auto=True, method="peak")


def grid_below_data(pi):
    """Stack the axes of PlotItem pi below its ViewBox, so that the grid is painted below the data.

    pyqtgraph (0.14) draws the grid lines in the AxisItems (the ticks extended across the view) and stacks the axes
    above the ViewBox (axis z 0.5, ViewBox z -100): every curve, marker and label box inside the ViewBox, whatever
    its own z, would lie under the grid. The ViewBox has no background (the plot background is the widget's), so
    the grid below it stays visible. The axes and the ViewBox do not overlap in their mouse shapes (AxisItem.shape
    excludes the grid lines), so dragging and wheel zoom on the axes are unchanged; tick labels and axis lines are
    drawn in the axis area, where the ViewBox (clipping its children) paints nothing. No cost per frame."""
    z = pi.vb.zValue() - 1.0
    for side in ("left", "bottom", "right", "top"):
        pi.getAxis(side).setZValue(z)


def eng(v, unit="", digits=4):
    """Display text of a value: SI prefix with a unit, a plain number without (units.format_value)."""
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "—"
    return format_value(v, digits, unit)


def _short(v):
    s = format_eng(v, 3)
    return s.replace(" ", "")


# ============================================================================ axis
class EngAxis(pg.AxisItem):
    """Ticks in engineering notation: linear axes divide by a common factor named in the axis title
    ('time (ns)'); log axes label each decade with its SI prefix (1k, 10M). A plain axis (quantity without
    unit) has no factor and no prefix: plain numbers, exponent form only for magnitudes below 1e-4 or from 1e6."""

    def __init__(self, orientation, **kw):
        super(EngAxis, self).__init__(orientation, **kw)
        self.factor = 1.0
        self.plain = False
        self._span = 1.0
        self.enableAutoSIPrefix(False)

    def set_factor(self, f):
        if f != self.factor:
            self.factor = f
            self.picture = None
            self.update()

    def set_plain(self, plain):
        """Unit-less axis: plain tick numbers (log decades 0.001 … 1000, not 1m … 1k)."""
        plain = bool(plain)
        if plain != self.plain:
            self.plain = plain
            self.picture = None
            self.update()

    def tickValues(self, minVal, maxVal, size):
        self._span = maxVal - minVal
        return super(EngAxis, self).tickValues(minVal, maxVal, size)

    def tickStrings(self, values, scale, spacing):
        if self.logMode:
            out = []
            for v in values:
                mant = round(10 ** (v - math.floor(v + 1e-9)), 6)
                major = abs(mant - 1) < 1e-6
                show = major or (self._span < 1.2 and mant in (2, 5)) or self._span < 0.5
                out.append(((format_value(10.0 ** v, 3) if self.plain else _short(10.0 ** v)) if show else ""))
            return out
        f = self.factor or 1.0
        sp = abs(spacing / f) if spacing else 1.0
        if sp <= 0 or not math.isfinite(sp):
            return ["%g" % (v / f) for v in values]
        big = max([abs(v / f) for v in values] or [0.0])
        if big >= 1e6 or 0 < big < 1e-4:                  # only reachable without a prefix factor (plain, dB)
            digits = max(1, min(12, int(math.floor(math.log10(big))) - int(math.floor(math.log10(sp))) + 1))
            return [format_value(v / f, digits) for v in values]
        dec = max(0, -int(math.floor(math.log10(sp) + 1e-9)))
        if abs(sp * 10 ** dec - round(sp * 10 ** dec)) > 1e-6:
            dec += 1
        dec = min(dec, 9)
        out = []
        for v in values:
            s = "%.*f" % (dec, v / f)
            if s.startswith("-") and float(s) == 0:
                s = s[1:]
            out.append(s)
        return out


# ============================================================================ view box with the viewer's mouse model
class StripViewBox(pg.ViewBox):
    """Wheel: zoom x at the mouse; Ctrl+wheel: zoom y; Shift+wheel: pan x. Left drag: zoom box (x only when
    flat, y too when taller than 12 px); middle drag: pan; click: select; double-click: fit; right: menu."""

    def __init__(self, strip):
        super(StripViewBox, self).__init__(enableMenu=False)
        self.strip = strip
        self.setMouseEnabled(x=True, y=True)

    def wheelEvent(self, ev, axis=None):
        try:
            delta = ev.delta()
        except AttributeError:
            delta = ev.angleDelta().y()
        if not delta:
            ev.ignore()
            return
        mods = ev.modifiers()
        p = self.mapToView(ev.pos())
        steps = delta / 120.0
        if mods & E.ShiftModifier:
            (x0, x1), _ = self.viewRange()
            self.translateBy(x=-0.1 * steps * (x1 - x0))
        elif mods & E.ControlModifier:
            s = 0.8 ** steps
            self.scaleBy(x=1.0, y=s, center=p)
        else:
            s = 0.8 ** steps
            self.scaleBy(x=s, y=1.0, center=p)
        ev.accept()
        self.strip.gview.user_zoomed(debounce=True)

    def mouseDragEvent(self, ev, axis=None):
        if axis is not None:
            super(StripViewBox, self).mouseDragEvent(ev, axis)
            self.strip.gview.user_zoomed(debounce=True)
            return
        btn = ev.button()
        if btn == E.MiddleButton or (btn == E.LeftButton and ev.modifiers() & E.ShiftModifier):
            ev.accept()
            a, b = self.mapToView(ev.lastPos()), self.mapToView(ev.pos())
            self.translateBy(x=a.x() - b.x(), y=a.y() - b.y())
            if ev.isFinish():
                self.strip.gview.user_zoomed()
            return
        if btn != E.LeftButton:
            ev.ignore()
            return
        ev.accept()
        p0, p1 = ev.buttonDownPos(), ev.pos()
        if not ev.isFinish():
            self.updateScaleBox(p0, p1)
            return
        self.rbScaleBox.hide()
        w, h = abs(p1.x() - p0.x()), abs(p1.y() - p0.y())
        a, b = self.mapToView(p0), self.mapToView(p1)
        if w < 4 and h <= 12:
            return
        self.strip.gview.zoom_box(self.strip, (min(a.x(), b.x()), max(a.x(), b.x())) if w >= 4 else None,
                                  (min(a.y(), b.y()), max(a.y(), b.y())) if h > 12 else None)

    def mouseClickEvent(self, ev):
        btn = ev.button()
        if btn == E.LeftButton:
            ev.accept()
            if ev.double():
                self.strip.gview.fit()
            else:
                self.strip.gview.click(self.strip, ev.scenePos(), ev.modifiers())
        elif btn == E.RightButton:
            ev.accept()
            self.strip.gview.click(self.strip, ev.scenePos(), ev.modifiers(), select_only=True)
            sp = ev.screenPos()
            self.strip.gview.host.plot_menu(self.strip.gview, self.strip.index, QtCore.QPoint(int(sp.x()), int(sp.y())))
        else:
            ev.ignore()


# ============================================================================ legend chips
class Chip(QtWidgets.QWidget):
    """Line sample, name, mode and the value at the mouse; click selects, Alt+click solos."""

    clicked = QtCore.Signal(str, bool)

    def __init__(self, parent, trace_id, pen, text, dim=False, selected=False):
        super(Chip, self).__init__(parent)
        self.trace_id = trace_id
        self.pen = pen
        self.text = text
        self.value = ""
        self.dim = dim
        self.selected = selected
        self.setCursor(E.PointingHandCursor)
        self.setFont(style.font(11))

    def set_value(self, v):
        if v != self.value:
            self.value = v
            self.update()

    VALUE_SLOT = "−000.000 mV/µs"           # room reserved for the value at the mouse (no re-flow on hover)

    def full_text(self):
        return self.text + (("  " + self.value) if self.value else "")

    def _w(self, fm, text):
        try:
            return fm.horizontalAdvance(text)
        except AttributeError:
            return fm.width(text)

    def sizeHint(self):
        fm = QtGui.QFontMetrics(self.font())
        w = self._w(fm, self.text) + (0 if self.dim else self._w(fm, "  " + self.VALUE_SLOT))
        return QtCore.QSize(w + 34, fm.height() + 4)

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        r = self.rect().adjusted(0, 0, -1, -1)
        bg = style.qcolor(style.c("plotBG"), 0.82)
        p.setBrush(QtGui.QBrush(bg))
        p.setPen(style.pen(style.c("accent") if self.selected else style.c("plotGrid"), 1))
        p.drawRoundedRect(r, 3, 3)
        pen = QtGui.QPen(self.pen)
        pen.setWidthF(max(1.5, pen.widthF()))
        if self.dim:
            pen.setColor(style.qcolor(style.c("dimFG")))
        p.setPen(pen)
        y = r.center().y()
        p.drawLine(5, y, 23, y)
        p.setPen(style.qcolor(style.c("dimFG") if self.dim else style.c("plotFG")))
        p.setFont(self.font())
        p.drawText(r.adjusted(28, 0, -4, 0), int(E.AlignVCenter | E.AlignLeft), self.full_text())
        p.end()

    def mousePressEvent(self, ev):
        if ev.button() == E.LeftButton:
            self.clicked.emit(self.trace_id, bool(ev.modifiers() & E.AltModifier))
            ev.accept()
        else:
            ev.ignore()


class ChipBar(QtWidgets.QFrame):
    """Chips in rows at the top left of the plot area; what does not fit becomes '+N more'."""

    def __init__(self, parent):
        super(ChipBar, self).__init__(parent)
        self.setObjectName("chipBar")
        self.chips = []
        self.more = None
        self.max_rows = 2

    def set_chips(self, chips):
        for ch in self.chips:
            ch.setParent(None)
            ch.deleteLater()
        if self.more is not None:
            self.more.setParent(None)
            self.more.deleteLater()
            self.more = None
        self.chips = chips
        for ch in chips:
            ch.setParent(self)
            ch.show()

    def layout_in(self, rect):
        """Flow the chips inside rect (QRect in parent coordinates)."""
        if self.more is not None:
            self.more.setParent(None)
            self.more.deleteLater()
            self.more = None
        x, y, rowh, rows = 0, 0, 0, 1
        width = max(80, rect.width())
        hidden = []
        for ch in self.chips:
            ch.adjustSize()
            sz = ch.sizeHint()
            if x > 0 and x + sz.width() > width:
                rows += 1
                x, y = 0, y + rowh + 3
                rowh = 0
            if rows > self.max_rows:
                ch.hide()
                hidden.append(ch)
                continue
            ch.setGeometry(x, y, sz.width(), sz.height())
            ch.show()
            x += sz.width() + 4
            rowh = max(rowh, sz.height())
        if hidden:
            names = [h.text for h in hidden]
            self.more = QtWidgets.QToolButton(self)
            self.more.setText("+%d more" % len(hidden))
            self.more.setToolTip("\n".join(names))
            self.more.setFont(style.font(11))
            self.more.adjustSize()
            self.more.move(min(x, width - self.more.width()), y)
            self.more.show()
        self.setGeometry(rect.x(), rect.y(), width, y + rowh + 2)
        self.raise_()
        return (y + rowh + 2) if self.chips else 0


# ============================================================================ one strip
class StripWidget(pg.PlotWidget):
    """One strip: a PlotWidget with engineering axes, cursor lines, hover items and the chip bar."""

    def __init__(self, gview, index):
        self.gview = gview
        self.index = index
        vb = StripViewBox(self)
        super(StripWidget, self).__init__(viewBox=vb, axisItems={"left": EngAxis("left"), "bottom": EngAxis("bottom")})
        self.vb = vb
        self.pi = self.getPlotItem()
        self.pi.hideButtons()
        self.pi.setMenuEnabled(False)
        grid_below_data(self.pi)
        vb.disableAutoRange()
        self.setAcceptDrops(True)
        self.setMinimumHeight(60)
        self.items = {}                  # trace id -> list of PlotDataItem
        self.sigs = {}                   # trace id -> render signature
        self.bundles = {}                # trace id -> (curves, highlight item)
        self.curves = {}                 # trace id -> [Curve] drawn
        self.extra = []                  # items owned by GraphView extras
        self.chipbar = ChipBar(self)
        self.chips = {}
        self._top = None
        self.lines = {}                  # "A"/"B" -> InfiniteLine
        self.flags = {}
        self.pills = {}
        self.band = None
        self.hline = pg.InfiniteLine(angle=90, movable=False)
        self.hline.setVisible(False)
        self.pi.addItem(self.hline, ignoreBounds=True)
        self.hdots = pg.ScatterPlotItem(size=7)
        self.pi.addItem(self.hdots, ignoreBounds=True)
        self.cdots = pg.ScatterPlotItem(size=7)
        self.pi.addItem(self.cdots, ignoreBounds=True)
        self.clabels = []
        self.tip = pg.TextItem(anchor=(0, 1))
        self.tip.setZValue(1000)
        self.tip.setVisible(False)
        self.pi.addItem(self.tip, ignoreBounds=True)
        self.hlines = []                  # horizontal cursors
        self.hlabel = None
        self.hint = pg.TextItem(anchor=(0.5, 0.5))
        self.hint.setVisible(False)
        self.hint.setParentItem(self.vb)
        self.scene().sigMouseMoved.connect(self._moved)
        vb.sigResized.connect(self.place_overlays)
        vb.sigRangeChanged.connect(self._range_changed)
        self.restyle()

    # ------------------------------------------------------------------ helpers
    @property
    def model(self):
        g = self.gview.graph
        return g.strips[self.index] if self.index < len(g.strips) else None

    def restyle(self):
        col = style.c()
        self.setBackground(col["plotBG"])
        for side in ("left", "bottom"):
            ax = self.pi.getAxis(side)
            ax.setPen(style.pen(col["plotGrid"], 1))
            ax.setTextPen(style.pen(col["plotFG"], 1))
            ax.setStyle(tickFont=style.font(11))
            ax.label.setDefaultTextColor(style.qcolor(col["plotFG"]))
        self.pi.getAxis("left").setWidth(AXIS_W)
        self.vb.rbScaleBox.setPen(style.pen(col["accent"], 1))
        self.vb.rbScaleBox.setBrush(QtGui.QBrush(style.qcolor(col["accent"], 0.12)))
        self.hline.setPen(style.pen(col["dimFG"], 1))
        self.tip.fill = QtGui.QBrush(style.qcolor(col["widgetBG"], 0.94))
        self.tip.border = style.pen(col["widgetBorder"], 1)
        self.tip.setColor(style.qcolor(col["fg"]))
        self.hint.setColor(style.qcolor(col["dimFG"]))
        self.set_active(self.gview.graph.active == self.index)

    def set_active(self, on):
        col = style.c()
        self.setStyleSheet("StripWidget { border: none; border-left: 3px solid %s; }"
                           % (col["accent"] if on and len(self.gview.graph.strips) > 1 else col["plotBG"]))

    def place_overlays(self):
        """Chips in a band above the plot area: the top margin of the plot is the height of the chip rows."""
        r = self.vb.sceneBoundingRect()
        tl = self.mapFromScene(r.topLeft())
        h = self.chipbar.layout_in(QtCore.QRect(tl.x(), 3, max(80, int(r.width())), 0))
        top = h + 5 if h else 6
        if top != self._top:
            self._top = top
            self.pi.setContentsMargins(0, top, 6, 0)

    def _range_changed(self, *_):
        self.gview.range_changed(self)

    def _moved(self, pos):
        if self.vb.sceneBoundingRect().contains(pos):
            self.gview.hover(self, pos)
        else:
            self.gview.hover(None, None)

    def leaveEvent(self, ev):
        self.gview.hover(None, None)
        super(StripWidget, self).leaveEvent(ev)

    # ------------------------------------------------------------------ drag and drop
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()
            self.gview.drag_active(True)
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dropEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()
            self.gview.drop(self.index, bytes(ev.mimeData().data(MIME)).decode("utf-8"))
        self.gview.drag_active(False)

    def dragLeaveEvent(self, ev):
        ev.accept()


class DropBand(QtWidgets.QLabel):
    """'Drop here for a new strip' below the last strip, shown while a signal is dragged over the graph."""

    def __init__(self, gview):
        super(DropBand, self).__init__("Drop here for a new strip")
        self.gview = gview
        self.setObjectName("dropBand")
        self.setAlignment(E.AlignCenter)
        self.setAcceptDrops(True)
        self.setFixedHeight(36)
        self.hide()

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()
            self.setProperty("hot", True)
            self.style().polish(self)
        else:
            ev.ignore()

    def dragLeaveEvent(self, ev):
        self.setProperty("hot", False)
        self.style().polish(self)

    def dropEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()
            self.gview.drop("new", bytes(ev.mimeData().data(MIME)).decode("utf-8"))
        self.setProperty("hot", False)
        self.gview.drag_active(False)


# ============================================================================ graph view
class GraphView(QtWidgets.QWidget):
    """A graph tab. host must provide: session, result(graph, trace) -> TraceResult, selected (trace id),
    select_trace(id), solo_trace(id), plot_menu(gview, strip_index, QPoint), view_changed(gview),
    cursors_changed(gview), drop_signals(gview, where, payload_json), hover_changed(gview, x), run_hidden(label),
    status(text)."""

    def __init__(self, host, graph, parent=None):
        super(GraphView, self).__init__(parent)
        self.host = host
        self.graph = graph
        self.strips = []
        self.mouse_x = None              # data x of the mouse (for a/b and zoom at the mouse)
        self.hover_x = None
        self._suppress = 0
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.header = QtWidgets.QLabel(" ")
        self.header.setObjectName("cursorHeader")
        self.header.setSizePolicy(E.Ignored, E.Fixed)
        lay.addWidget(self.header)
        self.splitter = QtWidgets.QSplitter(E.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(5)
        self.splitter.splitterMoved.connect(self._split_moved)
        lay.addWidget(self.splitter, 1)
        self.empty = QtWidgets.QLabel("Double-click a signal to plot it")
        self.empty.setObjectName("emptyHint")
        self.empty.setAlignment(E.AlignCenter)
        self.empty.setAcceptDrops(False)
        lay.addWidget(self.empty, 1)
        self.dropband = DropBand(self)
        lay.addWidget(self.dropband)
        self.setAcceptDrops(True)
        self._zoom_timer = QtCore.QTimer(self)
        self._zoom_timer.setSingleShot(True)
        self._zoom_timer.setInterval(350)
        self._zoom_timer.timeout.connect(self._push_zoom)
        self._range_timer = QtCore.QTimer(self)
        self._range_timer.setSingleShot(True)
        self._range_timer.setInterval(60)
        self._range_timer.timeout.connect(self._range_settled)
        self.rebuild()

    # ------------------------------------------------------------------ coordinates
    def vx(self, x):
        if x is None:
            return None
        if self.graph.logx:
            return math.log10(x) if x > 0 else None
        return x

    def dx(self, v):
        return 10.0 ** v if self.graph.logx else v

    @staticmethod
    def vy(strip_model, y):
        if y is None or not math.isfinite(y):
            return None
        if strip_model is not None and strip_model.logy:
            return math.log10(y) if y > 0 else None
        return y

    @staticmethod
    def dy(strip_model, v):
        return 10.0 ** v if strip_model is not None and strip_model.logy else v

    def xkind(self):
        """('time' | 'freq' | 'other') of the x axis, from the first curve."""
        for s in self.strips:
            for cs in s.curves.values():
                for c in cs:
                    if C.is_time_axis(c.xname, c.xunit):
                        return "time"
                    if C.is_freq_axis_name(c.xname, c.xunit):
                        return "freq"
                    return "other"
        return "other"

    # ------------------------------------------------------------------ structure
    def rebuild(self):
        """Recreate the strip widgets from the model (after strips were added, removed or merged)."""
        old_x = self.view_x()
        for s in self.strips:
            s.setParent(None)
            s.deleteLater()
        self.strips = []
        g = self.graph
        for i, sm in enumerate(g.strips):
            sw = StripWidget(self, i)
            self.strips.append(sw)
            self.splitter.addWidget(sw)
            sw.pi.setLogMode(x=g.logx, y=sm.logy)
            sw.pi.showGrid(x=g.grid, y=g.grid, alpha=0.6)
            if i > 0:
                sw.vb.setXLink(self.strips[0].vb)
        for i, sw in enumerate(self.strips):
            last = i == len(self.strips) - 1
            ax = sw.pi.getAxis("bottom")
            ax.setStyle(showValues=last)
            if not last:
                ax.setLabel("")
        tot = max(1, self.splitter.height())
        hs = [max(0.05, sm.height) for sm in g.strips]
        if hs:
            self.splitter.setSizes([int(tot * h / sum(hs)) for h in hs])
        has = bool(self.strips)
        self.splitter.setVisible(has)
        self.empty.setVisible(not has)
        self.render(fit_new=True, keep_x=old_x)

    def _split_moved(self, *_):
        sizes = self.splitter.sizes()
        tot = float(sum(sizes)) or 1.0
        for sm, h in zip(self.graph.strips, sizes):
            sm.height = round(h / tot * len(sizes), 4)
        self.host.view_changed(self)

    def set_active_strip(self, index):
        self.graph.active = index
        for s in self.strips:
            s.set_active(s.index == index)

    def restyle(self):
        for s in self.strips:
            s.restyle()
            s.sigs = {}
        self.render()

    # ------------------------------------------------------------------ data -> items
    def _trace_pens(self, trace, n):
        pens = []
        sel = self.host.selected == trace.id
        for k in range(n):
            slot = trace.slots[k] if k < len(trace.slots) else (trace.slots[0] if trace.slots else 0)
            pens.append(style.trace_pen(trace, slot, highlight=sel))
        return pens

    def _xy_view(self, curve, sm):
        """Data arrays for pyqtgraph with non-positive values removed on log axes (no warnings); in stem (harmonic)
        graphs, dB levels more than STEM_RANGE below the curve's highest are numerical zeros and left out."""
        x, y = curve.x, curve.y
        if self.graph.params.get("stem") and C.is_db_unit(getattr(curve, "unit", "")):
            fin = y[np.isfinite(y)]
            if fin.size:
                with np.errstate(invalid="ignore"):
                    y = np.where(y >= fin.max() - STEM_RANGE, y, np.nan)
        if self.graph.logx:
            keep = x > 0
            if not np.all(keep):
                x, y = x[keep], y[keep]
        if sm.logy:
            with np.errstate(invalid="ignore"):
                bad = ~(y > 0)
            if np.any(bad):
                y = np.where(bad, np.nan, y)
        return x, y

    def _make_item(self, x, y, pen, monotonic, points=False):
        n = x.size
        if n == 1:
            it = pg.PlotDataItem(x, y, pen=None, symbol="o", symbolSize=7, symbolPen=pen, symbolBrush=pen.color())
            return it
        if n >= LONG_TRACE and pen.widthF() > 1.0:
            pen = QtGui.QPen(pen)                 # Qt's raster engine strokes lines wider than 1 px ~10x slower:
            pen.setWidthF(1.0)                    # long traces are drawn 1 px wide (133 -> 13 ms for 8 x 1 M points)
        it = pg.PlotDataItem(x, y, pen=pen, connect="finite", antialias=n < LONG_TRACE)
        it._clip = bool(monotonic)          # clip-to-view and peak downsampling: set after addItem (see add_item)
        if points:
            it.setSymbol("o")
            it.setSymbolSize(4)
            it.setSymbolPen(None)
            it.setSymbolBrush(pen.color())
        return it

    def render(self, fit_new=False, keep_x=None):
        """Bring the plot items up to date with the model and the data (only changed traces are rebuilt)."""
        newdata = False
        hidden = set(self.host.session.hidden_runs)
        for sw in self.strips:
            sm = sw.model
            if sm is None:
                continue
            wanted = set(t.id for t in sm.traces)
            for tid in list(sw.items):
                if tid not in wanted:
                    for it in sw.items.pop(tid):
                        drop_item(sw.pi, it)
                    sw.sigs.pop(tid, None)
                    sw.bundles.pop(tid, None)
                    sw.curves.pop(tid, None)
            chips = []
            for t in sm.traces:
                res = self.host.result(self.graph, t)
                visible = t.visible and t.dataset not in hidden and res.ok
                sig = (id(res), t.visible, t.dataset in hidden, tuple(t.slots), t.color, t.width, t.dash, t.markers,
                       self.graph.logx, sm.logy, self.host.selected == t.id, t.envelope, self.graph.points,
                       style.name())
                if sw.sigs.get(t.id) != sig:
                    for it in sw.items.pop(t.id, []):
                        drop_item(sw.pi, it)
                    sw.bundles.pop(t.id, None)
                    items = []
                    curves = res.curves if res.ok else []
                    sw.curves[t.id] = curves
                    if visible and curves:
                        items = self._items_for(sw, sm, t, curves)
                        if t.id not in sw.sigs:
                            newdata = True
                    for it in items:
                        add_item(sw.pi, it)
                    sw.items[t.id] = items
                    sw.sigs[t.id] = sig
                chips.append(self._chip_for(sw, t, res, visible))
            sw.chipbar.set_chips(chips)
            sw.chips = dict((ch.trace_id, ch) for ch in chips)
            sw.place_overlays()
            self.render_extras(sw)
        self._update_axis_titles()
        if fit_new and newdata:
            if keep_x is not None:
                self.fit(push=False, keep_x=keep_x)
            elif self.graph.xrange is not None and self._suppress == 0:
                self.set_view({"x": self.graph.xrange, "y": dict((s.id, s.yrange) for s in self.graph.strips)})
            else:
                self.fit(push=True)
        self.update_cursors()
        self.update_header()

    def stem_base(self, sm, y):
        """Baseline of stems: 0 on linear axes, a round dB value below the lowest finite level for dB units
        (at most 160 dB below the highest), a decade below the smallest positive value on log axes."""
        fin = y[np.isfinite(y)]
        if sm.logy:
            pos = fin[fin > 0]
            return 10.0 ** math.floor(math.log10(pos.min())) if pos.size else 1e-12
        if self._db_strip(sm):
            if fin.size == 0:
                return 0.0
            return max(math.floor(fin.min() / 10.0) * 10.0 - 10.0, math.floor(fin.max() / 10.0) * 10.0 - STEM_RANGE)
        return 0.0

    def _db_strip(self, sm):
        for t in sm.traces:
            for sw in self.strips:
                cs = sw.curves.get(t.id)
                if cs:
                    return C.is_db_unit(cs[0].unit)
        return False

    def _stem_items(self, sm, t, curves):
        items = []
        pens = self._trace_pens(t, len(curves))
        for c, pen in zip(curves, pens):
            x, y = self._xy_view(c, sm)
            if x.size == 0:
                continue
            with np.errstate(invalid="ignore"):
                y = np.where(np.isfinite(y), y, np.nan)
            base = self.stem_base(sm, y)
            if not sm.logy:
                y = np.where(np.isfinite(y), np.maximum(y, base), np.nan)
            xs = np.repeat(x, 3)
            ys = np.empty(xs.size)
            ys[0::3] = base
            ys[1::3] = y
            ys[2::3] = np.nan
            stem = pg.PlotDataItem(xs, ys, pen=pen, connect="finite", antialias=True)
            mk = pg.PlotDataItem(x, y, pen=None, symbol="o", symbolSize=8, symbolPen=style.pen(style.c("plotBG"), 1),
                                 symbolBrush=pen.color())
            items += [stem, mk]
        return items

    def _items_for(self, sw, sm, t, curves):
        items = []
        if self.graph.params.get("stem") and len(curves) <= MAX_FAMILY_TRACES:
            return self._stem_items(sm, t, curves)
        if len(curves) > MAX_FAMILY_TRACES:
            x, y = C.concat_nan(curves)
            if self.graph.logx or sm.logy:
                fake = C.Curve.__new__(C.Curve)
                fake.x, fake.y = x, y
                x, y = self._xy_view(fake, sm)
            pen = self._trace_pens(t, 1)[0]
            pen.setColor(style.qcolor(pen.color().name(), BUNDLE_ALPHA))
            pen.setWidthF(1.0)
            it = pg.PlotDataItem(x, y, pen=pen, connect="finite", antialias=False)
            items.append(it)
            hl = pg.PlotDataItem([], [], pen=style.pen(style.c("plotFG"), 2.0))
            hl.setZValue(50)
            items.append(hl)
            sw.bundles[t.id] = (curves, hl)
        else:
            pens = self._trace_pens(t, len(curves))
            for c, pen in zip(curves, pens):
                x, y = self._xy_view(c, sm)
                if x.size == 0:
                    continue
                vis = self.graph.points or t.markers
                if self.graph.kind == "eye":
                    pen = QtGui.QPen(pen)
                    pen.setColor(style.qcolor(pen.color().name(), 0.45))
                    pen.setWidthF(1.0)
                items.append(self._make_item(x, y, pen, c.monotonic, points=t.markers))
                if vis and not t.markers:
                    items[-1].setProperty("autoPoints", True)
        if t.envelope and len(curves) > 1:
            env = self.host.envelope(self.graph, t)
            if env is not None:
                ex, mean, lo, hi = env
                for arr, dash, w in ((mean, "solid", 2.0), (lo, "dashed", 1.5), (hi, "dashed", 1.5)):
                    fake = C.Curve.__new__(C.Curve)
                    fake.x, fake.y = ex, arr
                    vx_, vy_ = self._xy_view(fake, sm)
                    it = pg.PlotDataItem(vx_, vy_, pen=style.pen(style.c("plotFG"), w, dash), connect="finite")
                    it.setZValue(60)
                    items.append(it)
        return items

    def chip_text(self, t, res):
        txt = t.label
        if len(self.host.session.run_slots) > 1 and t.dataset and t.kind != "measure":
            txt = "%s · %s" % (txt, t.dataset)
        if res.ok and res.curves and ((res.curves[0].is_complex and not res.curves[0].xy)
                                      or t.mode in ("db10", "ratio")):
            txt += " [%s]" % MODE_LABELS.get(t.mode, t.mode)
        if res.ok and len(res.curves) > MAX_FAMILY_TRACES:
            txt += " (%d members)" % len(res.curves)
        elif res.ok and len(res.curves) > 1:
            txt += " (%d)" % len(res.curves)
        if not res.ok:
            txt += "  (%s)" % ("pending" if res.status == "pending" else "missing")
        return txt

    def _chip_for(self, sw, t, res, visible):
        pen = self._trace_pens(t, 1)[0]
        ch = Chip(sw, t.id, pen, self.chip_text(t, res), dim=not visible, selected=self.host.selected == t.id)
        if not res.ok:
            ch.setToolTip(res.message)
        ch.clicked.connect(self._chip_clicked)
        return ch

    def _chip_clicked(self, tid, alt):
        if alt:
            self.host.solo_trace(tid)
        else:
            self.host.select_trace(tid)

    def render_extras(self, sw):
        """Hook for special graphs (spectrum markers, eye readout)."""

    # ------------------------------------------------------------------ axes
    def _update_axis_titles(self):
        if not self.strips:
            return
        g = self.graph
        (x0, x1), _ = self.strips[0].vb.viewRange()
        xunit, xname = "", ""
        for sw in self.strips:
            for cs in sw.curves.values():
                if cs:
                    xunit, xname = cs[0].xunit, cs[0].xname
                    break
            if xunit or xname:
                break
        if g.kind == "xy" and xname:
            pass
        vmax = max(abs(x0), abs(x1)) if not g.logx else 1.0
        title, f = C.axis_title([xunit], vmax, xname)
        if g.logx:
            title, f = (C.quantity(xunit, xname) + (" (%s)" % xunit if xunit else "")).strip(), 1.0
        if g.kind == "xy":
            xs = next((t.x_source for t in g.traces() if t.x_source), "")
            if xs:
                q = C.quantity(xunit, "")
                title = ("%s %s" % (q, xs)).strip() + (title[title.rfind(" ("):] if " (" in title else "")
        bottom = self.strips[-1].pi.getAxis("bottom")
        for sw in self.strips:
            sw.pi.getAxis("bottom").set_factor(f)
            sw.pi.getAxis("bottom").set_plain(not xunit)
        if bottom.labelText != title:
            bottom.setLabel(title)
        for sw in self.strips:
            sm = sw.model
            if sm is None:
                continue
            units, sources = [], []
            for t in sm.traces:
                cs = sw.curves.get(t.id) or []
                if cs and cs[0].unit not in units:
                    units.append(cs[0].unit)
                if cs:
                    sources.append(t.source if not t.x_source else "")
            _, (y0, y1) = sw.vb.viewRange()
            ax = sw.pi.getAxis("left")
            ax.set_plain(units == [""])
            if sm.logy:
                title = C.axis_title(units, 1.0)[0] if len(units) > 1 else (
                    (C.quantity(units[0]) + (" (%s)" % units[0] if units[0] else "")).strip() if units else "")
                ax.set_factor(1.0)
            else:
                title, fy = C.axis_title(units, max(abs(y0), abs(y1)))
                ax.set_factor(fy)
            title = C.strip_title(sources, units) or title
            if ax.labelText != title:
                ax.setLabel(title)

    # ------------------------------------------------------------------ views and zoom
    def view_x(self):
        if not self.strips:
            return None
        (a, b), _ = self.strips[0].vb.viewRange()
        return [self.dx(a), self.dx(b)]

    def current_view(self):
        """{'x': [x0, x1] (data units), 'y': {strip id: [y0, y1] (data units)}}"""
        if not self.strips:
            return {"x": None, "y": {}}
        ys = {}
        for sw in self.strips:
            sm = sw.model
            _, (a, b) = sw.vb.viewRange()
            ys[sm.id] = [self.dy(sm, a), self.dy(sm, b)]
        return {"x": self.view_x(), "y": ys}

    def set_view(self, view):
        if not self.strips or not view:
            return
        self._suppress += 1
        try:
            xr = view.get("x")
            if xr and (not self.graph.logx or (xr[0] > 0 and xr[1] > 0)):
                self.strips[0].vb.setXRange(self.vx(xr[0]), self.vx(xr[1]), padding=0)
            for sw in self.strips:
                yr = (view.get("y") or {}).get(sw.model.id)
                if yr and (not sw.model.logy or (yr[0] > 0 and yr[1] > 0)):
                    sw.vb.setYRange(self.vy(sw.model, yr[0]), self.vy(sw.model, yr[1]), padding=0)
        finally:
            self._suppress -= 1
        self._store_view()

    def data_bounds(self, strip=None, xr=None):
        """x bounds of all visible curves, or y bounds of one strip (within xr when given), in view units."""
        xs, ys = [], []
        if xr is not None:
            xr = (self.dx(xr[0]), self.dx(xr[1]))             # view units -> data units
        for sw in (self.strips if strip is None else [strip]):
            sm = sw.model
            for t in sm.traces:
                if not t.visible or t.dataset in self.host.session.hidden_runs:
                    continue
                for c in sw.curves.get(t.id, []):
                    x, y = self._xy_view(c, sm)
                    if x.size == 0:
                        continue
                    if xr is not None and c.monotonic:
                        i0, i1 = np.searchsorted(x, [xr[0], xr[1]])
                        i0 = max(0, i0 - 1)
                        i1 = min(x.size, i1 + 1)
                        x, y = x[i0:i1], y[i0:i1]
                    elif xr is not None:
                        sel = (x >= xr[0]) & (x <= xr[1])
                        x, y = x[sel], y[sel]
                    fx = x[np.isfinite(x)]
                    fy = y[np.isfinite(y)]
                    if fx.size:
                        xs += [float(fx.min()), float(fx.max())]
                    if fy.size:
                        ys += [float(fy.min()), float(fy.max())]
        def conv(v, log):
            return [math.log10(a) for a in v if a > 0] if log else v
        xs = conv(xs, self.graph.logx)
        ys = conv(ys, strip is not None and strip.model.logy)
        bx = (min(xs), max(xs)) if xs else None
        by = (min(ys), max(ys)) if ys else None
        return bx, by

    @staticmethod
    def _pad(lo, hi, frac=0.05):
        if hi == lo:
            d = abs(hi) * 0.1 or 1.0
            return lo - d, hi + d
        d = (hi - lo) * frac
        return lo - d, hi + d

    def fit(self, push=True, keep_x=None):
        """Show all data (F, double-click); keep_x keeps that x window if it overlaps the data."""
        if not self.strips:
            return
        self._suppress += 1
        try:
            bx, _ = self.data_bounds()
            xr = None
            if bx is not None:
                xr = (bx[0], bx[1]) if bx[1] > bx[0] else self._pad(bx[0], bx[1])
                if keep_x is not None:
                    kx = (self.vx(keep_x[0]), self.vx(keep_x[1]))
                    if None not in kx and kx[0] < bx[1] and kx[1] > bx[0]:
                        xr = kx
                self.strips[0].vb.setXRange(xr[0], xr[1], padding=0 if keep_x is not None else 0.01)
            for sw in self.strips:
                self._fit_y(sw, xr)
        finally:
            self._suppress -= 1
        self._store_view()
        if push:
            self._push_zoom()

    def _fit_y(self, sw, xr=None):
        _, by = self.data_bounds(sw, xr)
        if by is not None:
            lo, hi = self._pad(by[0], by[1], 0.06)
            sw.vb.setYRange(lo, hi, padding=0)

    def fit_y(self, index):
        if 0 <= index < len(self.strips):
            (a, b), _ = self.strips[0].vb.viewRange()
            self._fit_y(self.strips[index], (a, b))
            self.user_zoomed()

    def zoom(self, factor, center_x=None):
        """Zoom x by `factor` (< 1 zooms in) around center_x (data units) or the centre."""
        if not self.strips:
            return
        (a, b), _ = self.strips[0].vb.viewRange()
        c = self.vx(center_x) if center_x is not None else None
        if c is None:
            c = 0.5 * (a + b)
        self.strips[0].vb.setXRange(c - (c - a) * factor, c + (b - c) * factor, padding=0)
        self.user_zoomed()

    def zoom_to_cursors(self):
        s = self.host.session
        a, b = s.cursor(self.graph.xkey, "A"), s.cursor(self.graph.xkey, "B")
        if a is None or b is None or a == b or not self.strips:
            self.host.status("Zoom to cursors needs both cursors A and B.")
            return
        va, vb_ = self.vx(min(a, b)), self.vx(max(a, b))
        if va is None or vb_ is None:
            return
        d = 0.05 * (vb_ - va)
        self.strips[0].vb.setXRange(va - d, vb_ + d, padding=0)
        self.user_zoomed()

    def zoom_box(self, sw, xr, yr):
        if xr is not None:
            self.strips[0].vb.setXRange(xr[0], xr[1], padding=0)
        if yr is not None:
            sw.vb.setYRange(yr[0], yr[1], padding=0)
        self.user_zoomed()

    def user_zoomed(self, debounce=False):
        if debounce:
            self._zoom_timer.start()
        else:
            self._zoom_timer.stop()
            self._push_zoom()

    def _push_zoom(self):
        self._store_view()
        self.graph.push_zoom(self.current_view())

    def prev_zoom(self):
        v = self.graph.prev_zoom()
        if v is None:
            self.host.status("No earlier zoom.")
            return
        self.set_view(v)

    def next_zoom(self):
        v = self.graph.next_zoom()
        if v is None:
            self.host.status("No later zoom.")
            return
        self.set_view(v)

    def has_data(self):
        return any(cs for sw in self.strips for cs in sw.curves.values())

    def _store_view(self):
        if not self.has_data():                 # nothing drawn (data not loaded yet): keep the stored view
            return
        v = self.current_view()
        self.graph.xrange = v["x"] if v["x"] and v["x"][0] < v["x"][1] else None
        for sm in self.graph.strips:
            yr = v["y"].get(sm.id)
            sm.yrange = yr if yr and yr[0] < yr[1] else None

    def range_changed(self, sw):
        self._update_axis_titles()
        self._range_timer.start()

    def _range_settled(self):
        self._update_axis_titles()
        self._update_points()
        self.update_cursors()
        self._store_view()
        self.host.view_changed(self)

    def _update_points(self):
        """Sample dots when the view holds at most one sample per 6 px of width (Sample Points on)."""
        if not self.graph.points or not self.strips:
            return
        (a, b), _ = self.strips[0].vb.viewRange()
        width = max(1.0, self.strips[0].vb.width())
        for sw in self.strips:
            sm = sw.model
            for t in sm.traces:
                for c, it in zip(sw.curves.get(t.id, []), sw.items.get(t.id, [])):
                    if not it.property("autoPoints"):
                        continue
                    x, _ = self._xy_view(c, sm)
                    if c.monotonic:
                        n = int(np.searchsorted(x, b) - np.searchsorted(x, a))
                    else:
                        n = int(np.count_nonzero((x >= a) & (x <= b)))
                    if n <= width / 6.0:
                        it.setSymbol("o")
                        it.setSymbolSize(4)
                        it.setSymbolPen(None)
                        it.setSymbolBrush(it.opts["pen"].color() if hasattr(it.opts["pen"], "color") else None)
                    else:
                        it.setSymbol(None)

    # ------------------------------------------------------------------ toggles
    def set_logx(self, on):
        self.graph.logx = bool(on)
        keep = self.graph.xrange
        for sw in self.strips:
            sw.pi.setLogMode(x=self.graph.logx, y=sw.model.logy)
            sw.sigs = {}
        self.render()
        self.fit(push=True, keep_x=keep if keep and (not on or keep[0] > 0) else None)

    def set_logy(self, index, on):
        if not 0 <= index < len(self.strips):
            return
        sw = self.strips[index]
        sw.model.logy = bool(on)
        sw.pi.setLogMode(x=self.graph.logx, y=sw.model.logy)
        sw.sigs = {}
        self.render()
        (a, b), _ = self.strips[0].vb.viewRange()
        self._fit_y(sw, (a, b))
        self.user_zoomed()

    def set_grid(self, on):
        self.graph.grid = bool(on)
        for sw in self.strips:
            sw.pi.showGrid(x=on, y=on, alpha=0.6)

    def set_points(self, on):
        self.graph.points = bool(on)
        for sw in self.strips:
            sw.sigs = {}
        self.render()
        self._update_points()

    # ------------------------------------------------------------------ picking
    def nearest_trace(self, sw, scene_pos, max_px=HOVER_PX):
        """(trace id, curve) nearest to scene_pos within max_px pixels in strip sw, or (None, None)."""
        sm = sw.model
        p = sw.vb.mapSceneToView(scene_pos)
        px, py = sw.vb.viewPixelSize()
        best = (None, None, max_px)
        for t in sm.traces:
            if not t.visible or t.dataset in self.host.session.hidden_runs:
                continue
            for c in sw.curves.get(t.id, []):
                if c.monotonic:
                    y = C.value_at(c, self.dx(p.x()), self.graph.logx)
                    vy = self.vy(sm, y)
                    if vy is None:
                        continue
                    d = abs(vy - p.y()) / max(py, 1e-300)
                else:
                    x, y = self._xy_view(c, sm)
                    if sm.logy:
                        y = np.log10(y)
                    if self.graph.logx:
                        x = np.log10(x)
                    with np.errstate(invalid="ignore"):
                        dd = ((x - p.x()) / px) ** 2 + ((y - p.y()) / py) ** 2
                    if not np.any(np.isfinite(dd)):
                        continue
                    d = math.sqrt(float(np.nanmin(dd)))
                if d < best[2]:
                    best = (t.id, c, d)
        return best[0], best[1]

    def click(self, sw, scene_pos, mods, select_only=False):
        self.set_active_strip(sw.index)
        tid, _ = self.nearest_trace(sw, scene_pos)
        if tid is not None:
            if mods & E.AltModifier and not select_only:
                self.host.solo_trace(tid)
            else:
                self.host.select_trace(tid)
        elif not select_only:
            self.host.select_trace(None)
        self.host.view_changed(self)

    # ------------------------------------------------------------------ hover
    def hover(self, sw, scene_pos):
        if sw is None:
            for s in self.strips:
                s.hline.setVisible(False)
                s.hdots.setData([], [])
                s.tip.setVisible(False)
                for tid, (curves, hl) in s.bundles.items():
                    hl.setData([], [])
                for ch in s.chips.values():
                    ch.set_value("")
            self.hover_x = None
            self.host.hover_changed(self, None)
            return
        p = sw.vb.mapSceneToView(scene_pos)
        x = self.dx(p.x())
        stem = bool(self.graph.params.get("stem"))
        if stem:
            x = self.snap_to_sample(x, [sw])
            vx_ = self.vx(x)
            if vx_ is not None:
                p = QtCore.QPointF(vx_, p.y())
        self.mouse_x = x
        self.hover_x = x
        lines = []
        for s in self.strips:
            sm = s.model
            s.hline.setPos(p.x())
            s.hline.setVisible(True)
            xs, ys, brushes = [], [], []
            for t in sm.traces:
                if not t.visible or t.dataset in self.host.session.hidden_runs:
                    continue
                curves = s.curves.get(t.id, [])
                if not curves:
                    continue
                if t.id in s.bundles:
                    hl_txt = self._hover_bundle(s, t, x, p if s is sw else None)
                    if s is sw and hl_txt:
                        lines.append(hl_txt)
                    continue
                pens = self._trace_pens(t, len(curves))
                vals = []
                for c, pen in zip(curves, pens):
                    if c.xy:
                        continue
                    y = C.value_at(c, x, self.graph.logx)
                    vy = self.vy(sm, y)
                    if vy is not None:
                        xs.append(p.x())
                        ys.append(vy)
                        brushes.append(pg.mkBrush(pen.color()))
                    vals.append((c, y, pen))
                if t.id in s.chips:
                    s.chips[t.id].set_value(eng(vals[0][1], vals[0][0].unit) if len(vals) == 1 else "")
                if s is sw:
                    for c, y, pen in vals:
                        name = t.label + (c.mlabel or "") + ((" · " + c.run) if len(self.host.session.run_slots) > 1
                                                             else "")
                        txt = eng(y, c.unit, 5)
                        if stem:
                            txt += self._harmonic_text(c, x)
                        lines.append(self._tip_line(pen.color().name(), name, txt))
            s.hdots.setData(xs, ys, brush=brushes, pen=pg.mkPen(style.c("plotBG"), width=1.5))
        for s in self.strips:
            s.tip.setVisible(False)
        if lines:
            xu = ""
            for cs in sw.curves.values():
                if cs:
                    xu = cs[0].xunit
                    break
            head = "<b>%s</b>" % eng(x, xu, 6)
            sw.tip.setHtml("<div style='font-size:11px'>%s<br>%s</div>" % (head, "<br>".join(lines[:16])))
            vr = sw.vb.viewRect()
            right = p.x() > vr.left() + 0.6 * vr.width()
            top = p.y() > vr.top() + 0.5 * vr.height() if vr.height() > 0 else False
            sw.tip.setAnchor((1.0 if right else 0.0, 0.0 if top else 1.0))
            ppx, ppy = sw.vb.viewPixelSize()
            sw.tip.setPos(p.x() + (-10 if right else 10) * ppx, p.y())
            sw.tip.setVisible(True)
        self.host.hover_changed(self, x)

    def _harmonic_text(self, c, x):
        """'  ∠ φ°  k = 3' for a stem (harmonic) sample at x: phase of the complex value and harmonic index."""
        i, k = C.harmonic_index(c.wave.x, x)
        if i < 0 or abs(c.wave.x[i] - x) > 1e-9 * max(1.0, abs(x)):
            return ""
        out = ""
        v = c.wave.y[i]
        if np.iscomplexobj(c.wave.y):
            out += "  ∠ %.1f°" % math.degrees(math.atan2(v.imag, v.real))
        if k is not None:
            out += ("  k = %d" % round(k)) if abs(k - round(k)) < 1e-6 else ("  k ≈ %.3g" % k)
        return out + "  (#%d)" % i

    def snap_to_sample(self, x, strips=None):
        """x of the sample nearest to x (in screen distance along x) among the visible curves."""
        best, bx = None, x
        for sw in (strips or self.strips):
            for t in sw.model.traces:
                if not t.visible:
                    continue
                for c in sw.curves.get(t.id, []):
                    i = C.nearest_sample(c, x)
                    if i < 0:
                        continue
                    xv = float(c.x[i])
                    a, b = self.vx(xv), self.vx(x)
                    if a is None or b is None:
                        continue
                    d = abs(a - b)
                    if best is None or d < best:
                        best, bx = d, xv
        return bx

    def _tip_line(self, color, name, value):
        swatch = "<span style='color:%s'>&#9632;</span>" % color
        return "%s %s: <b>%s</b>" % (swatch, name.replace("<", "&lt;"), value)

    def _hover_bundle(self, s, t, x, p):
        """Highlight the member nearest the mouse (in y) in a bundle; returns the tooltip line."""
        curves, hl = s.bundles[t.id]
        sm = s.model
        vals = np.array([C.value_at(c, x, self.graph.logx) for c in curves])
        if p is None or not np.any(np.isfinite(vals)):
            hl.setData([], [])
            return ""
        vy = np.array([self.vy(sm, v) if v is not None and math.isfinite(v) else np.nan for v in vals], dtype=float)
        k = int(np.nanargmin(np.abs(vy - p.y()))) if np.any(np.isfinite(vy)) else -1
        if k < 0:
            hl.setData([], [])
            return ""
        c = curves[k]
        hx, hy = self._xy_view(c, sm)
        hl.setData(hx, hy)
        self.highlighted = (t.id, k)
        col = style.trace_color(t.slots[0] if t.slots else 0)
        name = "%s%s" % (t.label, c.mlabel or (" member %d" % k))
        return self._tip_line(col, name, eng(vals[k], c.unit, 5))

    # ------------------------------------------------------------------ cursors
    def place_cursor(self, which, x=None):
        """Place cursor A or B at data x (default: the mouse, else 1/3 or 2/3 of the view)."""
        if not self.strips:
            return
        if x is None:
            x = self.mouse_x
        if x is None:
            (a, b), _ = self.strips[0].vb.viewRange()
            x = self.dx(a + (b - a) * (1 / 3.0 if which == "A" else 2 / 3.0))
        x = self.snap(x)
        self.host.session.set_cursor(self.graph.xkey, which, x)
        self.update_cursors()
        self.host.cursors_changed(self)

    def snap(self, x):
        s = self.host.session
        if self.graph.params.get("stem"):
            return self.snap_to_sample(x)
        if not s.snap or self.host.selected is None:
            return x
        for sw in self.strips:
            cs = sw.curves.get(self.host.selected)
            if cs:
                i = C.nearest_sample(cs[0], x)
                if i >= 0:
                    return float(cs[0].x[i])
        return x

    def clear_cursors(self):
        self.host.session.clear_cursors(self.graph.xkey)
        self.update_cursors()
        self.host.cursors_changed(self)

    def _line_moved(self, line):
        if self._suppress:
            return
        x = self.dx(line.value())
        x = self.snap(x)
        self.host.session.set_cursor(self.graph.xkey, line.which, x)
        self.update_cursors()
        self.host.cursors_changed(self)

    def update_cursors(self):
        """Draw cursor lines, flags, pills, band, crossing dots and de-overlapped value labels."""
        if not self.strips:
            self.update_header()
            return
        s = self.host.session
        col = style.c()
        pos = {"A": s.cursor(self.graph.xkey, "A"), "B": s.cursor(self.graph.xkey, "B")}
        self._suppress += 1
        try:
            for i, sw in enumerate(self.strips):
                for which in ("A", "B"):
                    x = pos[which]
                    vxv = self.vx(x) if x is not None else None
                    ln = sw.lines.get(which)
                    if vxv is None:
                        if ln is not None:
                            ln.setVisible(False)
                        continue
                    color = col["cursorA"] if which == "A" else col["cursorB"]
                    if ln is None:
                        ln = pg.InfiniteLine(angle=90, movable=True)
                        ln.which = which
                        ln.setZValue(80)
                        ln.sigPositionChanged.connect(self._line_moved)
                        sw.pi.addItem(ln, ignoreBounds=True)
                        sw.lines[which] = ln
                        if i == 0:
                            sw.flags[which] = pg.InfLineLabel(ln, which, position=0.96, anchors=[(0.5, 0), (0.5, 0)])
                        if i == len(self.strips) - 1:
                            sw.pills[which] = pg.InfLineLabel(ln, "", position=0.03, anchors=[(0.5, 1), (0.5, 1)])
                    ln.setPen(style.pen(color, 1.2, "solid" if which == "A" else "dashed"))
                    ln.setHoverPen(style.pen(color, 2.5, "solid" if which == "A" else "dashed"))
                    ln.setValue(vxv)
                    ln.setVisible(True)
                    for lab, txt in ((sw.flags.get(which), " %s " % which),
                                     (sw.pills.get(which), " %s " % eng(x, self._xunit(), 5))):
                        if lab is not None:
                            lab.setText(txt)
                            lab.fill = QtGui.QBrush(style.qcolor(color))
                            lab.setColor(style.qcolor(col["plotBG"]))
                            lab.border = QtGui.QPen(style.qcolor(color))
                both = pos["A"] is not None and pos["B"] is not None
                if both and self.vx(pos["A"]) is not None and self.vx(pos["B"]) is not None:
                    a, b = sorted([self.vx(pos["A"]), self.vx(pos["B"])])
                    if sw.band is None:
                        sw.band = pg.LinearRegionItem(values=(a, b), movable=False)
                        sw.band.setZValue(-10)
                        for ln in sw.band.lines:
                            ln.setPen(style.pen(col["plotBG"], 0, alpha=0.0))
                        sw.pi.addItem(sw.band, ignoreBounds=True)
                    sw.band.setBrush(QtGui.QBrush(style.qcolor(col["accent"], 0.10)))
                    sw.band.setRegion((a, b))
                    sw.band.setVisible(True)
                elif sw.band is not None:
                    sw.band.setVisible(False)
                self._cursor_labels(sw, pos)
                self._hcursor_items(sw)
        finally:
            self._suppress -= 1
        self.update_header()

    def _xunit(self):
        for sw in self.strips:
            for cs in sw.curves.values():
                if cs:
                    return cs[0].xunit
        return ""

    def _cursor_labels(self, sw, pos):
        for it in sw.clabels:
            drop_item(sw.pi, it)
        sw.clabels = []
        sm = sw.model
        vis = [t for t in sm.traces if t.visible and t.dataset not in self.host.session.hidden_runs
               and sw.curves.get(t.id) and t.id not in sw.bundles]
        xs, ys, brushes = [], [], []
        px, py = sw.vb.viewPixelSize()
        _, (ylo, yhi) = sw.vb.viewRange()
        for which in ("A", "B"):
            x = pos[which]
            vxv = self.vx(x) if x is not None else None
            if vxv is None:
                continue
            labels = []
            for t in vis:
                curves = sw.curves[t.id]
                pens = self._trace_pens(t, len(curves))
                for c, pen in zip(curves, pens):
                    if c.xy:
                        continue
                    y = C.value_at(c, x, self.graph.logx)
                    vy = self.vy(sm, y)
                    if vy is None:
                        continue
                    xs.append(vxv)
                    ys.append(vy)
                    brushes.append(pg.mkBrush(pen.color()))
                    if len(vis) <= 3 or self.host.selected == t.id:
                        labels.append((vy, eng(y, c.unit, 4), pen.color().name()))
            labels.sort(key=lambda r: -r[0])
            gap = 15 * py
            floor = ylo + (0.5 * gap if sw is not self.strips[-1] else 26 * py)   # keep the x pills free
            placed = []
            last = None
            for vy, txt, colr in labels:
                y = vy if last is None else min(vy, last - gap)
                if y < floor or y > yhi:
                    continue
                placed.append((y, txt, colr))
                last = y
            for y, txt, colr in placed:
                ti = pg.TextItem(txt, anchor=(0, 0.5), color=style.qcolor(style.c("plotFG")),
                                 fill=QtGui.QBrush(style.qcolor(style.c("plotBG"), 0.85)),
                                 border=style.pen(colr, 1))
                ti.setFont(style.font(10))
                ti.setPos(vxv + 6 * px, y)
                ti.setZValue(90)
                sw.pi.addItem(ti, ignoreBounds=True)
                sw.clabels.append(ti)
        sw.cdots.setData(xs, ys, brush=brushes, pen=pg.mkPen(style.c("plotBG"), width=1.5), size=7)

    def update_header(self):
        s = self.host.session
        a, b = s.cursor(self.graph.xkey, "A"), s.cursor(self.graph.xkey, "B")
        xu = self._xunit()
        parts = []
        if a is not None:
            parts.append("A %s" % eng(a, xu, 6))
        if b is not None:
            parts.append("B %s" % eng(b, xu, 6))
        if a is not None and b is not None:
            d = b - a
            parts.append("Δx %s" % eng(d, xu, 6))
            if self.xkind() == "time" and d != 0:
                parts.append("1/Δx %s" % eng(1.0 / abs(d), "Hz", 6))
        for sw in self.strips:
            h1, h2 = sw.model.hcursors if sw.model else (None, None)
            if h1 is not None and h2 is not None:
                parts.append("strip %d Δy %s" % (sw.index + 1, eng(h2 - h1, self._strip_unit(sw), 5)))
        self.header.setText("   ".join(parts) if parts else " ")

    def _strip_unit(self, sw):
        for cs in sw.curves.values():
            if cs:
                return cs[0].unit
        return ""

    # ------------------------------------------------------------------ horizontal cursors
    def toggle_hcursors(self, index):
        if not 0 <= index < len(self.strips):
            return
        sw = self.strips[index]
        sm = sw.model
        if sm.hcursors[0] is None:
            _, (a, b) = sw.vb.viewRange()
            sm.hcursors = [self.dy(sm, a + 0.3 * (b - a)), self.dy(sm, a + 0.7 * (b - a))]
        else:
            sm.hcursors = [None, None]
        self._hcursor_items(sw)
        self.update_header()
        self.host.cursors_changed(self)

    def _hcursor_items(self, sw):
        sm = sw.model
        col = style.c()
        on = sm.hcursors[0] is not None and sm.hcursors[1] is not None
        if not on:
            for ln in sw.hlines:
                ln.setVisible(False)
            return
        if not sw.hlines:
            for k in range(2):
                ln = pg.InfiniteLine(angle=0, movable=True)
                ln.k = k
                ln.setZValue(75)
                ln.sigPositionChanged.connect(lambda l, sw=sw: self._hline_moved(sw, l))
                sw.pi.addItem(ln, ignoreBounds=True)
                ln.lab = pg.InfLineLabel(ln, "", position=0.92, anchors=[(1, 1), (1, 1)])
                sw.hlines.append(ln)
        unit = self._strip_unit(sw)
        for ln in sw.hlines:
            v = self.vy(sm, sm.hcursors[ln.k])
            if v is None:
                ln.setVisible(False)
                continue
            ln.setPen(style.pen(col["info"], 1, "dashed"))
            ln.setValue(v)
            ln.setVisible(True)
            txt = "H%d %s" % (ln.k + 1, eng(sm.hcursors[ln.k], unit, 5))
            if ln.k == 1:
                txt += "   Δy %s" % eng(sm.hcursors[1] - sm.hcursors[0], unit, 5)
            ln.lab.setText(txt)
            ln.lab.setColor(style.qcolor(col["plotFG"]))

    def _hline_moved(self, sw, ln):
        if self._suppress:
            return
        sm = sw.model
        sm.hcursors[ln.k] = self.dy(sm, ln.value())
        self._suppress += 1
        try:
            self._hcursor_items(sw)
        finally:
            self._suppress -= 1
        self.update_header()
        self.host.cursors_changed(self)

    # ------------------------------------------------------------------ drag and drop
    def drag_active(self, on):
        self.dropband.setVisible(bool(on))

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()
            self.drag_active(True)
        else:
            ev.ignore()

    def dragLeaveEvent(self, ev):
        if not self.rect().contains(self.mapFromGlobal(QtGui.QCursor.pos())):
            self.drag_active(False)

    def dropEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()
            self.drop("new", bytes(ev.mimeData().data(MIME)).decode("utf-8"))
        self.drag_active(False)

    def drop(self, where, payload):
        self.drag_active(False)
        self.host.drop_signals(self, where, payload)

    # ------------------------------------------------------------------ export
    def grab_image(self, scale=2.0):
        """The plot (header and strips) rendered at `scale` × the screen resolution."""
        w = self.splitter if self.strips else self
        size = w.size()
        img = QtGui.QImage(int(size.width() * scale), int(size.height() * scale), E.ARGB32)
        img.setDevicePixelRatio(scale)
        img.fill(style.qcolor(style.c("plotBG")))
        p = QtGui.QPainter(img)
        w.render(p)
        p.end()
        return img

    def write_svg(self, path):
        """SVG of the strips without QtSvg: frame, grid, tick labels, axis titles and the visible curves (reduced to
        min/max per pixel column), in data order. Used when the Qt binding lacks the QtSvg module."""
        W = max(1, self.splitter.width())
        tops = []
        y = 0
        for sw in self.strips:
            tops.append(y)
            y += sw.height()
        H = max(1, y)
        col = style.c()
        out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
               'font-family="sans-serif" font-size="11">' % (W, H, W, H),
               '<rect width="100%%" height="100%%" fill="%s"/>' % col["plotBG"]]
        esc = lambda t: (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        for sw, top in zip(self.strips, tops):
            r = sw.vb.sceneBoundingRect()
            ox, oy = sw.mapFromScene(r.topLeft()).x(), sw.mapFromScene(r.topLeft()).y() + top
            w, h = r.width(), r.height()
            (x0, x1), (y0, y1) = sw.vb.viewRange()
            fx = lambda v: ox + (v - x0) / (x1 - x0) * w
            fy = lambda v: oy + (y1 - v) / (y1 - y0) * h
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="none" stroke="%s"/>'
                       % (ox, oy, w, h, col["plotGrid"]))
            for side, lo, hi in (("bottom", x0, x1), ("left", y0, y1)):
                ax = sw.pi.getAxis(side)
                for spacing, vals in ax.tickValues(lo, hi, w if side == "bottom" else h)[:1]:
                    labels = ax.tickStrings(vals, 1.0, spacing)
                    for v, lab in zip(vals, labels):
                        if side == "bottom":
                            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s"/>'
                                       % (fx(v), oy, fx(v), oy + h, col["plotGrid"]))
                            if sw is self.strips[-1]:
                                out.append('<text x="%.1f" y="%.1f" fill="%s" text-anchor="middle">%s</text>'
                                           % (fx(v), oy + h + 13, col["plotFG"], esc(lab)))
                        else:
                            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s"/>'
                                       % (ox, fy(v), ox + w, fy(v), col["plotGrid"]))
                            out.append('<text x="%.1f" y="%.1f" fill="%s" text-anchor="end">%s</text>'
                                       % (ox - 4, fy(v) + 4, col["plotFG"], esc(lab)))
            out.append('<text x="%.1f" y="%.1f" fill="%s" transform="rotate(-90 %.1f %.1f)" text-anchor="middle">%s'
                       '</text>' % (12, oy + h / 2, col["plotFG"], 12, oy + h / 2, esc(sw.pi.getAxis("left").labelText)))
            if sw is self.strips[-1]:
                out.append('<text x="%.1f" y="%.1f" fill="%s" text-anchor="middle">%s</text>'
                           % (ox + w / 2, oy + h + 28, col["plotFG"], esc(sw.pi.getAxis("bottom").labelText)))
            sm = sw.model
            for t in sm.traces:
                if not t.visible or t.dataset in self.host.session.hidden_runs:
                    continue
                pens = self._trace_pens(t, max(1, len(sw.curves.get(t.id, []))))
                for c, pen in zip(sw.curves.get(t.id, []), pens):
                    x, yv = self._xy_view(c, sm)
                    if self.graph.logx:
                        x = np.log10(x)
                    if sm.logy:
                        with np.errstate(all="ignore"):
                            yv = np.log10(yv)
                    if c.monotonic and x.size > 4 * w:
                        px = np.floor((x - x0) / (x1 - x0) * w).astype(np.int64)
                        keep = np.zeros(x.size, dtype=bool)
                        ok = np.isfinite(yv)
                        bounds = np.flatnonzero(np.diff(px)) + 1
                        starts = np.concatenate(([0], bounds))
                        ends = np.concatenate((bounds, [x.size]))
                        yy = np.where(ok, yv, np.nan)
                        for a, b in zip(starts, ends):
                            seg = yy[a:b]
                            if np.any(np.isfinite(seg)):
                                keep[a + int(np.nanargmin(seg))] = True
                                keep[a + int(np.nanargmax(seg))] = True
                        x, yv = x[keep], yv[keep]
                    pts, paths = [], []
                    for xv, yvv in zip(x, yv):
                        if np.isfinite(xv) and np.isfinite(yvv):
                            pts.append("%.1f,%.1f" % (fx(xv), fy(yvv)))
                        elif pts:
                            paths.append(pts)
                            pts = []
                    if pts:
                        paths.append(pts)
                    dash = {E.DashLine: ' stroke-dasharray="6 4"', E.DotLine: ' stroke-dasharray="1 3"'}.get(
                        pen.style(), "")
                    for pp in paths:
                        out.append('<polyline fill="none" stroke="%s" stroke-width="%.1f"%s points="%s"/>'
                                   % (pen.color().name(), pen.widthF(), dash, " ".join(pp)))
        out.append("</svg>")
        tmp = path + ".tmp_svg"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out))
        os.replace(tmp, path)
        return path

    def visible_curves(self):
        """[(trace, curve)] of the visible traces, strip by strip."""
        out = []
        for sw in self.strips:
            for t in sw.model.traces:
                if not t.visible or t.dataset in self.host.session.hidden_runs:
                    continue
                for c in sw.curves.get(t.id, []):
                    out.append((t, c))
        return out
