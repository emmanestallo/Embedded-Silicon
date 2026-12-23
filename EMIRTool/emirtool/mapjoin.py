"""
mapjoin.py -- the rows of an EM table and of the IR-drop table of the same net, joined by resistor name (numpy, no Qt).

    join(em, ird, by_net, cancel)     -> Join; both tables were read with keys=True

An EM table has one row per resistor. The IR-drop table has a row for each end of a resistor, anywhere in the file: it
is sorted by the drop (engineer's report, 2026-12-23), so the two ends are together only when their values are equal,
and a resistor may have a single row. The join therefore looks at the names in the whole file, never at neighbours.

by_net says what a resistor is. False, for two files of one net each: its name alone. The lines `Processing net:` play
no part then, because one of the files may lack them or spell the net in another way. True, for files of all nets: the
net of these lines and the name, so that equal names of two nets stay apart.

The names are compared by their 64-bit keys (asciimap.name_keys). Two EM rows with one key are checked with the names in
the file: the same name twice is kept, different names are left out of the join, and a note says so. An IR-drop row that
has the key of an EM row but another name is not recognised as such; among 30 million different names the chance that
any two have the same key is about 1 in 40,000.

Time O(n log n) for n rows of both tables; the arrays take about 30 bytes per EM row and 4 bytes per IR-drop row, and
about three times as much while they are made.
"""
import os

from .asciimap import NAME, Cancelled, keys_of, need_numpy, np
from .core import FlowError, some

__all__ = ["Join", "join"]

PART = 100000                                         # names read from the file between two looks at `cancel`
SHOWN = 4                                             # names in a note


class Join(object):
    """For each EM row:
        count   number of IR-drop rows of the resistor
        level   the largest level among them, 0 without any or without the column in the table
        drop    the largest IR drop among them, 0 without; None when the table does not hold the column
        row     the IR-drop row with that drop (without the column: that level), the first of equal ones; -1 without
        points  number of different positions among them: 0, 1, 2, and 3 for more than two
        ends    (x, y, x2, y2): both positions for points 2, in the order of x, then y; the position twice for points 1
        first   the first EM row with the same name; None when every name is there once
    For each IR-drop row:
        owner   the first EM row of its resistor, -1 without
    repeated: EM rows whose name an earlier row has; left_out: EM rows with the key of another name; notes: texts."""

    def __init__(self, rows, owners):
        self.count, self.level = np.zeros(rows, np.int32), np.zeros(rows, np.uint8)
        self.drop, self.points = np.zeros(rows, np.float32), np.zeros(rows, np.uint8)
        self.row = np.full(rows, -1, np.int32)
        self.ends = tuple(np.zeros(rows, np.int32) for _ in range(4))
        self.first, self.owner = None, np.full(owners, -1, np.int32)
        self.repeated = self.left_out = 0
        self.notes = []


def _keys(table, by_net):
    """The keys of the resistor names, by_net: of net and name together."""
    if "key" not in table.data:
        raise FlowError("%s has no column %s: add it to `asciicols %s` in the RA Tcl file" % (
            table.path, NAME, table.kind))
    if not by_net:
        return table.data["key"]
    return keys_of([n.encode() for n in table.nets])[table.data["net"]] ^ table.data["key"]


def _groups(table, by_net):
    """(rows ordered by key, first position of each key in this order, the keys). The order of the rows of one key is
    not defined: the sort is the fast, unstable one."""
    keys = _keys(table, by_net)
    order = np.argsort(keys)
    keys = keys[order]
    new = np.ones(len(keys), bool)
    np.not_equal(keys[1:], keys[:-1], out=new[1:])
    start = np.flatnonzero(new)
    return order.astype(np.int32), start, keys[start]


def join(em, ird, by_net, cancel=None):
    """Join of two asciimap.Table; FlowError when one has no keys, Cancelled. by_net: see the module text. The result
    depends on the tables alone."""
    need_numpy()

    def stage():
        if cancel is not None and cancel.is_set():
            raise Cancelled("%s: joining cancelled" % em.path)
    out = Join(em.rows, ird.rows)
    if "dV" not in ird.data:
        out.drop = None
    order, start, keys = _groups(em, by_net)
    stage()
    if len(start) < em.rows:                          # one entry per key from here on: a row, and what stands for it
        order, keys = _same_keys(em, by_net, order, start, keys, out, stage)
    if not len(order) or not ird.rows:
        return out
    rows, start, found = _groups(ird, by_net)
    stage()
    at = np.searchsorted(found, keys)                 # both in order: fast
    at[at == len(found)] = 0
    hit = found[at] == keys
    em_rows, group = order[hit], at[hit]              # the matches: an EM row and a group of IR-drop rows
    del order, keys, at, hit, found
    _ends(ird, rows, start, em_rows, group, out)
    stage()
    _largest(ird, rows, start, em_rows, group, out)
    stage()
    owner = np.full(len(start), -1, np.int32)
    owner[group] = em_rows
    out.owner[rows] = np.repeat(owner, np.diff(start, append=ird.rows))
    if out.first is not None:                         # the other rows of a repeated name
        i = np.flatnonzero(out.first != np.arange(em.rows))
        for a in (out.count, out.level, out.drop, out.points, out.row) + out.ends:
            if a is not None:
                a[i] = a[out.first[i]]
    return out


def _same_keys(em, by_net, order, start, keys, out, stage):
    """Rows with a common key: a repeated name keeps its first row, different names are left out. Returns (row, key) of
    each key that is left. O(rows with a common key) names are read."""
    size = np.diff(start, append=em.rows)
    many = np.flatnonzero(size > 1)
    group = np.repeat(np.arange(len(many)), size[many])
    rows = order[np.flatnonzero(np.repeat(size > 1, size))]
    by = np.lexsort((rows, group))                    # the rows of a key in the order of the table
    rows = rows[by].tolist()
    names = {}                                        # row -> (net or 0, name)
    ahead = sorted(rows)
    for a in range(0, len(ahead), PART):
        stage()
        part = ahead[a:a + PART]
        nets = em.data["net"][part].tolist() if by_net else [0] * len(part)
        names.update(zip(part, zip(nets, em.names(part))))
    first, good, wrong = np.arange(em.rows, dtype=np.int32), np.ones(len(start), bool), []
    begin = 0
    order = order[start]
    for k, n in zip(many.tolist(), size[many].tolist()):
        same = rows[begin:begin + n]
        begin += n
        if len(set(names[i] for i in same)) > 1:
            good[k] = False
            wrong += same
        else:
            order[k] = same[0]
            first[same] = same[0]
            out.repeated += n - 1
    file = os.path.basename(em.path)
    if out.repeated:
        out.first = first
        out.notes.append("%s: %s with the name of an earlier row, kept: they have the same IR-drop rows" % (
            file, _rows(out.repeated)))
    if wrong:
        out.left_out = len(wrong)
        out.notes.append("%s: %s left out of the join, because different names have the same key: %s" % (
            file, _rows(len(wrong)), some([names[i][1] for i in wrong], SHOWN)))
    return order[good], keys[good]


def _rows(n):
    return "%s row%s" % (format(n, ","), "" if n == 1 else "s")


def _ends(ird, rows, start, em_rows, group, out):
    """Positions of each group: the smallest and the largest in the order of (x, y), and whether there are others."""
    size = np.diff(start, append=len(rows))
    at = ((ird.data["x"].astype(np.int64) << 32) + (ird.data["y"].astype(np.int64) + 2 ** 31))[rows]
    low, high = np.minimum.reduceat(at, start), np.maximum.reduceat(at, start)
    points = 1 + (low != high).astype(np.uint8)
    others = np.logical_or.reduceat((at != np.repeat(low, size)) & (at != np.repeat(high, size)), start)
    points[others] = 3
    out.count[em_rows], out.points[em_rows] = size[group], points[group]
    for k, end in enumerate((low, high)):
        end = end[group]
        out.ends[2 * k][em_rows] = end >> 32
        out.ends[2 * k + 1][em_rows] = (end & 0xFFFFFFFF) - 2 ** 31


def _largest(ird, rows, start, em_rows, group, out):
    """Largest level and drop of each group, and the row that has it."""
    level = ird.data.get("level")
    if level is not None:
        level = level[rows]
        out.level[em_rows] = np.maximum.reduceat(level, start)[group]
    if out.drop is not None:
        value = ird.data["dV"][rows]
        out.drop[em_rows] = np.maximum.reduceat(value, start)[group]
    elif level is not None:
        value = level
    else:
        value = np.zeros(len(rows), np.uint8)
    most = np.repeat(np.maximum.reduceat(value, start), np.diff(start, append=len(rows)))
    first = np.minimum.reduceat(np.where(value == most, rows, np.int32(len(rows))), start)
    out.row[em_rows] = first[group]
