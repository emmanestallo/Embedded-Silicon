"""
extract.py -- the parasitic extraction stage: commands, emir.cfg, validation, judge, jobs of a run (no Qt).

Tool assumed: the in-house wrapper `xcalibre` (no manual, no version known); every switch and cfg key is unchecked
and comes from the registry xcalibre.py. Nothing here starts a process: build_run() returns jobs for runner.JobRunner.

Order of a run (CLI and GUI alike):
    problems, warnings = validate(ex)        any problem blocks the run
    write_cfg(ex, force)                     only when the LPE step is selected; raises CfgForeignError for a file
                                             the tool did not write; save the setup after it (ownership hash)
    runner.submit_chain(build_run(ex))       build_run refuses a run whose cfg file is not in place
A step is judged from the files it leaves, not from its exit code alone and never from console messages: before a
step starts, the signature of its outputs is recorded (modification time, size, inode, change time); an output is
fresh when the signature changed. No wall clock is involved (the work directory may be on a file server with another
clock).
"""
import copy
import glob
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
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime

from . import __version__
from . import xcalibre as X
from .runner import Job
from .setup import atomic_write_text

__all__ = ["ExtractError", "CfgForeignError", "Issue", "Check", "expand", "resolve", "step_command", "command_line",
           "selected_steps", "cfg_text", "cfg_path", "parse_cfg", "validate", "validate_cfg", "cfg_state",
           "write_cfg", "build_run", "run_dir", "summary"]

OUTPUT_LABEL = "Expected result file"         # form label of lpe_output; messages name label, field and option
_NO_OUTPUT = "%s (lpe_output, --lpe-output PATTERN) is not set" % OUTPUT_LABEL
PLACEHOLDERS = ("cell", "lib")                # {cell}, {lib}: attributes of Extraction
FILE_FIELDS = tuple(OrderedDict.fromkeys(s.field for s in X.SWITCHES if s.kind == "file"))
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_CFG_LINE = re.compile(r"[ \t]*([A-Za-z][A-Za-z0-9_]*):[ \t]+(\S(?:.*\S)?)[ \t]*")
_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
_CHUNK = 65536
GDS_HEADER = b"\x00\x06\x00\x02"              # record length 6, record type HEADER, data type 2-byte integer
GZIP_MAGIC = b"\x1f\x8b"


class ExtractError(ValueError):
    """A setup value makes the requested step impossible."""


class CfgForeignError(ExtractError):
    """The cfg file exists and was not written by this tool: ask the engineer, then write with force=True."""


@dataclass(frozen=True)
class Issue:
    """A problem or warning. `field`: the Extraction attribute it belongs to, 'cfg:<row index>' (from 0) for one
    cfg pair, 'cfg' for the cfg as a whole, 'extra_args:<step>', 'steps', 'line:<n>' (parse_cfg), or ''."""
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


# ======================================================================== paths and commands
def expand(text, ex, escape=None):
    """Replace {cell} and {lib} (in one pass, values are not expanded again); ExtractError for any other brace.
    escape: function applied to the inserted names (glob.escape for a pattern)."""
    def replace(m):
        name = m.group(1)                         # None for a single brace
        if name in PLACEHOLDERS:
            value = getattr(ex, name)
            return escape(value) if escape else value
        raise ExtractError("%s %r (allowed: %s)" % ("stray brace" if name is None else "unknown placeholder",
                                                    m.group(0), ", ".join("{%s}" % p for p in PLACEHOLDERS)))
    return re.sub(r"\{([^{}]*)\}|[{}]", replace, text)


def resolve(ex, text):
    """Absolute path of a path field after placeholder expansion, seen from the work directory."""
    return os.path.normpath(os.path.join(os.path.abspath(ex.workdir), expand(text, ex)))


def cfg_path(ex):
    return resolve(ex, ex.cfg_file)


def run_dir(ex):
    """Tool-owned directory with the console logs and run.json of a cell."""
    return os.path.join(os.path.abspath(ex.workdir), "emirtool_runs", "extract", ex.cell)


def _split(text, what):
    try:
        return shlex.split(text)
    except ValueError as e:
        raise ExtractError("%s cannot be split into arguments (%s): check the quotes" % (what, e))


def selected_steps(ex, steps=None):
    """The steps of a run in flow order: `steps`, or the ones selected in the setup."""
    if steps is None:
        return [s for s in X.STEPS if ex.steps.get(s, True)]
    unknown = sorted(set(steps) - set(X.STEPS))
    if unknown:
        raise ExtractError("unknown step %s (known: %s)" % (", ".join(unknown), ", ".join(X.STEPS)))
    return [s for s in X.STEPS if s in steps]


def step_command(ex, step):
    """Argument list of a step; relative paths as typed. An empty required value stays visible as ''."""
    selected_steps(ex, [step])
    argv = _split(ex.xcalibre, "xcalibre command")
    for s in X.switches(step):
        if not s.field:
            argv.append(s.name)
            continue
        value = getattr(ex, s.field)
        if s.kind == "file":
            try:
                value = expand(value, ex)
            except ExtractError as e:
                raise ExtractError("%s: %s" % (s.field, e))
        if value or s.required:
            argv += [s.name, value]
    return argv + _split(ex.extra_args.get(step, ""), "extra arguments of step %s" % step)


def command_line(argv):
    """Shell-quoted text of an argument list, for display and copy."""
    return " ".join(shlex.quote(a) for a in argv)


# ======================================================================== emir.cfg
def cfg_text(ex):
    """The config file: one `KEY: VALUE` line per pair, no comment line (whether one is accepted is unknown)."""
    return "".join("%s: %s\n" % (k, v) for k, v in ex.cfg)


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _cfg_sha256(ex):
    return _sha256(cfg_text(ex).encode("utf-8", "backslashreplace"))


def parse_cfg(text):
    """(pairs, problems) of a config file: blank lines are skipped, every other line must be `KEY: VALUE`.
    A line that is not gives a problem with the field 'line:<n>'; a repeated key keeps its pair and is reported."""
    pairs, problems, first = [], [], {}
    for n, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if not line.strip():
            continue
        m = _CFG_LINE.fullmatch(line)
        if not m:
            problems.append(Issue("line:%d" % n, "line %d is not KEY: VALUE: %s" % (n, line.strip()[:120])))
            continue
        key, value = m.groups()
        if key in first:
            problems.append(Issue("line:%d" % n, "line %d repeats the key %s of line %d" % (n, key, first[key])))
        first.setdefault(key, n)
        pairs.append([key, value])
    return pairs, problems


def _check_pairs(pairs):
    """(problems, warnings) of the cfg pairs; what a value may be comes from the registry."""
    problems, warnings, rows = [], [], OrderedDict()
    for i, (key, value) in enumerate(pairs):
        where = "cfg:%d" % i
        if not _KEY.fullmatch(key):
            problems.append(Issue(where, "cfg: key %r is not a name (a letter, then letters, digits, _)" % key))
            continue
        rows.setdefault(key, []).append(i + 1)
        entry = X.cfg_key(key)
        bad = ""
        if not value.strip():
            bad = "has no value"
        elif value != value.strip():
            bad = "has leading or trailing blanks: %r" % value
        elif _has_control(value):
            bad = "holds a line break or control character: %r" % value
        elif entry is not None and entry.kind == "yesno" and value not in ("YES", "NO"):
            bad = "wants YES or NO, got %r" % value
        elif entry is not None and entry.kind == "int" and not (
                re.fullmatch(r"[0-9]+", value) and (entry.minimum is None or int(value) >= entry.minimum)):
            bad = "wants a whole number%s, got %r" % (
                "" if entry.minimum is None else " of at least %d" % entry.minimum, value)
        if bad:
            problems.append(Issue(where, "cfg: %s %s" % (key, bad)))
            continue
        if entry is None:
            warnings.append(Issue(where, "cfg: %s is not in the registry: unchecked" % key))
        elif entry.expected and value != entry.expected:
            warnings.append(Issue(where, "cfg: %s is %s, not %s: %s" % (key, value, entry.expected,
                                                                       entry.expected_note)))
    for key, at in rows.items():
        if len(at) > 1:
            problems.append(Issue("cfg", "cfg: key %s is given %d times (rows %s)"
                                  % (key, len(at), ", ".join(map(str, at)))))
    if not pairs:
        warnings.append(Issue("cfg", "cfg: no key is set, the config file will be empty"))
    return problems, warnings


def cfg_state(ex):
    """Of the cfg file on disk: 'absent', 'same' (the new text), 'owned' (last written by this tool) or 'foreign'
    (anything else, also a file that cannot be read)."""
    path = cfg_path(ex)
    if not os.path.lexists(path):
        return "absent"
    try:
        with open(path, "rb") as fh:
            sha = _sha256(fh.read())
    except OSError:
        return "foreign"
    if sha == _cfg_sha256(ex):
        return "same"
    return "owned" if ex.cfg_written_sha256 and sha == ex.cfg_written_sha256 else "foreign"


def write_cfg(ex, force=False):
    """Write the cfg file of the setup (atomically) and return its path. Updates ex.cfg_written_sha256: save the
    setup afterwards. A file this tool did not write is replaced only with force (CfgForeignError otherwise); a file
    that already holds the text is left alone."""
    problems, _ = validate_cfg(ex)
    if problems:
        raise ExtractError("; ".join(str(p) for p in problems))
    path = cfg_path(ex)
    state = cfg_state(ex)
    if state == "foreign" and not force:
        raise CfgForeignError("%s exists and was not written by this tool: it is not overwritten without "
                              "confirmation" % path)
    if state != "same":
        atomic_write_text(path, cfg_text(ex))
    ex.cfg_written_sha256 = _cfg_sha256(ex)
    return path


# ======================================================================== validation
def _has_control(text):
    """Line breaks, control characters and undecodable bytes (lone surrogates)."""
    return any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in text)


def _is_number(text):
    """A finite number as float() reads it, in plain ASCII without blanks or '_' (it is emitted as typed)."""
    return bool(_NUMBER.fullmatch(text)) and math.isfinite(float(text))


def _uses(text, name):
    return "{%s}" % name in text


def _check_text(field, value, problems, on_command_line=True):
    """Rules of every value; True when it may be looked at further."""
    if _has_control(value):
        problems.append(Issue(field, "%s holds a line break or control character: %r" % (field, value)))
        return False
    if on_command_line and value.startswith("-") and not _is_number(value):
        problems.append(Issue(field, "%s starts with '-' and would be read as a switch: %r" % (field, value)))
        return False
    return True


def _check_path(ex, field, problems, warnings, escape=None):
    """Rules of a non-empty path field; returns its expanded text or None."""
    value = getattr(ex, field)
    try:
        path = expand(value, ex, escape)
    except ExtractError as e:
        problems.append(Issue(field, "%s: %s" % (field, e)))
        return None
    if not _check_text(field, path, problems, bool(X.field_switches(field))):
        return None
    if any(c.isspace() for c in path):
        warnings.append(Issue(field, "%s holds white space: %r" % (field, path)))
    if path.startswith("~") or "$" in path:
        warnings.append(Issue(field, "%s: '~' and '$' are not expanded (no shell is used): %r" % (field, path)))
    return path


def _check_workdir(ex, problems, warnings):
    if _has_control(ex.workdir):
        problems.append(Issue("workdir", "workdir holds a line break or control character: %r" % ex.workdir))
    elif not ex.workdir or not os.path.isdir(ex.workdir):
        problems.append(Issue("workdir", "workdir: the work directory %s does not exist" % (ex.workdir or "(empty)")))
    elif any(c.isspace() for c in ex.workdir):
        warnings.append(Issue("workdir", "workdir holds white space: %r" % ex.workdir))


def _check_name(ex, name, problems):
    """Rules of lib, cell and the views."""
    value = getattr(ex, name)
    if not value:
        problems.append(Issue(name, "%s is empty" % name))
    elif any(c.isspace() for c in value):
        problems.append(Issue(name, "%s holds white space: %r" % (name, value)))
    elif _check_text(name, value, problems) and name == "cell" and (value in (".", "..") or "/" in value):
        problems.append(Issue(name, "cell %r cannot name a directory (it names the run directory)" % value))


def validate_cfg(ex):
    """(problems, warnings) of what write_cfg needs: work directory, cfg file field, cfg pairs."""
    problems, warnings = [], []
    _check_workdir(ex, problems, warnings)
    if not ex.cfg_file:
        problems.append(Issue("cfg_file", "cfg_file is empty"))
    else:
        for name in PLACEHOLDERS:
            if _uses(ex.cfg_file, name):
                _check_name(ex, name, problems)
        _check_path(ex, "cfg_file", problems, warnings)
    p, w = _check_pairs(ex.cfg)
    return problems + p, warnings + w


def _command_problem(ex, word):
    """Why the first word of the xcalibre command cannot be started, '' when it can."""
    if "/" in word:
        path = os.path.join(os.path.abspath(ex.workdir), word)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return ""
        why = "%r is not an executable file" % word
    elif shutil.which(word):
        return ""
    else:
        why = "%r is not found on PATH" % word
    return ("xcalibre command: %s (an alias or function of the interactive shell is not visible to the tool: enter "
            "the path of the script behind it)" % why)


def validate(ex, steps=None):
    """(problems, warnings) of a run of `steps` (default: the selected ones), lists of Issue. Problems block it."""
    problems, warnings = [], []
    steps = selected_steps(ex, steps)
    if not steps:
        problems.append(Issue("steps", "steps: no step is selected"))
    lpe = "lpe" in steps
    _check_workdir(ex, problems, warnings)

    # ---- command and extra arguments
    for field, text, what in [("xcalibre", ex.xcalibre, "xcalibre command")] + [
            ("extra_args:" + s, ex.extra_args.get(s, ""), "extra arguments of step %s" % s) for s in steps]:
        if _has_control(text):
            problems.append(Issue(field, "%s: line break or control character in %r" % (what, text)))
            continue
        try:
            words = _split(text, what)
        except ExtractError as e:
            problems.append(Issue(field, str(e)))
            continue
        if field == "xcalibre":
            if not (words and words[0]):
                problems.append(Issue(field, "xcalibre command is empty"))
            elif not any(i.field == "workdir" for i in problems):
                why = _command_problem(ex, words[0])
                if why:
                    problems.append(Issue(field, why))
        if any(w.startswith("~") or "$" in w for w in words):
            warnings.append(Issue(field, "%s: '~' and '$' are not expanded (no shell is used): %s" % (what, text)))

    # ---- values of the switches, each field once, in the order of the registry
    paths = OrderedDict()                                     # file field -> expanded text
    used = OrderedDict((s.field, s) for step in steps for s in X.switches(step) if s.field)
    needed = set(p for p in PLACEHOLDERS for f in used if f in FILE_FIELDS and _uses(getattr(ex, f), p))
    if lpe:
        needed |= set(p for p in PLACEHOLDERS if _uses(ex.lpe_output, p))
    for field in [p for p in PLACEHOLDERS if p in needed and p not in used] + list(used):
        s = used.get(field) or X.field_switches(field)[0]
        value = getattr(ex, field)
        if s.kind == "name":
            _check_name(ex, field, problems)
        elif not value:
            if s.required:
                problems.append(Issue(field, "%s is empty" % field))
        elif s.kind == "file":
            path = _check_path(ex, field, problems, warnings)
            if path is not None:
                paths[field] = path
        elif s.kind == "number":
            if not _is_number(value):
                problems.append(Issue(field, "%s is not a finite number: %r (plain digits and exponent, no unit or "
                                             "suffix)" % (field, value)))
            elif s.minimum is not None and float(value) < s.minimum:
                problems.append(Issue(field, "%s must not be below %g: %r" % (field, s.minimum, value)))
        else:
            _check_text(field, value, problems)

    # ---- one path, one file: also against the file of a step that is not selected (it would be overwritten)
    seen = {}
    for field in FILE_FIELDS:
        try:
            real = os.path.realpath(resolve(ex, getattr(ex, field))) if getattr(ex, field) else ""
        except (ExtractError, ValueError):
            continue
        if real and real in seen:
            problems.append(Issue(field, "%s and %s are the same file: %s" % (seen[real], field, real)))
        seen.setdefault(real, field)

    if lpe:
        # ---- input files of a step that is not part of this run
        for s in X.switches("lpe"):
            maker = X.producer(s.field) if s.role == "input" else ""
            if not maker or maker in steps or s.field not in paths or not os.path.isdir(ex.workdir):
                continue
            path = resolve(ex, getattr(ex, s.field))
            try:
                st = os.stat(path) if os.path.isfile(path) else None
            except OSError:
                st = None
            if st is None:
                problems.append(Issue(s.field, "%s: %s does not exist and step %s is not selected"
                                      % (s.field, path, maker)))
            else:
                warnings.append(Issue(s.field, "%s: step %s is not selected, the existing file %s of %s is used"
                                      % (s.field, maker, path,
                                         time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)))))
        if ex.lpe_output:
            _check_path(ex, "lpe_output", problems, warnings, glob.escape)
        else:
            warnings.append(Issue("lpe_output", _NO_OUTPUT + ": the result of the LPE step cannot be checked and the "
                                                             "step will end 'unverified'"))
        p, w = _check_pairs(ex.cfg)
        problems += p
        warnings += w
    return problems, warnings


# ======================================================================== judge
def _signature(path):
    """(modification time in ns, size, inode, change time in ns) of a file, None when it does not exist. Inode and
    change time show a file that was copied into place with its old time and the same size."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns


def _lpe_files(ex):
    """Files matching the expected LPE output, sorted. Names from the setup are not read as wildcards."""
    pattern = os.path.join(glob.escape(os.path.abspath(ex.workdir)), expand(ex.lpe_output, ex, glob.escape))
    return sorted(set(os.path.normpath(p) for p in glob.glob(pattern) if os.path.isfile(p)))


def _some(names, limit=5):
    return ", ".join(names[:limit]) + (" and %d more" % (len(names) - limit) if len(names) > limit else "")


def _scan_subckt(path, cell):
    """(number of .SUBCKT lines, first name, cell found) of a CDL file; case ignored. O(file size), and constant
    memory also for a file without line breaks: only the first 64 KiB of a line are looked at."""
    count, first, found, at_start = 0, "", False, True
    with open(path, "rb") as fh:
        while True:
            chunk = fh.readline(_CHUNK)
            if not chunk:
                return count, first, found
            if at_start and chunk.lstrip()[:7].lower() == b".subckt":
                words = chunk.split(None, 2)
                if words[0].lower() == b".subckt":
                    count += 1
                    name = words[1].decode("utf-8", "replace") if len(words) > 1 else ""
                    first = first or name
                    found = found or name.lower() == cell.lower()
            at_start = chunk.endswith(b"\n")


class _Judge(object):
    """before() records the outputs of a step, judge() compares them after the step ended."""

    def __init__(self, ex, step):
        self.ex, self.step = ex, step
        field = X.output_field(step)
        self.out = resolve(ex, getattr(ex, field)) if field else ""
        self.old = {}
        self.cfg_sha = ""

    def files(self):
        if self.out:
            return [self.out]
        return _lpe_files(self.ex) if self.ex.lpe_output else []

    def before(self):
        if self.out:
            os.makedirs(os.path.dirname(self.out), exist_ok=True)
        self.old = dict((p, _signature(p)) for p in self.files())
        if self.step == "lpe":
            try:
                with open(cfg_path(self.ex), "rb") as fh:
                    self.cfg_sha = _sha256(fh.read())
            except OSError as e:
                self.cfg_sha = "unreadable (%s)" % (e.strerror or e)
            want = _cfg_sha256(self.ex)
            if self.cfg_sha != want:              # a long run whose result would be refused is not started
                raise ExtractError("%s was changed during the run and does not hold the config of this setup "
                                   "(SHA-256 on disk %s, expected %s)" % (cfg_path(self.ex), self._short(), want[:12]))

    def _short(self):
        return self.cfg_sha[:12] if len(self.cfg_sha) == 64 else self.cfg_sha

    def judge(self, returncode):
        """(status, first_error, checks)"""
        checks = [self._check("exit", returncode == 0, returncode, "0")]
        checks += self._lpe() if self.step == "lpe" else self._export()
        failed = [c for c in checks if c.state == "FAIL"]
        if failed:
            return "failed", "%s got %s expected %s" % (failed[0].name, failed[0].got, failed[0].expected), checks
        if any(c.state == "SKIP" and c.name != "gds.header" for c in checks):
            return "unverified", _NO_OUTPUT + ": the result was not checked; enter the file the step writes", checks
        return "ok", "", checks

    def _check(self, name, state, got, expected):
        if isinstance(state, bool):
            state = "PASS" if state else "FAIL"
        return Check("%s.%s" % (self.step, name), state, str(got), str(expected))

    def _fresh(self, now):
        """now: {path: signature} of the files that exist."""
        stale = [os.path.relpath(p, os.path.abspath(self.ex.workdir)) for p in sorted(now)
                 if self.old.get(p) == now[p]]
        return self._check("fresh", not stale, "unchanged: " + _some(stale) if stale else "new or rewritten",
                           "written by this step")

    def _export(self):
        """Checks of the CDL and GDS export: one output file of known format."""
        sig = _signature(self.out)
        there = sig is not None and os.path.isfile(self.out)
        got = "%d bytes" % sig[1] if there else "no file %s" % self.out
        checks = [self._check("file", there and sig[1] > 0, got, "a file with content")]
        content = "subckt" if self.step == "cdl" else "header"
        expected = ".SUBCKT %s" % self.ex.cell if self.step == "cdl" else GDS_HEADER.hex()
        if not there:
            return checks + [self._check("fresh", "SKIP", "no file", "written by this step"),
                             self._check(content, "SKIP", "no file", expected)]
        checks.append(self._fresh({self.out: sig}))
        if self.step == "cdl":
            count, first, found = _scan_subckt(self.out, self.ex.cell)
            got = "%s found" if found else "none named %s"
            got = "%d .SUBCKT, " % count + got % self.ex.cell
            if first and not found:
                got += " (first: %s)" % first
            return checks + [self._check(content, found, got, expected)]
        with open(self.out, "rb") as fh:
            head = fh.read(4)
        if head[:2] == GZIP_MAGIC:
            return checks + [self._check(content, "SKIP", "compressed, header not checked", expected)]
        return checks + [self._check(content, head == GDS_HEADER, head.hex() or "nothing", expected)]

    def _lpe(self):
        want = _cfg_sha256(self.ex)
        checks = [self._check("cfg", self.cfg_sha == want, self._short(), want[:12])]
        if not self.ex.lpe_output:
            return checks + [self._check("output", "SKIP", "lpe_output not set", "a file with content"),
                             self._check("fresh", "SKIP", "lpe_output not set", "written by this step")]
        now = OrderedDict((p, _signature(p)) for p in _lpe_files(self.ex))
        now = OrderedDict((p, sig) for p, sig in now.items() if sig is not None)
        if not now:
            return checks + [self._check("output", False, "no file matching %s" % expand(self.ex.lpe_output, self.ex),
                                         "a file with content"),
                             self._check("fresh", "SKIP", "no file", "written by this step")]
        base = os.path.abspath(self.ex.workdir)
        empty = [os.path.relpath(p, base) for p, sig in now.items() if sig[1] == 0]
        got = "empty: " + _some(empty) if empty else "%d file(s), %d bytes: %s" % (
            len(now), sum(sig[1] for sig in now.values()), _some([os.path.relpath(p, base) for p in now]))
        return checks + [self._check("output", not empty, got, "a file with content"), self._fresh(now)]


# ======================================================================== run
def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class _Record(object):
    """run.json of a run: rewritten (atomically) at the start of the run and at every change of a step."""

    def __init__(self, ex, jobs, setup_path):
        self.workdir = os.path.abspath(ex.workdir)
        self.dir = run_dir(ex)
        self.lock = threading.Lock()              # a cancelled step ends in another thread than the running one
        self.logs = dict((step, job.log_path) for step, job in jobs.items())
        self.steps = OrderedDict((step, OrderedDict([
            ("step", step), ("argv", list(job.argv)), ("cwd", job.cwd), ("status", "waiting"), ("returncode", None),
            ("started", None), ("ended", None), ("elapsed_s", None), ("first_error", ""), ("checks", []),
            ("console_log", "")])) for step, job in jobs.items())
        self.data = OrderedDict([
            ("tool", "EMIRTool"), ("version", __version__), ("state", "waiting"), ("result", None),
            ("setup", os.path.abspath(setup_path) if setup_path else ""), ("lib", ex.lib), ("cell", ex.cell),
            ("started", None), ("ended", None),
            ("cfg", OrderedDict([("path", cfg_path(ex)), ("sha256", _cfg_sha256(ex))]) if "lpe" in jobs else None),
            ("steps", list(self.steps.values()))])

    def begin(self, step):
        with self.lock:
            os.makedirs(self.dir, exist_ok=True)
            if self.data["state"] == "waiting":
                for log in self.logs.values():    # a log of an earlier run must not pass for one of this run
                    if os.path.lexists(log):
                        os.unlink(log)
                self.data.update(state="running", started=_now())
            self.steps[step].update(status="running", started=_now(), console_log=self.logs[step])
            self._write()

    def end(self, step, result):
        with self.lock:
            self.steps[step].update(
                status=result.status, returncode=result.returncode, ended=_now(),
                elapsed_s=round(result.elapsed_s, 3), first_error=result.first_error, console_log=result.log_path,
                checks=[OrderedDict([("name", c.name), ("state", c.state), ("got", c.got), ("expected", c.expected)])
                        for c in result.checks])
            left = [s for s in self.steps.values() if s["status"] in ("waiting", "running")]
            if not left:
                bad = [s["status"] for s in self.steps.values() if s["status"] != "ok"]
                self.data.update(state="finished", ended=_now(), result=bad[0] if bad else "ok")
            if os.path.isdir(self.workdir):       # never create a work directory that has gone
                self._write()

    def _write(self):
        atomic_write_text(os.path.join(self.dir, "run.json"), json.dumps(self.data, indent=2) + "\n")


def build_run(ex, steps=None, setup_path=""):
    """Jobs of a run in order, for JobRunner.submit_chain or run_all(jobs, chain=True); label = step name.

    Nothing is written before the first job starts. The setup is copied: later edits do not reach the run.
    ExtractError when validate() reports a problem or the cfg file is not in place (call write_cfg first)."""
    ex = copy.deepcopy(ex)
    steps = selected_steps(ex, steps)
    problems, _ = validate(ex, steps)
    if problems:
        raise ExtractError("; ".join(str(p) for p in problems))
    if "lpe" in steps and cfg_state(ex) != "same":
        raise ExtractError("%s does not hold the config of this setup: write it first" % cfg_path(ex))
    cwd = os.path.abspath(ex.workdir)
    hint = "the xcalibre command (setup field xcalibre, --xcalibre)"
    jobs = OrderedDict((step, Job(step_command(ex, step), cwd, step,
                                  os.path.join(run_dir(ex), step + ".console.log"), setting_hint=hint))
                       for step in steps)
    record = _Record(ex, jobs, setup_path)

    def hooks(step, job):
        judge = _Judge(ex, step)

        def before():
            if not os.path.isdir(cwd):
                raise ExtractError("the work directory %s does not exist" % cwd)
            record.begin(step)
            judge.before()
        job.before, job.judge = before, judge.judge
        job.after = lambda result: record.end(step, result)
    for step, job in jobs.items():
        hooks(step, job)
    return list(jobs.values())


def summary(jobs, results):
    """(state, text) of a finished run: 'PASS', 'FAIL' or 'UNVERIFIED' and the one line that says why, from the first
    step that is not 'ok' and the file to look at."""
    n_ok = sum(1 for r in results if r.status == "ok")
    if n_ok == len(jobs):
        return "PASS", "EXTRACT PASS: %d of %d steps ok" % (n_ok, len(jobs))
    job, res = [(j, r) for j, r in zip(jobs, results) if r.status != "ok"][0]
    state = "UNVERIFIED" if res.status == "unverified" else "FAIL"
    look = res.log_path or os.path.join(os.path.dirname(job.log_path), "run.json")
    return state, "EXTRACT %s: %s %s: %s%s" % (state, job.label, res.status, res.first_error,
                                               " -- look at: " + look if os.path.exists(look) else "")
