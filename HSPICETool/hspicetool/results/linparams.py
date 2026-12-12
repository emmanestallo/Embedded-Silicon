"""
linparams.py -- the meaning of the .LIN two-port outputs of a result table, whatever form the file holds them in.

Two forms of the same physical data reach the tool:
  guide     (HSPICE user guide B-2008.09, .LIN chapter; the form the tool assumed first): plain names; NFMIN, NF,
            G_AS, G_MAX, G_MSG, G_TUMAX, G_U power ratios; RN in ohms; GAMMA_OPT complex (two columns).
  observed  (postfile O4: HSPICE 2020 or newer, the engineer's server run of 2026-12-13, `.PROBE AC nfmin nf rn
            gamma_opt g_as s21(db) s11(db) s22(db) k_stability_factor`): the base name cut to 8 characters, a type
            word after an unclosed parenthesis, one real column each: nfmin(db nf(db in dB (10*log10 of the power
            ratio), rn(mag RN in ohms, gamma_op(mag |Gamma_opt| only (no phase), g_as(mag a linear power ratio,
            k_stabil(mag linear.
  Typed requests such as `.PROBE AC gamma_opt(m) gamma_opt(p)` follow the 2008 guide's type suffixes (R real,
  I imaginary, M magnitude, P = PD phase in degrees, PR phase in radians, DB decibels). Observed on the third server
  run (2026-12-13, postfile O5): gamma_opt(m) gamma_opt(p) are accepted and written gamma_op(mag and gamma_op(phase,
  the phase in degrees. type_class takes p, pd and every word starting with 'ph' as degrees.

Name parsing (parse_name): `base(word` or `base(word)` or plain `base`, case-insensitive; the base is a known
scalar or .LIN quantity (REAL_AC_NAMES, REAL_LIN_NAMES, COMPLEX_LIN_NAMES, network parameters sNN yNN zNN hNN and
s(m,n)), written in full or cut to its first 8 characters. Other names (v(out, v(mag ...) are not .LIN names.

Every consumer reads the meaning through quantity() (or magnitude()): it returns ONE canonical form --
  power ratios (POWER_RATIO_BASES): linear ratio; from plain as written, from (db by 10^(x/10), from (mag as written;
  real quantities (REAL_BASES: rn in ohms, k_stability_factor, mu_stability_factor, ...): the linear value;
  complex quantities (COMPLEX_BASES, network parameters): complex, from the plain complex signal, from magnitude
  and phase, or from real and imaginary part. With only a magnitude stored, MagnitudeOnlyError names the stored
  signal and the probes to add; magnitude() gives |x| alone.
Nothing is converted when a file is read: the table keeps the names and values as written. Pure numpy.
"""
import re
from collections import OrderedDict, namedtuple

import numpy as np

from .dataset import WaveError, Waveform, canonical_name

__all__ = ["REAL_AC_NAMES", "REAL_LIN_NAMES", "COMPLEX_LIN_NAMES", "POWER_RATIO_BASES", "REAL_BASES",
           "COMPLEX_BASES", "CLASS_LABELS", "LinName", "LinFormError", "MagnitudeOnlyError", "type_class",
           "parse_name", "typed_aliases", "forms", "all_forms", "form_text", "quantity", "magnitude",
           "virtual_wave", "is_power_ratio_name", "probes_for"]

# scalar outputs of the frequency-domain files (postfile A3): one real column
REAL_AC_NAMES = ("nf", "nfmin", "rn", "phnoise", "ssnf", "dsnf", "onoise", "inoise", "jitter", "la", "ltotal",
                 "hertz")
# .LIN two-port outputs [cmdref .LIN]: real scalars (power ratios, noise resistances/conductances, stability)
REAL_LIN_NAMES = ("vn2", "in2", "gn", "g_as", "g_max", "g_msg", "g_tumax", "g_u", "k_stability_factor",
                  "mu_stability_factor")
# .LIN quantities that are complex when written plain (two columns)
COMPLEX_LIN_NAMES = ("gamma_opt", "zopt", "yopt", "zcor", "ycor", "rhon")
_NETWORK = re.compile(r"^(?:[syzh]\d\d|[syzh]\(\d+,\d+\))$")

POWER_RATIO_BASES = ("nfmin", "nf", "g_as", "g_max", "g_msg", "g_tumax", "g_u")
REAL_BASES = ("rn", "k_stability_factor", "mu_stability_factor", "vn2", "in2", "gn")
COMPLEX_BASES = COMPLEX_LIN_NAMES
_KNOWN = tuple(OrderedDict.fromkeys(REAL_AC_NAMES + REAL_LIN_NAMES + COMPLEX_LIN_NAMES))
_CUT = 8                                   # O4: the base name is cut to 8 characters

# type word -> class (decision of the tool; the 2008 guide lists R I M P PD PR DB for .LIN outputs)
CLASS_LABELS = OrderedDict((("plain", "plain"), ("db", "dB"), ("mag", "magnitude"), ("phase_deg", "phase, degrees"),
                            ("phase_rad", "phase, radians"), ("real", "real part"), ("imag", "imaginary part"),
                            ("delay", "group delay"), ("unknown", "unknown type")))
_CLASS_WORDS = {"db": ("db",), "mag": ("mag", "m"), "phase_deg": ("p", "pd", "ph", "pha", "phase"),
                "phase_rad": ("pr",), "real": ("r", "re", "real"), "imag": ("i", "im", "imag"), "delay": ("t", "td")}

_NAME = re.compile(r"^(?P<base>[syzh]\(\d+,\d+\)|[a-z_][a-z0-9_]*)(?:\((?P<word>[a-z]*)\)?)?$")

LinName = namedtuple("LinName", "stored base written word cls")
LinName.__doc__ = """A parsed .LIN / scalar name: stored (as in the table), base (canonical full base), written
(the base as written, possibly cut), word (type word or None when plain), cls (type class or 'plain')."""


class LinFormError(WaveError):
    """The stored forms of a .LIN quantity do not give the canonical value; the message names what is stored and
    the probes to add."""

    def __init__(self, msg, base="", stored=(), probes=""):
        WaveError.__init__(self, msg)
        self.base = base
        self.stored = list(stored)
        self.probes = probes


class MagnitudeOnlyError(LinFormError):
    """A complex quantity (Gamma_opt ...) is stored as its magnitude only: the phase is not in the file."""


def type_class(word):
    """Class of the type word after the parenthesis (closing parenthesis optional, any case): db -> 'db';
    mag, m -> 'mag'; p, pd and words starting with 'ph' -> 'phase_deg'; pr -> 'phase_rad'; r, re, real -> 'real';
    i, im, imag -> 'imag'; t, td -> 'delay'; None -> 'plain'; anything else -> 'unknown'."""
    if word is None:
        return "plain"
    w = str(word).strip().lower().rstrip(")")
    if w == "db":
        return "db"
    if w in ("mag", "m"):
        return "mag"
    if w in ("p", "pd") or w.startswith("ph"):
        return "phase_deg"
    if w == "pr":
        return "phase_rad"
    if w in ("r", "re", "real"):
        return "real"
    if w in ("i", "im", "imag"):
        return "imag"
    if w in ("t", "td"):
        return "delay"
    return "unknown"


def _full_base(written):
    """Canonical base of a base as written (in full, or cut to 8 characters when that is unique), or None."""
    if written in _KNOWN or _NETWORK.match(written):
        return written
    if len(written) == _CUT:
        hits = [b for b in _KNOWN if len(b) > _CUT and b.startswith(written)]
        if len(hits) == 1:
            return hits[0]
    return None


def parse_name(name):
    """LinName of a scalar / .LIN output name, or None for any other name (v(out, v(mag, onoise ... are None
    unless their base is in the known lists). 'gamma_op(mag' -> base 'gamma_opt', word 'mag', cls 'mag'."""
    n = canonical_name(name)
    m = _NAME.match(n)
    if not m:
        return None
    base = _full_base(m.group("base"))
    if base is None:
        return None
    word = m.group("word")
    return LinName(str(name), base, m.group("base"), word, type_class(word))


def typed_aliases(name):
    """Extra canonical lookup keys of a stored typed name: its full canonical spellings, e.g. 'gamma_op(mag' ->
    gamma_opt(mag) gamma_opt(mag gamma_opt(m) gamma_opt(m gamma_op(m) ...; [] for a plain or unknown name."""
    ln = parse_name(name)
    if ln is None or ln.word is None:
        return []
    words = list(_CLASS_WORDS.get(ln.cls, ()))
    if ln.word not in words:
        words.insert(0, ln.word)
    own = canonical_name(name)
    out = []
    for b in OrderedDict.fromkeys((ln.base, ln.written)):
        for w in words:
            for k in ("%s(%s)" % (b, w), "%s(%s" % (b, w)):
                if k != own and k not in out:
                    out.append(k)
    return out


def forms(table, base):
    """OrderedDict {class: stored name} of the stored forms of one canonical base in a table (file order; the
    first name of a class wins). Classes as type_class, 'plain' for a name without type word."""
    b = canonical_name(base)
    out = OrderedDict()
    for n in table.names:
        ln = parse_name(n)
        if ln is not None and ln.base == b:
            out.setdefault(ln.cls, n)
    return out


def all_forms(table):
    """OrderedDict {canonical base: forms(table, base)} of every scalar / .LIN name of the table, in file order."""
    out = OrderedDict()
    for n in table.names:
        ln = parse_name(n)
        if ln is not None:
            out.setdefault(ln.base, OrderedDict()).setdefault(ln.cls, n)
    return out


def form_text(fm):
    """'gamma_op(mag [magnitude], gamma_op(phase [phase, degrees]' of a forms() dict; 'none' when empty."""
    if not fm:
        return "none"
    return ", ".join("%s [%s]" % (s, CLASS_LABELS.get(c, c)) for c, s in fm.items())


def probes_for(base):
    """The .PROBE AC words that give the canonical value of a base: 'gamma_opt(m) gamma_opt(p)' for a complex
    quantity, the plain base otherwise."""
    b = canonical_name(base)
    if b in COMPLEX_BASES or _NETWORK.match(b):
        return "%s(m) %s(p)" % (b, b)
    return b


def is_power_ratio_name(name):
    """True when `name` holds a .LIN power ratio as a linear number: a plain power-ratio base (nfmin, g_as ...)
    or its magnitude/real form (g_as(mag); False for the dB forms (nfmin(db) and everything else."""
    ln = parse_name(name)
    return ln is not None and ln.base in POWER_RATIO_BASES and ln.cls in ("plain", "mag", "real")


def _wave(table, stored, member):
    return table.wave(stored, member)


def _real(y):
    y = np.asarray(y)
    return y.real.astype(np.float64) if np.iscomplexobj(y) else y.astype(np.float64)


def _out(w, y, base, unit=""):
    return Waveform(w.x, y, name=base, unit=unit, xname=w.xname, xunit=w.xunit)


def quantity(table, base, member=0):
    """Waveform of a .LIN quantity in its canonical form (see the module docstring) for sweep member `member`.
    Raises LinFormError when no stored form gives it (MagnitudeOnlyError for a complex quantity stored as its
    magnitude only); the message names the stored signal(s) and the probes to add."""
    b = canonical_name(base)
    fm = forms(table, b)
    where = "the %s results" % getattr(table, "analysis", "?")
    if not fm:
        raise LinFormError("%s is not in %s: add .PROBE AC %s" % (b, where, probes_for(b)), b, [], probes_for(b))
    if b in POWER_RATIO_BASES or b in REAL_BASES:
        unit = "Ω" if b == "rn" else ""
        for cls in ("plain", "mag", "real"):
            if cls in fm:
                w = _wave(table, fm[cls], member)
                return _out(w, _real(w.y) if cls != "plain" or not np.iscomplexobj(w.y) else np.abs(w.y), b, unit)
        if "db" in fm and b in POWER_RATIO_BASES:
            w = _wave(table, fm["db"], member)
            return _out(w, 10.0 ** (_real(w.y) / 10.0), b, unit)
        raise LinFormError("%s: no linear form stored (%s): add .PROBE AC %s" % (b, form_text(fm), b),
                           b, fm.values(), b)
    # complex quantity
    if "plain" in fm:
        w = _wave(table, fm["plain"], member)
        if np.iscomplexobj(w.y):
            return _out(w, w.y, b)
    mag = None
    if "mag" in fm:
        w = _wave(table, fm["mag"], member)
        mag = _real(w.y)
    elif "db" in fm:                        # dB of a reflection / network quantity: 20*log10|x| (assumed)
        w = _wave(table, fm["db"], member)
        mag = 10.0 ** (_real(w.y) / 20.0)
    if mag is not None:
        if "phase_deg" in fm or "phase_rad" in fm:
            cls = "phase_deg" if "phase_deg" in fm else "phase_rad"
            ph = _real(_wave(table, fm[cls], member).y)
            rad = np.radians(ph) if cls == "phase_deg" else ph
            return _out(w, mag * np.exp(1j * rad), b)
    if "real" in fm and "imag" in fm:
        w = _wave(table, fm["real"], member)
        return _out(w, _real(w.y) + 1j * _real(_wave(table, fm["imag"], member).y), b)
    stored = list(fm.values())
    if mag is not None:
        which = fm.get("mag") or fm.get("db")
        raise MagnitudeOnlyError(
            "%s in %s holds only the magnitude of %s (%s); its phase is not in the file, so the complex value "
            "cannot be formed: add .PROBE AC %s" % (which, where, b, form_text(fm), probes_for(b)),
            b, stored, probes_for(b))
    if "plain" in fm:
        raise LinFormError("%s in %s was read as one real column, not as a complex value (%s): add .PROBE AC %s"
                           % (fm["plain"], where, form_text(fm), probes_for(b)), b, stored, probes_for(b))
    raise LinFormError("%s: the stored forms (%s) do not give the complex value: add .PROBE AC %s"
                       % (b, form_text(fm), probes_for(b)), b, stored, probes_for(b))


def magnitude(table, base, member=0):
    """Waveform of |x| of a .LIN quantity (complex ones too): from the plain signal, the magnitude, the dB form
    (20*log10 for complex quantities, the power-ratio rule for power ratios) or real and imaginary part."""
    b = canonical_name(base)
    if b in POWER_RATIO_BASES or b in REAL_BASES:
        w = quantity(table, b, member)
        return w.copy(y=np.abs(w.y))
    fm = forms(table, b)
    if "plain" in fm:
        w = _wave(table, fm["plain"], member)
        return _out(w, np.abs(w.y), b)
    if "mag" in fm:
        w = _wave(table, fm["mag"], member)
        return _out(w, np.abs(_real(w.y)), b)
    if "db" in fm:
        w = _wave(table, fm["db"], member)
        return _out(w, 10.0 ** (_real(w.y) / 20.0), b)
    w = quantity(table, b, member)
    return w.copy(y=np.abs(w.y))


def virtual_wave(table, name, member=0):
    """The complex value of a plain complex .LIN name (gamma_opt, zopt ...) built by quantity() when the table
    holds it in typed forms only (e.g. gamma_op(mag + gamma_op(phase); None when `name` is not such a name or
    the stored forms do not give it."""
    ln = parse_name(name)
    if ln is None or ln.word is not None or ln.base != canonical_name(name) or ln.base not in COMPLEX_BASES:
        return None
    try:
        return quantity(table, ln.base, member)
    except LinFormError:
        return None
