"""
results.py -- the result files of an XA EM/IR run: which there are and what their names say (no Qt, no numpy).

Phase II writes one text table per net and analysis, the ASCII violation map: <prefix>-<net>_<analysis>.ascii, or
<prefix>_<analysis>.ascii for all nets in one file. The analysis is read from the right, because a net name may hold
'_' and '-'. The prefix is the output prefix of the run. When it is not given, it ends at the first '-': a prefix that
holds a '-' itself has to be named. Other files of the run are ignored. asciimap.py reads the tables.

    find(folder, prefix)       -> Found: `files`, a sorted list of Result, and `unknown`, the .ascii files that do not
                                  fit, each with the reason
    scan(top, depth, prefix)   -> Scan: the folders with tables in a directory tree, `top` first
    latest(folders)            the index of the folder with the newest table
    partners(files, result)    the files that can add to a table what it lacks, the preferred one first
    default_folder(setup)      the output folder of the last run of a setup
    check(folder, out)         read every map and report on it, for the command line and the window; needs numpy
"""
import os
import re
import stat
import time
from collections import deque, namedtuple
from dataclasses import dataclass

from . import core
from .core import FlowError

__all__ = ["ANALYSES", "DBU_PER_UM", "DEPTH", "EM", "GIVES", "IRD", "LIMIT", "SUFFIX", "Analysis", "Result", "Found",
           "Folder", "Scan", "find", "scan", "latest", "partners", "default_folder", "check"]

EM, IRD = "em", "ird"                         # the two kinds of tables, named as in the RA Tcl command of the columns
SUFFIX = ".ascii"
DBU_PER_UM = 10000                            # coordinates of the tables are integers in units of 1e-4 um
DEPTH, LIMIT = 4, 5000                        # of scan(): levels below the top, folders visited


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

GIVES = {IRD: "Shapes from", EM: "Ends from"}  # what a table gets from its partner; label of the choice in the window

Result = namedtuple("Result", "path net analysis kind size prefix", defaults=("",))
Result.__doc__ = """net '': one file for all nets; size in bytes; prefix: the output prefix of the run."""
Found = namedtuple("Found", "files unknown")                            # unknown: [(path, reason)]
Folder = namedtuple("Folder", "path name found newest")
Folder.__doc__ = """name: path below the top, '.' for the top itself; newest: time of the last change of its newest
table, 0 when none is recognised."""
Scan = namedtuple("Scan", "folders visited unreadable cut")
Scan.__doc__ = """folders: [Folder]; visited: number of folders read; unreadable: number of folders skipped because they
could not be read; cut: stopped at the limit with folders left."""


def _parts(name, prefix):
    """(prefix, net, Analysis) of a file name; FlowError with the reason when it does not fit. prefix None: any."""
    if core.has_control(name):
        raise FlowError("the name holds a control character or a byte that cannot be decoded")
    head, _, last = name[:-len(SUFFIX)].rpartition("_")
    if last not in _BY_NAME:
        raise FlowError("'%s' is not an analysis (known: %s)" % (last, ", ".join(a.name for a in ANALYSES)))
    if prefix is None:
        prefix, dash, net = head.partition("-")
        if not prefix or dash and not net:
            raise FlowError("the name does not have the form '<prefix>-<net>_%s' or '<prefix>_%s'" % (last, last))
        return prefix, net, _BY_NAME[last]
    if head == prefix:
        return prefix, "", _BY_NAME[last]
    if not head.startswith(prefix + "-") or head == prefix + "-":
        raise FlowError("the name does not begin with '%s-<net>_' or '%s_'" % (prefix, prefix))
    return prefix, head[len(prefix) + 1:], _BY_NAME[last]


def _found(folder, names, prefix):
    """(Found, time of the newest table) of the names in a folder."""
    files, unknown, newest = [], [], 0.0
    for name in sorted(n for n in names if n.endswith(SUFFIX)):
        path = os.path.join(folder, name)
        try:
            head, net, analysis = _parts(name, prefix)
            try:
                info = os.stat(path)
            except FileNotFoundError:             # a link that leads nowhere
                info = None
            if info is None or not stat.S_ISREG(info.st_mode):
                raise FlowError("not a file")
            files.append(Result(path, net, analysis.name, analysis.kind, info.st_size, head))
            newest = max(newest, info.st_mtime)
        except (FlowError, OSError) as e:
            unknown.append((path, getattr(e, "strerror", None) or str(e)))
    order = [a.name for a in ANALYSES]
    return Found(sorted(files, key=lambda r: (r.prefix, r.net, order.index(r.analysis), r.path)), unknown), newest


def _unreadable(folder, e):
    return FlowError("the result folder %s cannot be read: %s" % (folder, e.strerror or e))


def find(folder, prefix=None):
    """The violation maps of a folder, sorted by prefix, net and then in the order of ANALYSES. Only names and sizes are
    read. prefix: only the files of a run with this output prefix, None for any. FlowError when the folder cannot be
    read."""
    folder = os.path.abspath(folder)
    try:
        names = os.listdir(folder)
    except OSError as e:
        raise _unreadable(folder, e)
    return _found(folder, names, prefix)[0]


def _entries(folder):
    """(names, names of the real subfolders) of a folder. A link to a folder is not one: there can be no loop."""
    names, inner = [], []
    with os.scandir(folder) as found:
        for entry in found:
            names.append(entry.name)
            try:
                if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False):
                    inner.append(entry.name)
            except OSError:                       # gone since, or of an unknown type that cannot be looked up
                pass
    return names, inner


def scan(top, depth=DEPTH, prefix=None, limit=LIMIT, cancel=None):
    """The folders with .ascii files among `top` and its subfolders down to `depth` levels below it, each with what
    find() says of it. Breadth first, so that the nearest folders come before the limit; the order depends on the names
    alone. Folders that begin with '.' and links to folders are left out. FlowError when `top` itself cannot be read;
    Cancelled after cancel.is_set(). O(entries of the folders), without reading a file."""
    from .mapview import natural                  # which imports this module
    top = os.path.abspath(top)
    folders, unreadable, seen = [], 0, 0
    waiting = deque([()])                         # names on the way from the top
    while waiting and seen < limit:
        if cancel is not None and cancel.is_set():
            from .asciimap import Cancelled
            raise Cancelled("%s: the search for result files was cancelled" % top)
        way = waiting.popleft()
        path = os.path.join(top, *way)
        seen += 1
        try:
            names, inner = _entries(path)
        except OSError as e:
            if not way:
                raise _unreadable(top, e)
            unreadable += 1
            continue
        found, newest = _found(path, names, prefix)
        if found.files or found.unknown:
            folders.append((way, Folder(path, os.path.join(*way) if way else ".", found, newest)))
        if len(way) < depth:
            waiting.extend(way + (name,) for name in sorted(inner, key=natural))
    folders.sort(key=lambda f: [natural(name) for name in f[0]])
    return Scan([f for _, f in folders], seen - unreadable, unreadable, bool(waiting))


def latest(folders):
    """Index of the Folder with the newest table, the first of equal ones; -1 without any."""
    return max(range(len(folders)), key=lambda k: (folders[k].newest, -k), default=-1)


def partners(files, result):
    """The files among `files` that go with a result: for an IR-drop table the EM tables of the same net, which have the
    shapes, for an EM table the IR-drop table of the same net, which has the ends of the resistors. Only files with the
    same prefix, that is of the same run. In the order of PARTNERS; they all list the same resistors."""
    order = PARTNERS[result.kind]
    return sorted((r for r in files if (r.prefix, r.net) == (result.prefix, result.net) and r.analysis in order),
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


def check(folder, out, progress=None, cancel=None, prefix=None):
    """Read all violation maps of a folder, one after another. out(line) gets the text: columns, rows, notes and summary
    of each file, at the end `RESULTS PASS: ...` or `RESULTS FAIL: ...`. True for PASS: every file could be read and has
    known titles only. progress(done, total): bytes of all files. cancel: as for asciimap.read; raises Cancelled.
    prefix: as for find()."""
    from .asciimap import Cancelled
    bad, rows, violations, done = [], 0, 0, 0
    try:
        found = find(folder, prefix)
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
