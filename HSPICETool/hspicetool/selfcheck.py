"""
selfcheck.py -- hand-over check of HSPICETool on the engineer's HSPICE installation (no PDK, no design data).

    python3 hspice.py --selfcheck [--hspice "<command>"] [--workdir DIR] [-j N] [--mc] [--rf] [--pn] [--keep]

The circuit is the generic RC low pass examples/rc_check/rc.sp (ideal V source, R, C; R = 1k, C = 1n,
tau = 1 us, fc = 1/(2*pi*R*C) = 159.155 kHz). Its setup is built in code (make_setup) and run at two
parameter corners (rnom: R = 1k, r2k: R = 2k) and two temperatures (27, 125 C): 4 runs with OP, DC,
AC, NOISE, TRAN and a TRAN swept over C. The repeated .TRAN puts each run into two decks (deck.py):
rc.sp (OP, DC, AC, NOISE, the first TRAN; results rc.sw0 rc.ac0 rc.tr0 rc.ma0 rc.mt0 rc.lis) and
rc__p2.sp (the swept TRAN; rc__p2.tr0 rc__p2.mt0 rc__p2.lis): 8 simulator jobs. The --mc and --rf setups
repeat no analysis type (one deck per run). Everything HSPICETool reads back (waveform files, measure
files, listings, the corner table) is compared with the closed-form answers of the RC low pass; each
check prints one line

    PASS|FAIL|SKIP  <id>  <what, with the formula>  got <value>  expected <value>  tol <tol>

and the report ends with `SELFCHECK PASS: n checks` or `SELFCHECK FAIL: k of n checks failed -- look
at: <files in the work directory>`. Optional parts: --mc (Monte Carlo over R = agauss(1k,100,3), 30
samples) and --rf (HB and .LIN on the same RC, and the two-port noise figure of the passive resistive
two-port nf_lin.sp through the LINNF analysis; needs the HSPICE RF licence; every RF check is SKIP when its run
fails) and --pn (phase noise of the van der Pol LC oscillator osc_pn.sp through the HBOSC and PHASENOISE entries,
at 27 and 125 C, compared with the closed forms vdp_* and pn_* below; never run on HSPICE so far, so its checks
FAIL rather than SKIP and every line names what the files hold).

Pipeline: prepare (claim the work directory, copy the example netlists, write setups and decks) ->
simulate (runner.JobRunner) -> evaluate(workdir) -> report. evaluate() reads only the output layout
(<workdir>/output/<run>/rc.* and rc__p2.*, <workdir>/mc/..., <workdir>/hb/..., <workdir>/lin/...,
<workdir>/nf/..., <workdir>/pn/...), so the tests run it on synthetic results without a simulator.

Work directory: default ./hspicetool_selfcheck. An existing directory is used only when it is empty or
holds the marker file .hspicetool_selfcheck of a previous selfcheck; then only the entries the selfcheck
writes are replaced. After a PASS the waveform and measure files are deleted (decks, listings and the
report stay) unless --keep is given; after a FAIL everything is kept.

Assumed simulator: Synopsys HSPICE 2020 or later, `hspice -i <deck>.sp -o <stem>`, ASCII output
(.OPTION POST=2 POST_VERSION=2001, the tool's default). RF part: the unified hspice binary with an
HSPICE RF licence. The first server run (2026-12-12, HSPICE 2020 or newer, main case only) showed `TIME`
in .tr0, `VOLTS` as the x name of .sw0, a header line break inside `inoise(mag` of .ac0 and no .mt0
(see results/postfile.py O1-O3 and README "Verification status"). The second run (2026-12-13, with --rf)
passed the main, HB and .LIN S-parameter cases and showed the .LIN noise outputs of the nf case in the form
postfile O4 describes (nfmin(db nf(db rn(mag gamma_op(mag ...: dB, |Gamma_opt| only); the nf checks read
either form through results/linparams.py. What is still unobserved is listed in the README. The transient cases set .OPTION DELMAX=10n
(see DELMAX; version-dependent).
"""
import datetime
import math
import os
import re
import shlex
import shutil
import sys
from collections import OrderedDict
from dataclasses import dataclass, field

import numpy as np

from . import __version__
from .analyses import Sweep
from .setup import Setup, Corner, Param, Probe, Measure, default_setup_path, atomic_write_text
from .units import parse_eng, format_eng

__all__ = ["CheckResult", "SelfcheckError", "make_setup", "make_mc_setup", "make_hb_setup", "make_lin_setup",
           "make_nf_setup", "make_pn_setup", "passive_available_gain", "passive_noise_factor", "passive_fmin",
           "vdp_eps", "vdp_fosc", "vdp_amplitude", "vdp_h3_ratio", "pn_k", "pn_level", "pn_jitter", "pn_offsets",
           "write_example_setup", "prepare", "simulate", "evaluate", "format_report", "run", "step_response",
           "EXAMPLE_DIR", "MARKER", "STEM"]

# ======================================================================== the circuit and its setup
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE_DIR = os.path.join(ROOT, "examples", "rc_check")
STEM = "rc"
NETLIST = "rc.sp"
HB_STEM, LIN_STEM, NF_STEM = "rc_hb", "rc_lin", "nf_lin"
MARKER = ".hspicetool_selfcheck"
REPORT = "selfcheck_report.txt"

R_NOM, C_NOM = "1k", "1n"                 # .param rval=1k cval=1n of rc.sp (a test asserts it)
CORNERS = (("rnom", ()), ("r2k", (("rval", "2k"),)))
TEMPS = (27.0, 125.0)
SWEEP_C = ("0.5n", "1n", "2n")
T_EDGE = 1e-9                             # pulse(0 1 0 1n 1n 50u 100u): 1 ns rising edge at t = 0
TSTEP, TSTOP = "10n", "10u"
T_FIND = 9e-6                             # vfinal = FIND v(out) AT=9u
AC_SWEEP = "DEC 20 1k 100MEG"
F_START, F_STOP = 1e3, 100e6
F3DB_LEVEL = -3.0103                      # dB: 10*log10(2), the half-power point
K_B = 1.380649e-23                        # J/K
T_KELVIN = 273.15
HB_TONE = 200e3
Z0 = 50.0
NF_RSER = tuple(10.0 * k for k in range(1, 11))   # .AC POI 1 1MEG SWEEP rser 10 100 10 (ohm)
NF_RSHUNT = 200.0                                 # rshunt of nf_lin.sp (ohm); a test asserts the netlist value
NF_FREQ = "1MEG"
T0_NOISE = 290.0                                  # K, the fixed reference temperature of the noise factor
MC_SAMPLES = 30
MC_PARAM = "agauss(1k,100,3)"             # nominal 1k, 100 Ohm at 3 sigma
# --pn: van der Pol LC oscillator osc_pn.sp (.param lval cval rval gneg gcub; a test asserts the netlist values)
PN_STEM = "osc_pn"
PN_L, PN_C, PN_R = 10e-6, 1e-9, 2e3
PN_GNEG, PN_GCUB = 1e-3, 0.6666667e-3
PN_TEMPS = (27.0, 125.0)
PN_TONE, PN_NHARMS, PN_PROBENODE, PN_FSPTS = "1.59MEG", "7", "out,0,1", "20,1.4MEG,1.8MEG"
PN_F1, PN_F2 = 1e3, 100e3                 # offset sweep and jitter band
PN_PPD = 20                               # offset points per decade (the jitter integration is exact for 1/df^2)
PN_SWEEP = "DEC %d 1k 100k" % PN_PPD
PN_DF_TEMP = 10e3                         # offset of pn.temp
# .OPTION DELMAX=10n: maximum internal time step of the transient (cmdref E-2010.12: ".OPTION DELMAX=x",
# priority over the .TRAN value and the automatic one; VERSION-DEPENDENT, not checked on the installed
# HSPICE). Without it the first server run (2026-12-12) took about 0.3 us steps (34 points in 10 us) and the
# trapezoidal error of v(out) was 3.2 mV at t = 1.39 us against the 2 mV tolerance. With 10 ns steps the
# error is about (t/tau)*(h/tau)^2/12*exp(-t/tau) < 1e-5 V.
DELMAX = "10n"

MEASURES = (
    ("trise", "TRAN", "TRIG v(out) VAL=0.1 RISE=1 TARG v(out) VAL=0.9 RISE=1"),
    ("vfinal", "TRAN", "FIND v(out) AT=9u"),
    ("vfail", "TRAN", "WHEN v(out)=2"),              # cannot succeed: v(out) never reaches 2 V
    ("f3db", "AC", "WHEN vdb(out)=%s" % F3DB_LEVEL),
    ("gdc", "AC", "FIND vdb(out) AT=1k"),
)
PROBES = (("TRAN", "v(in)"), ("TRAN", "v(out)"), ("TRAN", "i(vin)"),
          ("DC", "v(in)"), ("DC", "v(out)"), ("DC", "i(vin)"),
          ("AC", "v(out)"), ("AC", "vdb(out)"), ("AC", "vp(out)"),
          ("NOISE", "onoise"), ("NOISE", "inoise"))


class SelfcheckError(Exception):
    """The selfcheck cannot start (work directory refused, example missing); the message says why."""


def _new_setup(netlist_path, command, jobs):
    s = Setup.new(netlist_path)
    s.simulator.command = command
    s.simulator.parallel_jobs = max(1, int(jobs))
    s.options.probe = True                     # only the probed signals: the file layout is fully known
    return s


def make_setup(netlist_path=None, command="hspice", jobs=1):
    """Setup of the main selfcheck (4 runs: corners rnom/r2k x 27/125 C). Built only through the Setup and
    analyses API; examples/rc_check/rc.sp.hspicetool.json is its output (a test keeps them equal)."""
    s = _new_setup(netlist_path or os.path.join(EXAMPLE_DIR, NETLIST), command, jobs)
    s.corners = [Corner(name, True, OrderedDict(), list(TEMPS), OrderedDict(params)) for name, params in CORNERS]
    s.add_analysis("OP")
    s.add_analysis("DC", {"var1": "vin", "type1": "STEP", "start1": "0", "stop1": "1", "step1": "0.1"})
    s.add_analysis("AC", {"fsweep": AC_SWEEP})
    s.add_analysis("NOISE", {"output": "v(out)", "input": "vin"})
    s.add_analysis("TRAN", {"tstep": TSTEP, "tstop": TSTOP})
    s.add_analysis("TRAN", {"tstep": TSTEP, "tstop": TSTOP},
                   Sweep("param", var="cval", type="POI", values=" ".join(SWEEP_C)))
    s.probes = [Probe(kw, expr) for kw, expr in PROBES]
    s.measures = [Measure(name, kw, body) for name, kw, body in MEASURES]
    s.options.values["DELMAX"] = DELMAX       # tran.wave compares with the exact response (see DELMAX)
    return s


def make_mc_setup(netlist_path, command="hspice", jobs=1):
    """Monte Carlo: rval = agauss(1k,100,3) as a tool parameter, TRAN SWEEP MONTE=30, one run, no split."""
    s = _new_setup(netlist_path, command, jobs)
    s.corners = [Corner("rnom", True, OrderedDict(), [27.0], OrderedDict())]
    s.params = [Param("rval", MC_PARAM)]
    s.add_analysis("TRAN", {"tstep": TSTEP, "tstop": TSTOP}, Sweep("monte", count=str(MC_SAMPLES)))
    s.monte.split_jobs = 1
    s.probes = [Probe("TRAN", "v(out)")]
    s.measures = [Measure("trise", "TRAN", MEASURES[0][2])]
    s.options.values["DELMAX"] = DELMAX       # mc.mean compares trise with R*C*ln 9 (see DELMAX)
    return s


def make_hb_setup(netlist_path, command="hspice", jobs=1):
    """HB on rc_hb.sp (source `vin in 0 dc 0 hb 1 0 1 1`): .HB TONES=200k NHARMS=5, .PROBE HB v(out) v(in)."""
    s = _new_setup(netlist_path, command, jobs)
    s.corners = [Corner("rnom", True, OrderedDict(), [27.0], OrderedDict())]
    s.add_analysis("HB", {"tones": "200k", "nharms": "5"})
    s.probes = [Probe("HB", "v(out)"), Probe("HB", "v(in)")]
    return s


def make_lin_setup(netlist_path, command="hspice", jobs=1):
    """.LIN on rc_lin.sp (P elements port 1 at in, port 2 at out, 50 Ohm), Touchstone output, own .AC."""
    s = _new_setup(netlist_path, command, jobs)
    s.options.probe = False                    # no .PROBE: HSPICE writes its default node voltages
    s.corners = [Corner("rnom", True, OrderedDict(), [27.0], OrderedDict())]
    s.add_analysis("LIN", {"fsweep": AC_SWEEP, "format": "touchstone"})
    return s


def make_nf_setup(netlist_path, command="hspice", jobs=1):
    """Two-port noise figure of nf_lin.sp (series rser, shunt rshunt, 50 Ohm ports) through the LINNF entry:
    .AC POI 1 1MEG SWEEP rser 10 100 10 and .LIN noisecalc=1, with the entry's default .PROBE AC line."""
    s = _new_setup(netlist_path, command, jobs)
    s.corners = [Corner("rnom", True, OrderedDict(), [27.0], OrderedDict())]
    s.add_analysis("LINNF", {"fsweep": "POI 1 %s" % NF_FREQ},
                   Sweep("param", var="rser", type="STEP", start="%g" % NF_RSER[0], stop="%g" % NF_RSER[-1],
                         step="%g" % (NF_RSER[1] - NF_RSER[0])))
    s.add_default_probes("LINNF")
    return s


def make_pn_setup(netlist_path, command="hspice", jobs=1):
    """Phase noise of the van der Pol oscillator osc_pn.sp at 27 and 125 C through the tool's HBOSC and PHASENOISE
    entries: .HBOSC TONE=1.59MEG NHARMS=7 PROBENODE=out,0,1 FSPTS=20,1.4MEG,1.8MEG and .PHASENOISE v(out)
    DEC 20 1k 100k method=0 carrierindex=1 in one deck per run; .PROBE HB v(out), .PROBE PHASENOISE phnoise."""
    s = _new_setup(netlist_path, command, jobs)
    s.corners = [Corner("rnom", True, OrderedDict(), list(PN_TEMPS), OrderedDict())]
    s.add_analysis("HBOSC", {"tone": PN_TONE, "nharms": PN_NHARMS, "probenode": PN_PROBENODE, "fspts": PN_FSPTS})
    s.add_analysis("PHASENOISE", {"output": "v(out)", "fsweep": PN_SWEEP, "method": "0", "carrierindex": "1"})
    s.probes = [Probe("HB", "v(out)"), Probe("PHASENOISE", "phnoise")]
    return s


def write_example_setup(directory=None):
    """(Re)write examples/rc_check/rc.sp.hspicetool.json from make_setup(); returns its path."""
    d = directory or EXAMPLE_DIR
    nl = os.path.join(d, NETLIST)
    return make_setup(nl).save(default_setup_path(nl))


# ======================================================================== closed forms of the RC low pass
def corner_fc(R, C):
    """-3 dB frequency fc = 1/(2*pi*R*C) in Hz."""
    return 1.0 / (2.0 * math.pi * R * C)


def h_lowpass(f, fc):
    """H(f) = v(out)/v(in) = 1/(1 + j f/fc)."""
    return 1.0 / (1.0 + 1j * np.asarray(f, dtype=float) / fc)


def step_response(t, tau, tr=T_EDGE):
    """Exact v(out)(t) for vin = linear ramp 0 -> 1 V in tr, then held (the pulse's rising edge at t = 0).

    A unit ramp r(t) = t/tr (t >= 0) gives v_r(t) = (t - tau*(1 - exp(-t/tau)))/tr; the edge is
    r(t) - r(t - tr), so
        0 <= t <= tr:  v = (t - tau*(1 - exp(-t/tau)))/tr
        t >= tr:       v = 1 - (tau/tr)*(exp(tr/tau) - 1)*exp(-t/tau)
    i.e. a delayed exponential 1 - exp(-(t - t0)/tau) with t0 = tau*ln((tau/tr)*(exp(tr/tau) - 1)) ~ tr/2.
    """
    t = np.asarray(t, dtype=float)
    out = np.zeros(t.shape)
    on = (t > 0) & (t <= tr)
    out[on] = (t[on] + tau * np.expm1(-t[on] / tau)) / tr
    late = t > tr
    out[late] = 1.0 - (tau / tr) * math.expm1(tr / tau) * np.exp(-t[late] / tau)
    return out


def risetime_expected(tau, v_end):
    """10-90 % rise time of the step response with levels taken from the step 0 -> v_end (wavemath risetime):
    a level L after the edge is crossed at tau*ln(K/(1 - L)), K = (tau/tr)*(exp(tr/tau) - 1), so
    risetime = tau*ln((1 - 0.1*v_end)/(1 - 0.9*v_end)) (= tau*ln 9 when v_end -> 1)."""
    return tau * math.log((1.0 - 0.1 * v_end) / (1.0 - 0.9 * v_end))


def noise_density(R, temp_c):
    """Output-referred thermal noise of R at DC: sqrt(4*k*T*R) in V/sqrt(Hz), T = temp + 273.15 K."""
    return math.sqrt(4.0 * K_B * (temp_c + T_KELVIN) * R)


def rms_noise(R, C, temp_c, f1, f2):
    """sqrt(int_f1^f2 4kTR/(1 + (f/fc)^2) df) = sqrt(4kTR*fc*(atan(f2/fc) - atan(f1/fc)))."""
    fc = corner_fc(R, C)
    return math.sqrt(4.0 * K_B * (temp_c + T_KELVIN) * R * fc * (math.atan(f2 / fc) - math.atan(f1 / fc)))


def passive_available_gain(zs, rser, rsh):
    """Available gain of series rser then shunt rsh (at the output port) driven from a source impedance zs:
    Vth = E*rsh/(zs + rser + rsh), Zth = (zs + rser) || rsh, Ga = |rsh/(zs + rser + rsh)|^2 * Re(zs)/Re(Zth)."""
    zs = np.asarray(zs, dtype=complex)
    zth = (zs + rser) * rsh / (zs + rser + rsh)
    return np.abs(rsh / (zs + rser + rsh)) ** 2 * zs.real / zth.real


def passive_noise_factor(zs, rser, rsh, temp_k, t0=T0_NOISE):
    """Noise factor (ratio) of a passive network at the uniform temperature temp_k: F = 1 + (L - 1)*T/T0 with
    L = 1/Ga the available loss for the source impedance zs (the network alone delivers k*T*B*(1 - Ga) of
    available output noise)."""
    return 1.0 + (1.0 / passive_available_gain(zs, rser, rsh) - 1.0) * temp_k / t0


def passive_fmin(rser, rsh, temp_k, t0=T0_NOISE):
    """Minimum of passive_noise_factor over the source impedance Zs = R + jX, found numerically (a grid over
    R = 0.1 ... 1e5 ohm (log) and X = -500 ... 500 ohm, then golden-section refinement in R and X); returns
    (Fmin, Zopt). Independent of the Gamma_opt formula."""
    f = lambda z: float(passive_noise_factor(z, rser, rsh, temp_k, t0))
    R = np.logspace(-1, 5, 241)
    X = np.linspace(-500.0, 500.0, 201)
    Z = R[:, None] + 1j * X[None, :]
    F = passive_noise_factor(Z, rser, rsh, temp_k, t0)
    i, j = np.unravel_index(int(np.nanargmin(F)), F.shape)
    lr, x = math.log10(R[i]), float(X[j])
    gr = (math.sqrt(5.0) - 1.0) / 2.0

    def golden(fn, a, b, n=80):
        c, d = b - gr * (b - a), a + gr * (b - a)
        for _ in range(n):
            if fn(c) < fn(d):
                b, d = d, c
                c = b - gr * (b - a)
            else:
                a, c = c, d
                d = a + gr * (b - a)
        return 0.5 * (a + b)
    for _ in range(3):
        lr = golden(lambda u: f(10.0 ** u + 1j * x), lr - 0.05, lr + 0.05)
        x = golden(lambda u: f(10.0 ** lr + 1j * u), x - 5.0, x + 5.0)
    z = 10.0 ** lr + 1j * x
    return f(z), z


def s21_series_r_shunt_c(f, R, C, z0=Z0):
    """S21 of series R then shunt C between two z0 ports.

    Source E with z0 drives port 1; port 2 is loaded by z0, so v2 = E*Zp/(z0 + R + Zp) with
    Zp = z0/(1 + j*w*C*z0), and S21 = 2*v2/E = 2*z0/(2*z0 + R + j*w*C*z0*(z0 + R))."""
    w = 2.0 * math.pi * np.asarray(f, dtype=float)
    return 2.0 * z0 / (2.0 * z0 + R + 1j * w * C * z0 * (z0 + R))


# ======================================================================== closed forms of the van der Pol oscillator
def vdp_eps(L=PN_L, C=PN_C, R=PN_R, gneg=PN_GNEG):
    """eps = gn*sqrt(L/C), gn = gneg - 1/R the net negative conductance.

    The G element carries i = -gneg*v + gcub*v^3 from `out` to ground (current from n+ through the source to n-),
    so KCL at out reads C*v' + v/R + iL - gneg*v + gcub*v^3 = 0, L*iL' = v. Differentiated once:
        C*v'' - gn*(1 - (3*gcub/gn)*v^2)*v' + v/L = 0.
    With s = t/sqrt(L*C) and x = v/a, a = sqrt(gn/(3*gcub)): x'' - eps*(1 - x^2)*x' + x = 0, the van der Pol
    equation with eps = gn*sqrt(L/C) (0.05 for osc_pn.sp)."""
    return (gneg - 1.0 / R) * math.sqrt(L / C)


def vdp_fosc(L=PN_L, C=PN_C, eps=None):
    """Oscillation frequency f0*(1 - eps^2/16), f0 = 1/(2*pi*sqrt(L*C)): the van der Pol limit cycle has the
    normalised angular frequency 1 - eps^2/16 + O(eps^4) (Lindstedt-Poincare)."""
    e = vdp_eps() if eps is None else eps
    return (1.0 - e * e / 16.0) / (2.0 * math.pi * math.sqrt(L * C))


def vdp_amplitude(gn=None, gcub=PN_GCUB):
    """Peak amplitude of the fundamental V0 = 2*sqrt(gn/(3*gcub)): the limit cycle is x = 2*cos(s) + O(eps), i.e.
    v = 2*a*cos with a = sqrt(gn/(3*gcub)) (energy balance: the average of (1 - x^2)*x'^2 over a cycle vanishes for
    amplitude 2). 1.0000 V for osc_pn.sp; corrections O(eps^2)."""
    g = (PN_GNEG - 1.0 / PN_R) if gn is None else gn
    return 2.0 * math.sqrt(g / (3.0 * gcub))


def vdp_h3_ratio(eps=None):
    """|V3|/|V1| = eps/8 to first order in eps: x = 2*cos(s) + eps*(3/4*sin(s) - 1/4*sin(3*s)) + O(eps^2), so the
    third harmonic is eps/4 against the fundamental 2."""
    return (vdp_eps() if eps is None else eps) / 8.0


def pn_k(temp_c, R=PN_R, C=PN_C, v0=None):
    """K in L(df) = K/df^2: K = k*T/(R*C^2*V0^2*4*pi^2), T = temp + 273.15 K.

    Phase diffusion of an LC oscillator driven by the one-sided noise current density 4*k*T/R of the tank loss R
    (the only noise source; the G element is noiseless): with the impulse sensitivity function of a sinusoid
    (Gamma_rms^2 = 1/2) and the maximum charge q_max = C*V0, L(df) = Gamma_rms^2*(4kT/R)/(2*q_max^2*(2*pi*df)^2)
    = k*T/(R*C^2*V0^2*(2*pi*df)^2), the single-sideband phase noise relative to the carrier power in a 1 Hz band.
    Valid for small eps, offsets far above the Lorentzian linewidth (full width 2*pi*K, about 3e-7 Hz here) and well
    below the carrier, and for the phase noise alone (method=0, no amplitude noise)."""
    v = vdp_amplitude() if v0 is None else v0
    return K_B * (temp_c + T_KELVIN) / (R * C * C * v * v * 4.0 * math.pi ** 2)


def pn_level(df, temp_c, R=PN_R, C=PN_C, v0=None):
    """L(df) in dBc/Hz (single sideband): 10*log10(K/df^2) with K = pn_k(...); -20 dB per decade of offset;
    -152.80 dBc/Hz at 10 kHz and 27 C for osc_pn.sp; L(125 C) - L(27 C) = 10*log10(398.15/300.15) = 1.227 dB."""
    df = np.asarray(df, dtype=float)
    return 10.0 * np.log10(pn_k(temp_c, R, C, v0) / (df * df))


def pn_jitter(f1, f2, fosc, temp_c, R=PN_R, C=PN_C, v0=None):
    """Integrated phase and time jitter between offsets f1 and f2: phi_rms = sqrt(2*int_f1^f2 L(df) ddf)
    = sqrt(2*K*(1/f1 - 1/f2)) rad (both sidebands: S_phi = 2*L), time jitter = phi_rms/(2*pi*fosc).
    Returns (phi_rms in rad, time jitter in s)."""
    phi = math.sqrt(2.0 * pn_k(temp_c, R, C, v0) * (1.0 / f1 - 1.0 / f2))
    return phi, phi / (2.0 * math.pi * fosc)


def pn_offsets(ppd=PN_PPD, f1=PN_F1, f2=PN_F2):
    """Offsets of the setup's DEC sweep: f1*10^(k/ppd), k = 0 .. ppd*log10(f2/f1)."""
    n = int(round(ppd * math.log10(f2 / f1)))
    return f1 * 10.0 ** (np.arange(n + 1) / float(ppd))


# ======================================================================== results
@dataclass
class CheckResult:
    status: str                       # PASS | FAIL | SKIP
    id: str
    what: str                         # what is checked, with the formula
    got: str
    expected: str
    tol: str
    details: list = field(default_factory=list)     # explanation lines (printed for FAIL and SKIP)
    files: list = field(default_factory=list)       # paths inside the work directory to look at
    section: str = ""

    def line(self):
        return "%-4s  %s  %s  got %s  expected %s  tol %s" % (self.status, self.id, self.what, self.got,
                                                              self.expected, self.tol)


class _Problem(Exception):
    """A check cannot be evaluated: missing file, unreadable file, missing signal."""

    def __init__(self, got, details, files=()):
        Exception.__init__(self, got)
        self.got = got
        self.details = list(details)
        self.files = list(files)


def _num(v, unit="", digits=5):
    """Engineering text of a number ('NaN' for NaN, plain 'u' for micro)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if math.isnan(x):
        return "NaN"
    return format_eng(x, digits, unit, plain_u=True)


def _sci(v):
    return "%.3g" % v


@dataclass
class _Expect:
    label: str
    corner: str
    temp: float
    R: float
    C: float

    @property
    def tau(self):
        return self.R * self.C

    @property
    def fc(self):
        return corner_fc(self.R, self.C)


def _expectations(setup):
    """The runs of a selfcheck setup with their R, C, T (labels as deck.expand_runs makes them)."""
    from .deck import expand_runs
    out = []
    for run in expand_runs(setup):
        rtext = OrderedDict((k.lower(), v) for k, v in run.params.items()).get("rval", R_NOM)
        out.append(_Expect(run.label, run.corner_name, run.temp, parse_eng(rtext), parse_eng(C_NOM)))
    return out


def _header_tokens(path, limit=1 << 16):
    """Header tokens after the integer codes of a post file (the name list), for messages."""
    try:
        with open(path, "rb") as fh:
            buf = fh.read(limit)
    except OSError as e:
        return "cannot read the header: %s" % e
    from .results.postfile import _find_terminator
    found = _find_terminator(buf)
    if found is None:
        return "no '$&%%#' header terminator in the first %d bytes (not an ASCII post file)" % len(buf)
    toks = buf[:found[0]].decode("latin-1").split()
    last = -1
    for i, t in enumerate(toks):
        if re.match(r"^[-+]?\d+$", t):
            last = i
    names = toks[last + 1:]
    return "header tokens after the integer codes: %s%s" % (" ".join(names[:40]), " ..." if len(names) > 40 else "")


def _counts_note(table):
    """The header count fields of a post-file table (postfile C1), for the report: 'header counts 0001 0009 0001
    0000 0000 2001 (fields 1+2+3 = 11 = 11 names)' or 'header counts: none' (field 1: x and plain node signals,
    2: typed/scalar outputs, 3: sweeps; observed on the files of postfile O6). No check depends on them."""
    c = getattr(table, "info", {}).get("header_counts") if hasattr(table, "info") else None
    if not c:
        return "header counts: none"
    s = c["independent"] + c["probes"] + c["sweeps"]
    return "header counts %s (fields 1+2+3 = %d %s %d names)" % (
        " ".join("%04d" % v for v in c["fields"]), s, "=" if c["matches_names"] else "!=", c["names"])


def _widths_note(table):
    """Per signal: complex or real as read, and which rule gave it (postfile C4): 'v(out complex [names = counts]',
    'phnoise(db real [names; no counts]', 'x real [counts; names: complex]', 'y complex [names; counts: real]'."""
    info = getattr(table, "info", {}) if hasattr(table, "info") else {}
    wd = info.get("widths") or {}
    rule = info.get("width_rule", "names")
    kind = lambda w: "complex" if w == 2 else "real"
    out = []
    for n in getattr(table, "names", []):
        if n not in wd:
            out.append("%s ?" % n)
            continue
        used, by_names, by_counts = wd[n]
        if by_counts is None:
            how = "names; no counts"
        elif by_names == by_counts:
            how = "names = counts"
        elif rule == "counts":
            how = "counts; names: %s" % kind(by_names)
        else:
            how = "names; counts: %s" % kind(by_counts)
        out.append("%s %s [%s]" % (n, kind(used), how))
    return ", ".join(out) or "(no signals)"


class _RunCtx(object):
    """One run directory of one selfcheck part: tables and measure files by suffix and deck part (1: <stem>.*,
    2: <stem>__p2.*, the second deck of a run whose setup repeats an analysis type), with clear failures."""

    def __init__(self, workdir, part_dir, stem, exp, ds):
        from .results.collect import RunDataset, load_run
        self.workdir = workdir
        self.stem = stem
        self.exp = exp
        self.dir = os.path.join(part_dir, "output", exp.label)
        if ds is None:
            if os.path.isdir(self.dir):
                try:
                    ds = load_run(self.dir, stem, label=exp.label)
                except Exception as e:                       # never a traceback in the report
                    ds = RunDataset(exp.label, path=self.dir)
                    ds.warnings.append("%s: %s" % (type(e).__name__, e))
            else:
                ds = RunDataset(exp.label, path=self.dir)
        self.ds = ds
        self._lis = {}

    @property
    def label(self):
        return self.exp.label

    def file(self, suffix, part=1):
        """File name of a result of deck part `part`: rc.tr0 (part 1), rc__p2.tr0 (part 2)."""
        from .deck import part_stem
        return "%s.%s" % (part_stem(self.stem, part), suffix)

    def path(self, suffix, part=1):
        return os.path.join(self.dir, self.file(suffix, part))

    def rel(self, suffix, part=1):
        return os.path.relpath(self.path(suffix, part), self.workdir)

    def _missing(self, suffix, part=1):
        rel = self.rel(suffix, part)
        return _Problem("file missing", ["file missing: %s" % rel], [rel])

    def table(self, suffix, part=1):
        p = self.path(suffix, part)
        if not os.path.isfile(p):
            raise self._missing(suffix, part)
        base = os.path.basename(p).lower()
        for t in self.ds.tables:
            tp = getattr(t, "info", {}).get("path") if hasattr(t, "info") else None
            if tp and os.path.basename(tp).lower() == base:
                return t
        msgs = [w for w in self.ds.warnings if w.lower().startswith(base + ":")]
        det = ["%s could not be read by the tool:" % self.rel(suffix, part)]
        for m in msgs or ["(no message)"]:
            det += ["  " + x for x in m.splitlines()]
        det.append("  " + _header_tokens(p))
        raise _Problem("not readable", det, [self.rel(suffix, part)])

    def measure(self, suffix, part=1):
        p = self.path(suffix, part)
        if not os.path.isfile(p):
            raise self._missing(suffix, part)
        base = os.path.basename(p)
        mt = self.ds.info["measures"].get(base)
        if mt is None:
            msgs = [w for w in self.ds.warnings if w.startswith(base + ":")]
            raise _Problem("not readable", ["%s could not be read: %s" % (self.rel(suffix, part), "; ".join(msgs) or
                                                                         "(no message)")], [self.rel(suffix, part)])
        return mt

    def lis(self, part=1):
        from .results.lisfile import scan_lis
        p = self.path("lis", part)
        if not os.path.isfile(p):
            raise self._missing("lis", part)
        if part not in self._lis:
            self._lis[part] = scan_lis(p)
        return self._lis[part]

    def signal(self, table, name, member=0):
        from .wavemath import table_resolver
        w = table_resolver(table, member)(name)
        if w is None:
            rel = os.path.relpath(table.info.get("path", ""), self.workdir) if hasattr(table, "info") else "?"
            raise _Problem("signal missing", ["signal %s is not in %s; signals there: %s"
                                              % (name, rel, " ".join(table.names) or "(none)")], [rel])
        return w

    def wavemath(self, expr, table, member=0):
        from .wavemath import evaluate as wm_eval, table_resolver
        return float(wm_eval(expr, table_resolver(table, member)))


def _guard(results, section, cid, what, expected, tol, fn, files=()):
    """Run one check; a missing file, signal or any exception becomes a FAIL line, never a traceback.

    fn() returns (status, got[, expected[, details[, files]]])."""
    try:
        r = fn()
    except _Problem as p:
        results.append(CheckResult("FAIL", cid, what, p.got, expected, tol, p.details, p.files or list(files),
                                   section))
        return
    except Exception as e:
        results.append(CheckResult("FAIL", cid, what, "error", expected, tol,
                                   ["%s: %s" % (type(e).__name__, e)], list(files), section))
        return
    status, got = r[0], r[1]
    exp = r[2] if len(r) > 2 and r[2] is not None else expected
    det = list(r[3]) if len(r) > 3 else []
    fl = list(r[4]) if len(r) > 4 else list(files)
    results.append(CheckResult(status, cid, what, got, exp, tol, det, fl, section))


def _ok(cond):
    return "PASS" if cond else "FAIL"


def _worst(err):
    """Index of the largest error (NaN counts as infinite)."""
    e = np.where(np.isfinite(err), err, np.inf)
    return int(np.argmax(e)) if e.size else -1


def _at(x, xunit):
    return " @ %s" % _num(x, xunit)


def _ratio_note(got, exp, what, unit_exp):
    """Explanation of a density that matches the square (or square root) of the expected one."""
    if exp > 0 and got > 0 and abs(got / exp ** 2 - 1.0) < 0.01:
        return ["%s matches the SQUARE of the expected density (%s): it is stored as a power density (%s^2/Hz), "
                "not %s/sqrt(Hz); readers and rmsnoise() must square-root it" % (what, _num(exp ** 2), unit_exp,
                                                                                   unit_exp)]
    if exp > 0 and got > 0:
        return ["%s / expected = %.4g" % (what, got / exp)]
    return []


def _lis_line(ctx, part=1):
    """First error line of the listing (generic circuit: quoting it is fine) or why there is none."""
    try:
        li = ctx.lis(part)
    except _Problem as p:
        return p.details[0]
    if li.errors:
        return "first error in %s (line %d): %s" % (ctx.rel("lis", part), li.errors[0][0],
                                                    li.errors[0][1].splitlines()[0])
    if not li.concluded:
        return "%s has no 'job concluded' (the run did not finish)" % ctx.rel("lis", part)
    return ""


def _run_check(results, section, ctx, job, cid=None, parts=None):
    """Run status from the listing(s): `parts` [(deck part, JobResult or None)] when the run has several decks
    (every listing must be fine), else the one listing of part 1 with `job`."""
    exp_txt = "job concluded, 0 errors" + (" in every listing" if parts and len(parts) > 1 else "")
    parts = parts or [(1, job)]

    def fn():
        det, gots, ok_all, missing = [], [], True, []
        for k, jb in parts:
            if jb is not None and jb.status != "ok":
                det.append("runner (%s): %s%s" % (ctx.file("sp", k), jb.status,
                                                  (" -- " + jb.first_error) if jb.first_error else ""))
            try:
                li = ctx.lis(k)
            except _Problem as p:
                if len(parts) == 1:
                    raise _Problem(p.got, det + p.details, p.files)
                gots.append("%s: file missing" % ctx.file("lis", k))
                det += p.details
                missing += p.files
                ok_all = False
                continue
            got = "%s: %d x job concluded, %d errors, %d warnings" % (li.status, li.concluded, li.n_errors,
                                                                      li.n_warnings)
            gots.append(got if len(parts) == 1 else "%s %s" % (ctx.file("lis", k), got))
            ok = li.concluded > 0 and li.n_errors == 0 and not li.aborted
            if not ok:
                line = _lis_line(ctx, k)
                if line:
                    det.append(line)
            ok_all = ok_all and ok
        return _ok(ok_all), "; ".join(gots), None, det, missing or [ctx.rel("lis", k) for k, _ in parts]
    _guard(results, section, cid or "run.%s" % ctx.label, "run status of %s (listing%s %s)"
           % (ctx.label, "s" if len(parts) > 1 else "", ", ".join(ctx.rel("lis", k) for k, _ in parts)),
           exp_txt, "-", fn)


# ======================================================================== main part: one run
# result files per deck part of a main run: part 1 rc.sp (OP, DC, AC, NOISE, the unswept TRAN), part 2 rc__p2.sp
# (the TRAN swept over cval, the second .TRAN of the setup)
_MAIN_FILES = ((1, ("sw0", "ac0", "tr0", "ma0", "mt0", "lis")), (2, ("tr0", "mt0", "lis")))
MAIN_PARTS = tuple(k for k, _ in _MAIN_FILES)


def _measure_file_facts(ctx, have):
    """Diagnostics for a missing file: the reader's warning about missing measure files, every measure file
    present (rows, column names) and how often each measure name is echoed in the listings (names and counts
    only, no listing text). have: [(deck part, suffix)] of the files present."""
    det = [w for w in ctx.ds.warnings if " missing: the deck has " in w]
    for k, suffix in sorted((k, s) for k, s in have if re.match(r"^m[tas]\d+$", s.lower())):
        mt = ctx.ds.info["measures"].get(ctx.file(suffix, k))
        if mt is None:
            det.append("%s: present, not readable by the tool" % ctx.rel(suffix, k))
        else:
            det.append("%s: %d row(s), columns %s" % (ctx.rel(suffix, k), len(mt.rows), " ".join(mt.columns) or "-"))
    for k in MAIN_PARTS:
        try:
            li = ctx.lis(k)
        except _Problem:
            continue
        counts = OrderedDict()
        for name, _, _ in li.measures:
            counts[name.lower()] = counts.get(name.lower(), 0) + 1
        det.append("measure names echoed in %s: %s" % (ctx.rel("lis", k), ", ".join("%s x%d" % kv
                                                                                   for kv in counts.items())
                                                       or "none"))
    return det


def _files_check(results, ctx):
    from .deck import part_stem
    wanted = [(k, s) for k, suffixes in _MAIN_FILES for s in suffixes]

    def fn():
        missing = [(k, s) for k, s in wanted if not os.path.isfile(ctx.path(s, k))]
        names = sorted(os.listdir(ctx.dir)) if os.path.isdir(ctx.dir) else []
        have = []
        for k in MAIN_PARTS:
            pre = part_stem(ctx.stem, k) + "."
            have += [(k, n[len(pre):]) for n in names if n.startswith(pre)]
        det = ["file missing: %s" % ctx.rel(s, k) for k, s in missing]
        if missing:
            det.append("files of %s present in %s: %s" % (" and ".join(part_stem(ctx.stem, k) for k in MAIN_PARTS),
                                                           os.path.relpath(ctx.dir, ctx.workdir),
                                                           " ".join(ctx.file(s, k) for k, s in have) or "(none)"))
            det += _measure_file_facts(ctx, have)
        got = "all present" if not missing else "missing " + " ".join(ctx.file(s, k) for k, s in missing)
        return _ok(not missing), got, None, det, [ctx.rel(s, k) for k, s in missing] or [ctx.rel("lis")]
    _guard(results, "files", "files.%s" % ctx.label, "result files of %s: %s" % (ctx.label, " ".join(
        ctx.file(s, k) for k, s in wanted)), "all present", "-", fn)


def _dc_checks(results, ctx):
    sec = "DC"

    def vout():
        t = ctx.table("sw0")
        x = t.x(0)
        vin, vo = ctx.signal(t, "v(in)").y.real, ctx.signal(t, "v(out)").y.real
        det = []
        want = np.round(np.arange(0, 11) * 0.1, 10)
        if x.size != want.size or not np.allclose(x, want, atol=1e-9):
            det.append("sweep points: %d (%s ... %s), expected 11 (0 ... 1 V in 0.1 V steps)"
                       % (x.size, _num(x[0], "V") if x.size else "-", _num(x[-1], "V") if x.size else "-"))
        err = np.maximum(np.abs(vo - vin), np.abs(vin - x))
        k = _worst(err)
        ok = not det and err[k] <= 1e-6
        return (_ok(ok), "%s%s" % (_num(vo[k], "V"), _at(x[k], "V")), "%s (max |v(out)-v(in)| %s)"
                % (_num(vin[k], "V"), _num(err[k], "V")), det, [ctx.rel("sw0")])
    _guard(results, sec, "dc.vout.%s" % ctx.label, "DC sweep of vin 0..1 V: v(out) = v(in) = vin (C open, no "
           "current in R)", "v(in)", "abs 1 uV", vout, [ctx.rel("sw0")])

    def ivin():
        t = ctx.table("sw0")
        x = t.x(0)
        i = ctx.signal(t, "i(vin)").y.real
        k = _worst(np.abs(i))
        return _ok(abs(i[k]) <= 1e-9), "%s%s" % (_num(i[k], "A"), _at(x[k], "V")), "0 A", [], [ctx.rel("sw0")]
    _guard(results, sec, "dc.ivin.%s" % ctx.label, "DC sweep: i(vin) = 0 (no DC path through C)", "0 A",
           "abs 1 nA", ivin, [ctx.rel("sw0")])


def _ac_data(ctx):
    t = ctx.table("ac0")
    f = t.x(0)
    v = ctx.signal(t, "v(out)").y
    if not np.iscomplexobj(v):
        raise _Problem("v(out) is real", ["v(out) in %s was read as one real column, expected complex (real, "
                                          "imaginary): %s" % (ctx.rel("ac0"), _header_tokens(ctx.path("ac0")))],
                       [ctx.rel("ac0")])
    return t, f, v


def _ac_checks(results, ctx):
    sec = "AC"
    e = ctx.exp
    fc_txt = "fc = 1/(2*pi*R*C) = %s (R = %s, C = %s)" % (_num(e.fc, "Hz"), _num(e.R, "Ohm"), _num(e.C, "F"))
    files = [ctx.rel("ac0")]

    def mag():
        t, f, v = _ac_data(ctx)
        h = np.abs(h_lowpass(f, e.fc))
        err = np.abs(np.abs(v) - h) / h
        k = _worst(err)
        return (_ok(err[k] <= 1e-3), "%s%s" % (_num(abs(v[k]), "V"), _at(f[k], "Hz")), "%s (rel err %s, worst of "
                "%d points)" % (_num(h[k], "V"), _sci(err[k]), f.size), [], files)
    _guard(results, sec, "ac.mag.%s" % ctx.label, "|v(out)| = 1/sqrt(1+(f/fc)^2), %s" % fc_txt, "-", "rel 1e-3",
           mag, files)

    def phase():
        t, f, v = _ac_data(ctx)
        ph = np.degrees(np.angle(v))
        want = -np.degrees(np.arctan(f / e.fc))
        err = np.abs((ph - want + 180.0) % 360.0 - 180.0)
        k = _worst(err)
        return (_ok(err[k] <= 0.1), "%.4f deg%s" % (ph[k], _at(f[k], "Hz")), "%.4f deg (worst of %d points)"
                % (want[k], f.size), [], files)
    _guard(results, sec, "ac.phase.%s" % ctx.label, "phase of v(out) = -atan(f/fc), %s" % fc_txt, "-",
           "abs 0.1 deg", phase, files)

    def vdb():
        t, f, v = _ac_data(ctx)
        d = ctx.signal(t, "vdb(out)").y.real
        want = 20.0 * np.log10(np.abs(v))
        err = np.abs(d - want)
        k = _worst(err)
        return (_ok(err[k] <= 1e-3), "%.5f dB%s" % (d[k], _at(f[k], "Hz")), "%.5f dB (worst of %d points)"
                % (want[k], f.size), [], files)
    _guard(results, sec, "ac.vdb.%s" % ctx.label, "vdb(out) = 20*log10|v(out)| of the complex v(out) in the same "
           "file", "-", "abs 1e-3 dB", vdb, files)

    def vp():
        t, f, v = _ac_data(ctx)
        p = ctx.signal(t, "vp(out)").y.real
        deg = np.degrees(np.angle(v))
        err = np.abs((p - deg + 180.0) % 360.0 - 180.0)
        k = _worst(err)
        det = []
        ok = err[k] <= 0.01
        if not ok:
            rad = np.abs(p - np.angle(v))
            if np.nanmax(rad) <= 1e-4:
                det.append("vp is in radians: vp(out) equals the phase of v(out) in radians at every point (max "
                           "difference %s rad); the tool expects degrees (unit 'deg' in the viewer) -- "
                           "postfile.unit_of must give 'rad' for vp" % _sci(np.nanmax(rad)))
        return (_ok(ok), "%.5f%s" % (p[k], _at(f[k], "Hz")), "%.5f deg (worst of %d points)" % (deg[k], f.size),
                det, files)
    _guard(results, sec, "ac.vp.%s" % ctx.label, "vp(out) = phase of the complex v(out) in DEGREES (HSPICE VP "
           "type)", "-", "abs 0.01 deg", vp, files)

    def bw():
        t, f, v = _ac_data(ctx)
        got = ctx.wavemath("bw(v(out))", t)
        want = e.fc * math.sqrt((1.0 + (f[0] / e.fc) ** 2) * 10.0 ** 0.3 - 1.0)
        return _ok(abs(got / want - 1.0) <= 2e-3), _num(got, "Hz"), _num(want, "Hz"), [], files
    _guard(results, sec, "ac.bw.%s" % ctx.label, "wavemath bw(v(out)) = 3.000 dB below the value at f0 = %s: "
           "fc*sqrt((1+(f0/fc)^2)*10^(3/10)-1)" % _num(F_START, "Hz"), "-", "rel 0.2 %", bw, files)


def _point(f, y, fq):
    """y at frequency fq: the stored point when one is within 1e-6, else log-log interpolation."""
    k = int(np.argmin(np.abs(f - fq)))
    if abs(f[k] - fq) <= 1e-6 * fq:
        return float(y[k])
    return float(np.exp(np.interp(math.log(fq), np.log(f), np.log(np.maximum(y, 1e-300)))))


def _onoise_1k(ctx):
    t = ctx.table("ac0")
    f = t.x(0)
    on = np.abs(ctx.signal(t, "onoise").y)
    return t, _point(f, on, F_START)


def _noise_checks(results, ctx):
    sec = "NOISE"
    e = ctx.exp
    files = [ctx.rel("ac0")]
    T = e.temp + T_KELVIN

    def onoise():
        t, got = _onoise_1k(ctx)
        want = noise_density(e.R, e.temp) * abs(complex(h_lowpass(F_START, e.fc)))
        ok = abs(got / want - 1.0) <= 0.01
        return _ok(ok), _num(got, "V/sqrt(Hz)"), _num(want, "V/sqrt(Hz)"), ([] if ok else
                                                                         _ratio_note(got, want, "onoise", "V")), files
    _guard(results, sec, "noise.onoise.%s" % ctx.label, "onoise at 1 kHz = sqrt(4*k*T*R)*|H(1k)|, T = %.2f K, "
           "R = %s, one-sided V/sqrt(Hz)" % (T, _num(e.R, "Ohm")), "-", "rel 1 %", onoise, files)

    def inoise():
        t = ctx.table("ac0")
        f = t.x(0)
        got = _point(f, np.abs(ctx.signal(t, "inoise").y), F_START)
        want = noise_density(e.R, e.temp)
        ok = abs(got / want - 1.0) <= 0.01
        return _ok(ok), _num(got, "V/sqrt(Hz)"), _num(want, "V/sqrt(Hz)"), ([] if ok else
                                                                         _ratio_note(got, want, "inoise", "V")), files
    _guard(results, sec, "noise.inoise.%s" % ctx.label, "inoise at 1 kHz = onoise/|H| = sqrt(4*k*T*R), "
           "T = %.2f K" % T, "-", "rel 1 %", inoise, files)

    def rms():
        t = ctx.table("ac0")
        got = ctx.wavemath("rmsnoise(onoise, %r, %r)" % (F_START, F_STOP), t)
        want = rms_noise(e.R, e.C, e.temp, F_START, F_STOP)
        ok = abs(got / want - 1.0) <= 0.01
        det = [] if ok else ["computed from onoise (see noise.onoise.%s); got/expected = %.4g" % (ctx.label,
                                                                                               got / want)]
        return _ok(ok), _num(got, "V"), _num(want, "V"), det, files
    _guard(results, sec, "noise.rms.%s" % ctx.label, "wavemath rmsnoise(onoise, 1k, 100meg) = "
           "sqrt(4kTR*fc*(atan(f2/fc)-atan(f1/fc)))", "-", "rel 1 %", rms, files)


def _noise_temp_checks(results, ctxs):
    by_corner = OrderedDict()
    for c in ctxs:
        by_corner.setdefault(c.exp.corner, []).append(c)
    for corner, cs in by_corner.items():
        cs = sorted(cs, key=lambda c: c.exp.temp)
        if len(cs) < 2:
            continue
        lo, hi = cs[0], cs[-1]
        t1, t2 = lo.exp.temp + T_KELVIN, hi.exp.temp + T_KELVIN
        want = math.sqrt(t2 / t1)
        files = [lo.rel("ac0"), hi.rel("ac0")]

        def fn(lo=lo, hi=hi, want=want, t1=t1, t2=t2, files=files):
            a = _onoise_1k(lo)[1]
            b = _onoise_1k(hi)[1]
            r = b / a
            ok = abs(r / want - 1.0) <= 0.005
            det = []
            if not ok and abs(r / (t2 / t1) - 1.0) <= 0.005:
                det.append("the ratio matches T2/T1 = %.5f, not sqrt(T2/T1): onoise scales like a power density "
                           "(V^2/Hz)" % (t2 / t1))
            return _ok(ok), "%.5f" % r, "%.5f" % want, det, files
        _guard(results, "NOISE", "noise.temp.%s" % corner, "onoise(1k) %s / %s = sqrt(T2/T1), T in K (ideal R, "
               "no tempco)" % (hi.label, lo.label), "-", "rel 0.5 %", fn, files)


def _tran_checks(results, ctx):
    sec = "TRAN"
    e = ctx.exp
    files = [ctx.rel("tr0")]

    def wave():
        t = ctx.table("tr0")
        w = ctx.signal(t, "v(out)")
        x, y = w.x, w.y.real
        want = step_response(x, e.tau)
        err = np.abs(y - want)
        k = _worst(err)
        det = []
        if err[k] > 2e-3 and y.size and abs(y[0]) > 0.1:
            det.append("v(out) starts at %s at t = %s: the transient started from the DC value of vin (dc 1) "
                       "instead of the pulse's initial value 0 V" % (_num(y[0], "V"), _num(x[0], "s")))
        if err[k] > 2e-3 and x.size:
            steps = np.diff(x)
            j = int(np.argmax(steps)) if steps.size else 0
            det.append("time points in the table: %d; largest time step %s (from t = %s); .OPTION DELMAX=%s is "
                       "set, so a step clearly above %s suggests the option was not honoured (the trapezoidal "
                       "error grows with the step squared)" % (x.size, _num(steps[j], "s") if steps.size else "-",
                                                    _num(x[j], "s"), DELMAX, DELMAX))
        return (_ok(err[k] <= 2e-3), "%s%s" % (_num(y[k], "V"), _at(x[k], "s")), "%s (worst of %d points)"
                % (_num(want[k], "V"), x.size), det, files)
    _guard(results, sec, "tran.wave.%s" % ctx.label, "v(out)(t) = exact response to the 1 ns ramp then hold: "
           "1-(tau/tr)*(exp(tr/tau)-1)*exp(-t/tau) after the edge, tau = R*C = %s" % _num(e.tau, "s"), "-",
           "abs 2 mV", wave, files)

    def rise():
        t = ctx.table("tr0")
        got = ctx.wavemath("risetime(v(out))", t)
        x = t.x(0)
        want = risetime_expected(e.tau, float(step_response([x[-1]], e.tau)[0]))
        return _ok(abs(got / want - 1.0) <= 0.01), _num(got, "s"), _num(want, "s"), [], files
    _guard(results, sec, "tran.risetime.%s" % ctx.label, "wavemath risetime(v(out)) = tau*ln((1-0.1*vend)/"
           "(1-0.9*vend)), vend = v(out)(tstop) (tau*ln 9 for vend -> 1), tau = %s" % _num(e.tau, "s"), "-",
           "rel 1 %", rise, files)


def _sweep_cs():
    return [parse_eng(c) for c in SWEEP_C]


def _swept_checks(results, ctx):
    sec = "swept TRAN"
    e = ctx.exp
    cs = _sweep_cs()
    files = [ctx.rel("tr0", 2)]                     # the swept .TRAN is the second .TRAN: deck part 2

    def rise():
        t = ctx.table("tr0", 2)
        if t.n_members() != len(cs):
            raise _Problem("%d members" % t.n_members(), ["%s holds %d sweep members, expected %d"
                                                          % (ctx.rel("tr0", 2), t.n_members(), len(cs))], files)
        got, want = [], []
        for k, c in enumerate(cs):
            got.append(ctx.wavemath("risetime(v(out))", t, k))
            x = t.x(k)
            tau = e.R * c
            want.append(risetime_expected(tau, float(step_response([x[-1]], tau)[0])))
        err = np.abs(np.array(got) / np.array(want) - 1.0)
        k = _worst(err)
        return (_ok(err[k] <= 0.01), "%s @ C=%s" % (_num(got[k], "s"), SWEEP_C[k]), "%s (members %s)"
                % (_num(want[k], "s"), " ".join(_num(w, "s", 4) for w in want)), [], files)
    _guard(results, sec, "sweep.risetime.%s" % ctx.label, "wavemath risetime per member of %s = R*C*ln((1-0.1*vend)/"
           "(1-0.9*vend)) for C = %s" % (ctx.file("tr0", 2), "/".join(SWEEP_C)), "-", "rel 1 %", rise, files)
    mt_rel = ctx.rel("mt0", 2)

    def meas():
        mt = ctx.measure("mt0", 2)
        j = _col(mt, "trise")
        if j is None:
            raise _Problem("no trise column", ["%s columns: %s" % (mt_rel, " ".join(mt.columns))], [mt_rel])
        if len(mt.rows) != len(cs):
            raise _Problem("%d rows" % len(mt.rows), ["%s has %d rows, expected one per sweep value (%d); "
                                                      "columns: %s" % (mt_rel, len(mt.rows), len(cs),
                                                                       " ".join(mt.columns))], [mt_rel])
        jc = _col(mt, "cval")
        got, want, cv = [], [], []
        for k, row in enumerate(mt.rows):
            c = row[jc] if jc is not None and row[jc] is not None else cs[k]
            cv.append(c)
            got.append(np.nan if row[j] is None else row[j])
            want.append(e.R * c * math.log(9.0))
        err = np.abs(np.array(got) / np.array(want) - 1.0)
        k = _worst(err)
        return (_ok(err[k] <= 0.01), "%s @ C=%s" % (_num(got[k], "s"), _num(cv[k], "F")), _num(want[k], "s"), [],
                [mt_rel])
    _guard(results, sec, "sweep.meas.%s" % ctx.label, "trise rows of the swept %s = R*C*ln 9 per C (rows "
           "matched by the cval column)" % ctx.file("mt0", 2), "-", "rel 1 %", meas, [mt_rel])


def _col(mt, name):
    for j, c in enumerate(mt.columns):
        if c.lower() == name.lower():
            return j
    return None


def _measure_value(ctx, suffix, name):
    mt = ctx.measure(suffix)
    j = _col(mt, name)
    if j is None:
        raise _Problem("column missing", ["measure %s is not in %s; columns: %s" % (name, ctx.rel(suffix),
                                                                                   " ".join(mt.columns))],
                       [ctx.rel(suffix)])
    if not mt.rows:
        raise _Problem("no rows", ["%s has no value rows" % ctx.rel(suffix)], [ctx.rel(suffix)])
    v = mt.rows[0][j]
    return mt, j, (float("nan") if v is None else float(v))


def _raw_token(path, ncols, j):
    """The text of row 0, column j of a one-section measure file (how a value is written)."""
    toks = []
    try:
        with open(path, "r", encoding="latin-1") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("$") or s.lower().startswith(".title"):
                    continue
                toks += s.split()
    except OSError:
        return "?"
    return toks[ncols + j] if len(toks) > ncols + j else "?"


def _measure_checks(results, ctx):
    sec = "measures"
    e = ctx.exp

    def scalar(suffix, name, want, tol, rel, unit):
        def fn():
            mt, j, got = _measure_value(ctx, suffix, name)
            err = abs(got / want - 1.0) if rel else abs(got - want)
            return _ok(err <= tol), _num(got, unit), _num(want, unit), [], [ctx.rel(suffix)]
        return fn

    _guard(results, sec, "meas.trise.%s" % ctx.label, "trise (TRIG v(out)=0.1 TARG v(out)=0.9) from rc.mt0 = "
           "tau*ln 9, tau = %s" % _num(e.tau, "s"), "-", "rel 1 %",
           scalar("mt0", "trise", e.tau * math.log(9.0), 0.01, True, "s"), [ctx.rel("mt0")])
    _guard(results, sec, "meas.vfinal.%s" % ctx.label, "vfinal (FIND v(out) AT=9u) from rc.mt0 = "
           "1-(tau/tr)*(exp(tr/tau)-1)*exp(-9us/tau)", "-", "abs 2 mV",
           scalar("mt0", "vfinal", float(step_response([T_FIND], e.tau)[0]), 2e-3, False, "V"), [ctx.rel("mt0")])
    _guard(results, sec, "meas.f3db.%s" % ctx.label, "f3db (WHEN vdb(out)=%s) from rc.ma0 = fc*sqrt(10^(%s/10)-1)"
           % (F3DB_LEVEL, -F3DB_LEVEL), "-", "rel 0.2 %",
           scalar("ma0", "f3db", e.fc * math.sqrt(10.0 ** (-F3DB_LEVEL / 10.0) - 1.0), 2e-3, True, "Hz"),
           [ctx.rel("ma0")])

    def gdc():
        mt, j, got = _measure_value(ctx, "ma0", "gdc")
        want = -10.0 * math.log10(1.0 + (F_START / e.fc) ** 2)
        return _ok(abs(got - want) <= 1e-3), "%.6f dB" % got, "%.6f dB" % want, [], [ctx.rel("ma0")]
    _guard(results, sec, "meas.gdc.%s" % ctx.label, "gdc (FIND vdb(out) AT=1k) from rc.ma0 = -10*log10(1+(1k/fc)^2)",
           "-", "abs 1e-3 dB", gdc, [ctx.rel("ma0")])

    def vfail():
        mt = ctx.measure("mt0")
        j = _col(mt, "vfail")
        lis_txt = ""
        try:
            for n, v, ln in ctx.lis().measures:
                if n.lower() == "vfail":
                    lis_txt = "; the listing shows vfail= %s (line %d)" % ("failed" if v is None else repr(v), ln)
                    break
        except _Problem:
            pass
        if j is None:
            return ("FAIL", "column missing", None, ["vfail is not a column of %s (columns: %s): a failed measure is "
                    "left out instead of written as 'failed'%s" % (ctx.rel("mt0"), " ".join(mt.columns), lis_txt)],
                    [ctx.rel("mt0"), ctx.rel("lis")])
        vals = [r[j] for r in mt.rows]
        raw = _raw_token(ctx.path("mt0"), len(mt.columns), j)
        if vals and all(v is None for v in vals):
            return "PASS", "failed (written as %r in the file, read as NaN%s)" % (raw, lis_txt), None, [], \
                [ctx.rel("mt0")]
        return ("FAIL", "a value %s" % vals[:1], None, ["a value was written for a measure that cannot succeed "
                "(v(out) never reaches 2 V); raw token %r%s" % (raw, lis_txt)], [ctx.rel("mt0")])
    _guard(results, sec, "meas.vfail.%s" % ctx.label, "vfail (WHEN v(out)=2, cannot succeed) is reported as failed",
           "failed (NaN)", "-", vfail, [ctx.rel("mt0")])

    def temper():
        files = [(s, k) for s, k in (("mt0", 1), ("mt0", 2), ("ma0", 1)) if os.path.isfile(ctx.path(s, k))]
        if not files:
            raise ctx._missing("mt0")
        bad, seen = [], []
        for s, k in files:
            mt = ctx.measure(s, k)
            j = _col(mt, "temper")
            if j is None:
                bad.append("%s has no temper column (columns: %s)" % (ctx.rel(s, k), " ".join(mt.columns)))
                continue
            for r in mt.rows:
                v = r[j]
                seen.append(v)
                if v is None or abs(v - e.temp) > 1e-6 * max(1.0, abs(e.temp)):
                    bad.append("%s: temper = %s" % (ctx.rel(s, k), v))
                    break
        got = "temper = %s in %s" % (", ".join(sorted(set("%g" % v for v in seen if v is not None))) or "-",
                                     " ".join(ctx.file(s, k) for s, k in files))
        return _ok(not bad), got, "%g in every row" % e.temp, bad, [ctx.rel(s, k) for s, k in files]
    _guard(results, sec, "meas.temper.%s" % ctx.label, "temper column of every measure file present (%s) = run "
           "temperature" % " ".join(ctx.file(s, k) for s, k in (("mt0", 1), ("mt0", 2), ("ma0", 1))),
           "-", "abs 1e-6", temper, [ctx.rel("mt0")])


# ======================================================================== main part: across runs
def _struct_checks(results, ctxs):
    from .deck import part_stem
    sec = "reader structure"

    def per_run(suffix, fn):
        """[(ctx, answer or None, problem or None)] over the runs."""
        out = []
        for c in ctxs:
            try:
                out.append((c, fn(c, c.table(suffix)), None))
            except _Problem as p:
                out.append((c, None, p))
        return out

    def summarize(rows, want_fn):
        good = [r for r in rows if r[2] is None and want_fn(r[1])]
        answers = OrderedDict()
        for c, a, p in rows:
            key = a if p is None else p.got
            answers.setdefault(key, []).append(c.label)
        got = "; ".join("%s in %s" % (k, "all %d runs" % len(v) if len(v) == len(rows) else " ".join(v))
                        for k, v in answers.items())
        det, files = [], []
        for c, a, p in rows:
            if p is not None:
                det += p.details
                files += p.files
        return good, got, det, files

    def counts(suffix, part=1):
        """'; <file>: header counts ... in all n runs' (postfile C1; shown, not checked)."""
        rows = []
        for c in ctxs:
            try:
                rows.append((c, _counts_note(c.table(suffix, part)), None))
            except _Problem as p:
                rows.append((c, None, p))
        return "; %s.%s %s" % (part_stem(STEM, part), suffix, summarize(rows, lambda a: True)[1])

    def xname(suffix, wants, cid, what, expected):
        def fn():
            rows = per_run(suffix, lambda c, t: "%r" % t.xname)
            good, got, det, files = summarize(rows, lambda a: a.strip("'").lower() in wants)
            got += counts(suffix)
            ok = len(good) == len(rows) and rows
            if not ok:
                for c, a, p in rows:
                    if p is None and a.strip("'").lower() not in wants:
                        det.append("%s: %s" % (c.rel(suffix), _header_tokens(c.path(suffix))))
                        files.append(c.rel(suffix))
            return _ok(ok), got, None, det, files
        _guard(results, sec, cid, what, expected, "-", fn)

    xname("tr0", ("time",), "struct.tran_x", "name of the independent variable of the transient file rc.tr0 (reader "
          "assumption A1)", "'time'")
    xname("sw0", ("volts", "vin"), "struct.dc_x", "name of the independent variable of the DC file rc.sw0 of .DC vin "
          "(the reader takes the first name, whatever it is)", "'volts' (observed 2026-12-12) or 'vin' (the swept "
          "source)")

    want_c = _sweep_cs()

    def swept():
        def ans(c, t):
            vals = " ".join("%g" % v if isinstance(v, float) else str(v) for v in t.sweep_values) or "-"
            return "%d tables, sweep %r, values %s" % (t.n_members(), t.sweep_name, vals)

        def good(c, t):
            return (t.n_members() == len(want_c) and (t.sweep_name or "").lower() == "cval"
                    and all(isinstance(v, float) and abs(v / w - 1) < 1e-5 for v, w in zip(t.sweep_values, want_c)))
        rows, ok_all = [], True
        for c in ctxs:
            try:
                t = c.table("tr0", 2)
                rows.append((c, ans(c, t), None))
                ok_all = ok_all and good(c, t)
            except _Problem as p:
                rows.append((c, None, p))
                ok_all = False
        _, got, det, files = summarize(rows, lambda a: True)
        got += counts("tr0", 2)
        if not ok_all:
            for c, a, p in rows:
                if p is None:
                    det.append("%s: %s" % (c.rel("tr0", 2), _header_tokens(c.path("tr0", 2))))
                    files.append(c.rel("tr0", 2))
        return _ok(ok_all), got, None, det, files
    _guard(results, sec, "struct.swept", "swept TRAN %s.tr0 (second deck): one table per sweep value, each led by "
           "its value (reader R5)" % part_stem(STEM, 2), "3 tables, sweep 'cval', values %s" % " ".join(SWEEP_C), "-",
           swept)

    def accols():
        names = ("v(out)", "vdb(out)", "vp(out)", "onoise", "inoise")

        def ans(c, t):
            from .wavemath import table_resolver
            res = table_resolver(t)
            parts = []
            for n in names:
                w = res(n)
                parts.append("%s %s" % (n, "missing" if w is None else ("complex" if w.is_complex else "real")))
            return ", ".join(parts)
        expected = "v(out) complex, vdb(out) real, vp(out) real, onoise real, inoise real"
        rows = per_run("ac0", ans)
        good, got, det, files = summarize(rows, lambda a: a == expected)
        got += counts("ac0")
        ok = len(good) == len(rows)
        if not ok:
            for c, a, p in rows:
                if p is None and a != expected:
                    det.append("%s: %s" % (c.rel("ac0"), _header_tokens(c.path("ac0"))))
                    files.append(c.rel("ac0"))
        return _ok(ok), got, expected, det, files
    _guard(results, sec, "struct.ac_cols", "AC file rc.ac0: v(out) complex (2 columns), vdb(out) vp(out) onoise "
           "inoise one real column each (reader R6/A3)", "-", "-", accols)

    def noise_names():
        def ans(c, t):
            info = getattr(t, "info", {})
            parts = ["%s -> %s" % (n, "missing" if t.resolve(n) is None else repr(t.resolve(n)))
                     for n in ("onoise", "inoise")]
            rec = info.get("header_record_length")
            joined = info.get("joined_names") or []
            return "%s; header lines %s, tokens %s, joined across line breaks: %s" % (
                ", ".join(parts), ("of fixed length %d" % rec) if rec else "free-form", info.get("tokenisation", "?"),
                " ".join(joined) or "none")
        rows = per_run("ac0", ans)
        good, got, det, files = summarize(rows, lambda a: "missing" not in a)
        ok = len(good) == len(rows) and bool(rows)
        if not ok:
            for c, a, p in rows:
                if p is None and "missing" in a:
                    det.append("%s: %s" % (c.rel("ac0"), _header_tokens(c.path("ac0"))))
                    files.append(c.rel("ac0"))
        return _ok(ok), got, None, det, files
    _guard(results, sec, "struct.noise_names", "AC file rc.ac0: onoise and inoise found by name lookup (names such as "
           "inoise(mag can be cut by a header line break, first server run 2026-12-12; the joined names are listed)",
           "onoise and inoise found", "-", noise_names)

    def inferred():
        found, files = [], []
        if not any(c.ds.tables for c in ctxs):
            raise _Problem("no waveform file read", ["no waveform file of any run could be read (see the files and "
                                                     "struct lines)"])
        for c in ctxs:
            for w in c.ds.warnings:
                if "layout inferred" in w or "does not fit; inferring" in w:
                    found.append("%s: %s" % (c.label, w))
                    f = w.split(":", 1)[0]
                    files.append(os.path.join(os.path.relpath(c.dir, c.workdir), f))
        det = list(found)
        for c in ctxs:
            for f in sorted(set(files)):
                if f.startswith(os.path.relpath(c.dir, c.workdir) + os.sep):
                    det.append("%s: %s" % (f, _header_tokens(os.path.join(c.workdir, f))))
        return _ok(not found), ("none" if not found else "%d warning(s)" % len(found)), None, det, sorted(set(files))
    _guard(results, sec, "struct.inferred", "no 'layout inferred' warning: every file matches the layout "
           "expected from the deck", "none", "-", inferred)

    def repeats():
        hits, n = [], 0
        for c in ctxs:
            for s, part in (("tr0", 1), ("tr0", 2)):
                try:
                    t = c.table(s, part)
                except _Problem:
                    continue
                for m in range(t.n_members()):
                    x = t.x(m)
                    n += 1
                    d = np.flatnonzero(np.diff(x) <= 0)
                    if d.size:
                        hits.append((c, (s, part), m, x[d[0]], d.size))
        if not n:
            raise _Problem("no transient table readable", ["see struct.tran_x and the files lines"])
        det = ["%s member %d: t = %s repeats or decreases (%d place(s)); the reader requires strictly increasing "
               "time in a table (postfile A1/_fits): a repeat within the first 8192 values makes the file "
               "unreadable" % (c.rel(*s), m, _num(xv, "s"), k) for c, s, m, xv, k in hits]
        got = "no repeated time value in %d tables" % n if not hits else "%d table(s) with a repeated time" % len(hits)
        return _ok(not hits), got, None, det, sorted(set(c.rel(*s) for c, s, m, xv, k in hits))
    _guard(results, sec, "struct.time_repeat", "does a time value repeat in a transient table (%s.tr0, %s.tr0)?"
           % (STEM, part_stem(STEM, 2)),
           "no repeat", "-", repeats)


def _corner_check(results, runset, ctxs):
    want_labels = [c.label for c in ctxs]
    want_meas = [m[0] for m in MEASURES]

    def fn():
        if runset is None:
            raise _Problem("no output directory", ["output/ could not be listed"], ["output"])
        names, labels, arr = runset.measure_table()
        low = dict((n.lower(), i) for i, n in enumerate(names))
        det = []
        missing_runs = [l for l in want_labels if l not in labels]
        extra_runs = [l for l in labels if l not in want_labels]
        if missing_runs:
            det.append("runs missing from the table: %s" % " ".join(missing_runs))
        if extra_runs:
            det.append("unexpected runs: %s" % " ".join(extra_runs))
        missing_meas = [m for m in want_meas if m not in low]
        if missing_meas:
            det.append("measures missing: %s (rows: %s)" % (" ".join(missing_meas), " ".join(names)))
        for m in want_meas:
            if m not in low or m == "vfail":
                continue
            for lab in want_labels:
                if lab in labels:
                    v = arr[low[m], labels.index(lab)]
                    if not np.isfinite(v):
                        det.append("%s has no value for run %s" % (m, lab))
        got = "%d runs x %d measures: runs %s; measures %s" % (len(labels), len(names), " ".join(labels),
                                                                 " ".join(names))
        return _ok(not det), got, None, det, ["output"]
    _guard(results, "corners", "corners.table", "RunSet.measure_table(): every run x every scalar measure",
           "%d runs (%s) x %s" % (len(want_labels), " ".join(want_labels), " ".join(want_meas)), "-", fn)


def _load_set(output_dir, stem):
    from .results.collect import load_output
    if not os.path.isdir(output_dir):
        return None
    try:
        return load_output(output_dir, stem)
    except Exception:
        return None


def _evaluate_main(workdir, results, jobs):
    setup = make_setup(os.path.join(workdir, NETLIST))
    exps = _expectations(setup)
    runset = _load_set(os.path.join(workdir, "output"), STEM)
    ctxs = [_RunCtx(workdir, workdir, STEM, e, runset.runs.get(e.label) if runset is not None else None)
            for e in exps]
    for c in ctxs:
        _run_check(results, "run status", c, None, parts=[(k, jobs.get(_job_key("main", c.label, k)))
                                                          for k in MAIN_PARTS])
    for c in ctxs:
        _files_check(results, c)
    _struct_checks(results, ctxs)
    for c in ctxs:
        _dc_checks(results, c)
    for c in ctxs:
        _ac_checks(results, c)
    for c in ctxs:
        _noise_checks(results, c)
    _noise_temp_checks(results, ctxs)
    for c in ctxs:
        _tran_checks(results, c)
    for c in ctxs:
        _swept_checks(results, c)
    for c in ctxs:
        _measure_checks(results, c)
    _corner_check(results, runset, ctxs)


# ======================================================================== Monte Carlo part
def _evaluate_mc(workdir, results, jobs):
    part = os.path.join(workdir, "mc")
    setup = make_mc_setup(os.path.join(part, NETLIST))
    exp = _expectations(setup)[0]
    ctx = _RunCtx(workdir, part, STEM, exp, None)
    sec = "Monte Carlo"
    _run_check(results, sec, ctx, jobs.get(("mc", exp.label)), "mc.run")
    files = [ctx.rel("tr0")]
    n = MC_SAMPLES

    def tables():
        t = ctx.table("tr0")
        vals = t.sweep_values
        txt = (" ".join("%g" % v for v in vals[:3]) + (" ... %g" % vals[-1] if len(vals) > 3 else "")) \
            if vals and all(isinstance(v, float) for v in vals) else (str(vals[:3]) if vals else "-")
        got = "%d tables, sweep %r, values %s" % (t.n_members(), t.sweep_name, txt)
        det = [] if t.n_members() == n else ["%s: %s" % (ctx.rel("tr0"), _header_tokens(ctx.path("tr0")))]
        return _ok(t.n_members() == n), got, None, det, files
    _guard(results, sec, "mc.tables", "Monte Carlo .tr0: one table per sample, each led by its sweep value",
           "%d tables" % n, "-", tables, files)

    def rows():
        mt = ctx.measure("mt0")
        got = "%d rows, columns %s (sweep columns: %s)" % (len(mt.rows), " ".join(mt.columns),
                                                           " ".join(mt.sweep_columns) or "none")
        ok = len(mt.rows) == n and _col(mt, "trise") is not None
        return _ok(ok), got, None, [], [ctx.rel("mt0")]
    _guard(results, sec, "mc.rows", "Monte Carlo .mt0: one row per sample with a trise column", "%d rows" % n, "-",
           rows, [ctx.rel("mt0")])

    def trise_list():
        mt = ctx.measure("mt0")
        j = _col(mt, "trise")
        if j is None:
            raise _Problem("no trise column", ["%s columns: %s" % (ctx.rel("mt0"), " ".join(mt.columns))],
                           [ctx.rel("mt0")])
        return np.array([np.nan if r[j] is None else r[j] for r in mt.rows], dtype=float)

    def order():
        t = ctx.table("tr0")
        tr = trise_list()
        m = min(t.n_members(), tr.size)
        if m == 0:
            raise _Problem("no samples", ["no sample in %s or %s" % (ctx.rel("tr0"), ctx.rel("mt0"))], files)
        wr = np.array([ctx.wavemath("risetime(v(out))", t, k) for k in range(m)])
        err = np.abs(wr / tr[:m] - 1.0)
        k = _worst(err)
        return (_ok(err[k] <= 0.01 and m == n), "sample %d: waveform %s, measure %s" % (k + 1, _num(wr[k], "s"),
                _num(tr[k], "s")), None, [], files + [ctx.rel("mt0")])
    _guard(results, sec, "mc.order", "table k of .tr0 belongs to row k of .mt0: risetime(v(out)) of each table = "
           "its trise row", "equal per sample", "rel 1 %", order, files)

    def mean():
        tr = trise_list()
        ok_v = tr[np.isfinite(tr)]
        if ok_v.size == 0:
            raise _Problem("no value", ["every trise sample failed in %s" % ctx.rel("mt0")], [ctx.rel("mt0")])
        want = parse_eng(R_NOM) * parse_eng(C_NOM) * math.log(9.0)
        mu = float(ok_v.mean())
        sd = float(ok_v.std(ddof=1)) if ok_v.size > 1 else float("nan")
        det = ["%d samples, std/mean = %.2f %% (expected about %.2f %% from sigma(R)/R = 100/3/1000)"
               % (ok_v.size, 100 * sd / mu, 100.0 / 30.0)]
        return _ok(abs(mu / want - 1.0) <= 0.03 and ok_v.size == n), _num(mu, "s"), _num(want, "s"), det, \
            [ctx.rel("mt0")]
    _guard(results, sec, "mc.mean", "mean of trise over the samples = R*C*ln 9 with R = agauss(1k,100,3) "
           "(loose statistical check)", "-", "rel 3 %", mean, [ctx.rel("mt0")])


# ======================================================================== RF part
def _evaluate_rf(workdir, results, jobs):
    sec = "RF"
    hb_dir, lin_dir = os.path.join(workdir, "hb"), os.path.join(workdir, "lin")
    r, c = parse_eng(R_NOM), parse_eng(C_NOM)
    fc = corner_fc(r, c)

    def run_state(ctx, key):
        """None when the run is fine, else the reason (the first error line of the listing)."""
        job = jobs.get((key, ctx.label))
        try:
            li = ctx.lis()
        except _Problem as p:
            extra = (" (runner: %s %s)" % (job.status, job.first_error)) if job is not None else ""
            return p.details[0] + extra
        if li.concluded and not li.n_errors and not li.aborted:
            return None
        return _lis_line(ctx) or "listing status %s" % li.status

    def skip_all(ctx, ids, reason):
        for cid, what in ids:
            results.append(CheckResult("SKIP", cid, what, "run failed", "-", "-", [reason], [ctx.rel("lis")], sec))

    # ---- HB
    hb_exp = _expectations(make_hb_setup(os.path.join(hb_dir, HB_STEM + ".sp")))[0]
    hb = _RunCtx(workdir, hb_dir, HB_STEM, hb_exp, None)
    hb_ids = [("rf.hb.run", "HB run (listing %s)" % hb.rel("lis")),
              ("rf.hb.open", ".hb0 opens with the post-file reader"),
              ("rf.hb.x", "independent variable of .hb0"),
              ("rf.hb.vin", "|v(in)| at 200 kHz = 1 V (source 'hb 1 0 1 1': peak amplitude 1 V)"),
              ("rf.hb.vout", "|v(out)| at 200 kHz = 1/sqrt(1+(f/fc)^2), fc = %s (peak amplitude)" % _num(fc, "Hz")),
              ("rf.hb.phase", "phase of v(out) at 200 kHz = -atan(f/fc)")]
    why = run_state(hb, "hb")
    if why is not None:
        skip_all(hb, hb_ids, why)
    else:
        results.append(CheckResult("PASS", hb_ids[0][0], hb_ids[0][1], "job concluded, 0 errors",
                                   "job concluded, 0 errors", "-", section=sec))
        files = [hb.rel("hb0")]

        def opened():
            t = hb.table("hb0")
            inf = any("layout inferred" in w for w in getattr(t, "warnings", []))
            return ("PASS", "opened: x %r, %d points, signals %s; %s%s" % (t.xname, t.x(0).size, _widths_note(t),
                                                                         _counts_note(t),
                                                                         " (layout inferred: no deck hint for HB)"
                                                                         if inf else ""), None, [], files)
        _guard(results, sec, hb_ids[1][0], hb_ids[1][1], "opened", "-", opened, files)

        def xn():
            t = hb.table("hb0")
            return _ok(t.xname.lower() == "hertz"), "%r" % t.xname, None, [_header_tokens(hb.path("hb0"))], files
        _guard(results, sec, hb_ids[2][0], hb_ids[2][1], "'HERTZ'", "-", xn, files)

        def tone_value(name):
            t = hb.table("hb0")
            w = hb.signal(t, name)
            f = w.x
            k = int(np.argmin(np.abs(f - HB_TONE)))
            if abs(f[k] - HB_TONE) > 1e-6 * HB_TONE:
                raise _Problem("no 200 kHz point", ["frequencies in %s: %s" % (hb.rel("hb0"), " ".join(
                    _num(v, "Hz", 4) for v in f[:12]))], files)
            if not np.iscomplexobj(w.y):
                raise _Problem("%s is real" % name, ["%s in %s was read as one real column, expected a complex "
                                                    "phasor; %s" % (name, hb.rel("hb0"),
                                                                    _header_tokens(hb.path("hb0")))], files)
            return complex(w.y[k])

        def amp_note(got, want):
            r_ = got / want
            for fac, txt in ((1 / math.sqrt(2.0), "stored as RMS (peak/sqrt(2))"),
                             (math.sqrt(2.0), "stored as sqrt(2) x peak"),
                             (0.5, "stored as half the peak amplitude (two-sided spectrum)")):
                if abs(r_ / fac - 1.0) <= 2e-3:
                    return ["got/expected = %.5f: %s" % (r_, txt)]
            return ["got/expected = %.5f" % r_]

        def vin():
            v = tone_value("v(in)")
            ok = abs(abs(v) - 1.0) <= 1e-3
            return _ok(ok), "%s (phase %.3f deg)" % (_num(abs(v), "V"), math.degrees(math.atan2(v.imag, v.real))), \
                "1 V", ([] if ok else amp_note(abs(v), 1.0)), files
        _guard(results, sec, hb_ids[3][0], hb_ids[3][1], "1 V", "rel 1e-3", vin, files)

        def vout():
            v = tone_value("v(out)")
            want = 1.0 / math.sqrt(1.0 + (HB_TONE / fc) ** 2)
            ok = abs(abs(v) / want - 1.0) <= 1e-3
            return _ok(ok), _num(abs(v), "V"), _num(want, "V"), ([] if ok else amp_note(abs(v), want)), files
        _guard(results, sec, hb_ids[4][0], hb_ids[4][1], "-", "rel 1e-3", vout, files)

        def phase():
            v = tone_value("v(out)")
            vi = tone_value("v(in)")
            ph = math.degrees(math.atan2(v.imag, v.real))
            want = -math.degrees(math.atan(HB_TONE / fc))
            det = ["phase of v(in) = %.3f deg" % math.degrees(math.atan2(vi.imag, vi.real))]
            return _ok(abs(ph - want) <= 0.1), "%.4f deg" % ph, "%.4f deg" % want, det, files
        _guard(results, sec, hb_ids[5][0], hb_ids[5][1], "-", "abs 0.1 deg", phase, files)

    # ---- LIN
    lin_exp = _expectations(make_lin_setup(os.path.join(lin_dir, LIN_STEM + ".sp")))[0]
    lin = _RunCtx(workdir, lin_dir, LIN_STEM, lin_exp, None)
    lin_ids = [("rf.lin.run", ".LIN run (listing %s)" % lin.rel("lis")),
               ("rf.lin.files", "Touchstone / .sc# file of .LIN listed by the reader"),
               ("rf.lin.s21", "|S21| = |2*Z0/(2*Z0 + R + j*w*C*Z0*(Z0+R))|, series R shunt C between 50 Ohm ports")]
    why = run_state(lin, "lin")
    if why is not None:
        skip_all(lin, lin_ids, why)
    else:
        _lin_checks(workdir, results, sec, lin, lin_ids, r, c)
    _evaluate_nf(workdir, results, sec, run_state, skip_all)


def _lin_checks(workdir, results, sec, lin, lin_ids, r, c):
    results.append(CheckResult("PASS", lin_ids[0][0], lin_ids[0][1], "job concluded, 0 errors",
                               "job concluded, 0 errors", "-", section=sec))

    def listed():
        fl = lin.ds.info.get("files", [])
        hit = [os.path.basename(f.path) for f in fl if f.format in ("touchstone", "smodel")]
        allf = " ".join(os.path.basename(f.path) for f in fl)
        return _ok(bool(hit)), " ".join(hit) or "none", None, ([] if hit else ["files present: %s" % allf]), \
            [os.path.relpath(lin.dir, workdir)]
    _guard(results, sec, lin_ids[1][0], lin_ids[1][1], "%s.s2p (format=touchstone)" % LIN_STEM, "-", listed)

    def s21():
        tabs = [t for t in lin.ds.tables if t.analysis.lower().startswith("sparam")]
        if not tabs:
            raise _Problem("no S-parameter table", ["no Touchstone table was read from %s"
                                                    % os.path.relpath(lin.dir, workdir)],
                           [os.path.relpath(lin.dir, workdir)])
        t = tabs[0]
        f = t.x(0)
        s = t.wave("s21").y
        want = np.abs(s21_series_r_shunt_c(f, r, c))
        err = np.abs(np.abs(s) - want) / want
        k = _worst(err)
        return (_ok(err[k] <= 1e-3), "%.6g%s" % (abs(s[k]), _at(f[k], "Hz")), "%.6g (worst of %d points)"
                % (want[k], f.size), [], [os.path.relpath(lin.dir, workdir)])
    _guard(results, sec, lin_ids[2][0], lin_ids[2][1], "-", "rel 1e-3", s21)


_NF_BASES = ("nfmin", "nf", "rn", "gamma_opt", "g_as", "k_stability_factor")


def _evaluate_nf(workdir, results, sec, run_state, skip_all):
    """Two-port noise figure of the passive resistive two-port nf_lin.sp (LINNF, swept rser). The .LIN outputs are
    read through results/linparams.py, so the form of the 2008 guide (plain names, power ratios, complex
    gamma_opt) and the form the server wrote (postfile O4: nfmin(db nf(db rn(mag gamma_op(mag ...) give the same
    canonical values; rf.nf.forms lists what the file holds."""
    from .results import linparams as LP
    nf_dir = os.path.join(workdir, "nf")
    exp = _expectations(make_nf_setup(os.path.join(nf_dir, NF_STEM + ".sp")))[0]
    ctx = _RunCtx(workdir, nf_dir, NF_STEM, exp, None)
    T = exp.temp + T_KELVIN
    ids = [("rf.nf.run", ".LIN noisecalc=1 run (listing %s)" % ctx.rel("lis")),
           ("rf.nf.table", ".ac0 of .AC POI 1 %s SWEEP rser %g %g %g: a swept table, sweep 'rser', one point per "
                           "member" % (NF_FREQ, NF_RSER[0], NF_RSER[-1], NF_RSER[1] - NF_RSER[0])),
           ("rf.nf.forms", "stored names and type class of nfmin, nf, rn, gamma_opt, g_as, k_stability_factor "
                           "(guide form: plain; observed form: nfmin(db ... gamma_op(mag gamma_op(phase, the phase "
                           "in degrees)"),
           ("rf.nf.nf", "nf = 1 + (L - 1)*T/T0 (power ratio), L = 1/Ga for a 50 Ohm source, series rser, shunt "
                        "%g Ohm, T = %.2f K, T0 = %g K" % (NF_RSHUNT, T, T0_NOISE)),
           ("rf.nf.nfmin", "nfmin <= nf at every point and nfmin = min over Zs of 1 + (1/Ga(Zs) - 1)*T/T0 (numerical "
                           "minimum from the circuit)"),
           ("rf.nf.rn_gopt", "nf = nfmin + 4*rn*|gamma_opt|^2/|1 + gamma_opt|^2, rn = RN/50 (NF at Gamma_s = 0; "
                             "needs the complex gamma_opt)"),
           ("rf.nf.gopt", "gamma_opt = (Zopt - Z0)/(Zopt + Z0), Z0 = 50 Ohm, Zopt from the numerical minimum of "
                          "the noise factor over Zs")]
    why = run_state(ctx, "nf")
    if why is not None:
        skip_all(ctx, ids, why)
        return
    results.append(CheckResult("PASS", ids[0][0], ids[0][1], "job concluded, 0 errors", "job concluded, 0 errors",
                               "-", section=sec))
    files = [ctx.rel("ac0")]

    def table():
        try:
            t = ctx.table("ac0")
        except _Problem as p:
            raise _Problem("%s; %s" % (p.got, _header_tokens(ctx.path("ac0"))), p.details, p.files)
        n = t.n_members()
        pts = [t.x(m).size for m in range(n)]
        sv = [float(v) for v in t.sweep_values] if t.sweep_values else []
        ok = (t.sweep_name or "").lower() == "rser" and n == len(NF_RSER) and all(p == 1 for p in pts) and \
            len(sv) == n and np.allclose(sv, NF_RSER, rtol=1e-6)
        heads = " ".join([t.xname] + list(t.names) + ([t.sweep_name] if t.sweep_name else []))
        return _ok(ok), "%d member(s), sweep %r, points per member %s; header names: %s; %s" % (
            n, t.sweep_name, sorted(set(pts)), heads, _counts_note(t)), \
            "%d members, sweep 'rser', 1 point each" % len(NF_RSER), \
            ([] if ok else ["sweep values: %s" % " ".join("%g" % v for v in sv), _header_tokens(ctx.path("ac0"))]), \
            files
    _guard(results, sec, ids[1][0], ids[1][1], "-", "-", table, files)

    def forms():
        t = ctx.table("ac0")
        parts, missing, unknown = [], [], []
        for b in _NF_BASES:
            fm = LP.forms(t, b)
            if not fm:
                missing.append(b)
            unknown += [s for c, s in fm.items() if c == "unknown"]
            parts.append("%s: %s" % (b, LP.form_text(fm)))
        ok = not missing and not unknown
        det = ([] if not missing else ["not found: %s" % " ".join(missing)]) + \
            ([] if not unknown else ["type word not known: %s" % " ".join(unknown)])
        if not ok:
            det.append("signals in %s: %s" % (files[0], " ".join(t.names)))
        return _ok(ok), "; ".join(parts), None, det, files
    _guard(results, sec, ids[2][0], ids[2][1], "all six found, no unknown type", "-", forms, files)

    def lin(base, get=LP.quantity):
        """Canonical values of a .LIN output over the members (one point each) and the sweep values."""
        t = ctx.table("ac0")
        vals = []
        try:
            for m in range(t.n_members()):
                vals.append(get(t, base, m).y[0])
        except LP.MagnitudeOnlyError as e:
            raise _Problem("phase of %s not in the file" % base, [str(e), "stored forms of %s: %s" % (
                base, LP.form_text(LP.forms(t, base)))], files)
        except LP.LinFormError as e:
            raise _Problem("%s not usable" % base, [str(e)], files)
        return np.asarray(vals), np.asarray([float(v) for v in t.sweep_values] if t.sweep_values else NF_RSER)

    def form_of(base):
        """'dB (nf(db)' or 'ratio (nf)': the stored form the canonical value came from."""
        fm = LP.forms(ctx.table("ac0"), base)
        for cls, word in (("plain", "ratio"), ("mag", "ratio"), ("real", "ratio"), ("db", "dB")):
            if cls in fm:
                return "%s (%s)" % (word, fm[cls])
        return "?"

    def as_db(v):
        return 10.0 * math.log10(v) if v > 0 else float("nan")

    def nf_check():
        nf, rs = lin("nf")
        nf = np.real(nf)
        want = np.array([float(passive_noise_factor(Z0, r_, NF_RSHUNT, T)) for r_ in rs])
        err = np.abs(nf / want - 1.0)
        k = _worst(err)
        det = []
        if not err[k] <= 5e-3:
            db = 10.0 * np.log10(want)
            t_as_t0 = np.array([float(passive_noise_factor(Z0, r_, NF_RSHUNT, T, t0=T)) for r_ in rs])
            if np.all(np.abs(nf / db - 1.0) <= 5e-3):
                det.append("finding: NF is written in dB (nf = 10*log10 of the expected ratio at every point)")
            elif np.all(np.abs(nf / t_as_t0 - 1.0) <= 5e-3):
                det.append("finding: nf matches F with T0 = T = %.2f K (the simulation temperature taken as the "
                           "reference)" % T)
            det.append("rser %g: got %.6g, expected %.6g" % (rs[k], nf[k], want[k]))
        return _ok(err[k] <= 5e-3), "%.6g = %.4f dB%s, read from %s" % (nf[k], as_db(nf[k]), _at(rs[k], "Ohm"),
                                                                         form_of("nf")), \
            "%.6g = %.4f dB (worst of %d points)" % (want[k], as_db(want[k]), nf.size), det, files
    _guard(results, sec, ids[3][0], ids[3][1], "-", "rel 0.5 %", nf_check, files)

    def nfmin_check():
        fmin, rs = lin("nfmin")
        nf, _ = lin("nf")
        fmin, nf = np.real(fmin), np.real(nf)
        want = np.array([passive_fmin(r_, NF_RSHUNT, T)[0] for r_ in rs])
        err = np.abs(fmin / want - 1.0)
        k = _worst(err)
        above = np.nonzero(fmin > nf * (1.0 + 1e-9))[0]
        det = ["nfmin > nf at rser = %s" % " ".join("%g" % rs[i] for i in above)] if above.size else []
        ok = err[k] <= 1e-2 and not above.size
        return _ok(ok), "%.6g = %.4f dB%s, read from %s" % (fmin[k], as_db(fmin[k]), _at(rs[k], "Ohm"),
                                                           form_of("nfmin")), \
            "%.6g = %.4f dB (worst of %d points)" % (want[k], as_db(want[k]), fmin.size), det, files
    _guard(results, sec, ids[4][0], ids[4][1], "-", "rel 1 %", nfmin_check, files)

    def rn_gopt_check():
        fmin, rs = lin("nfmin")
        nf, _ = lin("nf")
        rn, _ = lin("rn")
        g, _ = lin("gamma_opt")
        pred = np.real(fmin) + 4.0 * (np.real(rn) / Z0) * np.abs(g) ** 2 / np.abs(1.0 + g) ** 2
        err = np.abs(pred / np.real(nf) - 1.0)
        k = _worst(err)
        return _ok(err[k] <= 1e-2), "%.6g%s" % (pred[k], _at(rs[k], "Ohm")), "nf = %.6g" % np.real(nf)[k], [], files
    _guard(results, sec, ids[5][0], ids[5][1], "-", "rel 1 %", rn_gopt_check, files)

    def gopt_check():
        t = ctx.table("ac0")
        rs = np.asarray([float(v) for v in t.sweep_values] if t.sweep_values else NF_RSER)
        zopt = np.array([passive_fmin(r_, NF_RSHUNT, T)[1] for r_ in rs])
        want = (zopt - Z0) / (zopt + Z0)
        try:
            g, _ = lin("gamma_opt")
        except _Problem as p:
            if not p.got.startswith("phase of"):
                raise
            mag, _ = lin("gamma_opt", LP.magnitude)
            err = np.abs(np.abs(mag) - np.abs(want))
            k = _worst(err)
            return "FAIL", "|gamma_opt| %.6g%s (phase not in the file: only the magnitude is stored)" % (
                abs(mag[k]), _at(rs[k], "Ohm")), "%.6g%+.6gj, |.| %.6g (worst of %d points)" % (
                want[k].real, want[k].imag, abs(want[k]), rs.size), \
                ["magnitude alone: worst |got| - |expected| = %.3g (%s the 2e-3 tolerance); the phase cannot be "
                 "checked" % (err[k], "within" if err[k] <= 2e-3 else "outside")] + p.details, files
        err = np.abs(g - want)
        k = _worst(err)
        return _ok(err[k] <= 2e-3), "%.6g%+.6gj%s" % (g[k].real, g[k].imag, _at(rs[k], "Ohm")), \
            "%.6g%+.6gj (worst of %d points)" % (want[k].real, want[k].imag, rs.size), [], files
    _guard(results, sec, ids[6][0], ids[6][1], "-", "abs 2e-3 (complex difference)", gopt_check, files)


# ======================================================================== phase-noise part (--pn)
_PN_SEC = "phase noise"
_DB2 = 10.0 * math.log10(2.0)               # 3.0103 dB: double sideband S_phi = 2*L


class _OneTable(object):
    """The data context compute.evaluate_measure needs (ctx.table(run, analysis)), holding one table."""

    def __init__(self, table):
        self._t = table

    def table(self, run, analysis):
        return self._t


def _viewer_jitter(table, name, f1, f2, f0, label="run"):
    """RMS time jitter by the viewer's own code path: compute.jitter_expression (the expression the Integrated
    Jitter dialog builds) evaluated by compute.evaluate_measure (how the viewer evaluates every measurement).
    Raises _Problem when the viewer reports an error."""
    from .gui.viewer import compute as VC
    expr = VC.jitter_expression(name, f1, f2, f0)
    rows = VC.evaluate_measure(expr, _OneTable(table), table.analysis, [label])
    if not rows or rows[0].error or rows[0].value is None:
        raise _Problem("viewer error", ["%s -> %s" % (expr, rows[0].error if rows else "no result")])
    return float(rows[0].value), expr


def _pn_files_of(ctx):
    """Every file of the run directory whose name starts with the stem (names only, sorted)."""
    if not os.path.isdir(ctx.dir):
        return []
    return sorted(n for n in os.listdir(ctx.dir) if n.startswith(ctx.stem))


def _pn_hb(ctx):
    """(table, frequencies, complex v(out), index of the first non-zero frequency) of the .hb0 of a run."""
    t = ctx.table("hb0")
    w = ctx.signal(t, "v(out)")
    f = np.asarray(w.x, dtype=float)
    y = np.asarray(w.y)
    rel = ctx.rel("hb0")
    if not np.iscomplexobj(y):
        raise _Problem("v(out) is real", ["v(out) in %s was read as one real column, expected a complex phasor; %s"
                                          % (rel, _header_tokens(ctx.path("hb0")))], [rel])
    pos = np.flatnonzero(f > 0)
    if not pos.size:
        raise _Problem("no non-zero frequency", ["frequencies in %s: %s" % (rel, " ".join(_num(v, "Hz", 6)
                                                                                         for v in f[:12]))], [rel])
    return t, f, y, int(pos[0])


def _pn_several(table):
    """' (several phase-noise signals: a, b)' when the lookup of phnoise is ambiguous, else ''."""
    from .results.dataset import phase_noise_signals
    hits = phase_noise_signals(table.names)
    return " (several phase-noise signals: %s)" % ", ".join(hits) if len(hits) > 1 else ""


def _pn_data(ctx):
    """(table, stored name of the phase noise, offsets, L in the file's values) of the .pn0 of a run: the reader's
    lookup of phnoise, which also finds nlp_l(f) (postfile O7)."""
    t = ctx.table("pn0")
    name = t.resolve("phnoise")
    rel = ctx.rel("pn0")
    if name is None:
        raise _Problem("phnoise missing", ["no signal found for phnoise in %s%s; signals there: %s; %s"
                                           % (rel, _pn_several(t), " ".join(t.names) or "(none)",
                                              _header_tokens(ctx.path("pn0")))], [rel])
    w = ctx.signal(t, name)
    x = np.asarray(w.x, dtype=float)
    y = np.asarray(w.y)
    return t, name, x, (y.real if np.iscomplexobj(y) else y).astype(float)


def _pn_at(x, y, fq):
    """y at offset fq: the stored point when one is within 1e-6, else linear in log10(f) (dB values)."""
    k = int(np.argmin(np.abs(x - fq)))
    if abs(x[k] - fq) <= 1e-6 * fq:
        return float(y[k])
    if not (x.min() <= fq <= x.max()):
        raise _Problem("%s outside the offsets" % _num(fq, "Hz"), ["offsets %s ... %s" % (_num(x.min(), "Hz"),
                                                                                       _num(x.max(), "Hz"))])
    o = np.argsort(x)
    return float(np.interp(math.log10(fq), np.log10(x[o]), y[o]))


def _amp_findings(got, want):
    r = got / want if want else float("nan")
    for fac, txt in ((1 / math.sqrt(2.0), "stored as RMS (peak/sqrt(2))"), (math.sqrt(2.0), "stored as sqrt(2) x peak"),
                     (0.5, "stored as half the peak amplitude (two-sided spectrum)")):
        if abs(r / fac - 1.0) <= 1e-2:
            return ["got/expected = %.5f: %s" % (r, txt)]
    return ["got/expected = %.5f" % r]


def _evaluate_pn(workdir, results, jobs):
    """Phase noise of the van der Pol oscillator osc_pn.sp (--pn): .HBOSC + .PHASENOISE at 27 and 125 C. Nothing of
    it has run on HSPICE yet, so every line says what the files hold, also on FAIL."""
    sec = _PN_SEC
    part = os.path.join(workdir, "pn")
    setup = make_pn_setup(os.path.join(part, PN_STEM + ".sp"))
    ctxs = [_RunCtx(workdir, part, PN_STEM, e, None) for e in _expectations(setup)]
    eps = vdp_eps()
    fosc = vdp_fosc(eps=eps)
    v0 = vdp_amplitude()
    off = pn_offsets()
    for c in ctxs:
        _run_check(results, sec, c, jobs.get(("pn", c.label)), "pn.run.%s" % c.label)

    for c in ctxs:
        def files(c=c):
            want = [c.file(s) for s in ("hb0", "pn0", "lis")]
            have = _pn_files_of(c)
            missing = [n for n in want if n not in have]
            got = ("all present" if not missing else "missing " + " ".join(missing)) + \
                "; files of %s: %s" % (c.stem, " ".join(have) or "(none)")
            return _ok(not missing), got, None, (["run directory: %s" % os.path.relpath(c.dir, workdir)]
                                                 if missing else []), [os.path.relpath(c.dir, workdir)]
        _guard(results, sec, "pn.files.%s" % c.label, "result files of %s: %s (the line lists every file of the "
               "run directory that starts with %s)" % (c.label, " ".join(c.file(s) for s in ("hb0", "pn0", "lis")),
                                                       c.stem), "all present", "-", files)

    def summarize(rows):
        """'answer in all n runs' / 'answer in <runs>; ...' of [(ctx, answer or None, problem or None)]."""
        answers = OrderedDict()
        for c, a, p in rows:
            answers.setdefault(a if p is None else p.got, []).append(c.label)
        got = "; ".join("%s in %s" % (k, "all %d runs" % len(v) if len(v) == len(rows) else " ".join(v))
                        for k, v in answers.items())
        det, fl = [], []
        for c, a, p in rows:
            if p is not None:
                det += p.details
                fl += p.files
        return got, det, fl

    def hb_open():
        rows, ok = [], True
        for c in ctxs:
            try:
                t = c.table("hb0")
                f = t.x(0)
                inf = any("layout inferred" in w for w in getattr(t, "warnings", []))
                rows.append((c, "x %r, %d points (%s), %d member(s), signals %s; %s%s" % (
                    t.xname, f.size, " ".join(_num(v, "Hz", 5) for v in f[:4]) + (" ..." if f.size > 4 else ""),
                    t.n_members(), _widths_note(t), _counts_note(t),
                    " (layout inferred: no deck hint for HB)" if inf else ""), None))
            except _Problem as p:
                rows.append((c, None, p))
                ok = False
        got, det, fl = summarize(rows)
        return _ok(ok), got, None, det, fl or [c.rel("hb0") for c in ctxs]
    _guard(results, sec, "pn.hb.open", ".hb0 of .HBOSC opens with the post-file reader (independent variable, "
           "signals, points, header count fields)", "opened in every run", "-", hb_open)

    for c in ctxs:
        fl = [c.rel("hb0")]

        def fosc_check(c=c, fl=fl):
            t, f, y, k = _pn_hb(c)
            got = f[k]
            tone = parse_eng(PN_TONE)
            ok = abs(got / fosc - 1.0) <= 2e-3
            det = [] if ok else ["frequencies in %s: %s" % (c.rel("hb0"), " ".join(_num(v, "Hz", 6) for v in f[:9])),
                                 "f/fosc(file) = %s" % " ".join("%.4f" % (v / got) for v in f[:9])]
            return _ok(ok), "%s (first non-zero of %d frequencies; TONE guess %s, fosc/TONE - 1 = %.2e)" % (
                _num(got, "Hz", 7), f.size, PN_TONE, got / tone - 1.0), _num(fosc, "Hz", 7), det, fl
        _guard(results, sec, "pn.fosc.%s" % c.label, "fundamental of %s = f0*(1 - eps^2/16), f0 = 1/(2*pi*sqrt(L*C)) "
               "= %s, eps = gn*sqrt(L/C) = %.4g, gn = gneg - 1/R" % (c.file("hb0"), _num(1.0 / (2 * math.pi * math.sqrt(
                   PN_L * PN_C)), "Hz", 6), eps), "-", "rel 2e-3", fosc_check, fl)

    for c in ctxs:
        fl = [c.rel("hb0")]

        def amp(c=c, fl=fl):
            t, f, y, k = _pn_hb(c)
            a = abs(complex(y[k]))
            ok = abs(a / v0 - 1.0) <= 0.01
            det = [] if ok else _amp_findings(a, v0) + ["|v(out)| of harmonics 0..%d: %s" % (
                f.size - 1, " ".join("%.4g" % abs(v) for v in y[:9]))]
            return _ok(ok), "%s @ %s" % (_num(a, "V"), _num(f[k], "Hz", 6)), _num(v0, "V"), det, fl
        _guard(results, sec, "pn.amp.%s" % c.label, "|v(out)| at the fundamental = V0 = 2*sqrt(gn/(3*gcub)) (peak "
               "phasor)", "-", "rel 1 %", amp, fl)

    want_h3 = vdp_h3_ratio(eps)
    for c in ctxs:
        fl = [c.rel("hb0")]

        def h3(c=c, fl=fl):
            t, f, y, k = _pn_hb(c)
            j = int(np.argmin(np.abs(f - 3.0 * f[k])))
            if abs(f[j] - 3.0 * f[k]) > 1e-6 * f[j]:
                raise _Problem("no third harmonic", ["frequencies in %s: %s" % (c.rel("hb0"), " ".join(
                    _num(v, "Hz", 6) for v in f[:9]))], fl)
            r = abs(complex(y[j])) / abs(complex(y[k]))
            ok = abs(r / want_h3 - 1.0) <= 0.1
            det = [] if ok else ["|v(out)| of harmonics 0..%d: %s" % (f.size - 1, " ".join("%.4g" % abs(v)
                                                                                         for v in y[:9]))]
            return _ok(ok), "%.5f (|V3| = %s)" % (r, _num(abs(complex(y[j])), "V")), "%.5f" % want_h3, det, fl
        _guard(results, sec, "pn.h3.%s" % c.label, "|V3|/|V1| of v(out) = eps/8 (first order in eps)", "-",
               "rel 10 %", h3, fl)

    def pn_open():
        rows, ok = [], True
        for c in ctxs:
            try:
                t = c.table("pn0")
                x = t.x(0)
                nm = t.resolve("phnoise")
                spelled = ("phnoise -> %r" % nm) if nm is not None else "phnoise NOT FOUND%s" % _pn_several(t)
                joined = t.info.get("joined_names") or []
                cm = t.info.get("carrier_mag")
                rows.append((c, "%s; x %r [%s], %d points (%s ... %s), %d member(s), signals %s; units %s; %s%s%s" % (
                    spelled, t.xname, t.xunit or "-", x.size, _num(x[0], "Hz", 5) if x.size else "-",
                    _num(x[-1], "Hz", 5) if x.size else "-", t.n_members(), _widths_note(t),
                    " ".join("%s [%s]" % (n, t.units.get(n) or "-") for n in t.names), _counts_note(t),
                    "; joined across header line breaks: %s" % " ".join(joined) if joined else "",
                    "; header carrier_mag %.7g" % cm if cm is not None else ""), None))
                if nm is None:
                    ok = False
            except _Problem as p:
                rows.append((c, None, p))
                ok = False
        got, det, fl = summarize(rows)
        if not ok:
            for c, a, p in rows:
                if p is None and "NOT FOUND" in a:
                    det.append("%s: %s" % (c.rel("pn0"), _header_tokens(c.path("pn0"))))
                    fl.append(c.rel("pn0"))
        return _ok(ok), got, None, det, fl or [c.rel("pn0") for c in ctxs]
    _guard(results, sec, "pn.open", ".pn0 of .PHASENOISE opens and holds the phase noise (reader lookup of phnoise: "
           "nlp_l(f) as observed for method=0, or phnoise, also typed or cut such as phnoise(db; the line names the "
           "stored spelling, x, units, header count fields)",
           "phnoise found in every run", "-", pn_open)

    def hb_amp(c):
        try:
            t, f, y, k = _pn_hb(c)
            return abs(complex(y[k])), f[k]
        except Exception:
            return None, None

    for c in ctxs:
        fl = [c.rel("pn0")]

        def level(c=c, fl=fl):
            t, name, x, L = _pn_data(c)
            T = c.exp.temp
            want = pn_level(x, T, v0=v0)
            err = np.abs(L - want)
            k = _worst(err)
            ok = bool(x.size) and err[k] <= 0.5
            det = []
            if not ok and x.size:
                d = L - want
                det.append("mean got - expected = %+.3f dB, spread (max - min) %.3f dB over %d points" % (
                    float(np.nanmean(d)), float(np.nanmax(d) - np.nanmin(d)), x.size))
                if np.all(np.abs(d - _DB2) <= 0.5):
                    det.append("finding: the values equal the closed form + 3.01 dB at every point: the double-"
                               "sideband phase spectrum S_phi(f) = 2*L(f) is written, not the single-sideband L(f)")
                if np.all(L > 0):
                    lin = 10.0 * np.log10(L)
                    hit = np.all(np.abs(lin - want) <= 0.5) or np.all(np.abs(lin - want - _DB2) <= 0.5)
                    det.append("finding: the values are positive, linear ratios rather than dB%s" % (
                        " (10*log10 of them matches the closed form%s)" % (
                            "" if np.all(np.abs(lin - want) <= 0.5) else " + 3.01 dB") if hit else
                        "; 10*log10 of them deviates by up to %.2f dB" % float(np.nanmax(np.abs(lin - want)))))
                a1, f1 = hb_amp(c)
                if a1 is not None and a1 > 0 and abs(a1 / v0 - 1.0) > 1e-3:
                    ws = pn_level(x, T, v0=a1)
                    if np.all(np.abs(L - ws) <= 0.5):
                        det.append("finding: the values match the closed form with the simulated amplitude |V1| = %s "
                                   "of %s instead of V0 = %s (see pn.amp)" % (_num(a1, "V"), c.file("hb0"),
                                                                              _num(v0, "V")))
                for other in PN_TEMPS:
                    if other != T and np.all(np.abs(L - pn_level(x, other, v0=v0)) <= 0.1):
                        det.append("finding: the values match the closed form at %g C, not at the run temperature "
                                   "%g C" % (other, T))
                if x.size != off.size or not np.allclose(x, off, rtol=1e-5):
                    det.append("x (%s): %d points %s ... %s, expected the %d offsets of %s" % (
                        t.xname, x.size, _num(x[0], "Hz", 6), _num(x[-1], "Hz", 6), off.size, PN_SWEEP))
                    fo = f1 if f1 is not None else fosc
                    if x.size == off.size:
                        if np.allclose(x - fo, off, rtol=1e-3, atol=0.0):
                            det.append("finding: the x axis is the absolute frequency fosc + df, not the offset")
                        elif np.allclose(fo - x, off, rtol=1e-3, atol=0.0):
                            det.append("finding: the x axis is the absolute frequency fosc - df, not the offset")
                        elif np.allclose(x / (2 * math.pi), off, rtol=1e-5):
                            det.append("finding: the x axis is the offset in rad/s, not in Hz")
                        if np.all(np.abs(L - pn_level(off, T, v0=v0)) <= 0.5):
                            det.append("finding: the values match the closed form at the setup's offsets: the x "
                                       "axis is not the offset frequency")
            return (_ok(ok), "%.3f dBc/Hz @ %s, signal %s" % (L[k], _num(x[k], "Hz"), name) if x.size else "no points",
                    "%.3f dBc/Hz (worst of %d points; %.2f dBc/Hz at 10 kHz)" % (
                        want[k] if x.size else float("nan"), x.size, float(pn_level(PN_DF_TEMP, T, v0=v0))), det, fl)
        _guard(results, sec, "pn.level.%s" % c.label, "phnoise = L(df) = k*T/(R*C^2*V0^2*(2*pi*df)^2) in dBc/Hz "
               "(single sideband), R = %s, C = %s, V0 = %s, T = %.2f K, at every offset" % (
                   _num(PN_R, "Ohm"), _num(PN_C, "F"), _num(v0, "V"), c.exp.temp + T_KELVIN), "-", "abs 0.5 dB",
               level, fl)

    for c in ctxs:
        fl = [c.rel("pn0")]

        def slope(c=c, fl=fl):
            t, name, x, L = _pn_data(c)
            sel = (x > 0) & np.isfinite(L)
            if np.count_nonzero(sel) < 2:
                raise _Problem("%d usable points" % np.count_nonzero(sel), ["offsets %s" % " ".join(
                    _num(v, "Hz", 4) for v in x[:8])], fl)
            lx, ly = np.log10(x[sel]), L[sel]
            s = float(np.polyfit(lx, ly, 1)[0])
            ok = abs(s + 20.0) <= 0.2
            det = []
            if not ok:
                for lo in (lx.min(), lx.max() - 1.0):
                    m = (lx >= lo - 1e-9) & (lx <= lo + 1.0 + 1e-9)
                    if np.count_nonzero(m) >= 2:
                        det.append("slope from %s to %s: %.3f dB/decade" % (_num(10 ** lo, "Hz"), _num(10 ** (lo + 1),
                                                                                                    "Hz"),
                                                                       float(np.polyfit(lx[m], ly[m], 1)[0])))
                if np.all(ly > 0):
                    det.append("the values are positive: linear ratios rather than dB (see pn.level)")
            return _ok(ok), "%.3f dB/decade (%d points, %s ... %s)" % (s, lx.size, _num(x[sel][0], "Hz"),
                                                                     _num(x[sel][-1], "Hz")), "-20 dB/decade", det, fl
        _guard(results, sec, "pn.slope.%s" % c.label, "least-squares slope of phnoise against log10(df) = -20 "
               "dB/decade (1/df^2 phase diffusion)", "-", "abs 0.2 dB/decade", slope, fl)

    by_t = sorted(ctxs, key=lambda c: c.exp.temp)
    lo, hi = by_t[0], by_t[-1]
    t1, t2 = lo.exp.temp + T_KELVIN, hi.exp.temp + T_KELVIN
    want_dt = 10.0 * math.log10(t2 / t1)
    fl_t = [lo.rel("pn0"), hi.rel("pn0")]

    def temp():
        a = _pn_at(*_pn_data(lo)[2:], PN_DF_TEMP)
        b = _pn_at(*_pn_data(hi)[2:], PN_DF_TEMP)
        d = b - a
        ok = abs(d - want_dt) <= 0.1
        det = []
        if not ok and a > 0 and b > 0:
            det.append("the values are positive: linear ratios rather than dB (see pn.level); their ratio is %.5f "
                       "(T2/T1 = %.5f)" % (b / a, t2 / t1))
        elif not ok and abs(d) <= 0.01:
            det.append("finding: both runs give the same value: the temperature does not enter the noise of r1 (or "
                       "the same results were read twice)")
        return _ok(ok), "%.4f dB (L = %.3f dBc/Hz at %g C, %.3f dBc/Hz at %g C)" % (d, a, lo.exp.temp, b, hi.exp.temp), \
            "%.4f dB" % want_dt, det, fl_t
    _guard(results, sec, "pn.temp", "L(10 kHz) at %g C - L(10 kHz) at %g C = 10*log10(T2/T1), T in K (ideal R, no "
           "tempco)" % (hi.exp.temp, lo.exp.temp), "-", "abs 0.1 dB", temp, fl_t)

    for c in ctxs:
        fl = [c.rel("pn0")]

        def jitter(c=c, fl=fl):
            t, name, x, L = _pn_data(c)
            a1, f_sim = hb_amp(c)
            det = []
            if f_sim is None:
                f_use = fosc
                det.append("fosc of %s not available: the closed-form fosc %s is used" % (c.file("hb0"),
                                                                                         _num(fosc, "Hz", 7)))
            else:
                f_use = f_sim
            got, expr = _viewer_jitter(t, name, PN_F1, PN_F2, f_use, c.label)
            phi, want = pn_jitter(PN_F1, PN_F2, f_use, c.exp.temp, v0=v0)
            ok = abs(got / want - 1.0) <= 0.02
            if not ok:
                sel = (x >= PN_F1 * (1 - 1e-9)) & (x <= PN_F2 * (1 + 1e-9))
                det.append("expression: %s" % expr)
                det.append("got/expected = %.5f (%+.3f dB in L)" % (got / want, 20.0 * math.log10(got / want)
                                                                    if got > 0 else float("nan")))
                if abs(got / want / math.sqrt(2.0) - 1.0) <= 0.02:
                    det.append("finding: got = sqrt(2) x expected, as from a phnoise 3.01 dB above L (see pn.level)")
                try:
                    from .results.dataset import ResultTable
                    ex = ResultTable.from_arrays(t.analysis, t.xname, "Hz", x, {"phnoise": pn_level(x, c.exp.temp,
                                                                                                    v0=v0)})
                    g_ex, _ = _viewer_jitter(ex, "phnoise", PN_F1, PN_F2, f_use, c.label)
                    det.append("the same function on the exact L at the file's %d offsets in the band: %s, error "
                               "%.2e (integration error of the function alone)" % (int(np.count_nonzero(sel)),
                                                                                    _num(g_ex, "s"), g_ex / want - 1.0))
                except Exception as e:
                    det.append("integration error of the function not determined: %s: %s" % (type(e).__name__, e))
            return _ok(ok), "%s (phi_rms %.4g rad, fosc %s)" % (_num(got, "s"), got * 2 * math.pi * f_use,
                                                                _num(f_use, "Hz", 7)), \
                "%s (phi_rms %.4g rad)" % (_num(want, "s"), phi), det, fl
        _guard(results, sec, "pn.jitter.%s" % c.label, "viewer jitter function (compute.jitter_expression + "
               "evaluate_measure, the Integrated Jitter dialog's path) on phnoise from %s to %s with the simulated "
               "fosc = sqrt(2*K*(1/f1 - 1/f2))/(2*pi*fosc), K = k*T/(R*C^2*V0^2*4*pi^2)" % (
                   _num(PN_F1, "Hz"), _num(PN_F2, "Hz")), "-", "rel 2 %", jitter, fl)


# ======================================================================== evaluate and report
def evaluate(workdir, mc=False, rf=False, job_results=None, pn=False):
    """All checks on the output layout of a selfcheck work directory -> [CheckResult]. Never raises for bad or
    missing results (each becomes a FAIL line). job_results: {(part, run label): runner.JobResult}, optional."""
    workdir = os.path.abspath(str(workdir))
    jobs = job_results or {}
    results = []
    for name, fn, wanted, flag in (("main", _evaluate_main, True, ""), ("mc", _evaluate_mc, mc, "--mc"),
                                   ("rf", _evaluate_rf, rf, "--rf"), ("pn", _evaluate_pn, pn, "--pn")):
        if not wanted:
            results.append(CheckResult("SKIP", name, {"mc": "Monte Carlo checks", "rf": "RF checks (HB, .LIN)",
                                                      "pn": "phase-noise checks (HBOSC, PHASENOISE)"}[name],
                                       "not requested", "-", "-", ["run with %s to include them" % flag], [],
                                       {"mc": "Monte Carlo", "rf": "RF", "pn": _PN_SEC}[name]))
            continue
        try:
            fn(workdir, results, jobs)
        except Exception as e:                               # a bug here must still give a report
            results.append(CheckResult("FAIL", "%s.evaluate" % name, "evaluation of the %s checks" % name, "error",
                                       "-", "-", ["%s: %s" % (type(e).__name__, e)], [], name))
    _dedupe_unreadable(results)
    return results


_UNREADABLE = re.compile(r"^(\S.*) could not be read by the tool:$")


def _dedupe_unreadable(results):
    """Keep the long "<file> could not be read by the tool:" block (the header line and the indented lines after
    it, as _RunCtx.table writes them) only in the first FAIL/SKIP check that shows it; later ones get one line
    naming that check. O(total detail lines)."""
    first = {}
    for r in results:
        if r.status == "PASS" or not r.details:
            continue
        d, out, i = [str(x) for x in r.details], [], 0
        while i < len(d):
            m = _UNREADABLE.match(d[i])
            if not m:
                out.append(d[i])
                i += 1
                continue
            j = i + 1
            while j < len(d) and d[j].startswith("  "):
                j += 1
            rel = m.group(1)
            if rel in first:
                out.append("%s could not be read by the tool: see %s above" % (rel, first[rel]))
            else:
                first[rel] = r.id
                out.extend(d[i:j])
            i = j
        r.details = out


def summary_line(results, max_files=12):
    n = sum(1 for r in results if r.status in ("PASS", "FAIL"))
    bad = [r for r in results if r.status == "FAIL"]
    skipped = sum(1 for r in results if r.status == "SKIP")
    tail = ", %d skipped" % skipped if skipped else ""
    if not bad:
        return "SELFCHECK PASS: %d checks%s" % (n, tail)
    files = []
    for r in bad:
        for f in r.files:
            if f not in files:
                files.append(f)
    more = " ... and %d more (see the FAIL lines)" % (len(files) - max_files) if len(files) > max_files else ""
    return "SELFCHECK FAIL: %d of %d checks failed%s -- look at (paths inside the work directory): %s%s" % (
        len(bad), n, tail, " ".join(files[:max_files]) or "the FAIL lines above", more)


def format_report(results, header=()):
    """Report lines: header, the checks grouped by section (details under FAIL/SKIP), the summary line last."""
    out = list(header)
    sec = None
    for r in results:
        if r.section != sec:
            sec = r.section
            out.append("")
            out.append("---- %s ----" % sec)
        out.append(r.line())
        if r.status != "PASS":
            for d in r.details:
                for ln in str(d).splitlines():
                    out.append("      " + ln)
    out.append("")
    out.append(summary_line(results))
    return out


# ======================================================================== work directory, decks, simulation
_OWNED = ("output", "mc", "hb", "lin", "nf", "pn", NETLIST, NETLIST + ".hspicetool.json", REPORT)


def claim_workdir(workdir):
    """Make workdir ready: create it, or reuse it when empty or marked as a previous selfcheck (then only the
    entries the selfcheck writes are removed). Raises SelfcheckError otherwise."""
    workdir = os.path.abspath(str(workdir))
    if os.path.lexists(workdir) and not os.path.isdir(workdir):
        raise SelfcheckError("%s exists and is not a directory; choose another --workdir" % workdir)
    if os.path.isdir(workdir):
        entries = os.listdir(workdir)
        if entries and MARKER not in entries:
            raise SelfcheckError("%s exists and is not a selfcheck work directory (no %s marker file); nothing was "
                                 "changed -- choose another --workdir or remove the directory yourself"
                                 % (workdir, MARKER))
        for name in _OWNED:
            p = os.path.join(workdir, name)
            if os.path.islink(p) or os.path.isfile(p):
                os.unlink(p)
            elif os.path.isdir(p):
                shutil.rmtree(p)
    else:
        os.makedirs(workdir)
    atomic_write_text(os.path.join(workdir, MARKER), "HSPICETool selfcheck work directory (generic RC circuit, "
                      "no PDK data); safe to delete.\n")
    return workdir


@dataclass
class Part:
    key: str                     # main | mc | hb | lin | nf | pn
    dir: str
    netlist: str
    setup: object
    decks: list = field(default_factory=list)       # [(RunSpec, deck path)], one per deck (run x deck part)
    problems: list = field(default_factory=list)
    job_labels: dict = field(default_factory=dict)  # deck path -> job label (deck.job_label)


def _deck_index(path):
    """Deck part of a deck path written by deck.write_run: 1 for <stem>.sp, k for <stem>__p<k>.sp."""
    from .deck import PART_SUFFIX
    m = PART_SUFFIX.search(os.path.splitext(os.path.basename(str(path)))[0])
    return int(m.group(1)) if m else 1


def _job_key(part_key, label, index=1):
    """Key of a simulator job in the job results: (part, run label) for deck part 1, (part, run label, k) after."""
    return (part_key, label) if index <= 1 else (part_key, label, index)


def _copy_example(name, dest_dir):
    src = os.path.join(EXAMPLE_DIR, name)
    if not os.path.isfile(src):
        raise SelfcheckError("example netlist missing: %s (the HSPICETool checkout is incomplete)" % src)
    os.makedirs(dest_dir, exist_ok=True)
    dst = os.path.join(dest_dir, name)
    shutil.copyfile(src, dst)
    return dst


def prepare(workdir, command="hspice", jobs=1, mc=False, rf=False, pn=False):
    """Claim the work directory, copy the example netlists, save the setups and write every deck -> [Part]."""
    from .deck import expand_runs, build_deck, write_run, job_label
    from .netlist import scan
    workdir = claim_workdir(workdir)
    specs = [("main", workdir, NETLIST, make_setup)]
    if mc:
        specs.append(("mc", os.path.join(workdir, "mc"), NETLIST, make_mc_setup))
    if rf:
        specs.append(("hb", os.path.join(workdir, "hb"), HB_STEM + ".sp", make_hb_setup))
        specs.append(("lin", os.path.join(workdir, "lin"), LIN_STEM + ".sp", make_lin_setup))
        specs.append(("nf", os.path.join(workdir, "nf"), NF_STEM + ".sp", make_nf_setup))
    if pn:
        specs.append(("pn", os.path.join(workdir, "pn"), PN_STEM + ".sp", make_pn_setup))
    parts = []
    for key, d, name, builder in specs:
        nl_path = _copy_example(name, d)
        setup = builder(nl_path, command, jobs)
        setup.save(default_setup_path(nl_path))
        part = Part(key, d, nl_path, setup)
        netlist = scan(nl_path)
        for run in expand_runs(setup):
            res = build_deck(setup, netlist, run)
            part.problems += ["%s: %s" % (run.label, p) for p in res.problems]
            for dp, path in zip(res.parts, write_run(setup, netlist, run, deck=res)):
                part.decks.append((run, str(path)))
                part.job_labels[str(path)] = job_label(run.label, dp)
        parts.append(part)
    return parts


def simulate(parts, jobs=1, say=None):
    """Run every deck of the parts without deck problems -> {(part key, run label[, deck part k >= 2]): JobResult}
    (_job_key)."""
    from .runner import JobRunner, hspice_job
    say = say or (lambda s: None)
    queue, keys = [], []
    for p in parts:
        if p.problems:
            continue
        for run, path in p.decks:
            k = _deck_index(path)
            label = p.job_labels.get(path, run.label)
            label = "%s/%s" % (p.key, label) if p.key != "main" else label
            queue.append(hspice_job(p.setup.simulator, path, label))
            keys.append(_job_key(p.key, run.label, k))
    if not queue:
        return {}
    width = max(len(j.label) for j in queue)

    def on_event(ev):
        if ev.kind == "finished":
            r = ev.result
            line = "  %-*s  %-11s %7.1f s  errors %d  warnings %d" % (width, ev.label, r.status, r.elapsed_s,
                                                                      r.n_errors, r.n_warnings)
            if r.status != "ok" and r.first_error:
                line += "  | " + r.first_error[:160]
            say(line)
    say("running %d deck(s), %d at a time: %s" % (len(queue), max(1, int(jobs)),
                                                  " ".join(shlex.quote(x) for x in queue[0].argv)))
    results = JobRunner(max(1, int(jobs)), output_events=False).run_all(queue, on_event)
    return dict(zip(keys, results))


def _clean_results(parts):
    """After a PASS: delete the waveform and measure files; keep decks (.sp), listings (.lis), console logs."""
    n = 0
    for p in parts:
        for run, deck in p.decks:
            d = os.path.dirname(deck)
            dstem = os.path.splitext(os.path.basename(deck))[0]      # <stem> or <stem>__p<k>
            for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                if not name.startswith(dstem + "."):
                    continue
                suffix = name[len(dstem) + 1:].lower()
                if suffix in ("sp", "lis", "console.log"):
                    continue
                path = os.path.join(d, name)
                if os.path.isfile(path) and not os.path.islink(path):
                    os.unlink(path)
                    n += 1
    return n


def run(workdir="hspicetool_selfcheck", command="hspice", jobs=1, mc=False, rf=False, keep=False, out=None, pn=False):
    """The whole selfcheck; prints the report and writes <workdir>/selfcheck_report.txt.
    Returns 0 on PASS, 1 on FAIL, 2 when it cannot start."""
    out = out or sys.stdout
    lines = []

    def say(s=""):
        print(s, file=out)
        out.flush()
        lines.append(s)

    try:
        parts = prepare(workdir, command, jobs, mc, rf, pn)
    except (SelfcheckError, OSError) as e:
        print("selfcheck: %s" % e, file=sys.stderr)
        return 2
    except Exception as e:                                   # a bug must still end with a message, not a traceback
        print("selfcheck: cannot prepare the work directory: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 2
    workdir = os.path.abspath(str(workdir))
    r_alt = dict(CORNERS[1][1]).get("rval")
    say("HSPICETool %s selfcheck  %s" % (__version__, datetime.datetime.now().replace(microsecond=0).isoformat()))
    say("work directory: %s" % workdir)
    say("simulator command: %s -i <stem>.sp -o <stem> (run in output/<run>/); assumed HSPICE 2020 or later, "
        "ASCII output POST=2 POST_VERSION=2001" % command)
    main = [p for p in parts if p.key == "main"]
    if main:
        stems = []
        for run, path in main[0].decks:
            st = os.path.splitext(os.path.basename(path))[0]
            if st not in stems:
                stems.append(st)
        say("main case: %d deck(s) per run, one simulator job each: %s (the second .TRAN, swept over cval, is in "
            "the second deck so that each deck holds one .TRAN and its results are numbered 0)"
            % (len(stems), " and ".join("%s -i %s.sp -o %s" % (command, st, st) for st in stems)))
    say("circuit %s: vin in 0 dc 1 ac 1 pulse(0 1 0 1n 1n 50u 100u); r1 in out rval; c1 out 0 cval; R = %s "
        "(corner r2k: %s), C = %s; tau = R*C, fc = 1/(2*pi*R*C); temperatures %s C"
        % (NETLIST, R_NOM, r_alt, C_NOM, " ".join("%g" % t for t in TEMPS)))
    say("expected conventions: vp in degrees; onoise/inoise one-sided in V/sqrt(Hz); HB phasors in peak "
        "amplitude; k = %.6e J/K, T = temp + 273.15 K" % K_B)
    if pn:
        say("phase-noise case (--pn) %s.sp: l1 out 0 10u; c1 out 0 1n; r1 out 0 2k; g1 out 0 cur='-gneg*v(out)+"
            "gcub*v(out)*v(out)*v(out)' (gneg = 1m, gcub = 0.6666667m; van der Pol, eps = %.3g); one deck per run with .HBOSC "
            "TONE=%s and .PHASENOISE v(out) %s method=0 at %s C; expected fosc = %s, V0 = %s (peak), |V3|/|V1| = "
            "%.5f, L(10 kHz) = %.2f dBc/Hz at 27 C (single sideband), -20 dB/decade" % (
                PN_STEM, vdp_eps(), PN_TONE, PN_SWEEP, " ".join("%g" % t for t in PN_TEMPS), _num(vdp_fosc(), "Hz", 6),
                _num(vdp_amplitude(), "V"), vdp_h3_ratio(), float(pn_level(PN_DF_TEMP, 27.0))))
    pre = []
    for p in parts:
        if p.problems:
            pre.append(CheckResult("FAIL", "deck.%s" % p.key, "decks of the %s setup written without problems"
                                   % p.key, "%d problem(s)" % len(p.problems), "none", "-", p.problems,
                                   [os.path.relpath(p.decks[0][1], workdir)] if p.decks else [], "decks"))
        else:
            pre.append(CheckResult("PASS", "deck.%s" % p.key, "decks of the %s setup written without problems"
                                   % p.key, "%d deck(s)" % len(p.decks), "no problem", "-", section="decks"))
    say("")
    try:
        job_results = simulate(parts, jobs, say)
    except KeyboardInterrupt:
        say("interrupted: the running simulations were stopped")
        return 1
    except ValueError as e:                                  # e.g. unbalanced quotes in --hspice
        print("selfcheck: %s" % e, file=sys.stderr)
        return 2
    results = pre + evaluate(workdir, mc=mc, rf=rf, job_results=job_results, pn=pn)
    passed = not any(r.status == "FAIL" for r in results)
    body = format_report(results)
    summary = body.pop()                                     # the summary is the last line
    for ln in body:
        say(ln)
    if passed and not keep:
        n = _clean_results(parts)
        say("(%d waveform/measure file(s) deleted after the PASS; decks, listings and this report are kept -- "
            "use --keep to keep them)" % n)
    say("full report: %s" % os.path.join(workdir, REPORT))
    say(summary)
    try:
        atomic_write_text(os.path.join(workdir, REPORT), "\n".join(lines) + "\n")
    except OSError as e:
        print("selfcheck: cannot write the report file: %s" % e, file=sys.stderr)
    return 0 if passed else 1
