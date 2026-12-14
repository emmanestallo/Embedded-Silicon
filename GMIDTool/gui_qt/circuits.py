"""
circuits.py -- gm/Id design of current mirrors and OTAs, one bias point per transistor.

Every transistor (or matched pair) has its own gm/Id, L, ID and VDS. Each one is sized
from its LUT exactly like the explorer does (W, VGS, gm, ro, fT, caps, noise), and the
circuit-level numbers (gain, GBW, phase margin, swing, mirror error, Rout, ...) are
built from those operating points with the usual hand-analysis formulas.

With `lock=True` the topology constraints are applied:
  * currents follow KCL (each ID is a sum of a few branch currents such as I1, I2);
    editing one ID moves its branch current, and every ID tied to it follows;
  * VDS of a diode-connected device equals its VGS;
  * VDS set by a stacked gate or by the supply (VDD minus the rest of the stack)
    is computed instead of typed.
With `lock=False` every value is free, and the same constraints are only reported
as "topology checks".

All voltages here are magnitudes measured from the rail of the input-type device
(GND for an NMOS mirror / NMOS input pair, VDD for the PMOS versions), so one set of
formulas covers both polarities; `absV()` converts to node voltages for display.

Pure numpy: usable without Qt, e.g.
    from circuits import DesignLUT, TOPOLOGIES, default_state, evaluate
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # gmid_plot.py

import numpy as np

from gmid_plot import _eng
from fastlut import FastLUT, _bracket, _blend

TWO_PI = 2.0 * math.pi
K_Q = 1.380649e-23 / 1.602176634e-19              # k/q, V/K
NAME = {"n": "NMOS", "p": "PMOS"}


# ============================================================ LUT access
class DesignLUT(FastLUT):
    """FastLUT that blends only the four (L, VDS) corners a query needs.

    The explorer works at one L, so FastLUT caches a whole slab per L. A circuit has
    devices at several lengths, which would thrash that cache (and the noise slab is
    large), so columns are built straight from the corners here.
    """

    def __init__(self, lut):
        super().__init__(lut)
        self.type = str(lut.get("TYPE", "")).lower()
        self.vmax = float(self.VDS[-1])
        temp = float(lut["TEMP"]) if "TEMP" in lut else 27.0
        self.ut = K_Q * (temp + 273.15)                  # thermal voltage kT/q
        self._grid = {}
        self._gm_w = lut["GM"] / self.W                  # for gm_at()

    def column(self, L, VDS, keys):
        bl, bv = _bracket(self.L, L), _bracket(self.VDS, VDS)
        if bl is None or bv is None:
            return None
        (i0, i1, tl), (j0, j1, tv) = bl, bv
        terms = [((1 - tl) * (1 - tv), i0, j0), ((1 - tl) * tv, i0, j1),
                 (tl * (1 - tv), i1, j0), (tl * tv, i1, j1)]
        terms = [t for t in terms if t[0] > 0]           # skip NaN corners at zero weight
        with np.errstate(invalid="ignore"):
            return {k: sum(w * self.q[k][a, :, b] for w, a, b in terms) for k in keys}

    def idw_grid(self, L, key="ID_W"):
        """ID/W (or GM/W with key="GM_W") [nVGS, nVDS] at length L, per um, NaN -> 0.
        Cached per (key, L)."""
        g = self._grid.get((key, L))
        if g is None:
            br = _bracket(self.L, L)
            if br is None:
                return None
            src = self._gm_w if key == "GM_W" else self.q[key]
            g = np.nan_to_num(_blend(src, 0, *br), nan=0.0)
            if len(self._grid) > 48:
                self._grid.clear()
            self._grid[(key, L)] = g
        return g

    def gm_at(self, L, W, vgs, vds):
        """gm of a W-um device at (VGS, VDS): bilinear on the GM grid, like id_at()."""
        return self.id_at(L, W, vgs, vds, key="GM_W")

    def id_at(self, L, W, vgs, vds, key="ID_W"):
        """Drain current of a W-um device at (VGS, VDS): bilinear on the grid, vectorized.
        VGS and VDS are clipped to the grid; VDS below the first grid point goes
        linearly to 0 A at VDS = 0."""
        vgs, vds = np.broadcast_arrays(np.asarray(vgs, float), np.asarray(vds, float))
        g = self.idw_grid(L, key)
        if g is None:
            return np.full(vgs.shape, np.nan)
        X, Y = self.VGS, self.VDS
        x, y = np.clip(vgs, X[0], X[-1]), np.clip(vds, Y[0], Y[-1])
        i = np.clip(np.searchsorted(X, x, side="right") - 1, 0, len(X) - 2)
        j = np.clip(np.searchsorted(Y, y, side="right") - 1, 0, len(Y) - 2)
        tx = (x - X[i]) / (X[i + 1] - X[i])
        ty = (y - Y[j]) / (Y[j + 1] - Y[j])
        val = ((1 - tx) * (1 - ty) * g[i, j] + (1 - tx) * ty * g[i, j + 1]
               + tx * (1 - ty) * g[i + 1, j] + tx * ty * g[i + 1, j + 1])
        if Y[0] > 0:
            val = np.where(vds < Y[0], val * np.clip(vds / Y[0], 0, 1), val)
        return W * np.where(vds <= 0, 0.0, val)

    def gmid_at(self, L, VDS, vgs):
        """gm/Id at a given VGS (L, VDS fixed): sizes a device whose VGS is set by the circuit.
        NaN outside the LUT."""
        c = self.column(L, VDS, ["GM_ID"])
        if c is None:
            return np.nan
        g = c["GM_ID"]
        ok = np.isfinite(g) & (g > 0)
        if ok.sum() < 2 or not self.VGS[ok][0] <= vgs <= self.VGS[ok][-1]:
            return np.nan
        return float(np.interp(vgs, self.VGS[ok], g[ok]))


def stack_current(lb, Lb, Wb, vgb, lc, Lc, Wc, vgc, vout, iters=48):
    """Cascode stack: bottom device (gate vgb) under a cascode (gate vgc), drain at vout.
    Solves the middle node vx by bisection (vectorized over vout). Returns (I, vx)."""
    vout = np.atleast_1d(np.asarray(vout, float))
    lo, hi = np.zeros_like(vout), vout.copy()
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        f = lb.id_at(Lb, Wb, vgb, mid) - lc.id_at(Lc, Wc, vgc - mid, vout - mid)
        up = f > 0
        hi, lo = np.where(up, mid, hi), np.where(up, lo, mid)
    vx = 0.5 * (lo + hi)
    return lb.id_at(Lb, Wb, vgb, vx), vx


def pair_sweep(lt, Lt, Wt, vgt, lp, Lp, Wp, vin, vfold, iters=48):
    """Differential pair on a tail current source, both inputs at vin (vectorized), drains at
    vfold. All voltages are distances from the pair's own rail. The tail node vs solves
    Itail(vgt, vs) = 2·Ipair(vin − vs, vfold − vs) by bisection, so a tail pushed into triode
    or a pair running out of VDS shows up as it does in the LUT.
    Returns (Itail, gm of one pair device)."""
    vin = np.atleast_1d(np.asarray(vin, float))
    lo, hi = np.zeros_like(vin), np.maximum(vin, 0.0)
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        f = lt.id_at(Lt, Wt, vgt, mid) - 2 * lp.id_at(Lp, Wp, vin - mid, vfold - mid)
        up = f > 0
        hi, lo = np.where(up, mid, hi), np.where(up, lo, mid)
    vs = 0.5 * (lo + hi)
    it = lt.id_at(Lt, Wt, vgt, vs)
    gm = np.where(vin - vs > 0, lp.gm_at(Lp, Wp, vin - vs, vfold - vs), 0.0)
    return it, gm


# ============================================================ formatting
def _ok(v):
    return v is not None and np.isfinite(v)


def fmt(v, unit=""):
    return _eng(v) + unit if _ok(v) else "—"


def fgain(a):
    if not _ok(a) or a <= 0:
        return "—"
    s = f"{a:.1f}" if a < 1e4 else _eng(a)
    return f"{s} V/V  ({20 * math.log10(a):.1f} dB)"


def fdeg(d):
    return f"{d:.1f}°" if _ok(d) else "—"


def fpct(x):
    return f"{100 * x:+.2f} %" if _ok(x) else "—"


def par(*r):
    return 1.0 / sum(1.0 / x for x in r)


# Fallbacks when the LUT has CGG but not CGS/CGD. In saturation Cgb is small and Cgd is
# mostly overlap, so Cgs is most of Cgg (the textbook 2/3 is of Cox·W·L, not of Cgg).
CGS_FRAC, CGD_FRAC = 0.8, 0.1


def cgs(o):
    if _ok(o.get("CGS")):
        return o["CGS"]
    if not _ok(o.get("CGG")):
        return np.nan
    return o["CGG"] - o["CGD"] if _ok(o.get("CGD")) else CGS_FRAC * o["CGG"]


def cgd(o):
    if _ok(o.get("CGD")):
        return o["CGD"]
    if not _ok(o.get("CGG")):
        return np.nan
    return max(o["CGG"] - o["CGS"], 0.0) if _ok(o.get("CGS")) else CGD_FRAC * o["CGG"]


def cgg(o):
    if _ok(o.get("CGG")):
        return o["CGG"]
    return o["CGS"] + o["CGD"] if _ok(o.get("CGS")) and _ok(o.get("CGD")) else np.nan


# ============================================================ topology description
class Dev:
    """One transistor (or matched group of n) in a topology.

    cur   : ID as a linear combination of branch currents, e.g. {"I1": 2} or {"I1": 1, "I2": 1}
    owner : branch current moved when this row's ID is edited (with lock on)
    gmid, Lx, vds : defaults (L = Lx * Lmin of the LUT, VDS = vds * VDD)
    """

    def __init__(self, key, role, kind, cur, owner=None, n=1, gmid=12.0, Lx=2.0, vds=0.25, role_se=None,
                 label=None, triode=False):
        self.key, self.role, self.kind, self.cur, self.n = key, role, kind, cur, n
        self.role_se = role_se or role
        self.label = label or key          # shown name; key is the state key (unique per topology)
        self.triode = triode               # biased in triode on purpose: VDS < Vdsat is expected
        self.owner = owner or next(iter(cur))
        self.gmid, self.Lx, self.vds = gmid, Lx, vds

    def cur_text(self):
        return " + ".join((f"{c:g}·{v}" if c != 1 else v) for v, c in self.cur.items())


class Metrics:
    def __init__(self):
        self.rows = []                     # (name, text, level, tip); name None = header

    def sec(self, title):
        self.rows.append((None, title, None, ""))

    def add(self, name, text, level=None, tip=""):
        self.rows.append((name, text, level, tip))


class Topology:
    key = title = short = family = ""
    vars = {}
    devs = []
    pol_names = ("NMOS input", "PMOS input")
    notes = ""
    variants = ()            # ((key, label), ...): builds, first is the default
    variant_label = "Output"
    variant_tip = "Fully differential, or single-ended with a wide-swing cascode mirror"
    title_se = notes_se = ""

    def devices(self, v=None):
        """The transistors of build v (most topologies use the same list for every build)."""
        return self.devs

    def all_devs(self):
        """Every device of every build, once (state is kept for all of them)."""
        seen = {}
        for v in [k for k, _ in self.variants] or [None]:
            for d in self.devices(v):
                seen.setdefault(d.key, d)
        return list(seen.values())

    def gmid_rules(self, v=None):
        """{device key: (fn(G, X, ctx) -> VGS, explanation)}: devices whose VGS is fixed by the
        circuit, so their gm/Id is derived (lock on) instead of chosen."""
        return {}

    def title_for(self, v):
        return self.title_se if v == "se" else self.title

    def notes_for(self, v):
        return self.notes_se if v == "se" else self.notes

    def role(self, d, v):
        return d.role_se if v == "se" else d.role

    def rules(self, v=None):
        """{device key: (fn(G, X, ctx) -> VDS, explanation)} applied with lock on, in order.
        G(k) is the VGS of device k, X(k) its VDS; v is the output build."""
        return {}

    def analyze(self, o, ctx, m):
        """Fill Metrics m and return plot data. o[key] = operating point dict."""
        raise NotImplementedError

    def diagnose(self, ev, st, ctx):
        """Text that explains why some devices could not be sized ('' = nothing to add)."""
        return ""


def other(pol):
    return "p" if pol == "n" else "n"


def absV(ctx, v):
    """Distance from the input-type rail -> node voltage."""
    return v if ctx["pol"] == "n" else ctx["VDD"] - v


def frange(ctx, a, b):
    """Range given as distances from the input rail -> 'lo … hi V' in node voltages."""
    x, y = sorted((absV(ctx, a), absV(ctx, b)))
    return f"{fmt(x, 'V')} … {fmt(y, 'V')}"


def bode_tf(f, H, a0=None, normalize=True):
    """Bode data from a complex response H(f) (any shape of transfer function). With
    normalize, H is multiplied by the sign of H(f[0]) so the phase starts near 0° (f[0]
    must then sit well below the first pole); pass normalize=False for an H whose DC value
    is already positive. The phase is unwrapped; a0 (the DC gain) labels the plot."""
    H = np.asarray(H, complex)
    if not np.all(np.isfinite(H)) or H[0] == 0:
        return None
    if normalize:
        H = H * np.sign(H[0].real or 1.0)
    mag = 20 * np.log10(np.abs(H))
    ph = np.degrees(np.unwrap(np.angle(H)))
    fu = pm = np.nan
    below = np.nonzero(mag <= 0)[0]
    if below.size and below[0] > 0:
        k = below[0]
        t = mag[k - 1] / (mag[k - 1] - mag[k])
        fu = 10 ** (math.log10(f[k - 1]) + t * (math.log10(f[k]) - math.log10(f[k - 1])))
        pm = 180 + (ph[k - 1] + t * (ph[k] - ph[k - 1]))
    a0db = 20 * math.log10(abs(a0)) if _ok(a0) and a0 else float(mag[0])
    return {"kind": "ota", "f": f, "mag": mag, "ph": ph, "fu": fu, "pm": pm, "a0db": a0db}


def noise_rows(m, o, gm_in, keys, factor=2.0):
    """Input-referred noise: factor * sum(SID_k) / gm_in^2 at a few spot frequencies."""
    if not all("SID" in o[k] for k in keys):
        return
    F = o[keys[0]]["NOISE_F"]
    lf = np.log10(F)
    tot = np.zeros(len(F))
    for k in keys:                       # SID of one device of each matched pair
        tot += np.interp(lf, np.log10(o[k]["NOISE_F"]), o[k]["SID"])
    vn = np.sqrt(factor * tot) / gm_in
    show = {0, len(F) - 1} | {int(np.argmin(np.abs(lf - math.log10(f))))
                              for f in (1e3, 1e6) if F[0] < f < F[-1]}
    m.sec("Input noise")
    for i in sorted(show):
        m.add(f"vn @ {_eng(F[i])}Hz", fmt(vn[i], "V/√Hz"),
              tip="Input-referred, from the LUT drain noise of: " + ", ".join(keys))


def mirror_plot(ctx, vout, iout, x_op, i_op):
    """Iout and Rout = 1/(dIout/dVout) vs Vout. The marker (rop) is read off the same
    curve, so it always sits on it."""
    vout, iout = np.asarray(vout), np.asarray(iout)
    with np.errstate(divide="ignore", invalid="ignore"):
        g = np.gradient(iout, vout)
        k = 9                                    # the LUT is bilinear: smooth the slope
        if g.size > 3 * k:
            gs = np.convolve(g, np.ones(k) / k, mode="same")
            g = np.concatenate([g[:k // 2], gs[k // 2:-(k // 2)], g[-(k // 2):]])
        r = np.where(g > 0, 1.0 / g, np.nan)
    x = np.array([absV(ctx, v) for v in vout])
    return {"kind": "mirror", "x": x, "i": iout, "r": r,
            "xop": absV(ctx, x_op), "iop": i_op, "rop": float(np.interp(x_op, vout, r))}


def rout_rows(m, label, formula, tip, plot):
    """The hand-formula Rout and the Rout read off the Iout-Vout curve (the plot marker)."""
    m.add(label, fmt(formula, "Ω"), tip=tip)
    curve = plot["rop"]
    off = _ok(curve) and _ok(formula) and abs(formula / curve - 1) > 0.2
    m.add("Rout from Iout–Vout slope", fmt(curve, "Ω"), "warn" if off else None,
          tip="1/(dIout/dVout) at the operating point: the marker on the Rout plot. "
              "It differs from the formula when L lies between simulated lengths (the LUT "
              "blends lengths linearly, which does not keep gds and Id consistent); "
              "simulate the L you design with to make them agree.")


# ============================================================ current mirrors
class Mirror1T(Topology):
    key, title, short, family = "mirror1", "Simple current mirror", "1T mirror", "mirror"
    pol_names = ("NMOS (sink)", "PMOS (source)")
    vars = {"Iref": 10e-6, "Iout": 10e-6}
    devs = [Dev("M1", "Reference (diode)", "in", {"Iref": 1}, gmid=10, Lx=4, vds=0.35),
            Dev("M2", "Output", "in", {"Iout": 1}, gmid=10, Lx=4, vds=0.4)]
    notes = "Iout follows M1's VGS: a different gm/Id, L or VDS on M2 shows up as mirror error."

    def rules(self, v=None):
        return {"M1": (lambda G, X, c: G("M1"), "VDS = VGS (diode-connected)")}

    def analyze(self, o, ctx, m):
        o1, o2 = o["M1"], o["M2"]
        lut = o2["lut"]
        vgs = o1["VGS"]
        i_act = float(lut.id_at(o2["L"], o2["W"], vgs, o2["VDS"]))
        err = i_act / o2["ID"] - 1
        m.sec("Currents")
        m.add("Iref", fmt(o1["ID"], "A"))
        m.add("Iout (design)", fmt(o2["ID"], "A"))
        m.add("Iout at M1's VGS", fmt(i_act, "A"),
              tip="M2 sized as designed, but driven by the VGS of M1 at M2's own VDS")
        m.add("Mirror error", fpct(err), "err" if abs(err) > 0.1 else "warn" if abs(err) > 0.02 else None)
        m.add("Iout / Iref", f"{o2['ID'] / o1['ID']:.4g}")
        m.add("W2/W1  (L2/L1)", f"{o2['W'] / o1['W']:.4g}  ({o2['L'] / o1['L']:.3g})")
        vout = np.linspace(0, min(ctx["VDD"], lut.vmax), 241)
        plot = mirror_plot(ctx, vout, lut.id_at(o2["L"], o2["W"], vgs, vout), o2["VDS"], i_act)
        m.sec("Output")
        rout_rows(m, "Rout = ro2", o2["RO"], "1/gds2 at M2's operating point", plot)
        vmin = o2["VDSAT"]
        m.add("Vout,min" if ctx["pol"] == "n" else "Vout,max", fmt(absV(ctx, vmin), "V"),
              tip="≈ Vdsat2 = max(2/(gm/Id), 4·UT), or the LUT's VDSAT if it has one")
        m.add("Vout (op. point)", fmt(absV(ctx, o2["VDS"]), "V"))
        m.sec("Input")
        m.add("Vin (diode node)", fmt(absV(ctx, vgs), "V"))
        if "CGG" in o1:
            m.add("Gate-node pole", fmt(o1["GM"] / (TWO_PI * (cgg(o1) + cgg(o2))), "Hz"), tip="gm1 / 2π(Cgg1 + Cgg2)")
        m.sec("Totals")
        m.add("Supply current", fmt(o1["ID"] + o2["ID"], "A"))
        m.add("Gate area ΣW·L", fmt((o1["W"] * o1["L"] + o2["W"] * o2["L"]) * 1e-12, "m²"))
        return plot


class _CascodeMirror(Topology):
    family = "mirror"
    pol_names = ("NMOS (sink)", "PMOS (source)")

    def gates(self, o):
        """(bottom gate, cascode gate), both from the rail."""
        raise NotImplementedError

    def common(self, o, ctx, m, extra_in=()):
        o1, o2, o4 = o["M1"], o["M2"], o["M4"]
        lb, lc = o2["lut"], o4["lut"]
        vgb, vgc = self.gates(o)
        vout_op = o2["VDS"] + o4["VDS"]
        i_act, vx = stack_current(lb, o2["L"], o2["W"], vgb, lc, o4["L"], o4["W"], vgc, vout_op)
        i_act, vx = float(i_act[0]), float(vx[0])
        err = i_act / o2["ID"] - 1
        rout = o2["RO"] + o4["RO"] + o4["GM"] * o4["RO"] * o2["RO"]
        vmin = vgc - o4["VGS"] + o4["VDSAT"]
        m.sec("Currents")
        m.add("Iref", fmt(o1["ID"], "A"))
        m.add("Iout (design)", fmt(o2["ID"], "A"))
        m.add("Iout, mirrored gates", fmt(i_act, "A"),
              tip="M2/M4 as sized, gates driven by the reference side, stack solved at Vout")
        m.add("Mirror error", fpct(err), "err" if abs(err) > 0.1 else "warn" if abs(err) > 0.02 else None)
        m.add("Iout / Iref", f"{o2['ID'] / o1['ID']:.4g}")
        vout = np.linspace(0, min(ctx["VDD"], lb.vmax + lc.vmax), 241)
        iout, _ = stack_current(lb, o2["L"], o2["W"], vgb, lc, o4["L"], o4["W"], vgc, vout)
        plot = mirror_plot(ctx, vout, iout, vout_op, i_act)
        m.sec("Output")
        rout_rows(m, "Rout ≈ gm4·ro4·ro2", rout, "ro2 + ro4 + gm4·ro4·ro2 (body effect not modelled)", plot)
        m.add("Vout,min" if ctx["pol"] == "n" else "Vout,max", fmt(absV(ctx, vmin), "V"),
              tip="cascode gate − VGS4 + Vdsat4")
        m.add("Ideal: Vdsat2 + Vdsat4", fmt(absV(ctx, o2["VDSAT"] + o4["VDSAT"]), "V"), tip="The lowest output voltage any cascode could reach")
        m.add("Vout (op. point)", fmt(absV(ctx, vout_op), "V"),
              "warn" if vout_op < vmin else None)
        m.add("Middle node", fmt(absV(ctx, vx), "V"), tip="Drain of M2, solved from the stack")
        m.sec("Input / bias")
        for name, v, *more in extra_in:               # (name, value[, level, tip])
            m.add(name, fmt(absV(ctx, v), "V"), *more)
        m.add("Cascode gate", fmt(absV(ctx, vgc), "V"))
        m.sec("Totals")
        # One current per stack: M3 is in series with M1, M4 with M2, M6 with M5 (Sooch).
        ib = o["M5"]["ID"] if "M5" in o else o["M6"]["ID"] if "M6" in o else 0.0
        tot = o1["ID"] + o2["ID"] + ib
        m.add("Supply current", fmt(tot, "A"), tip="Iref + Iout" + (" + Ib" if ib else ""))
        m.add("Gate area ΣW·L", fmt(sum(o[k]["W"] * o[k]["L"] for k in o) * 1e-12, "m²"))
        return plot


class CascodeMirror(_CascodeMirror):
    key, title, short = "cascode", "Cascode current mirror", "Cascode mirror"
    vars = {"Iref": 10e-6, "Iout": 10e-6}
    devs = [Dev("M1", "Reference, bottom (diode)", "in", {"Iref": 1}, gmid=10, Lx=4, vds=0.3),
            Dev("M2", "Output, bottom", "in", {"Iout": 1}, gmid=10, Lx=4, vds=0.3),
            Dev("M3", "Reference cascode (diode)", "in", {"Iref": 1}, gmid=12, Lx=2, vds=0.3),
            Dev("M4", "Output cascode", "in", {"Iout": 1}, gmid=12, Lx=2, vds=0.3)]
    notes = "Self-biased cascode: Vout,min = VGS1 + VGS3 − VGS4 + Vdsat4, about one VT above the wide-swing version."

    def rules(self, v=None):
        return {"M1": (lambda G, X, c: G("M1"), "VDS = VGS (diode-connected)"),
                "M3": (lambda G, X, c: G("M3"), "VDS = VGS (diode-connected)"),
                "M2": (lambda G, X, c: G("M1") + G("M3") - G("M4"), "VDS = VGS1 + VGS3 − VGS4")}

    def gates(self, o):
        return o["M1"]["VGS"], o["M1"]["VDS"] + o["M3"]["VGS"]

    def analyze(self, o, ctx, m):
        return self.common(o, ctx, m, [("Vin", o["M1"]["VDS"] + o["M3"]["VDS"])])


class WideSwingMirror(_CascodeMirror):
    key, title, short = "wideswing", "Wide-swing cascode mirror", "Wide-swing mirror"
    vars = {"Iref": 10e-6, "Iout": 10e-6, "Ib": 10e-6}
    variants = (("diode", "Single diode (M5)"), ("sooch", "Sooch (M5 triode + M6)"),
                ("res", "Resistor in reference (R)"))
    variant_label = "Bias"
    variant_tip = ("Cascode bias Vb: one diode-connected M5 (Vb = VGS5), a Sooch stack, a diode M6\n"
                   "over a triode M5 with both gates on Vb (Vb = VGS6 + VDS5), or a resistor R in the\n"
                   "reference leg between Vb and M3's drain (Vb = VGS1 + Iref·R, no bias branch)")
    _core = [Dev("M1", "Reference, bottom", "in", {"Iref": 1}, gmid=12, Lx=4, vds=0.2),
             Dev("M2", "Output, bottom", "in", {"Iout": 1}, gmid=12, Lx=4, vds=0.2),
             Dev("M3", "Reference cascode", "in", {"Iref": 1}, gmid=14, Lx=2, vds=0.2),
             Dev("M4", "Output cascode", "in", {"Iout": 1}, gmid=14, Lx=2, vds=0.3)]
    devs = _core + [Dev("M5", "Cascode bias (diode)", "in", {"Ib": 1}, gmid=5, Lx=4, vds=0.4)]
    # Sooch: M6 is matched to M3/M4, M5 runs in triode and drops the VDS that M1 and M2 get.
    # M5 is stored as "M5s" so it does not share settings with the single-diode M5.
    devs_sooch = _core + [
        Dev("M5s", "Sooch triode (gate on Vb)", "in", {"Ib": 1}, gmid=4, Lx=2, vds=0.18,
            label="M5", triode=True),
        Dev("M6", "Sooch diode (match M3, M4)", "in", {"Ib": 1}, gmid=14, Lx=2, vds=0.4)]
    title_sooch = "Wide-swing cascode mirror (Sooch bias)"
    # Resistor bias: no bias branch. Iref enters at Vb (M3/M4 gates) and flows through R into
    # M3's drain, which is M1/M2's gate. M1's VDS is the design choice and R follows from it.
    devs_res = [Dev("M1", "Reference, bottom (its VDS sets R)", "in", {"Iref": 1}, gmid=12, Lx=4, vds=0.2)] + _core[1:]
    title_res = "Wide-swing cascode mirror (resistor bias)"
    notes = ("M1's gate is tied to M3's drain; M5 sets Vb = VGS5. Choose M5 (low gm/Id or long L) so "
             "that VDS1 = VGS5 − VGS3 stays above Vdsat1.")
    notes_sooch = ("Sooch bias: M6 (diode) sits on M5, whose gate is also on Vb, so M5 is always in "
                   "triode (VGD5 = VGS6). Vb = VGS6 + VDS5. With M6 matched to M3 and M4, "
                   "VDS1 = VDS2 = VDS5: set VDS5 to the VDS you want on M1/M2 (Vdsat + margin). "
                   "M5's gm/Id (its W) follows from VGS5 = Vb.")
    notes_res = ("Resistor bias: R sits in the reference leg, between the Iref node (Vb, the M3/M4 "
                 "gates) and M3's drain (the M1/M2 gates), so Vb = VGS1 + Iref·R and no bias branch "
                 "is needed. Set VDS1 to the VDS you want on M1/M2 (Vdsat + margin); "
                 "R = (VDS1 + VGS3 − VGS1)/Iref follows. Unlike Sooch, nothing tracks M3's body "
                 "effect or R's absolute tolerance: keep margin on both sides of the R window.")

    def devices(self, v=None):
        return {"sooch": self.devs_sooch, "res": self.devs_res}.get(v, self.devs)

    def title_for(self, v):
        return {"sooch": self.title_sooch, "res": self.title_res}.get(v, self.title)

    def notes_for(self, v):
        return {"sooch": self.notes_sooch, "res": self.notes_res}.get(v, self.notes)

    def role(self, d, v):
        return d.role

    @staticmethod
    def vb(G, X, v):
        """Cascode gate voltage from the rail."""
        if v == "sooch":
            return G("M6") + X("M5s")
        if v == "res":                 # VDS1 = Vb − VGS3, with Vb = VGS1 + Iref·R
            return X("M1") + G("M3")
        return G("M5")

    def rules(self, v=None):
        vb = lambda G, X: self.vb(G, X, v)
        r = {}
        if v == "sooch":
            r["M6"] = (lambda G, X, c: G("M6"), "VDS = VGS (diode-connected); its source sits on M5's drain")
            vbt = "Vb (= VGS6 + VDS5)"
        elif v == "res":
            vbt = "VDS1 + VGS3"        # M1's VDS is chosen; R = (Vb − VGS1)/Iref follows
        else:
            r["M5"] = (lambda G, X, c: G("M5"), "VDS = VGS (diode-connected): Vb = VGS5")
            vbt = "Vb"
        if v != "res":
            r["M1"] = (lambda G, X, c: vb(G, X) - G("M3"), f"VDS = {vbt} − VGS3")
        r["M2"] = (lambda G, X, c: vb(G, X) - G("M4"), f"VDS = {vbt} − VGS4")
        r["M3"] = (lambda G, X, c: G("M1") - X("M1"), "VDS = VGS1 − VDS1 (M3 drain = M1 gate)")
        return r

    def gmid_rules(self, v=None):
        if v != "sooch":
            return {}
        return {"M5s": (lambda G, X, c: G("M6") + X("M5s"),
                        "VGS5 = Vb = VGS6 + VDS5 (gate on Vb): gm/Id, and so W, follows")}

    def gates(self, o):
        if "M6" in o:
            return o["M1"]["VGS"], o["M6"]["VGS"] + o["M5s"]["VDS"]
        if "M5" in o:
            return o["M1"]["VGS"], o["M5"]["VGS"]
        return o["M1"]["VGS"], o["M1"]["VDS"] + o["M3"]["VGS"]     # resistor bias

    def analyze(self, o, ctx, m):
        o1, o3 = o["M1"], o["M3"]
        sooch, res = "M6" in o, "M5" not in o and "M6" not in o
        vb = self.gates(o)[1]
        o2, o4 = o["M2"], o["M4"]
        # M1 and M2 saturated: VDS1 = Vb − VGS3 ≥ Vdsat1 and VDS2 = Vb − VGS4 ≥ Vdsat2
        vb_min = max(o3["VGS"] + o1["VDSAT"], o4["VGS"] + o2["VDSAT"])
        vb_max = o1["VGS"] + o3["VGS"] - o3["VDSAT"]         # M3 saturated: VDS3 = VGS1 − VDS1 ≥ Vdsat3
        bad = "err" if not vb_min <= vb <= vb_max else None
        if res:
            rows = [("Vin = Vb = VGS1 + Iref·R", vb, bad,
                     "Iref enters here, Iref·R above VGS1 (Vin = VGS1 with the other two biases), so "
                     "the Iref source has that much less headroom. Must lie between Vb min and Vb max"),
                    ("M1/M2 gates = VGS1", o1["VGS"], None, "M3's drain, one Iref·R below Vb")]
        else:
            rows = [("Vin = VGS1", o1["VGS"]),
                    ("Vb = VGS6 + VDS5" if sooch else "Vb = VGS5", vb, bad, "Must lie between Vb min and Vb max")]
        rows += [("Vb min", vb_min, None,
                  "max(VGS3 + Vdsat1, VGS4 + Vdsat2): below this, M1 or M2 leaves saturation. The two "
                  "differ when M4's current density differs from M3's"),
                 ("Vb max (VGS1 + VGS3 − Vdsat3)", vb_max, "err" if vb_max <= vb_min else None,
                 "Above this, M3 leaves saturation (its drain is M1's gate, at VGS1)")]
        plot = self.common(o, ctx, m, rows)
        if sooch:
            o5, o6 = o["M5s"], o["M6"]
            m.sec("Sooch bias")
            d36 = o6["VGS"] - o3["VGS"]
            m.add("VDS1 − VDS5 = VGS6 − VGS3", fmt(d36, "V"), "warn" if abs(d36) > 10e-3 else None,
                  tip="Zero when M6 is matched to M3 (same gm/Id, L and current density): then M1 "
                      "and M2 get exactly the VDS that M5 drops")
            marg = min(o1["VDS"] - o1["VDSAT"], o2["VDS"] - o2["VDSAT"])
            m.add("M1/M2 margin (min VDS − Vdsat)", fmt(marg, "V"), "err" if marg < 0 else None,
                  tip="Worse of VDS1 − Vdsat1 and VDS2 − Vdsat2 at the solved VDS (both ≈ VDS5 when "
                      "M6 matches M3/M4). The course suggests some 100 mV of margin")
            m.add("VGD5 = VGS6 (triode)", fmt(o6["VGS"], "V"),
                  tip="M5's gate is on Vb and its drain one VGS6 lower, so it cannot saturate")
            ratio = (o6["W"] / o6["L"]) / (o5["W"] / o5["L"])
            m.add("(W/L)6 / (W/L)5", f"{ratio:.2f}",
                  tip="Square law, zero margin, equal Vov, no body effect: 3. With margin and body "
                      "effect it is larger (the course notes m > 4 in practice). M5 is in triode, so "
                      "VDS5 follows W5: ΔVDS5/VDS5 ≈ −(Vov6 + VDS5/2)/(Vov6 + VDS5)·ΔW5/W5 "
                      "(−0.75× at zero margin). If you round W5 to a unit multiple, round down: VDS5 "
                      "rises and so does the M1/M2 margin")
            m.add("Bias branch current", fmt(o6["ID"], "A"))
        if res:
            self._res_rows(o, m, vb, vb_min, vb_max)
        return plot

    @staticmethod
    def _res_rows(o, m, vb, vb_min, vb_max):
        o1, o2, o3 = o["M1"], o["M2"], o["M3"]
        iref, vgs1 = o1["ID"], o1["VGS"]
        R = (vb - vgs1) / iref
        rmin, rmax = (vb_min - vgs1) / iref, (vb_max - vgs1) / iref
        m.sec("Resistor bias")
        m.add("R = (VDS1 + VGS3 − VGS1) / Iref", fmt(R, "Ω") if R > 0 else "≤ 0",
              "err" if R <= 0 else None,
              tip="From the VDS1 you chose. R ≤ 0 means VGS3 + VDS1 < VGS1: the cascode gate would "
                  "have to sit below M1's gate. Raise VDS1, lower M1's gm/Id or raise M3's")
        m.add("Iref·R", fmt(vb - vgs1, "V"), tip="Vb − VGS1: the drop across R")
        win = (f"{fmt(max(rmin, 0.0), 'Ω')} … {fmt(rmax, 'Ω')}" if rmax > max(rmin, 0.0) else "none")
        m.add("R window (all saturated)", win, "err" if win == "none" else None,
              tip="R from (Vb min − VGS1)/Iref (M1 or M2 leaves saturation below it) to "
                  "(Vb max − VGS1)/Iref (M3 leaves saturation above it). Iref fixes every VGS, so "
                  "R only moves Vb, one Iref·ΔR for one ΔR")
        if R > 0:
            lo, hi = max(rmin / R - 1, -1.0), rmax / R - 1
            worst = min(-lo, hi)
            m.add("R tolerance before a device leaves sat.", f"{100 * lo:+.0f} % … {100 * hi:+.0f} %",
                  "err" if worst < 0 else "warn" if worst < 0.2 else None,
                  tip="The R window relative to R: how far R can move before M1/M2 (low end) or M3 "
                      "(high end) leave saturation. Both ends of one sign mean R is already outside "
                      "the window. Poly resistors spread some ±15–25 % in absolute value, and "
                      "Iref·R moves with it, unless Iref is itself made with a matched resistor "
                      "(e.g. a VBE/R or ΔVBE/R reference), in which case Iref·R tracks. The LUT has "
                      "no body effect: M3/M4 sit at VSB = VDS1, so in silicon VGS3 is some tens of mV "
                      "higher and VDS1 lower by the same amount (eats into the − side)")
        marg = min(o1["VDS"] - o1["VDSAT"], o2["VDS"] - o2["VDSAT"])
        m.add("M1/M2 margin (min VDS − Vdsat)", fmt(marg, "V"), "err" if marg < 0 else None,
              tip="Worse of VDS1 − Vdsat1 and VDS2 − Vdsat2")
        m3 = o3["VDS"] - o3["VDSAT"]
        m.add("M3 margin (VDS3 − Vdsat3)", fmt(m3, "V"), "err" if m3 < 0 else None,
              tip="VDS3 = VGS1 − VDS1 = VGS3 − Iref·R: a larger R starves M3")
        m.add("Bias branch current", "0 (self-biased)", tip="Iref sets Vb through R: no extra branch")


# ============================================================ OTAs
def _common_ota_rows(m, ctx, a0, gm1, rout, plot, sr, extra_freq=(), sr_tip="", gm_eff=None,
                     model_tip=None):
    m.sec("Gain")
    m.add("DC gain A0", fgain(a0))
    m.add("Gm = gm1", fmt(gm1, "S"))
    if gm_eff is not None:
        m.add(*gm_eff)
    if rout is not None:
        m.add("Rout", fmt(rout, "Ω"))
    m.sec("Frequency")
    for row in extra_freq:
        m.add(*row)
    if plot:
        nocap = ("The LUTs have no Cgg/Cgs/Cgd, so only the external capacitors (CL, and Cc in the "
                 "two-stage) are counted: optimistic. ") if plot.get("nocaps") else ""
        m.add("Unity-gain freq.", fmt(plot["fu"], "Hz"), "warn" if nocap else None,
              tip=nocap + "Where the response crosses 0 dB. " + (model_tip or SS_TIP))
        pm = plot["pm"]
        lvl = None if not _ok(pm) else "err" if pm < 45 else "warn" if pm < 60 else None
        tip = model_tip or SS_TIP
        if nocap:
            lvl = lvl or "warn"
            tip = nocap + tip
        m.add("Phase margin", fdeg(pm), lvl, tip=tip)
    m.add("Slew rate", fmt(sr, "V/s"), tip=sr_tip)


def sr_text(se):
    """Tooltip for 2·I1/Cout in the telescopic and folded-cascode builds."""
    if se:
        return "2·I1 / Cout: the mirror brings the whole tail current to the output"
    return "Differential output: 2·I1 / Cout. Each output slews at I1 / Cout."


def cm_rows(m, ctx, vicm, lo, hi, tip, olo, ohi, oop, otip, se, swing_k):
    """Common-mode / signal-range rows. Every limit uses Vov = Vdsat (see vdsat()); values are distances
    from the input-pair rail, converted to node voltages for display."""
    note = cm_note(ctx)
    m.sec("Common mode / signal range")
    m.add("Input CM range", frange(ctx, lo, hi), "err" if hi <= lo else None, tip=tip + note)
    m.add("ICMR width", fmt(hi - lo, "V"), "err" if hi <= lo else None)
    out = not (lo - 1e-6 <= vicm <= hi + 1e-6)
    m.add("Vicm (op. point)", fmt(absV(ctx, vicm), "V"), "err" if out else None,
          tip="VDS(tail) + VGS1: the input CM the chosen VDS values imply" + ("; outside the range" if out else ""))
    out_rows(m, ctx, olo, ohi, oop, otip, se, swing_k, note)


def cm_note(ctx):
    return ("  Vov = Vdsat = max(2/(gm/Id), 4·UT), or the LUT's VDSAT if it has one."
            + ("  PMOS input: distances measured down from VDD." if ctx["pol"] == "p" else ""))


def out_rows(m, ctx, olo, ohi, oop, otip, se, swing_k, note):
    """Output range / swing / output DC rows (second half of cm_rows)."""
    m.add("Output range" if se else "Output CM range", frange(ctx, olo, ohi),
          "err" if ohi <= olo else None, tip=otip + note)
    m.add("Swing (pk-pk)" if se else "Diff. swing (pk-pk)", fmt(swing_k * (ohi - olo), "V"),
          "err" if ohi <= olo else None, tip="ohi − olo" if se else "2·(each output's range)")
    o_out = not (olo - 1e-6 <= oop <= ohi + 1e-6)
    m.add("Vout DC (op. point)" if se else "Vout CM (op. point)", fmt(absV(ctx, oop), "V"),
          "err" if o_out else None)


def cascode_node(cas, rnode, cnode):
    """Node where a signal current enters a cascode's source (folding node, telescopic M3
    source, mirror-cascode source). Returns (k, pole in Hz).

    With the cascode's drain held at AC ground (the output is, near fu, by Cout; and the
    Norton/short-circuit current is what multiplies Rout), its source takes g' = gm + 1/ro.
    The node's own resistance rnode takes the rest, so the cascode passes
    k = g' / (g' + 1/rnode) of the current, with one pole at (g' + 1/rnode) / 2πCnode.
    Body effect (gmb) is not in the LUT and not included."""
    g = cas["GM"] + 1 / cas["RO"]
    return g / (g + 1 / rnode), (g + 1 / rnode) / (TWO_PI * cnode)


def ss_response(f, o, devs, out, caps=(), res=()):
    """Small-signal Vout/Vid (complex, one value per frequency in f) of a transistor network,
    solved node by node: every device contributes gm·vgs, 1/ro, Cgs and Cgd from its op point
    (the small-signal model is the same for NMOS and PMOS in magnitudes). Junction caps and
    gmb are not in the LUT and are left out; a missing Cgs/Cgd counts as zero.

    devs : (op key, drain, gate, source) per device. Node "0" is AC ground (either rail),
           "inp" / "inn" are the inputs at +½ / −½ of Vid.
    out  : output node, or (node+, node−) for a differential output.
    caps : extra capacitors, (node, C) to ground (e.g. the load) or (node, node, C).
    res  : extra resistors, (node, node, R), e.g. a Miller nulling resistor.
    f = None returns the node matrices (G, C) instead, Y(s) = G + s·C."""
    nodes = sorted(({n for _, d, g, s in devs for n in (d, g, s)}
                    | {n for e in (*caps, *res) for n in e[:-1]}) - {"0", "inp", "inn"})
    ix = {n: k for k, n in enumerate(nodes)}
    vin = {"0": 0.0, "inp": 0.5, "inn": -0.5}
    N = len(nodes)
    G, C = np.zeros((N, N)), np.zeros((N, N))
    bG, bC = np.zeros(N), np.zeros(N)

    def admit(M, b, a, c, y):                   # y between nodes a and c
        for p, q in ((a, c), (c, a)):
            if p in ix:
                M[ix[p], ix[p]] += y
                if q in ix:
                    M[ix[p], ix[q]] -= y
                else:
                    b[ix[p]] += y * vin[q]

    for k, d, g, s in devs:
        op = o[k]
        gm = op["GM"]
        for node, sg in ((d, 1.0), (s, -1.0)):  # gm·(vg − vs) flows from drain to source
            if node in ix:
                for c, cs in ((g, 1.0), (s, -1.0)):
                    if c in ix:
                        G[ix[node], ix[c]] += sg * cs * gm
                    else:
                        bG[ix[node]] -= sg * cs * gm * vin[c]
        admit(G, bG, d, s, 1 / op["RO"])
        admit(C, bC, g, s, float(np.nan_to_num(cgs(op))))
        admit(C, bC, g, d, float(np.nan_to_num(cgd(op))))
    for e in caps:
        admit(C, bC, e[0], e[1] if len(e) == 3 else "0", e[-1])
    for a, c, r in res:
        admit(G, bG, a, c, 1 / r)
    if f is None:
        return G, C
    w = TWO_PI * np.asarray(f, float)
    Y = G[None] + 1j * w[:, None, None] * C[None]
    rhs = (bG[None] + 1j * w[:, None] * bC[None])[..., None]
    v = np.linalg.solve(Y, rhs)[..., 0]
    if isinstance(out, tuple):
        return v[:, ix[out[0]]] - v[:, ix[out[1]]]
    return v[:, ix[out]]


def ss_plot(o, devs, out, caps, p1, corners, res=()):
    """(DC gain, Bode data) of ss_response. The grid runs from 1/30 of the slowest pole of
    the network (eigenvalues of G⁻¹C, so it does not depend on a hand estimate being right)
    to 30× the highest of the hand corners and the gain-bandwidth A0·p_slow. The phase is
    referred to the sign of the DC gain, so a grid that starts past a pole cannot flip it."""
    try:
        h0 = complex(ss_response([0.0], o, devs, out, caps, res)[0])
        G, C = ss_response(None, o, devs, out, caps, res)
        lam = np.linalg.eigvals(np.linalg.solve(G, C))          # poles at s = −1/λ
        lam = np.abs(lam[np.abs(lam) > 1e-30])
        pslow = 1 / (TWO_PI * lam.max()) if lam.size else np.nan
    except (np.linalg.LinAlgError, KeyError, ZeroDivisionError, ValueError):
        return np.nan, None
    a0 = abs(h0.real)
    if not (_ok(a0) and a0 > 0):
        return np.nan, None
    lo = [x for x in (p1, pslow) if _ok(x) and x > 0]
    if not lo:
        return a0, None
    hi = [x for x in (*corners, a0 * pslow if _ok(pslow) else None, *lo) if _ok(x) and x > 0]
    f = np.logspace(math.log10(min(lo) / 30), math.log10(min(max(hi) * 30, 1e13)), 600)
    H = ss_response(f, o, devs, out, caps, res) * np.sign(h0.real)
    plot = bode_tf(f, H, a0, normalize=False)
    if plot is not None:
        plot["nocaps"] = not any(_ok(cgs(o[k])) or _ok(cgd(o[k])) for k, *_ in devs)
    return a0, plot


def cascode_net(se, top, bottom):
    """Netlist (for ss_response) of the cascoded output stage shared by the folded cascode,
    telescopic and rail-to-rail OTAs: top/bottom = (keys of the input-side current source,
    cascode) / (opposite cascode, current source); nodes T1/T2 between the top pair, B1/B2
    between the bottom pair, outputs O1/O2. Single-ended: the bottom current sources' gates
    sit on O1 (node X, wide-swing mirror) and the output is O2."""
    g = "O1" if se else "0"
    (src, cas_t), (cas_b, snk) = top, bottom
    net = [(cas_t, "O1", "0", "T1"), (cas_t, "O2", "0", "T2"),
           (cas_b, "O1", "0", "B1"), (cas_b, "O2", "0", "B2"),
           (snk, "B1", g, "0"), (snk, "B2", g, "0")]
    if src:
        net += [(src, "T1", "0", "0"), (src, "T2", "0", "0")]
    return net


def pair_net(tail, pair, n1, n2, s):
    """Input pair with its tail: M1 on Vin+ (drain n1), M2 on Vin− (drain n2), source node s."""
    return [(tail, s, "0", "0"), (pair, n1, "inp", s), (pair, n2, "inn", s)]


def ota_out(se, CL):
    """Output node(s) and load for ss_response: O2 alone, or O2 − O1 with CL on both."""
    return ("O2", [("O2", CL)]) if se else (("O2", "O1"), [("O2", CL), ("O1", CL)])


MIRROR_NOTE = ("First-order estimate: the mirror loop (X → current source → cascode source → X) also "
               "contains the cascode-source pole, so the real pair can sit well away from this value "
               "and be complex. The Bode plot uses the full solve.")

SS_TIP = ("From a node-by-node small-signal solve of the whole transistor network (gm, ro, Cgs, Cgd "
          "of every device from the LUT, input Cgd feedforward included). Junction caps and gmb "
          "are not in the LUT. The pole rows above are hand estimates of the same network.")


def gm_eff_tip(dev, node):
    return (f"A0 / Rout: the share of the input pair's signal current that reaches the output. Most of "
            f"the loss is at the {node}: k ≈ g′/(g′ + 1/r), g′ = gm + 1/ro of {dev} (its source "
            f"conductance with the drain at AC ground), r = the node's own resistance. "
            f"GBW = Gm,eff/2πCout.")


class Telescopic(Topology):
    key, short, family = "telescopic", "Telescopic OTA", "ota"
    title = "Telescopic cascode OTA (fully differential)"
    title_se = "Telescopic cascode OTA (single-ended, wide-swing mirror load)"
    variants = (("diff", "Fully differential"), ("se", "Single-ended (wide-swing)"))
    vars = {"I1": 10e-6}
    devs = [Dev("M0", "Tail current source", "in", {"I1": 2}, gmid=10, Lx=4, vds=0.18),
            Dev("M1,2", "Input pair", "in", {"I1": 1}, n=2, gmid=15, Lx=2, vds=0.2),
            Dev("M3,4", "Input-side cascode", "in", {"I1": 1}, n=2, gmid=15, Lx=2, vds=0.2),
            Dev("M5,6", "Load cascode", "comp", {"I1": 1}, n=2, gmid=12, Lx=2, vds=0.2,
                role_se="Mirror cascode"),
            Dev("M7,8", "Load current source", "comp", {"I1": 1}, n=2, gmid=10, Lx=4, vds=0.22,
                role_se="Mirror (gates on node X)")]
    notes = "Fully differential output; the CMFB loop that sets the output CM is not modelled."
    notes_se = ("Single-ended: the load is a wide-swing cascode mirror. M7,8 gates sit on node X "
                "(M5's drain), M5,6 gates on the bias Vbp2, so VDS7 is set by Vbp2 and the output "
                "keeps one Vdsat of headroom per device. Output DC = VDD − VSG7.")

    def rules(self, v=None):
        r = {}
        if v == "se":
            r["M5,6"] = (lambda G, X, c: G("M7,8") - X("M7,8"),
                         "VDS = VGS7 − VDS7 (wide-swing mirror: M7,8 gates on M5's drain)")
        r["M1,2"] = (lambda G, X, c: c["VDD"] - X("M0") - X("M3,4") - X("M5,6") - X("M7,8"),
                     "VDS = VDD − (VDS0 + VDS3 + VDS5 + VDS7): the stack closes on the input pair")
        return r

    def analyze(self, o, ctx, m):
        t, i, nc, pc, pl = (o[k] for k in ("M0", "M1,2", "M3,4", "M5,6", "M7,8"))
        VDD, CL, se = ctx["VDD"], ctx["CL"], ctx.get("variant") == "se"
        gm1 = i["GM"]
        rdn = nc["RO"] + i["RO"] + nc["GM"] * nc["RO"] * i["RO"]
        rup = pc["RO"] + pl["RO"] + pc["GM"] * pc["RO"] * pl["RO"]
        rout = par(rup, rdn)
        kt, p2 = cascode_node(nc, i["RO"], cgs(nc) + cgd(i))
        kb, p3 = cascode_node(pc, pl["RO"], cgs(pc) + cgd(pl))
        cout = CL + np.nan_to_num(cgd(nc)) + np.nan_to_num(cgd(pc))
        p1 = 1 / (TWO_PI * rout * cout)
        pm_ = pl["GM"] / (TWO_PI * (2 * cgg(pl) + cgd(pc) + cgd(nc))) if se else None
        net = pair_net("M0", "M1,2", "T1", "T2", "S") + cascode_net(se, (None, "M3,4"), ("M5,6", "M7,8"))
        out, load = ota_out(se, CL)
        a0, plot = ss_plot(o, net, out, load, p1, [p2, p3, pm_, kt * gm1 / (TWO_PI * cout)])
        if not _ok(a0):
            a0 = kt * gm1 * rout
        gme = a0 / rout
        gbw = gme / (TWO_PI * cout)
        freq = [("GBW = Gm,eff/2πCout", fmt(gbw, "Hz"), None, "Cout = CL + Cgd3 + Cgd5"),
                ("Dominant pole", fmt(p1, "Hz")),
                ("Pole, M3 source", fmt(p2, "Hz"), None,
                 "(gm3 + 1/ro3 + 1/ro1) / 2π(Cgs3 + Cgd1). On both halves of the signal path.")]
        if se:
            freq += [("Mirror pole, node X", fmt(pm_, "Hz"), None,
                      "gm7 / 2π(2·Cgg7 + Cgd5 + Cgd3). Mirrored half only. " + MIRROR_NOTE),
                     ("Pole, M6 source", fmt(p3, "Hz"), None,
                      "(gm5 + 1/ro5 + 1/ro7) / 2π(Cgs5 + Cgd7), at the M5 and M6 sources. M5's sits "
                      "inside the mirror loop, M6's in series with the mirrored half.")]
        else:
            freq.append(("M5 source (pole–zero pair)", fmt(p3, "Hz"), None,
                         "(gm5 + 1/ro5 + 1/ro7) / 2π(Cgs5 + Cgd7). In the differential build this "
                         "node's pole is cancelled by a zero at the same frequency, so it does not shape the gain."))
        sr = 2 * i["ID"] / cout
        _common_ota_rows(m, ctx, a0, gm1, rout, plot, sr, freq, sr_text(se),
                         ("Gm,eff = A0/Rout", fmt(gme, "S"), None,
                          f"{gme / gm1:.4f}·gm1. " + gm_eff_tip("M3", "M3 source (r = ro1)")), SS_TIP)
        x = {k: o[k]["VDS"] for k in o}
        lo, hi = x["M0"] + x["M1,2"] + nc["VDSAT"], VDD - x["M7,8"] - pc["VDSAT"]
        oop = VDD - pl["VGS"] if se else x["M0"] + x["M1,2"] + x["M3,4"]
        cm_rows(m, ctx, x["M0"] + i["VGS"], t["VDSAT"] + i["VGS"], x["M0"] + x["M1,2"] - i["VDSAT"] + i["VGS"],
                "Min = Vov0 + VGS1 (tail at the edge of saturation). Max = VD1 − Vov1 + VGS1, with "
                "VD1 = VDS0 + VDS1 pinned by the cascode gate Vbn − VGS3.",
                lo, hi, oop,
                "Min = VDS0 + VDS1 + Vov3, max = VDD − VDS7 − Vov5 (gates of M3 and M5 held by their biases)."
                + (" Output DC sits at node X = VDD − VSG7." if se else ""), se, 1 if se else 2)
        slack = VDD - sum(x.values())
        m.add("Stack ΣVDS", f"{fmt(sum(x.values()), 'V')}  ({fmt(slack, 'V')} spare)",
              "err" if slack < -1e-3 else None)
        m.sec("Bias voltages")
        m.add("Gate M0", fmt(absV(ctx, t["VGS"]), "V"))
        m.add("Gate M3,4", fmt(absV(ctx, x["M0"] + x["M1,2"] + nc["VGS"]), "V"))
        m.add("Gate M5,6", fmt(absV(ctx, VDD - x["M7,8"] - pc["VGS"]), "V"),
              tip="Vbp2: in the wide-swing build it sets VDS7" if se else "")
        m.add("Gate M7,8" + (" (node X)" if se else ""), fmt(absV(ctx, VDD - pl["VGS"]), "V"))
        m.sec("Power")
        m.add("Supply current", fmt(t["ID"], "A"))
        m.add("Power", fmt(VDD * t["ID"], "W"), tip="Bias generation not included")
        noise_rows(m, o, gm1, ["M1,2", "M7,8"])
        return plot


class FoldedCascode(Topology):
    key, short, family = "folded", "Folded cascode", "ota"
    title = "Folded-cascode OTA (fully differential)"
    title_se = "Folded-cascode OTA (single-ended, wide-swing mirror)"
    variants = (("diff", "Fully differential"), ("se", "Single-ended (wide-swing)"))
    vars = {"I1": 10e-6, "I2": 10e-6}
    devs = [Dev("M0", "Tail current source", "in", {"I1": 2}, gmid=10, Lx=4, vds=0.2),
            Dev("M1,2", "Input pair", "in", {"I1": 1}, n=2, gmid=15, Lx=2, vds=0.55),
            Dev("M3,4", "Folding current source", "comp", {"I1": 1, "I2": 1}, owner="I2", n=2,
                gmid=10, Lx=4, vds=0.25),
            Dev("M5,6", "Folded cascode", "comp", {"I2": 1}, n=2, gmid=15, Lx=2, vds=0.25),
            Dev("M7,8", "Sink cascode", "in", {"I2": 1}, n=2, gmid=15, Lx=2, vds=0.25,
                role_se="Mirror cascode"),
            Dev("M9,10", "Sink current source", "in", {"I2": 1}, n=2, gmid=10, Lx=4, vds=0.25,
                role_se="Mirror (gates on node X)")]
    notes = ("I1 = input-pair branch, I2 = cascode branch; M3,4 carry I1 + I2. Fully differential "
             "output, CMFB not modelled.")
    notes_se = ("Single-ended: the folded branches end in a wide-swing cascode mirror. M9,10 gates "
                "sit on node X (M7's drain), M7,8 gates on the bias Vbn2, so VDS9 is set by Vbn2 and "
                "Vout,min = VDS10 + Vdsat8. I1 = input branch, I2 = cascode branch.")

    def rules(self, v=None):
        r = {}
        if v == "se":
            r["M7,8"] = (lambda G, X, c: G("M9,10") - X("M9,10"),
                         "VDS = VGS9 − VDS9 (wide-swing mirror: M9,10 gates on M7's drain)")
        r["M1,2"] = (lambda G, X, c: c["VDD"] - X("M0") - X("M3,4"),
                     "VDS = VDD − VDS0 − VDS3 (M1 drain is the folding node)")
        r["M5,6"] = (lambda G, X, c: c["VDD"] - X("M3,4") - X("M7,8") - X("M9,10"),
                     "VDS = VDD − (VDS3 + VDS7 + VDS9): the output stack closes on M5,6")
        return r

    def analyze(self, o, ctx, m):
        t, i, fs, fc, sc, ss = (o[k] for k in ("M0", "M1,2", "M3,4", "M5,6", "M7,8", "M9,10"))
        VDD, CL, se = ctx["VDD"], ctx["CL"], ctx.get("variant") == "se"
        gm1 = i["GM"]
        rfold = par(fs["RO"], i["RO"])
        rup = fc["RO"] + rfold + fc["GM"] * fc["RO"] * rfold
        rdn = sc["RO"] + ss["RO"] + sc["GM"] * sc["RO"] * ss["RO"]
        rout = par(rup, rdn)
        kt, p2 = cascode_node(fc, rfold, cgs(fc) + cgd(fs) + cgd(i))
        kb, p3 = cascode_node(sc, ss["RO"], cgs(sc) + cgd(ss))
        cout = CL + np.nan_to_num(cgd(fc)) + np.nan_to_num(cgd(sc))
        p1 = 1 / (TWO_PI * rout * cout)
        pm_ = ss["GM"] / (TWO_PI * (2 * cgg(ss) + cgd(sc) + cgd(fc))) if se else None
        net = pair_net("M0", "M1,2", "T1", "T2", "S") + cascode_net(se, ("M3,4", "M5,6"), ("M7,8", "M9,10"))
        out, load = ota_out(se, CL)
        a0, plot = ss_plot(o, net, out, load, p1, [p2, p3, pm_, kt * gm1 / (TWO_PI * cout)])
        if not _ok(a0):
            a0 = kt * gm1 * rout
        gme = a0 / rout
        gbw = gme / (TWO_PI * cout)
        freq = [("GBW = Gm,eff/2πCout", fmt(gbw, "Hz"), None, "Cout = CL + Cgd5 + Cgd7"),
                ("Dominant pole", fmt(p1, "Hz")),
                ("Pole, folding node", fmt(p2, "Hz"), None,
                 "(gm5 + 1/ro5 + 1/(ro3‖ro1)) / 2π(Cgs5 + Cgd3 + Cgd1). On both halves of the signal path.")]
        if se:
            freq += [("Mirror pole, node X", fmt(pm_, "Hz"), None,
                      "gm9 / 2π(2·Cgg9 + Cgd7 + Cgd5). Mirrored half only. " + MIRROR_NOTE),
                     ("Pole, M8 source", fmt(p3, "Hz"), None,
                      "(gm7 + 1/ro7 + 1/ro9) / 2π(Cgs7 + Cgd9), at the M7 and M8 sources. M7's sits "
                      "inside the mirror loop, M8's in series with the mirrored half.")]
        else:
            freq.append(("M7 source (pole–zero pair)", fmt(p3, "Hz"), None,
                         "(gm7 + 1/ro7 + 1/ro9) / 2π(Cgs7 + Cgd9). In the differential build this "
                         "node's pole is cancelled by a zero at the same frequency, so it does not shape the gain."))
        # Slewing: one side gets the whole tail, 2·I1. Its cascode carries I2 − I1 and cuts off
        # when I2 < I1, so the output slews at (I1 + I2)/Cout instead of 2·I1/Cout (both builds).
        sr = min(2 * i["ID"], i["ID"] + fc["ID"]) / cout
        _common_ota_rows(m, ctx, a0, gm1, rout, plot, sr, freq,
                         sr_text(se) + " Folded cascode: min(2·I1, I1 + I2) / Cout, since the starved "
                         "side's cascode cuts off when I2 < I1.",
                         ("Gm,eff = A0/Rout", fmt(gme, "S"), None,
                          f"{gme / gm1:.4f}·gm1. " + gm_eff_tip("M5", "folding node (r = ro3‖ro1)")), SS_TIP)
        if fc["ID"] < i["ID"]:
            m.add("Slewing", "I2 < I1: the cascode cuts off while slewing", "warn",
                  tip="The slew rate drops to (I1 + I2) / Cout")
        x = {k: o[k]["VDS"] for k in o}
        m.sec("Signal range")
        lo, hi = x["M9,10"] + sc["VDSAT"], VDD - x["M3,4"] - fc["VDSAT"]
        oop = ss["VGS"] if se else x["M9,10"] + x["M7,8"]
        cm_rows(m, ctx, x["M0"] + i["VGS"], t["VDSAT"] + i["VGS"], VDD - x["M3,4"] - i["VDSAT"] + i["VGS"],
                "Min = Vov0 + VGS1. Max = (VDD − VSD3) − Vov1 + VGS1: the folding node sets M1's drain, "
                "so the upper end can pass the rail.",
                lo, hi, oop,
                "Min = VDS9 + Vov7, max = VDD − VSD3 − Vov5."
                + (" Wide-swing mirror: VDS9 is set by Vbn2; output DC sits at node X = VGS9." if se else ""),
                se, 1 if se else 2)
        s_in = x["M0"] + x["M1,2"] + x["M3,4"]
        s_out = x["M3,4"] + x["M5,6"] + x["M7,8"] + x["M9,10"]
        m.add("Input stack ΣVDS", f"{fmt(s_in, 'V')}  ({fmt(VDD - s_in, 'V')} spare)",
              "err" if s_in > VDD + 1e-3 else None)
        m.add("Output stack ΣVDS", f"{fmt(s_out, 'V')}  ({fmt(VDD - s_out, 'V')} spare)",
              "err" if s_out > VDD + 1e-3 else None)
        m.sec("Bias voltages")
        m.add("Gate M0", fmt(absV(ctx, t["VGS"]), "V"))
        m.add("Gate M3,4", fmt(absV(ctx, VDD - fs["VGS"]), "V"))
        m.add("Gate M5,6", fmt(absV(ctx, VDD - x["M3,4"] - fc["VGS"]), "V"))
        m.add("Gate M7,8", fmt(absV(ctx, x["M9,10"] + sc["VGS"]), "V"),
              tip="Vbn2: in the wide-swing build it sets VDS9" if se else "")
        m.add("Gate M9,10" + (" (node X)" if se else ""), fmt(absV(ctx, ss["VGS"]), "V"))
        m.sec("Power")
        m.add("Supply current", fmt(2 * fs["ID"], "A"))
        m.add("Power", fmt(VDD * 2 * fs["ID"], "W"), tip="Bias generation not included")
        noise_rows(m, o, gm1, ["M1,2", "M3,4", "M9,10"])
        return plot


def r2r_slew(i3, tn, tp, se):
    """Large-signal output current of the rail-to-rail folded cascode, (positive, negative),
    from KCL with each branch clipped at zero (a cascode that would need negative current
    cuts off, and the input device feeding it is starved instead).

    i3 = current of each top folding source (M3, M4); tn, tp = NMOS / PMOS tail currents.
    M1n and M1p share Vin+ and the left folding nodes. Single-ended: the bottom mirror
    follows the left branch, I9 = I5 + Id1p and I10 = I9. Fully differential: the bottom
    sinks stay at the quiescent current the CMFB set, I3 − tn/2 + tp/2.
    Single-ended: (Iout with Vin+ high, |Iout| with Vin+ low); slew rate = min / Cout.
    Differential: (Io+ with Vin+ high, |Io−| with Vin+ high, which by symmetry is the
    |Io+| of Vin+ low); the differential slew rate is their sum / Cout."""
    if se:
        i5 = max(i3 - tn, 0.0)                      # Vin+ high: M1n takes tn, M2p takes tp
        ipos = i3 - max(i5 - tp, 0.0)               # I6 = I4; I8 = I10 − tp, I10 = I9 = I5
        ineg = max(i3 - tn, 0.0) - (i3 + tp)        # Vin+ low: I6 = I4 − tn; I8 = I9 = I3 + tp
        return ipos, -ineg
    ib = i3 - tn / 2 + tp / 2
    ipos = i3 - max(ib - tp, 0.0)                   # Vo+ side: Id2n = 0, Id2p = tp
    ineg = max(i3 - tn, 0.0) - ib                   # Id2n = tn, Id2p = 0
    return ipos, -ineg


class RailToRail(Topology):
    key, short, family = "r2r", "Rail-to-rail FC", "ota"
    title = "Rail-to-rail folded-cascode OTA (complementary inputs, fully differential)"
    title_se = "Rail-to-rail folded-cascode OTA (complementary inputs, single-ended wide-swing mirror)"
    pol_names = ("NMOS + PMOS (complementary)",)
    variants = (("diff", "Fully differential"), ("se", "Single-ended (wide-swing)"))
    vars = {"I1n": 10e-6, "I1p": 10e-6, "I2": 30e-6}
    devs = [Dev("M0n", "NMOS tail (sets Vicm)", "in", {"I1n": 2}, gmid=10, Lx=4, vds=0.25),
            Dev("M1n,2n", "NMOS input pair", "in", {"I1n": 1}, n=2, gmid=15, Lx=2, vds=0.3),
            Dev("M0p", "PMOS tail", "comp", {"I1p": 2}, gmid=10, Lx=4, vds=0.25),
            Dev("M1p,2p", "PMOS input pair", "comp", {"I1p": 1}, n=2, gmid=15, Lx=2, vds=0.3),
            Dev("M3,4", "Top folding source", "comp", {"I1n": 1, "I2": 1}, owner="I2", n=2,
                gmid=12, Lx=4, vds=0.14),
            Dev("M5,6", "PMOS cascode", "comp", {"I2": 1}, n=2, gmid=15, Lx=2, vds=0.25),
            Dev("M7,8", "NMOS cascode", "in", {"I2": 1}, n=2, gmid=15, Lx=2, vds=0.2,
                role_se="Mirror cascode"),
            Dev("M9,10", "Bottom folding sink", "in", {"I1p": 1, "I2": 1}, owner="I2", n=2,
                gmid=12, Lx=4, vds=0.14, role_se="Mirror (gates on node X)")]
    _common = ("NMOS pair (M1n,2n) folds into the top nodes, PMOS pair (M1p,2p) into the bottom "
               "nodes; M1n and M1p share Vin+, so Gm = gm1n + gm1p where both conduct and drops "
               "to one pair near either rail (see Gm vs Vicm). I1n, I1p = pair branch currents, "
               "I2 = cascode branch current at the op point. VDS0n sets the op-point Vicm; both "
               "pairs conduct there. Body effect is not modelled: in mid-CM the LUT underestimates "
               "VGS1n and VSG1p.")
    notes = _common + (" Fully differential: the CMFB (not modelled) is assumed to trim the "
                       "bottom sinks as the pair currents move with Vicm.")
    notes_se = _common + (" Single-ended: the folded branches end in a wide-swing cascode mirror "
                          "(M9,10 gates on node X, M7,8 on Vbn2), which absorbs the change of the "
                          "pair currents with Vicm.")

    def rules(self, v=None):
        r = {}
        if v == "se":
            r["M7,8"] = (lambda G, X, c: G("M9,10") - X("M9,10"),
                         "VDS = VGS9 − VDS9 (wide-swing mirror: M9,10 gates on M7's drain)")
        r["M1n,2n"] = (lambda G, X, c: c["VDD"] - X("M0n") - X("M3,4"),
                       "VDS = VDD − VDS0n − VSD3 (M1n drain is the top folding node)")
        r["M0p"] = (lambda G, X, c: c["VDD"] - X("M0n") - G("M1n,2n") - G("M1p,2p"),
                    "VSD = VDD − Vicm − VSG1p, Vicm = VDS0n + VGS1n (both pairs see the same input CM)")
        r["M1p,2p"] = (lambda G, X, c: c["VDD"] - X("M0p") - X("M9,10"),
                       "VSD = VDD − VSD0p − VDS9 (M1p drain is the bottom folding node)")
        r["M5,6"] = (lambda G, X, c: c["VDD"] - X("M3,4") - X("M7,8") - X("M9,10"),
                     "VSD = VDD − (VSD3 + VDS7 + VDS9): the output stack closes on M5,6")
        return r

    def diagnose(self, ev, st, ctx):
        VDD, x = ctx["VDD"], {k: st["dev"][k]["VDS"] for k in st["dev"]}
        vg = {k: r["op"]["VGS"] for k, r in ev.rows.items() if r["op"]}

        def vds_sat(k):
            r = ev.rows[k]
            if r["op"]:
                return r["op"]["VDSAT"]
            ut = r["lut"].ut if r["lut"] is not None else 0.0259
            return max(2.0 / st["dev"][k]["gmid"], 4 * ut)

        if ev.rows["M0p"]["err"] and "M1n,2n" in vg:
            if "M1p,2p" in vg:
                vmin = vg["M1n,2n"] + vg["M1p,2p"] + vds_sat("M0n") + vds_sat("M0p")
                if VDD < vmin:
                    return (f"VDD = {_eng(VDD)}V is below VGS1n + VSG1p + Vov0n + Vov0p = {_eng(vmin)}V: a "
                            f"gap of about {_eng(vmin - VDD)}V opens between the pairs, so no input CM has "
                            f"both tails saturated and the PMOS tail cannot be sized at its gm/Id here. Raise "
                            f"VDD, raise the pairs' gm/Id (lower VGS), or raise the tails' gm/Id (lower "
                            f"Vdsat); a lower VDS0n sizes the circuit with the NMOS tail in triode")
            if x["M0p"] < vds_sat("M0p"):
                vicm = x["M0n"] + vg["M1n,2n"]
                return (f"Op-point Vicm = VDS0n + VGS1n = {_eng(vicm)}V leaves VSD0p = {_eng(x['M0p'])}V, "
                        f"below Vdsat0p = {_eng(vds_sat('M0p'))}V: the PMOS pair is (nearly) off there. "
                        f"Lower VDS0n so both pairs conduct at the op point; Gm vs Vicm shows the whole range")
        if x["M1n,2n"] <= 0:
            return (f"VDS0n + VSD3 = {_eng(x['M0n'] + x['M3,4'])}V leaves no VDS for the NMOS pair: "
                    f"lower VDS0n or VSD3")
        if x["M1p,2p"] <= 0:
            return (f"VSD0p + VDS9 = {_eng(x['M0p'] + x['M9,10'])}V leaves no VSD for the PMOS pair: "
                    f"raise VDS0n (the op-point Vicm) or lower VDS9")
        return ""

    def analyze(self, o, ctx, m):
        tn, n, tp, p, fs, fc, sc, ss = (o[k] for k in ("M0n", "M1n,2n", "M0p", "M1p,2p", "M3,4",
                                                       "M5,6", "M7,8", "M9,10"))
        VDD, CL, se = ctx["VDD"], ctx["CL"], ctx.get("variant") == "se"
        gmn, gmp = n["GM"], p["GM"]
        Gm = gmn + gmp
        rft, rfb = par(fs["RO"], n["RO"]), par(ss["RO"], p["RO"])
        rup = fc["RO"] + rft + fc["GM"] * fc["RO"] * rft
        rdn = sc["RO"] + rfb + sc["GM"] * sc["RO"] * rfb
        rout = par(rup, rdn)
        kt, pt = cascode_node(fc, rft, cgs(fc) + cgd(fs) + cgd(n))
        kb, pb = cascode_node(sc, rfb, cgs(sc) + cgd(ss) + cgd(p))
        cout = CL + np.nan_to_num(cgd(fc)) + np.nan_to_num(cgd(sc))
        p1 = 1 / (TWO_PI * rout * cout)
        px = ss["GM"] / (TWO_PI * (2 * cgg(ss) + cgd(sc) + cgd(fc))) if se else None
        net = (pair_net("M0n", "M1n,2n", "T1", "T2", "SN") + pair_net("M0p", "M1p,2p", "B1", "B2", "SP")
               + cascode_net(se, ("M3,4", "M5,6"), ("M7,8", "M9,10")))
        out, load = ota_out(se, CL)
        a0, plot = ss_plot(o, net, out, load, p1, [pt, pb, px, (kt * gmn + kb * gmp) / (TWO_PI * cout)])
        if not _ok(a0):
            a0 = (kt * gmn + kb * gmp) * rout
        gme = a0 / rout
        gbw = gme / (TWO_PI * cout)

        freq = [("GBW = Gm,eff/2πCout", fmt(gbw, "Hz"), None,
                 "Cout = CL + Cgd5 + Cgd7. At the op point both pairs conduct, so this is the largest "
                 "GBW (and the smallest phase margin) over the input CM range"),
                ("Dominant pole", fmt(p1, "Hz")),
                ("Pole, top folding node", fmt(pt, "Hz"), None,
                 "(gm5 + 1/ro5 + 1/(ro3‖ro1n)) / 2π(Cgs5 + Cgd3 + Cgd1n). Carries the NMOS pair's signal (gm1n)."),
                ("Pole, bottom folding node", fmt(pb, "Hz"), None,
                 "(gm7 + 1/ro7 + 1/(ro9‖ro1p)) / 2π(Cgs7 + Cgd9 + Cgd1p). Carries the PMOS pair's signal "
                 "(gm1p)" + ("; M7's node also sits inside the mirror loop." if se else "."))]
        if se:
            freq.append(("Mirror pole, node X", fmt(px, "Hz"), None,
                         "gm9 / 2π(2·Cgg9 + Cgd7 + Cgd5). On the mirrored half of the signal. " + MIRROR_NOTE))

        # Slewing, at the op point (both tails on) and near each rail (one tail on).
        i3, tn_i, tp_i = fs["ID"], tn["ID"], tp["ID"]
        cases = {"both": (tn_i, tp_i), "n": (tn_i, 0.0), "p": (0.0, tp_i)}
        comb = min if se else (lambda a, b: a + b)
        sr = {c: comb(*r2r_slew(i3, a, b, se)) / cout for c, (a, b) in cases.items()}
        ideal = {c: (a + b) / cout for c, (a, b) in cases.items()}
        _common_ota_rows(m, ctx, a0, Gm, rout, plot, sr["both"], freq,
                         ("Single-ended: the slower edge, |Iout| / Cout, Iout from KCL with "
                          "cascodes cut off when they would need negative current. Ideal "
                          "(2·I1n + 2·I1p) / Cout." if se else
                          "Differential: (|Io+| + |Io−|) / Cout, each output current from KCL "
                          "(cascodes cut off when starved, bottom sinks held by the CMFB). Ideal "
                          "2·(I1n + I1p) / Cout.")
                         + " Op point: both pairs conduct.",
                         ("Gm,eff = A0/Rout", fmt(gme, "S"), None,
                          f"≈ kt·gm1n + kb·gm1p, kt = {kt:.4f}, kb = {kb:.4f}. " + gm_eff_tip(
                              "M5 (top) / M7 (bottom)", "folding nodes (r = ro3‖ro1n, ro9‖ro1p)")), SS_TIP)
        m.rows[2] = ("Gm = gm1n + gm1p", fmt(Gm, "S"), None, "Both pairs conduct at the op point")
        m.rows.insert(3, ("gm1n / gm1p", f"{gmn / gmp:.3g}", "warn" if not 0.8 <= gmn / gmp <= 1.25 else None,
                          "1 gives the same Gm near either rail. The overlap region still has about "
                          "2× the Gm of either end unless Gm is controlled (not modelled)"))
        if sr["both"] < ideal["both"] * (1 - 1e-9):
            need = (n["ID"] + 2 * p["ID"]) if se else max(n["ID"], p["ID"])
            m.add("Slewing", f"a cascode cuts off: I2 ≥ {fmt(need, 'A')} for the full rate", "warn",
                  tip=("Single-ended: Vin+ high leaves M8 with I3 − 2·I1n − 2·I1p, so I2 ≥ I1n + 2·I1p. "
                       "Vin+ low needs I2 ≥ I1n." if se else
                       "Each folding cascode keeps I2 − I1n (top) or I2 − I1p (bottom) while slewing."))

        # Single-pair regions near the rails
        m.sec("Near the rails (one pair)")
        m.add("Near VDD: Gm = gm1n", fmt(gmn, "S"), tip="PMOS pair off (its tail has no VSD left)")
        m.add("GBW near VDD", fmt(kt * gmn / (TWO_PI * cout), "Hz"), tip="kt·gm1n / 2πCout")
        m.add("SR near VDD", fmt(sr["n"], "V/s"), "warn" if sr["n"] < ideal["n"] * (1 - 1e-9) else None,
              tip="Only the NMOS tail: ideal " + ("2·I1n / Cout" if se else "2·I1n / Cout (differential)"))
        m.add("Near GND: Gm = gm1p", fmt(gmp, "S"), tip="NMOS pair off (its tail has no VDS left)")
        m.add("GBW near GND", fmt(kb * gmp / (TWO_PI * cout), "Hz"), tip="kb·gm1p / 2πCout")
        m.add("SR near GND", fmt(sr["p"], "V/s"), "warn" if sr["p"] < ideal["p"] * (1 - 1e-9) else None,
              tip="Only the PMOS tail: ideal " + ("2·I1p / Cout" if se else "2·I1p / Cout (differential)"))
        m.add("Cascode current near GND", fmt(i3, "A"),
              tip="With the NMOS pair off, M5–M8 carry all of I3 = I1n + I2 (I2 at the op point and "
                  "near VDD). The bottom sinks then carry I1n + I2 + I1p ("
              + ("the mirror follows" if se else "the CMFB has to allow it") + "). Gains, poles and "
                  "Vdsat of M5–M10 shift accordingly; set I2 at that end and check.")

        # Gm vs input common mode, straight from the LUTs
        x = {k: o[k]["VDS"] for k in o}
        vicm = np.linspace(0.0, VDD, 241)
        itn, gn = pair_sweep(tn["lut"], tn["L"], tn["W"], tn["VGS"], n["lut"], n["L"], n["W"],
                             vicm, VDD - x["M3,4"])
        itp, gp = pair_sweep(tp["lut"], tp["L"], tp["W"], tp["VGS"], p["lut"], p["L"], p["W"],
                             VDD - vicm, VDD - x["M9,10"])
        G = gn + gp
        vop = x["M0n"] + n["VGS"]
        gop = float(np.interp(vop, vicm, G))

        # Input common-mode range (node voltages; NMOS distances from GND, PMOS from VDD)
        lo_n, hi_n = tn["VDSAT"] + n["VGS"], VDD - x["M3,4"] - n["VDSAT"] + n["VGS"]
        lo_p, hi_p = x["M9,10"] + p["VDSAT"] - p["VGS"], VDD - tp["VDSAT"] - p["VGS"]
        lo, hi = min(lo_n, lo_p), max(hi_n, hi_p)
        ov_lo, ov_hi = max(lo_n, lo_p), min(hi_n, hi_p)
        gap = ov_lo - ov_hi
        note = cm_note(ctx)
        m.sec("Common mode / signal range")
        empty = hi_n <= lo_n or hi_p <= lo_p
        if empty:
            m.add("Input CM range", frange(ctx, lo_p, hi_p) if hi_n <= lo_n else frange(ctx, lo_n, hi_n),
                  "err", tip="Only one pair has a range at these VDS values (see the pair ranges below)." + note)
        elif gap > 0:
            m.add("Input CM range", f"{frange(ctx, lo, ov_hi)}  and  {frange(ctx, ov_lo, hi)}", "err",
                  tip="Two pieces. In between, neither tail has its full Vdsat, so Gm dips there (it need "
                      "not reach zero: Vdsat = 2/(gm/Id) is conservative; the Gm vs Vicm plot shows the "
                      "actual dip)." + note)
            m.add("Gap (Gm dip)", f"{frange(ctx, ov_hi, ov_lo)}  ({fmt(gap, 'V')})", "err",
                  tip="VDD < VGS1n + VSG1p + Vov0n + Vov0p: neither tail is saturated here. Raise VDD or "
                      "the pairs' gm/Id, or lower the tails' Vdsat")
        else:
            m.add("Input CM range", frange(ctx, lo, hi), tip=(
                "Union of the NMOS range [Vov0n + VGS1n, VDD − VSD3 − Vov1n + VGS1n] and the PMOS range "
                "[VDS9 + Vov1p − VSG1p, VDD − Vov0p − VSG1p]. Limits past a rail are where the pair "
                "would stop; the inputs themselves stay between the rails." + note))
            r2r = lo <= 0 and hi >= VDD
            m.add("Rail-to-rail", "yes" if r2r else "no", None if r2r else "warn",
                  tip="The range reaches below GND and above VDD with no gap")
        m.add("NMOS pair range", frange(ctx, lo_n, hi_n), "err" if hi_n <= lo_n else None)
        m.add("PMOS pair range", frange(ctx, lo_p, hi_p), "err" if hi_p <= lo_p else None)
        m.add("Both pairs on", frange(ctx, ov_lo, ov_hi) if gap <= 0 else "never",
              "err" if gap > 0 else None,
              tip="The overlap of the two ranges, both tails saturated: Gm = gm1n + gm1p here")
        vmin = n["VGS"] + p["VGS"] + tn["VDSAT"] + tp["VDSAT"]
        m.add("VDD min (no gap)", fmt(vmin, "V"), "err" if vmin > VDD else None,
              tip="VGS1n + VSG1p + Vov0n + Vov0p: below this the full-Gm overlap vanishes and a gap opens "
                  "where neither tail is saturated")
        off = not (ov_lo - 1e-6 <= vop <= ov_hi + 1e-6)
        m.add("Vicm (op. point)", fmt(vop, "V"), "err" if off else None,
              tip="VDS0n + VGS1n = VDD − VSD0p − VSG1p" + ("; not in the region where both pairs conduct"
                                                          if off else ""))
        ok = (vicm >= max(lo, 0.0)) & (vicm <= min(hi, VDD)) & (G > 0)
        if ok.any():
            gmin, gmax = float(G[ok].min()), float(G[ok].max())
            m.add("Gm over the CM range", f"{fmt(gmin, 'S')} … {fmt(gmax, 'S')}",
                  "warn" if gmax / gmin > 1.5 else None,
                  tip=f"max/min = {gmax / gmin:.2f}, from the Gm vs Vicm sweep (each pair solved from "
                      "the LUT with its tail at the op-point gate bias and its drain at the op-point "
                      "folding-node voltage). A tail sized below its Vdsat at the op point (red margin) "
                      "is oversized and inflates this.")
        out_rows(m, ctx, x["M9,10"] + sc["VDSAT"], VDD - x["M3,4"] - fc["VDSAT"],
                 ss["VGS"] if se else x["M9,10"] + x["M7,8"],
                 "Min = VDS9 + Vov7, max = VDD − VSD3 − Vov5."
                 + (" Wide-swing mirror: VDS9 is set by Vbn2; output DC sits at node X = VGS9." if se else ""),
                 se, 1 if se else 2, note)
        s_n, s_p = x["M0n"] + x["M1n,2n"] + x["M3,4"], x["M0p"] + x["M1p,2p"] + x["M9,10"]
        s_out = x["M3,4"] + x["M5,6"] + x["M7,8"] + x["M9,10"]
        for name, s in (("NMOS input stack ΣVDS", s_n), ("PMOS input stack ΣVDS", s_p),
                        ("Output stack ΣVDS", s_out)):
            m.add(name, f"{fmt(s, 'V')}  ({fmt(VDD - s, 'V')} spare)", "err" if s > VDD + 1e-3 else None)

        m.sec("Bias voltages")
        m.add("Gate M0n", fmt(tn["VGS"], "V"))
        m.add("Gate M0p", fmt(VDD - tp["VGS"], "V"))
        m.add("Gate M3,4", fmt(VDD - fs["VGS"], "V"))
        m.add("Gate M5,6", fmt(VDD - x["M3,4"] - fc["VGS"], "V"))
        m.add("Gate M7,8", fmt(x["M9,10"] + sc["VGS"], "V"),
              tip="Vbn2: in the wide-swing build it sets VDS9" if se else "")
        m.add("Gate M9,10" + (" (node X)" if se else ""), fmt(ss["VGS"], "V"))
        m.sec("Power")
        itot = 2 * fs["ID"] + tp["ID"]
        m.add("Supply current", fmt(itot, "A"), tip="2·(I1n + I2) through M3,4 plus 2·I1p through M0p")
        m.add("Power", fmt(VDD * itot, "W"), tip="Bias generation not included")
        noise_rows(m, o, Gm, ["M1n,2n", "M1p,2p", "M3,4", "M9,10"])
        if plot is not None:
            plot["gm"] = {"x": vicm, "G": G, "gn": gn, "gp": gp, "xop": vop, "yop": gop,
                          "itn": itn, "itp": itp}
        return plot


class TwoStage(Topology):
    key, title, short, family = "twostage", "Two-stage Miller OTA", "Two-stage OTA", "ota"
    vars = {"I1": 10e-6, "I2": 50e-6}
    devs = [Dev("M1,2", "Input pair", "in", {"I1": 1}, n=2, gmid=15, Lx=2, vds=0.35),
            Dev("M3,4", "Mirror load (M3 diode)", "comp", {"I1": 1}, n=2, gmid=10, Lx=4, vds=0.35),
            Dev("M5", "Tail current source", "in", {"I1": 2}, gmid=10, Lx=4, vds=0.2),
            Dev("M6", "Second stage (CS)", "comp", {"I2": 1}, gmid=12, Lx=2, vds=0.5),
            Dev("M7", "Second-stage current source", "in", {"I2": 1}, gmid=10, Lx=4, vds=0.5)]
    notes = ("Single-ended, Miller compensated with Cc (and optional Rz). I1 = input branch, "
             "I2 = second stage. M4's VDS is VGS6; it equals VGS3 only when there is no systematic offset.")

    def rules(self, v=None):
        return {"M3,4": (lambda G, X, c: G("M3,4"), "VDS = VGS (M3 diode-connected)"),
                "M1,2": (lambda G, X, c: c["VDD"] - X("M5") - X("M3,4"), "VDS = VDD − VDS5 − VGS3"),
                "M6": (lambda G, X, c: c["VDD"] - X("M7"), "VDS = VDD − VDS7 (output DC level set by M7)")}

    def analyze(self, o, ctx, m):
        i, ld, t, cs, so = (o[k] for k in ("M1,2", "M3,4", "M5", "M6", "M7"))
        VDD, CL, Cc = ctx["VDD"], ctx["CL"], ctx["Cc"]
        gm1, gm6 = i["GM"], cs["GM"]
        a1 = gm1 * par(i["RO"], ld["RO"])
        a2 = gm6 * par(cs["RO"], so["RO"])
        nz = lambda v: float(np.nan_to_num(v))
        c1 = nz(cgs(cs)) + nz(cgd(ld)) + nz(cgd(i))                # 0 when the LUT has no caps
        c2 = CL + nz(cgd(so))
        cc_ext = Cc
        Cc = Cc + np.nan_to_num(cgd(cs))          # Cgd6 bridges node 1 and the output: it adds to Cc
        has_cc = Cc > 0
        gbw = gm1 / (TWO_PI * Cc) if has_cc else np.nan
        p1 = gbw / (a1 * a2)
        den = c1 * c2 + Cc * (c1 + c2)
        p2 = gm6 * Cc / (TWO_PI * den) if has_cc and den > 0 else np.nan
        # Mirror node (M3 diode, M1's drain): pole, with an LHP zero at about twice it
        ca = 2 * nz(cgs(ld)) + nz(cgd(i)) + nz(cgd(ld))
        p3 = (ld["GM"] + 1 / ld["RO"] + 1 / i["RO"]) / (TWO_PI * ca) if ca > 0 else np.nan
        mode = ctx.get("Rz", "none") if cc_ext > 0 else "none"     # no Cc: Rz has nothing to act on
        if mode == "1/gm6":
            rz = 1 / gm6
        elif mode == "cancel":
            # Zero exactly on p2: Rz = (Cc + C1)(Cc + C2) / (gm6·Cc²),
            # i.e. (C1 + C2 + Cc)/(gm6·Cc) plus a C1·C2/Cc term.
            rz = (Cc + c1) * (Cc + c2) / (gm6 * Cc * Cc)
        else:
            rz = 0.0
        poles, zeros = [p1, p2], []
        dz = Cc * (1 / gm6 - rz)                               # zero = 1/(2π·dz); dz>0: RHP
        if abs(dz) > 1e-30:
            zeros.append((1 / (TWO_PI * abs(dz)), dz > 0))
        prc = 1 / (TWO_PI * rz * c1) if rz > 0 and c1 > 0 else np.nan     # Rz·C1 pole
        if _ok(prc):
            poles.append(prc)
        # Bode, A0, fu, PM: nodal solve of the whole network. Cc (plus Rz in series, through an
        # internal node) bridges node 1 and the output; Cgd6 is already in M6's own model, so it
        # sits straight across, not in series with Rz.
        # M1 (diode side) is the inverting input, as in the schematic: M1 on Vin−, M2 on Vin+.
        net = [("M5", "S", "0", "0"), ("M1,2", "A", "inn", "S"), ("M1,2", "N1", "inp", "S"),
               ("M3,4", "A", "A", "0"), ("M3,4", "N1", "A", "0"),
               ("M6", "OUT", "N1", "0"), ("M7", "OUT", "0", "0")]
        if rz > 0:
            caps, res = [("OUT", CL), ("Z", "OUT", cc_ext)], [("N1", "Z", rz)]
        else:
            caps, res = [("OUT", CL), ("N1", "OUT", cc_ext)], []
        a0, plot = ss_plot(o, net, "OUT", caps, p1, poles[1:] + [z for z, _ in zeros] + [p3, gbw], res)
        if not _ok(a0):
            a0 = a1 * a2
        # Stage 1 slews Cc with the tail current I5. When the output stage limits, node 1 runs
        # to the rail and stops, so M7's current has to slew C2 and Cc together.
        sr1, sr2 = (t["ID"] / Cc if Cc > 0 else np.inf), so["ID"] / (c2 + Cc)
        sr = min(sr1, sr2)
        edge = "falling" if ctx["pol"] == "n" else "rising"
        if not has_cc:
            z_txt = "none (no Cc)"
        elif abs(dz) <= 1e-30:
            zgd = gm6 / (TWO_PI * math.sqrt(cc_ext * cgd(cs))) if _ok(cgd(cs)) and cgd(cs) > 0 else np.nan
            z_txt = "∞ in the hand model" + (f" (±{fmt(zgd, 'Hz')} left by Cgd6)" if _ok(zgd) else "")
        else:
            z_txt = f"{fmt(1 / (TWO_PI * abs(dz)), 'Hz')} ({'RHP' if dz > 0 else 'LHP'})"
        # 60° needs atan(GBW/p2) + atan(GBW/z) ≤ 30°.
        if mode == "cancel":
            p2_min, p2_tip = None, "p2 is cancelled by the zero; the Rz·C1 pole sets the margin instead"
        elif mode == "1/gm6":
            p2_min, p2_tip = 1.73, "≥ 1.73 for 60° (zero moved to infinity)"
        else:
            p2_min, p2_tip = 2.2, "≥ 2.2 for about 60° when the RHP zero is at 10·GBW or above"
        cc_tip = "Cc + Cgd6 (Cgd6 also bridges node 1 and the output)"
        _common_ota_rows(m, ctx, a0, gm1, None, plot, sr, [
            ("GBW = gm1/2πCc", fmt(gbw, "Hz"), None, cc_tip),
            ("Dominant pole", fmt(p1, "Hz")),
            ("Output pole p2", fmt(p2, "Hz"), None, "gm6·Cc / 2π(C1·C2 + Cc(C1 + C2)), Cc = " + cc_tip),
            ("p2 / GBW", f"{p2 / gbw:.2f}" if _ok(p2) else "—",
             "warn" if p2_min and _ok(p2) and p2 / gbw < p2_min else None, p2_tip),
            ("Miller zero", z_txt, None,
             "Cc·(1/gm6 − Rz) with Cgd6 lumped into Cc. With Rz = 1/gm6 the full network still has a "
             "± zero pair near gm6/2π√(Cc·Cgd6), because Cgd6 sits straight across, not behind Rz."
             if mode == "1/gm6" else "1/2π·Cc·(1/gm6 − Rz), Cgd6 lumped into Cc"),
            ("Rz", fmt(rz, "Ω") if rz else ("none (no Cc)" if cc_ext <= 0 and ctx.get("Rz", "none") != "none"
                                             else "none"), None,
             "(Cc + C1)(Cc + C2) / (gm6·Cc²): puts the zero on the hand p2. Reduces to (C1 + C2 + Cc)/"
             "(gm6·Cc) when C1·C2 ≪ Cc(C1 + C2). In the full network Rz also moves p2 (up), so the "
             "cancellation is approximate; the Bode plot shows the actual result." if mode == "cancel" else ""),
            *([("Rz·C1 pole", fmt(prc, "Hz"), "warn" if prc < 3 * gbw else None,
                "1/2π·Rz·C1: the pole Rz adds. Below about 3·GBW it eats the phase margin "
                "(and with p2 it can form a complex pair)")] if _ok(prc) else []),
            ("Mirror pole", fmt(p3, "Hz"), None,
             "(gm3 + 1/ro3 + 1/ro1) / 2π(2·Cgs3 + Cgd1 + Cgd4), LHP zero at about twice this "
             "(hand estimate)"),
            ("C1 (stage-1 output)", fmt(c1, "F"), None, "Cgs6 + Cgd4 + Cgd2"),
            ("C2 (output)", fmt(c2, "F"), None, "CL + Cgd7"),
        ], f"min(I5 / Cc, I7 / (C2 + Cc)) with Cc = {cc_tip}. The second term is the {edge} edge, "
           "where M7 alone has to slew the output.", model_tip=SS_TIP)
        m.rows.insert(2, ("Stage gains A1 · A2", f"{a1:.1f} · {a2:.1f}", None,
                          "Hand estimates gm1·(ro2‖ro4) and gm6·(ro6‖ro7). A0 above is from the nodal "
                          "solve, so it can differ slightly from their product."))
        if sr2 < sr1:
            early = (so["ID"] - t["ID"]) / c2
            m.add("Slew limit", f"output stage, {edge} edge", None,
                  f"I7 < I5·(1 + C2/Cc). The edge starts at (I7 − I5)/C2 = "
                  f"{fmt(early, 'V/s') if early > 0 else 'no movement'} while node 1 runs to the rail, "
                  f"then continues at I7/(C2 + Cc). First stage alone: I5/Cc = {fmt(sr1, 'V/s')}")
        else:
            m.add("Slew limit", "first stage (I5 / Cc)", None,
                  f"Output stage alone: I7/(C2 + Cc) = {fmt(sr2, 'V/s')}")
        x = {k: o[k]["VDS"] for k in o}
        vos = (cs["VGS"] - x["M3,4"]) / a1
        m.sec("Offset / matching")
        m.add("Systematic offset", fmt(vos, "V"), "warn" if abs(vos) > 1e-3 else None,
              tip="(VGS6 − VDS3) / A1: M4's drain sits at VGS6, M3's at VGS3")
        dv = so["VGS"] - t["VGS"]
        m.add("VGS7 − VGS5", fmt(dv, "V"), "warn" if abs(dv) > 5e-3 else None,
              tip="M5 and M7 normally share one bias line, so their VGS should match")
        cm_rows(m, ctx, x["M5"] + i["VGS"], t["VDSAT"] + i["VGS"], VDD - ld["VGS"] - i["VDSAT"] + i["VGS"],
                "Min = Vov5 + VGS1. Max = VDD − VSG3 − Vov1 + VGS1 (M3 diode sets M1's drain).",
                so["VDSAT"], VDD - cs["VDSAT"], x["M7"],
                "Min = Vov7, max = VDD − Vov6. Output DC is set by VDS7.", True, 1)
        s1, s2 = x["M5"] + x["M1,2"] + x["M3,4"], x["M6"] + x["M7"]
        m.add("Stage-1 ΣVDS", f"{fmt(s1, 'V')}  ({fmt(VDD - s1, 'V')} spare)", "err" if s1 > VDD + 1e-3 else None)
        m.add("Stage-2 ΣVDS", f"{fmt(s2, 'V')}  ({fmt(VDD - s2, 'V')} spare)", "err" if s2 > VDD + 1e-3 else None)
        m.sec("Bias voltages")
        m.add("Gate M5", fmt(absV(ctx, t["VGS"]), "V"))
        m.add("Gate M7", fmt(absV(ctx, so["VGS"]), "V"))
        m.add("Gate M6 (stage-1 out)", fmt(absV(ctx, VDD - cs["VGS"]), "V"))
        m.sec("Power")
        m.add("Supply current", fmt(t["ID"] + so["ID"], "A"))
        m.add("Power", fmt(VDD * (t["ID"] + so["ID"]), "W"), tip="Bias generation not included")
        noise_rows(m, o, gm1, ["M1,2", "M3,4"])
        return plot


TOPOLOGIES = [Mirror1T(), WideSwingMirror(), CascodeMirror(), FoldedCascode(), RailToRail(), Telescopic(),
              TwoStage()]


# ============================================================ state + evaluation
def default_state(topo, luts, vdd):
    """Fresh per-device bias points for a topology, scaled to the loaded LUTs."""
    st = {"pol": "n", "variant": topo.variants[0][0] if topo.variants else None,
          "vars": dict(topo.vars), "dev": {}}
    for d in topo.all_devs():
        lut = luts.get(d.kind == "in" and "n" or "p") or next((v for v in luts.values() if v), None)
        if lut is not None:
            Ls = lut.L
            L = float(min(max(d.Lx * Ls[0], Ls[0]), Ls[-1]))
            g0, g1 = lut.gmid_span()
            gmid = float(min(max(d.gmid, g0 + 1), g1 - 1))
        else:
            L, gmid = 0.5, d.gmid
        st["dev"][d.key] = {"gmid": gmid, "L": L, "VDS": d.vds * vdd,
                            "ID": sum(c * st["vars"][v] for v, c in d.cur.items())}
    return st


def sync_vars(topo, st):
    """Branch currents from the rows that carry exactly one of them (used when lock turns on)."""
    devs = topo.devices(st.get("variant"))
    for v in st["vars"]:
        d = next((d for d in devs if list(d.cur) == [v]), None)
        if d is not None:
            st["vars"][v] = st["dev"][d.key]["ID"] / d.cur[v]


def set_current(topo, st, key, value):
    """Edit one ID with lock on: move its owner branch current. Returns error text or ''."""
    d = next(d for d in topo.all_devs() if d.key == key)
    rest = sum(c * st["vars"][v] for v, c in d.cur.items() if v != d.owner)
    new = (value - rest) / d.cur[d.owner]
    if new <= 0:
        return (f"{key}: ID = {_eng(value)}A would make {d.owner} ≤ 0 "
                f"(the other part of {d.cur_text()} is {_eng(rest)}A)")
    st["vars"][d.owner] = new
    return ""


class _Missing(Exception):
    pass


class Evaluation:
    def __init__(self):
        self.rows = {}           # key -> dict(dev, type, op, err, vds_rule)
        self.metrics = Metrics()
        self.checks = []         # (text, level)
        self.plot = None
        self.err = ""
        self.ok = False


def _size(row, s):
    lut, t = row["lut"], row["type"]
    if lut is None:
        return None, f"no {NAME[t]} LUT selected"
    L, VDS = s["L"], s["VDS"]
    if not (lut.L[0] - 1e-9 <= L <= lut.L[-1] + 1e-9):
        return None, f"L = {_eng(L * 1e-6)}m is outside the {NAME[t]} LUT ({_eng(lut.L[0] * 1e-6)}m … {_eng(lut.L[-1] * 1e-6)}m)"
    if VDS <= 0:
        return None, f"VDS = {_eng(VDS)}V: no headroom left"
    if VDS > lut.vmax + 1e-9:
        return None, f"VDS = {_eng(VDS)}V is above the {NAME[t]} LUT range ({_eng(lut.vmax)}V)"
    if s["ID"] <= 0:
        return None, "ID must be positive"
    try:
        op = lut.operating_point(L, s["gmid"], s["ID"], VDS)
    except ValueError:
        return None, f"gm/Id = {s['gmid']:g} is not reachable at L = {_eng(L * 1e-6)}m, VDS = {_eng(VDS)}V"
    op.update(ID=s["ID"], VDS=VDS, L=L, gmid=s["gmid"], VDSAT=vdsat(op, s["gmid"], lut), lut=lut)
    return op, None


def vdsat(op, gmid, lut):
    """The LUT's VDSAT if it has one, else 2/(gm/Id). That estimate is good in strong and
    moderate inversion but too small in weak inversion, where the channel needs a few UT
    of VDS to saturate, so it is floored at 4·UT."""
    v = op.get("VDSAT_LUT", np.nan)
    if _ok(v) and v > 0:
        return float(v)
    return max(2.0 / gmid, 4.0 * lut.ut)


def evaluate(topo, st, luts, ctx, lock):
    """Size every device, apply the topology rules (lock) and analyze. Mutates st when
    lock is on (derived IDs and VDS are written back, so unlocking keeps them)."""
    pol, variant = st["pol"], st.get("variant")
    ctx = dict(ctx, pol=pol, variant=variant)
    ev = Evaluation()
    for d in topo.devices(variant):
        t = pol if d.kind == "in" else other(pol)
        s = st["dev"][d.key]
        if lock:
            s["ID"] = sum(c * st["vars"][v] for v, c in d.cur.items())
        row = {"dev": d, "type": t, "lut": luts.get(t), "vds_rule": None, "gmid_rule": None}
        row["op"], row["err"] = _size(row, s)
        ev.rows[d.key] = row

    def G(k):
        op = ev.rows[k]["op"]
        if op is None:
            raise _Missing(k)
        return op["VGS"]

    def X(k):
        return st["dev"][k]["VDS"]

    rules, grules = topo.rules(variant), topo.gmid_rules(variant)
    label = {d.key: d.label for d in topo.devices(variant)}
    if lock:
        for k, (_, note) in rules.items():
            ev.rows[k]["vds_rule"] = note
        for k, (_, note) in grules.items():
            ev.rows[k]["gmid_rule"] = note
        for _ in range(30):
            moved = 0.0
            for k, (fn, note) in rules.items():
                try:
                    v = float(fn(G, X, ctx))
                except _Missing:
                    continue
                s = st["dev"][k]
                if math.isfinite(v) and abs(v - s["VDS"]) > 1e-7:
                    moved = max(moved, abs(v - s["VDS"]))
                    s["VDS"] = v
                    row = ev.rows[k]
                    row["op"], row["err"] = _size(row, s)
            for k, (fn, note) in grules.items():
                row, s = ev.rows[k], st["dev"][k]
                try:
                    vgs = float(fn(G, X, ctx))
                except _Missing:
                    continue
                if row["lut"] is None or not math.isfinite(vgs):
                    continue
                g = row["lut"].gmid_at(s["L"], s["VDS"], vgs)
                if not math.isfinite(g):
                    row["op"], row["err"] = None, (f"VGS = {_eng(vgs)}V (from the circuit) is outside the "
                                                   f"LUT at L = {_eng(s['L'] * 1e-6)}m, VDS = {_eng(s['VDS'])}V")
                    continue
                if abs(g - s["gmid"]) > 1e-6 * max(g, 1.0) or row["op"] is None:
                    if row["op"] is not None:
                        moved = max(moved, abs(row["op"]["VGS"] - vgs))
                    s["gmid"] = g
                    row["op"], row["err"] = _size(row, s)
            if moved < 1e-6:
                break
    else:
        for k, (fn, note) in rules.items():
            try:
                v = float(fn(G, X, ctx))
            except _Missing:
                continue
            if abs(v - X(k)) > 5e-3:
                ev.checks.append((f"{label[k]}: VDS = {_eng(X(k))}V, the circuit gives {_eng(v)}V ({note})",
                                  "warn"))
        for k, (fn, note) in grules.items():
            try:
                v, now = float(fn(G, X, ctx)), G(k)
            except _Missing:
                continue
            if abs(v - now) > 5e-3:
                ev.checks.append((f"{label[k]}: VGS = {_eng(G(k))}V, the circuit gives {_eng(v)}V ({note})",
                                  "warn"))

    bad = [(k, r["err"]) for k, r in ev.rows.items() if r["err"]]
    if bad:
        ev.err = "; ".join(f"{label.get(k, k)}: {e}" for k, e in bad[:2]) + (" …" if len(bad) > 2 else "")
        why = topo.diagnose(ev, st, ctx)
        if why:
            ev.err = f"{why} ({ev.err})"
        return ev
    o = {k: r["op"] for k, r in ev.rows.items()}
    try:
        ev.plot = topo.analyze(o, ctx, ev.metrics)
    except (ValueError, ZeroDivisionError, FloatingPointError) as e:
        ev.err = f"analysis failed: {e}"
        return ev
    ev.ok = True
    return ev
