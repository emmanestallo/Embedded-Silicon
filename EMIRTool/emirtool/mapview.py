"""
mapview.py -- what the map of the results viewer needs besides the data: colours, view arithmetic, scale bar, order of
the layers (no Qt, no numpy).

    LEVEL_COLORS, DIMMED               the colours of the violation levels and of layers that are not highlighted
    View                               the part of the plane a map shows: position, scale and size in pixels
    fit(box, size), widest(box, size)  the view that shows everything; the largest scale the user can reach
    overlap(old, new)                  where a picture of one view lies in another one
    scale_bar(scale, most)             a round length and its pixels
    natural(name)                      sort key: M2 before M10

Lengths are integers in database units (results.DBU_PER_UM), y points up; pixels count from the top left corner. A pixel
is a square of `scale` database units. A view begins at whole database units and its size is rounded to them, so a
position is off by at most half a unit, that is half a pixel at the largest zoom.
"""
import math
import re
from collections import namedtuple

from .results import DBU_PER_UM

__all__ = ["LEVEL_COLORS", "DIMMED", "rgb", "View", "fit", "widest", "overlap", "scale_bar", "natural"]

# Level 1 ... 10 (10: at or above the limit). The hues follow the order of the tool's own map (EMIR p. 210-211,
# 214-215); its blinking red is magenta here. The values are chosen for the largest smallest distance: any two differ by
# at least 16 (OKLab x 100), and each stands out from the background of both themes (contrast 1.4 or more).
LEVEL_COLORS = (
    ("forest green", "#197406"),
    ("green", "#00AE1C"),
    ("lime", "#82F000"),
    ("yellow", "#FFD20E"),
    ("gold", "#BBA21B"),
    ("orange", "#FF6B2E"),
    ("brown", "#98671A"),
    ("maroon", "#890E40"),
    ("red", "#D40119"),
    ("magenta", "#FF1FB4"),
)
DIMMED = {True: "#565656", False: "#C2C2C2"}          # dark theme? -> colour of visible layers without highlight
MARGIN = 0.92                                         # share of the map the shapes take after fit()
LEAST = DBU_PER_UM                                    # smallest side of the area fit() shows: 1 um
FURTHEST = 4                                          # smallest picture: 1/4 of the one that fills the map


def rgb(color):
    """(red, green, blue) of '#RRGGBB'."""
    return tuple(int(color[k:k + 2], 16) for k in (1, 3, 5))


class View(namedtuple("View", "left bottom scale width height")):
    """left, bottom: integers; scale: database units per pixel, at least 1; width, height: pixels, at least 1."""
    __slots__ = ()

    @property
    def right(self):
        return self.left + max(1, int(round(self.scale * self.width)))

    @property
    def top(self):
        return self.bottom + max(1, int(round(self.scale * self.height)))

    @property
    def box(self):
        """(x1, y1, x2, y2), as mapgeom.render takes it."""
        return self.left, self.bottom, self.right, self.top

    @property
    def size(self):
        return self.width, self.height

    def pixel(self, x, y):
        """Position in pixels, as floats; a view may lie anywhere, so they may be outside."""
        x1, y1, x2, y2 = self.box
        return (x - x1) * self.width / float(x2 - x1), (y2 - y) * self.height / float(y2 - y1)

    def point(self, px, py):
        """The inverse of pixel()."""
        x1, y1, x2, y2 = self.box
        return x1 + px * (x2 - x1) / float(self.width), y2 - py * (y2 - y1) / float(self.height)

    def placed(self, scale, x, y, px, py):
        """This view at another scale, with the point (x, y) at the pixel (px, py)."""
        at = View(0, 0, max(1.0, float(scale)), self.width, self.height)
        dx, dy = at.point(px, py)
        return at._replace(left=int(round(x - dx)), bottom=int(round(y - dy)))

    def zoomed(self, factor, px, py, most):
        """factor > 1 shows more. The point below the pixel stays there. The scale stays within 1 ... most."""
        return self.placed(min(max(1.0, self.scale * factor), max(1.0, most)), *(self.point(px, py) + (px, py)))

    def moved(self, dx, dy):
        """The content moved by pixels to the right and down."""
        return self._replace(left=self.left - int(round(dx * self.scale)),
                             bottom=self.bottom + int(round(dy * self.scale)))

    def resized(self, width, height):
        """Another size in pixels, the centre stays."""
        x, y = self.point(self.width / 2.0, self.height / 2.0)
        return self._replace(width=max(1, width), height=max(1, height)).placed(
            self.scale, x, y, max(1, width) / 2.0, max(1, height) / 2.0)

    def around(self, box, most):
        """The view centred on a shape: 3 times its length, 15 times its width and at least 20 um across,
        with a scale of `most` or less."""
        sides = sorted((box[2] - box[0], box[3] - box[1]))
        span = max(20 * DBU_PER_UM, 3 * sides[1], 15 * sides[0])
        return self.placed(min(span / float(min(self.width, self.height)), max(1.0, most)), (box[0] + box[2]) / 2.0,
                           (box[1] + box[3]) / 2.0, self.width / 2.0, self.height / 2.0)


def _filling(box, width, height):
    """Scale at which the box, at least 1 um on each side, just fits."""
    return max(max(LEAST, box[2] - box[0]) / float(width), max(LEAST, box[3] - box[1]) / float(height))


def fit(box, width, height):
    """The view that shows a box (x1, y1, x2, y2) in the middle, with a margin."""
    width, height = max(1, width), max(1, height)
    return View(0, 0, 1.0, width, height).placed(
        _filling(box, width, height) / MARGIN, (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0, width / 2.0,
        height / 2.0)


def widest(box, width, height):
    """The largest scale: the map shows at most 4 times the box."""
    return max(1.0, FURTHEST * _filling(box, max(1, width), max(1, height)))


def overlap(old, new):
    """((x, y, width, height) in the pixels of old, the same area in the pixels of new); None without a common area."""
    a, b = old.box, new.box
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if x1 >= x2 or y1 >= y2:
        return None
    out = []
    for v in (old, new):
        (l, t), (r, d) = v.pixel(x1, y2), v.pixel(x2, y1)
        out.append((l, t, r - l, d - t))
    return tuple(out)


def scale_bar(scale, most):
    """(length in um, its pixels) of the longest bar of 1, 2 or 5 times a power of ten um that takes at most `most`
    pixels."""
    limit = most * scale / DBU_PER_UM * (1 + 1e-9)
    power = int(math.floor(math.log10(limit)))
    length = float("%de%d" % (next(m for m in (5, 2, 1) if m * 10.0 ** power <= limit or m == 1), power))
    return length, length * DBU_PER_UM / scale


def natural(name):
    """Sort key: numbers in a name compare by value and stand before letters; letters compare without case, and with it
    only when nothing else differs."""
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p) for p in re.split("([0-9]+)", name.lower()) if p], name
