"""
model.py -- Qt-free state of the waveform viewer: graphs, strips, traces, cursors, zoom history and
the session (state() / restore_state()).

The model holds only *references* to data: a trace names its dataset (run label), analysis and
signal or expression, never arrays, so a session survives re-simulation and can be saved as JSON.
The data side (evaluating a trace on the loaded datasets) is in compute.py.

Colour slots: a trace takes the lowest free slot(s) of its graph (slot k: colour k mod 8, slots
8-15 dashed, 16-23 dotted). A family of up to 12 members takes one slot per member. Traces made by
"Plot for All Runs" (run_color) use the slot of their run, which is fixed per session.
"""
import copy
import json

from ...results.dataset import display_name

__all__ = ["Trace", "Strip", "Graph", "Session", "COMPLEX_MODES", "MODE_LABELS", "GRAPH_KINDS", "slot_dash",
           "analysis_base", "STEM_KINDS", "RECON_KINDS", "HARMONIC_KINDS", "STORED_KINDS", "TIME_KINDS", "NOISE_KINDS",
           "LOGX_KINDS", "PN_KINDS",
           "EXTRA_TITLES", "MAX_FAMILY_TRACES", "ZOOM_STEPS", "graph_title", "STATE_VERSION", "state_has_plots"]

STATE_VERSION = 1
COMPLEX_MODES = ("db20", "mag", "phase", "real", "imag", "gd", "dbm", "db10", "ratio")
MODE_LABELS = {"db10": "dB10", "ratio": "Ratio", "db20": "dB20", "mag": "Magnitude", "phase": "Phase", "real": "Real", "imag": "Imaginary",
               "gd": "Group delay", "dbm": "dBm"}
GRAPH_KINDS = ("sweep", "xy", "smith", "polar", "histogram", "eye", "spectrum")
TRACE_KINDS = ("signal", "expr", "measure", "recon", "harmonic", "hfreq")
STORED_KINDS = ("signal", "recon", "harmonic")   # kinds whose source is a stored signal name (shown by display_name)
MAX_FAMILY_TRACES = 12           # more members: one bundle curve
ZOOM_STEPS = 50
N_COLORS = 8
DASHES = ("solid", "dashed", "dotted")

_TITLES = {"tran": "Transient", "ac": "AC", "dc": "DC", "noise": "Noise", "sparam": "S-Parameters",
           "noiseparam": "Noise parameters", "op": "Operating point", "sp": "S-Parameters", "pz": "Pole-zero",
           "hb": "Harmonic balance", "hbosc": "HB oscillator", "hbac": "HB AC", "hbxf": "HB transfer",
           "hbtran": "HB transient", "sn": "Shooting Newton", "phasenoise": "Phase noise", "hbnoise": "HB noise", "pn": "Phase noise", "snpn": "SN phase noise",
           "snnoise": "SN noise", "env": "Envelope", "jitter": "Jitter", "snf": "SN spectrum", "snac": "SN AC",
           "snxf": "SN transfer", "xf": "Transfer function", "lin": "LIN S-parameters"}
EXTRA_TITLES = {}                                  # kind -> label, filled from the result readers when present
STEM_KINDS = ("hb", "hbosc", "hbac", "snf")      # harmonic spectra drawn as stems (snf: .SN spectrum, SNFD)
RECON_KINDS = ("hb", "hbosc", "hbac")            # time reconstruction offered (peak-phasor convention of .hb0)
HARMONIC_KINDS = ("hb", "hbosc", "snf")          # an f0 column is shown as the tone / oscillation frequency
TIME_KINDS = ("tran", "hbtran", "sn", "jitter", "trannoise")
PN_KINDS = ("pn", "snpn", "phasenoise", "hbnoise", "snnoise")      # x = offset frequency
NOISE_KINDS = ("noise",) + PN_KINDS
LOGX_KINDS = ("ac", "noise") + PN_KINDS         # always log x; other frequency kinds: when x spans > 2 decades


def analysis_base(analysis):
    """'tran#1' -> 'tran'."""
    return str(analysis).partition("#")[0].lower()


def graph_title(analysis):
    """'tran' -> 'Transient', 'tran#1' -> 'Transient #1', other names as they are."""
    a = str(analysis)
    base, sep, tail = a.partition("#")
    t = _TITLES.get(base.lower()) or EXTRA_TITLES.get(base.lower()) or base
    return t + (" #" + tail if sep else "")


def slot_dash(slot):
    """Line style of a colour slot: 0-7 solid, 8-15 dashed, 16 on dotted."""
    return DASHES[min(2, max(0, int(slot)) // N_COLORS)]


def _num_or_none(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _range_or_none(r):
    if not isinstance(r, (list, tuple)) or len(r) != 2:
        return None
    a, b = _num_or_none(r[0]), _num_or_none(r[1])
    if a is None or b is None or not a < b:
        return None
    return [a, b]


# ============================================================================ trace
class Trace(object):
    """One plotted quantity: (dataset, analysis, source) plus how it is drawn.

    kind 'signal': source is a stored signal name; 'expr': a calculator expression; 'measure': a
    scalar expression evaluated per sweep member (x = sweep value) or per run (x = run index) of
    `runs`. x_source (optional) makes an X-Y curve yvsy(source, x_source). members: None = all.
    kind 'harmonic': one harmonic (opts['index'] of the frequency list) of a stored signal across the sweep members;
    'hfreq': the frequency of harmonic opts['harmonic'] of a harmonic table (the x of the row whose index column
    `source`, n0, equals it) across the sweep members, labelled 'H<k>' (compute._evaluate_hfreq_trace).
    A stored name (kinds 'signal', 'recon', 'harmonic') is shown in its display form (`v(op` as `v(op)`,
    dataset.display_name) but kept as stored in source, key() and to_dict(); expressions are shown as typed.
    """

    DEFAULTS = dict(id="", dataset="", analysis="", source="", kind="signal", mode="db20", name=None, visible=True,
                    slots=None, color=None, width=1.5, dash="auto", markers=False, members=None, envelope=False,
                    group=None, run_color=False, x_source=None, runs=None, opts=None)

    def __init__(self, **kw):
        for k, v in self.DEFAULTS.items():
            setattr(self, k, copy.deepcopy(kw.pop(k, v)))
        if kw:
            raise TypeError("Trace: unknown field(s) %s" % ", ".join(sorted(kw)))
        if self.slots is None:
            self.slots = []
        if self.opts is None:
            self.opts = {}

    # ------------------------------------------------------------------ naming
    @property
    def shown_source(self):
        """The source as shown: a stored signal name in its display form, an expression as typed."""
        return display_name(self.source) if self.kind in STORED_KINDS else self.source

    @property
    def label(self):
        """Display name: the user's rename, else the shown source (with the x expression for X-Y)."""
        if self.name:
            return self.name
        src = self.shown_source
        if self.x_source:
            return "%s vs %s" % (src, display_name(self.x_source) if self.kind in STORED_KINDS else self.x_source)
        if self.kind == "recon":
            return "time(%s)" % src
        if self.kind == "harmonic":
            return "%s [H%s]" % (src, self.opts.get("index", "?"))
        if self.kind == "hfreq":
            return "H%s" % self.opts.get("harmonic", "?")
        return src

    def key(self):
        """Re-binding key after a reload: (dataset label, analysis, source, x source)."""
        return (self.dataset, self.analysis, self.kind, self.source, self.x_source or "")

    def to_dict(self):
        return dict((k, copy.deepcopy(getattr(self, k))) for k in self.DEFAULTS)

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict):
            raise ValueError("trace entry is not an object")
        kw = dict((k, d[k]) for k in cls.DEFAULTS if k in d)
        t = cls(**kw)
        t.id = str(t.id or "")
        t.kind = t.kind if t.kind in TRACE_KINDS else "signal"
        t.mode = t.mode if t.mode in COMPLEX_MODES else "db20"
        t.dash = t.dash if t.dash in DASHES + ("auto",) else "auto"
        try:
            t.width = float(t.width)
        except (TypeError, ValueError):
            t.width = 1.5
        t.slots = [int(s) for s in (t.slots or []) if isinstance(s, (int, float))]
        if t.members is not None:
            t.members = [int(m) for m in t.members if isinstance(m, (int, float))]
        if t.runs is not None:
            t.runs = [str(r) for r in t.runs]
        if not isinstance(t.opts, dict):
            t.opts = {}
        t.visible = bool(t.visible)
        return t


# ============================================================================ strip and graph
class Strip(object):
    """A plot of a graph with its own y axis; strips of a graph share the x axis."""

    def __init__(self, id="", logy=False, height=1.0, yrange=None, hcursors=None):
        self.id = id
        self.traces = []
        self.logy = bool(logy)
        self.height = float(height) if height else 1.0
        self.yrange = _range_or_none(yrange)
        hc = list(hcursors) if isinstance(hcursors, (list, tuple)) else [None, None]
        self.hcursors = [_num_or_none(v) for v in (hc + [None, None])[:2]]

    def units(self, unit_of):
        """Sorted distinct units of the strip's traces (unit_of(trace) -> str)."""
        out = []
        for t in self.traces:
            u = unit_of(t)
            if u not in out:
                out.append(u)
        return out

    def to_dict(self):
        return {"id": self.id, "logy": self.logy, "height": self.height, "yrange": self.yrange,
                "hcursors": list(self.hcursors), "traces": [t.to_dict() for t in self.traces]}


class Graph(object):
    """A tab: kind 'sweep' (x = the analysis' sweep variable), 'xy', 'smith', 'polar', 'histogram', 'eye',
    'spectrum'. xkey names the x quantity; graphs with the same xkey share cursor positions."""

    def __init__(self, id="", kind="sweep", title="", analysis="", xkey="", logx=False, grid=True, points=False,
                 xrange=None, params=None):
        self.id = id
        self.kind = kind if kind in GRAPH_KINDS else "sweep"
        self.title = title or graph_title(analysis)
        self.analysis = analysis
        self.xkey = xkey or analysis
        self.logx = bool(logx)
        self.grid = bool(grid)
        self.points = bool(points)
        self.xrange = _range_or_none(xrange)
        self.params = dict(params or {})
        self.strips = []
        self.active = 0                       # index of the active strip
        self._zoom = []                       # zoom history: list of views
        self._zpos = -1

    # ------------------------------------------------------------------ traces and slots
    def traces(self):
        return [t for s in self.strips for t in s.traces]

    def used_slots(self):
        used = set()
        for t in self.traces():
            used.update(t.slots)
        return used

    def free_slots(self, n=1, used=None):
        """The n lowest slots not used in this graph."""
        used = self.used_slots() if used is None else set(used)
        out, k = [], 0
        while len(out) < n:
            if k not in used:
                out.append(k)
            k += 1
        return out

    def strip_of(self, trace_id):
        for i, s in enumerate(self.strips):
            for t in s.traces:
                if t.id == trace_id:
                    return i
        return -1

    def find(self, trace_id):
        for s in self.strips:
            for t in s.traces:
                if t.id == trace_id:
                    return t
        return None

    def active_strip(self):
        if not self.strips:
            return None
        self.active = min(max(self.active, 0), len(self.strips) - 1)
        return self.strips[self.active]

    # ------------------------------------------------------------------ zoom history
    def push_zoom(self, view):
        """Record a view {'x': [a, b], 'y': {strip_id: [a, b]}} after a zoom; drops the redo tail."""
        view = copy.deepcopy(view)
        if self._zpos >= 0 and self._zoom[self._zpos] == view:
            return
        del self._zoom[self._zpos + 1:]
        self._zoom.append(view)
        if len(self._zoom) > ZOOM_STEPS:
            del self._zoom[:len(self._zoom) - ZOOM_STEPS]
        self._zpos = len(self._zoom) - 1

    def prev_zoom(self):
        """The view before the current one, or None at the start of the history."""
        if self._zpos <= 0:
            return None
        self._zpos -= 1
        return copy.deepcopy(self._zoom[self._zpos])

    def next_zoom(self):
        if self._zpos >= len(self._zoom) - 1:
            return None
        self._zpos += 1
        return copy.deepcopy(self._zoom[self._zpos])

    def zoom_depth(self):
        return len(self._zoom), self._zpos

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "title": self.title, "analysis": self.analysis, "xkey": self.xkey,
                "logx": self.logx, "grid": self.grid, "points": self.points, "xrange": self.xrange,
                "params": copy.deepcopy(self.params), "active": self.active,
                "strips": [s.to_dict() for s in self.strips]}


# ============================================================================ session
def state_has_plots(d):
    """True when a viewer state (Session.state()) holds a graph, a measurement or a placed cursor; panels, specs,
    run colours and the calculator history alone do not count."""
    if not isinstance(d, dict):
        return False
    if d.get("graphs") or d.get("measurements"):
        return True
    cur = d.get("cursors")
    return isinstance(cur, dict) and any(isinstance(v, dict) and any(x is not None for x in v.values())
                                         for v in cur.values())


class Session(object):
    """Everything the viewer shows, without data: graphs, cursors, measurements, panels, run colours."""

    PANELS = ("browser", "traces", "runs", "measurements")

    def __init__(self):
        self.graphs = []
        self.active_graph = 0
        self.cursors = {}                     # xkey -> {"A": x|None, "B": x|None}
        self.measurements = []                # [{"expr":, "analysis":}]
        self.panels = dict((p, True) for p in self.PANELS)
        self.overlay = False
        self.snap = False
        self.hidden_runs = []
        self.run_slots = {}                   # dataset label -> colour slot (fixed for the session)
        self.history = []                     # calculator history (most recent last)
        self.specs = {}                       # measure -> [lo, hi, unit]
        self._next = 1

    # ------------------------------------------------------------------ ids
    def new_id(self, prefix):
        i = self._next
        self._next += 1
        return "%s%d" % (prefix, i)

    def _bump(self, ident):
        digits = "".join(c for c in str(ident) if c.isdigit())
        if digits:
            self._next = max(self._next, int(digits) + 1)

    # ------------------------------------------------------------------ graphs
    def add_graph(self, kind="sweep", analysis="", title="", xkey="", logx=False, params=None):
        g = Graph(self.new_id("g"), kind, title, analysis, xkey, logx, params=params)
        self.graphs.append(g)
        self.active_graph = len(self.graphs) - 1
        return g

    def find_graph(self, kind, analysis=None, xkey=None, title=None):
        for g in self.graphs:
            if g.kind != kind:
                continue
            if analysis is not None and g.analysis != analysis:
                continue
            if xkey is not None and g.xkey != xkey:
                continue
            if title is not None and g.title != title:
                continue
            return g
        return None

    def graph(self, gid):
        for g in self.graphs:
            if g.id == gid:
                return g
        return None

    def current(self):
        if not self.graphs:
            return None
        self.active_graph = min(max(self.active_graph, 0), len(self.graphs) - 1)
        return self.graphs[self.active_graph]

    def remove_graph(self, gid):
        self.graphs = [g for g in self.graphs if g.id != gid]
        self.active_graph = min(self.active_graph, max(0, len(self.graphs) - 1))

    def locate(self, trace_id):
        """(graph, strip index, trace) or (None, -1, None)."""
        for g in self.graphs:
            i = g.strip_of(trace_id)
            if i >= 0:
                return g, i, g.find(trace_id)
        return None, -1, None

    def all_traces(self):
        return [t for g in self.graphs for t in g.traces()]

    # ------------------------------------------------------------------ run colours
    def run_slot(self, label):
        """Fixed colour slot of a run: the order in which runs were first seen."""
        if label not in self.run_slots:
            self.run_slots[label] = len(self.run_slots)
        return self.run_slots[label]

    def note_runs(self, labels):
        for lb in labels:
            self.run_slot(lb)

    # ------------------------------------------------------------------ traces
    def add_trace(self, graph, trace, where="new", n_slots=1):
        """Add `trace` to `graph`: where = 'new' (a new strip at the end), 'active', or a strip index.

        Assigns the id and colour slots (lowest free; run colour for run_color traces). Returns the strip index.
        """
        if not trace.id or self.locate(trace.id)[2] is not None:
            trace.id = self.new_id("t")
        if trace.run_color and trace.dataset:
            trace.slots = [self.run_slot(trace.dataset)]
        elif not trace.slots:
            trace.slots = graph.free_slots(max(1, int(n_slots)))
        if where == "active" and graph.strips:
            idx = graph.active
        elif isinstance(where, int) and 0 <= where < len(graph.strips):
            idx = where
        else:
            graph.strips.append(Strip(self.new_id("s")))
            idx = len(graph.strips) - 1
        graph.strips[idx].traces.append(trace)
        graph.active = idx
        return idx

    def set_slot_count(self, trace, n):
        """Resize the slot list of a family trace (members shown individually) keeping its first slot."""
        g, _, _ = self.locate(trace.id)
        if g is None or trace.run_color:
            return
        n = max(1, int(n))
        if len(trace.slots) == n:
            return
        if len(trace.slots) > n:
            trace.slots = trace.slots[:n]
            return
        used = g.used_slots()
        trace.slots = trace.slots + g.free_slots(n - len(trace.slots), used)

    def remove_trace(self, trace_id):
        """Delete a trace; an emptied strip is removed (its slots become free)."""
        g, i, t = self.locate(trace_id)
        if t is None:
            return False
        s = g.strips[i]
        s.traces = [x for x in s.traces if x.id != trace_id]
        if not s.traces:
            del g.strips[i]
            g.active = min(g.active, max(0, len(g.strips) - 1))
        return True

    def move_trace(self, trace_id, where):
        """Move a trace to strip index `where` or to a new strip ('new'). Returns the new strip index."""
        g, i, t = self.locate(trace_id)
        if t is None:
            return -1
        if where != "new" and (not isinstance(where, int) or not 0 <= where < len(g.strips)):
            raise ValueError("move_trace: no strip %r" % (where,))
        target = g.strips[where] if where != "new" else None
        g.strips[i].traces = [x for x in g.strips[i].traces if x.id != trace_id]
        if target is None:
            target = Strip(self.new_id("s"))
            g.strips.append(target)
        target.traces.append(t)
        empty = [k for k, s in enumerate(g.strips) if not s.traces]
        for k in reversed(empty):
            del g.strips[k]
        idx = g.strips.index(target)
        g.active = idx
        return idx

    def merge_strip(self, graph, index, direction):
        """Merge strip `index` into its neighbour above (direction -1) or below (+1); returns the target index."""
        j = index + direction
        if not (0 <= index < len(graph.strips) and 0 <= j < len(graph.strips)):
            return -1
        src, dst = graph.strips[index], graph.strips[j]
        if direction < 0:
            dst.traces.extend(src.traces)
        else:
            dst.traces[:0] = src.traces
        del graph.strips[index]
        graph.active = graph.strips.index(dst)
        return graph.active

    def merge_all(self, graph):
        if len(graph.strips) <= 1:
            return
        first = graph.strips[0]
        for s in graph.strips[1:]:
            first.traces.extend(s.traces)
        del graph.strips[1:]
        graph.active = 0

    def split_all(self, graph):
        """One strip per trace (the first strip keeps its settings)."""
        out = []
        for s in graph.strips:
            for k, t in enumerate(s.traces):
                if k == 0:
                    ns = Strip(s.id, s.logy, s.height, s.yrange, s.hcursors)
                else:
                    ns = Strip(self.new_id("s"), s.logy)
                ns.traces = [t]
                out.append(ns)
        graph.strips = out
        graph.active = min(graph.active, max(0, len(out) - 1))

    def delete_strip(self, graph, index):
        if 0 <= index < len(graph.strips):
            del graph.strips[index]
            graph.active = min(graph.active, max(0, len(graph.strips) - 1))

    def solo(self, trace_id):
        """Show only this trace in its strip; a second call on the soloed trace shows all again."""
        g, i, t = self.locate(trace_id)
        if t is None:
            return
        others = [x for x in g.strips[i].traces if x.id != trace_id]
        if t.visible and others and not any(x.visible for x in others):
            for x in others:
                x.visible = True
        else:
            t.visible = True
            for x in others:
                x.visible = False

    # ------------------------------------------------------------------ cursors
    def cursor(self, xkey, which):
        return self.cursors.get(xkey, {}).get(which)

    def set_cursor(self, xkey, which, x):
        if which not in ("A", "B"):
            raise ValueError("cursor must be 'A' or 'B'")
        self.cursors.setdefault(xkey, {"A": None, "B": None})[which] = _num_or_none(x)

    def clear_cursors(self, xkey=None):
        if xkey is None:
            self.cursors = {}
        else:
            self.cursors.pop(xkey, None)

    # ------------------------------------------------------------------ measurements
    def add_measurement(self, expr, analysis, label=None, tooltip=None, unit=None):
        """Add (expr, analysis) unless listed; returns the index of its row. label/tooltip/unit: optional display
        overrides (the integrated-jitter helper shows its formula and the unit s)."""
        for i, m in enumerate(self.measurements):
            if m["expr"] == expr and m["analysis"] == analysis:
                return i
        m = {"expr": expr, "analysis": analysis}
        for k, v in (("label", label), ("tooltip", tooltip), ("unit", unit)):
            if v is not None:
                m[k] = str(v)
        self.measurements.append(m)
        return len(self.measurements) - 1

    def push_history(self, expr, limit=50):
        if not expr:
            return
        if expr in self.history:
            self.history.remove(expr)
        self.history.append(expr)
        del self.history[:-limit]

    # ------------------------------------------------------------------ state
    def state(self):
        """JSON-serialisable snapshot (dicts, lists, strings, numbers, None)."""
        return {
            "version": STATE_VERSION,
            "graphs": [g.to_dict() for g in self.graphs],
            "active_graph": self.active_graph,
            "cursors": copy.deepcopy(self.cursors),
            "measurements": copy.deepcopy(self.measurements),
            "panels": dict(self.panels),
            "overlay": self.overlay,
            "snap": self.snap,
            "hidden_runs": list(self.hidden_runs),
            "run_slots": dict(self.run_slots),
            "history": list(self.history),
            "specs": copy.deepcopy(self.specs),
        }

    def to_json(self):
        return json.dumps(self.state(), indent=1, sort_keys=True)

    @classmethod
    def from_state(cls, d):
        """Rebuild from state(); tolerant: unknown keys are ignored, malformed entries skipped."""
        s = cls()
        if not isinstance(d, dict):
            return s
        for gd in d.get("graphs") or []:
            if not isinstance(gd, dict):
                continue
            g = Graph(str(gd.get("id") or ""), gd.get("kind", "sweep"), str(gd.get("title") or ""),
                      str(gd.get("analysis") or ""), str(gd.get("xkey") or ""), gd.get("logx", False),
                      gd.get("grid", True), gd.get("points", False), gd.get("xrange"),
                      gd.get("params") if isinstance(gd.get("params"), dict) else None)
            if not g.id:
                g.id = s.new_id("g")
            s._bump(g.id)
            for sd in gd.get("strips") or []:
                if not isinstance(sd, dict):
                    continue
                st = Strip(str(sd.get("id") or ""), sd.get("logy", False), sd.get("height", 1.0), sd.get("yrange"),
                           sd.get("hcursors"))
                if not st.id:
                    st.id = s.new_id("s")
                s._bump(st.id)
                for td in sd.get("traces") or []:
                    try:
                        t = Trace.from_dict(td)
                    except (ValueError, TypeError):
                        continue
                    if not t.source:
                        continue
                    if not t.id:
                        t.id = s.new_id("t")
                    s._bump(t.id)
                    st.traces.append(t)
                if st.traces or g.kind != "sweep":
                    g.strips.append(st)
            try:
                g.active = int(gd.get("active", 0))
            except (TypeError, ValueError):
                g.active = 0
            g.active = min(max(g.active, 0), max(0, len(g.strips) - 1))
            s.graphs.append(g)
        try:
            s.active_graph = int(d.get("active_graph", 0))
        except (TypeError, ValueError):
            s.active_graph = 0
        s.active_graph = min(max(0, s.active_graph), max(0, len(s.graphs) - 1))
        cur = d.get("cursors")
        if isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(v, dict):
                    s.cursors[str(k)] = {"A": _num_or_none(v.get("A")), "B": _num_or_none(v.get("B"))}
        for m in d.get("measurements") or []:
            if isinstance(m, dict) and m.get("expr"):
                s.add_measurement(str(m["expr"]), str(m.get("analysis") or ""), m.get("label"), m.get("tooltip"),
                                  m.get("unit"))
        pan = d.get("panels")
        if isinstance(pan, dict):
            for k in cls.PANELS:
                if k in pan:
                    s.panels[k] = bool(pan[k])
        s.overlay = bool(d.get("overlay", False))
        s.snap = bool(d.get("snap", False))
        s.hidden_runs = [str(x) for x in (d.get("hidden_runs") or [])]
        rs = d.get("run_slots")
        if isinstance(rs, dict):
            for k, v in rs.items():
                if isinstance(v, (int, float)):
                    s.run_slots[str(k)] = int(v)
        s.history = [str(x) for x in (d.get("history") or [])][-50:]
        sp = d.get("specs")
        if isinstance(sp, dict):
            for k, v in sp.items():
                if isinstance(v, (list, tuple)) and len(v) >= 2:
                    s.specs[str(k)] = [_num_or_none(v[0]), _num_or_none(v[1]), str(v[2]) if len(v) > 2 else ""]
        return s

    @classmethod
    def from_json(cls, text):
        return cls.from_state(json.loads(text))
