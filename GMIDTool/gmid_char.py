#!/usr/bin/env python3
"""
gmid_char.py -- gm/Id LUT characterization from a user testbench netlist (HSPICE).

Usage:  python3 gmid_char.py gmid_config.txt

Testbench contract (exported from your schematic):
  NMOS : gate = vgs        drain = vds        source = bulk = 0
  PMOS : gate = 'vdd-vgs'  drain = 'vdd-vds'  source = bulk = vdd
  Both : l = L   (W and nf fixed in the schematic)
Parameter names L / vgs / vds / vdd are set in [netlist] of the config
(param_L may list several names, e.g. separate len_n / len_p; all get the same L).

vdd is held fixed ([sweep] vdd); a single .dc sweep of vgs and vds gives
  NMOS: VGS = vgs, VDS = vds      PMOS: VSG = vgs, VSD = vds
Any existing definitions of these parameters, analyses, .temp and .end in the
netlist are removed; the sweep, probes and output options are appended.

LUT axes : L x VGS x VDS (magnitudes), arrays [nL, nVGS, nVDS], values as magnitudes.
Output   : <outdir>/<name>_<corner>_<temp>C.npz  (+ .mat if scipy is present)

Noise (optional [noise] section): one extra HSPICE run per device and L. The device's
drain is rewired through a 0 V sense source whose current a CCVS (1 V/A) turns into the
.noise output, so ONOISE is the total short-circuit drain noise current in A/sqrt(Hz).
The plain .noise result (.ac dec <points> fmin..fmax, SWEEP DATA over VGS x VDS) is stored:
  SID      [nL, nVGS, nVDS, nF]  drain noise current PSD in A^2/Hz (thermal + flicker + ...)
  NOISE_F  [nF]                  the analysis frequencies in Hz
SID scales with W like ID does, so SID/ID is ratiometric.
"""
import math
import re
import sys
import configparser
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import numpy as np

TYPES = ("nmos", "pmos")
DROP = re.compile(r"^\s*\.(end|dc|tran|ac|op|noise|temp|meas|measure|probe|print|alter)\b",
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
        "simulator": {"command": sim.get("command", "hspice"),
                      "n_jobs":  sim.getint("n_jobs", 1),
                      "workdir": sim.get("workdir", "gmid_runs"),
                      "outdir":  sim.get("outdir", "luts")},
        "netlist":   {"file": str(Path(net["file"]).expanduser().resolve()),
                      "L":   net.get("param_L", "L").split(),   # one or more names
                      "vgs": net.get("param_vgs", "vgs"),
                      "vds": net.get("param_vds", "vds"),
                      "vdd": net.get("param_vdd", "vdd")},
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
    """Same points HSPICE generates for start/stop/step."""
    n = int(round((stop - start) / step)) + 1
    return np.linspace(start, stop, n)


def lut_name(cfg, dev):
    p = cfg["process"]
    return re.sub(r"\W", "_", f"{dev['name']}_{p['corner']}_{p['temp']:g}C")


# ============================================================ netlist
def _logical_lines(text):
    """Join SPICE '+' continuation lines."""
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("+") and out:
            out[-1] += " " + line.lstrip()[1:]
        else:
            out.append(line)
    return out


SENSE_NODE = "gmid_dsense"      # new drain node of the device under noise test


def netlist_body(cfg, L, sense=None):
    """The user's testbench with its own sweeps, analyses and swept .params removed.
    sense: a device dict -> its drain is moved to SENSE_NODE through a 0 V source
    (vgmid_sense) and a CCVS gives v(gmid_nout) = drain current (1 V/A), for .noise."""
    n = cfg["netlist"]
    names = n["L"] + [n["vgs"], n["vds"], n["vdd"]]
    kill = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\s*=\s*('[^']*'|\"[^\"]*\"|\S+)",
                      re.IGNORECASE)
    # A hierarchical instance (xmn.main) is rewired at its top-level element (xmn);
    # its first node must be the drain, as for MOSFETs and the usual PDK wrappers.
    top = sense["instance"].split(".")[0].lower() if sense else None
    depth, found = 0, False

    # HSPICE always takes line 1 as the title, so give it a dedicated one;
    # otherwise the first statement of the exported netlist would be swallowed.
    body = [f"* gmid_char.py: {Path(n['file']).name}  L={L}u"]
    for line in _logical_lines(Path(n["file"]).read_text(errors="ignore")):
        if DROP.match(line):
            continue
        code = line.split("$", 1)[0]                   # HSPICE inline comment
        if re.match(r"^\s*\.param\b", code, re.IGNORECASE):
            code = kill.sub("", code)
            if "=" not in code:                        # no assignment left on the line
                continue
            line = code
        if re.match(r"^\s*\.options?\b", code, re.IGNORECASE):
            # drop output-format options (post, WDF, PSF, CSDF) -- ASCII output is set below
            code = re.sub(r"\b(post|post_version|wdf|psf|csdf)\b\s*(=\s*\S+)?", "", code,
                          flags=re.IGNORECASE)
            if not code.split()[1:]:
                continue
            line = code
        if re.match(r"^\s*\.subckt\b", code, re.IGNORECASE):
            depth += 1
        elif re.match(r"^\s*\.ends\b", code, re.IGNORECASE):
            depth -= 1
        elif top and depth == 0 and code.split() and code.split()[0].lower() == top:
            tok = code.split()
            drain, tok[1] = tok[1], SENSE_NODE
            body += [f"vgmid_sense {drain} {SENSE_NODE} dc 0 ac 1",
                     "hgmid_sense gmid_nout 0 vgmid_sense 1"]
            line, found = " ".join(tok), True
        body.append(line)
    if top and not found:
        raise ValueError(f"noise: instance '{top}' not found at the top level of {n['file']}")
    return body


def setup_lines(cfg, L):
    """Output format, temperature, library and the fixed parameters (swept ones at 0)."""
    n, p = cfg["netlist"], cfg["process"]
    return [
        ".option post=2 post_version=2001 probe",
        f".temp {p['temp']}",
        *([f".lib '{p['lib']}' {p['corner']}"] if p["lib"] else []),
        ".param " + " ".join(f"{x}={L}u" for x in n["L"])
        + f" {n['vgs']}=0 {n['vds']}=0 {n['vdd']}={cfg['vdd']:g}",
    ]


def prepare_netlist(cfg, L):
    n, s = cfg["netlist"], cfg["sweep"]
    probes = [f".probe dc m_{d['name']}_{q.lower()}=par('{tpl}({d['instance']})')"
              for d in cfg["devices"] for q, tpl in cfg["probes"].items()]
    (g0, g1, gs), (d0, d1, ds) = s["vgs"], s["vds"]
    tail = [
        "",
        "* ---------------- appended by gmid_char.py ----------------",
        *setup_lines(cfg, L),
        f".dc {n['vgs']} {g0} {g1} {gs} {n['vds']} {d0} {d1} {ds}",
        *probes,
        ".end",
    ]
    return "\n".join(netlist_body(cfg, L) + tail) + "\n"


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
    return nz["fmin"] * 10.0 ** (np.arange(n + 1) / nz["points"])     # same points as .ac dec


def prepare_noise_netlist(cfg, L, dev):
    n, nz = cfg["netlist"], cfg["noise"]
    vgs, vds = noise_grid(cfg)
    tail = [
        "",
        f"* ---------------- appended by gmid_char.py (noise of {dev['name']}) ----------------",
        *setup_lines(cfg, L),
        f".ac dec {nz['points']} {nz['fmin']:g} {nz['fmax']:g} sweep data=gmid_bias",
        ".noise v(gmid_nout) vgmid_sense 0",
        ".probe noise onoise",
        f".data gmid_bias {n['vgs']} {n['vds']}",
        *(f"+ {g:.6g} {d:.6g}" for d in vds for g in vgs),     # VGS fastest
        ".enddata",
        ".end",
    ]
    return "\n".join(netlist_body(cfg, L, sense=dev) + tail) + "\n"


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


# ============================================================ run / parse
# HSPICE ASCII fields are fixed 13 chars with no separator, e.g. "0.3242995E-15-.1216721E-15".
# The exponent is sign + 2 digits; when it needs 3 digits HSPICE drops the 'E' instead
# ("0.1234567-101", e.g. noise that is practically zero). A greedy \d+ would steal the
# next field's leading 0, so the digit counts are exact.
_FLOAT = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+)(?:[Ee][-+]\d\d|[-+]\d\d\d)")


def _to_float(tok):
    if tok[-4] in "+-" and tok[-5] not in "Ee":           # 3-digit exponent without 'E'
        return float(tok[:-4] + "e" + tok[-4:])
    return float(tok)


def read_sw0(path, n_inner, n_outer, sweep, wanted, ac=False):
    """
    Parse an ASCII (post=2) HSPICE output (.sw0 from a nested .dc, or .ac0) and pull
    columns by name.
      sweep  : inner sweep name, the first column ('hertz' for .ac0)
      wanted : signal names to return (e.g. 'm_nch_gm', 'onoise'); others are ignored
      ac     : AC file: node voltages/currents take two columns (real, imag), noise one
    Each outer sweep point (or SWEEP DATA row) is one table, preceded by its sweep
    value(s): one for a nested .dc, one per data column for SWEEP DATA.
    Returns (x, outer, data): x = inner sweep values [n_inner],
                              outer = the values before each table, [n_outer] or
                                      [n_outer, k] (None if there are none),
                              data = [n_inner, n_outer, len(wanted)] in `wanted` order.
    """
    txt = Path(path).read_text(errors="ignore")
    if "$&%#" not in txt:
        raise ValueError(f"{path}: not an ASCII post file (need .option post=2)")
    header, body = txt.split("$&%#", 1)
    found = list(_FLOAT.finditer(body))
    vals = np.array([_to_float(m.group()) for m in found])

    # ---- tables: split on the 1e30 terminator, infer columns per row from the size
    ends = np.flatnonzero(vals > 1e29)
    blocks = [b[:-1] for b in np.split(vals, ends + 1)[:-1]]
    if len(blocks) == n_outer:                         # one table per outer sweep value
        sizes = np.array([x.size for x in blocks])
        b = int(np.bincount(sizes).argmax())           # the usual table size
        lead = b % n_inner                             # sweep value(s) before each table
        ncols = (b - lead) // n_inner
        if (sizes != b).any() or ncols < 2:
            raise ValueError(_table_report(path, body, found, ends, sizes, b, n_inner))
        tab = np.stack([x[lead:].reshape(n_inner, ncols) for x in blocks], axis=1)
        outer = None if lead == 0 else np.array([x[:lead] for x in blocks])
        if lead == 1:
            outer = outer[:, 0]
    elif len(blocks) == 1 and blocks[0].size % (n_outer * n_inner) == 0:   # one flat table
        ncols = blocks[0].size // (n_outer * n_inner)
        tab = blocks[0].reshape(n_outer, n_inner, ncols).transpose(1, 0, 2)
        outer = None
    else:
        raise ValueError(f"{path}: got {len(blocks)} tables, expected {n_outer}")

    # ---- column names from the header: they start at the inner sweep name
    toks = [t.lower() for t in header.split()]
    want = [w.lower() for w in wanted]
    for i in (k for k, t in enumerate(toks) if t == sweep.lower()):
        names, col = {}, 1                             # signal name -> first column
        for n in toks[i + 1:]:                         # names follow the sweep name
            if col >= ncols:
                break                                  # (outer sweep names may follow)
            names.setdefault(n, col)
            col += 2 if ac and "noise" not in n else 1
        # HSPICE may decorate a name, e.g. 'onoise(mag' for the noise magnitude
        match = lambda w: next((c for n, c in names.items() if n == w or n.startswith(w + "(")), None)
        idx = [match(w) for w in want]
        if col == ncols and None not in idx:
            return tab[:, 0, 0], outer, tab[..., idx]
    raise ValueError(f"{path}: could not find {wanted} among the header signals.\n"
                     f"{ncols} columns per point; header tokens: {toks[-(ncols + 8):]}")


def _table_report(path, body, found, ends, sizes, usual, n_inner):
    """Explain an irregular post file: which table is off and what text was not read."""
    bad = np.flatnonzero(sizes != usual)
    i = int(bad[0]) if bad.size else 0
    start = found[ends[i - 1] + 1].start() if i > 0 else 0
    snippet = body[start:found[ends[i]].end()][:600]
    leftover = _FLOAT.sub(" ", body).split()
    msg = [f"{path}: tables are not all the same size.",
           f"  {len(sizes)} tables; usual size {usual} values ({n_inner} points per table);"
           f" {bad.size} differ, first is table #{i} with {sizes[i]} values."]
    if leftover:
        msg.append(f"  Text that is not a number in the data section (first 8): {leftover[:8]}")
    msg.append("  Raw text of that table:\n" + snippet)
    return "\n".join(msg)


def run_one(cfg, L):
    wd = Path(cfg["simulator"]["workdir"])
    p = cfg["process"]
    tag = re.sub(r"\W", "_", f"tb_{p['corner']}_{p['temp']:g}C_L{L:g}".replace(".", "p"))
    (wd / f"{tag}.sp").write_text(prepare_netlist(cfg, L))
    for old in (wd / f"{tag}.sw0", wd / f"{tag}.lis"):  # never read results of a previous run
        if old.exists():
            old.unlink()
    r = subprocess.run([cfg["simulator"]["command"], "-i", f"{tag}.sp", "-o", tag],
                       cwd=str(wd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    sw0 = wd / f"{tag}.sw0"
    if r.returncode != 0 or not sw0.exists():
        raise RuntimeError(f"HSPICE failed for {tag}; check {wd / (tag + '.lis')}")

    vgs, vds = grid(*cfg["sweep"]["vgs"]), grid(*cfg["sweep"]["vds"])
    wanted = [f"m_{d['name']}_{q.lower()}" for d in cfg["devices"] for q in cfg["probes"]]
    x, outer, tab = read_sw0(sw0, len(vgs), len(vds), cfg["netlist"]["vgs"], wanted)
    if not np.allclose(x, vgs, atol=1e-6):            # file holds 7 significant digits
        raise RuntimeError(f"{tag}: inner sweep column does not match the vgs grid")
    if outer is not None and not np.allclose(outer, vds, atol=1e-6):
        raise RuntimeError(f"{tag}: outer sweep values do not match the vds grid")
    print(f"  done  {tag}")
    return tab                                       # [nVGS, nVDS, nDev*nProbes]


def run_noise(cfg, L, dev):
    """Drain noise current PSD of one device at one L: [nVGS_noise, nVDS_noise, nFreq], A^2/Hz."""
    wd = Path(cfg["simulator"]["workdir"])
    p = cfg["process"]
    tag = re.sub(r"\W", "_", f"tbn_{dev['name']}_{p['corner']}_{p['temp']:g}C_L{L:g}".replace(".", "p"))
    (wd / f"{tag}.sp").write_text(prepare_noise_netlist(cfg, L, dev))
    for old in (wd / f"{tag}.ac0", wd / f"{tag}.lis"):
        if old.exists():
            old.unlink()
    r = subprocess.run([cfg["simulator"]["command"], "-i", f"{tag}.sp", "-o", tag],
                       cwd=str(wd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    ac0 = wd / f"{tag}.ac0"
    if r.returncode != 0 or not ac0.exists():
        raise RuntimeError(f"HSPICE noise run failed for {tag}; check {wd / (tag + '.lis')}")

    vgs, vds = noise_grid(cfg)
    f = noise_freqs(cfg)
    x, _, tab = read_sw0(ac0, len(f), len(vgs) * len(vds), "hertz", ["onoise"], ac=True)
    if not np.allclose(x, f, rtol=1e-4):
        raise RuntimeError(f"{tag}: frequency column does not match {f}")
    # ONOISE is in V/sqrt(Hz); through the 1 V/A CCVS that is the drain current in A/sqrt(Hz)
    S = tab[..., 0].T ** 2                            # [nRows, nF], rows have VGS fastest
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
              f"means the ONOISE units need a look)")


# ============================================================ characterization
def main(cfg_path):
    cfg = load_config(cfg_path)
    Path(cfg["simulator"]["workdir"]).mkdir(parents=True, exist_ok=True)
    s, p = cfg["sweep"], cfg["process"]
    print(f"netlist {cfg['netlist']['file']}: {len(s['L'])} L points, "
          f"devices: {', '.join(d['name'] for d in cfg['devices'])}")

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

