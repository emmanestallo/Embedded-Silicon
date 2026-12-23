"""
asciimap.py -- reader of the ASCII violation maps of an EM/IR run (no Qt); the only module that imports numpy.

A map is a header with the column titles, then `Processing net: <net>` lines, each followed by one row per resistor
(EM) or per resistor end (IR drop). The columns are the ones the RA Tcl command `asciicols` selected. TITLES says
which title stands for which column: the titles the engineer has reported are verified, the others are guesses from
the column names of the manual and are listed by unchecked_report(). Reference: PrimeSim EMIR Reference Manual
Y-2026.03, cited as EMIR.

    read(path, kind, progress, cancel)  -> Table; FlowError with file, line and what was expected; Cancelled.
                                        columns: only these of the STORED ones; keys: a key of the resistor name per row
    columns(path, kind)                 the columns of a file from its header alone
    Table: .kind .fields .nets .layers .notes .unknown .rows .bytes_per_row(), the numpy arrays in .data
           .row(i) .names(rows) .summary() .worst(n)
    name_keys, keys_of                  the 64-bit keys of names, for mapjoin.py
    unchecked_report()                  the titles and units that are not confirmed
    need_numpy()                        FlowError when numpy cannot be imported

Memory: only STORED columns, layer, net and the file offset of each row are kept, at most 59 bytes per row, and 8 more
with keys; row(i) reads its line from the file again and gives all fields. Only the columns that are kept are checked
for numbers.
Time O(file size). A chunk is converted in one go; when anything in it does not fit, the chunk is read again line by
line, so that the error names the line.
"""
import math
import os
import re
import sys
from collections import OrderedDict, namedtuple
from dataclasses import dataclass

from . import core
from .core import FlowError
from .results import DBU_PER_UM, EM, IRD

try:
    import numpy as np
    _NO_NUMPY = ""
except Exception as _e:                       # also a numpy that does not fit this Python or its libraries
    np = None
    _NO_NUMPY = "%s: %s" % (type(_e).__name__, _e)

__all__ = ["Title", "TITLES", "Field", "Table", "Summary", "Cancelled", "DBU_PER_UM", "read", "columns",
           "name_keys", "keys_of", "unchecked_report", "need_numpy", "np"]

COORD_MAX = 2 ** 31 - 1
CHUNK = 1 << 22                               # bytes read at a time
MAX_LINE = 1 << 20
MAX_HEADER = 200                              # lines
NET_LINE = "Processing net:"
LEVELS = 10                                   # EMIR p. 214-215

BOTH = (EM, IRD)
ENGINEER = "engineer's report, 2026-12-23"
_MANUAL = "EMIR p. 236-239"                   # names of the columns; not their titles in the file
_ANY = None                                   # unit not known: none or any is accepted


@dataclass(frozen=True)
class Title:
    name: str                                 # as printed, without the unit
    column: str                               # name in asciicols
    unit: str = ""                            # '' for a column without a unit, None when it is not known
    kinds: tuple = BOTH                       # tables the source speaks of
    below: str = ""                           # word of the title that stands on the next line
    verified: bool = True
    source: str = ENGINEER

    @property
    def text(self):
        return (self.name + " " + self.below).strip() + (" (%s)" % self.unit if self.unit else "")


def _guess(name, column, unit, kinds):
    return Title(name, column, unit, kinds, "", False, _MANUAL)


_E, _I = (EM,), (IRD,)
TITLES = (
    Title("Resistor", "resname"),
    Title("Layer", "layer"),
    Title("X", "x", "um"),                    # no unit in the header of the IR-drop table; um is the default of the
    Title("Y", "y", "um"),                    # RA Tcl command coordunitrpt (EMIR p. 246)
    Title("I,current", "current", "uA", _E),
    Title("I/Imax", "i_imax", "", _E),
    Title("I,threshold", "threshold", "uA", _E),
    Title("Violation", "level", "", _E, "Level"),
    Title("EM Length", "emlen", "um", _E),
    Title("Width", "width", "um", _E),
    Title("Length", "length", "um", _E),
    Title("Wire Length1", "emwirelen1", "um", _E),
    Title("Wire Length2", "emwirelen2", "um", _E),
    Title("Wire Width1", "emwirewidth1", "um", _E),
    Title("Wire Width2", "emwirewidth2", "um", _E),
    Title("Voltage", "volt", "V", _I),
    Title("Time", "time", "ns", _I),
    Title("IRDrop", "dV", "mV", _I),
    Title("Vmax", "vmax", "V", _I),
    Title("IRDrop", "dVperc", "%", _I),
    Title("Level", "level", "", _I),
    # ---- not confirmed: guessed titles, then the column names themselves
    _guess("X2", "x2", "um", BOTH),
    _guess("Y2", "y2", "um", BOTH),
    _guess("Area", "area", "um*um", _E),
    _guess("Time", "time", "ns", _E),
    _guess("J,current", "curdns", "uA/um", _E),
    _guess("J/Jmax", "j_jmax", "", _E),
) + tuple(_guess(name, name, unit, kinds) for name, unit, kinds in (
    ("resname", "", BOTH), ("current", "uA", _E), ("curdns", "uA/um", _E), ("j_jmax", "", _E), ("i_imax", "", _E),
    ("threshold", "uA", _E), ("emlen", "um", _E), ("eflow", _ANY, BOTH), ("area_new", "um*um", _E),
    ("emwirelen1", "um", _E), ("emwirelen2", "um", _E), ("emwirewidth1", "um", _E), ("emwirewidth2", "um", _E),
    ("netname", "", _E), ("pulse_width", _ANY, _E), ("signal_period", _ANY, _E), ("dratio", _ANY, _E),
    ("nvias", "", _E), ("apw", _ANY, _E), ("pass", _ANY, BOTH), ("nodename", "", _I), ("volt", "V", _I),
    ("dV", "mV", _I), ("dVperc", "%", _I), ("vmin", "V", _I), ("vavg", "V", _I), ("dVavg", "mV", _I),
    ("time_vmax", "ns", _I), ("time_vmin", "ns", _I), ("reff", _ANY, _I)))

SPELLINGS = {"um*um": ("um*um", "um^2", "um2", "um**2")}                # all guesses; the other units as they are
COORDS = ("x", "y", "x2", "y2")
COORDS_XY = (("x", "x2"), ("y", "y2"))
FLOATS = ("width", "length", "area", "current", "threshold", "i_imax", "time", "volt", "dV", "vmax", "dVperc")
STORED = COORDS + FLOATS + ("level", "layer")
NEEDED = ("layer", "x", "y", "level")
NAME = "resname"                              # the column of the resistor name; its key is the column 'key' of a table
TIME_UNIT = "ns"
_KIND_NAMES = {EM: "EM", IRD: "IR-drop"}
RANKED = {EM: "i_imax", IRD: "dV"}            # the column worst() sorts by

_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
_UNIT = re.compile(r"\(([^()\s]*)\)")
_WITH_UNIT = re.compile(r"(.*?)\s*\(([^()\s]*)\)")
_NET = NET_LINE.encode()
_BASES = {}                                   # title in lower case -> its entries
_KINDS = {}                                   # column -> kinds of tables that can hold it
for _t in TITLES:
    _BASES.setdefault(_t.name.lower(), []).append(_t)
    _KINDS.setdefault(_t.column, set()).update(_t.kinds)
del _t


class Cancelled(FlowError):
    """The reading was cancelled; there is no table."""


Field = namedtuple("Field", "column title unit verified known")
Field.__doc__ = """A column of a file: canonical name, title as printed, unit ('' none, None not known), whether title
and unit are confirmed for this kind of table, whether the title is known at all (if not, column is the title)."""

Summary = namedtuple("Summary", "rows nets layers levels box ranked largest violations")
Summary.__doc__ = """rows; nets, layers: name -> rows; levels: 1 ... 10 -> rows; box: (x1, y1, x2, y2) of the centre
lines in database units, None without rows; ranked: the column of the largest value, None when the file does not
hold it; largest: that value, None without rows; violations: rows with i_imax >= 1, None for an IR-drop table.
Values are float32: a text with up to 7 significant digits compares exactly with 1."""


def need_numpy():
    if np is None:
        raise FlowError("the results need numpy, which cannot be imported in Python %d.%d.%d (%s). Run setup_emirpy.sh "
                        "again; all other parts of EMIRTool work without it" % (sys.version_info[:3] + (_NO_NUMPY,)))


def unchecked_report():
    """Text lines for --unchecked."""
    left = [t for t in TITLES if not t.verified]
    out = ["Unchecked: %d of %d column titles of the ASCII violation maps (EMIR Y-2026.03 for the column names)."
           % (len(left), len(TITLES)), "Titles and units (a title that is not known stays an extra column):"]
    out += ["  %-24s column %s of %s%s [%s]" % (
        t.text, t.column, " and ".join(t.kinds), ", unit not known" if t.unit is None else "", t.source) for t in left]
    return out + ["  unit of X and Y in the IR-drop table: not in the header, um assumed [EMIR p. 246]"]


def _text(data):
    return data.decode("utf-8", "backslashreplace")


def _error(path, line, text):
    return FlowError("%s, line %d: %s" % (path, line, text))


# ======================================================================== header
def _entries(text):
    """(entries, unit) of one title: entries of one column, none for an unknown title; unit: the one in the title, None
    without. FlowError for a known title with another unit."""
    m = _WITH_UNIT.fullmatch(text)
    name, unit = m.groups() if m else (text, None)
    known = _BASES.get(" ".join(name.split()).lower(), [])
    if unit is not None:
        fit = [t for t in known if t.unit is None or unit in SPELLINGS.get(t.unit, (t.unit,))]
        if known and not fit:
            raise FlowError("the unit of the title '%s' is (%s), expected %s" % (
                name, unit, " or ".join(sorted(set("(%s)" % t.unit if t.unit else "none" for t in known)))))
        known = fit
    return (known if len(set(t.column for t in known)) == 1 else []), unit


def _greedy(tokens, below):
    """Titles in a list of words, the longest first; a word that begins no known title is a title of its own."""
    out, i = [], 0
    while i < len(tokens):
        for n in (3, 2, 1):
            text = " ".join(tokens[i:i + n])
            if n == 1 or (i + n <= len(tokens) and _known(text, below)):
                out.append(text)
                i += n
                break
    return out


def _known(text, below):
    entries = _entries(text)[0]
    return bool(entries) and (not entries[0].below or entries[0].below in below)


def _splits(line, below):
    """The ways to split a title line, the likely one first: at two or more blanks (a part that is not known, but
    consists of known titles, is split further), then word by word."""
    parts = []
    for part in re.split(r"\s{2,}|\t", line.strip()):
        words = _greedy(part.split(), below)
        parts += words if not _known(part, below) and all(_known(w, below) for w in words) else [part]
    return parts, _greedy(line.split(), below)


def _match_units(expected, units):
    """Compare the units below the titles with the columns that have none in the title, in order. expected: (title,
    unit or None, needed). Returns for each column whether it has a unit; FlowError names the first one that differs.
    A column that is not confirmed may lack its unit."""
    failed, memo = [], {}

    def fits(k, j):
        unit = expected[k][1]
        return unit is None or units[j] in SPELLINGS.get(unit, (unit,)) and unit != ""

    def solve(k, j):
        if (k, j) not in memo:
            memo[k, j] = answer(k, j)
        return memo[k, j]

    def answer(k, j):
        if k == len(expected):
            if j < len(units):
                failed.append((j, False, -k, "the unit (%s) belongs to no column" % units[j]))
            return [] if j == len(units) else None
        title, unit, needed = expected[k]
        if j < len(units) and fits(k, j):
            rest = solve(k + 1, j + 1)
            if rest is not None:
                return [True] + rest
        if unit and (j == len(units) or not fits(k, j)):
            failed.append((j, needed, -k, "the unit of the title '%s' is %s, expected (%s)" % (
                title, "(%s)" % units[j] if j < len(units) else "missing", unit)))
        rest = None if needed and unit else solve(k + 1, j)
        return None if rest is None else [False] + rest

    found = solve(0, 0)
    if found is None:
        raise FlowError(max(failed)[-1])
    return found


def _is_titles(line):
    try:
        return sum(1 for t in _splits(line, [x.below for x in TITLES])[0] if _entries(t)[0]) >= 2
    except FlowError:                                 # a known title with another unit
        return True


def _is_row(line):
    return any(_NUMBER.fullmatch(re.sub("%s$" % TIME_UNIT, "", w)) for w in line.split())


class _Header(object):
    """fields, kind, notes and unknown titles from the header lines [(number, text)] and the first row (number, text)
    or None."""

    def __init__(self, path, lines, first, kind):
        at = next((k for k, (_, text) in enumerate(lines) if _is_titles(text)), None)
        if at is None:
            raise FlowError("%s: no line with column titles before line %s; expected titles as Resistor, Layer, X, Y"
                            % (path, first[0] if first else "1 of a table (no rows either)"))
        self.notes = ["line %d stands above the titles and is not used: %s" % (n, t.strip()[:80])
                      for n, t in lines[:at]]
        self.line, titles = lines[at]
        below = [w for _, t in lines[at + 1:] for w in t.split()]
        units = [_UNIT.fullmatch(w).group(1) for w in below if _UNIT.fullmatch(w)]
        words = [w for w in below if not _UNIT.fullmatch(w)]
        try:
            ways = _splits(titles, words)
        except FlowError as e:
            raise _error(path, self.line, str(e))
        count = len(first[1].split()) if first else len(ways[0])
        names = next((w for w in ways if len(w) == count), None)
        if names is None:
            raise _error(path, first[0], "the row has %d fields, expected %d, one for each title of line %d: %s" % (
                count, len(ways[0]), self.line, ", ".join(ways[0])))
        self._fields(path, names, words, units, lines[at + 1][0] if len(lines) > at + 1 else self.line, kind)

    def _fields(self, path, names, words, units, units_line, kind):
        found = []                                    # (title, entries, unit in the title)
        for name in names:
            entries, unit = _entries(name)
            if entries and entries[0].below:
                if entries[0].below in words:
                    words.remove(entries[0].below)
                    name += " " + entries[0].below
                else:
                    entries = []
            found.append((name, entries, unit))
        only = set()                                  # kinds named by columns that one kind alone has
        for _, entries, _ in found:
            if entries and len(_KINDS[entries[0].column]) == 1:
                only |= _KINDS[entries[0].column]
        if len(only) == 2 or (kind and only and kind not in only):
            raise _error(path, self.line, "the titles are those of an %s table, expected %s" % (
                " and an ".join(_KIND_NAMES[k] for k in sorted(only)),
                "an %s table, as the name of the file says" % _KIND_NAMES[kind] if kind else "one kind of table"))
        self.kind = kind or (only.pop() if only else EM)
        chosen, seen = [], set()
        for name, entries, unit in found:
            t = next((t for t in entries if self.kind in t.kinds and t.verified),
                     next((t for t in entries if self.kind in t.kinds), entries[0] if entries else None))
            if t is not None and t.column in seen:
                self.notes.append("the title '%s' stands for the column %s a second time: extra column"
                                  % (name, t.column))
                t = None
            column = t.column if t else name
            for k in range(2, len(names) + 2):
                if column not in seen:
                    break
                column = "%s #%d" % (name, k)
            seen.add(column)
            chosen.append((name, t, unit, column, bool(t and t.verified and self.kind in t.kinds)))
        open_ = [k for k, c in enumerate(chosen) if c[2] is None]
        stated = dict((k, True) for k, c in enumerate(chosen) if c[2] is not None)
        if units:
            try:
                stated.update(zip(open_, _match_units(
                    [(chosen[k][0], chosen[k][1].unit if chosen[k][1] else None, chosen[k][4]) for k in open_], units)))
            except FlowError as e:
                raise _error(path, units_line, str(e))
        self.fields = [Field(column, name, t.unit if t else None, good, t is not None)
                       for name, t, unit, column, good in chosen]
        self.unknown = [f.title for f in self.fields if not f.known] + words
        self.notes += ["unknown title '%s': kept as an extra column" % f.title for f in self.fields if not f.known]
        self.notes += ["the word '%s' below the titles belongs to no known title" % w for w in words]
        self.notes += ["the title '%s' is read as the column %s, which is not confirmed" % (f.title, f.column)
                       for f in self.fields if f.known and not f.verified]
        for k, f in enumerate(self.fields):
            if f.unit and not stated.get(k):
                self.notes.append("unit not stated in the header: %s, taken as %s" % (f.title, f.unit))
        missing = [c for c in NEEDED if c not in seen]
        if missing:
            many = len(missing) > 1
            raise _error(path, self.line, "no title for the column%s %s: add %s to `asciicols %s` in the RA Tcl file"
                         % ("s" if many else "", ", ".join(missing), "them" if many else "it", self.kind))


def _net_name(line):
    """The net of a `Processing net:` line (bytes), None for another line."""
    line = line.strip()
    return _text(line[len(_NET):].strip()) if line.startswith(_NET) else None


def _read_header(fh, path, kind):
    """(_Header, number and offset of the first line behind the header)."""
    lines, number, offset, body, titles = [], 0, 0, None, False
    while True:
        raw = fh.readline(MAX_LINE + 1)
        if not raw:
            break
        number += 1
        if len(raw) > MAX_LINE:
            raise _error(path, number, "the line is longer than %d bytes: not a violation map" % MAX_LINE)
        text = _text(raw)
        if _net_name(raw) is not None:
            body = body or (number, offset)
        elif raw.split():
            if body or (titles and _is_row(text)):
                return _Header(path, lines, (number, text), kind), body or (number, offset)
            lines.append((number, text))
            titles = titles or _is_titles(text)
            if len(lines) > MAX_HEADER:
                raise _error(path, number, "no '%s' line and no row in the first %d lines" % (NET_LINE, MAX_HEADER))
        offset += len(raw)
    if not lines and not body:
        raise FlowError("%s: the file holds no text (%d bytes), expected column titles" % (path, offset))
    return _Header(path, lines, None, kind), body or (number + 1, offset)


def columns(path, kind=""):
    """Canonical names of the columns of a file, in its order. Reads the header only; FlowError as read()."""
    path = os.path.abspath(path)
    try:
        with open(path, "rb") as fh:
            _refuse_gzip(fh, path)
            return [f.column for f in _read_header(fh, path, kind)[0].fields]
    except OSError as e:
        raise FlowError("%s cannot be read: %s" % (path, e.strerror or e))


def _refuse_gzip(fh, path):
    if fh.read(2) == core.GZIP_MAGIC:
        raise FlowError("%s is compressed (gzip): unpack it first" % path)
    fh.seek(0)


# ======================================================================== keys of names
_MIX = (0x9E3779B97F4A7C15, 0xBF58476D1CE4E5B9, 0x94D049BB133111EB)       # odd: each step maps 64 bits one to one


def name_keys(buf, starts, lengths):
    """uint64 key of each name buf[start:start + length] (bytes; arrays of int64). A key depends on the bytes of the
    name and its length alone, the same on every machine: the name is taken as little-endian 64-bit words, filled up
    with zeros, each mixed into the key. Different names of up to 8 bytes and equal length have different keys; for
    others an equal key is a matter of chance, 1 in 2**64 per pair. O(bytes of the names), no loop over names."""
    words = np.ndarray((len(buf) + 1,), "<u8", bytes(buf) + bytes(8), strides=(1,))           # the word at each byte
    masks = np.array([(1 << 8 * k) - 1 for k in range(9)], np.uint64)
    m0, m1, m2 = (np.array([m], np.uint64) for m in _MIX)                 # arrays: their overflow is silent
    starts, lengths = np.asarray(starts, np.int64), np.asarray(lengths, np.int64)
    keys = lengths.astype(np.uint64) * m0
    for k in range(0, int(lengths.max()) if len(lengths) else 0, 8):
        live = np.flatnonzero(lengths > k)
        v = (words[starts[live] + k] & masks[np.minimum(lengths[live] - k, 8)]) ^ keys[live]
        v *= m0
        v ^= v >> np.uint64(32)
        v *= m1
        v ^= v >> np.uint64(29)
        keys[live] = v
    keys ^= keys >> np.uint64(30)
    keys *= m1
    keys ^= keys >> np.uint64(27)
    keys *= m2
    keys ^= keys >> np.uint64(31)
    return keys


def keys_of(names):
    """name_keys() of a list of names (bytes)."""
    lengths = np.fromiter(map(len, names), np.int64, len(names))
    return name_keys(b"".join(names), np.cumsum(lengths) - lengths, lengths)


# ======================================================================== rows
def _dtype(column):
    return {"level": np.uint8, "layer": np.uint16, "net": np.int32, "offset": np.int64, "key": np.uint64}.get(
        column, np.int32 if column in COORDS else np.float32)


class _Store(object):
    """Growing arrays, one per column; at the end they are cut to length in place."""

    def __init__(self, columns):
        self.data = OrderedDict((c, np.empty(0, _dtype(c))) for c in columns)
        self.rows = self.room = 0

    def _resize(self, room):
        for a in self.data.values():
            a.resize(room, refcheck=False)            # realloc; nothing else refers to these arrays
        self.room = room

    def add(self, part, share):
        """part: {column: array}; share: read part of the file (0 ... 1), for the estimate of the final size."""
        n = self.rows + len(part["offset"])
        if n > self.room:
            self._resize(max(n, int(min(n / share, n * 64.0) * 1.03) + 16))
        for c, a in self.data.items():
            a[self.rows:n] = part[c]
        self.rows = n

    def close(self):
        self._resize(self.rows)
        return self.data


def _floats(tokens):
    """float64 array of a list of texts, None when one is not a finite number."""
    try:
        v = np.fromiter(map(float, tokens), np.float64, len(tokens))
    except ValueError:
        return None
    return None if b"_" in b"".join(tokens) or not np.isfinite(v).all() else v       # float() takes 1_0


def _times(tokens):
    """As _floats, for texts that all end with the unit or all do not."""
    unit = TIME_UNIT.encode()
    if tokens[0].endswith(unit):
        cut = [t[:-len(unit)] for t in tokens if t.endswith(unit)]
        return _floats(cut) if len(cut) == len(tokens) else None
    return _floats(tokens)


_LEVEL = dict((str(k).encode(), k) for k in range(1, LEVELS + 1))
_SINGLE = 3.4028235e38                                # largest float32


class _Rows(object):
    """Converts chunks of whole lines; keeps the lists of nets and layers, the current net and the line number."""

    def __init__(self, path, fields, line, keep=None, keys=False):
        """keep: the columns to keep, None for all; keys: make the column 'key', when the file has the names."""
        self.path, self.fields, self.line = path, fields, line
        self.at = OrderedDict((f.column, k) for k, f in enumerate(fields) if f.known and f.column in STORED
                              and (keep is None or f.column in keep))
        self.name = next((k for k, f in enumerate(fields) if f.known and f.column == NAME), None) if keys else None
        self.nets, self.layers, self.net, self.early = OrderedDict(), OrderedDict(), None, 0

    def _net(self, name):
        self.net = self.nets.setdefault(name, len(self.nets))

    def _nameless(self, rows):
        """Rows before the first net line."""
        self.early += rows
        return self.nets.setdefault("", len(self.nets))

    def convert(self, buf, offset):
        """{column: array} of the rows in buf, which begins at a file offset and ends with a line end."""
        part = self._fast(buf, offset) or self._slow(buf, offset)
        self.line += buf.count(b"\n")
        return part

    def _fast(self, buf, offset):
        """One split of the whole chunk; None when a line has another number of fields or a text does not convert."""
        found, p = [], buf.find(_NET)
        if p >= 0:
            work = bytearray(buf)
            while p >= 0:
                start, end = buf.rfind(b"\n", 0, p) + 1, buf.find(b"\n", p)
                if not buf[start:p].strip():
                    found.append((start, _net_name(buf[p:end])))
                    work[start:end] = b" " * (end - start)
                p = buf.find(_NET, end)
            work = bytes(work)
        else:
            work = buf
        codes = np.frombuffer(work, np.uint8)
        blank = codes <= 32
        first = np.flatnonzero(blank[:-1] & ~blank[1:]) + 1               # first character of each field
        if not blank[0]:
            first = np.concatenate(([0], first))
        ends = np.flatnonzero(codes == 10)
        count = np.diff(np.searchsorted(first, ends), prepend=0)          # fields of each line
        n = len(self.fields)
        if not ((count == n) | (count == 0)).all():
            return None
        tokens = work.split()
        if len(tokens) != len(first):                                     # a control character
            return None
        lines = np.flatnonzero(count)
        starts = np.concatenate(([0], ends[:-1] + 1))[lines]
        part = {"offset": starts + offset}
        if tokens:
            for c, k in self.at.items():
                part[c] = self._column(c, tokens[k::n])
                if part[c] is None:
                    return None
        else:
            part.update((c, np.empty(0, _dtype(c))) for c in self.at)
        if self.name is not None:
            part["key"] = name_keys(work, first[self.name::n],
                                    np.fromiter(map(len, tokens[self.name::n]), np.int64, len(lines)))
        # from here on nothing fails: the lists change
        early = len(lines) if not found else int(np.searchsorted(starts, found[0][0]))
        ids = [self.net if self.net is not None else self._nameless(early) if early else 0]
        for _, name in found:
            self._net(name)
            ids.append(self.net)
        part["net"] = np.array(ids, np.int32)[np.searchsorted([s for s, _ in found], starts, "right")]
        return part

    def _column(self, c, tokens):
        if c == "layer":
            for name in OrderedDict.fromkeys(tokens):
                self._layer(name)
            return np.fromiter(map(self.layers.__getitem__, tokens), np.uint16, len(tokens))
        if c == "level":
            if not all(t in _LEVEL for t in set(tokens)):
                return None
            return np.fromiter(map(_LEVEL.__getitem__, tokens), np.uint8, len(tokens))
        v = _times(tokens) if c == "time" else _floats(tokens)
        if v is None:
            return None
        if c in COORDS:
            v = np.rint(v * DBU_PER_UM)
            return None if (np.abs(v) > COORD_MAX).any() else v.astype(np.int32)
        return None if (np.abs(v) > _SINGLE).any() else v.astype(np.float32)

    def _layer(self, name):
        if name not in self.layers:
            if len(self.layers) > 65535:
                raise FlowError("%s: more than 65536 layer names: the column of the layer is not the one of the titles"
                                % self.path)
            self.layers[name] = len(self.layers)
        return self.layers[name]

    def _slow(self, buf, offset):
        """The same line by line; FlowError for the first line that does not fit."""
        part, line, names = OrderedDict((c, []) for c in ("offset", "net") + tuple(self.at)), self.line, []
        for raw in buf.split(b"\n")[:-1]:
            name, texts = _net_name(raw), raw.split()
            if name is not None:
                self._net(name)
            elif texts:
                if len(texts) != len(self.fields):
                    raise _error(self.path, line, "%d fields, expected %d (%s)" % (
                        len(texts), len(self.fields), " ".join(f.column for f in self.fields)))
                part["offset"].append(offset)
                part["net"].append(self.net if self.net is not None else self._nameless(1))
                for c, k in self.at.items():
                    part[c].append(self._layer(texts[k]) if c == "layer" else self._value(line, c, _text(texts[k])))
                if self.name is not None:
                    names.append(texts[self.name])
            offset += len(raw) + 1
            line += 1
        part = dict((c, np.array(v, _dtype(c))) for c, v in part.items())
        if self.name is not None:
            part["key"] = keys_of(names)
        return part

    def _value(self, line, c, text):
        def bad(expected):
            return _error(self.path, line, "column %s holds '%s', expected %s" % (c, text[:80], expected))
        number = text
        if c == "time":
            m = re.fullmatch(r"(.*?[0-9.])([A-Za-z]+)", text)
            if m:
                number, unit = m.groups()
                if _NUMBER.fullmatch(number) and unit != TIME_UNIT:
                    raise bad("the unit %s" % TIME_UNIT)
        value = float(number) if _NUMBER.fullmatch(number) else math.nan
        if not math.isfinite(value):
            raise bad("a number")
        if c == "level":
            if value != int(value) or not 1 <= value <= LEVELS:
                raise bad("a violation level from 1 to %d" % LEVELS)
            return int(value)
        if c in COORDS:
            value = float(np.rint(value * DBU_PER_UM))
            if abs(value) > COORD_MAX:
                raise bad("a coordinate up to %.4f um" % (COORD_MAX / DBU_PER_UM))
            return int(value)
        if abs(value) > _SINGLE:
            raise bad("a number up to 3.4e38")
        return value


def read(path, kind="", progress=None, cancel=None, chunk=CHUNK, columns=None, keys=False):
    """Read a violation map. kind: 'em' or 'ird' as the name of the file says (results.find), '' to take it from the
    titles. progress(done, total): called after each chunk, in bytes. cancel: an object with is_set(), as
    threading.Event, looked at before each chunk; Cancelled is raised. chunk: bytes per chunk. columns: the STORED
    columns to keep, None for all; 'net' and 'offset' are always there, a column that is not in the file never is, and
    summary() needs layer and level. keys: add the column 'key', the key of the resistor name; a file without the names
    gets a note instead."""
    need_numpy()
    path = os.path.abspath(path)
    try:
        before = core.signature(path)
        if before is None:
            raise FlowError("%s does not exist" % path)
        with open(path, "rb") as fh:
            _refuse_gzip(fh, path)
            header, (line, offset) = _read_header(fh, path, kind)
            fh.seek(offset)
            rows = _Rows(path, header.fields, line, columns, keys)
            store = _Store(list(rows.at) + ["net", "offset"] + (["key"] if rows.name is not None else []))
            try:
                _read_rows(fh, rows, store, offset, before[1], progress, cancel, chunk)
            except Cancelled:
                raise
            except FlowError:
                _check_unchanged(path, before)        # a line cut in two by a run that still writes
                raise
        _check_unchanged(path, before)
    except OSError as e:
        raise FlowError("%s cannot be read: %s" % (path, e.strerror or e))
    notes = list(header.notes)
    if rows.early:
        notes.append("%d row%s before the first '%s' line: kept with an empty net name" % (
            rows.early, "" if rows.early == 1 else "s", NET_LINE))
    if keys and rows.name is None:
        notes.append("no title for the column %s: the rows cannot be joined with those of another table" % NAME)
    if not store.rows:
        notes.append("the file holds no rows")
    return Table(path, header, list(rows.nets), [_text(n) for n in rows.layers], store.close(), notes, before)


def _check_unchanged(path, before):
    if core.signature(path) != before:
        raise FlowError("%s changed while it was read: wait for the end of the run" % path)


def _read_rows(fh, rows, store, offset, size, progress, cancel, chunk):
    """size: that of the file at the start; what a run appends meanwhile is not read."""
    begin, left, rest = offset, size - offset, b""    # offset: that of rest
    while True:
        if cancel is not None and cancel.is_set():
            raise Cancelled("%s: reading cancelled" % rows.path)
        data = fh.read(max(0, min(chunk, left)))
        left -= len(data)
        cut = data.rfind(b"\n") + 1
        if data and not cut:
            rest += data
            if len(rest) > MAX_LINE:
                raise _error(rows.path, rows.line, "the line is longer than %d bytes" % MAX_LINE)
            continue
        buf, rest = rest + (data[:cut] if data else b"\n"), data[cut:]
        part = rows.convert(buf, offset)
        offset += len(buf)
        store.add(part, max(1e-9, min(1.0, (offset - begin) / max(1, size - begin))))
        if progress is not None:
            progress(min(offset, size), size)
        if not data:
            return


class Table(object):
    """A violation map. fields: list of Field in file order; data: {column: array}, for the STORED columns of the file
    that were kept, 'net' (index into nets), 'offset' and, if asked for, 'key'; 'layer' is an index into layers.
    Coordinates are integers in database units (DBU_PER_UM), the other values float32 in the unit of their field. notes:
    what the engineer should know; unknown: titles that are not in TITLES."""

    def __init__(self, path, header, nets, layers, data, notes, signature):
        self.path, self.kind, self.fields, self.unknown = path, header.kind, header.fields, header.unknown
        self.nets, self.layers, self.data, self.notes = nets, layers, data, notes
        self.rows, self._signature = len(data["offset"]), signature

    def bytes_per_row(self):
        return sum(a.itemsize for a in self.data.values())

    def row(self, i):
        """All fields of row i as {column: text}, read from the file again; FlowError when the file has changed."""
        return OrderedDict((f.column, _text(t)) for f, t in zip(self.fields, self._texts([i])[0]))

    def names(self, rows):
        """The resistor names of some rows, read from the file again, in one pass when the rows are in order; FlowError
        as row()."""
        at = [f.column for f in self.fields].index(NAME)
        return [_text(texts[at]) for texts in self._texts(rows)]

    def _texts(self, rows):
        """The fields of some rows as bytes."""
        for i in rows:
            if not 0 <= i < self.rows:
                raise IndexError("row %d of %d" % (i, self.rows))
        out = []
        try:
            same = core.signature(self.path) == self._signature
            if same:
                with open(self.path, "rb") as fh:
                    for i in rows:
                        fh.seek(int(self.data["offset"][i]))
                        out.append(fh.readline(MAX_LINE).split())
        except OSError as e:
            raise FlowError("%s cannot be read: %s" % (self.path, e.strerror or e))
        if not same:
            raise FlowError("%s changed after it was read: load it again" % self.path)
        return out

    def _ranked(self):
        """Values worst() sorts by, None when the file does not hold the column."""
        return self.data.get(RANKED[self.kind])

    def summary(self):
        def counts(column, names):
            return OrderedDict(zip(names, np.bincount(self.data[column], minlength=len(names)).tolist()))
        d, v, box = self.data, self._ranked(), None
        if self.rows:
            ends = [[(int(d[c].min()), int(d[c].max())) for c in names if c in d] for names in COORDS_XY]
            box = tuple(min(low for low, _ in e) for e in ends) + tuple(max(high for _, high in e) for e in ends)
        levels = np.bincount(d["level"], minlength=LEVELS + 1).tolist()
        ranked = largest = violations = None
        if v is not None:
            ranked, largest = RANKED[self.kind], float(v.max()) if self.rows else None
            violations = int(np.count_nonzero(v >= 1)) if self.kind == EM else None
        return Summary(self.rows, counts("net", self.nets), counts("layer", self.layers),
                       OrderedDict((k, levels[k]) for k in range(1, LEVELS + 1)), box, ranked, largest, violations)

    def worst(self, n):
        """Indices of the n rows with the largest value (i_imax or dV), the largest first; equal values in row order.
        O(rows + k log k), k: rows not below the n-th value."""
        v = self._ranked()
        if v is None:
            raise FlowError("%s has no column %s: add it to `asciicols %s` in the RA Tcl file" % (
                self.path, RANKED[self.kind], self.kind))
        n = max(0, min(int(n), self.rows))
        if not n:
            return np.empty(0, np.int64)
        limit = np.partition(v, self.rows - n)[self.rows - n]
        index = np.flatnonzero(v >= limit)
        return index[np.argsort(-v[index], kind="stable")][:n]
