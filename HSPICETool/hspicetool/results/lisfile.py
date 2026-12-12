"""
lisfile.py -- streaming scan of an HSPICE listing (.lis): status, errors, warnings, a few facts.

Markers (HSPICE manuals, as summarised in the reference notes, sections F and G):
  `***** job concluded` ends every run/sweep section; `**error**` and `**warning**` start messages;
  analysis banners look like `****** transient analysis tnom= ... temp= ...`; the CPU summary has
  `total cpu time ...`; `job started at` / `job ended at`. There is no documented "aborted" string:
  a listing counts as aborted when it holds no `job concluded`, or when an analysis banner follows
  the last `job concluded` (a section that never finished).
The file is read line by line (never whole). Messages keep up to 6 lines (the marker line and the
non-blank lines after it until a blank line, a banner or the next marker); at most 200 errors and
200 warnings are kept, the totals are always counted.

Measures echoed in analysis sections are recognised only in the plain form
`name= value [targ= v] [trig= v] ...` (value a number with an optional SPICE suffix, or `failed`);
anything else is left alone -- the measure files are authoritative.
Title: the first line that starts with a single `*` (the echoed netlist title line); UNVERIFIED.
"""
import re

from ..units import parse_eng
from .postfile import ResultError

__all__ = ["LisInfo", "scan_lis"]

_ERR = re.compile(r"\*\*\s*error\s*\*\*", re.IGNORECASE)
_WARN = re.compile(r"\*\*\s*warning\s*\*\*", re.IGNORECASE)
_CONCLUDED = re.compile(r"job\s+concluded", re.IGNORECASE)
_BANNER = re.compile(r"^\s*\*{3,}.*\banalysis\b", re.IGNORECASE)
_STARS = re.compile(r"^\s*\*{3,}")
_TIME = re.compile(r"(total\s+cpu\s+time|total\s+elapsed\s+time|elapsed\s+time|job\s+started\s+at|job\s+ended\s+at)",
                   re.IGNORECASE)
_TITLE = re.compile(r"^\*(?!\*)\s*(\S.*)$")
_DOT_TITLE = re.compile(r"^\s*\.title\s+(.*)$", re.IGNORECASE)
_INPUT = re.compile(r"input\s+file:\s*(.*)$", re.IGNORECASE)
_MEAS = re.compile(r"^\s*([A-Za-z_][\w#.$]*)\s*=\s*(\S+)((?:\s+(?:targ|trig|at|from|to|when)\s*=\s*\S+)*)\s*$",
                   re.IGNORECASE)
_CAP = 200
_CONTEXT = 6


class LisInfo(object):
    """Facts of one listing. errors/warnings: [(line number, text)], totals in n_errors/n_warnings."""

    def __init__(self, path):
        self.path = path
        self.n_lines = 0
        self.concluded = 0
        self.errors = []
        self.warnings = []
        self.n_errors = 0
        self.n_warnings = 0
        self.aborted = False
        self.title = ""
        self.input_file = ""
        self.times = []                 # raw lines: total cpu time, elapsed, job started/ended
        self.measures = []              # (name, value or None, line number)
        self.open_section = False

    @property
    def empty(self):
        return self.n_lines == 0

    @property
    def status(self):
        """'empty', 'error', 'aborted', 'warning' or 'ok'."""
        if self.empty:
            return "empty"
        if self.n_errors:
            return "error"
        if self.aborted:
            return "aborted"
        if self.n_warnings:
            return "warning"
        return "ok"

    def measure_dict(self):
        """{name: [values in listing order]}."""
        out = {}
        for n, v, _ in self.measures:
            out.setdefault(n, []).append(v)
        return out

    def __repr__(self):
        return "LisInfo(%r, %s, concluded=%d, errors=%d, warnings=%d)" % (self.path, self.status, self.concluded,
                                                                          self.n_errors, self.n_warnings)


def _meas_value(tok):
    if tok.lower() == "failed":
        return True, None
    try:
        return True, parse_eng(tok)
    except ValueError:
        return False, None


def scan_lis(path):
    """Scan a listing line by line -> LisInfo."""
    path = str(path)
    info = LisInfo(path)
    try:
        fh = open(path, "r", encoding="latin-1")
    except (IOError, OSError) as e:
        raise ResultError("%s: cannot open: %s" % (path, e))
    pending = None                      # [kind, line number, [lines]]
    in_analysis = False

    def flush():
        kind, ln, lines = pending
        text = "\n".join(lines)
        if kind == "error":
            info.n_errors += 1
            if len(info.errors) < _CAP:
                info.errors.append((ln, text))
        else:
            info.n_warnings += 1
            if len(info.warnings) < _CAP:
                info.warnings.append((ln, text))

    with fh:
        for ln, raw in enumerate(fh, 1):
            line = raw.rstrip("\r\n")
            info.n_lines = ln
            s = line.strip()
            is_err, is_warn = bool(_ERR.search(line)), bool(_WARN.search(line))
            if pending is not None:
                if s and not (is_err or is_warn) and not _STARS.match(line) and len(pending[2]) < _CONTEXT:
                    pending[2].append(s)
                    continue
                flush()
                pending = None
            if is_err or is_warn:
                pending = ["error" if is_err else "warning", ln, [s]]
                continue
            if _CONCLUDED.search(line):
                info.concluded += 1
                info.open_section = False
                in_analysis = False
                continue
            if _BANNER.match(line):
                info.open_section = True
                in_analysis = True
                continue
            if _TIME.search(line):
                info.times.append(s)
                continue
            if not info.input_file:
                m = _INPUT.search(line)
                if m:
                    info.input_file = m.group(1).strip()
                    continue
            if not info.title:
                m = _DOT_TITLE.match(line) or _TITLE.match(line)
                if m:
                    info.title = m.group(1).strip()
                    continue
            if in_analysis:
                m = _MEAS.match(line)
                if m:
                    ok, v = _meas_value(m.group(2))
                    if ok:
                        info.measures.append((m.group(1), v, ln))
    if pending is not None:
        flush()
    info.aborted = info.n_lines > 0 and (info.concluded == 0 or info.open_section)
    return info
