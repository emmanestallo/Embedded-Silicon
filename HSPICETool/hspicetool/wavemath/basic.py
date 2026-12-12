"""
basic.py -- element-wise math, complex/AC transforms, waveform transforms and yvsy.

Conventions: complex input to ln/log10 uses |w|; ph is in degrees and unwrapped along x;
gd = -dφ/dω with ω = 2π·f (x in Hz). Per-cycle functions (freq, period, duty, tie) use the
crossings of a level (default (max + min)/2) as a comparator would see them (y >= level is high),
with linear interpolation between samples, one point per cycle placed at the middle of the cycle.
"""
import math

import numpy as np

from ..results.dataset import WaveError, Waveform
from . import core
from .core import wave_arg, num_arg, dir_arg, magnitude, derived, ascending
from .registry import register

# ============================================================================ Math


def _elementwise(fname, v, fn, unit_keep=False, complex_mag=False):
    if isinstance(v, str):
        raise WaveError('%s: argument is the string "%s"; expected a number or a waveform' % (fname, v))
    if core.is_wave(v):
        y = np.abs(v.y) if (complex_mag and v.is_complex) else v.y
        return derived(v, fn(y), unit=v.unit if unit_keep else "")
    if not core.is_number(v):
        raise WaveError("%s: expected a number or a waveform" % fname)
    a = np.complex128(v) if isinstance(v, complex) else np.float64(v)
    if complex_mag and isinstance(v, complex):
        a = np.float64(abs(v))
    return core.to_python(fn(a))


@register("abs", "Math", "abs(w)", "Absolute value; |w| for complex input. Keeps the unit.")
def f_abs(w):
    return _elementwise("abs", w, np.abs, unit_keep=True)


@register("sqrt", "Math", "sqrt(w)", "Square root (NaN for negative real input, principal root for complex).")
def f_sqrt(w):
    return _elementwise("sqrt", w, np.sqrt)


@register("exp", "Math", "exp(w)", "e to the power w (complex allowed).")
def f_exp(w):
    return _elementwise("exp", w, np.exp)


@register("ln", "Math", "ln(w)", "Natural logarithm; complex input uses |w|.")
def f_ln(w):
    return _elementwise("ln", w, np.log, complex_mag=True)


@register("log10", "Math", "log10(w)", "Base-10 logarithm; complex input uses |w|.")
def f_log10(w):
    return _elementwise("log10", w, np.log10, complex_mag=True)


@register("sin", "Math", "sin(w)", "Sine (radians).")
def f_sin(w):
    return _elementwise("sin", w, np.sin)


@register("cos", "Math", "cos(w)", "Cosine (radians).")
def f_cos(w):
    return _elementwise("cos", w, np.cos)


@register("tan", "Math", "tan(w)", "Tangent (radians).")
def f_tan(w):
    return _elementwise("tan", w, np.tan)


@register("atan", "Math", "atan(w)", "Arc tangent (radians).")
def f_atan(w):
    return _elementwise("atan", w, np.arctan)


def _minmax(fname, a, b, fn):
    for v, n in ((a, "a"), (b, "b")):
        if isinstance(v, str) or not (core.is_wave(v) or core.is_number(v)):
            raise WaveError("%s(a, b): argument %s must be a number or a waveform" % (fname, n))
        if (core.is_wave(v) and v.is_complex) or isinstance(v, complex):
            raise WaveError("%s(a, b): argument %s is complex; take mag() or real() first" % (fname, n))
    if core.is_wave(a) and core.is_wave(b):
        x, ya, yb, t = core.align(a, b, fname)
        return Waveform(x, fn(ya, yb), unit=a.unit if a.unit == b.unit else "", xname=t.xname, xunit=t.xunit,
                        xy=t.xy, p=t.p, pname=t.pname)
    if core.is_wave(a) or core.is_wave(b):
        w, s = (a, b) if core.is_wave(a) else (b, a)
        return derived(w, fn(w.y, float(s)), unit=w.unit)
    return float(fn(float(a), float(b)))


@register("min", "Math", "min(a, b)", "Element-wise minimum of two waveforms or numbers (ymin(w) is the smallest value of w).")
def f_min(a, b):
    return _minmax("min", a, b, np.minimum)


@register("max", "Math", "max(a, b)", "Element-wise maximum of two waveforms or numbers (ymax(w) is the largest value of w).")
def f_max(a, b):
    return _minmax("max", a, b, np.maximum)


@register("pow", "Math", "pow(a, b)", "a to the power b, the same as a^b.")
def f_pow(a, b):
    return core.binop("^", a, b, what="pow")


# ============================================================================ Complex / AC


def _phase_rad(w, fname):
    if core.is_wave(w):
        return np.unwrap(np.angle(w.y)) if w.y.size else w.y.real
    raise WaveError("%s: argument must be a waveform" % fname)


@register("mag", "Complex / AC", "mag(w)", "Magnitude |w|. Keeps the unit.")
def f_mag(w):
    return _elementwise("mag", w, np.abs, unit_keep=True)


def _db(y, k):
    return k * np.log10(np.maximum(np.abs(y), 1e-300))


@register("db20", "Complex / AC", "db20(w)", "20·log10|w| in dB (voltage/current ratio).", aliases=("db",))
def f_db20(w):
    if core.is_wave(w):
        return derived(w, _db(w.y, 20.0), unit="dB")
    return _elementwise("db20", w, lambda y: _db(y, 20.0))


@register("db10", "Complex / AC", "db10(w)", "10·log10|w| in dB (power ratio). Apply it only to a .LIN output "
          "stored as a ratio: plain nfmin, nf, g_as ... (the form of the 2008 guide) or g_as(mag; db10(nfmin) is "
          "then NFmin in dB. The .ac# file of HSPICE 2020 or newer holds nfmin(db and nf(db already in dB (a plain "
          "nfmin then finds nfmin(db): use them as they are, without db10.")
def f_db10(w):
    if core.is_wave(w):
        return derived(w, _db(w.y, 10.0), unit="dB")
    return _elementwise("db10", w, lambda y: _db(y, 10.0))


@register("ph", "Complex / AC", "ph(w)", "Phase in degrees, unwrapped along x.", aliases=("phase",))
def f_ph(w):
    if core.is_number(w):
        return math.degrees(np.angle(w))
    wave_arg(w, "ph")
    return derived(w, np.degrees(_phase_rad(w, "ph")), unit="°")


@register("phrad", "Complex / AC", "phrad(w)", "Phase in radians, unwrapped along x.")
def f_phrad(w):
    if core.is_number(w):
        return float(np.angle(w))
    wave_arg(w, "phrad")
    return derived(w, _phase_rad(w, "phrad"), unit="rad")


@register("real", "Complex / AC", "real(w)", "Real part. Keeps the unit.", aliases=("re",))
def f_real(w):
    if core.is_number(w):
        return float(np.real(w))
    wave_arg(w, "real")
    return derived(w, w.y.real.copy(), unit=w.unit)


@register("imag", "Complex / AC", "imag(w)", "Imaginary part (zero for real input). Keeps the unit.", aliases=("im",))
def f_imag(w):
    if core.is_number(w):
        return float(np.imag(w))
    wave_arg(w, "imag")
    return derived(w, w.y.imag.copy() if w.is_complex else np.zeros(w.y.size), unit=w.unit)


@register("conj", "Complex / AC", "conj(w)", "Complex conjugate. Keeps the unit.")
def f_conj(w):
    if core.is_number(w):
        return core.to_python(np.conj(w))
    wave_arg(w, "conj")
    return derived(w, np.conj(w.y), unit=w.unit)


@register("unwrap", "Complex / AC", "unwrap(w, period=360)",
          "Removes jumps larger than period/2 from a phase waveform (period 360 for degrees, 2*pi for radians; "
          "default 2*pi if the unit is rad, else 360). Complex input: the unwrapped phase in degrees, as ph(w).")
def f_unwrap(w, period=None):
    wave_arg(w, "unwrap")
    if w.is_complex:
        return f_ph(w)
    per = num_arg(period, "unwrap", "period", allow_none=True)
    if per is None:
        per = 2.0 * math.pi if w.unit == "rad" else 360.0
    if not per > 0:
        raise WaveError("unwrap: period must be positive")
    y = w.y
    if y.size < 2:
        return derived(w, y.copy(), unit=w.unit)
    d = np.diff(y)
    jumps = np.round(d / per)
    jumps[~np.isfinite(jumps)] = 0.0
    out = y - np.concatenate(([0.0], np.cumsum(jumps))) * per
    return derived(w, out, unit=w.unit)


def deriv_xy(x, y):
    """dy/dx on a monotonic grid: second-order np.gradient; chord differences where x repeats."""
    if y.size < 2:
        raise WaveError("deriv: needs at least two points")
    dx = np.diff(x)
    if np.all(dx != 0):
        return np.gradient(y, x, edge_order=2 if y.size >= 3 else 1)
    lo = np.maximum(np.arange(y.size) - 1, 0)
    hi = np.minimum(np.arange(y.size) + 1, y.size - 1)
    den = x[hi] - x[lo]
    with np.errstate(all="ignore"):
        return np.where(den != 0, (y[hi] - y[lo]) / np.where(den != 0, den, 1.0), np.nan)


@register("gd", "Complex / AC", "gd(w)",
          "Group delay -dφ/dω in seconds, φ the unwrapped phase in radians and ω = 2π·f (x in Hz).")
def f_gd(w):
    wave_arg(w, "gd", allow_xy=False)
    if not w.is_complex:
        raise WaveError("gd: needs the complex AC response (got a real waveform %s)" % (w.name or ""))
    x, y = ascending(w, "gd")
    phi = np.unwrap(np.angle(y))
    g = -deriv_xy(core.TWO_PI * x, phi)
    return Waveform(x, g, unit="s", xname=w.xname, xunit=w.xunit)


# ============================================================================ Waveform


def _units_ratio(u, xu, sep):
    return (u + sep + xu) if (u and xu) else ""


@register("deriv", "Waveform", "deriv(w)", "Derivative dw/dx (second-order differences on non-uniform x).")
def f_deriv(w):
    wave_arg(w, "deriv", allow_xy=False)
    ascending(w, "deriv")                                 # checks monotonic x
    return derived(w, deriv_xy(w.x, w.y), unit=_units_ratio(w.unit, w.xunit, "/"))


@register("integ", "Waveform", "integ(w)", "Running integral ∫w dx from the first point (trapezoid rule).")
def f_integ(w):
    wave_arg(w, "integ", allow_xy=False)
    ascending(w, "integ")
    return derived(w, core.cumtrapz(w.y, w.x), unit=_units_ratio(w.unit, w.xunit, "·"))


def clip_xy(x, y, x1, x2):
    """Samples of y(x) (x ascending) in [x1, x2] with interpolated end points. None if no overlap."""
    a, b = max(x1, x[0]), min(x2, x[-1])
    if not a <= b:
        return None
    i0 = int(np.searchsorted(x, a, side="right"))
    i1 = int(np.searchsorted(x, b, side="left"))
    xs = [np.array([a]), x[i0:i1]]
    ys = [np.atleast_1d(core.interp(x, y, a)), y[i0:i1]]
    if b > a:
        xs.append(np.array([b]))
        ys.append(np.atleast_1d(core.interp(x, y, b)))
    return np.concatenate(xs), np.concatenate(ys)


@register("clip", "Waveform", "clip(w, x1, x2)", "The part of w between x1 and x2, with interpolated end points.")
def f_clip(w, x1, x2=None):
    x, y = ascending(w, "clip")
    a = num_arg(x1, "clip", "x1")
    b = num_arg(x2, "clip", "x2", allow_none=True)
    b = x[-1] if b is None else b
    if a > b:
        raise WaveError("clip: x1 (%g) is above x2 (%g)" % (a, b))
    r = clip_xy(x, y, a, b)
    if r is None:
        raise WaveError("clip: the window %g … %g lies outside the data (%g … %g)" % (a, b, x[0], x[-1]))
    return Waveform(r[0], r[1], unit=w.unit, xname=w.xname, xunit=w.xunit)


@register("shift", "Waveform", "shift(w, dx)", "w moved along x by dx: the result at x + dx is w at x.")
def f_shift(w, dx):
    wave_arg(w, "shift")
    d = num_arg(dx, "shift", "dx")
    return Waveform(w.x + d, w.y, unit=w.unit, xname=w.xname, xunit=w.xunit, xy=w.xy, p=w.p, pname=w.pname)


@register("xscale", "Waveform", "xscale(w, k)", "x multiplied by k (the x unit is cleared unless k = 1).")
def f_xscale(w, k):
    wave_arg(w, "xscale")
    kk = num_arg(k, "xscale", "k")
    return Waveform(w.x * kk, w.y, unit=w.unit, xname=w.xname, xunit=w.xunit if kk == 1 else "",
                    xy=w.xy, p=w.p, pname=w.pname)


@register("resample", "Waveform", "resample(w, n)", "n uniformly spaced points over the x range (linear interpolation).")
def f_resample(w, n):
    x, y = ascending(w, "resample")
    m = num_arg(n, "resample", "n", integer=True, minimum=2)
    if m > core.MAX_POINTS:
        raise WaveError("resample: n = %d is above the limit %d" % (m, core.MAX_POINTS))
    xs = np.linspace(x[0], x[-1], m)
    return Waveform(xs, core.interp(x, y, xs), unit=w.unit, xname=w.xname, xunit=w.xunit)


@register("smooth", "Waveform", "smooth(w, n)",
          "Moving average over n samples (centred; fewer samples at the ends). Sample-based, not x-weighted.")
def f_smooth(w, n):
    wave_arg(w, "smooth")
    m = num_arg(n, "smooth", "n", integer=True, minimum=1)
    y = w.y
    N = y.size
    h1 = (m - 1) // 2
    h2 = m - 1 - h1
    c = np.concatenate(([0.0], np.cumsum(y)))
    i = np.arange(N)
    lo = np.maximum(i - h1, 0)
    hi = np.minimum(i + h2 + 1, N)
    return derived(w, (c[hi] - c[lo]) / (hi - lo), unit=w.unit)


def level_crossings(w, fname, direction, level):
    """Crossings of `level` (None: mid level) of the real view of w, x ascending -> (xc, rising, level)."""
    x, y = ascending(wave_arg(w, fname, allow_xy=False), fname)
    yr = np.abs(y) if np.iscomplexobj(y) else y
    lv = core.mid_level(yr) if level is None else num_arg(level, fname, "level")
    xc, rise = core.crossings(x, yr, lv, direction)
    return xc, rise, lv


def cycle_edges(w, fname, direction, level, minimum=2):
    d = dir_arg(direction, fname, allow_either=False)
    xc, _, _ = level_crossings(w, fname, d, level)
    if xc.size < minimum:
        raise WaveError("%s: fewer than %d %s crossings of the level in %s"
                        % (fname, minimum, "rising" if d == "rise" else "falling", w.name or "the waveform"))
    return xc


def _per_cycle(w, c, vals, unit):
    return Waveform(0.5 * (c[:-1] + c[1:]), vals, unit=unit, xname=w.xname, xunit=w.xunit)


@register("freq", "Waveform", 'freq(w, dir="rise", level=mid)',
          "Frequency 1/T of each cycle between consecutive crossings, at the middle of the cycle (level default (max+min)/2).")
def f_freq(w, dir="rise", level=None):
    c = cycle_edges(w, "freq", dir, level)
    return _per_cycle(w, c, 1.0 / np.diff(c), "Hz" if w.xunit == "s" else "")


@register("period", "Waveform", 'period(w, dir="rise", level=mid)',
          "Period T of each cycle between consecutive crossings, at the middle of the cycle.")
def f_period(w, dir="rise", level=None):
    c = cycle_edges(w, "period", dir, level)
    return _per_cycle(w, c, np.diff(c), w.xunit)


def duty_points(w, fname, level):
    xc, rise, _ = level_crossings(w, fname, "either", level)
    r = np.nonzero(rise)[0]
    if r.size < 2:
        raise WaveError("%s: fewer than two rising crossings of the level in %s" % (fname, w.name or "the waveform"))
    c = xc[r]
    T = np.diff(c)
    nxt = r[:-1] + 1                                     # crossings alternate: the one after a rise is a fall
    ok = nxt < r[1:]
    d = np.full(T.size, np.nan)
    d[ok] = 100.0 * (xc[nxt[ok]] - c[:-1][ok]) / T[ok]
    return c, d


@register("duty", "Waveform", "duty(w, level=mid)",
          "Duty cycle in % of each cycle between rising crossings (high time / T), at the middle of the cycle.")
def f_duty(w, level=None):
    c, d = duty_points(w, "duty", level)
    return _per_cycle(w, c, d, "%")


@register("tie", "Waveform", 'tie(w, dir="rise", level=mid)',
          "Time-interval error of each crossing against the least-squares ideal clock t0 + k·T (actual − ideal, "
          "positive = late), in x units, at the crossing times. A missing cycle is not detected.")
def f_tie(w, dir="rise", level=None):
    c = cycle_edges(w, "tie", dir, level)
    k = np.arange(c.size, dtype=np.float64)
    km, cm = k.mean(), c.mean()
    T = np.sum((k - km) * (c - cm)) / np.sum((k - km) ** 2)
    ideal = cm + (k - km) * T
    return Waveform(c, c - ideal, unit=w.xunit, xname=w.xname, xunit=w.xunit)


def _envelope(w, fname, sign):
    x, y = ascending(wave_arg(w, fname, allow_xy=False), fname)
    yr = np.abs(y) if np.iscomplexobj(y) else y
    if yr.size < 3:
        return Waveform(x, yr.copy(), unit=w.unit, xname=w.xname, xunit=w.xunit)
    s = np.sign(np.diff(yr)) * sign
    # plateaus take the slope sign on their left, so a flat top counts once (at its right end)
    nz = np.nonzero(s)[0]
    if nz.size == 0:
        return Waveform(x, yr.copy(), unit=w.unit, xname=w.xname, xunit=w.xunit)
    idx = np.maximum.accumulate(np.where(s != 0, np.arange(s.size), -1))
    filled = np.where(idx >= 0, s[np.maximum(idx, 0)], 0.0)
    pk = np.nonzero((filled[:-1] > 0) & (s[1:] < 0))[0] + 1
    if pk.size == 0:
        return Waveform(x, yr.copy(), unit=w.unit, xname=w.xname, xunit=w.xunit)
    return Waveform(x, np.interp(x, x[pk], yr[pk]), unit=w.unit, xname=w.xname, xunit=w.xunit)


@register("envelope_hi", "Waveform", "envelope_hi(w)",
          "Upper envelope: linear interpolation through the local maxima, held flat before the first and after the last.")
def f_envelope_hi(w):
    return _envelope(w, "envelope_hi", 1.0)


@register("envelope_lo", "Waveform", "envelope_lo(w)",
          "Lower envelope: linear interpolation through the local minima, held flat before the first and after the last.")
def f_envelope_lo(w):
    return _envelope(w, "envelope_lo", -1.0)


# ============================================================================ X-Y


@register("yvsy", "X-Y", "yvsy(y, x)",
          "X-Y waveform: y against x over the sweep of y (the sweep becomes the curve parameter). Complex operands "
          "enter as their magnitude (a Nyquist plot is yvsy(imag(w), real(w))). x on another grid is interpolated "
          "onto the sweep points of y where the two overlap.", wants_src=True)
def f_yvsy(y, x, srcs=None):
    srcs = srcs or ["y", "x"]
    for v, n in ((y, "y"), (x, "x")):
        if not core.is_wave(v):
            raise WaveError("yvsy(y, x): argument %s must be a waveform" % n)
        if v.xy:
            raise WaveError("yvsy: not defined for an X-Y waveform (apply it before yvsy)")
    p = y.x
    yv = magnitude(y)
    if x.x is y.x or (x.x.size == y.x.size and np.array_equal(x.x, y.x)):
        xv = magnitude(x)
    else:
        if y.xname and x.xname and y.xname.lower() != x.xname.lower():
            raise WaveError("yvsy: y is a function of %s but x of %s" % (y.xname, x.xname))
        xs, xsy = ascending(x, "yvsy")
        sel = (p >= xs[0]) & (p <= xs[-1])
        if not np.any(sel):
            raise WaveError("yvsy: the sweeps of y (%g … %g) and x (%g … %g) do not overlap"
                            % (p.min(), p.max(), xs[0], xs[-1]))
        p = p[sel]
        yv = yv[sel]
        xi = core.interp(xs, xsy, p)
        xv = np.abs(xi) if np.iscomplexobj(xi) else xi
    return Waveform(np.array(xv, dtype=np.float64), np.array(yv, dtype=np.float64), name="yvsy(%s, %s)" % (srcs[0], srcs[1]),
                    unit=y.unit, xname=srcs[1], xunit=x.unit, xy=True, p=p, pname=y.xname)
