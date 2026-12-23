"""
core.py -- what every stage of the flow shares (no Qt, no tool name): issues and checks, placeholders and paths,
value rules, files the tool owns, run record, verdict.

Ownership of generated files. A file is replaced without question only when it still holds what this tool wrote last.
The SHA-256 of the last text per path is kept in the ledger <base>/emirtool_runs/written.json, where <base> is the
work area. The ledger is written by whoever writes the file, also by a step that runs as a
child process, so the setup file has one writer only. Without its ledger a file counts as foreign (the safe side).
"""
import glob
import gzip
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import threading
import time
import unicodedata
from collections import OrderedDict, namedtuple
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from . import __version__
from .setup import atomic_write_bytes, atomic_write_text

RUNS = "emirtool_runs"                        # tool-owned directory in the work area
CHUNK = 65536
DATE_GLOB, DATE_TEXT = "[0-9]" * 8, "<yyyymmdd>"      # a run date in a pattern and in a message
GZIP_MAGIC = b"\x1f\x8b"
_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
_SCALES = (("meg", 6), ("t", 12), ("g", 9), ("k", 3), ("m", -3), ("u", -6), ("n", -9), ("p", -12), ("f", -15),
           ("a", -18))                        # SPICE: M is milli, MEG is mega


class FlowError(ValueError):
    """A setup value or a file makes the requested step impossible."""


class ForeignFileError(FlowError):
    """The file exists and was not written by this tool: ask the engineer, then write with force=True."""


@dataclass(frozen=True)
class Issue:
    """A problem or warning. `field`: a bare name for the section `extraction` ('cell', 'extra_args:<step>',
    'steps'), '<section>.<name>' for the others ('sig.scope', 'run.windows:<row index>'),
    'line:<n>' for a line of a file that was read, or ''. Row indices count from 0."""
    field: str
    text: str

    def __str__(self):
        return self.text


@dataclass(frozen=True)
class Check:
    name: str                         # <step>.<check>
    state: str                        # PASS | FAIL | SKIP
    got: str
    expected: str

    def line(self):
        return "%s %s got %s expected %s" % (self.state, self.name, self.got, self.expected)


@dataclass(frozen=True)
class FileInfo:
    """One file of a step for display."""
    field: str                        # as Issue.field
    role: str                         # input | output
    path: str                         # absolute, or the reason why there is none
    state: str                        # 'not there yet', 'exists, modified ...', ''


def check(name, state, got, expected):
    if isinstance(state, bool):
        state = "PASS" if state else "FAIL"
    return Check(name, state, str(got), str(expected))


def verdict(checks, unverified="", may_skip=()):
    """(status, first_error, checks): 'failed' for a failed check, 'unverified' for a skipped one that is not in
    may_skip, else 'ok'."""
    for c in checks:
        if c.state == "FAIL":
            return "failed", "%s got %s expected %s" % (c.name, c.got, c.expected), checks
    if any(c.state == "SKIP" and c.name not in may_skip for c in checks):
        return "unverified", unverified, checks
    return "ok", "", checks


# ======================================================================== text, paths, commands
def expand(text, names, escape=None):
    """Replace {name} for the keys of `names` (in one pass, values are not expanded again); FlowError for any other
    brace. escape: function applied to the inserted values (glob.escape for a pattern)."""
    def replace(m):
        name = m.group(1)                         # None for a single brace
        if name in names:
            return escape(names[name]) if escape else names[name]
        raise FlowError("%s %r (allowed: %s)" % ("stray brace" if name is None else "unknown placeholder",
                                                 m.group(0), ", ".join("{%s}" % p for p in names)))
    return re.sub(r"\{([^{}]*)\}|[{}]", replace, text)


def join(base, path):
    return os.path.normpath(os.path.join(os.path.abspath(base), path))


def inside(path, base):
    """Both absolute and normalized; true for base itself."""
    return path == base or path.startswith(base.rstrip("/") + "/")


def seen_from(base, path, area=""):
    """path relative to base when it lies inside; with `..` when both lie inside the directory `area`; absolute
    otherwise, also when a link on the way makes `..` lead somewhere else."""
    path, base = os.path.abspath(path), os.path.abspath(base)
    text = os.path.relpath(path, base)
    if inside(path, base):
        return text
    area = os.path.abspath(area) if area else ""
    if area and inside(path, area) and inside(base, area) and (
            os.path.realpath(os.path.join(base, text)) == os.path.realpath(path)):
        return text
    return path


def split_args(text, what):
    try:
        return shlex.split(text)
    except ValueError as e:
        raise FlowError("%s cannot be split into arguments (%s): check the quotes" % (what, e))


def command_line(argv):
    """Shell-quoted text of an argument list, for display and copy."""
    return " ".join(shlex.quote(a) for a in argv)


def some(names, limit=5):
    names = list(names)
    return ", ".join(names[:limit]) + (" and %d more" % (len(names) - limit) if len(names) > limit else "")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ======================================================================== files
def open_plain(path):
    """Binary reader of a file, decompressed when it starts with the gzip magic (any file name)."""
    with open(path, "rb") as fh:
        packed = fh.read(2) == GZIP_MAGIC
    return gzip.open(path, "rb") if packed else open(path, "rb")


_by_file = {}                                 # (reader, path, arguments) -> (signature, result, FlowError or None)


def once(read, path, *args):
    """read(path, *args), called again only when the signature of the file changed; a FlowError is kept as well. For
    results nobody changes. The window validates after every edit: no file may be read again for that."""
    sig, key = signature(path), (read, path, args)
    old = _by_file.get(key)
    if old is None or old[0] != sig or sig is None:
        try:
            old = (sig, read(path, *args), None)
        except FlowError as e:
            old = (sig, None, e)
        _by_file[key] = old
    if old[2] is not None:
        raise FlowError(str(old[2]))
    return old[1]


def signature(path):
    """(modification time in ns, size, inode, change time in ns) of a file, None when it does not exist. Inode and
    change time show a file that was copied into place with its old time and the same size."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns


def matches(base, pattern):
    """Files (absolute, sorted) matching a pattern seen from base; base itself is not read as a pattern."""
    full = os.path.join(glob.escape(os.path.abspath(base)), pattern)
    return sorted(set(os.path.normpath(p) for p in glob.glob(full) if os.path.isfile(p)))


def signatures(paths):
    """{path: signature} of the files that exist, in the given order."""
    found = ((p, signature(p)) for p in paths)
    return OrderedDict((p, sig) for p, sig in found if sig is not None)


class Pick(namedtuple("Pick", "path signature beside elsewhere")):
    """The file newest() chose. beside: the other files of its folder, elsewhere: those of other folders."""
    __slots__ = ()

    def state(self):
        n = len(self.elsewhere)
        return "exists, modified %s%s" % (stamp(self.signature), "; %d more in other folders" % n if n else "")

    def text(self):
        return "%s (%s)" % (self.path, self.state())

    def warning(self, base):
        """Other files in the same folder: the pattern does not name one file. '' when there are none."""
        if not self.beside:
            return ""
        return "%d files match in one folder, the newest is used: %s, modified %s; not used: %s" % (
            len(self.beside) + 1, seen_from(base, self.path), stamp(self.signature),
            some([seen_from(base, p) for p in self.beside]))


def newest(found):
    """The rule for several matches of one pattern: Pick of the file modified last, of the last path in sorted order
    when the times are equal; None for no file. found: {path: signature}. O(n log n)."""
    if not found:
        return None
    path = max(found, key=lambda p: (found[p][0], p))
    others, folder = sorted(p for p in found if p != path), os.path.dirname(path)
    return Pick(path, found[path], [p for p in others if os.path.dirname(p) == folder],
                [p for p in others if os.path.dirname(p) != folder])


def pick(base, pattern, what, hint=""):
    """newest() of the files matching the pattern; FlowError, with the hint, when there is none."""
    chosen = newest(signatures(matches(base, pattern)))
    if chosen is None:
        raise FlowError("%s: no file matches %s%s" % (what, pattern.replace(DATE_GLOB, DATE_TEXT),
                                                      "; " + hint if hint else ""))
    return chosen


def stamp(sig):
    """Modification time of a signature as local time."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(sig[0] // 10 ** 9))


def file_state(path):
    try:
        sig = signature(path)
    except (OSError, ValueError):
        sig = None
    return "exists, modified " + stamp(sig) if sig else "not there yet"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _ledger(base):
    """({path: SHA-256}, path of the ledger); an unreadable ledger counts as empty."""
    path = os.path.join(os.path.abspath(base), RUNS, "written.json")
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = None
    return (d if isinstance(d, dict) else {}), path


def owned_state(base, path, data=None):
    """Of a generated file: 'absent', 'same' (holds data), 'owned' (last written by this tool) or 'foreign'
    (anything else, also a file that cannot be read). data None: the new text is not known yet."""
    if not os.path.lexists(path):
        return "absent"
    try:
        with open(path, "rb") as fh:
            sha = sha256(fh.read())
    except OSError:
        return "foreign"
    if data is not None and sha == sha256(data):
        return "same"
    return "owned" if _ledger(base)[0].get(seen_from(base, path)) == sha else "foreign"


def foreign_text(path):
    return "%s exists and was not written by this tool: it is not overwritten without confirmation" % path


def write_owned(base, path, data, force=False):
    """Write a generated file (atomically) and enter it in the ledger of base. A foreign file is replaced only with
    force (ForeignFileError otherwise); a file that already holds the data is left alone."""
    state = owned_state(base, path, data)
    if state == "foreign" and not force:
        raise ForeignFileError(foreign_text(path))
    if state != "same":
        atomic_write_bytes(path, data)
    entries, ledger = _ledger(base)
    key = seen_from(base, path)
    if entries.get(key) != sha256(data):
        entries[key] = sha256(data)
        atomic_write_text(ledger, json.dumps(entries, indent=2, sort_keys=True) + "\n")


# ======================================================================== value rules
def has_control(text, allowed=""):
    """Line breaks, control characters and undecodable bytes (lone surrogates)."""
    return any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") and c not in allowed for c in text)


def is_number(text):
    """A finite number as float() reads it, in plain ASCII without blanks or '_' (it is emitted as typed)."""
    return bool(_NUMBER.fullmatch(text)) and math.isfinite(float(text))


def spice_number(text):
    """Exact value (Decimal) of a SPICE number: optional scale letter in any case (MEG is 1e6, M is 1e-3), then
    optional unit letters ('10ns'); None when the text is not one."""
    m = _NUMBER.match(text)
    if not m or not re.fullmatch(r"[A-Za-z]*", text[m.end():]):
        return None
    if not math.isfinite(float(m.group(0))):
        return None
    tail = text[m.end():].lower()
    exp = next((e for s, e in _SCALES if tail.startswith(s)), 0)
    return Decimal(m.group(0)).scaleb(exp)


def check_text(field, value, problems, on_command_line=True):
    """Rules of every value; True when it may be looked at further."""
    if has_control(value):
        problems.append(Issue(field, "%s holds a line break or control character: %r" % (field, value)))
        return False
    if on_command_line and value.startswith("-") and not is_number(value):
        problems.append(Issue(field, "%s starts with '-' and would be read as a switch: %r" % (field, value)))
        return False
    return True


def check_path(field, value, names, problems, warnings, escape=None, on_command_line=True):
    """Rules of a path field; returns its expanded text or None."""
    if not value:
        problems.append(Issue(field, "%s is empty" % field))
        return None
    try:
        path = expand(value, names, escape)
    except FlowError as e:
        problems.append(Issue(field, "%s: %s" % (field, e)))
        return None
    if not check_text(field, path, problems, on_command_line):
        return None
    if any(c.isspace() for c in path):
        warnings.append(Issue(field, "%s holds white space: %r" % (field, path)))
    if path.startswith("~") or "$" in path:
        warnings.append(Issue(field, "%s: '~' and '$' are not expanded (no shell is used): %r" % (field, path)))
    return path


def check_name(field, value, problems):
    """Rules of a name on a command line (library, cell, view)."""
    if not value:
        problems.append(Issue(field, "%s is empty" % field))
    elif any(c.isspace() for c in value):
        problems.append(Issue(field, "%s holds white space: %r" % (field, value)))
    elif check_text(field, value, problems) and field == "cell" and (value in (".", "..") or "/" in value):
        problems.append(Issue(field, "cell %r cannot name a directory (it names those of the runs)" % value))


def check_directory(field, path, what, problems, warnings):
    if has_control(path):
        problems.append(Issue(field, "%s holds a line break or control character: %r" % (field, path)))
    elif not path or not os.path.isdir(path):
        problems.append(Issue(field, "%s: the %s %s does not exist" % (field, what, path or "(empty)")))
    elif any(c.isspace() for c in path):
        warnings.append(Issue(field, "%s holds white space: %r" % (field, path)))


def check_words(field, text, what, problems, warnings):
    """Words of a command or of extra arguments, None when the text cannot be split."""
    if has_control(text):
        problems.append(Issue(field, "%s: line break or control character in %r" % (what, text)))
        return None
    try:
        words = split_args(text, what)
    except FlowError as e:
        problems.append(Issue(field, str(e)))
        return None
    if any(w.startswith("~") or "$" in w for w in words):
        warnings.append(Issue(field, "%s: '~' and '$' are not expanded (no shell is used): %s" % (what, text)))
    return words


def check_command(field, text, what, cwd, problems, warnings, path=None):
    """Rules of a command field: it can be split and its first word can be started from cwd (path: search path of
    the job when it is not the inherited one)."""
    words = check_words(field, text, what, problems, warnings)
    if words is None:
        return
    if not (words and words[0]):
        problems.append(Issue(field, "%s is empty" % what))
        return
    word = words[0]
    if not os.path.isdir(cwd):
        return
    if "/" in word:
        full = os.path.join(os.path.abspath(cwd), word)
        if os.path.isfile(full) and os.access(full, os.X_OK):
            return
        why = "%r is not an executable file" % word
    elif shutil.which(word, path=path):
        return
    else:
        why = "%r is not found on PATH" % word
    problems.append(Issue(field, "%s: %s (an alias or function of the interactive shell is not visible to the tool: "
                                 "enter the path of the script behind it)" % (what, why)))


# ======================================================================== run record and summary
class Record(object):
    """run.json of a run: rewritten (atomically) at the start of the run and at every change of a step.

    base: the work area (never created here); header: entries of the stage."""

    def __init__(self, directory, base, jobs, setup_path, header):
        self.dir, self.base = directory, os.path.abspath(base)
        self.lock = threading.Lock()              # a cancelled step ends in another thread than the running one
        self.logs = OrderedDict((job.label, job.log_path) for job in jobs)
        self.steps = OrderedDict((job.label, OrderedDict([
            ("step", job.label), ("argv", list(job.argv)), ("cwd", job.cwd), ("status", "waiting"),
            ("returncode", None), ("started", None), ("ended", None), ("elapsed_s", None), ("first_error", ""),
            ("checks", []), ("console_log", "")])) for job in jobs)      # and "deleted", see note_deleted
        self.data = OrderedDict([
            ("tool", "EMIRTool"), ("version", __version__), ("state", "waiting"), ("result", None),
            ("setup", os.path.abspath(setup_path) if setup_path else ""), ("started", None), ("ended", None)])
        self.data.update(header)
        self.data["steps"] = list(self.steps.values())

    def begin(self, step):
        with self.lock:
            os.makedirs(self.dir, exist_ok=True)
            if self.data["state"] == "waiting":
                for log in self.logs.values():    # a log of an earlier run must not pass for one of this run
                    if os.path.lexists(log):
                        os.unlink(log)
                self.data.update(state="running", started=now())
            self.steps[step].update(status="running", started=now(), console_log=self.logs[step])
            self._write()

    def note(self, entries):
        """Entries of the header that are known only right before a step starts."""
        with self.lock:
            self.data.update(entries)
            self._write()

    def note_deleted(self, step, files):
        """Files deleted to make way for the step; objects with path, size and modified."""
        with self.lock:
            self.steps[step]["deleted"] = [OrderedDict([("path", f.path), ("size", f.size), ("modified", f.modified)])
                                           for f in files]
            self._write()

    def end(self, step, result):
        with self.lock:
            self.steps[step].update(
                status=result.status, returncode=result.returncode, ended=now(),
                elapsed_s=round(result.elapsed_s, 3), first_error=result.first_error, console_log=result.log_path,
                checks=[OrderedDict([("name", c.name), ("state", c.state), ("got", c.got), ("expected", c.expected)])
                        for c in result.checks])
            left = [s for s in self.steps.values() if s["status"] in ("waiting", "running")]
            if not left:
                bad = [s["status"] for s in self.steps.values() if s["status"] != "ok"]
                self.data.update(state="finished", ended=now(), result=bad[0] if bad else "ok")
            if os.path.isdir(self.base):          # never create a work area that has gone
                self._write()

    def _write(self):
        atomic_write_text(os.path.join(self.dir, "run.json"), json.dumps(self.data, indent=2) + "\n")


def attach(job, judge, record):
    """Hooks of a job: the record around it, judge.before() right before the process starts, judge.judge(rc) after.
    What judge.before() deleted (judge.deleted) goes into the record and to the top of the console log, what it found
    out for the header of the record (judge.noted) into the record."""
    def before():
        if not os.path.isdir(job.cwd):
            raise FlowError("the directory %s does not exist" % job.cwd)
        record.begin(job.label)
        judge.before()
        noted, deleted = getattr(judge, "noted", None), getattr(judge, "deleted", ())
        if noted:
            record.note(noted)
        if deleted:
            job.preface = ["[EMIRTool] deleted before the start: %s (%s)" % (f.path, f.detail()) for f in deleted]
            record.note_deleted(job.label, deleted)
    job.before, job.judge = before, judge.judge
    job.after = lambda result: record.end(job.label, result)


def look_at(job, res):
    """' -- look at: <file>' for the final line: the console log, or the record when no log was written."""
    path = res.log_path or os.path.join(os.path.dirname(job.log_path), "run.json")
    return " -- look at: " + path if os.path.exists(path) else ""
