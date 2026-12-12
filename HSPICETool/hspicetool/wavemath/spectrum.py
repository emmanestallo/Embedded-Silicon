"""
spectrum.py -- FFT, power spectral density and the spectral measures THD, SFDR, SNR, SINAD, ENOB.

fft(w): the time window [x1, x2] is used as it is when the samples are uniform (to 1e-9 relative)
and n = 0; otherwise it is resampled (linear) to n points t_k = x1 + k·(x2 − x1)/n, k = 0 … n − 1
(the window is one period long, so x2 itself is not a sample). Default n: the next power of two at
or above the number of samples in the window, at most 2^20. Windows are periodic (DFT-even).

Scaling: |fft| is the peak amplitude of a sinusoid at that bin, 2·|X[k]|/(N·CG) for 0 < k < N/2 and
|X[k]|/(N·CG) at DC and Nyquist, CG = mean(window) (coherent gain). The phase is that of a cosine
starting at x1. psd(w) is one-sided in unit²/Hz: 2·|X[k]|²/(fs·Σw²) (no factor 2 at DC and Nyquist),
so ∫psd df is the mean square of the windowed record.

Spectral measures: bin power P[k] = |A[k]|²/2 (|A[0]|² at DC and Nyquist); a tone's power is the sum
of P over its main-lobe bin group (peak bin ± L) divided by the window's equivalent noise bandwidth
ENBW = N·Σw²/(Σw)² in bins. Noise is the sum over the remaining bins / ENBW, scaled up by
(N/2)/(bins used) to the full band 0 … fs/2 (the bins taken by DC, the tones and the harmonics are
filled with the average noise). L per window (first null of the main lobe, in bins): rect 0 (one bin;
coherent sampling only), hann 2, hamming 2, blackman 3, blackmanharris 4, flattop 5,
kaiser<beta> ceil(sqrt(1 + (beta/pi)²)) ("kaiser" alone: beta = 16). flattop is HFT95 (Heinzel 2002:
amplitude flat to 0.05 %). The truncated Kaiser window leaks a coherent tone into every bin; that leakage
counts as noise and limits the measurable SNR to about 68 dB for beta = 8.6, 90 dB for beta = 12 and
over 120 dB for beta = 16. The cosine-sum windows have no such limit for a coherent tone.
"""
import math
import re

import numpy as np

from ..results.dataset import WaveError, Waveform
from . import core
from .core import wave_arg, num_arg, measure
from .basic import clip_xy
from .registry import register

MAX_AUTO = 1 << 20

_COSINE_SUM = {
    "rect": (1.0,),
    "hann": (0.5, 0.5),
    "hamming": (0.54, 0.46),
    "blackman": (0.42, 0.5, 0.08),
    "blackmanharris": (0.35875, 0.48829, 0.14128, 0.01168),
    "flattop": (1.0, 1.9383379, 1.3045202, 0.4028270, 0.0350665),          # HFT95
}
_LOBE = {"rect": 0, "hann": 2, "hamming": 2, "blackman": 3, "blackmanharris": 4, "flattop": 5}
_KAISER = re.compile(r"^kaiser[\s_=(]*([0-9]*\.?[0-9]+)?\)?$")
DEFAULT_KAISER_BETA = 16.0


def parse_window(name):
    """-> (canonical name, beta or None). Raises WaveError for an unknown window."""
    if not isinstance(name, str):
        raise WaveError('window must be a string such as "hann"')
    s = name.strip().lower()
    if not s.startswith("kaiser"):
        s = re.sub(r"[\s_\-]", "", s)
    if s in ("rectangular", "none", "boxcar"):
        s = "rect"
    if s == "hanning":
        s = "hann"
    if s in _COSINE_SUM:
        return s, None
    m = _KAISER.match(s)
    if m:
        return "kaiser", float(m.group(1)) if m.group(1) else DEFAULT_KAISER_BETA
    raise WaveError('unknown window "%s"; use rect, hann, hamming, blackman, blackmanharris, flattop or kaiser<beta> '
                    '(e.g. "kaiser8.6")' % name)


def window(name, n):
    """Periodic window of length n -> (array, lobe half-width L in bins, label)."""
    kind, beta = parse_window(name)
    if kind == "kaiser":
        w = np.kaiser(n + 1, beta)[:-1]
        return w, int(math.ceil(math.sqrt(1.0 + (beta / math.pi) ** 2))), "kaiser%g" % beta
    k = np.arange(n) * (2.0 * math.pi / n)
    w = np.zeros(n)
    for j, a in enumerate(_COSINE_SUM[kind]):
        w += (-1.0) ** j * a * np.cos(j * k)
    return w, _LOBE[kind], kind


def _record(w, fname, n, x1, x2):
    """Uniform samples of the time window -> (y, fs)."""
    wave_arg(w, fname, allow_xy=False)
    if w.is_complex:
        raise WaveError("%s: %s is complex (an AC result?); %s takes a time-domain waveform" % (fname, w.name or "w", fname))
    if w.xunit.lower() == "hz" or core.is_freq_axis(w):
        raise WaveError("%s: %s is a function of frequency; %s takes a time-domain waveform" % (fname, w.name or "w", fname))
    x, y = core.ascending(w, fname)
    nn = num_arg(n, fname, "n", integer=True, minimum=0)
    if nn > core.MAX_POINTS:
        raise WaveError("%s: n = %d is above the limit %d" % (fname, nn, core.MAX_POINTS))
    if x.size < 2:
        raise WaveError("%s: needs at least two samples" % fname)
    a = x[0] if x1 is None else num_arg(x1, fname, "x1")
    b = x[-1] if x2 is None else num_arg(x2, fname, "x2")
    if not a < b:
        raise WaveError("%s: the window x1 = %g … x2 = %g is empty" % (fname, a, b))
    dx = np.diff(x)
    tol = 1e-9 * float(np.median(np.abs(dx))) if dx.size else 0.0
    sel = (x >= a - tol) & (x <= b + tol)
    xs, ys = x[sel], y[sel]
    if xs.size == 0 or xs[0] > a + tol or xs[-1] < b - tol:
        r = clip_xy(x, y, a, b)
        if r is None or r[0][-1] - r[0][0] <= 0:
            raise WaveError("%s: the window %g … %g lies outside the data (%g … %g)" % (fname, a, b, x[0], x[-1]))
        xs, ys = r
        a, b = xs[0], xs[-1]
    m = xs.size
    if nn == 0 and m >= 4:
        d = np.diff(xs)
        dt = (xs[-1] - xs[0]) / (m - 1)
        if dt > 0 and np.max(np.abs(d - dt)) <= 1e-9 * dt:
            return ys.astype(np.float64), 1.0 / dt
    if nn == 0:
        nn = 1 << int(math.ceil(math.log2(max(m, 4))))
        nn = min(nn, MAX_AUTO)
    if nn < 4:
        raise WaveError("%s: n must be at least 4" % fname)
    t = a + np.arange(nn) * ((b - a) / nn)
    return np.interp(t, xs, ys), nn / (b - a)


def _parts(w, fname, n, window_, x1, x2):
    y, fs = _record(w, fname, n, x1, x2)
    N = y.size
    win, lobe, label = window(window_, N)
    X = np.fft.rfft(y * win)
    return X, N, fs, win, lobe, label


@register("fft", "Spectrum", 'fft(w, n=0, window="hann", x1=start, x2=end)',
          "Single-sided complex spectrum vs Hz; |fft| is the peak amplitude of a sinusoid at that bin. The window "
          "[x1, x2] is resampled to n points unless uniform (n = 0: next power of two, at most 2^20). Windows: rect, "
          "hann, hamming, blackman, blackmanharris, flattop, kaiser<beta>.")
def s_fft(w, n=0, window="hann", x1=None, x2=None):
    X, N, fs, win, lobe, label = _parts(w, "fft", n, window, x1, x2)
    cg = float(win.mean())
    scale = np.full(X.size, 2.0 / (N * cg))
    scale[0] = 1.0 / (N * cg)
    if N % 2 == 0:
        scale[-1] = 1.0 / (N * cg)
    f = np.arange(X.size) * (fs / N)
    enbw = N * float(np.sum(win * win)) / float(np.sum(win)) ** 2
    meta = {"kind": "spectrum", "window": label, "n": N, "fs": fs, "cg": cg, "enbw": enbw, "lobe": lobe}
    return Waveform(f, X * scale, unit=w.unit, xname="frequency", xunit="Hz", meta=meta)


@register("psd", "Spectrum", 'psd(w, n=0, window="hann", x1=start, x2=end)',
          "One-sided power spectral density in unit²/Hz: 2·|X|²/(fs·Σw²) (no factor 2 at DC and Nyquist), so ∫psd df "
          "is the mean square of the record. Same windowing and resampling as fft.")
def s_psd(w, n=0, window="hann", x1=None, x2=None):
    X, N, fs, win, lobe, label = _parts(w, "psd", n, window, x1, x2)
    p = np.abs(X) ** 2 / (fs * float(np.sum(win * win)))
    p[1:] *= 2.0
    if N % 2 == 0:
        p[-1] /= 2.0
    f = np.arange(X.size) * (fs / N)
    meta = {"kind": "psd", "window": label, "n": N, "fs": fs}           # psd2rms sums these bins (rectangle rule)
    return Waveform(f, p, unit=(w.unit + "²/Hz") if w.unit else "1/Hz", xname="frequency", xunit="Hz", meta=meta)


# ---------------------------------------------------------------------------- spectral measures
def _spectrum(v, fname):
    if not core.is_wave(v):
        raise WaveError("%s: argument must be a time waveform or a spectrum made by fft()" % fname)
    if isinstance(v.meta, dict) and v.meta.get("kind") == "spectrum":
        return v
    if v.is_complex or v.xunit.lower() == "hz" or core.is_freq_axis(v):
        raise WaveError("%s: %s is not a time waveform and not an unmodified fft() result; pass the time waveform "
                        "or fft(w, …) directly" % (fname, v.name or "the argument"))
    return s_fft(v)


class _Bins(object):
    """Bin powers of a spectrum and the tone/harmonic/noise bookkeeping."""

    def __init__(self, spec, fname):
        m = spec.meta
        self.N, self.fs, self.enbw, self.L = m["n"], m["fs"], m["enbw"], m["lobe"]
        a = np.abs(spec.y)
        p = a * a / 2.0
        p[0] = a[0] ** 2
        if self.N % 2 == 0:
            p[-1] = a[-1] ** 2
        self.P = p
        self.K = p.size - 1                                # last bin index (N/2 for even N)
        self.df = self.fs / self.N
        self.fname = fname
        self.used = np.zeros(p.size, dtype=bool)
        self.used[:min(self.L, self.K) + 1] = True         # DC main lobe

    def group(self, k):
        lo, hi = max(0, k - self.L), min(self.K, k + self.L)
        return np.arange(lo, hi + 1)

    def peak_near(self, kc):
        lo, hi = max(0, kc - self.L), min(self.K, kc + self.L)
        return lo + int(np.argmax(self.P[lo:hi + 1]))

    def fundamental(self, f0):
        if f0 is None:
            cand = np.where(self.used, -np.inf, self.P)
            if not np.any(np.isfinite(cand)) or self.K <= self.L:
                raise WaveError("%s: the spectrum is too short to hold a tone outside the DC bins" % self.fname)
            k0 = int(np.argmax(cand))
        else:
            f = num_arg(f0, self.fname, "f0")
            if not 0 < f < self.fs / 2:
                raise WaveError("%s: f0 = %g is outside 0 … fs/2 = %g" % (self.fname, f, self.fs / 2))
            k0 = self.peak_near(int(round(f / self.df)))
        return k0

    def take(self, idx):
        idx = idx[~self.used[idx]]
        self.used[idx] = True
        return float(np.sum(self.P[idx])) / self.enbw, idx

    def harmonics(self, k0, nharm):
        tot = 0.0
        f0 = k0 * self.df
        for h in range(2, nharm + 1):
            fh = math.fmod(h * f0, self.fs)
            if fh > self.fs / 2:
                fh = self.fs - fh
            kh = int(round(fh / self.df))
            if kh > self.K:
                kh = self.K
            kp = self.peak_near(kh)
            p, _ = self.take(self.group(kp))
            tot += p
        return tot

    def noise(self):
        free = ~self.used
        n = int(np.count_nonzero(free))
        if n == 0:
            raise WaveError("%s: no bins left for the noise; use a longer record" % self.fname)
        return float(np.sum(self.P[free])) / self.enbw * (self.N / 2.0) / n


def _analyse(v, fname, f0, nharm, with_harmonics):
    spec = _spectrum(v, fname)
    b = _Bins(spec, fname)
    k0 = b.fundamental(f0)
    psig, _ = b.take(b.group(k0))
    nh = num_arg(nharm, fname, "nharm", integer=True, minimum=1)
    pharm = b.harmonics(k0, nh) if with_harmonics else 0.0
    return b, k0, psig, pharm


def _db(r):
    return 10.0 * math.log10(r) if r > 0 else (float("inf") if r == 0 else float("nan"))


@register("thd", "Spectrum", "thd(w, f0=None, nharm=9)",
          "Total harmonic distortion in % (amplitude ratio) of harmonics 2 … nharm (aliased ones folded into 0 … fs/2), "
          "each the largest bin within the main lobe around k·f0. f0 default: the largest non-DC bin. w: a time "
          "waveform (fft with defaults is applied) or an fft() result.")
def s_thd(w, f0=None, nharm=9):
    b, k0, psig, pharm = _analyse(w, "thd", f0, nharm, True)
    return measure(100.0 * math.sqrt(pharm / psig) if psig > 0 else float("nan"), "%")


@register("thd_db", "Spectrum", "thd_db(w, f0=None, nharm=9)", "Total harmonic distortion in dBc: 10·log10(P_harmonics/P_signal).")
def s_thd_db(w, f0=None, nharm=9):
    b, k0, psig, pharm = _analyse(w, "thd_db", f0, nharm, True)
    return measure(-_db(psig / pharm) if pharm > 0 else float("-inf"), "dB")


@register("sfdr", "Spectrum", "sfdr(w, f0=None)",
          "Spurious-free dynamic range in dBc: fundamental peak bin over the largest bin outside the DC and fundamental "
          "main lobes (peak-bin reading: use flattop for non-coherent tones).")
def s_sfdr(w, f0=None):
    spec = _spectrum(w, "sfdr")
    b = _Bins(spec, "sfdr")
    k0 = b.fundamental(f0)
    b.take(b.group(k0))
    rest = np.where(b.used, -np.inf, b.P)
    spur = float(np.max(rest)) if np.any(np.isfinite(rest)) else 0.0
    return measure(_db(b.P[k0] / spur) if spur > 0 else float("inf"), "dB")


@register("snr", "Spectrum", "snr(w, f0=None, nharm=9)",
          "Signal-to-noise ratio in dB: signal over the noise in 0 … fs/2 without DC and harmonics 2 … nharm.")
def s_snr(w, f0=None, nharm=9):
    b, k0, psig, pharm = _analyse(w, "snr", f0, nharm, True)
    return measure(_db(psig / b.noise()), "dB")


@register("sinad", "Spectrum", "sinad(w, f0=None)",
          "Signal-to-noise-and-distortion ratio in dB: signal over everything else in 0 … fs/2 except DC.",
          aliases=("sndr",))
def s_sinad(w, f0=None):
    b, k0, psig, _ = _analyse(w, "sinad", f0, 1, False)
    return measure(_db(psig / b.noise()), "dB")


@register("enob", "Spectrum", "enob(w, f0=None)", "Effective number of bits: (SINAD − 1.76 dB)/6.02 dB.")
def s_enob(w, f0=None):
    b, k0, psig, _ = _analyse(w, "enob", f0, 1, False)
    return measure((_db(psig / b.noise()) - 1.76) / 6.02, "bit")
