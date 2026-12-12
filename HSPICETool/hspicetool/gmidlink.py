"""
gmidlink.py -- front-end logic for GMIDTool's gm/Id characterization (gmid_char.py), no Qt.

The engineer opens a gm/Id testbench netlist (contract: GMIDTool README, "The testbench
netlist") in HSPICETool and characterizes it without editing config.txt by hand. For each
selected corner x temperature this module writes

  output/gmid/<label>/<stem>_gmid.sp     the testbench copy: title comment, the run's
                                         .LIB/.INCLUDE model lines, the netlist body (controls
                                         stripped, one line per statement), design .PARAMs
  output/gmid/<label>/gmid_config.txt    the config gmid_char.py reads (load_config), with
                                         [process] lib empty, corner/temp of the run

Why a copy with the model lines: HSPICETool supports several model files per corner, while
gmid_char.py takes one `lib`. gmid_char.netlist_body() keeps .LIB/.INCLUDE lines and the first
line (here a comment), removes analyses, .temp, .end and the swept parameters, strips output
options, and appends its own .option/.temp/.param/.dc/.probe/.end; so the copy survives it.
gmid_char.py resolves `workdir`, `outdir` and `file` against its own working directory, so the
config holds absolute paths only.
"""
import os
import re
import shlex
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from .deck import expand_runs, param_lines, fmt_temp, deck_stem, output_root
from .netlist import rewrite_body, OWNED_OPTION_KEYS
from .setup import atomic_write_text
from .units import parse_eng

__all__ = ["GmidForm", "GmidRun", "DEFAULT_PROBES", "find_gmidtool", "suggest", "selected_runs", "build",
           "validate", "prepare", "commands", "explorer_command", "config_text"]

DEFAULT_PROBES = OrderedDict([("ID", "id"), ("GM", "gm"), ("GDS", "gds"), ("CGG", "cgg"), ("CGD", "cgd"),
                              ("CGS", "cgs")])
DEFAULT_NOISE = OrderedDict([("fmin", "1"), ("fmax", "1e9"), ("points", "1"), ("vgs_step", "0.01"),
                             ("vds_step", "0.01")])
CONFIG_NAME = "gmid_config.txt"
HERE = Path(__file__).resolve().parent.parent          # the HSPICETool directory


@dataclass
class GmidForm:
    param_L: list = field(default_factory=lambda: ["L"])
    param_vgs: str = "vgs"
    param_vds: str = "vds"
    param_vdd: str = "vdd"
    L: str = "0.1 0.2"                  # um, space-separated
    vgs: str = "0 0.8 0.001"            # start stop step, V
    vds: str = "0 0.8 0.01"
    vdd: str = "0.8"
    devices: list = field(default_factory=list)       # [{'name','type','instance','W','nf'}]
    probes: dict = field(default_factory=lambda: OrderedDict(DEFAULT_PROBES))
    noise: dict = None                  # None = no noise characterization
    n_jobs: int = 4
    selection: list = field(default_factory=list)     # [[corner, temp], ...]; empty = all runs
    gmidtool_path: str = ""
    lut_dir: str = ""                   # '' = <netlist dir>/luts

    def to_dict(self):
        return OrderedDict([
            ("param_L", list(self.param_L)), ("param_vgs", self.param_vgs), ("param_vds", self.param_vds),
            ("param_vdd", self.param_vdd), ("L", self.L), ("vgs", self.vgs), ("vds", self.vds),
            ("vdd", self.vdd), ("devices", [OrderedDict(d) for d in self.devices]),
            ("probes", OrderedDict(self.probes)),
            ("noise", OrderedDict(self.noise) if self.noise is not None else None),
            ("n_jobs", self.n_jobs), ("selection", [list(x) for x in self.selection]),
            ("gmidtool_path", self.gmidtool_path), ("lut_dir", self.lut_dir)])

    @classmethod
    def from_dict(cls, d):
        f = cls()
        if not isinstance(d, dict):
            return f
        if isinstance(d.get("param_L"), list):
            f.param_L = [str(x) for x in d["param_L"] if str(x).strip()]
        elif isinstance(d.get("param_L"), str):
            f.param_L = d["param_L"].split()
        for k in ("param_vgs", "param_vds", "param_vdd", "L", "vgs", "vds", "vdd", "gmidtool_path", "lut_dir"):
            if d.get(k) is not None:
                setattr(f, k, str(d[k]))
        if isinstance(d.get("devices"), list):
            f.devices = [OrderedDict((str(k), str(v)) for k, v in x.items()) for x in d["devices"]
                         if isinstance(x, dict)]
        if isinstance(d.get("probes"), dict):
            f.probes = OrderedDict((str(k), str(v)) for k, v in d["probes"].items())
        if isinstance(d.get("noise"), dict):
            f.noise = OrderedDict((str(k), str(v)) for k, v in d["noise"].items())
        try:
            f.n_jobs = max(1, int(d.get("n_jobs", 4)))
        except (TypeError, ValueError):
            pass
        if isinstance(d.get("selection"), list):
            f.selection = [[str(x[0]), float(x[1])] for x in d["selection"]
                           if isinstance(x, (list, tuple)) and len(x) == 2]
        return f

    def resolved_lut_dir(self, netlist_path):
        if self.lut_dir:
            p = os.path.expanduser(self.lut_dir)
            if not os.path.isabs(p):
                p = os.path.join(os.path.dirname(os.path.abspath(str(netlist_path))), p)
            return os.path.normpath(p)
        return os.path.join(os.path.dirname(os.path.abspath(str(netlist_path))), "luts")


@dataclass
class GmidRun:
    label: str
    testbench: str
    config: str
    problems: list


# ======================================================================== locate GMIDTool
def find_gmidtool(setting_path=None):
    """GMIDTool directory: explicit setting, else $GMIDTOOL_HOME, else ../GMIDTool next to HSPICETool.

    Valid when it contains gmid_char.py; returns a Path or None.
    """
    cands = []
    if setting_path:
        cands.append(setting_path)
    if os.environ.get("GMIDTOOL_HOME"):
        cands.append(os.environ["GMIDTOOL_HOME"])
    cands.append(str(HERE.parent / "GMIDTool"))
    for c in cands:
        p = Path(os.path.expanduser(str(c))).resolve()
        if (p / "gmid_char.py").is_file():
            return p
        if setting_path and c == setting_path:
            return None                     # an explicit but invalid setting is not overridden
    return None


# ======================================================================== suggestions
def _num_um(text):
    """Width text of a netlist -> um text ('' if unknown). Values < 1e-3 are taken as metres."""
    try:
        v = parse_eng(text)
    except ValueError:
        return ""
    if v <= 0:
        return ""
    um = v * 1e6 if v < 1e-3 else v
    return "%g" % um


def suggest(netlist):
    """A GmidForm pre-filled from a scanned netlist: parameter names and MOSFET/X instances."""
    f = GmidForm()
    names = OrderedDict((k, p.name) for k, p in netlist.params.items())

    def pick(patterns):
        for pat in patterns:
            for k, n in names.items():
                if re.match(pat, k):
                    return n
        return ""

    devs = [i for i in netlist.instances if i.letter == "m" or (i.letter == "x" and i.param("l") is not None)]
    lnames = []
    for i in devs:
        lv = (i.param("l") or "").strip().strip("'\"{}").strip()
        if lv.lower() in names and names[lv.lower()] not in lnames:
            lnames.append(names[lv.lower()])
    f.param_L = lnames or ([pick([r"^l$", r"^len", r"^l_", r"^lch"])] if pick([r"^l$", r"^len", r"^l_", r"^lch"])
                           else ["L"])
    f.param_vgs = pick([r"^v?vgs$", r"^vgs", r"^vg$"]) or "vgs"
    f.param_vds = pick([r"^v?vds$", r"^vds", r"^vd$"]) or "vds"
    f.param_vdd = pick([r"^v?vdd$", r"^vdd", r"^vsup", r"^supply"]) or "vdd"
    vdd = netlist.params.get(f.param_vdd.lower())
    if vdd is not None:
        try:
            v = parse_eng(vdd.value.strip("'\" "))
            if v > 0:
                f.vdd = "%g" % v
                f.vgs = "0 %g 0.001" % v
                f.vds = "0 %g 0.01" % v
        except ValueError:
            pass
    used = set()
    for i in devs:
        model = i.model or i.name
        ml = model.lower()
        typ = "pmos" if (ml.startswith("p") or "pmos" in ml or "pch" in ml or "pfet" in ml) else "nmos"
        name = re.sub(r"[^\w]", "_", model)
        if name.lower() in used:
            name = re.sub(r"[^\w]", "_", "%s_%s" % (model, i.name))
        used.add(name.lower())
        f.devices.append(OrderedDict([("name", name), ("type", typ), ("instance", i.name),
                                      ("W", _num_um(i.param("w") or "") or "1"),
                                      ("nf", (i.param("nf") or "1").strip("'\" ") or "1")]))
    f.lut_dir = os.path.join(netlist.dir, "luts")
    return f


# ======================================================================== runs and files
def selected_runs(setup, form):
    """RunSpecs of the selected corner x temperature pairs (all runs when nothing is selected)."""
    runs = expand_runs(setup, split_monte=False)
    if not form.selection:
        return runs
    sel = {(str(c).lower(), round(float(t), 6)) for c, t in form.selection}
    return [r for r in runs if (r.corner_name.lower(), round(r.temp, 6)) in sel]


def paths(netlist, run):
    root = os.path.join(output_root(netlist.path), "gmid", run.label)
    stem = deck_stem(netlist.path)
    return {"dir": root, "testbench": os.path.join(root, stem + "_gmid.sp"),
            "config": os.path.join(root, CONFIG_NAME), "workdir": os.path.join(root, "gmid_runs")}


def _floats(text):
    out = []
    for t in str(text).replace(",", " ").split():
        out.append(float(t))
    return out


def _cfg_value(v):
    return str(v).replace("%", "%%")


def validate(setup, netlist, form):
    """Problems that would make gmid_char.py fail or measure the wrong thing."""
    p = []
    if not form.param_L or not all(re.match(r"^[A-Za-z_]\w*$", x) for x in form.param_L):
        p.append("L parameter name(s) missing or not valid names: %r" % " ".join(form.param_L))
    for k in ("param_vgs", "param_vds", "param_vdd"):
        if not re.match(r"^[A-Za-z_]\w*$", getattr(form, k) or ""):
            p.append("%s: %r is not a parameter name" % (k, getattr(form, k)))
    names = [x.lower() for x in form.param_L + [form.param_vgs, form.param_vds, form.param_vdd]]
    if len(set(names)) != len(names):
        p.append("the L, vgs, vds and vdd parameters must have different names")
    for n in form.param_L + [form.param_vgs, form.param_vds, form.param_vdd]:
        if n and n.lower() not in netlist.params:
            p.append("parameter %s is not defined by a top-level .PARAM in the netlist" % n)
    try:
        Ls = _floats(form.L)
        if not Ls or any(x <= 0 for x in Ls):
            p.append("L list must hold positive lengths in um")
    except ValueError:
        p.append("L list must be numbers in um, e.g. '0.1 0.2 0.5'")
    for k in ("vgs", "vds"):
        try:
            v = _floats(getattr(form, k))
            if len(v) != 3:
                p.append("%s needs: start stop step" % k)
            elif v[2] <= 0 or v[1] <= v[0]:
                p.append("%s: need stop > start and step > 0" % k)
        except ValueError:
            p.append("%s must be three numbers: start stop step" % k)
    try:
        float(form.vdd)
    except ValueError:
        p.append("vdd must be a number in volts")
    if not form.devices:
        p.append("no device to characterize")
    seen = set()
    for d in form.devices:
        nm = str(d.get("name", "")).strip()
        if not nm or not re.match(r"^[\w.+-]+$", nm):
            p.append("device name %r: use letters, digits and _ only" % nm)
        if nm.lower() in seen:
            p.append("device name %s used twice" % nm)
        seen.add(nm.lower())
        if str(d.get("type", "")).lower() not in ("nmos", "pmos"):
            p.append("device %s: type must be nmos or pmos" % nm)
        inst = str(d.get("instance", "")).strip()
        if not inst:
            p.append("device %s: instance missing" % nm)
        elif netlist.instance(inst.split(".")[0]) is None:
            p.append("device %s: instance %s not found at the top level of the netlist" % (nm, inst))
        try:
            if float(d.get("W", "")) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            p.append("device %s: W must be a positive number in um" % nm)
        try:
            int(str(d.get("nf", "1")))
        except ValueError:
            p.append("device %s: nf must be an integer" % nm)
    for k in ("ID", "GM", "GDS"):
        if k not in form.probes:
            p.append("probes must define %s (gmid_char.py needs ID, GM and GDS)" % k)
    if form.noise is not None:
        try:
            fmin, fmax = float(form.noise.get("fmin", "1")), float(form.noise.get("fmax", "1e9"))
            import math
            dec = math.log10(fmax / fmin) if fmin > 0 and fmax > 0 else 0
            if dec < 1 or abs(dec - round(dec)) > 1e-6:
                p.append("noise: fmax/fmin must be a whole number of decades")
            if int(form.noise.get("points", "1")) < 1:
                p.append("noise: points per decade must be >= 1")
            for k in ("vgs_step", "vds_step"):
                if float(form.noise.get(k, "0.01")) <= 0:
                    p.append("noise: %s must be > 0" % k)
        except ValueError:
            p.append("noise: fmin, fmax, points, vgs_step, vds_step must be numbers")
    try:
        cmd = shlex.split(setup.simulator.command)
    except ValueError:
        cmd = []
    if len(cmd) != 1:
        p.append("gmid_char.py starts the simulator as one executable; the command %r has %d words "
                 "(use a wrapper script for queue commands)" % (setup.simulator.command, len(cmd)))
    if setup.simulator.extra_args.strip() or setup.simulator.threads:
        p.append("note: gmid_char.py does not pass extra arguments or -mt to the simulator")
    return p


def config_text(setup, netlist, form, run):
    pt = paths(netlist, run)
    lut = form.resolved_lut_dir(netlist.path)
    cmd = shlex.split(setup.simulator.command)[0] if setup.simulator.command.strip() else "hspice"
    out = [
        "# gm/Id characterization config written by HSPICETool for run %s." % run.label,
        "# Regenerate it from the gm/Id panel instead of editing it; all paths are absolute.",
        "",
        "[simulator]",
        "command = %s" % _cfg_value(cmd),
        "n_jobs = %d" % max(1, int(form.n_jobs)),
        "workdir = %s" % _cfg_value(pt["workdir"]),
        "outdir = %s" % _cfg_value(lut),
        "",
        "[netlist]",
        "file = %s" % _cfg_value(pt["testbench"]),
        "param_L = %s" % " ".join(form.param_L),
        "param_vgs = %s" % form.param_vgs,
        "param_vds = %s" % form.param_vds,
        "param_vdd = %s" % form.param_vdd,
        "",
        "[process]",
        "lib =",
        "corner = %s" % _cfg_value(run.corner_name),
        "temp = %s" % fmt_temp(run.temp),
        "",
        "[sweep]",
        "L = %s" % " ".join(str(form.L).replace(",", " ").split()),
        "vgs = %s" % " ".join(str(form.vgs).replace(",", " ").split()),
        "vds = %s" % " ".join(str(form.vds).replace(",", " ").split()),
        "vdd = %s" % str(form.vdd).strip(),
    ]
    for d in form.devices:
        out += ["", "[device %s]" % d.get("name", ""), "type = %s" % str(d.get("type", "")).lower(),
                "instance = %s" % d.get("instance", ""), "W = %s" % d.get("W", ""),
                "nf = %s" % d.get("nf", "1")]
    out += ["", "[probes]"] + ["%s = %s" % (k, v) for k, v in form.probes.items()]
    if form.noise is not None:
        nz = OrderedDict(DEFAULT_NOISE)
        nz.update(form.noise)
        out += ["", "[noise]"] + ["%s = %s" % (k, v) for k, v in nz.items()]
    return "\n".join(out) + "\n"


def _path_problems(pathtext, what):
    p = []
    if re.search(r"\s[#;]", pathtext):
        p.append("%s %s contains ' #' or ' ;', which the config reader takes as a comment" % (what, pathtext))
    if "\n" in pathtext or "\r" in pathtext:
        p.append("%s contains a line break" % what)
    return p


def build(setup, netlist, form, run):
    """(testbench_text, config_text) of one corner x temperature run."""
    gm_names = list(form.param_L) + [form.param_vgs, form.param_vds, form.param_vdd]
    title = (netlist.title or "").strip().lstrip("*").strip() or os.path.basename(netlist.path)
    plines, _, pnames = param_lines(setup, run, exclude=gm_names)
    tb = ["* %s | HSPICETool gm/Id %s" % (title, run.label),
          "* corner %s, temperature %s C; analyses, sweep and probes are added by gmid_char.py"
          % (run.corner_name, fmt_temp(run.temp)),
          "* ---- model files ----"]
    tb += run.model_lines or ["* (none)"]
    if plines:                     # before the body, so netlist expressions may use them [sa p.49]
        tb += ["* ---- design parameters ----"] + plines
    # the setup's own options (runlvl, scale, ...) except the output-format keys gmid_char.py sets
    opts = [k if not str(v).strip() else "%s=%s" % (k, str(v).strip())
            for k, v in setup.options.values.items() if k.lower() not in OWNED_OPTION_KEYS]
    if opts:
        tb += ["* ---- options ----", ".OPTION " + " ".join(opts)]
    tb.append("* ---- netlist %s ----" % os.path.basename(netlist.path))
    okeys = list(OWNED_OPTION_KEYS) + [k.lower() for k in setup.options.values]
    body, _ = rewrite_body(netlist, strip=True, drop_params=gm_names + pnames, base_dir=netlist.dir,
                           option_keys=okeys, join=True)
    tb += body.rstrip("\n").split("\n")[1:] if body else []     # line 1 of the body is the old title
    tb.append(".END")
    return "\n".join(tb) + "\n", config_text(setup, netlist, form, run)


def prepare(setup, netlist, form):
    """Write testbench + config of every selected run; returns [GmidRun]."""
    out = []
    base = validate(setup, netlist, form)
    for run in selected_runs(setup, form):
        pt = paths(netlist, run)
        probs = [x for x in base] + list(run.problems)
        for key in ("testbench", "workdir"):
            probs += _path_problems(pt[key], key)
        probs += _path_problems(form.resolved_lut_dir(netlist.path), "LUT directory")
        tb, cfg = build(setup, netlist, form, run)
        os.makedirs(pt["workdir"], exist_ok=True)
        atomic_write_text(pt["testbench"], tb)
        atomic_write_text(pt["config"], cfg)
        out.append(GmidRun(run.label, pt["testbench"], pt["config"], probs))
    return out


def commands(form, gmidtool_dir, prepared):
    """[(label, argv, cwd)] that run gmid_char.py on each prepared config (status rule: exit code 0)."""
    d = str(gmidtool_dir)
    return [("gmid " + r.label, [sys.executable, "gmid_char.py", r.config], d) for r in prepared]


def explorer_command(form, gmidtool_dir, netlist_path=None):
    """(argv, cwd) that opens the LUT directory in GMIDTool's Qt explorer."""
    if form.lut_dir and os.path.isabs(os.path.expanduser(form.lut_dir)):
        lut = os.path.expanduser(form.lut_dir)
    elif netlist_path:
        lut = form.resolved_lut_dir(netlist_path)
    else:
        raise ValueError("LUT directory is relative; give the netlist path to resolve it")
    return [sys.executable, os.path.join("gui_qt", "gmid_gui_qt.py"), lut], str(gmidtool_dir)
