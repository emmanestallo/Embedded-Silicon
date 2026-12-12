"""
tracetable.py -- the trace table (rows grouped by strip: values at the mouse, at cursors A and B, their
difference and slope, and statistics over the visible x window) and the Measurements list.

Statistics reuse wavemath through compute.window_stats: Min/Max/Pk-Pk of y in the window x0 … x1 with
interpolated end points, and for real time-domain traces Mean = (1/Δx)∫y dx and RMS = sqrt((1/Δx)∫y² dx)
(x-weighted, exact on linear segments).
"""
import numpy as np
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from . import compute as C
from . import style
from .model import MAX_FAMILY_TRACES
from .plotarea import eng
from .style import E

COLS = ["", "Name", "Run", "@hover", "A", "B", "Δ(B−A)", "slope Δy/Δx", "Min", "Max", "Pk-Pk", "Mean", "RMS"]
C_EYE, C_NAME, C_RUN, C_HOVER, C_A, C_B, C_D, C_SLOPE, C_MIN, C_MAX, C_PP, C_MEAN, C_RMS = range(len(COLS))


def _slope_unit(yu, xu):
    if not yu and not xu:
        return ""
    if yu == xu:
        return ""
    if (yu, xu) == ("A", "V"):
        return "S"
    if (yu, xu) == ("V", "A"):
        return "Ω"
    return "%s/%s" % (yu or "1", xu or "1")


def _exec(menu, pos):
    return style.exec_(menu, pos)


class TraceTable(QtWidgets.QWidget):
    """host: session, selected, select_trace(id), toggle_visible(id), rename_trace(id, text), trace_menu(menu, id)."""

    def __init__(self, host, parent=None):
        super(TraceTable, self).__init__(parent)
        self.host = host
        self.gview = None
        self._sig = None
        self._rows = []                   # (item, trace, curve index or None)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        head = QtWidgets.QHBoxLayout()
        self.window_label = QtWidgets.QLabel(" ")
        self.window_label.setObjectName("cursorHeader")
        head.addWidget(self.window_label, 1)
        copy = QtWidgets.QToolButton()
        copy.setText("Copy table")
        copy.setToolTip("Copy the table as tab-separated text")
        copy.clicked.connect(self.copy_tsv)
        head.addWidget(copy)
        lay.addLayout(head)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("traceTable")
        self.tree.setColumnCount(len(COLS))
        self.tree.setHeaderLabels(COLS)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(E.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemDoubleClicked.connect(self._double)
        self.tree.itemChanged.connect(self._changed)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(E.Interactive)
        hdr.resizeSection(C_EYE, 28)
        hdr.resizeSection(C_NAME, 190)
        hdr.resizeSection(C_RUN, 80)
        for c in range(C_HOVER, len(COLS)):
            hdr.resizeSection(c, 104)
        lay.addWidget(self.tree, 1)
        self._editing = False

    # ------------------------------------------------------------------ structure
    def set_graph(self, gview):
        self.gview = gview
        self._sig = None
        self.refresh()

    def _structure(self):
        g = self.gview.graph if self.gview else None
        if g is None:
            return None
        out = [g.id, self.host.selected]
        for k, s in enumerate(self.gview.strips):
            out.append(("strip", k, g.active == k))
            for t in s.model.traces:
                out.append((t.id, t.label, t.visible, tuple(t.slots), t.color, t.dash, t.mode,
                            len(s.curves.get(t.id, [])), id(s.curves.get(t.id))))
        return tuple(out)

    def refresh(self):
        """Rebuild rows if the graph's traces changed, then update the values."""
        sig = self._structure()
        if sig != self._sig:
            self._sig = sig
            self._rebuild()
        self.update_values()

    def _rebuild(self):
        self._editing = True
        self.tree.clear()
        self._rows = []
        gv = self.gview
        if gv is None or not gv.strips:
            self._editing = False
            return
        multi = len(self.host.session.run_slots) > 1
        bold = style.font(12, bold=True)
        for k, s in enumerate(gv.strips):
            units = []
            for t in s.model.traces:
                cs = s.curves.get(t.id) or []
                if cs and cs[0].unit not in units:
                    units.append(cs[0].unit)
            g = QtWidgets.QTreeWidgetItem(["", "Strip %d  %s%s" % (k + 1, ", ".join(u for u in units if u),
                                                                    "  · active" if gv.graph.active == k else "")])
            g.setFirstColumnSpanned(False)
            g.setFont(C_NAME, bold)
            g.setData(0, E.UserRole, {"strip": k})
            self.tree.addTopLevelItem(g)
            for t in s.model.traces:
                curves = s.curves.get(t.id) or []
                res = self.host.result(gv.graph, t)
                idxs = [None] if (len(curves) > MAX_FAMILY_TRACES or len(curves) <= 1) else list(range(len(curves)))
                pens = gv._trace_pens(t, max(1, len(curves)))
                for ci in idxs:
                    name = t.label
                    if ci is not None:
                        name += curves[ci].mlabel or (" #%d" % ci)
                    elif len(curves) > MAX_FAMILY_TRACES:
                        name += "  (%d members)" % len(curves)
                    if not res.ok:
                        name += "  (%s)" % ("pending" if res.status == "pending" else "missing")
                    it = QtWidgets.QTreeWidgetItem(["", name, t.dataset if (multi or t.dataset) else ""])
                    it.setFlags(E.ItemIsEnabled | E.ItemIsSelectable | E.ItemIsUserCheckable | E.ItemIsEditable)
                    it.setCheckState(C_EYE, E.Checked if t.visible else E.Unchecked)
                    it.setToolTip(C_EYE, "Show or hide the trace")
                    it.setData(0, E.UserRole, {"trace": t.id, "curve": ci})
                    pen = pens[ci or 0] if pens else None
                    if pen is not None:
                        it.setIcon(C_NAME, self._swatch(pen))
                    if not res.ok:
                        it.setForeground(C_NAME, QtGui.QBrush(style.qcolor(style.c("dimFG"))))
                        it.setToolTip(C_NAME, res.message)
                    if self.host.selected == t.id:
                        for c in range(len(COLS)):
                            it.setBackground(c, QtGui.QBrush(style.qcolor(style.c("listSelection"))))
                    self.tree.addTopLevelItem(it)
                    self._rows.append((it, t, ci))
        self._editing = False

    @staticmethod
    def _swatch(pen):
        pm = QtGui.QPixmap(22, 10)
        pm.fill(style.qcolor(style.c("editor"), 0.0))
        p = QtGui.QPainter(pm)
        pp = QtGui.QPen(pen)
        pp.setWidthF(2.0)
        p.setPen(pp)
        p.drawLine(1, 5, 21, 5)
        p.end()
        return QtGui.QIcon(pm)

    # ------------------------------------------------------------------ values
    def values_for(self, t, curve, x_hover, xa, xb, window, time_domain, logx):
        """Dict of the row values of one curve (data units); used by the table and the tests."""
        out = {}
        out["hover"] = C.value_at(curve, x_hover, logx) if x_hover is not None else None
        out["A"] = C.value_at(curve, xa, logx) if xa is not None else None
        out["B"] = C.value_at(curve, xb, logx) if xb is not None else None
        if out["A"] is not None and out["B"] is not None:
            out["d"] = out["B"] - out["A"]
            out["slope"] = out["d"] / (xb - xa) if xb != xa else None
        else:
            out["d"] = out["slope"] = None
        st = C.window_stats(curve, window[0], window[1], time_domain) if window else None
        out.update(st or {"min": None, "max": None, "pp": None, "mean": None, "rms": None})
        return out

    def update_values(self):
        gv = self.gview
        if gv is None or not gv.strips:
            self.window_label.setText(" ")
            return
        s = self.host.session
        xk = gv.graph.xkey
        xa, xb = s.cursor(xk, "A"), s.cursor(xk, "B")
        window = gv.view_x()
        xu = gv._xunit()
        time_domain = gv.xkind() == "time" and gv.graph.kind in ("sweep", "eye")
        self.tree.setColumnHidden(C_MEAN, not time_domain)
        self.tree.setColumnHidden(C_RMS, not time_domain)
        self.tree.setColumnHidden(C_RUN, len(s.run_slots) <= 1)
        parts = []
        if xa is not None:
            parts.append("A %s" % eng(xa, xu, 5))
        if xb is not None:
            parts.append("B %s" % eng(xb, xu, 5))
        if xa is not None and xb is not None:
            parts.append("Δx %s" % eng(xb - xa, xu, 5))
            if time_domain and xb != xa:
                parts.append("1/Δx %s" % eng(1.0 / abs(xb - xa), "Hz", 5))
        if window:
            parts.append("window %s … %s" % (eng(window[0], xu, 4), eng(window[1], xu, 4)))
        self.window_label.setText("   ".join(parts))
        self._editing = True
        try:
            for it, t, ci in self._rows:
                sw = None
                for st in gv.strips:
                    if t.id in st.curves:
                        sw = st
                        break
                curves = sw.curves.get(t.id) if sw else None
                if not curves:
                    for c in range(C_HOVER, len(COLS)):
                        it.setText(c, "")
                    continue
                if ci is None and len(curves) > MAX_FAMILY_TRACES:
                    hl = getattr(gv, "highlighted", None)
                    k = hl[1] if hl and hl[0] == t.id and hl[1] < len(curves) else None
                    vals = self._bundle_values(curves, k, gv.hover_x, xa, xb, window, gv.graph.logx)
                    curve = curves[0]
                else:
                    curve = curves[ci or 0]
                    vals = self.values_for(t, curve, gv.hover_x, xa, xb, window,
                                           time_domain and not curve.is_complex, gv.graph.logx)
                u = curve.unit
                su = _slope_unit(u, curve.xunit)
                for col, key, unit in ((C_HOVER, "hover", u), (C_A, "A", u), (C_B, "B", u), (C_D, "d", u),
                                       (C_SLOPE, "slope", su), (C_MIN, "min", u), (C_MAX, "max", u),
                                       (C_PP, "pp", u), (C_MEAN, "mean", u), (C_RMS, "rms", u)):
                    v = vals.get(key)
                    it.setText(col, "" if v is None else eng(v, unit, 5))
        finally:
            self._editing = False

    @staticmethod
    def _bundle_values(curves, k, xh, xa, xb, window, logx):
        out = {"hover": None, "A": None, "B": None, "d": None, "slope": None, "mean": None, "rms": None}
        if k is not None:
            c = curves[k]
            out["hover"] = C.value_at(c, xh, logx) if xh is not None else None
            out["A"] = C.value_at(c, xa, logx) if xa is not None else None
            out["B"] = C.value_at(c, xb, logx) if xb is not None else None
            if out["A"] is not None and out["B"] is not None:
                out["d"] = out["B"] - out["A"]
        mins, maxs = [], []
        if window:
            for c in curves:
                st = C.window_stats(c, window[0], window[1], False)
                if st and st["min"] is not None:
                    mins.append(st["min"])
                    maxs.append(st["max"])
        out["min"] = min(mins) if mins else None
        out["max"] = max(maxs) if maxs else None
        out["pp"] = (out["max"] - out["min"]) if mins else None
        return out

    # ------------------------------------------------------------------ interaction
    def _row(self, item):
        d = item.data(0, E.UserRole) if item is not None else None
        return d if isinstance(d, dict) else {}

    def _clicked(self, item, col):
        d = self._row(item)
        if "strip" in d and self.gview is not None:
            self.gview.set_active_strip(d["strip"])
            self._sig = None
            self.refresh()
        elif "trace" in d:
            self.host.select_trace(d["trace"])

    def _double(self, item, col):
        d = self._row(item)
        if "trace" in d and col == C_NAME:
            t = self.host.session.locate(d["trace"])[2]
            if t is not None:
                self._editing = True
                item.setText(C_NAME, t.label)
                self._editing = False
                self.tree.editItem(item, C_NAME)

    def _changed(self, item, col):
        if self._editing:
            return
        d = self._row(item)
        if "trace" not in d:
            return
        if col == C_EYE:
            t = self.host.session.locate(d["trace"])[2]
            want = item.checkState(C_EYE) == E.Checked
            if t is not None and t.visible != want:
                self.host.toggle_visible(d["trace"])
        elif col == C_NAME:
            self.host.rename_trace(d["trace"], item.text(C_NAME).strip())

    def _menu(self, pos):
        item = self.tree.itemAt(pos)
        d = self._row(item)
        if "trace" not in d:
            return
        self.host.select_trace(d["trace"])
        menu = QtWidgets.QMenu(self)
        self.host.trace_menu(menu, d["trace"])
        _exec(menu, self.tree.viewport().mapToGlobal(pos))

    def tsv(self):
        cols = [c for c in range(1, len(COLS)) if not self.tree.isColumnHidden(c)]
        lines = ["\t".join(COLS[c] for c in cols)]
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            lines.append("\t".join(it.text(c) for c in cols))
        return "\n".join(lines)

    def copy_tsv(self):
        QtWidgets.QApplication.clipboard().setText(self.tsv())
        self.host.status("Trace table copied (tab-separated).")


# ============================================================================ measurements
class MeasurementList(QtWidgets.QWidget):
    """Rows `expression | run | member | value`; swept results have one child row per member.

    host: measurement_rows() -> [(index, measurement dict, [MeasureRow])], delete_measurement(index),
    clear_measurements(), edit_expression(text), plot_vs_sweep(index), histogram_of(index), status(text).
    """

    def __init__(self, host, parent=None):
        super(MeasurementList, self).__init__(parent)
        self.host = host
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        head = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel("Measurements")
        head.addWidget(self.title, 1)
        clear = QtWidgets.QToolButton()
        clear.setText("Clear all")
        clear.clicked.connect(lambda: self.host.clear_measurements())
        head.addWidget(clear)
        lay.addLayout(head)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Expression", "Run", "Member", "Value"])
        self.tree.setContextMenuPolicy(E.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemClicked.connect(self._clicked)
        hdr = self.tree.header()
        hdr.setStretchLastSection(True)
        hdr.resizeSection(0, 210)
        hdr.resizeSection(1, 80)
        hdr.resizeSection(2, 80)
        lay.addWidget(self.tree, 1)
        self.hint = QtWidgets.QLabel("Type a scalar expression such as bw(v(out)) in the calculator and press Enter")
        self.hint.setObjectName("emptyHint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

    def set_rows(self, data, highlight=None):
        self.tree.clear()
        self.hint.setVisible(not data)
        for idx, m, rows in data:
            by_run = []
            for r in rows:
                if not by_run or by_run[-1][0] != r.run:
                    by_run.append((r.run, []))
                by_run[-1][1].append(r)
            label = m.get("label") or m["expr"]
            for run, rr in by_run:
                top = QtWidgets.QTreeWidgetItem([label, run, "", ""])
                top.setData(0, E.UserRole, {"index": idx, "run": run})
                tip = m.get("tooltip") or ("%s on %s" % (m["expr"], m.get("analysis", "")))
                top.setToolTip(0, tip)
                unit = m.get("unit")
                if len(rr) == 1 and rr[0].member is None:
                    self._fill(top, rr[0], unit)
                else:
                    vals = [r.value for r in rr if r.ok]
                    ru = unit if unit is not None else next((r.unit for r in rr if r.ok), "")
                    if vals:
                        top.setText(2, "%d members" % len(rr))
                        top.setText(3, "%s … %s" % (eng(min(vals), ru, 5), eng(max(vals), ru, 5)))
                    else:
                        top.setText(3, "—")
                    for r in rr:
                        ch = QtWidgets.QTreeWidgetItem(["", "", (r.mlabel or "").replace(" @ ", "").strip()
                                                        or str(r.member), ""])
                        ch.setData(0, E.UserRole, {"index": idx, "run": run, "member": r.member})
                        self._fill(ch, r, unit)
                        top.addChild(ch)
                self.tree.addTopLevelItem(top)
                if highlight == idx:
                    self.tree.setCurrentItem(top)
                    self.tree.scrollToItem(top)

    @staticmethod
    def _fill(item, r, unit=None):
        if r.ok:
            item.setText(3, eng(r.value, unit if unit is not None else r.unit, 6))
            item.setToolTip(3, repr(r.value))
            item.setData(3, E.UserRole, r.value)
        else:
            item.setText(3, "—")
            item.setToolTip(3, r.error)
            item.setForeground(3, QtGui.QBrush(style.qcolor(style.c("error"))))

    def _clicked(self, item, col):
        if col == 3:
            v = item.data(3, E.UserRole)
            if v is not None:
                QtWidgets.QApplication.clipboard().setText(repr(float(v)))
                self.host.status("Copied %r" % float(v))

    def _menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        d = item.data(0, E.UserRole) or {}
        idx = d.get("index")
        if idx is None:
            return
        menu = QtWidgets.QMenu(self)
        menu.addAction("Plot vs Sweep", lambda: self.host.plot_vs_sweep(idx))
        menu.addAction("Histogram", lambda: self.host.histogram_of(idx))
        menu.addSeparator()
        menu.addAction("Copy Value(s)", lambda: self._copy_values(item))
        menu.addAction("Copy Expression", lambda: QtWidgets.QApplication.clipboard().setText(
            self.host.session.measurements[idx]["expr"]))
        menu.addAction("Edit in Calculator", lambda: self.host.edit_expression(
            self.host.session.measurements[idx]["expr"]))
        menu.addSeparator()
        menu.addAction("Delete", lambda: self.host.delete_measurement(idx))
        menu.addAction("Delete All", lambda: self.host.clear_measurements())
        _exec(menu, self.tree.viewport().mapToGlobal(pos))

    def _copy_values(self, item):
        vals = []
        if item.childCount():
            for k in range(item.childCount()):
                v = item.child(k).data(3, E.UserRole)
                vals.append("" if v is None else repr(float(v)))
        else:
            v = item.data(3, E.UserRole)
            vals.append("" if v is None else repr(float(v)))
        QtWidgets.QApplication.clipboard().setText("\t".join(vals))
