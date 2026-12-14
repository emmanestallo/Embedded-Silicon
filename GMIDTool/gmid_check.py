#!/usr/bin/env python3
"""
gmid_check.py -- sanity checks on a LUT from gmid_char.py, aimed at VGS mismatches
between the sizing tools and an HSPICE run of the sized device.

  python3 gmid_check.py luts/nch_TT_27C.npz [more.npz ...] [--targets 5 10 15 20]

For every (L, VDS > 0) curve it checks:

1. VGS grid      : strictly increasing, no repeated VGS points.
2. Multi-valued  : on the branch past the gm/Id peak (the one lookup() uses), any rise in
                   gm/Id means one gm/Id maps to two or more VGS. Reports the worst VGS
                   spread. Also flags a second peak below the main one (leakage, GIDL),
                   which makes the branch choice fragile.
3. Two gm/Id at one VGS : the probed GM/ID against the terminal value
                   d(ID)/d(VGS) / ID taken from the LUT's own ID column. A wrapper with
                   series S/D resistance, or a probe on the inner device (xmn.main), gives
                   the intrinsic gm, which is higher than the terminal gm. lookup() then
                   lands at a higher VGS than a terminal-based HSPICE check. Reports
                   the VGS difference at each target gm/Id.
"""
import argparse
import numpy as np

from gmid_plot import load_lut, ID_FLOOR_REL


def _branch(g, vgs):
    """Indices of the lookup() branch: from the gm/Id peak to the end."""
    k = int(np.argmax(g))
    return k, np.arange(k, len(g))


def _vgs_at(gmid, vgs, target):
    """All VGS where the piecewise-linear gm/Id curve crosses target."""
    d = gmid - target
    out = []
    for a in np.flatnonzero(np.sign(d[:-1]) * np.sign(d[1:]) <= 0):
        if d[a] == d[a + 1]:
            continue
        t = d[a] / (d[a] - d[a + 1])
        out.append(vgs[a] + t * (vgs[a + 1] - vgs[a]))
    return np.unique(np.round(out, 9))


def check_curve(vgs, idc, gm, targets):
    """One (L, VDS) curve. Returns a dict of findings."""
    with np.errstate(divide="ignore", invalid="ignore"):
        g_probe = gm / idc
        g_term = np.gradient(idc, vgs) / idc
    ok = np.isfinite(g_probe) & np.isfinite(g_term)
    if ok.sum() < 3:
        return None
    ok &= idc > ID_FLOOR_REL * np.max(idc[ok])
    idx = np.flatnonzero(ok)
    if idx.size < 3:
        return None
    v, gp, gt = vgs[idx], g_probe[idx], g_term[idx]

    res = {}
    # ---- 2. multi-valued gm/Id on the lookup branch
    k, br = _branch(gp, v)
    rises = np.flatnonzero(np.diff(gp[br]) > 0)
    spread = 0.0
    for t in targets:
        sol = _vgs_at(gp[br], v[br], t)
        if sol.size > 1:
            spread = max(spread, sol.max() - sol.min())
    res["peak_vgs"], res["peak_gmid"] = v[k], gp[k]
    res["rises"], res["spread"] = rises.size, spread
    # a second local maximum before the main peak, within 20 % of it
    pre = gp[:k]
    loc = np.flatnonzero((pre[1:-1] > pre[:-2]) & (pre[1:-1] >= pre[2:])) + 1 if pre.size > 2 else []
    res["second_peak"] = next((v[i] for i in loc if gp[i] > 0.8 * gp[k]), None)

    # ---- 3. probed vs terminal gm/Id, and what it does to VGS
    sel = (gp > 2) & (gp < 0.5 * gp[k]) & (v > v[k])  # moderate/strong inversion
    res["ratio"] = np.median(gp[sel] / gt[sel]) if sel.any() else np.nan
    kt, brt = _branch(gt, v)
    dv = []
    for t in targets:
        sp, st = _vgs_at(gp[br], v[br], t), _vgs_at(gt[brt], v[brt], t)
        dv.append(sp[-1] - st[-1] if sp.size and st.size else np.nan)
    res["dvgs"] = np.array(dv)
    return res


def check(path, targets, tol_mv):
    lut = load_lut(path)
    vgs, vds, Ls = lut["VGS"], lut["VDS"], lut["L"]
    pm = str(lut.get("TYPE", "")) == "pmos"
    vg = "VSG" if pm else "VGS"
    print(f"\n=== {path}  ({lut.get('MODEL', '')}, {lut.get('TYPE', '')})")

    dup = np.flatnonzero(np.diff(vgs) <= 0)
    if dup.size:
        print(f"  [FAIL] {vg} grid not strictly increasing at {vgs[dup][:5]} -- "
              f"repeated {vg} points give two gm/Id values at one {vg}")
    else:
        print(f"  [ok]   {vg} grid: {len(vgs)} unique points, {vgs[0]:g}..{vgs[-1]:g} V")

    hdr = "  ".join(f"{f'@{t:g}':>6}" for t in targets)
    print(f"\n  dV = {vg} from lookup() (probed GM) - {vg} from terminal dID/d{vg}, in mV,"
          f" at gm/Id = {' '.join(f'{t:g}' for t in targets)}")
    print(f"  {'L(um)':>6} {'VDS':>5}  {'gm/Id peak':>12}  {'multi-valued':>16}  {'GMprobe/GMterm':>14}  {hdr}")
    worst_dv, worst_multi, bad_ratio = 0.0, 0.0, False
    for i, L in enumerate(Ls):
        for j, d in enumerate(vds):
            if d <= 0:
                continue
            r = check_curve(vgs, lut["ID"][i, :, j], lut["GM"][i, :, j], targets)
            if r is None:
                continue
            worst_dv = max(worst_dv, np.nanmax(np.abs(r["dvgs"])) if np.isfinite(r["dvgs"]).any() else 0)
            worst_multi = max(worst_multi, r["spread"])
            bad_ratio |= abs(r["ratio"] - 1) > 0.02
            multi = (f"{r['rises']} rises" if r["rises"] else "none") + \
                    (f", {r['spread'] * 1e3:.0f}mV" if r["spread"] else "")
            if r["second_peak"] is not None:
                multi += f" 2nd pk@{r['second_peak']:.3f}"
            dv = "  ".join(f"{x * 1e3:6.1f}" for x in r["dvgs"])
            print(f"  {L:6g} {d:5.3g}  {r['peak_gmid']:5.1f}@{r['peak_vgs']:.3f}  {multi:>16}"
                  f"  {r['ratio']:14.3f}  {dv}")

    print()
    print(f"  [{'FAIL' if worst_multi * 1e3 > tol_mv else 'ok'}]   multi-valued gm/Id -> {vg}: "
          f"worst spread {worst_multi * 1e3:.1f} mV at the target gm/Id values")
    print(f"  [{'FAIL' if worst_dv * 1e3 > tol_mv else 'ok'}]   probed gm vs terminal dID/d{vg}: "
          f"worst {vg} offset {worst_dv * 1e3:.1f} mV"
          + (" -- GM is not the terminal gm (series R or inner-device probe)" if bad_ratio else ""))


def main():
    ap = argparse.ArgumentParser(description="Check a gm/Id LUT for VGS ambiguities.")
    ap.add_argument("luts", nargs="+")
    ap.add_argument("--targets", type=float, nargs="+", default=[5, 10, 15, 20],
                    help="gm/Id values (1/V) to evaluate (default 5 10 15 20)")
    ap.add_argument("--tol", type=float, default=1.0, help="mV, pass/fail threshold (default 1)")
    a = ap.parse_args()
    for p in a.luts:
        check(p, a.targets, a.tol)


if __name__ == "__main__":
    main()
