"""
results.py -- the result files of an XA EM/IR run: which there are and what their names say (no Qt, no numpy).

Phase II writes one text table per net and analysis, the ASCII violation map: <prefix>-<net>_<analysis>.ascii, or
<prefix>_<analysis>.ascii for all nets in one file. The analysis is read from the right, because a net name may hold
'_' and '-'. Other files of the run are ignored. asciimap.py reads the tables.

    find(folder, prefix)       -> Found: `files`, a sorted list of Result, and `unknown`, the .ascii files that do not
                                  fit, each with the reason
    partners(files, result)    the files that can add to a table what it lacks, the preferred one first
    default_folder(setup)      the output folder of the last run of a setup
    check(folder, out)         read every map and report on it, for the command line and the window; needs numpy
"""
import os
import re
import time
from collections import namedtuple
from dataclasses import dataclass

from . import core
from . import xa as XA
from .core import FlowError

__all__ = ["ANALYSES", "DBU_PER_UM", "EM", "IRD", "SUFFIX", "Analysis", "Result", "Found", "find",
           "partners", "default_folder", "check"]

EM, IRD = "em", "ird"                         # the two kinds of tables, named as in the RA Tcl command of the columns
SUFFIX = ".ascii"
DBU_PER_UM = 10000                            # coordinates of the tables are integers in units of 1e-4 um


@dataclass(frozen=True)
class Analysis:
    name: str                                 # as in the file name
    kind: str
    note: str
    verified: bool = True
    source: str = "EMIR p. 273"


ANALYSES = (Analysis("vmax", IRD, "IR drop"),
            Analysis("imax", EM, "electromigration"),
            Analysis("irms", EM, "electromigration"),
            Analysis("iabs", EM, "electromigration"),
            Analysis("iavg", EM, "electromigration"),
            Analysis("acpc", EM, "electromigration"))
_BY_NAME = dict((a.name, a) for a in ANALYSES)
PARTNERS = {IRD: ("imax", "irms", "iavg", "iabs", "acpc"), EM: ("vmax",)}         # kind of a table -> its partners

Result = namedtuple("Result", "path net analysis kind size")            # net '': one file for all nets; size in bytes
Found = namedtuple("Found", "files unknown")                            # unknown: [(path, reason)]


def _parts(name, prefix):
    """(net, Analysis) of a file name; FlowError with the reason when it does not fit."""
    if core.has_control(name):
        raise FlowError("the name holds a control character or a byte that cannot be decoded")
    head, _, last = name[:-len(SUFFIX)].rpartition("_")
    if last not in _BY_NAME:
        raise FlowError("'%s' is not an analysis (known: %s)" % (last, ", ".join(a.name for a in ANALYSES)))
    if head == prefix:
        return "", _BY_NAME[last]
    if not head.startswith(prefix + "-") or head == prefix + "-":
        raise FlowError("the name does not begin with '%s-<net>_' or '%s_'" % (prefix, prefix))
    return head[len(prefix) + 1:], _BY_NAME[last]


def find(folder, prefix=XA.PREFIX):
    """The violation maps of a folder, sorted by net and then in the order of ANALYSES. Only names and sizes are read.
    FlowError when the folder cannot be read."""
    folder = os.path.abspath(folder)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(SUFFIX))
    except OSError as e:
        raise FlowError("the result folder %s cannot be read: %s" % (folder, e.strerror or e))
    files, unknown = [], []
    for name in names:
        path = os.path.join(folder, name)
        try:
            net, analysis = _parts(name, prefix)
            if not os.path.isfile(path):
                raise FlowError("not a file")
            files.append(Result(path, net, analysis.name, analysis.kind, os.path.getsize(path)))
        except (FlowError, OSError) as e:
            unknown.append((path, str(e)))
    order = [a.name for a in ANALYSES]
    return Found(sorted(files, key=lambda r: (r.net, order.index(r.analysis), r.path)), unknown)


def partners(files, result):
    """The files among `files` that go with a result: for an IR-drop table the EM tables of the same net, which have the
    shapes, for an EM table the IR-drop table of the same net, which has the ends of the resistors. In the order of
    PARTNERS; they all list the same resistors."""
    order = PARTNERS[result.kind]
    return sorted((r for r in files if r.net == result.net and r.analysis in order),
                  key=lambda r: order.index(r.analysis))


def default_folder(setup):
    """The output folder of the last run: with {run} in run.output the existing folder with the highest run number,
    otherwise the folder itself. FlowError when a run folder is needed and there is none."""
    from . import deck, xarun
    if "{run}" not in setup.run.output:
        return xarun.output_dir(setup)
    xarun.output_dir(setup)                   # reports a wrong placeholder
    mark = "{run}"
    path = core.join(deck.rundir(setup), core.expand(setup.run.output, dict(deck.names(setup), run=mark)))
    parts = [re.escape(p) for p in path.split(mark)]
    number = re.compile("run([0-9]+)".join(parts[:2]) + "".join("run[0-9]+" + p for p in parts[2:]))
    found = []
    for p in core.glob.glob(core.glob.escape(path).replace(mark, "run[0-9]*")):
        m = number.fullmatch(p)
        if m and os.path.isdir(p):
            found.append((int(m.group(1)), p))
    if not found:
        raise FlowError("there is no run folder %s yet: name the result folder" % path.replace(mark, "run<number>"))
    return max(found)[1]


def check(folder, out, progress=None, cancel=None):
    """Read all violation maps of a folder, one after another. out(line) gets the text: columns, rows, notes and summary
    of each file, at the end `RESULTS PASS: ...` or `RESULTS FAIL: ...`. True for PASS: every file could be read and has
    known titles only. progress(done, total): bytes of all files. cancel: as for asciimap.read; raises Cancelled."""
    from .asciimap import Cancelled
    bad, rows, violations, done = [], 0, 0, 0
    try:
        found = find(folder)
        out("result folder: %s" % os.path.abspath(folder))
        for path, why in found.unknown:
            out("not recognised: %s: %s" % (os.path.basename(path), why))
        if not found.files:
            raise FlowError("no result table (.ascii) in %s, %d not recognised" % (
                os.path.abspath(folder), len(found.unknown)))
        total = sum(r.size for r in found.files)
        for r in found.files:
            step = None if progress is None else lambda n, _size, before=done: progress(before + n, total)
            done += r.size
            try:
                unknown, s = _check_file(r, out, step, cancel)
            except Cancelled:
                raise
            except FlowError as e:
                out("  not read: %s" % e)
                bad.append("%s: %s" % (os.path.basename(r.path), e))
                continue
            rows, violations = rows + s.rows, violations + (s.violations or 0)
            if unknown:
                bad.append("%s: %d unknown title%s (%s)" % (
                    os.path.basename(r.path), len(unknown), "" if len(unknown) == 1 else "s", ", ".join(unknown)))
    except Cancelled:
        raise
    except FlowError as e:
        out("RESULTS FAIL: %s" % e)
        return False
    text = "%d of %d files good, %d rows, %d with I/Imax >= 1, %d not recognised" % (
        len(found.files) - len(bad), len(found.files), rows, violations, len(found.unknown))
    out("RESULTS %s: %s%s" % ("FAIL" if bad else "PASS", text, "; first: " + bad[0] if bad else ""))
    return not bad


def _check_file(r, out, progress, cancel):
    """Read and report one file; (unknown titles, summary)."""
    from . import asciimap as A

    def some(counts):
        return core.some(["%s %d" % (name or "(no net)", n) for name, n in counts.items()], 12) or "none"
    out("%s: %s, %s, %d bytes" % (os.path.basename(r.path), r.analysis, "net " + r.net if r.net else "all nets",
                                  r.size))
    t0 = time.perf_counter()
    table = A.read(r.path, r.kind, progress, cancel)
    s = table.summary()
    out("  columns: %s" % " ".join("%s%s" % (f.column if f.known else repr(f.column), "" if f.verified else "?")
                                   for f in table.fields))
    out("  rows: %d, read in %.1f s" % (s.rows, time.perf_counter() - t0))
    for line in table.notes:
        out("  note: %s" % line)
    out("  rows per net: %s" % some(s.nets))
    out("  rows per layer: %s" % some(s.layers))
    out("  rows per level: %s" % ", ".join("%s %d" % item for item in s.levels.items()))
    if s.box:
        out("  area (um): x %.4f to %.4f, y %.4f to %.4f" % tuple(
            s.box[k] / float(A.DBU_PER_UM) for k in (0, 2, 1, 3)))
    if s.largest is not None:
        out("  largest %s: %.6g%s" % (s.ranked, s.largest, "" if s.violations is None else
                                      ", rows with %s >= 1: %d" % (s.ranked, s.violations)))
    return table.unknown, s
