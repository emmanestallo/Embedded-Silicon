"""
mapdata.py -- a violation map ready for the window: table, shapes, counts, worst rows and texts (numpy, no Qt).

    load(result, progress, cancel)     -> Loaded; the errors of asciimap.read
    paint(image, dimmed, ...)          the picture of mapgeom.render as RGB bytes
    draw(job)                          render and paint, for background.Latest
    rows_at(data, point, tolerance, layers, highlight)   the rows at a point, the worst first
    row_box(shapes, row)               the area a row takes

A window module imports this one inside functions only: it brings numpy in.
"""
import time
from collections import namedtuple

from . import mapgeom as G
from .asciimap import DBU_PER_UM, LEVELS, RANKED, Cancelled, need_numpy, np, read
from .core import FlowError
from .mapview import LEVEL_COLORS, natural, rgb
from .results import EM

__all__ = ["Loaded", "Job", "WORST", "load", "paint", "draw", "rows_at", "row_box", "summary_text", "field_rows",
           "need_numpy", "DBU_PER_UM"]

WORST = 100                                           # rows in the list of the worst ones
POINTS = "No columns x2 and y2 in the file: each row is drawn as a square at one point, which is not the real shape. " \
         "Remedy: add x2 y2 to `asciicols em` in the RA Tcl file."
ENDS = "IR-drop table: the ends of the resistors are drawn as points."
_TITLES = {"i_imax": "I/Imax", "dV": "IR drop"}

Loaded = namedtuple("Loaded", "result table shapes box summary layers counts worst texts notices seconds")
Loaded.__doc__ = """result: results.Result; box: area of all shapes, None without rows; layers: ids in natural order of
their names; counts[layer id][level]: rows; worst: indices of the worst rows; texts: table.row() of each; notices: how
the drawing differs from the layout; seconds: time of the loading."""

Job = namedtuple("Job", "shapes view layers highlight background dimmed")
Job.__doc__ = """One picture: view as mapview.View, layers and highlight as for mapgeom.render, two colours."""


def load(result, progress=None, cancel=None):
    """Read a file and prepare everything the window shows. O(file size)."""
    def stage():
        if cancel is not None and cancel.is_set():
            raise Cancelled("%s: loading cancelled" % result.path)
    t0 = time.perf_counter()
    table = read(result.path, result.kind, progress, cancel)
    stage()
    shapes = G.make_shapes(table)
    stage()
    summary, box = table.summary(), None
    if len(shapes):
        box = tuple(int(v) for v in (shapes.x1.min(), shapes.y1.min(), shapes.x2.max(), shapes.y2.max()))
    notices = []
    if shapes.points:
        notices.append(POINTS if table.kind == EM else ENDS)
    if shapes.slanted:
        notices.append("%s slanted: drawn as chains of squares, an approximation." % _rows(shapes.slanted))
    if shapes.thin and table.kind == EM:
        notices.append("%s without a width: drawn as thin as possible." % _rows(shapes.thin))
    stage()
    try:
        worst = table.worst(WORST).tolist()
    except FlowError as e:
        worst = []
        notices.append("No list of the worst rows: %s" % e)
    texts = [table.row(i) for i in worst]
    layers = sorted(range(len(table.layers)), key=lambda i: natural(table.layers[i]))
    return Loaded(result, table, shapes, box, summary, layers, _counts(table), worst, texts, notices,
                  time.perf_counter() - t0)


def _rows(n):
    return "%s row%s" % (format(n, ","), "" if n == 1 else "s")


def _counts(table):
    """Rows of each layer and level."""
    layer, level, width = table.data["layer"], table.data["level"], LEVELS + 1
    total = np.zeros(len(table.layers) * width, np.int64)
    for a in range(0, table.rows, G.BLOCK):
        total += np.bincount(layer[a:a + G.BLOCK].astype(np.int64) * width + level[a:a + G.BLOCK], minlength=len(total))
    return total.reshape(-1, width).tolist()


def summary_text(data):
    """One paragraph on the loaded table, then its notices and the notes of the reader, one per line."""
    s, r = data.summary, data.result
    parts = [_rows(s.rows), "%d net%s" % (len(s.nets), "" if len(s.nets) == 1 else "s")]
    if s.largest is not None:
        unit = next(f.unit for f in data.table.fields if f.column == s.ranked)
        parts.append("largest %s %.6g%s" % (_TITLES[s.ranked], s.largest, " " + unit if unit else ""))
    if s.violations is not None:
        parts.append("%s with I/Imax >= 1" % _rows(s.violations))
    first = "%s, %s: %s, loaded in %.2f s." % (r.net or "All nets", r.analysis, ", ".join(parts), data.seconds)
    return "\n".join([first] + data.notices + ["Note: " + n for n in data.table.notes])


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
    highest level first, then the largest value. layers, highlight: ids, None for all."""
    shown = range(len(data.table.layers)) if layers is None else layers
    groups = [[i for i in shown if highlight is None or i in highlight]]
    groups.append([i for i in shown if i not in groups[0]])
    for ids in groups:
        rows = G.pick(data.shapes, point, tolerance, ids) if ids else ()
        if len(rows):
            value = data.table.data.get(RANKED[data.table.kind])
            keys = (-data.table.data["level"][rows].astype(np.int64),)
            order = np.lexsort(keys if value is None else (-value[rows],) + keys)
            return rows[order].tolist()
    return []


def row_box(shapes, row):
    """(x1, y1, x2, y2) of all rectangles of a row."""
    if shapes.index is None:
        part = slice(row, row + 1)
    else:                                             # the rectangles are in the order of the rows
        part = slice(*np.searchsorted(shapes.index, [row, row + 1]).tolist())
    return (int(shapes.x1[part].min()), int(shapes.y1[part].min()),
            int(shapes.x2[part].max()), int(shapes.y2[part].max()))


def field_rows(table, row):
    """[(title, value, unit)] of all fields of a row, the net first."""
    texts = table.row(row)
    return [("Net", table.nets[int(table.data["net"][row])] or "(no net)", "")] + [
        (f.title.replace("(%s)" % f.unit, "").strip(), texts.get(f.column, ""),
         "not known" if f.unit is None else f.unit) for f in table.fields]
