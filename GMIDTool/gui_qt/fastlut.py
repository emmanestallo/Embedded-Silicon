"""
fastlut.py -- vectorized lookups for the Qt GUI.

Same rules as gmid_plot.lookup() (bilinear in L and VDS on ratios, leakage floor,
branch past the gm/Id peak, strictly decreasing gm/Id, linear interpolation), but one
gm/Id -> VGS solve is shared by every output quantity, and a whole VDS sweep is solved
in one pass. A point where an output is not finite gives NaN instead of being skipped.
"""
import math
import numpy as np

from gmid_plot import ID_FLOOR_REL


def _bracket(axis, x):
    """(i, j, t): x = (1-t)*axis[i] + t*axis[j]. None if outside the axis."""
    if x < axis[0] - 1e-12 or x > axis[-1] + 1e-12:
        return None
    if len(axis) == 1:
        return 0, 0, 0.0
    i = int(np.clip(np.searchsorted(axis, x, side="right") - 1, 0, len(axis) - 2))
    t = float(np.clip((x - axis[i]) / (axis[i + 1] - axis[i]), 0.0, 1.0))
    return i, i + 1, t


def _blend(A, axis, i, j, t):
    """Linear blend along `axis`; a zero-weight side is skipped so its NaNs don't leak."""
    a, b = np.take(A, i, axis=axis), np.take(A, j, axis=axis)
    if t == 0.0:
        return a
    if t == 1.0:
        return b
    return (1 - t) * a + t * b


def solve(G, I, target):
    """
    gm/Id -> VGS on columns of G, I [nVGS, nC] (gm/Id and ID vs the VGS grid).
    Returns (a, b, w): rows and weight per column, value = Y[a] + w*(Y[b] - Y[a]);
    a = -1 where the target cannot be reached.
    """
    G, I = np.atleast_2d(G.T).T, np.atleast_2d(I.T).T
    n, nc = G.shape
    rows = np.arange(n)[:, None]
    fin = np.isfinite(G) & np.isfinite(I)
    imax = np.max(np.where(fin, I, -np.inf), axis=0)
    ok = fin & (I > ID_FLOOR_REL * imax)
    valid = ok.sum(axis=0) >= 2

    k = np.argmax(np.where(ok, G, -np.inf), axis=0)              # gm/Id peak
    branch = ok & (rows >= k)
    X = np.where(branch, G, np.inf)
    prev = np.vstack([np.full((1, nc), np.inf), np.minimum.accumulate(X, axis=0)[:-1]])
    keep = branch & (X < prev)                                   # strictly decreasing

    hit = keep & (X <= target)
    b = np.argmax(hit, axis=0)                                   # first kept point <= target
    valid &= hit.any(axis=0)
    last = np.maximum.accumulate(np.where(keep, rows, -1), axis=0)
    a = np.where(b > 0, last[np.maximum(b - 1, 0), np.arange(nc)], -1)

    xb = X[b, np.arange(nc)]
    exact = xb == target
    a = np.where(exact, b, a)
    valid &= a >= 0
    xa = X[np.maximum(a, 0), np.arange(nc)]
    with np.errstate(divide="ignore", invalid="ignore"):
        w = np.where(exact, 0.0, (xa - target) / (xa - xb))
    return np.where(valid, a, -1), b, np.where(valid, w, np.nan)


def pick(Y, a, b, w):
    """Y [nVGS, nC, ...] at the solved points -> [nC, ...]."""
    nc = np.arange(len(a))
    ok = a >= 0
    a0 = np.maximum(a, 0)
    ya, yb = Y[a0, nc], Y[b, nc]
    ww = w.reshape(w.shape + (1,) * (ya.ndim - 1))
    out = ya + ww * (yb - ya)
    out[~ok] = np.nan
    return out


class FastLUT:
    def __init__(self, lut):
        self.lut = lut
        self.L, self.VGS, self.VDS = lut["L"], lut["VGS"], lut["VDS"]
        self.W = float(lut["W"])
        self.has_c, self.has_n = "CGG" in lut, "SID" in lut
        with np.errstate(divide="ignore", invalid="ignore"):
            q = {"ID": lut["ID"], "GM_ID": lut["GM"] / lut["ID"],
                 "GDS_ID": lut["GDS"] / lut["ID"], "GM_GDS": lut["GM"] / lut["GDS"],
                 "ID_W": lut["ID"] / self.W}
            for c in ("CGG", "CGS", "CGD"):
                if c in lut:
                    q[c + "_ID"] = lut[c] / lut["ID"]
            if self.has_c:
                q["GM_CGG"] = lut["GM"] / lut["CGG"]
                q["CGG"] = lut["CGG"]
            for k in ("VT", "VDSAT"):
                if k in lut:
                    q[k] = lut[k]
            if self.has_n:
                q["SID_ID"] = lut["SID"] / lut["ID"][..., None]
                self.F = lut["NOISE_F"]
        self.q = q
        self._Lcache = (None, {})

    # ---------------------------------------------------- slices
    def at_L(self, L, keys):
        """{key: [nVGS, nVDS, ...]} blended in L (cached per L)."""
        if self._Lcache[0] != L:
            self._Lcache = (L, {})
        cache = self._Lcache[1]
        br = _bracket(self.L, L)
        if br is None:
            return None
        for k in keys:
            if k not in cache:
                cache[k] = _blend(self.q[k], 0, *br)
        return cache

    def column(self, L, VDS, keys):
        """{key: [nVGS, ...]} at (L, VDS)."""
        sl, bv = self.at_L(L, keys), _bracket(self.VDS, VDS)
        if sl is None or bv is None:
            return None
        with np.errstate(invalid="ignore"):
            return {k: _blend(sl[k], 1, *bv) for k in keys}

    # ---------------------------------------------------- GUI queries
    def operating_point(self, L, gmid, ID, VDS):
        """Same keys as gmid_plot.size_device, plus CGG/CGS/CGD. Raises ValueError."""
        keys = ["GM_ID", "ID", "ID_W", "GDS_ID", "GM_GDS"] + \
               [k for k in ("CGG_ID", "CGS_ID", "CGD_ID", "GM_CGG", "VT", "VDSAT", "SID_ID") if k in self.q]
        c = self.column(L, VDS, keys)
        a = None
        if c is not None:
            a, b, w = solve(c["GM_ID"], c["ID"], gmid)
        if a is None or a[0] < 0:
            raise ValueError(f"gm/Id = {gmid:g} is not reachable at L = {L:g} um, "
                             f"VDS = {VDS:g} V")
        at = lambda k: pick(c[k][:, None] if c[k].ndim == 1 else c[k][:, None, :], a, b, w)[0]
        id_w = at("ID_W")
        if not np.isfinite(id_w):
            raise ValueError(f"gm/Id = {gmid:g} is not reachable at L = {L:g} um, VDS = {VDS:g} V")
        vgs = float(pick(self.VGS[:, None], a, b, w)[0])
        r = {"VGS": vgs, "VOV": vgs - at("VT") if "VT" in c else np.nan,
             "VEFF": 2.0 / gmid, "W": ID / id_w, "GM": gmid * ID,
             "RO": 1.0 / (at("GDS_ID") * ID), "A0": at("GM_GDS"), "ID_W": id_w}
        if "VDSAT" in c:
            r["VDSAT_LUT"] = at("VDSAT")
        if "GM_CGG" in c:
            r["FT"] = at("GM_CGG") / (2 * np.pi)
        for k in ("CGG", "CGS", "CGD"):
            if k + "_ID" in c:
                r[k] = at(k + "_ID") * ID
        if "SID_ID" in c:
            r["NOISE_F"] = self.F
            r["SID"] = at("SID_ID") * ID
            r["VN"] = np.sqrt(r["SID"]) / r["GM"]
        return r

    def vds_sweep(self, L, gmid, ID):
        """ro and A0 vs VDS (grid points > 0) at fixed L, gm/Id, ID."""
        sl = self.at_L(L, ["GM_ID", "ID", "GDS_ID", "GM_GDS"])
        m = self.VDS > 0
        if sl is None:
            nan = np.full(m.sum(), np.nan)
            return self.VDS[m], nan, nan
        a, b, w = solve(sl["GM_ID"][:, m], sl["ID"][:, m], gmid)
        with np.errstate(divide="ignore", invalid="ignore"):
            ro = 1.0 / (pick(sl["GDS_ID"][:, m], a, b, w) * ID)
        return self.VDS[m], ro, pick(sl["GM_GDS"][:, m], a, b, w)

    def vgs_curves(self, L, VDS):
        """fT, Cgg per reference W, FOM = fT*gm/Id vs the VGS grid at (L, VDS)."""
        c = self.column(L, VDS, ["GM_ID", "ID", "GM_CGG", "CGG"])
        if c is None:
            nan = np.full(len(self.VGS), np.nan)
            return nan, nan, nan
        ft = c["GM_CGG"] / (2 * np.pi)
        idc = c["ID"]
        ok = np.isfinite(idc)
        if ok.any():
            ft = np.where(~ok | (idc <= ID_FLOOR_REL * np.max(idc[ok])), np.nan, ft)
        return ft, c["CGG"], ft * c["GM_ID"]

    def gmid_span(self):
        """Rough (min, max) gm/Id the LUT can reach, for the slider range."""
        vmid = self.VDS[len(self.VDS) // 2]
        vals = []
        for L in self.L:
            c = self.column(float(L), float(vmid), ["GM_ID", "ID"])
            g, i = c["GM_ID"], c["ID"]
            ok = np.isfinite(g) & np.isfinite(i)
            if ok.any():
                ok &= i > ID_FLOOR_REL * np.max(i[ok])
                vals.append(g[ok])
        self._Lcache = (None, {})
        v = np.concatenate(vals) if vals else np.array([])
        if v.size < 2:
            return 2.0, 30.0
        return max(1.0, math.floor(v.min())), max(math.ceil(v.max()), math.floor(v.min()) + 2)
