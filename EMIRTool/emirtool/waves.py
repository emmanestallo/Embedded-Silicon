"""
waves.py -- the waveforms of a transient for the time windows of an EM/IR run (no Qt): which files there are, which
signals are the supply currents, which units the numbers have, the check, the row for the table of the time windows.

The file is read by wavefile.py. Its layout and its units are not confirmed, so the units are compared with the run:
    time      the unit for which the last time of the file is the stop time of the transient within 1 %. When none or
              more than one fits, or the file is not complete, times stay "units of the file" and no window is taken over.
    voltage   the unit for which v(<net>) of every supply is the voltage of the setup within 1 %.
    current   there is nothing to compare with: never confirmed.

    find(folder)                       the waveform files, the newest first
    last_files(setup)                  (folder, files) of the last run
    run_facts(setup, folder)           stop time and end of the run that wrote into the folder
    supply_currents(setup, signals)    the currents of the supplies of the setup
    load(setup, path, indices, ...)    Loaded: curves, units, notes
    window_row(setup, loaded, a, b)    the row for run.windows, checked as the table does
    check(setup, path, out, ...)       PASS and FAIL lines, for the command line and the window
"""
import copy
import json
import math
import os
import re
from collections import OrderedDict, namedtuple
from dataclasses import dataclass, field
from decimal import Decimal

from . import core, results, xarun
from . import wavefile as W
from . import xa as XA
from .core import FlowError, check as line

__all__ = ["File", "Facts", "Loaded", "Units", "find", "last_files", "run_facts", "supply_currents", "references",
           "load", "judge", "time_units", "time_text", "window_row", "check", "matching", "summary_text", "shown_time",
           "signal_count"]

PATTERN = "*.out*"                            # the name is not in the manuals; also the parts of a split file
WITHIN = 0.01                                 # of the stop time and of the supply voltage
TIME_UNITS = (("s", 0), ("ms", -3), ("us", -6), ("ns", -9), ("ps", -12), ("fs", -15))
VOLT_UNITS = (("V", 0), ("mV", -3), ("uV", -6))
FILE_TIME = "units of the file"
NO_UNIT = "unit not confirmed"

File = namedtuple("File", "path size modified")           # modified: text
Facts = namedtuple("Facts", "stop source fault")          # stop: text; source: the run | the setup; fault: not complete


# ======================================================================== files and run
def find(folder):
    """The File of every name that fits PATTERN, the one modified last first, equal times by name. FlowError when the
    folder cannot be read."""
    folder = os.path.abspath(folder)
    try:
        os.listdir(folder)
    except OSError as e:
        raise FlowError("the folder %s cannot be read: %s" % (folder, e.strerror or e))
    found = core.signatures(core.matches(folder, PATTERN))
    return [File(p, found[p][1], core.stamp(found[p])) for p in sorted(found, key=lambda p: (-found[p][0], p))]


def last_files(setup):
    """(folder, files) of the last run: in the mode of the setup, or in the other mode when only that one has a waveform
    file. FlowError when there is no run folder."""
    first, error = None, None
    for mode in [setup.run.mode] + [m for m in XA.MODES if m != setup.run.mode]:
        other = copy.deepcopy(setup)
        other.run.mode = mode
        try:
            folder = results.default_folder(other)
            files = find(folder)
        except FlowError as e:
            error = error or e
            continue
        if files:
            return folder, files
        first = first or (folder, files)
    if first is None:
        raise error
    return first


def run_facts(setup, folder):
    """Facts of the run that wrote into the folder, from its record (run.json); without one the stop time of the setup.
    A record holds the last run of a cell and mode."""
    for mode in XA.MODES:
        other = copy.deepcopy(setup)
        other.run.mode = mode
        try:
            with open(os.path.join(xarun.run_dir(other), "run.json"), encoding="utf-8") as fh:
                record = json.load(fh)
            same = os.path.realpath(record["output"]) == os.path.realpath(folder)
            state, code = record["state"], record["steps"][0]["returncode"]
        except (OSError, ValueError, LookupError, TypeError):
            continue
        if same:
            stop = record.get("tran_stop")
            fault = "the run has not ended" if state != "finished" else "" if code == 0 else \
                "the run did not end with the exit code 0"
            return Facts(stop or setup.run.tran_stop, "the run" if stop else "the setup", fault)
    return Facts(setup.run.tran_stop, "the setup", "")


# ======================================================================== signals
def supply_currents(setup, signals):
    """The currents of the supplies: i(v<net>), and isub(<node>) as the deck probes it. Any case; in the order of the
    supplies."""
    out = []
    for net, _, _ in setup.run.supplies:
        for name in ("i(%s)" % XA.source_name(net), "isub(%s.%s)" % (setup.subckt.instance, net)):
            out += [s for s in signals if s.kind == "i" and s.name.lower() == name.lower() and s not in out]
    return out


def references(setup, signals):
    """[(Signal, voltage)] of the nodes with a known voltage: v(<net>) of each supply that is not 0 V."""
    out = []
    for net, voltage, _ in setup.run.supplies:
        value = core.spice_number(voltage)
        if value:
            out += [(s, float(value)) for s in signals if s.kind == "v" and s.name.lower() == "v(%s)" % net.lower()]
    return out


def matching(signals, pattern):
    """The signals whose name fits: * and ? as wildcards, any case; a text without them is looked for anywhere."""
    text = pattern.strip().lower()
    if not text:
        return list(signals)
    if "*" not in text and "?" not in text:
        return [s for s in signals if text in s.name.lower()]
    fit = re.compile(re.escape(text).replace(r"\*", ".*").replace(r"\?", "."))
    return [s for s in signals if fit.fullmatch(s.name.lower())]


# ======================================================================== units
@dataclass
class Units:
    """time, volt: factor to s and V, None when the unit is not confirmed; *_name: the unit, or what is known;
    checks: core.Check lines."""
    time: float = None
    time_name: str = FILE_TIME
    volt: float = None
    volt_name: str = NO_UNIT
    checks: list = field(default_factory=list)


def _fit(pairs, units, within):
    """Names of the units with |number x unit - expected| <= within x expected for every pair (number, expected)."""
    return [name for name, exp in units if all(
        abs(number * 10.0 ** exp - want) <= within * abs(want) for number, want in pairs)]


def time_units(last, stop, units=TIME_UNITS, within=WITHIN):
    """The units in which `last` is the stop time (seconds)."""
    return _fit([(last, float(stop))], units, within) if stop and stop > 0 else []


def judge(waves, facts, refs):
    """Units of a file that was read. refs: [(Signal, voltage)] whose curves are in waves.curves."""
    u, stop = Units(), core.spice_number(facts.stop)
    whole = "the last line ends, the file did not change, the run has ended"
    why = "the last line has no end" if waves.partial else "the file changed while it was read" if waves.grew else \
        facts.fault
    u.checks.append(line("waves.complete", not why, why or "yes", whole))
    fit = time_units(waves.last, stop)
    text = "last time %.9g in units of the file" % waves.last
    want = "the stop time of %s, %s, in one unit within %g %%" % (facts.source, facts.stop or "not set", WITHIN * 100)
    good = len(fit) == 1 and not why
    if good:
        u.time, u.time_name = 10.0 ** dict(TIME_UNITS)[fit[0]], fit[0]
    u.checks.append(line("waves.stop", good, "%s, %s" % (text, "%s fits%s" % (
        " and ".join(fit), ", but the file is not complete" if why else "") if fit else "no unit fits"), want))
    pairs, names = [], []
    for signal, voltage in refs:
        curve = waves.curves.get(signal.index)
        if curve is not None:
            pairs += [(float(curve.low.min()), voltage), (float(curve.high.max()), voltage)]
            names.append("%s = %g V" % (signal.name, voltage))
    want = "%s in one of %s within %g %%" % (core.some(names) or "v(<supply>) with the voltage of the setup",
                                             ", ".join(n for n, _ in VOLT_UNITS), WITHIN * 100)
    if not pairs:
        u.checks.append(line("waves.voltage", "SKIP", "no such signal in the file", want))
        return u
    fit = _fit(pairs, VOLT_UNITS, WITHIN)
    if len(fit) == 1:
        u.volt, u.volt_name = 10.0 ** dict(VOLT_UNITS)[fit[0]], fit[0]
    u.checks.append(line("waves.voltage", len(fit) == 1, "%s fits" % " and ".join(fit) if fit else
                         "%s in units of the file, no unit fits" % core.some(
                             ["%.6g" % n for n in OrderedDict.fromkeys(n for n, _ in pairs)]), want))
    return u


# ======================================================================== loading
@dataclass
class Loaded:
    path: str
    waves: W.Waves
    facts: Facts
    units: Units
    signature: tuple                          # of the file, for the curves that can be used again


def load(setup, path, indices, progress=None, cancel=None, old=None):
    """Read the signals with these indices, and those the units are checked with. old: the Loaded before it; its curves
    are used again while the file is the same."""
    signature = core.signature(path)
    head = W.header(path)
    refs = references(setup, head.signals)
    wanted = list(OrderedDict.fromkeys(list(indices) + [s.index for s, _ in refs]))
    same = old is not None and old.path == path and old.signature == signature and old.waves.header == head
    have = old.waves.curves if same else {}
    missing = [i for i in wanted if i not in have]
    if missing or not same:
        waves = W.read(path, missing, progress, cancel)
        if waves.header != head:
            raise FlowError("%s: its header changed while it was read: load it again" % path)
    else:
        waves = copy.copy(old.waves)
    waves.curves = dict((i, have[i] if i in have else waves.curves[i]) for i in wanted)
    facts = run_facts(setup, os.path.dirname(path))
    return Loaded(path, waves, facts, judge(waves, facts, refs), signature)


# ======================================================================== time window
def time_text(seconds):
    """A time (Decimal, seconds) as a SPICE number with the suffix that keeps it at 1 or above: 1.25u."""
    if not seconds:
        return "0"
    for suffix, exp in (("", 0), ("m", 3), ("u", 6), ("n", 9), ("p", 12), ("f", 15)):
        if abs(seconds.scaleb(exp)) >= 1 or suffix == "f":
            return format(seconds.scaleb(exp).normalize(), "f") + suffix


def window_row(setup, loaded, a, b):
    """([start, stop], warnings) for run.windows from two times in units of the file, rounded to 1/1000 of the window or
    finer. FlowError with the reason when the row must not be added."""
    unit = loaded.units.time
    if unit is None:
        raise FlowError("the time unit of the file is not confirmed: %s" % next(
            (c.line() for c in loaded.units.checks if c.state == "FAIL"), "nothing to compare with"))
    a, b = sorted((a * unit, b * unit))
    if not b > a:
        raise FlowError("both cursors stand at the same time")
    step = Decimal(1).scaleb(int(math.floor(math.log10(b - a))) - 3)
    row = [time_text(Decimal(repr(x)).quantize(step)) for x in (a, b)]
    run = copy.deepcopy(setup.run)
    if row in [list(w) for w in run.windows]:
        raise FlowError("the window %s %s is there already, as row %d" % (
            row[0], row[1], [list(w) for w in run.windows].index(row) + 1))
    run.windows.append(row)
    problem, warnings = xarun.window_faults(run, len(run.windows) - 1)
    if problem:
        raise FlowError(problem)
    for stop, whose in ((loaded.facts.stop, loaded.facts.source), (run.tran_stop, "the setup")):
        value = core.spice_number(stop)
        if value is not None and core.spice_number(row[1]) > value:
            raise FlowError("the window %s %s ends after the stop time of %s, %s" % (row[0], row[1], whose, stop))
    return row, warnings


# ======================================================================== check
def check(setup, path, out, progress=None, cancel=None):
    """Read one waveform file, or the newest one of a folder, and report. out(line) gets the text: files, PASS and FAIL
    lines, at the end `WAVES PASS: ...` or `WAVES FAIL: ...`. True for PASS. Raises Cancelled."""
    path = os.path.abspath(path)
    try:
        if os.path.isdir(path):
            files = find(path)
            out("waveform folder: %s" % path)
            for f in files:
                out("  %s: %d bytes, modified %s" % (os.path.basename(f.path), f.size, f.modified))
            if not files:
                raise FlowError("no waveform file (%s) in %s" % (PATTERN, path))
            path = files[0].path
            if len(files) > 1:
                out("checked: the newest one; the parts of a split file are not put together")
        out("waveform file: %s" % path)
        head = W.header(path)
        currents = supply_currents(setup, head.signals)
        for text in header_notes(head):
            out("  " + text)
        data = load(setup, path, [s.index for s in currents], progress, cancel)
    except W.Cancelled:
        raise
    except FlowError as e:
        out(line("waves.read", False, e, "a file of the expected layout").line())
        out("WAVES FAIL: %s" % e)
        return False
    w = data.waves
    checks = [line("waves.header", True, core.some(["%s %s" % kv for kv in head.constants.items()], 8),
                   "the resolutions of time, voltage and current"),
              line("waves.signals", bool(head.signals), signal_count(head), "at least one signal"),
              line("waves.times", w.times > 1, "%d, each larger than the one before" % w.times, "two or more"),
              line("waves.index", True, "%d entries, every index declared" % w.entries, "no other index")
              ] + data.units.checks
    checks.append(line("waves.supply", True if currents else "SKIP", core.some([s.name for s in currents]) or "none",
                       "currents of the supplies of the setup"))
    for c in checks:
        out(c.line())
    for s in currents:
        curve = w.curves[s.index]
        if curve is not None:
            t, v = curve.peak(w.first, w.last)
            out("  largest |%s|: %.6g, with its sign %.6g (%s) at %s" % (s.name, abs(v), v, NO_UNIT,
                                                                         shown_time(data, t)))
    bad = [c for c in checks if c.state == "FAIL"]
    text = "%s, %d times, %s" % (signal_count(head), w.times, "time in %s" % data.units.time_name)
    skipped = [c.name for c in checks if c.state == "SKIP"]
    if bad:
        out("WAVES FAIL: %s; first: %s" % (text, bad[0].line()))
    else:
        out("WAVES PASS: %s%s" % (text, "; not checked: " + ", ".join(skipped) if skipped else ""))
    return not bad


def shown_time(data, t):
    """A time in units of the file as text with its unit."""
    if data.units.time is None:
        return "%.9g %s" % (t, FILE_TIME)
    return time_text(Decimal("%.9g" % (t * data.units.time))) + "s"


def signal_count(head):
    parts = ["%d %s%s" % (head.count(k), name, "" if head.count(k) == 1 else "s") for k, name in W.KINDS.items()]
    return " and ".join(parts)


def header_notes(head):
    """What the engineer should know about a header."""
    out = []
    if head.unknown:
        out.append("keywords that are not known and not used: %s" % ", ".join(
            "%s %s" % (k, head.constants[k]) for k in head.unknown))
    names = {}
    for s in head.signals:
        names[s.name] = names.get(s.name, 0) + 1
    twice = [n for n, count in names.items() if count > 1]
    if twice:
        out.append("names with more than one index: %s" % core.some(twice))
    return out


def summary_text(data, preselected=()):
    """What the window says about a file that was read: what is wrong first, then units and what is not confirmed."""
    w, u = data.waves, data.units
    out = [c.line() for c in u.checks if c.state == "FAIL"]
    out.append("%s: %s, %s times up to %s" % (os.path.basename(data.path), signal_count(w.header), format(w.times, ","),
                                              shown_time(data, w.last)))
    out.append("Time in %s, from the stop time of %s, %s." % (u.time_name, data.facts.source, data.facts.stop)
               if u.time is not None else "Time unit not confirmed: no time window can be added.")
    out.append("Voltage in %s, from the supply voltage." % u.volt_name if u.volt is not None else
               "Voltage unit not confirmed: values as in the file x resolution.")
    out.append("Current unit not confirmed: values as in the file x resolution.")
    if preselected:
        out.append("Supply currents found: %s." % core.some([s.name for s in preselected]))
    out.append("Between two entries of a signal a straight line is drawn (layout not confirmed).")
    return "\n".join(out + header_notes(w.header))
