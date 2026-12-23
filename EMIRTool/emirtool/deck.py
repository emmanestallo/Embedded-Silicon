"""
deck.py -- the simulation deck of the XA run (no Qt): paths seen from the EMIR folder, supplies, text.

The deck is a SPICE-language file that starts with one comment line (SPICE takes the first line as the title) and has
the layout the engineer writes by hand; all its commands come from the registry xa.py. The same setup gives the same
bytes. In `initial` mode the commands of the power-net analysis are written commented out: that run is a transient
for finding the time windows of the peak supply current.
"""
import os
from collections import OrderedDict

from . import __version__, core
from . import extract as E
from . import xa as XA
from .core import FlowError, Issue

__all__ = ["names", "rundir", "check_rundir", "seen", "resolve", "path_of", "spf_file", "analysed", "deck_text",
           "deck_path"]


def names(setup):
    """Values of the placeholders of the run fields; {run} is added for the output directory only."""
    return OrderedDict(E.names(setup.extraction), mode=setup.run.mode)


def _rundir_text(setup):
    """run.rundir with {cell} and {lib} replaced. FlowError when the field is empty or has another brace, and when a
    name it uses is empty or not that of one folder: <folder>/{cell} is never <folder> itself or a folder outside."""
    text, values = setup.run.rundir, E.names(setup.extraction)
    if not text.strip():
        raise FlowError("run.rundir is empty: name the EMIR folder of this run (--rundir DIR)")
    try:
        out = core.expand(os.path.expanduser(text), values)       # in this order: `~` in a name is a plain character
    except FlowError as e:
        raise FlowError("run.rundir: %s" % e)
    for name, title in (("cell", "cell"), ("lib", "library")):
        value = values[name]
        if "{%s}" % name not in text:
            continue
        if not value.strip():
            raise FlowError("run.rundir: {%s} has no value: choose the %s (--%s NAME)" % (name, title, name))
        if value in (".", "..") or "/" in value:
            raise FlowError("run.rundir: the %s %r is not the name of one folder" % (title, value))
    return out


def rundir(setup):
    """The EMIR folder, in which `xa` starts, absolute; FlowError when the field gives no folder."""
    return core.join(setup.extraction.workdir, _rundir_text(setup))


def check_rundir(setup, problems, warnings, needed=False):
    """Rules of the EMIR folder; True when it has a usable name. needed: it must be there now."""
    try:
        path = rundir(setup)
    except FlowError as e:
        problems.append(Issue("run.rundir", str(e)))
        return False
    if core.has_control(path):
        problems.append(Issue("run.rundir", "run.rundir holds a line break or control character: %r" % path))
        return False
    text = _rundir_text(setup)                                # without the work area, which has its own rules
    if any(c.isspace() for c in text):
        warnings.append(Issue("run.rundir", "run.rundir holds white space: %r" % text))
    if os.path.isdir(path) or not os.path.isdir(setup.extraction.workdir):       # the latter is reported on its own
        return True
    if os.path.lexists(path):
        problems.append(Issue("run.rundir", "run.rundir: %s is not a folder" % path))
    elif needed:
        problems.append(Issue("run.rundir", "run.rundir: the EMIR folder %s does not exist" % path))
    elif E.no_new_folder(setup.extraction, path):
        problems.append(Issue("run.rundir", "run.rundir: " + E.no_new_folder(setup.extraction, path)))
    return True


def seen(setup, path):
    """A path as the deck and the xa command name it."""
    return core.seen_from(rundir(setup), path, E.area(setup.extraction))


def resolve(setup, name):
    """Absolute path of a file field of the run after placeholder expansion."""
    try:
        return core.join(rundir(setup), core.expand(getattr(setup.run, name), names(setup)))
    except FlowError as e:
        raise FlowError("run.%s: %s" % (name, e))


def in_rundir(setup, text):
    """Absolute path of a file field of another section that is seen from the EMIR folder."""
    text = E.expand(text, setup.extraction)
    return os.path.normpath(text) if os.path.isabs(text) else core.join(rundir(setup), text)


def deck_path(setup):
    return resolve(setup, "deck_file")


def spf_file(setup):
    """The power SPF file; the path as typed when no file matches (a preview then still has a text, the validation
    reports it)."""
    try:
        return E.spf_path(setup.extraction)
    except FlowError:
        return core.join(E.verif_dir(setup.extraction), E.spf_text(setup.extraction))


def path_of(setup, what):
    """Absolute path of a file the deck names: netlist, instance, spf, vector or models."""
    ex = setup.extraction
    if what == "netlist":
        return resolve(setup, "netlist") if setup.run.netlist else E.resolve(ex, ex.cdl_file)
    if what == "instance":
        return in_rundir(setup, setup.subckt.subckt_file)
    if what == "vector":
        return in_rundir(setup, setup.vec.vec_file)
    return spf_file(setup) if what == "spf" else resolve(setup, "models")


def analysed(setup):
    """Nets of the supplies table whose EM/IR is analysed, in table order."""
    return [net for net, _, on in setup.run.supplies if on]


def deck_text(setup):
    """Text of the deck; FlowError for an unknown placeholder."""
    run = setup.run

    def file(what):
        return seen(setup, path_of(setup, what))
    commands = []
    if run.use_vec:
        commands += [(XA.VECTOR_FILE, file("vector")), (XA.VECTOR_MODE, run.vec_mode)]
    commands += [(XA.BACK_ANNOTATION, file("spf")), (XA.POWERNET_REPORT, "1")]
    nodes = ["%s.%s" % (setup.subckt.instance, net) for net in analysed(setup)]
    commands += [(XA.SUPPLY_NODE, node) for node in nodes]
    commands += [(entry, net) for entry in (XA.SELECT_NET, XA.POWER_NET) for net in analysed(setup)]
    off = "" if run.mode == "emir" else "*"
    models = [XA.include(file("models"), run.model_syntax == "spectre")]
    if run.model_syntax == "spectre":
        models = [XA.LANG_SPECTRE] + models + [XA.LANG_SPICE]
    # behind the header with its `.options POST=1`: of several settings in the deck the last one is in force.
    # xarun.validate() refuses one in run.extra_lines
    wave = [XA.deck_command(XA.WAVE_FORMAT, XA.WAVE_TEXT)] if run.wave_text else []
    blocks = [
        ["* EMIRTool %s, %s deck of %s" % (__version__, run.mode, setup.extraction.cell)] + _lines(run.header),
        [XA.temperature(run.temp), XA.transient(run.tran_step, run.tran_stop)],
        models,
        [(off if entry.emir_only else "") + XA.deck_command(entry, value) for entry, value in commands],
        [XA.include(file("netlist")), XA.include(file("instance"))],
        [XA.dc_source(net, voltage) for net, voltage, _ in run.supplies],
        _lines(run.probes) + [XA.supply_probe(node) for node in nodes],
        wave,
        _lines(run.extra_lines)]
    return "\n\n".join("\n".join(b) for b in blocks if b) + "\n"


def _lines(text):
    """Lines of a verbatim field without blank lines at its end."""
    return text.rstrip().split("\n") if text.strip() else []
