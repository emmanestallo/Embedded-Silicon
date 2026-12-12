"""
measfile.py -- HSPICE measure files (.mt# .ms# .ma#, and the .mc?#-style variation-block files).

Layout (HSPICE manuals, as summarised in the reference notes, section G; no file was read):
    $DATA1 SOURCE='HSPICE' VERSION='...'          (variation-block files: `$ DATA1 ...`, other `$` lines)
    .TITLE '<netlist title>'
    <column names ...>                            sweep column(s) first if swept, measures, temper, alter#
    <values ...>                                  one row per sweep point / Monte Carlo sample
Lines are at most 72 characters with 16-character fields, so names and rows wrap onto further lines;
the file is therefore read as a token stream: the column names are the tokens up to the first
numeric (or `failed`) token, then the values come in groups of that many. A name may look like
`alter#`, `temper`, `index`, `status`; only numbers and `failed` end the header. `failed` (MEASFAIL=1)
becomes None (NaN in arrays) and is counted. Several `$DATA1` sections (.ALTER with MEASFILE=1) are
read in order; read_measure merges them, read_measure_sections returns them separately.

Also read: MEASFORM=2 (`name = value` lines; a repeated name starts a new row). MEASFORM=3 CSV is
read only in the plain shape "one row of names, then rows of numbers with the same count"
(UNVERIFIED: the references do not show the CSV layout); anything else is refused with a message.
"""
import re

import numpy as np

from .postfile import ResultError

__all__ = ["MeasureTable", "read_measure", "read_measure_sections", "TRAILING_COLUMNS"]

TRAILING_COLUMNS = ("temper", "alter#", "status")
_NUM = re.compile(r"^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?$")
_SPECIAL = ("nan", "inf", "+inf", "-inf")
_PAIR = re.compile(r"^\s*([^\s=]+)\s*=\s*(\S+)\s*$")


def _is_value(tok):
    t = tok.lower()
    return bool(_NUM.match(tok)) or t == "failed"


def _value(tok, path, ln):
    t = tok.lower()
    if t == "failed":
        return None
    if _NUM.match(tok) or t in _SPECIAL:
        return float(tok.replace("D", "e").replace("d", "e"))
    raise ResultError("%s:%d: %r is not a number or 'failed' (a measure value was expected)" % (path, ln, tok))


class MeasureTable(object):
    """Rows of one measure file (or one $DATA1 section). Failed values are None."""

    def __init__(self, title, columns, rows, source_line="", warnings=None, path="", sweep_names=None):
        self.title = title
        self.columns = list(columns)
        self.rows = [list(r) for r in rows]
        self.source_line = source_line
        self.warnings = list(warnings or [])
        self.path = path
        self.sections = [self]
        self._sweep_names = set(s.lower() for s in (sweep_names or []))

    @property
    def n_failed(self):
        return sum(1 for r in self.rows for v in r if v is None)

    @property
    def trailing_columns(self):
        """Trailing temper / alter# / status columns."""
        out = []
        for c in reversed(self.columns):
            if c.lower() in TRAILING_COLUMNS:
                out.insert(0, c)
            else:
                break
        return out

    @property
    def sweep_columns(self):
        """Leading `index` column and leading columns named like the sweep variables."""
        out = []
        ntrail = len(self.trailing_columns)
        for c in self.columns[:len(self.columns) - ntrail]:
            if c.lower() == "index" or c.lower() in self._sweep_names:
                out.append(c)
            else:
                break
        return out

    @property
    def measure_columns(self):
        ns, nt = len(self.sweep_columns), len(self.trailing_columns)
        return self.columns[ns:len(self.columns) - nt]

    def as_columns(self):
        """{name: float64 array}, NaN for failed values (a later duplicate name gets '#2', '#3', ...)."""
        out = {}
        for j, c in enumerate(self.columns):
            key = c
            k = 2
            while key in out:
                key = "%s#%d" % (c, k)
                k += 1
            out[key] = np.array([np.nan if r[j] is None else r[j] for r in self.rows], dtype=np.float64)
        return out

    def __repr__(self):
        return "MeasureTable(%r, %d columns, %d rows, %d failed)" % (self.path, len(self.columns), len(self.rows),
                                                                    self.n_failed)


def _sections(lines):
    """Split into (source_line, title, [(line number, text)]) per $DATA1 section."""
    secs = []
    cur = None
    for ln, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        if re.match(r"^\$\s*data1\b", s, re.IGNORECASE):
            cur = [s, "", []]
            secs.append(cur)
            continue
        if cur is None:
            cur = ["", "", []]
            secs.append(cur)
        if s.startswith("$"):
            continue                                    # comment line of the file
        m = re.match(r"^\.title\s*(.*)$", s, re.IGNORECASE)
        if m and not cur[2]:
            t = m.group(1).strip()
            if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
                t = t[1:-1]
            cur[1] = t
            continue
        cur[2].append((ln, s))
    return secs


def _parse_stream(path, src, title, body, sweep_names):
    toks = [(ln, t) for ln, s in body for t in s.split()]
    warnings = []
    cols = []
    i = 0
    while i < len(toks) and not _is_value(toks[i][1]):
        cols.append(toks[i][1])
        i += 1
    if not cols:
        if toks:
            raise ResultError("%s:%d: measure file: values before any column name (got %r); expected the column "
                              "names after the .TITLE line" % (path, toks[0][0], toks[0][1]))
        return MeasureTable(title, [], [], src, ["no columns and no values"], path, sweep_names)
    vals = [(ln, _value(t, path, ln)) for ln, t in toks[i:]]
    n = len(cols)
    nrows = len(vals) // n
    rows = [[v for _, v in vals[k * n:(k + 1) * n]] for k in range(nrows)]
    rem = len(vals) - nrows * n
    if rem:
        warnings.append("%s:%d: the last row has %d of %d values (file cut short?); it is left out"
                        % (path, vals[nrows * n][0], rem, n))
    if not rows:
        warnings.append("no rows: every measure may have been skipped (check the .lis)")
    t = MeasureTable(title, cols, rows, src, warnings, path, sweep_names)
    if t.n_failed:
        t.warnings.append("%d failed value(s)" % t.n_failed)
    return t


def _parse_pairs(path, src, title, body, sweep_names):
    cols, rows, cur = [], [], {}
    for ln, s in body:
        m = _PAIR.match(s)
        if not m:
            raise ResultError("%s:%d: expected 'name = value' (MEASFORM=2), got %r" % (path, ln, s[:60]))
        name, v = m.group(1), _value(m.group(2), path, ln)
        if name in cur:
            rows.append(cur)
            cur = {}
        if name not in cols:
            cols.append(name)
        cur[name] = v
    if cur:
        rows.append(cur)
    return MeasureTable(title, cols, [[r.get(c) for c in cols] for r in rows], src, [], path, sweep_names)


def _parse_csv(path, lines, sweep_names):
    body = [(ln, l.strip()) for ln, l in enumerate(lines, 1)
            if l.strip() and not l.strip().startswith("$") and not l.strip().lower().startswith(".title")]
    if not body:
        raise ResultError("%s: empty CSV measure file" % path)
    head = [c.strip() for c in body[0][1].split(",")]
    if not head or any(_is_value(c) or not c for c in head):
        raise ResultError("%s:%d: MEASFORM=3 CSV layout not recognised (first row is not a row of names); this "
                          "layout is not documented in the references used -- set .option measform=0 (the "
                          "default) and rerun" % (path, body[0][0]))
    rows = []
    for ln, l in body[1:]:
        f = [c.strip() for c in l.split(",")]
        if len(f) != len(head):
            raise ResultError("%s:%d: %d fields, the header has %d; MEASFORM=3 CSV layout not recognised -- set "
                              ".option measform=0 and rerun" % (path, ln, len(f), len(head)))
        rows.append([_value(t, path, ln) for t in f])
    return [MeasureTable("", head, rows, "", ["MEASFORM=3 CSV read in the plain shape (unverified)"], path,
                         sweep_names)]


def read_measure_sections(path, sweep_names=None):
    """One MeasureTable per $DATA1 section."""
    path = str(path)
    try:
        with open(path, "r", encoding="latin-1") as fh:
            lines = fh.read().splitlines()
    except (IOError, OSError) as e:
        raise ResultError("%s: cannot open: %s" % (path, e))
    if not any(l.strip() for l in lines):
        raise ResultError("%s: empty measure file (no measure was written; check the .lis)" % path)
    first = next(l for l in lines if l.strip()).strip()
    if path.lower().endswith(".csv") or ("," in first and not first.startswith("$")):
        return _parse_csv(path, lines, sweep_names)
    out = []
    for src, title, body in _sections(lines):
        if body and all(_PAIR.match(s) for _, s in body):
            out.append(_parse_pairs(path, src, title, body, sweep_names))
        else:
            out.append(_parse_stream(path, src, title, body, sweep_names))
    return out


def read_measure(path, sweep_names=None):
    """MeasureTable of the whole file: sections with the same columns are concatenated; otherwise the union
    of the columns is used (None where a section has no such column, with a warning). `sections` keeps
    the separate tables. `sweep_names`: names of the sweep variables (to classify leading columns)."""
    secs = read_measure_sections(path, sweep_names)
    if len(secs) == 1:
        return secs[0]
    cols = []
    for s in secs:
        for c in s.columns:
            if c not in cols:
                cols.append(c)
    rows, warns = [], []
    same = all(s.columns == secs[0].columns for s in secs)
    if not same:
        warns.append("the %d sections have different columns; missing values are None" % len(secs))
    for k, s in enumerate(secs):
        idx = [s.columns.index(c) if c in s.columns else None for c in cols]
        for r in s.rows:
            rows.append([None if j is None else r[j] for j in idx])
        warns += ["section %d: %s" % (k + 1, w) for w in s.warnings]
    t = MeasureTable(secs[0].title, cols, rows, secs[0].source_line, warns, str(path), sweep_names)
    t.sections = secs
    return t
