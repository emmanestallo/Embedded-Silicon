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
from hspicetool.units import parse_eng  # noqa: E402
from hspicetool import cli  # noqa: E402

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


def trap_tran(R, C, h):
    """Trapezoidal integration of the RC ODE with step h after the 1 ns edge (the simulator's own error, as on
    the first server run without DELMAX); returns t, vin, vout."""
    t = np.concatenate(([0.0, 1e-9], np.arange(1e-9 + h, 10e-6 + h / 2, h)))
    tau = R * C
    v = np.zeros(t.size)
    for k in range(t.size - 1):
        dt = t[k + 1] - t[k]
        a, b = vin_pulse(t[k]), vin_pulse(t[k + 1])
        v[k + 1] = (v[k] * (1 - dt / (2 * tau)) + dt / (2 * tau) * (a + b)) / (1 + dt / (2 * tau))
    return t, np.array([vin_pulse(x) for x in t]), v


def write_main(workdir, c_scale=1.0, onoise_sq=False, vp_rad=False, drop=(), lis_error=None, trise_off=None,
               tran_xname="TIME", dc_xname="VOLTS", ac_record=80, tran_step=None):
    """Synthetic results of the 4 main runs (planted faults by argument), in the two decks of each run: rc.* (OP,
    DC, AC, NOISE, the first TRAN) and rc__p2.* (the TRAN swept over cval).

    The defaults reproduce the shapes of the first server run (2026-12-12): .sw0 with x name VOLTS, .ac0 with
    the names v(out vdb(out vp(out onoise(mag inoise(mag and a header line break inside inoise(mag (the header
    written as a stream cut into ac_record-character lines; ac_record=None: free-form header, no cut).
    tran_step: .tr0 by the trapezoidal rule with this fixed step instead of the exact RK4 grid."""
    for label, R, temp in RUNS:
        d = os.path.join(workdir, "output", label)
        p = lambda s: os.path.join(d, "rc." + s)
        p2 = lambda s: os.path.join(d, "rc__p2." + s)
        C = C0 * c_scale
        T = temp + 273.15
        # DC: C open; v(out) = v(in) = vin, no current
        x = np.round(np.arange(11) * 0.1, 10)
        synth.write_post(p("sw0"), dc_xname, ["v(in", "v(out", "i(vin"], [((), x, {"v(in": x, "v(out": x,
                                                                                      "i(vin": np.zeros(x.size)})])
        # AC + NOISE in one file
        sol = mna(FREQ, R, C)
        vo = sol[:, 1]
        z = mna(FREQ, R, C, vac=0.0, inj=1.0)[:, 1]                    # v(out) per A of noise current across R
        on = math.sqrt(4 * KB * T / R) * np.abs(z)
        if onoise_sq:
            on = on ** 2
        vp = np.angle(vo) if vp_rad else np.degrees(np.angle(vo))
        cols = {"v(out": vo, "vdb(out": 20 * np.log10(np.abs(vo)), "vp(out": vp, "onoise(mag": on,
                "inoise(mag": math.sqrt(4 * KB * T / R) * np.abs(z) / np.abs(vo)}
        if ("ac0", label) not in drop and ("ac0", "*") not in drop:
            synth.write_post(p("ac0"), "HERTZ", ["v(out", "vdb(out", "vp(out", "onoise(mag", "inoise(mag"],
                             [((), FREQ, cols)], record=ac_record, straddle=("inoise(mag", 8) if ac_record else None)
        # TRAN
        t, vi, vt = rk4_tran(R, C) if tran_step is None else trap_tran(R, C, tran_step)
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
        synth.write_post(p2("tr0"), "TIME", ["v(in", "v(out", "i(vin"], tabs, sweep_names=["cval"])
        synth.write_measure(p2("mt0"), [("rc", ["cval", "trise", "vfinal", "vfail", "temper", "alter#"], rows)])
        f3 = f_at_db(R, C, -3.0103)
        gdc = 20 * math.log10(abs(mna(1e3, R, C)[0, 1]))
        synth.write_measure(p("ma0"), [("rc", ["f3db", "gdc", "temper", "alter#"], [[f3, gdc, temp, 1.0]])])
        synth.write_lis(p("lis"), "error" if lis_error == label else "concluded",
                        measures=[("trise", trise), ("vfail", None)])
        synth.write_lis(p2("lis"), "error" if lis_error == (label, 2) else "concluded",
                        measures=[("trise", r[1]) for r in rows] + [("vfail", None)] * len(rows))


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


def nf_members(t0_as_t=False):
    """Canonical values (power ratios, ohms, complex) of the nf_lin case per rser, from two_port_noise."""
    out = []
    T = 300.15
    for r in SC.NF_RSER:
        fmin, f50, rn, gam, S = two_port_noise(r, SC.NF_RSHUNT, T, t0=T if t0_as_t else 290.0)
        gas = abs(S[1, 0]) ** 2 / (1 - abs(S[1, 1]) ** 2)
        delta = np.linalg.det(S)
        k = (1 - abs(S[0, 0]) ** 2 - abs(S[1, 1]) ** 2 + abs(delta) ** 2) / (2 * abs(S[0, 1] * S[1, 0]))
        out.append(dict((n, np.array([v])) for n, v in (
            ("nfmin", fmin), ("nf", f50), ("rn", rn), ("gamma_opt", complex(gam)), ("g_as", gas), ("s21", S[1, 0]),
            ("s11", S[0, 0]), ("s22", S[1, 1]), ("k_stability_factor", k))))
    return out


def write_nf(workdir, form="observed", phase=True, nf_db=False, t0_as_t=False):
    """Synthetic .ac0 of the nf_lin case (.AC POI 1 1MEG SWEEP rser 10 100 10, .PROBE AC default probes) in the
    observed form (postfile O4; phase: gamma_op(phase as the tool assumes for gamma_opt(p)) or the guide form.
    nf_db (guide form): a plain nf column holding dB values (a planted fault)."""
    d = os.path.join(workdir, "nf", "output", "rnom_27C")
    members = nf_members(t0_as_t)
    if nf_db:
        for m in members:
            m["nf"] = 10 * np.log10(m["nf"])
    synth.write_lin_noise_post(os.path.join(d, "nf_lin.ac0"), "rser", SC.NF_RSER, [1e6], members, form=form,
                               phase=phase)
    synth.write_lis(os.path.join(d, "nf_lin.lis"), "concluded")


# --------------------------------------------------------------- phase-noise case (van der Pol oscillator)
PN_RUNS = (("rnom_27C", 27.0), ("rnom_125C", 125.0))
_VDP = {}


def vdp_numeric():
    """Steady state of osc_pn.sp by RK4 of the circuit equations (independent of the closed forms in selfcheck.py):
    C v' = -(v/R + iL - gneg*v + gcub*v^3), L iL' = v, in the time s = t/sqrt(L*C) with j = iL*sqrt(L/C); 150
    periods of 256 steps from v = 0.1 V. Returns (fosc in Hz, complex peak phasors of harmonics 0..7 of v(out)),
    from the zero crossings and an FFT over the last full period. Cached (about 0.4 s)."""
    if "r" in _VDP:
        return _VDP["r"]
    L, C, R, gneg, gcub = 10e-6, 1e-9, 2e3, 1e-3, 0.6666667e-3
    z = math.sqrt(L / C)

    def fn(y):
        v, j = y
        return np.array([-(v / R * z + j - gneg * z * v + gcub * z * v ** 3), v])
    n = 256
    h = 2 * math.pi / n
    y = np.array([0.1, 0.0])
    N = n * 150
    vs = np.empty(N)
    for k in range(N):
        k1 = fn(y)
        k2 = fn(y + h / 2 * k1)
        k3 = fn(y + h / 2 * k2)
        k4 = fn(y + h * k3)
        y = y + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        vs[k] = y[0]
    s = (np.arange(N) + 1) * h
    idx = np.flatnonzero((vs[:-1] < 0) & (vs[1:] >= 0))
    idx = idx[idx > N - n * 60]
    tc = s[idx] - vs[idx + 1] * h / (vs[idx + 1] - vs[idx])
    per = float(np.mean(np.diff(tc)))
    m = 1024
    vv = np.interp(tc[-2] + np.arange(m) / m * per, s, vs)
    c = np.fft.rfft(vv)[:8] / m * 2
    c[0] /= 2
    _VDP["r"] = (1.0 / (per * math.sqrt(L * C)), c)
    return _VDP["r"]


def isf_level(df, temp_c, v0=1.0, R=2e3, C=1e-9):
    """L(df) from the impulse-sensitivity form (Hajimiri-Lee), written independently of selfcheck.pn_level:
    L = 10*log10(Gamma_rms^2 * (i_n^2/df) / (2 * q_max^2 * (2*pi*df)^2)), Gamma_rms^2 = 1/2, i_n^2/df = 4kT/R,
    q_max = C*v0."""
    df = np.asarray(df, dtype=float)
    return 10 * np.log10(0.5 * (4 * KB * (temp_c + 273.15) / R) / (2 * (C * v0) ** 2 * (2 * math.pi * df) ** 2))


def write_pn(workdir, form="observed", name=None, offset_db=0.0, linear=False, amp_scale=1.0, pn_amp_scale=1.0,
             slope=-20.0, drop=(), same_as_27=False, x_absolute=False, runs=PN_RUNS, hb_form="observed",
             hb_counts=None):
    """Synthetic results of the --pn case per run: .hb0 from the RK4 steady state (vdp_numeric; amp_scale scales
    every phasor, a planted wrong amplitude), .pn0 from isf_level at the DEC 20 offsets (form/name of
    synth.write_phasenoise_post) and a concluded listing. Planted faults: offset_db added to L (3.0103: S_phi
    instead of L), linear (10^(L/10) written instead of dB), pn_amp_scale (L of an oscillator of that amplitude),
    slope (dB/decade, pivot at 10 kHz), drop {(suffix, label)} files not written, same_as_27 (the 125 C .pn0 holds
    the 27 C values), x_absolute (x = fosc + offset). Defaults: the observed shapes of postfile O7 (.hb0 with n0 f0
    and counts 4 0 0, .pn0 with nlp_l(f)); hb_form/hb_counts as synth.write_hbosc_post."""
    fosc, ph = vdp_numeric()
    off = 1e3 * 10.0 ** (np.arange(41) / 20.0)
    for label, temp in runs:
        d = os.path.join(workdir, "pn", "output", label)
        if ("hb0", label) not in drop:
            synth.write_hbosc_post(os.path.join(d, "osc_pn.hb0"), fosc, ph * amp_scale, counts=hb_counts,
                                   form=hb_form)
        lev = isf_level(1e4, 27.0 if same_as_27 else temp, v0=pn_amp_scale) + slope * np.log10(off / 1e4) + offset_db
        if ("pn0", label) not in drop:
            synth.write_phasenoise_post(os.path.join(d, "osc_pn.pn0"), off + (fosc if x_absolute else 0.0),
                                        10 ** (lev / 10) if linear else lev, form=form, name=name)
        synth.write_lis(os.path.join(d, "osc_pn.lis"), "concluded")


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

    def prepared(self, mc=False, rf=False, pn=False, **faults):
        parts = SC.prepare(self.w, "true", 1, mc=mc, rf=rf, pn=pn)
        for p in parts:
            self.assertEqual(p.problems, [], p.key)
        write_main(self.w, **faults)
        if mc:
            write_mc(self.w)
        if rf:
            write_rf(self.w)
            write_nf(self.w)
        if pn:
            write_pn(self.w)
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
        osc = scan(os.path.join(SC.EXAMPLE_DIR, SC.PN_STEM + ".sp"))
        self.assertEqual(sorted(i.letter for i in osc.instances), ["c", "g", "l", "r"])
        self.assertTrue(np.allclose([parse_eng(osc.params[k].value) for k in ("lval", "cval", "rval", "gneg", "gcub")],
                                    [SC.PN_L, SC.PN_C, SC.PN_R, SC.PN_GNEG, SC.PN_GCUB], rtol=1e-12, atol=0))
        for name in (SC.NETLIST, SC.HB_STEM + ".sp", SC.LIN_STEM + ".sp", SC.NF_STEM + ".sp", SC.PN_STEM + ".sp"):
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
        self.assertIn(".PROBE AC nfmin nf rn gamma_opt(m) gamma_opt(p) g_as s21(db) s11(db) s22(db) "
                      "k_stability_factor", lines)

    NF_IDS = ["rf.nf.forms", "rf.nf.gopt", "rf.nf.nf", "rf.nf.nfmin", "rf.nf.rn_gopt", "rf.nf.run", "rf.nf.table"]

    def nf_results(self):
        res = SC.evaluate(self.w, rf=True)
        return res, dict((r.id, r) for r in res if r.id.startswith("rf.nf."))

    def test_observed_form_with_phase(self):
        """Variant 1: the observed form (nfmin(db ... gamma_op(mag gamma_op(phase, postfile O4/O5): all PASS."""
        self.prepared(rf=True)
        res, nf = self.nf_results()
        self.assertEqual(sorted(nf), self.NF_IDS)
        self.assertEqual([r.line() for r in nf.values() if r.status != "PASS"], [])
        self.assertIn("header names: HERTZ nfmin(db nf(db rn(mag gamma_op(mag gamma_op(phase g_as(mag s21(db s11(db "
                      "s22(db k_stabil(mag rser", nf["rf.nf.table"].got)
        self.assertIn("header counts 0001 0010 0001 0000 0000 2001 (fields 1+2+3 = 12 = 12 names)",
                      nf["rf.nf.table"].got)
        self.assertIn("gamma_opt: gamma_op(mag [magnitude], gamma_op(phase [phase, degrees]", nf["rf.nf.forms"].got)
        self.assertIn("nfmin: nfmin(db [dB]", nf["rf.nf.forms"].got)
        self.assertIn("k_stability_factor: k_stabil(mag [magnitude]", nf["rf.nf.forms"].got)
        self.assertIn("read from dB (nf(db)", nf["rf.nf.nf"].got)
        self.assertIn("read from dB (nfmin(db)", nf["rf.nf.nfmin"].got)
        self.assertRegex(nf["rf.nf.nf"].got, r"^\d\.\d+ = \d\.\d{4} dB @ ")         # ratio and dB
        self.assertIn("T0 = 290 K", nf["rf.nf.nf"].line())

    def test_guide_form(self):
        """Variant 2: the form of the 2008 guide (plain names, power ratios, complex gamma_opt): all PASS."""
        self.prepared(rf=True)
        write_nf(self.w, form="guide")
        res, nf = self.nf_results()
        self.assertEqual(sorted(nf), self.NF_IDS)
        self.assertEqual([r.line() for r in nf.values() if r.status != "PASS"], [])
        self.assertIn("read from ratio (nf)", nf["rf.nf.nf"].got)
        self.assertIn("gamma_opt: gamma_opt [plain]", nf["rf.nf.forms"].got)
        self.assertIn("header counts: none", nf["rf.nf.table"].got)

    def test_observed_form_magnitude_only(self):
        """Variant 3: the observed form as the server wrote it (gamma_op(mag only): rn_gopt and gopt FAIL naming the
        stored signal and the missing phase, everything else PASS."""
        self.prepared(rf=True)
        write_nf(self.w, phase=False)
        res, nf = self.nf_results()
        self.assertEqual(fails(res), {"rf.nf.rn_gopt", "rf.nf.gopt"})
        self.assertEqual(sorted(nf), self.NF_IDS)
        r = nf["rf.nf.rn_gopt"]
        self.assertEqual(r.got, "phase of gamma_opt not in the file")
        det = " ".join(r.details)
        self.assertIn("gamma_op(mag", det)
        self.assertIn("its phase is not in the file", det)
        self.assertIn("add .PROBE AC gamma_opt(m) gamma_opt(p)", det)
        g = nf["rf.nf.gopt"]
        self.assertIn("phase not in the file", g.got)
        self.assertIn("|gamma_opt|", g.got)
        self.assertIn("magnitude alone: worst |got| - |expected|", " ".join(g.details))
        self.assertIn("within the 2e-3 tolerance", " ".join(g.details))

    def test_unreadable_nf_file_shows_header_names(self):
        """rf.nf.table on a FAIL (file not readable) still shows the header names in its line."""
        self.prepared(rf=True)
        p = os.path.join(self.w, "nf", "output", "rnom_27C", "nf_lin.ac0")
        with open(p, "w") as fh:                         # 3 values per table: no layout of 9 signals fits
            fh.write("* bad\n 1 1 1\nHERTZ nfmin(db gamma_op(mag rser\n$&%#\n"
                     "0.1000000E+020.1000000E+070.1000000E+31\n")
        res, nf = self.nf_results()
        r = nf["rf.nf.table"]
        self.assertEqual(r.status, "FAIL")
        self.assertIn("not readable; header tokens after the integer codes: HERTZ nfmin(db gamma_op(mag rser", r.got)

    def test_pass_and_planted_faults(self):
        self.prepared(rf=True)
        write_nf(self.w, form="guide", nf_db=True)                         # plain NF holding dB values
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


PN_IDS = sorted(["pn.hb.open", "pn.open", "pn.temp"] + ["%s.%s" % (p, l) for p in (
    "pn.run", "pn.files", "pn.fosc", "pn.amp", "pn.h3", "pn.level", "pn.slope", "pn.jitter") for l, _ in PN_RUNS])


def pn_per_run(prefixes, labels=tuple(l for l, _ in PN_RUNS)):
    return set("%s.%s" % (p, l) for p in prefixes for l in labels)


class PhaseNoise(Base):
    def pn(self):
        res = SC.evaluate(self.w, pn=True)
        return res, dict((r.id, r) for r in res if r.id.startswith("pn."))

    def test_closed_form_numbers(self):
        """The numbers of the brief, the formulas against each other and against the RK4 steady state."""
        self.assertAlmostEqual(SC.vdp_eps(), 0.05, places=12)
        f0 = 1 / (2 * math.pi * math.sqrt(SC.PN_L * SC.PN_C))
        self.assertAlmostEqual(f0, 1.59155e6, delta=1.0)
        self.assertAlmostEqual(SC.vdp_fosc() / f0, 1 - 0.05 ** 2 / 16, places=14)
        self.assertAlmostEqual(SC.vdp_amplitude(), 1.0000, places=4)
        self.assertAlmostEqual(SC.vdp_h3_ratio(), 0.00625, places=12)
        self.assertAlmostEqual(float(SC.pn_level(1e4, 27.0)), -152.80, delta=0.005)
        self.assertAlmostEqual(float(SC.pn_level(1e4, 125.0) - SC.pn_level(1e4, 27.0)), 1.227, delta=5e-4)
        self.assertAlmostEqual(float(SC.pn_level(1e5, 27.0) - SC.pn_level(1e4, 27.0)), -20.0, places=10)
        x = SC.pn_offsets()
        self.assertEqual(x.size, 41)
        self.assertAlmostEqual(x[20], 1e4, places=6)
        self.assertAlmostEqual(x[-1], 1e5, places=5)
        for T in SC.PN_TEMPS:                                     # ISF form, written independently
            self.assertLess(float(np.max(np.abs(SC.pn_level(x, T) - isf_level(x, T, SC.vdp_amplitude())))), 1e-9)
        # integrated jitter: closed form against a fine numerical integral of 2*L (log grid, trapezoid)
        f = np.logspace(3, 5, 200001)
        s = 2 * 10 ** (SC.pn_level(f, 27.0) / 10)
        phi_num = math.sqrt(float(np.sum((s[1:] + s[:-1]) / 2 * np.diff(f))))
        phi, tj = SC.pn_jitter(1e3, 1e5, SC.vdp_fosc(), 27.0)
        self.assertAlmostEqual(phi / phi_num, 1.0, places=6)
        self.assertAlmostEqual(tj, phi / (2 * math.pi * SC.vdp_fosc()), places=25)
        self.assertAlmostEqual(tj, 1.0196e-12, delta=1e-16)
        self.assertAlmostEqual(SC.pn_k(27.0) / 1e8, 10 ** (float(SC.pn_level(1e4, 27.0)) / 10), delta=1e-25)
        # the RK4 steady state of the circuit equations
        fosc, ph = vdp_numeric()
        self.assertAlmostEqual(fosc / SC.vdp_fosc(), 1.0, places=6)
        self.assertAlmostEqual(abs(ph[1]) / SC.vdp_amplitude(), 1.0, delta=1e-3)
        self.assertAlmostEqual(abs(ph[3]) / abs(ph[1]) / SC.vdp_h3_ratio(), 1.0, delta=0.02)

    def test_viewer_jitter_integration_error(self):
        """The viewer's jitter function on the exact K/df^2 curve at DEC 20: the power-law interpolation of psd2rms
        is exact for 1/df^2, the error is at rounding level (far below the 0.5 % limit; DEC 20 is kept)."""
        from hspicetool.results.dataset import ResultTable
        for ppd in (SC.PN_PPD, 5):
            x = SC.pn_offsets(ppd)
            for T in SC.PN_TEMPS:
                t = ResultTable.from_arrays("pn", "HERTZ", "Hz", x, {"phnoise": SC.pn_level(x, T)})
                got, expr = SC._viewer_jitter(t, "phnoise", SC.PN_F1, SC.PN_F2, SC.vdp_fosc())
                want = SC.pn_jitter(SC.PN_F1, SC.PN_F2, SC.vdp_fosc(), T)[1]
                self.assertLess(abs(got / want - 1), 1e-12, (ppd, T))
                self.assertTrue(expr.startswith("sqrt(2)*psd2rms(10^(phnoise/10), 1000, 100000)/(2*pi*"), expr)

    def test_pn_setup_deck(self):
        """One deck per run holding exactly one .HBOSC and one .PHASENOISE (the split rule keeps them together)."""
        parts = SC.prepare(self.w, "true", 1, pn=True)
        pn = [p for p in parts if p.key == "pn"][0]
        self.assertEqual(pn.problems, [])
        self.assertEqual([(r.label, os.path.basename(p)) for r, p in pn.decks],
                         [("rnom_27C", "osc_pn.sp"), ("rnom_125C", "osc_pn.sp")])
        for run, path in pn.decks:
            with open(path) as fh:
                lines = fh.read().splitlines()
            code = [ln for ln in lines if ln.startswith(".") and ln.split()[0] in (".HBOSC", ".PHASENOISE", ".PROBE",
                                                                                   ".TEMP", ".HB", ".OPTION")]
            self.assertEqual(code, [".TEMP %g" % run.temp, ".OPTION POST=2 POST_VERSION=2001 PROBE=1",
                                    ".HBOSC TONE=1.59MEG NHARMS=7 PROBENODE=out,0,1 FSPTS=20,1.4MEG,1.8MEG",
                                    ".PHASENOISE v(out) DEC 20 1k 100k method=0 carrierindex=1",
                                    ".PROBE HB v(out)", ".PROBE PHASENOISE phnoise"])
            self.assertIn("g1 out 0 cur='-gneg*v(out)+gcub*v(out)*v(out)*v(out)'", lines)

    def test_all_pass_both_forms(self):
        for form, name, spelled in (("observed", None, "nlp_l(f)"), ("typed", None, "phnoise(db"),
                                    ("plain", None, "phnoise"), ("plain", "PHNOISE", "PHNOISE"),
                                    ("typed", "phnoise(dbc", "phnoise(dbc")):
            self.prepared(pn=True)
            write_pn(self.w, form=form, name=name, hb_form="observed" if form == "observed" else "plain",
                     hb_counts=(2, 0, 0, 0, 0, 2001) if form == "typed" else None)
            res, pn = self.pn()
            self.assertEqual(sorted(pn), PN_IDS)
            self.assertEqual([r.line() for r in pn.values() if r.status != "PASS"], [], form)
            self.assertIn("phnoise -> %r" % spelled, pn["pn.open"].got)
            self.assertIn("in all 2 runs", pn["pn.open"].got)
            self.assertIn("[dBc/Hz]", pn["pn.open"].got)
            self.assertIn("x 'HERTZ'", pn["pn.hb.open"].got)
            if form == "observed":
                self.assertIn("signals nlp_l(f) real [names = counts]; units nlp_l(f) [dBc/Hz]; header counts 0001 "
                              "0001 0000 0000 0000 2001 (fields 1+2+3 = 2 = 2 names); header carrier_mag 1.00002 in "
                              "all 2 runs", pn["pn.open"].got)
                self.assertIn("signals v(out) complex [names = counts], n0 real [names = counts], f0 real [names = "
                              "counts]; header counts 0004 0000 0000", pn["pn.hb.open"].got)
            elif form == "typed":
                self.assertIn("header counts 0001 0001 0000 0000 0000 2001", pn["pn.open"].got)
                self.assertIn("signals %s real [names = counts]" % spelled, pn["pn.open"].got)
                self.assertIn("v(out) complex [names = counts]; header counts 0002 0000 0000", pn["pn.hb.open"].got)
                self.assertIn("joined across header line breaks: phno+ise(", pn["pn.open"].got)
            else:
                self.assertIn("signals %s real [names; no counts]" % spelled, pn["pn.open"].got)
                self.assertIn("v(out) complex [names; no counts]; header counts: none", pn["pn.hb.open"].got)
            self.assertIn("files of osc_pn: osc_pn.hb0 osc_pn.lis osc_pn.pn0 osc_pn.sp", pn["pn.files.rnom_27C"].got)
            self.assertIn("signal %s" % spelled, pn["pn.level.rnom_125C"].got)
        out = os.environ.get("SELFCHECK_PN_REPORT_COPY")       # for the hand-over notes (scratch only)
        if out:
            with open(out, "w") as fh:
                fh.write("\n".join(SC.format_report(res)) + "\n")

    def test_double_sideband(self):
        self.prepared(pn=True)
        write_pn(self.w, offset_db=10 * math.log10(2))
        res, pn = self.pn()
        self.assertEqual(fails(res), pn_per_run(("pn.level", "pn.jitter")))
        det = " ".join(pn["pn.level.rnom_27C"].details)
        self.assertIn("finding: the values equal the closed form + 3.01 dB at every point: the double-sideband", det)
        self.assertIn("mean got - expected = +3.010 dB", det)
        det = " ".join(pn["pn.jitter.rnom_27C"].details)
        self.assertIn("got = sqrt(2) x expected", det)
        self.assertIn("integration error of the function alone", det)

    def test_linear_instead_of_db(self):
        self.prepared(pn=True)
        write_pn(self.w, linear=True)
        res, pn = self.pn()
        self.assertEqual(fails(res), pn_per_run(("pn.level", "pn.slope", "pn.jitter")) | {"pn.temp"})
        self.assertIn("finding: the values are positive, linear ratios rather than dB (10*log10 of them matches the "
                      "closed form)", pn["pn.level.rnom_27C"].details)
        self.assertIn("linear ratios rather than dB", " ".join(pn["pn.slope.rnom_27C"].details))
        self.assertIn("linear ratios rather than dB", " ".join(pn["pn.temp"].details))

    def test_wrong_amplitude(self):
        self.prepared(pn=True)
        write_pn(self.w, amp_scale=0.9)                      # .hb0 only: the phase noise still matches V0
        res, pn = self.pn()
        self.assertEqual(fails(res), pn_per_run(("pn.amp",)))
        self.assertRegex(" ".join(pn["pn.amp.rnom_27C"].details), r"got/expected = 0\.(8999|9000)")
        write_pn(self.w, amp_scale=0.8, pn_amp_scale=0.8)    # an oscillator at 0.8 V: L is 1.94 dB higher
        res, pn = self.pn()
        self.assertEqual(fails(res), pn_per_run(("pn.amp", "pn.level", "pn.jitter")))
        self.assertIn("finding: the values match the closed form with the simulated amplitude |V1| = 799.98 mV",
                      " ".join(pn["pn.level.rnom_125C"].details))
        write_pn(self.w, amp_scale=1 / math.sqrt(2))         # RMS phasors
        res, pn = self.pn()
        self.assertIn("stored as RMS", " ".join(pn["pn.amp.rnom_27C"].details))

    def test_wrong_slope(self):
        self.prepared(pn=True)
        write_pn(self.w, slope=-30.0)
        res, pn = self.pn()
        self.assertIn("pn.slope.rnom_27C", fails(res))
        self.assertTrue(fails(res) <= pn_per_run(("pn.slope", "pn.level", "pn.jitter")), fails(res))
        self.assertTrue(pn["pn.slope.rnom_27C"].got.startswith("-30.000 dB/decade (41 points"))
        self.assertIn("slope from 1 kHz to 10 kHz: -30.000 dB/decade", pn["pn.slope.rnom_27C"].details)

    def test_missing_pn0(self):
        self.prepared(pn=True)
        os.unlink(os.path.join(self.w, "pn", "output", "rnom_125C", "osc_pn.pn0"))
        res, pn = self.pn()
        self.assertEqual(fails(res), pn_per_run(("pn.files", "pn.level", "pn.slope", "pn.jitter"), ("rnom_125C",)) |
                         {"pn.open", "pn.temp"})
        self.assertEqual(pn["pn.files.rnom_125C"].got, "missing osc_pn.pn0; files of osc_pn: osc_pn.hb0 osc_pn.lis "
                                                       "osc_pn.sp")
        self.assertIn("file missing in rnom_125C", pn["pn.open"].got)
        self.assertIn("phnoise -> 'nlp_l(f)'", pn["pn.open"].got)
        self.assertEqual(pn["pn.level.rnom_125C"].got, "file missing")

    def test_unexpected_suffix_listed(self):
        self.prepared(pn=True)
        d = os.path.join(self.w, "pn", "output", "rnom_27C")
        os.rename(os.path.join(d, "osc_pn.pn0"), os.path.join(d, "osc_pn.printpn0"))
        res, pn = self.pn()
        r = pn["pn.files.rnom_27C"]
        self.assertEqual(r.status, "FAIL")
        self.assertEqual(r.got, "missing osc_pn.pn0; files of osc_pn: osc_pn.hb0 osc_pn.lis osc_pn.printpn0 osc_pn.sp")

    def test_125C_equals_27C(self):
        self.prepared(pn=True)
        write_pn(self.w, same_as_27=True, runs=PN_RUNS[1:])
        res, pn = self.pn()
        self.assertEqual(fails(res), {"pn.temp", "pn.level.rnom_125C", "pn.jitter.rnom_125C"})
        self.assertIn("both runs give the same value", " ".join(pn["pn.temp"].details))
        self.assertTrue(pn["pn.temp"].got.startswith("0.0000 dB"), pn["pn.temp"].got)
        self.assertIn("finding: the values match the closed form at 27 C, not at the run temperature 125 C",
                      pn["pn.level.rnom_125C"].details)

    def test_x_axis_absolute_frequency(self):
        self.prepared(pn=True)
        write_pn(self.w, x_absolute=True)
        res, pn = self.pn()
        det = pn["pn.level.rnom_27C"].details
        self.assertEqual(pn["pn.level.rnom_27C"].status, "FAIL")
        self.assertIn("finding: the x axis is the absolute frequency fosc + df, not the offset", det)
        self.assertIn("finding: the values match the closed form at the setup's offsets: the x axis is not the offset "
                      "frequency", det)

    def test_run_error_and_no_results(self):
        """A listing with an error and no waveform files: FAIL lines with the listing's first error line, the
        files present, and 'file missing' -- never a Python error."""
        self.prepared(pn=True)
        d = os.path.join(self.w, "pn", "output", "rnom_27C")
        for s in ("hb0", "pn0"):
            os.unlink(os.path.join(d, "osc_pn." + s))
        synth.write_lis(os.path.join(d, "osc_pn.lis"), "error")
        res, pn = self.pn()
        self.assertEqual(sorted(pn), PN_IDS)
        self.assertEqual(fails(res), pn_per_run(("pn.run", "pn.files", "pn.fosc", "pn.amp", "pn.h3", "pn.level",
                                                 "pn.slope", "pn.jitter"), ("rnom_27C",)) |
                         {"pn.hb.open", "pn.open", "pn.temp"})
        self.assertIn("**error** (deck.sp:20) synthetic error number 1", " ".join(pn["pn.run.rnom_27C"].details))
        self.assertEqual(pn["pn.files.rnom_27C"].got, "missing osc_pn.hb0 osc_pn.pn0; files of osc_pn: osc_pn.lis "
                                                      "osc_pn.sp")

    def test_two_phase_noise_signals_do_not_resolve(self):
        """Two `_l(f)` signals in one .pn0: phnoise is not resolved; pn.open and pn.level name the candidates."""
        self.prepared(pn=True)
        off = SC.pn_offsets()
        for label, temp in PN_RUNS:
            lev = isf_level(off, temp)
            synth.write_post(os.path.join(self.w, "pn", "output", label, "osc_pn.pn0"), "HERTZ",
                             ["nlp_l(f)", "pac_l(f)"], [((), off, {"nlp_l(f)": lev, "pac_l(f)": lev})])
        res, pn = self.pn()
        self.assertEqual(fails(res), pn_per_run(("pn.level", "pn.slope", "pn.jitter")) | {"pn.open", "pn.temp"})
        self.assertIn("phnoise NOT FOUND (several phase-noise signals: nlp_l(f), pac_l(f))", pn["pn.open"].got)
        self.assertIn("(several phase-noise signals: nlp_l(f), pac_l(f))", " ".join(pn["pn.level.rnom_27C"].details))

    def test_other_cases_unchanged(self):
        """--pn adds only pn.* checks (and replaces the pn SKIP line); every other check id stays the same."""
        self.prepared(mc=True, rf=True, pn=True)
        without = [r.id for r in SC.evaluate(self.w, mc=True, rf=True)]
        with_pn = [r.id for r in SC.evaluate(self.w, mc=True, rf=True, pn=True)]
        self.assertEqual([i for i in without if i != "pn"], [i for i in with_pn if not i.startswith("pn.")])
        self.assertEqual(sorted(i for i in with_pn if i.startswith("pn.")), PN_IDS)
        self.assertEqual(without[-1], "pn")


class Evaluate(Base):
    def test_all_pass(self):
        self.prepared(mc=True, rf=True, pn=True)
        res = SC.evaluate(self.w, mc=True, rf=True, pn=True)
        self.assertEqual([r.line() for r in res if r.status != "PASS"], [])
        n = len(res)
        self.assertGreater(n, 90)
        lines = SC.format_report(res)
        self.assertEqual(lines[-1], "SELFCHECK PASS: %d checks" % n)
        hb = next(r for r in res if r.id == "rf.hb.open")
        self.assertIn("signals v(out) complex [names; no counts], v(in) complex [names; no counts]; header counts: none",
                      hb.got)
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
        self.assertEqual(sorted(r.id for r in res if r.status == "SKIP"), ["mc", "pn", "rf"])
        self.assertTrue(SC.summary_line(res).endswith("checks, 3 skipped"))
        r = next(x for x in res if x.id == "pn")
        self.assertEqual(r.details, ["run with --pn to include them"])
        self.assertEqual(r.section, "phase noise")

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
                        "noise.rms"), one) | {"struct.ac_cols", "struct.noise_names", "noise.temp.rnom"}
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

    def test_observed_shapes_struct_lines(self):
        """The defaults of write_main are the shapes of the first server run: VOLTS, inoise(mag cut by a line break."""
        self.prepared()
        res = dict((r.id, r) for r in SC.evaluate(self.w))
        self.assertEqual(res["struct.dc_x"].status, "PASS")
        self.assertIn("'VOLTS' in all 4 runs", res["struct.dc_x"].got)
        r = res["struct.noise_names"]
        self.assertEqual(r.status, "PASS")
        self.assertIn("inoise -> 'inoise(mag'", r.got)
        self.assertIn("joined across line breaks: inoise(m+ag in all 4 runs", r.got)
        write_main(self.w, ac_record=None, dc_xname="vin")      # free-form .ac0 header, no cut; x named vin
        res = dict((r.id, r) for r in SC.evaluate(self.w))
        self.assertEqual([r.line() for r in res.values() if r.status == "FAIL"], [])
        self.assertIn("free-form", res["struct.noise_names"].got)
        self.assertIn("'vin' in all 4 runs", res["struct.dc_x"].got)

    def test_mt0_missing(self):
        """As on the first server run: no .mt0 in any run. Only the checks that need .mt0 fail, and the files lines
        carry the reader's warning, the measure files present (rows, columns) and the listing's measure counts."""
        self.prepared()
        for label, _, _ in RUNS:
            os.unlink(os.path.join(self.w, "output", label, "rc.mt0"))
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), per_run(("files", "meas.trise", "meas.vfinal", "meas.vfail")) | {"corners.table"})
        r = next(x for x in res if x.id == "files.rnom_27C")
        det = "\n".join(r.details)
        self.assertIn("rc.mt0 missing: the deck has 1 .TRAN statement(s) and .MEASURE TRAN lines", det)
        self.assertIn("measures of statement 1 (.TRAN 10n 10u) are not available", det)
        self.assertIn("%s: 3 row(s), columns cval trise vfinal vfail temper alter#"
                      % os.path.join("output", "rnom_27C", "rc__p2.mt0"), det)
        self.assertIn("%s: 1 row(s), columns f3db gdc temper alter#" % os.path.join("output", "rnom_27C", "rc.ma0"),
                      det)
        self.assertIn("measure names echoed in %s: trise x1, vfail x1" % os.path.join("output", "rnom_27C", "rc.lis"),
                      det)
        out = os.environ.get("SELFCHECK_MT0_REPORT_COPY")      # for the hand-over notes (scratch only)
        if out:
            with open(out, "w") as fh:
                fh.write("\n".join(SC.format_report(res)) + "\n")

    def test_two_decks_per_run(self):
        """The main case writes two decks per run (rc.sp and rc__p2.sp for the swept .TRAN): 8 jobs for the 4 runs."""
        parts = SC.prepare(self.w, "true", 1)
        main = parts[0]
        self.assertEqual(main.problems, [])
        self.assertEqual(len(main.decks), 8)
        for label, _, _ in RUNS:
            d = os.path.join(self.w, "output", label)
            self.assertEqual([p for r, p in main.decks if r.label == label],
                             [os.path.join(d, "rc.sp"), os.path.join(d, "rc__p2.sp")])
            with open(os.path.join(d, "rc__p2.sp")) as fh:
                code = [l for l in fh.read().splitlines() if l.startswith(".")]
            self.assertEqual([l for l in code if l.split()[0] in (".TRAN", ".AC", ".DC", ".OP", ".NOISE")],
                             [".TRAN 10n 10u SWEEP cval POI 3 0.5n 1n 2n"])
        with mock.patch("hspicetool.runner.JobRunner.run_all", lambda self, jobs, cb=None: [None] * len(jobs)):
            got = SC.simulate(parts)
        self.assertEqual(sorted(got, key=str)[:2], [("main", "r2k_125C"), ("main", "r2k_125C", 2)])
        self.assertEqual(len(got), 8)

    def test_part2_mt0_missing(self):
        """Part 2's .mt0 removed in every run: only the checks that read it fail (files, sweep.meas)."""
        self.prepared()
        for label, _, _ in RUNS:
            os.unlink(os.path.join(self.w, "output", label, "rc__p2.mt0"))
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), per_run(("files", "sweep.meas")))
        r = next(x for x in res if x.id == "sweep.meas.rnom_27C")
        self.assertEqual(r.details, ["file missing: %s" % os.path.join("output", "rnom_27C", "rc__p2.mt0")])
        r = next(x for x in res if x.id == "files.rnom_27C")
        self.assertEqual(r.got, "missing rc__p2.mt0")
        self.assertIn("rc__p2.mt0 missing: the deck has 1 .TRAN statement(s)", "\n".join(r.details))
        out = os.environ.get("SELFCHECK_P2MT0_REPORT_COPY")    # for the hand-over notes (scratch only)
        if out:
            with open(out, "w") as fh:
                fh.write("\n".join(SC.format_report(res)) + "\n")

    def test_part2_lis_error(self):
        self.prepared(lis_error=("rnom_125C", 2))
        res = SC.evaluate(self.w)
        self.assertEqual(fails(res), {"run.rnom_125C"})
        r = next(x for x in res if x.id == "run.rnom_125C")
        self.assertIn("rc__p2.lis", " ".join(r.details))
        self.assertIn("rc.lis ok: 1 x job concluded", r.got)

    def test_unreadable_block_printed_once(self):
        self.prepared()
        for label, _, _ in RUNS:                               # a .sw0 whose table fits no layout
            with open(os.path.join(self.w, "output", label, "rc.sw0"), "w") as fh:
                fh.write("* bad\n 1 1\nVOLTS v(in v(out\n$&%#\n0.1000000E+000.5000000E+000.0000000E+00"
                         "0.2000000E+000.0000000E+000.9000000E+00\n0.0000000E+000.1000000E+31\n")
        res = SC.evaluate(self.w)
        rel = os.path.join("output", "rnom_27C", "rc.sw0")
        head = "%s could not be read by the tool:" % rel
        holders = [r.id for r in res if head in r.details]
        self.assertEqual(holders, ["struct.dc_x"])
        for cid in ("dc.vout.rnom_27C", "dc.ivin.rnom_27C"):
            r = next(x for x in res if x.id == cid)
            self.assertEqual(r.details, ["%s could not be read by the tool: see struct.dc_x above" % rel])
        text = "\n".join(SC.format_report(res))
        self.assertEqual(text.count("no layout fits"), 4)          # one block per file (4 runs)

    def test_coarse_transient_details(self):
        """tran.wave on a trapezoidal transient with 0.3 us steps (the first server run had 34 points in 10 us):
        fails for tau = 1 us, and the details give the number of points and the largest step."""
        self.prepared(tran_step=0.3e-6)
        res = SC.evaluate(self.w)
        self.assertEqual(set(x for x in fails(res) if x.startswith("tran.wave")), per_run(("tran.wave",), ("rnom_27C",
                                                                                                         "rnom_125C")))
        r = next(x for x in res if x.id == "tran.wave.rnom_27C")
        det = " ".join(r.details)
        self.assertIn("time points in the table: 35; largest time step 300 ns", det)
        self.assertIn("DELMAX=10n", det)

    def test_delmax_on_option_line(self):
        parts = SC.prepare(self.w, "true", 1, mc=True)
        for p in parts:
            for run, path in p.decks:
                with open(path) as fh:
                    opt = [ln for ln in fh.read().splitlines() if ln.upper().startswith(".OPTION")]
                self.assertEqual(len(opt), 1, path)
                self.assertIn("DELMAX=10n", opt[0].split(), path)

    def test_mc_and_rf_failures(self):
        self.prepared(mc=True, rf=True)
        os.unlink(os.path.join(self.w, "mc", "output", "rnom_27C", "rc.mt0"))
        write_rf(self.w, hb_status="error")
        res = SC.evaluate(self.w, mc=True, rf=True)
        self.assertEqual(fails(res), {"mc.rows", "mc.order", "mc.mean"})
        skipped = [r for r in res if r.status == "SKIP" and r.id != "pn"]
        self.assertEqual([r.id for r in skipped], ["rf.hb.run", "rf.hb.open", "rf.hb.x", "rf.hb.vin", "rf.hb.vout",
                                                   "rf.hb.phase"])
        self.assertIn("**error** (deck.sp:20) synthetic error number 1", skipped[0].details[0])
        self.assertEqual([r.status for r in res if r.id.startswith("rf.lin")], ["PASS"] * 3)

    def test_empty_layout_never_raises(self):
        os.makedirs(self.w)
        res = SC.evaluate(self.w, mc=True, rf=True, pn=True)
        self.assertTrue(fails(res))
        self.assertFalse([r.line() for r in res if r.id.endswith(".evaluate")])
        self.assertEqual(sum(1 for r in res if r.id.startswith("pn.")), 19)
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

    def test_cli_pn_option(self):
        a = cli.build_parser().parse_args(["--selfcheck", "--pn"])
        self.assertTrue(a.pn)
        self.assertFalse(cli.build_parser().parse_args(["--selfcheck"]).pn)
        self.assertFalse(cli.build_parser().parse_args(["--selfcheck", "--rf"]).pn)
        got = {}
        with mock.patch.object(SC, "run", lambda *a, **k: got.update(k) or 0):
            self.assertEqual(cli.main(["--selfcheck", "--pn", "--workdir", self.w]), 0)
        self.assertTrue(got["pn"])
        self.assertFalse(got["rf"])

    def test_cli_pn_with_fake_hspice(self):
        """--selfcheck --pn with the fake simulator (listings only, no waveform files): runs through without a
        Python error; deck.pn and pn.run PASS, the file checks FAIL naming what is present."""
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([sys.executable, LAUNCHER, "--selfcheck", "--pn", "--hspice", FAKE_CMD, "--workdir", self.w,
                            "-j", "4"], cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=300, env=env)
        out = p.stdout
        self.assertEqual(p.returncode, 1, out[-2000:] + p.stderr)
        self.assertNotIn("Traceback", out + p.stderr)
        self.assertNotIn(".evaluate", out)
        self.assertIn("PASS  deck.pn  decks of the pn setup written without problems  got 2 deck(s)", out)
        self.assertIn("phase-noise case (--pn) osc_pn.sp", out)
        self.assertIn("---- phase noise ----", out)
        self.assertIn("PASS  pn.run.rnom_125C", out)
        self.assertIn("FAIL  pn.files.rnom_27C", out)
        self.assertIn("got missing osc_pn.hb0 osc_pn.pn0; files of osc_pn: osc_pn.console.log osc_pn.lis osc_pn.sp", out)
        self.assertEqual(sum(1 for ln in out.splitlines() if ln.split()[1:2] and ln.split()[1].startswith("pn.")), 19)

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
