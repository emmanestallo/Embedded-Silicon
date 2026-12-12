"""
collect.py -- run directory -> Dataset; output directory -> RunSet; CSV exports.

find_outputs   lists <stem>.<suffix> result files of one run directory (other stems are ignored):
               waveform files (.tr# .sw# .ac# and the HSPICE RF ones .hb# .hr# .xf# .pn# .snpn# .jt# .sn#
               .snf# .snac# .snxf# .ptn# .snptn# .ev# .fe# .hl# .ls# .ss# .snft# .trnz#, opened when the
               file is an ASCII post file), measure files (.mt# .ms# .ma#, RF .mb# .mp# .mpn# .msnpn#
               .msnptn#), Touchstone (.sNp, .SnP#), .lis, .sc# (listed), .PRINT text tables (.print<ext>#,
               both .printpn# and .printsnpn# spellings), .p2d# and .citi# (listed as text, not parsed).
hints_from_deck  reads the tool-generated deck <stem>.sp: only the statement lines beginning with
               .dc / .ac / .tran (logical lines with `+` continuation; the embedded netlist's own
               controls are commented out as `*HSPICETool* ...`, so every such line is the tool's).
sweep_units_from_deck  units of sweep variables from the same deck: top-level V/I sources (V, A), TEMP (°C).
               A .DC table whose x name is not the deck's sweep variable (HSPICE writes `VOLTS` for
               `.DC vin ...`, observed 2026-12-12) takes the x unit of the deck's variable; the variable is
               kept in tab.info['deck_sweep'].
load_run       one PostTable per waveform file (lazy), Touchstone tables, measure scalars, the
               listing facts. A file that cannot be read is reported in dataset.warnings and skipped.
               The deck parts of a run (<stem>.sp, <stem>__p2.sp ..., one per repeated analysis type,
               see deck.py; run_parts) are loaded into one dataset; part k >= 2 only when its deck exists.
               A deck with more .TRAN/.AC/.DC statements (with .MEASURE lines of that type) than measure
               files of that family (.mt# .ma# .ms#) gives a warning naming the missing file (decks
               written by this version hold at most one statement of a type; older decks may hold more).
load_output    every run sub-directory of output/; Monte Carlo chunk directories
               <label>__mc<first>-<last> are merged back into <label> in sample order.

Scalar naming (Dataset.scalars): a measure name found in one measure file keeps its name; the same
name in files of different kinds becomes '<kind>:<name>' in every one of them (tran:gain, ac:gain);
the same name in several files of one kind keeps it in the lowest-numbered file and becomes
'<name>#<number>' in the others. A measure with one row is a float (NaN if failed); with several
rows (sweep, Monte Carlo) a list of floats in row order (NaN if failed).
Table naming: the first post file of a kind is '<kind>', later ones '<kind>#<number>'.
Numbers over the parts: a file number of part k counts on from the same kind in the parts before it (part 2's
.tr0 / .mt0 after part 1's .tr0 / .mt0 are number 1), so a setup with two .TRAN gives the tables 'tran' and
'tran#1' and the scalars of part 2's .mt0 the names an .mt1 had ('trise#1').
"""
import csv
import io
import math
import os
import re
from collections import OrderedDict, namedtuple

import numpy as np

from ..units import parse_eng
from .dataset import Dataset
from .postfile import ResultError, open_post, is_post_file, split_suffix, kind_from_suffix, WAVE_SUFFIXES
from .measfile import read_measure
from .lisfile import scan_lis
from .touchstone import read_touchstone

__all__ = ["OutputFile", "Hint", "find_outputs", "hints_from_deck", "sweep_units_from_deck", "measure_types_from_deck",
           "load_run", "run_parts", "is_run_file",
           "RunDataset", "RunSet", "load_output", "stats", "check_spec", "export_csv", "export_measures_csv"]

OutputFile = namedtuple("OutputFile", "path suffix number kind format")
Hint = namedtuple("Hint", "kind xname n_sweep statement")

# measure files: HSPICE .mt# .ms# .ma#; HSPICE RF user guide: .mb# (HB), .mp# (HBNOISE), .mpn# (PHASENOISE, HB),
# .msnpn# (PHASENOISE, SN), .msnptn# (PTDNOISE, SN) -- the RF ones assumed to have the .mt# layout
_MEAS_KIND = {"mt": "tran", "ms": "dc", "ma": "ac", "mb": "hb", "mp": "pn", "mpn": "pn", "msnpn": "snpn",
              "msnptn": "snptn"}
# other result names listed (not parsed) -- reference notes section F and RF guide section 1
_OTHER = {"st", "pa", "ic", "op", "dp", "dm", "am", "ds", "mcs", "pz", "tf", "a2d", "gr", "msn", "wdb", "nw"}
_MC_DIR = re.compile(r"^(.*)__mc(\d+)-(\d+)$")


# --------------------------------------------------------------------------------------- discovery
def find_outputs(run_dir, stem):
    """Result files of `stem` in run_dir, ordered by (kind, number, name)."""
    run_dir = str(run_dir)
    try:
        names = sorted(os.listdir(run_dir))
    except OSError as e:
        raise ResultError("%s: cannot list the run directory: %s" % (run_dir, e))
    out = []
    pre = stem + "."
    for name in names:
        if not name.startswith(pre):
            continue
        path = os.path.join(run_dir, name)
        if not os.path.isfile(path):
            continue
        suffix = name[len(pre):]
        low = suffix.lower()
        if "." in suffix:
            m = re.match(r"^(m[tsa])(\d+)[^.]*\.csv$", low)
            if m:
                out.append(OutputFile(path, suffix, int(m.group(2)), _MEAS_KIND[m.group(1)], "measure-csv"))
            continue                                            # another stem (stem.x.tr0) or a temporary file
        if low in ("sp", "tmp") or low.endswith("tmp_synth"):
            continue
        if low == "lis":
            out.append(OutputFile(path, suffix, None, "lis", "lis"))
            continue
        m = re.match(r"^s(\d+)p(\d*)$", low)                # .s2p, .S2P0 (HBLSP small-signal)
        if m:
            out.append(OutputFile(path, suffix, int(m.group(2)) if m.group(2) else None, "sparam", "touchstone"))
            continue
        letters, num = split_suffix(low)
        if letters in _MEAS_KIND and num is not None:
            out.append(OutputFile(path, suffix, num, _MEAS_KIND[letters], "measure"))
        elif letters == "sc" and num is not None:
            out.append(OutputFile(path, suffix, num, "lin", "smodel"))
        elif letters.startswith("print") or letters in ("p2d", "citi"):
            # .PRINT tables (.printtr0, .printhb0, .printpn0 / .printsnpn0 ...), .p2d#, .citi#: layout not
            # documented, listed as text for the viewer
            base = letters[5:] if letters.startswith("print") else letters
            kind = {"p2d": "hblsp", "citi": "lin"}.get(base, kind_from_suffix(base) if base else "print")
            out.append(OutputFile(path, suffix, num, kind, "text"))
        elif low == "csv":
            out.append(OutputFile(path, suffix, None, "csv", "csv"))
        elif num is not None and is_post_file(path):
            out.append(OutputFile(path, suffix, num, kind_from_suffix(low), "ascii"))
        elif num is not None and letters in WAVE_SUFFIXES:
            out.append(OutputFile(path, suffix, num, kind_from_suffix(low), "unreadable"))
        elif letters in _OTHER or num is not None:
            out.append(OutputFile(path, suffix, num, letters, "other"))
    out.sort(key=lambda f: (f.kind, -1 if f.number is None else f.number, os.path.basename(f.path)))
    return out


# ------------------------------------------------------------------------------------------ deck hints
def _logical_lines(text):
    """Logical lines of a deck: the first (title) line dropped, comments dropped, `+` lines joined."""
    out = []
    for k, raw in enumerate(text.splitlines()):
        if k == 0:
            continue
        s = raw.strip()
        if not s or s.startswith("*"):
            continue
        s = re.sub(r"(^|\s)\$.*$", "", s).strip()            # `$` comment
        if not s:
            continue
        if s.startswith("+"):
            if out:
                out[-1] += " " + s[1:].strip()
            continue
        out.append(s)
    return out


def _is_num(tok):
    if tok[:1] in ("'", '"', "{"):
        return True
    try:
        parse_eng(tok)
        return True
    except ValueError:
        return False


def _data_columns(lines):
    """{data name: number of columns} of the .DATA blocks (inline and MER/LAM forms)."""
    out = {}
    for s in lines:
        toks = re.sub(r"\s*=\s*", "=", s).split()
        if not toks or toks[0].lower() != ".data" or len(toks) < 2:
            continue
        name, rest = toks[1].lower(), toks[2:]
        if rest and rest[0].lower() in ("mer", "lam"):
            out[name] = sum(1 for t in rest if "=" in t and t.split("=")[0].lower() not in ("file", "out"))
        else:
            n = 0
            for t in rest:
                if _is_num(t) or "=" in t:
                    break
                n += 1
            out[name] = n
    return out


def _outer(toks, data):
    """Sweep values per table implied by a SWEEP clause: int, or None when unknown."""
    low = [t.lower() for t in toks]
    if "sweep" not in low:
        return 0
    clause = low[low.index("sweep") + 1:]
    if clause and clause[0].startswith("data="):
        n = data.get(clause[0][5:])
        return n if n else None
    return 1


def _deck_lines(deck_path):
    try:
        with open(str(deck_path), "r", encoding="latin-1") as fh:
            text = fh.read()
    except (IOError, OSError) as e:
        raise ResultError("%s: cannot read the deck: %s" % (deck_path, e))
    return _logical_lines(text)


def sweep_units_from_deck(deck_path):
    """{lower-case name: unit} of the names a sweep of the tool's deck can carry a unit for: every top-level
    independent source (an element line outside .SUBCKT/.MACRO ... .ENDS, before .END) named V... -> 'V',
    I... -> 'A', and TEMP -> '°C'. A name defined by .PARAM as well is left out (which one the sweep means is
    not known here). Any other sweep variable has no unit known to the tool."""
    lines = _deck_lines(deck_path)
    out = OrderedDict([("temp", "°C")])
    params, depth, in_data = set(), 0, False
    for s in lines:
        toks = re.sub(r"\s*=\s*", "=", s).split()
        head = toks[0].lower()
        if in_data:
            in_data = head != ".enddata"
            continue
        if head == ".data":
            in_data = True
        elif head in (".subckt", ".macro"):
            depth += 1
        elif head in (".ends", ".eom"):
            depth = max(0, depth - 1)
        elif head == ".end":
            break
        elif head in (".param", ".parameter", ".parameters"):
            params.update(t.split("=")[0].lower() for t in toks[1:] if "=" in t)
        elif depth == 0 and head[:1] in ("v", "i"):
            out.setdefault(head, "V" if head[0] == "v" else "A")
    for p in params:
        if p != "temp":
            out.pop(p, None)
    return out


def hints_from_deck(deck_path):
    """[Hint(kind, xname, n_sweep, statement)] in statement order from the tool's deck.

    xname: name of the independent variable as expected in the header ('time', 'hertz', the first DC
    sweep variable) or None when unknown; n_sweep: sweep values per table (int), None = unknown.
    """
    lines = _deck_lines(deck_path)
    data = _data_columns(lines)
    hints = []
    for s in lines:
        norm = re.sub(r"\s*=\s*", "=", s)
        toks = norm.split()
        head = toks[0].lower()
        rest = toks[1:]
        low = [t.lower() for t in rest]
        if head == ".tran":
            if low and low[0].startswith("data=") and "sweep" not in low:
                n = None
            else:
                n = _outer(rest, data)
            hints.append(Hint("tran", "time", n, s))
        elif head == ".ac":
            if low and low[0].startswith("data=") and "sweep" not in low:
                n = None
            else:
                n = _outer(rest, data)
            hints.append(Hint("ac", "hertz", n, s))
        elif head == ".dc":
            if not low:
                continue
            if low[0].startswith(("data=", "monte=")):
                hints.append(Hint("dc", None, None, s))
                continue
            xname = low[0]
            tail = low[1:]
            if "sweep" in tail:
                n = _outer(rest[1:], data)
            elif any(t.startswith("monte=") for t in tail):
                n = 1
            else:
                n = 0
                for t in tail:
                    if t in ("lin", "dec", "oct", "poi") or "=" in t or _is_num(t):
                        continue
                    n = 1                                   # a second sweep variable
                    break
            hints.append(Hint("dc", xname, n, s))
    return hints


# ------------------------------------------------------------------------------------------- one run
class RunDataset(Dataset):
    """Dataset of one run directory, with `warnings` and `info` (lis, files, measure tables, hints)."""

    def __init__(self, label="", path=None, tables=None, scalars=None):
        Dataset.__init__(self, label, path, tables, scalars)
        self.warnings = []
        self.info = {"lis": None, "files": [], "measures": OrderedDict(), "hints": [], "text_files": []}


def _open_with_hints(f, hints):
    """Try the matching deck hint(s), then no hint; returns (table, error message or None)."""
    same = [h for h in hints if h.kind == f.kind]
    order = []
    if same:
        idx = f.number if f.number is not None and f.number < len(same) else (0 if len(same) == 1 else None)
        if idx is not None:
            order.append(same[idx])
        order += [h for h in same if h not in order]
    order.append(None)
    last = None
    for h in order:
        try:
            if h is None:
                return open_post(f.path, kind=f.kind)[0], None
            tab = open_post(f.path, kind=f.kind, xname=h.xname, n_sweep=h.n_sweep)[0]
            if h.kind == "dc" and h.xname:
                tab.info["deck_sweep"] = h.xname             # the deck's .DC sweep variable (lower case)
            return tab, None
        except ResultError as e:
            last = str(e)
    return None, last


def _apply_sweep_units(tab, units):
    """Unit of the sweep variable (tab.sweep_unit) and of the x axis from the deck.

    x of a .DC table: when the file's x name is not the deck's sweep variable (tab.info['deck_sweep'], set by
    _open_with_hints; HSPICE writes `VOLTS` for `.DC vin ...`, observed 2026-12-12), the unit is the one of the
    deck's sweep variable ('' when the deck gives none, e.g. a .PARAM); otherwise a swept x without unit takes
    the unit of its name."""
    if tab.sweep_name and "," not in tab.sweep_name:
        tab.sweep_unit = units.get(tab.sweep_name.strip().lower(), tab.sweep_unit)
    deck_x = getattr(tab, "info", {}).get("deck_sweep")
    if deck_x and str(tab.xname).strip().lower() != deck_x:
        tab.xunit = units.get(deck_x, "")
    elif not tab.xunit:
        tab.xunit = units.get(str(tab.xname).strip().lower(), "")


_MEAS_FAMILY = (("tran", "mt", ".TRAN"), ("ac", "ma", ".AC"), ("dc", "ms", ".DC"))


def measure_types_from_deck(deck_path):
    """Analysis types ('tran', 'ac', 'dc', ...) of the active .MEASURE / .MEAS lines of the tool's deck."""
    out = set()
    for s in _deck_lines(deck_path):
        toks = s.split()
        if toks[0].lower() in (".measure", ".meas") and len(toks) > 1:
            out.add(toks[1].lower())
    return out


def _missing_measure_files(stem, files, hints, mtypes):
    """Warnings for statements whose measure file is missing: a deck with n statements of one analysis type and
    .MEASURE lines of that type should give n measure files of that family (.mt0 .. .mt<n-1> for .TRAN, .ma# for
    .AC, .ms# for .DC). File number k is assumed to belong to the k-th statement (HSPICE simulation guide
    B-2008.09: two .TRAN statements give mt0/tr0 and mt1/tr1; not checked on the installed version)."""
    out = []
    for kind, letters, word in _MEAS_FAMILY:
        stmts = [h for h in hints if h.kind == kind]
        if kind not in mtypes or not stmts:
            continue
        present = sorted(set(f.number for f in files if f.format == "measure" and f.number is not None
                             and split_suffix(f.suffix)[0] == letters))
        if len(present) >= len(stmts):
            continue
        found = " ".join("%s.%s%d" % (stem, letters, n) for n in present) or "none"
        for k, h in enumerate(stmts):
            if k in present:
                continue
            text = h.statement if len(h.statement) <= 60 else h.statement[:57] + "..."
            out.append("%s.%s%d missing: the deck has %d %s statement(s) and .MEASURE %s lines, measure files "
                       "found: %s; the measures of statement %d (%s) are not available (file number = statement "
                       "order assumed)" % (stem, letters, k, len(stmts), word, kind.upper(), found, k + 1, text))
    return out


def _row_value(vals):
    vals = [float("nan") if v is None else float(v) for v in vals]
    return vals[0] if len(vals) == 1 else vals


_PART_DECK = r"__p([2-9]|[1-9]\d+)\.sp$"       # <stem>__p<k>.sp, k >= 2 without leading zeros


def run_parts(run_dir, stem):
    """[(part index, file stem)] of one run directory in part order: part 1 (<stem>) always, part k >= 2
    (<stem>__p<k>) only when its deck <stem>__p<k>.sp exists (deck.write_run writes one deck per part)."""
    out = [(1, stem)]
    pat = re.compile("^" + re.escape(stem) + _PART_DECK)
    try:
        names = os.listdir(str(run_dir))
    except OSError:
        return out
    ks = sorted(int(m.group(1)) for m in (pat.match(n) for n in names)
                if m and os.path.isfile(os.path.join(str(run_dir), m.group(0))))
    return out + [(k, "%s__p%d" % (stem, k)) for k in ks]


def is_run_file(name, stem):
    """True for a file name of any part of a run of `stem`: <stem>.<suffix> or <stem>__p<k>.<suffix>."""
    return re.match(r"^%s(?:__p\d+)?\.." % re.escape(stem), name, re.S) is not None


def _deck_facts(ds, deck):
    """(hints, sweep units, .MEASURE types) of one part's deck; empty when the deck is missing."""
    if not os.path.isfile(deck):
        return [], {}, set()
    try:
        hints = hints_from_deck(deck)
    except ResultError as e:
        ds.warnings.append(str(e))
        return [], {}, set()
    try:
        units = sweep_units_from_deck(deck)
        mtypes = measure_types_from_deck(deck)
    except ResultError:                                      # already reported by hints_from_deck
        units, mtypes = {}, set()
    return hints, units, mtypes


def load_run(run_dir, stem, label=None):
    """RunDataset of one run directory (see the module docstring). Never raises for a bad file.

    The parts of a run (deck.write_run: <stem>.sp, <stem>__p2.sp, ...; run_parts) are loaded into one dataset in
    part order. A file number of part k counts on from the files of the same kind in the parts before it (part 2's
    .tr0 after part 1's .tr0 is number 1), so tables and scalars are named as if all statements had been in one
    deck: tables 'tran', 'tran#1'; the measures of part 2's .mt0 as those of an .mt1 ('trise#1' when part 1's .mt0
    has trise too). Measure tables (info['measures']) are keyed by file name (rc.mt0, rc__p2.mt0).
    info: 'lis' (part 1's listing facts), 'files' (every part), 'hints' (part 1's deck), 'measures', 'text_files',
    'parts' [{'index', 'stem', 'deck' (path or None), 'lis' (listing facts or None), 'files', 'hints'}]."""
    run_dir = str(run_dir)
    ds = RunDataset(label if label is not None else os.path.basename(os.path.normpath(run_dir)), path=run_dir)
    ds.info["parts"] = []
    seen_kind = set()
    sweep_of = {}
    per_file = []                                            # (kind, number over the parts, {name: value})
    offsets = {}                                             # kind -> numbers used by the parts before
    for index, pstem in run_parts(run_dir, stem):
        files = find_outputs(run_dir, pstem)
        deck = os.path.join(run_dir, pstem + ".sp")
        hints, sweep_units, mtypes = _deck_facts(ds, deck)
        rec = {"index": index, "stem": pstem, "deck": deck if os.path.isfile(deck) else None, "lis": None,
               "files": files, "hints": hints}
        ds.info["parts"].append(rec)
        ds.info["files"] += files
        ds.info["text_files"] += [f.path for f in files if f.format == "text"]
        if index == 1:
            ds.info["hints"] = hints
        off = dict(offsets)

        def num(f):
            return None if f.number is None else f.number + off.get(f.kind, 0)
        for f in files:
            if f.format == "ascii":
                try:
                    tab, err = _open_with_hints(f, hints)
                except Exception as e:                       # never crash a run load
                    tab, err = None, "%s: %s" % (type(e).__name__, e)
                if tab is None:
                    known = f.kind in ("tran", "dc", "ac")
                    ds.warnings.append("%s: %s%s" % (os.path.basename(f.path), "" if known else "not readable yet: ",
                                                     err))
                    continue
                name = f.kind if f.kind not in seen_kind else "%s#%d" % (f.kind, num(f))
                seen_kind.add(f.kind)
                tab.analysis = name
                _apply_sweep_units(tab, sweep_units)
                ds.tables.append(tab)
                ds.warnings += ["%s: %s" % (os.path.basename(f.path), w) for w in tab.warnings]
                if tab.sweep_name:
                    sweep_of[(f.kind, num(f))] = tab.sweep_name.split(",")
            elif f.format == "unreadable":
                ds.warnings.append("%s: not an ASCII post file (binary or other format); set .option post=2 "
                                   "post_version=2001 (the tool's default) and rerun" % os.path.basename(f.path))
            elif f.format == "touchstone":
                try:
                    tds = read_touchstone(f.path)
                except Exception as e:
                    ds.warnings.append("%s: %s" % (os.path.basename(f.path), e))
                    continue
                for t in tds.tables:
                    base = t.analysis
                    k, name = 1, base
                    while ds.table(name) is not None:
                        name = "%s#%d" % (base, k)
                        k += 1
                    t.analysis = name
                    ds.tables.append(t)
        # measures
        for f in files:
            if f.format not in ("measure", "measure-csv"):
                continue
            try:
                mt = read_measure(f.path, sweep_names=sweep_of.get((f.kind, num(f))))
            except Exception as e:
                ds.warnings.append("%s: %s" % (os.path.basename(f.path), e))
                continue
            ds.info["measures"][os.path.basename(f.path)] = mt
            ds.warnings += ["%s: %s" % (os.path.basename(f.path), w) for w in mt.warnings if "failed value" not in w]
            vals = OrderedDict()
            for c in mt.measure_columns:
                j = mt.columns.index(c)
                vals[c] = _row_value([r[j] for r in mt.rows]) if mt.rows else float("nan")
            per_file.append((f.kind, num(f), vals))
        if hints:
            ds.warnings += _missing_measure_files(pstem, files, hints, mtypes)
        # listing
        for f in files:
            if f.format == "lis":
                try:
                    li = scan_lis(f.path)
                except Exception as e:
                    ds.warnings.append("%s: %s" % (os.path.basename(f.path), e))
                    continue
                rec["lis"] = li
                if index == 1:
                    ds.info["lis"] = li
                if li.status in ("error", "aborted", "empty"):
                    ds.warnings.append("%s: listing status %s (%d errors, %d warnings, %d x job concluded)"
                                       % (os.path.basename(f.path), li.status, li.n_errors, li.n_warnings,
                                          li.concluded))
        # numbers of this part: its statements of a kind (deck) or its highest file number + 1, whichever is more
        used = {}
        for h in hints:
            used[h.kind] = used.get(h.kind, 0) + 1
        for f in files:
            if f.number is not None:
                used[f.kind] = max(used.get(f.kind, 0), f.number + 1)
        for kind, n in used.items():
            offsets[kind] = off.get(kind, 0) + n
    owners = {}
    for kind, num_, vals in per_file:
        for n in vals:
            owners.setdefault(n, []).append((kind, num_))
    for kind, num_, vals in per_file:
        for n, v in vals.items():
            own = owners[n]
            kinds = set(k for k, _ in own)
            key = n
            if len(kinds) > 1:
                key = "%s:%s" % (kind, n)
            nums = sorted(x for k, x in own if k == kind)
            if num_ != nums[0]:
                key = "%s#%d" % (key, num_)
            ds.scalars[key] = v
    return ds


# -------------------------------------------------------------------------------------- several runs
def stats(values):
    """dict(n, n_failed, mean, std (ddof=1), min, max, median) of values; None/NaN count as failed."""
    arr = np.array([np.nan if v is None else float(v) for v in (values if values is not None else [])], dtype=float)
    ok = arr[np.isfinite(arr)]
    nan = float("nan")
    return {
        "n": int(ok.size), "n_failed": int(arr.size - ok.size),
        "mean": float(ok.mean()) if ok.size else nan,
        "std": float(ok.std(ddof=1)) if ok.size > 1 else nan,
        "min": float(ok.min()) if ok.size else nan,
        "max": float(ok.max()) if ok.size else nan,
        "median": float(np.median(ok)) if ok.size else nan,
    }


def check_spec(value, lo=None, hi=None):
    """'pass' if lo <= value <= hi (None = open bound), 'fail' otherwise, 'n/a' without a bound.

    A missing or failed value (None, NaN, not a number) with a bound set is a 'fail': the specification is not
    demonstrated. This is the one rule of the tool; the viewer's Measures tab uses it too (compute.spec_status)."""
    if lo is None and hi is None:
        return "n/a"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "fail"
    if math.isnan(v):
        return "fail"
    if lo is not None and v < float(lo):
        return "fail"
    if hi is not None and v > float(hi):
        return "fail"
    return "pass"


def _natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


class RunSet(object):
    """Runs of one output directory: `runs` {label: RunDataset} in label order, `chunks` {label: [(first, last,
    RunDataset)]} for Monte Carlo chunk directories, `warnings`."""

    stats = staticmethod(stats)
    check_spec = staticmethod(check_spec)

    def __init__(self, output_dir, stem, runs, chunks, warnings=None):
        self.output_dir = output_dir
        self.stem = stem
        self.runs = runs
        self.chunks = chunks
        self.warnings = list(warnings or [])

    @property
    def labels(self):
        return list(self.runs.keys())

    def measure_table(self):
        """(measure_names, run_labels, array[len(names), len(labels)]) of the unswept (scalar) measures; NaN
        where a run has no such scalar value."""
        names = []
        for ds in self.runs.values():
            for n, v in ds.scalars.items():
                if not isinstance(v, list) and n not in names:
                    names.append(n)
        labels = self.labels
        arr = np.full((len(names), len(labels)), np.nan)
        for j, lab in enumerate(labels):
            sc = self.runs[lab].scalars
            for i, n in enumerate(names):
                v = sc.get(n)
                if v is not None and not isinstance(v, list):
                    arr[i, j] = float(v)
        return names, labels, arr

    def monte_table(self, measure):
        """{run label: 1-D array of `measure` over the Monte Carlo samples}. With chunk directories the samples
        come from the chunks in order of their first sample; otherwise from the run's own per-row list."""
        out = OrderedDict()
        for lab in self.labels:
            segs = self.chunks.get(lab)
            if segs:
                parts, expect = [], None
                for first, last, ds in segs:
                    v = ds.scalars.get(measure)
                    if v is None:
                        self.warnings.append("%s__mc%d-%d: no measure %r" % (lab, first, last, measure))
                        v = [float("nan")] * (last - first + 1)
                    v = v if isinstance(v, list) else [v]
                    if len(v) != last - first + 1:
                        self.warnings.append("%s__mc%d-%d: %d samples of %r, %d expected"
                                             % (lab, first, last, len(v), measure, last - first + 1))
                    if expect is not None and first != expect:
                        self.warnings.append("%s: Monte Carlo chunks are not contiguous (sample %d follows %d)"
                                             % (lab, first, expect - 1))
                    expect = last + 1
                    parts.append(np.asarray(v, dtype=float))
                out[lab] = np.concatenate(parts) if parts else np.zeros(0)
            else:
                v = self.runs[lab].scalars.get(measure)
                if isinstance(v, list):
                    out[lab] = np.asarray(v, dtype=float)
        return out


def load_output(output_dir, stem):
    """RunSet over every run sub-directory of output_dir that holds results of `stem`."""
    output_dir = str(output_dir)
    try:
        subs = sorted((d for d in os.listdir(output_dir) if os.path.isdir(os.path.join(output_dir, d))), key=_natural)
    except OSError as e:
        raise ResultError("%s: cannot list the output directory: %s" % (output_dir, e))
    runs, chunks, warns = OrderedDict(), {}, []
    pending = []
    for d in subs:
        path = os.path.join(output_dir, d)
        try:
            has = bool(find_outputs(path, stem))
        except ResultError as e:
            warns.append(str(e))
            continue
        if not has:
            continue
        m = _MC_DIR.match(d)
        if m:
            pending.append((m.group(1), int(m.group(2)), int(m.group(3)), path, d))
            continue
        runs[d] = load_run(path, stem, label=d)
    for parent, first, last, path, d in pending:
        if parent not in runs:
            runs[parent] = RunDataset(parent, path=os.path.join(output_dir, parent))
        chunks.setdefault(parent, []).append((first, last, load_run(path, stem, label=d)))
    for parent in chunks:
        chunks[parent].sort(key=lambda c: (c[0], c[1]))
    runs = OrderedDict((k, runs[k]) for k in sorted(runs, key=_natural))
    return RunSet(output_dir, stem, runs, chunks, warns)


RunSet.load = staticmethod(load_output)


# ------------------------------------------------------------------------------------------- exports
def _atomic_text(path, text):
    path = str(path)
    tmp = path + ".tmp_export"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _label(name, unit):
    return "%s [%s]" % (name, unit) if unit else name


def _r(v):
    return repr(float(v))


def export_csv(path, waveforms):
    """Waveforms to CSV. A common x (same values in every waveform) gives one x column, otherwise x/y column
    pairs (shorter columns padded with empty cells). Complex y -> '<name> (re)' and '<name> (im)'.
    Numbers are written with repr() so they read back bit-exact."""
    waves = list(waveforms)
    if not waves:
        raise ResultError("export_csv: no waveforms to write")
    common = all(w.x.size == waves[0].x.size and np.array_equal(w.x, waves[0].x) for w in waves[1:])
    head, cols = [], []
    if common:
        head.append(_label(waves[0].xname or "x", waves[0].xunit))
        cols.append([_r(v) for v in waves[0].x])
    for w in waves:
        if not common:
            head.append(_label(w.xname or "x", w.xunit) + " (" + w.name + ")")
            cols.append([_r(v) for v in w.x])
        if w.is_complex:
            head += [_label(w.name, w.unit) + " (re)", _label(w.name, w.unit) + " (im)"]
            cols += [[_r(v) for v in w.y.real], [_r(v) for v in w.y.imag]]
        else:
            head.append(_label(w.name, w.unit))
            cols.append([_r(v) for v in w.y])
    n = max(len(c) for c in cols)
    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="\n")
    wr.writerow(head)
    for k in range(n):
        wr.writerow([c[k] if k < len(c) else "" for c in cols])
    _atomic_text(path, buf.getvalue())


def _spec(specs, name):
    s = (specs or {}).get(name)
    if s is None:
        return None, None
    if isinstance(s, dict):
        return s.get("lo"), s.get("hi")
    return s[0], s[1]


def export_measures_csv(path, runset, specs=None):
    """Long-format CSV of every measure of every run: measure, run, kind (scalar|monte), n, n_failed, value
    (scalar value or Monte Carlo mean), std, min, max, median, lo, hi, result. `specs` {measure: (lo, hi)} or
    {measure: {'lo':, 'hi':}}; result = check_spec of the value (scalar: a failed value with a bound is a fail; a
    run without the measure or with per-sample values is n/a here, as in the viewer) or of min and max (monte: fail if any sample is outside or
    failed, or no sample is there)."""
    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="\n")
    wr.writerow(["measure", "run", "kind", "n", "n_failed", "value", "std", "min", "max", "median", "lo", "hi",
                 "result"])
    names, labels, arr = runset.measure_table()
    fmt = lambda v: "" if v is None or (isinstance(v, float) and math.isnan(v)) else repr(float(v))
    for i, n in enumerate(names):
        lo, hi = _spec(specs, n)
        for j, lab in enumerate(labels):
            v = arr[i, j]
            ok = not math.isnan(v)
            sv = runset.runs[lab].scalars.get(n, [])                 # absent, or per sample (monte rows): n/a
            res = "n/a" if isinstance(sv, list) else check_spec(v, lo, hi)
            wr.writerow([n, lab, "scalar", 1 if ok else 0, 0 if ok else 1, fmt(v), "", fmt(v), fmt(v), fmt(v),
                         fmt(lo), fmt(hi), res])
    monte_names = []
    for lab in labels:
        for n, v in runset.runs[lab].scalars.items():
            if isinstance(v, list) and n not in monte_names:
                monte_names.append(n)
    for segs in runset.chunks.values():
        for _, _, ds in segs:
            for n, v in ds.scalars.items():
                if isinstance(v, list) and n not in monte_names:
                    monte_names.append(n)
    for n in monte_names:
        lo, hi = _spec(specs, n)
        for lab, vals in runset.monte_table(n).items():
            st = stats(vals)
            res = "n/a"
            if lo is not None or hi is not None:
                res = "fail" if (st["n_failed"] or not st["n"] or "fail" in (check_spec(st["min"], lo, hi),
                                                                         check_spec(st["max"], lo, hi))) else "pass"
            wr.writerow([n, lab, "monte", st["n"], st["n_failed"], fmt(st["mean"]), fmt(st["std"]), fmt(st["min"]),
                         fmt(st["max"]), fmt(st["median"]), fmt(lo), fmt(hi), res])
    _atomic_text(path, buf.getvalue())
