"""
wavefile.py -- reader of the text waveform file (.out) of a transient and the arithmetic on its signals (no Qt).

THE LAYOUT IS NOT CONFIRMED. The manuals of PrimeSim XA name the file "an ASCII waveform file" and say nothing about its
layout. What is read here is the public `out` format of earlier fast-SPICE tools as it is remembered:

    ;! output_format 5.3              a line that begins with ';' is a comment
    .time_resolution 0.001            a keyword and one number
    .voltage_resolution 0.000001
    .current_resolution 0.000001
    .index v(a) 1 v                   a signal: name, index, kind (v or i)
    .index i(vvdd) 2 i
    0                                 one number: a time, in units of the time resolution
    1 900000                          two numbers: index and value of a signal that changed, value in units of the
    2 -1250                           resolution of its kind

A file of another layout must not give a wrong curve. So the grammar is strict: whatever does not fit ends the reading
with file, line and reason, and nothing is shown. Units are never assumed: times and values are given in the units of
the file, waves.py compares them with the run.

    header(path)                               -> Header: constants, signals, notes; stops at the first time
    read(path, indices, progress, cancel)      -> Waves: .header .curves {index: Curve} .first .last .times .entries
                                               .partial .grew
    Curve(t, v)                                .value(x) .stats(a, b) .peak(a, b) .columns(a, b, n) .points(a, b, limit)
    unchecked_report()                         what is not known about the file

A curve is the straight lines between the entries of its signal. Before its first entry a signal has no value; behind its
last one it keeps the value up to the last time of the file. Over a line of length h from a to b
    integral of x     h (a + b) / 2
    integral of x^2   h (a^2 + a b + b^2) / 3
and with T the time between the cursors: average = integral of x / T, RMS = sqrt(integral of x^2 / T). Both are exact
and weighted by time; the points of a transient are not equally spaced, so a mean of the points would be wrong.

Time O(size of the file); memory: 16 bytes per point of the signals that are asked for, nothing for the others.
One of the two modules that import numpy, here with the first read(): the window opens and header() works without it.
"""
import gzip
import math
import os
import re
import sys
import zlib
from collections import OrderedDict, namedtuple
from dataclasses import dataclass, field

from . import core
from .core import FlowError

np = None                                     # numpy, after need_numpy()

__all__ = ["Signal", "Header", "Waves", "Curve", "Stats", "Cancelled", "header", "read", "unchecked_report",
           "need_numpy", "np"]

COMMENT = ";"
TIME = ".time_resolution"
VALUE = OrderedDict((("v", ".voltage_resolution"), ("i", ".current_resolution")))         # kind letter -> keyword
INDEX = ".index"
KINDS = {"v": "voltage", "i": "current"}

CHUNK = 1 << 21                               # bytes parsed at a time: about 0.05 s, the wait for a cancel
MAX_LINE = 1 << 16
BLOCK = 1024                                  # points per block of the sums, minima and maxima of a curve
_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
_WHOLE = re.compile(r"[0-9]+")
_KEYWORD = re.compile(r"\.[A-Za-z_][A-Za-z0-9_]*")
_COMMENTS = re.compile(rb"^[ \t]*;[^\n]*", re.M)

Signal = namedtuple("Signal", "name index kind")          # kind: v | i
Stats = namedtuple("Stats", "low high average rms")


class Cancelled(FlowError):
    """The reading was cancelled; there is no result."""


def need_numpy():
    """Import numpy; FlowError when that is not possible."""
    global np
    if np is None:
        try:
            import numpy
        except Exception as e:                # also a numpy that does not fit this Python or its libraries
            raise FlowError("the waveforms need numpy, which cannot be imported in Python %d.%d.%d (%s: %s). Run "
                            "setup_emirpy.sh again; all other parts of EMIRTool work without it" % (
                                sys.version_info[:3] + (type(e).__name__, e)))
        np = numpy


def unchecked_report():
    """Text lines for --unchecked."""
    return ["Unchecked: the layout of the text waveform file (.out). The manuals name the file, not what is in it:",
            "  %-30s comment line" % COMMENT] + ["  %-30s %s" % row for row in (
                (TIME + " <number>", "unit of the times; which unit of time it stands for is not known"),
                (VALUE["v"] + " <number>", "unit of the voltages; V, mV or uV is not known"),
                (VALUE["i"] + " <number>", "unit of the currents; A, mA or uA is not known"),
                (INDEX + " <name> <index> v|i", "one line per signal"),
                ("<number>", "a time, larger than the one before"),
                ("<index> <value>", "an entry of a signal that changed at this time"))] + [
        "  between two entries of a signal: straight line assumed (not known: whether the value holds until the next one)",
        "  not known: further keywords, the name of the file, the names of the parts of a split file"]


@dataclass
class Header:
    path: str
    signals: list = field(default_factory=list)       # Signal, in the order of the file
    constants: dict = field(default_factory=OrderedDict)      # keyword -> number as printed
    unknown: list = field(default_factory=list)       # keywords with one number that have no meaning here
    comments: int = 0
    lines: int = 0                                    # number of lines above the first time
    timed: bool = False                               # there is a time

    def resolution(self, kind):
        """What a value of this kind ('t', 'v' or 'i') is multiplied by."""
        return float(self.constants[TIME if kind == "t" else VALUE[kind]])

    def count(self, kind):
        return sum(1 for s in self.signals if s.kind == kind)


@dataclass
class Waves:
    """What a file holds; times in units of the file: number x time resolution."""
    header: Header
    curves: dict = field(default_factory=dict)        # index -> Curve, None for a signal without an entry
    first: float = 0.0
    last: float = 0.0
    times: int = 0
    entries: int = 0                                  # of all signals
    partial: bool = False                             # the last line had no end and was not used
    grew: bool = False                                # the file changed while it was read


def _error(path, line, text):
    return FlowError("%s, line %d: %s" % (path, line, text))


def _shown(raw):
    """A line for a message: short, without control characters."""
    text = "".join(c if c.isprintable() else "?" for c in raw[:200].decode("utf-8", "replace").strip())
    return repr(text[:60] + ("..." if len(text) > 60 else ""))


class _File(object):
    """The bytes of a file, unpacked when it is gzip (any name), and the share of it that was read."""

    def __init__(self, path):
        self.path = path
        try:
            self.raw = open(path, "rb")
            self.before = core.signature(path)
            packed = self.raw.read(2) == core.GZIP_MAGIC
            self.raw.seek(0)
        except OSError as e:
            raise FlowError("%s cannot be read: %s" % (path, e.strerror or e))
        self.fh = gzip.GzipFile(fileobj=self.raw) if packed else self.raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.raw.close()

    def get(self, method, size):
        try:
            return method(size)
        except EOFError:
            raise FlowError("%s: the packed data (gzip) ends too early: the file is not complete" % self.path)
        except (OSError, zlib.error) as e:
            raise FlowError("%s cannot be read: %s" % (self.path, e))

    def line(self):
        return self.get(self.fh.readline, MAX_LINE + 1)

    def read(self, size):
        return self.get(self.fh.read, size)


# ======================================================================== header
def _header(fh):
    """(Header, the first time line as bytes; b'' when there is none, whether the last line had no end)."""
    head, path, indices, last = Header(fh.path), fh.path, {}, b""
    while True:
        raw = fh.line()
        if not raw:
            break
        n = head.lines + 1
        if len(raw) > MAX_LINE:
            raise _error(path, n, "the line is longer than %d bytes: this is no text waveform file" % MAX_LINE)
        if not raw.endswith(b"\n"):
            last = raw
            break
        words = raw.decode("utf-8", "backslashreplace").split()
        if not words:
            pass
        elif words[0].startswith(COMMENT):
            head.comments += 1
        elif words[0] == INDEX:
            if len(words) != 4 or not _WHOLE.fullmatch(words[2]) or words[3] not in VALUE:
                raise _error(path, n, "expected `%s <name> <index> v|i`, found %s" % (INDEX, _shown(raw)))
            index = int(words[2])
            if index in indices:
                raise _error(path, n, "the index %d is declared a second time, before in line %d" % (
                    index, indices[index]))
            indices[index] = n
            head.signals.append(Signal(words[1], index, words[3]))
        elif words[0].startswith("."):
            if len(words) != 2 or not _KEYWORD.fullmatch(words[0]) or not _NUMBER.fullmatch(words[1]):
                raise _error(path, n, "a keyword line that is not known: %s" % _shown(raw))
            if words[0] in head.constants:
                raise _error(path, n, "%s stands there a second time" % words[0])
            known = words[0] == TIME or words[0] in VALUE.values()
            if known and not 0 < float(words[1]) < math.inf:
                raise _error(path, n, "%s must be a number above 0: %s" % (words[0], words[1]))
            head.constants[words[0]] = words[1]
            if not known:
                head.unknown.append(words[0])
        elif len(words) == 1 and _NUMBER.fullmatch(words[0]):
            head.timed = True
            _needed(head, path, n)
            return head, raw, False
        elif len(words) == 2 and all(_NUMBER.fullmatch(w) for w in words):
            raise _error(path, n, "an entry before the first time: %s" % _shown(raw))
        else:
            raise _error(path, n, "a line that is not known: %s" % _shown(raw))
        head.lines = n
    if not head.lines and not last:
        raise FlowError("%s: the file is empty" % path)
    _needed(head, path, head.lines + 1)
    return head, b"", bool(last)


def _needed(head, path, line):
    """The resolutions the file needs are there."""
    for word, on in ((TIME, True),) + tuple((VALUE[k], head.count(k)) for k in VALUE):
        if on and word not in head.constants:
            raise _error(path, line, "no line `%s <number>` before this one" % word)


def header(path):
    """The Header of a file. Reads up to the first time only, so that the signals of a file of any size are there at
    once. FlowError with file, line and reason."""
    with _File(os.path.abspath(path)) as fh:
        return _header(fh)[0]


# ======================================================================== data
class _Odd(Exception):
    """A chunk holds something that does not fit; _Data._explain() names it."""


class _Data(object):
    """The entries of the chosen signals from chunks of whole lines."""

    def __init__(self, head, indices):
        self.path, self.line, self.time, self.times, self.entries = head.path, head.lines, None, 0, 0
        self.first = None
        order = sorted((s.index for s in head.signals))
        self.ids = np.array(order, np.float64)            # as the parsed numbers; exact up to 2**53
        self.known, self.indices = set(order), list(indices)
        place = dict((index, k) for k, index in enumerate(self.indices))
        self.slot = np.array([place.get(i, -1) for i in order] or [-1], np.int64)
        self.parts = [([], []) for _ in self.indices]
        self.newest = [None] * len(self.indices)          # time of the last entry
        self.solid, self.good, self.digit = (np.zeros(256, bool) for _ in range(3))
        self.digit[np.frombuffer(b"0123456789", np.uint8)] = True
        self.solid[np.frombuffer(b"0123456789+-.eE", np.uint8)] = True
        self.good[:] = self.solid
        self.good[np.frombuffer(b" \t\r\n", np.uint8)] = True

    def add(self, body):
        """body: whole lines."""
        if COMMENT.encode() in body:
            body = _COMMENTS.sub(b"", body)               # its line stays, empty
        try:
            self._add(body)
        except _Odd:
            self._explain(body)

    def _add(self, body):
        data = np.frombuffer(body, np.uint8)
        if not self.good[data].all():
            raise _Odd()
        solid = self.solid[data]
        begin = solid.copy()
        begin[1:] &= ~solid[:-1]
        starts, ends = np.flatnonzero(begin), np.flatnonzero(data == 10)
        upto = np.searchsorted(starts, ends)
        count = np.diff(upto, prepend=0)                  # words per line
        if len(ends) and count.max() > 2:
            raise _Odd()
        try:
            values = np.fromiter(map(float, body.split()), np.float64, len(starts))
        except ValueError:
            raise _Odd()
        if not np.isfinite(values).all():
            raise _Odd()
        first, one = upto - count, count == 1
        pair = first[count == 2]
        # ---- an index is written with digits alone
        word = np.zeros(len(starts), bool)
        word[pair] = True
        signs = np.flatnonzero(solid & ~self.digit[data])
        if word[np.searchsorted(starts, signs, "right") - 1].any():
            raise _Odd()
        # ---- times
        new = values[first[one]]
        times = new if self.time is None else np.concatenate(([self.time], new))
        if len(new) and (new[0] < 0 or (np.diff(times) <= 0).any()):
            raise _Odd()
        at = np.cumsum(one)[count == 2] - (1 if self.time is None else 0)          # place in `times`, per entry
        if len(at) and at[0] < 0:
            raise _Odd()
        # ---- entries
        index = values[pair]
        if len(index):
            if not len(self.ids):
                raise _Odd()
            place = np.searchsorted(self.ids, index)
            place[place == len(self.ids)] = 0
            if (self.ids[place] != index).any():
                raise _Odd()
            slot, value = self.slot[place], values[pair + 1]
            kept = []
            for k in range(len(self.indices)):
                rows = np.flatnonzero(slot == k)
                t = times[at[rows]]
                if len(t):
                    if (np.diff(t) <= 0).any() or (self.newest[k] is not None and t[0] <= self.newest[k]):
                        raise _Odd()
                    kept.append((k, t, value[rows]))
            for k, t, v in kept:
                self.parts[k][0].append(t)
                self.parts[k][1].append(v)
                self.newest[k] = t[-1]
        if len(new):
            self.first = float(new[0]) if self.first is None else self.first
            self.time = float(new[-1])
        self.times += len(new)
        self.entries += len(index)
        self.line += len(ends)

    def _explain(self, body):
        """Read the chunk line by line and raise the FlowError of the first line that does not fit."""
        time, newest = self.time, dict(zip(self.indices, self.newest))
        for n, raw in enumerate(body.split(b"\n"), self.line + 1):
            words = raw.decode("latin-1").split()
            if not words:
                continue
            if words[0].startswith("."):
                if not _NUMBER.fullmatch(words[0]):
                    raise _error(self.path, n, "a keyword line behind the first time: %s" % _shown(raw))
            if len(words) > 2 or not all(_NUMBER.fullmatch(w) for w in words):
                raise _error(self.path, n, "neither a time nor an index with a value: %s" % _shown(raw))
            numbers = [float(w) for w in words]
            if not all(math.isfinite(x) for x in numbers):
                raise _error(self.path, n, "a number that is too large: %s" % _shown(raw))
            if len(words) == 1:
                if numbers[0] < 0:
                    raise _error(self.path, n, "a time below 0: %s" % words[0])
                if time is not None and numbers[0] <= time:
                    raise _error(self.path, n, "the time %s is not larger than the one before, %.15g" % (words[0], time))
                time = numbers[0]
                continue
            if not _WHOLE.fullmatch(words[0]):
                raise _error(self.path, n, "%s is not the index of a signal" % words[0])
            if int(words[0]) not in self.known:
                raise _error(self.path, n, "the index %s is not declared in the header" % words[0])
            index = int(words[0])
            if index in newest:
                if newest[index] == time:
                    raise _error(self.path, n, "a second value of the signal with the index %d at the time %.15g" % (
                        index, time))
                newest[index] = time
        raise _error(self.path, self.line + 1, "this part of the file does not fit the expected layout")

    def curve(self, k, unit_t, unit_v):
        """The Curve of the k-th signal, None without an entry; its parts are let go."""
        times, values = self.parts[k]
        self.parts[k] = None
        if not times:
            return None
        if self.newest[k] < self.time:                    # keeps its value up to the end
            times.append(np.array([self.time]))
            values.append(values[-1][-1:])
        t = np.concatenate(times)
        del times
        t *= unit_t
        v = np.concatenate(values)
        del values
        v *= unit_v
        return Curve(t, v)


def read(path, indices=(), progress=None, cancel=None, chunk=CHUNK):
    """Read a file once and keep the signals with these indices. progress(done, total): bytes of the file. cancel: an
    object with is_set(), asked after each chunk; raises Cancelled. FlowError with file, line and reason for everything
    that does not fit; then there is no result at all."""
    need_numpy()
    path = os.path.abspath(path)
    with _File(path) as fh:
        head, rest, partial = _header(fh)
        missing = sorted(set(indices) - set(s.index for s in head.signals))
        if missing:
            raise FlowError("%s: no signal has the index %d" % (path, missing[0]))
        if not head.timed:
            raise FlowError("%s: the file holds no time%s" % (path, ", its last line has no end" if partial else ""))
        data, total = _Data(head, indices), max(1, fh.before[1])
        while True:
            more = fh.read(chunk)
            body = rest + more
            cut = body.rfind(b"\n") + 1
            if cut:
                data.add(body[:cut])
            rest = body[cut:]
            if len(rest) > MAX_LINE:
                raise _error(path, data.line + 1, "the line is longer than %d bytes" % MAX_LINE)
            if progress is not None:
                progress(fh.raw.tell(), total)
            if cancel is not None and cancel.is_set():
                raise Cancelled("the reading was cancelled")
            if not more:
                break
        kinds, unit = dict((s.index, s.kind) for s in head.signals), head.resolution("t")
        curves = {}
        for k, index in enumerate(data.indices):
            curves[index] = data.curve(k, unit, head.resolution(kinds[index]))
            if cancel is not None and cancel.is_set():
                raise Cancelled("the reading was cancelled")
        return Waves(head, curves, data.first * unit, data.time * unit, data.times, data.entries, bool(rest),
                     core.signature(path) != fh.before)


# ======================================================================== a curve
class Curve(object):
    """The straight lines through (t[k], v[k]), t increasing. With sums, minima and maxima per BLOCK points, so that
    stats() and peak() take the time of a few thousand points, whatever the length of the curve; columns() looks at
    every point it shows."""

    def __init__(self, t, v):
        self.t, self.v = t, v
        n, step = len(t), 256 * BLOCK
        self.low, self.high, self.area, self.square = (np.empty((n + BLOCK - 1) // BLOCK) for _ in range(4))
        for i in range(0, n, step):                       # in parts: the temporary arrays stay small
            t1, v1 = t[i:i + step + 1], v[i:i + step + 1]                  # one more: the line to the next part
            at, to = np.arange(0, min(step, n - i), BLOCK), slice(i // BLOCK, i // BLOCK + (min(step, n - i) - 1)
                                                                  // BLOCK + 1)
            self.low[to] = np.minimum.reduceat(v1[:step], at)
            self.high[to] = np.maximum.reduceat(v1[:step], at)
            area, square = self._lines(t1, v1)
            if len(area) < at[-1] + 1:                    # the last point of the curve begins no line
                area, square = np.append(area, 0.0), np.append(square, 0.0)
            self.area[to], self.square[to] = np.add.reduceat(area, at), np.add.reduceat(square, at)

    @staticmethod
    def _lines(t, v):
        """Integral of x and of x^2 over each line."""
        h, a, b = np.diff(t), v[:-1], v[1:]
        return h * (a + b) / 2, h * (a * a + a * b + b * b) / 3

    def value(self, x):
        """The value at a time; None before the first and behind the last point."""
        if not self.t[0] <= x <= self.t[-1]:
            return None
        k = min(int(np.searchsorted(self.t, x, "right")) - 1, len(self.t) - 2)
        if k < 0:                                         # a single point
            return float(self.v[0])
        t1, t2, a, b = (float(z) for z in (self.t[k], self.t[k + 1], self.v[k], self.v[k + 1]))
        return b if x == t2 else a + (b - a) * ((x - t1) / (t2 - t1))

    def stats(self, a, b):
        """Stats over the times a to b; None when the signal has no value at one of them."""
        a, b = min(a, b), max(a, b)
        va, vb = self.value(a), self.value(b)
        if va is None or vb is None:
            return None
        i, j = int(np.searchsorted(self.t, a, "right")), int(np.searchsorted(self.t, b, "left"))
        if a == b:
            return Stats(va, va, va, abs(va))
        low, high, area, square = min(va, vb), max(va, vb), 0.0, 0.0
        first, last = -(-i // BLOCK), (j - 1) // BLOCK    # whole blocks of lines that lie between points i and j - 1
        if first < last:
            parts = [(i, first * BLOCK), (last * BLOCK, j - 1)]
            low, high = min(low, self.low[first:last].min()), max(high, self.high[first:last].max())
            area, square = self.area[first:last].sum(), self.square[first:last].sum()
        else:
            parts = [(i, j - 1)]
        for p, q in parts:                                # points p ... q and the lines between them
            if q >= p and j > i:
                t, v = self.t[p:q + 1], self.v[p:q + 1]
                x, y = self._lines(t, v)
                low, high = min(low, v.min()), max(high, v.max())
                area, square = area + x.sum(), square + y.sum()
        ends = [(a, va)] + ([(self.t[i], self.v[i]), (self.t[j - 1], self.v[j - 1])] if j > i else []) + [(b, vb)]
        for (t1, x), (t2, y) in ([ends[:2], ends[2:]] if j > i else [ends]):
            area += (t2 - t1) * (x + y) / 2
            square += (t2 - t1) * (x * x + x * y + y * y) / 3
        return Stats(float(low), float(high), float(area / (b - a)), math.sqrt(max(0.0, square / (b - a))))

    def peak(self, a, b):
        """(time, value) of the largest absolute value between a and b, the first one of several; None when the signal
        has no value there."""
        a, b = max(a, float(self.t[0])), min(b, float(self.t[-1]))
        if a > b:
            return None
        found = [(a, self.value(a)), (b, self.value(b))]
        i, j = int(np.searchsorted(self.t, a, "left")), int(np.searchsorted(self.t, b, "right"))
        if j > i:
            first, last = -(-i // BLOCK), j // BLOCK
            parts = [(i, j)]
            if first < last:
                parts = [(i, first * BLOCK), (last * BLOCK, j)]
                k = first + int(np.argmax(np.maximum(np.abs(self.low[first:last]), np.abs(self.high[first:last]))))
                parts.append((k * BLOCK, min((k + 1) * BLOCK, j)))
            for p, q in parts:
                if q > p:
                    k = p + int(np.argmax(np.abs(self.v[p:q])))
                    found.append((float(self.t[k]), float(self.v[k])))
        return max(found, key=lambda x: (abs(x[1]), -x[0]))

    def columns(self, a, b, n):
        """(lowest, highest) value of the curve in each of n equal parts of a ... b, for one pixel column each. Every
        point counts, so a peak of one point is there at every zoom; so do the values at the borders, so the columns
        join. nan where the signal has no value."""
        borders = a + (b - a) * np.arange(n + 1) / float(n)
        borders[-1] = b
        inside = np.clip(borders, self.t[0], self.t[-1])
        none = (borders[1:] < self.t[0]) | (borders[:-1] > self.t[-1])
        edge = np.interp(inside, self.t, self.v)
        low, high = np.minimum(edge[:-1], edge[1:]), np.maximum(edge[:-1], edge[1:])
        at = np.searchsorted(self.t, borders, "left")
        begin, end = at[:-1], np.append(at[1:-1], np.searchsorted(self.t, b, "right"))
        rows = np.flatnonzero(end > begin)
        if len(rows):
            begin, points = begin[rows], self.v[at[0]:end[-1]]             # the ranges lie behind each other
            low[rows] = np.minimum(low[rows], np.minimum.reduceat(points, begin - at[0]))
            high[rows] = np.maximum(high[rows], np.maximum.reduceat(points, begin - at[0]))
        low[none] = high[none] = np.nan
        return low, high

    def points(self, a, b, limit):
        """(times, values) of the points from the last one before a to the first one behind b; None when there are more
        than limit."""
        i = max(0, int(np.searchsorted(self.t, a, "left")) - 1)
        j = int(np.searchsorted(self.t, b, "right")) + 1
        return None if min(j, len(self.t)) - i > limit else (self.t[i:j], self.v[i:j])
