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
from .netlist import (rewrite_body, tokenize, split_kv, OWNED_OPTION_KEYS, PARAM_KEYWORDS, _SOURCE_WORDS,
                      _E_G_WORDS)
from .setup import atomic_write_text
from .units import parse_eng

__all__ = ["GmidForm", "GmidRun", "DEFAULT_PROBES", "find_gmidtool", "suggest", "used_names", "defined_names",
           "param_names", "selected_runs", "build", "validate", "prepare", "commands", "explorer_command",
           "config_text"]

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


# ======================================================================== names the netlist uses
# expression token: a number (with scale suffix), a name (with a following `(` for a call), any other character
_EXPR_TOK = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?[A-Za-z]*|([A-Za-z_]\w*)(\s*\()?|.", re.S)
_IDENT = re.compile(r"^[A-Za-z_]\w*$")
_NODE_FUNCS = {"v", "vr", "vi", "vm", "vp", "vdb", "vt", "i", "ir", "ii", "im", "ip", "idb", "it",
               "i1", "i2", "i3", "i4", "p"}          # their arguments are nodes or elements, not parameters
_BUILTINS = {"temper", "hertz", "time", "pi"}
_L_PATTERNS = [r"^l$", r"^len", r"^l_", r"^lch"]


def _idents(text):
    """Parameter names in an expression or value text, in order (repeats kept).

    Numbers, called names (functions) and the arguments of v(), i() and the like are left out.
    """
    s, pos, out = str(text or ""), 0, []
    while pos < len(s):
        m = _EXPR_TOK.match(s, pos)
        pos = m.end()
        name = m.group(1)
        if name is None:
            continue
        if m.group(2):
            if name.lower() in _NODE_FUNCS:
                depth = 1
                while pos < len(s) and depth:
                    depth += {"(": 1, ")": -1}.get(s[pos], 0)
                    pos += 1
            continue
        if name.lower() not in _BUILTINS:
            out.append(name)
    return out


def _element_names(inst):
    """Names used by one element: its parameter values and its value text (source keywords, model left out)."""
    out = []
    for _k, v in inst.params:
        out += _idents(v)
    skip = {(inst.model or "").lower()}
    if inst.letter in "vi":
        skip |= _SOURCE_WORDS
    elif inst.letter in "efgh":
        skip |= _E_G_WORDS
    out += [n for n in _idents(inst.value) if n.lower() not in skip]
    return out


def used_names(netlist, sources_only=False):
    """Names the netlist references, in order of first appearance (file, line), case of the first use.

    Looked at: parameter values and value text of the top-level elements and of the elements in
    subcircuit bodies (minus the subcircuit's own parameters), .SUBCKT parameter defaults, and the
    values of every .PARAM statement. Analyses and other control statements are not uses.
    sources_only: the value text of top-level V sources only. Time O(netlist text).
    """
    files = {f: k for k, f in enumerate(netlist.files)}

    def key(file, line):
        return (files.get(file, len(files)), line)

    entries = []                                    # (key, [names])
    for i in netlist.instances:
        if not sources_only or i.letter == "v":
            entries.append((key(i.file, i.line), _element_names(i)))
    if not sources_only:
        defs, stack = [], list(netlist.subckts.values())
        seen = set()
        while stack:                                # every definition, nested ones too
            d = stack.pop(0)
            if id(d) in seen:
                continue
            seen.add(id(d))
            defs.append(d)
            stack.extend(d.nested.values())
        local = {}                                  # lower subckt name -> its own parameter names
        for d in defs:
            local.setdefault(d.name.lower(), set()).update(k.lower() for k, _v in d.params)
        for st in netlist.statements:
            if st.keyword in PARAM_KEYWORDS and st.in_subckt:
                for t in tokenize(st.text)[1:]:
                    kv = split_kv(t)
                    if kv:
                        local.setdefault(st.in_subckt.lower(), set()).add(kv[0].lower())

        def scope(d):
            out = set()
            while d is not None:
                out |= local.get(d.name.lower(), set())
                d = d.parent
            return out

        byname = {d.name.lower(): d for d in reversed(defs)}
        for d in defs:
            outer = scope(d.parent)
            entries.append((key(d.file, d.line), [n for _k, v in d.params for n in _idents(v)
                                                  if n.lower() not in outer]))
            inner = scope(d)
            for i in d.instances:
                entries.append((key(i.file, i.line), [n for n in _element_names(i) if n.lower() not in inner]))
        for st in netlist.statements:
            if st.keyword not in PARAM_KEYWORDS:
                continue
            inner = scope(byname.get(st.in_subckt.lower())) if st.in_subckt else set()
            names = []
            for t in tokenize(st.text)[1:]:
                kv = split_kv(t)
                if kv:
                    names += [n for n in _idents(kv[1]) if n.lower() not in inner]
            entries.append((key(st.file, st.line), names))
    entries.sort(key=lambda e: e[0])
    out = OrderedDict()
    for _k, names in entries:
        for n in names:
            out.setdefault(n.lower(), n)
    return list(out.values())


def _design_vars(setup):
    """Enabled design variables of a setup: OrderedDict lower name -> (name, value text); first wins."""
    out = OrderedDict()
    for p in (setup.params if setup is not None else []):
        k = p.name.strip()
        if p.enabled and k:
            out.setdefault(k.lower(), (k, p.value_text))
    return out


def defined_names(netlist, setup=None):
    """Lower names the testbench copy defines: netlist .PARAMs, design variables, enabled corners' parameters."""
    out = set(netlist.params)
    out |= set(_design_vars(setup))
    for c in (setup.corners if setup is not None else []):
        if c.enabled:
            out |= {k.strip().lower() for k in c.params if k.strip()}
    return out


def param_names(netlist, setup=None):
    """Names for the parameter pickers: netlist .PARAMs, names the netlist uses, enabled design variables."""
    out = OrderedDict()
    for p in netlist.params.values():
        out.setdefault(p.name.lower(), p.name)
    for n in used_names(netlist):
        out.setdefault(n.lower(), n)
    for k, (n, _v) in _design_vars(setup).items():
        out.setdefault(k, n)
    return list(out.values())


# ======================================================================== suggestions
def _um_text(v):
    """Width in the netlist's unit -> um text ('' if not positive). Values < 1e-3 are taken as metres."""
    if v is None or v <= 0:
        return ""
    return "%g" % (v * 1e6 if v < 1e-3 else v)


def _number(text, tables, depth=0):
    """Value of a number or a parameter name, looked up in `tables` (dicts lower name -> value text) in
    order and followed through further names; None when it is an expression or not found."""
    t = (text or "").strip().strip("'\"{}").strip()
    try:
        return parse_eng(t)
    except ValueError:
        pass
    if depth > 8 or not _IDENT.match(t):
        return None
    for tab in tables:
        if t.lower() in tab:
            return _number(tab[t.lower()], tables, depth + 1)
    return None


def _length_names(text):
    """Length parameter name(s) in an l= value: a bare name, else the one name of an expression (or its one
    name that looks like a length); [] when there is none or it is ambiguous."""
    t = (text or "").strip().strip("'\"{}").strip()
    if _IDENT.match(t):
        return [t]
    ids = list(OrderedDict((n.lower(), n) for n in _idents(t)).values())
    if len(ids) == 1:
        return ids
    ls = [n for n in ids if any(re.match(p, n.lower()) for p in _L_PATTERNS)]
    return ls if len(ls) == 1 else []


def suggest(netlist, setup=None):
    """A GmidForm pre-filled from a scanned netlist (and the setup's design variables, when given).

    Parameter names are found by their use in the netlist (l= of the devices, source values) as well
    as by .PARAM definitions; W and nf are resolved through the design variables and the netlist's
    .PARAMs and left empty when they cannot be resolved (validate then asks for them).
    """
    f = GmidForm()
    dvars = _design_vars(setup)
    dvals = OrderedDict((k, v) for k, (_n, v) in dvars.items())
    nvals = OrderedDict((k, p.value) for k, p in netlist.params.items())
    cands = OrderedDict((n.lower(), n) for n in param_names(netlist, setup))
    src = OrderedDict((n.lower(), n) for n in used_names(netlist, sources_only=True))

    def pick(patterns, pools=(src, cands)):
        for pool in pools:                          # a name a voltage source uses wins
            for pat in patterns:
                for k, n in pool.items():
                    if re.match(pat, k):
                        return n
        return ""

    devs = [i for i in netlist.instances if i.letter == "m" or (i.letter == "x" and i.param("l") is not None)]
    lnames = OrderedDict()
    for i in devs:
        for n in _length_names(i.param("l")):
            p = netlist.params.get(n.lower())
            lnames.setdefault(n.lower(), p.name if p is not None else n)
    lpick = pick(_L_PATTERNS, (cands,))
    f.param_L = list(lnames.values()) or ([lpick] if lpick else ["L"])
    f.param_vgs = pick([r"^v?vgs$", r"^vgs", r"^vg$"]) or "vgs"
    f.param_vds = pick([r"^v?vds$", r"^vds", r"^vd$"]) or "vds"
    f.param_vdd = pick([r"^v?vdd$", r"^vdd", r"^vsup", r"^supply"]) or "vdd"
    v = _number(f.param_vdd, (nvals, dvals))          # the netlist definition, else the design variable
    if v is not None and v > 0:
        f.vdd = "%g" % v
        f.vgs = "0 %g 0.001" % v
        f.vds = "0 %g 0.01" % v
    used = set()
    # W and nf as the testbench copy sees them: a design variable replaces the netlist's definition there
    tables = (dvals, nvals)
    for i in devs:
        model = i.model or i.name
        ml = model.lower()
        typ = "pmos" if (ml.startswith("p") or "pmos" in ml or "pch" in ml or "pfet" in ml) else "nmos"
        name = re.sub(r"[^\w]", "_", model)
        if name.lower() in used:
            name = re.sub(r"[^\w]", "_", "%s_%s" % (model, i.name))
        used.add(name.lower())
        nf = i.param("nf")
        nfv = 1.0 if nf is None else _number(nf, tables)
        nf_text = "%d" % nfv if nfv is not None and nfv >= 1 and nfv == int(nfv) else ""
        f.devices.append(OrderedDict([("name", name), ("type", typ), ("instance", i.name),
                                      ("W", _um_text(_number(i.param("w"), tables))), ("nf", nf_text)]))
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
    # gmid_char.py defines the swept names itself: they must be used, a definition is optional
    used = {n.lower() for n in used_names(netlist)}
    defined = defined_names(netlist, setup)
    for n in form.param_L + [form.param_vgs, form.param_vds, form.param_vdd]:
        if not n or not _IDENT.match(n):
            continue
        if n.lower() not in used and n.lower() not in defined:
            p.append("parameter %s does not occur in the netlist (no element, source or .PARAM uses or defines "
                     "it); check the name on the form" % n)
        elif n.lower() not in used:
            p.append("note: parameter %s is defined but no element, source or parameter value in the netlist "
                     "uses it; sweeping it has no effect" % n)
    swept = set(names)
    missing = OrderedDict()
    for d in form.devices:
        inst = netlist.instance(str(d.get("instance", "")).strip().split(".")[0] or "-")
        for n in (_element_names(inst) if inst is not None else []):
            if n.lower() not in swept and n.lower() not in defined:
                missing.setdefault(n.lower(), (n, inst.name))
    for n, iname in missing.values():
        p.append("note: instance %s uses parameter %s, which is defined neither in the netlist nor in the "
                 "design variables; the simulator stops on it" % (iname, n))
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
