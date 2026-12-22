"""
extract.py -- the parasitic extraction of a cell: commands, emir.cfg, validation and judge of the steps cdl, gds and
lpe (no Qt). The chain with the other preprocessing steps is in prep.py.

Tool assumed: the in-house wrapper `xcalibre` (no manual, no version known); every switch and cfg key is unchecked
and comes from the registry xcalibre.py. Nothing here starts a process.

The three commands start in the verification folder and every path here is seen from it. That folder and the folders in
it are made outside this tool and must exist: nothing here creates a folder (no_new_folder is the rule for the others).
The LPE step gets the config file only with power extraction (ex.power_extract: the row X.POWER_KEY of the config
table); without it a run neither writes nor checks emir.cfg. With it emir.cfg is written before the run:
write_cfg(ex, force) raises CfgForeignError for a file the tool did not write; save the setup after it (ownership hash).
A step is judged from the files it leaves, not from its exit code alone and never from console messages: before a
step starts, the signature of its outputs is recorded (modification time, size, inode, change time); an output is
fresh when the signature changed. No wall clock is involved (the folder may be on a file server with another
clock).

The LPE step writes the power SPF file (field spf_file) with power extraction and the SPF file (spf_plain_file) without
it: result_fields(). The later steps read only the power SPF file. Both lie in a folder that the wrapper names after the
cell and the run date. So these fields are patterns and match the files of earlier dates as well: core.newest() is the
one rule for the file that is meant, and spf_pick() applies it for every reader. Files of other corners and temperatures
lie in the same folder; the default patterns name the ones of the setup.

The wrapper leaves a result file that exists already as it is (X.NO_REWRITE), so a step whose target() exists is not
started unless the engineer confirmed that this file is deleted. The question is asked before the run with existing();
Judge.before() deletes the confirmed file right before its step, and refuses to start the step with any other one.
"""
import glob
import os
import re
import stat
import time
from collections import OrderedDict, namedtuple

from . import core
from . import xcalibre as X
from .core import GZIP_MAGIC, Check, FlowError, ForeignFileError, Issue, command_line, sha256
from .setup import atomic_write_text

__all__ = ["ExtractError", "CfgForeignError", "Issue", "Check", "names", "expand", "verif_dir", "area", "resolve",
           "no_new_folder", "step_command", "command_line", "selected_steps", "cfg_text", "cfg_path", "parse_cfg",
           "validate", "validate_cfg", "cfg_state", "write_cfg", "run_dir", "RESULTS", "result_field", "result_fields",
           "cfg_given", "cfg_use", "step_switches", "no_spf", "spf_names", "spf_pattern", "spf_text",
           "spf_files", "spf_pick", "spf_path", "spf_line", "check_spf", "today", "Target",
           "target", "existing", "Judge"]

ExtractError = FlowError
CfgForeignError = ForeignFileError
RESULTS = OrderedDict((("spf_file", "Power SPF file"), ("spf_plain_file", "SPF file")))    # of the LPE: field, label
NO_SPF = "Power SPF file (spf_file, --spf PATTERN) is not set"
PLACEHOLDERS = ("cell", "lib")                # {cell}, {lib}: attributes of Extraction
FILE_FIELDS = tuple(OrderedDict.fromkeys(s.field for s in X.SWITCHES if s.kind == "file"))
DATE_SEAM = "_EMIRTOOL_DATE"                  # environment variable of the tests: yyyymmdd in place of today
_WHOLE = re.compile(r"-?[0-9]+")
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_CFG_LINE = re.compile(r"[ \t]*([A-Za-z][A-Za-z0-9_]*):[ \t]+(\S(?:.*\S)?)[ \t]*")
GDS_HEADER = b"\x00\x06\x00\x02"              # record length 6, record type HEADER, data type 2-byte integer


# ======================================================================== power extraction and its config file
def cfg_given(ex):
    """The extra arguments of the LPE step give a config file."""
    try:
        return X.CFG_SWITCH in core.split_args(ex.extra_args.get("lpe", ""), "")
    except FlowError:                                         # reported by the rules of the field
        return False


def result_field(ex):
    """The field with the file the LPE step writes."""
    return "spf_file" if ex.power_extract else "spf_plain_file"


def result_fields(ex):
    """The fields a result of the LPE step may match: both when the extra arguments give a config file, because which
    file the wrapper then writes is not known."""
    return tuple(RESULTS) if cfg_given(ex) and not ex.power_extract else (result_field(ex),)


def cfg_use(ex):
    """Whether a run writes the config file and passes it to the extraction, and why not; one short line."""
    if ex.power_extract:
        return "passed in the run: %s %s" % (X.CFG_SWITCH, ex.cfg_file)
    if cfg_given(ex):
        return "not written: %s is in Extra arguments" % X.CFG_SWITCH
    values = [value for key, value in ex.cfg if key == X.POWER_KEY]
    if not values:
        return "not passed: there is no row %s: YES" % X.POWER_KEY
    return "not passed: %s is %s" % (X.POWER_KEY, "NO" if values == ["NO"] else "not YES")


def step_switches(ex, step):
    """X.switches() without the one of the config file when power extraction is off."""
    return [s for s in X.switches(step) if s.role != "cfg" or ex.power_extract]


def no_spf(field):
    return NO_SPF if field == "spf_file" else "%s (%s) is not set" % (RESULTS[field], field)


# ======================================================================== paths and commands
def names(ex):
    """Values of the placeholders."""
    return OrderedDict((p, getattr(ex, p)) for p in PLACEHOLDERS)


def expand(text, ex, escape=None):
    return core.expand(text, names(ex), escape)


def verif_dir(ex):
    """The verification folder, absolute; FlowError when the field is empty."""
    if not ex.verif_dir.strip():
        raise FlowError("verif_dir is empty: name the verification folder (--verif-dir DIR)")
    return core.join(ex.workdir, os.path.expanduser(ex.verif_dir))


def area(ex):
    """The directory inside which generated files name each other with `..` (core.seen_from). '' when the verification
    folder is the work area itself: that is the layout of a version 1 setup, which used absolute paths."""
    work = os.path.abspath(ex.workdir)
    return "" if not ex.verif_dir.strip() or verif_dir(ex) == work else work


def resolve(ex, text):
    """Absolute path of a path field after placeholder expansion, seen from the verification folder."""
    return core.join(verif_dir(ex), expand(text, ex))


def no_new_folder(ex, folder):
    """Why this tool may not make a missing folder (absolute path), '' when it may or when the folder is there. The
    verification folder and everything in it come from outside. When the work area itself lies in it, as with a setup
    of version 1, the folders of the tool and of the XA run have no other place."""
    if os.path.isdir(folder) or not ex.verif_dir.strip():
        return ""
    try:
        verif = os.path.realpath(verif_dir(ex))
    except (FlowError, ValueError):                           # reported by the rules of the field
        return ""
    if core.inside(os.path.realpath(ex.workdir), verif) or not core.inside(os.path.realpath(folder), verif):
        return ""
    return "%s does not exist, and EMIRTool makes no folder in the verification folder: make it, or correct the path" \
        % folder


def cfg_path(ex):
    return resolve(ex, ex.cfg_file)


def run_dir(ex):
    """Tool-owned directory with the console logs and run.json of the preprocessing of a cell."""
    return os.path.join(os.path.abspath(ex.workdir), core.RUNS, "prep", ex.cell or "_no_cell")


def _spf_values(ex, date, escape):
    """Values of the placeholders of the SPF fields: those of every file field, and the ones only they have. The
    temperature is spelled as in the name of the file: -40 is m40."""
    out = OrderedDict((p, escape(getattr(ex, p))) for p in PLACEHOLDERS + X.SPF_FIELDS)
    if _WHOLE.fullmatch(ex.temp):
        out["temp"] = ex.temp.replace("-", "m")
    out[X.SPF_DATE] = date
    return out


def spf_names(ex):
    """The values as parts of a glob pattern: they are not read as wildcards, {date} stands for any run date."""
    return _spf_values(ex, core.DATE_GLOB, glob.escape)


# field: a key of RESULTS; the default is the power SPF file, the one that is read after the extraction
def spf_pattern(ex, field="spf_file"):
    """The field as a glob pattern."""
    try:
        return core.expand(getattr(ex, field), spf_names(ex))
    except FlowError as e:
        raise FlowError("%s: %s" % (field, e))


def spf_text(ex, field="spf_file"):
    """The field for a message."""
    return core.expand(getattr(ex, field), _spf_values(ex, core.DATE_TEXT, str))


def spf_files(ex, field="spf_file"):
    """Files (absolute, sorted) matching the field."""
    return core.matches(verif_dir(ex), spf_pattern(ex, field)) if getattr(ex, field) else []


def spf_pick(ex, field="spf_file"):
    """core.Pick of the file; FlowError when the field is empty or matches no file."""
    if not getattr(ex, field):
        raise FlowError(no_spf(field))
    hint = ""
    if field == "spf_file":
        hint = "run the step Parasitic extraction with %s: YES" % X.POWER_KEY if ex.power_extract else \
            "%s and run the step Parasitic extraction" % X.power_on_text(ex.cfg)
    return core.pick(verif_dir(ex), spf_pattern(ex, field), field, hint)


def spf_path(ex):
    return spf_pick(ex).path


def spf_line(ex, field="spf_file"):
    """The file with its modification time, or why there is none, for a view."""
    try:
        return spf_pick(ex, field).text()
    except FlowError as e:
        return str(e)


def check_spf(ex, warnings, field="spf_file"):
    """Warnings of the field, for every reader: a temperature whose spelling in the file name is not known, and several
    matches in the folder of the file that is used."""
    if _uses(getattr(ex, field), "temp") and ex.temp and not _WHOLE.fullmatch(ex.temp):
        warnings.append(Issue("temp", "temp is no whole number: how %r is spelled in the name of the %s is not known, "
                                      "{temp} in %s is used as typed" % (
                                          ex.temp, RESULTS[field].replace("Power", "power"), field)))
    try:
        text = spf_pick(ex, field).warning(verif_dir(ex))
    except FlowError:                                         # reported by the rules of the field
        return
    if text:
        warnings.append(Issue(field, "%s: %s. %s" % (field, text, X.SPF_EXACT % RESULTS[field])))


# ======================================================================== result files from before the run
def today():
    """The run date as the wrapper writes it into the name of the run folder: local time."""
    return os.environ.get(DATE_SEAM) or time.strftime("%Y%m%d")


class Target(namedtuple("Target", "step path key size modified link why")):
    """A file that is there before its step runs. key: what tells it from a later file of the same name; why: the
    reason why it is not a file this tool may delete, '' for a regular file or a link to one."""
    __slots__ = ()

    def detail(self):
        return "%s%d bytes, modified %s" % ("link, " if self.link else "", self.size, self.modified)

    def refusal(self):
        return "%s is %s and is not deleted, and %s: move it away" % (self.path, self.why, X.NO_REWRITE) \
            if self.why else ""


def target(ex, step):
    """Path of the file the step is about to write, '' when it is not known: the field is empty, the one of the SPF
    file holds a wildcard, or the LPE step may write either file of result_fields()."""
    if step != "lpe":
        text = getattr(ex, X.output_field(step))
        return resolve(ex, text) if text else ""
    fields = result_fields(ex)
    text = getattr(ex, fields[0]) if len(fields) == 1 else ""
    if not text or glob.has_magic(text):
        return ""
    return core.join(verif_dir(ex), core.expand(text, _spf_values(ex, today(), str)))


def existing(ex, step):
    """Target of the step when something has its name already, else None."""
    path = target(ex, step)
    try:
        own = os.lstat(path) if path else None
    except (FileNotFoundError, NotADirectoryError):
        own = None
    except OSError as e:
        raise ExtractError("%s cannot be looked at: %s" % (path, e.strerror or e))
    if own is None:
        return None
    link = stat.S_ISLNK(own.st_mode)
    try:
        st = os.stat(path)
        why = "" if stat.S_ISREG(st.st_mode) else "a folder" if stat.S_ISDIR(st.st_mode) else "no regular file"
    except OSError:
        st, why = own, "a link that leads nowhere"
    return Target(step, path, (own.st_mtime_ns, own.st_size, own.st_ino), st.st_size, core.stamp((st.st_mtime_ns,)),
                  link, why)


def _make_way(ex, step, confirmed):
    """Delete the file in the way of the step when `confirmed` (Targets) holds it: [Target] or []. FlowError, and
    nothing is deleted, for anything else in that place. A link is deleted, not the file it leads to."""
    now = existing(ex, step)
    if now is None:
        return []
    if now.why:
        raise ExtractError(now.refusal())
    if (now.path, now.key) not in [(t.path, t.key) for t in confirmed]:
        raise ExtractError("%s exists (%s) and its deletion was not confirmed for this run, and %s" % (
            now.path, now.detail(), X.NO_REWRITE))
    try:
        os.unlink(now.path)
    except OSError as e:
        raise ExtractError("%s cannot be deleted (%s), and %s" % (now.path, e.strerror or e, X.NO_REWRITE))
    return [now]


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
    for s in step_switches(ex, step):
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


def cfg_sha256(ex):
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
    if sha == cfg_sha256(ex):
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
        atomic_write_text(path, cfg_text(ex), make_dir=False)
    ex.cfg_written_sha256 = cfg_sha256(ex)
    return path


# ======================================================================== validation
def _uses(text, name):
    return "{%s}" % name in text


def validate_cfg(ex):
    """(problems, warnings) of what write_cfg needs: folders, cfg file field, cfg pairs."""
    problems, warnings = [], []
    check_workdir(ex, problems, warnings)
    there = check_verif_dir(ex, problems, warnings)
    for name in PLACEHOLDERS:
        if _uses(ex.cfg_file, name):
            core.check_name(name, getattr(ex, name), problems)
    if core.check_path("cfg_file", ex.cfg_file, names(ex), problems, warnings) is not None and there:
        _check_cfg_folder(ex, problems)
    p, w = _check_pairs(ex.cfg)
    return problems + p, warnings + w


def _check_cfg_folder(ex, problems):
    folder = os.path.dirname(cfg_path(ex))
    if not os.path.isdir(folder):
        problems.append(Issue("cfg_file", "cfg_file: the folder %s does not exist and EMIRTool does not create it: "
                                          "make it, or correct the path" % folder))


def _check_output_folders(ex, steps, paths, warnings):
    """A missing folder of a file the wrapper writes. Whether the wrapper makes it is not known: the run is not
    blocked, the checks of the step decide. A pattern in the folder part of an SPF file is not looked at: the wrapper
    makes the folder with the run date."""
    for field in [f for step in steps for f in (result_fields(ex) if step == "lpe" else [X.output_field(step)])]:
        text = paths.get(field)
        if text is None or (field in RESULTS and glob.has_magic(os.path.dirname(text))):
            continue
        folder = os.path.dirname(core.join(verif_dir(ex), text))
        if not os.path.isdir(folder):
            warnings.append(Issue(field, "%s: the folder %s does not exist. EMIRTool does not create it, and whether "
                                         "xcalibre does is not known" % (field, folder)))


def check_workdir(ex, problems, warnings):
    core.check_directory("workdir", ex.workdir, "work area", problems, warnings)


def check_verif_dir(ex, problems, warnings):
    """True when the verification folder is there."""
    try:
        path = verif_dir(ex)
    except FlowError as e:
        problems.append(Issue("verif_dir", str(e)))
        return False
    if core.has_control(ex.verif_dir):
        problems.append(Issue("verif_dir", "verif_dir holds a line break or control character: %r" % ex.verif_dir))
        return False
    if any(c.isspace() for c in ex.verif_dir):
        warnings.append(Issue("verif_dir", "verif_dir holds white space: %r" % ex.verif_dir))
    if os.path.isdir(path):
        return True
    if not os.path.isdir(ex.workdir):
        return False                                          # reported with the work area
    if os.path.lexists(path):
        problems.append(Issue("verif_dir", "verif_dir: %s is not a folder" % path))
    else:
        problems.append(Issue("verif_dir", "verif_dir: " + X.NO_VERIF % path))
    return False


def check_xcalibre(ex, cwd, problems, warnings):
    core.check_command("xcalibre", ex.xcalibre, "xcalibre command", cwd, problems, warnings)


def validate(ex, steps=None):
    """(problems, warnings) of the extraction steps `steps` (default: the selected ones), lists of Issue. Problems
    block a run."""
    problems, warnings = [], []
    steps = selected_steps(ex, steps)
    if not steps:
        problems.append(Issue("steps", "steps: no step is selected"))
    lpe = "lpe" in steps
    check_workdir(ex, problems, warnings)
    there = check_verif_dir(ex, problems, warnings)

    # ---- command and extra arguments
    check_xcalibre(ex, verif_dir(ex) if there else ex.workdir, problems, warnings)
    for s in steps:
        core.check_words("extra_args:" + s, ex.extra_args.get(s, ""), "extra arguments of step %s" % s, problems,
                         warnings)

    # ---- values of the switches, each field once, in the order of the registry
    paths = OrderedDict()                                     # file field -> expanded text
    used = OrderedDict((s.field, s) for step in steps for s in step_switches(ex, step) if s.field)
    needed = set(p for p in PLACEHOLDERS for f in used if f in FILE_FIELDS and _uses(getattr(ex, f), p))
    if lpe:
        needed |= set(p for p in PLACEHOLDERS for f in result_fields(ex) if _uses(getattr(ex, f), p))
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
        elif core.check_text(field, value, problems) and s.choices and value not in s.choices:
            warnings.append(Issue(field, "%s: %r is none of the known values %s" % (
                field, value, ", ".join(s.choices))))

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
            if not maker or maker in steps or s.field not in paths or not there:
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
        if there and "cfg_file" in paths:
            _check_cfg_folder(ex, problems)
        _check_results(ex, paths, problems, warnings)
        p, w = _check_pairs(ex.cfg)
        if not ex.power_extract:                              # the file is not used: only the row of the switch counts
            rows = ["cfg:%d" % i for i, (key, _) in enumerate(ex.cfg) if key == X.POWER_KEY]
            p, w = [i for i in p if i.field in rows], []
        problems += p
        warnings += w
    if there:
        _check_output_folders(ex, steps, paths, warnings)
    return problems, warnings


def _check_results(ex, paths, problems, warnings):
    """Rules of the files the LPE step writes, and of a config file among its extra arguments."""
    unknown = "which file xcalibre will write is not known, so an existing one is neither named before the run nor " \
              "deleted. %s; the check lpe.fresh then fails" % X.NO_REWRITE
    fields = [f for f in result_fields(ex) if getattr(ex, f)]
    if not fields:
        warnings.append(Issue(result_field(ex), no_spf(result_field(ex)) + ": the result of step lpe cannot be checked "
                                                                           "and the step will end 'unverified'"))
    for field in fields:
        paths[field] = core.check_path(field, getattr(ex, field), spf_names(ex), problems, warnings,
                                       on_command_line=False)
        check_spf(ex, warnings, field)
        if glob.has_magic(getattr(ex, field)) and not cfg_given(ex):
            warnings.append(Issue(field, "%s holds a wildcard: %s" % (field, unknown)))
    if cfg_given(ex) and ex.power_extract:
        problems.append(Issue("extra_args:lpe", "%s would be given twice: it is in the extra arguments of step lpe, "
                              "and %s: YES adds it. Remove it from the extra arguments, or set %s to NO in the config "
                              "table (--power-extract no)" % (X.CFG_SWITCH, X.POWER_KEY, X.POWER_KEY)))
    elif cfg_given(ex):
        warnings.append(Issue("extra_args:lpe", "the extra arguments of step lpe hold %s: %s" % (
            X.CFG_SWITCH, unknown)))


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

    def __init__(self, ex, step, overwrite=()):
        """overwrite: the Targets whose deletion is confirmed."""
        self.ex, self.step, self.overwrite, self.deleted = ex, step, overwrite, []
        field = X.output_field(step)
        self.out = resolve(ex, getattr(ex, field)) if field else ""
        self.old = {}
        self.cfg_sha = ""

    def files(self):
        if self.out:
            return [self.out]
        return sorted(set(p for field in result_fields(self.ex) for p in spf_files(self.ex, field)))

    def before(self):
        """Right before the process starts: nothing is deleted for a step that is not going to start."""
        if self.step == "lpe" and self.ex.power_extract:
            try:
                with open(cfg_path(self.ex), "rb") as fh:
                    self.cfg_sha = sha256(fh.read())
            except OSError as e:
                self.cfg_sha = "unreadable (%s)" % (e.strerror or e)
            want = cfg_sha256(self.ex)
            if self.cfg_sha != want:              # a long run whose result would be refused is not started
                raise ExtractError("%s was changed during the run and does not hold the config of this setup "
                                   "(SHA-256 on disk %s, expected %s)" % (cfg_path(self.ex), self._short(), want[:12]))
        self.deleted = _make_way(self.ex, self.step, self.overwrite)
        self.old = dict((p, core.signature(p)) for p in self.files())

    def _short(self):
        return self.cfg_sha[:12] if len(self.cfg_sha) == 64 else self.cfg_sha

    def judge(self, returncode):
        """(status, first_error, checks)"""
        checks = [self._check("exit", returncode == 0, returncode, "0")]
        checks += self._lpe() if self.step == "lpe" else self._export()
        return core.verdict(checks, no_spf(result_field(self.ex)) + ": the result was not checked; enter the file the "
                                                                    "step writes", ("gds.header",))

    def _check(self, name, state, got, expected):
        return core.check("%s.%s" % (self.step, name), state, got, expected)

    def _fresh(self, good, got):
        return self._check("fresh", good, got, "written by this step")

    def _seen(self, paths):
        return core.some([os.path.relpath(p, verif_dir(self.ex)) for p in paths])

    def _unchanged(self, paths):
        return "unchanged: %s (%s, %s)" % (self._seen(paths), X.NO_REWRITE, (
            "Overwrite or --overwrite deletes it first" if target(self.ex, self.step) else "delete it before the run"))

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
        fresh = self.old.get(self.out) != sig
        checks.append(self._fresh(fresh, "new or rewritten" if fresh else self._unchanged([self.out])))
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
        checks, fields = [], [f for f in result_fields(self.ex) if getattr(self.ex, f)]
        if self.ex.power_extract:
            want = cfg_sha256(self.ex)
            checks.append(self._check("cfg", self.cfg_sha == want, self._short(), want[:12]))
        if not fields:
            got = result_field(self.ex) + " not set"
            return checks + [self._check("output", "SKIP", got, "a file with content"),
                             self._check("fresh", "SKIP", got, "written by this step")]
        now = core.signatures(self.files())
        new = OrderedDict((p, sig) for p, sig in now.items() if self.old.get(p) != sig)
        if not now:
            got = "no file matching " + " or ".join(spf_text(self.ex, f) for f in fields)
            return checks + [self._check("output", False, got, "a file with content"),
                             self._check("fresh", "SKIP", "no file", "written by this step")]
        if not new:                               # only results of earlier runs
            return checks + [self._check("output", "SKIP", "no new file", "a file with content"),
                             self._fresh(False, self._unchanged(now))]
        result, empty = core.newest(new), [p for p, sig in new.items() if sig[1] == 0]
        got = "empty: " + self._seen(empty) if empty else "%s, %d bytes, modified %s%s" % (
            self._seen([result.path]), result.signature[1], core.stamp(result.signature),
            ", the newest of %d files of this step" % len(new) if len(new) > 1 else "")
        checks.append(self._check("output", not empty, got, "a file with content"))
        for field in fields:                      # each has its own file in use
            mine = dict((p, now[p]) for p in spf_files(self.ex, field) if p in now)
            if set(mine) & set(new) and core.newest(mine).path not in new:
                # a copy with its old time, or an older file dated ahead
                why = "the steps after this one would read it" if field == "spf_file" else \
                    "it would be taken for the result"
                return checks + [self._fresh(False, "%d new or rewritten, but %s is modified later and unchanged: %s"
                                             % (len(new), self._seen([core.newest(mine).path]), why))]
        n = len(now) - len(new)
        return checks + [self._fresh(True, "%d new or rewritten%s" % (
            len(new), ", %d unchanged of earlier runs" % n if n else ""))]
