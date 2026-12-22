"""
xa.py -- registry of the PrimeSim XA run: switches of `xa`, the XA commands of the generated deck, the statements of
its layout, and the names read from the engineer's command file (xa.cfg) and RA Tcl file (ra.ratcl).

Version assumed: W-2024.09. An entry is verified when it is described in the PrimeSim XA Command Reference (CR) or
User Guide (UG) of that version, cited by page; the rest comes from the engineer's description and is unchecked.
This is the only place where these switches, commands and names are spelled.
"""
from dataclasses import dataclass

from .xcalibre import SOURCE

DEFAULT_COMMAND = "xa"
MODES = ("initial", "emir")
MODE_TITLES = {"initial": "Initial run", "emir": "EM/IR run"}


@dataclass(frozen=True)
class Entry:
    name: str                         # as typed: '<switch>' or '<command> <option>'
    note: str = ""
    verified: bool = False
    source: str = SOURCE
    emir_only: bool = False           # deck command that the initial run holds commented out

    @property
    def command(self):
        return self.name.split()[0]

    @property
    def option(self):
        return self.name.split()[-1]


# ---- command line: <xa> <format> <deck> -o <output prefix> -c <command file>
FORMAT = Entry("-nspectre", "netlist format switch of the engineer's setup; not in CR or UG W-2024.09")
OUTPUT = Entry("-o", "output directory and prefix", True, "UG p. 31")
COMMAND_FILE = Entry("-c", "XA command file", True, "UG p. 28")
PREFIX = "xa"                                 # output prefix the tool passes
LOG_SUFFIX = ".log"                           # UG p. 43
SWITCHES = (FORMAT, OUTPUT, COMMAND_FILE)

# ---- XA commands of the deck, in deck order
VECTOR_FILE = Entry("load_vector_file -file", "vector file as stimulus")
VECTOR_MODE = Entry("set_vector_option -vec_mode", "vector mode; allowed values unknown")
BACK_ANNOTATION = Entry("load_ba_file -file", "power SPF file", True, "CR p. 39-45")
POWERNET_REPORT = Entry("set_powernet_option -report", "power-net report", True, "CR p. 208", True)
SUPPLY_NODE = Entry("set_powernet_option -supply_node", "supply node of the power net", True, "CR p. 208", True)
SELECT_NET = Entry("set_ra_net -selectnet", "nets of the reliability analysis", True, "CR p. 218", True)
POWER_NET = Entry("set_ra_net_type -pwnet", "power nets; switches the automatic net typing off", True,
                  "CR p. 219-220", True)
COMMANDS = (VECTOR_FILE, VECTOR_MODE, BACK_ANNOTATION, POWERNET_REPORT, SUPPLY_NODE, SELECT_NET, POWER_NET)

# ---- names read from the command file
RA_COMMAND = "set_ra_option"
RA_PWRA = Entry("set_ra_option -pwra", "power-net analysis", True, "CR p. 220-221")
RA_SIGRA = Entry("set_ra_option -sigra", "signal-net analysis", True, "CR p. 220-221")
RA_STATIC = Entry("set_ra_option -static_pwra", "static power-net analysis")
RA_TCL = Entry("set_ra_option -ratcl", "RA Tcl file", True, "CR p. 220-221")
ANALYSES = (RA_PWRA, RA_SIGRA, RA_STATIC)
RA_OPTIONS = ANALYSES + (RA_TCL,)
TRUE_WORDS = ("1", "yes", "true", "on")       # CR p. 21
FALSE_WORDS = ("0", "no", "false", "off")

# ---- names read from the RA Tcl file; only the window line is ever changed
RATCL_WINDOWS = Entry("swin", "start and stop of each phase II window", True, "CR p. 221")
RATCL_TEMP = Entry("temp", "temperature line of the RA Tcl file")
RATCL_SOURCE = Entry("source", "rule file, path seen from the run directory")
RATCL = (RATCL_WINDOWS, RATCL_TEMP, RATCL_SOURCE)

SSL2_VARIABLE = "XA_SSL2"                     # UG p. 35-36: shorts resistors below 0.1 ohm; recorded with the run

# ---- statements of the deck, from the engineer's layout
LANG_SPICE = "simulator lang=spice lookup=spectre"
LANG_SPECTRE = "simulator lang=spectre"
DEFAULT_HEADER = "\n".join((LANG_SPICE, ".options POST=1", ".options parhier=local", ".options model_bin_closest=1"))
DEFAULT_PROBES = ".probe v(*)\n.probe tran i(v*)"
XA_CMD = Entry('.option xa_cmd="..."', "XA command inside a SPICE-language deck")
LAYOUT = Entry("deck layout", "order and spelling of the other deck statements")


def deck_command(entry, value):
    """Deck line of an XA command."""
    return '.option xa_cmd="%s %s"' % (entry.name, value)


def temperature(value):
    return ".temp " + value


def transient(step, stop):
    return ".tran %s %s" % (step, stop)


def include(path, spectre=False):
    return ("include " if spectre else ".include ") + path


def source_name(net):
    return "v" + net.lower()


def dc_source(net, voltage):
    return "%s %s 0 dc=%s" % (source_name(net), net, voltage)


def supply_probe(node):
    return ".probe tran isub(%s)" % node


def unchecked_report():
    known = SWITCHES + COMMANDS + RA_OPTIONS + RATCL + (XA_CMD, LAYOUT)
    left = [e for e in known if not e.verified]
    out = ["Unchecked: %d of %d switches, commands and names of PrimeSim XA (W-2024.09 assumed, `xa -v` shows the "
           "installed one)." % (len(left), len(known)), "XA run:"]
    out += ["  %-30s %s [%s]" % (e.name, e.note, e.source) for e in left]
    out += ["not known about the run:",
            "  whether several %s lines accumulate" % SUPPLY_NODE.name,
            "  the text of the log that marks a complete run (setup field run.done_text)",
            "  names of the result files (setup field run.expect_emir)"]
    return out
