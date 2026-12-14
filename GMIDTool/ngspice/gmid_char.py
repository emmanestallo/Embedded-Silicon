#!/usr/bin/env python3
"""
gmid_char.py (ngspice) -- gm/Id LUT characterization from an ngspice testbench netlist.

Usage:  python3 gmid_char.py config.txt

Testbench contract (netlist exported from xschem / your schematic, SPICE syntax):
  NMOS : gate = vgs        drain = vds        source = bulk = 0
  PMOS : gate = vdd-vgs    drain = vdd-vds    source = bulk = vdd
  Both : l = L   (W and nf fixed in the schematic)
Parameter names L / vgs / vds / vdd are set in [netlist] of the config
(param_L may list several names, e.g. separate len_n / len_p; all get the same L).

ngspice cannot sweep a .param in .dc (only sources, resistors and temp), so the script
adds two sweep sources, vgmid_vgs and vgmid_vds, and rewrites every top-level
independent voltage source whose value uses the vgs or vds parameter (directly or
through a .param derived from it) into a 0 V source in series with a B-source:
    vg g 0 {vvdd-vvgs}   ->   vg g gmid_b1 dc 0
                              bgmid_1 gmid_b1 0 v = vvdd-V(gmid_vgs)
The source keeps its name, nodes and branch current. One nested
    dc vgmid_vgs <vgs grid> vgmid_vds <vds grid>
then gives  NMOS: VGS = vgs, VDS = vds      PMOS: VSG = vgs, VSD = vds
Your own .control blocks, analyses, .save/.print lines, .temp, .end and definitions of
the swept parameters are removed; the sweep, saves and output commands are appended.
ngspice writes a binary rawfile, which this script reads back.

Probes are ngspice device parameters, saved as @<device>[<name>]. A device inside a
subcircuit wrapper is named by its hierarchical path, as ngspice spells it
(e.g. instance xm1.msky130_fd_pr__nfet_01v8 -> @m.xm1.msky130_fd_pr__nfet_01v8[gm]).
A probe may be an expression of parameters (+ - * / and parentheses). That is needed
for the gate capacitances: ngspice's op-point cgg/cgs/cgd of BSIM4 and PSP are intrinsic
only, so e.g. CGG = cgg + cgso + cgdo + cgbo (BSIM4) or cgg + cgsol + cgdol (PSP).

LUT axes : L x VGS x VDS (magnitudes), arrays [nL, nVGS, nVDS], values as magnitudes.
Output   : <outdir>/<name>_<corner>_<temp>C.npz  (+ .mat if scipy is present)
The LUTs are the same format as the HSPICE flow, so ../gmid_plot.py, ../gmid_gui.py,
../gmid_check.py and ../gui_qt/ read them unchanged.

Noise (optional [noise] section): one extra ngspice run per device and L. The device's
drain is rewired through a 0 V sense source whose current a CCVS (1 V/A) turns into the
.noise output, so onoise_spectrum is the total short-circuit drain noise current in
A/sqrt(Hz). ngspice has no SWEEP DATA, so a .control loop runs `noise` at every bias
point of the noise grid. The plain result is stored:
  SID      [nL, nVGS, nVDS, nF]  drain noise current PSD in A^2/Hz (thermal + flicker + ...)
  NOISE_F  [nF]                  the analysis frequencies in Hz
SID scales with W like ID does, so SID/ID is ratiometric.
"""
import ast
import math
import os
import re
import shlex
import sys
import configparser
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import numpy as np

TYPES = ("nmos", "pmos")
# dot statements removed from the user's netlist (.control ... .endc is dropped as a block)
DROP = re.compile(r"^\s*\.(end|dc|tran|ac|op|noise|temp|meas|measure|probe|print|plot|save|"
                  r"four|sens|tf|pz|disto|sp|alter|width)\b", re.IGNORECASE)
# .options keys that would change temperature or the output; the script sets its own
OPTION_KEYS = re.compile(r"\b(temp|savecurrents)\b(\s*=\s*\S+)?", re.IGNORECASE)
# keywords that can follow the nodes of an independent source instead of a DC value
SRC_KEYS = {"dc", "ac", "pulse", "sin", "exp", "pwl", "sffm", "am", "trnoise", "trrandom",
            "distof1", "distof2", "portnum", "z0", "external"}

SWEEP_SRC = {"vgs": "vgmid_vgs", "vds": "vgmid_vds"}
SWEEP_NODE = {"vgs": "gmid_vgs", "vds": "gmid_vds"}


# ============================================================ probe expressions
_OPS = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide}


def probe_params(expr):
    """Device parameter names used by a [probes] entry: 'gm' -> ['gm'];
    'cgg + cgso + cgdo' -> ['cgg', 'cgso', 'cgdo']. Only + - * /, parentheses and
    numbers are allowed besides the names."""
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError:
        raise ValueError(f"[probes]: cannot read '{expr}'")
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.append(node.id.lower())
        elif not isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant,
                                   ast.Load, ast.USub, ast.UAdd, *_OPS)):
            raise ValueError(f"[probes]: only parameter names, numbers, + - * / and "
                             f"parentheses are allowed: '{expr}'")
    return list(dict.fromkeys(names))


def probe_eval(expr, cols):
    """Evaluate a [probes] entry; cols = {parameter name: array}."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Name):
            return cols[n.id.lower()]
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.UnaryOp):
            return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
        with np.errstate(divide="ignore", invalid="ignore"):
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
    return ev(ast.parse(expr.strip(), mode="eval"))


# ============================================================ config
def _floats(text):
    return [float(x) for x in text.split()]


def load_config(path):
    """Plain-text INI-style config: [section] headers, key = value, '#' comments."""
    cp = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    cp.optionxform = str                                # keep key case
    if not cp.read(path):
        raise FileNotFoundError(path)
    for sec in ("simulator", "netlist", "sweep", "probes"):
        if not cp.has_section(sec):
            raise KeyError(f"config is missing section [{sec}]")

    sim, net, sw = cp["simulator"], cp["netlist"], cp["sweep"]
    proc = cp["process"] if cp.has_section("process") else {}
    cfg = {
        "simulator": {"command": sim.get("command", "ngspice"),
                      "n_jobs":  sim.getint("n_jobs", 1),
                      # OpenMP threads per ngspice run (ngspice's spinit default is 8);
                      # for a one-transistor testbench they only add overhead
                      "threads": sim.getint("threads", 1),
                      "workdir": sim.get("workdir", "gmid_runs"),
                      "outdir":  sim.get("outdir", "luts"),
                      # relative to where you run the script (ngspice runs in workdir)
                      "spiceinit_dir": _dir_arg(sim.get("spiceinit_dir", "")),
                      # extra environment for the runs, e.g. PDK=ihp-sg13g2 (used by IHP's .spiceinit)
                      "env": dict(kv.split("=", 1) for kv in sim.get("env", "").split()
                                  if "=" in kv)},
        "netlist":   {"file": str(Path(os.path.expandvars(net.get("file", "netlist.spice")))
                                  .expanduser().resolve()),
                      "L":   net.get("param_L", "L").split(),   # one or more names
                      "vgs": net.get("param_vgs", "vgs"),
                      "vds": net.get("param_vds", "vds"),
                      "vdd": net.get("param_vdd", "vdd"),
                      # suffix written after the L value: 'u' -> 0.15u (real units);
                      # empty -> 0.15, for models that take um (e.g. .option scale=1e-6)
                      "L_unit": net.get("L_unit", "u").strip()},
        "process":   {"lib":    os.path.expandvars(proc.get("lib", "").strip()),
                      "corner": proc.get("corner", "tt"),
                      "temp":   float(proc.get("temp", 27))},
        "sweep":     {"L": sorted(set(_floats(sw["L"]))),        # ascending, for lookup
                      "vgs": _floats(sw["vgs"]),
                      "vds": _floats(sw["vds"])},
        "vdd":       None,
        "probes":    dict(cp["probes"]),
    }
    for k in ("vgs", "vds"):
        if len(cfg["sweep"][k]) != 3:
            raise ValueError(f"[sweep] {k} needs: start stop step")
    missing = [k for k in ("ID", "GM", "GDS") if k not in cfg["probes"]]
    if missing:
        raise KeyError(f"[probes] must define {missing} (needed for gm/Id, ro, sizing)")
    for expr in cfg["probes"].values():
        probe_params(expr)                              # syntax check
    cfg["vdd"] = sw.getfloat("vdd", max(cfg["sweep"]["vgs"][1], cfg["sweep"]["vds"][1]))

    devices = []
    for sec in cp.sections():
        if not sec.startswith("device "):
            continue
        d = cp[sec]
        t = d.get("type", "").lower()
        if t not in TYPES:
            raise ValueError(f"[{sec}]: type must be nmos or pmos")
        devices.append({"name": sec.split(None, 1)[1].strip(), "type": t,
                        "instance": d["instance"],
                        "W": d.getfloat("W"), "nf": d.getint("nf", 1)})
    if not devices:
        raise ValueError("no [device <name>] sections in config")
    cfg["devices"] = devices

    cfg["noise"] = None
    if cp.has_section("noise"):
        nz = cp["noise"]
        noise = {"fmin": nz.getfloat("fmin", 1.0), "fmax": nz.getfloat("fmax", 1e9),
                 "points": nz.getint("points", 1),
                 "vgs_step": nz.getfloat("vgs_step", 0.01),
                 "vds_step": nz.getfloat("vds_step", cfg["sweep"]["vds"][2])}
        dec = math.log10(noise["fmax"] / noise["fmin"]) if noise["fmin"] > 0 else 0
        if dec < 1 or abs(dec - round(dec)) > 1e-6 or noise["points"] < 1:
            raise ValueError("[noise] fmax/fmin must be a whole number of decades, points >= 1")
        cfg["noise"] = noise
    return cfg


def grid(start, stop, step):
    """Same points ngspice generates for start/stop/step (checked against the rawfile)."""
    n = int(round((stop - start) / step)) + 1
    return np.linspace(start, stop, n)


def lut_name(cfg, dev):
    p = cfg["process"]
    return re.sub(r"\W", "_", f"{dev['name']}_{p['corner']}_{p['temp']:g}C")


def _num(x):
    return f"{x:.12g}"


# ============================================================ device names
def _path(inst):
    """Config instance -> (top-level element, ngspice device path).
    'm1' -> ('m1', 'm1');  'xm1.msky130_fd_pr__nfet_01v8' -> ('xm1', 'm.xm1.msky130_fd_pr__nfet_01v8');
    an already-prefixed 'm.xm1.m...' is kept."""
    parts = inst.lower().split(".")
    if len(parts) == 1:
        return parts[0], parts[0]
    if len(parts[0]) == 1 and len(parts) > 2:              # ngspice spelling: letter first
        return parts[1], ".".join(parts)
    return parts[0], parts[-1][0] + "." + ".".join(parts)


def dev_vector(inst, param):
    return f"@{_path(inst)[1]}[{param.lower()}]"


# ============================================================ netlist
def _logical_lines(text):
    """Join SPICE '+' continuation lines. As in ngspice, comment ('*') and blank lines in
    between do not end a statement: a '+' line continues the last statement."""
    out, last = [], None
    for line in text.splitlines():
        s = line.lstrip()
        if s.startswith("+") and last is not None:
            out[last] += " " + s[1:]
        else:
            out.append(line)
            if s and not s.startswith("*"):
                last = len(out) - 1
    return out


def _code(line):
    """The line without comments: '*' lines, and inline ';' or ' $ '."""
    if line.lstrip().startswith("*"):
        return ""
    return re.split(r";|\s\$(?=\s|$)", line, maxsplit=1)[0]


_IDENT = re.compile(r"(?<![\w.@$])[A-Za-z_]\w*(?![\w(])")
_PARAM = re.compile(r"([A-Za-z_]\w*)\s*=\s*('[^']*'|\"[^\"]*\"|\{[^{}]*\}|\S+)")
_SRC_TOK = re.compile(r"\{[^{}]*\}|'[^']*'|\"[^\"]*\"|\w+\s*\([^()]*\)"
                      r"|[^\s=]+(?:\s*=\s*(?:\{[^{}]*\}|'[^']*'|\"[^\"]*\"|\S+))?")


def _unwrap(expr):
    expr = expr.strip()
    if len(expr) > 1 and expr[0] + expr[-1] in ("{}", "''", '""'):
        return expr[1:-1].strip()
    return expr


def _derived(lines, swept):
    """{param: expression} of top-level .params whose value depends on a swept name,
    directly or through other such .params."""
    defs, depth = {}, 0
    for line in lines:
        code = _code(line)
        if re.match(r"^\s*\.subckt\b", code, re.IGNORECASE):
            depth += 1
        elif re.match(r"^\s*\.ends\b", code, re.IGNORECASE):
            depth -= 1
        elif depth == 0 and re.match(r"^\s*\.param\b", code, re.IGNORECASE):
            for name, val in _PARAM.findall(code[code.lower().index(".param") + 6:]):
                defs[name.lower()] = _unwrap(val)
    dep = {}
    grew = True
    while grew:
        grew = False
        for name, expr in defs.items():
            if name in dep or name in swept:
                continue
            used = {w.lower() for w in _IDENT.findall(expr)}
            if used & (set(swept) | set(dep)):
                dep[name] = expr
                grew = True
    return dep


def _expand(expr, swept, dep, depth=0):
    """Swept names -> V(sweep node); derived .params -> (their expression), recursively."""
    if depth > 20:
        raise ValueError(f"circular .param definitions around '{expr}'")

    def rep(m):
        w = m.group(0).lower()
        if w in swept:
            return swept[w]
        if w in dep:
            return "(" + _expand(dep[w], swept, dep, depth + 1) + ")"
        return m.group(0)
    return _IDENT.sub(rep, expr)


def _rewrite_source(code, k, swept, dep):
    """A top-level V source whose DC value uses a swept name -> [V line, B line], else None."""
    m = re.match(r"^\s*(v\S*)\s+(\S+)\s+(\S+)\s*(.*)$", code, re.IGNORECASE)
    if not m:
        return None
    name, npos, nneg, rest = m.groups()
    toks = _SRC_TOK.findall(rest)
    if toks and re.match(r"(?i)^dc\s*=", toks[0]):              # dc=<value>
        value, others = toks[0].split("=", 1)[1], toks[1:]
    elif toks and toks[0].lower() == "dc" and len(toks) > 1:
        value, others = toks[1], toks[2:]
    elif toks and toks[0].lower().split("(")[0].strip() not in SRC_KEYS:
        value, others = toks[0], toks[1:]
    else:
        return None
    expr = _unwrap(value)
    if not ({w.lower() for w in _IDENT.findall(expr)} & (set(swept) | set(dep))):
        return None
    node = f"gmid_b{k}"
    return [" ".join([name, npos, node, "dc 0", *others]),
            f"bgmid_{k} {node} {nneg} v = {_expand(expr, swept, dep)}"]


def _dir_arg(value):
    """A folder from the config: environment variables and ~ expanded, a relative path made
    absolute from the current directory. Left as written if a variable stays unset."""
    p = os.path.expanduser(os.path.expandvars(value.strip()))
    return str(Path(p).resolve()) if p and "$" not in p else p


def _abs_include(code, line, netdir):
    """Make a relative .include/.lib path absolute (relative to the netlist's folder),
    since ngspice runs in workdir."""
    m = re.match(r"^(\s*\.(?:inc\w*|lib)\s+)(['\"]?)([^'\"\s]+)(['\"]?)(.*)$", code, re.IGNORECASE)
    if not m or os.path.isabs(os.path.expandvars(m.group(3))) or "$" in m.group(3):
        return line
    p = netdir / m.group(3)
    if not p.exists():
        return line
    return f"{m.group(1)}{m.group(2)}{p}{m.group(4)}{m.group(5)}"


SENSE_NODE = "gmid_dsense"      # new drain node of the device under noise test


def netlist_body(cfg, sense=None):
    """The user's testbench with its own control blocks, analyses and swept .params removed,
    and the vgs/vds-driven sources rewritten onto the sweep nodes.
    sense: a device dict -> its drain is moved to SENSE_NODE through a 0 V source
    (vgmid_sense) and a CCVS gives v(gmid_nout) = drain current (1 V/A), for .noise."""
    n = cfg["netlist"]
    names = n["L"] + [n["vgs"], n["vds"], n["vdd"]]
    kill = re.compile(r"(?<![\w.])(" + "|".join(map(re.escape, names))
                      + r")\s*=\s*('[^']*'|\"[^\"]*\"|\{[^{}]*\}|\S+)", re.IGNORECASE)
    swept = {n["vgs"].lower(): f"V({SWEEP_NODE['vgs']})",
             n["vds"].lower(): f"V({SWEEP_NODE['vds']})"}
    path = Path(n["file"])
    lines = _logical_lines(path.read_text(errors="ignore"))
    dep = _derived(lines, swept)
    # A hierarchical instance (xm1.m...) is rewired at its top-level element (xm1);
    # its first node must be the drain, as for MOSFETs and the usual PDK wrappers.
    top = _path(sense["instance"])[0] if sense else None
    depth, found, control, k = 0, False, False, 0

    body = []
    for i, line in enumerate(lines):
        if i == 0:                                     # SPICE: line 1 is the title
            body.append("* title: " + line)
            continue
        code = _code(line)
        if control:
            control = not re.match(r"^\s*\.endc\b", code, re.IGNORECASE)
            continue
        if re.match(r"^\s*\.end\s*$", code, re.IGNORECASE):    # ngspice ignores the rest
            break
        if re.match(r"^\s*\.control\b", code, re.IGNORECASE):
            control = True
            continue
        if DROP.match(code):
            continue
        if re.match(r"^\s*\.param\b", code, re.IGNORECASE):
            code = kill.sub("", code)
            if "=" not in code:                        # no assignment left on the line
                continue
            line = code
        elif re.match(r"^\s*\.options?\b", code, re.IGNORECASE):
            code = OPTION_KEYS.sub("", code)
            if not code.split()[1:]:
                continue
            line = code
        elif re.match(r"^\s*\.(inc\w*|lib)\b", code, re.IGNORECASE):
            line = _abs_include(code, line, path.parent)
        elif re.match(r"^\s*\.subckt\b", code, re.IGNORECASE):
            depth += 1
        elif re.match(r"^\s*\.ends\b", code, re.IGNORECASE):
            depth -= 1
        elif depth == 0 and code.strip()[:1].lower() == "v":
            new = _rewrite_source(code, k + 1, swept, dep)
            if new:
                k += 1
                body += new
                continue
        if top and depth == 0 and code.split() and code.split()[0].lower() == top:
            tok = code.split()
            drain, tok[1] = tok[1], SENSE_NODE
            body += [f"vgmid_sense {drain} {SENSE_NODE} dc 0 ac 1",
                     "hgmid_sense gmid_nout 0 vgmid_sense 1"]
            line, found = " ".join(tok), True
        body.append(line)
    if top and not found:
        raise ValueError(f"noise: instance '{top}' not found at the top level of {n['file']}")
    return body


def check_netlist(cfg):
    """Warn about sweeps that would not move anything, and swept names left in lines
    that are not independent voltage sources (ngspice cannot sweep those)."""
    n = cfg["netlist"]
    body = netlist_body(cfg)
    text = "\n".join(_code(x) for x in body)
    used = lambda name: re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w])", text, re.IGNORECASE)
    for role in ("vgs", "vds"):
        if f"V({SWEEP_NODE[role]})" not in text:
            print(f"WARNING: no voltage source uses [netlist] param_{role} = {n[role]}; "
                  f"the sweep will not move any node.")
    swept = {n["vgs"].lower(): None, n["vds"].lower(): None}
    dep = _derived(_logical_lines(Path(n["file"]).read_text(errors="ignore")), swept)
    watch = list(swept) + list(dep)                    # swept names and .params derived from them
    for line in body:
        code = _code(line)
        if not code.strip() or code.lstrip().lower().startswith((".param", "bgmid_", "*")):
            continue
        hit = [s for s in watch if re.search(r"(?<![\w.])" + re.escape(s) + r"(?![\w])", code,
                                             re.IGNORECASE)]
        if hit:
            print(f"WARNING: '{code.strip()[:80]}' uses {hit}, but only top-level independent "
                  f"voltage sources are swept; this line sees them at vgs = vds = 0.")
    if not used(n["vdd"]):
        print(f"WARNING: [netlist] param_vdd = {n['vdd']} is not used in the netlist, so "
              f"[sweep] vdd = {cfg['vdd']:g} has no effect. If the PMOS supply is hard-coded "
              f"in the testbench, it must equal [sweep] vdd (or use {n['vdd']} in the schematic).")
    for name in n["L"]:
        if not used(name):
            print(f"WARNING: [netlist] param_L name '{name}' is not used in the netlist.")
    for dev in cfg["devices"]:
        top = _path(dev["instance"])[0]
        if not re.search(r"(?mi)^\s*" + re.escape(top) + r"\s", text):
            print(f"WARNING: instance '{top}' of [device {dev['name']}] is not an element "
                  f"of the netlist's top level.")


def header(cfg, L, what):
    return [f"* gmid_char.py (ngspice): {Path(cfg['netlist']['file']).name}  L={L:g}um  {what}"]


def setup_lines(cfg, L):
    """Fixed parameters (swept ones at 0), temperature, library and the sweep sources.
    They go first, so the parameters are defined before any instance uses them."""
    n, p = cfg["netlist"], cfg["process"]
    return [
        "* ---------------- set by gmid_char.py ----------------",
        ".param " + " ".join(f"{x}={L:g}{n['L_unit']}" for x in n["L"])
        + f" {n['vgs']}=0 {n['vds']}=0 {n['vdd']}={_num(cfg['vdd'])}",
        f".temp {p['temp']:g}",
        *([f".lib {p['lib']} {p['corner']}"] if p["lib"] else []),
        f"{SWEEP_SRC['vgs']} {SWEEP_NODE['vgs']} 0 dc 0",
        f"{SWEEP_SRC['vds']} {SWEEP_NODE['vds']} 0 dc 0",
        "* ---------------- testbench ----------------",
    ]


def used_params(cfg):
    """Every device parameter the [probes] entries need, in order."""
    return list(dict.fromkeys(q for e in cfg["probes"].values() for q in probe_params(e)))


def prepare_netlist(cfg, L, tag):
    s = cfg["sweep"]
    (g0, g1, gs), (d0, d1, ds) = s["vgs"], s["vds"]
    saves = [f"save v({SWEEP_NODE['vgs']}) v({SWEEP_NODE['vds']})"]
    saves += ["save " + " ".join(dev_vector(d["instance"], q) for q in used_params(cfg))
              for d in cfg["devices"]]
    tail = ["", "* ---------------- appended by gmid_char.py ----------------",
            ".control",
            f"set num_threads={cfg['simulator']['threads']}",
            "set filetype=binary",
            *saves,
            f"dc {SWEEP_SRC['vgs']} {_num(g0)} {_num(g1)} {_num(gs)} "
            f"{SWEEP_SRC['vds']} {_num(d0)} {_num(d1)} {_num(ds)}",
            f"write {tag}.raw",
            "quit",
            ".endc",
            ".end"]
    return "\n".join(header(cfg, L, "dc") + setup_lines(cfg, L) + netlist_body(cfg) + tail) + "\n"


# ============================================================ noise
BOLTZMANN = 1.380649e-23


def noise_grid(cfg):
    """Bias points of the noise runs: [sweep] ranges with the [noise] steps."""
    s, nz = cfg["sweep"], cfg["noise"]
    return (grid(s["vgs"][0], s["vgs"][1], nz["vgs_step"]),
            grid(s["vds"][0], s["vds"][1], nz["vds_step"]))


def noise_freqs(cfg):
    nz = cfg["noise"]
    n = round(math.log10(nz["fmax"] / nz["fmin"])) * nz["points"]
    return nz["fmin"] * 10.0 ** (np.arange(n + 1) / nz["points"])     # same points as dec


def prepare_noise_netlist(cfg, L, dev, tag):
    nz = cfg["noise"]
    vgs, vds = noise_grid(cfg)
    tail = ["", f"* ---------------- appended by gmid_char.py (noise of {dev['name']}) "
                f"----------------",
            ".control",
            f"set num_threads={cfg['simulator']['threads']}",
            "set wr_singlescale",
            "set appendwrite",
            "foreach gmid_vd " + " ".join(f"{v:.6g}" for v in vds),
            f"  alter {SWEEP_SRC['vds']} dc = $gmid_vd",
            "  foreach gmid_vg " + " ".join(f"{v:.6g}" for v in vgs),
            f"    alter {SWEEP_SRC['vgs']} dc = $gmid_vg",
            f"    noise v(gmid_nout) vgmid_sense dec {nz['points']} {nz['fmin']:g} {nz['fmax']:g}",
            "    setplot noise1",
            f"    wrdata {tag}.noise onoise_spectrum",
            "    destroy all",
            "  end",
            "end",
            "quit",
            ".endc",
            ".end"]
    return "\n".join(header(cfg, L, f"noise {dev['name']}") + setup_lines(cfg, L)
                     + netlist_body(cfg, sense=dev) + tail) + "\n"


def regrid(A, g0, d0, g1, d1, log=True):
    """Resample A[..., VGS, VDS] from the (g0, d0) grid to (g1, d1); log for PSDs."""
    if len(g0) == len(g1) and len(d0) == len(d1) and np.allclose(g0, g1) and np.allclose(d0, d1):
        return A

    def along(y, x0, x1):
        lin = np.interp(x1, x0, y)
        if not log:
            return lin
        # log-linear between two clearly positive points; linear next to a (near) zero,
        # e.g. flicker at VDS = 0, so the log does not dive between grid points
        pos = np.interp(x1, x0, (y > 1e-6 * y.max()).astype(float)) > 1 - 1e-9
        lg = 10.0 ** np.interp(x1, x0, np.log10(np.maximum(y, 1e-300)))
        return np.where(pos, lg, lin)

    B = np.apply_along_axis(along, -2, np.asarray(A, float), g0, g1)
    return np.apply_along_axis(along, -1, B, d0, d1)


# ============================================================ ngspice output
def read_raw(path):
    """Parse an ngspice rawfile with one real plot (binary or ASCII). Returns (names, data):
    names lower-cased with an i(...)/v(...) wrapper of device parameters removed (ngspice
    writes @m1[id] as i(@m1[id])), data [nPoints, nVars]."""
    buf = Path(path).read_bytes()
    kb, ka = buf.find(b"\nBinary:\n"), buf.find(b"\nValues:\n")
    if kb < 0 and ka < 0:
        raise ValueError(f"{path}: no 'Binary:' or 'Values:' section; not an ngspice rawfile")
    binary = kb >= 0 and (ka < 0 or kb < ka)
    k = kb if binary else ka
    head = buf[:k].decode(errors="ignore")
    if re.search(r"^Flags:.*complex", head, re.IGNORECASE | re.MULTILINE):
        raise ValueError(f"{path}: complex data; expected a real (DC) plot")
    nvar = int(re.search(r"No\. Variables:\s*(\d+)", head).group(1))
    npts = int(re.search(r"No\. Points:\s*(\d+)", head).group(1))
    var = head.split("\nVariables:", 1)[1]
    names = re.findall(r"^\s*\d+\s+(\S+)", var, re.MULTILINE)[:nvar]
    if binary:                                         # float64, point after point
        start = k + len(b"\nBinary:\n")
        if len(buf) - start < 8 * npts * nvar:
            raise ValueError(f"{path}: truncated binary data")
        data = np.frombuffer(buf, "<f8", npts * nvar, start).reshape(npts, nvar)
    else:                                              # each point: index, then the values
        values = buf[k + len(b"\nValues:\n"):].decode(errors="ignore").split("\nTitle:", 1)[0]
        tok = np.array(values.split(), float)
        if tok.size != npts * (nvar + 1):
            raise ValueError(f"{path}: {tok.size} numbers, expected {npts} points x {nvar + 1}")
        data = tok.reshape(npts, nvar + 1)[:, 1:]
    clean = []
    for nm in names:
        nm = nm.lower()
        m = re.match(r"^[iv]\((@.*)\)$", nm)
        clean.append(m.group(1) if m else nm)
    return clean, data


def pick(path, names, data, wanted):
    """Columns `wanted` (lower-case vector names) from a rawfile."""
    idx = []
    for w in wanted:
        if w.lower() not in names:
            raise ValueError(f"{path}: no vector '{w}'. Vectors in the file: {names[:40]}\n"
                             f"Check [device] instance (the ngspice device path) and the "
                             f"[probes] names; 'show' after an 'op' in ngspice lists them.")
        idx.append(names.index(w.lower()))
    return data[:, idx]


# ============================================================ run
def run_ngspice(cfg, tag, text, result):
    """Write <tag>.cir into workdir, run ngspice in batch mode, return the result path."""
    wd = Path(cfg["simulator"]["workdir"])
    cir, log, out = wd / f"{tag}.cir", wd / f"{tag}.log", wd / result
    cir.write_text(text)
    for old in (out, log):                             # never read results of a previous run
        if old.exists():
            old.unlink()
    env = {**os.environ, **cfg["simulator"]["env"]}
    if cfg["simulator"]["spiceinit_dir"]:
        env["SPICE_USERINIT_DIR"] = cfg["simulator"]["spiceinit_dir"]
    cmd = shlex.split(cfg["simulator"]["command"]) + ["-b", "-o", log.name, cir.name]
    r = subprocess.run(cmd, cwd=str(wd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    if r.returncode != 0 or not out.exists():
        txt = (log.read_text(errors="ignore") if log.exists() else "") + r.stdout.decode(errors="ignore")
        errs = [x for x in txt.splitlines() if re.search(r"error|fatal|not found|unknown", x, re.I)]
        raise RuntimeError(f"ngspice failed for {tag} (exit {r.returncode}); check {log}\n"
                           + "\n".join((errs or txt.strip().splitlines())[-15:]))
    return out


def run_one(cfg, L):
    p = cfg["process"]
    tag = re.sub(r"\W", "_", f"tb_{p['corner']}_{p['temp']:g}C_L{L:g}".replace(".", "p"))
    raw = run_ngspice(cfg, tag, prepare_netlist(cfg, L, tag), f"{tag}.raw")

    vgs, vds = grid(*cfg["sweep"]["vgs"]), grid(*cfg["sweep"]["vds"])
    names, data = read_raw(raw)
    if data.shape[0] != len(vgs) * len(vds):
        raise RuntimeError(f"{raw}: {data.shape[0]} points, expected {len(vgs)} x {len(vds)}")
    g, d = pick(raw, names, data, [f"v({SWEEP_NODE['vgs']})", f"v({SWEEP_NODE['vds']})"]).T
    if not (np.allclose(g, np.tile(vgs, len(vds)), atol=1e-9)
            and np.allclose(d, np.repeat(vds, len(vgs)), atol=1e-9)):
        raise RuntimeError(f"{raw}: sweep points do not match the vgs (inner) x vds (outer) grid")
    params = used_params(cfg)
    out = []
    for dev in cfg["devices"]:
        col = pick(raw, names, data, [dev_vector(dev["instance"], q) for q in params])
        cols = dict(zip(params, col.T))
        out += [probe_eval(e, cols) for e in cfg["probes"].values()]
    tab = np.stack(out, axis=-1)                      # [nVDS*nVGS, nDev*nProbes], VGS fastest
    print(f"  done  {tag}")
    return tab.reshape(len(vds), len(vgs), -1).transpose(1, 0, 2)    # [nVGS, nVDS, ...]


def run_noise(cfg, L, dev):
    """Drain noise current PSD of one device at one L: [nVGS_noise, nVDS_noise, nFreq], A^2/Hz."""
    p = cfg["process"]
    tag = re.sub(r"\W", "_", f"tbn_{dev['name']}_{p['corner']}_{p['temp']:g}C_L{L:g}".replace(".", "p"))
    out = run_ngspice(cfg, tag, prepare_noise_netlist(cfg, L, dev, tag), f"{tag}.noise")

    vgs, vds = noise_grid(cfg)
    f = noise_freqs(cfg)
    tab = np.loadtxt(out, ndmin=2)
    n = len(vgs) * len(vds)
    if tab.shape != (n * len(f), 2):
        raise RuntimeError(f"{out}: {tab.shape[0]} rows, expected {n} bias points x {len(f)} "
                           f"frequencies; check {Path(cfg['simulator']['workdir']) / (tag + '.log')}")
    tab = tab.reshape(n, len(f), 2)
    if not np.allclose(tab[..., 0], f[None, :], rtol=1e-6):
        raise RuntimeError(f"{tag}: frequency column does not match {f}")
    # onoise_spectrum is in V/sqrt(Hz); through the 1 V/A CCVS that is the drain current in A/sqrt(Hz)
    S = tab[..., 1] ** 2                              # [nRows, nF], rows have VGS fastest
    print(f"  done  {tag}")
    return S.reshape(len(vds), len(vgs), len(f)).transpose(1, 0, 2)


def noise_luts(cfg, results):
    """results[(device name, L)] -> PSD [nVGS_noise, nVDS_noise, nF]. Returns, per device,
    SID [nL, nVGS, nVDS, nF] on the main grid and NOISE_F."""
    s = cfg["sweep"]
    g0, d0 = noise_grid(cfg)
    g1, d1 = grid(*s["vgs"]), grid(*s["vds"])
    out = {}
    for dev in cfg["devices"]:
        S = np.stack([results[(dev["name"], L)] for L in s["L"]])   # [nL, nG, nD, nF]
        S = np.moveaxis(regrid(np.moveaxis(S, -1, 0), g0, d0, g1, d1), 0, -1)
        out[dev["name"]] = {"SID": S, "NOISE_F": noise_freqs(cfg)}
    return out


def noise_check(lut):
    """One line to sanity-check units: at the top frequency the drain noise is normally
    near its white level, which is of the order of 4kT*gm."""
    T = float(lut["TEMP"]) + 273.15
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = lut["SID"][..., -1] / (4 * BOLTZMANN * T * lut["GM"])
        gmid = lut["GM"] / lut["ID"]
    sat = np.broadcast_to(lut["VDS"][None, None, :] >= 0.5 * lut["VDS"][-1], ratio.shape)
    sel = np.isfinite(ratio) & (gmid > 5) & (gmid < 20) & sat
    if sel.any():
        print(f"    noise check: SID({lut['NOISE_F'][-1]:g} Hz) / (4kT gm) median "
              f"{np.median(ratio[sel]):.2f} (normally ~0.5-3; orders of magnitude off "
              f"means the onoise units need a look)")


# ============================================================ characterization
def main(cfg_path):
    cfg = load_config(cfg_path)
    Path(cfg["simulator"]["workdir"]).mkdir(parents=True, exist_ok=True)
    s, p = cfg["sweep"], cfg["process"]
    print(f"netlist {cfg['netlist']['file']}: {len(s['L'])} L points, "
          f"devices: {', '.join(d['name'] for d in cfg['devices'])}")
    check_netlist(cfg)

    with ThreadPoolExecutor(cfg["simulator"]["n_jobs"]) as ex:
        tabs = list(ex.map(lambda L: run_one(cfg, L), s["L"]))
    data = np.abs(np.stack(tabs))                    # [nL, nVGS, nVDS, nDev*nProbes]

    noise = {}
    if cfg["noise"]:
        vg, vd = noise_grid(cfg)
        print(f"noise: {len(vg)} x {len(vd)} bias points, {len(noise_freqs(cfg))} frequencies, "
              f"one run per device and L")
        jobs = [(dev, L) for dev in cfg["devices"] for L in s["L"]]
        with ThreadPoolExecutor(cfg["simulator"]["n_jobs"]) as ex:
            psd = list(ex.map(lambda j: run_noise(cfg, j[1], j[0]), jobs))
        noise = noise_luts(cfg, {(d["name"], L): x for (d, L), x in zip(jobs, psd)})

    nq = len(cfg["probes"])
    out = Path(cfg["simulator"]["outdir"])
    out.mkdir(parents=True, exist_ok=True)
    for i, dev in enumerate(cfg["devices"]):
        cols = data[..., i * nq:(i + 1) * nq]
        lut = {q: cols[..., j] for j, q in enumerate(cfg["probes"])}
        lut.update(
            L=np.array(s["L"], float), VGS=grid(*s["vgs"]), VDS=grid(*s["vds"]),
            W=np.float64(dev["W"]), NF=np.int64(dev["nf"]),
            TYPE=np.str_(dev["type"]), MODEL=np.str_(dev["name"]),
            INSTANCE=np.str_(dev["instance"]),
            CORNER=np.str_(p["corner"]), TEMP=np.float64(p["temp"]),
        )
        if dev["name"] in noise:
            lut.update(noise[dev["name"]])
            noise_check(lut)
        name = lut_name(cfg, dev)
        np.savez_compressed(out / f"{name}.npz", **lut)
        try:
            from scipy.io import savemat
            savemat(str(out / f"{name}.mat"), {name: lut})
        except ImportError:
            pass
        print(f"[{name}] saved {out / (name + '.npz')}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 gmid_char.py <config.txt>")
    main(sys.argv[1])
