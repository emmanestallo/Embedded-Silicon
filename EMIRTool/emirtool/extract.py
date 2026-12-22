"""
extract.py -- the parasitic extraction of a cell: commands, emir.cfg, validation and judge of the steps cdl, gds and
lpe (no Qt). The chain with the other preprocessing steps is in prep.py.

Tool assumed: the in-house wrapper `xcalibre` (no manual, no version known); every switch and cfg key is unchecked
and comes from the registry xcalibre.py. Nothing here starts a process.

emir.cfg is written before a run that includes the LPE step: write_cfg(ex, force) raises CfgForeignError for a file
the tool did not write; save the setup after it (ownership hash).
A step is judged from the files it leaves, not from its exit code alone and never from console messages: before a
step starts, the signature of its outputs is recorded (modification time, size, inode, change time); an output is
fresh when the signature changed. No wall clock is involved (the work directory may be on a file server with another
clock).
"""
import glob
import os
import re
import time
from collections import OrderedDict

from . import core
from . import xcalibre as X
from .core import GZIP_MAGIC, Check, FlowError, ForeignFileError, Issue, command_line, sha256
from .setup import atomic_write_text

__all__ = ["ExtractError", "CfgForeignError", "Issue", "Check", "names", "expand", "resolve", "step_command",
           "command_line", "selected_steps", "cfg_text", "cfg_path", "parse_cfg", "validate", "validate_cfg",
           "cfg_state", "write_cfg", "run_dir", "spf_pattern", "spf_files", "spf_path", "Judge"]

ExtractError = FlowError
CfgForeignError = ForeignFileError
SPF_LABEL = "Power SPF file"                  # form label of spf_file; messages name label, field and option
NO_SPF = "%s (spf_file, --spf PATTERN) is not set" % SPF_LABEL
PLACEHOLDERS = ("cell", "lib")                # {cell}, {lib}: attributes of Extraction
FILE_FIELDS = tuple(OrderedDict.fromkeys(s.field for s in X.SWITCHES if s.kind == "file"))
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_CFG_LINE = re.compile(r"[ \t]*([A-Za-z][A-Za-z0-9_]*):[ \t]+(\S(?:.*\S)?)[ \t]*")
GDS_HEADER = b"\x00\x06\x00\x02"              # record length 6, record type HEADER, data type 2-byte integer


# ======================================================================== paths and commands
def names(ex):
    """Values of the placeholders."""
    return OrderedDict((p, getattr(ex, p)) for p in PLACEHOLDERS)


def expand(text, ex, escape=None):
    return core.expand(text, names(ex), escape)


def resolve(ex, text):
    """Absolute path of a path field after placeholder expansion, seen from the work directory."""
    return core.join(ex.workdir, expand(text, ex))


def cfg_path(ex):
    return resolve(ex, ex.cfg_file)


def run_dir(ex):
    """Tool-owned directory with the console logs and run.json of the preprocessing of a cell."""
    return os.path.join(os.path.abspath(ex.workdir), core.RUNS, "prep", ex.cell or "_no_cell")


def spf_pattern(ex):
    """The power SPF field as a glob pattern; the inserted names are not read as wildcards."""
    return expand(ex.spf_file, ex, glob.escape)


def spf_files(ex):
    """Files (absolute, sorted) matching the power SPF field."""
    return core.matches(ex.workdir, spf_pattern(ex)) if ex.spf_file else []


def spf_path(ex):
    """The one power SPF file; FlowError when the field is empty or does not match exactly one file."""
    if not ex.spf_file:
        raise FlowError(NO_SPF)
    return core.one_match(ex.workdir, spf_pattern(ex), "spf_file")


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
    argv = core.split_args(ex.xcalibre, "xcalibre command")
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
    return argv + core.split_args(ex.extra_args.get(step, ""), "extra arguments of step %s" % step)


# ======================================================================== emir.cfg
def cfg_text(ex):
    """The config file: one `KEY: VALUE` line per pair, no comment line (whether one is accepted is unknown)."""
    return "".join("%s: %s\n" % (k, v) for k, v in ex.cfg)


def _cfg_sha256(ex):
    return sha256(cfg_text(ex).encode("utf-8", "backslashreplace"))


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
        elif core.has_control(value):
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
            sha = sha256(fh.read())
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
        raise CfgForeignError(core.foreign_text(path))
    if state != "same":
        atomic_write_text(path, cfg_text(ex))
    ex.cfg_written_sha256 = _cfg_sha256(ex)
    return path


# ======================================================================== validation
def _uses(text, name):
    return "{%s}" % name in text


def validate_cfg(ex):
    """(problems, warnings) of what write_cfg needs: work directory, cfg file field, cfg pairs."""
    problems, warnings = [], []
    check_workdir(ex, problems, warnings)
    for name in PLACEHOLDERS:
        if _uses(ex.cfg_file, name):
            core.check_name(name, getattr(ex, name), problems)
    core.check_path("cfg_file", ex.cfg_file, names(ex), problems, warnings)
    p, w = _check_pairs(ex.cfg)
    return problems + p, warnings + w


def check_workdir(ex, problems, warnings):
    core.check_directory("workdir", ex.workdir, "work directory", problems, warnings)


def check_xcalibre(ex, problems, warnings):
    core.check_command("xcalibre", ex.xcalibre, "xcalibre command", ex.workdir, problems, warnings)


def validate(ex, steps=None):
    """(problems, warnings) of the extraction steps `steps` (default: the selected ones), lists of Issue. Problems
    block a run."""
    problems, warnings = [], []
    steps = selected_steps(ex, steps)
    if not steps:
        problems.append(Issue("steps", "steps: no step is selected"))
    lpe = "lpe" in steps
    check_workdir(ex, problems, warnings)

    # ---- command and extra arguments
    check_xcalibre(ex, problems, warnings)
    for s in steps:
        core.check_words("extra_args:" + s, ex.extra_args.get(s, ""), "extra arguments of step %s" % s, problems,
                         warnings)

    # ---- values of the switches, each field once, in the order of the registry
    paths = OrderedDict()                                     # file field -> expanded text
    used = OrderedDict((s.field, s) for step in steps for s in X.switches(step) if s.field)
    needed = set(p for p in PLACEHOLDERS for f in used if f in FILE_FIELDS and _uses(getattr(ex, f), p))
    if lpe:
        needed |= set(p for p in PLACEHOLDERS if _uses(ex.spf_file, p))
    for field in [p for p in PLACEHOLDERS if p in needed and p not in used] + list(used):
        s = used.get(field) or X.field_switches(field)[0]
        value = getattr(ex, field)
        if s.kind == "name":
            core.check_name(field, value, problems)
        elif not value:
            if s.required:
                problems.append(Issue(field, "%s is empty" % field))
        elif s.kind == "file":
            path = core.check_path(field, value, names(ex), problems, warnings)
            if path is not None:
                paths[field] = path
        elif s.kind == "number":
            if not core.is_number(value):
                problems.append(Issue(field, "%s is not a finite number: %r (plain digits and exponent, no unit or "
                                             "suffix)" % (field, value)))
            elif s.minimum is not None and float(value) < s.minimum:
                problems.append(Issue(field, "%s must not be below %g: %r" % (field, s.minimum, value)))
        else:
            core.check_text(field, value, problems)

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
        if ex.spf_file:
            core.check_path("spf_file", ex.spf_file, names(ex), problems, warnings, glob.escape, False)
        else:
            warnings.append(Issue("spf_file", NO_SPF + ": the result of step lpe cannot be checked and the step "
                                                       "will end 'unverified'"))
        p, w = _check_pairs(ex.cfg)
        problems += p
        warnings += w
    return problems, warnings


# ======================================================================== judge
def _scan_subckt(path, cell):
    """(number of .SUBCKT lines, first name, cell found) of a CDL file; case ignored. O(file size), and constant
    memory also for a file without line breaks: only the first 64 KiB of a line are looked at."""
    count, first, found, at_start = 0, "", False, True
    with open(path, "rb") as fh:
        while True:
            chunk = fh.readline(core.CHUNK)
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


class Judge(object):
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
        return spf_files(self.ex)

    def before(self):
        if self.out:
            os.makedirs(os.path.dirname(self.out), exist_ok=True)
        self.old = dict((p, core.signature(p)) for p in self.files())
        if self.step == "lpe":
            try:
                with open(cfg_path(self.ex), "rb") as fh:
                    self.cfg_sha = sha256(fh.read())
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
        return core.verdict(checks, NO_SPF + ": the result was not checked; enter the file the step writes",
                            ("gds.header",))

    def _check(self, name, state, got, expected):
        return core.check("%s.%s" % (self.step, name), state, got, expected)

    def _fresh(self, now):
        """now: {path: signature} of the files that exist."""
        stale = [os.path.relpath(p, os.path.abspath(self.ex.workdir)) for p in sorted(now)
                 if self.old.get(p) == now[p]]
        return self._check("fresh", not stale, "unchanged: " + core.some(stale) if stale else "new or rewritten",
                           "written by this step")

    def _export(self):
        """Checks of the CDL and GDS export: one output file of known format."""
        sig = core.signature(self.out)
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
        if not self.ex.spf_file:
            return checks + [self._check("output", "SKIP", "spf_file not set", "a file with content"),
                             self._check("fresh", "SKIP", "spf_file not set", "written by this step")]
        now = OrderedDict((p, core.signature(p)) for p in spf_files(self.ex))
        now = OrderedDict((p, sig) for p, sig in now.items() if sig is not None)
        if not now:
            return checks + [self._check("output", False, "no file matching %s" % expand(self.ex.spf_file, self.ex),
                                         "a file with content"),
                             self._check("fresh", "SKIP", "no file", "written by this step")]
        base = os.path.abspath(self.ex.workdir)
        empty = [os.path.relpath(p, base) for p, sig in now.items() if sig[1] == 0]
        got = "empty: " + core.some(empty) if empty else "%d file(s), %d bytes: %s" % (
            len(now), sum(sig[1] for sig in now.values()), core.some([os.path.relpath(p, base) for p in now]))
        return checks + [self._check("output", not empty, got, "a file with content"), self._fresh(now)]
