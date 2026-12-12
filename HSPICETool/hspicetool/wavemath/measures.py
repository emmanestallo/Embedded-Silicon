"""
measures.py -- scalar measures of time-domain waveforms and of AC responses.

Every measure returns a float (a Measure carrying its unit). An event that is not in the data (no
crossing, no unity-gain frequency) gives NaN; a wrong argument raises WaveError. Complex input is
measured on its magnitude unless stated otherwise. Crossings: a sample with y >= level is high
(a comparator), linear interpolation between samples, x taken in increasing order.

AC measures take the complex response (or its magnitude; a real waveform with unit 'dB' is read as
dB) against frequency in Hz; crossings and values are interpolated linearly in dB (or degrees)
against log f.
"""
import math

import numpy as np

from ..results.dataset import WaveError
from . import core
from .core import wave_arg, num_arg, dir_arg, ascending, measure
from .basic import level_crossings, duty_points
from .registry import register

_NAN = float("nan")


def _real(w, fname, allow_xy=False):
    """(x, real y) in ascending x (X-Y: sample order); complex -> magnitude."""
    wave_arg(w, fname, allow_xy=allow_xy)
    x, y = (w.x, w.y) if w.xy else ascending(w, fname)
    return x, (np.abs(y) if np.iscomplexobj(y) else y)


def _argext(y, sign):
    ok = np.isfinite(y)
    if not np.any(ok):
        return -1
    v = np.where(ok, y * sign, -np.inf)
    return int(np.argmax(v))


# ============================================================================ Time-domain measure


@register("ymax", "Time-domain measure", "ymax(w)", "Largest value (NaN samples skipped).")
def m_ymax(w):
    x, y = _real(w, "ymax", allow_xy=True)
    k = _argext(y, 1.0)
    return measure(_NAN if k < 0 else y[k], w.unit)


@register("ymin", "Time-domain measure", "ymin(w)", "Smallest value (NaN samples skipped).")
def m_ymin(w):
    x, y = _real(w, "ymin", allow_xy=True)
    k = _argext(y, -1.0)
    return measure(_NAN if k < 0 else y[k], w.unit)


@register("xmax", "Time-domain measure", "xmax(w)", "x of the largest value (the first one on ties).")
def m_xmax(w):
    x, y = _real(w, "xmax", allow_xy=True)
    k = _argext(y, 1.0)
    return measure(_NAN if k < 0 else x[k], w.xunit)


@register("xmin", "Time-domain measure", "xmin(w)", "x of the smallest value (the first one on ties).")
def m_xmin(w):
    x, y = _real(w, "xmin", allow_xy=True)
    k = _argext(y, -1.0)
    return measure(_NAN if k < 0 else x[k], w.xunit)


@register("pp", "Time-domain measure", "pp(w)", "Peak-to-peak: ymax − ymin.")
def m_pp(w):
    return measure(m_ymax(w) - m_ymin(w), w.unit)


def _segments(x, y):
    d = np.diff(x)
    a, b = y[:-1], y[1:]
    ok = np.isfinite(a) & np.isfinite(b) & (d > 0)
    return d[ok], a[ok], b[ok]


def _mean(x, y):
    if y.size == 1:
        return float(y[0])
    d, a, b = _segments(x, y)
    L = d.sum()
    return float(np.sum(d * (a + b)) * 0.5 / L) if L > 0 else _NAN


def _ms(x, y):
    """(1/Δx)∫y² dx, exact for piecewise-linear y."""
    d, a, b = _segments(x, y)
    L = d.sum()
    return float(np.sum(d * (a * a + a * b + b * b)) / 3.0 / L) if L > 0 else _NAN


@register("average", "Time-domain measure", "average(w)",
          "x-weighted mean (1/Δx)∫w dx by the trapezoid rule (correct for non-uniform steps). One point: its value.",
          aliases=("avg",))
def m_average(w):
    x, y = _real(w, "average")
    return measure(_mean(x, y), w.unit)


@register("rms", "Time-domain measure", "rms(w)",
          "x-weighted RMS sqrt((1/Δx)∫w² dx), ∫w² exact on each linear segment. One point: its magnitude.")
def m_rms(w):
    x, y = _real(w, "rms")
    if y.size == 1:
        return measure(abs(float(y[0])), w.unit)
    ms = _ms(x, y)
    return measure(math.sqrt(max(ms, 0.0)) if not math.isnan(ms) else _NAN, w.unit)


@register("stddev", "Time-domain measure", "stddev(w)", "x-weighted standard deviation: the RMS of w − average(w).")
def m_stddev(w):
    x, y = _real(w, "stddev")
    if y.size == 1:
        return measure(0.0, w.unit)
    m = _mean(x, y)
    ms = _ms(x, y - m)
    return measure(math.sqrt(max(ms, 0.0)) if not math.isnan(ms) else _NAN, w.unit)


@register("initial", "Time-domain measure", "initial(w)", "Value at the first x (magnitude for complex).")
def m_initial(w):
    x, y = _real(w, "initial")
    return measure(y[0], w.unit)


@register("final", "Time-domain measure", "final(w)", "Value at the last x (magnitude for complex).")
def m_final(w):
    x, y = _real(w, "final")
    return measure(y[-1], w.unit)


@register("value", "Time-domain measure", "value(w, x)",
          "Value at x by linear interpolation (magnitude for complex; take real/imag/ph first for parts); NaN outside.")
def m_value(w, x):
    xs, y = ascending(wave_arg(w, "value", allow_xy=False), "value")
    xv = num_arg(x, "value", "x")
    if not xs[0] <= xv <= xs[-1]:
        return measure(_NAN, w.unit)
    v = core.interp(xs, y, xv)
    return measure(abs(v) if np.iscomplexobj(v) else v, w.unit)


@register("cross", "Time-domain measure", 'cross(w, level, n=1, dir="either")',
          "x of the n-th crossing of level (n < 0 counts from the end), linear interpolation; dir rise, fall or either.")
def m_cross(w, level, n=1, dir="either"):
    d = dir_arg(dir, "cross")
    lv = num_arg(level, "cross", "level")
    k = num_arg(n, "cross", "n", integer=True)
    if k == 0:
        raise WaveError("cross: n must be 1, 2, … or -1, -2, … (from the end), not 0")
    xc, _, _ = level_crossings(w, "cross", d, lv)
    i = k - 1 if k > 0 else xc.size + k
    return measure(xc[i] if 0 <= i < xc.size else _NAN, w.xunit)


def _step(w, fname):
    x, y = _real(w, fname)
    if y.size < 2:
        raise WaveError("%s: needs at least two points" % fname)
    return x, y, float(y[0]), float(y[-1])


def _pct_levels(fname, lo, hi):
    a = num_arg(lo, fname, "lo")
    b = num_arg(hi, fname, "hi")
    if not 0 <= a < b <= 100:
        raise WaveError("%s: need 0 <= lo < hi <= 100 (percent of the step), got lo=%g, hi=%g" % (fname, a, b))
    return a, b


def _edge(x, y, l_first, l_second, direction):
    """Δx from the last crossing of l_first before the first crossing of l_second (both in direction)."""
    c2, _ = core.crossings(x, y, l_second, direction)
    if c2.size == 0:
        return _NAN
    c1, _ = core.crossings(x, y, l_first, direction)
    c1 = c1[c1 <= c2[0]]
    if c1.size == 0:
        return _NAN
    return float(c2[0] - c1[-1])


@register("risetime", "Time-domain measure", "risetime(w, lo=10, hi=90)",
          "Time from lo % to hi % of the step initial → final (first rising edge through hi %, from the last lo % "
          "crossing before it). The waveform must rise (final > initial).")
def m_risetime(w, lo=10, hi=90):
    a, b = _pct_levels("risetime", lo, hi)
    x, y, y0, yf = _step(w, "risetime")
    if not yf > y0:
        raise WaveError("risetime: %s does not rise (final %g <= initial %g); use falltime" % (w.name or "w", yf, y0))
    return measure(_edge(x, y, y0 + a / 100.0 * (yf - y0), y0 + b / 100.0 * (yf - y0), "rise"), w.xunit)


@register("falltime", "Time-domain measure", "falltime(w, hi=90, lo=10)",
          "Time from hi % to lo % of the step final → initial (levels as % of the swing above the final value). "
          "The waveform must fall (final < initial).")
def m_falltime(w, hi=90, lo=10):
    a, b = _pct_levels("falltime", lo, hi)
    x, y, y0, yf = _step(w, "falltime")
    if not yf < y0:
        raise WaveError("falltime: %s does not fall (final %g >= initial %g); use risetime" % (w.name or "w", yf, y0))
    return measure(_edge(x, y, yf + b / 100.0 * (y0 - yf), yf + a / 100.0 * (y0 - yf), "fall"), w.xunit)


@register("slewrate", "Time-domain measure", "slewrate(w, lo=10, hi=90)",
          "Slope between the lo % and hi % levels of the step: positive for a rising, negative for a falling waveform.")
def m_slewrate(w, lo=10, hi=90):
    a, b = _pct_levels("slewrate", lo, hi)
    x, y, y0, yf = _step(w, "slewrate")
    if yf == y0:
        raise WaveError("slewrate: %s has no step (final = initial)" % (w.name or "w"))
    dv = (b - a) / 100.0 * (yf - y0)
    t = m_risetime(w, a, b) if yf > y0 else m_falltime(w, b, a)
    u = (w.unit + "/" + w.xunit) if (w.unit and w.xunit) else ""
    return measure(dv / t if t > 0 else _NAN, u)


@register("delay", "Time-domain measure",
          'delay(w1, w2, level1=mid, level2=mid, dir1="either", dir2="either", n1=1, n2=1)',
          "cross(w2, level2, n2, dir2) − cross(w1, level1, n1, dir1); levels default to (max+min)/2 of each waveform.")
def m_delay(w1, w2, level1=None, level2=None, dir1="either", dir2="either", n1=1, n2=1):
    out = []
    for w, lv, d, n, tag in ((w1, level1, dir1, n1, "1"), (w2, level2, dir2, n2, "2")):
        wave_arg(w, "delay", "w" + tag, allow_xy=False)
        if lv is None:
            lv = core.mid_level(_real(w, "delay")[1])
        out.append(m_cross(w, num_arg(lv, "delay", "level" + tag), n, d))
    return measure(out[1] - out[0], w1.xunit)


@register("overshoot", "Time-domain measure", "overshoot(w)",
          "Peak beyond the final value in % of the step initial → final.")
def m_overshoot(w):
    x, y, y0, yf = _step(w, "overshoot")
    if yf == y0:
        return measure(_NAN, "%")
    f = y[np.isfinite(y)]
    peak = f.max() if yf > y0 else f.min()
    return measure(100.0 * (peak - yf) / (yf - y0), "%")


@register("undershoot", "Time-domain measure", "undershoot(w)",
          "Largest excursion back below the final value after the waveform first reaches it (above it for a falling "
          "step), in % of the step initial → final; 0 if it never reaches the final value.")
def m_undershoot(w):
    x, y, y0, yf = _step(w, "undershoot")
    if yf == y0:
        return measure(_NAN, "%")
    s = 1.0 if yf > y0 else -1.0
    reached = np.nonzero(s * (y - yf) >= 0)[0]
    if reached.size == 0:
        return measure(0.0, "%")
    tail = s * (y[reached[0]:] - yf)
    tail = tail[np.isfinite(tail)]
    return measure(max(0.0, -100.0 * float(tail.min()) / abs(yf - y0)), "%")


@register("settling", "Time-domain measure", "settling(w, tol=1)",
          "Time from the first sample after which w stays within ±tol % of the step around the final value "
          "(the band edge is interpolated).")
def m_settling(w, tol=1):
    x, y, y0, yf = _step(w, "settling")
    t = num_arg(tol, "settling", "tol")
    if not t > 0:
        raise WaveError("settling: tol must be a positive percentage")
    band = abs(yf - y0) * t / 100.0
    e = y - yf
    out = np.nonzero(~(np.abs(e) <= band))[0]
    if out.size == 0:
        return measure(0.0, w.xunit)
    i = int(out[-1])
    if i >= y.size - 1:
        return measure(_NAN, w.xunit)
    edge = band if e[i] > 0 else -band
    frac = (e[i] - edge) / (e[i] - e[i + 1]) if e[i] != e[i + 1] else 1.0
    frac = min(max(frac, 0.0), 1.0)
    return measure(x[i] + frac * (x[i + 1] - x[i]) - x[0], w.xunit)


@register("frequency", "Time-domain measure", 'frequency(w, dir="rise", level=mid)',
          "Average frequency (N − 1)/(t_N − t_1) over the N crossings (as ICDesigner); NaN with fewer than two.")
def m_frequency(w, dir="rise", level=None):
    d = dir_arg(dir, "frequency", allow_either=False)
    xc, _, _ = level_crossings(w, "frequency", d, level)
    u = "Hz" if w.xunit == "s" else ""
    return measure((xc.size - 1) / (xc[-1] - xc[0]) if xc.size > 1 else _NAN, u)


@register("periodjitter", "Time-domain measure", 'periodjitter(w, dir="rise", level=mid)',
          "Standard deviation (population, ddof = 0) of the cycle periods, in x units; NaN with fewer than two periods.")
def m_periodjitter(w, dir="rise", level=None):
    d = dir_arg(dir, "periodjitter", allow_either=False)
    xc, _, _ = level_crossings(w, "periodjitter", d, level)
    return measure(float(np.std(np.diff(xc))) if xc.size > 2 else _NAN, w.xunit)


@register("dutycycle", "Time-domain measure", "dutycycle(w, level=mid)", "Mean of the per-cycle duty cycle, in %.")
def m_dutycycle(w, level=None):
    try:
        _, d = duty_points(w, "dutycycle", level)
    except WaveError as e:
        if "fewer than two" in str(e):
            return measure(_NAN, "%")
        raise
    d = d[np.isfinite(d)]
    return measure(float(d.mean()) if d.size else _NAN, "%")


# ============================================================================ AC measure


def _ac(w, fname, need_complex=False):
    """(f ascending, y, dB) of a frequency response."""
    wave_arg(w, fname, allow_xy=False)
    if w.xname.lower() == "time" or (w.xunit and w.xunit.lower() != "hz"):
        raise WaveError("%s: needs a frequency response (x in Hz); %s is a function of %s"
                        % (fname, w.name or "the waveform", w.xname or w.xunit))
    f, y = ascending(w, fname)
    if need_complex and not np.iscomplexobj(y):
        raise WaveError("%s: needs the complex AC response, not its magnitude or dB (got %s)" % (fname, w.name or "a real waveform"))
    if not np.iscomplexobj(y) and w.unit == "dB":
        db = y
    else:
        db = 20.0 * np.log10(np.maximum(np.abs(y), 1e-300))
    return f, y, db


def _first_cross(f, v, level, direction):
    c, _ = core.crossings(f, v, level, direction, logx=True)
    return float(c[0]) if c.size else _NAN


def referred_phase(f, y, db):
    """Unwrapped phase in degrees, shifted by a multiple of 180° so that an inverting gain reads like a
    non-inverting one.

    Integrators at the origin are counted from the low-frequency magnitude slope n = round(−slope/20 dB/dec)
    (first two points); the residual phase φ(f0) + 90°·n is rounded to a multiple of 180° and removed. So
    A0/(1+s/p) and −A0/(1+s/p) both start near 0°, and a type-2 PLL loop gain K(1+s/z)/s² keeps its −180°.
    """
    phi = np.degrees(np.unwrap(np.angle(y)))
    n_int = 0
    if f.size >= 2 and f[0] > 0 and f[1] > f[0] and np.all(np.isfinite(db[:2])):
        slope = (db[1] - db[0]) / math.log10(f[1] / f[0])
        n_int = int(min(4, max(-4, math.floor(-slope / 20.0 + 0.5))))
    r = phi[0] + 90.0 * n_int
    k = math.floor(r / 180.0 + 0.5)
    return phi - 180.0 * k


@register("dcgain", "AC measure", "dcgain(w)",
          "Magnitude |w| at the lowest frequency (linear); equals the gain when the AC source magnitude is 1. A node "
          "voltage gives a unitless ratio (the AC source magnitude is the reference), a current keeps its unit.")
def m_dcgain(w):
    f, y, db = _ac(w, "dcgain")
    # an AC node voltage is a response to the designer's source magnitude: the result is a ratio, not volts
    return measure(10.0 ** (db[0] / 20.0), "" if w.unit in ("dB", "V") else w.unit)


@register("bw", "AC measure", "bw(w, db=3)",
          "First frequency where |w| falls db below its low-frequency value (interpolated in dB vs log f).")
def m_bw(w, db=3):
    f, y, d = _ac(w, "bw")
    drop = num_arg(db, "bw", "db")
    return measure(_first_cross(f, d, d[0] - drop, "fall"), "Hz")


@register("ugf", "AC measure", "ugf(w)", "Unity-gain frequency: first fall of |w| through 0 dB (interpolated in dB vs log f).")
def m_ugf(w):
    f, y, d = _ac(w, "ugf")
    return measure(_first_cross(f, d, 0.0, "fall"), "Hz")


@register("pm", "AC measure", "pm(w)",
          "Phase margin in degrees: 180 + phase at the unity-gain frequency. The phase is referred to the sign of the "
          "low-frequency gain after removing integrators (counted from the low-frequency slope), so an inverting loop "
          "gain gives the same margin as the non-inverting one and K(1+s/z)/s² keeps its −180°.")
def m_pm(w):
    f, y, d = _ac(w, "pm", need_complex=True)
    fu = _first_cross(f, d, 0.0, "fall")
    if math.isnan(fu):
        return measure(_NAN, "°")
    ph = referred_phase(f, y, d)
    return measure(180.0 + core.interp_logx(f, ph, fu), "°")


@register("gainmargin", "AC measure", "gainmargin(w)",
          "Gain margin in dB: −20·log10|w| at the first fall of the referred phase (see pm) through −180°.",
          aliases=("gm",))
def m_gainmargin(w):
    f, y, d = _ac(w, "gainmargin", need_complex=True)
    ph = referred_phase(f, y, d)
    fc = _first_cross(f, ph, -180.0, "fall")
    if math.isnan(fc):
        return measure(_NAN, "dB")
    return measure(-core.interp_logx(f, d, fc), "dB")


@register("gbw", "AC measure", "gbw(w)", "Gain-bandwidth product dcgain(w)·bw(w) in Hz.")
def m_gbw(w):
    return measure(m_dcgain(w) * m_bw(w), "Hz")


@register("peaking", "AC measure", "peaking(w)", "Largest |w| in dB minus the low-frequency |w| in dB (>= 0).")
def m_peaking(w):
    f, y, d = _ac(w, "peaking")
    k = _argext(d, 1.0)
    return measure(max(0.0, float(d[k] - d[0])) if k >= 0 else _NAN, "dB")


@register("fpeak", "AC measure", "fpeak(w)", "Frequency of the largest |w| (the sample, not interpolated).")
def m_fpeak(w):
    f, y, d = _ac(w, "fpeak")
    k = _argext(d, 1.0)
    return measure(f[k] if k >= 0 else _NAN, "Hz")
