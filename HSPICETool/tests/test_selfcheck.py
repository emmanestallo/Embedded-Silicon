"""Tests of hspicetool.selfcheck on synthetic results of the RC circuit (no simulator).

The synthetic results are computed independently of the closed forms inside selfcheck.py: the AC
response and the noise by nodal analysis (a 3x3 complex MNA solve per frequency, noise as the
resistor's 4kT/R current injected across R), the transient by RK4 integration of the RC ODE, the
measures from those waveforms (crossings, bisection). They are written with the results/synth.py
writers into the output layout of the decks that selfcheck.prepare writes.
"""
import io
import math
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from hspicetool import selfcheck as SC  # noqa: E402
from hspicetool.results import synth  # noqa: E402
from hspicetool.results.touchstone import write_touchstone  # noqa: E402
from hspicetool.setup import Setup, default_setup_path  # noqa: E402
from hspicetool.netlist import scan  # noqa: E402

LAUNCHER = os.path.join(ROOT, "hspice.py")
FAKE_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(os.path.join(HERE, "fake_hspice.py")))
KB = 1.380649e-23
RUNS = (("rnom_27C", 1e3, 27.0), ("rnom_125C", 1e3, 125.0), ("r2k_27C", 2e3, 27.0), ("r2k_125C", 2e3, 125.0))
C0 = 1e-9
CS = (0.5e-9, 1e-9, 2e-9)
FREQ = 1e3 * 10.0 ** (np.arange(0, 101) / 20.0)          # DEC 20 1k 100MEG


# ------------------------------------------------------------------------------------ independent models
def mna(f, R, C, vac=1.0, inj=0.0):
    """Nodal analysis: vin (in, 0) with AC value vac, R (in, out), C (out, 0); a current inj from in to out
    through R's noise source. Unknowns v_in, v_out, i_vin (into the + terminal through the source)."""
    out = np.zeros((np.size(f), 3), dtype=complex)
    for k, fk in enumerate(np.atleast_1d(f)):
        g, y = 1.0 / R, 2j * math.pi * fk * C
        A = np.array([[g, -g, 1.0], [-g, g + y, 0.0], [1.0, 0.0, 0.0]], dtype=complex)
        out[k] = np.linalg.solve(A, np.array([-inj, inj, vac], dtype=complex))
    return out


def vin_pulse(t):
    return min(max(t / 1e-9, 0.0), 1.0)


def rk4_tran(R, C):
    """RK4 of dv/dt = (vin(t) - v)/(R C) on a grid aligned with the 1 ns edge; returns t, vin, vout."""
    t = np.concatenate((np.linspace(0, 1e-9, 11), [2e-9, 5e-9], np.arange(1, 1001) * 1e-8))
    tau = R * C
    fn = lambda tt, v: (vin_pulse(tt) - v) / tau
    v = np.zeros(t.size)
    for k in range(t.size - 1):
        h, t0, y = t[k + 1] - t[k], t[k], v[k]
        k1 = fn(t0, y)
        k2 = fn(t0 + h / 2, y + h / 2 * k1)
        k3 = fn(t0 + h / 2, y + h / 2 * k2)
        k4 = fn(t0 + h, y + h * k3)
        v[k + 1] = y + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
    return t, np.array([vin_pulse(x) for x in t]), v


def cross(t, v, level):
    k = int(np.flatnonzero(v >= level)[0])
    return t[k - 1] + (level - v[k - 1]) / (v[k] - v[k - 1]) * (t[k] - t[k - 1])


def f_at_db(R, C, level):
    lo, hi = 1e3, 1e9
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        if 20 * math.log10(abs(mna(mid, R, C)[0, 1])) > level:
            lo = mid
        else:
            hi = mid
    return math.sqrt(lo * hi)


def write_main(workdir, c_scale=1.0, onoise_sq=False, vp_rad=False, drop=(), lis_error=None, trise_off=None,
               tran_xname="TIME"):
    """Synthetic results of the 4 main runs (planted faults by argument)."""
    for label, R, temp in RUNS:
        d = os.path.join(workdir, "output", label)
        p = lambda s: os.path.join(d, "rc." + s)
        C = C0 * c_scale
        T = temp + 273.15
        # DC: C open; v(out) = v(in) = vin, no current
        x = np.round(np.arange(11) * 0.1, 10)
        synth.write_post(p("sw0"), "vin", ["v(in", "v(out", "i(vin"], [((), x, {"v(in": x, "v(out": x,
                                                                                   "i(vin": np.zeros(x.size)})])
        # AC + NOISE in one file
        sol = mna(FREQ, R, C)
        vo = sol[:, 1]
        z = mna(FREQ, R, C, vac=0.0, inj=1.0)[:, 1]                    # v(out) per A of noise current across R
        on = math.sqrt(4 * KB * T / R) * np.abs(z)
        if onoise_sq:
            on = on ** 2
        vp = np.angle(vo) if vp_rad else np.degrees(np.angle(vo))
        cols = {"v(out": vo, "vdb(out": 20 * np.log10(np.abs(vo)), "vp(out": vp, "onoise": on,
                "inoise": math.sqrt(4 * KB * T / R) * np.abs(z) / np.abs(vo)}
        if ("ac0", label) not in drop and ("ac0", "*") not in drop:
            synth.write_post(p("ac0"), "HERTZ", ["v(out", "vdb(out", "vp(out", "onoise", "inoise"], [((), FREQ, cols)])
        # TRAN
        t, vi, vt = rk4_tran(R, C)
        synth.write_post(p("tr0"), tran_xname, ["v(in", "v(out", "i(vin"],
                         [((), t, {"v(in": vi, "v(out": vt, "i(vin": -(vi - vt) / R})])
        trise = cross(t, vt, 0.9) - cross(t, vt, 0.1)
        if trise_off and trise_off[0] == label:
            trise *= trise_off[1]
        vfinal = float(np.interp(9e-6, t, vt))
        synth.write_measure(p("mt0"), [("rc", ["trise", "vfinal", "vfail", "temper", "alter#"],
                                        [[trise, vfinal, None, temp, 1.0]])])
        tabs, rows = [], []
        for c in CS:
            tt, vv, ww = rk4_tran(R, c * c_scale)
            tabs.append(((c,), tt, {"v(in": vv, "v(out": ww, "i(vin": -(vv - ww) / R}))
            rows.append([c, cross(tt, ww, 0.9) - cross(tt, ww, 0.1), float(np.interp(9e-6, tt, ww)), None, temp, 1.0])
        synth.write_post(p("tr1"), "TIME", ["v(in", "v(out", "i(vin"], tabs, sweep_names=["cval"])
        synth.write_measure(p("mt1"), [("rc", ["cval", "trise", "vfinal", "vfail", "temper", "alter#"], rows)])
        f3 = f_at_db(R, C, -3.0103)
        gdc = 20 * math.log10(abs(mna(1e3, R, C)[0, 1]))
        synth.write_measure(p("ma0"), [("rc", ["f3db", "gdc", "temper", "alter#"], [[f3, gdc, temp, 1.0]])])
        synth.write_lis(p("lis"), "error" if lis_error == label else "concluded",
                        measures=[("trise", trise), ("vfail", None)])


def write_mc(workdir, n=30, seed=3):
    d = os.path.join(workdir, "mc", "output", "rnom_27C")
    rng = np.random.RandomState(seed)
    tabs, rows = [], []
    for k in range(n):
        R = 1e3 + 100.0 / 3.0 * rng.randn()
        t, vi, vt = rk4_tran(R, C0)
        tabs.append(((float(k + 1),), t, {"v(out": vt}))
        rows.append([float(k + 1), cross(t, vt, 0.9) - cross(t, vt, 0.1), 27.0, 1.0])
    synth.write_post(os.path.join(d, "rc.tr0"), "TIME", ["v(out"], tabs, sweep_names=["monte_carlo"])
    synth.write_measure(os.path.join(d, "rc.mt0"), [("rc", ["index", "trise", "temper", "alter#"], rows)])
    synth.write_lis(os.path.join(d, "rc.lis"), "concluded")


def write_rf(workdir, hb_status="concluded"):
    d = os.path.join(workdir, "hb", "output", "rnom_27C")
    k = np.arange(6, dtype=float)
    f = k * 200e3
    vin = np.array([1.0 + 0j if kk == 1 else 0j for kk in k])
    vout = np.array([mna(fk, 1e3, C0)[0, 1] if kk == 1 else 0j for kk, fk in zip(k, f)])
    if hb_status == "concluded":
        synth.write_post(os.path.join(d, "rc_hb.hb0"), "HERTZ", ["v(out)", "v(in)"],
                         [((), f, {"v(out)": vout, "v(in)": vin})])
    synth.write_lis(os.path.join(d, "rc_hb.lis"), hb_status)
    d = os.path.join(workdir, "lin", "output", "rnom_27C")
    s = np.zeros((FREQ.size, 2, 2), dtype=complex)
    for i, fk in enumerate(FREQ):                     # source E = 1 behind 50 Ohm at one port, 50 Ohm at the other
        w, g, z0 = 2 * math.pi * fk, 1e-3, 50.0
        A = np.array([[1 / z0 + g, -g], [-g, g + 1j * w * C0 + 1 / z0]], dtype=complex)
        v1, v2 = np.linalg.solve(A, np.array([1 / z0, 0]))
        u1, u2 = np.linalg.solve(A, np.array([0, 1 / z0]))
        s[i] = [[2 * v1 - 1, 2 * u1], [2 * v2, 2 * u2 - 1]]
    write_touchstone(os.path.join(d, "rc_lin.s2p"), FREQ, s, fmt="MA")
    synth.write_post(os.path.join(d, "rc_lin.ac0"), "HERTZ", ["v(in", "v(out"], [((), FREQ, {"v(in": s[:, 0, 0],
                                                                                         "v(out": s[:, 1, 0]})])
    synth.write_lis(os.path.join(d, "rc_lin.lis"), "concluded")


def two_port_noise(rser, rsh, temp_k, t0=290.0, z0=50.0):
    """Noise parameters of series rser / shunt rsh by the noise correlation matrix (independent of selfcheck.py):
    C_Y = 4kT*Re(Y) (one-sided, passive network at T), chain form C_A = T C_Y T^H with T = [[0, B], [1, D]],
    B = -1/Y21, D = -Y11/Y21; F(Ys) = 1 + (C22 + 2 Re(Ys*C12) + |Ys|^2*C11)/(4kT0*Gs) with C = C_A.
    Returns (Fmin, F at Ys = 1/z0, Rn, Gamma_opt, S-matrix at z0)."""
    Y = np.array([[1 / rser, -1 / rser], [-1 / rser, 1 / rser + 1 / rsh]], dtype=complex)
    CY = 4 * KB * temp_k * Y.real
    T = np.array([[0, -1 / Y[1, 0]], [1, -Y[0, 0] / Y[1, 0]]], dtype=complex)
    CA = T @ CY @ T.conj().T
    c11, c12, c22 = CA[0, 0].real, CA[0, 1], CA[1, 1].real
    rn = c11 / (4 * KB * t0)
    yc = -np.conj(c12) / c11
    gu = c22 - abs(c12) ** 2 / c11
    gopt = math.sqrt(yc.real ** 2 + gu / c11)
    fmin = 1 + 2 * rn * (gopt - yc.real)
    ys = 1.0 / z0
    f50 = 1 + (c22 + 2 * np.real(ys * c12) + abs(ys) ** 2 * c11) / (4 * KB * t0 * ys)
    yopt = gopt + 1j * yc.imag
    gam = (1 / z0 - yopt) / (1 / z0 + yopt)
    S = (np.eye(2) - z0 * Y) @ np.linalg.inv(np.eye(2) + z0 * Y)
    return fmin, f50, rn, gam, S


def write_nf(workdir, nf_db=False, t0_as_t=False):
    """Synthetic .ac0 of the nf_lin case (.AC POI 1 1MEG SWEEP rser 10 100 10, .PROBE AC default probes)."""
    d = os.path.join(workdir, "nf", "output", "rnom_27C")
    names = ["nfmin", "nf", "rn", "gamma_opt", "g_as", "s21(db", "s11(db", "s22(db", "k_stability_factor"]
    tables = []
    T = 300.15
    for r in SC.NF_RSER:
        fmin, f50, rn, gam, S = two_port_noise(r, SC.NF_RSHUNT, T, t0=T if t0_as_t else 290.0)
        gas = abs(S[1, 0]) ** 2 / (1 - abs(S[1, 1]) ** 2)
        delta = np.linalg.det(S)
        k = (1 - abs(S[0, 0]) ** 2 - abs(S[1, 1]) ** 2 + abs(delta) ** 2) / (2 * abs(S[0, 1] * S[1, 0]))
        cols = {"nfmin": [fmin], "nf": [10 * math.log10(f50) if nf_db else f50], "rn": [rn],
                "gamma_opt": np.array([gam]), "g_as": [gas], "s21(db": [20 * math.log10(abs(S[1, 0]))],
                "s11(db": [20 * math.log10(abs(S[0, 0]))], "s22(db": [20 * math.log10(abs(S[1, 1]))],
                "k_stability_factor": [k]}
        tables.append(((r,), np.array([1e6]), cols))
    synth.write_post(os.path.join(d, "nf_lin.ac0"), "HERTZ", names, tables, sweep_names=["rser"])
    synth.write_lis(os.path.join(d, "nf_lin.lis"), "concluded")


def fails(results):
    return set(r.id for r in results if r.status == "FAIL")


def per_run(prefixes, labels=tuple(r[0] for r in RUNS)):
    return set("%s.%s" % (p, l) for p in prefixes for l in labels)


# ------------------------------------------------------------------------------------------------ tests
class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="selfcheck ")
        self.d = self._td.name
        self.w = os.path.join(self.d, "work dir")

    def tearDown(self):
        self._td.cleanup()

    def prepared(self, mc=False, rf=False, **faults):
        parts = SC.prepare(self.w, "true", 1, mc=mc, rf=rf)
        for p in parts:
            self.assertEqual(p.problems, [], p.key)
        write_main(self.w, **faults)
        if mc:
            write_mc(self.w)
        if rf:
            write_rf(self.w)
            write_nf(self.w)
        return parts


class ExampleFiles(unittest.TestCase):
    def test_json_matches_make_setup(self):
        nl = os.path.join(SC.EXAMPLE_DIR, SC.NETLIST)
        with open(default_setup_path(nl), "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(text, SC.make_setup(nl).dumps(SC.EXAMPLE_DIR),
                         "examples/rc_check/rc.sp.hspicetool.json is out of date: run "
                         "python3 -c 'from hspicetool import selfcheck; selfcheck.write_example_setup()'")
        s = Setup.load(default_setup_path(nl))
        self.assertEqual(os.path.abspath(s.netlist), os.path.abspath(nl))

    def test_netlists(self):
        nl = scan(os.path.join(SC.EXAMPLE_DIR, SC.NETLIST))
        self.assertEqual((nl.params["rval"].value, nl.params["cval"].value), (SC.R_NOM, SC.C_NOM))
        self.assertEqual(sorted(i.letter for i in nl.instances), ["c", "r", "v"])
        lin = scan(os.path.join(SC.EXAMPLE_DIR, SC.LIN_STEM + ".sp"))
        self.assertEqual(sorted(p.port for p in lin.ports()), [1, 2])
        nfl = scan(os.path.join(SC.EXAMPLE_DIR, SC.NF_STEM + ".sp"))
        self.assertEqual(sorted(p.port for p in nfl.ports()), [1, 2])
        self.assertEqual(float(nfl.params["rshunt"].value), SC.NF_RSHUNT)
        for name in (SC.NETLIST, SC.HB_STEM + ".sp", SC.LIN_STEM + ".sp", SC.NF_STEM + ".sp"):
            with open(os.path.join(SC.EXAMPLE_DIR, name)) as fh:
                text = fh.read().lower()
            for word in (".lib", ".include", ".tran", ".ac ", ".option", " nmos", " pmos"):
                self.assertNotIn(word, text, name)                # schematic only, ideal elements

    def test_closed_forms_against_numerics(self):
        for R in (1e3, 2e3):
            t, vi, vt = rk4_tran(R, C0)
            self.assertLess(np.max(np.abs(SC.step_response(t, R * C0) - vt)), 1e-6)
            self.assertAlmostEqual(cross(t, vt, 0.9) - cross(t, vt, 0.1), R * C0 * math.log(9), delta=1e-4 * R * C0)
            h = mna(FREQ, R, C0)[:, 1]
            self.assertLess(np.max(np.abs(SC.h_lowpass(FREQ, SC.corner_fc(R, C0)) - h)), 1e-12)
        self.assertAlmostEqual(SC.risetime_expected(1e-6, 1.0), 1e-6 * math.log(9), places=15)
        self.assertAlmostEqual(abs(SC.s21_series_r_shunt_c(1.0, 1e3, 1e-9)), 100.0 / 1100.0, places=9)
        self.assertAlmostEqual(SC.rms_noise(1e3, 1e-9, 27, 0.0, 1e30),               # kT/C limit
                               math.sqrt(KB * 300.15 / 1e-9), places=12)


class TwoPortNoise(Base):
    def test_closed_forms_agree_with_correlation_matrix(self):
        T = 300.15
        for r in SC.NF_RSER:
            fmin, f50, rn, gam, S = two_port_noise(r, SC.NF_RSHUNT, T)
            self.assertAlmostEqual(float(SC.passive_noise_factor(50.0, r, SC.NF_RSHUNT, T)), f50, places=10)
            fm, zopt = SC.passive_fmin(r, SC.NF_RSHUNT, T)
            self.assertAlmostEqual(fm / fmin, 1.0, places=8)
            self.assertAlmostEqual(zopt.real, math.sqrt(r * (r + SC.NF_RSHUNT)), delta=1e-3 * zopt.real)
            self.assertAlmostEqual(f50, fmin + 4 * (rn / 50) * abs(gam) ** 2 / abs(1 + gam) ** 2, places=10)
            ga = abs(S[1, 0]) ** 2 / (1 - abs(S[1, 1]) ** 2)                # Ga for Gamma_s = 0 from S
            self.assertAlmostEqual(float(SC.passive_available_gain(50.0, r, SC.NF_RSHUNT)), ga, places=10)

    def test_nf_setup_deck(self):
        parts = SC.prepare(self.w, "true", 1, rf=True)
        nf = [p for p in parts if p.key == "nf"][0]
        self.assertEqual(nf.problems, [])
        with open(nf.decks[0][1]) as fh:
            lines = fh.read().splitlines()
        self.assertIn(".AC POI 1 1MEG SWEEP rser 10 100 10", lines)
        self.assertIn(".LIN noisecalc=1", lines)
        self.assertIn(".PROBE AC nfmin nf rn gamma_opt g_as s21(db) s11(db) s22(db) k_stability_factor", lines)

    def test_pass_and_planted_faults(self):
        self.prepared(rf=True)
        res = SC.evaluate(self.w, rf=True)
        nf = dict((r.id, r) for r in res if r.id.startswith("rf.nf."))
        self.assertEqual(sorted(nf), ["rf.nf.nf", "rf.nf.nfmin", "rf.nf.rn_gopt", "rf.nf.run", "rf.nf.table"])
        self.assertEqual([r.line() for r in nf.values() if r.status != "PASS"], [])
        self.assertIn("T0 = 290 K", nf["rf.nf.nf"].line())
        write_nf(self.w, nf_db=True)                                       # NF written in dB
        res = SC.evaluate(self.w, rf=True)
        nf = dict((r.id, r) for r in res if r.id.startswith("rf.nf."))
        self.assertEqual(fails(res), {"rf.nf.nf", "rf.nf.rn_gopt"})
        self.assertIn("finding: NF is written in dB", " ".join(nf["rf.nf.nf"].details))
        write_nf(self.w, t0_as_t=True)                                     # T0 taken as the circuit temperature
        res = SC.evaluate(self.w, rf=True)
        nf = dict((r.id, r) for r in res if r.id.startswith("rf.nf."))
        self.assertEqual(fails(res), {"rf.nf.nf", "rf.nf.nfmin"})
        self.assertIn("T0 = T", " ".join(nf["rf.nf.nf"].details))
        os.unlink(os.path.join(self.w, "nf", "output", "rnom_27C", "nf_lin.lis"))
        res = SC.evaluate(self.w, rf=True)
        self.assertTrue(all(r.status == "SKIP" for r in res if r.id.startswith("rf.nf.")))


class Evaluate(Base):
    def test_all_pass(self):
        self.prepared(mc=True, rf=True)
        res = SC.evaluate(self.w, mc=True, rf=True)
        self.assertEqual([r.line() for r in res if r.status != "PASS"], [])
        n = len(res)
        self.assertGreater(n, 90)
        lines = SC.format_report(res)
        self.assertEqual(lines[-1], "SELFCHECK PASS: %d checks" % n)
        for r in res:
            self.assertTrue(r.line().startswith("PASS  %s  " % r.id))
            self.assertIn("  got ", r.line())
            self.assertIn("  expected ", r.line())
            self.assertIn("  tol ", r.line())
        out = os.environ.get("SELFCHECK_REPORT_COPY")             # for the hand-over notes (scratch only)
        if out:
            with open(out, "w") as fh:
                fh.write("\n".join(lines) + "\n")

    def test_not_requested_parts_are_skipped(self):
        self.prepared()
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), set())
        self.assertEqual(sorted(r.id for r in res if r.status == "SKIP"), ["mc", "rf"])
        self.assertTrue(SC.summary_line(res).endswith("checks, 2 skipped"))

    def test_c_off_by_5_percent(self):
        self.prepared(c_scale=1.05)
        got = fails(SC.evaluate(self.w))
        want = per_run(("ac.mag", "ac.phase", "ac.bw", "noise.rms", "tran.wave", "tran.risetime", "sweep.risetime",
                        "sweep.meas", "meas.trise", "meas.f3db"))
        want |= {"meas.vfinal.r2k_27C", "meas.vfinal.r2k_125C"}   # 1-exp(-9/2.1) vs 1-exp(-4.5): 2.7 mV; rnom 0.07 mV
        self.assertEqual(got, want)

    def test_onoise_power_density(self):
        self.prepared(onoise_sq=True)
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), per_run(("noise.onoise", "noise.rms")) | {"noise.temp.rnom", "noise.temp.r2k"})
        r = next(x for x in res if x.id == "noise.onoise.rnom_27C")
        self.assertIn("SQUARE", " ".join(r.details))
        self.assertIn("power density", " ".join(r.details))
        r = next(x for x in res if x.id == "noise.temp.rnom")
        self.assertIn("T2/T1", " ".join(r.details))

    def test_vp_in_radians(self):
        self.prepared(vp_rad=True)
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), per_run(("ac.vp",)))
        r = next(x for x in res if x.id == "ac.vp.r2k_125C")
        self.assertIn("vp is in radians", " ".join(r.details))

    def test_missing_ac0(self):
        self.prepared(drop={("ac0", "rnom_125C")})
        res = SC.evaluate(self.w)
        one = ("rnom_125C",)
        want = per_run(("files", "ac.mag", "ac.phase", "ac.vdb", "ac.vp", "ac.bw", "noise.onoise", "noise.inoise",
                        "noise.rms"), one) | {"struct.ac_cols", "noise.temp.rnom"}
        self.assertEqual(fails(res), want)
        r = next(x for x in res if x.id == "ac.mag.rnom_125C")
        self.assertEqual(r.got, "file missing")
        self.assertIn("file missing: %s" % os.path.join("output", "rnom_125C", "rc.ac0"), r.details)
        self.assertIn(os.path.join("output", "rnom_125C", "rc.ac0"), SC.summary_line(res))

    def test_lis_error(self):
        self.prepared(lis_error="r2k_125C")
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), {"run.r2k_125C"})
        r = next(x for x in res if x.id == "run.r2k_125C")
        self.assertIn("**error**", " ".join(r.details))

    def test_trise_off_by_3_percent(self):
        self.prepared(trise_off=("rnom_27C", 1.03))
        self.assertEqual(fails(SC.evaluate(self.w)), {"meas.trise.rnom_27C"})

    def test_transient_x_named_differently(self):
        self.prepared(tran_xname="TEMPO")
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), {"struct.tran_x", "struct.inferred"})
        r = next(x for x in res if x.id == "struct.tran_x")
        self.assertIn("'TEMPO'", r.got)
        self.assertIn("header tokens after the integer codes: TEMPO", " ".join(r.details))

    def test_mc_and_rf_failures(self):
        self.prepared(mc=True, rf=True)
        os.unlink(os.path.join(self.w, "mc", "output", "rnom_27C", "rc.mt0"))
        write_rf(self.w, hb_status="error")
        res = SC.evaluate(self.w, mc=True, rf=True)
        self.assertEqual(fails(res), {"mc.rows", "mc.order", "mc.mean"})
        skipped = [r for r in res if r.status == "SKIP"]
        self.assertEqual([r.id for r in skipped], ["rf.hb.run", "rf.hb.open", "rf.hb.x", "rf.hb.vin", "rf.hb.vout",
                                                   "rf.hb.phase"])
        self.assertIn("**error** (deck.sp:20) synthetic error number 1", skipped[0].details[0])
        self.assertEqual([r.status for r in res if r.id.startswith("rf.lin")], ["PASS"] * 3)

    def test_empty_layout_never_raises(self):
        os.makedirs(self.w)
        res = SC.evaluate(self.w, mc=True, rf=True)
        self.assertTrue(fails(res))
        self.assertTrue(all(r.status == "SKIP" for r in res if r.id.startswith("rf.")))
        self.assertTrue(SC.summary_line(res).startswith("SELFCHECK FAIL: "))


class RunAndCli(Base):
    def test_run_pass_cleans_results_unless_keep(self):
        def fake_simulate(parts, jobs=1, say=None):
            write_main(self.w)
            return {}
        for keep in (False, True):
            buf = io.StringIO()
            with mock.patch.object(SC, "simulate", fake_simulate):
                rc = SC.run(self.w, command="true", keep=keep, out=buf)
            text = buf.getvalue()
            self.assertEqual(rc, 0, text)
            self.assertTrue(text.strip().splitlines()[-1].startswith("SELFCHECK PASS: "), text[-400:])
            run_dir = os.path.join(self.w, "output", "rnom_27C")
            self.assertEqual(os.path.isfile(os.path.join(run_dir, "rc.tr0")), keep)
            self.assertTrue(os.path.isfile(os.path.join(run_dir, "rc.sp")))
            self.assertTrue(os.path.isfile(os.path.join(run_dir, "rc.lis")))
            with open(os.path.join(self.w, SC.REPORT)) as fh:
                rep = fh.read()
            self.assertEqual(rep.strip().splitlines()[-1], text.strip().splitlines()[-1])

    def test_cli_with_fake_hspice(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([sys.executable, LAUNCHER, "--selfcheck", "--hspice", FAKE_CMD, "--workdir", self.w,
                            "-j", "2"], cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=300, env=env)
        self.assertEqual(p.returncode, 1, p.stdout[-2000:] + p.stderr)
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        last = p.stdout.strip().splitlines()[-1]
        self.assertTrue(last.startswith("SELFCHECK FAIL: "), last)
        self.assertIn("look at", last)
        self.assertIn("file missing: %s" % os.path.join("output", "rnom_27C", "rc.tr0"), p.stdout)
        self.assertIn("PASS  run.rnom_27C", p.stdout)                # the fake writes a concluded listing
        self.assertTrue(os.path.isfile(os.path.join(self.w, SC.REPORT)))
        self.assertTrue(os.path.isfile(os.path.join(self.w, SC.MARKER)))

    def test_workdir_safety(self):
        os.makedirs(self.w)
        keep = os.path.join(self.w, "precious.txt")
        with open(keep, "w") as fh:
            fh.write("x")
        with self.assertRaises(SC.SelfcheckError):
            SC.claim_workdir(self.w)
        self.assertEqual(os.listdir(self.w), ["precious.txt"])
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([sys.executable, LAUNCHER, "--selfcheck", "--workdir", self.w], cwd=self.d,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60, env=env)
        self.assertEqual(p.returncode, 2)
        self.assertIn("not a selfcheck work directory", p.stderr)
        self.assertEqual(os.listdir(self.w), ["precious.txt"])
        # a previous selfcheck directory is reused: only its own entries are replaced
        w2 = os.path.join(self.d, "w2")
        SC.prepare(w2, "true")
        with open(os.path.join(w2, "notes.txt"), "w") as fh:
            fh.write("mine")
        stale = os.path.join(w2, "output", "old_run")
        os.makedirs(stale)
        SC.claim_workdir(w2)
        self.assertTrue(os.path.isfile(os.path.join(w2, "notes.txt")))
        self.assertFalse(os.path.exists(os.path.join(w2, "output")))
        # a file in the way
        f = os.path.join(self.d, "afile")
        open(f, "w").close()
        with self.assertRaises(SC.SelfcheckError):
            SC.claim_workdir(f)
        # an empty directory is accepted
        e = os.path.join(self.d, "empty")
        os.makedirs(e)
        SC.claim_workdir(e)
        self.assertTrue(os.path.isfile(os.path.join(e, SC.MARKER)))

    def test_cli_rejects_netlist(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([sys.executable, LAUNCHER, "x.sp", "--selfcheck"], cwd=self.d, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=60, env=env)
        self.assertEqual(p.returncode, 2)
        self.assertIn("takes no netlist", p.stderr)


if __name__ == "__main__":
    unittest.main()
