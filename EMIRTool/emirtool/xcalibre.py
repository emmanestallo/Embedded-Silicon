"""
xcalibre.py -- registry of the extraction wrapper `xcalibre`: every switch and every emir.cfg key.

Tool assumed: the in-house wrapper `xcalibre` (no manual, no version known). Everything in this file comes from the
engineer's description of the flow and is UNCHECKED unless its entry says `verified`: the meaning and unit of a switch,
its allowed values, whether it may be omitted, the exit code on failure and the console messages. Folder and name of the
files the LPE step writes (SPF_DEFAULT, SPF_PLAIN_DEFAULT) and when it gets the config file (PWRA_KEY) are the
engineer's statements.

This is the only place where a switch or a cfg key is spelled. The command generator, the validation, the help
texts, the --unchecked report and the GUI forms are derived from it.

SWITCHES is in command-line order within each step. A switch without `field` is a bare flag; otherwise its value is
the attribute `field` of the setup section `section`. One field may feed several switches (the CDL and GDS files are
written by one step and read by another), so a path exists only once. `role` says what a file field is for the step:
'output' (written by it), 'input' (read by it), 'cfg' (the generated config file; the switch is given only with
PWRA_KEY: YES).
"""
from dataclasses import dataclass

__all__ = ["STEPS", "STEP_TITLES", "DEFAULT_COMMAND", "NO_VERIF", "SOURCE", "SPF_FIELDS", "SPF_DATE",
           "SPF_DEFAULT", "SPF_PLAIN_DEFAULT", "SPF_EXACT", "NO_REWRITE", "PWRA_KEY", "OLD_CFG_KEY", "CFG_SWITCH",
           "pwra_on_text",
           "Switch", "CfgKey", "SWITCHES", "CFG_KEYS", "describe", "switches", "field_switches", "field_default",
           "output_field", "producer",
           "cfg_defaults", "cfg_key", "unchecked_report"]

STEPS = ("cdl", "gds", "lpe")                 # the extraction of a cell
STEP_TITLES = {"cdl": "CDL netlist", "gds": "GDS stream", "lpe": "Parasitic extraction"}
DEFAULT_COMMAND = "xcalibre"
# the only mention of the command that makes the verification folder: the engineer runs it, this tool never does
NO_VERIF = ("the verification folder %s does not exist: `xcalibre -config` makes it and is run outside EMIRTool; or "
            "correct Work area or Verification folder")
SOURCE = "engineer's flow description, 2026-12-22"
CONFIRMED = "engineer's statement, 2026-12-23"
# Files of the LPE step, seen from the verification folder; source of folder and names: CONFIRMED. The wrapper makes the
# folder LPE_RUNS/<cell>_<yyyymmdd> and names the file: <cell>_<corner>_<temp>C.pwr.spf (the power SPF, which the EM/IR
# flow reads) with the config file, <cell>_<corner>_<temp>C.spf (the SPF) without it. A minus sign of the temperature is
# written as `m`.
SPF_FIELDS = ("corner", "temp", "mode")       # placeholders of these two fields only: values of the LPE switches
SPF_DATE = "date"                             # the same: any run date, eight digits
SPF_DEFAULT = "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf"
SPF_PLAIN_DEFAULT = "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.spf"
SPF_EXACT = "The placeholders %s in the field %%s make the pattern exact" % ", ".join("{%s}" % p for p in SPF_FIELDS)
# CONFIRMED: the LPE step gets the config file only when this key of the file is YES
PWRA_KEY = "TARGET_PWRA"
OLD_CFG_KEY = "POWER_EXTRACT"                 # had this part in version 0.8.0 (setup.py); an ordinary key since then
CFG_SWITCH = "-cfg"
# CONFIRMED for the .cdl, .gds and .spf file: a step whose result file exists already leaves it as it is and ends
NO_REWRITE = "xcalibre does not rewrite an existing file"


@dataclass(frozen=True)
class Switch:
    name: str                         # as typed on the command line
    step: str                         # one of STEPS, or the step of another registry
    field: str = ""                   # attribute of the setup section; '' = bare flag
    kind: str = "flag"                # flag | name (no white space) | file (placeholders) | number | text
    default: str = ""
    required: bool = True             # False: the switch is left out when its field is empty
    role: str = ""                    # file fields: output | input | cfg
    minimum: object = None            # kind number: smallest allowed value
    choices: tuple = ()               # kind text: the known values; any other one gives a warning
    label: str = ""                   # form label
    note: str = ""
    verified: bool = False
    source: str = SOURCE
    section: str = "extraction"       # section of the setup that holds the field


@dataclass(frozen=True)
class CfgKey:
    name: str
    kind: str                         # yesno | int | text
    default: str
    minimum: object = None            # kind int
    expected: str = ""                # any other value gives a warning with `expected_note`
    expected_note: str = ""
    note: str = ""
    verified: bool = False
    source: str = SOURCE


_CDL = dict(field="cdl_file", kind="file", default="./CDLOUT/{cell}.cdl", label="CDL file")
_GDS = dict(field="gds_file", kind="file", default="./STREAMOUT/{cell}.gds", label="GDS file")
_LIB = dict(field="lib", kind="name", label="Library")
_CELL = dict(field="cell", kind="name", label="Cell")

SWITCHES = (
    # ---- CDL netlist
    Switch("-cdl", "cdl", note="selects the CDL export"),
    Switch("-lib", "cdl", note="library name", **_LIB),
    Switch("-cell", "cdl", note="cell name", **_CELL),
    Switch("-view", "cdl", "schematic_view", "name", "schematic", label="Schematic view", note="view to netlist"),
    Switch("-s", "cdl", role="output", verified=True, source=CONFIRMED,
           note="CDL netlist written by this step, into CDLOUT", **_CDL),
    # ---- GDS stream
    Switch("-gds", "gds", note="selects the GDS export"),
    Switch("-lib", "gds", note="library name", **_LIB),
    Switch("-cell", "gds", note="cell name", **_CELL),
    Switch("-view", "gds", "layout_view", "name", "layout", label="Layout view", note="view to stream out"),
    Switch("-l", "gds", role="output", verified=True, source=CONFIRMED,
           note="GDS file written by this step, into STREAMOUT", **_GDS),
    # ---- parasitic extraction
    Switch("-lpe", "lpe", note="selects the parasitic extraction"),
    Switch("-cell", "lpe", note="cell name", **_CELL),
    Switch("-mode", "lpe", "mode", "text", "ronly", label="Mode", note="extraction mode; allowed values unknown"),
    Switch("-s", "lpe", role="input", note="CDL netlist read by this step", **_CDL),
    Switch("-l", "lpe", role="input", note="GDS file read by this step", **_GDS),
    Switch("-res", "lpe", "res", "number", "10", required=False, minimum=0, label="Resistance",
           note="meaning and unit unknown"),
    Switch("-cap", "lpe", "cap", "number", "10e-15", required=False, minimum=0, label="Capacitance",
           note="meaning and unit unknown"),
    Switch("-corner", "lpe", "corner", "text", "rcbest", label="Corner",
           choices=("rcbest", "rcworst", "typical"), verified=True, source=CONFIRMED,
           note="RC corner: rcbest, rcworst or typical"),
    Switch("-temp", "lpe", "temp", "number", "125", label="Temperature", note="unit unknown"),
    Switch("-inc", "lpe", "inc", "text", "lvs_vconn", required=False, label="Include",
           note="meaning unknown"),
    Switch(CFG_SWITCH, "lpe", "cfg_file", "file", "emir.cfg", role="cfg", label="Config file",
           note="config file generated by this tool; given only with %s: YES" % PWRA_KEY),
)

CFG_KEYS = (
    CfgKey("NUM_CORES", "int", "16", minimum=1),
    CfgKey(PWRA_KEY, "yesno", "NO", note="YES: the LPE step gets this file and writes the power SPF file"),
    CfgKey(OLD_CFG_KEY, "yesno", "YES"),
    CfgKey("EXTRA_GEOMETRY_INFO", "text", "RES NODE"),
    CfgKey("POWER_REDUCTION", "yesno", "NO"),
    CfgKey("NETLIST_NODE_SECTION", "yesno", "YES"),
    CfgKey("NETLIST_CONNECT_SECTION", "yesno", "YES"),
    CfgKey("NETLIST_TAIL_COMMENTS", "yesno", "YES"),
    CfgKey("NETLIST_FORMAT", "text", "SPF", expected="SPF",
           expected_note="the later PrimeSim XA flow reads SPF/DSPF"),
    CfgKey("SHORT_PINS", "yesno", "NO"),
    CfgKey("REDUCTION", "yesno", "NO"),
    CfgKey("EM_EXTRACTION", "yesno", "YES"),
    CfgKey("ENHANCED_VIA_EXTRACTION", "yesno", "YES"),
    CfgKey("MERGE_VIA_NODES", "yesno", "NO"),
    CfgKey("KEEP_VIA_NODES", "yesno", "YES"),
    CfgKey("NETLIST_PRECISION", "int", "7", minimum=1),
)

# facts about the wrapper that belong to no single switch
_UNKNOWN = (
    "exit code of the wrapper when a step fails",
    "text of the console messages (saved, never interpreted)",
    "how a temperature that is not a whole number is spelled in the name of the SPF files",
    "which SPF file a run writes when the extra arguments give a config file",
    "which keys of the config file make the wrapper write the power SPF file, for example %s: YES with %s: NO" % (
        PWRA_KEY, OLD_CFG_KEY),
    "whether the CDL and GDS steps make a missing folder of their output file (EMIRTool does not)",
    "whether the config file accepts comment lines (none is written)",
)


def switches(step):
    """Switches of one step in command-line order."""
    return [s for s in SWITCHES if s.step == step]


def field_switches(field, steps=STEPS):
    """Switches of the given steps that take their value from an Extraction field."""
    return [s for s in SWITCHES if s.field == field and s.step in steps]


def field_default(field):
    return field_switches(field)[0].default


def output_field(step):
    """The Extraction field with the file the step writes, '' when the step has no such switch (LPE)."""
    for s in switches(step):
        if s.role == "output":
            return s.field
    return ""


def producer(field):
    """The step that writes the file of an Extraction field, '' when no step does."""
    for s in SWITCHES:
        if s.field == field and s.role == "output":
            return s.step
    return ""


def pwra_on_text(pairs):
    """What to do to these cfg pairs so that the LPE step gets the config file."""
    there = any(key == PWRA_KEY for key, _ in pairs)
    return ("set %s to YES in the config table (--target-pwra yes)" if there else
            "add the row %s: YES to the config table (--target-pwra yes)") % PWRA_KEY


def cfg_defaults():
    """[[key, value], ...] in file order (a new list on every call)."""
    return [[k.name, k.default] for k in CFG_KEYS]


def cfg_key(name):
    for k in CFG_KEYS:
        if k.name == name:
            return k
    return None


def describe(s):
    """Line of a switch for the --unchecked report."""
    value = "flag" if not s.field else "%s, default %s" % (s.field, s.default or "(none)")
    return "  %-8s %-44s %s [%s]" % (s.name, value, s.note, s.source)


def unchecked_report():
    """Text lines: every switch and cfg key that is not confirmed, then the open facts about the wrapper."""
    sw = [s for s in SWITCHES if not s.verified]
    keys = [k for k in CFG_KEYS if not k.verified]
    out = ["Unchecked: %d of %d switches, %d of %d config keys. Tool: in-house wrapper %s, no manual, version unknown."
           % (len(sw), len(SWITCHES), len(keys), len(CFG_KEYS), DEFAULT_COMMAND)]
    for step in STEPS:
        out.append("%s (%s):" % (STEP_TITLES[step], step))
        out += [describe(s) for s in sw if s.step == step]
    out.append("config keys:")
    for k in keys:
        out.append("  %-24s %-6s default %-9s %s[%s]" % (k.name, k.kind, k.default,
                                                         k.note + " " if k.note else "", k.source))
    out.append("not known about the wrapper:")
    out += ["  " + t for t in _UNKNOWN]
    return out
