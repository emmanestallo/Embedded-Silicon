"""
core.py -- shared helpers of the wave calculator: argument checks, alignment of two waveforms,
arithmetic, interpolation, level crossings and trapezoid integrals. Pure numpy.
"""
import math
import numbers

import numpy as np

from ..results.dataset import WaveError, Waveform, canonical_name

TWO_PI = 2.0 * math.pi
MAX_POINTS = 1 << 22                     # cap for resample/fft sizes (memory)


class Measure(float):
    """A real scalar result that knows its unit (describe() reads it); arithmetic gives plain floats."""

    def __new__(cls, value, unit=""):
        obj = float.__new__(cls, value)
        obj.unit = unit
        return obj

    def __repr__(self):
        return float.__repr__(self)


def measure(value, unit=""):
    return Measure(float(value), unit or "")


def is_wave(v):
    return isinstance(v, Waveform)


def is_number(v):
    return isinstance(v, numbers.Number) and not isinstance(v, bool)


# ---------------------------------------------------------------------------- argument checks
def wave_arg(v, fname, arg="w", allow_xy=True, allow_complex=True):
    if not is_wave(v):
        raise WaveError("%s: argument %s must be a waveform, got %s" % (fname, arg, _what(v)))
    if v.x.size == 0:
        raise WaveError("%s: argument %s is an empty waveform" % (fname, arg))
    if v.xy and not allow_xy:
        raise WaveError("%s: not defined for an X-Y waveform (apply %s before yvsy)" % (fname, fname))
    if v.is_complex and not allow_complex:
        raise WaveError("%s: argument %s is complex; take real(), imag(), mag() or ph() first" % (fname, arg))
    return v


def num_arg(v, fname, arg, default=None, integer=False, minimum=None, allow_none=False):
    if v is None:
        if allow_none:
            return None
        v = default
    if not is_number(v) or isinstance(v, complex) or np.iscomplexobj(v):
        raise WaveError("%s: argument %s must be a real number, got %s" % (fname, arg, _what(v)))
    v = float(v)
    if math.isnan(v):
        raise WaveError("%s: argument %s is NaN" % (fname, arg))
    if integer:
        if v != math.floor(v):
            raise WaveError("%s: argument %s must be an integer, got %r" % (fname, arg, v))
        v = int(v)
    if minimum is not None and v < minimum:
        raise WaveError("%s: argument %s must be at least %s, got %r" % (fname, arg, minimum, v))
    return v


def str_arg(v, fname, arg, choices):
    if not isinstance(v, str):
        raise WaveError('%s: argument %s must be a string in double quotes, one of %s'
                        % (fname, arg, ", ".join('"%s"' % c for c in choices)))
    s = v.strip().lower()
    if s not in choices:
        raise WaveError('%s: %s="%s" is not allowed; use one of %s'
                        % (fname, arg, v, ", ".join('"%s"' % c for c in choices)))
    return s


def dir_arg(v, fname, arg="dir", allow_either=True):
    return str_arg(v, fname, arg, ("rise", "fall", "either") if allow_either else ("rise", "fall"))


def _what(v):
    if is_wave(v):
        return "a waveform (%s)" % (v.name or "unnamed")
    if isinstance(v, str):
        return 'the string "%s"' % v
    if v is None:
        return "nothing"
    return "the number %r" % (v,)


# ---------------------------------------------------------------------------- waveform helpers
def magnitude(w):
    """Real view of a waveform: |y| for complex, y otherwise."""
    return np.abs(w.y) if w.is_complex else w.y


def derived(w, y, unit="", name="", x=None):
    """New Waveform on w's abscissa (X-Y attributes kept)."""
    return Waveform(w.x if x is None else x, y, name=name, unit=unit, xname=w.xname, xunit=w.xunit,
                    xy=w.xy, p=w.p if x is None else None, pname=w.pname)


def ascending(w, fname):
    """(x, y) of a waveform with monotonic x, in ascending x order. Refuses X-Y and non-monotonic x."""
    wave_arg(w, fname, allow_xy=False)
    x, y = w.x, w.y
    if x.size > 1:
        d = np.diff(x)
        if np.all(d >= 0):
            return x, y
        if np.all(d <= 0):
            return x[::-1], y[::-1]
        raise WaveError("%s: x (%s) of %s is not monotonic (a nested sweep?); take one sweep member"
                        % (fname, w.xname or "x", w.name or "the waveform"))
    return x, y


def interp(x, y, xq):
    """Linear interpolation (x ascending), complex as real and imaginary parts; ends held."""
    if np.iscomplexobj(y):
        return np.interp(xq, x, y.real) + 1j * np.interp(xq, x, y.imag)
    return np.interp(xq, x, y)


def interp_logx(x, y, xq):
    """Interpolation linear in log x where x > 0 (frequency axes), linear elsewhere; x ascending; xq scalar."""
    n = x.size
    if n == 1:
        return y[0]
    i = int(np.searchsorted(x, xq, side="right")) - 1
    i = min(max(i, 0), n - 2)
    x0, x1 = x[i], x[i + 1]
    if x1 == x0:
        return y[i]
    if x0 > 0 and x1 > 0 and xq > 0:
        t = math.log(xq / x0) / math.log(x1 / x0)
    else:
        t = (xq - x0) / (x1 - x0)
    return y[i] + t * (y[i + 1] - y[i])


def crossings(x, y, level, direction="either", logx=False):
    """Level crossings of y(x) in sample order -> (x positions, rising flags).

    A sample is 'high' when y >= level (a comparator): a rising crossing lies between a sample
    below the level and one at or above it, a falling one the other way round, so crossings
    alternate. Linear interpolation in x (in log x where logx and both x > 0). NaN pairs skipped.
    """
    y = np.asarray(y, dtype=np.float64)
    if y.size < 2:
        return np.zeros(0), np.zeros(0, dtype=bool)
    d = y - level
    ok = np.isfinite(d[:-1]) & np.isfinite(d[1:])
    hi = d >= 0
    rise = ok & ~hi[:-1] & hi[1:]
    fall = ok & hi[:-1] & ~hi[1:]
    sel = rise if direction == "rise" else fall if direction == "fall" else (rise | fall)
    idx = np.nonzero(sel)[0]
    a, b = d[idx], d[idx + 1]
    t = a / (a - b)
    x0, x1 = x[idx], x[idx + 1]
    xc = x0 + t * (x1 - x0)
    if logx:
        pos = (x0 > 0) & (x1 > 0)
        if np.any(pos):
            xc = xc.copy()
            xc[pos] = np.exp(np.log(x0[pos]) + t[pos] * (np.log(x1[pos]) - np.log(x0[pos])))
    return xc, rise[idx]


def mid_level(y):
    """(max + min)/2 of the finite samples."""
    f = y[np.isfinite(y)]
    if f.size == 0:
        return float("nan")
    return 0.5 * (float(f.max()) + float(f.min()))


def cumtrapz(y, x):
    """Running trapezoid integral, starting at 0 (own helper: np.trapz is gone in numpy 2)."""
    out = np.zeros(y.shape, dtype=np.result_type(y, np.float64))
    if y.size > 1:
        out[1:] = np.cumsum(0.5 * (y[1:] + y[:-1]) * np.diff(x))
    return out


def is_freq_axis(w):
    xn = w.xname.lower()
    return w.xunit.lower() == "hz" or "freq" in xn or xn == "hertz"


# ---------------------------------------------------------------------------- arithmetic
def _unit_of_binop(op, a, b):
    ua = a.unit if is_wave(a) else None
    ub = b.unit if is_wave(b) else None
    if op in "+-":
        if ua is not None and ub is not None:
            return ua if ua == ub else ""
        return ua if ua is not None else ub          # wave ± number: keep (offset in the same unit)
    if op == "*":
        if ua is not None and ub is None:
            return ua
        if ub is not None and ua is None:
            return ub
        return ""
    if op == "/":
        return ua if (ua is not None and ub is None) else ""
    return ""


def align(a, b, what):
    """Bring two waveforms onto one abscissa -> (x, ya, yb, template).

    Same x arrays: used as they are. Otherwise both are interpolated (linearly; complex as real and
    imaginary parts) onto the union of their x points inside the overlap of the two x ranges.
    """
    if a.xy or b.xy:
        if a.xy and b.xy and a.x.size == b.x.size and np.array_equal(a.x, b.x):
            return a.x, a.y, b.y, a
        raise WaveError("%s: cannot combine %s on x = %s%s with %s on x = %s%s; X-Y waveforms combine only with numbers "
                        "or with X-Y waveforms on the same abscissa samples"
                        % (what, a.name or "a waveform", a.xname or "?", " (X-Y)" if a.xy else "",
                           b.name or "a waveform", b.xname or "?", " (X-Y)" if b.xy else ""))
    if a.xname and b.xname and canonical_name(a.xname) != canonical_name(b.xname):
        raise WaveError("%s: %s is a function of %s but %s is a function of %s; combine signals of the same analysis"
                        % (what, a.name or "the first operand", a.xname, b.name or "the second operand", b.xname))
    if a.x is b.x or (a.x.size == b.x.size and np.array_equal(a.x, b.x)):
        return a.x, a.y, b.y, a
    xa, ya = ascending(a, what)
    xb, yb = ascending(b, what)
    if xa.size == 0 or xb.size == 0:
        raise WaveError("%s: empty waveform" % what)
    lo, hi = max(xa[0], xb[0]), min(xa[-1], xb[-1])
    if not lo <= hi:
        raise WaveError("%s: the x ranges of %s (%g … %g) and %s (%g … %g) do not overlap"
                        % (what, a.name or "the first operand", xa[0], xa[-1], b.name or "the second operand", xb[0], xb[-1]))
    xu = np.union1d(xa[(xa >= lo) & (xa <= hi)], xb[(xb >= lo) & (xb <= hi)])
    tmpl = a if a.xname else b
    return xu, interp(xa, ya, xu), interp(xb, yb, xu), Waveform(xu, np.zeros(xu.size), xname=tmpl.xname, xunit=tmpl.xunit)


def _apply(op, p, q):
    if op == "+":
        return np.add(p, q)
    if op == "-":
        return np.subtract(p, q)
    if op == "*":
        return np.multiply(p, q)
    if op == "/":
        return np.true_divide(p, q)
    return np.power(p, q)


def to_python(v):
    """numpy scalar -> float or complex."""
    if isinstance(v, Measure):
        return v
    if np.iscomplexobj(v):
        return complex(v)
    return float(v)


def binop(op, a, b, what=None):
    """a op b for numbers and waveforms (op in + - * / ^)."""
    what = what or "'%s'" % op
    for v, side in ((a, "left"), (b, "right")):
        if isinstance(v, str):
            raise WaveError('%s: the %s operand is the string "%s"; strings are only function arguments' % (what, side, v))
    if not is_wave(a) and not is_wave(b):
        pa = np.complex128(a) if isinstance(a, complex) else np.float64(a)
        pb = np.complex128(b) if isinstance(b, complex) else np.float64(b)
        return to_python(_apply(op, pa, pb))
    unit = _unit_of_binop(op, a, b)
    if is_wave(a) and is_wave(b):
        x, ya, yb, t = align(a, b, what)
        return Waveform(x, _apply(op, ya, yb), unit=unit, xname=t.xname, xunit=t.xunit,
                        xy=t.xy, p=t.p, pname=t.pname)
    w = a if is_wave(a) else b
    ya = a.y if is_wave(a) else a
    yb = b.y if is_wave(b) else b
    return derived(w, _apply(op, ya, yb), unit=unit)
