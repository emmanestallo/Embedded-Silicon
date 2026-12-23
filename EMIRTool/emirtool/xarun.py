"""
xarun.py -- the PrimeSim XA run: checks, start, judge (no Qt). The deck text comes from deck.py.

Order of a run (command line and window alike):
    problems, warnings = validate(setup)             any problem blocks the run
    confirmations(setup)                             ask the engineer about these, then force=True
    start = prepare(setup, force)                    writes the deck, edits the window line, makes the output directory
    save the setup; runner.submit(build_job(setup, start, setup_path))
Until prepare() nothing is written; plan(setup) gives a view everything prepare() would do.

Two files of the engineer are used: the XA command file is only read; in the RA Tcl file only the one line with the
time windows is replaced, all other bytes stay. The log of `xa` is searched for one text the engineer gives
(run.done_text) and otherwise never interpreted; without that text a run ends 'unverified'.
Tool assumed: PrimeSim XA W-2024.09 (see xa.py for what is confirmed).
"""
import copy
import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field

from . import core
from . import deck as D
from . import extract as E
from . import subckt
from . import xa as XA
from .core import FlowError, ForeignFileError, Issue, check
from .gui.qtenv import tool_env
from .runner import Job
from .setup import atomic_write_bytes

__all__ = ["RaTcl", "Plan", "Start", "read_ratcl", "windows_line", "edit_windows", "read_xa_cfg", "environment",
           "cfg_wave_formats", "windows_in", "window_change", "window_faults", "notes", "in_force", "expect_patterns",
           "output_dir", "command", "plan", "validate", "confirmations", "prepare", "build_job",
           "run_dir", "summary"]

BACKUP_SUFFIX = ".emirtool.bak"
LOG_TAIL = 65536                              # bytes at the end of the log that are searched for run.done_text
_MAX_READ = 1 << 24                           # of the engineer's two control files
_NET = re.compile(r"[A-Za-z_][^\s'\"=(){}*?,;$]*")
_VARIABLE = re.compile(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\}|(.?))")
_COUNT = "%s holds %s active `%s` line%s, exactly one is needed"
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)")


def _read(path, what, fresh=False):
    """Bytes of a control file, read once until it changes; fresh: read now."""
    return _read_now(path, what) if fresh else core.once(_read_now, path, what)


def _read_now(path, what):
    try:
        with open(path, "rb") as fh:
            data = fh.read(_MAX_READ + 1)
    except OSError as e:
        raise FlowError("%s %s cannot be read: %s" % (what, path, e.strerror or e))
    if len(data) > _MAX_READ:
        raise FlowError("%s %s is larger than %d bytes" % (what, path, _MAX_READ))
    return data


# ======================================================================== RA Tcl file
@dataclass
class RaTcl:
    """What the RA Tcl file holds now (words as typed)."""
    windows: list = field(default_factory=list)       # text of every active window line
    temps: list = field(default_factory=list)
    sources: list = field(default_factory=list)


def _statements(data):
    """(index, line, word) of every line that starts a Tcl command; lines continued with a backslash belong to the
    command or comment before them."""
    inside = False
    for k, line in enumerate(data.splitlines(keepends=True)):
        body = line.rstrip(b"\r\n")
        words = body.split(None, 1)
        if words and not inside and not words[0].startswith(b"#"):
            yield k, body, words[0].decode("latin-1")
        inside = (len(body) - len(body.rstrip(b"\\"))) % 2 == 1


def _argument(body):
    """Text behind the first word, without a `;# comment`."""
    parts = body.decode("utf-8", "replace").split(None, 1)
    return re.sub(r"\s*;.*", "", parts[1]).strip() if len(parts) > 1 else ""


def read_ratcl(path):
    """RaTcl of the file; FlowError when it cannot be read."""
    info = RaTcl()
    for _, body, word in _statements(_read(path, "RA Tcl file")):
        if word == XA.RATCL_WINDOWS.name:
            info.windows.append(body.decode("utf-8", "replace").strip())
        elif word == XA.RATCL_TEMP.name:
            info.temps.append(_argument(body))
        elif word == XA.RATCL_SOURCE.name:
            info.sources.append(_argument(body).strip('"{}'))
    return info


def windows_in(path):
    """[[start, stop], ...] of the one active window line of the RA Tcl file; FlowError when there is no such line."""
    lines = read_ratcl(path).windows
    if len(lines) != 1:
        raise FlowError(_COUNT % (path, len(lines) or "no", XA.RATCL_WINDOWS.name, "" if len(lines) < 2 else "s"))
    times = re.sub(r"[{}\"]", " ", lines[0].split(";")[0]).split()[1:]
    if not times or len(times) % 2 or any(core.spice_number(t) is None for t in times):
        raise FlowError("%s: no pairs of start and stop in: %s" % (path, lines[0]))
    return [times[k:k + 2] for k in range(0, len(times), 2)]


def windows_line(windows):
    """The window line for [[start, stop], ...], times as typed."""
    return " ".join([XA.RATCL_WINDOWS.name] + [t for pair in windows for t in pair])


def _replaced(data, windows, path):
    """(new data, old line, new line)."""
    found = [(k, body) for k, body, word in _statements(data) if word == XA.RATCL_WINDOWS.name]
    if len(found) != 1:
        raise FlowError(_COUNT % (
            path, len(found) or "no", XA.RATCL_WINDOWS.name, "" if len(found) < 2 else "s"))
    k, body = found[0]
    if body.endswith(b"\\"):
        raise FlowError("%s: the `%s` line goes on in the next line (backslash): write it in one line" % (
            path, XA.RATCL_WINDOWS.name))
    lines = data.splitlines(keepends=True)
    blanks = body[:len(body) - len(body.lstrip())]
    comment = re.search(rb"[ \t]*;.*", body)                  # a command or comment behind the windows stays
    new = blanks + windows_line(windows).encode("ascii") + (comment.group(0) if comment else b"")
    lines[k] = new + lines[k][len(body):]
    return b"".join(lines), body.decode("utf-8", "replace"), new.decode("utf-8", "replace")


def edit_windows(path, windows):
    """Replace the window line of the RA Tcl file: (old line, new line, backup path). Every other byte and the file
    mode stay; a link is followed. The first change keeps a copy <file>.emirtool.bak that is never overwritten."""
    path = os.path.realpath(path)
    data = _read(path, "RA Tcl file", fresh=True)
    new, old_line, new_line = _replaced(data, windows, path)
    backup = path + BACKUP_SUFFIX
    if new != data:
        if not os.path.lexists(backup):
            atomic_write_bytes(backup, data)
            os.chmod(backup, os.stat(path).st_mode & 0o777)
        atomic_write_bytes(path, new)
    return old_line, new_line, backup if os.path.lexists(backup) else ""


# ======================================================================== XA command file
def _cfg_commands(path):
    """The words of every line of the command file. `#` comments are dropped, a backslash joins lines. Files it loads
    are not followed."""
    text = _read(path, "XA command file").decode("utf-8", "replace")
    lines = [re.sub(r"(^|\s)#.*", "", line) for line in text.splitlines()]
    return [line.split() for line in re.sub(r"\\\n", " ", "\n".join(lines)).split("\n")]


def read_xa_cfg(path):
    """{option: value in force} of the reliability options (names as in xa.RA_OPTIONS) set in the command file; the last
    value wins."""
    known, out = set(e.option for e in XA.RA_OPTIONS), {}
    for words in _cfg_commands(path):
        if words[:1] != [XA.RA_COMMAND]:
            continue
        for k, w in enumerate(words):
            if w in known:
                rest = words[k + 1:]
                rest = rest[:next((n for n, t in enumerate(rest) if t.startswith("-")), len(rest))]
                if w != XA.RA_TCL.option:                     # that one may name several files
                    rest = rest[:1]
                out[w] = " ".join(rest).strip('"{} ')
    return out


def cfg_wave_formats(path):
    """The waveform format of each set_waveform_option of the command file, in its order; None for one without
    -format."""
    out = []
    for words in _cfg_commands(path):
        if words[:1] == [XA.WAVE_FORMAT.command]:
            found = None
            for option, value in zip(words, words[1:] + [""]):
                if option == XA.WAVE_FORMAT.option:
                    found = value.strip('"{}')
            out.append(found)
    return out


def analyses_on(options):
    """Names of the analyses that are switched on."""
    return [e.option for e in XA.ANALYSES if options.get(e.option, "").lower() in XA.TRUE_WORDS]


# ======================================================================== environment, output, command
def environment(text, inherited=None):
    """OrderedDict of the NAME=VALUE lines. $NAME and ${NAME} come from earlier lines, then from the inherited
    environment (default: qtenv.tool_env); no shell is involved. Blank lines and lines starting with # are skipped."""
    inherited = tool_env() if inherited is None else inherited
    out = OrderedDict()
    for n, line in enumerate(text.split("\n"), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _ASSIGN.fullmatch(line)
        if not m:
            raise FlowError("line %d is not NAME=VALUE: %s" % (n, line))

        def value(v, n=n):
            name = v.group(1) or v.group(2)
            if not name:
                raise FlowError("line %d: only $NAME and ${NAME} are expanded: %s" % (n, v.group(0)))
            if name not in out and name not in inherited:
                raise FlowError("line %d: unknown variable %s" % (n, name))
            return out[name] if name in out else inherited[name]
        out[m.group(1)] = _VARIABLE.sub(value, m.group(2))
    return out


def expect_patterns(setup):
    """Result file patterns of the mode, seen from the output directory; placeholders are expanded literally."""
    text = setup.run.expect_emir if setup.run.mode == "emir" else setup.run.expect_initial
    return [core.expand(p.strip(), D.names(setup), core.glob.escape) for p in text.split("\n") if p.strip()]


def output_dir(setup):
    """Absolute output directory; {run} becomes the first unused run001, run002, ..."""
    n = 1
    while True:
        try:
            path = core.join(D.rundir(setup), core.expand(setup.run.output, dict(D.names(setup), run="run%03d" % n)))
        except FlowError as e:
            raise FlowError("run.output: %s" % e)
        if "{run}" not in setup.run.output or not os.path.lexists(path):
            return path
        n += 1


def command(setup, out_dir):
    """Argument list of `xa`, paths seen from the EMIR folder."""
    run = setup.run
    argv = core.split_args(run.xa, "xa command") + core.split_args(run.format, "netlist format switch")
    argv += [D.seen(setup, D.deck_path(setup)), XA.OUTPUT.name,
             os.path.join(D.seen(setup, out_dir), XA.PREFIX), XA.COMMAND_FILE.name,
             D.seen(setup, D.resolve(setup, "xa_cfg"))]
    return argv + core.split_args(run.extra_args, "extra arguments of xa")


def run_dir(setup):
    """Tool-owned directory with the console log and run.json of the XA runs of a cell and mode."""
    return os.path.join(os.path.abspath(setup.extraction.workdir), core.RUNS, "xa", setup.extraction.cell or "_no_cell",
                        setup.run.mode)


@dataclass
class Plan:
    """What a run would do now. An item that cannot be worked out is empty and its reason is in `errors`."""
    rundir: str
    deck_path: str = ""
    deck_text: str = ""
    deck_state: str = ""              # absent | same | owned | foreign
    output: str = ""
    argv: list = field(default_factory=list)
    windows: tuple = ()               # (old line, new line) when the RA Tcl file would be edited
    ratcl: object = None              # RaTcl
    xa_cfg: dict = field(default_factory=dict)
    env: dict = field(default_factory=OrderedDict)
    errors: list = field(default_factory=list)


def notes(setup, p):
    """Lines for a view: output directory, the window line, what the control files have in force, errors."""
    out = ["Output directory: %s" % (p.output or "not known"), "Power SPF file: %s" % E.spf_line(setup.extraction)]
    if setup.run.mode == "emir" and p.ratcl is not None:
        out.append("Time windows: %s" % window_change(setup, p))
    out.append("In force in %s: %s" % (setup.run.xa_cfg or "the command file", in_force(p.xa_cfg)))
    return out + ["Error: %s" % e for e in p.errors]


def window_change(setup, p):
    """What the run does to the window line of the RA Tcl file."""
    if p.windows:
        old, new = (t.strip() for t in p.windows)
        return "`%s` stays, it holds these windows" % old if old == new else "`%s` becomes `%s`" % (old, new)
    if edits_windows(setup):
        return "the line of the file cannot be changed"
    return "the file stays as it is, in force: %s" % ("; ".join(p.ratcl.windows if p.ratcl else ()) or "none")


def in_force(options):
    """One line for the values of read_xa_cfg()."""
    return ", ".join("%s %s" % kv for kv in sorted(options.items())) or "no analysis set"


def edits_windows(setup):
    return setup.run.mode == "emir" and bool(setup.run.windows)


def plan(setup):
    """Plan of the run as the files are now; writes nothing."""
    try:
        p = Plan(D.rundir(setup))
    except FlowError as e:
        return Plan("", errors=[str(e)])

    def text():
        p.deck_path = D.deck_path(setup)
        p.deck_text = D.deck_text(setup)
        p.deck_state = core.owned_state(setup.extraction.workdir, p.deck_path,
                                        p.deck_text.encode("utf-8", "backslashreplace"))

    def cmd():
        p.output = output_dir(setup)
        p.argv = command(setup, p.output)

    def ratcl():
        path = D.resolve(setup, "ratcl")
        p.ratcl = read_ratcl(path)
        if edits_windows(setup):
            p.windows = _replaced(_read(path, "RA Tcl file"), setup.run.windows, path)[1:]

    def cfg():
        p.xa_cfg = read_xa_cfg(D.resolve(setup, "xa_cfg"))

    def env():
        p.env = environment(setup.run.env)
    for part in (text, cmd, cfg, env) + ((ratcl,) if setup.run.ratcl else ()):
        try:
            part()
        except (FlowError, ValueError) as e:
            p.errors.append(str(e))
    return p


# ======================================================================== validation
def _file(setup, name, problems, warnings, must_exist=True):
    """Rules of a file field of the run; its absolute path or None."""
    value = getattr(setup.run, name)
    if core.check_path("run." + name, value, D.names(setup), problems, warnings) is None:
        return None
    path = D.resolve(setup, name)
    if must_exist and not os.path.isfile(path):
        problems.append(Issue("run." + name, "run.%s: %s does not exist" % (name, path)))
        return None
    return path


def _check_deck_files(setup, problems):
    """The files the deck names: there, and with a path that can be written into the deck."""
    run, ex = setup.run, setup.extraction
    rows = [("netlist", "run.netlist" if run.netlist else "cdl_file"), ("instance", "subckt.subckt_file"),
            ("models", "run.models")] + ([("vector", "vec.vec_file")] if run.use_vec else [])
    if not ex.spf_file:
        problems.append(Issue("spf_file", E.NO_SPF))
    else:
        rows.append(("spf", "spf_file"))
    values = {"cdl_file": ex.cdl_file, "subckt.subckt_file": setup.subckt.subckt_file, "run.models": run.models,
              "vec.vec_file": setup.vec.vec_file}
    paths = {}
    for what, name in rows:
        if not values.get(name, "set"):
            problems.append(Issue(name, "%s is empty" % name))
            continue
        try:
            path = E.spf_path(ex) if what == "spf" else D.path_of(setup, what)
        except (FlowError, ValueError) as e:
            problems.append(Issue(name, str(e) if name in str(e) else "%s: %s" % (name, e)))
            continue
        paths[name] = path
        if not os.path.isfile(path):
            problems.append(Issue(name, "%s: %s does not exist" % (name, path)))
        text = D.seen(setup, path)
        if core.has_control(text) or re.search(r"[\s'\"]", text):
            problems.append(Issue(name, "%s: a path in the deck must hold no blank or quote: %r" % (name, text)))
    return paths


def _check_supplies(setup, problems, warnings):
    seen, rows = {}, setup.run.supplies
    for k, (net, voltage, _) in enumerate(rows):
        where = "run.supplies:%d" % k
        if not _NET.fullmatch(net):
            problems.append(Issue(where, "run.supplies: %r is not a net name" % net))
        elif net.lower() in seen:
            problems.append(Issue(where, "run.supplies: %s and %s give the same source name %s" % (
                seen[net.lower()], net, XA.source_name(net))))
        seen.setdefault(net.lower(), net)
        if core.spice_number(voltage) is None:
            problems.append(Issue(where, "run.supplies: the voltage of %s is %s" % (
                net or "row %d" % (k + 1), "empty" if not voltage else "not a number: %r" % voltage)))
    if not rows:
        problems.append(Issue("run.supplies", "run.supplies: no supply is given"))
    nets = D.analysed(setup)
    if not nets and setup.run.mode == "emir":
        problems.append(Issue("run.supplies", "run.supplies: no net is marked for the analysis"))
    if len(nets) > 1:
        warnings.append(Issue("run.supplies", "run.supplies: %d nets are analysed; it is not confirmed that several "
                              "`%s` lines accumulate" % (len(nets), XA.SUPPLY_NODE.name)))


def _instance_pins(setup):
    """(path, pins) of the instance file; pins None when it cannot be read or holds another instance."""
    path = D.path_of(setup, "instance")
    words = subckt.instance_words(_read(path, "instance file").decode("utf-8", "replace"))
    good = len(words) > 1 and words[0] == setup.subckt.instance and words[-1] == setup.extraction.cell
    return path, words[1:-1] if good else None


def _pin_sources(setup):
    """(setup field, name for messages, consequence, reader of the pins) the instance file must agree with."""
    def spf():
        name, pins = subckt.spf_quick(E.spf_path(setup.extraction))
        if name != setup.extraction.cell:
            raise FlowError("the first definition in the power SPF file is %s, not %s" % (name, setup.extraction.cell))
        return pins
    return (("spf_file", "power SPF file", "back-annotation will fail", spf),
            ("run.netlist" if setup.run.netlist else "cdl_file", "netlist", "the instance connects the wrong nets",
             lambda: subckt.cdl_pins(D.path_of(setup, "netlist"), setup.extraction.cell)))


def _check_instance(setup, warnings):
    """What the instance file holds against the names the deck uses; its pin order is asked in confirmations()."""
    try:
        path, pins = _instance_pins(setup)
    except FlowError:
        return
    if pins is None:
        warnings.append(Issue("subckt.instance", "%s does not hold the instance %s of %s: run step subckt again" % (
            path, setup.subckt.instance, setup.extraction.cell)))
        return
    missing = [net for net in D.analysed(setup) if net not in pins]
    if missing:
        warnings.append(Issue("run.supplies", "run.supplies: %s is no pin of %s in %s" % (
            core.some(missing), setup.extraction.cell, path)))
    for name, _, _, read in _pin_sources(setup):
        try:
            read()
        except FlowError as e:
            warnings.append(Issue(name, "the pins of %s are not compared: %s" % (path, e)))


def _instance_differences(setup):
    """Issues for a pin list of the instance file that differs from the SPF file or from the netlist."""
    out = []
    try:
        path, pins = _instance_pins(setup)
    except FlowError:
        return out
    for _, source, effect, read in _pin_sources(setup) if pins is not None else ():
        try:
            why = subckt.compare_pins(pins, read(), ("instance file", source))
        except FlowError:                                     # a warning of the validation
            continue
        if why:
            out.append(Issue("subckt.subckt_file", "the pins of %s differ from the %s, %s (%s): run step subckt again"
                             % (path, source, effect, why)))
    return out


def _check_times(setup, problems, warnings):
    run = setup.run
    if not core.is_number(run.temp):
        problems.append(Issue("run.temp", "run.temp is not a number: %r" % run.temp if run.temp else
                              "run.temp is empty"))
    times = {}
    for name in ("tran_step", "tran_stop"):
        text = getattr(run, name)
        times[name] = value = core.spice_number(text)
        if value is None or value <= 0:
            problems.append(Issue("run." + name, "run.%s is empty" % name if not text else
                                  "run.%s must be a time above 0: %r" % (name, text)))
    step, stop = times["tran_step"], times["tran_stop"]
    if step and stop and 0 < stop < step:
        problems.append(Issue("run.tran_stop", "run.tran_stop is below run.tran_step"))
    if run.mode != "emir":
        return
    for k in range(len(run.windows)):
        problem, doubts = window_faults(run, k)
        if problem:
            problems.append(Issue("run.windows:%d" % k, "run.windows: " + problem))
        warnings += [Issue("run.windows:%d" % k, "run.windows: " + text) for text in doubts]


def window_faults(run, k):
    """(problem or '', warnings) of row k of the time windows, as texts."""
    pair = run.windows[k]
    a, b = [core.spice_number(t) for t in pair]
    if a is None or b is None or a < 0:
        return "row %d is not a pair of times: %s" % (k + 1, " ".join(pair)), []
    if b <= a:
        return "row %d stops at %s, not after its start %s" % (k + 1, pair[1], pair[0]), []
    out, stop = [], core.spice_number(run.tran_stop)
    earlier = [[core.spice_number(t) for t in row] for row in run.windows[:k]]
    if any(None not in (c, d) and 0 <= c < d and a < d for c, d in earlier):
        out.append("row %d starts before the end of an earlier one" % (k + 1))
    if stop and b > stop:
        out.append("row %d ends at %s, after run.tran_stop %s" % (k + 1, pair[1], run.tran_stop))
    return "", out


def _check_ratcl(setup, path, problems, warnings):
    run, name = setup.run, XA.RATCL_WINDOWS.name
    try:
        info = read_ratcl(path)
        if run.windows:
            if not any(p.field.startswith("run.windows") for p in problems):
                _replaced(_read(path, "RA Tcl file"), run.windows, path)
            if not os.access(path, os.W_OK):
                raise FlowError("%s is write-protected, its `%s` line cannot be set" % (path, name))
        elif len(info.windows) == 1:
            warnings.append(Issue("run.windows", "run.windows is empty: %s stays as it is, in force is: %s" % (
                path, info.windows[0])))
        else:
            warnings.append(Issue("run.windows", "run.windows is empty: %s stays as it is with %s active `%s` "
                                  "line%s" % (path, len(info.windows) or "no", name,
                                              "s" if len(info.windows) > 1 else "")))
    except FlowError as e:
        problems.append(Issue("run.ratcl", "run.ratcl: %s" % e))
        return
    if info.temps and core.is_number(run.temp):
        there = core.spice_number(info.temps[-1])
        if there is None or there != core.spice_number(run.temp):
            warnings.append(Issue("run.temp", "run.temp is %s, %s has `%s %s`" % (
                run.temp, path, XA.RATCL_TEMP.name, info.temps[-1])))
    for source in info.sources:
        if not re.search(r"[$\[]", source) and not os.path.isfile(core.join(D.rundir(setup), source)):
            warnings.append(Issue("run.ratcl", "run.ratcl: the sourced file %s is not found from the EMIR folder"
                                  % source))


def _check_xa_cfg(setup, path, problems, warnings):
    run = setup.run
    try:
        options = read_xa_cfg(path)
    except FlowError as e:
        problems.append(Issue("run.xa_cfg", "run.xa_cfg: %s" % e))
        return
    for e in XA.ANALYSES:
        value = options.get(e.option)
        if value is not None and value.lower() not in XA.TRUE_WORDS + XA.FALSE_WORDS:
            warnings.append(Issue("run.xa_cfg", "run.xa_cfg: %s has the value %r, which is read as off" % (
                e.name, value)))
    on, names = analyses_on(options), ", ".join(e.option for e in XA.ANALYSES)
    if run.mode != "emir":
        if on:
            warnings.append(Issue("run.xa_cfg", "run.xa_cfg: %s is on in %s, the initial run needs none" % (
                ", ".join(on), path)))
        return
    if not on:
        problems.append(Issue("run.xa_cfg", "run.xa_cfg: %s switches none of %s on (%s)" % (
            path, names, XA.RA_COMMAND)))
    given = options.get(XA.RA_TCL.option)
    if not given:
        warnings.append(Issue("run.ratcl", "run.xa_cfg: %s names no file with %s" % (path, XA.RA_TCL.name)))
    elif run.ratcl:
        try:
            mine = D.resolve(setup, "ratcl")
        except FlowError:
            return
        if os.path.realpath(mine) not in [os.path.realpath(core.join(D.rundir(setup), g)) for g in given.split()]:
            warnings.append(Issue("run.ratcl", "run.ratcl is %s, but %s reads %s" % (run.ratcl, path, given)))


def _check_wave_text(setup, cfg, problems, warnings):
    """run.wave_text: what else decides on the format of the waveform file. cfg: the XA command file or None."""
    run, line = setup.run, "`%s %s`" % (XA.WAVE_FORMAT.name, XA.WAVE_TEXT)
    open_text = ("holds %s without %s. The manual does not say whether the format of the deck line, %s, then stays in "
                 "force: look for the .%s file after the run" % (XA.WAVE_FORMAT.command, XA.WAVE_FORMAT.option,
                                                                 XA.WAVE_TEXT, XA.WAVE_TEXT))
    if not run.wave_text:
        return
    for n, text, value in XA.wave_settings(run.extra_lines):
        if value is None:
            warnings.append(Issue("run.extra_lines", "run.extra_lines: line %d %s" % (n, open_text)))
        elif value != XA.WAVE_TEXT:
            problems.append(Issue("run.extra_lines", "run.extra_lines: line %d sets the waveform format behind the line "
                                  "of run.wave_text and would win over it: %s" % (n, text)))
    if run.mode == "emir":
        warnings.append(Issue("run.wave_text", "run.wave_text is on in an EM/IR run: it is meant for the initial run, "
                                               "the text waveform file can be large"))
    for name, what in (("xa", "xa command"), ("extra_args", "extra arguments of xa")):
        try:
            words = core.split_args(getattr(run, name), what)
        except FlowError:                                     # a problem of its own
            continue
        if any(w.split("=")[0] == XA.WAVE_SWITCH.name for w in words):
            warnings.append(Issue("run." + name, "run.%s holds %s: it wins over %s in the deck" % (
                name, XA.WAVE_SWITCH.name, line)))
    try:
        there = cfg_wave_formats(cfg) if cfg else []
    except FlowError:
        return
    named = [value for value in there if value is not None]                 # the last one is in force
    if named and named[-1] != XA.WAVE_TEXT:
        warnings.append(Issue("run.xa_cfg", "run.xa_cfg: %s sets `%s %s`: it wins over %s in the deck, no text waveform "
                              "file is written" % (cfg, XA.WAVE_FORMAT.name, named[-1], line)))
    elif None in there:
        warnings.append(Issue("run.xa_cfg", "run.xa_cfg: %s %s" % (cfg, open_text)))


def _check_deck_texts(setup, problems):
    run = setup.run
    for name in ("header", "probes", "extra_lines"):
        if core.has_control(getattr(run, name), "\n\t"):
            problems.append(Issue("run." + name, "run.%s holds a control character" % name))
    if run.model_syntax not in ("spectre", "spice"):
        problems.append(Issue("run.model_syntax", "run.model_syntax must be spectre or spice: %r" % run.model_syntax))
    if run.use_vec and not re.fullmatch(r"[A-Za-z0-9_]+", run.vec_mode):
        problems.append(Issue("run.vec_mode", "run.vec_mode is not a word: %r" % run.vec_mode))
    if not subckt.INSTANCE.fullmatch(setup.subckt.instance):
        problems.append(Issue("subckt.instance", subckt.INSTANCE_RULE % setup.subckt.instance))


def validate(setup):
    """(problems, warnings) of the XA run in the mode of the setup, lists of Issue. Problems block the run."""
    run, problems, warnings = setup.run, [], []
    if run.mode not in XA.MODES:
        return [Issue("run.mode", "run.mode must be %s: %r" % (" or ".join(XA.MODES), run.mode))], []
    E.check_workdir(setup.extraction, problems, warnings)
    base = D.rundir(setup) if D.check_rundir(setup, problems, warnings, needed=True) else ""
    core.check_name("cell", setup.extraction.cell, problems)
    env = None
    try:
        if core.has_control(run.env, "\n\t"):
            raise FlowError("control character")
        env = environment(run.env)
        for name, value in env.items():
            if value[:1] in ("'", '"'):
                warnings.append(Issue("run.env", "run.env: the quotes of %s are part of the value (no shell is used)"
                                      % name))
    except FlowError as e:
        problems.append(Issue("run.env", "run.env: %s" % e))
    core.check_command("run.xa", run.xa, "xa command", base or setup.extraction.workdir, problems, warnings,
                       (env or {}).get("PATH"))
    core.check_words("run.format", run.format, "netlist format switch", problems, warnings)
    core.check_words("run.extra_args", run.extra_args, "extra arguments of xa", problems, warnings)
    if not run.format:
        warnings.append(Issue("run.format", "run.format is empty: xa gets no netlist format switch"))
    _check_deck_texts(setup, problems)
    _check_times(setup, problems, warnings)
    _check_supplies(setup, problems, warnings)
    if not base:                                              # no file can be looked for
        return problems, warnings
    files = _check_deck_files(setup, problems)
    E.check_spf(setup.extraction, warnings)
    if files.get("subckt.subckt_file") and os.path.isfile(files["subckt.subckt_file"]):
        _check_instance(setup, warnings)

    deck = _file(setup, "deck_file", problems, warnings, must_exist=False)
    why = E.no_new_folder(setup.extraction, os.path.dirname(deck)) if deck else ""
    if why:
        problems.append(Issue("run.deck_file", "run.deck_file: " + why))
    cfg = _file(setup, "xa_cfg", problems, warnings)
    _check_wave_text(setup, cfg, problems, warnings)
    if cfg:
        _check_xa_cfg(setup, cfg, problems, warnings)
        files["run.xa_cfg"] = cfg
    if run.mode == "emir":
        ratcl = _file(setup, "ratcl", problems, warnings)
        if ratcl:
            _check_ratcl(setup, ratcl, problems, warnings)
            files["run.ratcl"] = ratcl
    for name, path in files.items():
        if deck and os.path.realpath(path) == os.path.realpath(deck):
            problems.append(Issue("run.deck_file", "run.deck_file and %s are the same file: %s" % (name, path)))
    try:
        core.check_path("run.output", run.output, dict(D.names(setup), run="run001"), problems, warnings)
        if run.output and output_dir(setup) == base:
            problems.append(Issue("run.output", "run.output is the EMIR folder itself"))
        elif run.output and E.no_new_folder(setup.extraction, output_dir(setup)):
            problems.append(Issue("run.output", "run.output: " + E.no_new_folder(setup.extraction, output_dir(setup))))
    except FlowError:
        pass                                                  # reported by check_path
    try:
        for p in expect_patterns(setup):
            if core.has_control(p) or os.path.isabs(p):
                problems.append(Issue("run.expect_" + run.mode, "a result pattern is seen from the output directory: "
                                      "%r" % p))
    except FlowError as e:
        problems.append(Issue("run.expect_" + run.mode, "run.expect_%s: %s" % (run.mode, e)))
    if run.mode == "emir" and not expect_patterns_set(setup):
        warnings.append(Issue("run.expect_emir", "run.expect_emir is empty: no result file is checked"))
    if not run.done_text.strip():
        warnings.append(Issue("run.done_text", "run.done_text is not set: whether the run is complete cannot be "
                                               "checked and it will end 'unverified'"))
    elif core.has_control(run.done_text):
        problems.append(Issue("run.done_text", "run.done_text holds a line break or control character"))
    return problems, warnings


def expect_patterns_set(setup):
    return bool((setup.run.expect_emir if setup.run.mode == "emir" else setup.run.expect_initial).strip())


def _in_use(path):
    return os.path.lexists(path) and (not os.path.isdir(path) or bool(os.listdir(path)))


def confirmations(setup):
    """Issues for what a run would only do with force: replace a deck file this tool did not write, write into an
    output directory that holds files, use an instance file whose pins differ from the SPF file or the netlist."""
    out, p = [], plan(setup)
    if p.deck_state == "foreign":
        out.append(Issue("run.deck_file", core.foreign_text(p.deck_path)))
    if p.output and _in_use(p.output):
        out.append(Issue("run.output", "%s already holds files: a run there mixes its results with them" % p.output))
    return out + _instance_differences(setup)


# ======================================================================== start
@dataclass
class Start:
    """What prepare() did."""
    deck_path: str
    deck_sha256: str
    output: str
    argv: list
    env: dict
    windows: object = None            # OrderedDict(file, old, new, backup) or None
    notes: list = field(default_factory=list)         # lines for the console


def prepare(setup, force=False):
    """Write the deck, set the window line, create the output directory. FlowError when validate() reports a problem,
    ForeignFileError when confirmations() is not empty and force is off: then nothing has been written."""
    problems, _ = validate(setup)
    if problems:
        raise FlowError("; ".join(str(p) for p in problems))
    asked = confirmations(setup)
    if asked and not force:
        raise ForeignFileError("; ".join(str(i) for i in asked))
    path = D.deck_path(setup)
    data = D.deck_text(setup).encode("utf-8")
    core.write_owned(setup.extraction.workdir, path, data, force)
    notes, windows = ["deck: %s" % path, "power SPF file: %s" % E.spf_line(setup.extraction)], None
    if edits_windows(setup):
        ratcl = D.resolve(setup, "ratcl")
        old, new, backup = edit_windows(ratcl, setup.run.windows)
        windows = OrderedDict([("file", ratcl), ("old", old), ("new", new), ("backup", backup)])
        notes += ["%s: old line: %s" % (ratcl, old.strip()), "%s: new line: %s" % (ratcl, new.strip())]
    while True:
        out = output_dir(setup)
        try:
            os.makedirs(out, exist_ok="{run}" not in setup.run.output)
            break
        except FileExistsError:                               # another run took the number, or a file is in the way
            if "{run}" not in setup.run.output:
                raise FlowError("%s is not a directory" % out)
    notes.append("output directory: %s" % out)
    return Start(path, core.sha256(data), out, command(setup, out), environment(setup.run.env), windows, notes)


# ======================================================================== judge
class _Judge(object):
    """Exit code, log and result files of one run."""

    def __init__(self, setup, start):
        self.done, self.out, self.deck = setup.run.done_text.strip(), start.output, start
        self.patterns, self.old = expect_patterns(setup), {}
        self.log = os.path.join(start.output, XA.PREFIX + XA.LOG_SUFFIX)

    def before(self):
        with open(self.deck.deck_path, "rb") as fh:
            if core.sha256(fh.read()) != self.deck.deck_sha256:
                raise FlowError("%s was changed after it was written" % self.deck.deck_path)
        for p in [self.log] + [f for t in self.patterns for f in core.matches(self.out, t)]:
            self.old[p] = core.signature(p)

    def judge(self, returncode):
        checks = [check("xa.exit", returncode == 0, returncode, "0")]
        sig, want = core.signature(self.log), "a log with content written by this run"
        if sig is None:
            got, good = "no file %s" % self.log, False
        elif not sig[1]:
            got, good = "empty", False
        else:
            good = sig != self.old.get(self.log)
            got = "%d bytes" % sig[1] if good else "unchanged since before the run"
        checks.append(check("xa.log", good, got, want))
        want = "%r in the last %d kB of the log" % (self.done, LOG_TAIL // 1024) if self.done else "a text to look for"
        if not self.done:
            checks.append(check("xa.done", "SKIP", "run.done_text not set", want))
        elif not good:
            checks.append(check("xa.done", "SKIP", "no log of this run", want))
        else:
            found = self._tail_has(self.done)
            checks.append(check("xa.done", found, "found" if found else "not found", want))
        for pattern in self.patterns:
            there = dict((p, core.signature(p)) for p in core.matches(self.out, pattern))
            new = sorted(p for p, s in there.items() if s is not None and s != self.old.get(p))
            got = "%d file(s): %s" % (len(new), core.some([os.path.relpath(p, self.out) for p in new])) if new else (
                "%d file(s), none written by this run" % len(there))
            checks.append(check("xa.result", bool(new), got, "a new file matching %s" % pattern))
        return core.verdict(checks, "run.done_text is not set: whether the run is complete was not checked; enter the "
                                    "text that ends the log of a complete run")

    def _tail_has(self, text):
        with open(self.log, "rb") as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - LOG_TAIL))
            return text.encode("utf-8") in fh.read(LOG_TAIL)


def build_job(setup, start, setup_path=""):
    """The runner job of a prepared run; label 'xa'. The setup is copied."""
    setup, base, directory = copy.deepcopy(setup), D.rundir(setup), run_dir(setup)
    env = dict(tool_env(), **start.env)
    job = Job(list(start.argv), base, "xa", os.path.join(directory, "xa.console.log"), env=env,
              setting_hint="the xa command (setup field run.xa)")
    record = core.Record(directory, setup.extraction.workdir, [job], setup_path, [
        ("lib", setup.extraction.lib), ("cell", setup.extraction.cell), ("mode", setup.run.mode),
        ("deck", OrderedDict([("path", start.deck_path), ("sha256", start.deck_sha256)])), ("output", start.output),
        ("env_set", list(start.env)), (XA.SSL2_VARIABLE, env.get(XA.SSL2_VARIABLE, "unset")),
        ("windows", start.windows), ("tran_stop", setup.run.tran_stop), ("wave_text", setup.run.wave_text)])
    core.attach(job, _Judge(setup, start), record)
    return job


def summary(job, res):
    """(state, text) of a finished run, as prep.summary."""
    if res.status == "ok":
        return "PASS", "RUN PASS: %d of %d checks ok" % (len(res.checks), len(res.checks))
    state = "UNVERIFIED" if res.status == "unverified" else "FAIL"
    why = res.first_error if res.status in ("failed", "unverified") else "%s: %s" % (res.status, res.first_error)
    return state, "RUN %s: %s%s" % (state, why, core.look_at(job, res))
