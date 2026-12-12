"""
demo.py -- in-memory synthetic result sets with closed-form signals, for tests, screenshots and `--demo`.

Nothing here is simulation output: every signal is a formula, so the tests can compare the viewer's
readouts with exact values.

    datasets = demo_datasets()            # list of Dataset (corners, temperature sweep, Monte Carlo, ADC, SerDes, S-params)
    datasets = demo_datasets(version=1)   # the "re-simulated" set: slower corners, x1.n3 removed, v(new) added

Closed forms (module constants and functions below):
  tran, corner c: v(out) = VSTEP·(1 − exp(−(t − T0)/tau_c)) for t > T0 (0 before); v(sin) = 0.5·sin(2π·F_SIN·t)
  ac, corner c:   v(out) = A0 / ((1 + jf/P1_c)(1 + jf/P2))  (loop-gain style, two poles)
  temp sweep:     v(out) = A0 / (1 + jf/fp(T)),  fp(T) = FP0·(1 − 0.003·(T − 27));  bw(db=3) = fp·sqrt(10^0.3 − 1)
  ADC record:     a1·sin(2π f0 t) + a2·sin(2π 2f0 t) + a3·sin(2π 3f0 t), coherent (f0 = 13·fs/N, N = 4096)
  S-params:       s11 = (Z − z0)/(Z + z0), Z = R_LOAD + j2πf·L_LOAD, z0 = 50 Ω
  HB:             v(out) harmonics of clip(A·cos(2π·F1·t), −0.5, 0.7), A from pin (dBm, 50 Ω), swept over pin
  phase noise:    L(f) = −110 − 20·log10(f/1 MHz) + 10·log10(1 + 100 kHz/f) dBc/Hz, carrier 2.4 GHz
  LNA noise:      .LIN noisecalc=1 style table swept over the bias vg (see lna_noise): NFmin minimal at
                  vg = LNA_VG_OPT, NF from the two-port formula at Γs = 0; lna_bias one frequency per member,
                  lna_freq several
"""
import math

import numpy as np

from ...results.dataset import Dataset, ResultTable

TWO_PI = 2.0 * math.pi

# ---------------------------------------------------------------------------- constants
T_STOP = 200e-9
N_TRAN = 4001
T0 = 20e-9
VSTEP = 1.0
F_SIN = 25e6
CORNERS = (("tt_27", 27.0, 5e-9, 1.0e4), ("ss_125", 125.0, 8e-9, 0.6e4), ("ff_m40", -40.0, 3.5e-9, 1.6e4))
A0 = 1000.0
P2 = 5e6
FP0 = 1e6
TEMPS = list(np.linspace(-40.0, 125.0, 31))
MC_N = 500
MC_PTS = 2000
MC_SIGMA_OFFSET = 2e-3
ADC_N = 4096
ADC_FS = 1e9
ADC_K0 = 13
ADC_A = (0.5, 0.5e-3, 0.5 * 10 ** (-70 / 20.0))        # fundamental, 2nd at -60 dBc, 3rd at -70 dBc
UI = 1e-9
EYE_BITS = 254
EYE_PTS_UI = 40
EYE_SJ = 20e-12                                        # sinusoidal jitter amplitude (peak)
R_LOAD = 25.0
L_LOAD = 2e-9
Z0 = 50.0
HB_F1 = 1e9
HB_NH = 15                                             # harmonics 0 … 15
HB_PIN = [-20.0, -15.0, -10.0, -5.0, 0.0, 5.0, 10.0]   # dBm into 50 Ω
HB_VLO, HB_VHI = 0.5, 0.7                              # asymmetric clipping levels (V)
PN_L1M = -110.0                                        # dBc/Hz at 1 MHz offset
PN_FC = 100e3                                          # flicker corner
PN_F0 = 2.4e9                                          # carrier
LNA_F0 = 2.4e9
LNA_VG = [round(0.30 + 0.02 * k, 6) for k in range(31)]           # 0.30 … 0.90 V
LNA_VG_OPT = 0.56                                                   # planted bias of the NFmin minimum
LNA_F = [1e9, 1.5e9, 2e9, 2.4e9, 3e9, 3.5e9, 4e9]
LNA_VG_COARSE = [0.4, 0.5, 0.56, 0.6, 0.7, 0.8]
SPECS = {"gain_db": (55.0, None, "dB"), "bw": (8e3, None, "Hz"), "pm": (60.0, None, "°"), "iq": (None, 1.2e-3, "A"),
         "offset": (-5e-3, 5e-3, "V"), "tdelay": (None, 3.2e-9, "s")}


def rc_step(t, tau, t0=T0, v=VSTEP):
    t = np.asarray(t, dtype=np.float64)
    return np.where(t > t0, v * (1.0 - np.exp(-np.maximum(t - t0, 0.0) / tau)), 0.0)


def ac_two_pole(f, p1, p2=P2, a0=A0):
    s = 1j * np.asarray(f, dtype=np.float64)
    return a0 / ((1 + s / p1) * (1 + s / p2))


def fp_of_temp(temp):
    return FP0 * (1.0 - 0.003 * (temp - 27.0))


def bw3_of_temp(temp):
    """Closed-form bw(v(out), db=3) of the one-pole temperature-sweep amplifier."""
    return fp_of_temp(temp) * math.sqrt(10 ** 0.3 - 1.0)


def adc_thd_db():
    a1, a2, a3 = ADC_A
    return 10.0 * math.log10((a2 * a2 + a3 * a3) / (a1 * a1))


def s11_rl(f, r=R_LOAD, l=L_LOAD, z0=Z0):
    z = r + 1j * TWO_PI * np.asarray(f, dtype=np.float64) * l
    return (z - z0) / (z + z0)


# ---------------------------------------------------------------------------- tables
def _corner(label, temp, tau, p1, version):
    if version:
        tau *= 1.2
    t = np.linspace(0.0, T_STOP, N_TRAN)
    vin = np.where(t > T0, VSTEP, 0.0)
    cols = {
        "v(in)": vin,
        "v(out)": rc_step(t, tau),
        "v(sin)": 0.5 * np.sin(TWO_PI * F_SIN * t),
        "v(clk)": 0.9 * (0.5 + 0.5 * np.tanh(6.0 * np.sin(TWO_PI * 50e6 * t))),
        "i(vdd)": -1e-3 * (1.0 + 0.1 * np.sin(TWO_PI * F_SIN * t)) * (1.1 if temp > 100 else 1.0),
        "v(x1.x2.net5)": 0.3 + 0.2 * rc_step(t, 2 * tau),
        "v(x1.x2.net7)": 0.6 - 0.2 * rc_step(t, 3 * tau),
        "v(x1.n3)": 0.45 + 0.05 * np.cos(TWO_PI * F_SIN * t),
        "i(x1.m1)": 50e-6 * (1 + rc_step(t, tau)),
    }
    if version:
        del cols["v(x1.n3)"]
        cols["v(new)"] = 0.25 * np.cos(TWO_PI * F_SIN * t)
    units = dict((k, "A" if k.startswith("i(") else "V") for k in cols)
    tran = ResultTable.from_arrays("tran", "time", "s", t, cols, units=units)
    f = np.logspace(0, 10, 401)
    h = ac_two_pole(f, p1)
    ac = ResultTable.from_arrays("ac", "frequency", "Hz", f, {"v(out)": h, "v(in)": np.ones_like(f) + 0j,
                                                              "v(x1.x2.net5)": h / (1 + 1j * f / 1e7)},
                                 units={"v(out)": "V", "v(in)": "V", "v(x1.x2.net5)": "V"})
    fn = np.logspace(1, 9, 321)
    kT4R = 4 * 1.380649e-23 * (temp + 273.15) * 10e3
    onoise = np.sqrt(kT4R * (1 + 1e5 / fn)) * np.abs(1 / (1 + 1j * fn / 2e7))
    noise = ResultTable.from_arrays("noise", "frequency", "Hz", fn, {"onoise": onoise}, units={"onoise": "V/√Hz"})
    vdc = np.linspace(0, 1.8, 181)
    dc = ResultTable.from_arrays("dc", "v(in)", "V", vdc, {"v(out)": 0.9 + 0.9 * np.tanh(8 * (vdc - 0.9) * (tau / 5e-9))},
                                 units={"v(out)": "V"})
    gain_db = 20 * math.log10(A0) - (3.0 if temp > 100 else 0.0)
    pm = 180.0 + math.degrees(-math.atan(_ugf(p1) / p1) - math.atan(_ugf(p1) / P2))
    scalars = {"gain_db": gain_db, "bw": p1 * (0.95 if version else 1.0), "pm": pm,
               "iq": 1.0e-3 * (1.25 if temp > 100 else 1.0), "tdelay": tau * math.log(2)}
    if label == "ff_m40":
        scalars["iq"] = None                                   # a failed measure
    ds = Dataset(label, None, [tran, ac, noise, dc], scalars)
    ds.info = {"status": "ok", "temperature": temp}
    return ds


def _ugf(p1, p2=P2, a0=A0):
    """Unity-gain frequency of the two-pole response (bisection on |H| = 1 in log f)."""
    lo, hi = math.log10(p1), 12.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if abs(ac_two_pole(10 ** mid, p1, p2, a0)) > 1:
            lo = mid
        else:
            hi = mid
    return 10 ** (0.5 * (lo + hi))


def temp_sweep(version=0):
    f = np.logspace(2, 9, 281)
    blocks = []
    for T in TEMPS:
        fp = fp_of_temp(T) * (0.9 if version else 1.0)
        blocks.append((f, {"v(out)": A0 / (1 + 1j * f / fp)}))
    ac = ResultTable.from_arrays("ac", "frequency", "Hz", None, None, units={"v(out)": "V"}, sweep_name="temp",
                                 sweep_values=TEMPS, blocks=blocks, names=["v(out)"])
    ds = Dataset("temp_sweep", None, [ac], {})
    ds.info = {"status": "ok"}
    return ds


def monte_carlo(seed=1, version=0, n=MC_N, npts=MC_PTS):
    rng = np.random.RandomState(seed)
    offs = rng.normal(0.0, MC_SIGMA_OFFSET, n)
    taus = 4e-9 * np.exp(rng.normal(0.0, 0.08, n)) * (1.1 if version else 1.0)
    t = np.linspace(0, 60e-9, npts)

    def block(k):
        return lambda: (t, {"v(out)": offs[k] + rc_step(t, taus[k], t0=10e-9), "v(in)": np.where(t > 10e-9, 1.0, 0.0)})

    tran = ResultTable.from_arrays("tran", "time", "s", None, None, units={"v(out)": "V", "v(in)": "V"},
                                   sweep_name="monte", sweep_values=list(range(1, n + 1)),
                                   blocks=[block(k) for k in range(n)], names=["v(out)", "v(in)"])
    ds = Dataset("mc_tt", None, [tran], {"offset": offs, "tdelay": taus * math.log(2)})
    ds.info = {"status": "ok", "monte": n}
    ds.mc_truth = {"offset": offs, "tau": taus}
    return ds


def adc_record():
    fs, N = ADC_FS, ADC_N
    t = np.arange(N) / fs
    f0 = ADC_K0 * fs / N
    a1, a2, a3 = ADC_A
    y = a1 * np.sin(TWO_PI * f0 * t) + a2 * np.sin(TWO_PI * 2 * f0 * t) + a3 * np.sin(TWO_PI * 3 * f0 * t)
    y = y + np.random.RandomState(3).normal(0, 2e-6, N)
    tr = ResultTable.from_arrays("tran", "time", "s", t, {"v(adc)": y}, units={"v(adc)": "V"})
    ds = Dataset("adc_test", None, [tr], {})
    ds.info = {"status": "ok"}
    return ds


def prbs7(nbits, seed=0x7F):
    s, out = seed & 0x7F, []
    for _ in range(nbits):
        b = ((s >> 6) ^ (s >> 5)) & 1
        s = ((s << 1) | b) & 0x7F
        out.append(b)
    return np.array(out)


def serdes():
    bits = prbs7(EYE_BITS)
    n = EYE_BITS * EYE_PTS_UI
    t = np.arange(n + 1) * (UI / EYE_PTS_UI)
    edges = np.arange(EYE_BITS + 1) * UI + EYE_SJ * np.sin(TWO_PI * np.arange(EYE_BITS + 1) / 37.0)
    lv = np.where(bits > 0, 1.0, -1.0)
    y = np.full(t.size, lv[0])
    rt = 0.3 * UI
    for k in range(1, EYE_BITS):
        if lv[k] != lv[k - 1]:
            u = np.clip((t - edges[k]) / rt + 0.5, 0.0, 1.0)
            y += (lv[k] - lv[k - 1]) * 0.5 * (1 - np.cos(math.pi * u))
    v = 0.6 + 0.4 * y
    tr = ResultTable.from_arrays("tran", "time", "s", t, {"v(rx)": v}, units={"v(rx)": "V"})
    ds = Dataset("serdes", None, [tr], {})
    ds.info = {"status": "ok"}
    return ds


def sparams():
    f = np.linspace(100e6, 10e9, 199)
    s11 = s11_rl(f)
    s21 = 0.9 * np.exp(-1j * TWO_PI * f * 80e-12) / (1 + 1j * f / 6e9)
    s22 = 0.2 * np.exp(-1j * TWO_PI * f * 30e-12)
    tab = ResultTable.from_arrays("sparam", "hertz", "Hz", f, {"s11": s11, "s21": s21, "s12": s21 * 0.05, "s22": s22})
    ds = Dataset("load_rl", None, [tab], {"z0": Z0})
    ds.info = {"status": "ok"}
    return ds


def hb_amp(pin_dbm, r=Z0):
    """Peak input amplitude of pin (dBm) into r."""
    return math.sqrt(2.0 * r * 1e-3 * 10 ** (pin_dbm / 10.0))


def hb_wave(t, pin_dbm):
    """Generating function of the HB demo: clip(A·cos(2π·F1·t), −VLO, +VHI)."""
    return np.clip(hb_amp(pin_dbm) * np.cos(TWO_PI * HB_F1 * np.asarray(t, dtype=np.float64)), -HB_VLO, HB_VHI)


def hb_harmonics(pin_dbm, nh=HB_NH, n=4096):
    """Complex peak amplitudes A_0 … A_nh of hb_wave (FFT of one period, exact to the sampling): A_0 = X0/N,
    A_k = 2·X_k/N, so hb_wave(t) = Re Σ A_k·exp(j2πk·F1·t) up to the truncated harmonics."""
    t = np.arange(n) / (n * HB_F1)
    X = np.fft.rfft(hb_wave(t, pin_dbm)) / n
    a = 2.0 * X[:nh + 1]
    a[0] = X[0]
    return a


def hb_table():
    f = HB_F1 * np.arange(HB_NH + 1)
    blocks = []
    for pin in HB_PIN:
        a = hb_harmonics(pin)
        vin = np.zeros(f.size, dtype=complex)
        vin[1] = hb_amp(pin)
        p = np.abs(a) ** 2 / (2 * Z0)
        p[0] = abs(a[0]) ** 2 / Z0
        blocks.append((f, {"v(out)": a, "v(in)": vin, "p(out)": p}))
    tab = ResultTable.from_arrays("hb", "hertz", "Hz", None, None, units={"v(out)": "V", "v(in)": "V", "p(out)": "W"},
                                  sweep_name="pin", sweep_values=list(HB_PIN), blocks=blocks,
                                  names=["v(out)", "v(in)", "p(out)"])
    ds = Dataset("pa_hb", None, [tab], {})
    ds.info = {"status": "ok"}
    return ds


def pn_of(f, l1m=PN_L1M, fc=PN_FC):
    """L(f) in dBc/Hz: −20 dB/decade through l1m at 1 MHz, with a flicker corner fc (−30 dB/decade below)."""
    f = np.asarray(f, dtype=np.float64)
    return l1m - 20.0 * np.log10(f / 1e6) + 10.0 * np.log10(1.0 + fc / f)


def phase_noise():
    f = np.logspace(3, 8, 101)
    tab = ResultTable.from_arrays("pn", "hertz", "Hz", f, {"phnoise": pn_of(f)}, units={"phnoise": "dBc/Hz"})
    ds = Dataset("vco_pn", None, [tab], {"carrier": PN_F0})
    ds.info = {"status": "ok"}
    return ds


def lna_noise(vg, f, z0=Z0):
    """Closed-form two-port noise data of an LNA-like device at bias vg (V) and frequency f (Hz), as .LIN
    noisecalc=1 writes them (power ratios, not dB):
        NFmin [dB] = 0.45 + 6·(vg − LNA_VG_OPT)² + 0.15·(f/LNA_F0 − 1),     nfmin = 10^(NFmin/10)
        Γopt = (0.55 − 0.4·(vg − LNA_VG_OPT))·exp(j·(35° + 20°·(f/LNA_F0 − 1)))
        Rn = 8 Ω + 60 Ω·(vg − LNA_VG_OPT)²,  rn = Rn/z0
        nf = Fmin + 4·rn·|Γopt|²/|1 + Γopt|²     (source at the port-1 reference, Γs = 0)
        G_AS [dB] = 17 − 20·(vg − 0.75)² − 6·log10(f/LNA_F0),  s21(db) = G_AS [dB] − 1, s11(db) = −6 − 4·vg,
        k_stability_factor = 1.2 + vg.
    Returns a dict of arrays (broadcast over vg and f)."""
    vg = np.asarray(vg, dtype=np.float64)
    f = np.asarray(f, dtype=np.float64)
    d = vg - LNA_VG_OPT
    nfmin_db = 0.45 + 6.0 * d ** 2 + 0.15 * (f / LNA_F0 - 1.0)
    fmin = 10.0 ** (nfmin_db / 10.0)
    gopt = (0.55 - 0.4 * d) * np.exp(1j * np.radians(35.0 + 20.0 * (f / LNA_F0 - 1.0)))
    rn_ohm = 8.0 + 60.0 * d ** 2
    nf = fmin + 4.0 * (rn_ohm / z0) * np.abs(gopt) ** 2 / np.abs(1.0 + gopt) ** 2
    gas_db = 17.0 - 20.0 * (vg - 0.75) ** 2 - 6.0 * np.log10(f / LNA_F0)
    return {"nfmin": fmin, "nf": nf, "rn": rn_ohm + 0 * f, "gamma_opt": gopt + 0 * vg, "g_as": 10.0 ** (gas_db / 10.0),
            "s21(db)": gas_db - 1.0, "s11(db)": -6.0 - 4.0 * vg + 0 * f, "k_stability_factor": 1.2 + vg + 0 * f}


def _lna_table(label, vgs, freqs):
    freqs = np.asarray(freqs, dtype=np.float64)
    names = ["nfmin", "nf", "rn", "gamma_opt", "g_as", "s21(db)", "s11(db)", "k_stability_factor"]
    blocks = []
    for v in vgs:
        cols = lna_noise(v, freqs)
        blocks.append((freqs, dict((n, np.broadcast_to(cols[n], freqs.shape).copy()) for n in names)))
    tab = ResultTable.from_arrays("ac", "hertz", "Hz", None, None, sweep_name="vg", sweep_values=list(vgs),
                                  blocks=blocks, names=names)
    tab.sweep_unit = "V"          # vg is the gate-bias source; in a run directory collect reads this from the deck
    ds = Dataset(label, None, [tab], {"z0": Z0})
    ds.info = {"status": "ok"}
    return ds


def lna_bias():
    """.AC POI 1 2.4G SWEEP vg 0.3 0.9 0.02 with .LIN noisecalc=1: one frequency point per member."""
    return _lna_table("lna_bias", LNA_VG, [LNA_F0])


def lna_freq():
    """.AC over 1 … 4 GHz (7 points) SWEEP vg over six values: several frequency points per member."""
    return _lna_table("lna_freq", LNA_VG_COARSE, LNA_F)


def demo_datasets(version=0, mc=True):
    """The full demo set; version=1 is the 're-simulated' one (changed values, one signal gone, one new)."""
    out = [_corner(lb, T, tau, p1, version) for lb, T, tau, p1 in CORNERS]
    out.append(temp_sweep(version))
    if mc:
        out.append(monte_carlo(version=version))
    out += [adc_record(), serdes(), sparams(), hb_table(), phase_noise(), lna_bias(), lna_freq()]
    return out


def big_dataset(n_traces=8, n_points=1000000):
    """Performance data: n_traces signals of n_points samples each (non-uniform time steps)."""
    t = np.cumsum(np.full(n_points, 1e-12) * (1.0 + 0.5 * np.sin(np.arange(n_points) * 1e-3)))
    cols = {}
    for k in range(n_traces):
        cols["v(n%d)" % k] = np.sin(TWO_PI * (5 + k) * t / t[-1] * 40) + 0.1 * k
    tr = ResultTable.from_arrays("tran", "time", "s", t, cols, units=dict((k, "V") for k in cols))
    return Dataset("big", None, [tr], {})


def many_signals(n=2000):
    """A run with n hierarchical signals (browser filter responsiveness)."""
    t = np.linspace(0, 1e-9, 11)
    cols = {}
    for k in range(n):
        cols["v(x%d.x%d.n%d)" % (k % 7, k % 13, k)] = t * k
    return Dataset("many", None, [ResultTable.from_arrays("tran", "time", "s", t, cols)], {})
