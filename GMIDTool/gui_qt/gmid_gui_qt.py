#!/usr/bin/env python3
"""
gmid_gui_qt.py -- gm/Id explorer with a VS Code style dark theme (Qt + pyqtgraph).

  python3 gui_qt/gmid_gui_qt.py                      # every .npz in ./luts
  python3 gui_qt/gmid_gui_qt.py luts/nch_TT_27C.npz  # or LUT files / folders

Same inputs and plots as gmid_gui.py: sliders or text boxes set L, gm/Id, ID and VDS;
ro, A0 vs VDS, input noise vs f, fT, Cgg and FOM vs VGS follow live. Lookups use the
same rules as gmid_plot.py (see fastlut.py), vectorized so a drag redraws every frame.

Text boxes take SPICE-style notation: 20u 1.5m 440mV 100n (M = milli, meg = 1e6).
L: a bare number is in um, with a prefix it is in meters (100n = 0.1 um).

The activity bar on the left switches between the device explorer (Ctrl+1) and the
circuit designer (Ctrl+2: current mirrors and OTAs, one bias point per transistor; see
design_view.py and circuits.py).

Keys: Ctrl+O open, Ctrl+W close LUT, Ctrl+B toggle the side bar, Ctrl+Shift+C copy
results. Plots: wheel / drag to zoom and pan, double-click to follow the data again,
right-click to export (PNG, SVG, CSV).
"""
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))                 # gmid_plot.py lives one level up
sys.path.insert(0, str(HERE))

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from gmid_plot import load_lut, _eng
from fastlut import FastLUT

# design_view.py imports this module by name; when it runs as a script, make that name
# point here instead of loading a second copy.
sys.modules.setdefault("gmid_gui_qt", sys.modules[__name__])

Qt = QtCore.Qt
ID_RANGE = (1e-9, 10e-3)
DEFAULTS = {"gmid": 12.0, "id": 10e-6}

# ============================================================ VS Code Dark+ palette
C = {
    "editor": "#1e1e1e", "sidebar": "#252526", "activity": "#333333", "tabs": "#252526",
    "tab_off": "#2d2d2d", "border": "#3c3c3c", "line": "#2b2b2b", "input": "#3c3c3c",
    "fg": "#cccccc", "fg_hi": "#ffffff", "muted": "#858585", "head": "#bbbbbb",
    "accent": "#007acc", "focus": "#007fd4", "button": "#0e639c", "button_hi": "#1177bb",
    "select": "#264f78", "hover": "#2a2d2e", "error": "#f48771", "status_err": "#c72e0f",
    "grid": (255, 255, 255, 22),
}
CURVE = {"ro": "#569cd6", "a0": "#ce9178", "nz": "#c586c0",
         "ft": "#4ec9b0", "cgg": "#dcdcaa", "fom": "#9cdcfe"}

QSS = """
* {{ color: {fg}; outline: 0; }}
QMainWindow, QWidget#editor {{ background: {editor}; }}
QWidget#sidebar, QScrollArea#sidebar, QWidget#sidebarInner {{ background: {sidebar}; }}
QWidget#activity {{ background: {activity}; }}
QLabel#sideTitle {{ color: {head}; font-size: 11px; letter-spacing: 1px; padding: 10px 20px 6px 20px; }}
QPushButton#section {{ background: transparent; border: none; color: {head}; font-weight: bold;
    font-size: 11px; text-align: left; padding: 5px 6px; }}
QPushButton#section:hover {{ background: {hover}; }}
QToolButton#tabClose {{ background: transparent; border: none; color: {muted}; font-size: 14px;
    padding: 0 2px; }}
QToolButton#tabClose:hover {{ color: {fg_hi}; background: rgba(255,255,255,0.1); }}
QLabel#hint {{ color: {muted}; font-size: 11px; }}
QLabel#info {{ color: {muted}; }}
QLabel#paramName {{ color: {fg}; }}
QLabel#err {{ color: {error}; }}
QLabel#cardTitle {{ color: {head}; font-size: 12px; }}
QLabel#cardValue {{ color: {fg_hi}; font-family: "{mono}"; }}
QLabel#cardCursor {{ color: {fg}; font-family: "{mono}"; }}
QLabel#cardValue[error="true"] {{ color: {error}; }}
QLabel#crumbs {{ background: {editor}; color: {muted}; padding: 4px 12px; }}
QFrame#card {{ background: {editor}; border: 1px solid {line}; }}
QLineEdit {{ background: {input}; border: 1px solid {input}; padding: 3px 6px;
    selection-background-color: {select}; font-family: "{mono}"; }}
QLineEdit:focus {{ border: 1px solid {focus}; }}
QLineEdit[error="true"] {{ border: 1px solid {error}; }}
QPushButton {{ background: {button}; color: {fg_hi}; border: none; padding: 5px 12px; }}
QPushButton:hover {{ background: {button_hi}; }}
QPushButton:pressed {{ background: {accent}; }}
QToolButton#activityBtn {{ background: transparent; border: none; border-left: 2px solid transparent;
    color: {muted}; font-size: 20px; padding: 10px 0; }}
QToolButton#activityBtn:checked {{ color: {fg_hi}; border-left: 2px solid {fg_hi}; }}
QToolButton#activityBtn:hover {{ color: {fg_hi}; }}
QToolButton#tabPlus {{ background: transparent; border: none; color: {muted}; font-size: 16px; padding: 0 10px; }}
QToolButton#tabPlus:hover {{ color: {fg_hi}; background: {hover}; }}
QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; background: {input}; border: 1px solid {input}; }}
QCheckBox::indicator:checked {{ background: {accent}; border: 1px solid {accent}; }}
QSlider::groove:horizontal {{ height: 4px; background: {input}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {fg}; width: 14px; height: 14px; margin: -5px 0;
    border-radius: 7px; }}
QSlider::handle:horizontal:hover {{ background: {fg_hi}; }}
QWidget#tabStrip, QTabBar {{ background: {tabs}; }}
QTabBar::tab {{ background: {tab_off}; color: {muted}; padding: 7px 14px; border: none;
    border-right: 1px solid {tabs}; border-top: 1px solid {tab_off}; min-width: 80px; }}
QTabBar::tab:selected {{ background: {editor}; color: {fg_hi}; border-top: 1px solid {accent}; }}
QTabBar::tab:hover:!selected {{ color: {fg}; }}
QTableWidget {{ background: {sidebar}; border: none; gridline-color: {sidebar};
    selection-background-color: {select}; font-family: "{mono}"; }}
QTableWidget::item {{ padding: 1px 4px; }}
QStatusBar {{ background: {accent}; color: {fg_hi}; }}
QStatusBar[error="true"] {{ background: {status_err}; }}
QStatusBar QLabel {{ color: {fg_hi}; padding: 0 8px; }}
QStatusBar::item {{ border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: rgba(121,121,121,0.4); min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: rgba(100,100,100,0.7); }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QToolTip {{ background: {sidebar}; color: {fg}; border: 1px solid {border}; }}
QMenu {{ background: {sidebar}; border: 1px solid {border}; }}
QMenu::item:selected {{ background: {select}; }}
"""


# ============================================================ engineering notation
_PREFIX = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
           "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9, "t": 1e12}
_ENG = re.compile(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)\s*(meg|[fpnuµμmkgt])?\s*([a-zΩω/]*)",
                  re.IGNORECASE)


def parse_eng(text):
    """'20u' -> (2e-05, True), '0.44V' -> (0.44, False). Raises ValueError."""
    m = _ENG.fullmatch(text.strip())
    if not m:
        raise ValueError(f"cannot read '{text.strip()}'")
    num, pre, _ = m.groups()
    v = float(num) * (_PREFIX[pre.lower()] if pre else 1.0)
    if not math.isfinite(v):
        raise ValueError(f"cannot read '{text.strip()}'")
    return v, pre is not None


def parse_value(text):
    return parse_eng(text)[0]


def parse_length_um(text):
    v, prefixed = parse_eng(text)
    return v * 1e6 if prefixed or v < 1e-3 else v


def fmt_length(um):
    return _eng(um * 1e-6) + "m"


def find_luts(args):
    targets = [Path(a) for a in args] or [Path.cwd() / "luts", HERE.parent / "luts"]
    out = {}
    for t in targets:
        files = sorted(t.glob("*.npz")) if t.is_dir() else [t] if t.suffix == ".npz" and t.exists() else []
        for f in files:
            out.setdefault(f.resolve(), None)
    return list(out)


def first_font(names, fallback):
    try:
        fams = set(QtGui.QFontDatabase.families())           # Qt 6
    except TypeError:
        fams = set(QtGui.QFontDatabase().families())         # Qt 5
    return next((n for n in names if n in fams), fallback)


def _flag(w, name, on):
    """Set a bool style property and restyle the widget only when it changes."""
    if bool(w.property(name)) != bool(on):
        w.setProperty(name, bool(on))
        w.style().unpolish(w)
        w.style().polish(w)


def _shortcut(seq, parent, slot):
    cls = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut
    cls(QtGui.QKeySequence(seq), parent, activated=slot)


def _activity_icon(kind):
    """Activity-bar icon drawn with QPainter (no icon font needed): 'curve' or 'mos'."""
    icon = QtGui.QIcon()
    for color, state in ((C["muted"], QtGui.QIcon.State.Off), (C["fg_hi"], QtGui.QIcon.State.On)):
        pm = QtGui.QPixmap(56, 56)
        pm.fill(Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        pen = QtGui.QPen(QtGui.QColor(color), 3.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        P = QtCore.QPointF
        if kind == "curve":
            p.drawPolyline(QtGui.QPolygonF([P(10, 8), P(10, 46), P(48, 46)]))
            path = QtGui.QPainterPath(P(14, 40))
            path.cubicTo(P(24, 38), P(26, 14), P(46, 12))
            p.drawPath(path)
        else:
            p.drawLine(P(26, 12), P(26, 44))                 # channel
            p.drawLine(P(18, 16), P(18, 40))                 # gate plate
            p.drawLine(P(6, 28), P(18, 28))                  # gate lead
            p.drawPolyline(QtGui.QPolygonF([P(26, 18), P(40, 18), P(40, 6)]))
            p.drawPolyline(QtGui.QPolygonF([P(26, 38), P(40, 38), P(40, 50)]))
        p.end()
        icon.addPixmap(pm, QtGui.QIcon.Mode.Normal, state)
        icon.addPixmap(pm, QtGui.QIcon.Mode.Active, state)
    return icon


# ============================================================ widgets
class JumpSlider(QtWidgets.QSlider):
    """Slider that jumps to the click position and then drags, instead of paging."""

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            opt = QtWidgets.QStyleOptionSlider()
            self.initStyleOption(opt)
            handle = self.style().subControlRect(QtWidgets.QStyle.ComplexControl.CC_Slider, opt,
                                                 QtWidgets.QStyle.SubControl.SC_SliderHandle, self)
            pos = ev.pos() if hasattr(ev, "pos") else ev.position().toPoint()
            if not handle.contains(pos):
                span = self.width() - handle.width()
                x = pos.x() - handle.width() // 2
                self.setValue(QtWidgets.QStyle.sliderValueFromPosition(
                    self.minimum(), self.maximum(), x, max(span, 1)))
        super().mousePressEvent(ev)


class Param(QtWidgets.QWidget):
    """Slider + text box for one value. Log sliders work in log10 space."""
    STEPS = 4000
    changed = QtCore.Signal()
    error = QtCore.Signal(str)

    def __init__(self, name, fmt, parse, log=False, clamp=True, quant=None, hint=""):
        super().__init__()
        self.fmt, self.parse, self.log, self.clamp = fmt, parse, log, clamp
        self.quant = quant or (lambda v: v)
        self.snap = None
        self.lo, self.hi, self.value = 0.0, 1.0, 0.0
        self._busy = False

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(3)
        head = QtWidgets.QHBoxLayout()
        self.name = QtWidgets.QLabel(name, objectName="paramName")
        self.edit = QtWidgets.QLineEdit()
        self.edit.setFixedWidth(104)
        self.edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        head.addWidget(self.name)
        head.addStretch(1)
        head.addWidget(self.edit)
        lay.addLayout(head)
        self.slider = JumpSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, self.STEPS)
        self.slider.setSingleStep(self.STEPS // 200)
        self.slider.setPageStep(self.STEPS // 20)
        lay.addWidget(self.slider)
        rng = QtWidgets.QHBoxLayout()
        self.rlo, self.rhi = QtWidgets.QLabel(objectName="hint"), QtWidgets.QLabel(objectName="hint")
        rng.addWidget(self.rlo)
        rng.addStretch(1)
        if hint:
            rng.addWidget(QtWidgets.QLabel(hint, objectName="hint"))
            rng.addStretch(1)
        rng.addWidget(self.rhi)
        lay.addLayout(rng)

        self.slider.valueChanged.connect(self._slid)
        self.edit.editingFinished.connect(self._typed)

    def _s(self, v):
        return math.log10(v) if self.log else v

    def _v(self, s):
        return 10.0 ** s if self.log else s

    def _to_pos(self, v):
        s0, s1 = self._s(self.lo), self._s(self.hi)
        v = min(max(v, self.lo), self.hi)
        return int(round((self._s(v) - s0) / ((s1 - s0) or 1) * self.STEPS))

    def set_name(self, text):
        self.name.setText(text)

    def set_range(self, lo, hi):
        self.lo, self.hi = lo, hi
        self.rlo.setText(self.fmt(lo))
        self.rhi.setText(self.fmt(hi))

    def set(self, v, notify=True):
        if self.clamp:
            v = min(max(v, self.lo), self.hi)
        if self.snap:
            v = self.snap(v)
        self.value = v
        self._busy = True
        self.slider.setValue(self._to_pos(v))
        self._busy = False
        self._show()
        if notify:
            self.changed.emit()

    def _show(self):
        _flag(self.edit, "error", False)
        self.edit.setText(self.fmt(self.value))

    def _slid(self, pos):
        if self._busy:
            return
        s0, s1 = self._s(self.lo), self._s(self.hi)
        v = self.quant(self._v(s0 + (s1 - s0) * pos / self.STEPS))
        if self.snap:
            v = self.snap(v)
        if v == self.value:
            return
        self.value = v
        self._show()
        self.changed.emit()

    def _typed(self):
        text = self.edit.text()
        if text.strip() == self.fmt(self.value):
            return
        try:
            v = self.parse(text)
            if self.log and v <= 0:
                raise ValueError(f"'{text.strip()}' must be positive")
        except ValueError as e:
            _flag(self.edit, "error", True)
            self.error.emit(f"{self.name.text()}: {e}")
            return
        self.set(v)


class Section(QtWidgets.QWidget):
    """Collapsible side-bar section with a VS Code style header."""

    def __init__(self, title):
        super().__init__()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.btn = QtWidgets.QPushButton("▾  " + title.upper(), objectName="section")
        self.btn.setFlat(True)
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                               QtWidgets.QSizePolicy.Policy.Fixed)
        self.btn.clicked.connect(self.toggle)
        self.title = title.upper()
        lay.addWidget(self.btn)
        self.body = QtWidgets.QWidget()
        self.inner = QtWidgets.QVBoxLayout(self.body)
        self.inner.setContentsMargins(20, 2, 16, 12)
        self.inner.setSpacing(4)
        lay.addWidget(self.body)

    def toggle(self):
        show = not self.body.isVisible()
        self.body.setVisible(show)
        self.btn.setText(("▾  " if show else "▸  ") + self.title)


class EngAxis(pg.AxisItem):
    """Tick labels in engineering notation, for linear and log axes."""

    def __init__(self, orientation, unit="", **kw):
        super().__init__(orientation, **kw)
        self.unit = unit
        self._span = 1.0
        self.enableAutoSIPrefix(False)

    def tickValues(self, minVal, maxVal, size):
        self._span = maxVal - minVal
        return super().tickValues(minVal, maxVal, size)

    def tickStrings(self, values, scale, spacing):
        if self.logMode:
            out = []
            for v in values:
                mant = round(10 ** (v - math.floor(v + 1e-9)), 6)
                major = abs(mant - 1) < 1e-6
                show = major or (self._span < 1.2 and mant in (2, 5)) or self._span < 0.5
                out.append(_eng(10.0 ** v) + self.unit if show else "")
            return out
        return [_eng(v) + self.unit if abs(v) > 1e-9 * spacing else "0" for v in values]


class PlotCard(QtWidgets.QFrame):
    """One plot: cursor readout on top, the plot, then title + operating-point value."""

    def __init__(self, key, title, yname, xunit, yunit, logx=False, logy=False, ylabel=None):
        super().__init__(objectName="card")
        self.key, self.title, self.yname, self.logx, self.logy = key, title, yname, logx, logy
        self.xunit, self.yunit = xunit, yunit
        self.follow = True
        self.target = None
        self.xspan = None

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 6, 4)
        lay.setSpacing(2)
        # Changing labels must not feed their text width back into the grid layout, or
        # every value change would re-balance the columns and resize all plots.
        ign, fix = QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        self.cursor = QtWidgets.QLabel(" ", objectName="cardCursor")   # " " keeps its height
        self.cursor.setSizePolicy(ign, fix)
        self.cursor.setAlignment(right)
        lay.addWidget(self.cursor)

        axes = {"bottom": EngAxis("bottom", xunit), "left": EngAxis("left", yunit)}
        self.pw = pg.PlotWidget(axisItems=axes, background=C["editor"])
        lay.addWidget(self.pw, 1)
        foot = QtWidgets.QHBoxLayout()
        foot.addWidget(QtWidgets.QLabel(title, objectName="cardTitle"))  # static: fixed width ok
        self.val = QtWidgets.QLabel(objectName="cardValue")
        self.val.setSizePolicy(ign, fix)
        self.val.setAlignment(right)
        foot.addWidget(self.val, 1)
        lay.addLayout(foot)
        self.pi = self.pw.getPlotItem()
        self.pi.hideButtons()
        self.pi.setLogMode(x=logx, y=logy)
        self.pi.showGrid(x=True, y=True, alpha=0.12)
        for side in ("left", "bottom"):
            ax = self.pi.getAxis(side)
            ax.setPen(pg.mkPen(C["border"]))
            ax.setTextPen(pg.mkPen(C["muted"]))
        self.pi.getAxis("left").setWidth(80 if key == "fom" else 62)   # "400GHz/V" needs room
        if ylabel:
            self.pi.setLabel("left", ylabel, color=C["muted"])
        self.vb = self.pi.getViewBox()
        self.vb.disableAutoRange()

        color = CURVE[key]
        self.curve = self.pi.plot([], [], pen=pg.mkPen(color, width=2), connect="finite",
                                  antialias=True)
        if key == "nz":
            self.curve.setSymbol("o")
            self.curve.setSymbolSize(5)
            self.curve.setSymbolBrush(color)
            self.curve.setSymbolPen(None)
        self.vline = pg.InfiniteLine(angle=90, pen=pg.mkPen(C["muted"], width=1,
                                                            style=Qt.PenStyle.DashLine))
        self.vline.setVisible(False)
        self.pi.addItem(self.vline, ignoreBounds=True)
        self.dot = self.pi.plot([], [], pen=None, symbol="o", symbolSize=9,
                                symbolPen=pg.mkPen(C["editor"], width=1.5),
                                symbolBrush=pg.mkBrush(C["fg_hi"]))
        self.note = pg.TextItem("", color=C["muted"], anchor=(0.5, 0.5))
        self.note.setParentItem(self.vb)
        self.vb.sigResized.connect(self._place_note)

        self.vb.sigRangeChangedManually.connect(self._manual)
        self.pw.scene().sigMouseClicked.connect(self._clicked)
        self.pw.scene().sigMouseMoved.connect(self._moved)
        self._x = self._y = np.array([])

    # ---- view control
    def _manual(self, *_):
        self.follow = False

    def _clicked(self, ev):
        if ev.double():
            self.follow = True
            self.reset_x()
            if self.target is not None:
                self.vb.setYRange(*self.target, padding=0)

    def reset_x(self):
        if self.xspan is not None:
            x0, x1 = self.xspan
            if self.logx:
                x0, x1 = math.log10(x0), math.log10(x1)
            self.vb.setXRange(x0, x1, padding=0.02)

    def set_xspan(self, x0, x1):
        self.xspan = (x0, x1)
        self.follow = True
        self.reset_x()

    def _place_note(self):
        r = self.vb.boundingRect()
        self.note.setPos(r.center())

    def _moved(self, pos):
        """Cursor readout: the curve point nearest the mouse, shown above the plot."""
        if not self.vb.sceneBoundingRect().contains(pos) or self._x.size == 0:
            self.cursor.setText(" ")
            return
        p = self.vb.mapSceneToView(pos)
        x = 10 ** p.x() if self.logx else p.x()
        i = int(np.argmin(np.abs(np.log10(self._x / x) if self.logx else self._x - x)))
        y = self._y[i]
        self.cursor.setText(f"{self.xname} = {_eng(self._x[i])}{self.xunit}   "
                            f"{self.yname} = {_eng(y)}{self.yunit}" if np.isfinite(y) else " ")

    def leaveEvent(self, ev):
        self.cursor.setText(" ")
        super().leaveEvent(ev)

    # ---- data
    def plot(self, x, y, xm=np.nan, ym=np.nan, label="", zero=False, err=None):
        x, y = np.asarray(x, float), np.asarray(y, float)
        if self.logy:
            y = np.where(y > 0, y, np.nan)
        ok = np.isfinite(y)
        self._x, self._y = x, y
        if ok.any():
            self.curve.setData(x, y)
        else:
            self.curve.setData([], [])           # all-NaN data upsets the symbol bounds
        if ok.any():
            y0, y1 = float(y[ok].min()), float(y[ok].max())
            if self.logy:
                l0, l1 = math.log10(y0), math.log10(y1)
                pad = max(0.06 * (l1 - l0), 0.05)
                self.target = (l0 - pad, l1 + pad)
            else:
                if zero and y0 >= 0:
                    y0 = 0.0
                pad = 0.06 * (y1 - y0) or 0.05 * abs(y1) or 1.0
                self.target = (y0 - (0 if y0 == 0 else pad), y1 + pad)
            self.note.setText("")
        else:
            self.note.setText(err or "no data in this range")
        if err:
            self.vline.setVisible(False)
        mark = np.isfinite(xm) and np.isfinite(ym) and (ym > 0 or not self.logy)
        self.dot.setData([xm] if mark else [], [ym] if mark else [])
        self.vline.setVisible(bool(np.isfinite(xm)) and not err)
        if np.isfinite(xm):
            self.vline.setValue(xm)
        self.val.setText("not reachable" if err else label)
        _flag(self.val, "error", err)

    def step(self, snap=False):
        """Ease the y range toward the data. Returns True while still moving."""
        if not self.follow or self.target is None:
            return False
        c0, c1 = self.vb.viewRange()[1]
        t0, t1 = self.target
        span = max(t1 - t0, 1e-12)
        if snap or (abs(c0 - t0) < 2e-3 * span and abs(c1 - t1) < 2e-3 * span):
            if (c0, c1) != (t0, t1):
                self.vb.setYRange(t0, t1, padding=0)
            return False
        k = 0.35
        self.vb.setYRange(c0 + k * (t0 - c0), c1 + k * (t1 - c1), padding=0)
        return True


# ============================================================ main window
class App(QtWidgets.QMainWindow):
    def __init__(self, paths):
        super().__init__()
        self.setWindowTitle("gm/Id Explorer")
        scr = QtWidgets.QApplication.primaryScreen().availableGeometry()
        self.resize(min(1500, scr.width() - 60), min(920, scr.height() - 80))
        self.setAcceptDrops(True)

        self.files = []             # [(label, path)] in tab order
        self.fl = None
        self.label = None
        self.r = None
        self.rows = []
        self._pending = False
        self._snap_next = True
        self.view = 0               # 0 = device explorer, 1 = circuit designer
        self._dev_text = ""

        from design_view import DesignView
        self.design = DesignView(self, QtWidgets.QApplication.font())

        self.status_msg = QtWidgets.QLabel()
        self.status_dev = QtWidgets.QLabel()
        self.status_op = QtWidgets.QLabel()
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._activity_bar())
        self.side_stack = QtWidgets.QStackedWidget()
        self.side_stack.setFixedWidth(330)
        self.side_stack.addWidget(self._side_bar())
        self.side_stack.addWidget(self.design.side)
        root.addWidget(self.side_stack)
        self.editor_stack = QtWidgets.QStackedWidget()
        self.editor_stack.addWidget(self._editor())
        self.editor_stack.addWidget(self.design.editor)
        root.addWidget(self.editor_stack, 1)

        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        sb.addWidget(self.status_msg, 1)
        sb.addPermanentWidget(self.status_op)
        sb.addPermanentWidget(self.status_dev)

        self.anim = QtCore.QTimer(self)
        self.anim.setInterval(16)
        self.anim.timeout.connect(self._animate)

        _shortcut("Ctrl+O", self, self.open_files)
        _shortcut("Ctrl+W", self, lambda: self.view == 0 and self.close_tab(self.tabs.currentIndex()))
        _shortcut("Ctrl+B", self, self.toggle_side)
        _shortcut("Ctrl+1", self, lambda: self.activate(0, toggle=False))
        _shortcut("Ctrl+2", self, lambda: self.activate(1, toggle=False))
        _shortcut("Ctrl+Shift+C", self,
                  lambda: self.copy_results() if self.view == 0 else self.design.copy_results())

        self.add_files(paths)
        if not self.files:
            self.status("No LUTs found in ./luts. Open one with Ctrl+O, the + tab, or drop a .npz here.")

    # ------------------------------------------------ layout
    def _activity_bar(self):
        bar = QtWidgets.QWidget(objectName="activity")
        bar.setFixedWidth(48)
        lay = QtWidgets.QVBoxLayout(bar)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(0)
        self.act_btns = []
        for i, (kind, tip) in enumerate((("curve", "Device explorer (Ctrl+1)"),
                                         ("mos", "Circuit designer: mirrors and OTAs (Ctrl+2)"))):
            b = QtWidgets.QToolButton(objectName="activityBtn")
            b.setIcon(_activity_icon(kind))
            b.setIconSize(QtCore.QSize(26, 26))
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setToolTip(tip + "\nClick the active one to hide the side bar (Ctrl+B)")
            b.setFixedWidth(48)
            b.clicked.connect(lambda _=False, i=i: self.activate(i))
            lay.addWidget(b)
            self.act_btns.append(b)
        lay.addStretch(1)
        return bar

    def activate(self, i, toggle=True):
        """Show view i. Clicking the active view's button toggles the side bar instead."""
        if i == self.view and toggle:
            self.toggle_side()
            return
        self.view = i
        self.side_stack.setCurrentIndex(i)
        self.editor_stack.setCurrentIndex(i)
        self.side_stack.setVisible(True)
        self._sync_activity()
        if i == 1:
            self.design.refresh()
        else:
            self.status_dev.setText(self._dev_text)
            self.status_op.setText("")
            self.error("")
            if self.fl is not None:
                self.refresh()
            elif not self.files:
                self.status("No LUTs found in ./luts. Open one with Ctrl+O, the + tab, or drop a .npz here.")

    def toggle_side(self):
        self.side_stack.setVisible(not self.side_stack.isVisible())
        self._sync_activity()

    def _sync_activity(self):
        for j, b in enumerate(self.act_btns):
            b.setChecked(j == self.view and self.side_stack.isVisible())

    def _side_bar(self):
        self.side = QtWidgets.QScrollArea(objectName="sidebar")
        self.side.setWidgetResizable(True)
        self.side.setFixedWidth(330)
        self.side.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.side.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QtWidgets.QWidget(objectName="sidebarInner")
        lay = QtWidgets.QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(QtWidgets.QLabel("GM/ID EXPLORER", objectName="sideTitle"))

        dev = Section("Device")
        self.info = QtWidgets.QLabel("No LUT loaded", objectName="info")
        self.info.setWordWrap(True)
        dev.inner.addWidget(self.info)
        lay.addWidget(dev)

        bias = Section("Bias")
        self.pL = Param("L", fmt_length, parse_length_um, quant=lambda v: round(v * 1e3) / 1e3,
                        hint="bare number = µm")
        self.snapL = QtWidgets.QCheckBox("Snap L to simulated lengths")
        self.snapL.toggled.connect(lambda _: self._snap_changed())
        self.pG = Param("gm/Id  (S/A)", lambda v: f"{v:.4g}", parse_value,
                        quant=lambda v: round(v, 2), clamp=False)
        self.pI = Param("ID", lambda v: _eng(v) + "A", parse_value, log=True, clamp=False,
                        quant=lambda v: float(f"{v:.3g}"))
        self.pV = Param("VDS", lambda v: _eng(v) + "V", parse_value,
                        quant=lambda v: round(v, 3), hint="operating point")
        self.pI.set_range(*ID_RANGE)
        bias.inner.addWidget(self.pL)
        bias.inner.addWidget(self.snapL)
        for p in (self.pG, self.pI, self.pV):
            bias.inner.addWidget(p)
        for p in (self.pL, self.pG, self.pI, self.pV):
            p.changed.connect(self.schedule)
            p.error.connect(self.error)
        hint = QtWidgets.QLabel("Boxes take 20u, 1.5m, 100n … + Enter", objectName="hint")
        bias.inner.addWidget(hint)
        lay.addWidget(bias)

        op = Section("Operating point")
        self.table = QtWidgets.QTableWidget(0, 2)
        self.table.horizontalHeader().setVisible(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        op.inner.addWidget(self.table)
        copy = QtWidgets.QPushButton("Copy results")
        copy.setToolTip("Ctrl+Shift+C")
        copy.clicked.connect(self.copy_results)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(copy)
        row.addStretch(1)
        op.inner.addLayout(row)
        self.msg = QtWidgets.QLabel(objectName="err")
        self.msg.setWordWrap(True)
        op.inner.addWidget(self.msg)
        lay.addWidget(op)
        lay.addStretch(1)
        self.side.setWidget(inner)
        return self.side

    def _editor(self):
        ed = QtWidgets.QWidget(objectName="editor")
        lay = QtWidgets.QVBoxLayout(ed)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        top = QtWidgets.QWidget(objectName="tabStrip")
        tl = QtWidgets.QHBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        self.tabs = QtWidgets.QTabBar()
        self.tabs.setMovable(True)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.tabMoved.connect(self._tab_moved)
        tl.addWidget(self.tabs)
        plus = QtWidgets.QToolButton(objectName="tabPlus")
        plus.setText("+")
        plus.setToolTip("Open LUT (Ctrl+O)")
        plus.clicked.connect(self.open_files)
        tl.addWidget(plus)
        tl.addStretch(1)
        lay.addWidget(top)
        self.crumbs = QtWidgets.QLabel(objectName="crumbs")
        self.crumbs.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                  QtWidgets.QSizePolicy.Policy.Fixed)
        lay.addWidget(self.crumbs)

        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(8, 4, 8, 8)
        grid.setSpacing(8)
        spec = [("ro", "Output resistance ro", "ro", "V", "Ω", False, True, None),
                ("a0", "Intrinsic gain A0", "A0", "V", " V/V", False, False, None),
                ("nz", "Input noise vn", "vn", "Hz", "V/√Hz", True, True, None),
                ("ft", "Transit frequency fT", "fT", "V", "Hz", False, True, None),
                ("cgg", "Gate cap Cgg", "Cgg", "V", "F", False, False, None),
                ("fom", "FOM fT·gm/Id", "FOM", "V", "Hz/V", False, False, None)]
        self.cards = {}
        for n, (k, title, yn, xu, yu, lx, ly, ylab) in enumerate(spec):
            card = PlotCard(k, title, yn, xu, yu, logx=lx, logy=ly, ylabel=ylab)
            card.xname = "f"
            grid.addWidget(card, n // 3, n % 3)
            self.cards[k] = card
        for i in range(3):
            grid.setColumnStretch(i, 1)
        for i in range(2):
            grid.setRowStretch(i, 1)
        lay.addLayout(grid, 1)
        self.grid = grid
        return ed

    # ------------------------------------------------ files / tabs
    def add_files(self, paths):
        first = None
        for path in map(lambda p: Path(p).resolve(), paths):
            idx = next((i for i, (_, p) in enumerate(self.files) if p == path), None)
            if idx is None:
                label = path.stem
                if any(lb == label for lb, _ in self.files):
                    label = f"{label} ({path.parent.name})"
                self.files.append((label, path))
                self.tabs.blockSignals(True)
                idx = self.tabs.addTab(label)
                self.tabs.setTabToolTip(idx, str(path))
                x = QtWidgets.QToolButton(objectName="tabClose")
                x.setText("×")
                x.setToolTip("Close (Ctrl+W)")
                x.clicked.connect(lambda _=False, b=x: self.close_tab(self._tab_of(b)))
                self.tabs.setTabButton(idx, QtWidgets.QTabBar.ButtonPosition.RightSide, x)
                self.tabs.blockSignals(False)
            first = idx if first is None else first
        self.design.set_files(self.files)
        if first is not None:
            if self.tabs.currentIndex() == first:
                self._tab_changed(first)
            else:
                self.tabs.setCurrentIndex(first)

    def open_files(self):
        names, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Open gm/Id LUT", str(Path.cwd()), "gm/Id LUT (*.npz);;All files (*)")
        if names:
            self.add_files(names)

    def close_tab(self, i):
        if i < 0 or i >= len(self.files):
            return
        self.files.pop(i)
        self.tabs.removeTab(i)
        self.design.set_files(self.files)
        if not self.files:
            self.fl, self.label = None, None
            self.info.setText("No LUT loaded")
            self.status_dev.setText("")

    def _tab_of(self, button):
        side = QtWidgets.QTabBar.ButtonPosition.RightSide
        return next((i for i in range(self.tabs.count()) if self.tabs.tabButton(i, side) is button), -1)

    def _tab_moved(self, a, b):
        self.files.insert(b, self.files.pop(a))

    def _tab_changed(self, i):
        if 0 <= i < len(self.files):
            self.select(*self.files[i])

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        paths = [u.toLocalFile() for u in ev.mimeData().urls()]
        luts = find_luts([p for p in paths if p])
        if luts:
            self.add_files(luts)

    def select(self, label, path):
        try:
            lut = load_lut(path)
            for k in ("ID", "GM", "GDS", "L", "VGS", "VDS", "W"):
                if k not in lut:
                    raise KeyError(f"missing '{k}'")
            fl = FastLUT(lut)
        except Exception as e:
            self.error(f"Could not load {Path(path).name}: {e}")
            return
        first = self.fl is None
        self.fl, self.label = fl, label

        pm = str(lut.get("TYPE", "")) == "pmos"
        self.vg, self.vd = ("VSG", "VSD") if pm else ("VGS", "VDS")
        Ls, vgs, vds = lut["L"], lut["VGS"], lut["VDS"]
        self.info.setText(
            f"<b style='color:{C['fg']}'>{lut.get('MODEL', label)}</b><br>"
            f"{str(lut.get('TYPE', '?')).upper()} · {lut.get('CORNER', '?')} · "
            f"{float(lut.get('TEMP', np.nan)):g} °C<br>"
            f"ref W = {fmt_length(float(lut['W']))}, nf = {int(lut.get('NF', 1))}<br>"
            f"L: {', '.join(fmt_length(x) for x in Ls)}<br>"
            f"{self.vg} {vgs[0]:g}–{vgs[-1]:g} V,  {self.vd} {vds[0]:g}–{vds[-1]:g} V"
            + ("<br>noise data: yes" if fl.has_n else ""))
        self._dev_text = (f"{str(lut.get('TYPE', '?')).upper()}  {lut.get('CORNER', '?')}  "
                          f"{float(lut.get('TEMP', np.nan)):g} °C")
        self.status_dev.setText(self._dev_text)

        self.pV.set_name(self.vd)
        vpos = vds[vds > 0]
        self.pL.set_range(float(Ls[0]), float(Ls[-1]))
        g0, g1 = fl.gmid_span()
        self.pG.set_range(g0, g1)
        self.pV.set_range(float(vpos[0]), float(vpos[-1]))
        self._snap_changed(notify=False)
        if first:
            self.pL.set(float(Ls[0]), notify=False)
            self.pG.set(min(max(DEFAULTS["gmid"], g0), g1), notify=False)
            self.pI.set(DEFAULTS["id"], notify=False)
            self.pV.set(float(vds[-1]) / 2, notify=False)
        else:
            for p in (self.pL, self.pG, self.pI, self.pV):
                p.set(p.value, notify=False)

        for k in ("ro", "a0"):
            self.cards[k].xname = self.vd
            self.cards[k].pi.setLabel("bottom", self.vd, color=C["muted"])
            self.cards[k].set_xspan(0.0, float(vds[-1]))
        for k in ("ft", "cgg", "fom"):
            self.cards[k].xname = self.vg
            self.cards[k].pi.setLabel("bottom", self.vg, color=C["muted"])
            self.cards[k].set_xspan(float(vgs[0]), float(vgs[-1]))
            self.cards[k].setVisible(fl.has_c)
        self.cards["nz"].setVisible(fl.has_n)
        # Without noise data the FOM plot also takes the empty noise slot above it.
        fom = self.cards["fom"]
        self.grid.removeWidget(fom)
        if fl.has_n:
            self.grid.addWidget(fom, 1, 2)
        else:
            self.grid.addWidget(fom, 0, 2, 2, 1)
        if fl.has_n:
            self.cards["nz"].pi.setLabel("bottom", "f", color=C["muted"])
            self.cards["nz"].set_xspan(float(fl.F[0]), float(fl.F[-1]))
        self._snap_next = True
        self.refresh()

    def _snap_changed(self, notify=True):
        if self.fl is None:
            return
        Ls = self.fl.L
        self.pL.snap = (lambda v: float(Ls[np.argmin(np.abs(Ls - v))])) if self.snapL.isChecked() else None
        self.pL.set(self.pL.value, notify=notify)

    # ------------------------------------------------ compute + draw
    def schedule(self):
        """Coalesce bursts of slider events into one redraw per event-loop pass."""
        if not self._pending:
            self._pending = True
            QtCore.QTimer.singleShot(0, self.refresh)

    def refresh(self):
        self._pending = False
        fl = self.fl
        if fl is None:
            return
        L, gmid, ID, VDS = self.pL.value, self.pG.value, self.pI.value, self.pV.value
        vd, vg = self.vd, self.vg
        try:
            r, err = fl.operating_point(L, gmid, ID, VDS), None
        except ValueError as e:
            r, err = None, str(e)
        get = lambda k: r[k] if r is not None and k in r else np.nan
        bad = f"gm/Id = {gmid:g} not reachable here" if r is None else None

        v, ro, a0 = fl.vds_sweep(L, gmid, ID)
        self.cards["ro"].plot(v, ro, VDS, get("RO"), f"{_eng(get('RO'))}Ω @ {vd} = {_eng(VDS)}V",
                              err=bad)
        self.cards["a0"].plot(v, a0, VDS, get("A0"), f"{get('A0'):.1f} V/V", zero=True,
                              err=bad)
        if fl.has_c:
            vgs = fl.VGS
            ft, cgg_ref, fom = fl.vgs_curves(L, VDS)
            self.cards["ft"].plot(vgs, ft, get("VGS"), get("FT"),
                                  f"{_eng(get('FT'))}Hz @ {vg} = {_eng(get('VGS'))}V", err=bad)
            cgg = cgg_ref / fl.W * get("W")
            # Marker read off the plotted curve so it sits on it (between simulated
            # lengths the curve and the CGG_ID lookup blend L differently)
            cgg_m = float(np.interp(get("VGS"), vgs, cgg)) if np.isfinite(get("VGS")) else np.nan
            self.cards["cgg"].plot(vgs, cgg, get("VGS"), cgg_m,
                                   f"{_eng(cgg_m)}F  (W = {fmt_length(get('W'))})",
                                   err=bad)
            ok = np.isfinite(fom)
            pk = f"  (peak {_eng(np.nanmax(fom))} @ {_eng(vgs[np.nanargmax(fom)])}V)" if ok.any() else ""
            self.cards["fom"].plot(vgs, fom, get("VGS"), get("FT") * gmid,
                                   f"{_eng(get('FT') * gmid)}Hz/V{pk}", zero=True, err=bad)
        if fl.has_n:
            if r is not None:
                vn = r["VN"]
                self.cards["nz"].plot(fl.F, vn, label=f"{_eng(vn[0])}V/√Hz @ {_eng(fl.F[0])}Hz")
            else:
                self.cards["nz"].plot(fl.F, np.full(len(fl.F), np.nan), err=bad)

        self.crumbs.setText(
            f"{self.label}  ›  L = {fmt_length(L)}  ›  gm/Id = {gmid:g} S/A  ›  "
            f"ID = {_eng(ID)}A  ›  {vd} = {_eng(VDS)}V")
        self.r = dict(L=L, gmid=gmid, ID=ID, VDS=VDS, r=r)
        self._fill_table(r)
        self.status_op.setText(f"{vg} = {get('VGS') * 1e3:.1f} mV   W = {fmt_length(get('W'))}"
                               if r is not None else "")
        self.error(err or "")
        if self._snap_next:
            self._snap_next = False
            for c in self.cards.values():
                c.step(snap=True)
        elif not self.anim.isActive():
            self.anim.start()

    def _animate(self):
        moving = [c.step() for c in self.cards.values() if c.isVisible()]
        if not any(moving):
            self.anim.stop()

    def _fill_table(self, r):
        rows = []
        if r is not None:
            L = self.r["L"]
            rows = [
                (self.vg, f"{r['VGS'] * 1e3:.1f} mV"),
                (f"{self.vg} − VT", f"{r['VOV'] * 1e3:.1f} mV") if np.isfinite(r["VOV"]) else None,
                ("2/(gm/Id)", f"{r['VEFF'] * 1e3:.1f} mV"),
                ("W", fmt_length(r["W"])),
                ("W/L", f"{r['W'] / L:.3g}"),
                ("gm", f"{_eng(r['GM'])}S"),
                ("ro", f"{_eng(r['RO'])}Ω"),
                ("A0", f"{r['A0']:.1f} V/V ({20 * math.log10(r['A0']):.1f} dB)"
                 if r["A0"] > 0 else "—"),
                ("fT", f"{_eng(r['FT'])}Hz") if "FT" in r else None,
                ("Cgg", f"{_eng(r['CGG'])}F") if "CGG" in r else None,
                ("Cgs", f"{_eng(r['CGS'])}F") if "CGS" in r else None,
                ("Cgd", f"{_eng(r['CGD'])}F") if "CGD" in r else None,
                ("ID/W", f"{r['ID_W'] * 1e6:.3g} µA/µm"),
            ]
            if "SID" in r:
                fn = r["NOISE_F"]
                show = {0, len(fn) - 1} | {int(np.argmin(np.abs(np.log10(fn / f))))
                                           for f in (1e3, 1e6) if fn[0] < f < fn[-1]}
                rows += [(f"vn @ {_eng(fn[i])}Hz", f"{_eng(r['VN'][i])}V/√Hz") for i in sorted(show)]
            rows = [x for x in rows if x]
        self.rows = rows
        t = self.table
        t.setRowCount(len(rows))
        for i, (k, val) in enumerate(rows):
            for j, text in enumerate((k, val)):
                it = t.item(i, j)
                if it is None:
                    it = QtWidgets.QTableWidgetItem()
                    if j == 0:
                        it.setForeground(QtGui.QColor(C["muted"]))
                    else:
                        it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                    t.setItem(i, j, it)
                if it.text() != text:
                    it.setText(text)
        t.setFixedHeight(max(1, len(rows)) * t.verticalHeader().defaultSectionSize() + 4)

    # ------------------------------------------------ misc
    def status(self, text):
        self.status_msg.setText(text)

    def error(self, text):
        self.msg.setText(text)
        was = bool(self.statusBar().property("error"))
        _flag(self.statusBar(), "error", text)
        if text or was:
            self.status_msg.setText(text)

    def copy_results(self):
        if not self.r or not self.rows:
            return
        s = self.r
        head = (f"{self.label}: L = {fmt_length(s['L'])}, gm/Id = {s['gmid']:g} S/A, "
                f"ID = {_eng(s['ID'])}A, {self.vd} = {_eng(s['VDS'])}V")
        QtWidgets.QApplication.clipboard().setText(
            "\n".join([head] + [f"{k:<10} {v}" for k, v in self.rows]))
        self.status("Results copied to the clipboard.")


def main(argv):
    if hasattr(Qt, "AA_EnableHighDpiScaling"):                 # Qt 5; always on in Qt 6
        QtWidgets.QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QtWidgets.QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    ui = first_font(["Segoe UI", "Ubuntu", "Noto Sans", "Cantarell", "DejaVu Sans",
                     "Liberation Sans"], app.font().family())
    mono = first_font(["Cascadia Code", "Consolas", "DejaVu Sans Mono", "Noto Sans Mono",
                       "Liberation Mono", "Monospace"], "Monospace")
    font = QtGui.QFont(ui)
    font.setPixelSize(13)
    app.setFont(font)
    from design_view import EXTRA_QSS
    app.setStyleSheet((QSS + EXTRA_QSS).format(mono=mono, **C))
    pg.setConfigOptions(antialias=True, background=C["editor"], foreground=C["muted"])

    w = App(find_luts(argv))
    w.show()
    run = getattr(app, "exec", None) or app.exec_
    sys.exit(run())


if __name__ == "__main__":
    main(sys.argv[1:])
