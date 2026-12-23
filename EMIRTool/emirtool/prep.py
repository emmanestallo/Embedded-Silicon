"""
prep.py -- the preprocessing chain: CDL, GDS, LPE, instance file, signal file, vector file (no Qt).

Folders: cdl, gds and lpe start in the verification folder, which must exist, subckt and sig in the work area, vec in
the EMIR folder, which is made with the first file written into it. Each file field is seen from one folder (base());
what this tool owns lies in the work area below emirtool_runs, wherever a step starts.

Order of a run (command line and window alike):
    problems, warnings = validate(setup, steps)      any problem blocks the run
    extract.write_cfg(setup.extraction, force)       only when uses_cfg(setup, steps); save the setup after it
    found = targets(setup, steps)                    result files of the extraction that are in the way: ask first
    runner.submit_chain(build_run(setup, steps, setup_path, force, found))
A step starts only when the one before it ended 'ok'. The steps `subckt` and `sig` run as child processes of this
tool's own command line (internal.py). Everything a view shows comes from here: step_command(), file_texts(),
ciw_lines(), step_files(), validate(), confirmations(), the jobs and summary().
"""
import copy
import glob
import os
from collections import OrderedDict, namedtuple

from . import core
from . import deck as D
from . import extract as E
from . import libscan as S
from . import internal, signals, subckt
from . import vcd2vec as V
from . import xcalibre as X
from .core import FileInfo, FlowError, Issue, check
from .runner import Job

__all__ = ["STEPS", "TITLES", "INTERNAL", "FileText", "step_on", "set_step", "selected_steps", "step_command",
           "uses_cfg", "supply_nets", "ciw_lines", "base", "step_dir", "folders", "file_texts", "step_files",
           "instance_info", "validate", "confirmations", "targets", "build_run", "summary"]

STEPS = X.STEPS + ("subckt", "sig", V.STEP)
TITLES = dict(X.STEP_TITLES, subckt="Instance file", sig="Signal file", vec="Vector file")
INTERNAL = ("subckt", "sig")                  # done by this tool itself
IN_RUNDIR = INTERNAL + (V.STEP,)              # their files lie in the EMIR folder

# step -> (setup section, field, role) of its files; those of the extraction steps come from their registry
_FILES = {"subckt": [("extraction", "cdl_file", "input"), ("extraction", "spf_file", "input"),
                     ("subckt", "subckt_file", "output")],
          "sig": [("sig", "sig_raw", "input"), ("sig", "sig_file", "output")],
          "vec": [(s.section, s.field, s.role) for s in V.SWITCHES]}

FileText = namedtuple("FileText", "step path state text")     # text None: `state` says why there is none


def step_on(setup, step):
    if step in X.STEPS:
        return bool(setup.extraction.steps.get(step, True))
    return bool(getattr(setup, step).selected)


def set_step(setup, step, on):
    if step in X.STEPS:
        setup.extraction.steps[step] = bool(on)
    else:
        getattr(setup, step).selected = bool(on)


def selected_steps(setup, steps=None):
    """The steps of a run in flow order: `steps`, or the ones selected in the setup."""
    if steps is None:
        return [s for s in STEPS if step_on(setup, s)]
    unknown = sorted(set(steps) - set(STEPS))
    if unknown:
        raise FlowError("unknown step %s (known: %s)" % (", ".join(unknown), ", ".join(STEPS)))
    return [s for s in STEPS if s in steps]


def uses_cfg(setup, steps=None):
    """The run writes the config file and passes it to the extraction."""
    return "lpe" in selected_steps(setup, steps) and setup.extraction.target_pwra


def supply_nets(setup):
    """Net names of the supplies table of the run; the signal file must not hold them."""
    return [row[0] for row in setup.run.supplies if row[0]]


# ======================================================================== folders
def base(setup, field):
    """The folder a file field (named as Issue.field) is seen from, absolute; FlowError when it has no name."""
    section = field.rpartition(".")[0]
    if field in ("verif_dir", "lib_dir", "run.rundir"):
        return os.path.abspath(setup.extraction.workdir)
    return E.verif_dir(setup.extraction) if section in ("", "extraction") else D.rundir(setup)


def step_dir(setup, step):
    """The folder a step starts in, absolute."""
    if step in X.STEPS:
        return E.verif_dir(setup.extraction)
    return D.rundir(setup) if step == V.STEP else os.path.abspath(setup.extraction.workdir)


FOLDER_TITLES = ("work area", "verification folder", "libraries folder", "EMIR folder")


def folders(setup):
    """[(field, path, state), ...] of the folders for display, in the order of FOLDER_TITLES."""
    out = []
    for field, get, absent in (
            ("workdir", lambda: setup.extraction.workdir, "does not exist"),
            ("verif_dir", lambda: E.verif_dir(setup.extraction), "does not exist"),
            ("lib_dir", lambda: S.folder(setup.extraction), "does not exist"),
            ("run.rundir", lambda: D.rundir(setup), "not there: made with its first file")):
        try:
            path = get()
            out.append((field, path, "exists" if os.path.isdir(path) else "not a folder" if os.path.lexists(path) else
                        absent if path or field == "workdir" else "not named: no lists"))
        except FlowError as e:
            why = str(e).partition(field + ": ")[2]           # '' for an empty field
            out.append((field, "", "not named" + (why and ": " + why)))
    return out


# ======================================================================== commands
def _expand(setup, field, value):
    try:
        return E.expand(value, setup.extraction)
    except FlowError as e:
        raise FlowError("%s: %s" % (field, e))


def _command(setup, command, what, switches, extra, step):
    """Argument list of an external step from its registry; relative paths as typed."""
    argv = core.split_args(command, what)
    for s in switches:
        if not s.field:
            argv.append(s.name)
            continue
        value = getattr(getattr(setup, s.section), s.field)
        if s.kind == "file":
            value = _expand(setup, "%s.%s" % (s.section, s.field), value)
        if value or s.required:
            argv += [s.name, value]
    return argv + core.split_args(extra, "extra arguments of step %s" % step)


def step_command(setup, step, force=False, report=""):
    """Argument list of a step. force, report: of the internal steps (see internal.py)."""
    selected_steps(setup, [step])
    ex = setup.extraction
    if step in X.STEPS:
        return E.step_command(ex, step)
    if step == V.STEP:
        return _command(setup, setup.vec.vcd2vec, "vcd2vec command", V.SWITCHES, setup.vec.extra_args, step)
    flags = ["force"] if force else []

    def seen(field):
        """The field as typed, seen from the work area, where these steps start; the power SPF file as a pattern, the
        step picks the file when it starts."""
        text = E.spf_pattern(ex) if field == "spf_file" else _expand(setup, field, setup.get(field))
        folder = core.seen_from(ex.workdir, base(setup, field))
        if folder == "." or not text:
            return text
        return os.path.normpath(os.path.join(glob.escape(folder) if field == "spf_file" else folder, text))
    if step == "subckt":
        options = [("cell", ex.cell), ("cdl", seen("cdl_file")), ("spf", seen("spf_file")),
                   ("instance", setup.subckt.instance), ("out", seen("subckt.subckt_file"))]
        name = internal.COMMANDS[0]
    else:
        options = [("raw", seen("sig.sig_raw")), ("out", seen("sig.sig_file"))]
        options += [(d.field, getattr(setup.sig, d.field)) for d in V.parameters()]
        options += [("supply", net) for net in supply_nets(setup)]
        name = internal.COMMANDS[1]
    return internal.command(name, options + ([("report", report)] if report else []), flags)


def ciw_lines(setup):
    """The two lines the engineer types in the Virtuoso CIW to get the raw pin file."""
    ex = setup.extraction
    return signals.ciw_lines(setup.sig.get_pins, ex.lib, ex.cell, _path(setup, "sig", "sig_raw"))


# ======================================================================== files and their texts
def _path(setup, section, name):
    """Absolute path of a file field."""
    field = name if section == "extraction" else "%s.%s" % (section, name)
    text = _expand(setup, field, setup.get(field))
    return os.path.normpath(text) if os.path.isabs(text) else core.join(base(setup, field), text)


def _sig_values(setup):
    return dict((d.field, getattr(setup.sig, d.field)) for d in V.parameters())


def _text(setup, step):
    """(path, text) of the file an internal step writes, as its inputs are now; FlowError when it cannot be made."""
    ex = setup.extraction
    if step == "subckt":
        return (_path(setup, "subckt", "subckt_file"),
                subckt.preview(_path(setup, "extraction", "cdl_file"), ex.cell, setup.subckt.instance))
    raw = signals.read_raw(_path(setup, "sig", "sig_raw"))
    return _path(setup, "sig", "sig_file"), signals.transform(raw, _sig_values(setup), set(supply_nets(setup))).text


def file_texts(setup, steps=None):
    """FileText of every file this tool generates in the selected steps, as the inputs are now."""
    out = []
    for step in selected_steps(setup, steps):
        if step == "lpe" and uses_cfg(setup, steps):
            try:
                path, state = E.cfg_path(setup.extraction), E.cfg_state(setup.extraction)
            except FlowError as e:
                path, state = "", str(e)
            out.append(FileText(step, path, state, E.cfg_text(setup.extraction)))
        elif step in INTERNAL:
            try:
                path, text = _text(setup, step)
                out.append(FileText(step, path, core.owned_state(setup.extraction.workdir, path, text.encode("utf-8")),
                                    text))
            except FlowError as e:
                out.append(FileText(step, "", "no text yet: %s" % e, None))
    return out


def step_files(setup, step):
    """FileInfo of the files a step reads and writes."""
    rows = _FILES.get(step)
    if rows is None:
        rows = [("extraction", s.field, "output" if s.role == "output" else "input")
                for s in E.step_switches(setup.extraction, step) if s.kind == "file"]
        rows += [("extraction", f, "output") for f in E.result_fields(setup.extraction)] if step == "lpe" else []
    out = []
    for section, name, role in rows:
        field = name if section == "extraction" else "%s.%s" % (section, name)
        try:
            if name in E.RESULTS and (step != "lpe" or E.spf_files(setup.extraction, name)):
                chosen = E.spf_pick(setup.extraction, name)
                out.append(FileInfo(field, role, chosen.path, chosen.state()))
                continue
            if name in E.RESULTS and getattr(setup.extraction, name):
                path = core.join(E.verif_dir(setup.extraction), E.spf_text(setup.extraction, name))
            elif getattr(getattr(setup, section), name):
                path = _path(setup, section, name)
            else:
                raise FlowError("%s is empty" % field)
            out.append(FileInfo(field, role, path, core.file_state(path)))
        except (FlowError, ValueError) as e:
            out.append(FileInfo(field, role, str(e), ""))
    return out


# ======================================================================== validation
def instance_info(setup):
    """[(name, state, text), ...] of the three things the instance file rests on: the CDL definition, the SPF
    definition and their comparison; state True, False or None (not compared)."""
    ex, out, pins = setup.extraction, [], []
    for name, read in (("CDL definition", lambda: subckt.cdl_pins(_path(setup, "extraction", "cdl_file"), ex.cell)),
                       ("SPF definition", lambda: subckt.spf_quick(E.spf_path(ex)))):
        try:
            found = read()
            if name.startswith("SPF"):
                if found[0] != ex.cell:
                    raise FlowError("the first definition is %s, not %s" % (found[0] or "without a name", ex.cell))
                found = found[1]
            pins.append(found)
            out.append((name, True, "%d pins" % len(found)))
        except FlowError as e:
            out.append((name, False, str(e)))
    if len(pins) < 2:
        return out + [("Comparison", None, "not compared")]
    why = subckt.compare_pins(*pins)
    return out + [("Comparison", not why, why or "same pins in the same order")]


def _must_exist(field, path, problems, hint=""):
    if not os.path.isfile(path):
        problems.append(Issue(field, "%s: %s does not exist%s" % (field, path, hint)))


def _check_file(setup, section, name, problems, warnings, exist="", escape=None):
    """Rules of a file field; with exist ('' = not asked) the file must be there now."""
    field = name if section == "extraction" else "%s.%s" % (section, name)
    text = core.check_path(field, getattr(getattr(setup, section), name), E.names(setup.extraction), problems,
                           warnings, escape)
    if text is not None and exist and os.path.isdir(setup.extraction.workdir):
        try:
            _must_exist(field, core.join(base(setup, field), text), problems, "" if exist == "yes" else exist)
        except FlowError:
            pass                                              # the folder has no name: reported once
    return text


def _validate_subckt(setup, steps, problems, warnings):
    ex = setup.extraction
    if "lpe" not in steps and "cdl" not in steps:             # else checked with the extraction
        _check_file(setup, "extraction", "cdl_file", problems, warnings, " and step cdl is not selected")
    if "lpe" not in steps or "spf_file" not in E.result_fields(ex):          # no step of this run writes the file
        if not ex.spf_file:
            problems.append(Issue("spf_file", E.NO_SPF))
        elif core.check_path("spf_file", ex.spf_file, E.spf_names(ex), problems, warnings, on_command_line=False):
            E.check_spf(ex, warnings)
            try:
                chosen = E.spf_pick(ex)
                if "lpe" in steps:
                    warnings.append(Issue("spf_file", "spf_file: the extraction of this run writes no power SPF file "
                                                      "(%s is not YES), step subckt uses the existing one %s" % (
                                                          X.PWRA_KEY, chosen.text())))
            except FlowError as e:
                problems.append(Issue("spf_file", "%s%s" % (e, "" if "lpe" in steps else "; step lpe is not selected")))
    elif not ex.spf_file:
        problems.append(Issue("spf_file", E.NO_SPF + ": step subckt reads that file"))
    if not subckt.INSTANCE.fullmatch(setup.subckt.instance):
        problems.append(Issue("subckt.instance", subckt.INSTANCE_RULE % setup.subckt.instance))
    _check_file(setup, "subckt", "subckt_file", problems, warnings)


def _validate_sig(setup, problems, warnings):
    sig = setup.sig
    _check_file(setup, "sig", "sig_raw", problems, warnings, ": get it from Virtuoso (the two CIW lines of this step)")
    _check_file(setup, "sig", "sig_file", problems, warnings)
    for d in V.parameters():
        field, value = "sig." + d.field, getattr(sig, d.field)
        if not value:
            problems.append(Issue(field, "%s is empty" % field))
        elif d.field == "scope":
            if any(c.isspace() for c in value):
                problems.append(Issue(field, "%s holds white space: %r" % (field, value)))
            else:
                core.check_text(field, value, problems)
        elif core.spice_number(value) is None:
            problems.append(Issue(field, "%s is not a number: %r" % (field, value)))
        elif d.field in ("trise", "tfall", "slope") and core.spice_number(value) <= 0:
            problems.append(Issue(field, "%s must be above 0: %r" % (field, value)))
    for high, low in (("vih", "vil"), ("voh", "vol")):
        a, b = (core.spice_number(getattr(sig, f)) for f in (high, low))
        if a is not None and b is not None and a <= b:
            warnings.append(Issue("sig." + high, "sig.%s is not above sig.%s" % (high, low)))


def validate(setup, steps=None):
    """(problems, warnings) of a run of `steps` (default: the selected ones), lists of Issue. Problems block it."""
    steps, ex = selected_steps(setup, steps), setup.extraction
    extraction = [s for s in steps if s in X.STEPS]
    problems, warnings = [], []
    if extraction or not steps:
        problems, warnings = E.validate(ex, extraction)
    else:
        E.check_workdir(ex, problems, warnings)
    used = [getattr(getattr(setup, section), name) for step in steps if step not in X.STEPS
            for section, name, _ in _FILES[step]]
    for name in E.PLACEHOLDERS:
        if (any("{%s}" % name in t for t in used) or (name == "cell" and "subckt" in steps)) and not any(
                p.field == name for p in problems):
            core.check_name(name, getattr(ex, name), problems)
    named = any(step in IN_RUNDIR for step in steps) and D.check_rundir(setup, problems, warnings)
    if "subckt" in steps:
        _validate_subckt(setup, steps, problems, warnings)
    if "sig" in steps:
        _validate_sig(setup, problems, warnings)
    if V.STEP in steps:
        core.check_command("vec.vcd2vec", setup.vec.vcd2vec, "vcd2vec command",
                           D.rundir(setup) if named else ex.workdir, problems, warnings)
        _check_file(setup, "vec", "vcd_file", problems, warnings, "yes")
        if "sig" not in steps:
            _check_file(setup, "sig", "sig_file", problems, warnings, " and step sig is not selected")
        _check_file(setup, "vec", "vec_file", problems, warnings)
        core.check_words("vec.extra_args", setup.vec.extra_args, "extra arguments of step vec", problems, warnings)
    S.check_selection(ex, steps, warnings)
    _check_new_folders(setup, steps, problems)
    _check_same_file(setup, steps, problems)
    if not problems:
        warnings += confirmations(setup, [s for s in steps if s != "lpe"])
    return problems, warnings


def _check_new_folders(setup, steps, problems):
    """The folder of a file is made with it, but not in the verification folder. The extraction has its own rule."""
    if any(p.field == "run.rundir" for p in problems):        # the files lie there: reported once
        return
    for section, name, role in [f for step in steps for f in _FILES.get(step, [])]:
        if role == "output":
            field = "%s.%s" % (section, name)
            try:
                why = E.no_new_folder(setup.extraction, os.path.dirname(_path(setup, section, name)))
            except (FlowError, ValueError):                   # reported by the rules of the field
                continue
            if why:
                problems.append(Issue(field, "%s: %s" % (field, why)))


def _check_same_file(setup, steps, problems):
    """No file a step writes may be another file of the flow (the extraction checks its own three)."""
    known = [("extraction", f) for f in E.FILE_FIELDS] + [
        ("subckt", "subckt_file"), ("sig", "sig_raw"), ("sig", "sig_file"), ("vec", "vcd_file"), ("vec", "vec_file")]
    written = [r for r, step in ((("subckt", "subckt_file"), "subckt"), (("sig", "sig_file"), "sig"),
                                 (("vec", "vec_file"), "vec")) if step in steps]
    real = OrderedDict()
    for section, name in known:
        try:
            if getattr(getattr(setup, section), name):
                real[(section, name)] = os.path.realpath(_path(setup, section, name))
        except (FlowError, ValueError):
            pass

    def label(key):
        return key[1] if key[0] == "extraction" else "%s.%s" % key
    for key in written:
        for other, path in real.items():
            if other != key and real.get(key) == path and not (other in written and known.index(other)
                                                               > known.index(key)):
                problems.append(Issue(label(key), "%s and %s are the same file: %s" % (label(other), label(key), path)))


def confirmations(setup, steps=None):
    """Issues for files on disk that a run would replace although this tool did not write them: ask the engineer,
    then run with force. A file whose text will only be known during the run counts by its hash."""
    steps, out, ex = selected_steps(setup, steps), [], setup.extraction
    if uses_cfg(setup, steps) and E.cfg_state(ex) == "foreign":
        out.append(Issue("cfg_file", core.foreign_text(E.cfg_path(ex))))
    for step, name in (("subckt", "subckt_file"), ("sig", "sig_file")):
        if step not in steps:
            continue
        path, data = _path(setup, step, name), None
        try:
            if step != "subckt" or "cdl" not in steps:
                data = _text(setup, step)[1].encode("utf-8")
        except FlowError:
            pass                                              # reported by the validation or by the step
        if core.owned_state(ex.workdir, path, data) == "foreign":
            out.append(Issue("%s.%s" % (step, name), core.foreign_text(path)))
    return out


def targets(setup, steps=None):
    """E.Target of every file that is there already and that an extraction step of the run would have to write. The
    wrapper leaves such a file as it is: ask the engineer, then pass the confirmed ones to build_run(overwrite=)."""
    out = []
    for step in selected_steps(setup, steps):
        if step in X.STEPS:
            try:
                out.append(E.existing(setup.extraction, step))
            except FlowError:
                pass                                          # reported by the rules of the field
    return [t for t in out if t is not None]


# ======================================================================== judges
class _FileJudge(object):
    """One output file of an external step: exit code, content, freshness."""

    def __init__(self, step, path):
        self.step, self.path, self.old = step, path, None

    def before(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.old = core.signature(self.path)

    def judge(self, returncode):
        checks = [check(self.step + ".exit", returncode == 0, returncode, "0")]
        content, fresh = "a file with content", "written by this step"
        sig = core.signature(self.path)
        there = sig is not None and os.path.isfile(self.path)
        checks.append(check(self.step + ".file", there and sig[1] > 0,
                            "%d bytes" % sig[1] if there else "no file %s" % self.path, content))
        new = there and sig != self.old
        checks.append(check(self.step + ".fresh", new if there else "SKIP",
                            "no file" if not there else "new or rewritten" if new else "unchanged", fresh))
        return core.verdict(checks)


class _ReportJudge(object):
    """An internal step: the checks it reported."""

    def __init__(self, step, report):
        self.step, self.report = step, report

    def before(self):
        if os.path.lexists(self.report):
            os.unlink(self.report)

    def judge(self, returncode):
        try:
            checks = internal.read_report(self.report)
        except FlowError as e:
            return core.verdict([check(self.step + ".exit", False, "%s, %s" % (returncode, e), "0 and a report")])
        if returncode and not any(c.state == "FAIL" for c in checks):
            checks.append(check(self.step + ".exit", False, returncode, "0"))
        return core.verdict(checks)


# ======================================================================== run
def _judge(setup, step, report, overwrite):
    if step in X.STEPS:
        return E.Judge(setup.extraction, step, overwrite)
    if step in INTERNAL:
        return _ReportJudge(step, report)
    return _FileJudge(step, _path(setup, "vec", "vec_file"))


def build_run(setup, steps=None, setup_path="", force=False, overwrite=()):
    """Jobs of a run in order, for JobRunner.submit_chain or run_all(jobs, chain=True); label = step name.
    overwrite: the targets() whose deletion is confirmed; each is deleted right before its own step starts. A step
    with any other file in its way is not started.

    Nothing is written before the first job starts. The setup is copied: later edits do not reach the run.
    FlowError when validate() reports a problem or the cfg file is not in place (call extract.write_cfg first)."""
    setup = copy.deepcopy(setup)
    ex, steps = setup.extraction, selected_steps(setup, steps)
    problems, _ = validate(setup, steps)
    if problems:
        raise FlowError("; ".join(str(p) for p in problems))
    if uses_cfg(setup, steps) and E.cfg_state(ex) != "same":
        raise FlowError("%s does not hold the config of this setup: write it first" % E.cfg_path(ex))
    directory, jobs, judges = E.run_dir(ex), [], []
    for step in steps:
        report = os.path.join(directory, step + ".report.json") if step in INTERNAL else ""
        hint = "" if step in INTERNAL else (
            "the vcd2vec command (setup field vec.vcd2vec)" if step == V.STEP else
            "the xcalibre command (setup field xcalibre, --xcalibre)")
        jobs.append(Job(step_command(setup, step, force, report), step_dir(setup, step), step,
                        os.path.join(directory, step + ".console.log"), setting_hint=hint))
        judges.append(_judge(setup, step, report, tuple(overwrite)))
    cfg = OrderedDict([("path", E.cfg_path(ex)), ("sha256", E.cfg_sha256(ex))]) if uses_cfg(setup, steps) else None
    record = core.Record(directory, ex.workdir, jobs, setup_path, [("lib", ex.lib), ("cell", ex.cell), ("cfg", cfg)])
    for job, judge in zip(jobs, judges):
        core.attach(job, judge, record)
        if job.label == V.STEP:
            job.before = _first(lambda path=job.cwd: _make_rundir(ex, path), job.before)
    return jobs


def _first(action, then):
    def before():
        action()
        then()
    return before


def _make_rundir(ex, path):
    if not os.path.isdir(ex.workdir):
        raise FlowError("the work area %s does not exist" % ex.workdir)
    os.makedirs(path, exist_ok=True)


def summary(jobs, results):
    """(state, text) of a finished run: 'PASS', 'FAIL' or 'UNVERIFIED' and the one line that says why, from the first
    step that is not 'ok' and the file to look at."""
    n_ok = sum(1 for r in results if r.status == "ok")
    if n_ok == len(jobs):
        return "PASS", "PREP PASS: %d of %d steps ok" % (n_ok, len(jobs))
    job, res = [(j, r) for j, r in zip(jobs, results) if r.status != "ok"][0]
    state = "UNVERIFIED" if res.status == "unverified" else "FAIL"
    return state, "PREP %s: %s %s: %s%s" % (state, job.label, res.status, res.first_error, core.look_at(job, res))
