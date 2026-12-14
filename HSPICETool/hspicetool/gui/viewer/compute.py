"""
compute.py -- Qt-free data side of the waveform viewer: evaluate traces on the loaded datasets,
complex display modes, window statistics, family envelopes, measurements, histograms and yield,
spectrum readout, eye folding and metrics, Smith-chart geometry and conversions.

Every statistic reuses hspicetool.wavemath (clip, ymin, ymax, pp, average, rms, fft, thd_db, …);
this module only arranges the data. All functions are deterministic and work on numpy arrays.
"""
import collections
import math
import re

import numpy as np

from ...results.dataset import WaveError, Waveform, canonical_name, display_name, is_phase_noise_lf
from ...results.collect import check_spec
from ...results import linparams as LP
from ...wavemath import FUNCTIONS, evaluate, table_resolver
from ...wavemath import core as _core
from ...units import format_value, si_scale
from ...results import is_index_column
from .model import analysis_base, HARMONIC_KINDS

__all__ = ["DataContext", "Curve", "TraceResult", "evaluate_trace", "display_wave", "value_at", "window_stats",
           "envelope", "concat_nan", "evaluate_measure", "MeasureRow", "fd_bins", "histogram", "summary",
           "yield_of", "spec_status", "normal_counts", "spectrum", "eye_fold", "eye_metrics", "gamma_to_z",
           "series_equiv", "smith_grid", "polar_grid", "measure_matrix", "quantity", "axis_title", "fmt",
           "strip_title", "is_time_axis", "is_freq_axis_name", "catalog", "plot_vs_sweep", "infer_unit",
           "hb_reconstruct", "hb_reconstruct_wave", "harmonic_index", "harmonic_f0", "harmonic_tones",
           "harmonic_summary", "harmonic_index_column", "frequency_action_text", "highest_harmonic",
           "harmonic_row_frequency", "frequency_readout",
           "jitter_expression", "JITTER_FORMULA", "is_db_unit",
           "POWER_RATIO_NAMES", "power_ratio", "noise_factor", "noise_circles", "single_point_members",
           "lna_summary", "LNA_ITEMS", "LNA_PREFIX", "lna_names", "NOISE_CIRCLE_FORMULA", "derived_table",
           "sweep_unit", "table_sweep_unit", "gamma_opt_source", "noise_params", "expression_name"]

_MODE_FN = {"db20": "db20", "mag": "mag", "phase": "ph", "real": "real", "imag": "imag", "gd": "gd"}
TWO_PI = 2.0 * math.pi


def fmt(v, unit="", digits=4):
    """Display text of a number: SI prefix with a unit, a plain number without (units.format_value); None -> '—'."""
    if v is None:
        return "—"
    try:
        return format_value(v, digits, unit)
    except ValueError:
        return str(v)


def _fn(name):
    return FUNCTIONS[name].fn


# ============================================================================ datasets
class DataContext(object):
    """The loaded datasets by unique label (insertion order = load order)."""

    def __init__(self, datasets=()):
        self.datasets = collections.OrderedDict()
        self.generation = 0
        self._derived = {}
        self.set(datasets)

    def set(self, datasets):
        """Replace the datasets; duplicate labels get ' #2', ' #3' … (the label is renamed in place)."""
        self.datasets = collections.OrderedDict()
        for ds in datasets:
            lb = ds.label or "run"
            base, k = lb, 2
            while lb in self.datasets:
                lb = "%s #%d" % (base, k)
                k += 1
            ds.label = lb
            self.datasets[lb] = ds
        self.generation += 1
        self._derived = {}

    def labels(self):
        return list(self.datasets.keys())

    def get(self, label):
        return self.datasets.get(label)

    def table(self, label, analysis):
        """The table of an analysis of a run; '<analysis>@points' and '<analysis>@at=<x>' are derived tables
        against the sweep variable (see derived_table), built on first use and cached until set()."""
        ds = self.datasets.get(label)
        if ds is None:
            return None
        base, sep, spec = str(analysis).partition("@")
        if sep:
            key = (label, analysis)
            if key not in self._derived:
                t = self.table(label, base)
                try:
                    self._derived[key] = derived_table(t, spec) if t is not None else None
                except WaveError:
                    self._derived[key] = None
            return self._derived[key]
        for t in ds.tables:
            if t.analysis == analysis:
                return t
        return ds.table(analysis)

    def runs_with(self, analysis):
        return [lb for lb, ds in self.datasets.items() if self.table(lb, analysis) is not None]


def catalog(ctx):
    """{label: {analysis: set(canonical signal names)}} of the loaded data (for re-binding checks)."""
    out = collections.OrderedDict()
    for lb, ds in ctx.datasets.items():
        out[lb] = collections.OrderedDict((t.analysis, set(canonical_name(n) for n in t.names)) for t in ds.tables)
    return out


# ============================================================================ trace evaluation
class Curve(object):
    """One drawn line: real display data (x, y) plus the raw waveform it came from."""

    __slots__ = ("run", "member", "mlabel", "wave", "x", "y", "unit", "xunit", "xname", "is_complex", "xy", "p",
                 "monotonic", "sweep_value")

    def __init__(self, run, member, mlabel, wave, disp, sweep_value=None):
        self.run = run
        self.member = member
        self.mlabel = mlabel
        self.wave = wave
        self.x = disp.x
        self.y = np.asarray(disp.y, dtype=np.float64) if not np.iscomplexobj(disp.y) else np.abs(disp.y)
        self.unit = disp.unit
        self.xunit = wave.xunit
        self.xname = wave.xname
        self.is_complex = wave.is_complex
        self.xy = wave.xy
        self.p = wave.p
        self.sweep_value = sweep_value
        n = self.x.size
        self.monotonic = (not self.xy) and (n < 2 or bool(np.all(np.diff(self.x) >= 0)))


class TraceResult(object):
    """Status ('ok', 'pending', 'missing', 'error'), message, curves."""

    def __init__(self, status="ok", message="", curves=None, n_members=1, sweep_name=None):
        self.status = status
        self.message = message
        self.curves = curves or []
        self.n_members = n_members
        self.sweep_name = sweep_name

    @property
    def unit(self):
        return self.curves[0].unit if self.curves else ""

    @property
    def ok(self):
        return self.status == "ok" and bool(self.curves)


POWER_RATIO_NAMES = LP.POWER_RATIO_BASES         # nfmin nf g_as g_max g_msg g_tumax g_u


def _base(analysis):
    """'ac#2' -> 'ac', 'ac@points' -> 'ac'."""
    return str(analysis or "").partition("@")[0].partition("#")[0].lower()


def power_ratio(name, analysis, table=None):
    """True when signal `name` of `analysis` holds a power ratio as a linear number, to be shown in dB as
    10·log10 (mode 'db10').

    .LIN noisecalc=1 writes NFMIN (noise factor with the source at ZOPT), NF (source at the port-1 reference
    impedance) and the gains G_AS, G_MAX, G_MSG, G_TUMAX, G_U into the .ac# file (tables of kind 'ac'). In the
    form of the 2008 guide (plain names) they are power ratios; the .ac# file of HSPICE 2020 or newer holds
    nfmin(db and nf(db already in dB and g_as(mag as a ratio (postfile O4): the dB forms are NOT power ratios
    here (linparams.is_power_ratio_name). With `table`, the name is first resolved to the stored one, so a plain
    request that finds `nfmin(db` is not taken for a ratio. The NF, SSNF and DSNF of the HB/SN noise analyses
    (hbnoise, snnoise, pn, snpn, hblin, ...) are in dB and are not power ratios. This is the only place of that
    rule."""
    if _base(analysis) != "ac":
        return False
    n = name
    if table is not None:
        st = table.resolve(name)
        if st is not None:
            n = st
    return LP.is_power_ratio_name(n)


def display_wave(w, mode):
    """Real waveform shown for `w`: complex -> the mode (db20, mag, phase unwrapped in degrees, real, imag, gd);
    mode 'dbm' (any power signal p(...) in W, real or complex) -> 10·log10(|P| / 1 mW); mode 'db10' (power
    ratio, see power_ratio) -> 10·log10|w| in dB; mode 'ratio' -> the stored ratio."""
    if mode == "db10":
        with np.errstate(all="ignore"):
            return w.copy(y=10.0 * np.log10(np.abs(w.y)), unit="dB")
    if mode == "ratio" and not w.is_complex:
        return w
    if mode == "dbm":
        with np.errstate(all="ignore"):
            return w.copy(y=10.0 * np.log10(np.abs(w.y) / 1e-3), unit="dBm")
    if not w.is_complex:
        return w
    with np.errstate(all="ignore"):
        return _fn(_MODE_FN.get(mode, "db20"))(w)


def infer_unit(name, unit="", analysis=None):
    """Unit of a signal when the reader gave none: phnoise and nlp_l(f) (the .pn# name of method 0, dataset
    is_phase_noise_lf) dBc/Hz, nf/ssnf/dsnf/nfmin dB, vdb( dB, vp( °, p( W;
    a .LIN power ratio (power_ratio(name, analysis)) has no unit (its dB10 display mode gives dB)."""
    if unit:
        return unit
    if analysis is not None and power_ratio(name, analysis):
        return ""
    n = canonical_name(name)
    if n.startswith("phnoise") or n.startswith("pnoise") or is_phase_noise_lf(n):
        return "dBc/Hz"
    if n.endswith(("(db)", "(db")) and not n.startswith(("onoise", "inoise")):
        return "dB"                          # typed dB forms such as s21(db) of .LIN
    if n in ("nf", "ssnf", "dsnf", "nfmin") or n.startswith(("nf(", "ssnf(", "dsnf(", "vdb(", "idb(")):
        return "dB"
    if n.startswith(("vp(", "ip(")):
        return "°"
    if n.startswith("p("):
        return "W"
    if n.startswith("v("):
        return "V"
    if n.startswith("i("):
        return "A"
    return ""


def is_db_unit(unit):
    return (unit or "").lower().startswith("db")


def _members(trace, table):
    n = table.n_members()
    if trace.members is None:
        return list(range(n))
    return [m for m in trace.members if 0 <= m < n]


def _sweep_value(table, m):
    if table.sweep_values and m < len(table.sweep_values):
        return table.sweep_values[m]
    return None


def _signal_wave(table, name, member):
    w = table_resolver(table, member)(name)
    if w is None:
        w = LP.virtual_wave(table, name, member)       # gamma_opt from gamma_op(mag + gamma_op(phase (linparams)
    if w is None:
        raise KeyError(name)
    return w.copy(name=name)


def evaluate_trace(trace, ctx):
    """Evaluate a model Trace on the loaded data -> TraceResult (never raises)."""
    if trace.kind == "measure":
        return _evaluate_measure_trace(trace, ctx)
    if trace.kind == "harmonic":
        return _evaluate_harmonic_trace(trace, ctx)
    if trace.kind == "hfreq":
        return _evaluate_hfreq_trace(trace, ctx)
    ds = ctx.get(trace.dataset)
    if ds is None:
        return TraceResult("pending", "run %s is not loaded" % trace.dataset)
    table = ctx.table(trace.dataset, trace.analysis)
    if table is None:
        return TraceResult("missing", "run %s has no %s results" % (trace.dataset, trace.analysis))
    if table.n_members() == 0:
        return TraceResult("missing", "the %s results of %s hold no data" % (trace.analysis, trace.dataset))
    curves = []
    members = _members(trace, table)
    try:
        for m in members:
            if trace.kind in ("signal", "recon"):
                try:
                    w = _signal_wave(table, trace.source, m)
                except KeyError:
                    return TraceResult("missing", "signal %s is not in the %s results of %s"
                                       % (display_name(trace.source), trace.analysis, trace.dataset),
                                       n_members=table.n_members())
            else:
                w = evaluate(trace.source, table_resolver(table, m))
                if not isinstance(w, Waveform):
                    return TraceResult("error", "%s is a number (%s), not a waveform; it belongs in the measurements"
                                       % (trace.source, fmt(w if not isinstance(w, complex) else abs(w))))
            if not w.unit:
                w.unit = infer_unit(w.name, "", trace.analysis)
            if trace.kind == "recon":
                w = hb_reconstruct_wave(w, periods=float(trace.opts.get("periods", 2)))
            if trace.x_source:
                xw = evaluate(trace.x_source, table_resolver(table, m))
                if not isinstance(xw, Waveform):
                    return TraceResult("error", "x expression %s is not a waveform" % trace.x_source)
                with np.errstate(all="ignore"):
                    w = _fn("yvsy")(w, xw, srcs=[trace.source, trace.x_source])
            disp = display_wave(w, trace.mode)
            curves.append(Curve(trace.dataset, m if table.n_members() > 1 else None, table.member_label(m), w, disp,
                                _sweep_value(table, m)))
    except WaveError as e:
        return TraceResult("error", str(e), n_members=table.n_members())
    return TraceResult("ok", "", curves, table.n_members(), table.sweep_name)


def _evaluate_measure_trace(trace, ctx):
    """'measure' traces: a scalar expression against the sweep variable (one run) or the run index (several)."""
    runs = trace.runs or [trace.dataset]
    rows = evaluate_measure(trace.source, ctx, trace.analysis, runs)
    if not rows:
        return TraceResult("pending", "no run with %s results is loaded" % trace.analysis)
    try:
        x, y, xname, xunit = plot_vs_sweep(rows, len(runs) > 1)
    except WaveError as e:
        return TraceResult("error", str(e))
    unit = next((r.unit for r in rows if r.ok), "")
    w = Waveform(x, y, name=trace.source, unit=unit, xname=xname, xunit=xunit)
    return TraceResult("ok", "", [Curve(trace.dataset, None, "", w, w)], 1, None)


def _evaluate_harmonic_trace(trace, ctx):
    """'harmonic' traces: one harmonic (index opts['index'] of the frequency list) across the sweep members."""
    table = ctx.table(trace.dataset, trace.analysis)
    if ctx.get(trace.dataset) is None:
        return TraceResult("pending", "run %s is not loaded" % trace.dataset)
    if table is None or table.n_members() == 0:
        return TraceResult("missing", "run %s has no %s results" % (trace.dataset, trace.analysis))
    k = int(trace.opts.get("index", 1))
    xs, ys, unit = [], [], ""
    try:
        for m in range(table.n_members()):
            try:
                w = _signal_wave(table, trace.source, m)
            except KeyError:
                return TraceResult("missing", "signal %s is not in the %s results of %s"
                                   % (display_name(trace.source), trace.analysis, trace.dataset))
            if not w.unit:
                w.unit = infer_unit(w.name, "", trace.analysis)
            d = display_wave(w, trace.mode)
            sv = _sweep_value(table, m)
            xs.append(float(sv) if _num(sv) else float(m))
            ys.append(float(np.real(d.y[k])) if 0 <= k < d.y.size else np.nan)
            unit = d.unit
    except WaveError as e:
        return TraceResult("error", str(e))
    xname = table.sweep_name or "member"
    xunit = table_sweep_unit(table)
    order = np.argsort(np.array(xs), kind="stable")
    w = Waveform(np.array(xs)[order], np.array(ys)[order], name=trace.label, unit=unit, xname=xname, xunit=xunit)
    return TraceResult("ok", "", [Curve(trace.dataset, None, "", w, w)], 1, None)


def _evaluate_hfreq_trace(trace, ctx):
    """'hfreq' traces: the frequency of harmonic opts['harmonic'] (harmonic_row_frequency: the x of the row whose n0
    equals it) in each sweep member, against the sweep variable, in Hz. A member without that row has no point (nan,
    a gap in the line); the result's message names those members. Status 'missing' when no member has the row."""
    if ctx.get(trace.dataset) is None:
        return TraceResult("pending", "run %s is not loaded" % trace.dataset)
    table = ctx.table(trace.dataset, trace.analysis)
    if table is None or table.n_members() == 0:
        return TraceResult("missing", "run %s has no %s results" % (trace.dataset, trace.analysis))
    k = int(trace.opts.get("harmonic", 1))
    xs, ys, gaps = [], [], []
    try:
        for m in range(table.n_members()):
            sv = _sweep_value(table, m)
            xs.append(float(sv) if _num(sv) else float(m))
            f = harmonic_row_frequency(table, m, k)
            ys.append(f)
            if not np.isfinite(f):
                gaps.append(m)
    except WaveError as e:
        return TraceResult("missing", "%s of %s: %s" % (trace.analysis, trace.dataset, e))
    if len(gaps) == len(ys):
        return TraceResult("missing", "harmonic %d (n0 = %d) is in no member of the %s results of %s"
                           % (k, k, trace.analysis, trace.dataset))
    msg = ""
    if gaps:
        msg = "harmonic %d (n0 = %d) missing in %d of %d members of %s:%s" % (
            k, k, len(gaps), len(ys), trace.dataset, ",".join(table.member_label(m) or " #%d" % m for m in gaps))
    order = np.argsort(np.array(xs), kind="stable")
    w = Waveform(np.array(xs)[order], np.array(ys)[order], name=trace.label, unit="Hz",
                 xname=table.sweep_name or "member", xunit=table_sweep_unit(table))
    return TraceResult("ok", msg, [Curve(trace.dataset, None, "", w, w)], 1, None)


def sweep_unit(name):
    """Unit of a sweep variable known from its name alone: TEMP in °C; otherwise unknown ('')."""
    return "°C" if str(name or "").lower() in ("temp", "temper", "temperature") else ""


def table_sweep_unit(table):
    """Unit of the sweep variable of a table: the one found in its run's deck (table.sweep_unit: V or A for a
    swept independent source, see results.collect), else the name rule of sweep_unit."""
    return getattr(table, "sweep_unit", "") or sweep_unit(table.sweep_name)


def derived_table(table, spec):
    """Table of a swept table against its sweep variable: x = the sweep values (member index when they are not
    numbers), xname = the sweep name; every signal holds one value per member, sorted by x.

    spec 'points': the members hold one x point each (single_point_members), the value is that point; the x of
    the base table (e.g. hertz) becomes a column. spec 'at=<x>': the value at x of each member by linear
    interpolation (real and imaginary parts separately; NaN outside the member's x range), as value(w, x).
    The analysis of the result is '<base analysis>@<spec>'."""
    n = table.n_members()
    if n < 1:
        raise WaveError("table %s holds no data" % table.analysis)
    at = None
    if spec == "points":
        if not single_point_members(table):
            raise WaveError("%s: not every member holds exactly one point" % table.analysis)
    elif spec.startswith("at="):
        at = float(spec[3:])
    else:
        raise WaveError("unknown derived table %r" % spec)
    xs = np.array([float(_sweep_value(table, m)) if _num(_sweep_value(table, m)) else float(m) for m in range(n)])
    order = np.argsort(xs, kind="stable")
    cols = collections.OrderedDict()
    if at is None:
        cols[table.xname] = np.array([float(table.x(m)[0]) for m in range(n)])
    for name in table.names:
        vals = []
        for m in range(n):
            w = _signal_wave(table, name, m)
            if at is None:
                vals.append(w.y[0])
            elif w.x.size and w.x[0] <= at <= w.x[-1]:
                y = np.asarray(w.y)
                v = np.interp(at, w.x, y.real) + (1j * np.interp(at, w.x, y.imag) if np.iscomplexobj(y) else 0.0)
                vals.append(v)
            else:
                vals.append(np.nan)
        cols[name] = np.asarray(vals)[order]
    units = dict(table.units)
    if at is None:
        units[table.xname] = table.xunit
    xname = table.sweep_name or "member"
    from ...results.dataset import ResultTable
    return ResultTable.from_arrays("%s@%s" % (table.analysis, spec), xname, table_sweep_unit(table), xs[order],
                                   cols, units=units)


def single_point_members(table):
    """True for a swept table whose every member holds exactly one x point (e.g. .AC POI 1 f SWEEP vg ...):
    such a table is shown as value against the sweep variable. Stops at the first member with more points."""
    n = table.n_members()
    if n < 2:
        return False
    for m in range(n):
        if table.x(m).size != 1:
            return False
    return True


# ============================================================================ two-port noise (.LIN noisecalc=1)
NOISE_CIRCLE_FORMULA = ("F(Γs) = Fmin + 4·rn·|Γs − Γopt|²/((1 − |Γs|²)·|1 + Γopt|²), rn = Rn/z0; circle of "
                        "constant F_i: N_i = (F_i − Fmin)·|1 + Γopt|²/(4·rn), centre Γopt/(1 + N_i), radius "
                        "√(N_i·(N_i + 1 − |Γopt|²))/(1 + N_i); F as power ratios")


def noise_factor(gs, fmin, rn, gopt):
    """Noise factor (ratio) of a two-port at source reflection gs:
    F = Fmin + 4·rn·|Γs − Γopt|² / ((1 − |Γs|²)·|1 + Γopt|²), rn = Rn/z0 (z0 the reference of the Γ values)."""
    gs = np.asarray(gs, dtype=np.complex128)
    return fmin + 4.0 * rn * np.abs(gs - gopt) ** 2 / ((1.0 - np.abs(gs) ** 2) * abs(1.0 + gopt) ** 2)


def noise_circles(fmin, rn, gopt, levels_db=(0.25, 0.5, 1.0, 2.0), npts=361):
    """Constant-noise-figure circles in the source-reflection (Γs) plane.

    fmin: minimum noise factor as a ratio (NFMIN of .LIN); rn = Rn/z0; gopt: complex Γopt; levels_db: NF above
    NFmin in dB, i.e. F_i = Fmin·10^(level/10). For each level
        N_i = (F_i − Fmin)·|1 + Γopt|² / (4·rn),
        centre C_i = Γopt / (1 + N_i),   radius r_i = √(N_i·(N_i + 1 − |Γopt|²)) / (1 + N_i),
    the locus of noise_factor(Γs) = F_i. Returns [(level_db, F_i, centre, radius, points)] with `points` the
    complex circle sampled at npts angles (clipped to nothing when r_i is not real)."""
    out = []
    gopt = complex(gopt)
    if not (np.isfinite(fmin) and np.isfinite(rn) and rn > 0 and np.isfinite(gopt.real) and np.isfinite(gopt.imag)):
        return out
    for lv in levels_db:
        fi = float(fmin) * 10.0 ** (float(lv) / 10.0)
        n = (fi - fmin) * abs(1.0 + gopt) ** 2 / (4.0 * rn)
        rad2 = n * (n + 1.0 - abs(gopt) ** 2)
        if rad2 < 0:
            continue
        c = gopt / (1.0 + n)
        r = math.sqrt(rad2) / (1.0 + n)
        th = np.linspace(0.0, TWO_PI, int(npts))
        out.append((float(lv), fi, c, r, c + r * np.exp(1j * th)))
    return out


LNA_PREFIX = "lna:"
# key -> (label, unit or None for the sweep unit); see lna_summary
LNA_ITEMS = (("nfmin_db", "min NFmin [dB10]", "dB"), ("at", "{x} at min NFmin", None),
             ("nf_db", "NF at min NFmin [dB10]", "dB"), ("rn", "Rn at min NFmin", "Ω"),
             ("gopt_mag", "|Γopt| at min NFmin", ""))


# preferred stored form of a role for plotting: the linear/plain one first, then the dB form (shown as written)
_ROLE_ORDER = ("plain", "mag", "real", "db")


def lna_names(table):
    """{role: stored name} of the .LIN noise signals present in a table (nfmin, nf, rn, gamma_opt, g_as, s21db,
    s21), in either form (linparams: plain names of the 2008 guide, or the observed nfmin(db, gamma_op(mag ...).
    The stored name is the one to plot; its meaning is read through linparams.quantity, never from the name."""
    out = {}
    for role in ("nfmin", "nf", "rn", "gamma_opt", "g_as"):
        fm = LP.forms(table, role)
        for cls in _ROLE_ORDER + tuple(fm):
            if cls in fm:
                out[role] = fm[cls]
                break
    for role, cands in (("s21db", ("s21(db)", "s(2,1)(db)", "s21(db", "s(2,1)(db")), ("s21", ("s21", "s(2,1)"))):
        for c in cands:
            st = table.resolve(c)
            if st is not None:
                out[role] = st
                break
    return out


def gamma_opt_source(table):
    """(trace source of the complex Γopt for a Smith chart, None) or (None, message). The source is the stored
    plain complex signal (guide form) or 'gamma_opt', built by linparams from magnitude and phase (or real and
    imaginary part); with only |Γopt| stored the message names the stored signal and the probes to add."""
    fm = LP.forms(table, "gamma_opt")
    if not fm:
        return None, "gamma_opt is not in the %s results: add .PROBE AC %s" % (table.analysis,
                                                                              LP.probes_for("gamma_opt"))
    if table.n_members() == 0:
        return None, "the %s results hold no data" % table.analysis
    try:
        LP.quantity(table, "gamma_opt", 0)
    except LP.LinFormError as e:
        return None, str(e)
    if "plain" in fm and table.wave(fm["plain"], 0).is_complex:
        return fm["plain"], None
    return "gamma_opt", None


def noise_params(table, member, f):
    """(fmin as a power ratio, Rn in ohms, complex Γopt, frequency) of a .LIN noise table at frequency f of a
    member, from either stored form (linparams.quantity); values interpolated linearly in frequency (real and
    imaginary part of Γopt) when the member holds several points, else its one point. Raises LinFormError
    (MagnitudeOnlyError when only |Γopt| is stored) or WaveError."""
    vals = []
    for base in ("nfmin", "rn", "gamma_opt"):
        w = LP.quantity(table, base, member)
        y = np.asarray(w.y)
        if w.x.size == 1:
            vals.append(y[0])
        else:
            vals.append(np.interp(f, w.x, y.real) + (1j * np.interp(f, w.x, y.imag) if np.iscomplexobj(y) else 0.0))
    x = table.x(member)
    f = float(x[0]) if x.size == 1 else float(f)
    return float(np.real(vals[0])), float(np.real(vals[1])), complex(vals[2]), f


def lna_summary(table):
    """Minimum of NFmin over every point of a .LIN noise table (all members and frequencies) and the values at
    that point: {'nfmin_db', 'at', 'at_name', 'at_unit', 'member', 'freq', 'nf_db', 'rn', 'gopt_mag'}; a value
    whose signal is missing is None. 'at' is the sweep value of the member (swept table) or the frequency
    (unswept). NFMIN and NF are read as power ratios through linparams.quantity (from the plain ratio or the
    observed nfmin(db form alike) and shown as 10·log10. Raises WaveError without nfmin."""
    names = lna_names(table)
    if "nfmin" not in names:
        raise WaveError("no nfmin in the %s results: add .PROBE AC nfmin (the noise-figure entry adds it)"
                        % table.analysis)
    best = None
    for m in range(table.n_members()):
        w = LP.quantity(table, "nfmin", m)
        y = np.asarray(w.y, dtype=np.float64)
        if not np.any(np.isfinite(y)):
            continue
        i = int(np.nanargmin(y))
        if best is None or y[i] < best[0]:
            best = (float(y[i]), m, i, float(w.x[i]))
    if best is None:
        raise WaveError("nfmin holds no finite value")
    fmin, m, i, f = best
    swept = table.n_members() > 1

    def at(role, fn, get=LP.quantity):
        if role not in names:
            return None
        v = get(table, role, m).y[i]
        return fn(v)
    out = {"nfmin_db": 10.0 * math.log10(fmin) if fmin > 0 else float("nan"), "member": m, "freq": f,
           "at": float(_sweep_value(table, m)) if swept and _num(_sweep_value(table, m)) else (float(m) if swept else f),
           "at_name": (table.sweep_name or "member") if swept else "frequency",
           "at_unit": table_sweep_unit(table) if swept else "Hz",
           "nf_db": at("nf", lambda v: 10.0 * math.log10(abs(v)) if abs(v) > 0 else float("nan")),
           "rn": at("rn", lambda v: float(np.real(v))),
           "gopt_mag": at("gamma_opt", lambda v: float(abs(v)), LP.magnitude)}
    return out


def _lna_rows(key, ctx, analysis, runs):
    """One row per run whose table holds nfmin (the other runs are left out; with none, an error row each)."""
    rows = []
    unit = dict((k, u) for k, _, u in LNA_ITEMS).get(key, "")
    with_nf = [r for r in runs if ctx.table(r, analysis) is not None and "nfmin" in lna_names(ctx.table(r, analysis))]
    for run in (with_nf or runs):
        table = ctx.table(run, analysis)
        r = MeasureRow(run, None, "", None, None)
        if table is None:
            r.error = "no %s results in %s" % (analysis, run)
        else:
            try:
                s = lna_summary(table)
                v = s.get(key)
                if v is None:
                    hint = {"nf_db": "nf", "rn": "rn", "gopt_mag": "gamma_opt(m)"}.get(key, key)
                    r.error = "%s is not in the results: add .PROBE AC %s" % (hint, hint)
                else:
                    r.value, r.unit = float(v), (s["at_unit"] if unit is None else unit)
            except WaveError as e:
                r.error = str(e)
        rows.append(r)
    return rows


# ============================================================================ harmonic balance
def hb_reconstruct(f, a, periods=2.0, npts=None):
    """Time signal of complex harmonics: x(t) = Re Σ_k A_k·exp(j·2π·f_k·t), the DC term (f = 0) taken once.

    A_k are taken as PEAK amplitudes (a cosine of amplitude |A_k| and phase arg A_k at f_k); this is the only
    place of that assumption, correct it here if the simulator's convention differs. t covers `periods`
    periods of the lowest non-zero frequency. Returns (t, x).
    """
    f = np.asarray(f, dtype=np.float64)
    a = np.asarray(a, dtype=np.complex128)
    pos = f[f > 0]
    if pos.size == 0:
        raise WaveError("time reconstruction needs at least one non-zero frequency")
    f1 = float(pos.min())
    if npts is None:
        npts = int(min(20000, max(400, 40 * periods * float(f.max()) / f1)))
    t = np.linspace(0.0, periods / f1, int(npts))
    x = np.zeros(t.size)
    for fk, ak in zip(f, a):
        if not np.isfinite(fk) or not np.isfinite(ak):
            continue
        x += np.real(ak * np.exp(1j * TWO_PI * fk * t))
    return t, x


def hb_reconstruct_wave(w, periods=2.0):
    t, x = hb_reconstruct(w.x, w.y, periods)
    return Waveform(t, x, name="time(%s)" % w.name, unit=w.unit, xname="time", xunit="s")


_TONE_COLUMN = re.compile(r"^([nf])(\d+)$")


def harmonic_index_column(table, name):
    """True for an index column n<k> / f<k> (results.postfile.is_index_column) of a table of a harmonic kind
    (model.HARMONIC_KINDS). The browser does not list these as signals (they are table facts: harmonic_summary);
    they stay in the table, so expressions such as `f0` still evaluate. Tables of other kinds are unaffected."""
    return table is not None and analysis_base(table.analysis) in HARMONIC_KINDS and is_index_column(name)


def _index_value(table, stored, m, known, load, largest):
    """One member's value of an index column: from the reader (known list), else from the block when it is in memory
    or load=True; the first row, or the largest finite value with largest=True. nan when not known."""
    v = known[m] if known is not None and m < len(known) else None
    if v is None and (load or getattr(table._blocks[m], "_x", None) is not None):
        try:
            y = np.real(table.wave(stored, m).y)
            y = y[np.isfinite(y)] if largest else y
            if y.size:
                v = float(y.max()) if largest else float(y[0])
        except WaveError:
            v = None
    return float("nan") if v is None else float(v)


def _tone_columns(table):
    """{tone k: {'n': stored name of n<k>, 'f': stored name of f<k>}} of a table's index columns, in tone order."""
    tones = collections.OrderedDict()
    for name in table.names:
        m = _TONE_COLUMN.match(canonical_name(name))
        if m:
            tones.setdefault(int(m.group(2)), {})[m.group(1)] = name
    return collections.OrderedDict((k, tones[k]) for k in sorted(tones))


def harmonic_tones(table, load=False):
    """[(k, f<k> per sweep member or None, highest n<k> per member or None)] for every tone k of a harmonic table
    (kind in model.HARMONIC_KINDS with index columns n<k> f<k>), in tone order; None for another table. f<k> is the
    value of the first row (the same in every row, observed); n<k> the largest value of the column. Sources in this
    order: the reader's info['index_values'] / info['index_max'] (read at open), a block already in memory, and with
    load=True the block itself (a lazy load of that member); nan where not known."""
    if table is None or analysis_base(table.analysis) not in HARMONIC_KINDS:
        return None
    n = table.n_members()
    if n == 0:
        return None
    info = getattr(table, "info", None)
    info = info if isinstance(info, dict) else {}
    first, largest = info.get("index_values") or {}, info.get("index_max") or {}
    tones = _tone_columns(table)
    out = []
    for k in sorted(tones):
        fn, nn = tones[k].get("f"), tones[k].get("n")
        fv = [_index_value(table, fn, j, first.get(fn), load, False) for j in range(n)] if fn else None
        nv = [_index_value(table, nn, j, largest.get(nn), load, True) for j in range(n)] if nn else None
        out.append((k, fv, nv))
    return out


def harmonic_f0(table, load=False):
    """f0 column of a harmonic table -> [f0 per sweep member] (nan where not known), or None when the table is not of
    a kind in model.HARMONIC_KINDS or has no f0 column (harmonic_tones). f0 is the fundamental: the oscillation
    frequency of .HBOSC and .SNOSC (postfile O7, O8), the tone frequency of .HB."""
    for k, fv, _ in harmonic_tones(table, load) or []:
        if k == 0 and fv is not None:
            return fv
    return None


F0_MEANING = "f0 is the fundamental: the oscillation frequency of .HBOSC / .SNOSC, the first tone of .HB"


def harmonic_summary(table, load=False):
    """(short text, tooltip text) of the index columns of a harmonic table (harmonic_tones), or None. Per tone k: one
    frequency value (or the same in every member) 'f0 = 1 GHz', different values per member 'f0 per member:
    990 MHz … 1.01 GHz' (tooltip only), and the highest harmonic index 'highest harmonic index n0 = 87'. Short text:
    the single frequencies, '… · 87 harmonics' for a single tone; tooltip: one line per tone and the meaning of f0."""
    tones = harmonic_tones(table, load)
    if not tones:
        return None
    short, lines = [], []
    nmax_single = None
    for k, fv, nv in tones:
        parts = []
        if fv is not None:
            fin = [v for v in fv if np.isfinite(v)]
            if fin:
                lo, hi = min(fin), max(fin)
                n = len(fv)
                over = ("all %d members" % n) if len(fin) == n else \
                    ("the %d of %d members where it is known" % (len(fin), n))
                if lo == hi:
                    txt = "f%d = %s" % (k, fmt(lo, "Hz", 6))
                    short.append(txt)
                    parts.append(txt + ("" if n == 1 else " (the same in %s)" % over))
                else:
                    parts.append("f%d per member: %s … %s (over %s)" % (k, fmt(lo, "Hz", 6), fmt(hi, "Hz", 6), over))
        if nv is not None:
            fin = [v for v in nv if np.isfinite(v)]
            if fin:
                nmax_single = int(round(max(fin)))
                parts.append("highest harmonic index n%d = %d" % (k, nmax_single))
        if parts:
            lines.append(", ".join(parts))
    if not lines:
        return None
    text = ", ".join(short)
    if len(tones) == 1 and nmax_single is not None and text:
        text += " · %d harmonics" % nmax_single
    if any(fv is not None for _, fv, _ in tones):
        lines.append(F0_MEANING + ("; f1, f2 … the further tones" if len(tones) > 1 else ""))
    return text, "\n".join(lines)


# ---------------------------------------------------------------------------- frequency of a harmonic vs the sweep
def frequency_action_text(table):
    """Menu text of the frequency-vs-sweep action of a table, 'Plot Frequency vs <sweep name>…' ('… vs Sweep…' when the
    sweep has no name), or None when it is not offered: a table of a kind in model.HARMONIC_KINDS with the harmonic
    index column n0 and at least 2 sweep members (an unswept table shows f0 in its tree text)."""
    if table is None or analysis_base(table.analysis) not in HARMONIC_KINDS or table.n_members() < 2:
        return None
    if "n" not in _tone_columns(table).get(0, {}):
        return None
    return "Plot Frequency vs %s…" % (table.sweep_name or "Sweep")


def highest_harmonic(table, load=True):
    """Highest harmonic index of tone 0 over all sweep members (the largest n0, harmonic_tones; with load=True a
    member whose largest n0 the reader did not see at open is loaded), or None when not known."""
    for k, _, nv in harmonic_tones(table, load) or []:
        if k == 0 and nv is not None:
            fin = [v for v in nv if np.isfinite(v)]
            return int(round(max(fin))) if fin else None
    return None


def harmonic_row_frequency(table, member, k):
    """Frequency of harmonic k of tone 0 in one sweep member: the x (HERTZ) value of the first row whose n0 equals k
    and whose further tone indices n1, n2 … (multi-tone tables) are 0; nan when the member has no such row. Reads the
    member's block (a lazy load when it is not in memory). For a single-tone table this is k·f0 as written."""
    cols = _tone_columns(table)
    if "n" not in cols.get(0, {}):
        raise WaveError("table %s has no harmonic index column n0" % table.analysis)
    x = np.asarray(table.x(member), dtype=np.float64)
    sel = np.isclose(np.real(table.wave(cols[0]["n"], member).y), float(k), rtol=0.0, atol=1e-6)
    for j, c in cols.items():
        if j != 0 and "n" in c:
            sel &= np.isclose(np.real(table.wave(c["n"], member).y), 0.0, rtol=0.0, atol=1e-6)
    hit = np.flatnonzero(sel[:x.size])
    return float(x[hit[0]]) if hit.size else float("nan")


def frequency_readout(k, series, sweep_name, sweep_unit="", multi=None):
    """Status text of the frequency of harmonic k over the sweep: 'H2: 2 GHz at vcont = 0 V … 2.32 GHz at vcont =
    800 mV (range 320 MHz)', the lowest and the highest frequency and the sweep values where they occur (the first
    such point in series order on ties). series: [(run, sweep values, frequencies)]; with multi (default: more than
    one series) the run name follows each point. Non-finite frequencies (members without harmonic k) are left out."""
    pts = []
    for run, xs, ys in series:
        for x, y in zip(np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)):
            if np.isfinite(y):
                pts.append((float(y), float(x), run))
    if not pts:
        return "H%d: no frequency found" % k
    lo = min(pts, key=lambda p: p[0])
    hi = max(pts, key=lambda p: p[0])
    multi = len(series) > 1 if multi is None else bool(multi)

    def at(p):
        return "%s at %s = %s%s" % (fmt(p[0], "Hz", 6), sweep_name or "member", fmt(p[1], sweep_unit, 4),
                                    (" (%s)" % p[2]) if multi else "")
    return "H%d: %s … %s (range %s)" % (k, at(lo), at(hi), fmt(hi[0] - lo[0], "Hz", 4))


def harmonic_index(f, fq):
    """(list index nearest to fq, k = f/f1 with f1 the lowest non-zero frequency, or None)."""
    f = np.asarray(f, dtype=np.float64)
    if f.size == 0:
        return -1, None
    i = int(np.nanargmin(np.abs(f - fq)))
    pos = f[f > 0]
    k = float(f[i] / pos.min()) if pos.size else None
    return i, k


# ============================================================================ phase noise
def jitter_expression(signal, f1, f2, f0):
    """Calculator expression of the RMS jitter from a phase-noise curve L(f) in dBc/Hz over f1 … f2:
    (1/(2π·f0))·sqrt(2·∫10^(L/10) df), integrated by wavemath psd2rms (power law between points)."""
    q = signal if _plain_name(signal) else "'%s'" % signal.replace("'", "")
    return "sqrt(2)*psd2rms(10^(%s/10), %s, %s)/(2*pi*%s)" % (q, _g(f1), _g(f2), _g(f0))


JITTER_FORMULA = "σ_t = (1/(2π·f0))·√(2·∫ 10^(L(f)/10) df), L in dBc/Hz, power-law interpolation between points"


def _g(v):
    return "%.12g" % float(v)


def expression_name(name):
    """A stored signal name as the viewer inserts it into an expression: the display form (`v(op` -> `v(op)`,
    dataset.display_name), quoted ('v(out)#2') when it is not a plain name(args) reference of the calculator."""
    d = display_name(name)
    return d if _plain_name(d) else "'%s'" % d.replace("'", "")


def _plain_name(s):
    return re.match(r"^[A-Za-z_][A-Za-z0-9_.]*(\([^()']*\))?$", s) is not None


def concat_nan(curves):
    """One (x, y) of all curves joined with NaN separators (a family bundle drawn as one item)."""
    if not curves:
        return np.zeros(0), np.zeros(0)
    xs, ys = [], []
    nan = np.array([np.nan])
    for c in curves:
        xs.append(c.x)
        ys.append(c.y)
        xs.append(nan)
        ys.append(nan)
    return np.concatenate(xs[:-1]), np.concatenate(ys[:-1])


def parse_indices(text, n):
    """Member indices from '0, 3, 5-9' (ranges inclusive, 0-based) -> sorted list within 0 … n-1.

    Raises ValueError naming the bad token."""
    out = set()
    for tok in re.split(r"[,\s]+", (text or "").strip()):
        if not tok:
            continue
        m = re.match(r"^(\d+)\s*(?:-|:|\.\.)\s*(\d+)$", tok)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out.update(range(min(a, b), max(a, b) + 1))
        elif tok.isdigit():
            out.add(int(tok))
        else:
            raise ValueError("member index %r is not a number or a range such as 5-9" % tok)
    return sorted(k for k in out if 0 <= k < n)


def select_by_values(text, values):
    """Members whose sweep value is listed ('27, 85') or inside a range ('0..50'); SPICE suffixes allowed."""
    from ...units import parse_eng
    picks = set()
    vals = [float(v) if _num(v) else None for v in values]
    for tok in [t.strip() for t in (text or "").split(",") if t.strip()]:
        if ".." in tok:
            a, b = [parse_eng(x) for x in tok.split("..", 1)]
            lo, hi = min(a, b), max(a, b)
            picks.update(k for k, v in enumerate(vals) if v is not None and lo - 1e-12 * abs(lo) <= v <= hi + 1e-12 * abs(hi))
        else:
            q = parse_eng(tok)
            cands = [(abs(v - q), k) for k, v in enumerate(vals) if v is not None]
            if cands:
                d, k = min(cands)
                if d <= 1e-9 * max(1.0, abs(q)):
                    picks.add(k)
                else:
                    raise ValueError("no member has the value %s" % tok)
    return sorted(picks)


# ============================================================================ readouts
def value_at(curve, xq, logx=False):
    """Display y of a curve at x = xq: linear interpolation (in log x on log axes), NaN outside the data."""
    x, y = curve.x, curve.y
    if x.size == 0 or xq is None or not np.isfinite(xq):
        return float("nan")
    if x.size == 1:
        return float(y[0]) if abs(xq - x[0]) <= 1e-12 * max(1.0, abs(x[0])) else float("nan")
    if not curve.monotonic:
        i = int(np.nanargmin(np.abs(x - xq)))
        return float(y[i])
    if xq < x[0] or xq > x[-1]:
        return float("nan")
    if logx and xq > 0:
        return float(_core.interp_logx(x, y, xq))
    i = int(np.searchsorted(x, xq, side="right")) - 1          # O(log n): hover on 1 M points stays cheap
    i = min(max(i, 0), x.size - 2)
    x0, x1 = x[i], x[i + 1]
    if x1 == x0:
        return float(y[i + 1])
    return float(y[i] + (xq - x0) / (x1 - x0) * (y[i + 1] - y[i]))


def nearest_sample(curve, xq):
    """Index of the sample nearest to xq (by x), -1 if none."""
    if curve.x.size == 0 or xq is None:
        return -1
    if curve.monotonic:
        i = int(np.searchsorted(curve.x, xq))
        cand = [k for k in (i - 1, i) if 0 <= k < curve.x.size]
        return min(cand, key=lambda k: abs(curve.x[k] - xq))
    d = np.abs(curve.x - xq)
    return int(np.nanargmin(d)) if np.any(np.isfinite(d)) else -1


def window_stats(curve, x0, x1, time_domain=False):
    """Min, Max, Pk-Pk (and Mean, RMS for real time-domain curves) over x0 … x1 with wavemath.

    Returns a dict (values None where not defined), or None when the window misses the data.
    """
    w = Waveform(curve.x, curve.y, unit=curve.unit, xname=curve.xname, xunit=curve.xunit,
                 xy=curve.xy, p=curve.p)
    out = {"min": None, "max": None, "pp": None, "mean": None, "rms": None}
    try:
        if curve.xy or not curve.monotonic:
            sel = (curve.x >= x0) & (curve.x <= x1) & np.isfinite(curve.y)
            if not np.any(sel):
                return None
            ys = curve.y[sel]
            out["min"], out["max"] = float(ys.min()), float(ys.max())
            out["pp"] = out["max"] - out["min"]
            return out
        c = _fn("clip")(w, x0, x1) if curve.x.size > 1 else w
        with np.errstate(all="ignore"):
            out["min"] = float(_fn("ymin")(c))
            out["max"] = float(_fn("ymax")(c))
            out["pp"] = float(_fn("pp")(c))
            if time_domain and not curve.is_complex:
                out["mean"] = float(_fn("average")(c))
                out["rms"] = float(_fn("rms")(c))
    except WaveError:
        return None
    return out


def envelope(curves, npts=None, logx=False):
    """Mean and mean ± 3σ across family members on a common x grid (statistics by x interpolation).

    The grid spans the overlap of the member x ranges with npts points (default: the longest member);
    σ is the sample standard deviation (ddof = 1). Returns (x, mean, lo, hi) or None.
    """
    cs = [c for c in curves if c.monotonic and c.x.size > 1]
    if len(cs) < 2:
        return None
    a = max(float(c.x[0]) for c in cs)
    b = min(float(c.x[-1]) for c in cs)
    if not a < b:
        return None
    n = int(npts or max(c.x.size for c in cs))
    n = max(2, min(n, 20000))
    grid = np.geomspace(a, b, n) if (logx and a > 0) else np.linspace(a, b, n)
    Y = np.empty((len(cs), n))
    for i, c in enumerate(cs):
        Y[i] = np.interp(grid, c.x, c.y)
    with np.errstate(all="ignore"):
        mean = np.nanmean(Y, axis=0)
        sd = np.nanstd(Y, axis=0, ddof=1)
    return grid, mean, mean - 3.0 * sd, mean + 3.0 * sd


# ============================================================================ measurements
class MeasureRow(object):
    __slots__ = ("run", "member", "mlabel", "sweep_name", "sweep_value", "value", "unit", "error", "sweep_unit")

    def __init__(self, run, member, mlabel, sweep_name, sweep_value, value=None, unit="", error="", sweep_unit=""):
        self.run, self.member, self.mlabel = run, member, mlabel
        self.sweep_name, self.sweep_value = sweep_name, sweep_value
        self.value, self.unit, self.error = value, unit, error
        self.sweep_unit = sweep_unit

    @property
    def ok(self):
        return self.value is not None and not self.error

    def text(self):
        if self.error:
            return "—"
        return fmt(self.value, self.unit, 6)


def evaluate_measure(expr, ctx, analysis, runs):
    """Evaluate a scalar expression on every member of `analysis` in each run -> [MeasureRow].
    An expression 'lna:<key>' is an LNA noise summary item (lna_summary, one row per run)."""
    if str(expr).startswith(LNA_PREFIX):
        return _lna_rows(str(expr)[len(LNA_PREFIX):], ctx, analysis, runs)
    rows = []
    for run in runs:
        table = ctx.table(run, analysis)
        if table is None:
            rows.append(MeasureRow(run, None, "", None, None, error="no %s results in %s" % (analysis, run)))
            continue
        n = table.n_members()
        for m in range(n):
            r = MeasureRow(run, m if n > 1 else None, table.member_label(m), table.sweep_name, _sweep_value(table, m),
                           sweep_unit=table_sweep_unit(table))
            try:
                v = evaluate(expr, table_resolver(table, m))
                if isinstance(v, Waveform):
                    r.error = "the result is a waveform, not a number"
                elif isinstance(v, complex):
                    r.value, r.unit = abs(v), ""
                else:
                    r.value, r.unit = float(v), getattr(v, "unit", "")
            except WaveError as e:
                r.error = str(e)
            rows.append(r)
    return rows


def _num(v):
    return isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool)


def plot_vs_sweep(rows, by_run):
    """(x, y, xname, xunit) of measurement rows: against the sweep value (one run, swept) or the run index."""
    ok = [r for r in rows]
    if not ok:
        raise WaveError("no values to plot")
    if not by_run and all(r.member is not None for r in ok):
        if all(_num(r.sweep_value) for r in ok):
            x = np.array([float(r.sweep_value) for r in ok])
        else:
            x = np.array([float(r.member) for r in ok])
        xname = ok[0].sweep_name or "member"
        xunit = ok[0].sweep_unit or sweep_unit(xname)
    else:
        runs = []
        for r in ok:
            if r.run not in runs:
                runs.append(r.run)
        x = np.array([float(runs.index(r.run)) for r in ok])
        xname, xunit = "run", ""
    y = np.array([r.value if r.ok else np.nan for r in ok], dtype=np.float64)
    order = np.argsort(x, kind="stable")
    return x[order], y[order], xname, xunit


# ============================================================================ statistics
def _finite(values):
    v = np.asarray([np.nan if x is None else x for x in values], dtype=np.float64).reshape(-1)
    return v[np.isfinite(v)], v


def fd_bins(values, maximum=200):
    """Number of bins by Freedman–Diaconis (h = 2·IQR·n^(-1/3)); sqrt(n) when IQR = 0; 1 … maximum."""
    v, _ = _finite(values)
    n = v.size
    if n < 2:
        return 1
    span = float(v.max() - v.min())
    if span <= 0:
        return 1
    q75, q25 = np.percentile(v, [75, 25])
    iqr = float(q75 - q25)
    if iqr <= 0:
        k = int(math.ceil(math.sqrt(n)))
    else:
        h = 2.0 * iqr * n ** (-1.0 / 3.0)
        k = int(math.ceil(span / h))
    return max(1, min(maximum, k))


def histogram(values, bins=None):
    """(edges, counts) of the finite values; bins default fd_bins. Counts sum to the number of finite values."""
    v, _ = _finite(values)
    if v.size == 0:
        return np.array([0.0, 1.0]), np.array([0])
    k = int(bins) if bins else fd_bins(v)
    lo, hi = float(v.min()), float(v.max())
    if lo == hi:
        d = abs(lo) * 1e-3 or 1e-12
        lo, hi = lo - d, hi + d
    counts, edges = np.histogram(v, bins=max(1, k), range=(lo, hi))
    return edges, counts


def summary(values):
    """n (finite), failed (NaN/None), mean, σ (ddof = 1), min, max, median."""
    v, allv = _finite(values)
    n = int(v.size)
    out = {"n": n, "failed": int(allv.size - n), "mean": None, "std": None, "min": None, "max": None,
           "median": None}
    if n:
        out.update(mean=float(v.mean()), min=float(v.min()), max=float(v.max()), median=float(np.median(v)))
        out["std"] = float(v.std(ddof=1)) if n > 1 else 0.0
    return out


def spec_status(value, lo, hi):
    """True (pass), False (fail, also for a missing or failed measure), None (no spec): results.collect.check_spec,
    the one rule shared with the CSV export of the result library."""
    return {"pass": True, "fail": False}.get(check_spec(value, lo, hi))


def yield_of(values, lo, hi):
    """Fraction of all samples inside [lo, hi]; failed (NaN) samples count as fails. None without a spec."""
    if lo is None and hi is None:
        return None
    _, v = _finite(values)
    if v.size == 0:
        return None
    ok = np.isfinite(v)
    if lo is not None:
        ok &= v >= lo
    if hi is not None:
        ok &= v <= hi
    return float(np.count_nonzero(ok)) / v.size


def normal_counts(mean, std, n, binw, x):
    """Expected counts per bin of width binw of a normal distribution (for the overlay curve)."""
    x = np.asarray(x, dtype=np.float64)
    if not std or std <= 0:
        return np.zeros_like(x)
    return n * binw * np.exp(-0.5 * ((x - mean) / std) ** 2) / (std * math.sqrt(TWO_PI))


# ============================================================================ spectrum
def spectrum(w, n=0, window="hann", x1=None, x2=None, scale="dBV", nharm=9):
    """FFT readout of a time waveform (wavemath.fft) -> dict.

    Keys: f, y (in `scale`: 'dBV' = 20·log10 of the peak amplitude in V, 'dBc' relative to the fundamental,
    'linear' = peak amplitude), unit, f0, amp, harmonics [(h, f, amplitude)], thd_db, thd_pct, snr, sinad, enob,
    sfdr, window, n, fs. The fundamental is the largest bin outside the DC main lobe; harmonic h is the
    largest bin within the main lobe around h·f0 folded into 0 … fs/2 (the same rule as wavemath.thd).
    """
    with np.errstate(all="ignore"):
        spec = _fn("fft")(w, n, window, x1, x2)
    meta = spec.meta
    N, fs, L = meta["n"], meta["fs"], meta["lobe"]
    A = np.abs(spec.y)
    K = A.size - 1
    df = fs / N
    cand = A.copy()
    cand[:min(L, K) + 1] = -np.inf
    if not np.any(np.isfinite(cand)) or K <= L:
        raise WaveError("spectrum: the record is too short to hold a tone outside the DC bins")
    k0 = int(np.argmax(cand))
    amp = float(A[k0])
    harms = []
    for h in range(2, int(nharm) + 1):
        fh = math.fmod(h * k0 * df, fs)
        if fh > fs / 2:
            fh = fs - fh
        kh = min(K, int(round(fh / df)))
        lo, hi = max(0, kh - L), min(K, kh + L)
        kp = lo + int(np.argmax(A[lo:hi + 1]))
        harms.append((h, kp * df, float(A[kp])))
    out = {"f": spec.x, "spec": spec, "f0": k0 * df, "amp": amp, "harmonics": harms, "window": meta["window"],
           "n": N, "fs": fs, "unit": w.unit or "V"}
    for key, name in (("thd_db", "thd_db"), ("thd_pct", "thd"), ("snr", "snr"), ("sinad", "sinad"), ("enob", "enob"),
                      ("sfdr", "sfdr")):
        try:
            with np.errstate(all="ignore"):
                out[key] = float(_fn(name)(spec))
        except WaveError:
            out[key] = float("nan")
    with np.errstate(divide="ignore"):
        if scale == "dBc":
            out["y"] = 20.0 * np.log10(np.maximum(A, 1e-300) / amp) if amp > 0 else np.full(A.size, np.nan)
            out["yunit"] = "dBc"
        elif scale == "linear":
            out["y"] = A
            out["yunit"] = out["unit"]
        else:
            out["y"] = 20.0 * np.log10(np.maximum(A, 1e-300))
            out["yunit"] = "dB" + (out["unit"] if out["unit"] in ("V", "A") else "")
    return out


# ============================================================================ eye diagram
def eye_fold(x, y, period, offset=0.0, nui=1):
    """Fold y(x) into complete windows of nui·period starting at offset + k·nui·period.

    Returns (t, v, n_segments): t in 0 … nui·period, segments joined by NaN separators (one curve item).
    Only complete windows inside the data are used; window edges get interpolated end points.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    span = float(period) * int(nui)
    if not span > 0 or x.size < 2:
        return np.zeros(0), np.zeros(0), 0
    k0 = int(math.ceil((x[0] - offset) / span - 1e-9))
    k1 = int(math.floor((x[-1] - offset) / span + 1e-9))
    nseg = k1 - k0
    if nseg <= 0:
        return np.zeros(0), np.zeros(0), 0
    bounds = offset + span * np.arange(k0, k1 + 1)
    yb = np.interp(bounds, x, y)
    seg = np.floor((x - offset) / span).astype(np.int64)
    inner = (seg >= k0) & (seg < k1)
    t_in = x[inner] - offset - seg[inner] * span
    s_in = seg[inner] - k0
    keep = (t_in > 0) & (t_in < span)
    t_in, s_in, y_in = t_in[keep], s_in[keep], y[inner][keep]
    ks = np.arange(nseg)
    T = np.concatenate([np.zeros(nseg), t_in, np.full(nseg, span), np.full(nseg, np.inf)])
    S = np.concatenate([ks, s_in, ks, ks])
    V = np.concatenate([yb[:-1], y_in, yb[1:], np.full(nseg, np.nan)])
    order = np.lexsort((T, S))
    t, v = T[order], V[order]
    t[~np.isfinite(t)] = np.nan
    return t[:-1], v[:-1], nseg


def eye_metrics(x, y, period, offset=0.0, threshold=None):
    """Eye width and height of a data signal with unit interval `period`.

    Width: UI minus the spread (max − min) of the threshold crossings folded into one UI around their
    circular mean. Height: at the eye centre (half a UI from the crossing centre) ± 5 % UI, the lowest
    sample above the threshold minus the highest one below (0 when closed). Threshold default: (max + min)/2.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    T = float(period)
    if threshold is None:
        threshold = _core.mid_level(y)
    out = {"threshold": float(threshold), "width": float("nan"), "height": float("nan"), "jitter_pp": float("nan"),
           "center": float("nan"), "crossings": 0}
    if not T > 0 or x.size < 2:
        return out
    xc, _ = _core.crossings(x, y, threshold)
    out["crossings"] = int(xc.size)
    if xc.size == 0:
        return out
    ph = np.mod((xc - offset) / T, 1.0)
    ang = TWO_PI * ph
    c = math.atan2(float(np.mean(np.sin(ang))), float(np.mean(np.cos(ang)))) / TWO_PI
    dev = np.mod(ph - c + 0.5, 1.0) - 0.5
    spread = float(dev.max() - dev.min()) * T
    out["jitter_pp"] = spread
    out["width"] = max(0.0, T - spread)
    centre = c + 0.5
    out["center"] = float(np.mod(centre, 1.0)) * T
    k0 = int(math.ceil((x[0] - offset) / T)) - 1
    k1 = int(math.floor((x[-1] - offset) / T)) + 1
    u = np.linspace(-0.05, 0.05, 5)
    ts = (offset + (np.arange(k0, k1 + 1)[:, None] + centre + u[None, :]) * T).reshape(-1)
    ts = ts[(ts >= x[0]) & (ts <= x[-1])]
    if ts.size:
        v = np.interp(ts, x, y)
        hi, lo = v[v >= threshold], v[v < threshold]
        if hi.size and lo.size:
            out["height"] = max(0.0, float(hi.min() - lo.max()))
        else:
            out["height"] = 0.0
    return out


# ============================================================================ RF
def gamma_to_z(g, z0=50.0):
    """Impedance of a reflection coefficient: Z = z0·(1 + Γ)/(1 − Γ) (inf at Γ = 1)."""
    g = np.asarray(g, dtype=np.complex128)
    with np.errstate(all="ignore"):
        return z0 * (1.0 + g) / (1.0 - g)


def series_equiv(z, f):
    """('L', henry) for X > 0 or ('C', farad) for X < 0 of Z = R + jX at frequency f (Hz)."""
    x = float(np.imag(z))
    if not f or f <= 0 or not np.isfinite(x):
        return None, float("nan")
    w = TWO_PI * f
    if x >= 0:
        return "L", x / w
    return "C", -1.0 / (w * x)


SMITH_R = (0.2, 0.5, 1.0, 2.0, 5.0)
SMITH_X = (0.2, 0.5, 1.0, 2.0, 5.0)


def smith_grid(npts=361):
    """Smith-chart grid from closed forms -> (lines [(x, y)], labels [(text, x, y)]).

    Unit circle; constant-r circles centre (r/(1+r), 0), radius 1/(1+r); constant-x arcs centre (1, 1/x),
    radius 1/|x|, kept inside |Γ| <= 1; the real axis. Labels: r at Γ = (r−1)/(r+1), ±x at Γ = (jx−1)/(jx+1).
    """
    th = np.linspace(0, TWO_PI, npts)
    lines = [(np.cos(th), np.sin(th)), (np.array([-1.0, 1.0]), np.array([0.0, 0.0]))]
    labels = []
    for r in SMITH_R:
        c, rad = r / (1 + r), 1 / (1 + r)
        lines.append((c + rad * np.cos(th), rad * np.sin(th)))
        labels.append((("%g" % r), (r - 1) / (r + 1), 0.0))
    for xv in SMITH_X:
        for s in (1.0, -1.0):
            cy, rad = s / xv, 1.0 / xv
            px, py = 1 + rad * np.cos(th), cy + rad * np.sin(th)
            inside = px * px + py * py <= 1.0 + 1e-9
            px, py = np.where(inside, px, np.nan), np.where(inside, py, np.nan)
            lines.append((px, py))
            g = (1j * s * xv - 1) / (1j * s * xv + 1)
            labels.append((("%+gj" % (s * xv)).replace("+", "+" if s > 0 else ""), g.real, g.imag))
    return lines, labels


def polar_grid(rmax, n_circles=4, npts=241):
    """Polar grid: circles at nice radii up to rmax and spokes every 30° -> (lines, labels, outer radius)."""
    if not rmax or not np.isfinite(rmax) or rmax <= 0:
        rmax = 1.0
    step = _nice(rmax / n_circles)
    radii = step * np.arange(1, int(math.ceil(rmax / step)) + 1)
    th = np.linspace(0, TWO_PI, npts)
    lines, labels = [], []
    for r in radii:
        lines.append((r * np.cos(th), r * np.sin(th)))
        labels.append((fmt(r), r * math.cos(math.radians(80)), r * math.sin(math.radians(80))))
    R = float(radii[-1])
    for deg in range(0, 360, 30):
        a = math.radians(deg)
        lines.append((np.array([0.0, R * math.cos(a)]), np.array([0.0, R * math.sin(a)])))
        labels.append(("%d°" % (deg if deg <= 180 else deg - 360), 1.08 * R * math.cos(a), 1.08 * R * math.sin(a)))
    return lines, labels, R


def _nice(x):
    e = math.floor(math.log10(x))
    m = x / 10 ** e
    for k in (1, 2, 2.5, 5, 10):
        if m <= k:
            return k * 10 ** e
    return 10 ** (e + 1)


# ============================================================================ measure files
def _is_array(v):
    return isinstance(v, (list, tuple, np.ndarray))


def measure_matrix(ctx, specs=None, skip=("z0",)):
    """Rows of the Measures tab -> (runs, rows, mc).

    rows: [{name, unit, values: [float|None per run], min, max, lo, hi, status: [True/False/None per run]}]
    for scalar measures; mc: [{name, run, values (array), summary, yield, lo, hi}] for Monte Carlo measures
    (a scalar holding a sequence of samples).
    """
    specs = specs or {}
    runs = [lb for lb in ctx.labels() if any(k not in skip for k in ctx.datasets[lb].scalars)]
    names = []
    for ds in ctx.datasets.values():
        for k in ds.scalars:
            if k not in names and k not in skip:
                names.append(k)
    rows, mc = [], []
    for name in names:
        lo, hi, unit = (list(specs.get(name, (None, None, ""))) + [None, None, ""])[:3]
        vals, arr = [], False
        for lb in runs:
            v = ctx.datasets[lb].scalars.get(name, "absent")
            if isinstance(v, str) and v == "absent":
                vals.append("absent")
            elif _is_array(v):
                arr = True
                a = np.asarray(v, dtype=np.float64).reshape(-1)
                mc.append({"name": name, "run": lb, "values": a, "summary": summary(a), "yield": yield_of(a, lo, hi),
                           "lo": lo, "hi": hi, "unit": unit or getattr(v, "unit", "")})
                vals.append("mc")
            else:
                try:
                    f = None if v is None else float(v)
                except (TypeError, ValueError):
                    f = None
                vals.append(f if f is None or np.isfinite(f) else None)
        if arr and all(v in ("mc", "absent") for v in vals):
            continue
        nums = [v for v in vals if isinstance(v, float)]
        rows.append({"name": name, "unit": unit or "", "values": vals, "lo": lo, "hi": hi,
                     "min": min(nums) if nums else None, "max": max(nums) if nums else None,
                     "status": [spec_status(v, lo, hi) if not isinstance(v, str) else None for v in vals]})
    return runs, rows, mc


# ============================================================================ axes
_QUANTITY = collections.OrderedDict([
    ("V", "voltage"), ("A", "current"), ("s", "time"), ("Hz", "frequency"), ("dB", "magnitude"), ("dBV", "magnitude"),
    ("dBc", "magnitude"), ("°", "phase"), ("deg", "phase"), ("W", "power"), ("Ω", "resistance"), ("ohm", "resistance"),
    ("F", "capacitance"), ("H", "inductance"), ("S", "conductance"), ("°C", "temperature"), ("%", "ratio"),
    ("V²/Hz", "noise PSD"), ("V/√Hz", "noise density"), ("A²/Hz", "noise PSD"), ("A/√Hz", "noise density"),
    ("V/Hz^0.5", "noise density"), ("A/Hz^0.5", "noise density"), ("V/sqrt(Hz)", "noise density"),
    ("A/sqrt(Hz)", "noise density"), ("dBc/Hz", "phase noise"), ("dBm", "power"), ("dBA", "magnitude"),
])
_NO_PREFIX = ("dB", "dBV", "dBA", "dBc", "dBm", "dBc/Hz", "°", "deg", "%", "°C")


def quantity(unit, name=""):
    """Axis quantity of a unit ('V' -> 'voltage'); the x name for unknown units."""
    return _QUANTITY.get(unit, name or "")


def axis_title(units, vmax, name=""):
    """(title, factor): 'voltage (mV)' for units ['V'] and |values| up to vmax; 'mixed units: V, A' when mixed;
    the plain name and factor 1 without a unit ('vg', not 'vg (m)')."""
    units = [u for u in units if u is not None]
    if len(set(units)) > 1:
        return "mixed units: " + ", ".join(u or "1" for u in units), 1.0
    u = units[0] if units else ""
    q = quantity(u, name)
    if not u:                                       # no unit: no SI prefix either ('vg', ticks 0.3 … 0.9)
        return q, 1.0
    if u in _NO_PREFIX:
        return ("%s (%s)" % (q, u)) if q else u, 1.0
    f, p = si_scale(vmax)
    unit = p + u
    if not q:
        return (unit and "(%s)" % unit) or "", f
    return "%s (%s)" % (q, unit) if unit else q, f


_NF_NAMES = ("nf", "nfmin", "ssnf", "dsnf")
_GAIN_NAMES = ("g_as", "g_max", "g_msg", "g_tumax", "g_u")
_TRANSMISSION = re.compile(r"^s(?:(\d)(\d)|\((\d+),(\d+)\))(?:\(db\)?)?$")     # s21, s(2,1), s21(db), s21(db


def _is_gain_name(n):
    if n in _GAIN_NAMES:
        return True
    m = _TRANSMISSION.match(n)
    if not m:
        return False
    i, j = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    return int(i) != int(j)                         # S21, S12: transmission gain; S11, S22 are reflections


def _title_name(s):
    """Canonical name for strip_title: a .LIN / scalar name in a plain, dB or magnitude form counts as its base
    (nfmin(db -> nfmin, g_as(mag -> g_as); others as they are."""
    n = canonical_name(s)
    ln = LP.parse_name(n) if n else None
    if ln is not None and ln.cls in ("plain", "db", "mag") and not _TRANSMISSION.match(n):
        return ln.base
    return n


def strip_title(sources, units):
    """Left-axis title of a strip from what it shows, or None for the unit rule of axis_title: 'noise figure (dB)'
    when every trace is a noise figure (nf nfmin ssnf dsnf) in dB, 'gain (dB)' when every trace is a gain (g_as
    g_max g_msg g_tumax g_u, or a transmission S-parameter S21/S12) in dB. sources: the signal names ('' for a
    trace that is not a plain signal, e.g. an X-Y trace: then None)."""
    names = [_title_name(s) for s in sources]
    if not names or not all(names) or list(units) != ["dB"]:
        return None
    if all(n in _NF_NAMES for n in names):
        return "noise figure (dB)"
    if all(_is_gain_name(n) for n in names):
        return "gain (dB)"
    return None


def is_time_axis(xname, xunit):
    return xunit == "s" or (xname or "").lower() == "time"


def is_freq_axis_name(xname, xunit):
    return (xunit or "").lower() == "hz" or "freq" in (xname or "").lower() or (xname or "").lower() == "hertz"
