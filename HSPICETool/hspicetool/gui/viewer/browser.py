"""
browser.py -- the results tree: dataset -> analysis -> signals (grouped by instance path), a Measures node
with the scalar results and a Files node with the text results, a filter field and type toggles.

Signals are added to the tree only when their analysis is expanded or a filter is typed, so a run with
thousands of signals opens instantly. Double-click plots; items drag onto strips (MIME plotarea.MIME,
JSON list of {dataset, analysis, name}); the context menu offers every plot action of the host.

Signal names are shown in their display form (`v(op` as `v(op)`, dataset.display_name); the stored name stays in
the item data and the drag payload. The plain-text drag (into the calculator) is the expression form.
"""
import fnmatch
import json

import numpy as np
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from ...results.dataset import canonical_name, display_name
from . import compute as C
from . import style
from .loading import dataset_status, text_files
from .model import graph_title, analysis_base, STEM_KINDS
from .plotarea import MIME, eng
from .style import E

ROLE = E.UserRole
PLACEHOLDER = "__lazy__"
MAX_SHOWN = 400                      # filtered matches shown per analysis
COMPLEX_KINDS = ("ac", "sparam", "hb", "hbac", "hbosc", "xf", "lin", "snac", "snxf", "hbxf", "noiseparam", "snf")


def loaded_points(table):
    """Points of the first sweep member if its block is already in memory (never forces a lazy load)."""
    blocks = getattr(table, "_blocks", None)
    if not blocks:
        return None
    b = blocks[0]
    x = getattr(b, "_x", None)
    if x is None:
        src = getattr(b, "_src", None)
        if isinstance(src, tuple) and len(src) == 2:
            try:
                return int(len(src[0]))
            except TypeError:
                return None
        return None
    return int(x.size)


def kind_of(name, unit):
    """'v' (voltage), 'i' (current) or 'o' (other) for the type toggles."""
    n = canonical_name(name)
    if n.startswith("v(") or unit == "V":
        return "v"
    if n.startswith("i(") or unit == "A":
        return "i"
    return "o"


def split_path(name):
    """('x1.x2.', leaf) of a hierarchical signal name such as v(x1.x2.net5); ('', name) when flat."""
    inner = name
    pre = ""
    if "(" in name and name.endswith(")"):
        pre, inner = name.split("(", 1)
        inner = inner[:-1]
    if "," in inner or "." not in inner:
        return "", name
    parts = inner.split(".")
    return ".".join(parts[:-1]) + ".", name


def match(name, pattern):
    """Case-insensitive substring, or glob when the pattern has * ? [."""
    if not pattern:
        return True
    n, p = name.lower(), pattern.lower()
    if any(ch in p for ch in "*?["):
        return fnmatch.fnmatchcase(n, p) or fnmatch.fnmatchcase(n, "*" + p + "*")
    return p in n


class _Tree(QtWidgets.QTreeWidget):
    def mimeData(self, items):
        payload = []
        for it in items:
            d = it.data(0, ROLE)
            if isinstance(d, dict) and d.get("type") == "signal":
                payload.append({"dataset": d["dataset"], "analysis": d["analysis"], "name": d["name"]})
        md = QtCore.QMimeData()
        md.setData(MIME, QtCore.QByteArray(json.dumps(payload).encode("utf-8")))
        md.setText("\n".join(C.expression_name(p["name"]) for p in payload))
        return md

    def mimeTypes(self):
        return [MIME, "text/plain"]


class Browser(QtWidgets.QWidget):
    """host: plot_signals(payload, where, mode), browser_menu(menu, payload, item_data), open_text(path),
    run_hidden(label)."""

    def __init__(self, host, parent=None):
        super(Browser, self).__init__(parent)
        self.host = host
        self.ctx = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        row = QtWidgets.QHBoxLayout()
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("Filter signals (text or glob, also x1.x2.)")
        self.filter.setClearButtonEnabled(True)
        row.addWidget(self.filter, 1)
        self.toggles = {}
        for key, txt, tip in (("v", "V", "voltages"), ("i", "I", "currents"), ("o", "…", "other signals")):
            b = QtWidgets.QToolButton()
            b.setText(txt)
            b.setCheckable(True)
            b.setChecked(True)
            b.setToolTip("Show %s" % tip)
            b.toggled.connect(self._refilter)
            row.addWidget(b)
            self.toggles[key] = b
        lay.addLayout(row)
        self.tree = _Tree()
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(E.ExtendedSelection)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(E.DragOnly)
        self.tree.setContextMenuPolicy(E.CustomContextMenu)
        self.tree.setUniformRowHeights(True)
        self.tree.itemExpanded.connect(self._expanded)
        self.tree.itemDoubleClicked.connect(self._double)
        self.tree.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.tree, 1)
        self.hint = QtWidgets.QLabel("Open a run (File › Open) to list its signals")
        self.hint.setObjectName("emptyHint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._refilter)
        self.filter.textChanged.connect(lambda *_: self._timer.start())

    # ------------------------------------------------------------------ population
    def set_data(self, ctx):
        """Rebuild the tree from a DataContext, keeping the expanded nodes."""
        self.ctx = ctx
        expanded = self._expanded_keys()
        self.tree.clear()
        for lb, ds in ctx.datasets.items():
            top = QtWidgets.QTreeWidgetItem([lb])
            top.setData(0, ROLE, {"type": "dataset", "dataset": lb})
            st = dataset_status(ds)
            top.setIcon(0, self._status_icon(st))
            tip = [lb, "status: %s" % (st or "unknown")]
            warns = getattr(ds, "warnings", None) or []
            if warns:
                tip += ["%d warning(s):" % len(warns)] + list(warns[:8])
            if ds.path:
                tip.append(str(ds.path))
            top.setToolTip(0, "\n".join(tip))
            self.tree.addTopLevelItem(top)
            for t in ds.tables:
                self._analysis_item(top, lb, t)
            if ds.scalars:
                m = QtWidgets.QTreeWidgetItem(["Measures (%d)" % len(ds.scalars)])
                m.setData(0, ROLE, {"type": "measures", "dataset": lb})
                top.addChild(m)
                for k, v in ds.scalars.items():
                    if isinstance(v, (list, tuple, np.ndarray)):
                        arr = np.asarray(v, dtype=float)
                        txt = "%s   %d samples" % (k, arr.size)
                    else:
                        txt = "%s = %s" % (k, "failed" if v is None or (isinstance(v, float) and v != v)
                                           else eng(v, getattr(v, "unit", ""), 5))
                    it = QtWidgets.QTreeWidgetItem([txt])
                    it.setData(0, ROLE, {"type": "scalar", "dataset": lb, "name": k,
                                         "swept": isinstance(v, (list, tuple, np.ndarray))})
                    m.addChild(it)
            files = text_files(ds)
            if files:
                f = QtWidgets.QTreeWidgetItem(["Files (%d)" % len(files)])
                f.setData(0, ROLE, {"type": "files", "dataset": lb})
                top.addChild(f)
                for name, path in files:
                    it = QtWidgets.QTreeWidgetItem([name])
                    it.setData(0, ROLE, {"type": "file", "dataset": lb, "path": path})
                    it.setToolTip(0, path)
                    f.addChild(it)
            top.setExpanded(len(ctx.datasets) <= 4 or ("dataset", lb) in expanded)
        for it in self._iter_items():
            d = it.data(0, ROLE)
            if isinstance(d, dict) and d.get("type") == "analysis" and ("analysis", d["dataset"], d["analysis"]) in expanded:
                it.setExpanded(True)
        self.hint.setVisible(not ctx.datasets)
        if self.filter.text():
            self._refilter()

    def _analysis_item(self, top, lb, t):
        n = t.n_members()
        k = loaded_points(t)
        pts = ("%d pts" % k) if k is not None else ""
        txt = "%s · %s" % (graph_title(t.analysis), pts) if pts else graph_title(t.analysis)
        if n > 1:
            txt += " · %d members: %s" % (n, t.sweep_name or "sweep")
        if n == 0:
            txt += " · no data"
        facts = C.harmonic_summary(t)                # harmonic tables: f0, harmonics (values read at open, no load)
        if facts is not None and facts[0]:
            txt += " · " + facts[0]
        it = QtWidgets.QTreeWidgetItem([txt])
        it.setData(0, ROLE, {"type": "analysis", "dataset": lb, "analysis": t.analysis})
        shown = [nm for nm in t.names if not C.harmonic_index_column(t, nm)]
        tip = "%s: %d signals against %s%s" % (t.analysis, len(shown), t.xname, (" (%s)" % t.xunit) if t.xunit else "")
        if len(shown) < len(t.names):
            tip += "\nindex columns not listed as signals (usable in expressions): %s" % ", ".join(
                nm for nm in t.names if nm not in shown)
        if facts is not None:
            tip += "\n" + facts[1]
        fa = C.frequency_action_text(t)              # swept harmonic table: frequency of a harmonic vs the sweep
        if fa:
            tip += ("\n%s (context menu of this item, a signal or a trace): the frequency of a chosen harmonic in each "
                    "member against %s" % (fa, t.sweep_name or "the sweep"))
        it.setToolTip(0, tip)
        it.setChildIndicatorPolicy(E.ShowIndicator)
        ph = QtWidgets.QTreeWidgetItem([PLACEHOLDER])
        it.addChild(ph)
        top.addChild(it)

    def _status_icon(self, st):
        col = {"ok": "success", "warning": "warning", "error": "error", "aborted": "error", "empty": "dimFG"}.get(
            st or "", "dimFG")
        pm = QtGui.QPixmap(12, 12)
        pm.fill(style.qcolor(style.c("editor"), 0.0))
        p = QtGui.QPainter(pm)
        p.setRenderHint(E.Antialiasing, True)
        p.setBrush(QtGui.QBrush(style.qcolor(style.c(col))))
        p.setPen(style.pen(style.c(col), 1))
        p.drawEllipse(2, 2, 8, 8)
        p.end()
        return QtGui.QIcon(pm)

    def _iter_items(self):
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            yield it.value()
            it += 1

    def _expanded_keys(self):
        out = set()
        for it in self._iter_items():
            d = it.data(0, ROLE)
            if not isinstance(d, dict) or not it.isExpanded():
                continue
            if d.get("type") == "dataset":
                out.add(("dataset", d["dataset"]))
            elif d.get("type") == "analysis":
                out.add(("analysis", d["dataset"], d["analysis"]))
        return out

    def _table(self, d):
        return self.ctx.table(d["dataset"], d["analysis"]) if self.ctx else None

    def _populate(self, item, pattern=""):
        """Fill an analysis node with its (matching) signals, grouped by instance path."""
        d = item.data(0, ROLE)
        item.takeChildren()
        t = self._table(d)
        if t is None:
            return 0
        show = dict((k, b.isChecked()) for k, b in self.toggles.items())
        groups = {}
        n_match = 0
        shown = 0
        for name in t.names:
            if C.harmonic_index_column(t, name):     # n0 f0 ... of a harmonic table: table facts, not signals
                continue
            unit = t.units.get(name, "")
            if not show[kind_of(name, unit)]:
                continue
            disp = display_name(name)                   # shown form; `name` (stored) stays the key in the item data
            if not (match(disp, pattern) or match(name, pattern)):
                continue
            n_match += 1
            if shown >= MAX_SHOWN:
                continue
            shown += 1
            path, leaf = split_path(disp)
            parent = item
            if path:
                acc = ""
                for part in path[:-1].split("."):
                    acc += part + "."
                    g = groups.get(acc)
                    if g is None:
                        g = QtWidgets.QTreeWidgetItem([acc])
                        g.setData(0, ROLE, {"type": "group", "path": acc})
                        parent.addChild(g)
                        groups[acc] = g
                    parent = g
            u = C.infer_unit(name, unit)
            si = QtWidgets.QTreeWidgetItem([("%s   [%s]" % (disp, u)) if u else disp])
            si.setData(0, ROLE, {"type": "signal", "dataset": d["dataset"], "analysis": d["analysis"], "name": name})
            si.setToolTip(0, "%s in %s of %s — double-click to plot, drag onto a strip" % (disp, d["analysis"],
                                                                                         d["dataset"]))
            si.setFlags(E.ItemIsEnabled | E.ItemIsSelectable | E.ItemIsDragEnabled)
            parent.addChild(si)
        if n_match > shown:
            more = QtWidgets.QTreeWidgetItem(["… %d more matches; refine the filter" % (n_match - shown)])
            more.setFlags(E.ItemIsEnabled)
            item.addChild(more)
        if pattern:
            for g in groups.values():
                g.setExpanded(True)
        return n_match

    def _expanded(self, item):
        d = item.data(0, ROLE)
        if isinstance(d, dict) and d.get("type") == "analysis":
            if item.childCount() == 1 and item.child(0).text(0) == PLACEHOLDER:
                self._populate(item, self.filter.text().strip())

    def _refilter(self, *_):
        pat = self.filter.text().strip()
        toggled = not all(b.isChecked() for b in self.toggles.values())
        for it in list(self._iter_items()):
            d = it.data(0, ROLE)
            if not isinstance(d, dict) or d.get("type") != "analysis":
                continue
            if pat or toggled:
                n = self._populate(it, pat)
                it.setHidden(n == 0 and bool(pat))
                it.setExpanded(bool(pat) and n > 0)
            else:
                it.setHidden(False)
                was = it.isExpanded()
                it.takeChildren()
                it.addChild(QtWidgets.QTreeWidgetItem([PLACEHOLDER]))
                if was:
                    self._populate(it)

    def expand_analysis(self, dataset, analysis):
        for it in self._iter_items():
            d = it.data(0, ROLE)
            if isinstance(d, dict) and d.get("type") == "analysis" and d["dataset"] == dataset and \
                    d["analysis"] == analysis:
                it.setExpanded(True)
                return it
        return None

    def find_signal_item(self, dataset, analysis, name):
        a = self.expand_analysis(dataset, analysis)
        if a is None:
            return None
        for it in self._iter_items():
            d = it.data(0, ROLE)
            if isinstance(d, dict) and d.get("type") == "signal" and d["dataset"] == dataset and \
                    d["analysis"] == analysis and d["name"] == name:
                return it
        return None

    # ------------------------------------------------------------------ actions
    def selected_payload(self):
        out = []
        for it in self.tree.selectedItems():
            d = it.data(0, ROLE)
            if isinstance(d, dict) and d.get("type") == "signal":
                out.append({"dataset": d["dataset"], "analysis": d["analysis"], "name": d["name"]})
        return out

    def _double(self, item, col):
        d = item.data(0, ROLE)
        if not isinstance(d, dict):
            return
        if d.get("type") == "signal":
            payload = self.selected_payload()
            if not any(p["name"] == d["name"] and p["dataset"] == d["dataset"] for p in payload):
                payload = [{"dataset": d["dataset"], "analysis": d["analysis"], "name": d["name"]}]
            self.host.plot_signals(payload, "default")
        elif d.get("type") == "file":
            self.host.open_text(d["path"])
        elif d.get("type") == "scalar" and d.get("swept"):
            self.host.histogram_scalar(d["dataset"], d["name"])

    def _menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        d = item.data(0, ROLE)
        if not isinstance(d, dict):
            return
        menu = QtWidgets.QMenu(self)
        payload = self.selected_payload()
        if d.get("type") == "signal" and not any(p["name"] == d["name"] and p["dataset"] == d["dataset"]
                                                 for p in payload):
            payload = [{"dataset": d["dataset"], "analysis": d["analysis"], "name": d["name"]}]
        self.host.browser_menu(menu, payload, d)
        if not menu.isEmpty():
            style.exec_(menu, self.tree.viewport().mapToGlobal(pos))

    def table_is_complex(self, dataset, analysis, name):
        t = self.ctx.table(dataset, analysis) if self.ctx else None
        if t is None:
            return analysis_base(analysis) in COMPLEX_KINDS
        try:
            w = t.wave(name, 0)
            return w.is_complex
        except Exception:
            return analysis_base(analysis) in COMPLEX_KINDS or analysis_base(analysis) in STEM_KINDS
