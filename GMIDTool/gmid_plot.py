#!/usr/bin/env python3
"""
gmid_plot.py -- device sizing from LUTs made by gmid_char.py. Needs only numpy.

For a given L, gm/Id, ID and VDS it prints the sizing table and writes an SVG
(open in any browser) with ro vs VDS and A0 vs VDS at the same gm/Id and ID.
If the LUT has noise data (SID from gmid_char.py [noise]), the table also gives
the input-referred noise at each simulated decade frequency.

Command line:
  python3 gmid_plot.py luts/nch_TT_27C.npz --L 0.1 --gmid 14 --id 20e-6 --vds 0.44
  python3 gmid_plot.py luts/pch_TT_27C.npz --L 0.2 --gmid 12 --id 50e-6 --vds 0.6 --out p.svg --csv p.csv

As a module:
  from gmid_plot import load_lut, lookup, size_device
  n = load_lut("luts/nch_TT_27C.npz")
  W = 20e-6 / lookup(n, "ID_W", L=0.1, VDS=0.44, GM_ID=14)        # um

All voltages are magnitudes (VSG/VSD for PMOS).
"""
import argparse
import math
import numpy as np


# ============================================================ lookup
ID_FLOOR_REL = 1e-9     # points with ID below this fraction of the curve's max ID are ignored


def load_lut(path):
    z = np.load(path)
    return {k: z[k] for k in z.files}


def _quantity(lut, expr):
    """'GM' -> GM ; 'GM_ID' -> GM/ID ; 'ID_W' -> ID/W ; 'GM_CGG' -> GM/CGG ; 'VGS' -> grid."""
    if expr == "VGS":
        return np.broadcast_to(lut["VGS"][None, :, None], lut["ID"].shape)
    if expr in lut:
        return lut[expr]
    a, b = expr.split("_")
    with np.errstate(divide="ignore", invalid="ignore"):
        return lut[a] / lut[b]


def _bracket(axis, x):
    """Index i and weight t so that x = (1-t)*axis[i] + t*axis[i+1]; None if outside."""
    if x < axis[0] - 1e-12 or x > axis[-1] + 1e-12:
        return None
    if len(axis) == 1:
        return 0, 0.0
    i = int(np.clip(np.searchsorted(axis, x, side="right") - 1, 0, len(axis) - 2))
    return i, float(np.clip((x - axis[i]) / (axis[i + 1] - axis[i]), 0.0, 1.0))


def _curve(lut, expr, L, VDS):
    """Quantity vs the VGS grid at (L, VDS): bilinear in L and VDS. NaN if outside."""
    q = _quantity(lut, expr)
    bl, bv = _bracket(lut["L"], L), _bracket(lut["VDS"], VDS)
    if bl is None or bv is None:
        return np.full(lut["VGS"].shape, np.nan)
    (i, tl), (j, tv) = bl, bv
    i1, j1 = min(i + 1, q.shape[0] - 1), min(j + 1, q.shape[2] - 1)
    # skip zero-weight corners so NaNs there (ID = 0 at VDS = 0) don't leak in
    terms = [((1 - tl) * (1 - tv), i, j), ((1 - tl) * tv, i, j1),
             (tl * (1 - tv), i1, j), (tl * tv, i1, j1)]
    with np.errstate(invalid="ignore"):
        return sum(w * q[a, :, b] for w, a, b in terms if w > 0)


def lookup(lut, out, L, VDS, VGS=None, GM_ID=None):
    """
    lookup(lut, 'GM_CGG', L=0.2, VDS=0.6, GM_ID=15)   -> wT at gm/Id = 15
    lookup(lut, 'ID_W',   L=0.2, VDS=0.6, VGS=0.5)    -> A/um at VGS = 0.5
    Linear in L and VDS, then along VGS or gm/Id. NaN if outside the LUT.
    """
    vgs = lut["VGS"]
    y = _curve(lut, out, L, VDS)
    if VGS is not None:
        ok = np.isfinite(y)
        return np.interp(VGS, vgs[ok], y[ok], left=np.nan, right=np.nan) if ok.any() else np.nan

    gmid = _curve(lut, "GM_ID", L, VDS)
    idc = _curve(lut, "ID", L, VDS)
    ok = np.isfinite(gmid) & np.isfinite(y) & np.isfinite(idc)
    if not ok.any():
        return np.nan
    # Leakage floor: near VGS ~ 0, ID is at leakage/solver-noise level and gm/Id is
    # meaningless (can spike or dip). Drop points below 1e-9 of the curve's max ID.
    ok &= idc > ID_FLOOR_REL * np.max(idc[ok])
    if ok.sum() < 2:
        return np.nan
    gmid, y = gmid[ok], y[ok]
    k = np.argmax(gmid)                           # keep the branch past the peak
    x, y = gmid[k:], y[k:]
    run = np.minimum.accumulate(x)                # enforce strictly decreasing gm/Id
    keep = np.r_[True, x[1:] < run[:-1]]
    x, y = x[keep][::-1], y[keep][::-1]           # increasing for interp
    return np.interp(GM_ID, x, y, left=np.nan, right=np.nan)


# ============================================================ sizing
def size_device(lut, L, GM_ID, ID, VDS):
    """Size one device at (L, gm/Id, ID, VDS); W scales linearly from lut['W']."""
    q = lambda e: lookup(lut, e, L, VDS, GM_ID=GM_ID)
    id_w = q("ID_W")                                   # A/um at the reference W
    if not np.isfinite(id_w):
        raise ValueError(f"gm/Id = {GM_ID:g} /V is not reachable at L = {L:g} um, "
                         f"VDS = {VDS:g} V (outside the LUT or above the gm/Id peak)")
    r = {
        "VGS":  q("VGS"),
        "VOV":  q("VGS") - q("VT") if "VT" in lut else np.nan,
        "VEFF": 2.0 / GM_ID,                           # square-law-equivalent overdrive
        "W":    ID / id_w,                             # um
        "GM":   GM_ID * ID,
        "RO":   1.0 / (q("GDS_ID") * ID),
        "A0":   q("GM_GDS"),
        "ID_W": id_w,                                  # A/um
    }
    if "CGG" in lut:
        r["FT"] = q("GM_CGG") / (2 * np.pi)
    if "SID" in lut:                                   # drain noise PSD scales with W, like ID
        r["NOISE_F"] = lut["NOISE_F"]
        r["SID"] = noise_lookup(lut, L, VDS, GM_ID) * ID          # A^2/Hz at each NOISE_F
        r["VN"] = np.sqrt(r["SID"]) / r["GM"]                     # input-referred, V/sqrt(Hz)
    return r


def noise_lookup(lut, L, VDS, GM_ID):
    """SID/ID (A/Hz) at every NOISE_F frequency, at (L, VDS, gm/Id), from the plain
    .noise spectra in the LUT. Multiply by ID for the drain noise of the sized device."""
    if "SID_ID" not in lut:
        with np.errstate(divide="ignore", invalid="ignore"):
            lut["SID_ID"] = lut["SID"] / lut["ID"][..., None]
    view = dict(lut)
    out = []
    for k in range(len(lut["NOISE_F"])):
        view["_SN"] = lut["SID_ID"][..., k]
        out.append(lookup(view, "_SN", L, VDS, GM_ID=GM_ID))
    return np.array(out)


def input_noise(r, f):
    """Input-referred noise (V/sqrt(Hz)) of a sized device at frequency f: straight lines
    between the simulated points on a log-log scale."""
    lf = np.log10(r["NOISE_F"])
    with np.errstate(divide="ignore"):
        return 10.0 ** np.interp(np.log10(f), lf, np.log10(r["VN"]), left=np.nan, right=np.nan)


def vds_sweep(lut, L, GM_ID, ID, VDD=None):
    """ro and A0 vs VDS at fixed (L, gm/Id, ID); VGS is re-solved at every VDS point."""
    vds = lut["VDS"]
    vds = vds[(vds > 0) & (vds <= (VDD if VDD is not None else vds[-1]) + 1e-12)]
    gds_id = np.array([lookup(lut, "GDS_ID", L, v, GM_ID=GM_ID) for v in vds])
    a0 = np.array([lookup(lut, "GM_GDS", L, v, GM_ID=GM_ID) for v in vds])
    with np.errstate(divide="ignore", invalid="ignore"):
        ro = 1.0 / (gds_id * ID)
    return vds, ro, a0


# ============================================================ SVG plotting (no matplotlib)
COLORS = ["#1f77b4", "#d95319", "#2ca02c", "#9467bd"]


def _eng(v):
    if v == 0 or not np.isfinite(v):
        return f"{v:g}"
    e = int(math.floor(math.log10(abs(v)) / 3))
    e = max(-5, min(4, e))
    s = f"{v / 10 ** (3 * e):.4g}"
    return s + {-5: "f", -4: "p", -3: "n", -2: "u", -1: "m", 0: "", 1: "k", 2: "M", 3: "G", 4: "T"}[e]


def _nice_ticks(lo, hi, n=6):
    if hi <= lo:
        hi = lo + (abs(lo) or 1.0)
    step = (hi - lo) / max(n, 1)
    mag = 10 ** math.floor(math.log10(step))
    step = min((s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= step), default=10 * mag)
    start = math.floor(lo / step + 1e-9) * step
    return [start + k * step for k in range(int((hi - start) / step - 1e-9) + 2)]


def _panel(o, X, Y, pw, ph, x, y, color, xlabel, ylabel, title, logy, mark):
    """Draw one plot into the SVG list o, plot area at (X, Y) of size pw x ph."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y) & ((y > 0) if logy else True)
    if not ok.any():
        o.append(f'<text x="{X + pw / 2}" y="{Y + ph / 2}" text-anchor="middle">no data</text>')
        return
    xt = _nice_ticks(float(x[ok].min()), float(x[ok].max()))
    x0, x1 = xt[0], xt[-1]
    if logy:
        y0 = math.floor(math.log10(y[ok].min()))
        y1 = max(math.ceil(math.log10(y[ok].max())), y0 + 1)
        yt = [10.0 ** k for k in range(y0, y1 + 1)]
        fy = lambda v: Y + ph * (1 - (math.log10(v) - y0) / (y1 - y0))
    else:
        yt = _nice_ticks(min(0.0, float(y[ok].min())), float(y[ok].max()))
        y0, y1 = yt[0], yt[-1]
        fy = lambda v: Y + ph * (1 - (v - y0) / ((y1 - y0) or 1))
    fx = lambda v: X + pw * (v - x0) / ((x1 - x0) or 1)

    if logy:
        for k in range(y0, y1):
            for m in range(2, 10):
                yy = fy(m * 10.0 ** k)
                o.append(f'<line x1="{X}" y1="{yy:.1f}" x2="{X + pw}" y2="{yy:.1f}" stroke="#eee"/>')
    for v in yt:
        yy = fy(v)
        o.append(f'<line x1="{X}" y1="{yy:.1f}" x2="{X + pw}" y2="{yy:.1f}" stroke="#ccc"/>')
        lab = _eng(v) if logy else f"{v:g}"
        o.append(f'<text x="{X - 6}" y="{yy + 4:.1f}" text-anchor="end">{lab}</text>')
    for v in xt:
        xx = fx(v)
        o.append(f'<line x1="{xx:.1f}" y1="{Y}" x2="{xx:.1f}" y2="{Y + ph}" stroke="#ccc"/>')
        o.append(f'<text x="{xx:.1f}" y="{Y + ph + 16}" text-anchor="middle">{v:g}</text>')
    o.append(f'<rect x="{X}" y="{Y}" width="{pw}" height="{ph}" fill="none" stroke="black"/>')

    seg = []
    for xv, yv, good in zip(x, y, ok):               # split the line at NaN / non-positive
        if good:
            seg.append(f"{fx(xv):.1f},{fy(yv):.1f}")
        elif len(seg) > 1:
            o.append(f'<polyline points="{" ".join(seg)}" fill="none" stroke="{color}" stroke-width="2"/>')
            seg = []
        else:
            seg = []
    if len(seg) > 1:
        o.append(f'<polyline points="{" ".join(seg)}" fill="none" stroke="{color}" stroke-width="2"/>')

    mx, my, txt = mark
    if np.isfinite(mx) and np.isfinite(my) and (my > 0 or not logy) and x0 <= mx <= x1:
        xx, yy = fx(mx), fy(my)
        o.append(f'<line x1="{xx:.1f}" y1="{Y}" x2="{xx:.1f}" y2="{Y + ph}" stroke="#555" '
                 f'stroke-dasharray="4,4"/>')
        o.append(f'<circle cx="{xx:.1f}" cy="{yy:.1f}" r="5" fill="black"/>')
        anchor, dx = ("end", -8) if xx > X + 0.6 * pw else ("start", 8)
        o.append(f'<text x="{xx + dx:.1f}" y="{yy - 10:.1f}" text-anchor="{anchor}">{txt}</text>')

    o.append(f'<text x="{X + pw / 2}" y="{Y + ph + 38}" text-anchor="middle" font-size="13">{xlabel}</text>')
    o.append(f'<text transform="translate({X - 58},{Y + ph / 2}) rotate(-90)" text-anchor="middle" '
             f'font-size="13">{ylabel}</text>')
    o.append(f'<text x="{X + pw / 2}" y="{Y - 10}" text-anchor="middle" font-size="13">{title}</text>')


def plot_size(lut, L, GM_ID, ID, VDS, r, VDD=None, out="size.svg", csv=None):
    v, ro, a0 = vds_sweep(lut, L, GM_ID, ID, VDD)
    vd = "VSD" if str(lut.get("TYPE", "")) == "pmos" else "VDS"

    Wd, Ht = 1120, 470
    pw, ph, top = 430, 330, 75
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{Wd}" height="{Ht}" '
         f'font-family="Helvetica,Arial,sans-serif" font-size="12">',
         f'<rect width="{Wd}" height="{Ht}" fill="white"/>',
         f'<text x="{Wd / 2}" y="26" text-anchor="middle" font-size="15">'
         f'{lut["MODEL"]} ({lut.get("TYPE", "")}, {lut.get("CORNER", "")}, '
         f'{float(lut.get("TEMP", 27)):g}C): L = {L * 1e3:g} nm, gm/Id = {GM_ID:g} /V, '
         f'ID = {_eng(ID)}A, W = {r["W"]:.3g} um</text>']
    _panel(o, 90, top, pw, ph, v, ro, COLORS[0], f"{vd} (V)", "r_out = 1/g_ds (ohm)",
           "Output resistance", True,
           (VDS, r["RO"], f"{vd} = {VDS * 1e3:g} mV, ro = {_eng(r['RO'])}Ohm"))
    _panel(o, 90 + pw + 140, top, pw, ph, v, a0, COLORS[1], f"{vd} (V)", "A0 = gm/gds (V/V)",
           "Intrinsic gain", False,
           (VDS, r["A0"], f"{vd} = {VDS * 1e3:g} mV, A0 = {r['A0']:.1f}"))
    o.append("</svg>")
    with open(out, "w") as f:
        f.write("\n".join(o))
    print(f"saved {out}")

    if csv:
        with open(csv, "w") as f:
            f.write(f"{vd}_V,rout_ohm,A0_VperV\n")
            for row in zip(v, ro, a0):
                f.write(",".join(f"{x:.6g}" for x in row) + "\n")
        print(f"saved {csv}")


# ============================================================ report
def report(lut, r, L, GM_ID, ID, VDS):
    pm = str(lut.get("TYPE", "")) == "pmos"
    vg, vd = ("VSG", "VSD") if pm else ("VGS", "VDS")
    row = lambda k, v: f"{k:<31}: {v}"
    lines = [
        "--- DEVICE SIZING RESULTS ---",
        f"Device : {lut['MODEL']} ({lut.get('TYPE', '')}, {lut.get('CORNER', '')}, "
        f"{float(lut.get('TEMP', 27)):g}C), ref W = {float(lut['W']) * 1e3:g} nm",
        f"Inputs : L = {L * 1e3:g} nm, {vd} = {VDS * 1e3:g} mV, "
        f"gm/Id = {GM_ID:g} S/A, Id = {_eng(ID)} A",
        "-" * 46,
        row(f"Required Gate Bias ({vg})", f"{r['VGS'] * 1e3:.3f} mV"),
    ]
    if np.isfinite(r["VOV"]):
        lines.append(row(f"Overdrive ({vg} - VT)", f"{r['VOV'] * 1e3:.2f} mV"))
    lines += [
        row("Effective Overdrive 2/(gm/Id)", f"{r['VEFF'] * 1e3:.2f} mV"),
        row("Synthesized Width (W)", f"{r['W']:.3g} um"),
        row("Transconductance (gm)", f"{_eng(r['GM'])} S"),
        row("Output Resistance (ro)", f"{_eng(r['RO'])} Ohm"),
        row("Intrinsic Gain (A0)", f"{r['A0']:.2f} V/V"),
        row("Current Density (Id/W)", f"{r['ID_W'] * 1e6:.2f} A/m (= uA/um)"),
    ]
    if "FT" in r:
        lines.append(row("Transit Frequency (fT)", f"{_eng(r['FT'])} Hz"))
    if "SID" in r:
        for f, sid, vn in zip(r["NOISE_F"], r["SID"], r["VN"]):
            if abs(math.log10(f) - round(math.log10(f))) < 1e-9:     # decade points only
                lines.append(row(f"Input Noise @ {_eng(f)}Hz", f"{_eng(vn)} V/rtHz  "
                                 f"(Sid = {sid:.3g} A^2/Hz)"))
    lines.append("-" * 46)
    print("\n".join(lines))


# ============================================================ CLI
def _cli():
    ap = argparse.ArgumentParser(
        description="Size a device from a gm/Id LUT and plot ro and A0 vs VDS (SVG).")
    ap.add_argument("lut", help="LUT file (.npz) from gmid_char.py")
    ap.add_argument("--L", type=float, required=True, help="channel length, um")
    ap.add_argument("--gmid", type=float, required=True, help="gm/Id (1/V)")
    ap.add_argument("--id", type=float, required=True, help="drain current (A)")
    ap.add_argument("--vds", type=float, required=True, help="operating |VDS| (V)")
    ap.add_argument("--vdd", type=float, help="optional: end of the VDS axis (V); default: end of LUT")
    ap.add_argument("--out", default="size.svg", help="SVG file (default size.svg)")
    ap.add_argument("--csv", help="optional: also write VDS, ro, A0 to this CSV file")
    a = ap.parse_args()

    lut = load_lut(a.lut)
    try:
        r = size_device(lut, a.L, a.gmid, a.id, a.vds)
    except ValueError as e:
        raise SystemExit(f"error: {e}")
    report(lut, r, a.L, a.gmid, a.id, a.vds)
    plot_size(lut, a.L, a.gmid, a.id, a.vds, r, VDD=a.vdd, out=a.out, csv=a.csv)


if __name__ == "__main__":
    _cli()

