"""
noise.py -- integrated noise from one-sided spectral densities.

Between stored points the power density S(f) is taken as a power law (straight line on log-log
axes), S = Sa·(f/fa)^α with α = ln(Sb/Sa)/ln(fb/fa), and integrated exactly:
    ∫ S df = Sa·fa·ln(fb/fa)·(e^u − 1)/u,   u = (α + 1)·ln(fb/fa)
which becomes Sa·fa·ln(fb/fa) for α = −1 (1/f noise) without a division by zero. A segment with a
zero or negative density or frequency (f = 0 at DC) falls back to the trapezoid rule. This is exact
for white and 1/f segments whatever the point spacing.
"""
import math

import numpy as np

from ..results.dataset import WaveError, Waveform
from . import core
from .core import wave_arg, num_arg, measure
from .registry import register


def _exprel(u):
    """(e^u − 1)/u, 1 at u = 0, accurate for small |u|."""
    u = np.asarray(u, dtype=np.float64)
    small = np.abs(u) < 1e-6
    safe = np.where(small, 1.0, u)
    return np.where(small, 1.0 + u / 2.0 + u * u / 6.0, np.expm1(safe) / safe)


def _seg_integrals(f, S):
    """∫S df over each segment [f[i], f[i+1]] (power law where possible, trapezoid elsewhere)."""
    fa, fb, sa, sb = f[:-1], f[1:], S[:-1], S[1:]
    trap = 0.5 * (sa + sb) * (fb - fa)
    ok = (fa > 0) & (fb > fa) & (sa > 0) & (sb > 0) & np.isfinite(sa) & np.isfinite(sb)
    out = trap.copy()
    if np.any(ok):
        a, b, p, q = fa[ok], fb[ok], sa[ok], sb[ok]
        lf = np.log(b / a)
        alpha = np.log(q / p) / lf
        out[ok] = p * a * lf * _exprel((alpha + 1.0) * lf)
    return out


def _density_at(f, S, fq):
    """S at fq on the same power-law interpolation (f ascending)."""
    i = int(np.searchsorted(f, fq, side="right")) - 1
    i = min(max(i, 0), f.size - 2)
    fa, fb, sa, sb = f[i], f[i + 1], S[i], S[i + 1]
    if fq == fa:
        return sa
    if fa > 0 and fb > fa and sa > 0 and sb > 0:
        return sa * math.exp(math.log(sb / sa) * math.log(fq / fa) / math.log(fb / fa))
    return sa + (sb - sa) * (fq - fa) / (fb - fa)


def _power_density(w, fname, squared):
    wave_arg(w, fname, allow_xy=False)
    if w.xname.lower() == "time" or (w.xunit and w.xunit.lower() != "hz"):
        raise WaveError("%s: needs a spectral density against frequency (x in Hz); %s is a function of %s"
                        % (fname, w.name or "the waveform", w.xname or w.xunit))
    f, y = core.ascending(w, fname)
    a = np.abs(y) if np.iscomplexobj(y) else y
    if f.size < 2:
        raise WaveError("%s: needs at least two frequency points" % fname)
    return f, (a * a if squared else a.astype(np.float64))


def _band(f, S, f1, f2, fname):
    lo = f[0] if f1 is None else num_arg(f1, fname, "f1")
    hi = f[-1] if f2 is None else num_arg(f2, fname, "f2")
    tol = 1e-9 * max(abs(f[0]), abs(f[-1]))
    if not lo < hi:
        raise WaveError("%s: f1 (%g) must be below f2 (%g)" % (fname, lo, hi))
    if lo < f[0] - tol or hi > f[-1] + tol:
        raise WaveError("%s: the band %g … %g Hz is outside the data (%g … %g Hz)" % (fname, lo, hi, f[0], f[-1]))
    lo, hi = max(lo, f[0]), min(hi, f[-1])
    inner = (f > lo) & (f < hi)
    ff = np.concatenate(([lo], f[inner], [hi]))
    ss = np.concatenate(([_density_at(f, S, lo)], S[inner], [_density_at(f, S, hi)]))
    return ff, ss


def _strip_density(unit):
    for tail in ("/sqrt(hz)", "/√hz", "/rthz", "/rt(hz)"):
        if unit.lower().endswith(tail):
            return unit[:-len(tail)]
    return ""


@register("rmsnoise", "Noise", "rmsnoise(w, f1=start, f2=end)",
          "RMS noise sqrt(∫w² df) of a one-sided density w in unit/√Hz (HSPICE onoise/inoise), log-log interpolated "
          "between points (exact for white and 1/f segments).")
def n_rmsnoise(w, f1=None, f2=None):
    if core.is_wave(w) and _is_fft_psd(w):
        raise WaveError("rmsnoise: %s is a power density from psd() (unit²/Hz); use psd2rms" % (w.name or "the input"))
    f, S = _power_density(w, "rmsnoise", True)
    ff, ss = _band(f, S, f1, f2, "rmsnoise")
    tot = float(np.sum(_seg_integrals(ff, ss)))
    return measure(math.sqrt(tot) if tot >= 0 else float("nan"), _strip_density(w.unit))


@register("intnoise", "Noise", "intnoise(w)",
          "Running RMS noise sqrt(∫w² df) from the first frequency, against frequency (w in unit/√Hz).")
def n_intnoise(w):
    f, S = _power_density(w, "intnoise", True)
    cum = np.concatenate(([0.0], np.cumsum(_seg_integrals(f, S))))
    return Waveform(f, np.sqrt(np.maximum(cum, 0.0)), unit=_strip_density(w.unit), xname=w.xname, xunit=w.xunit)


def _is_fft_psd(w):
    return isinstance(w.meta, dict) and w.meta.get("kind") == "psd"


@register("psd2rms", "Noise", "psd2rms(w, f1=start, f2=end)",
          "RMS value sqrt(∫w df) of a one-sided power spectral density w in unit²/Hz, log-log interpolated. A psd() "
          "result is summed bin by bin (bins with f1 <= f <= f2), so the full band gives the record's RMS exactly.")
def n_psd2rms(w, f1=None, f2=None):
    f, S = _power_density(w, "psd2rms", False)
    if _is_fft_psd(w):
        # FFT bins: a noisy estimate on a uniform grid; log-log interpolation between random bin values is biased
        lo = f[0] if f1 is None else num_arg(f1, "psd2rms", "f1")
        hi = f[-1] if f2 is None else num_arg(f2, "psd2rms", "f2")
        if not lo <= hi:
            raise WaveError("psd2rms: f1 (%g) must not be above f2 (%g)" % (lo, hi))
        df = w.meta["fs"] / w.meta["n"]
        sel = (f >= lo - 1e-9 * df) & (f <= hi + 1e-9 * df)
        tot = float(np.sum(S[sel])) * df
    else:
        ff, ss = _band(f, S, f1, f2, "psd2rms")
        tot = float(np.sum(_seg_integrals(ff, ss)))
    u = w.unit
    unit = u[:-len("²/Hz")] if u.endswith("²/Hz") else (u[:-len("^2/Hz")] if u.endswith("^2/Hz") else "")
    return measure(math.sqrt(tot) if tot >= 0 else float("nan"), unit)
