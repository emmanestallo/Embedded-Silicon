"""
special.py -- graphs that are not plain strips: spectrum (harmonic markers and readout), eye diagram,
Smith chart, polar plot, histogram, the Measures tab and the text-file viewer.

Spectrum and eye graphs are GraphViews (strips, cursors and the trace table work as usual) with extra
items; Smith, polar and histogram graphs are views of their own on one aspect-locked or bar plot.
"""
import csv
import io
import math
import os
import re

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from ...units import parse_eng
from ...results.dataset import WaveError
from . import compute as C
from . import style
from .loading import read_text_preview
from .plotarea import GraphView, EngAxis, eng, drop_item
from .style import E


def _exec(menu, pos):
    return style.exec_(menu, pos)


def _overlay_label(parent):
    lab = QtWidgets.QLabel(parent)
    lab.setObjectName("readout")
    lab.setAttribute(E.WA_TransparentForMouseEvents, True)
    lab.hide()
    return lab


def _place(lab, parent, top, right=True, left_x=8):
    """Size a readout label after style polish and pin it to the top right (or left) of its parent."""
    if lab.isHidden():
        return
    lab.ensurePolished()
    lab.resize(lab.sizeHint())
    x = max(0, parent.width() - lab.width() - 16) if right else left_x
    lab.move(x, top)
    lab.raise_()


# ============================================================================ spectrum
class SpectrumGraphView(GraphView):
    """Spectrum of one time-domain trace: harmonic markers H2 … and a readout of THD, SNR, SINAD, ENOB, SFDR."""

    def __init__(self, host, graph, parent=None):
        self._marks = []
        super(SpectrumGraphView, self).__init__(host, graph, parent)
        self.readout = _overlay_label(self)
        if self.strips:
            self.render_extras(self.strips[0])

    def render_extras(self, sw):
        if sw.index != 0:
            return
        for it in self._marks:
            drop_item(sw.pi, it)
        self._marks = []
        info = None
        for t in sw.model.traces:
            info = self.host.spectrum_info(self.graph, t)
            if info is not None:
                break
        if not hasattr(self, "readout"):
            return
        if info is None:
            self.readout.hide()
            return
        scale = self.graph.params.get("scale", "dBV")
        amp = info["amp"]

        def level(a):
            if scale == "linear":
                return a
            if scale == "dBc":
                return 20 * math.log10(max(a, 1e-300) / amp) if amp > 0 else None
            return 20 * math.log10(max(a, 1e-300))

        pts = [(info["f0"], level(amp), "f0")] + [(f, level(a), "H%d" % h) for h, f, a in info["harmonics"]]
        floor = level(float(np.median(np.abs(info["spec"].y))) * 3.16)     # labels only 10 dB above the floor
        xs, ys = [], []
        for f, y, lab in pts:
            vxv, vyv = self.vx(f), self.vy(sw.model, y)
            if vxv is None or vyv is None:
                continue
            xs.append(vxv)
            ys.append(vyv)
            if floor is not None and y is not None and y < floor and lab != "f0":
                continue
            ti = pg.TextItem(lab, anchor=(0.5, 1.2), color=style.qcolor(style.c("plotFG")))
            ti.setFont(style.font(10))
            ti.setPos(vxv, vyv)
            sw.pi.addItem(ti, ignoreBounds=True)
            self._marks.append(ti)
        sc = pg.ScatterPlotItem(xs, ys, symbol="t", size=9, pen=style.pen(style.c("plotBG"), 1),
                                brush=pg.mkBrush(style.c("warning")))
        sc.setZValue(70)
        sw.pi.addItem(sc, ignoreBounds=True)
        self._marks.append(sc)
        u = info["unit"]
        lines = [
            "f0     %s" % eng(info["f0"], "Hz", 6),
            "A(f0)  %s (peak)" % eng(info["amp"], u, 5),
            "THD    %.2f dBc  (%.4g %%)" % (info["thd_db"], info["thd_pct"]),
            "SNR    %.2f dB" % info["snr"],
            "SINAD  %.2f dB" % info["sinad"],
            "ENOB   %.2f bit" % info["enob"],
            "SFDR   %.2f dBc" % info["sfdr"],
            "%s window, N = %d, fs = %s" % (info["window"], info["n"], eng(info["fs"], "Hz", 4)),
        ]
        self.readout.setText("\n".join(lines))
        self.readout.show()
        self._place_readout()

    def _place_readout(self):
        if hasattr(self, "readout"):
            _place(self.readout, self, self.header.height() + 40)

    def showEvent(self, ev):
        super(SpectrumGraphView, self).showEvent(ev)
        self._place_readout()

    def resizeEvent(self, ev):
        super(SpectrumGraphView, self).resizeEvent(ev)
        self._place_readout()


# ============================================================================ eye diagram
EYE_DEFINITION = ("Eye width: UI minus the spread of the threshold crossings folded into one UI. "
                  "Eye height: lowest sample above the threshold minus highest sample below it, at the eye "
                  "centre (half a UI after the crossing centre) ± 5 % UI.")


class EyeGraphView(GraphView):
    """Folded segments of one trace (one curve item) with the threshold line and an eye-opening readout."""

    def __init__(self, host, graph, parent=None):
        self._thr = None
        super(EyeGraphView, self).__init__(host, graph, parent)
        self.readout = _overlay_label(self)
        self.readout.setToolTip(EYE_DEFINITION)
        if self.strips:
            self.render_extras(self.strips[0])

    def render_extras(self, sw):
        if sw.index != 0 or not hasattr(self, "readout"):
            return
        info = None
        for t in sw.model.traces:
            info = self.host.eye_info(self.graph, t)
            if info is not None:
                break
        if self._thr is not None:
            sw.pi.removeItem(self._thr)
            self._thr = None
        if info is None:
            self.readout.hide()
            return
        m = info["metrics"]
        self._thr = pg.InfiniteLine(angle=0, pos=m["threshold"], movable=False,
                                    pen=style.pen(style.c("dimFG"), 1, "dotted"))
        sw.pi.addItem(self._thr, ignoreBounds=True)
        u = info["unit"]
        self.readout.setText("\n".join([
            "UI         %s" % eng(info["period"], "s", 5),
            "segments   %d" % info["segments"],
            "threshold  %s" % eng(m["threshold"], u, 4),
            "eye height %s" % eng(m["height"], u, 4),
            "eye width  %s" % eng(m["width"], "s", 4),
            "jitter pp  %s" % eng(m["jitter_pp"], "s", 4),
        ]))
        self.readout.show()
        _place(self.readout, self, self.header.height() + 40)

    def resizeEvent(self, ev):
        super(EyeGraphView, self).resizeEvent(ev)
        if hasattr(self, "readout"):
            _place(self.readout, self, self.header.height() + 40)

    def showEvent(self, ev):
        super(EyeGraphView, self).showEvent(ev)
        if hasattr(self, "readout"):
            _place(self.readout, self, self.header.height() + 40)


# ============================================================================ Smith chart and polar plot
GRID_Z = -50.0          # Smith/polar grid lines and labels: below the curves, markers and labels (z >= 0)


class _RfView(QtWidgets.QWidget):
    """Common part of the Smith and polar views: one aspect-locked plot, traces of complex signals vs frequency,
    markers at cursors A/B (frequency), hover readout of the nearest sample."""

    polar = False

    def __init__(self, host, graph, parent=None):
        super(_RfView, self).__init__(parent)
        self.host = host
        self.graph = graph
        self.items = []
        self.grid_items = []
        self.curves = {}
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(6, 3, 6, 3)
        self.header = QtWidgets.QLabel(" ")
        self.header.setObjectName("cursorHeader")
        bar.addWidget(self.header, 1)
        if not self.polar:
            bar.addWidget(QtWidgets.QLabel("z0"))
            self.z0_edit = QtWidgets.QLineEdit()
            self.z0_edit.setFixedWidth(70)
            self.z0_edit.setToolTip("Reference impedance for Z = z0·(1 + Γ)/(1 − Γ) (from the file when it has one)")
            self.z0_edit.editingFinished.connect(self._z0_changed)
            bar.addWidget(self.z0_edit)
        lay.addLayout(bar)
        self.pw = pg.PlotWidget()
        self.pi = self.pw.getPlotItem()
        self.pi.hideButtons()
        self.pi.setMenuEnabled(False)
        self.pi.setAspectLocked(True)
        self.pi.hideAxis("left")
        self.pi.hideAxis("bottom")
        lay.addWidget(self.pw, 1)
        self.readout = _overlay_label(self.pw)
        self.legend = QtWidgets.QLabel(self.pw)
        self.legend.setObjectName("readout")
        self.legend.setWordWrap(False)
        self.legend.setAttribute(E.WA_TransparentForMouseEvents, True)
        self.hover_dot = pg.ScatterPlotItem(size=10)
        self.hover_dot.setZValue(100)
        self.pi.addItem(self.hover_dot)
        self.pw.scene().sigMouseMoved.connect(self._moved)
        self.pw.scene().sigMouseClicked.connect(self._clicked)
        self.noise_info = None              # (level_db, F_i, centre, radius) of the drawn noise circles
        self.noise_problem = None           # why the noise circles cannot be drawn (stored forms), or None
        self.mouse_x = None
        style.subscribe(self.restyle)
        self.render()

    # data
    def z0(self):
        z = self.graph.params.get("z0")
        if z:
            return float(z)
        for t in self.traces():
            ds = self.host.ctx.get(t.dataset)
            if ds is not None and ds.scalars.get("z0"):
                try:
                    return float(ds.scalars["z0"])
                except (TypeError, ValueError):
                    pass
        return 50.0

    def _z0_changed(self):
        try:
            v = parse_eng(self.z0_edit.text())
            if v > 0:
                self.graph.params["z0"] = v
                self.host.view_changed(self)
        except ValueError:
            self.host.status("z0: not a number")
        self.render()

    def traces(self):
        return [t for s in self.graph.strips for t in s.traces]

    def restyle(self):
        self.render()

    def grid(self, rmax):
        return C.smith_grid()[:2] + (1.0,)

    def render(self):
        for it in self.items + self.grid_items:
            self.pi.removeItem(it)
        self.items, self.grid_items, self.curves = [], [], {}
        col = style.c()
        self.pw.setBackground(col["plotBG"])
        rmax = 0.0
        hidden = set(self.host.session.hidden_runs)
        for t in self.traces():
            res = self.host.result(self.graph, t)
            if not res.ok or not t.visible or t.dataset in hidden:
                continue
            cs = [c for c in res.curves if c.wave.is_complex]
            self.curves[t.id] = cs
            for c in cs:
                a = np.abs(c.wave.y)
                if np.any(np.isfinite(a)):
                    rmax = max(rmax, float(np.nanmax(a)))
        lines, labels, R = self.grid(rmax)
        gp = style.pen(col["plotGrid"], 1)
        for x, y in lines:
            it = pg.PlotDataItem(x, y, pen=gp, connect="finite")
            it.setZValue(GRID_Z)
            self.pi.addItem(it)
            self.grid_items.append(it)
        for txt, x, y in labels:
            ti = pg.TextItem(txt, anchor=(0.5, 0.5), color=style.qcolor(col["dimFG"]))
            ti.setFont(style.font(10))
            ti.setPos(x, y)
            ti.setZValue(GRID_Z)
            self.pi.addItem(ti)
            self.grid_items.append(ti)
        if not self.polar:
            self.z0_edit.setText("%g" % self.z0())
        for t in self.traces():
            for k, c in enumerate(self.curves.get(t.id, [])):
                slot = t.slots[k] if k < len(t.slots) else (t.slots[0] if t.slots else 0)
                pen = style.trace_pen(t, slot, highlight=self.host.selected == t.id)
                g = c.wave.y
                it = pg.PlotDataItem(g.real, g.imag, pen=pen, connect="finite", antialias=True)
                self.pi.addItem(it)
                self.items.append(it)
                n = g.size
                if n:
                    step = max(1, n // 10)
                    mk = pg.ScatterPlotItem(g.real[::step], g.imag[::step], size=5, pen=None,
                                            brush=pg.mkBrush(pen.color()))
                    self.pi.addItem(mk)
                    self.items.append(mk)
        self._cursor_markers()
        if not self.polar:
            self._noise_circles()
        self._legend()
        pad = 1.12 * R
        self.pi.setRange(xRange=(-pad, pad), yRange=(-pad, pad), padding=0)
        self._update_header()

    def noise_data(self):
        """(fmin, rn = Rn/z0, gopt, f, member label) of graph.params['noise'] at its frequency and member, or None
        (then self.noise_problem says why when the stored forms do not give the values). Values from
        compute.noise_params: either stored form of the .LIN outputs, interpolated linearly in frequency within
        the member (real and imaginary parts of Γopt)."""
        self.noise_problem = None
        nz = self.graph.params.get("noise")
        if not nz:
            return None
        tab = self.host.ctx.table(nz.get("dataset"), nz.get("analysis"))
        if tab is None:
            return None
        names = C.lna_names(tab)
        if any(r not in names for r in ("nfmin", "rn", "gamma_opt")):
            return None
        m = int(nz.get("member", 0))
        if not 0 <= m < tab.n_members():
            return None
        try:
            fmin, rn_ohm, gopt, f = C.noise_params(tab, m, float(nz.get("freq", 0.0)))
        except WaveError as e:
            self.noise_problem = str(e)
            return None
        return fmin, rn_ohm / self.z0(), gopt, f, tab.member_label(m)

    def _noise_circles(self):
        self.noise_info = None
        d = self.noise_data()
        if d is None:
            return
        fmin, rn, gopt, f, mlabel = d
        col = style.c()
        levels = self.graph.params["noise"].get("levels") or [0.25, 0.5, 1.0, 2.0]
        circles = C.noise_circles(fmin, rn, gopt, levels)
        self.noise_info = [(lv, fi, c, r) for lv, fi, c, r, _ in circles]
        pen = style.pen(col["accent"], 1.2, "dashed")
        for lv, fi, c, r, pts in circles:
            it = pg.PlotDataItem(pts.real, pts.imag, pen=pen, connect="finite")
            self.pi.addItem(it)
            self.items.append(it)
            top = c + 1j * r
            ti = pg.TextItem("+%g dB" % lv, anchor=(0.5, 1.0), color=style.qcolor(col["accent"]))
            ti.setFont(style.font(10))
            ti.setPos(top.real, top.imag)
            self.pi.addItem(ti)
            self.items.append(ti)
        sc = pg.ScatterPlotItem([gopt.real], [gopt.imag], size=10, symbol="x", pen=style.pen(col["accent"], 2))
        sc.setZValue(95)
        self.pi.addItem(sc)
        self.items.append(sc)
        ti = pg.TextItem("Γopt  NFmin %.3f dB  %s%s" % (10 * math.log10(fmin), eng(f, "Hz", 4),
                                                        (" " + mlabel) if mlabel else ""),
                         anchor=(-0.05, -0.2), color=style.qcolor(col["accent"]))
        ti.setFont(style.font(10))
        ti.setPos(gopt.real, gopt.imag)
        self.pi.addItem(ti)
        self.items.append(ti)

    def _clicked(self, ev):
        if self.polar or ev.button() != E.RightButton:
            return
        nz = self.graph.params.get("noise") or {}
        menu = QtWidgets.QMenu(self)
        menu.addAction("Noise Circles…", lambda: self.host.noise_circles_dialog(nz.get("dataset"), nz.get("analysis")))
        if self.graph.params.get("noise"):
            menu.addAction("Remove Noise Circles", self._remove_noise)
        sp = ev.screenPos()
        _exec(menu, QtCore.QPoint(int(sp.x()), int(sp.y())))

    def _remove_noise(self):
        self.graph.params.pop("noise", None)
        self.render()
        self.host.view_changed(self)

    def _legend(self):
        rows = []
        for t in self.traces():
            for k, c in enumerate(self.curves.get(t.id, [])):
                slot = t.slots[k] if k < len(t.slots) else (t.slots[0] if t.slots else 0)
                col = t.color or style.trace_color(slot)
                rows.append("<span style='color:%s'>&#9644;</span> %s%s · %s" % (col, t.label, c.mlabel, t.dataset))
            res = self.host.result(self.graph, t)
            if not res.ok:
                rows.append("<span style='color:%s'>%s (%s)</span>" % (style.c("dimFG"), t.label, res.status))
        self.legend.setText("<br>".join(rows))
        self.legend.setVisible(bool(rows))
        self._place_legend()

    def _place_legend(self):
        if self.legend.isHidden():
            return
        self.legend.ensurePolished()
        self.legend.resize(self.legend.sizeHint())
        self.legend.move(max(0, self.pw.width() - self.legend.width() - 12), 8)

    def resizeEvent(self, ev):
        super(_RfView, self).resizeEvent(ev)
        self._place_legend()

    def showEvent(self, ev):
        super(_RfView, self).showEvent(ev)
        self._place_legend()

    def _cursor_markers(self):
        col = style.c()
        for which in ("A", "B"):
            f = self.host.session.cursor(self.graph.xkey, which)
            if f is None:
                continue
            xs, ys = [], []
            for cs in self.curves.values():
                for c in cs:
                    w = c.wave
                    if w.x.size and w.x[0] <= f <= w.x[-1]:
                        g = np.interp(f, w.x, w.y.real) + 1j * np.interp(f, w.x, w.y.imag)
                        xs.append(g.real)
                        ys.append(g.imag)
            if xs:
                colr = col["cursorA"] if which == "A" else col["cursorB"]
                sc = pg.ScatterPlotItem(xs, ys, size=11, symbol="o", pen=style.pen(colr, 2),
                                        brush=pg.mkBrush(style.qcolor(col["plotBG"])))
                sc.setZValue(90)
                self.pi.addItem(sc)
                self.items.append(sc)
                for x, y in zip(xs, ys):
                    ti = pg.TextItem(which, anchor=(-0.4, 1.1), color=style.qcolor(colr))
                    ti.setPos(x, y)
                    self.pi.addItem(ti)
                    self.items.append(ti)

    def _update_header(self):
        parts = []
        for which in ("A", "B"):
            f = self.host.session.cursor(self.graph.xkey, which)
            if f is not None:
                parts.append("%s %s" % (which, eng(f, "Hz", 6)))
        if getattr(self, "noise_problem", None):
            parts.append("Noise circles not drawn: %s" % self.noise_problem)
        self.header.setText("   ".join(parts) or "Hover a curve for its readout; cursors A/B of the frequency "
                                                  "graphs show as markers")

    def readout_at(self, trace_id, k, i):
        """Readout dict of sample i of curve k of a trace: f, gamma, mag, ang (deg), z, series (kind, value)."""
        c = self.curves[trace_id][k]
        f = float(c.wave.x[i])
        g = complex(c.wave.y[i])
        freq_x = (c.wave.xunit or "Hz") == "Hz"
        out = {"f": f, "gamma": g, "mag": abs(g), "ang": math.degrees(math.atan2(g.imag, g.real)),
               "xname": "f" if freq_x else (c.wave.xname or "x"), "xunit": "Hz" if freq_x else c.wave.xunit}
        if not self.polar:
            z = complex(C.gamma_to_z(g, self.z0()))
            out["z"] = z
            out["series"] = C.series_equiv(z, f) if freq_x else (None, None)
        return out

    def _moved(self, pos):
        if not self.pi.vb.sceneBoundingRect().contains(pos):
            return
        p = self.pi.vb.mapSceneToView(pos)
        px, py = self.pi.vb.viewPixelSize()
        best = None
        for tid, cs in self.curves.items():
            for k, c in enumerate(cs):
                g = c.wave.y
                if g.size == 0:
                    continue
                d = ((g.real - p.x()) / px) ** 2 + ((g.imag - p.y()) / py) ** 2
                i = int(np.nanargmin(d))
                if best is None or d[i] < best[0]:
                    best = (d[i], tid, k, i)
        if best is None or best[0] > 30 ** 2:
            self.hover_dot.setData([], [])
            self.readout.hide()
            return
        _, tid, k, i = best
        r = self.readout_at(tid, k, i)
        self.mouse_x = r["f"]
        self.hover_dot.setData([r["gamma"].real], [r["gamma"].imag], pen=style.pen(style.c("plotBG"), 1.5),
                               brush=pg.mkBrush(style.c("plotFG")))
        t = self.host.session.locate(tid)[2]
        lines = ["%s" % (t.label if t else tid), "%-6s %s" % (r["xname"], eng(r["f"], r["xunit"], 6))]
        if self.polar:
            lines += ["|H|    %s  (%.2f dB)" % (eng(r["mag"], "", 5), 20 * math.log10(max(r["mag"], 1e-300))),
                      "∠H     %.2f°" % r["ang"]]
        else:
            z = r["z"]
            kind, val = r["series"]
            lines += ["|Γ|    %.5f" % r["mag"], "∠Γ     %.2f°" % r["ang"],
                      "Z      %s %s j%s" % (eng(z.real, "Ω", 5), "+" if z.imag >= 0 else "−", eng(abs(z.imag), "Ω", 5)),
                      ("series %s = %s" % (kind, eng(val, "H" if kind == "L" else "F", 5))) if kind else "series —",
                      "z0     %s" % eng(self.z0(), "Ω", 4)]
        self.readout.setText("\n".join(lines))
        self.readout.show()
        _place(self.readout, self.pw, 8, right=False)
        self.host.hover_changed(self, r["f"])

    # interface shared with GraphView (window calls these on the current view)
    def update_cursors(self):
        self.render()

    def fit(self, push=True):
        self.render()

    def visible_curves(self):
        return [(t, c) for t in self.traces() for c in self.curves.get(t.id, [])]

    def grab_image(self, scale=2.0):
        size = self.size()
        img = QtGui.QImage(int(size.width() * scale), int(size.height() * scale), E.ARGB32)
        img.setDevicePixelRatio(scale)
        img.fill(style.qcolor(style.c("plotBG")))
        p = QtGui.QPainter(img)
        self.render_widget(p)
        p.end()
        return img

    def render_widget(self, painter):
        QtWidgets.QWidget.render(self, painter)


class SmithView(_RfView):
    polar = False


class PolarView(_RfView):
    polar = True

    def grid(self, rmax):
        return C.polar_grid(rmax or 1.0)


# ============================================================================ histogram
class HistogramView(QtWidgets.QWidget):
    """Histogram of a list of values (Monte Carlo measure or a measurement over members/runs): Freedman–Diaconis
    bins (manual override), normal curve from mean and σ, spec-limit lines, cursor readout of count and
    cumulative %, or the values against the sample index."""

    def __init__(self, host, graph, parent=None):
        super(HistogramView, self).__init__(parent)
        self.host = host
        self.graph = graph
        self.items = []
        self.values = np.zeros(0)
        self.edges = np.array([0.0, 1.0])
        self.counts = np.zeros(1, dtype=int)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(6, 3, 6, 3)
        self.header = QtWidgets.QLabel(" ")
        self.header.setObjectName("cursorHeader")
        self.header.setSizePolicy(E.Ignored, E.Fixed)
        bar.addWidget(self.header, 1)
        bar.addWidget(QtWidgets.QLabel("bins"))
        self.bins = QtWidgets.QSpinBox()
        self.bins.setRange(0, 500)
        self.bins.setSpecialValueText("auto")
        self.bins.setToolTip("0 = auto (Freedman–Diaconis: h = 2·IQR·n^(−1/3))")
        self.bins.setValue(int(graph.params.get("bins") or 0))
        self.bins.valueChanged.connect(self._bins_changed)
        bar.addWidget(self.bins)
        self.scatter = QtWidgets.QCheckBox("vs sample index")
        self.scatter.setChecked(bool(graph.params.get("scatter")))
        self.scatter.toggled.connect(self._scatter_changed)
        bar.addWidget(self.scatter)
        lay.addLayout(bar)
        self.stats_line = QtWidgets.QLabel(" ")
        self.stats_line.setObjectName("cursorHeader")
        self.stats_line.setSizePolicy(E.Ignored, E.Fixed)
        lay.addWidget(self.stats_line)
        self.ax_b = EngAxis("bottom")
        self.ax_l = EngAxis("left")
        self.pw = pg.PlotWidget(axisItems={"bottom": self.ax_b, "left": self.ax_l})
        self.pi = self.pw.getPlotItem()
        self.pi.hideButtons()
        self.pi.setMenuEnabled(False)
        lay.addWidget(self.pw, 1)
        self.stats_label = QtWidgets.QLabel()          # text kept for copy/tests; shown in stats_line
        self.cursor = pg.InfiniteLine(angle=90, movable=False)
        self.cursor.setVisible(False)
        self.pi.addItem(self.cursor, ignoreBounds=True)
        self.readout = pg.TextItem(anchor=(0, 1))
        self.readout.setZValue(100)
        self.pi.addItem(self.readout, ignoreBounds=True)
        self.pw.scene().sigMouseMoved.connect(self._moved)
        style.subscribe(self.restyle)
        self.render()

    def _bins_changed(self, v):
        self.graph.params["bins"] = int(v) or None
        self.render()
        self.host.view_changed(self)

    def _scatter_changed(self, on):
        self.graph.params["scatter"] = bool(on)
        self.render()
        self.host.view_changed(self)

    def restyle(self):
        self.render()

    def render(self):
        for it in self.items:
            self.pi.removeItem(it)
        self.items = []
        col = style.c()
        self.pw.setBackground(col["plotBG"])
        for ax in (self.ax_b, self.ax_l):
            ax.setPen(style.pen(col["plotGrid"], 1))
            ax.setTextPen(style.pen(col["plotFG"], 1))
            ax.label.setDefaultTextColor(style.qcolor(col["plotFG"]))
        self.cursor.setPen(style.pen(col["dimFG"], 1))
        self.readout.fill = QtGui.QBrush(style.qcolor(col["widgetBG"], 0.94))
        self.readout.border = style.pen(col["widgetBorder"], 1)
        self.readout.setColor(style.qcolor(col["fg"]))
        data = self.host.histogram_values(self.graph)
        if data is None:
            self.header.setText("No values (the measure is not loaded)")
            self.stats_line.setText(" ")
            return
        values, label, unit, lo, hi = data
        v = np.asarray(values, dtype=float).reshape(-1)
        self.values, self.unit, self.lo, self.hi = v, unit, lo, hi
        fin = v[np.isfinite(v)]
        st = C.summary(v)
        y = C.yield_of(v, lo, hi)
        self.header.setText("%s   n = %d%s" % (label, st["n"], ("   failed %d" % st["failed"]) if st["failed"] else ""))
        colr = style.trace_color(0)
        vmax = float(np.max(np.abs(fin))) if fin.size else 1.0
        xt, xf = C.axis_title([unit], vmax, label)
        self.ax_b.set_factor(xf)
        if self.scatter.isChecked():
            idx = np.arange(1, v.size + 1)
            ok = np.isfinite(v)
            sc = pg.ScatterPlotItem(idx[ok], v[ok], size=5, pen=None, brush=pg.mkBrush(colr))
            self.pi.addItem(sc)
            self.items.append(sc)
            self.ax_l.set_factor(xf)
            self.pi.setLabel("left", xt)
            self.ax_b.set_factor(1.0)
            self.pi.setLabel("bottom", "sample index")
            for lim in (lo, hi):
                if lim is not None:
                    ln = pg.InfiniteLine(angle=0, pos=lim, pen=style.pen(col["error"], 1.5, "dashed"))
                    self.pi.addItem(ln)
                    self.items.append(ln)
            self.pi.enableAutoRange()
        else:
            self.edges, self.counts = C.histogram(v, self.graph.params.get("bins"))
            w = float(self.edges[1] - self.edges[0])
            centres = 0.5 * (self.edges[:-1] + self.edges[1:])
            bg = pg.BarGraphItem(x=centres, height=self.counts, width=w * 0.92, brush=style.qcolor(colr, 0.65),
                                 pen=style.pen(colr, 1))
            self.pi.addItem(bg)
            self.items.append(bg)
            if st["std"]:
                xs = np.linspace(self.edges[0] - w, self.edges[-1] + w, 300)
                nc = pg.PlotDataItem(xs, C.normal_counts(st["mean"], st["std"], st["n"], w, xs),
                                     pen=style.pen(col["plotFG"], 1.5))
                self.items.append(nc)
                self.pi.addItem(nc)
            for lim, name in ((lo, "spec min"), (hi, "spec max")):
                if lim is not None:
                    ln = pg.InfiniteLine(angle=90, pos=lim, pen=style.pen(col["error"], 1.5, "dashed"),
                                         label=name, labelOpts={"position": 0.92, "color": style.qcolor(col["error"])})
                    self.pi.addItem(ln)
                    self.items.append(ln)
            self.pi.setLabel("bottom", xt)
            self.ax_l.set_factor(1.0)
            self.pi.setLabel("left", "count")
            lo_x = min([self.edges[0]] + [x for x in (lo, hi) if x is not None])
            hi_x = max([self.edges[-1]] + [x for x in (lo, hi) if x is not None])
            pad = 0.05 * (hi_x - lo_x or 1.0)
            self.pi.setRange(xRange=(lo_x - pad, hi_x + pad), yRange=(0, max(1, int(self.counts.max())) * 1.12),
                             padding=0)
        lines = ["n       %d" % st["n"], "mean    %s" % eng(st["mean"], unit, 5), "σ       %s" % eng(st["std"], unit, 5),
                 "min     %s" % eng(st["min"], unit, 5), "max     %s" % eng(st["max"], unit, 5),
                 "median  %s" % eng(st["median"], unit, 5)]
        if y is not None:
            lines.append("yield   %.2f %%  [%s … %s]" % (100 * y, eng(lo, unit, 4) if lo is not None else "−∞",
                                                         eng(hi, unit, 4) if hi is not None else "+∞"))
        self.stats_label.setText("\n".join(lines))
        self.stats_line.setText("   ".join(" ".join(l.split()) for l in lines))

    def readout_at(self, x):
        """(count of the bin holding x, cumulative % of the finite values <= x)."""
        fin = self.values[np.isfinite(self.values)]
        if fin.size == 0:
            return 0, 0.0
        k = int(np.searchsorted(self.edges, x, side="right")) - 1
        cnt = int(self.counts[k]) if 0 <= k < self.counts.size else 0
        return cnt, 100.0 * np.count_nonzero(fin <= x) / fin.size

    def _moved(self, pos):
        if self.scatter.isChecked() or not self.pi.vb.sceneBoundingRect().contains(pos):
            self.cursor.setVisible(False)
            self.readout.setVisible(False)
            return
        p = self.pi.vb.mapSceneToView(pos)
        cnt, cum = self.readout_at(p.x())
        self.cursor.setPos(p.x())
        self.cursor.setVisible(True)
        self.readout.setHtml("<div style='font-size:11px'>%s<br>count %d<br>cumulative %.1f %%</div>"
                             % (eng(p.x(), self.unit, 5), cnt, cum))
        self.readout.setPos(p.x(), p.y())
        self.readout.setVisible(True)

    def update_cursors(self):
        pass

    def fit(self, push=True):
        self.render()

    def visible_curves(self):
        return []

    def grab_image(self, scale=2.0):
        size = self.size()
        img = QtGui.QImage(int(size.width() * scale), int(size.height() * scale), E.ARGB32)
        img.setDevicePixelRatio(scale)
        img.fill(style.qcolor(style.c("plotBG")))
        p = QtGui.QPainter(img)
        QtWidgets.QWidget.render(self, p)
        p.end()
        return img


# ============================================================================ Measures tab
class MeasuresView(QtWidgets.QWidget):
    """Table of the measure-file results of all runs with spec colouring, and the Monte Carlo statistics."""

    def __init__(self, host, parent=None):
        super(MeasuresView, self).__init__(parent)
        self.host = host
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        bar = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel("Measure results of all runs")
        bar.addWidget(self.title, 1)
        exp = QtWidgets.QPushButton("Export CSV…")
        exp.setProperty("secondary", True)
        exp.clicked.connect(self._export)
        bar.addWidget(exp)
        lay.addLayout(bar)
        self.table = QtWidgets.QTableWidget()
        self.table.setEditTriggers(E.NoEditTriggers)
        self.table.setSelectionBehavior(E.SelectRows)
        self.table.setContextMenuPolicy(E.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 2)
        self.mc_title = QtWidgets.QLabel("Measures with one value per row (Monte Carlo samples or sweep points) — "
                                         "double-click a row for its histogram")
        lay.addWidget(self.mc_title)
        self.mc = QtWidgets.QTableWidget()
        self.mc.setEditTriggers(E.NoEditTriggers)
        self.mc.setSelectionBehavior(E.SelectRows)
        self.mc.verticalHeader().setVisible(False)
        self.mc.setContextMenuPolicy(E.CustomContextMenu)
        self.mc.customContextMenuRequested.connect(self._mc_menu)
        self.mc.cellDoubleClicked.connect(self._mc_double)
        lay.addWidget(self.mc, 1)
        self.hint = QtWidgets.QLabel("No .MEASURE results in the loaded runs")
        self.hint.setObjectName("emptyHint")
        lay.addWidget(self.hint)
        self.runs, self.rows, self.mc_rows = [], [], []
        style.subscribe(self.restyle)

    def restyle(self):
        self.refresh()

    def refresh(self):
        runs, rows, mc = C.measure_matrix(self.host.ctx, self.host.session.specs)
        self.runs, self.rows, self.mc_rows = runs, rows, mc
        ok_bg, bad_bg, _ = style.status_colors()
        heads = ["Measure"] + runs + ["Min", "Max", "Spec min", "Spec max", "Status"]
        self.table.clear()
        self.table.setColumnCount(len(heads))
        self.table.setHorizontalHeaderLabels(heads)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            unit = r["unit"]
            self.table.setItem(i, 0, QtWidgets.QTableWidgetItem(r["name"] + ((" [%s]" % unit) if unit else "")))
            any_fail, any_pass = False, False
            for j, v in enumerate(r["values"]):
                if v == "absent":
                    txt = ""
                elif v == "mc":
                    txt = "Monte Carlo ↓"
                elif v is None:
                    txt = "failed"
                else:
                    txt = eng(v, unit, 5)
                st = r["status"][j]
                if st is True:
                    txt += "  ✓"
                    any_pass = True
                elif st is False:
                    txt += "  ✗"
                    any_fail = True
                it = QtWidgets.QTableWidgetItem(txt)
                if isinstance(v, float):
                    it.setToolTip(repr(v))
                if st is True:
                    it.setBackground(QtGui.QBrush(ok_bg))
                elif st is False:
                    it.setBackground(QtGui.QBrush(bad_bg))
                self.table.setItem(i, 1 + j, it)
            base = 1 + len(runs)
            self.table.setItem(i, base, QtWidgets.QTableWidgetItem(eng(r["min"], unit, 5) if r["min"] is not None else ""))
            self.table.setItem(i, base + 1, QtWidgets.QTableWidgetItem(eng(r["max"], unit, 5)
                                                                       if r["max"] is not None else ""))
            self.table.setItem(i, base + 2, QtWidgets.QTableWidgetItem(eng(r["lo"], unit, 4) if r["lo"] is not None else ""))
            self.table.setItem(i, base + 3, QtWidgets.QTableWidgetItem(eng(r["hi"], unit, 4) if r["hi"] is not None else ""))
            status = "fail ✗" if any_fail else ("pass ✓" if any_pass else "")
            sit = QtWidgets.QTableWidgetItem(status)
            if any_fail:
                sit.setBackground(QtGui.QBrush(bad_bg))
            elif any_pass:
                sit.setBackground(QtGui.QBrush(ok_bg))
            self.table.setItem(i, base + 4, sit)
        self.table.resizeColumnsToContents()
        mh = ["Measure", "Run", "n", "failed", "mean", "σ", "min", "max", "median", "yield", "spec"]
        self.mc.clear()
        self.mc.setColumnCount(len(mh))
        self.mc.setHorizontalHeaderLabels(mh)
        self.mc.setRowCount(len(mc))
        for i, m in enumerate(mc):
            s, u = m["summary"], m["unit"]
            y = m["yield"]
            vals = [m["name"], m["run"], str(s["n"]), str(s["failed"]), eng(s["mean"], u, 5), eng(s["std"], u, 4),
                    eng(s["min"], u, 5), eng(s["max"], u, 5), eng(s["median"], u, 5),
                    ("%.2f %%" % (100 * y)) if y is not None else "",
                    ("%s … %s" % (eng(m["lo"], u, 4) if m["lo"] is not None else "−∞",
                                  eng(m["hi"], u, 4) if m["hi"] is not None else "+∞"))
                    if (m["lo"] is not None or m["hi"] is not None) else ""]
            for j, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                if j == 9 and y is not None:
                    it.setBackground(QtGui.QBrush(ok_bg if y >= 1.0 else bad_bg))
                    it.setText(v + ("  ✓" if y >= 1.0 else "  ✗"))
                self.mc.setItem(i, j, it)
        self.mc.resizeColumnsToContents()
        self.mc.setVisible(bool(mc))
        self.mc_title.setVisible(bool(mc))
        self.table.setVisible(bool(rows))
        self.hint.setVisible(not rows and not mc)

    def _mc_double(self, row, col):
        if 0 <= row < len(self.mc_rows):
            m = self.mc_rows[row]
            self.host.histogram_scalar(m["run"], m["name"])

    def _mc_menu(self, pos):
        row = self.mc.rowAt(pos.y())
        if not 0 <= row < len(self.mc_rows):
            return
        m = self.mc_rows[row]
        menu = QtWidgets.QMenu(self)
        menu.addAction("Histogram", lambda: self.host.histogram_scalar(m["run"], m["name"]))
        menu.addAction("Values vs Sample Index", lambda: self.host.histogram_scalar(m["run"], m["name"], scatter=True))
        menu.addAction("Export CSV…", self._export)
        _exec(menu, self.mc.viewport().mapToGlobal(pos))

    def _menu(self, pos):
        menu = QtWidgets.QMenu(self)
        menu.addAction("Copy Table", lambda: QtWidgets.QApplication.clipboard().setText(self.csv_text("\t")))
        menu.addAction("Export CSV…", self._export)
        _exec(menu, self.table.viewport().mapToGlobal(pos))

    def csv_text(self, sep=","):
        buf = io.StringIO()
        wr = csv.writer(buf, delimiter=sep, lineterminator="\n")
        wr.writerow(["measure", "unit"] + self.runs + ["min", "max", "spec_min", "spec_max", "status"])
        for r in self.rows:
            vals = ["" if v in ("absent", "mc") else ("failed" if v is None else repr(v)) for v in r["values"]]
            st = "fail" if False in r["status"] else ("pass" if True in r["status"] else "")
            f = lambda x: "" if x is None else repr(float(x))
            wr.writerow([r["name"], r["unit"]] + vals + [f(r["min"]), f(r["max"]), f(r["lo"]), f(r["hi"]), st])
        if self.mc_rows:
            wr.writerow([])
            wr.writerow(["measure", "run", "n", "failed", "mean", "std", "min", "max", "median", "yield", "spec_min",
                         "spec_max"])
            for m in self.mc_rows:
                s = m["summary"]
                f = lambda x: "" if x is None else repr(float(x))
                wr.writerow([m["name"], m["run"], s["n"], s["failed"], f(s["mean"]), f(s["std"]), f(s["min"]),
                             f(s["max"]), f(s["median"]), f(m["yield"]), f(m["lo"]), f(m["hi"])])
        return buf.getvalue()

    def _export(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export measures", "measures.csv", "CSV (*.csv)")
        if not path:
            return
        tmp = path + ".tmp_export"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(self.csv_text())
        os.replace(tmp, path)
        self.host.status("Measures written to %s" % path)


# ============================================================================ text files
class _LineNumbers(QtWidgets.QWidget):
    def __init__(self, editor):
        super(_LineNumbers, self).__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QtCore.QSize(self.editor.number_width(), 0)

    def paintEvent(self, ev):
        self.editor.paint_numbers(ev)


class _Editor(QtWidgets.QPlainTextEdit):
    def __init__(self):
        super(_Editor, self).__init__()
        self.setReadOnly(True)
        self.setLineWrapMode(E.NoWrap)
        self.setFont(style.font(12, mono=True))
        self.numbers = _LineNumbers(self)
        self.blockCountChanged.connect(lambda *_: self.setViewportMargins(self.number_width(), 0, 0, 0))
        self.updateRequest.connect(self._update_numbers)
        self.setViewportMargins(self.number_width(), 0, 0, 0)

    def number_width(self):
        digits = len(str(max(1, self.blockCount())))
        fm = self.fontMetrics()
        try:
            w = fm.horizontalAdvance("9")
        except AttributeError:
            w = fm.width("9")
        return 10 + w * digits

    def _update_numbers(self, rect, dy):
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())

    def resizeEvent(self, ev):
        super(_Editor, self).resizeEvent(ev)
        cr = self.contentsRect()
        self.numbers.setGeometry(QtCore.QRect(cr.left(), cr.top(), self.number_width(), cr.height()))

    def paint_numbers(self, ev):
        p = QtGui.QPainter(self.numbers)
        p.fillRect(ev.rect(), style.qcolor(style.c("sidebar")))
        p.setPen(style.qcolor(style.c("gutterFG")))
        block = self.firstVisibleBlock()
        num = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        h = self.fontMetrics().height()
        while block.isValid() and top <= ev.rect().bottom():
            if block.isVisible():
                p.drawText(0, top, self.numbers.width() - 4, h, int(E.AlignRight), str(num + 1))
            block = block.next()
            top += int(self.blockBoundingRect(block).height()) if block.isValid() else h
            num += 1
        p.end()


class TextView(QtWidgets.QWidget):
    """Read-only text tab: line numbers, find (Ctrl+F), and for listings next error / next warning."""

    ERR = re.compile(r"\*\*\s*error\s*\*\*", re.IGNORECASE)
    WARN = re.compile(r"\*\*\s*warning\s*\*\*", re.IGNORECASE)

    def __init__(self, host, path, parent=None):
        super(TextView, self).__init__(parent)
        self.host = host
        self.path = path
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(6, 3, 6, 3)
        self.notice = QtWidgets.QLabel("")
        self.notice.setObjectName("busy")
        bar.addWidget(QtWidgets.QLabel(os.path.basename(path)))
        bar.addWidget(self.notice, 1)
        self.find = QtWidgets.QLineEdit()
        self.find.setPlaceholderText("Find (Ctrl+F)")
        self.find.setFixedWidth(220)
        self.find.returnPressed.connect(lambda: self.find_next(self.find.text()))
        bar.addWidget(self.find)
        prev = QtWidgets.QToolButton()
        prev.setText("▲")
        prev.setToolTip("Previous match")
        prev.clicked.connect(lambda: self.find_next(self.find.text(), backward=True))
        bar.addWidget(prev)
        nxt = QtWidgets.QToolButton()
        nxt.setText("▼")
        nxt.setToolTip("Next match")
        nxt.clicked.connect(lambda: self.find_next(self.find.text()))
        bar.addWidget(nxt)
        self.is_lis = path.lower().endswith(".lis")
        if self.is_lis:
            for txt, rx in (("Next error", self.ERR), ("Next warning", self.WARN)):
                b = QtWidgets.QToolButton()
                b.setText(txt)
                b.clicked.connect(lambda _=False, rx=rx: self.next_marker(rx))
                bar.addWidget(b)
        lay.addLayout(bar)
        self.edit = _Editor()
        lay.addWidget(self.edit, 1)
        style.shortcut("Ctrl+F", self, lambda: (self.find.setFocus(), self.find.selectAll()),
                       E.WidgetWithChildrenShortcut)
        self.load()

    def load(self):
        try:
            text, notice = read_text_preview(self.path)
        except OSError as e:
            text, notice = "", "cannot read: %s" % e
        self.edit.setPlainText(text)
        self.notice.setText(notice)

    def find_next(self, text, backward=False):
        if not text:
            return False
        ok = self.edit.find(text, E.FindBackward) if backward else self.edit.find(text)
        if not ok:
            cur = self.edit.textCursor()
            cur.movePosition(E.MoveEnd if backward else E.MoveStart)
            self.edit.setTextCursor(cur)
            ok = self.edit.find(text, E.FindBackward) if backward else self.edit.find(text)
        if not ok:
            self.host.status("'%s' not found" % text)
        return ok

    def next_marker(self, rx):
        """Move to the next line matching rx (wrapping); returns its 0-based line number or -1."""
        doc = self.edit.document()
        start = self.edit.textCursor().blockNumber() + 1
        n = doc.blockCount()
        for k in range(n):
            ln = (start + k) % n
            if rx.search(doc.findBlockByNumber(ln).text()):
                cur = QtGui.QTextCursor(doc.findBlockByNumber(ln))
                cur.select(E.LineUnderCursor)
                self.edit.setTextCursor(cur)
                self.edit.centerCursor()
                return ln
        self.host.status("no more matches")
        return -1
