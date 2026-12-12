"""
setup.py -- the Setup data model and its JSON file (no Qt).

One JSON file per netlist, `<netlist file name>.hspicetool.json` beside the netlist (e.g.
`amp.sp.hspicetool.json`). Paths under the setup file's directory are stored relative to it,
others absolute; in memory every path is absolute. Unknown top-level keys are kept and written
back; unknown keys inside entries are ignored. Saving is atomic (temp file + rename).
"""
import json
import math
import os
import tempfile
from collections import OrderedDict
from dataclasses import dataclass, field

from .analyses import Sweep

__all__ = [
    "SCHEMA_VERSION", "SetupError", "Simulator", "ModelFile", "Corner", "Param", "Options",
    "AnalysisEntry", "Monte", "Probe", "Measure", "Setup", "default_setup_path", "new_id",
    "atomic_write_text",
]

SCHEMA_VERSION = 1
SETUP_SUFFIX = ".hspicetool.json"


class SetupError(Exception):
    """The setup file cannot be read; the message names the file and the problem."""


# ======================================================================== helpers
def atomic_write_text(path, text):
    """Write text to path via a temporary file in the same directory and an atomic rename."""
    path = os.path.abspath(str(path))
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def default_setup_path(netlist_path):
    return os.path.abspath(str(netlist_path)) + SETUP_SUFFIX


def new_id(prefix, existing):
    """First '<prefix><n>' (n = 1, 2, ...) not in `existing`."""
    used = set(existing)
    n = 1
    while "%s%d" % (prefix, n) in used:
        n += 1
    return "%s%d" % (prefix, n)


def _s(v, default=""):
    return default if v is None else str(v)


def _b(v, default=True):
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _i(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _f(v, default):
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def _sdict(v):
    """dict of str -> str in the given order (None and non-dicts -> empty)."""
    if not isinstance(v, dict):
        return OrderedDict()
    return OrderedDict((str(k), _s(x)) for k, x in v.items())


def _slist(v):
    if not isinstance(v, (list, tuple)):
        return []
    return [_s(x) for x in v]


def _dlist(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _rel(path, base):
    if not path:
        return ""
    p = os.path.abspath(path)
    if base:
        b = os.path.abspath(base)
        try:
            if os.path.commonpath([p, b]) == b:
                return os.path.relpath(p, b).replace(os.sep, "/")
        except ValueError:
            pass
    return p


def _abs(text, base):
    if not text:
        return ""
    t = os.path.expanduser(text)
    if not os.path.isabs(t):
        t = os.path.join(base or os.getcwd(), t)
    return os.path.normpath(t)


# ======================================================================== records
@dataclass
class Simulator:
    command: str = "hspice"        # command line (shlex); may be a full path or a queue wrapper
    extra_args: str = ""
    threads: int = 0               # > 0 -> "-mt N"
    parallel_jobs: int = 1         # each job takes a licence

    def to_json(self):
        return OrderedDict([("command", self.command), ("extra_args", self.extra_args),
                            ("threads", self.threads), ("parallel_jobs", self.parallel_jobs)])

    @classmethod
    def from_json(cls, d):
        d = d if isinstance(d, dict) else {}
        return cls(_s(d.get("command"), "hspice") or "hspice", _s(d.get("extra_args")),
                   max(0, _i(d.get("threads"), 0)), max(1, _i(d.get("parallel_jobs"), 1)))


@dataclass
class ModelFile:
    id: str
    path: str
    kind: str = "lib"              # 'lib' | 'include'
    section: str = ""              # default section for kind='lib'
    enabled: bool = True

    def to_json(self, base=None):
        return OrderedDict([("id", self.id), ("path", _rel(self.path, base)), ("kind", self.kind),
                            ("section", self.section), ("enabled", self.enabled)])

    @classmethod
    def from_json(cls, d, base=None):
        kind = _s(d.get("kind"), "lib").lower()
        return cls(_s(d.get("id")), _abs(_s(d.get("path")), base), kind if kind in ("lib", "include") else "lib",
                   _s(d.get("section")), _b(d.get("enabled"), True))


@dataclass
class Corner:
    name: str
    enabled: bool = True
    sections: dict = field(default_factory=OrderedDict)   # model id -> section ('' = default, '-' = omit)
    temps: list = field(default_factory=list)             # floats; empty -> temp_nominal
    params: dict = field(default_factory=OrderedDict)     # name -> value text

    def to_json(self):
        return OrderedDict([("name", self.name), ("enabled", self.enabled),
                            ("sections", OrderedDict(self.sections)), ("temps", list(self.temps)),
                            ("params", OrderedDict(self.params))])

    @classmethod
    def from_json(cls, d):
        temps = []
        for t in d.get("temps") or []:
            x = _f(t, None)
            if x is not None:
                temps.append(x)
        return cls(_s(d.get("name")), _b(d.get("enabled"), True), _sdict(d.get("sections")), temps,
                   _sdict(d.get("params")))


@dataclass
class Param:
    name: str
    value_text: str
    enabled: bool = True

    def to_json(self):
        return OrderedDict([("name", self.name), ("value_text", self.value_text), ("enabled", self.enabled)])

    @classmethod
    def from_json(cls, d):
        return cls(_s(d.get("name")), _s(d.get("value_text")), _b(d.get("enabled"), True))


@dataclass
class Options:
    post: int = 2
    post_version: int = 2001
    probe: bool = False
    values: dict = field(default_factory=OrderedDict)     # key -> text ('' = bare key)
    raw_lines: list = field(default_factory=list)

    def to_json(self):
        return OrderedDict([("post", self.post), ("post_version", self.post_version), ("probe", self.probe),
                            ("values", OrderedDict(self.values)), ("raw_lines", list(self.raw_lines))])

    @classmethod
    def from_json(cls, d):
        d = d if isinstance(d, dict) else {}
        return cls(_i(d.get("post"), 2), _i(d.get("post_version"), 2001), _b(d.get("probe"), False),
                   _sdict(d.get("values")), _slist(d.get("raw_lines")))


@dataclass
class AnalysisEntry:
    id: str
    type: str
    enabled: bool = True
    values: dict = field(default_factory=OrderedDict)
    sweep: object = None                                   # analyses.Sweep or None

    def to_json(self):
        return OrderedDict([("id", self.id), ("type", self.type), ("enabled", self.enabled),
                            ("values", OrderedDict(self.values)),
                            ("sweep", self.sweep.to_json() if self.sweep is not None else None)])

    @classmethod
    def from_json(cls, d):
        return cls(_s(d.get("id")), _s(d.get("type")).upper(), _b(d.get("enabled"), True),
                   _sdict(d.get("values")), Sweep.from_json(d.get("sweep")))


@dataclass
class Monte:
    seed: str = ""                 # .OPTION SEED= (1..259200 or 'random')
    sampling: str = ""             # .OPTION SAMPLING_METHOD= (unchecked option name)
    values: dict = field(default_factory=OrderedDict)     # further Monte Carlo options
    split_jobs: int = 1

    def to_json(self):
        return OrderedDict([("seed", self.seed), ("sampling", self.sampling),
                            ("values", OrderedDict(self.values)), ("split_jobs", self.split_jobs)])

    @classmethod
    def from_json(cls, d):
        d = d if isinstance(d, dict) else {}
        return cls(_s(d.get("seed")), _s(d.get("sampling")), _sdict(d.get("values")),
                   max(1, _i(d.get("split_jobs"), 1)))


@dataclass
class Probe:
    analysis_keyword: str
    expr: str
    enabled: bool = True

    def to_json(self):
        return OrderedDict([("analysis_keyword", self.analysis_keyword), ("expr", self.expr),
                            ("enabled", self.enabled)])

    @classmethod
    def from_json(cls, d):
        return cls(_s(d.get("analysis_keyword")).upper(), _s(d.get("expr")), _b(d.get("enabled"), True))


@dataclass
class Measure:
    name: str
    analysis_keyword: str
    body_text: str
    enabled: bool = True
    spec_min: str = ""
    spec_max: str = ""
    unit: str = ""

    def to_json(self):
        return OrderedDict([("name", self.name), ("analysis_keyword", self.analysis_keyword),
                            ("body_text", self.body_text), ("enabled", self.enabled),
                            ("spec_min", self.spec_min), ("spec_max", self.spec_max), ("unit", self.unit)])

    @classmethod
    def from_json(cls, d):
        return cls(_s(d.get("name")), _s(d.get("analysis_keyword")).upper(), _s(d.get("body_text")),
                   _b(d.get("enabled"), True), _s(d.get("spec_min")), _s(d.get("spec_max")), _s(d.get("unit")))


_KNOWN = ("version", "netlist", "simulator", "temp_nominal", "models", "corners", "params", "options",
          "analyses", "monte", "probes", "measures", "extra_lines", "strip_netlist_controls", "gmid", "viewer")


@dataclass
class Setup:
    netlist: str = ""
    simulator: Simulator = field(default_factory=Simulator)
    temp_nominal: float = 27.0
    models: list = field(default_factory=list)
    corners: list = field(default_factory=list)
    params: list = field(default_factory=list)
    options: Options = field(default_factory=Options)
    analyses: list = field(default_factory=list)
    monte: Monte = field(default_factory=Monte)
    probes: list = field(default_factory=list)
    measures: list = field(default_factory=list)
    extra_lines: str = ""
    strip_netlist_controls: bool = True
    gmid: dict = field(default_factory=dict)
    viewer: dict = field(default_factory=dict)
    extra: dict = field(default_factory=OrderedDict)       # unknown top-level keys, written back
    warnings: list = field(default_factory=list)           # load-time notes (not saved)

    # ---- construction
    @classmethod
    def new(cls, netlist_path):
        return cls(netlist=os.path.abspath(str(netlist_path)))

    def model(self, model_id):
        for m in self.models:
            if m.id == model_id:
                return m
        return None

    def add_model(self, path, kind="lib", section=""):
        m = ModelFile(new_id("m", [x.id for x in self.models]), os.path.abspath(path), kind, section)
        self.models.append(m)
        return m

    def add_analysis(self, type_, values=None, sweep=None):
        from .analyses import default_values
        v = OrderedDict(default_values(type_))
        v.update(values or {})
        e = AnalysisEntry(new_id("a", [x.id for x in self.analyses]), type_.upper(), True, v, sweep)
        self.analyses.append(e)
        return e

    def add_default_probes(self, type_):
        """Append the default probes of an analysis type (AnalysisDef.default_probes) unless an identical probe
        (same keyword and expressions, case and spacing ignored) exists; returns the 'KEYWORD exprs' texts added."""
        from .analyses import get
        added = []
        for kw, expr in get(type_).default_probes:
            norm = (kw.upper(), " ".join(expr.lower().split()))
            if any((p.analysis_keyword.strip().upper(), " ".join(p.expr.lower().split())) == norm
                   for p in self.probes):
                continue
            self.probes.append(Probe(kw, expr))
            added.append("%s %s" % (kw, expr))
        return added

    # ---- JSON
    def to_json(self, base_dir=None):
        d = OrderedDict()
        d["version"] = SCHEMA_VERSION
        d["netlist"] = _rel(self.netlist, base_dir)
        d["simulator"] = self.simulator.to_json()
        d["temp_nominal"] = self.temp_nominal
        d["models"] = [m.to_json(base_dir) for m in self.models]
        d["corners"] = [c.to_json() for c in self.corners]
        d["params"] = [p.to_json() for p in self.params]
        d["options"] = self.options.to_json()
        d["analyses"] = [a.to_json() for a in self.analyses]
        d["monte"] = self.monte.to_json()
        d["probes"] = [p.to_json() for p in self.probes]
        d["measures"] = [m.to_json() for m in self.measures]
        d["extra_lines"] = self.extra_lines
        d["strip_netlist_controls"] = self.strip_netlist_controls
        d["gmid"] = self.gmid
        d["viewer"] = self.viewer
        for k, v in self.extra.items():
            if k not in d:
                d[k] = v
        return d

    @classmethod
    def from_json(cls, d, base_dir=None):
        if not isinstance(d, dict):
            raise SetupError("setup must be a JSON object, got %s" % type(d).__name__)
        s = cls()
        ver = _i(d.get("version"), 0)
        if ver > SCHEMA_VERSION:
            s.warnings.append("setup file version %d is newer than this tool (%d); unknown settings are "
                              "kept but not used" % (ver, SCHEMA_VERSION))
        s.netlist = _abs(_s(d.get("netlist")), base_dir)
        s.simulator = Simulator.from_json(d.get("simulator"))
        s.temp_nominal = _f(d.get("temp_nominal"), 27.0)
        s.models = [ModelFile.from_json(x, base_dir) for x in _dlist(d.get("models"))]
        s.corners = [Corner.from_json(x) for x in _dlist(d.get("corners"))]
        s.params = [Param.from_json(x) for x in _dlist(d.get("params"))]
        s.options = Options.from_json(d.get("options"))
        s.analyses = [AnalysisEntry.from_json(x) for x in _dlist(d.get("analyses"))]
        s.monte = Monte.from_json(d.get("monte"))
        s.probes = [Probe.from_json(x) for x in _dlist(d.get("probes"))]
        s.measures = [Measure.from_json(x) for x in _dlist(d.get("measures"))]
        s.extra_lines = _s(d.get("extra_lines"))
        s.strip_netlist_controls = _b(d.get("strip_netlist_controls"), True)
        s.gmid = d.get("gmid") if isinstance(d.get("gmid"), dict) else {}
        s.viewer = d.get("viewer") if isinstance(d.get("viewer"), dict) else {}
        s.extra = OrderedDict((k, v) for k, v in d.items() if k not in _KNOWN)
        ids = [m.id for m in s.models]
        for m in s.models:
            if not m.id or ids.count(m.id) > 1:
                old = m.id
                m.id = new_id("m", ids)
                ids.append(m.id)
                s.warnings.append("model file %s: id %r missing or duplicated, renamed %s" % (m.path, old, m.id))
        aids = [a.id for a in s.analyses]
        for a in s.analyses:
            if not a.id or aids.count(a.id) > 1:
                a.id = new_id("a", aids)
                aids.append(a.id)
        return s

    def dumps(self, base_dir=None):
        return json.dumps(self.to_json(base_dir), indent=2, ensure_ascii=False) + "\n"

    def save(self, path):
        """Atomic save; paths under the file's directory are stored relative to it."""
        path = os.path.abspath(str(path))
        return atomic_write_text(path, self.dumps(os.path.dirname(path)))

    @classmethod
    def load(cls, path):
        path = os.path.abspath(str(path))
        try:
            with open(path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except OSError as e:
            raise SetupError("cannot read setup %s: %s" % (path, e))
        except ValueError as e:
            raise SetupError("setup %s is not valid JSON: %s" % (path, e))
        return cls.from_json(d, os.path.dirname(path))

    @classmethod
    def load_or_new(cls, netlist_path, setup_path=None):
        """The saved setup of a netlist, or a new one when no file exists yet."""
        sp = setup_path or default_setup_path(netlist_path)
        if os.path.exists(sp):
            s = cls.load(sp)
            if not s.netlist:
                s.netlist = os.path.abspath(str(netlist_path))
            return s
        return cls.new(netlist_path)
