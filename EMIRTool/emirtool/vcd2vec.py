"""
vcd2vec.py -- registry of the vector conversion: the switches of `vcd2vec`, the directives of its signal file (.sig)
and the names of the engineer's SKILL script that lists the pins.

Tool assumed: `vcd2vec`, version not known. Everything here comes from the engineer's description of the flow and is
UNCHECKED. This is the only place where these switches, directives and SKILL names are spelled.
"""
from dataclasses import dataclass

from .xcalibre import SOURCE, Switch, describe

DEFAULT_COMMAND = "vcd2vec"
STEP = "vec"

SWITCHES = (
    Switch("-nvcd", STEP, "vcd_file", "file", role="input", label="VCD file", section="vec",
           note="waveforms to convert; must exist"),
    Switch("-nsig", STEP, "sig_file", "file", "{cell}.sig", role="input", label="Signal file", section="sig",
           note="pin directions, levels and edge times"),
    Switch("-nvec", STEP, "vec_file", "file", "{cell}.vec", role="output", label="Vector file", section="vec",
           note="vector file written by this step"),
)


@dataclass(frozen=True)
class Directive:
    name: str                         # as typed at the start of a line of the signal file
    field: str = ""                   # attribute of the setup section `sig`; '' for a pin line
    default: str = ""
    label: str = ""
    note: str = ""
    verified: bool = False
    source: str = SOURCE


# the parameter lines in file order; a tuple is a block, blocks are separated by a blank line
PARAMETERS = (
    (Directive("#vih", "vih", "", "Input high", "level in V"),
     Directive("#vil", "vil", "0", "Input low", "level in V"),
     Directive("#voh", "voh", "", "Output high", "level in V"),
     Directive("#vol", "vol", "0", "Output low", "level in V")),
    (Directive("#trise", "trise", "1e-11", "Rise time", "in s"),
     Directive("#tfall", "tfall", "1e-11", "Fall time", "in s"),
     Directive("#slope", "slope", "1e-11", "Slope", "in s; relation to rise and fall time not known")),
    (Directive("#scope", "scope", "", "Scope", "instance path of the cell in the VCD file, joined with dots"),),
)
PINS = (
    Directive("#in", note="input pin"),
    Directive("#out", note="output pin"),
    Directive("#inout", note="read as a pin line, since supply pins are often inout",
              source="assumption of this tool, not in the engineer's description"),
)
SKILL_LOAD = "load"                           # SKILL function that loads the script
SKILL_PINS = "get_pins"                       # function of the engineer's script: library, cell, output file
_UNKNOWN = (
    "whether a single index <n> has to be rewritten as a bus range is (left as it is, counted in a note)",
    "exit code and console messages of vcd2vec (the messages are saved, never interpreted)",
)


def parameters():
    return [d for block in PARAMETERS for d in block]


def unchecked_report():
    lines = [describe(s) for s in SWITCHES if not s.verified]
    marks = [d for d in parameters() + list(PINS) if not d.verified]
    out = ["Unchecked: %d of %d switches, %d of %d signal-file directives. Tool: %s, version unknown."
           % (len(lines), len(SWITCHES), len(marks), len(parameters()) + len(PINS), DEFAULT_COMMAND)]
    out += ["Vector file (%s):" % STEP] + lines + ["signal file directives:"]
    out += ["  %-8s %-44s %s [%s]" % (d.name, "%s, default %s" % (d.field, d.default or "(none)") if d.field
                                      else "pin line", d.note, d.source) for d in marks]
    out.append("SKILL script of the engineer: %s(\"<script>\"), %s(\"<library>\" \"<cell>\" \"<file>\") [%s]"
               % (SKILL_LOAD, SKILL_PINS, SOURCE))
    return out + ["not known:"] + ["  " + t for t in _UNKNOWN]
