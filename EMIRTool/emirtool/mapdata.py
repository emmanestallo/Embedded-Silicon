"""
mapdata.py -- a violation map ready for the window: table, shapes, counts, worst rows and texts (numpy, no Qt).

    load(result, progress, cancel, partner)              -> Loaded; the errors of asciimap.read
    lacks_ends(result)                 whether an EM file has no columns x2 and y2, from its header
    paint(image, dimmed, ...)          the picture of mapgeom.render as RGB bytes
    draw(job)                          render and paint, for background.Latest
    rows_at(data, point, tolerance, layers, highlight)   the rows at a point, the worst first
    grey_at(data, point, tolerance, layers)              the area of a resistor without a row at a point
    row_box(shapes, row)               the area a row takes
    headline, remarks, summary_text    texts on what was loaded: one line, the notices, both together

A window module imports this one inside functions only: it brings numpy in.
"""
import os
import time
from collections import namedtuple

from . import mapgeom as G
from .asciimap import DBU_PER_UM, LEVELS, NAME, RANKED, Cancelled, columns, need_numpy, np, read
from .core import FlowError
from .mapjoin import join
from .mapview import LEVEL_COLORS, natural, rgb
from .results import EM, GIVES, IRD

__all__ = ["Loaded", "Job", "WORST", "load", "lacks_ends", "paint", "draw", "rows_at", "grey_at", "row_box",
           "headline", "remarks", "summary_text", "need_numpy", "DBU_PER_UM"]

WORST = 100                                           # rows in the list of the worst ones
POINTS = "No columns x2 and y2 in the file: each row is drawn as a square at one point, which is not the real shape. " \
         "Remedy: add x2 y2 to `asciicols em` in the RA Tcl file."
ENDS = "IR-drop table: the ends of the resistors are drawn as points."
FROM_ENDS = "The ends come from the IR-drop table: node positions, an approximation of the drawn shape."
_TITLES = {"i_imax": "I/Imax", "dV": "IR drop"}
# columns of a partner table: of an EM table the shapes, of an IR-drop table the ends
_NEEDS = {EM: ("layer", "x", "y", "x2", "y2", "width"), IRD: ("x", "y")}

Loaded = namedtuple("Loaded", "result table shapes box summary layers counts worst texts notices seconds names partner")
Loaded.__doc__ = """result: results.Result; box: area of all shapes, None without rows; layers: ids in natural order of
their names; counts[layer id][level]: rows, for level 0 the resistors without an IR-drop row; worst: indices of the
worst rows; texts: table.row() of each; notices: how the drawing differs from the layout; seconds: time of the loading;
names: layer name of each id, those of the table first; partner: the Result whose rows were used, None without."""

Job = namedtuple("Job", "shapes view layers highlight background dimmed")
Job.__doc__ = """One picture: view as mapview.View, layers and highlight as for mapgeom.render, two colours."""


def lacks_ends(result):
    """True when an EM file has no columns x2 and y2. Reads its header only; FlowError as asciimap.read."""
    return not {"x2", "y2"} <= set(columns(result.path, result.kind))


def load(result, progress=None, cancel=None, partner=None):
    """Read a file and prepare everything the window shows. partner: the Result of a table of the same net that has what
    this one lacks (results.partners): the ends of the resistors for an EM table, their shapes for an IR-drop table.
    Only the columns for that are kept of it, and only until the shapes are there. O(file sizes), and a sort with a
    partner."""
    def stage():
        if cancel is not None and cancel.is_set():
            raise Cancelled("%s: loading cancelled" % result.path)
    t0 = time.perf_counter()
    notices, notes = [], []
    if partner is not None:
        partner, why = _usable(result, partner)
        notices += why
    if partner is None:
        table = read(result.path, result.kind, progress, cancel)
    else:
        table = read(result.path, result.kind, _part(progress, 0, partner.size), cancel, keys=True)
        other = _of_partner(result, lambda: read(partner.path, partner.kind, _part(progress, result.size, 0), cancel,
                                                 columns=_NEEDS[partner.kind], keys=True))
    stage()
    if partner is None:
        shapes, names = G.make_shapes(table), table.layers
    else:
        # files of all nets, by their names or by what they hold: the net in a file name may be read wrongly
        by_net = not (result.net and result.net == partner.net) or _several_nets(table) or _several_nets(other)
        shapes, names, why, notes = _joined(table, other, partner, by_net, cancel)
        notices += why
        del other
        table.data.pop("key")
    stage()
    summary, box = table.summary(), None
    if len(shapes):
        box = tuple(int(v) for v in (shapes.x1.min(), shapes.y1.min(), shapes.x2.max(), shapes.y2.max()))
    if shapes.points:
        notices.append(POINTS if table.kind == EM else ENDS)
    if shapes.slanted:
        notices.append("%s slanted: drawn as chains of squares, an approximation." % _rows(shapes.slanted))
    if shapes.thin and (table.kind == EM or partner is not None):
        notices.append("%s without a width: drawn as thin as possible." % _rows(shapes.thin))
    stage()
    try:
        worst = table.worst(WORST).tolist()
    except FlowError as e:
        worst = []
        notices.append("No list of the worst rows: %s" % e)
    texts = [table.row(i) for i in worst]
    table.notes += notes
    layers = sorted(range(len(names)), key=lambda i: natural(names[i]))
    counts = _counts(table, shapes, len(names))
    return Loaded(result, table, shapes, box, summary, layers, counts, worst, texts, notices, time.perf_counter() - t0,
                  names, partner)


def _rows(n, what="row"):
    return "%s %s%s" % (format(int(n), ","), what, "" if n == 1 else "s")


def _part(progress, before, after):
    """progress() of one of two files; before, after: bytes of the other one."""
    return None if progress is None else lambda done, total: progress(before + done, before + total + after)


def _several_nets(table):
    """More than one net in the lines `Processing net:`; rows before the first of them have an empty name."""
    return len([n for n in table.nets if n]) > 1


def _of_partner(result, work):
    """work(); its error says that it is about the second table, and what to do."""
    try:
        return work()
    except Cancelled:
        raise
    except FlowError as e:
        raise FlowError("the second table cannot be used: %s. Set '%s' to 'none' to see the map without it" % (
            e, GIVES[result.kind]))


def _usable(result, partner):
    """(partner or None, notices), from the headers of both files."""
    name = os.path.basename(partner.path)
    own, its = columns(result.path, result.kind), _of_partner(result, lambda: columns(partner.path, partner.kind))
    if result.kind == EM and "x2" in own and "y2" in own:
        return None, ["The file has the columns x2 and y2: the second table %s is not needed and was not used." % name]
    missing = [r for r, c in ((result, own), (partner, its)) if NAME not in c]
    if missing:
        return None, ["The second table %s was not used: no column %s in %s. Remedy: add it to `asciicols %s` in the "
                      "RA Tcl file." % (name, NAME, os.path.basename(missing[0].path), missing[0].kind)]
    return partner, []


def _joined(table, other, partner, by_net, cancel):
    """(shapes, layer names, notices, notes) of a table with its partner."""
    em, ird = (table, other) if table.kind == EM else (other, table)
    joined = join(em, ird, by_net, cancel)
    name = "%s %s: " % (GIVES[table.kind], os.path.basename(partner.path))
    notes = ["second table: " + n for n in other.notes] + joined.notes
    if table.kind == EM:
        shapes, names, notices = G.make_shapes(em, joined), em.layers, []
    else:
        shapes, names = G.resistor_shapes(ird, em, joined)
        own = np.ones(em.rows, bool) if joined.first is None else joined.first == np.arange(em.rows)
        rated = joined.row >= 0
        grey, alone = np.count_nonzero(own & ~rated), np.count_nonzero(joined.owner < 0)
        notices = [name + "%s drawn with the shape of the EM row and the largest level of the ends." % _rows(
            np.count_nonzero(own & rated), "resistor")]
        if grey:
            notices.append("%s without an IR-drop row: drawn in grey." % _rows(grey, "resistor"))
        if alone:
            notices.append("%s without an EM row: drawn as points." % _rows(alone, "IR-drop row"))
        name = ""
    if not ("x2" in em.data and "y2" in em.data):
        notices += _ends_text(joined, name)
    return shapes, names, notices, notes


def _ends_text(joined, name):
    """How many EM rows have their shape from the ends in the IR-drop table, and why the others have not."""
    count, points = joined.count, joined.points
    out = [name + "%s without x2 and y2 drawn between the two ends of the resistor. %s" % (
        _rows(np.count_nonzero(points == 2), "EM row"), FROM_ENDS)]
    others = [("%s with both ends there, as a via", (points == 1) & (count > 1)),
              ("%s with one end in the IR-drop table", (points == 1) & (count == 1)),
              ("%s with none", points == 0), ("%s with more than two", points == 3)]
    others = [(text, np.count_nonzero(rows)) for text, rows in others]
    if any(n for _, n in others):
        out.append("%s drawn as squares at one point: %s." % (
            _rows(sum(n for _, n in others), "EM row"), ", ".join(text % format(n, ",") for text, n in others if n)))
    return out


def _counts(table, shapes, layers):
    """Rows of each layer and level; as level 0 the resistors without an IR-drop row."""
    layer, level, width = table.data["layer"], table.data["level"], LEVELS + 1
    total = np.zeros(layers * width, np.int64)
    for a in range(0, table.rows, G.BLOCK):
        total += np.bincount(layer[a:a + G.BLOCK].astype(np.int64) * width + level[a:a + G.BLOCK], minlength=len(total))
    if shapes.owner is not None:
        grey = np.flatnonzero(shapes.level == 0)
        if shapes.index is not None:                  # one of the rectangles of each
            grey = grey[np.unique(shapes.index[grey], return_index=True)[1]]
        total += np.bincount(shapes.layer[grey].astype(np.int64) * width, minlength=len(total))
    return total.reshape(-1, width).tolist()


def headline(data):
    """Rows, nets, largest value and violations of the loaded table, on one line."""
    s = data.summary
    parts = [_rows(s.rows), "%d net%s" % (len(s.nets), "" if len(s.nets) == 1 else "s")]
    if s.largest is not None:
        unit = next(f.unit for f in data.table.fields if f.column == s.ranked)
        parts.append("largest %s %.6g%s" % (_TITLES[s.ranked], s.largest, " " + unit if unit else ""))
    if s.violations is not None:
        parts.append("%s with I/Imax >= 1" % _rows(s.violations))
    return ", ".join(parts)


def remarks(data):
    """How the drawing differs from the layout, then the notes of the reader."""
    return data.notices + ["Note: " + n for n in data.table.notes]


def summary_text(data):
    """One paragraph on the loaded table, then its notices, one per line."""
    r = data.result
    return "\n".join(["%s, %s: %s, loaded in %.2f s." % (r.net or "All nets", r.analysis, headline(data), data.seconds)]
                     + remarks(data))


# ======================================================================== picture
def paint(image, dimmed, background, grey):
    """RGB bytes, row by row from the top: the colour of the level, else grey where dimmed, else the background."""
    colors = np.array([rgb(background)] + [rgb(c) for _, c in LEVEL_COLORS] + [rgb(grey)], np.uint8)
    index = image.copy()
    index[(image == 0) & dimmed] = LEVELS + 1
    return colors[index].tobytes()


def draw(job):
    """(view, RGB bytes) of a Job."""
    image, dimmed = G.render(job.shapes, job.view.box, job.view.size, job.layers, job.highlight)
    return job.view, paint(image, dimmed, job.background, job.dimmed)


# ======================================================================== rows
def rows_at(data, point, tolerance, layers, highlight=None):
    """Row indices at a point: those of the highlighted layers, or without any there, of the other visible ones. The
    highest level first, then the largest value. With shapes of resistors: all rows of the resistors at the point, the
    worst resistor first, and of each the row with the largest value first. layers, highlight: ids, None for all."""
    shown = range(len(data.names)) if layers is None else layers
    groups = [[i for i in shown if highlight is None or i in highlight]]
    groups.append([i for i in shown if i not in groups[0]])
    for ids in groups:
        rows = G.pick(data.shapes, point, tolerance, ids) if ids else ()
        if len(rows) and data.shapes.owner is not None:
            rows = _rows_of(data, rows)
        elif len(rows):
            rows = rows[np.lexsort(_worst_first(data.table, rows))]
        if len(rows):
            return rows.tolist()
    return []


def _worst_first(table, rows):
    """Keys for lexsort: the level, then the value, the largest first."""
    keys, value = (-table.data["level"][rows].astype(np.int64),), table.data.get(RANKED[table.kind])
    return keys if value is None else (-value[rows],) + keys


def _rows_of(data, items):
    """The rows of some resistors in the order rows_at() gives them. O(rows of the table)."""
    owner = data.shapes.owner
    chosen = np.zeros(len(data.shapes), bool)         # there are at least as many rectangles as items
    chosen[items] = True
    rows = np.flatnonzero(chosen[owner])
    if not len(rows):                                 # resistors without a row
        return rows
    worst = _worst_first(data.table, rows)
    of = np.unique(owner[rows], return_inverse=True)[1]
    largest = []                                      # the same keys for the whole resistor
    for key in worst:
        most = np.full(of.max() + 1, key.max())
        np.minimum.at(most, of, key)
        largest.append(most[of])
    return rows[np.lexsort((worst[-1], worst[0], of) + tuple(largest))]


def grey_at(data, point, tolerance, layers):
    """(x1, y1, x2, y2) of the first resistor of the partner file at a point that has no row in the IR-drop table, None
    without one. layers: ids of the visible layers, None for all."""
    s = data.shapes
    if s.owner is None:
        return None
    items = G.pick(s, point, tolerance, layers)
    grey = items[s.level[items if s.index is None else np.searchsorted(s.index, items)] == 0]
    return _item_box(s, int(grey[0])) if len(grey) else None


def row_box(shapes, row):
    """(x1, y1, x2, y2) of all rectangles of a row, or of its resistor when the shapes are those of resistors."""
    return _item_box(shapes, row if shapes.owner is None else int(shapes.owner[row]))


def _item_box(shapes, item):
    if shapes.index is None:
        part = slice(item, item + 1)
    else:                                             # the rectangles are in the order of the items
        part = slice(*np.searchsorted(shapes.index, [item, item + 1]).tolist())
    return (int(shapes.x1[part].min()), int(shapes.y1[part].min()),
            int(shapes.x2[part].max()), int(shapes.y2[part].max()))
