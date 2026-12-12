"""
units.py -- SPICE engineering numbers: parse, format for display, format for a netlist.

SPICE scale suffixes are case-insensitive: t g meg x k m mil u (µ) n p f a. `M` is milli,
`meg` (or `x`) is mega. Letters after the suffix are a unit and are ignored: 10pF, 1.5mV,
2megHz, 3v.
"""
import math
import re

__all__ = ["parse_eng", "format_eng", "format_plain", "format_value", "si_scale", "format_spice", "SUFFIX"]

# suffix -> multiplier (lower case); `mil` and `meg` are tried before `m`
SUFFIX = {
    "t": 1e12, "g": 1e9, "meg": 1e6, "x": 1e6, "k": 1e3, "mil": 25.4e-6, "m": 1e-3,
    "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18,
}
_NUM = re.compile(r"\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)([^\W\d_]*)\s*$")

# display prefixes by engineering exponent
_PREFIX = {12: "T", 9: "G", 6: "M", 3: "k", 0: "", -3: "m", -6: "µ", -9: "n", -12: "p", -15: "f", -18: "a"}
# netlist suffixes by engineering exponent (never `M` for mega)
_SPICE_SUFFIX = {12: "t", 9: "g", 6: "meg", 3: "k", 0: "", -3: "m", -6: "u", -9: "n", -12: "p", -15: "f", -18: "a"}


def _suffix_scale(letters):
    """Multiplier of the scale suffix at the start of `letters` (rest = unit, ignored)."""
    low = letters.lower()
    if not low:
        return 1.0
    for s in ("meg", "mil"):
        if low.startswith(s):
            return SUFFIX[s]
    return SUFFIX.get(low[0], 1.0)


def parse_eng(text):
    """Number with an optional SPICE scale suffix and unit -> float.

    parse_eng('10pF') == 1e-11, parse_eng('1.5mV') == 1.5e-3, parse_eng('2megHz') == 2e6,
    parse_eng('1e-9') == 1e-9, parse_eng('3v') == 3.0. Raises ValueError naming the text.
    """
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    m = _NUM.match(str(text))
    if not m:
        raise ValueError("not a number: %r (expected e.g. 1.5, 2e-9, 10p, 3meg, 1.5mV)" % (text,))
    return float(m.group(1)) * _suffix_scale(m.group(2))


def _eng_exp(a):
    """Engineering exponent (multiple of 3, clamped to -18..12) of a positive magnitude."""
    e = int(math.floor(math.log10(a) / 3.0)) * 3
    return max(-18, min(12, e))


def _fixed(x, digits):
    """x rounded to `digits` significant digits, printed without exponent and trailing zeros."""
    if x == 0:
        return "0"
    r = float("%.*g" % (digits, x))
    dec = max(0, digits - 1 - int(math.floor(math.log10(abs(r)))))
    s = "%.*f" % (dec, r)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def format_eng(value, digits=4, unit="", plain_u=False):
    """Display text with an SI prefix: format_eng(1.234e-9, unit='s') == '1.234 ns'.

    `digits` significant digits, trailing zeros dropped; NaN -> '—', ±inf -> '∞'/'-∞'; magnitudes
    outside 1e-18 … 1e15 in exponent notation. plain_u=True writes 'u' instead of 'µ'.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError("format_eng: not a real number: %r" % (value,))
    tail = (" " + unit) if unit else ""
    if math.isnan(v):
        return "—"
    if math.isinf(v):
        return ("∞" if v > 0 else "-∞") + tail
    if v == 0:
        return "0" + tail
    a = abs(v)
    if a < 0.9999995e-18 or a >= 999.9995e12:
        return ("%.*e" % (max(0, digits - 1), v)) + tail
    if unit.startswith("dB") or unit in ("°", "deg", "%"):        # logarithmic and angle units take no SI prefix
        if a < 1e-4 or a >= 1e9:
            return ("%.*e" % (max(0, digits - 1), v)) + tail
        return _fixed(v, digits) + tail
    e = _eng_exp(a * 1.0000005)
    x = float("%.*g" % (digits, v / 10.0 ** e))
    if abs(x) >= 1000 and e < 12:
        e += 3
        x = float("%.*g" % (digits, v / 10.0 ** e))
    p = _PREFIX[e]
    if plain_u and p == "µ":
        p = "u"
    return _fixed(x, digits) + ((" " + p + unit) if (p or unit) else "")


def format_plain(value, digits=6):
    """Display text of a quantity without unit: a plain number, no SI prefix.

    `digits` significant digits, trailing zeros dropped (format_plain(0.55) == '0.55', format_plain(61) == '61');
    exponent form only below 1e-4 and from 1e6 on (format_plain(2e-5) == '2e-05'). NaN -> '—', ±inf -> '∞'/'-∞'.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError("format_plain: not a real number: %r" % (value,))
    if math.isnan(v):
        return "—"
    if math.isinf(v):
        return "∞" if v > 0 else "-∞"
    if v == 0:
        return "0"
    r = float("%.*g" % (max(1, digits), v))             # rounding first: 999999.7 -> 1e+06 takes the exponent form
    if 1e-4 <= abs(r) < 1e6:
        return _fixed(r, max(1, digits))
    return "%.*g" % (max(1, digits), r)


def format_value(value, digits=4, unit=""):
    """Display text of a quantity: with a unit, SI prefix and unit (format_eng); without, a plain number
    (format_plain), because a bare prefix ('550 m') reads as a unit."""
    if unit:
        return format_eng(value, digits, unit)
    return format_plain(value, digits)


def si_scale(max_abs, plain_u=False):
    """(factor, prefix) for an axis whose largest magnitude is max_abs: plot value/factor, label prefix+unit.

    si_scale(3.2e-9) == (1e-9, 'n'); 0, NaN and inf give (1.0, '').
    """
    try:
        a = abs(float(max_abs))
    except (TypeError, ValueError):
        return 1.0, ""
    if not (a > 0) or math.isinf(a):
        return 1.0, ""
    e = _eng_exp(a * 1.0000005)
    p = _PREFIX[e]
    if plain_u and p == "µ":
        p = "u"
    return 10.0 ** e, p


def _same12(a, b):
    return "%.12g" % a == "%.12g" % b


def format_spice(value):
    """Shortest netlist-safe text that parse_eng reads back to the same 12 significant digits.

    Candidates are the suffix form (lower case, `meg` for mega) and the plain decimal form; the
    exponent form is used only where no suffix form exists (below 1e-18, from 1e15 on).
    format_spice(1e6) == '1meg', format_spice(1.5e-12) == '1.5p', format_spice(0.5) == '0.5'.
    Raises ValueError for NaN or inf.
    """
    v = float(value)
    if math.isnan(v) or math.isinf(v):
        raise ValueError("format_spice: %r cannot be written to a netlist" % (value,))
    if v == 0:
        return "0"
    a = abs(v)
    sign = "-" if v < 0 else ""
    cands = []
    # suffix form: mantissa in [1, 1000) of the engineering exponent (and its neighbour for rounding)
    e0 = int(math.floor(math.log10(a) / 3.0)) * 3            # not clamped: no suffix form outside the table
    for e in (e0, e0 + 3):                                   # e0 + 3: a mantissa that rounds up to 1000
        if e0 not in _SPICE_SUFFIX or e not in _SPICE_SUFFIX:
            continue
        for d in range(1, 18):
            txt = sign + _fixed(a / 10.0 ** e, d) + _SPICE_SUFFIX[e]
            if _same12(parse_eng(txt), v):
                cands.append(txt)
                break
    # plain decimal form (0.5, 12); the exponent form (1e-21) only when no suffix form exists
    for d in range(1, 18):
        txt = "%.*g" % (d, v)
        txt = txt.replace("e+0", "e").replace("e-0", "e-").replace("e+", "e")
        if _same12(parse_eng(txt), v):
            if "e" not in txt or not cands:
                cands.append(txt)
            break
    if not cands:                       # cannot happen with 17 digits; keep a safe fallback
        return repr(v)
    return min(cands, key=lambda s: (len(s), cands.index(s)))
