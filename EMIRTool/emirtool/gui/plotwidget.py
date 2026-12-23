"""
plotwidget.py -- the plot of the Waves tab: signals over time with QPainter, currents and voltages in panels of their
own below each other, two cursors.

Each pixel column shows everything between the lowest and the highest value of the curve in it (Curve.columns), so a
peak of a single point is there at every zoom. When a view holds fewer points than pixels, the points are joined by
lines. The value axis of a panel always fits what is in view.

Mouse: a click moves the nearer cursor, a drag from one time to another sets both; a cursor can be dragged. Shift+drag
zooms to the marked times, Ctrl+drag or the middle button moves the view, the wheel zooms around the pointer.

Times are in units of the file; Plot.time is the factor to seconds, None when the unit is not confirmed.
"""
import math
from collections import namedtuple

from . import theme
from .qt import QtCore, QtGui, QtWidgets, Signal

Qt = QtCore.Qt

__all__ = ["PlotWidget", "Trace", "SERIES", "ticks"]

# One colour per plotted signal, in this order and never repeated: more signals are not plotted. The order keeps
# neighbours apart for colour-blind readers; (light theme, dark theme).
SERIES = (("#257DE0", "#338CED"), ("#F47230", "#E76624"), ("#00B894", "#00A888"), ("#F2A600", "#D28E05"),
          ("#EE7FAC", "#E24D8B"), ("#008A17", "#0AAC23"), ("#6A4CE2", "#9887EF"), ("#EC4647", "#EB6263"))
KINDS = ("i", "v")                                # panels from top to bottom
STEP = 1.25                                       # zoom of one step of the mouse wheel
DRAG = 4                                          # pixels: a shorter way is a click
NEAR = 6                                          # pixels: tolerance for grabbing a cursor
SPAN = 1e-9                                       # smallest view, as a share of the file
EMPTY = "Load a waveform file to see its signals."
TIMES = (("s", 0), ("ms", 3), ("us", 6), ("ns", 9), ("ps", 12), ("fs", 15))

Trace = namedtuple("Trace", "name kind color curve scale")
Trace.__doc__ = """color: its place in SERIES; curve: wavefile.Curve or None; scale: factor of the values."""


def color(place):
    return SERIES[place][1 if theme.colors()["dark"] else 0]


def ticks(low, high, most):
    """(positions, step): at most `most` + 1 round numbers from low to high; the step is 1, 2 or 5 times a power of
    ten."""
    raw = (high - low) / float(max(1, most))
    if not raw > 0:
        return [low], 1.0
    base = 10.0 ** math.floor(math.log10(raw))
    step = next((m * base for m in (1, 2, 5) if m * base >= raw * (1 - 1e-9)), 10 * base)
    first, last = math.ceil(low / step - 1e-9), math.floor(high / step + 1e-9)
    return [k * step for k in range(int(first), int(last) + 1)], step


def number(value, step):
    """A tick as text, with the digits its step needs."""
    if abs(value) < step / 2:
        return "0"
    return "%.*g" % (max(1, int(math.floor(math.log10(abs(value)) + 1e-9) - math.floor(math.log10(step) + 1e-9)) + 1),
                     value)


class PlotWidget(QtWidgets.QWidget):
    moved = Signal()                              # a cursor was set or moved
    viewed = Signal()                             # another part of the time is in view

    def __init__(self, parent=None):
        super(PlotWidget, self).__init__(parent)
        self.setMinimumSize(240, 150)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clear()

    # ---- content
    def clear(self, text=EMPTY):
        self.text, self.traces = text, []
        self.first = self.last = 0.0              # times of the file
        self.view = None                          # (first, last) time in view
        self.cursors = [None, None]
        self.time, self.volt_name = None, ""
        self._press = None                        # (what, where the button went down, value at that time)
        self._band = None                         # x of both ends while Shift+drag marks a part
        self._cache = {}                          # drawn columns: (trace, view, width) -> (low, high)
        self.update()

    def set_plot(self, traces, first, last, time, volt_name, keep=False):
        """traces: [Trace]; time: seconds per unit of the file or None; volt_name: unit of the voltages. keep: the view
        and the cursors stay, the file is the same."""
        view, cursors = (self.view, self.cursors) if keep else (None, [None, None])
        self.clear("" if traces else "Check a signal and press Plot.")
        self.traces, self.first, self.last, self.time, self.volt_name = traces, first, last, time, volt_name
        self.cursors = cursors
        if traces:
            self.view = view or self._whole()

    def _whole(self):
        wide = self.last - self.first
        return (self.first, self.last) if wide > 0 else (self.first - 0.5, self.first + 0.5)

    # ---- view
    def _show(self, a, b):
        """Show the times a ... b, kept inside the file."""
        if self.view is None:
            return
        low, high = self._whole()
        wide = min(high - low, max((high - low) * SPAN, b - a))
        a = min(max(low, a), high - wide)
        if (a, a + wide) != self.view:
            self.view = (a, a + wide)
            self.viewed.emit()
            self.update()

    def fit(self):
        if self.view is not None:
            self._show(*self._whole())

    def zoom(self, factor, x=None):
        """factor > 1 shows more; around a pixel column, or the middle."""
        if self.view is not None:
            a, b = self.view
            at = (a + b) / 2 if x is None else self.time_at(x)
            self._show(at - (at - a) * factor, at + (b - at) * factor)

    # ---- geometry
    def _tall(self):
        return self.fontMetrics().height()

    def panels(self):
        """[(kind, rectangle)] of the panels in use."""
        kinds = [k for k in KINDS if any(t.kind == k for t in self.traces)]
        tall, left, legend = self._tall(), self._left(), self._legend()[1]
        top, bottom = 4 + legend, self.height() - 2 * tall - 12
        room = (bottom - top) // max(1, len(kinds))
        return [(kind, QtCore.QRect(left, top + k * room + tall + 4, max(20, self.width() - left - 12),
                                    max(8, room - tall - 10))) for k, kind in enumerate(kinds)]

    def _left(self):
        return self.fontMetrics().horizontalAdvance("-0.00000") + 14

    def _legend(self):
        """([(trace, x, baseline, text)], height). As many rows as the names need, long names are elided."""
        fm, x, row, out, right = self.fontMetrics(), self._left(), 0, [], self.width() - 12
        for t in self.traces:
            text = fm.elidedText(t.name, Qt.TextElideMode.ElideMiddle, max(40, right - self._left() - 30))
            wide = 24 + fm.horizontalAdvance(text) + 14
            if x > self._left() and x + wide - 14 > right:
                x, row = self._left(), row + 1
            out.append((t, x, 4 + row * (self._tall() + 2) + fm.ascent(), text))
            x += wide
        return out, (row + 1) * (self._tall() + 2) if out else 0

    def _area(self):
        """(left, width) of the panels."""
        left = self._left()
        return left, max(20, self.width() - left - 12)

    def time_at(self, x):
        """Time at a pixel column, inside the view."""
        (a, b), (left, wide) = self.view, self._area()
        return min(b, max(a, a + (b - a) * (x - left) / float(wide)))

    def x_of(self, t):
        (a, b), (left, wide) = self.view, self._area()
        return left + (t - a) / (b - a) * wide

    # ---- painting
    def columns(self, trace):
        """(lowest, highest) value per pixel column of a trace in the view, scaled."""
        wide = self._area()[1]
        key = trace.name, trace.color, self.view, wide
        if key not in self._cache:
            for old in [k for k in self._cache if k[2:] != key[2:]]:
                del self._cache[old]
            low, high = trace.curve.columns(self.view[0], self.view[1], wide)
            self._cache[key] = low * trace.scale, high * trace.scale
        return self._cache[key]

    def _range(self, kind):
        """(lowest, highest) value of a panel, with some room."""
        parts = [self.columns(t) for t in self.traces if t.kind == kind and t.curve is not None]
        parts = [(low[low == low], high[high == high]) for low, high in parts]           # without the nan
        parts = [(float(low.min()), float(high.max())) for low, high in parts if len(low)]
        if not parts:
            return -1.0, 1.0
        low, high = min(p[0] for p in parts), max(p[1] for p in parts)
        more = (high - low) * 0.06 or abs(high) * 0.1 or 1.0
        return low - more, high + more

    def paintEvent(self, _ev):
        colors = theme.colors()
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(colors["editor"]))
        if self.view is None:
            p.setPen(QtGui.QColor(colors["dimFG"]))
            p.drawText(self.rect().adjusted(8, 0, -8, 0), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                       self.text)
        else:
            self._draw_legend(p, colors)
            panels = self.panels()
            for k, (kind, box) in enumerate(panels):
                self._draw_panel(p, colors, kind, box, k == len(panels) - 1)
            self._draw_cursors(p, colors, panels)
        p.setPen(QtGui.QColor(colors["widgetBorder"]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def _draw_legend(self, p, colors):
        for t, x, y, text in self._legend()[0]:
            p.setPen(QtGui.QPen(QtGui.QColor(color(t.color)), 3))
            middle = y - self.fontMetrics().ascent() // 2 + 2
            p.drawLine(x, middle, x + 17, middle)
            p.setPen(QtGui.QColor(colors["fg"]))
            p.drawText(x + 24, y, text)

    def axis_title(self, kind):
        if kind == "v":
            return "voltage (%s)" % self.volt_name
        return "current, as in the file × resolution (unit not confirmed)"

    def time_axis(self):
        """(factor from units of the file to the numbers of the axis, title)."""
        if self.time is None:
            return 1.0, "time, units of the file (unit not confirmed)"
        wide = (self.view[1] - self.view[0]) * self.time
        name, exp = next((u for u in TIMES if wide * 10.0 ** u[1] >= 2), TIMES[-1])
        return self.time * 10.0 ** exp, "time (%s)" % name

    def _draw_panel(self, p, colors, kind, box, last):
        fm, tall = self.fontMetrics(), self._tall()
        low, high = self._range(kind)
        p.setPen(QtGui.QColor(colors["dimFG"]))
        p.drawText(box.left(), box.top() - 5, fm.elidedText(self.axis_title(kind), Qt.TextElideMode.ElideRight,
                                                            box.width()))
        grid = QtGui.QColor(colors["border"])

        def y_of(v):
            return box.bottom() - (v - low) / (high - low) * box.height()
        values, step = ticks(low, high, max(1, box.height() // (tall * 2)))
        for v in values:
            y = int(round(y_of(v)))
            p.setPen(grid)
            p.drawLine(box.left(), y, box.right(), y)
            p.setPen(QtGui.QColor(colors["dimFG"]))
            p.drawText(QtCore.QRect(0, y - tall, box.left() - 6, 2 * tall),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), number(v, step))
        factor, title = self.time_axis()
        a, b = self.view[0] * factor, self.view[1] * factor
        wide = fm.horizontalAdvance(number(b, (b - a) / 10) + "0000")
        times, step = ticks(a, b, max(1, box.width() // max(60, wide)))
        for t in times:
            x = int(round(self.x_of(t / factor)))
            p.setPen(grid)
            p.drawLine(x, box.top(), x, box.bottom())
            if last:
                p.setPen(QtGui.QColor(colors["dimFG"]))
                text = number(t, step)
                room = fm.horizontalAdvance(text)
                p.drawText(max(2, min(x - room // 2, self.width() - room - 3)), box.bottom() + 3 + fm.ascent(), text)
        if last:
            p.setPen(QtGui.QColor(colors["dimFG"]))
            p.drawText(QtCore.QRect(box.left(), box.bottom() + 5 + tall, box.width(), tall + 2),
                       int(Qt.AlignmentFlag.AlignHCenter), fm.elidedText(title, Qt.TextElideMode.ElideRight, box.width()))
        p.setPen(QtGui.QColor(colors["widgetBorder"]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(box)
        p.save()
        p.setClipRect(box)
        for t in self.traces:
            if t.kind == kind and t.curve is not None:
                self._draw_trace(p, t, box, y_of)
        p.restore()

    def _draw_trace(self, p, trace, box, y_of):
        pen = QtGui.QPen(QtGui.QColor(color(trace.color)), 2)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        found = trace.curve.points(self.view[0], self.view[1], box.width() // 2)
        if found is not None:                     # few points: lines from point to point
            xs, ys = [self.x_of(t) for t in found[0].tolist()], [y_of(v * trace.scale) for v in found[1].tolist()]
            points = [QtCore.QPointF(min(max(x, -1e6), 1e6), y) for x, y in zip(xs, ys)]
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            p.setPen(pen)
            if len(points) > 1 and all(-1e6 < x < 1e6 for x in xs):
                p.drawPolyline(QtGui.QPolygonF(points))
                return
        low, high = self.columns(trace)           # also for points far outside the view, which a line cannot reach
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, False)
        pen.setWidth(1)
        p.setPen(pen)
        lines = [QtCore.QLineF(box.left() + k, y_of(b) - 0.5, box.left() + k, y_of(a) + 0.5)
                 for k, (a, b) in enumerate(zip(low.tolist(), high.tolist())) if a == a]
        if lines:
            p.drawLines(lines)

    def _draw_cursors(self, p, colors, panels):
        if not panels:
            return
        top, bottom, tall = panels[0][1].top(), panels[-1][1].bottom(), self._tall()
        for k, t in enumerate(self.cursors):
            if t is None or not self.view[0] <= t <= self.view[1]:
                continue
            x = int(round(self.x_of(t)))
            p.setPen(QtGui.QPen(QtGui.QColor(colors["fg"]), 1, Qt.PenStyle.SolidLine if k == 0 else
                                Qt.PenStyle.DashLine))
            p.drawLine(x, top, x, bottom)
            wide = self.fontMetrics().horizontalAdvance("0") + 8
            left, width = self._area()            # beside the line, outside the times between the cursors
            at = max(left, x - wide) if k == 0 else min(left + width - wide, x)
            flag = QtCore.QRect(at, top, wide, tall + 2)
            p.fillRect(flag, QtGui.QColor(colors["fg"]))
            p.setPen(QtGui.QColor(colors["editor"]))
            p.drawText(flag, int(Qt.AlignmentFlag.AlignCenter), str(k + 1))
        if self._band is not None:
            left, right = sorted(self._band)
            shade = QtGui.QColor(colors["accent"])
            shade.setAlpha(60)
            p.fillRect(QtCore.QRectF(left, top, right - left, bottom - top), shade)

    # ---- cursors and mouse
    def set_cursor(self, k, t):
        """Put cursor 0 or 1 to a time."""
        self.cursors[k] = min(self.last, max(self.first, t))
        self.update()
        self.moved.emit()

    def _at(self, x):
        """Index of the cursor at a pixel column, None."""
        near = [(abs(self.x_of(t) - x), k) for k, t in enumerate(self.cursors)
                if t is not None and self.view[0] <= t <= self.view[1]]
        return min(near)[1] if near and min(near)[0] <= NEAR else None

    def resizeEvent(self, ev):
        super(PlotWidget, self).resizeEvent(ev)
        self._cache = {}

    def wheelEvent(self, ev):
        delta, at = ev.angleDelta().y(), ev.position() if hasattr(ev, "position") else ev.posF()
        if delta and self.view is not None:
            self.zoom(STEP ** (-delta / 120.0), at.x())
        ev.accept()

    def mousePressEvent(self, ev):
        if self.view is None or self._press is not None:
            return
        x, control = ev.pos().x(), ev.modifiers()
        if ev.button() == Qt.MouseButton.MiddleButton or (ev.button() == Qt.MouseButton.LeftButton and
                                                          control & Qt.KeyboardModifier.ControlModifier):
            self._press = "pan", x, self.view
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif ev.button() == Qt.MouseButton.LeftButton and control & Qt.KeyboardModifier.ShiftModifier:
            self._press = "zoom", x, None
        elif ev.button() == Qt.MouseButton.LeftButton:
            k = self._at(x)
            self._press = ("free", x, self.time_at(x)) if k is None else ("cursor", x, k)

    def mouseMoveEvent(self, ev):
        x = ev.pos().x()
        if self.view is None:
            return
        if self._press is None:
            self.setCursor(Qt.CursorShape.ArrowCursor if self._at(x) is None else Qt.CursorShape.SplitHCursor)
            return
        what, start, value = self._press
        if what == "pan":
            way = (x - start) * (value[1] - value[0]) / float(self._area()[1])
            self._show(value[0] - way, value[1] - way)
        elif what == "zoom":
            self._band = (self.x_of(self.time_at(start)), self.x_of(self.time_at(x)))
            self.update()
        elif what == "cursor":
            self.set_cursor(value, self.time_at(x))
        elif abs(x - start) > DRAG:                # from here on the second cursor follows the mouse
            self.cursors[0] = value
            self._press = "cursor", start, 1
            self.set_cursor(1, self.time_at(x))

    def mouseReleaseEvent(self, ev):
        if self._press is None or ev.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            return
        (what, start, value), self._press, self._band = self._press, None, None
        self.unsetCursor()
        x = ev.pos().x()
        if what == "zoom" and abs(x - start) > DRAG:
            self._show(*sorted((self.time_at(start), self.time_at(x))))
        elif what == "free":
            free = [k for k, t in enumerate(self.cursors) if t is None]
            self.set_cursor(free[0] if free else min((0, 1), key=lambda k: abs(self.cursors[k] - value)), value)
        self.update()
