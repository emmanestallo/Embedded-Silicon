"""
loading.py -- paths -> Datasets for the viewer (the only module that calls results/collect.py and the
file readers), change detection for auto-reload, text-file previews, and background tasks.

A Source remembers what was opened (a run directory, an output directory with run sub-directories, one
waveform / measure / Touchstone file, or in-memory demo data) and can load it again for reload().
Source.load() returns a LoadResult: datasets in display order, warnings, the RunSet (output directories).

Monte Carlo chunk directories (<label>__mc<first>-<last>) are shown as datasets of their own (their
waveforms), and the merged per-sample measure values (RunSet.monte_table) are added to the parent
run's scalars so the Measures tab and the histograms see one sample list per run.
"""
import os
import re
import threading

from ...results import collect
from ...results.dataset import Dataset
from ...results.postfile import ResultError, is_post_file, open_post
from ...results.measfile import read_measure
from ...results.touchstone import read_touchstone

__all__ = ["Source", "LoadResult", "classify", "guess_stems", "files_signature", "read_text_preview",
           "TEXT_LIMIT", "BIG_FILE", "dataset_status", "text_files", "Task", "TaskRunner"]

BIG_FILE = 20 << 20                  # above this total size, data are loaded in a background thread
TEXT_LIMIT = 2 << 20                 # text preview: first and last 2 MB of a large file
_RESULT_SUFFIX = re.compile(r"^(.+)\.(tr|ac|sw|mt|ma|ms|hb|hr|pn|sn|snpn|jt|e|lis|s\d+p|sc|print\w*|p2d|a2d)\d*$",
                            re.IGNORECASE)
_MEAS_SUFFIX = re.compile(r"\.m[tsa]\d+$", re.IGNORECASE)
_TOUCH_SUFFIX = re.compile(r"\.s\d+p$", re.IGNORECASE)
_PART_STEM = re.compile(r"__p\d+$")


class LoadResult(object):
    def __init__(self, datasets=None, warnings=None, runset=None):
        self.datasets = list(datasets or [])
        self.warnings = list(warnings or [])
        self.runset = runset


def guess_stems(run_dir):
    """Netlist stems with result files in run_dir, most files first (ties by name). The files of a deck part
    <stem>__p<k> count for <stem> (deck.py: the extra decks of a run whose setup repeats an analysis type)."""
    counts = {}
    try:
        names = os.listdir(run_dir)
    except OSError:
        return []
    for n in names:
        m = _RESULT_SUFFIX.match(n)
        if m:
            st = _PART_STEM.sub("", m.group(1)) or m.group(1)
            counts[st] = counts.get(st, 0) + 1
    return sorted(counts, key=lambda s: (-counts[s], s))


def _subdirs(path):
    try:
        return sorted(d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d)))
    except OSError:
        return []


def classify(path):
    """('run'|'output'|'post'|'measure'|'touchstone'|'text'|'missing', stem or None) of a path."""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        return "missing", None
    if os.path.isdir(path):
        stems = guess_stems(path)
        if stems:
            return "run", stems[0]
        for d in _subdirs(path):
            st = guess_stems(os.path.join(path, d))
            if st:
                return "output", st[0]
        return "run", None
    base = os.path.basename(path)
    if _TOUCH_SUFFIX.search(base):
        return "touchstone", None
    if _MEAS_SUFFIX.search(base):
        return "measure", None
    if is_post_file(path):
        return "post", None
    return "text", None


def dataset_status(ds):
    """'ok' | 'warning' | 'error' | 'aborted' | 'empty' | None from Dataset.info (listing status)."""
    info = getattr(ds, "info", None) or {}
    if isinstance(info, dict):
        st = info.get("status")
        if st:
            return st
        lis = info.get("lis")
        if lis is not None:
            return getattr(lis, "status", None)
    if getattr(ds, "warnings", None):
        return "warning"
    return None


def text_files(ds):
    """[(label, path)] of the text results of a dataset: the listing, .print*/.p2d/other files, the deck."""
    out = []
    info = getattr(ds, "info", None) or {}
    if not isinstance(info, dict):
        return out
    seen = set()
    for f in info.get("files") or []:
        fmt = getattr(f, "format", "")
        if fmt in ("lis", "other", "csv", "unreadable") and f.path not in seen:
            out.append((os.path.basename(f.path), f.path))
            seen.add(f.path)
    path = getattr(ds, "path", None)
    stem = info.get("stem")
    if path and os.path.isdir(str(path)):
        stems = [stem] if stem else guess_stems(str(path))[:1]
        for st in stems:
            for _, pst in collect.run_parts(str(path), st):          # every deck part of the run
                deck = os.path.join(str(path), pst + ".sp")
                if os.path.isfile(deck) and deck not in seen:
                    out.append((os.path.basename(deck), deck))
                    seen.add(deck)
    for p in info.get("text_files") or []:
        if p not in seen:
            out.append((os.path.basename(p), p))
            seen.add(p)
    return out


class Source(object):
    """Something opened in the viewer; load() reads it (again)."""

    def __init__(self, kind, path=None, stem=None, label=None, datasets=None, factory=None):
        self.kind = kind
        self.path = os.path.abspath(path) if path else None
        self.stem = stem
        self.label = label
        self._datasets = datasets          # 'memory'
        self.factory = factory             # 'demo': callable(version) -> [Dataset]
        self.version = 0

    @classmethod
    def from_path(cls, path, stem=None):
        kind, guessed = classify(path)
        return cls(kind, path, stem or guessed)

    def describe(self):
        return "%s %s" % (self.kind, self.path or self.label or "")

    def files(self):
        """Files whose mtime/size decide whether a reload is due."""
        out = []
        if self.path is None:
            return out
        if os.path.isfile(self.path):
            return [self.path]
        dirs = [self.path]
        if self.kind == "output":
            dirs += [os.path.join(self.path, d) for d in _subdirs(self.path)]
        for d in dirs:
            try:
                for e in os.scandir(d):
                    if e.is_file() and (self.stem is None or collect.is_run_file(e.name, self.stem)):
                        out.append(e.path)
            except OSError:
                continue
        return sorted(out)

    def total_size(self):
        tot = 0
        for p in self.files():
            try:
                tot += os.path.getsize(p)
            except OSError:
                pass
        return tot

    def load(self, cancel=None):
        """-> LoadResult. Never raises for a bad file: problems become warnings."""
        k = self.kind
        if k == "memory":
            return LoadResult(self._datasets or [])
        if k == "demo":
            return LoadResult(self.factory(self.version) if self.factory else [])
        if k == "missing":
            return LoadResult([], ["%s: no such file or directory" % self.path])
        try:
            if k == "run":
                stem = self.stem or (guess_stems(self.path) or [None])[0]
                if stem is None:
                    return LoadResult([], ["%s: no result files found" % self.path])
                ds = collect.load_run(self.path, stem, label=self.label)
                if isinstance(getattr(ds, "info", None), dict):
                    ds.info["stem"] = stem
                return LoadResult([ds], ["%s: %s" % (ds.label, w) for w in getattr(ds, "warnings", [])])
            if k == "output":
                return self._load_output(cancel)
            if k == "post":
                tabs = open_post(self.path)
                ds = Dataset(self.label or os.path.basename(self.path), self.path, tabs, {})
                ds.info = {"status": None}
                return LoadResult([ds], ["%s: %s" % (ds.label, w) for t in tabs for w in getattr(t, "warnings", [])])
            if k == "measure":
                mt = read_measure(self.path)
                scal = {}
                for c in mt.measure_columns:
                    j = mt.columns.index(c)
                    vals = [float("nan") if r[j] is None else float(r[j]) for r in mt.rows]
                    scal[c] = vals[0] if len(vals) == 1 else vals
                ds = Dataset(self.label or os.path.basename(self.path), self.path, [], scal)
                ds.info = {"status": None}
                return LoadResult([ds], list(mt.warnings))
            if k == "touchstone":
                ds = read_touchstone(self.path)
                ds.label = self.label or os.path.basename(self.path)
                ds.info = {"status": None}
                return LoadResult([ds])
            if k == "text":
                ds = Dataset(self.label or os.path.basename(self.path), self.path, [], {})
                ds.info = {"status": None, "text_files": [self.path]}
                return LoadResult([ds])
        except (ResultError, OSError, ValueError) as e:
            return LoadResult([], ["%s: %s" % (self.path, e)])
        return LoadResult([], ["%s: cannot open (%s)" % (self.path, k)])

    def _load_output(self, cancel):
        stem = self.stem
        if stem is None:
            for d in _subdirs(self.path):
                st = guess_stems(os.path.join(self.path, d))
                if st:
                    stem = st[0]
                    break
        if stem is None:
            return LoadResult([], ["%s: no run sub-directory with results" % self.path])
        rs = collect.load_output(self.path, stem)
        out, warns = [], list(rs.warnings)
        for lb, ds in rs.runs.items():
            if cancel is not None and cancel.is_set():
                break
            if isinstance(getattr(ds, "info", None), dict):
                ds.info["stem"] = stem
            monte = set()
            for _, _, cds in rs.chunks.get(lb, []):
                for n, v in cds.scalars.items():
                    if isinstance(v, list):
                        monte.add(n)
            for n in sorted(monte):
                key = n if n not in ds.scalars else n + " [mc]"        # keep the nominal run's own value
                ds.scalars[key] = list(rs.monte_table(n).get(lb, []))
            out.append(ds)
            warns += ["%s: %s" % (lb, w) for w in getattr(ds, "warnings", [])]
            for first, last, cds in rs.chunks.get(lb, []):
                if cds.tables:
                    cds.scalars = {}
                    out.append(cds)
        return LoadResult(out, warns, rs)


def files_signature(sources):
    """Cheap change fingerprint: (path, mtime_ns, size) of every source file (os.stat only)."""
    sig = []
    for s in sources:
        for p in s.files():
            try:
                st = os.stat(p)
                sig.append((p, st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((p, None, None))
    return tuple(sig)


def read_text_preview(path, limit=TEXT_LIMIT):
    """(text, notice): the whole file, or its first and last `limit` bytes with a notice in between."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size <= 2 * limit:
            data = fh.read()
            return data.decode("utf-8", "replace"), ""
        head = fh.read(limit)
        fh.seek(size - limit)
        tail = fh.read(limit)
    head = head[:head.rfind(b"\n") + 1] or head
    nl = tail.find(b"\n")
    tail = tail[nl + 1:] if nl >= 0 else tail
    skipped = size - len(head) - len(tail)
    notice = "the file has %.1f MB; showing the first and last %d MB (%.1f MB skipped)" % (
        size / 1048576.0, limit >> 20, skipped / 1048576.0)
    sep = "\n\n········ %s ········\n\n" % notice
    return head.decode("utf-8", "replace") + sep + tail.decode("utf-8", "replace"), notice


# ============================================================================ background work (Qt)
from pyqtgraph.Qt import QtCore  # noqa: E402  (Qt only for the task runner below)


class _Emitter(QtCore.QObject):
    done = QtCore.Signal(object, object)          # (task, result)
    failed = QtCore.Signal(object, str)


class Task(QtCore.QRunnable):
    """fn(cancel_event) run in the thread pool; the result is delivered on the GUI thread."""

    def __init__(self, fn, label="", on_done=None, on_error=None):
        super(Task, self).__init__()
        self.fn = fn
        self.label = label
        self.on_done = on_done
        self.on_error = on_error
        self.cancel = threading.Event()
        self.emitter = _Emitter()
        self.setAutoDelete(False)

    def run(self):
        try:
            r = self.fn(self.cancel)
        except Exception as e:                     # reported in the status bar, never a traceback dialog
            if not self.cancel.is_set():
                self.emitter.failed.emit(self, "%s: %s" % (type(e).__name__, e))
            return
        if not self.cancel.is_set():
            self.emitter.done.emit(self, r)


class TaskRunner(QtCore.QObject):
    """Runs Tasks in the global QThreadPool; busy(text or '') tells the window what is running.

    Results arrive through bound slots of this QObject, so a closed (deleted) window never receives one;
    the pool is the global one, so closing the window does not block on a running task (it is cancelled
    and its result dropped)."""

    busy = QtCore.Signal(str)

    def __init__(self, parent=None):
        super(TaskRunner, self).__init__(parent)
        self.pool = QtCore.QThreadPool.globalInstance()
        self.tasks = []
        self._all = []                    # keep Python references until the thread is done

    def submit(self, fn, on_done, on_error=None, label="working"):
        t = Task(fn, label, on_done, on_error)
        t.emitter.done.connect(self._done)
        t.emitter.failed.connect(self._failed)
        self.tasks.append(t)
        self._all.append(t)
        self.busy.emit(label)
        self.pool.start(t)
        return t

    def _done(self, task, value):
        self._finish(task, task.on_done, value)

    def _failed(self, task, msg):
        self._finish(task, task.on_error, msg)

    def _finish(self, task, cb, value):
        if task in self.tasks:
            self.tasks.remove(task)
        if task in self._all:
            self._all.remove(task)
        self.busy.emit(self.tasks[-1].label if self.tasks else "")
        if cb is not None and not task.cancel.is_set():
            cb(value)

    def cancel_all(self):
        for t in self.tasks:
            t.cancel.set()
        self.tasks = []
        self.busy.emit("")

    def wait(self, ms=5000):
        """Wait for running tasks and deliver their results (tests)."""
        deadline = QtCore.QDeadlineTimer(ms) if hasattr(QtCore, "QDeadlineTimer") else None
        import time
        t0 = time.time()
        while self.tasks and (time.time() - t0) * 1000 < ms:
            QtCore.QCoreApplication.processEvents()
            time.sleep(0.005)
        del deadline
        return not self.tasks
