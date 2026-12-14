"""
analyses.py -- data-driven registry of HSPICE analyses (no Qt).

Each analysis is an AnalysisDef with a list of Fields; the GUI builds its forms from them and
the deck writer calls emit() / validate(). Syntax follows the HSPICE reference extract
(cmdref E-2010.12 / sa B-2008.09, page numbers in the help texts). Statements, options or
fields whose syntax could not be confirmed there are marked `unchecked=True` with a note;
unchecked_report() lists them for the engineer.

An analysis entry is any object with `type`, `enabled`, `values` (dict field -> text) and
`sweep` (Sweep or None); setup.AnalysisEntry is the stored form.
"""
import re
from dataclasses import dataclass, field

from .units import parse_eng

__all__ = [
    "Field", "AnalysisDef", "Sweep", "Context", "REGISTRY", "get", "defs", "default_values",
    "emit", "validate", "unchecked_report", "analysis_keywords", "PROBE_TEMPLATES",
    "MEASURE_TEMPLATES", "SOURCE_TEMPLATES", "SOURCE_TEMPLATES_NOTE", "rf_notes", "RF_ENGINE", "PROBE_KEYWORDS", "MEASURE_KEYWORDS", "keyword_providers",
    "HARMONIC_PROBE_KEYWORDS",
    "sweep_tokens", "format_freqsweep", "monte_is_plain", "SWEEP_TYPES", "notes", "number_problem",
    "mode_excluded_fields", "LIN_KEYS", "splits_repeats",
]

SWEEP_TYPES = ("LIN", "DEC", "OCT", "POI", "STEP")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NAME = re.compile(r"^[A-Za-z][^\s()=,'\"]*$")
_OUTVAR = re.compile(r"^[A-Za-z][A-Za-z0-9_]*\(\s*[^()\s][^()]*\)(\([A-Za-z]+\))?(\[[-+0-9, ]+\])*$")
_INT = re.compile(r"^[+-]?\d+$")


# ======================================================================== data classes
@dataclass(frozen=True)
class Field:
    """One form field. kind: num int bool choice text node nodes outvar outvars vsource isource
    source element port param sweepvar freqsweep numlist.

    emit: 'pos' (value as is), 'kw' (KEYWORD=value), 'kwsp' (KEYWORD value), 'flag' (KEYWORD
    when true), 'none' (not written; used by the analysis' own rules). sep: separator of list values.
    """
    name: str
    label: str
    kind: str = "num"
    default: str = ""
    required: bool = False
    unit: str = ""
    choices: tuple = ()
    help: str = ""
    emit: str = "pos"
    keyword: str = ""
    sep: str = " "
    unchecked: bool = False
    unchecked_note: str = ""
    allow: tuple = ()               # outvar extras: 'element' (two-terminal element name), 'par' (par('...'))

    @property
    def kw(self):
        return self.keyword or self.name.upper()


@dataclass(frozen=True)
class AnalysisDef:
    key: str
    label: str
    tab: str                        # 'main' | 'rf'
    statement: str                  # e.g. '.TRAN'
    fields: tuple
    sweep_kinds: tuple = ("none",)  # subset of none, param, data, monte
    requires: tuple = ()            # tuple of alternative groups, e.g. (('HB', 'HBOSC'),)
    probe_keyword: str = ""
    measure_keyword: str = ""
    outputs_hint: str = ""
    help: str = ""
    unchecked: bool = False
    unchecked_note: str = ""
    single: bool = False            # HSPICE runs only one of these per simulation
    needs_ports: bool = False       # needs P (port) elements in the netlist
    default_probes: tuple = ()      # ((keyword, expressions), ...) added with a new entry (GUI, selfcheck)
    sweep_labels: tuple = ()        # ((kind, label), ...) overriding the sweep-kind labels of the form

    def field(self, name):
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError("%s has no field %r" % (self.key, name))


@dataclass
class Sweep:
    """Second sweep of an analysis (the `SWEEP ...` clause).

    kind 'none' | 'param' (var + LIN/DEC/OCT/POI np start stop, POI values, or STEP start stop step)
    | 'data' (a .DATA block name) | 'monte' (count [+ firstrun], or an explicit list text).
    """
    kind: str = "none"
    var: str = ""
    type: str = "LIN"
    start: str = ""
    stop: str = ""
    step: str = ""          # points for LIN/DEC/OCT, increment for STEP
    values: str = ""        # POI list
    data: str = ""
    count: str = ""
    firstrun: str = ""
    list: str = ""

    def to_json(self):
        return {k: getattr(self, k) for k in ("kind", "var", "type", "start", "stop", "step", "values",
                                              "data", "count", "firstrun", "list")}

    @classmethod
    def from_json(cls, d):
        if not isinstance(d, dict):
            return None
        s = cls()
        for k in s.to_json():
            if k in d and d[k] is not None:
                setattr(s, k, str(d[k]))
        return s


@dataclass
class Context:
    """What emit/validate may look at besides the entry itself."""
    entries: list = field(default_factory=list)     # all analysis entries of the setup, in order
    netlist: object = None                          # netlist.Netlist or None
    extra_lines: str = ""
    monte_chunk: tuple = None                       # (firstrun, count) of a split run, or None
    params: tuple = ()                              # names of the tool's design variables and corner parameters


# ======================================================================== field helpers
def _num(name, label, default="", required=False, unit="", help="", emit="pos", keyword="", **kw):
    return Field(name, label, "num", default, required, unit, (), help, emit, keyword, **kw)


def _kwnum(name, label, help="", unit="", keyword="", **kw):
    return Field(name, label, "num", "", False, unit, (), help, "kw", keyword, **kw)


def _kwint(name, label, help="", keyword="", **kw):
    return Field(name, label, "int", "", False, "", (), help, "kw", keyword, **kw)


def _choice(name, label, choices, help="", emit="kw", keyword="", default="", required=False, **kw):
    return Field(name, label, "choice", default, required, "", tuple(choices), help, emit, keyword, **kw)


def _list_fields(sources_choices=("on", "off")):
    return (
        Field("listfreq", "List frequencies", "text", help="Frequencies whose per-device noise "
              "contributions are listed: none, all, or a list in parentheses, e.g. (1k 1meg).",
              emit="kw", keyword="LISTFREQ"),
        _kwint("listcount", "List count", "Number of largest contributors listed per frequency.",
               keyword="LISTCOUNT"),
        _kwnum("listfloor", "List floor", "Contributions below this value are not listed.",
               keyword="LISTFLOOR"),
        _choice("listsources", "List sources", sources_choices, "List the contribution of each noise "
                "source of a device.", keyword="LISTSOURCES"),
    )


_SWEEP_HELP = ("Frequency sweep: DEC/OCT points-per-decade/octave start stop, LIN points start stop, "
               "or POI number-of-points followed by the frequencies, e.g. 'DEC 10 1 1G' or "
               "'POI 3 1k 10k 100k'.")


def _fsweep(name="fsweep", label="Frequency sweep", default="DEC 10 1 1G", required=True, help=_SWEEP_HELP,
            emit="pos", keyword="", **kw):
    return Field(name, label, "freqsweep", default, required, "Hz", (), help, emit, keyword, **kw)


_WINDOWS = ("RECT", "BART", "HANN", "HAMM", "BLACK", "HARRIS", "GAUSS", "KAISER")


def _fft_fields(np_required, format_default_note):
    return (
        Field("output", "Output variable", "outvar", "v(out)", True, help="One output variable per "
              "statement: v(n), v(n1,n2), i(element), p(instance) or par('expression'), e.g. "
              "par('v(1) + v(2)')." , allow=("par",)),
        _kwnum("start", "Start", "Start of the window; default the start of the transient analysis.",
               unit="s", keyword="START"),
        _kwnum("stop", "Stop", "End of the window; default the transient stop time.", unit="s",
               keyword="STOP"),
        Field("np", "Points (NP)", "int", "1024" if np_required else "", np_required, "", (),
              "Number of points, a power of 2 (rounded up). Default 1024.", "kw", "NP"),
        _choice("format", "Format", ("NORM", "UNORM"), format_default_note, keyword="FORMAT"),
        _choice("window", "Window", _WINDOWS, "Window function; default RECT.", keyword="WINDOW"),
        _kwnum("alfa", "ALFA", "Window parameter for GAUSS and KAISER, 1..20; default 3.0.", keyword="ALFA"),
        _kwnum("freq", "Fundamental (FREQ)", "Fundamental frequency: harmonics and THD are listed.",
               unit="Hz", keyword="FREQ"),
        _kwnum("fmin", "FMIN", "Lowest frequency printed; default 1/T.", unit="Hz", keyword="FMIN"),
        _kwnum("fmax", "FMAX", "Highest frequency printed; default 0.5*NP*FMIN.", unit="Hz", keyword="FMAX"),
    )


# ======================================================================== registry
def _defs():
    D = []
    add = D.append

    # ---------------------------------------------------------------- main tab
    add(AnalysisDef(
        "OP", "Operating point", "main", ".OP",
        (
            _choice("format", "Report format", ("ALL", "BRIEF", "CURRENT", "DEBUG", "NONE", "VOLTAGE"),
                    "ALL: full report (voltages, currents, conductances, capacitances); BRIEF: one line "
                    "per element; CURRENT: voltages plus brief currents and power; DEBUG: non-converging "
                    "nodes; NONE: no printout; VOLTAGE: voltage table only. Default ALL.", emit="pos"),
            Field("times", "Times", "numlist", help="Optional time points at which an operating point "
                  "report is printed during the transient analysis, e.g. '10n 20n'.", unit="s"),
            Field("interpolation", "Interpolate", "bool", help="Interpolate the operating points at the "
                  "given times (except t=0).", emit="flag", keyword="INTERPOLATION"),
        ),
        single=True, outputs_hint=".lis, .op0 (with .OP), .ic0",
        help="Operating point.  Syntax: .OP format time format time... [interpolation]  [cmdref p.232]. "
             "Only one .OP per simulation."))

    add(AnalysisDef(
        "DC", "DC sweep", "main", ".DC",
        (
            Field("var1", "Sweep variable", "sweepvar", "", False, help="Independent source, parameter "
                  "name or TEMP. Leave empty for a pure DATA= or MONTE= sweep.", emit="none"),
            _choice("type1", "Sweep type", SWEEP_TYPES, "STEP: start stop increment; LIN: number of points; "
                    "DEC/OCT: points per decade/octave; POI: list of values.", emit="none", default="STEP"),
            _num("start1", "Start", emit="none"),
            _num("stop1", "Stop", emit="none"),
            _num("step1", "Step / points", help="Increment for STEP, number of points for LIN/DEC/OCT.",
                 emit="none"),
            Field("values1", "POI values", "numlist", help="Values for POI.", emit="none"),
            Field("var2", "Second variable", "sweepvar", help="Outer sweep (optional). With type STEP "
                  "it is written as the nested form 'var2 start2 stop2 incr2', otherwise as "
                  "'SWEEP var2 type np start2 stop2'.", emit="none"),
            _choice("type2", "Second type", SWEEP_TYPES, emit="none", default="STEP"),
            _num("start2", "Second start", emit="none"),
            _num("stop2", "Second stop", emit="none"),
            _num("step2", "Second step / points", emit="none"),
            Field("values2", "Second POI values", "numlist", emit="none"),
        ),
        sweep_kinds=("none", "data", "monte"), probe_keyword="DC", measure_keyword="DC",
        outputs_hint=".sw# (POST), .ms# (.MEASURE DC), .lis",
        help="DC sweep.  Syntax: .DC var1 start1 stop1 incr1 [var2 start2 stop2 incr2] | "
             ".DC var1 type np start1 stop1 [SWEEP var2 type np start2 stop2] | "
             ".DC var1 type np start1 stop1 [SWEEP DATA=datanm] | .DC DATA=datanm | "
             ".DC var1 type np start1 stop1 [SWEEP MONTE=MCcommand] | .DC MONTE=MCcommand  [cmdref p.70-75]. "
             "var1 is the inner sweep. Example: .DC VDS 0 10 0.5 VGS 0 5 1."))

    add(AnalysisDef(
        "AC", "AC small-signal", "main", ".AC", (_fsweep(),),
        sweep_kinds=("none", "param", "data", "monte"), probe_keyword="AC", measure_keyword="AC",
        outputs_hint=".ac# (POST), .ma# (.MEASURE AC), .lis",
        help="AC small-signal analysis.  Syntax: .AC type np fstart fstop [SWEEP var type np start stop] | "
             "[SWEEP DATA=datanm] | [SWEEP MONTE=MCcommand]  [cmdref p.24-27]. Needs at least one "
             "independent source with an AC value (e.g. VIN in 0 DC 0 AC 1); the AC magnitude is RMS, "
             "the phase in degrees."))

    add(AnalysisDef(
        "NOISE", "Noise", "main", ".NOISE",
        (
            Field("output", "Output", "outvar", "v(out)", True, help="Output node voltage v(out) or "
                  "v(out,ref), or a branch current i(r2)."),
            Field("input", "Input source", "source", "", True, help="Independent source used as the "
                  "input reference (INOISE = ONOISE / gain)."),
            Field("interval", "Summary interval", "int", help="Print a noise summary every N frequency "
                  "points; 0 or empty: no summary."),
            _choice("listckt", "Per-subcircuit list", ("1", "0"), "1: list the noise contribution of each "
                    "subcircuit in the .lis.", keyword="LISTCKT"),
        ) + _list_fields(("1", "0", "yes", "no")),
        requires=(("AC",),), single=True, probe_keyword="NOISE",
        outputs_hint="noise in .ac# (ONOISE, INOISE), summary in .lis",
        help="Noise analysis at the frequencies of the .AC sweep.  Syntax: .NOISE v(out) vin [interval] "
             "[listckt=1|0] [listfreq=frequencies|none|all] [listcount=num] [listfloor=val] "
             "[listsources=1|0|yes|no]  [cmdref p.229-231]. Output variables ONOISE and INOISE "
             "(V/sqrt(Hz) or A/sqrt(Hz)). Only the last .NOISE runs."))

    add(AnalysisDef(
        "TRAN", "Transient", "main", ".TRAN",
        (
            _num("tstep", "Print step", "1n", True, "s", "Print/plot increment (also the suggested "
                 "computing step)."),
            _num("tstop", "Stop time", "100n", True, "s", "End time of the (first) interval."),
            Field("intervals", "Further intervals", "numlist", unit="s", help="Optional further "
                  "'tstep tstop' pairs, each continuing with a new increment, e.g. '10p 120n'."),
            _kwnum("start", "Print start", "Time when printing starts. A non-zero START can give "
                   "wrong .MEASURE results [cmdref p.314].", unit="s", keyword="START"),
            Field("uic", "UIC", "bool", help="Skip the DC operating point; t=0 values from .IC, element "
                  "IC=, .NODESET, else 0 V.", emit="flag", keyword="UIC"),
        ),
        sweep_kinds=("none", "param", "data", "monte"), probe_keyword="TRAN", measure_keyword="TRAN",
        outputs_hint=".tr# (POST), .mt# (.MEASURE TRAN), .lis, .ic0",
        help="Transient analysis.  Syntax: .TRAN tstep1 tstop1 [tstep2 tstop2 ...] [START=val] [UIC] "
             "[SWEEP var type np pstart pstop | SWEEP DATA=datanm | SWEEP MONTE=MCcommand]  "
             "[cmdref p.312-317]. Example: .TRAN 1ns 60ns."))

    add(AnalysisDef(
        "TRANNOISE", "Transient noise", "main", ".TRANNOISE",
        (
            Field("output", "Output", "outvar", "v(out)", True, help="V(n+[,n-]) or a two-terminal element.",
                  allow=("element",)),
            _choice("method", "Method", ("MC", "SDE"), "MC: Monte Carlo (default); SDE: stochastic "
                    "differential equations.", keyword="METHOD"),
            _kwint("seed", "Seed", "Random seed of the MC method.", keyword="SEED"),
            _kwint("samples", "Samples", "Number of samples of the multi-sample MC approach.",
                   keyword="SAMPLES"),
            _choice("autocorrelation", "Autocorrelation", ("0", "1", "off", "on"),
                    "Compute the autocorrelation.", keyword="AUTOCORRELATION"),
            Field("time", "TIME (SDE)", "text", help="SDE only: 'all' (default) or one extra time point.",
                  emit="kw", keyword="TIME"),
            _kwnum("fmin", "FMIN", "Lowest noise frequency.", unit="Hz", keyword="FMIN"),
            _kwnum("fmax", "FMAX", "Highest noise frequency.", unit="Hz", keyword="FMAX"),
            _kwnum("scale", "SCALE", "Noise scale factor.", keyword="SCALE"),
        ),
        sweep_kinds=("none", "monte"), requires=(("TRAN",),), probe_keyword="TRANNOISE",
        outputs_hint=".tr# (with .PROBE TRANNOISE ONOISE)",
        help="Transient noise.  Syntax: .TRANNOISE output [METHOD=MC|SDE] [SEED=val] [SAMPLES=val] "
             "[AUTOCORRELATION=0|1|off|on] [TIME=(all|val)] [FMIN=val] [FMAX=val] [SCALE=val]  "
             "[cmdref p.318-321; rf p.243-252]. Needs a .TRAN. Runs in the RF engine of the unified "
             "hspice binary. Outputs .PROBE TRANNOISE ONOISE (MC: per sample, index 1 noise-free; SDE: "
             "RMS noise in V) and VRMS(n1[,n2]).",
        unchecked=True, unchecked_note="the SWEEP MONTE form is taken from one cmdref example (p.320)"))

    add(AnalysisDef(
        "TF", "Transfer function", "main", ".TF",
        (
            Field("output", "Output", "outvar", "v(out)", True, help="Small-signal output V(n) or I(element)."),
            Field("source", "Input source", "source", "", True, help="Independent input source."),
        ),
        single=True, outputs_hint=".lis (transfer ratio, input and output resistance)",
        help="DC small-signal transfer function.  Syntax: .TF ov srcnam  [cmdref p.310]. Example: "
             ".TF V(5,3) VIN. Only the last .TF runs."))

    add(AnalysisDef(
        "PZ", "Pole-zero", "main", ".PZ",
        (
            Field("output", "Output", "outvar", "v(out)", True, help="V(n) or I(branch)."),
            Field("input", "Input source", "source", "", True, help="Independent V or I source."),
        ),
        outputs_hint=".lis (poles and zeros in rad/s and Hz)",
        help="Pole-zero analysis.  Syntax: .PZ output input  [cmdref p.261]. Example: .PZ V(10) VIN."))

    add(AnalysisDef(
        "SENS", "DC sensitivity", "main", ".SENS",
        (Field("outputs", "Outputs", "outvars", "v(out)", True, help="One or more output variables."),),
        single=True, outputs_hint=".lis",
        help="DC small-signal sensitivities.  Syntax: .SENS ov1 [ov2 ...]  [cmdref p.266]. Only one per "
             "simulation."))

    add(AnalysisDef(
        "DCMATCH", "DC mismatch", "main", ".DCMATCH",
        (
            Field("outputs", "Outputs", "outvars", "v(out)", True, help="Node voltages, V(n1,n2), currents "
                  "of independent V sources or of R/C/L."),
            _kwnum("threshold", "Threshold", "Default 0.01; 0 lists all devices, <0 no table.",
                   keyword="THRESHOLD"),
            Field("file", "File", "text", help="Output table file; default <deck>.dm#.", emit="kw",
                  keyword="FILE"),
            _kwint("interval", "Interval", "Summary every N DC-sweep points (single sweeps only).",
                   keyword="INTERVAL"),
        ),
        single=True, probe_keyword="DC", measure_keyword="DC", outputs_hint=".dm#, .lis",
        help="DC mismatch analysis.  Syntax: .DCMATCH OUTVAR [THRESHOLD=T] [FILE=string] [INTERVAL=Int]  "
             "[cmdref p.75-76]. Output variables DCM_Total, DCM_Global, DCM_Local, ... (.PROBE DC)."))

    add(AnalysisDef(
        "ACMATCH", "AC mismatch", "main", ".ACMATCH",
        (
            Field("outputs", "Outputs", "outvars", "v(out)", True, help="Output variables."),
            _kwnum("threshold", "Threshold", "Default 0.01.", keyword="THRESHOLD"),
            Field("file", "File", "text", help="Output table file; default <deck>.am#.", emit="kw",
                  keyword="FILE"),
            _kwint("interval", "Interval", "Summary every N sweep points.", keyword="INTERVAL"),
            _choice("virtual_sensitivity", "Virtual sensitivity", ("Yes", "No"), keyword="Virtual_Sensitivity"),
            _kwnum("sens_threshold", "Sensitivity threshold", keyword="Sens_threshold"),
            Field("sens_node", "Sensitivity nodes", "text", help="(ni,nj),...,(nm,nn)", emit="kw",
                  keyword="Sens_node"),
        ),
        requires=(("AC",),), single=True, probe_keyword="AC", measure_keyword="AC",
        outputs_hint=".am#, .lis",
        help="AC mismatch analysis.  Syntax: .ACMATCH OUTVAR [THRESHOLD=T] [FILE=string] [INTERVAL=Int] "
             "[Virtual_Sensitivity=Yes|No] [Sens_threshold=x] [Sens_node=(ni,nj),...]  [cmdref p.27-28]. "
             "Runs with an .AC analysis."))

    add(AnalysisDef(
        "LSTB", "Loop stability", "main", ".LSTB",
        (
            _choice("mode", "Mode", ("single", "diff", "comm"), "single: one 0 V probe source in the loop; "
                    "diff/comm: two sources, both positive terminals toward the same side.",
                    keyword="mode", default="single", required=True),
            Field("vsource", "Probe source(s)", "text", "", True, help="The 0 V source(s) inserted in the "
                  "loop: one name for single, two (positive, negative) for diff/comm.", emit="kw",
                  keyword="vsource", sep=","),
        ),
        requires=(("AC",),), probe_keyword="AC", measure_keyword="AC", outputs_hint=".ac# (LSTB variables)",
        help="Loop gain by Middlebrook injection.  Syntax: .LSTB mode=[single|diff|comm] "
             "vsource=[vlstb|vlstbp,vlstbn]  [cmdref p.160-162]. Plot with .PROBE AC LSTB(DB) LSTB(P)."))

    add(AnalysisDef(
        "DISTO", "Distortion", "main", ".DISTO",
        (
            Field("rload", "Load resistor", "element", "", True, help="Name of the load resistor (R element)."),
            Field("inter", "Summary interval", "int", help="Summary every N frequency points."),
            _num("skw2", "SKW2 (F2/F1)", help="Ratio F2/F1, 1e-3 < skw2 < 0.999; default 0.9."),
            _num("refpwr", "Reference power", unit="W", help="Reference power for dBm, >= 1e-10; default 1 mW."),
            _num("spwf", "SPWF (F2 amplitude)", help="Amplitude of F2, >= 1e-3; default 1.0."),
        ),
        requires=(("AC",),), probe_keyword="DISTO", outputs_hint=".ac# / .lis (HD2 HD3 SIM2 DIM2 DIM3)",
        help="AC small-signal distortion.  Syntax: .DISTO Rload [inter [skw2 [refpwr spwf]]]  "
             "[cmdref p.85-86]. Positional: a later value needs all earlier ones."))

    add(AnalysisDef(
        "FFT", "FFT", "main", ".FFT", _fft_fields(True, "NORM (default) or UNORM."),
        requires=(("TRAN",),), measure_keyword="FFT", outputs_hint=".ft# (one per .FFT), .lis",
        help="Spectrum of a transient result.  Syntax: .FFT output_var [START=value] [STOP=value] NP=value "
             "[FORMAT=keyword] [WINDOW=keyword] [ALFA=value] [FREQ=value] [FMIN=value] [FMAX=value]  "
             "[cmdref p.102-106]. Needs a .TRAN. .OPTION FFTOUT adds THD/SNR/SFDR/SNDR/ENOB (needs FREQ)."))

    add(AnalysisDef(
        "FOUR", "Fourier", "main", ".FOUR",
        (
            _num("freq", "Fundamental", "", True, "Hz", "Fundamental frequency; analysed over the last "
                 "period before tstop."),
            Field("outputs", "Outputs", "outvars", "v(out)", True, help="One or more output variables."),
        ),
        requires=(("TRAN",),), outputs_hint=".lis (DC + 9 harmonics, THD)",
        help="Fourier analysis.  Syntax: .FOUR freq ov1 [ov2 ...]  [cmdref p.109]. Example: .FOUR 100K V(5)."))

    add(AnalysisDef(
        "STATEYE", "Statistical eye", "main", ".STATEYE",
        (
            _num("t", "Bit period (T)", "", True, "s", emit="kw", keyword="T"),
            _num("trf", "Rise/fall time (Trf)", "", True, "s", emit="kw", keyword="Trf"),
            _kwnum("tr", "Rise time (Tr)", unit="s", keyword="Tr"),
            _kwnum("tf", "Fall time (Tf)", unit="s", keyword="Tf"),
            Field("incident_port", "Incident port(s)", "numlist", "1", True, help="Port numbers of the P "
                  "elements driven, e.g. '1' or '1 3'.", emit="kw", keyword="Incident_port", sep=","),
            Field("probe_port", "Probe port(s)", "numlist", "2", True, help="Port numbers observed.",
                  emit="kw", keyword="Probe_port", sep=","),
            _kwint("tran_init", "Tran_init", "Number of periods of the initial transient.", keyword="Tran_init"),
            _kwnum("v_low", "V_low", unit="V", keyword="V_low"),
            _kwnum("v_high", "V_high", unit="V", keyword="V_high"),
            _kwint("t_resolution", "T_resolution", keyword="T_resolution"),
            _kwint("v_resolution", "V_resolution", keyword="V_resolution"),
            _kwnum("td_in", "TD_In", unit="s", keyword="TD_In"),
            _kwnum("td_probe", "TD_Probe", unit="s", keyword="TD_Probe"),
            _kwnum("vd_range", "VD_range", unit="V", keyword="VD_range"),
            _choice("edge", "Edge", ("1", "2"), keyword="Edge"),
            _kwint("pattern_max", "Pattern_max", keyword="Pattern_max"),
            _kwint("pattern_repeat", "Pattern_repeat", keyword="Pattern_repeat"),
        ),
        needs_ports=True, probe_keyword="STATEYE", outputs_hint=".lis / .print/.probe stateye",
        help="Statistical eye analysis.  Syntax: .STATEYE T=time_interval Trf=rise_fall_time [Tr=] [Tf=] "
             "Incident_port=idx1,[idx2...] Probe_port=idx1,[idx2...] [Tran_init=n] [V_low=] [V_high=] ...  "
             "[cmdref p.288-291]. Ports are P elements. Outputs eye(port), eyeBW(port), ber(port), ... "
             "Runs in the RF engine of the unified hspice binary (D-2010.03 and later) [rf p.11-12]."))

    # ---------------------------------------------------------------- RF tab
    # [rf p.N] = HSPICE User Guide: RF Analysis E-2010.12. RF analyses run from the unified `hspice`
    # binary (D-2010.03 and later) with one HSPICE + one HSPICE RF licence or two HSPICE licences.
    lin_fields = (
        _fsweep(help="Frequency sweep of the .AC written for .LIN when the setup has no enabled AC "
                "analysis; with an enabled AC analysis that one is used and this field is ignored.",
                required=False),
        _choice("sparcalc", "S-parameters", ("1", "0"), "Compute S-parameters; default 1.", keyword="sparcalc"),
        Field("modelname", "Model name", "text", help="Name of the S-element model written to the .sc# file.",
              emit="kw", keyword="modelname"),
        Field("filename", "File name", "text", help="Output file name; default the deck name. Note: a "
              "different name is not removed by the stale-result cleaning of the run directory.",
              emit="kw", keyword="filename"),
        _choice("format", "Format", ("selem", "citi", "touchstone", "touchstone2"),
                "selem (default, .sc# S-element model), citi, touchstone (.SnP), touchstone2.", keyword="format"),
        _choice("noisecalc", "Noise", ("0", "1", "2"), "0 off (default), 1 two-port, 2 multiport.",
                keyword="noisecalc"),
        _choice("gdcalc", "Group delay", ("0", "1"), "1: compute group delay; default 0.", keyword="gdcalc"),
        _choice("mixedmode2port", "Mixed-mode 2-port", ("dd", "dc", "ds", "cd", "cc", "cs", "sd", "sc", "ss"),
                keyword="mixedmode2port"),
        _choice("dataformat", "Data format", ("ri", "ma", "db"), "Default RI for .sc#/citi, MA for Touchstone.",
                keyword="dataformat"),
        _kwint("freqdigit", "Frequency digits", "Default 6.", keyword="FREQDIGIT"),
        _kwint("spardigit", "S-parameter digits", "Default 6.", keyword="SPARDIGIT"),
    ) + _list_fields(("1", "0", "yes", "no"))
    add(AnalysisDef(
        "LIN", "Linear network (S-parameters)", "rf", ".LIN", lin_fields,
        sweep_kinds=("none", "param", "data", "monte"), needs_ports=True, probe_keyword="AC",
        measure_keyword="AC", outputs_hint=".sc# (selem), .SnP (touchstone), .citi#; .ac#/.printac# variables",
        help="Linear network parameters from P (port) elements.  Syntax: .LIN [sparcalc=1|0 "
             "[modelname=name]] [filename=name] [format=selem|citi|touchstone|touchstone2] "
             "[noisecalc=2|1|0] [gdcalc=1|0] [mixedmode2port=...] [dataformat=ri|ma|db] ...  "
             "[cmdref p.153-156]. Needs P elements numbered port=1..N without gaps and one .AC: "
             "HSPICETool writes its own .AC from the frequency sweep here unless an enabled AC analysis "
             "exists, in which case that one is reused. Output variables S11(DB), NFMIN, "
             "K_STABILITY_FACTOR, ... (.PROBE AC)."))
    linnf_fields = (
        _fsweep(default="POI 1 2.4G", required=False,
                help="Frequency sweep of the .AC: one frequency (POI 1 f) for NF against a bias sweep, or a range "
                     "(e.g. DEC 20 100meg 10g) for NF against frequency. Ignored when an enabled AC analysis "
                     "exists: .LIN then reuses that .AC, as for the LIN entry."),
    ) + _list_fields(("1", "0", "yes", "no"))
    add(AnalysisDef(
        "LINNF", "Noise figure (two-port, .LIN)", "rf", ".LIN", linnf_fields,
        sweep_kinds=("none", "param", "data"), needs_ports=True, probe_keyword="AC", measure_keyword="AC",
        outputs_hint=".ac# (NFMIN, NF, RN, GAMMA_OPT(M), GAMMA_OPT(P), G_AS, S21(DB) ... with .PROBE AC)",
        default_probes=(("AC", "nfmin nf rn gamma_opt(m) gamma_opt(p) g_as s21(db) s11(db) s22(db) "
                               "k_stability_factor"),),
        sweep_labels=(("param", "Bias or parameter sweep"),),
        help="Two-port noise figure and noise parameters (LNA) through .LIN noisecalc=1.  Syntax: .LIN "
             "noisecalc=1 [listfreq=...] [listcount=val] [listfloor=val] [listsources=1|0], with one .AC "
             "[SWEEP ...] [cmdref .LIN]; HSPICETool writes the .AC from the frequency sweep and the SWEEP of this "
             "entry.  The netlist needs P elements port=1 (input) and port=2 (output); further "
             "ports are terminated in their reference impedance, and with fewer than two the noise calculation "
             "is skipped [cmdref .LIN]. NFMIN (source at ZOPT) and NF (source at the port-1 reference impedance): "
             "the .ac# file of HSPICE 2020 or newer holds them in dB (nfmin(db, nf(db; observed), the 2008 guide "
             "describes power ratios; G_AS is a power ratio (g_as(mag). A plain GAMMA_OPT probe writes only "
             "|Gamma_opt| (gamma_op(mag; observed), so the entry probes gamma_opt(m) and gamma_opt(p) "
             "(typed forms of the 2008 guide, accepted and written gamma_op(mag and gamma_op(phase, the phase in "
             "degrees; observed 2026-12-13). The viewer and "
             "the self-check read either form through results/linparams.py. The noise factor is "
             "F = 1 + Na/(Ga*k*T0*df) with the fixed reference T0 = 290 K, independent of the simulation "
             "temperature. To plot NFmin against bias, sweep an independent source by its name (SWEEP vg 0.3 "
             "0.9 0.01) or a parameter whose name does not start with V or I. Only one .LIN per deck: use "
             "either this entry or the LIN entry (set noisecalc=1 there to combine with its other options)."))

    one_note = " Only one per simulation: HSPICE uses the last one [rf p.190]."
    add(AnalysisDef(
        "HB", "Harmonic balance", "rf", ".HB",
        (
            Field("tones", "Tones", "numlist", "1G", True, "Hz", help="Fundamental frequencies F1 [F2 ...]. "
                  "Sources and output indices refer to them by position, starting at 1.",
                  emit="kw", keyword="TONES"),
            Field("nharms", "Harmonics", "numlist", "8", False, help="One harmonic count per tone, e.g. "
                  "'8 4'. NHARMS and/or INTMODMAX is required.", emit="kw", keyword="NHARMS", sep=","),
            _kwint("intmodmax", "INTMODMAX", "Maximum intermodulation order |a|+|b|+...; default "
                   "max(NHARMS).", keyword="INTMODMAX"),
            _kwint("subharms", "SUBHARMS", "Subharmonics.", keyword="SUBHARMS"),
            _kwint("ss_tone", "SS_TONE", "Small-signal tone for .HBLIN (default 0).", keyword="SS_TONE"),
        ),
        sweep_kinds=("none", "param", "data", "monte"), single=True, probe_keyword="HB", measure_keyword="HB",
        outputs_hint=".hb# (.PROBE, .tr# format), .printhb# (.PRINT), .hr#/.printhr# (HBTRAN), .mb# (.MEASURE)",
        help="Harmonic balance steady state.  Syntax: .HB TONES=F1 [F2 ... FN] [SUBHARMS=SH] "
             "[NHARMS=H1,H2,...HN] [INTMODMAX=n] [SS_TONE=n] [SWEEP parameter_sweep]  [cmdref p.114-116]. "
             "Example: .HB tones=900MEG,910MEG nharms=11 11 intmodmax=7 SWEEP Pin:dBm -50.0 0.0 2.0 "
             "[rf p.30-31]. Parameter sweeps of HB small-signal analyses belong here. Sources: "
             "'hb mag phase harm tone' on V/I/P elements (see the source helpers). Outputs: "
             ".PROBE HB v(out)[1], P(rload)[2,-1], HERTZ[1]; .PROBE HBTRAN v(out) for the time domain. "
             ".MEASURE HB uses the first swept variable as x." + one_note))

    add(AnalysisDef(
        "HBOSC", "HB oscillator", "rf", ".HBOSC",
        (
            _num("tone", "Tone", "1G", True, "Hz", "Approximate oscillation frequency.", emit="kw",
                 keyword="TONE"),
            Field("nharms", "Harmonics", "int", "8", True, help="Number of harmonics.", emit="kw",
                  keyword="NHARMS"),
            Field("probenode", "PROBENODE", "text", help="N1,N2,VP: probe node pair and probe voltage "
                  "(about half the supply). Leave empty when a current source with HBOSCVPROBE= sets the "
                  "probe (see the source helpers).", emit="kw", keyword="PROBENODE", sep=","),
            Field("fspts", "FSPTS", "text", help="NUM, MIN, MAX: initial small-signal search points "
                  "(recommended for high-Q/LC oscillators).", emit="kw", keyword="FSPTS", sep=","),
            _choice("stability", "STABILITY", ("-2", "-1", "0", "1", "2"), keyword="STABILITY"),
            _kwint("subharms", "SUBHARMS", keyword="SUBHARMS"),
        ),
        sweep_kinds=("none", "param"), single=True, probe_keyword="HB", measure_keyword="HB",
        outputs_hint=".hb# / .printhb#; HERTZ[1] = oscillation frequency [rf p.153]; the .hb0 holds the probed "
                     "signals (peak phasors) and the columns n0 f0 (observed)",
        help="Harmonic-balance oscillator analysis.  Syntax: .HBOSC TONE=F1 NHARMS=H1 PROBENODE=N1,N2,VP "
             "[FSPTS=NUM,MIN,MAX] [STABILITY=-2..2] [SWEEP PARAMETER_SWEEP] [SUBHARMS=I]  [cmdref p.125-129]. "
             "Sweep example from the manual: .HBOSC tones=1g nharms = 5 sweep x 1 5 1 optimize = opt1. "
             "Output syntax identical to .HB; HERTZ[1] gives the oscillation frequency [rf p.153]. The tool writes "
             "TONE= (syntax line) and probes with the HB keyword: both accepted by HSPICE 2020 or newer with "
             "TONE= NHARMS= PROBENODE= FSPTS= (observed 2026-12-13, self-check --pn); the .hb0 has the columns "
             "v(out) n0 f0 and peak phasors."))

    hb_req = (("HB", "HBOSC"),)
    add(AnalysisDef(
        "HBAC", "HB AC (periodic AC)", "rf", ".HBAC", (_fsweep(),), requires=hb_req, single=True,
        probe_keyword="HB", measure_keyword="HB",
        outputs_hint=".hb# / .printhb# against the input-frequency-band points [rf p.193]",
        help="Periodic small-signal AC around the HB steady state.  Syntax: .HBAC frequency_sweep  "
             "[cmdref p.117]. Needs .HB, at least one HB source and one HBAC source (e.g. 'HBAC mag "
             "phase' on a V/I/P element). Outputs as printed in the manual: .PROBE HB v(out)[1,-1] -- the "
             "last index (+/-1) selects the small-signal sideband; the requested harmonic must be at most "
             "NHARMS/2 [rf p.190-193]. Put parameter sweeps on .HB. .PROBE HBAC is also a listed "
             ".PROBE analysis type [cmdref p.254]." + one_note))

    add(AnalysisDef(
        "HBNOISE", "HB noise", "rf", ".HBNOISE",
        (
            Field("output", "Output", "outvar", "v(out)", True, help="V(n+[,n-]) or a two-terminal element, "
                  "e.g. rout.", allow=("element",)),
            Field("insrc", "Input source", "element", "", True, help="Input reference; a resistor gives "
                  "the noise-figure reference. Required here so the positional sweep that follows cannot "
                  "be read as the input."),
            _fsweep(),
            Field("indices", "Frequency index", "text", help="Harmonic index term n1, n2, ..., nk, +/-1 "
                  "(fout = |n1*f1 + ... + nk*fk +/- fin|); default 1,1,...,-1. Written in brackets after "
                  "the sweep, as in the syntax line, e.g. [1,-1]; type it with or without brackets. The "
                  "manual also shows it before the sweep in some examples."),
        ) + _list_fields(),
        requires=hb_req, probe_keyword="HBNOISE", measure_keyword="HBNOISE",
        outputs_hint=".pn# (.PROBE), .printpn# (.PRINT) against the input frequency band; .mp# (.MEASURE)",
        help="Cyclostationary noise around the HB steady state.  Syntax: .HBNOISE [output] [insrc] "
             "[parameter_sweep] [n1, n2, ..., nk,+/-1] [listfreq=...] [listcount=val] [listfloor=val] "
             "[listsources=on|off]  [cmdref p.122-124]. The index term is written after the sweep, as in "
             "the syntax line, e.g. .HBNOISE rout rsrc LIN 11 0.90g 0.92g [1,-1]; the manual also shows "
             "examples with the bracketed term before the sweep (.SNNOISE v(vo) vsin [0,1] dec 100 1e6 1e9). "
             "Example: .HBNOISE rout rsrc lin 11 0.90g 0.92g with .PRINT HBNOISE onoise ssnf dsnf "
             "[rf p.209]. Outputs ONOISE (V/sqrt(Hz)), NF = SSNF and DSNF (dB), INOISE."))

    add(AnalysisDef(
        "HBXF", "HB transfer function", "rf", ".HBXF",
        (Field("output", "Output", "outvar", "v(out)", True, help="i(2_port_elem) or V(n1[,n2])."), _fsweep()),
        requires=hb_req, single=True, probe_keyword="HBXF",
        outputs_hint=".xf# (.PROBE), .printxf# (.PRINT): Z(..), Y(..) or GAIN(..)",
        help="Transfer function from every source to one output around the HB steady state.  Syntax: "
             ".HBXF out_var freq_sweep  [cmdref p.130]. Example: .hbxf v(1) lin 10 1e8 1.2e8 with "
             ".print hbxf tfv(isrc) tfi(n3) [rf p.229]." + one_note))

    add(AnalysisDef(
        "HBLSP", "HB large-signal S-parameters", "rf", ".HBLSP",
        (
            Field("nharms", "Harmonics", "int", "8", True, help="Number of harmonics.", emit="kw",
                  keyword="NHARMS"),
            _choice("powerunit", "Power unit", ("dbm", "watt"), "Default watt.", keyword="POWERUNIT"),
            _choice("sspcalc", "Small-signal S", ("1", "0", "YES", "NO"), keyword="SSPCALC"),
            _choice("noisecalc", "Noise", ("1", "0", "YES", "NO"), keyword="NOISECALC"),
            Field("filename", "File name", "text", help="Output file name; default the deck name.", emit="kw",
                  keyword="FILENAME"),
            _choice("dataformat", "Data format", ("ri", "ma", "db"), "Default ma.", keyword="DATAFORMAT"),
            _fsweep("freqsweep", "Frequency sweep", emit="kwsp", keyword="FREQSWEEP"),
            Field("powersweep", "Power sweep", "freqsweep", "LIN 11 -20 0", True, help="Power sweep in "
                  "POWERUNIT, e.g. 'LIN 11 -20 0'.", emit="kwsp", keyword="POWERSWEEP"),
        ),
        needs_ports=True, probe_keyword="HBLSP",
        outputs_hint=".p2d# (all S and noise parameters), .ls#/.printls# (large signal), .ss#/.printss#",
        help="Power-dependent S-parameters of a two-port.  Syntax: .HBLSP NHARMS=nh [POWERUNIT=dbm|watt] "
             "[SSPCALC=1|0] [NOISECALC=1|0] [FILENAME=name] [DATAFORMAT=ri|ma|db] FREQSWEEP freq_sweep "
             "POWERSWEEP power_sweep  [cmdref p.120-121]. FREQSWEEP must precede POWERSWEEP. Two ports "
             "only, real Z0; outputs .PROBE HBLSP S21(DB), NFMIN, ... (node voltages are not supported) "
             "[rf p.265-268]."))

    add(AnalysisDef(
        "HBLIN", "HB frequency-translation S-parameters", "rf", ".HBLIN",
        (
            _fsweep(required=False, help=_SWEEP_HELP + " Leave empty when .HB uses SS_TONE."),
            _choice("noisecalc", "Noise", ("1", "0", "yes", "no"), keyword="NOISECALC"),
            Field("filename", "File name", "text", help="Name of the .SnP file; default the deck name.",
                  emit="kw", keyword="FILENAME"),
            _choice("dataformat", "Data format", ("ri", "ma", "db"), keyword="DATAFORMAT"),
            _choice("mixedmode2port", "Mixed-mode 2-port", ("dd", "cc", "cd", "dc", "sd", "sc", "cs", "ds"),
                    keyword="MIXEDMODE2PORT"),
        ),
        requires=hb_req, needs_ports=True, probe_keyword="HBLIN",
        outputs_hint=".hl# (.PROBE), .printhl# (.PRINT), .SnP S-parameter file",
        help="Frequency-translation S-parameters and noise figure.  Syntax: .HBLIN frequency_sweep "
             "[NOISECALC=1|0] [FILENAME=name] [DATAFORMAT=ri|ma|db] [MIXEDMODE2PORT=...]  "
             "[cmdref p.118-119]. An HB analysis is required prior to an HBLIN analysis (manual). Ports may "
             "carry a harmonic vector, e.g. p1 RFin gnd port=1 HBLIN=(1,-1); one small-signal tone, real "
             "port impedance [rf p.258-261]. Outputs .PROBE HBLIN S21(DB) NF SSNF DSNF."))

    sn_sweep_note = ("SWEEP clause assumed to follow the .SN form 'SWEEP parameter_sweep' (manual example "
                     ".SN tres=10p period=2n SWEEP phase POI 5 0.0 22.5 45.0 67.5 90.0); no .SNOSC example")
    add(AnalysisDef(
        "SN", "Shooting Newton", "rf", ".SN",
        (
            _choice("mode", "Specify by", ("period", "tone"), "period: TRES and PERIOD; tone: TONE and NHARMS.",
                    emit="none", default="tone", required=True),
            _kwnum("tres", "TRES", "Time resolution (period mode).", unit="s", keyword="TRES"),
            _kwnum("period", "PERIOD", "Period (period mode).", unit="s", keyword="PERIOD"),
            Field("tone", "TONE", "num", "1G", False, "Hz", help="Fundamental (tone mode).", emit="kw",
                  keyword="TONE"),
            Field("nharms", "NHARMS", "int", "8", False, help="Harmonics (tone mode; needed by later "
                  ".SNAC/.SNNOISE/.SNXF/.PHASENOISE).", emit="kw", keyword="NHARMS"),
            _kwnum("trinit", "TRINIT", "Initial transient time; default one period.", unit="s",
                   keyword="TRINIT"),
            _kwint("maxtrinitcycles", "MAXTRINITCYCLES", keyword="MAXTRINITCYCLES"),
            _kwint("numperout", "NUMPEROUT", "Periods written out; default 1.", keyword="NUMPEROUT"),
        ),
        sweep_kinds=("none", "param"), single=True, probe_keyword="SN", measure_keyword="SN",
        outputs_hint=".sn#/.printsn# (time), .snf#/.printsnf# (SNFD frequency domain)",
        help="Shooting-Newton periodic steady state.  Syntax: .SN TRES=Tr PERIOD=T | TONE=F1 NHARMS=N "
             "[TRINIT=Ti] [SWEEP parameter_sweep] [MAXTRINITCYCLES=integer] [NUMPEROUT=val]  "
             "[cmdref p.275-276]. Sweep example from the manual: .SN tres=10p period=2n SWEEP phase POI 5 "
             "0.0 22.5 45.0 67.5 90.0. Time-domain outputs .PROBE SN v(n), i(vxx); harmonics .PROBE SNFD "
             "v(out)[1] [rf p.135-136]. Only periodic transient sources are supported." + one_note,
        unchecked=True, unchecked_note=".MEASURE SN/SNFD appears only in an example"))

    add(AnalysisDef(
        "SNOSC", "Shooting Newton oscillator", "rf", ".SNOSC",
        (
            _choice("mode", "Specify by", ("tone", "period"), "tone: TONE and NHARMS; period: TRES and PERIOD.",
                    emit="none", default="tone", required=True),
            Field("tone", "TONE", "num", "1G", False, "Hz", emit="kw", keyword="TONE"),
            Field("nharms", "NHARMS", "int", "8", False, emit="kw", keyword="NHARMS"),
            _kwnum("tres", "TRES", unit="s", keyword="TRES"),
            _kwnum("period", "PERIOD", unit="s", keyword="PERIOD"),
            _kwnum("trinit", "TRINIT", unit="s", keyword="TRINIT"),
            Field("oscnode", "OSCNODE", "node", "", True, help="A node of the oscillator.", emit="kw",
                  keyword="OSCNODE"),
            _kwint("maxtrinitcycles", "MAXTRINITCYCLES", keyword="MAXTRINITCYCLES"),
        ),
        sweep_kinds=("none", "param"), single=True, probe_keyword="SN", measure_keyword="SN",
        outputs_hint="as .SN; HERTZ[1] = oscillation frequency [rf p.160]",
        help="Shooting-Newton oscillator analysis.  Syntax: .SNOSC TONE=F1 NHARMS=H1 [TRINIT=Ti] OSCNODE=N1 "
             "[MAXTRINITCYCLES=N] [SWEEP PARAMETER_SWEEP] | .SNOSC TRES=Tr PERIOD=Tp ...  [cmdref p.283-285]. "
             "Outputs as .SN [rf p.160].",
        unchecked=True, unchecked_note=sn_sweep_note))

    sn_req = (("SN", "SNOSC"),)
    add(AnalysisDef(
        "SNAC", "SN AC", "rf", ".SNAC", (_fsweep(),), requires=sn_req, single=True,
        probe_keyword="SN", measure_keyword="SNAC",
        outputs_hint=".snac# / .printsnac# against the input frequency band [rf p.198]",
        help="Periodic AC around the SN steady state.  Syntax: .SNAC frequency_sweep  [cmdref p.277]. "
             "Small-signal source e.g. vrf rf1 0 snac .001 24.0. Outputs as printed: .PROBE SN "
             "v(out)[1,-1] (indices [n1, +/-1]) [rf p.197]." + one_note,
        unchecked=True, unchecked_note="output keyword: the syntax prints '.PRINT/.PROBE SN', the example "
        "uses '.print snac'; '.MEASURE SNAC' appears only in that example; probes default to SN, SNAC is "
        "accepted"))

    add(AnalysisDef(
        "SNNOISE", "SN noise", "rf", ".SNNOISE",
        (
            Field("output", "Output", "outvar", "v(out)", True, help="V(n+[,n-]) or a two-terminal element.",
                  allow=("element",)),
            Field("insrc", "Input source", "element", "", True, help="Input reference (required here so "
                  "the positional sweep that follows cannot be read as the input)."),
            _fsweep(),
            Field("indices", "Frequency index", "text", help="n1, +/-1 (fout = |n1*f1 +/- fin|), written in "
                  "brackets after the sweep as in the syntax line: .SNNOISE v(vo) vsin DEC 100 1e6 1e9 [0,1]; "
                  "type it with or without brackets. The manual also shows it before the sweep in one example "
                  "(.SNNOISE v(vo) vsin [0,1] dec 100 1e6 1e9)."),
        ) + _list_fields(),
        requires=sn_req, probe_keyword="SNNOISE", measure_keyword="SNNOISE",
        outputs_hint=".snpn# (.PROBE), .printsnpn# (.PRINT) [rf p.215]",
        help="Cyclostationary noise around the SN steady state.  Syntax: .SNNOISE [output] [insrc] "
             "[frequency_sweep] [n1, +/-1] [listfreq=...] [listcount=val] [listfloor=val] "
             "[listsources=on|off]  [cmdref p.281-282]. The index term is written after the sweep, as in "
             "the syntax line; the manual examples show it both before and after the sweep. Outputs ONOISE, "
             "NF = SSNF, DSNF, INOISE as for .HBNOISE [rf p.209-217]."))

    add(AnalysisDef(
        "SNXF", "SN transfer function", "rf", ".SNXF",
        (Field("output", "Output", "outvar", "v(out)", True), _fsweep()),
        requires=sn_req, probe_keyword="SNXF", outputs_hint=".snxf# (.PROBE), .printsnxf# (.PRINT)",
        help="Transfer function around the SN steady state.  Syntax: .SNXF out_var freq_sweep  [cmdref p.286]. "
             "Outputs .PROBE SNXF tfv(src) tfi(node) [rf p.230-233]."))

    add(AnalysisDef(
        "SNFT", "SN Fourier transform", "rf", ".SNFT", _fft_fields(False, "NORM or UNORM."),
        requires=sn_req, outputs_hint=".snft# (one per .SNFT: .snft0, .snft1, ...)",
        help="FFT of an SN result.  Syntax: .SNFT output_var [START=value] [STOP=value] [NP=value] "
             "[FORMAT=keyword] [WINDOW=keyword] [ALFA=value] [FREQ=value] [FMIN=value] [FMAX=value]  "
             "[cmdref p.278-280]. FMIN/FMAX only limit the .lis printout [rf p.140].",
        unchecked=True, unchecked_note="the need for an enabled .SN/.SNOSC is inferred, not stated"))

    add(AnalysisDef(
        "PHASENOISE", "Phase noise", "rf", ".PHASENOISE",
        (
            Field("output", "Output", "outvar", "v(out)", True, help="Oscillator output: V(n+[,n-]) or a "
                  "two-terminal element.", allow=("element",)),
            _fsweep(label="Offset sweep", default="DEC 10 1k 100meg", help="Offset-frequency sweep. "
                    + _SWEEP_HELP),
            _choice("method", "Method", ("0", "1", "2"), "0 NLP (default, low offsets; phase noise only), "
                    "1 PAC (high offsets), 2 BPN (broadband); 1 and 2 add amplitude noise.", keyword="method"),
            _kwint("carrierindex", "Carrier index", "Default 1.", keyword="carrierindex"),
        ) + _list_fields() + (
            _choice("spurious", "Spurious", ("0", "1"), "1: add an HBAC-based spur analysis (spur sources "
                    "E/G ... SPUR mag phase freq).", keyword="spurious"),
        ),
        requires=(("HBOSC", "SNOSC"),), probe_keyword="PHASENOISE", measure_keyword="PHASENOISE",
        outputs_hint=".pn#/.printpn# (HB steady state) or .snpn#/.printsnpn# (SN); .jt0 with JITTER; "
                     ".mpn#/.msnpn# (.MEASURE); with method=0 the .pn# names the phase noise nlp_l(f) (observed)",
        help="Oscillator phase noise.  Syntax: .PHASENOISE output frequency_sweep [method=0|1|2] "
             "[carrierindex=int] [listfreq=...] [listcount=val] [listfloor=val] [listsources=on|off] "
             "[spurious=0|1]  [cmdref p.243-245]. Needs .HBOSC or .SNOSC. Outputs .PROBE PHASENOISE "
             "phnoise (dBc/Hz vs offset), phnoise(element), and JITTER for the accumulated TIE jitter "
             "[rf p.168-181]. HSPICE 2020 or newer accepts .PHASENOISE v(out) DEC 20 1k 100k method=0 "
             "carrierindex=1 with .PROBE PHASENOISE phnoise and writes the phase noise of method 0 (NLP) to the .pn0 "
             "as nlp_l(f) (observed 2026-12-13); the viewer and the self-check find it when phnoise is asked for. "
             "The names for methods 1 and 2 and for phnoise(element) are not observed."))

    add(AnalysisDef(
        "ACPHASENOISE", "AC phase noise (PLL)", "rf", ".ACPHASENOISE",
        (
            Field("output", "Output", "outvar", "v(out)", True),
            Field("input", "Input", "source", "", True),
            Field("interval", "Interval", "int"),
            _num("carrier", "Carrier frequency", "", True, "Hz", emit="kw", keyword="carrier"),
        ) + _list_fields(("1", "0")),
        requires=(("AC",),), probe_keyword="ACPHASENOISE", measure_keyword="ACPHASENOISE",
        outputs_hint=".pn0/.printpn0 (dBc/Hz vs offset); .jt0/.printjt0 with JITTER",
        help="Small-signal phase-domain noise of a closed-loop PLL, used with a normal .AC.  Syntax: "
             ".ACPHASENOISE output input [interval] carrier=freq [listfreq=...] [listcount=val] "
             "[listfloor=val] [listsources=1|0]  [cmdref p.29]. Outputs .PROBE ACPHASENOISE PHNOISE "
             "JITTER [rf p.184-186]."))

    add(AnalysisDef(
        "PTDNOISE", "Periodic time-dependent noise", "rf", ".PTDNOISE",
        (
            Field("output", "Output", "outvar", "v(out)", True),
            Field("time", "TIME", "text", "", True, help="Time point(s): a number, a parameter, a TRAN "
                  ".MEASURE name, or a sweep such as 'lin 3 0 2n'.", emit="kw", keyword="TIME"),
            _kwnum("tdelta", "TDELTA", "Slew window; default 0.01 x SN period.", unit="s", keyword="TDELTA"),
            _fsweep(),
        ) + _list_fields(),
        requires=sn_req, probe_keyword="PTDNOISE", measure_keyword="PTDNOISE",
        outputs_hint=".snptn#/.printsnptn# (SN); .msnptn# (.MEASURE)",
        help="Periodic time-dependent noise.  Syntax: .PTDNOISE output TIME=value [TDELTA=value] "
             "frequency_sweep [listfreq=...] ...  [cmdref p.258-260]. Example: .PTDNOISE v(out1) "
             "TIME=lin 3 0 2n TDELTA=.1n dec 5 1e5 1e10. Needs .SN. Output .PROBE PTDNOISE onoise "
             "(V/sqrt(Hz)) [rf p.222]."))

    add(AnalysisDef(
        "ENV", "Envelope", "rf", ".ENV",
        (
            Field("tones", "Tones", "numlist", "1G", True, "Hz", emit="kw", keyword="TONES"),
            Field("nharms", "Harmonics", "numlist", "8", True, help="One count per tone.", emit="kw",
                  keyword="NHARMS"),
            _num("env_step", "Envelope step", "", True, "s", emit="kw", keyword="ENV_STEP"),
            _num("env_stop", "Envelope stop", "", True, "s", emit="kw", keyword="ENV_STOP"),
        ),
        probe_keyword="ENV", measure_keyword="ENV", outputs_hint=".ev# (.PROBE), .printev# (.PRINT)",
        help="Envelope simulation (HB at each envelope step).  Syntax: .ENV TONES=f1 [f2...fn] "
             "NHARMS=h1[h2...hn] ENV_STEP=tstep ENV_STOP=tstop  [cmdref p.98-100]. Outputs .PROBE ENV "
             "v(out)[1] [rf p.274]. An .HB/.HBOSC in the same deck is ignored (HB_WARN.10)."))

    add(AnalysisDef(
        "ENVOSC", "Envelope oscillator", "rf", ".ENVOSC",
        (
            _num("tone", "Tone", "1G", True, "Hz", emit="kw", keyword="TONE"),
            Field("nharms", "Harmonics", "int", "8", True, emit="kw", keyword="NHARMS"),
            _num("env_step", "Envelope step", "", True, "s", emit="kw", keyword="ENV_STEP"),
            _num("env_stop", "Envelope stop", "", True, "s", emit="kw", keyword="ENV_STOP"),
            Field("probenode", "PROBENODE", "text", "", True, help="n1,n2,vosc", emit="kw",
                  keyword="PROBENODE", sep=","),
            Field("fspts", "FSPTS", "text", help="num, min, max", emit="kw", keyword="FSPTS", sep=","),
        ),
        probe_keyword="ENV", measure_keyword="ENV", outputs_hint=".ev# (.PROBE), .printev# (.PRINT)",
        help="Oscillator start-up/shut-down by envelope simulation.  Syntax: .ENVOSC TONE=f1 NHARMS=h1 "
             "ENV_STEP=tstep ENV_STOP=tstop PROBENODE=n1,n2,vosc [FSPTS=num,min,max]  [cmdref p.98-100]."))

    add(AnalysisDef(
        "ENVFFT", "Envelope FFT", "rf", ".ENVFFT",
        (
            Field("output", "Output variable", "outvar", "v(out)[1]", True, help="Usually one harmonic of "
                  "an envelope result, e.g. v(out)[1] [rf p.273]."),
            Field("np", "Points (NP)", "int", "", False, help="Default 1024.", emit="kw", keyword="NP"),
            _choice("format", "Format", ("NORM", "UNORM"), "Default UNORM (opposite of .FFT).", keyword="FORMAT"),
            _choice("window", "Window", _WINDOWS, "Default RECT.", keyword="WINDOW"),
            _kwnum("alfa", "ALFA", "Default 3.0.", keyword="ALFA"),
        ),
        requires=(("ENV", "ENVOSC"),), outputs_hint=".fe#",
        help="FFT of an envelope result.  Syntax: .ENVFFT output_var NP=value FORMAT=keyword WINDOW=keyword "
             "ALFA=value  [cmdref p.98-100]; example .envfft v(out)[1] [rf p.273].",
        unchecked=True, unchecked_note="the need for an enabled .ENV/.ENVOSC is inferred, not stated"))
    return D


REGISTRY = {d.key: d for d in _defs()}
_ORDER = [d.key for d in _defs()]


def get(key):
    try:
        return REGISTRY[str(key).upper()]
    except KeyError:
        raise KeyError("unknown analysis type %r; known: %s" % (key, ", ".join(_ORDER)))


def defs(tab=None):
    """Definitions in registry order, optionally of one tab ('main' or 'rf')."""
    return [REGISTRY[k] for k in _ORDER if tab is None or REGISTRY[k].tab == tab]


def default_values(key):
    """Field values of a new entry: the defaults of the definition."""
    return {f.name: f.default for f in get(key).fields if f.default != ""}


def analysis_keywords():
    """Lower-case statement keywords of every analysis (for stripping a netlist), incl. aliases."""
    kws = {d.statement.lower() for d in REGISTRY.values()}
    kws |= {".net", ".dcsens"}          # obsolete / variation-block analyses
    return sorted(kws)


# ======================================================================== value helpers
def _val(entry, f):
    vals = getattr(entry, "values", None) or {}
    if f.name in vals:
        v = vals[f.name]
        return "" if v is None else str(v).strip()
    return f.default


def _truthy(v):
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _is_expr(v):
    v = v.strip()
    return len(v) >= 2 and ((v[0] == v[-1] and v[0] in "'\"") or (v[0] == "{" and v[-1] == "}"))


_SCALE_AFTER_EXP = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)[eEdD][+-]?\d+(meg|mil|[tgxkmunpfaµμ])", re.IGNORECASE)


def number_problem(v):
    """Why a value text cannot go into a deck as a number (None if fine).

    Parameter names and quoted expressions are accepted; a number may carry an exponent OR a scale
    letter, not both (`1e-9n` is invalid [sa p.47]); `µ` is not a SPICE scale letter (use `u`).
    """
    v = v.strip()
    if not v:
        return "empty"
    if _is_expr(v) or _IDENT.match(v.lstrip("+-")):
        return None
    if "µ" in v or "μ" in v:
        return "%r: write u instead of µ for micro" % v
    if _SCALE_AFTER_EXP.match(v):
        return "%r: a number cannot have both an exponent and a scale letter (write e.g. 1e-9 or 1n)" % v
    try:
        parse_eng(re.sub(r"(?<=\d)[dD](?=[+-]?\d)", "e", v, count=1))
        return None
    except ValueError:
        return "%r is not a number, parameter name or quoted expression" % v


def _is_num(v):
    return number_problem(v) is None


def _split_list(v):
    return [t for t in re.split(r"[\s,]+", v.strip()) if t]


def format_freqsweep(text):
    """Normalised sweep text: 'dec 10 1 1g' -> 'DEC 10 1 1g'; 'poi 3 1k 2k 3k' -> 'POI 3 1k 2k 3k'.

    POI is written as the reference gives it, `POI np f1 f2 ... fnp`; the count is never added or
    dropped here (validate checks it).
    """
    toks = _split_list(text)
    if not toks:
        return ""
    t = toks[0].upper()
    if t in ("DEC", "OCT", "LIN", "POI"):
        return " ".join([t] + toks[1:])
    return " ".join(toks)


def _check_freqsweep(text):
    toks = _split_list(text)
    if not toks:
        return "is empty"
    t = toks[0].upper()
    if t == "POI":
        if len(toks) < 3 or not _INT.match(toks[1]):
            return "POI needs: number of points, then the values (e.g. 'POI 3 1k 10k 100k')"
        vals = toks[2:]
        if int(toks[1]) != len(vals):
            return "POI count %s does not match the %d value(s) given" % (toks[1], len(vals))
        bad = [number_problem(v) for v in vals if number_problem(v)]
        return "; ".join(bad) if bad else None
    if t in ("DEC", "OCT", "LIN"):
        if len(toks) != 4:
            return "%s needs: points start stop (got %r)" % (t, text)
        bad = [number_problem(v) for v in toks[1:] if number_problem(v)]
        return "; ".join(bad) if bad else None
    return "must start with DEC, OCT, LIN or POI (got %r)" % toks[0]


def _format_indices(v):
    """HBNOISE/SNNOISE index term with the literal brackets of the manual: '0 1' -> '[0,1]' (written after the sweep)."""
    inner = v.strip()
    if inner.startswith("[") and inner.endswith("]"):
        inner = inner[1:-1]
    return "[" + ",".join(_split_list(inner)) + "]"


def _fmt(f, v):
    if f.kind == "freqsweep":
        return format_freqsweep(v)
    if f.name == "indices":
        return _format_indices(v)
    if f.name == "listfreq":
        s = v.strip()
        if s.lower() in ("none", "all") or (s.startswith("(") and s.endswith(")")):
            return s
        return "(%s)" % " ".join(_split_list(s))            # frequency list in parentheses
    if f.kind == "numlist" or (f.kind == "text" and f.sep == ","):
        return f.sep.join(_split_list(v))
    if f.kind == "outvars":
        from .netlist import tokenize
        return " ".join(tokenize(v))
    if f.kind == "text" and f.emit == "kw" and re.search(r"\s", v) and not _is_expr(v) \
            and f.name in ("file", "filename", "modelname"):
        return "'%s'" % v
    return v


def monte_is_plain(sw):
    """True for a Monte Carlo sweep given as a plain count (no firstrun, no list)."""
    return (sw is not None and sw.kind == "monte" and not sw.list.strip() and not sw.firstrun.strip()
            and _INT.match(sw.count.strip() or "x") is not None)


def _monte_text(sw, chunk=None):
    if chunk is not None and monte_is_plain(sw):
        first, count = chunk
        return "MONTE=%d firstrun=%d" % (count, first)
    if sw.list.strip():
        lst = sw.list.strip()
        if lst.lower().startswith("list"):
            return "MONTE=" + lst
        return "MONTE=list(%s)" % " ".join(_split_list(lst))
    t = "MONTE=%s" % sw.count.strip()
    if sw.firstrun.strip():
        t += " firstrun=%s" % sw.firstrun.strip()
    return t


def _param_sweep_tokens(var, typ, start, stop, step, values):
    typ = (typ or "LIN").upper()
    if typ == "POI":
        vals = _split_list(values)
        return [var, "POI", str(len(vals))] + vals
    if typ == "STEP":
        return [var, start, stop, step]
    return [var, typ, step, start, stop]


def sweep_tokens(sw, chunk=None):
    """Tokens of the SWEEP clause (section A 'Common sweep vocabulary'); [] for none."""
    if sw is None or sw.kind in ("", "none"):
        return []
    if sw.kind == "param":
        return ["SWEEP"] + _param_sweep_tokens(sw.var, sw.type, sw.start, sw.stop, sw.step, sw.values)
    if sw.kind == "data":
        return ["SWEEP", "DATA=%s" % sw.data.strip()]
    if sw.kind == "monte":
        return ["SWEEP", _monte_text(sw, chunk)]
    return []


_AC_SWEEP_KEYS = ("AC", "LIN", "LINNF")          # analyses whose SWEEP clause lands on an .AC statement


def _ac_sweep_var_problems(var, ctx):
    """Rule of the .AC SWEEP variable [cmdref .AC]: the name of an independent voltage or current source (swept
    by its name), an element or model parameter, a .PARAM name, or TEMP; a swept *parameter* must not start
    with V or I. A V/I name is accepted when it is a top-level independent source of the netlist; with no
    netlist loaded it is accepted without a message, unless it is one of the tool's parameters."""
    if var.upper() == "TEMP" or var[0].lower() not in "vi" or "." in var:
        return []
    nl = ctx.netlist if ctx is not None else None
    if nl is not None and var.lower() in _source_names(nl, "vi"):
        return []
    params = {str(p).lower() for p in (ctx.params if ctx is not None else ())}
    if nl is not None:
        params.update(nl.params)
    if var.lower() in params:
        return ["sweep: variable %r is a parameter whose name starts with V or I, which .AC SWEEP does not "
                "accept for a parameter [cmdref p.25]; rename the parameter or sweep the source itself" % var]
    if nl is None:
        return []
    return ["sweep: variable %r is not an independent source at the top level of the netlist (a source is "
            "swept by its name; a parameter name must not start with V or I)" % var]


_POINT_TYPES = ("LIN", "DEC", "OCT")             # typed sweeps whose third value is a number of points


def _points_problem(v):
    """Why the points value of a LIN/DEC/OCT sweep is not a point count (None if fine).

    A parameter name or a quoted expression is accepted as for any number; a literal must be a positive
    integer (`var LIN 0.01 0.3 0.9` is a sweep with 0.01 points, not a step of 0.01)."""
    v = v.strip()
    if _is_expr(v) or _IDENT.match(v.lstrip("+-")):
        return None
    if _INT.match(v) and int(v) >= 1:
        return None
    return ("points %r is not a positive integer: for LIN/DEC/OCT this field is the number of points (per "
            "decade/octave for DEC/OCT), written 'var TYPE points start stop'; the type STEP takes start, stop, "
            "step" % v)


def _check_sweep(sw, d, ctx=None):
    """Problems of a Sweep object."""
    if sw is None or sw.kind in ("", "none"):
        return []
    p = []
    if sw.kind not in d.sweep_kinds:
        msg = ("sweep kind %r is not available for %s (allowed: %s)"
               % (sw.kind, d.statement, ", ".join(k for k in d.sweep_kinds if k != "none") or "none"))
        if any("HB" in g or "SN" in g for g in d.requires):
            msg += "; parameter sweeps belong on .HB / .SN [rf p.190]"
        return [msg]
    if sw.kind == "param":
        var = sw.var.strip()
        if not var:
            p.append("sweep: variable name missing")
        elif not (_IDENT.match(var) or _NAME.match(var)):
            p.append("sweep: %r is not a parameter or source name" % sw.var)
        elif d.key in _AC_SWEEP_KEYS:
            p += _ac_sweep_var_problems(var, ctx)
        typ = (sw.type or "LIN").upper()
        if typ not in SWEEP_TYPES:
            p.append("sweep: type must be one of %s" % ", ".join(SWEEP_TYPES))
        elif typ == "POI":
            vals = _split_list(sw.values)
            if not vals:
                p.append("sweep: POI needs values")
            p += ["sweep: %s" % number_problem(v) for v in vals if number_problem(v)]
        else:
            for nm, v in (("start", sw.start), ("stop", sw.stop),
                          ("step" if typ == "STEP" else "points", sw.step)):
                if not v.strip():
                    p.append("sweep: %s missing" % nm)
                elif number_problem(v):
                    p.append("sweep: %s %s" % (nm, number_problem(v)))
                elif nm == "points" and typ in _POINT_TYPES and _points_problem(v):
                    p.append("sweep: %s" % _points_problem(v))
    elif sw.kind == "data":
        if not _IDENT.match(sw.data.strip() or "-"):
            p.append("sweep: DATA needs the name of a .DATA block")
    elif sw.kind == "monte":
        if sw.list.strip():
            if not re.match(r"^(list\s*)?\(?[\d:\s,]+\)?$", sw.list.strip(), re.IGNORECASE):
                p.append("Monte Carlo list %r: use numbers and ranges like '1:10 15 20:30'" % sw.list)
        else:
            if not _INT.match(sw.count.strip() or "x") or int(sw.count) < 1:
                p.append("Monte Carlo: number of samples must be a positive integer")
            if sw.firstrun.strip() and (not _INT.match(sw.firstrun.strip()) or int(sw.firstrun) < 1):
                p.append("Monte Carlo: firstrun must be a positive integer")
    else:
        p.append("unknown sweep kind %r" % sw.kind)
    return p


# ======================================================================== emit
# analyses with two exclusive syntaxes selected by the 'mode' field (cmdref p.275-276, p.283-285)
_MODE_FIELDS = {
    "SN": {"period": ("tres", "period"), "tone": ("tone", "nharms")},
    "SNOSC": {"period": ("tres", "period"), "tone": ("tone", "nharms")},
}


class _Values(object):
    def __init__(self, values):
        self.values = values


def mode_excluded_fields(d, entry):
    """Field names of d that belong to the modes not selected (never written, never validated).

    d is an AnalysisDef; entry an analysis entry (with .values) or a plain dict field -> text.
    Empty for analyses without exclusive modes (all but SN and SNOSC).
    """
    modes = _MODE_FIELDS.get(d.key)
    if not modes:
        return set()
    if isinstance(entry, dict):
        entry = _Values(entry)
    mode = (_val(entry, d.field("mode")) or d.field("mode").default).lower()
    return {n for m, names in modes.items() if m != mode for n in names}


_mode_excluded = mode_excluded_fields          # old private name, kept for callers outside the package


def _generic_parts(d, entry):
    parts = [d.statement]
    skip = mode_excluded_fields(d, entry)
    for f in d.fields:
        if f.emit == "none" or f.name in skip:
            continue
        v = _val(entry, f)
        if not v:
            continue
        if f.emit == "pos":
            parts.append(_fmt(f, v))
        elif f.emit == "kw":
            parts.append("%s=%s" % (f.kw, _fmt(f, v)))
        elif f.emit == "kwsp":
            parts.append("%s %s" % (f.kw, _fmt(f, v)))
        elif f.emit == "flag" and _truthy(v):
            parts.append(f.kw)
    return parts


def _enabled(ctx):
    return [e for e in (ctx.entries if ctx else []) if getattr(e, "enabled", True)]


LIN_KEYS = ("LIN", "LINNF")                       # registry entries that write the one .LIN of a deck


def splits_repeats(d):
    """True when repeated entries of the AnalysisDef d go into separate decks (deck.analysis_parts): an analysis
    without a requirement, other than the .LIN entries (they stay with the first .AC in the first deck)."""
    return not d.requires and d.key not in LIN_KEYS


def _types(ctx):
    """Enabled analysis types; an enabled .LIN (LIN or LINNF) without an AC entry writes its own .AC, which counts."""
    t = {str(getattr(e, "type", "")).upper() for e in _enabled(ctx)}
    if t.intersection(LIN_KEYS):
        t.add("AC")
    return t


def _dc_form(v, sw):
    """(primary, secondary) shape of a .DC entry: primary 'step' | 'typed' | 'data' | 'monte' | ''."""
    swk = sw.kind if sw is not None and sw.kind not in ("", "none") else ""
    if v["var1"]:
        prim = "step" if (v["type1"] or "STEP").upper() == "STEP" else "typed"
    else:
        prim = swk if swk in ("data", "monte") else ""
    sec = ""
    if v["var2"]:
        sec = "step" if (v["type2"] or "STEP").upper() == "STEP" else "typed"
    return prim, sec, swk


def _emit_dc(d, entry, ctx):
    v = {f.name: _val(entry, f) for f in d.fields}
    sw = getattr(entry, "sweep", None)
    chunk = ctx.monte_chunk if ctx else None
    prim, sec, swk = _dc_form(v, sw)
    parts = [d.statement]
    used = False
    if v["var1"]:
        parts += _param_sweep_tokens(v["var1"], v["type1"] or "STEP", v["start1"], v["stop1"], v["step1"],
                                     v["values1"])
    elif prim == "data":
        parts.append("DATA=%s" % sw.data.strip())
        used = True
    elif prim == "monte":
        parts.append(_monte_text(sw, chunk))
        used = True
    if v["var2"]:
        if sec == "step" and prim in ("step", "typed"):
            parts += [v["var2"], v["start2"], v["stop2"], v["step2"]]      # nested form
        elif sec == "step":
            parts += ["SWEEP", v["var2"], v["start2"], v["stop2"], v["step2"]]   # .DC DATA=d SWEEP var2 ...
        else:
            parts += ["SWEEP"] + _param_sweep_tokens(v["var2"], v["type2"], v["start2"], v["stop2"], v["step2"],
                                                     v["values2"])
    if not used:
        parts += sweep_tokens(sw, chunk)
    return [" ".join(p for p in parts if p != "")]


def _lin_ac_target(ctx):
    """The AC entry a .LIN reuses: the first enabled AC entry, or None."""
    return next((e for e in _enabled(ctx) if str(getattr(e, "type", "")).upper() == "AC"), None)


def _lin_entry(ctx):
    """The first enabled entry that writes .LIN (LIN or LINNF), or None."""
    return next((e for e in _enabled(ctx) if str(getattr(e, "type", "")).upper() in LIN_KEYS), None)


def _has_sweep(e):
    sw = getattr(e, "sweep", None) if e is not None else None
    return sw is not None and sw.kind not in ("", "none")


def _emit_lin(d, entry, ctx):
    """LIN and LINNF: the .AC of the .LIN (unless an enabled AC entry is reused), then .LIN with its keywords.
    LINNF is LIN with noisecalc=1 fixed and only the list fields."""
    lines = []
    fs = _val(entry, d.field("fsweep"))
    if _lin_ac_target(ctx) is None:
        ac = [".AC", format_freqsweep(fs)] + sweep_tokens(getattr(entry, "sweep", None),
                                                           ctx.monte_chunk if ctx else None)
        lines.append(" ".join(p for p in ac if p))
    parts = [d.statement] + (["noisecalc=1"] if d.key == "LINNF" else [])
    for f in d.fields:
        if f.name == "fsweep":
            continue
        val = _val(entry, f)
        if val and f.emit == "kw":
            parts.append("%s=%s" % (f.kw, _fmt(f, val)))
    lines.append(" ".join(parts))
    return lines


def _emit_ac(d, entry, ctx):
    parts = _generic_parts(d, entry)
    sw = getattr(entry, "sweep", None)
    lin = _lin_entry(ctx)
    if not _has_sweep(entry) and lin is not None and _has_sweep(lin) and _lin_ac_target(ctx) is entry:
        sw = lin.sweep                       # the .LIN sweep is carried onto the .AC it reuses
    return [" ".join(parts + sweep_tokens(sw, ctx.monte_chunk))]


_CUSTOM = {"DC": _emit_dc, "LIN": _emit_lin, "LINNF": _emit_lin, "AC": _emit_ac}


def emit(entry, ctx=None):
    """Statement line(s) of one analysis entry (unwrapped; the deck writer wraps long lines)."""
    d = get(entry.type)
    ctx = ctx or Context()
    if d.key in _CUSTOM:
        return _CUSTOM[d.key](d, entry, ctx)
    parts = _generic_parts(d, entry)
    parts += sweep_tokens(getattr(entry, "sweep", None), ctx.monte_chunk)
    return [" ".join(parts)]


# ======================================================================== validate
def _source_names(nl, letters):
    names = set()
    if nl is None:
        return names
    for i in nl.instances:
        if i.letter in letters:
            names.add(i.name.lower())
    return names


def _has_ac_source(ctx):
    nl = ctx.netlist
    if nl is None:
        return True
    insts = list(nl.instances)
    for d in nl.subckts.values():
        insts += d.instances
    for i in insts:
        if i.letter in "vip":
            words = [w.lower() for w in re.split(r"[\s=]+", i.value)] + [k.lower() for k, _ in i.params]
            if "ac" in words or "aci" in words:
                return True
    for ln in (ctx.extra_lines or "").splitlines():
        s = ln.strip().lower()
        if s[:1] in ("v", "i", "p") and re.search(r"(^|[\s=])ac([\s=]|$)", s):
            return True
    return False


def _check_field(f, v, ctx):
    k = f.kind
    if f.name == "indices":
        inner = v.strip()[1:-1] if v.strip().startswith("[") and v.strip().endswith("]") else v
        bad = [t for t in _split_list(inner) if not _INT.match(t)]
        return ("index term must be integers such as '0,1' or '1,-1' (not %s)" % ", ".join(bad)) if bad else None
    if k == "num":
        return number_problem(v)
    if k == "int":
        return None if _INT.match(v) else "%r is not an integer" % v
    if k == "bool":
        return None if v.lower() in ("1", "0", "true", "false", "yes", "no", "on", "off") else \
            "%r is not yes/no" % v
    if k == "choice":
        return None if v.lower() in (c.lower() for c in f.choices) else \
            "%r is not one of %s" % (v, ", ".join(f.choices))
    if k == "numlist":
        bad = [number_problem(t) for t in _split_list(v) if number_problem(t)]
        return "; ".join(bad) if bad else None
    if k == "freqsweep":
        msg = _check_freqsweep(v)
        return msg
    if k == "outvar":
        if _OUTVAR.match(v.replace(" ", "")):
            return None
        if "par" in f.allow and re.match(r"(?i)^par\(\s*(['\"]).+\1\s*\)$", v.strip()):
            return None
        if "element" in f.allow and _NAME.match(v):
            nl = ctx.netlist
            if nl is not None and "." not in v and nl.instance(v) is None:
                return "%r not found at the top level of the netlist" % v
            return None
        extra = "".join([", a two-terminal element name" if "element" in f.allow else "",
                         " or par('expression')" if "par" in f.allow else ""])
        return "%r is not an output variable such as v(out), v(a,b) or i(r1)%s" % (v, extra)
    if k == "outvars":
        from .netlist import tokenize
        bad = [t for t in tokenize(v) if not _OUTVAR.match(t.replace(" ", ""))]
        return ("not an output variable: %s" % ", ".join(bad)) if bad else None
    if k in ("vsource", "isource", "source", "element"):
        if not _NAME.match(v):
            return "%r is not an element name" % v
        letters = {"vsource": "v", "isource": "i", "source": "vi"}.get(k)
        if letters and v[0].lower() not in letters and "." not in v:
            return "%r is not an independent %s source (name must start with %s)" % (
                v, {"v": "voltage", "i": "current", "vi": "V or I"}[letters], " or ".join(letters.upper()))
        nl = ctx.netlist
        if nl is not None and "." not in v:
            names = _source_names(nl, letters or "abcdefghijklmnopqrstuvwxyz")
            if v.lower() not in names:
                return "%r not found at the top level of the netlist" % v
        return None
    if k in ("node",):
        return None if re.match(r"^[^\s()=,'\"]+$", v) else "%r is not a node name" % v
    if k == "nodes":
        bad = [t for t in v.split() if not re.match(r"^[^\s()=,'\"]+$", t)]
        return ("not a node name: %s" % ", ".join(bad)) if bad else None
    if k == "param":
        return None if _IDENT.match(v) else "%r is not a parameter name" % v
    if k == "sweepvar":
        return None if (_IDENT.match(v) or _NAME.match(v)) else "%r is not a source, parameter or TEMP" % v
    if k == "port":
        return None if _INT.match(v) and int(v) >= 1 else "%r is not a port number" % v
    if k == "text":
        return None if "\n" not in v and "\r" not in v else "must be one line"
    return None


def _ports_problems(ctx, what):
    nl = ctx.netlist
    if nl is None:
        return []
    ports = nl.ports()
    if not ports:
        return ["%s needs P (port) elements in the netlist; none found" % what]
    nums = [p.port for p in ports]
    if None in nums:
        bad = [p.name for p in ports if p.port is None]
        return ["%s: P element(s) without a numeric port= value: %s" % (what, ", ".join(bad))]
    p = []
    dup = sorted({n for n in nums if nums.count(n) > 1})
    if dup:
        p.append("%s: duplicate port numbers %s" % (what, ", ".join(map(str, dup))))
    if sorted(set(nums)) != list(range(1, len(set(nums)) + 1)):
        p.append("%s: port numbers must run 1..N without gaps (found %s)"
                 % (what, ", ".join(map(str, sorted(set(nums))))))
    return p


def validate(entry, ctx=None):
    """Human-readable problems of one analysis entry (empty list = fine)."""
    ctx = ctx or Context()
    try:
        d = get(entry.type)
    except KeyError as e:
        return [str(e.args[0])]
    probs = []
    vals = getattr(entry, "values", None) or {}
    unknown = sorted(k for k in vals if k not in {f.name for f in d.fields})
    if unknown:
        probs.append("unknown field(s) ignored: %s" % ", ".join(unknown))
    skip = mode_excluded_fields(d, entry)
    for f in d.fields:
        if f.name in skip:
            continue
        v = _val(entry, f)
        if not v:
            if f.required:
                probs.append("%s is required" % f.label)
            continue
        msg = _check_field(f, v, ctx)
        if msg:
            probs.append("%s: %s" % (f.label, msg))
    sw = getattr(entry, "sweep", None)
    probs += _check_sweep(sw, d, ctx)
    en = _enabled(ctx)
    types = _types(ctx)                       # an enabled .LIN without AC entry writes its own .AC
    for group in d.requires:
        if not types.intersection(group):
            probs.append("%s needs an enabled %s analysis" % (d.statement, " or ".join("." + g for g in group)))
    if d.single and not splits_repeats(d) and getattr(entry, "enabled", True):    # split ones: one per deck
        same = [e for e in en if str(getattr(e, "type", "")).upper() == d.key]
        if len(same) > 1:
            probs.append("only one %s per simulation: only the last one is used (%d are enabled)"
                         % (d.statement, len(same)))
    if d.needs_ports:
        probs += _ports_problems(ctx, d.statement)
    probs += _specific(d, entry, ctx, types)
    return probs


def _specific(d, entry, ctx, types):
    p = []
    v = {f.name: _val(entry, f) for f in d.fields}
    if d.key == "DC":
        sw = getattr(entry, "sweep", None)
        swk = sw.kind if sw is not None else "none"
        if not v["var1"] and swk not in ("data", "monte"):
            p.append("Sweep variable is required (or use a DATA or MONTE sweep alone)")
        for n in ("1", "2"):
            var = v["var" + n]
            if not var:
                continue
            typ = (v["type" + n] or "STEP").upper()
            if typ == "POI":
                if not _split_list(v["values" + n]):
                    p.append("sweep %s: POI needs values" % var)
            else:
                for nm in ("start", "stop", "step"):
                    if not v[nm + n]:
                        p.append("sweep %s: %s missing" % (var, nm if typ == "STEP" or nm != "step" else "points"))
                if typ in _POINT_TYPES and v["step" + n] and _is_num(v["step" + n]) \
                        and _points_problem(v["step" + n]):
                    p.append("sweep %s: %s" % (var, _points_problem(v["step" + n])))
        prim, sec, _ = _dc_form(v, sw)
        if prim in ("step", "typed") and sec == "typed" and swk in ("data", "monte"):
            p.append(".DC allows one SWEEP clause: a typed second sweep and a %s sweep cannot both be "
                     "written [cmdref p.70-75]" % swk.upper())
        if v["var2"] and not prim:
            p.append("second sweep variable given without a first one")
    elif d.key == "AC" and ctx.netlist is not None and _lin_entry(ctx) is None and not _has_ac_source(ctx):
        p.append(".AC: no independent source with an AC value found in the netlist or extra lines "
                 "(HSPICE stops with an error); e.g. VIN in 0 DC 0 AC 1")
    elif d.key == "LSTB":
        srcs = _split_list(v["vsource"])
        mode = (v["mode"] or "single").lower()
        want = 1 if mode.startswith("sin") else 2
        if srcs and len(srcs) != want:
            p.append(".LSTB mode=%s needs %d probe source(s), got %d" % (mode, want, len(srcs)))
        nl = ctx.netlist
        if nl is not None:
            names = _source_names(nl, "v")
            p += [".LSTB: source %r not found at the top level" % s for s in srcs
                  if "." not in s and s.lower() not in names]
    elif d.key == "DISTO":
        seq = ["inter", "skw2", "refpwr", "spwf"]
        for i in range(1, len(seq)):
            if v[seq[i]] and not all(v[s] for s in seq[:i]):
                p.append(".DISTO is positional: %s needs %s" % (seq[i], ", ".join(seq[:i])))
                break
        if v["rload"] and v["rload"][0].lower() != "r" and "." not in v["rload"]:
            p.append(".DISTO: %r is not a resistor (name must start with R)" % v["rload"])
    elif d.key == "TRAN":
        if v["intervals"] and len(_split_list(v["intervals"])) % 2:
            p.append("Further intervals must be 'tstep tstop' pairs")
    elif d.key == "HB":
        if not v["nharms"] and not v["intmodmax"]:
            p.append(".HB needs NHARMS and/or INTMODMAX")
        if v["nharms"] and v["tones"] and len(_split_list(v["nharms"])) != len(_split_list(v["tones"])):
            p.append(".HB: NHARMS needs one entry per tone (%d tones, %d harmonic counts)"
                     % (len(_split_list(v["tones"])), len(_split_list(v["nharms"]))))
    elif d.key == "ENV":
        if v["nharms"] and v["tones"] and len(_split_list(v["nharms"])) != len(_split_list(v["tones"])):
            p.append(".ENV: NHARMS needs one entry per tone")
    elif d.key in ("SN", "SNOSC"):
        mode = (v["mode"] or "tone").lower()
        need = ("tres", "period") if mode == "period" else ("tone", "nharms")
        for n in need:
            if not v[n]:
                p.append("%s (%s mode): %s is required" % (d.statement, mode, n.upper()))
    elif d.key in LIN_KEYS:
        target = _lin_ac_target(ctx)
        if target is None and not v["fsweep"]:
            p.append(".LIN needs a frequency sweep (or an enabled AC analysis)")
        if target is not None and _has_sweep(entry) and _has_sweep(target):
            p.append(".LIN reuses the enabled .AC, which has its own SWEEP; the .LIN sweep cannot be added "
                     "to it: put the sweep on the AC entry and remove it from the %s entry" % d.key)
        if getattr(entry, "enabled", True):
            lins = [e for e in _enabled(ctx) if str(getattr(e, "type", "")).upper() in LIN_KEYS]
            if len(lins) > 1:
                p.append("only one .LIN per deck: %d entries write .LIN (LIN and the noise-figure entry LINNF); "
                         "enable one of them, and set noisecalc=1 on the LIN entry if both its options and the "
                         "noise figure are needed" % len(lins))
        if d.key == "LINNF" and ctx.netlist is not None:
            nums = {pp.port for pp in ctx.netlist.ports()}
            missing = [str(k) for k in (1, 2) if k not in nums]
            if missing:
                p.append(".LIN noisecalc=1 needs P elements with port=1 (input) and port=2 (output); missing: "
                         "port=%s" % ", port=".join(missing))
    elif d.key == "HBLSP" and ctx.netlist is not None:
        n = len(ctx.netlist.ports())
        if n and n != 2:
            p.append(".HBLSP supports two-port circuits only (%d P elements found) [rf p.265]" % n)
    return p


_DC_NOTE = {
    ("typed", "step"): "a nested 'var2 start2 stop2 incr2' after a typed (LIN/DEC/OCT/POI) first sweep",
    ("typed", "typed"): "'SWEEP var2 type ...' after a typed (LIN/DEC/OCT/POI) first sweep",
    ("data", "typed"): "'.DC DATA=... SWEEP var2 type ...' (the reference shows only 'SWEEP var2 start2 stop2 "
                       "incr2' after DATA=)",
    ("monte", "step"): "'.DC MONTE=... SWEEP var2 ...'",
    ("monte", "typed"): "'.DC MONTE=... SWEEP var2 ...'",
}


def notes(entry, ctx=None):
    """Non-blocking notes on one entry: forms the reference does not list but does not exclude."""
    ctx = ctx or Context()
    try:
        d = get(entry.type)
    except KeyError:
        return []
    out = []
    if d.key == "DC":
        v = {f.name: _val(entry, f) for f in d.fields}
        sw = getattr(entry, "sweep", None)
        prim, sec, swk = _dc_form(v, sw)
        what = _DC_NOTE.get((prim, sec))
        if what is None and prim == "step" and swk in ("data", "monte") and sec in ("", "step"):
            what = "'SWEEP %s=' after the plain 'start stop step' form (the reference shows it after a " \
                   "typed LIN/DEC/OCT/POI first sweep)" % swk.upper()
        if what:
            out.append(".DC form not listed in the reference (unchecked): %s" % what)
    if d.key == "LINNF":
        nl = ctx.netlist
        n = len(nl.ports()) if nl is not None else 0
        if n > 2:
            out.append(".LIN noisecalc=1 with %d P elements: port=1 is the input, port=2 the output, the other "
                       "ports are terminated in their reference impedance" % n)
        target = _lin_ac_target(ctx)
        if target is not None and _val(entry, d.field("fsweep")):
            out.append(".LIN reuses the enabled AC entry's .AC; the frequency sweep of the noise-figure entry "
                       "is not written")
    if d.key == "HB" and getattr(entry, "sweep", None) is not None and entry.sweep.kind == "monte" \
            and (ctx.monte_chunk is not None or entry.sweep.firstrun.strip()):
        out.append(".HB SWEEP MONTE= with firstrun (unchecked: the .HB sweep documents only MONTE=val)")
    sw = getattr(entry, "sweep", None)
    if sw is not None and sw.kind == "param" and sw.kind in d.sweep_kinds:
        var = sw.var.strip()
        if not (d.key in _AC_SWEEP_KEYS and var and _ac_sweep_var_problems(var, ctx)):   # already a problem
            out += _unknown_sweep_var_notes([var], ctx)
    if d.key == "DC":                                  # the .DC sweep variables are fields, not a Sweep
        out += _unknown_sweep_var_notes([_val(entry, d.field("var1")), _val(entry, d.field("var2"))], ctx)
    return out


def _unknown_sweep_var_notes(names, ctx):
    """Note for each sweep variable the loaded netlist and the tool do not define. Known: TEMP, a top-level
    instance (independent source or element), a top-level netlist .PARAM, a tool parameter (Variables tab and
    corner parameters, ctx.params). Hierarchical names (with '.') are not checked. Nothing without a netlist."""
    nl = ctx.netlist
    if nl is None:
        return []
    known = {i.name.lower() for i in nl.instances}
    known.update(k.lower() for k in nl.params)
    known.update(str(p).strip().lower() for p in ctx.params)
    out = []
    for name in names:
        if not name or "." in name or name.upper() == "TEMP" or name.lower() in known:
            continue
        if not (_IDENT.match(name) or _NAME.match(name)):
            continue                                  # malformed: validate reports it
        out.append("sweep variable '%s' is not a parameter or source of the netlist or the Variables tab (it "
                   "must then be defined in a model file or an included file)" % name)
    return out


# ======================================================================== keywords for .PROBE / .MEASURE
def keyword_providers():
    """{.PROBE keyword: set of analysis keys}, {.MEASURE keyword: set of analysis keys}."""
    probe, meas = {}, {}
    for d in REGISTRY.values():
        if d.probe_keyword:
            probe.setdefault(d.probe_keyword, set()).add(d.key)
        if d.measure_keyword:
            meas.setdefault(d.measure_keyword, set()).add(d.key)
            if d.measure_keyword in ("DC", "AC", "TRAN"):
                meas.setdefault(d.measure_keyword + "_CONT", set()).add(d.key)
    extra_probe = {
        "HBTRAN": {"HB", "HBOSC"}, "HBTR": {"HB", "HBOSC"},        # time domain of HB [rf p.122]
        "HBAC": {"HBAC"},                                           # cmdref .PROBE type (unchecked)
        "HBOSC": {"HBOSC"},                                         # tutorial only (unchecked)
        "SNFD": {"SN", "SNOSC"},                                    # SN frequency domain [rf p.135]
        "SNAC": {"SNAC"},                                           # example only (unchecked)
        "SNTRAN": {"SNAC"},                                         # SNAC time domain [rf p.198]
        "AC": {"LIN", "LINNF"},
    }
    extra_meas = {
        "HBTRAN": {"HB", "HBOSC"}, "HBTR": {"HB", "HBOSC"},        # [rf p.126]
        "SNFD": {"SN", "SNOSC"},                                    # example only
    }
    for kw, keys in extra_probe.items():
        probe.setdefault(kw, set()).update(keys)
    for kw, keys in extra_meas.items():
        meas.setdefault(kw, set()).update(keys)
    return probe, meas


# analyses that run in the RF engine of the unified binary [rf p.11-12] (plus their HB/SN relatives)
RF_ENGINE = ("ENV", "ENVOSC", "ENVFFT", "HB", "HBOSC", "HBAC", "SNAC", "HBXF", "SNXF", "HBLIN", "HBLSP",
             "HBNOISE", "SNNOISE", "PHASENOISE", "ACPHASENOISE", "PTDNOISE", "SN", "SNOSC", "SNFT",
             "TRANNOISE", "STATEYE")
_TEMPLATE_PROBE = re.compile(r"(?i)(^|[^A-Za-z0-9_])l[xv]\d+\s*\(|^[A-Za-z][\w.]*:[A-Za-z]\w*$")


def rf_notes(entries, probe_exprs=(), netlist=None):
    """Non-blocking notes on features HSPICE RF lacks when RF analyses are enabled [rf p.7-10]."""
    en = {str(getattr(e, "type", "")).upper() for e in entries if getattr(e, "enabled", True)}
    rf = sorted(en.intersection(RF_ENGINE))
    notes = []
    if not rf:
        return notes
    tag = "RF analyses enabled (%s)" % ", ".join("." + k for k in rf)
    for k in ("SENS", "DCMATCH", "DISTO"):
        if k in en:
            notes.append("%s together with .%s, which HSPICE RF does not support [rf p.7-10]" % (tag, k))
    from .netlist import tokenize
    tpl = [t for ex in probe_exprs for t in tokenize(ex) if _TEMPLATE_PROBE.search(t)]
    if tpl:
        notes.append("%s: HSPICE RF has no element-template output; check the probes %s [rf p.7-10]"
                     % (tag, ", ".join(tpl[:5]) + (" ..." if len(tpl) > 5 else "")))
    if netlist is not None and any(st.keyword in (".if", ".elseif") for st in netlist.statements):
        notes.append("%s: the netlist uses .IF/.ELSE, which HSPICE RF does not support (use a?b:c) "
                     "[rf p.7-10]" % tag)
    if en.intersection({"HB", "HBOSC"}) and en.intersection({"ENV", "ENVOSC"}):
        notes.append(".HB/.HBOSC are ignored when .ENV/.ENVOSC is present (HB_WARN.10) [rf p.140]")
    return notes


PROBE_KEYWORDS, MEASURE_KEYWORDS = keyword_providers()
# .PROBE keywords of harmonic frequency-domain outputs in the RF grammar TYPE(nodes)[indices], where HERTZ needs a
# harmonic index [rf p.116-118]: HB, HBOSC (output syntax identical to .HB [rf p.153]) and SNFD (same TYPE list as
# HB [rf p.135-136]). HBAC, SNAC and ENV are left out: their .PROBE forms are unchecked or say nothing on HERTZ.
HARMONIC_PROBE_KEYWORDS = ("HB", "HBOSC", "SNFD")


# ======================================================================== templates
_U = " (unchecked: from general knowledge, not in the reference)"
PROBE_TEMPLATES = {
    "DC": [
        ("Node voltage", "v(node)", "Voltage of a node to ground."),
        ("Differential voltage", "v(n1,n2)", "v(n1) - v(n2)."),
        ("Element current", "i(element)", "Current through an element; for V sources positive from + "
         "through the source to -. i(r1) inserts a hidden 0 V source."),
        ("Terminal current", "i4(m1)", "Current into terminal n of an element (I1 = first node; I4 of a "
         "MOSFET = bulk)."),
        ("Power", "p(element)", "Power of an element or subcircuit (DC sweep and TRAN)."),
        ("Expression", "par('expr')", "Any expression of output variables, e.g. par('v(a)-v(b)')."),
        ("MOSFET Id (LX4)", "lx4(m1)", "Drain current [sa p.671]."),
        ("MOSFET vds (LX3)", "lx3(m1)", "vds = vd - vs [sa p.671]."),
        ("MOSFET gm (LX7)", "lx7(m1)", "Transconductance [sa p.810]."),
        ("MOSFET gds (LX8)", "lx8(m1)", "Output conductance [sa p.810]."),
        ("MOSFET gmbs (LX9)", "lx9(m1)", "Bulk transconductance [sa p.810]."),
        ("MOSFET total gate cap (LV18)", "lv18(m1)", "Total gate capacitance [sa p.810]."),
        ("MOSFET cgb (LX18)", "lx18(m1)", "cgb per the cmdref .GRAPH example (p.771); GMIDTool's config "
         "uses LX18 for CGG -- confirm with the MOSFET Models manual."),
        ("MOSFET cgd (LX19)", "lx19(m1)", "cgd [cmdref p.771]."),
        ("MOSFET cgs (LX20)", "lx20(m1)", "cgs [cmdref p.771]."),
        ("MOSFET RD (1/LV16)", "par('1/lv16(m1)')", "Drain series resistance [sa p.671]."),
        ("MOSFET constant-current vth", "lx142(m1)", "Constant-current threshold of .IVTH [cmdref p.145]."),
        ("gm/Id", "par('lx7(m1)/lx4(m1)')", "gm/Id from the LX7 and LX4 templates."),
        ("MOSFET vth (LV9)", "lv9(m1)", "Threshold voltage" + _U),
        ("MOSFET vdsat (LV10)", "lv10(m1)", "Saturation voltage" + _U),
        ("MOSFET named quantity", "gm(m1)", "Named output such as id, gm, gds, cgg, vth, vdsat, region "
         "(GMIDTool's default probes use id/gm/gds/cgg/cgd/cgs)" + _U),
        ("Element property", "m1:cggbo", "Element template by name, e.g. M1:CGGBO [sa p.316]."),
        ("Subcircuit pin current", "isub(x1.pin)", "Current into a subcircuit pin."),
    ],
    "AC": [
        ("Magnitude (dB)", "vdb(out)", "20*log10 |v(out)|."),
        ("Magnitude", "vm(out)", "|v(out)|."),
        ("Phase (deg)", "vp(out)", "Phase in degrees."),
        ("Real part", "vr(out)", ""),
        ("Imaginary part", "vi(out)", ""),
        ("Group delay", "vt(out)", "TD = -(1/360) d(phase)/df."),
        ("Differential (dB)", "vdb(n1,n2)", "See .OPTION ACOUT for the VM(n1,n2) definition."),
        ("Current magnitude (dB)", "idb(vsrc)", ""),
        ("Loop gain (LSTB)", "lstb(db) lstb(p)", "Loop gain magnitude and phase of .LSTB."),
        ("S11 in dB (.LIN)", "s11(db)", "S-parameter Smn with type R I M P PR DB [sa p.458]."),
        ("S21 in dB (.LIN)", "s21(db)", ""),
        ("S(m,n) magnitude (.LIN)", "s(2,1)(m)", ""),
        ("Minimum noise figure (.LIN)", "nfmin", "Two-port noise (noisecalc=1)."),
        ("Noise figure (.LIN)", "nf", ""),
        ("Stability factor K (.LIN)", "k_stability_factor", ""),
        ("Mu stability factor (.LIN)", "mu_stability_factor", ""),
        ("Maximum gain (.LIN)", "g_max", ""),
        ("Optimum source reflection (.LIN)", "gamma_opt(m) gamma_opt(p)",
         "Magnitude and phase of GAMMA_OPT: a plain gamma_opt writes only |Gamma_opt| in the .ac# of HSPICE 2020 "
         "or newer (observed); the typed forms (M) (P) of the 2008 guide are written gamma_op(mag and "
         "gamma_op(phase, the phase in degrees (observed 2026-12-13)"),
        ("Two-port noise set (.LIN noisecalc=1)", "nfmin nf rn gamma_opt(m) gamma_opt(p) g_as",
         "The .ac# of HSPICE 2020 or newer holds NFMIN and NF in dB (observed; the 2008 guide describes power "
         "ratios), G_AS as a power ratio, RN in ohms; GAMMA_OPT(M) GAMMA_OPT(P) are written gamma_op(mag and "
         "gamma_op(phase, the phase in degrees (observed 2026-12-13)"),
        ("AC mismatch total", "acm_total", ".ACMATCH result [sa p.572]."),
    ],
    "NOISE": [
        ("Output noise", "onoise", "Output noise spectral density (V/sqrt(Hz))."),
        ("Input-referred noise", "inoise", "ONOISE / gain."),
        ("Output noise (dB)", "onoise(db)", "[sa p.452]"),
    ],
    "DISTO": [
        ("HD2", "hd2(m) hd2(db)", "Second harmonic distortion."),
        ("HD3", "hd3(m) hd3(db)", ""),
        ("SIM2 / DIM2 / DIM3", "sim2 dim2 dim3", "Intermodulation products."),
    ],
    "TRAN": [
        ("Node voltage", "v(node)", ""),
        ("Differential voltage", "v(n1,n2)", ""),
        ("Element current", "i(element)", ""),
        ("Power", "p(element)", ""),
        ("Total power", "power", "Total dissipation."),
        ("Expression", "par('expr')", ""),
        ("MOSFET Id (LX4)", "lx4(m1)", ""),
        ("MOSFET gm (LX7)", "lx7(m1)", ""),
    ],
    "TRANNOISE": [("Output noise", "onoise", ".PROBE TRANNOISE ONOISE writes it to .tr# [cmdref p.321]."),
                  ("RMS noise (SDE)", "onoise(m) vrms(out)", "SDE: ONOISE = ONOISE(M) = RMS noise in V "
                   "[rf p.246].")],
    "DCMATCH": [],
    "STATEYE": [
        ("Eye", "eye(2)", "Eye diagram at probe port 2."),
        ("Eye bandwidth", "eyebw(2)", ""),
        ("BER", "ber(2)", ""),
    ],
    # RF output grammar [rf p.116-118]: TYPE(node[,node] | elem)[i1, i2, ...], one index per .HB tone
    # (TONES order, negative allowed: [2,-1] = 2f1-f2); no index = whole spectrum; no wildcards with
    # indices. TYPE: V VR VI VM VP VPD VPR VDB VDBM, I IR II IM IP IPD IPR IDB IDBM, P, HERTZ.
    "HB": [
        ("Spectrum of a node", "v(out)", "Whole spectrum (complex) of v(out) [rf p.124]."),
        ("Harmonic magnitude", "vm(out)[1]", "Magnitude at harmonic 1 of tone 1."),
        ("Harmonic phase (deg)", "vp(out)[1]", "VP = VPD = phase in degrees; VPR in radians."),
        ("Harmonic real / imaginary", "vr(out)[1] vi(out)[1]", ""),
        ("Harmonic in dB", "vdb(out)[1]", "VDB in dB; VDBM in dB relative to 1 mV (manual text) [rf p.117]."),
        ("Differential harmonic", "v(outp,outn)[1]", ""),
        ("Current harmonic", "im(vload)[1]", "Current types I IR II IM IP IPD IPR IDB IDBM of an element."),
        ("Power at the fundamental", "p(rload)[1]", "RMS power in W into a resistor or port, from peak "
         "phasors [rf p.119-121]."),
        ("Two-tone fundamental power", "p(rload)[1,0]", "Two tones: one index per tone."),
        ("Low-side IM3 power", "p(rload)[2,-1]", "2f1 - f2 [rf p.121]."),
        ("High-side IM3 power", "p(rload)[-1,2]", "2f2 - f1."),
        ("Oscillation / tone frequency", "hertz[1]", "HERTZ needs a harmonic index; two tones: hertz[1][1] "
         "[rf p.117]; .HBOSC: HERTZ[1] is the oscillation frequency [rf p.153]."),
        ("Power in dBm", "par('10.*LOG(P(rload)[1,0]/1.e-3)')", "There is no dBm output type; the manual "
         "writes dBm as this expression in a .MEASURE HB FIND [rf p.126] (unchecked: par() with indexed RF "
         "variables in .PROBE is not shown)"),
        ("HBAC sideband (keyword HB)", "v(out)[1,-1]", "HBAC output: one index per HB tone, then +/-1 for "
         "the small-signal tone; the manual prints .PROBE HB for HBAC [rf p.191-193]."),
    ],
    "HBTRAN": [("Time-domain waveform", "v(out)", "From the HB solution, 0 to twice the period of the "
                "smallest frequency [rf p.122]; HBTR is the short form.")],
    "HBNOISE": [
        ("Output noise", "onoise", "V/sqrt(Hz) at the output band vs input-band points [rf p.205]."),
        ("Noise figure (single sideband)", "nf ssnf", "NF = SSNF = 10 log(SSF), dB."),
        ("Noise figure (double sideband)", "dsnf", "Image band included, dB."),
        ("Input-referred noise", "inoise", ""),
    ],
    "HBXF": [("Transfer from a source", "tfv(src)", "Z, Y or GAIN from the source to the .HBXF output "
              "[rf p.228]."),
             ("Transfer to a node", "tfi(node)", "Placeholder current source at the node.")],
    "HBLIN": [("S21 in dB", "s21(db)", "Smn / S(m,n) with TYPE R I M P PD D DB DBM; mixed mode SXYmn "
               "[rf p.262]."),
              ("Noise figures", "nf ssnf dsnf", "")],
    "HBLSP": [("S21 in dB", "s21(db)", "Only first-harmonic S-parameters [rf p.267]."),
              ("Two-port noise", "nfmin gamma_opt(m) gamma_opt(p) rn", "G_AS NF RN YOPT GAMMA_OPT NFMIN VN2 ZCOR GN "
               "RHON YCOR ZOPT IN2; node voltages are not supported (unchecked: typed forms (M) (P) of GAMMA_OPT "
               "taken from the 2008 .LIN guide)")],
    "SN": [("Node voltage (time)", "v(out)", "Time domain as for TRAN [rf p.135]."),
           ("Source current (time)", "i(vload)", "")],
    "SNFD": [("Harmonic of a node", "v(out)[1]", "Frequency domain of .SN/.SNOSC, same TYPE list as HB; "
              "one index (single tone) [rf p.135-136]."),
             ("Oscillation frequency", "hertz[1]", ".SNOSC [rf p.160]. Not needed for f0: the .snf# holds the columns "
              "n0 f0 without this probe (observed); a bare hertz is stored as par(hertz) with 0 in every row "
              "(observed 2026-12-14) (unchecked: whether hertz[1] gives a useful column on the installed version)")],
    "SNTRAN": [("Time-domain waveform of SNAC", "v(out)", "[rf p.198]")],
    "SNNOISE": [("Output noise", "onoise", "As .HBNOISE [rf p.215]."),
                ("Noise figures", "nf ssnf dsnf", ""),
                ("Input-referred noise", "inoise", "")],
    "SNXF": [("Transfer from a source", "tfv(src)", "[rf p.230-233]"),
             ("Transfer to a node", "tfi(node)", "")],
    "PHASENOISE": [
        ("Phase noise", "phnoise", "dBc/Hz versus offset frequency [rf p.168]."),
        ("Contribution of an element", "phnoise(m1)", ""),
        ("Accumulated jitter", "phnoise jitter", "JITTER writes .jt0/.printjt0 (TIE jitter in s vs time) "
         "[rf p.180]."),
        ("Noise types", "phnoise_flicker phnoise_stationary phnoise_cyclo", "Also phnoise_fdep, "
         "phnoise_findep, phnoise_cycloflicker [rf p.170]."),
        ("AM and total noise", "phnoise la ltotal onoise", "Needs .OPTION PHNOISEAMPM=1 [rf p.174]."),
    ],
    "ACPHASENOISE": [("Phase noise and jitter", "phnoise jitter", "PHNOISE in dBc/Hz; JITTER adds "
                      ".jt0/.printjt0 [rf p.186].")],
    "PTDNOISE": [("Output noise", "onoise", "Noise density at each frequency for each TIME point [rf p.222].")],
    "ENV": [("Harmonic envelope", "v(out)[1]", "Envelope of harmonic 1 [rf p.273-274].")],
}
PROBE_TEMPLATES["DC"].append(("DC mismatch total", "dcm_total", ".DCMATCH result [sa p.566]."))

MEASURE_TEMPLATES = {
    "TRAN": [
        ("Delay (50 % to 50 %)", "TRIG v(in) VAL='vdd/2' RISE=1 TARG v(out) VAL='vdd/2' FALL=1",
         "TRIG/TARG [cmdref p.172]; vdd is a parameter of the design."),
        ("Rise time (10-90 %)", "TRIG v(out) VAL='0.1*vdd' RISE=1 TARG v(out) VAL='0.9*vdd' RISE=1", ""),
        ("Fall time (90-10 %)", "TRIG v(out) VAL='0.9*vdd' FALL=1 TARG v(out) VAL='0.1*vdd' FALL=1", ""),
        ("Value at a time", "FIND v(out) AT=10n", "FIND ... AT= [cmdref p.177]."),
        ("Value when another crosses", "FIND v(out) WHEN v(in)=0.5 RISE=1", "FIND ... WHEN"),
        ("Time of a crossing", "WHEN v(out)=0.5 CROSS=1", ""),
        ("Average", "AVG v(out) FROM=10n TO=100n", "AVG/RMS/MIN/MAX/PP/INTEG [cmdref p.186-191]."),
        ("RMS", "RMS v(out) FROM=10n TO=100n", ""),
        ("Minimum", "MIN v(out) FROM=10n TO=100n", ""),
        ("Maximum", "MAX v(out) FROM=10n TO=100n", ""),
        ("Peak-to-peak", "PP v(out) FROM=10n TO=100n", ""),
        ("Integral (charge)", "INTEG i(vdd) FROM=10n TO=100n", ""),
        ("Average supply power", "PARAM='-avg_i*vdd'", "With a measure avg_i = AVG i(vdd)."),
        ("Slope at a time", "DERIV v(out) AT=10n", "DERIVATIVE [cmdref p.192]."),
        ("Expression", "PARAM='m1/m2'", "Combine earlier measures [cmdref p.184]."),
    ],
    "DC": [
        ("Value at a sweep point", "FIND v(out) AT=0.5", ""),
        ("Sweep value at a crossing", "WHEN v(out)=0.5", ""),
        ("Slope (gain) at a point", "DERIV v(out) AT=0.5", ""),
        ("Maximum", "MAX v(out)", ""),
        ("Minimum", "MIN v(out)", ""),
        ("Expression", "PARAM='m1-m2'", ""),
        ("DC mismatch sigma", "DCM_Total", ".DCMATCH [cmdref p.204-205]."),
    ],
    "AC": [
        ("DC gain (dB)", "FIND vdb(out) AT=1", "Use a frequency well below the first pole."),
        ("Peak gain (dB)", "MAX vdb(out)", ""),
        ("-3 dB bandwidth", "WHEN vdb(out)='gain_db-3' FALL=1", "gain_db = a DC-gain measure defined earlier "
         "(unchecked: a measure result inside the WHEN value expression is not stated in the reference)"),
        ("Unity-gain frequency", "WHEN vdb(out)=0 FALL=1", ""),
        ("Phase at unity gain", "FIND vp(out) WHEN vdb(out)=0 FALL=1", "Phase margin = 180 + this value "
         "for an inverting-free loop; add a PARAM measure."),
        ("Phase margin", "PARAM='180+ph_ugf'", "ph_ugf = 'Phase at unity gain' measure."),
        ("Loop-gain crossover (LSTB)", "WHEN lstb(db)=0 FALL=1", "[cmdref p.210]"),
        ("Phase margin (LSTB)", "FIND lstb(p) WHEN lstb(db)=0", "[cmdref p.210]"),
        ("AC mismatch", "ACM_Total", ".ACMATCH [cmdref p.204]."),
        ("NFmin at a frequency", "FIND nfmin AT=2.4g", "The .ac# file of HSPICE 2020 or newer holds NFMIN and NF "
         "in dB (observed); the 2008 guide describes a power ratio; what .MEASURE returns is not observed: compare "
         "with the viewer before using the number; with a bias SWEEP one row per bias point "
         "(unchecked: NFMIN in .MEASURE AC is not shown in the reference, only in .PRINT/.PROBE AC)"),
        ("Minimum of NFmin over the sweep axis", "MIN nfmin", "Minimum over the frequency points of each run or "
         "sweep member; the .ac# file of HSPICE 2020 or newer holds NFMIN in dB (observed), the 2008 guide "
         "describes a power ratio, what .MEASURE returns is not observed; the minimum over a bias sweep is "
         "found by the viewer's LNA noise summary "
         "(unchecked: NFMIN in .MEASURE AC is not shown in the reference, only in .PRINT/.PROBE AC)"),
    ],
    "FFT": [
        ("THD", "THD v(out) nbharm=9", "[cmdref p.207-209]; needs a .FFT of the signal."),
        ("SNR", "SNR v(out)", ""),
        ("SNDR", "SNDR v(out)", ""),
        ("ENOB", "ENOB v(out)", ""),
        ("SFDR", "SFDR v(out)", ""),
        ("Magnitude at a frequency", "FIND vm(out) AT=1meg", ""),
    ],
    "PHASENOISE": [
        ("Phase noise at an offset", "FIND phnoise at = 1meg", "[rf p.172]"),
        ("Offset where phase noise reaches a level", "WHEN phnoise=-100", ""),
        ("RMS over an offset range", "RMS phnoise FROM = 1k TO = 10meg", "func = RMS, AVG, MIN, MAX, PP."),
        ("Integrated phase noise", "INTEGRAL phnoise", "Default range = the .PHASENOISE sweep."),
        ("Slope at an offset", "DERIVATIVE phnoise AT = 1meg", ""),
        ("Period jitter", "PERJITTER phnoise UNITS=sec", "Full offset range; BER=val gives peak-to-peak "
         "[rf p.181-183]."),
        ("Cycle-to-cycle jitter", "CTCJITTER phnoise UNITS=sec", ""),
        ("RMS jitter over a band", "RMSJITTER phnoise from 1K to 100K units = rad",
         "Manual example [rf p.183]; PHJITTER, TRJITTER, LTJITTER take the same FROM/TO."),
    ],
    "ACPHASENOISE": [
        ("Period jitter", "PERJITTER phnoise", "[rf p.186]"),
        ("Phase jitter over a band", "PHJITTER phnoise FROM 1k TO 10meg", ""),
    ],
    "HB": [
        ("Fundamental power", "FIND P(Rload)[1] AT=1.95e9", "x = first swept variable of .HB [rf p.124]."),
        ("Fundamental power in dBm", "FIND '10.*LOG(P(Rload)[1,0]/1.e-3)' AT=1e-5", "Manual example: P(f1) "
         "at 10 uW input [rf p.126]."),
        ("Output IP3 (dBm)", "PARAM = '0.5*(3.*Pf1dBm-P2f1_f2dBm)'", "From two dBm measures of f1 and 2f1-f2."),
        ("AM-to-PM", "DERIV VP(outp,outn)[1] AT=1e-5", ""),
        ("Oscillation frequency", "FIND 'HERTZ[1]' at=0", "[rf p.333]"),
        ("HBAC conversion", "find v(out)[1,-1] at=0.8g", "HBAC mixer example [rf p.193]."),
    ],
    "HBTRAN": [("Peak-to-peak (time domain)", "PP v(out)", "x = time [rf p.126].")],
    "HBNOISE": [
        ("Noise figure at a frequency", "FIND ssnf AT = 0.91g", "x = input frequency band [rf p.207]."),
        ("RMS output noise", "RMS onoise FROM = 0.9g TO = 0.92g", ""),
        ("Input-referred noise", "FIND inoise AT = 0.91g", ""),
    ],
    "SNNOISE": [
        ("Noise figure at a frequency", "FIND ssnf AT = 0.91g", "Same forms as HBNOISE [rf p.215-217]."),
        ("Input-referred noise", "FIND inoise AT = 0.91g", ""),
    ],
    "PTDNOISE": [("Strobe jitter", "STROBEJITTER onoise FROM = 1e4 TO = 1e10", "[rf p.224]")],
    "SN": [("Value at a time", "find v(lo) at=0.5n", "Example only [rf L9703] (unchecked: no syntax section)")],
    "SNFD": [("Harmonic value", "find v(lo)[1] at=1", "Example only [rf L9708] (unchecked: no syntax section)")],
    "SNAC": [("SNAC conversion", "find v(out)[1,-1] at=0.8g", "Example only [rf L9703] (unchecked: the "
              "syntax section prints SN)")],
    "ENV": [("Harmonic envelope value", "FIND v(out)[1] AT=1u", "Same syntax as HB [rf p.274] (unchecked: "
             "the independent variable is described as 'the first tone')")],
}

# Helpers for the extra-lines editor: source statements of RF analyses [rf p.75-85].
# The tone index refers to the .HB TONES= list, starting at 1. HB sources are cosines, SIN sources sines:
# A sin(wt + phi) = A cos(wt + phi - 90 deg) [rf p.85].
SOURCE_TEMPLATES_NOTE = ("The tone index of 'hb mag phase harm tone' refers to the .HB TONES= list, starting at 1 "
                         "(TONES=1900MEG,1910MEG: tone 1 = 1.9 GHz, tone 2 = 1.91 GHz). HB sources are cosines "
                         "and SIN sources sines, so they differ by 90 degrees: A sin(wt + phi) = "
                         "A cos(wt + phi - 90 deg) [rf p.83-85].")
SOURCE_TEMPLATES = [
    ("HB voltage source", "Vlo lo 0 dc=0 hb 1.5 90 1 1",
     "hb mag phase harm tone: mag*cos(2*pi*harm*f[tone]*t + phase), phase in degrees; tone indexes the "
     ".HB TONES list starting at 1 [rf p.79-84]."),
    ("HB current source", "I1 1 2 dc=1mA hb 3mA 0. 1 1", "1 mA + 3 mA cos(2*pi*f1*t) [rf p.82]."),
    ("HB mixing product", "Vm input gnd dc=0.5 hb 0.2 0. 1 1 -1 2",
     "hb mag phase harm tone modharm modtone: frequency harm*f[tone] + modharm*f[modtone] (here f1 - f2) "
     "[rf p.83]."),
    ("Two-tone power source", "Vin rfin gnd dc=0 power=1 z0=50\n+ HB Pin:W 0 1 1\n+ HB Pin:W 0 1 2",
     "Two tones of Pin:W watts each from a 50 Ohm source, with .HB tones=900MEG,910MEG ... SWEEP Pin:dBm "
     "-50.0 0.0 2.0 [rf p.30-31]."),
    ("Power source (dBm)", "Vrf rf 0 power=dbm z0=50 hb -20 0 1 1",
     "power=0 (V/I, default) | 1 or W (available RMS power in W) | dbm; series z0, default 50 Ohm when "
     "power=1 [rf p.79-80]."),
    ("Norton power source", "Isrc in gnd HB 1.0e-3 0 1 1 power=1 z0=50", "1 mW available power [rf p.84]."),
    ("HBAC small-signal source", "Vrf rf 0 dc=0 hbac 1m 0", "HBAC mag phase for .HBAC [rf p.79]."),
    ("SNAC small-signal source", "vrf rf1 0 snac .001 24.0", "SNAC mag phase for .SNAC [rf L9696]."),
    ("Transient source used by HB", "Vin in 0 sin(0.1 1.0 2.e8 0. 0. 90) tranforhb=1",
     "TRANFORHB=1 uses the SIN/PULSE/PWL/VMRF/LFSR description for HB; 0 (default) ignores it when HB or DC "
     "is given. This SIN equals dc=0.1 hb 1.0 0.0 2 1 with .hb tone=1.e8 [rf p.82-83]."),
    ("Port with HB and HBAC", "P1 in 0 port=1 z0=50 hb 0.1 0 1 1 hbac 1m 0",
     "P element: [DC mag] [AC mag phase] [HBAC mag phase] [HB mag phase harm tone modharm modtone] "
     "[power=0|1|2|W|dbm] [Z0=val] [rf p.75]."),
    ("HBLIN port", "p1 RFin gnd port=1 HBLIN=(1,-1)", "Harmonic vector of the port for .HBLIN [rf p.261]."),
    ("HBOSC probe source", "ISRC drainP drainN 0 HBOSCVPROBE = 1.0",
     "Sets the .HBOSC probe instead of PROBENODE [rf p.146]."),
]


# ======================================================================== unchecked report
def unchecked_report():
    """Every statement, field and template whose syntax is not confirmed by the reference."""
    out = []
    for k in _ORDER:
        d = REGISTRY[k]
        if d.unchecked:
            out.append("%s (%s): %s" % (d.statement, d.label, d.unchecked_note))
        for f in d.fields:
            if f.unchecked:
                out.append("%s %s: %s" % (d.statement, f.label, f.unchecked_note))
    for what, table in ((".PROBE", PROBE_TEMPLATES), (".MEASURE", MEASURE_TEMPLATES)):
        for kw, items in sorted(table.items()):
            for label, tpl, hlp in items:
                if "unchecked" in hlp:
                    out.append("%s %s template %s (%s): %s" % (what, kw, tpl, label,
                                                               hlp[hlp.index("unchecked"):].rstrip(")")))
    for label, tpl, hlp in SOURCE_TEMPLATES:
        if "unchecked" in hlp:
            out.append("source template %s: %s" % (label, hlp))
    out.append(".PROBE SNAC / .PROBE HBOSC accepted as keywords but only the SN / HB forms are printed in the "
               "syntax sections of the RF guide")
    out.append(".DC forms not listed in the reference, written but flagged as notes: a nested second sweep "
               "after a typed (LIN/DEC/OCT/POI) first sweep; SWEEP MONTE=/DATA= after the plain start stop "
               "step form; DATA= or MONTE= with a typed second sweep")
    out.append("Measure-file suffixes of SN, SNFD, SNAC, SNNOISE, HBTR, ENV, ACPHASENOISE are not stated "
               "(the run-directory cleaning matches every <stem>.* file, so this does not matter there)")
    out.append(".OPTION SAMPLING_METHOD (Monte Carlo sampling setting of the setup): option name from "
               "general knowledge, not in the reference")
    out.append("Monte Carlo split runs: 'MONTE=n firstrun=k' per chunk is documented for .DC/.AC/.TRAN; the "
               ".HB sweep documents only MONTE=val, so 'firstrun' on .HB (split runs or a firstrun entered by "
               "the user) is unchecked; whether chunks reproduce the samples of one unsplit run (same seed) "
               "is not stated")
    return out
