"""
deck.py -- the simulation deck of the XA run (no Qt): paths seen from the run directory, supplies, text.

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
from .core import FlowError

__all__ = ["names", "rundir", "resolve", "path_of", "spf_file", "analysed", "deck_text", "deck_path"]


def names(setup):
    """Values of the placeholders of the run fields; {run} is added for the output directory only."""
    return OrderedDict(E.names(setup.extraction), mode=setup.run.mode)


def rundir(setup):
    """The directory `xa` starts in, absolute."""
    return os.path.abspath(setup.run.rundir or setup.extraction.workdir)


def resolve(setup, name):
    """Absolute path of a file field of the run after placeholder expansion."""
    try:
        return core.join(rundir(setup), core.expand(getattr(setup.run, name), names(setup)))
    except FlowError as e:
        raise FlowError("run.%s: %s" % (name, e))


def deck_path(setup):
    return resolve(setup, "deck_file")


def spf_file(setup):
    """The power SPF file; the path as typed when it does not match exactly one file (a preview then still has a
    text, the validation reports it)."""
    try:
        return E.spf_path(setup.extraction)
    except FlowError:
        return E.resolve(setup.extraction, setup.extraction.spf_file)


def path_of(setup, what):
    """Absolute path of a file the deck names: netlist, instance, spf, vector or models."""
    ex = setup.extraction
    if what == "netlist":
        return resolve(setup, "netlist") if setup.run.netlist else E.resolve(ex, ex.cdl_file)
    if what == "instance":
        return E.resolve(ex, setup.subckt.subckt_file)
    if what == "vector":
        return E.resolve(ex, setup.vec.vec_file)
    return spf_file(setup) if what == "spf" else resolve(setup, "models")


def analysed(setup):
    """Nets of the supplies table whose EM/IR is analysed, in table order."""
    return [net for net, _, on in setup.run.supplies if on]


def deck_text(setup):
    """Text of the deck; FlowError for an unknown placeholder."""
    run, base = setup.run, rundir(setup)

    def seen(what):
        return core.seen_from(base, path_of(setup, what))
    commands = []
    if run.use_vec:
        commands += [(XA.VECTOR_FILE, seen("vector")), (XA.VECTOR_MODE, run.vec_mode)]
    commands += [(XA.BACK_ANNOTATION, seen("spf")), (XA.POWERNET_REPORT, "1")]
    nodes = ["%s.%s" % (setup.subckt.instance, net) for net in analysed(setup)]
    commands += [(XA.SUPPLY_NODE, node) for node in nodes]
    commands += [(entry, net) for entry in (XA.SELECT_NET, XA.POWER_NET) for net in analysed(setup)]
    off = "" if run.mode == "emir" else "*"
    models = [XA.include(seen("models"), run.model_syntax == "spectre")]
    if run.model_syntax == "spectre":
        models = [XA.LANG_SPECTRE] + models + [XA.LANG_SPICE]
    blocks = [
        ["* EMIRTool %s, %s deck of %s" % (__version__, run.mode, setup.extraction.cell)] + _lines(run.header),
        [XA.temperature(run.temp), XA.transient(run.tran_step, run.tran_stop)],
        models,
        [(off if entry.emir_only else "") + XA.deck_command(entry, value) for entry, value in commands],
        [XA.include(seen("netlist")), XA.include(seen("instance"))],
        [XA.dc_source(net, voltage) for net, voltage, _ in run.supplies],
        _lines(run.probes) + [XA.supply_probe(node) for node in nodes],
        _lines(run.extra_lines)]
    return "\n\n".join("\n".join(b) for b in blocks if b) + "\n"


def _lines(text):
    """Lines of a verbatim field without blank lines at its end."""
    return text.rstrip().split("\n") if text.strip() else []
