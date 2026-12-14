"""
dataset.py -- in-memory model of simulation results: Waveform, ResultTable, Dataset.

A Dataset is one run (or one opened file) and holds ResultTables, one per analysis. A
ResultTable has an x vector (time, frequency, swept source) and named signal columns; a
swept table (nested .dc, .alter/SWEEP, Monte Carlo, temperature) holds one block per sweep
member. A block is either `(x, {name: array})` or a zero-argument callable returning that
tuple: callables are loaded on first access and cached, so a lazy file reader plugs in here.

Lookups are case-insensitive and ignore whitespace; names are kept exactly as given.

Display form: HSPICE writes names without the closing parenthesis (`v(op`, `nlp_l(f`; postfile N2). The viewer
shows them through display_name (`v(op)`, a duplicate `v(op#2` as `v(op)#2`); the stored name stays the key.
A table also finds every stored name by its display form, so the shown name works as a lookup and in expressions.

Phase noise (postfile O7): HSPICE 2020 or newer writes the result of `.PROBE PHASENOISE phnoise` with method=0
(NLP) as `nlp_l(f)` in the .pn#. A request for `phnoise` that matches no stored name resolves to the one stored
phase-noise signal: a name `<letters, digits, _>_l(f)` with or without the closing parenthesis. Observed is only
`nlp_l(f)`; the pattern beyond it (`pac_l(f)` for method 1, `bpn_l(f)` for method 2, ...) is an ASSUMPTION. With
several such signals stored, `phnoise` does not resolve (phase_noise_signals lists them for the message). A
stored `phnoise` (the guide's name) is found as before.
"""
import re

import numpy as np

__all__ = ["WaveError", "Waveform", "ResultTable", "Dataset", "canonical_name", "display_name", "PHASE_NOISE_REQUEST",
           "is_phase_noise_lf", "phase_noise_signals"]

PHASE_NOISE_REQUEST = "phnoise"
_PN_LF = re.compile(r"^[a-z0-9_]+_l\(f\)?$")      # nlp_l(f) observed (O7); other prefixes assumed
_DUP_SUFFIX = re.compile(r"#\d+$")                  # postfile N4: second occurrence of a name stored as name#2


class WaveError(ValueError):
    """The one error type of the wave engine; the message names the signal/function and the fix."""


def canonical_name(name):
    """Lookup key of a signal name: lower case, whitespace removed."""
    return re.sub(r"\s+", "", str(name)).lower()


def display_name(name):
    """Name as shown to the user: one `)` appended for every unclosed `(` (`v(op` -> `v(op)`, `par(v(a` ->
    `par(v(a))`); a duplicate suffix `#<digits>` stays at the end (`v(out#2` -> `v(out)#2`). A balanced name is
    returned unchanged; case and inner text are kept. Idempotent."""
    s = str(name)
    m = _DUP_SUFFIX.search(s)
    head, tail = (s[:m.start()], m.group(0)) if m else (s, "")
    opened = head.count("(") - head.count(")")
    if opened <= 0:
        return s
    return head + ")" * opened + tail


def is_phase_noise_lf(name):
    """True for a stored phase-noise name of the `<method>_l(f)` form: nlp_l(f) (observed), nlp_l(f, pac_l(f) ..."""
    return _PN_LF.match(canonical_name(name)) is not None


def phase_noise_signals(names):
    """The names of the `<method>_l(f)` form among `names`, in order."""
    return [n for n in names if is_phase_noise_lf(n)]


def _flat(a, dtype):
    a = np.ascontiguousarray(a, dtype=dtype)
    return a if a.ndim == 1 else a.reshape(-1)       # no new object for a 1-D array of the right type


def _as_x(a):
    return _flat(a, np.float64)


def _as_y(a):
    a = np.asarray(a)
    return _flat(a, np.complex128 if np.iscomplexobj(a) else np.float64)


class Waveform(object):
    """y(x): x float64 (n,), y float64 or complex128 (n,).

    xy=True marks an X-Y waveform (x not monotonic, drawn in sample order); then `p` holds the
    parameter (the sweep the curve was traced over) and `pname` its name. `meta` is an optional
    dict for producers that need to pass facts along (fft stores window and sampling there).
    copy(**changes) is shallow: arrays are shared unless replaced.
    """

    __slots__ = ("x", "y", "name", "unit", "xname", "xunit", "xy", "p", "pname", "meta")

    def __init__(self, x, y, name="", unit="", xname="", xunit="", xy=False, p=None, pname="", meta=None):
        self.x = _as_x(x)
        self.y = _as_y(y)
        if self.x.shape != self.y.shape:
            raise WaveError("waveform %r: x has %d points but y has %d" % (name, self.x.size, self.y.size))
        self.name = str(name)
        self.unit = str(unit or "")
        self.xname = str(xname or "")
        self.xunit = str(xunit or "")
        self.xy = bool(xy)
        self.p = None if p is None else np.asarray(p, dtype=np.float64).reshape(-1)
        self.pname = str(pname or "")
        self.meta = meta

    @property
    def is_complex(self):
        """True when y is complex (AC results, spectra)."""
        return np.iscomplexobj(self.y)

    def copy(self, **changes):
        kw = dict((k, getattr(self, k)) for k in self.__slots__)
        for k in changes:
            if k not in kw:
                raise TypeError("Waveform.copy: unknown field %r" % k)
        kw.update(changes)
        return Waveform(**kw)

    def __len__(self):
        return int(self.x.size)

    def __repr__(self):
        return "Waveform(%r, n=%d, unit=%r, x=%r%s%s)" % (
            self.name, len(self), self.unit, self.xname, ", complex" if self.is_complex else "", ", X-Y" if self.xy else "")


class _Block(object):
    """One sweep member: x plus columns, possibly loaded on first access."""

    __slots__ = ("_src", "_x", "_cols")

    def __init__(self, src):
        self._src = src
        self._x = None
        self._cols = None

    def load(self, table):
        if self._x is None:
            src = self._src() if callable(self._src) else self._src
            try:
                x, cols = src
            except (TypeError, ValueError):
                raise WaveError("table %r: a block must be (x, {name: array}), got %s" % (table.analysis, type(src).__name__))
            x = _as_x(x)
            out = {}
            for k, v in cols.items():
                key = table._key.get(canonical_name(k))
                if key is None:
                    raise WaveError("table %r: block column %r is not among the table's signals" % (table.analysis, k))
                y = _as_y(v)
                if y.size != x.size:
                    raise WaveError("table %r: signal %r has %d points but x (%s) has %d"
                                    % (table.analysis, k, y.size, table.xname, x.size))
                out[key] = y
            self._x, self._cols = x, out
            self._src = None
        return self._x, self._cols


class ResultTable(object):
    """Results of one analysis of one run: x (`xname`, `xunit`) and signals `names` (file order)."""

    def __init__(self, analysis, xname, xunit, names, units=None, sweep_name=None, sweep_values=None, blocks=None):
        self.analysis = str(analysis)
        self.xname = str(xname)
        self.xunit = str(xunit or "")
        self.names = [str(n) for n in names]
        self.units = dict((str(k), str(v)) for k, v in (units or {}).items())
        self.sweep_name = sweep_name
        self.sweep_unit = ""                         # unit of the sweep variable when known (collect: V/I sources)
        self.sweep_values = list(sweep_values or [])
        self._key = {}                               # canonical -> stored name; first one wins
        for n in self.names:
            self._key.setdefault(canonical_name(n), n)
        for n in self.names:                         # the display form finds the stored name (a stored name wins)
            self._key.setdefault(canonical_name(display_name(n)), n)
        self._blocks = [_Block(b) for b in (blocks or [])]
        if self.sweep_values and len(self.sweep_values) != len(self._blocks):
            raise WaveError("table %r: %d sweep values but %d blocks" % (self.analysis, len(self.sweep_values), len(self._blocks)))

    @classmethod
    def from_arrays(cls, analysis, xname, xunit, x, columns, units=None, sweep_name=None, sweep_values=None, blocks=None,
                    names=None):
        """One block from x and columns {name: array}, or several from `blocks` (each (x, columns) or a callable).

        With `blocks`, the signal names come from `names`, else from `columns` (keys), else from the first block.
        """
        if blocks is None:
            if columns is None:
                raise WaveError("table %r: no columns given" % analysis)
            nm = list(columns.keys()) if names is None else list(names)
            return cls(analysis, xname, xunit, nm, units, sweep_name, sweep_values, [(x, dict(columns))])
        blocks = list(blocks)
        if names is None and columns is not None:
            names = list(columns.keys())
        if names is None:
            if not blocks:
                names = []
            else:
                first = blocks[0]() if callable(blocks[0]) else blocks[0]
                names = list(first[1].keys())
                blocks[0] = first
        return cls(analysis, xname, xunit, names, units, sweep_name, sweep_values, blocks)

    # ------------------------------------------------------------------ access
    def n_members(self):
        """Number of sweep members: 1 when not swept, 0 for a table without data."""
        return len(self._blocks)

    def resolve(self, name):
        """Stored name for a user-typed one (case- and whitespace-insensitive), the x name too; None if unknown.
        `phnoise` finds the one stored `<method>_l(f)` signal when no name matches (module docstring)."""
        key = canonical_name(name)
        if key in self._key:
            return self._key[key]
        if key == canonical_name(self.xname):
            return self.xname
        if key == PHASE_NOISE_REQUEST:
            hits = phase_noise_signals(self.names)
            if len(hits) == 1:
                return hits[0]
        return None

    def has(self, name):
        return self.resolve(name) is not None

    def _block(self, member):
        n = len(self._blocks)
        if n == 0:
            raise WaveError("table %r holds no data" % self.analysis)
        if not isinstance(member, (int, np.integer)) or not (0 <= member < n):
            raise WaveError("table %r: sweep member %r out of range 0 … %d" % (self.analysis, member, n - 1))
        return self._blocks[member].load(self)

    def x(self, member=0):
        return self._block(member)[0]

    def wave(self, name, member=0):
        """Waveform of signal `name` in sweep member `member`."""
        stored = self.resolve(name)
        if stored is None:
            raise WaveError("signal %r is not in the %s results (%d signals)" % (name, self.analysis, len(self.names)))
        x, cols = self._block(member)
        if stored in cols:
            y, unit = cols[stored], self.units.get(stored, "")
        elif stored == self.xname:
            y, unit = x, self.xunit
        else:
            raise WaveError("signal %r has no data in sweep member %d of the %s results" % (stored, member, self.analysis))
        return Waveform(x, y, name=stored, unit=unit, xname=self.xname, xunit=self.xunit)

    def member_label(self, member):
        """' @ <sweep_name>=<value>' for a swept table, '' otherwise."""
        if not self.sweep_name or member >= len(self.sweep_values):
            return ""
        v = self.sweep_values[member]
        txt = ("%.6g" % v) if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) else str(v)
        return " @ %s=%s" % (self.sweep_name, txt)

    def family(self, name):
        """One Waveform per sweep member; names carry ' @ <sweep_name>=<value>' when swept."""
        out = []
        for m in range(len(self._blocks)):
            w = self.wave(name, m)
            w.name = w.name + self.member_label(m)
            out.append(w)
        return out

    def __repr__(self):
        return "ResultTable(%r, x=%r, %d signals, %d members)" % (self.analysis, self.xname, len(self.names), len(self._blocks))


class Dataset(object):
    """One simulation run, or one opened file: tables in file order plus scalar results."""

    def __init__(self, label="", path=None, tables=None, scalars=None):
        self.label = str(label)
        self.path = path
        self.tables = list(tables or [])
        self.scalars = dict(scalars or {})

    def table(self, analysis):
        """First table of this analysis (case-insensitive), or None."""
        a = str(analysis).strip().lower()
        for t in self.tables:
            if t.analysis.lower() == a:
                return t
        return None

    def __repr__(self):
        return "Dataset(%r, %d tables, %d scalars)" % (self.label, len(self.tables), len(self.scalars))
