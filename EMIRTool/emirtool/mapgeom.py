"""
mapgeom.py -- shapes of the rows of a violation map, their picture and the rows at a point (numpy, no Qt).

    make_shapes(table, joined)                         -> Shapes: one rectangle per row (several for a slanted one)
    resistor_shapes(ird, em, joined)                   -> (Shapes, layer names) of an IR-drop table: one per resistor
    render(shapes, view, size, layers, highlight)      -> (image, dimmed): the worst level of each pixel
    pick(shapes, point, tolerance, layers)             -> rows at a point, the worst level first

All lengths are integers in database units (asciimap.DBU_PER_UM), y points up. A rectangle covers x1 <= x < x2 and
y1 <= y < y2 and is never empty.

Shapes of a row, from the ends of its centre line (x, y) and (x2, y2) (EMIR p. 210) and its width w:
    horizontal, vertical   the centre line widened to w across, not lengthened
    length 0 (via, point)  a square of side w around the point (EMIR p. 278: a via has the area w x w)
    slanted                an approximation: squares of side w, axis-parallel, spaced evenly at most w apart along the
                           line and centred on both ends; more than MAX_CHAIN squares are not made, a line that would
                           need them has gaps. Shapes.slanted counts such rows
    no x2 and y2 columns   'points' mode: a square of side w at (x, y), not the real shape; Shapes.points is True
    w zero, negative, or no width column   w is 1 database unit, Shapes.thin counts such rows
An odd w extends one unit further to the right and to the top.

With a partner table (mapjoin.Join) the ends of an EM row without x2 and y2 are the two positions of its resistor in the
IR-drop table; a row with another number of positions stays a square at its own (x, y).

The shapes of an IR-drop table with a partner stand for resistors: the geometry is that of the EM row, the level the
largest one of the ends (EMIR p. 215), 0 for a resistor without an IR-drop row. An IR-drop row without an EM row stays a
point. Shapes.owner leads from the rows to the shapes.
"""
from .asciimap import COORD_MAX, DBU_PER_UM, LEVELS, need_numpy, np
from .core import FlowError

__all__ = ["MAX_CHAIN", "Shapes", "make_shapes", "resistor_shapes", "render", "pick"]

MAX_CHAIN = 4096
BLOCK = 1 << 18                               # shapes handled at a time: their arrays stay in the cache


class Shapes(object):
    """x1, y1, x2, y2 (int32), level and layer of each rectangle; index: its item, ascending, None when it is the
    position. An item is a row of the table (owner None) or a resistor; then owner is the item of each row.
    rows: rows of the table; points, slanted, thin: see the module text."""

    def __init__(self, box, level, layer, index, rows, points, slanted, thin, owner=None):
        self.x1, self.y1, self.x2, self.y2 = box
        self.level, self.layer, self.index = level, layer, index
        self.rows, self.points, self.slanted, self.thin, self.owner = rows, points, slanted, thin, owner

    def __len__(self):
        return len(self.x1)


def _around(centre, width):
    """[low, high) of the given width around a coordinate; int32, cut at the end of the range."""
    low = centre - width // 2
    return (np.clip(low, -COORD_MAX, COORD_MAX - 1).astype(np.int32),
            np.clip(low + width, -COORD_MAX, COORD_MAX).astype(np.int32))


def make_shapes(table, joined=None):
    """Rectangles of all rows of an asciimap.Table. joined: the mapjoin.Join of an EM table with its IR-drop table, for
    the ends the table itself does not hold. O(rows + squares of slanted rows)."""
    need_numpy()
    box, index, points, slanted, thin = _rectangles(_with_ends(table.data, joined), table.rows)
    level, layer = table.data["level"], table.data["layer"]
    if index is not None:
        level, layer = level[index], layer[index]
    return Shapes(box, level, layer, index, table.rows, points, slanted, thin)


def _with_ends(d, joined):
    """The columns of a table, the ends of the centre lines added from a join when they are not there."""
    if joined is None or "x2" in d and "y2" in d:
        return d
    d, two = dict(d), joined.points == 2
    for c, own, end in zip(("x", "y", "x2", "y2"), ("x", "y", "x", "y"), joined.ends):
        d[c] = np.where(two, end, d[own])
    return d


def resistor_shapes(ird, em, joined):
    """(Shapes, names of their layers) of an IR-drop table with a join. Items: the EM rows, those with one name as one
    item, then the IR-drop rows without an EM row. The layer is that of the IR-drop row with the largest drop, so that
    it fits the rows of the table, and that of the EM row for a resistor without one; the layers only the EM table has
    follow those of the IR-drop table. O(rows of both + squares of slanted rows), and a sort when rows are slanted or
    names repeated."""
    need_numpy()
    box, index, _, slanted, thin = _rectangles(_with_ends(em.data, joined), em.rows)
    ids = dict((name, i) for i, name in enumerate(ird.layers))
    of_em = [ids.setdefault(name, len(ids)) for name in em.layers]
    names = list(ids)
    kind = np.uint16 if len(names) <= 65536 else np.int32
    layer = np.array(of_em, kind)[em.data["layer"]]
    rated = joined.row >= 0
    layer[rated] = ird.data["layer"][joined.row[rated]]
    level = joined.level
    if index is not None:
        level, layer = level[index], layer[index]
    if joined.first is not None:
        index = joined.first if index is None else joined.first[index]
        order = np.argsort(index, kind="stable")
        index, level, layer, box = index[order], level[order], layer[order], [b[order] for b in box]
    owner, alone = joined.owner.copy(), np.flatnonzero(joined.owner < 0)
    if len(alone):
        items = np.arange(em.rows, em.rows + len(alone), dtype=np.int64)
        owner[alone] = items
        (l, r), (b, t) = (_around(ird.data[c][alone].astype(np.int64), 1) for c in ("x", "y"))
        box = [np.concatenate(pair) for pair in zip(box, (l, b, r, t))]
        level = np.concatenate((level, ird.data["level"][alone]))
        layer = np.concatenate((layer, ird.data["layer"][alone].astype(kind)))
        index = None if index is None else np.concatenate((index, items))
    return Shapes(box, level, layer, index, ird.rows, False, slanted, thin, owner), names


def _rectangles(d, n):
    """(box, row of each rectangle or None for one per row, points, number of slanted and of thin rows)."""
    points = not ("x2" in d and "y2" in d)
    box = [np.empty(n, np.int32) for _ in range(4)]
    slanted, thin = [], 0
    for a in range(0, n, BLOCK):
        s = slice(a, a + BLOCK)
        x, y = d["x"][s].astype(np.int64), d["y"][s].astype(np.int64)
        u, v = (x, y) if points else (d["x2"][s].astype(np.int64), d["y2"][s].astype(np.int64))
        w = _widths(d, s, len(x))
        thin += int(np.count_nonzero(w < 1))
        w = np.maximum(w, 1)
        flat, upright = (y == v) & (x != u), (x == u) & (y != v)
        (l, r), (b, t) = _around(x, w), _around(y, w)
        box[0][s] = np.where(flat, np.minimum(x, u), l)
        box[2][s] = np.where(flat, np.maximum(x, u), r)
        box[1][s] = np.where(upright, np.minimum(y, v), b)
        box[3][s] = np.where(upright, np.maximum(y, v), t)
        slanted.append(np.flatnonzero((x != u) & (y != v)) + a)
    slanted = np.concatenate(slanted) if slanted else np.empty(0, np.int64)
    index = None
    if len(slanted):
        extra, rows = _chains(d, slanted)
        keep = np.ones(n, bool)
        keep[slanted] = False
        index = np.concatenate((np.flatnonzero(keep), rows))
        order = np.argsort(index, kind="stable")
        index = index[order]
        box = [np.concatenate((old[keep], new))[order] for old, new in zip(box, extra)]
    return box, index, points, len(slanted), thin


def _widths(d, rows, count):
    """Widths in database units, 0 without a width column."""
    if "width" not in d:
        return np.zeros(count, np.int64)
    return np.clip(np.rint(d["width"][rows].astype(np.float64) * DBU_PER_UM), 0, COORD_MAX).astype(np.int64)


def _chains(d, rows):
    """(boxes, row of each) of the squares along the centre lines of slanted rows."""
    x, y, u, v = (d[c][rows].astype(np.int64) for c in ("x", "y", "x2", "y2"))
    w = np.maximum(_widths(d, rows, len(rows)), 1)
    steps = np.minimum(-(-np.maximum(abs(u - x), abs(v - y)) // w), MAX_CHAIN - 1)        # at least 1
    count = steps + 1
    row = np.repeat(np.arange(len(rows)), count)
    k = np.arange(len(row)) - np.repeat(np.cumsum(count) - count, count)
    # the quotient of two exact integers: from both ends the line gives the same squares
    centres = [np.rint((p[row] * steps[row] + (q - p)[row] * k) / steps[row]).astype(np.int64)
               for p, q in ((x, u), (y, v))]
    (l, r), (b, t) = (_around(c, w[row]) for c in centres)
    return (l, b, r, t), rows[row]


# ======================================================================== picture
def _states(shapes, layers, highlight):
    """Per layer id: 0 not visible, 1 visible, 2 visible and highlighted."""
    count = int(shapes.layer.max()) + 1 if len(shapes) else 0

    def chosen(ids):
        out = np.zeros(count, bool)
        ids = [int(i) for i in ids]
        out[[i for i in ids if 0 <= i < count]] = True
        return out
    visible = np.ones(count, bool) if layers is None else chosen(layers)
    return visible.astype(np.uint8) * (2 if highlight is None else 1 + chosen(highlight).astype(np.uint8))


def render(shapes, view, size, layers=None, highlight=None):
    """The shapes in a view as pixels: (image, dimmed), both of the form [row, column] = (height, width).

    view = (x1, y1, x2, y2): integers in database units, x1 < x2 and y1 < y2. size = (width, height) in pixels.
    layers: ids of the visible layers (index in table.layers), None for all. highlight: ids of the highlighted ones,
    None for all; a layer that is highlighted and not visible is not drawn.
    image (uint8): the highest level of the highlighted shapes that touch the pixel, 0 for none.
    dimmed (bool): pixels that visible shapes of the other layers touch, also where image is not 0.

    Pixel rule: column c stands for x1 + c*X <= x < x1 + (c+1)*X with X = (x2 - x1)/width, not rounded. Row 0 is the
    top: row r stands for y2 - (r+1)*Y <= y < y2 - r*Y with Y = (y2 - y1)/height. A shape touches a pixel when the two
    areas have more than an edge or a corner in common, so each shape that reaches into the view gets at least one
    pixel, however small it is.

    O(shapes + levels x pixels); a shape on one pixel is entered directly, the others by a two-dimensional
    difference array per level.

    A shape of level 0 is drawn as one of the other layers, whether its layer is highlighted or not."""
    need_numpy()
    vx1, vy1, vx2, vy2 = (int(c) for c in view)
    width, height = (int(c) for c in size)
    if vx1 >= vx2 or vy1 >= vy2 or width < 1 or height < 1:
        raise FlowError("nothing to draw: view %s, size %s" % (tuple(view), tuple(size)))
    s, state = shapes, _states(shapes, layers, highlight)
    pixels, line = width * height, width + 1
    marks = np.zeros((LEVELS + 1) * pixels, bool)                     # one picture per level; 0: dimmed
    large = []                                                        # (slot, first and last column and row)
    for a in range(0, len(s), BLOCK) if state.any() else ():
        b = slice(a, a + BLOCK)
        x1, y1, x2, y2 = s.x1[b], s.y1[b], s.x2[b], s.y2[b]
        kind = state[s.layer[b]]
        seen = (x2 > vx1) & (x1 < vx2) & (y2 > vy1) & (y1 < vy2) & (kind > 0)
        slot = np.where(kind == 2, s.level[b], 0)
        if not seen.all():
            i = np.flatnonzero(seen)
            if not len(i):
                continue
            x1, y1, x2, y2, slot = x1[i], y1[i], x2[i], y2[i], slot[i]
        c1, c2 = _span(x1, x2, vx1, vx2, width)
        r2, r1 = _span(y1, y2, vy1, vy2, height)                      # counted from below
        r1, r2 = height - 1 - r1, height - 1 - r2
        slot = slot.astype(np.int64)
        single = (c1 == c2) & (r1 == r2)
        marks[((slot * height + r1) * width + c1)[single]] = True
        if not single.all():
            i = np.flatnonzero(~single)
            large.append((slot[i], c1[i], c2[i], r1[i], r2[i]))
    image, dimmed = np.zeros(pixels, np.uint8), None
    if large:
        slot, c1, c2, r1, r2 = (np.concatenate(p) for p in zip(*large))
    for k in range(LEVELS + 1):
        hit = marks[k * pixels:(k + 1) * pixels]
        i = np.flatnonzero(slot == k) if large else ()
        if len(i):
            left, right, top, bottom = c1[i], c2[i] + 1, r1[i] * line, (r2[i] + 1) * line
            corners = (height + 1) * line
            diff = np.bincount(np.concatenate((top + left, bottom + right)), minlength=corners)
            diff -= np.bincount(np.concatenate((top + right, bottom + left)), minlength=corners)
            diff = diff.astype(np.int32).reshape(height + 1, line)
            np.cumsum(diff, axis=0, out=diff)
            np.cumsum(diff, axis=1, out=diff)
            hit = hit | (diff[:height, :width] > 0).ravel()
        if k:
            image[hit] = k
        else:
            dimmed = hit.reshape(height, width).copy()
    return image.reshape(height, width), dimmed


def _span(low, high, start, end, count):
    """First and last pixel of [low, high) in the view [start, end) of `count` pixels. Exact: the products are below
    2**53, and a quotient below `count` that is not an integer is further from one than its rounding error."""
    low = np.maximum(low.astype(np.float64), float(start))
    high = np.minimum(high.astype(np.float64), float(end))
    low -= float(start)
    high -= float(start)
    low *= count
    high *= count
    low /= end - start
    high /= end - start
    return low.astype(np.int64), np.ceil(high, out=high).astype(np.int64) - 1


# ======================================================================== selection
def pick(shapes, point, tolerance=0, layers=None):
    """Items of the shapes at a point: x1 - tolerance <= x < x2 + tolerance and the same in y, in database units. Array
    of their indices, which are rows when shapes.owner is None, the highest level first, items of one level in their
    order. layers: as for render. O(shapes)."""
    need_numpy()
    s, (x, y) = shapes, point
    hit = [np.empty(0, np.int64)]
    state = _states(s, layers, None)
    for a in range(0, len(s), BLOCK):
        b = slice(a, a + BLOCK)
        near = ((s.x1[b] <= x + tolerance) & (s.x2[b] > x - tolerance) & (s.y1[b] <= y + tolerance)
                & (s.y2[b] > y - tolerance) & (state[s.layer[b]] > 0))
        hit.append(np.flatnonzero(near) + a)
    hit = np.concatenate(hit)
    rows, first = np.unique(hit if s.index is None else s.index[hit], return_index=True)
    return rows[np.argsort(-s.level[hit[first]].astype(np.int64), kind="stable")]
