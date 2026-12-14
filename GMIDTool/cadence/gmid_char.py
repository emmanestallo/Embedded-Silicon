#!/usr/bin/env python3
"""
gmid_char.py (Cadence / Spectre) -- gm/Id LUT characterization from a Spectre testbench.

Usage:  python3 gmid_char.py config.txt

Testbench contract (netlist exported from ADE / your schematic, Spectre syntax):
  NMOS : gate = vgs        drain = vds        source = bulk = 0
  PMOS : gate = vdd-vgs    drain = vdd-vds    source = bulk = vdd
  Both : l = L   (W and nf fixed in the schematic)
Parameter names L / vgs / vds / vdd are set in [netlist] of the config
(param_L may list several names, e.g. separate len_n / len_p; all get the same L).

vdd is held fixed ([sweep] vdd). For every VDS point the script adds an `alter` of the
vds parameter followed by a `dc param=<vgs>` sweep, which gives
  NMOS: VGS = vgs, VDS = vds      PMOS: VSG = vgs, VSD = vds
Your own analyses, save statements and definitions of the swept parameters are removed;
the sweeps, saves and output options are appended. Spectre writes PSF ASCII
(-format psfascii), one file per analysis, which this script reads back.

LUT axes : L x VGS x VDS (magnitudes), arrays [nL, nVGS, nVDS], values as magnitudes.
Output   : <outdir>/<name>_<corner>_<temp>C.npz  (+ .mat if scipy is present)
The LUTs are the same format as the HSPICE flow, so ../gmid_plot.py, ../gmid_gui.py,
../gmid_check.py and ../gui_qt/ read them unchanged.

Noise (optional [noise] section): one extra Spectre run per device and L. The device's
drain is rewired through a 0 V sense source whose current a CCVS (1 V/A) turns into the
noise output node, so the noise analysis output `out` is the total short-circuit drain
noise current in A/sqrt(Hz). For each noise VDS point and each frequency, one noise
analysis sweeps vgs. The plain result is stored:
  SID      [nL, nVGS, nVDS, nF]  drain noise current PSD in A^2/Hz (thermal + flicker + ...)
  NOISE_F  [nF]                  the analysis frequencies in Hz
SID scales with W like ID does, so SID/ID is ratiometric.
"""
import math
import re
import shlex
import shutil
import sys
import configparser
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import numpy as np

TYPES = ("nmos", "pmos")

# Spectre statements removed from the user's netlist: "<name> [(nodes)] <type> ...".
# Analyses, plus control statements that change the circuit or the outputs.
ANALYSES = {
    "dc", "ac", "tran", "noise", "xf", "sp", "pz", "stb", "sens", "dcmatch", "acmatch",
    "pss", "pac", "pnoise", "pxf", "psp", "pstb", "pdisto",
    "qpss", "qpac", "qpnoise", "qpxf", "qpsp", "hb", "hbac", "hbnoise", "hbxf", "hbsp", "hbstb",
    "envlp", "info", "sweep", "montecarlo", "alter", "altergroup", "set", "shell",
    "check", "checklimit", "reliability", "loadpull",
}
# SPICE-language sections (simulator lang=spice) use dot statements instead.
DROP_SPICE = re.compile(r"^\s*\.(end|dc|tran|ac|op|noise|temp|meas|measure|probe|print|alter|save)\b",
                        re.IGNORECASE)
# simulator options that would change temperature or the output; the script sets its own
OPTION_KEYS = re.compile(r"\b(temp|rawfmt|rawfile|save|nestlvl)\s*=\s*(\"[^\"]*\"|\S+)",
                         re.IGNORECASE)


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
        "simulator": {"command": sim.get("command", "spectre"),
                      "args":    sim.get("args", ""),
                      "n_jobs":  sim.getint("n_jobs", 1),
                      "workdir": sim.get("workdir", "gmid_runs"),
                      "outdir":  sim.get("outdir", "luts")},
        "netlist":   {"file": str(Path(net.get("file", "netlist.scs")).expanduser().resolve()),
                      "L":   net.get("param_L", "L").split(),   # one or more names
                      "vgs": net.get("param_vgs", "vgs"),
                      "vds": net.get("param_vds", "vds"),
                      "vdd": net.get("param_vdd", "vdd"),
                      # include files to drop, e.g. ADE's encrypted ade_e.scs
                      "skip_include": net.get("skip_include", "ade_e.scs").split()},
        "process":   {"lib":    proc.get("lib", "").strip(),
                      "corner": proc.get("corner", "TT"),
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
    """The sweep points; Spectre gets them as start/stop/lin=n-1, so they match exactly."""
    n = int(round((stop - start) / step)) + 1
    return np.linspace(start, stop, n)


def lut_name(cfg, dev):
    p = cfg["process"]
    return re.sub(r"\W", "_", f"{dev['name']}_{p['corner']}_{p['temp']:g}C")


def _num(x):
    return f"{x:.12g}"


# ============================================================ netlist
_LANG = re.compile(r"^\s*simulator\s+lang\s*=\s*(\w+)", re.IGNORECASE)
_WORDS = re.compile(r"[(){}]|[^\s(){}]+")


def _logical_lines(text):
    """[(lang, line)] with continuations joined: a trailing '\\' in Spectre language,
    a leading '+' in SPICE language (simulator lang=spice sections)."""
    out, lang, cont = [], "spectre", False
    for raw in text.splitlines():
        line = raw.rstrip()
        if cont:
            out[-1] = (out[-1][0], out[-1][1] + " " + line.strip())
        elif lang == "spice" and line.lstrip().startswith("+") and out:
            out[-1] = (out[-1][0], out[-1][1] + " " + line.lstrip()[1:].strip())
        else:
            out.append((lang, line))
        l, s = out[-1]
        cont = l == "spectre" and s.endswith("\\") and not s.lstrip().startswith(("//", "*"))
        if cont:
            out[-1] = (l, s[:-1].rstrip())
        m = _LANG.match(out[-1][1])
        if m and not cont:
            lang = "spice" if m.group(1).lower() == "spice" else "spectre"
    return out


def _code(line, lang):
    """The line without its comment ('//' and leading '*' in Spectre, '$' and '*' in SPICE)."""
    s = line.split("//", 1)[0] if lang == "spectre" else line.split("$", 1)[0]
    return "" if s.lstrip().startswith("*") else s


def _master(words):
    """Second field of a statement, skipping a (node list): the analysis type or master."""
    if len(words) < 2:
        return None
    if words[1] == "(":
        j = next((k for k in range(2, len(words)) if words[k] == ")"), None)
        return words[j + 1] if j is not None and j + 1 < len(words) else None
    return words[1]


_OPS = "=+-*/(),?:<>!&|^"


def _drop_bare(code, names):
    """Remove declarations without a value ('parameters vvdd') of the swept names.
    A name used inside an expression (a=vvdd*2, a=(1 + vvdd)) is left alone."""
    for name in names:
        def rep(m):
            before = m.string[:m.start()].rstrip()
            after = m.string[m.end():].lstrip()
            if (before and before[-1] in _OPS) or (after and after[0] in _OPS):
                return m.group()
            return ""
        code = re.sub(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", rep, code)
    return code


SENSE_NODE = "gmid_dsense"      # new drain node of the device under noise test


def netlist_body(cfg, sense=None):
    """The user's testbench with its own analyses, saves and swept parameter definitions
    removed. sense: a device dict -> its drain is moved to SENSE_NODE through a 0 V source
    (vgmid_sense) and a CCVS gives v(gmid_nout) = drain current (1 V/A), for noise."""
    n = cfg["netlist"]
    names = n["L"] + [n["vgs"], n["vds"], n["vdd"]]
    kill = re.compile(r"(?<![\w.])(" + "|".join(map(re.escape, names))
                      + r")\s*=\s*('[^']*'|\"[^\"]*\"|\([^()]*\)|[^\s\\]+)")
    # A hierarchical instance (I0.N0) is rewired at its top-level element (I0); its
    # first node must be the drain, as for MOSFETs and the usual PDK wrappers.
    top = sense["instance"].split(".")[0] if sense else None
    depth, found, skip = 0, False, 0
    body = []
    for lang, line in _logical_lines(Path(n["file"]).read_text(errors="ignore")):
        code = _code(line, lang)
        if skip:                                       # inside a dropped { ... } block
            skip += code.count("{") - code.count("}")
            skip = max(skip, 0)
            continue
        if lang == "spectre":
            w = _WORDS.findall(code)
            if w and (w[0] == "save" or _master(w) in ANALYSES):
                skip = max(code.count("{") - code.count("}"), 0)
                continue
            if w and w[0] == "include" and len(w) > 1 and \
                    Path(w[1].strip("\"'")).name in n.get("skip_include", ()):
                continue
            if w and w[0] == "parameters":
                code = _drop_bare(kill.sub("", code), names)
                if len(code.split()) <= 1:             # nothing left after "parameters"
                    continue
                line = code.rstrip()
            elif _master(w) == "options":
                code = OPTION_KEYS.sub("", code)
                if len(code.split()) <= 2:             # "<name> options" and nothing else
                    continue
                line = code.rstrip()
            elif w and (w[0] == "subckt" or w[:2] == ["inline", "subckt"]):
                depth += 1
            elif w and w[0] == "ends":
                depth -= 1
            elif top and depth == 0 and w and w[0] == top:
                m = re.match(r"^(\s*" + re.escape(top) + r"\s*\(?\s*)([^\s()]+)", line)
                drain = m.group(2)
                body += [f"vgmid_sense ({drain} {SENSE_NODE}) vsource dc=0 type=dc",
                         "hgmid_sense (gmid_nout 0) ccvs probe=vgmid_sense rm=1"]
                line, found = m.group(1) + SENSE_NODE + line[m.end():], True
        else:                                          # simulator lang=spice section
            if DROP_SPICE.match(code):
                continue
            inc = re.match(r"^\s*\.inc\w*\s+['\"]?([^'\"\s]+)", code, re.IGNORECASE)
            if inc and Path(inc.group(1)).name in n.get("skip_include", ()):
                continue
            if re.match(r"^\s*\.param\b", code, re.IGNORECASE):
                code = kill.sub("", code)
                if "=" not in code:
                    continue
                line = code
            if re.match(r"^\s*\.subckt\b", code, re.IGNORECASE):
                depth += 1
            elif re.match(r"^\s*\.ends\b", code, re.IGNORECASE):
                depth -= 1
            elif top and depth == 0 and code.split() and code.split()[0].lower() == top.lower():
                tok = code.split()
                drain, tok[1] = tok[1], SENSE_NODE
                body += [f"vgmid_sense {drain} {SENSE_NODE} dc 0",
                         "hgmid_sense gmid_nout 0 vgmid_sense 1"]
                line, found = " ".join(tok), True
        body.append(line)
    if top and not found:
        raise ValueError(f"noise: instance '{top}' not found at the top level of {n['file']} "
                         f"(Spectre names are case-sensitive)")
    return body


def check_netlist(cfg):
    """Warn about swept parameters the testbench never uses (e.g. a hard-coded supply)."""
    n = cfg["netlist"]
    for lang, line in _logical_lines(Path(n["file"]).read_text(errors="ignore")):
        m = re.match(r"^\s*\.?inc\w*\s+['\"]?([^'\"\s]+)", _code(line, lang), re.IGNORECASE)
        if m and Path(m.group(1)).name in n["skip_include"]:
            print(f"note: dropping '{line.strip()}' ([netlist] skip_include)")
    text = "\n".join(_code(line, "spectre") for line in netlist_body(cfg))
    used = lambda name: re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", text)
    for role in ("vgs", "vds"):
        if not used(n[role]):
            print(f"WARNING: [netlist] param_{role} = {n[role]} is not used in the netlist; "
                  f"the sweep will not move any source.")
    if not used(n["vdd"]):
        print(f"WARNING: [netlist] param_vdd = {n['vdd']} is not used in the netlist, so "
              f"[sweep] vdd = {cfg['vdd']:g} has no effect. If the PMOS supply is hard-coded "
              f"in the testbench, it must equal [sweep] vdd (or use {n['vdd']} in the schematic).")
    for name in n["L"]:
        if not used(name):
            print(f"WARNING: [netlist] param_L name '{name}' is not used in the netlist.")
    for dev in cfg["devices"]:
        top = dev["instance"].split(".")[0]
        if not re.search(r"(?m)^\s*" + re.escape(top) + r"\b", text):
            print(f"WARNING: instance '{top}' of [device {dev['name']}] is not a statement in "
                  f"the netlist (Spectre names are case-sensitive).")


def header(cfg, L, what):
    return [f"// gmid_char.py (spectre): {Path(cfg['netlist']['file']).name}  L={L}u  {what}",
            "simulator lang=spectre"]


def setup_lines(cfg, L):
    """Options, library and the fixed parameters (swept ones at 0). They go first, so the
    parameters are defined before any instance uses them."""
    n, p = cfg["netlist"], cfg["process"]
    return [
        "// ---------------- set by gmid_char.py ----------------",
        f"gmid_opts options temp={p['temp']:g} save=selected",
        *([f'include "{p["lib"]}" section={p["corner"]}'] if p["lib"] else []),
        "parameters " + " ".join(f"{x}={L:g}u" for x in n["L"])
        + f" {n['vgs']}=0 {n['vds']}=0 {n['vdd']}={_num(cfg['vdd'])}",
        "// ---------------- testbench ----------------",
    ]


def dc_name(i):
    return f"gmid_dc{i:03d}"


def prepare_netlist(cfg, L):
    n, s = cfg["netlist"], cfg["sweep"]
    vgs, vds = grid(*s["vgs"]), grid(*s["vds"])
    saves = [f"{d['instance']}:{tpl}" for d in cfg["devices"] for tpl in cfg["probes"].values()]
    tail = ["", "// ---------------- appended by gmid_char.py ----------------",
            "save " + " ".join(saves)]
    for i, v in enumerate(vds):
        tail += [f"gmid_a{i:03d} alter param={n['vds']} value={_num(v)}",
                 f"{dc_name(i)} dc param={n['vgs']} start={_num(vgs[0])} stop={_num(vgs[-1])} "
                 f"lin={len(vgs) - 1}"]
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
    return nz["fmin"] * 10.0 ** (np.arange(n + 1) / nz["points"])     # same points as dec=


def noise_name(i, k):
    return f"gmid_n{i:03d}_{k:03d}"


def prepare_noise_netlist(cfg, L, dev):
    n = cfg["netlist"]
    vgs, vds = noise_grid(cfg)
    tail = ["", f"// ---------------- appended by gmid_char.py (noise of {dev['name']}) "
                f"----------------"]
    for i, v in enumerate(vds):
        tail.append(f"gmid_a{i:03d} alter param={n['vds']} value={_num(v)}")
        tail += [f"{noise_name(i, k)} (gmid_nout 0) noise param={n['vgs']} "
                 f"start={_num(vgs[0])} stop={_num(vgs[-1])} lin={len(vgs) - 1} freq={_num(f)}"
                 for k, f in enumerate(noise_freqs(cfg))]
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


# ============================================================ PSF ASCII
_PSF_TOK = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+')
_SECTIONS = {"HEADER", "TYPE", "SWEEP", "TRACE", "VALUE", "END"}


def _close(t, i):
    """t[i] == '(' -> index after the matching ')'."""
    depth = 0
    for k in range(i, len(t)):
        depth += (t[k] == "(") - (t[k] == ")")
        if depth == 0:
            return k + 1
    return len(t)


def _unq(s):
    return s[1:-1] if s.startswith('"') else s


def _psf_value(t, i):
    """One value at t[i]: a number, or a ( ... ) group (complex pair or struct)."""
    if t[i] == "(":
        j = _close(t, i)
        nums = []
        for x in t[i + 1:j - 1]:
            try:
                nums.append(float(x))
            except ValueError:
                pass
        val = complex(nums[0], nums[1]) if len(nums) == 2 else None
        return val, j
    try:
        return float(t[i]), i + 1
    except ValueError:
        return None, i + 1


def read_psf(path):
    """
    Parse a Spectre PSF ASCII file (-format psfascii).
    Returns (sweep, x, traces): sweep = name of the swept variable (None if not swept),
    x = its values, traces = {name: values} for every numeric trace.
    """
    t = _PSF_TOK.findall(Path(path).read_text(errors="ignore"))
    sec, cur = {}, None
    for tok in t:
        if tok in _SECTIONS:
            cur = tok
            sec.setdefault(cur, [])
        elif cur:
            sec[cur].append(tok)
    if "VALUE" not in sec:
        raise ValueError(f"{path}: no VALUE section; is this a PSF ASCII file (-format psfascii)?")

    def entries(ts):
        """'"name" "type" [PROP(...)]' or '"name" GROUP n' -> [(name, type or ('GROUP', n))]"""
        out, i = [], 0
        while i + 1 < len(ts):
            name = _unq(ts[i])
            if ts[i + 1] == "GROUP":
                out.append((name, ("GROUP", int(ts[i + 2]))))
                i += 3
            else:
                out.append((name, _unq(ts[i + 1])))
                i += 2
            if i < len(ts) and ts[i] == "PROP":
                i = _close(ts, i + 1)
        return out

    sw = entries(sec.get("SWEEP", []))
    sweep = sw[0][0] if sw else None
    groups, leaf, pending = {}, [], 0
    for name, typ in entries(sec.get("TRACE", [])):
        if isinstance(typ, tuple):
            groups[name], pending = [], typ[1]
            gname = name
        elif pending:
            groups[gname].append(name)
            pending -= 1
            leaf.append(name)
        else:
            leaf.append(name)

    v, i, points, p = sec["VALUE"], 0, [], None
    while i < len(v):
        name = _unq(v[i])
        i += 1
        if p is None or name == sweep:
            p = {}
            points.append(p)
        if name in groups and name not in leaf:       # all members of a group in a row
            for m in groups[name]:
                p[m], i = _psf_value(v, i)
        else:
            p[name], i = _psf_value(v, i)
        if i < len(v) and v[i] == "PROP":
            i = _close(v, i + 1)

    names = ([sweep] if sweep else []) + leaf + [k for p in points for k in p]
    traces = {}
    for name in dict.fromkeys(names):
        vals = [p.get(name) for p in points]
        if any(isinstance(x, complex) for x in vals):
            traces[name] = np.array([np.nan if x is None else x for x in vals], complex)
        elif all(x is None or isinstance(x, float) for x in vals) and any(x is not None for x in vals):
            traces[name] = np.array([np.nan if x is None else x for x in vals], float)
    x = traces.get(sweep, np.zeros(0)) if sweep else np.zeros(0)
    return sweep, x, traces


def pick(path, traces, wanted):
    """Columns `wanted` from traces (exact name first, then case-insensitive)."""
    low = {k.lower(): k for k in traces}
    cols = []
    for w in wanted:
        k = w if w in traces else low.get(w.lower())
        if k is None:
            raise ValueError(f"{path}: no trace '{w}'. Traces in the file: "
                             f"{sorted(traces)[:40]}")
        cols.append(np.real(traces[k]))
    return np.stack(cols, axis=-1)


# ============================================================ run
def run_spectre(cfg, tag, text):
    """Write <tag>.scs into workdir, run Spectre, return the raw directory."""
    wd = Path(cfg["simulator"]["workdir"])
    scs, raw, log = wd / f"{tag}.scs", wd / f"{tag}.raw", wd / f"{tag}.log"
    scs.write_text(text)
    shutil.rmtree(raw, ignore_errors=True)            # never read results of a previous run
    if log.exists():
        log.unlink()
    cmd = (shlex.split(cfg["simulator"]["command"]) + shlex.split(cfg["simulator"]["args"])
           + ["-format", "psfascii", "-raw", raw.name, "=log", log.name,
              "-I" + str(Path(cfg["netlist"]["file"]).parent), scs.name])
    r = subprocess.run(cmd, cwd=str(wd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode != 0 or not raw.is_dir():
        tail = r.stdout.decode(errors="ignore").strip().splitlines()[-15:]
        raise RuntimeError(f"Spectre failed for {tag} (exit {r.returncode}); check {log}\n"
                           + "\n".join(tail))
    return raw


def _analysis_file(raw, name, kind, tag):
    f = raw / f"{name}.{kind}"
    if not f.exists():
        raise RuntimeError(f"{tag}: Spectre wrote no {f.name} in {raw}; check {raw.parent / (tag + '.log')}")
    return f


def run_one(cfg, L):
    p = cfg["process"]
    tag = re.sub(r"\W", "_", f"tb_{p['corner']}_{p['temp']:g}C_L{L:g}".replace(".", "p"))
    raw = run_spectre(cfg, tag, prepare_netlist(cfg, L))

    vgs, vds = grid(*cfg["sweep"]["vgs"]), grid(*cfg["sweep"]["vds"])
    wanted = [f"{d['instance']}:{tpl}" for d in cfg["devices"] for tpl in cfg["probes"].values()]
    cols = []
    for i in range(len(vds)):
        f = _analysis_file(raw, dc_name(i), "dc", tag)
        _, x, traces = read_psf(f)
        if len(x) != len(vgs) or not np.allclose(x, vgs, atol=1e-9):
            raise RuntimeError(f"{f}: sweep values do not match the vgs grid "
                               f"({len(x)} points, expected {len(vgs)})")
        cols.append(pick(f, traces, wanted))         # [nVGS, nDev*nProbes]
    print(f"  done  {tag}")
    return np.stack(cols, axis=1)                    # [nVGS, nVDS, nDev*nProbes]


def run_noise(cfg, L, dev):
    """Drain noise current PSD of one device at one L: [nVGS_noise, nVDS_noise, nFreq], A^2/Hz."""
    p = cfg["process"]
    tag = re.sub(r"\W", "_", f"tbn_{dev['name']}_{p['corner']}_{p['temp']:g}C_L{L:g}".replace(".", "p"))
    raw = run_spectre(cfg, tag, prepare_noise_netlist(cfg, L, dev))

    vgs, vds = noise_grid(cfg)
    f = noise_freqs(cfg)
    S = np.empty((len(vgs), len(vds), len(f)))
    for i in range(len(vds)):
        for k in range(len(f)):
            path = _analysis_file(raw, noise_name(i, k), "noise", tag)
            _, x, traces = read_psf(path)
            if len(x) != len(vgs) or not np.allclose(x, vgs, atol=1e-9):
                raise RuntimeError(f"{path}: sweep values do not match the noise vgs grid")
            # 'out' is in V/sqrt(Hz); through the 1 V/A CCVS that is the drain current in A/sqrt(Hz)
            S[:, i, k] = np.abs(pick(path, traces, ["out"])[:, 0]) ** 2
    print(f"  done  {tag}")
    return S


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
              f"means the noise output units need a look)")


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
