"""
mapwidget.py -- the map of the results viewer: shows the picture of a violation map, zooms, pans, marks one row.

The view arithmetic is mapview.py. The picture is computed by mapdata.draw in a thread (background.Latest); until it
is there, the last picture is shown where it belongs in the new view. While one is computed, further moves only ask for
one more picture after it, so that the map keeps following a long drag.
"""
from .. import mapview as M
from ..background import Latest
from . import theme
from .qt import QtCore, QtGui, QtWidgets, Signal

Qt = QtCore.Qt

__all__ = ["MapWidget"]

POLL_MS = 15
STEP = 1.25                                       # zoom of one step of the mouse wheel
DRAG = 4                                          # pixels: a shorter way is a click
BAR = 140                                         # longest scale bar in pixels
MARK = 14                                         # smallest side of the mark in pixels
EMPTY = "Load a result file to see its map."


def _draw(job):
    from ..mapdata import draw                    # brings numpy in
    return draw(job)


class MapWidget(QtWidgets.QWidget):
    clicked = Signal(float, float, float)         # x, y in database units, database units per pixel
    pointed = Signal(object)                      # (x, y) below the cursor, None outside
    failed = Signal(str)                          # traceback of a picture that could not be computed

    def __init__(self, parent=None):
        super(MapWidget, self).__init__(parent)
        self.setMinimumSize(240, 160)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.work = Latest(_draw)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._look)
        self.clear()

    # ---- content
    def clear(self, text=EMPTY):
        """No map; everything that refers to its data is let go, except by a picture that is being computed."""
        self._timer.stop()
        self.work.drop()
        self.text = text
        self.shapes = self.box = self.layers = self.highlight = self.view = self.picture = self.mark = None
        self._press = None                        # (position of the button press, last position, dragging)
        self._again = False                       # the view changed while a picture was computed
        self._fitted = True                       # shows everything: a new size of the widget keeps it so
        self.update()

    def set_map(self, shapes, box):
        self.clear("" if box else "The file holds no rows.")
        if box:
            self.shapes, self.box = shapes, box
            self.fit()

    def set_layers(self, layers, highlight):
        """Ids of the visible and of the highlighted layers, None for all."""
        self.layers, self.highlight = layers, highlight
        self.repaint_map()

    def set_mark(self, box):
        """Mark an area (x1, y1, x2, y2), None for none."""
        self.mark = box
        self.update()

    # ---- view
    def _show(self, view, fitted=False):
        if view != self.view:
            self.view, self._fitted = view, fitted
            self.update()
            if self.work.busy():
                self._again = True
            else:
                self.repaint_map()

    def most(self):
        return M.widest(self.box, self.width(), self.height())

    def fit(self):
        if self.box:
            self._show(M.fit(self.box, self.width(), self.height()), True)

    def zoom(self, factor, px=None, py=None):
        """factor > 1 shows more; around a pixel, or the centre."""
        if self.view:
            self._show(self.view.zoomed(factor, self.width() / 2.0 if px is None else px,
                                        self.height() / 2.0 if py is None else py, self.most()))

    def show_box(self, box):
        """Centre on an area at a zoom that shows it and what is around it."""
        if self.view:
            self._show(self.view.around(box, M.fit(self.box, self.width(), self.height()).scale))

    # ---- picture
    def repaint_map(self):
        """Compute the picture of the current state; a result of an earlier request is not shown any more."""
        if self.view is None:
            return
        from ..mapdata import Job
        colors = theme.colors()
        self._again = False
        self.work.request(Job(self.shapes, self.view, self.layers, self.highlight, colors["editor"],
                              M.DIMMED[colors["dark"]]))
        self._timer.start()

    def _look(self):
        found = self.work.take()
        if found is None:
            return
        _, value, error = found
        self._timer.stop()
        if error:
            self.failed.emit(error)
        else:
            view, data = value
            image = QtGui.QImage(data, view.width, view.height, 3 * view.width, QtGui.QImage.Format.Format_RGB888)
            self.picture = view, image.copy()     # the image does not keep the bytes
            self.update()
        if self._again:
            self.repaint_map()

    def busy(self):
        """The picture on screen is not yet that of the view."""
        return self.work.busy()

    def stop(self, timeout):
        """For closing the window: no picture any more; False when one was still computed after the time."""
        self.clear()
        return self.work.join(timeout)

    # ---- painting
    def paintEvent(self, _ev):
        colors = theme.colors()
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(colors["editor"]))
        if self.view is None:
            p.setPen(QtGui.QColor(colors["dimFG"]))
            p.drawText(self.rect().adjusted(12, 0, -12, 0),
                       int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap), self.text)
        else:
            if self.picture is not None:
                view, image = self.picture
                if view == self.view:
                    p.drawImage(0, 0, image)
                else:
                    common = M.overlap(view, self.view)
                    if common:
                        p.drawImage(QtCore.QRectF(*common[1]), image, QtCore.QRectF(*common[0]))
            self._draw_mark(p, colors)
            self._draw_bar(p, colors)
        p.setPen(QtGui.QColor(colors["widgetBorder"]))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def mark_rect(self):
        """The outline of the marked area in pixels, at least MARK wide and high. When the area reaches out of the view,
        the outline runs along the edge of the map: it is seen at every zoom. None without a mark in the view."""
        if self.mark is None or self.view is None:
            return None
        (x1, y1), (x2, y2) = self.view.pixel(self.mark[0], self.mark[3]), self.view.pixel(self.mark[2], self.mark[1])
        sides = []
        for low, high, size in ((x1, x2, self.width()), (y1, y2, self.height())):
            more = max(0.0, MARK - (high - low)) / 2.0 + 2
            low, high = low - more, high + more
            if high < 0 or low > size:
                return None
            sides.append((max(3.0, low), min(size - 4.0, high)))
        return QtCore.QRectF(QtCore.QPointF(sides[0][0], sides[1][0]), QtCore.QPointF(sides[0][1], sides[1][1]))

    def _draw_mark(self, p, colors):
        r = self.mark_rect()
        if r is None:
            return
        c, arm = r.center(), 16
        lines = [QtCore.QLineF(r.left() - arm, c.y(), r.left(), c.y()),
                 QtCore.QLineF(r.right(), c.y(), r.right() + arm, c.y()),
                 QtCore.QLineF(c.x(), r.top() - arm, c.x(), r.top()),
                 QtCore.QLineF(c.x(), r.bottom(), c.x(), r.bottom() + arm)]
        for color, width in ((colors["editor"], 5), (colors["info"], 2)):         # visible on every colour of the map
            p.setPen(QtGui.QPen(QtGui.QColor(color), width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
            p.drawLines(lines)

    def _draw_bar(self, p, colors):
        length, pixels = M.scale_bar(self.view.scale, min(BAR, self.width() // 2))
        text = "%g um" % length
        x, y, tall = 12, self.height() - 12, p.fontMetrics().height()
        wide = max(int(round(pixels)), p.fontMetrics().horizontalAdvance(text))
        back = QtGui.QColor(colors["editor"])
        back.setAlpha(215)
        p.fillRect(QtCore.QRect(x - 6, y - tall - 9, wide + 12, tall + 15), back)
        p.setPen(QtGui.QPen(QtGui.QColor(colors["fg"]), 2))
        end = x + int(round(pixels))
        p.drawLine(x, y, end, y)
        p.drawLine(x, y - 5, x, y)
        p.drawLine(end, y - 5, end, y)
        p.drawText(x, y - 8, text)

    # ---- mouse and size
    def resizeEvent(self, ev):
        super(MapWidget, self).resizeEvent(ev)
        if self.view is not None:
            if self._fitted:
                self.fit()
            else:
                self._show(self.view.resized(self.width(), self.height()))

    def wheelEvent(self, ev):
        delta, at = ev.angleDelta().y(), ev.position() if hasattr(ev, "position") else ev.posF()
        if delta:
            self.zoom(STEP ** (-delta / 120.0), at.x(), at.y())
            self._point(at)
        ev.accept()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self.view is not None:
            self._press = [ev.pos(), ev.pos(), False]

    def mouseMoveEvent(self, ev):
        if self._press is not None:
            first, last, dragging = self._press
            if dragging or (ev.pos() - first).manhattanLength() > DRAG:
                if not dragging:
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                way = ev.pos() - last
                self._press = [first, ev.pos(), True]
                self._show(self.view.moved(way.x(), way.y()))
        self._point(ev.pos())

    def mouseReleaseEvent(self, ev):
        if ev.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        dragging, self._press = self._press[2], None
        self.unsetCursor()
        if not dragging and self.view is not None:
            x, y = self.view.point(ev.pos().x() + 0.5, ev.pos().y() + 0.5)        # the middle of the pixel
            self.clicked.emit(x, y, self.view.scale)

    def leaveEvent(self, ev):
        super(MapWidget, self).leaveEvent(ev)
        self.pointed.emit(None)

    def _point(self, at):
        self.pointed.emit(None if self.view is None else self.view.point(at.x(), at.y()))
