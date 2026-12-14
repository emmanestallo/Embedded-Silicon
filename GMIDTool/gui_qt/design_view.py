"""
design_view.py -- the Circuit design view of the Qt gm/Id explorer.

Tabs for seven topologies (simple, wide-swing and cascode current mirrors; folded-cascode,
rail-to-rail folded-cascode, telescopic and two-stage OTAs). Every transistor has its own gm/Id, L, ID and VDS:
type into the device table, or pick a row (or click the device in the schematic) and
drag its sliders in the side bar. The engine is circuits.py.
"""
import math
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

import gmid_gui_qt as base
from gmid_plot import load_lut, _eng
from circuits import (DesignLUT, TOPOLOGIES, NAME, default_state, evaluate, set_current,
                      sync_vars, fmt)

Qt = QtCore.Qt
C = base.C
WARN = "#cca700"
base.CURVE.update(iout="#4ec9b0", rout="#569cd6", mag="#dcdcaa", ph="#c586c0", gm="#9cdcfe")
GM_PARTS = {"gn": ("#4ec9b0", "gm1n"), "gp": ("#ce9178", "gm1p")}

EXTRA_QSS = """
QTableWidget#devTable {{ background: {editor}; border: 1px solid {line}; gridline-color: {line};
    selection-background-color: {select}; font-family: "{mono}"; }}
QHeaderView::section {{ background: {sidebar}; color: {head}; border: none;
    border-right: 1px solid {line}; border-bottom: 1px solid {line}; padding: 4px 6px; }}
QTableCornerButton::section {{ background: {sidebar}; border: none; }}
QComboBox {{ background: {input}; border: 1px solid {input}; padding: 3px 6px; }}
QComboBox:focus {{ border: 1px solid {focus}; }}
QComboBox QAbstractItemView {{ background: {sidebar}; border: 1px solid {border};
    selection-background-color: {select}; }}
QSplitter::handle {{ background: {editor}; }}
QSplitter::handle:hover {{ background: {accent}; }}
QPushButton#flat {{ background: {input}; }}
QPushButton#flat:hover {{ background: {hover}; }}
QWidget:disabled {{ color: {muted}; }}
"""

COLS = ["Device", "Role", "Type", "gm/Id", "L", "ID", "VDS", "VGS", "Vdsat", "Margin",
        "W", "W/L", "gm", "ro", "gm·ro", "fT", "Cgg"]
EDIT = {3: "gmid", 4: "L", 5: "ID", 6: "VDS"}
FIELD_FMT = {"gmid": lambda v: f"{v:.4g}", "L": base.fmt_length,
             "ID": lambda v: _eng(v) + "A", "VDS": lambda v: _eng(v) + "V"}
FIELD_PARSE = {"gmid": base.parse_value, "L": base.parse_length_um,
               "ID": base.parse_value, "VDS": base.parse_value}
HEAD_TIPS = {3: "Double-click to edit", 4: "Double-click to edit (bare number = µm)",
             5: "Double-click to edit", 6: "Double-click to edit; magnitudes (VSD for PMOS)",
             7: "Magnitude (VSG for PMOS)", 8: "Max(2/(gm/Id), 4·UT), or the LUT's VDSAT if it has one", 9: "VDS − Vdsat: saturation margin"}


def lut_type(path):
    try:
        with np.load(path) as z:
            return str(z["TYPE"]).lower() if "TYPE" in z.files else ""
    except Exception:
        return ""


# ============================================================ schematic
class Drawer:
    """Draws in topology coordinates: the input-type rail at the bottom (GND for the
    NMOS version). For the PMOS version the drawing is flipped vertically, so VDD is
    always on top and every device keeps its usual orientation."""

    def __init__(self, p, H, pol, sizes, sel, font, variant=None):
        self.p, self.H, self.pol, self.flip = p, H, pol, pol == "p"
        self.variant = variant
        self.sizes, self.sel, self.font = sizes, sel, font
        self.hits = {}
        self.wpen = QtGui.QPen(QtGui.QColor(C["fg"]), 1.3)
        self.wpen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.wpen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

    def P(self, x, y):
        return QtCore.QPointF(x, self.H - y if self.flip else y)

    def wire(self, *pts):
        self.p.setPen(self.wpen)
        self.p.drawPolyline(QtGui.QPolygonF([self.P(*q) for q in pts]))

    def hwire(self, x0, x1, y, hops=()):
        """Horizontal wire that hops (small arc) over the crossing wires at x in hops."""
        a, b = sorted((x0, x1))
        r = 4.0
        path = QtGui.QPainterPath(self.P(a, y))
        for h in sorted(h for h in hops if a + r < h < b - r):
            path.lineTo(self.P(h - r, y))
            c = self.P(h, y)
            path.arcTo(QtCore.QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 180, -180)
        path.lineTo(self.P(b, y))
        self.p.setPen(self.wpen)
        self.p.drawPath(path)

    def dot(self, x, y):
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(QtGui.QColor(C["fg"]))
        self.p.drawEllipse(self.P(x, y), 2.4, 2.4)
        self.p.setBrush(Qt.BrushStyle.NoBrush)

    def _ts(self, x, y, s, align="l", size=10, color=None, bold=False):
        f = QtGui.QFont(self.font)
        f.setPixelSize(size)
        f.setBold(bold)
        self.p.setFont(f)
        self.p.setPen(QtGui.QColor(color or C["fg"]))
        w, h = 200.0, size * 1.6
        if align == "l":
            r, fl = QtCore.QRectF(x, y - h / 2, w, h), Qt.AlignmentFlag.AlignLeft
        elif align == "r":
            r, fl = QtCore.QRectF(x - w, y - h / 2, w, h), Qt.AlignmentFlag.AlignRight
        else:
            r, fl = QtCore.QRectF(x - w / 2, y - h / 2, w, h), Qt.AlignmentFlag.AlignHCenter
        self.p.drawText(r, int(fl | Qt.AlignmentFlag.AlignVCenter), s)

    def text(self, x, y, s, align="l", size=10, color=None, bold=False, dy=0):
        pt = self.P(x, y)
        self._ts(pt.x(), pt.y() + dy, s, align, size, color, bold)

    def rail(self, x0, x1, y, which):
        vdd = (which == "comp") == (self.pol == "n")
        self.p.setPen(QtGui.QPen(QtGui.QColor(C["fg"]), 2.2))
        self.p.drawLine(self.P(x0, y), self.P(x1, y))
        self.text(x0 - 5, y, "VDD" if vdd else "GND", "r", 9, C["muted"])

    def port(self, x, y, s, side="r"):
        self.p.setPen(self.wpen)
        self.p.setBrush(QtGui.QColor(C["editor"]))
        self.p.drawEllipse(self.P(x, y), 2.8, 2.8)
        self.p.setBrush(Qt.BrushStyle.NoBrush)
        self.text(x + (6 if side == "r" else -6), y, s, "l" if side == "r" else "r", 10, C["fg_hi"])

    def gate_label(self, x, y, g, s):
        self.wire((x + 28 * g, y), (x + 36 * g, y))
        self.text(x + 39 * g, y, s, "l" if g > 0 else "r", 9, C["muted"])

    def isrc(self, x, y0, y1, label):
        mid = 0.5 * (y0 + y1)
        a, b = sorted((y0, y1))
        self.wire((x, a), (x, mid - 13))
        self.wire((x, mid + 13), (x, b))
        c = self.P(x, mid)
        self.p.setPen(self.wpen)
        self.p.drawEllipse(c, 13, 13)
        self.p.drawLine(QtCore.QPointF(c.x(), c.y() - 7), QtCore.QPointF(c.x(), c.y() + 5))
        self.p.setBrush(QtGui.QColor(C["fg"]))
        self.p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(c.x(), c.y() + 8),
                                            QtCore.QPointF(c.x() - 3.5, c.y() + 2),
                                            QtCore.QPointF(c.x() + 3.5, c.y() + 2)]))
        self.p.setBrush(Qt.BrushStyle.NoBrush)
        self.text(x + 18, mid, label, "l", 10, C["fg"])

    def res(self, x, y0, y1, label):
        """Vertical resistor (zigzag) from y0 to y1, label on the right."""
        a, b = sorted((y0, y1))
        mid, h = 0.5 * (a + b), 15.0
        self.wire((x, a), (x, mid - h))
        self.wire((x, mid + h), (x, b))
        n = 6
        pts = [(x, mid - h)] + [(x + (5 if i % 2 == 0 else -5), mid - h + (i + 0.5) * 2 * h / n)
                                for i in range(n)] + [(x, mid + h)]
        self.wire(*pts)
        self.text(x + 10, mid, label, "l", 10, C["fg"])

    def cap(self, x, y, orient, label):
        self.p.setPen(QtGui.QPen(QtGui.QColor(C["fg"]), 2.2))
        if orient == "h":
            self.p.drawLine(self.P(x - 3, y - 9), self.P(x - 3, y + 9))
            self.p.drawLine(self.P(x + 3, y - 9), self.P(x + 3, y + 9))
            self.text(x, y, label, "c", 9, C["muted"], dy=-17)
        else:
            self.p.drawLine(self.P(x - 9, y - 3), self.P(x + 9, y - 3))
            self.p.drawLine(self.P(x - 9, y + 3), self.P(x + 9, y + 3))
            self.text(x + 13, y, label, "l", 9, C["muted"])

    def mos(self, key, x, y, kind, g, name=None):
        """Device centred at (x, y); g = -1 gate on the left, +1 on the right. In topology
        coordinates the drain of an input-type device is at y-25, its source at y+25
        (the other way round for complementary devices); the gate is at x + 28g."""
        is_n = (kind == "in") == (self.pol == "n")
        c = self.P(x, y)
        cx, cy = c.x(), c.y()
        d = -1 if is_n else 1                        # drain direction on screen
        sel = key == self.sel
        col = QtGui.QColor(C["focus"] if sel else C["fg"])
        thin, thick = QtGui.QPen(col, 1.3), QtGui.QPen(col, 2.4)
        L = lambda dx, dy: QtCore.QPointF(cx + g * dx, cy + dy)
        p = self.p
        p.setPen(thick)
        p.drawLine(L(10, -13), L(10, 13))
        p.drawLine(L(15, -10), L(15, 10))
        p.setPen(thin)
        p.drawPolyline(QtGui.QPolygonF([L(10, d * 9), L(0, d * 9), L(0, d * 25)]))
        p.drawPolyline(QtGui.QPolygonF([L(10, -d * 9), L(0, -d * 9), L(0, -d * 25)]))
        # Source arrow: points out of the channel for NMOS, into it for PMOS.
        tip, back = (1.5, 6.5) if is_n else (8.5, 3.5)
        p.setBrush(col)
        p.drawPolygon(QtGui.QPolygonF([L(tip, -d * 9), L(back, -d * 9 - 3.2), L(back, -d * 9 + 3.2)]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(L(15, 0), L(28, 0))
        tx, al = cx - g * 6, ("l" if g < 0 else "r")
        self._ts(tx, cy - 7, name or key, al, 11, C["focus"] if sel else C["fg_hi"], bold=True)
        wl = self.sizes.get(key)
        if wl:
            self._ts(tx, cy + 7, f"{wl[0]:.3g}/{wl[1]:.3g}", al, 10, C["muted"])
        self.hits.setdefault(key, []).append(QtCore.QRectF(cx - 32, cy - 27, 64, 54))


def draw_mirror1(D):
    D.rail(60, 290, 25, "comp")
    D.rail(60, 290, 275, "in")
    D.isrc(110, 25, 160, "Iref")
    D.wire((110, 160), (110, 175))
    D.mos("M1", 110, 200, "in", +1)
    D.mos("M2", 230, 200, "in", -1)
    D.wire((138, 200), (202, 200))
    D.wire((110, 160), (170, 160), (170, 200))
    D.dot(110, 160)
    D.dot(170, 200)
    D.wire((110, 225), (110, 275))
    D.wire((230, 225), (230, 275))
    D.wire((230, 175), (230, 95))
    D.port(230, 92, "Vout")


def draw_wideswing(D):
    D.rail(50, 400, 25, "comp")
    D.rail(50, 400, 295, "in")
    if D.variant == "sooch":
        # Sooch: diode M6 over triode M5, both gates on Vb (= M6's drain)
        D.isrc(80, 25, 95, "Ib")
        D.wire((80, 95), (80, 105))
        D.mos("M6", 80, 130, "in", +1)
        D.wire((80, 155), (80, 205))
        D.mos("M5s", 80, 230, "in", +1, name="M5")
        D.wire((80, 255), (80, 295))
        D.wire((80, 95), (120, 95), (120, 230), (108, 230))
        D.wire((108, 130), (120, 130))
        D.dot(80, 95)
        D.dot(120, 130)
        D.dot(120, 160)
        D.wire((120, 160), (162, 160))
        D.text(141, 160, "Vb", "c", 9, C["muted"], dy=-8)
        D.text(86, 268, "triode", "l", 9, C["muted"])
    elif D.variant == "res":
        # Resistor bias: Iref -> Vb (M3/M4 gates) -> R -> M3 drain (M1/M2 gates)
        D.isrc(190, 25, 72, "Iref")
        D.wire((190, 72), (190, 76))
        D.res(190, 76, 120, "R")
        D.dot(190, 76)
        D.wire((190, 76), (140, 76), (140, 160), (162, 160))
        D.text(140, 76, "Vb", "r", 9, C["muted"], dy=-8)
    else:
        D.isrc(80, 25, 120, "Ib")
        D.wire((80, 120), (80, 135))
        D.mos("M5", 80, 160, "in", +1)
        D.wire((80, 120), (120, 120), (120, 160))
        D.dot(80, 120)
        D.wire((108, 160), (162, 160))
        D.dot(120, 160)
        D.text(141, 160, "Vb", "c", 9, C["muted"], dy=-8)
        D.wire((80, 185), (80, 295))
    if D.variant != "res":
        D.isrc(190, 25, 120, "Iref")
    D.wire((190, 120), (190, 135))
    D.mos("M3", 190, 160, "in", -1)
    D.wire((190, 185), (190, 220))
    D.mos("M1", 190, 245, "in", +1)
    D.wire((190, 270), (190, 295))
    D.wire((190, 120), (262, 120), (262, 245))
    D.dot(190, 120)
    D.dot(262, 245)
    D.mos("M4", 340, 160, "in", -1)
    D.gate_label(340, 160, -1, "Vb")
    D.wire((340, 185), (340, 220))
    D.mos("M2", 340, 245, "in", -1)
    D.wire((218, 245), (312, 245))
    D.wire((340, 270), (340, 295))
    D.wire((340, 135), (340, 80))
    D.port(340, 77, "Vout")


def draw_cascode(D):
    D.rail(60, 320, 25, "comp")
    D.rail(60, 320, 305, "in")
    D.isrc(120, 25, 125, "Iref")
    D.wire((120, 125), (120, 140))
    D.mos("M3", 120, 165, "in", +1)
    D.mos("M4", 260, 165, "in", -1)
    D.wire((148, 165), (232, 165))
    D.wire((120, 125), (190, 125), (190, 165))
    D.dot(120, 125)
    D.dot(190, 165)
    D.wire((120, 190), (120, 225))
    D.mos("M1", 120, 250, "in", +1)
    D.mos("M2", 260, 250, "in", -1)
    D.wire((148, 250), (232, 250))
    D.wire((120, 208), (190, 208), (190, 250))
    D.dot(120, 208)
    D.dot(190, 250)
    D.wire((120, 275), (120, 305))
    D.wire((260, 275), (260, 305))
    D.wire((260, 190), (260, 225))
    D.wire((260, 140), (260, 80))
    D.port(260, 77, "Vout")


def draw_telescopic(D):
    D.rail(60, 340, 20, "comp")
    D.rail(60, 340, 360, "in")
    se = D.variant == "se"
    for x, g, n, vin, out in ((130, -1, ("M7", "M5", "M3", "M1"), "Vin+", "Vo−"),
                              (270, +1, ("M8", "M6", "M4", "M2"), "Vin−", "Vout" if se else "Vo+")):
        D.wire((x, 20), (x, 35))
        D.mos("M7,8", x, 60, "comp", g, n[0])
        if se and g < 0:                   # wide-swing mirror: M7 gate on node X (M5 drain)
            D.wire((x, 155), (40, 155), (40, 60), (x - 28, 60))
            D.text(56, 155, "X", "c", 10, C["fg_hi"], dy=-9)
        else:
            D.gate_label(x, 60, g, "X" if se else "Vbp1")
        D.wire((x, 85), (x, 95))
        D.mos("M5,6", x, 120, "comp", g, n[1])
        D.gate_label(x, 120, g, "Vbp2")
        D.wire((x, 145), (x, 165))
        D.dot(x, 155)
        if not (se and g < 0):
            D.wire((x, 155), (x - 28 * g, 155))
            D.port(x - 30 * g, 155, out, "r" if g < 0 else "l")
        D.mos("M3,4", x, 190, "in", g, n[2])
        D.gate_label(x, 190, g, "Vbn")
        D.wire((x, 215), (x, 225))
        D.mos("M1,2", x, 250, "in", g, n[3])
        D.gate_label(x, 250, g, vin)
        D.wire((x, 275), (x, 290))
    D.wire((130, 290), (270, 290))
    D.dot(200, 290)
    D.wire((200, 290), (200, 300))
    D.mos("M0", 200, 325, "in", -1)
    D.gate_label(200, 325, -1, "Vtail")
    D.wire((200, 350), (200, 360))


def draw_folded(D):
    D.rail(40, 490, 20, "comp")
    D.rail(40, 490, 310, "in")
    se = D.variant == "se"
    for x, g, n, out in ((90, -1, ("M3", "M5", "M7", "M9"), "Vo−"),
                         (430, +1, ("M4", "M6", "M8", "M10"), "Vout" if se else "Vo+")):
        D.wire((x, 20), (x, 35))
        D.mos("M3,4", x, 60, "comp", g, n[0])
        D.gate_label(x, 60, g, "Vbp1")
        D.wire((x, 85), (x, 105))
        D.dot(x, 95)
        D.mos("M5,6", x, 130, "comp", g, n[1])
        D.gate_label(x, 130, g, "Vbp2")
        D.wire((x, 155), (x, 175))
        D.dot(x, 165)
        if se and g < 0:                   # wide-swing mirror: M9 gate on node X (M7 drain)
            D.wire((x, 165), (14, 165), (14, 260), (x - 28, 260))
            D.text(34, 165, "X", "c", 10, C["fg_hi"], dy=-9)
        else:
            D.wire((x, 165), (x + 38 * g, 165))
            D.port(x + 40 * g, 165, out, "r" if g > 0 else "l")
        D.mos("M7,8", x, 200, "in", g, n[2])
        D.gate_label(x, 200, g, "Vbn2")
        D.wire((x, 225), (x, 235))
        D.mos("M9,10", x, 260, "in", g, n[3])
        if not (se and g < 0):
            D.gate_label(x, 260, g, "X" if se else "Vbn1")
        D.wire((x, 285), (x, 310))
    D.mos("M1,2", 195, 150, "in", -1, "M1")
    D.gate_label(195, 150, -1, "Vin+")
    D.mos("M1,2", 325, 150, "in", +1, "M2")
    D.gate_label(325, 150, +1, "Vin−")
    D.wire((195, 125), (195, 95), (90, 95))
    D.wire((325, 125), (325, 95), (430, 95))
    D.wire((195, 175), (195, 190), (325, 190), (325, 175))
    D.dot(260, 190)
    D.wire((260, 190), (260, 205))
    D.mos("M0", 260, 230, "in", -1)
    D.gate_label(260, 230, -1, "Vtail")
    D.wire((260, 255), (260, 310))


def draw_r2r(D):
    """Rail-to-rail folded cascode, input stage on the left, the two folded branches side by
    side on the right (A = M3/5/7/9, B = M4/6/8/10). The NMOS pair folds into the top
    nodes, the PMOS pair into the bottom nodes; M1n and M1p share Vin+ and branch A,
    M2n and M2p share Vin− and branch B. Crossing wires hop."""
    A, B = 520, 660
    yt_a, yt_b = 100, 114                                # top feeds (NMOS drains -> A, B)
    yb_b, yb_a = 252, 264                                # bottom feeds (PMOS drains -> B, A)
    D.rail(40, 740, 20, "comp")
    D.rail(40, 740, 340, "in")
    se = D.variant == "se"
    # ---- the two folded branches; current-source gates face each other on a shared bias line
    for x, g, n in ((A, -1, ("M3", "M5", "M7", "M9")), (B, +1, ("M4", "M6", "M8", "M10"))):
        D.wire((x, 20), (x, 35))
        D.mos("M3,4", x, 60, "comp", -g, n[0])
        D.wire((x, 85), (x, 125))                        # top folding node
        D.mos("M5,6", x, 150, "comp", g, n[1])
        D.gate_label(x, 150, g, "Vbp2")
        D.wire((x, 175), (x, 195))                       # output node (A: node X when single-ended)
        D.dot(x, 185)
        D.mos("M7,8", x, 220, "in", g, n[2])
        D.gate_label(x, 220, g, "Vbn2")
        D.wire((x, 245), (x, 275))                       # bottom folding node
        D.mos("M9,10", x, 300, "in", -g, n[3])
        D.wire((x, 325), (x, 340))
    mid = (A + B) / 2
    D.wire((A + 28, 60), (B - 28, 60))
    D.text(mid, 60, "Vbp1", "c", 9, C["muted"], dy=-9)
    D.wire((A + 28, 300), (B - 28, 300))
    if se:                                               # wide-swing mirror: M9,10 gates on node X
        D.wire((A, 185), (mid, 185), (mid, 300))
        D.dot(mid, 300)
        D.text(A + 20, 185, "X", "c", 10, C["fg_hi"], dy=-9)
    else:
        D.text(mid, 300, "Vbn1", "c", 9, C["muted"], dy=-9)
        D.wire((A, 185), (A + 40, 185))
        D.port(A + 43, 185, "Vo−")
    D.wire((B, 185), (B + 40, 185))
    D.port(B + 43, 185, "Vout" if se else "Vo+")
    # ---- PMOS pair (tail M0p from VDD); drains down to the bottom folding nodes
    D.wire((230, 20), (230, 35))
    D.mos("M0p", 230, 60, "comp", -1)
    D.gate_label(230, 60, -1, "Vtp")
    D.wire((230, 85), (230, 88))
    D.dot(230, 88)
    D.wire((80, 125), (80, 88), (380, 88), (380, 125))
    D.mos("M1p,2p", 80, 150, "comp", +1, "M1p")
    D.mos("M1p,2p", 380, 150, "comp", -1, "M2p")
    D.wire((80, 175), (80, yb_a))
    D.hwire(80, A, yb_a, hops=[230])                     # M1p -> A, over M0n's drain wire
    D.wire((380, 175), (380, yb_b))
    D.hwire(380, B, yb_b, hops=[A] + ([mid] if se else []))   # M2p -> B
    D.dot(A, yb_a)
    D.dot(B, yb_b)
    # ---- NMOS pair (tail M0n to GND); drains up to the top folding nodes
    D.mos("M1n,2n", 165, 195, "in", -1, "M1n")
    D.mos("M1n,2n", 295, 195, "in", +1, "M2n")
    D.wire((165, 170), (165, yt_a))
    D.hwire(165, A, yt_a, hops=[380])                    # M1n -> A, over M2p's source wire
    D.wire((295, 170), (295, yt_b))
    D.hwire(295, B, yt_b, hops=[380, A])                 # M2n -> B
    D.dot(A, yt_a)
    D.dot(B, yt_b)
    D.wire((165, 220), (165, 232), (295, 232), (295, 220))
    D.dot(230, 232)
    D.wire((230, 232), (230, 275))
    D.mos("M0n", 230, 300, "in", -1)
    D.gate_label(230, 300, -1, "Vtn")
    D.wire((230, 325), (230, 340))
    # ---- input pins: M1p and M1n gates on Vin+, M2n and M2p gates on Vin−
    D.wire((108, 150), (122, 150), (122, 195), (137, 195))
    D.wire((122, 195), (122, 229))
    D.dot(122, 195)
    D.port(122, 232, "Vin+", "l")
    D.wire((323, 195), (337, 195), (337, 150), (352, 150))
    D.wire((337, 195), (337, 229))
    D.dot(337, 195)
    D.port(337, 232, "Vin−")


def draw_twostage(D):
    D.rail(40, 440, 20, "comp")
    D.rail(40, 440, 300, "in")
    for x in (100, 240, 370):
        D.wire((x, 20), (x, 35))
    D.mos("M3,4", 100, 60, "comp", +1, "M3")
    D.mos("M3,4", 240, 60, "comp", -1, "M4")
    D.wire((128, 60), (212, 60))
    D.wire((100, 85), (100, 125))
    D.wire((100, 100), (170, 100), (170, 60))
    D.dot(100, 100)
    D.dot(170, 60)
    D.wire((240, 85), (240, 125))
    D.dot(240, 105)
    D.mos("M1,2", 100, 150, "in", -1, "M1")
    D.gate_label(100, 150, -1, "Vin−")
    D.mos("M1,2", 240, 150, "in", +1, "M2")
    D.gate_label(240, 150, +1, "Vin+")
    D.wire((100, 175), (100, 190), (240, 190), (240, 175))
    D.dot(170, 190)
    D.wire((170, 190), (170, 205))
    D.mos("M5", 170, 230, "in", -1)
    D.gate_label(170, 230, -1, "Vbn")
    D.wire((170, 255), (170, 300))
    D.mos("M6", 370, 60, "comp", -1)
    D.wire((240, 105), (330, 105), (330, 60), (342, 60))
    D.dot(330, 105)
    D.wire((330, 105), (330, 150), (347, 150))
    D.cap(350, 150, "h", "Cc")
    D.wire((353, 150), (370, 150))
    D.wire((370, 85), (370, 215))
    D.dot(370, 150)
    D.mos("M7", 370, 240, "in", -1)
    D.gate_label(370, 240, -1, "Vbn")
    D.wire((370, 265), (370, 300))
    D.wire((370, 150), (435, 150))
    D.dot(410, 150)
    D.wire((410, 150), (410, 187))
    D.cap(410, 190, "v", "CL")
    D.wire((410, 193), (410, 300))
    D.port(437, 150, "Vout")


DRAW = {"mirror1": (draw_mirror1, 340, 300), "wideswing": (draw_wideswing, 430, 320),
        "cascode": (draw_cascode, 360, 330), "telescopic": (draw_telescopic, 400, 380),
        "folded": (draw_folded, 520, 330), "r2r": (draw_r2r, 760, 350),
        "twostage": (draw_twostage, 490, 320)}


class Schematic(QtWidgets.QWidget):
    picked = QtCore.Signal(str)

    def __init__(self, font):
        super().__init__()
        self.font_ = font
        self.key, self.pol, self.sizes, self.sel, self.variant = None, "n", {}, None, None
        self.hits, self.xf = {}, (1.0, 0.0, 0.0)
        self.setMinimumSize(240, 200)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def show_circuit(self, key, pol, sizes, sel, variant=None):
        self.key, self.pol, self.sizes, self.sel, self.variant = key, pol, sizes, sel, variant
        self.update()

    def paintEvent(self, ev):
        if self.key not in DRAW:
            return
        fn, w, h = DRAW[self.key]
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        s = min(self.width() / (w + 10), self.height() / (h + 10))
        ox, oy = (self.width() - w * s) / 2, (self.height() - h * s) / 2
        p.translate(ox, oy)
        p.scale(s, s)
        D = Drawer(p, h, self.pol, self.sizes, self.sel, self.font_, self.variant)
        fn(D)
        p.end()
        self.hits, self.xf = D.hits, (s, ox, oy)

    def mousePressEvent(self, ev):
        s, ox, oy = self.xf
        pos = ev.pos() if hasattr(ev, "pos") else ev.position().toPoint()
        pt = QtCore.QPointF((pos.x() - ox) / s, (pos.y() - oy) / s)
        for k, rects in self.hits.items():
            if any(r.contains(pt) for r in rects):
                self.picked.emit(k)
                return


# ============================================================ small widgets
class ValueEdit(QtWidgets.QLineEdit):
    """Text box for one positive value in SPICE notation."""

    def __init__(self, fmt_, parse, on_change):
        super().__init__()
        self.fmt, self.parse, self.cb = fmt_, parse, on_change
        self.value = None
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setFixedWidth(104)
        self.editingFinished.connect(self._done)

    def set(self, v):
        self.value = v
        base._flag(self, "error", False)
        if not self.hasFocus():
            self.setText(self.fmt(v))

    def _done(self):
        try:
            v = self.parse(self.text())
            if v <= 0:
                raise ValueError("must be positive")
        except ValueError as e:
            base._flag(self, "error", True)
            self.cb(None, str(e))
            return
        base._flag(self, "error", False)
        self.setText(self.fmt(v))
        if v != self.value:
            self.value = v
            self.cb(v, "")


def _grid():
    g = QtWidgets.QGridLayout()
    g.setContentsMargins(0, 6, 0, 2)
    g.setHorizontalSpacing(8)
    g.setVerticalSpacing(6)
    g.setColumnStretch(1, 1)
    return g


# ============================================================ the view
class DesignView(QtCore.QObject):
    def __init__(self, app, font):
        super().__init__()
        self.app = app
        self.ui_font = QtGui.QFont(font)
        self.ui_font.setPixelSize(12)
        self.files, self.cache, self.types, self.spans = [], {}, {}, {}
        self.luts = {"n": None, "p": None}
        self.states = {}
        self.VDD, self.CL, self.Cc, self.rz, self.lock = None, 1e-12, 0.5e-12, "none", True
        self.ti, self.sel, self.ev = 0, None, None
        self._pending = False
        self._filling = False
        self._flash = ""
        self.side = self._build_side()
        self.editor = self._build_editor(font)
        self.topo_changed(0)

    @property
    def topo(self):
        return TOPOLOGIES[self.ti]

    # ------------------------------------------------ side bar
    def _build_side(self):
        side = QtWidgets.QScrollArea(objectName="sidebar")
        side.setWidgetResizable(True)
        side.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        side.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QtWidgets.QWidget(objectName="sidebarInner")
        lay = QtWidgets.QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(QtWidgets.QLabel("CIRCUIT DESIGNER", objectName="sideTitle"))

        tech = base.Section("Technology")
        g = _grid()
        self.cbN, self.cbP = QtWidgets.QComboBox(), QtWidgets.QComboBox()
        for r, (name, cb) in enumerate((("NMOS LUT", self.cbN), ("PMOS LUT", self.cbP))):
            cb.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(10)
            cb.currentIndexChanged.connect(self.lut_changed)
            g.addWidget(QtWidgets.QLabel(name, objectName="paramName"), r, 0)
            g.addWidget(cb, r, 1)
        tech.inner.addLayout(g)
        self.tinfo = QtWidgets.QLabel("Open LUTs in the explorer (+ tab or Ctrl+O).", objectName="hint")
        self.tinfo.setWordWrap(True)
        tech.inner.addWidget(self.tinfo)
        lay.addWidget(tech)

        circ = base.Section("Circuit")
        self.title_lbl = QtWidgets.QLabel(objectName="paramName")
        self.title_lbl.setWordWrap(True)
        circ.inner.addWidget(self.title_lbl)
        self.notes = QtWidgets.QLabel(objectName="hint")
        self.notes.setWordWrap(True)
        circ.inner.addWidget(self.notes)
        g = _grid()
        self.cbPol = QtWidgets.QComboBox()
        self.cbPol.currentIndexChanged.connect(self._pol_changed)
        self.eVDD = ValueEdit(lambda v: _eng(v) + "V", base.parse_value, lambda v, e: self._ctx("VDD", v, e))
        self.eCL = ValueEdit(lambda v: _eng(v) + "F", base.parse_value, lambda v, e: self._ctx("CL", v, e))
        self.eCc = ValueEdit(lambda v: _eng(v) + "F", base.parse_value, lambda v, e: self._ctx("Cc", v, e))
        self.cbRz = QtWidgets.QComboBox()
        for text, data in (("none", "none"), ("1/gm6 (zero → ∞)", "1/gm6"), ("cancel p2", "cancel")):
            self.cbRz.addItem(text, data)
        self.cbRz.currentIndexChanged.connect(self._rz_changed)
        self.cbVar = QtWidgets.QComboBox()
        self.cbVar.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cbVar.setMinimumContentsLength(16)
        self.cbVar.setToolTip("Fully differential, or single-ended with a wide-swing cascode mirror")
        self.cbVar.currentIndexChanged.connect(self._variant_changed)
        self.ctx_rows = {}
        for r, (name, w) in enumerate((("Polarity", self.cbPol), ("Output", self.cbVar), ("VDD", self.eVDD),
                                       ("Load CL", self.eCL), ("Miller Cc", self.eCc),
                                       ("Nulling Rz", self.cbRz))):
            lb = QtWidgets.QLabel(name, objectName="paramName")
            g.addWidget(lb, r, 0)
            g.addWidget(w, r, 1, alignment=Qt.AlignmentFlag.AlignRight)
            self.ctx_rows[name] = (lb, w)
        circ.inner.addLayout(g)
        self.lockBox = QtWidgets.QCheckBox("Apply topology constraints")
        self.lockBox.setChecked(True)
        self.lockBox.setToolTip("On: IDs follow KCL, diode VDS = VGS, VDS set by stacked gates or by\n"
                                "VDD are computed (shown in italics). Off: every value is free and the\n"
                                "constraints are listed as checks under Performance.")
        self.lockBox.toggled.connect(self._lock_changed)
        circ.inner.addWidget(self.lockBox)
        self.varW = QtWidgets.QWidget()
        self.varG = _grid()
        self.varW.setLayout(self.varG)
        circ.inner.addWidget(self.varW)
        self.var_edits = {}
        reset = QtWidgets.QPushButton("Reset this circuit", objectName="flat")
        reset.setToolTip("Back to the default bias points for this topology")
        reset.clicked.connect(self.reset)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 6, 0, 0)
        row.addWidget(reset)
        row.addStretch(1)
        circ.inner.addLayout(row)
        lay.addWidget(circ)

        dev = base.Section("Selected device")
        self.dev_lbl = QtWidgets.QLabel("Pick a row in the table or a device in the schematic.",
                                        objectName="info")
        self.dev_lbl.setWordWrap(True)
        dev.inner.addWidget(self.dev_lbl)
        self.pG = base.Param("gm/Id  (S/A)", lambda v: f"{v:.4g}", base.parse_value,
                             quant=lambda v: round(v, 2), clamp=False)
        self.pL = base.Param("L", base.fmt_length, base.parse_length_um,
                             quant=lambda v: round(v * 1e3) / 1e3, hint="bare number = µm")
        self.pI = base.Param("ID", lambda v: _eng(v) + "A", base.parse_value, log=True, clamp=False,
                             quant=lambda v: float(f"{v:.3g}"))
        self.pV = base.Param("VDS", lambda v: _eng(v) + "V", base.parse_value,
                             quant=lambda v: round(v, 3))
        self.pI.set_range(*base.ID_RANGE)
        self.params = {"gmid": self.pG, "L": self.pL, "ID": self.pI, "VDS": self.pV}
        for field, p in self.params.items():
            dev.inner.addWidget(p)
            p.changed.connect(lambda f=field: self._param(f))
            p.error.connect(self.flash)
        self.dev_note = QtWidgets.QLabel(objectName="hint")
        self.dev_note.setWordWrap(True)
        dev.inner.addWidget(self.dev_note)
        lay.addWidget(dev)

        perf = base.Section("Performance")
        self.mtable = QtWidgets.QTableWidget(0, 2)
        t = self.mtable
        t.horizontalHeader().setVisible(False)
        t.verticalHeader().setVisible(False)
        t.setShowGrid(False)
        t.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        t.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        t.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        t.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        t.verticalHeader().setDefaultSectionSize(22)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.setWordWrap(False)
        perf.inner.addWidget(t)
        copy = QtWidgets.QPushButton("Copy results")
        copy.setToolTip("Ctrl+Shift+C: device table and performance as text")
        copy.clicked.connect(self.copy_results)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(copy)
        row.addStretch(1)
        perf.inner.addLayout(row)
        self.checks = QtWidgets.QLabel(objectName="hint")
        self.checks.setWordWrap(True)
        perf.inner.insertWidget(1, self.checks)
        self.msg = QtWidgets.QLabel(objectName="err")
        self.msg.setWordWrap(True)
        perf.inner.addWidget(self.msg)
        lay.addWidget(perf)
        lay.addStretch(1)
        side.setWidget(inner)
        return side

    # ------------------------------------------------ editor
    def _build_editor(self, font):
        ed = QtWidgets.QWidget(objectName="editor")
        lay = QtWidgets.QVBoxLayout(ed)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        strip = QtWidgets.QWidget(objectName="tabStrip")
        sl = QtWidgets.QHBoxLayout(strip)
        sl.setContentsMargins(0, 0, 0, 0)
        self.tabs = QtWidgets.QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        for t in TOPOLOGIES:
            i = self.tabs.addTab(t.short)
            self.tabs.setTabToolTip(i, t.title)
        self.tabs.currentChanged.connect(self.topo_changed)
        sl.addWidget(self.tabs)
        sl.addStretch(1)
        lay.addWidget(strip)
        self.crumbs = QtWidgets.QLabel(objectName="crumbs")
        self.crumbs.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        lay.addWidget(self.crumbs)

        split = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(4)
        top = QtWidgets.QWidget()
        tl = QtWidgets.QHBoxLayout(top)
        tl.setContentsMargins(8, 4, 8, 4)
        tl.setSpacing(8)
        card = QtWidgets.QFrame(objectName="card")
        cl = QtWidgets.QVBoxLayout(card)
        cl.setContentsMargins(6, 6, 6, 4)
        self.sch = Schematic(font)
        self.sch.picked.connect(self.select)
        cl.addWidget(self.sch, 1)
        foot = QtWidgets.QHBoxLayout()
        self.sch_title = QtWidgets.QLabel(objectName="cardTitle")
        foot.addWidget(self.sch_title)
        foot.addStretch(1)
        foot.addWidget(QtWidgets.QLabel("click a device to select it", objectName="hint"))
        cl.addLayout(foot)
        tl.addWidget(card, 3)
        plots = QtWidgets.QVBoxLayout()
        plots.setSpacing(8)
        tl.addLayout(plots, 2)
        spec = [("iout", "Output current vs Vout", "Iout", "V", "A", False, False, "Vout"),
                ("rout", "Output resistance vs Vout", "Rout", "V", "Ω", False, True, "Vout"),
                ("mag", "Open-loop gain", "|A|", "Hz", " dB", True, False, "f"),
                ("ph", "Open-loop phase", "phase", "Hz", "°", True, False, "f"),
                ("gm", "Gm = gm1n + gm1p vs input CM", "Gm", "V", "S", False, False, "Vicm")]
        self.cards = {}
        for k, title, yn, xu, yu, lx, ly, xn in spec:
            c = base.PlotCard(k, title, yn, xu, yu, logx=lx, logy=ly)
            c.xname = xn
            c.pi.setLabel("bottom", xn, color=C["muted"])
            plots.addWidget(c, 1)
            self.cards[k] = c
        gc = self.cards["gm"]                           # Gm plus each pair's share, dashed
        leg = gc.pi.addLegend(labelTextColor=C["muted"], labelTextSize="8pt", colCount=2)
        leg.anchor(itemPos=(0.5, 1), parentPos=(0.5, 1), offset=(0, -2))   # bottom centre: both pairs on
        self.gm_parts = {}
        for k, (col, name) in GM_PARTS.items():
            self.gm_parts[k] = gc.pi.plot([], [], pen=pg.mkPen(col, width=1.3, style=Qt.PenStyle.DashLine),
                                          name=name, connect="finite", antialias=True)
        split.addWidget(top)
        self.split = split

        hold = QtWidgets.QWidget()
        hl = QtWidgets.QVBoxLayout(hold)
        hl.setContentsMargins(8, 4, 8, 8)
        hl.setSpacing(4)
        hint = QtWidgets.QLabel("Double-click a gm/Id, L, ID or VDS cell to type a value (20u, 1.5m, 100n …). "
                                "Italic cells are set by the topology.", objectName="hint")
        hl.addWidget(hint)
        self.table = QtWidgets.QTableWidget(0, len(COLS), objectName="devTable")
        t = self.table
        t.setHorizontalHeaderLabels(COLS)
        for c, tip in HEAD_TIPS.items():
            t.horizontalHeaderItem(c).setToolTip(tip)
        t.verticalHeader().setVisible(False)
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
                          | QtWidgets.QAbstractItemView.EditTrigger.EditKeyPressed
                          | QtWidgets.QAbstractItemView.EditTrigger.AnyKeyPressed)
        t.verticalHeader().setDefaultSectionSize(24)
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hh.resizeSection(1, 130)
        hh.setStretchLastSection(True)
        t.setTextElideMode(Qt.TextElideMode.ElideRight)
        t.horizontalHeader().setHighlightSections(False)
        t.itemChanged.connect(self._edited)
        t.itemSelectionChanged.connect(self._row_selected)
        hl.addWidget(t, 1)
        split.addWidget(hold)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        return ed

    # ------------------------------------------------ LUTs
    def set_files(self, files):
        self.files = list(files)
        for _, p in self.files:
            if p not in self.types:
                self.types[p] = lut_type(p)
        for cb, want in ((self.cbN, "nmos"), (self.cbP, "pmos")):
            cur = cb.currentData()
            cb.blockSignals(True)
            cb.clear()
            cb.addItem("— none —", None)
            for label, p in self.files:
                t = self.types[p]
                cb.addItem(label + (f"  ({t})" if t else ""), str(p))
                cb.setItemData(cb.count() - 1, str(p), Qt.ItemDataRole.ToolTipRole)
            idx = cb.findData(cur) if cur else -1
            if idx < 0:
                idx = next((i + 1 for i, (_, p) in enumerate(self.files) if self.types[p] == want), 0)
            cb.setCurrentIndex(idx)
            cb.blockSignals(False)
        self.lut_changed()

    def _load(self, path):
        if path in self.cache:
            return self.cache[path]
        try:
            lut = load_lut(path)
            for k in ("ID", "GM", "GDS", "L", "VGS", "VDS", "W"):
                if k not in lut:
                    raise KeyError(f"missing '{k}'")
            d = DesignLUT(lut)
        except Exception as e:
            self.flash(f"Could not load {Path(path).name}: {e}")
            return None
        self.cache[path] = d
        return d

    def lut_changed(self, *_):
        for t, cb in (("n", self.cbN), ("p", self.cbP)):
            path = cb.currentData()
            self.luts[t] = self._load(path) if path else None
        loaded = [l for l in self.luts.values() if l is not None]
        if loaded and self.VDD is None:
            self.VDD = min(l.vmax for l in loaded)
            self.eVDD.set(self.VDD)
        info = []
        for t in ("n", "p"):
            l = self.luts[t]
            if l is None:
                info.append(f"{NAME[t]}: none")
                continue
            if l.type and l.type[0] != t:
                info.append(f"<span style='color:{WARN}'>{NAME[t]}: this LUT says {l.type.upper()}</span>")
            info.append(f"{NAME[t]}: L {base.fmt_length(l.L[0])}–{base.fmt_length(l.L[-1])}, "
                        f"VDS ≤ {l.vmax:g} V" + (", noise" if l.has_n else "") + ("" if l.has_c else ", no caps"))
        self.tinfo.setText("<br>".join(info) if loaded else "Open LUTs in the explorer (+ tab or Ctrl+O).")
        self._show_device()
        self.schedule()

    def state(self):
        k = self.topo.key
        if k not in self.states:
            if not any(self.luts.values()):
                return None
            self.states[k] = default_state(self.topo, self.luts, self.VDD or 1.0)
        return self.states[k]

    def span(self, lut):
        if id(lut) not in self.spans:
            self.spans[id(lut)] = lut.gmid_span()
        return self.spans[id(lut)]

    # ------------------------------------------------ topology / context
    def topo_changed(self, i):
        self.ti = i
        topo = self.topo
        st = self.state()
        self.cbPol.blockSignals(True)
        self.cbPol.clear()
        self.cbPol.addItems(list(topo.pol_names))
        self.cbPol.setCurrentIndex(1 if st and st["pol"] == "p" and len(topo.pol_names) > 1 else 0)
        self.cbPol.setEnabled(len(topo.pol_names) > 1)
        self.cbPol.blockSignals(False)
        ota = topo.family == "ota"
        self.ctx_rows["Polarity"][0].setText("Input pair" if ota else "Mirror type")
        self.cbVar.blockSignals(True)
        self.cbVar.clear()
        for k, label in topo.variants:
            self.cbVar.addItem(label, k)
        if st and topo.variants:
            self.cbVar.setCurrentIndex(max(self.cbVar.findData(st["variant"]), 0))
        self.cbVar.blockSignals(False)
        self._texts()
        self.ctx_rows["Output"][0].setText(topo.variant_label)
        self.cbVar.setToolTip(topo.variant_tip)
        for name, show in (("Output", bool(topo.variants)), ("Load CL", ota),
                           ("Miller Cc", topo.key == "twostage"), ("Nulling Rz", topo.key == "twostage")):
            for w in self.ctx_rows[name]:
                w.setVisible(show)
        self.eCL.set(self.CL)
        self.eCc.set(self.Cc)
        self._build_vars()
        for k in ("iout", "rout"):
            self.cards[k].setVisible(not ota)
        for k in ("mag", "ph"):
            self.cards[k].setVisible(ota)
        self.cards["gm"].setVisible(topo.key == "r2r")
        for c in self.cards.values():
            c.follow = True
        self._build_rows()
        self._size_table()
        self.sel = None
        self.table.selectRow(0)
        if self.sel is None:
            self.select(self.devs()[0].key)
        self.schedule()

    def _size_table(self):
        want = 24 * len(self.devs()) + 30 + 34 + 18
        total = sum(self.split.sizes()) or 760
        self.split.setSizes([max(total - want, 300), want])

    def _build_vars(self):
        while self.varG.count():
            w = self.varG.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        self.var_edits, self.var_labels = {}, {}
        self.varG.addWidget(QtWidgets.QLabel("Branch currents", objectName="hint"), 0, 0, 1, 2)
        for r, v in enumerate(self.topo.vars, 1):
            e = ValueEdit(lambda x: _eng(x) + "A", base.parse_value,
                          lambda x, err, v=v: self._var(v, x, err))
            lbl = QtWidgets.QLabel(v, objectName="paramName")
            self.varG.addWidget(lbl, r, 0)
            self.varG.addWidget(e, r, 1, alignment=Qt.AlignmentFlag.AlignRight)
            self.var_edits[v], self.var_labels[v] = e, lbl
        self.varW.setVisible(self.lock)

    def _var(self, v, x, err):
        st = self.state()
        if err or st is None:
            self.flash(f"{v}: {err}")
            return
        st["vars"][v] = x
        self.schedule()

    def _ctx(self, name, v, err):
        if err:
            self.flash(f"{name}: {err}")
            return
        setattr(self, name, v)
        self.schedule()

    def _rz_changed(self, _):
        self.rz = self.cbRz.currentData()
        self.schedule()

    def devs(self):
        """Transistors of the current build."""
        return self.topo.devices(self.variant())

    def label(self, key):
        return next((d.label for d in self.topo.all_devs() if d.key == key), key)

    def variant(self):
        st = self.state()
        return st.get("variant") if st else (self.topo.variants[0][0] if self.topo.variants else None)

    def _texts(self):
        v, topo = self.variant(), self.topo
        self.title_lbl.setText(f"<b>{topo.title_for(v)}</b>")
        self.notes.setText(topo.notes_for(v))
        self.sch_title.setText(topo.title_for(v))

    def _variant_changed(self, _):
        st = self.state()
        if st is not None and self.cbVar.currentData():
            old = [d.key for d in self.devs()]
            st["variant"] = self.cbVar.currentData()
            self._texts()
            if [d.key for d in self.devs()] != old:
                if self.lock:
                    sync_vars(self.topo, st)
                self._build_rows()
                self._size_table()
                if self.sel not in [d.key for d in self.devs()]:
                    self.sel = None
                    self.select(self.devs()[0].key)
            self.schedule()

    def _pol_changed(self, i):
        st = self.state()
        if st is not None:
            st["pol"] = "p" if i == 1 else "n"
            self._show_device()
            self.schedule()

    def _lock_changed(self, on):
        self.lock = on
        if on:
            for k, st in self.states.items():
                sync_vars(next(t for t in TOPOLOGIES if t.key == k), st)
        self.varW.setVisible(on)
        self.schedule()

    def reset(self):
        if self.topo.key in self.states:
            old = self.states.pop(self.topo.key)
            st = self.state()
            if st is not None:
                st["pol"], st["variant"] = old["pol"], old.get("variant")
        self.schedule()

    # ------------------------------------------------ device selection / editing
    def _build_rows(self):
        t = self.table
        self._filling = True
        t.clearContents()
        t.setRowCount(len(self.devs()))
        for r, d in enumerate(self.devs()):
            for c in range(len(COLS)):
                it = QtWidgets.QTableWidgetItem()
                if c >= 3:
                    it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                t.setItem(r, c, it)
            t.item(r, 0).setText(d.label + (f"  ×{d.n}" if d.n > 1 else ""))
            t.item(r, 1).setText(self.topo.role(d, self.variant()))
        self._filling = False

    def _row_selected(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        if rows:
            r = min(rows)
            if r < len(self.devs()) and self.devs()[r].key != self.sel:
                self.select(self.devs()[r].key)

    def select(self, key):
        self.sel = key
        r = next((i for i, d in enumerate(self.devs()) if d.key == key), None)
        if r is not None and {i.row() for i in self.table.selectedIndexes()} != {r}:
            self.table.blockSignals(True)
            self.table.selectRow(r)
            self.table.blockSignals(False)
        self._show_device()
        self._draw_schematic()
        self._publish()

    def _show_device(self):
        st = self.state()
        d = next((d for d in self.devs() if d.key == self.sel), None)
        if st is None or d is None:
            for p in self.params.values():
                p.setEnabled(False)
            return
        pol = st["pol"]
        t = pol if d.kind == "in" else ("p" if pol == "n" else "n")
        lut = self.luts.get(t)
        s = st["dev"][d.key]
        self.dev_lbl.setText(f"<b style='color:{C['fg']}'>{d.label}</b> · {self.topo.role(d, self.variant())}<br>"
                             f"{NAME[t]}" + (f" · matched ×{d.n}" if d.n > 1 else "")
                             + (f" · ID = {d.cur_text()}" if self.lock else ""))
        vg, vd = ("VSG", "VSD") if t == "p" else ("VGS", "VDS")
        self.pV.set_name(vd)
        if lut is not None:
            self.pL.set_range(float(lut.L[0]), float(lut.L[-1]))
            self.pG.set_range(*self.span(lut))
            vpos = lut.VDS[lut.VDS > 0]
            self.pV.set_range(float(vpos[0]), float(vpos[-1]))
        for f, p in self.params.items():
            p.setEnabled(lut is not None)
            p.set(s[f], notify=False)
        row = self.ev.rows.get(d.key) if self.ev else None
        rule = row["vds_rule"] if row else None
        grule = row["gmid_rule"] if row else None
        if rule:
            self.pV.setEnabled(False)
        if grule:
            self.pG.setEnabled(False)
        notes = []
        if rule:
            notes.append(f"{vd} is set by the circuit: {rule}.")
        if grule:
            notes.append(f"gm/Id is set by the circuit: {grule}.")
        if d.triode:
            notes.append(f"Biased in triode on purpose: {vd} below Vdsat is expected.")
        if lut is None:
            notes.append(f"Select a {NAME[t]} LUT under Technology.")
        elif row and row["err"]:
            notes.append(f"<span style='color:{C['error']}'>{row['err']}</span>")
        self.dev_note.setText("<br>".join(notes))

    def _apply(self, key, field, v):
        st = self.state()
        if st is None:
            return
        if field == "ID" and self.lock:
            err = set_current(self.topo, st, key, v)
            if err:
                self.flash(err)
                self._show_device()
                return
        st["dev"][key][field] = v
        self.schedule()

    def _param(self, field):
        if self.sel is not None:
            self._apply(self.sel, field, self.params[field].value)

    def _edited(self, item):
        if self._filling:
            return
        r, c = item.row(), item.column()
        field = EDIT.get(c)
        if field is None or r >= len(self.devs()):
            return
        key = self.devs()[r].key
        try:
            v = FIELD_PARSE[field](item.text())
            if v <= 0:
                raise ValueError("must be positive")
        except ValueError as e:
            self.flash(f"{self.label(key)} {COLS[c]}: {e}")
            self.schedule()
            return
        self._apply(key, field, v)

    # ------------------------------------------------ compute + draw
    def schedule(self):
        if not self._pending:
            self._pending = True
            QtCore.QTimer.singleShot(0, self.refresh)

    def ctx(self):
        return {"VDD": self.VDD or 1.0, "CL": self.CL, "Cc": self.Cc, "Rz": self.rz}

    def refresh(self):
        self._pending = False
        st = self.state()
        if st is None:
            self.ev = None
            self._fill_table()
            self._fill_metrics()
            for c in self.cards.values():
                c.plot([], [], err="load an NMOS and a PMOS LUT")
            self.crumbs.setText(f"{self.topo.short}  ›  no LUT loaded")
            self._draw_schematic()
            self._publish()
            return
        self.ev = evaluate(self.topo, st, self.luts, self.ctx(), self.lock)
        self._fill_table()
        self._fill_metrics()
        self._plots()
        used = {v for d in self.devs() for v in d.cur}
        for v, e in self.var_edits.items():
            e.set(st["vars"][v])
            e.setVisible(v in used)              # e.g. no Ib with the resistor-biased mirror
            self.var_labels[v].setVisible(v in used)
        self._show_device()
        self._draw_schematic()
        self._crumbs()
        self._publish()

    def _draw_schematic(self):
        st = self.state()
        sizes = {}
        if self.ev:
            sizes = {k: (r["op"]["W"], r["op"]["L"]) for k, r in self.ev.rows.items() if r["op"]}
        self.sch.show_circuit(self.topo.key, st["pol"] if st else "n", sizes, self.sel, self.variant())

    def _fill_table(self):
        t, ev, st = self.table, self.ev, self.state()
        self._filling = True
        italic = QtGui.QFont(t.font())
        italic.setItalic(True)
        edit_bg = QtGui.QBrush(QtGui.QColor("#2a2d2e"))
        none_bg = QtGui.QBrush(Qt.BrushStyle.NoBrush)
        for r, d in enumerate(self.devs()):
            row = ev.rows.get(d.key) if ev else None
            s = st["dev"][d.key] if st else None
            op = row["op"] if row else None
            ptype = row["type"] if row else ("n" if d.kind == "in" else "p")
            vals = ["", "", NAME[ptype]]
            if s:
                vals += [FIELD_FMT[f](s[f]) for f in ("gmid", "L", "ID", "VDS")]
            else:
                vals += ["—"] * 4
            if op:
                vdsat = op["VDSAT"]
                vals += [fmt(op["VGS"], "V"), fmt(vdsat, "V"), fmt(op["VDS"] - vdsat, "V"),
                         base.fmt_length(op["W"]), f"{op['W'] / op['L']:.3g}", fmt(op["GM"], "S"),
                         fmt(op["RO"], "Ω"), f"{op['A0']:.1f}", fmt(op.get("FT"), "Hz"),
                         fmt(op.get("CGG"), "F")]
            else:
                vals += ["—"] * (len(COLS) - 7)
            for c in range(2, len(COLS)):
                it = t.item(r, c)
                if it.text() != vals[c]:
                    it.setText(vals[c])
            # editability and look
            for c, field in EDIT.items():
                it = t.item(r, c)
                derived = row is not None and (row["vds_rule"] if field == "VDS" else
                                               row["gmid_rule"] if field == "gmid" else None)
                fl = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                if not derived:
                    fl |= Qt.ItemFlag.ItemIsEditable
                it.setFlags(fl)
                it.setFont(italic if derived else t.font())
                it.setForeground(QtGui.QColor(C["muted"] if derived else C["fg_hi"]))
                it.setBackground(none_bg if derived else edit_bg)
                tip = f"Set by the topology: {derived}" if derived else "Double-click to edit"
                if field == "ID" and self.lock:
                    tip = f"ID = {d.cur_text()} (KCL); editing it moves {d.owner}"
                it.setToolTip(tip)
            for c in [0, 1, 2] + list(range(7, len(COLS))):
                t.item(r, c).setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            name = t.item(r, 0)
            err = row["err"] if row else None
            name.setForeground(QtGui.QColor(C["error"] if err else C["fg_hi"]))
            role = self.topo.role(d, self.variant())
            if t.item(r, 1).text() != role:
                t.item(r, 1).setText(role)
            name.setToolTip(err or role)
            for c in range(7, len(COLS)):
                t.item(r, c).setToolTip(err or "")
            m = t.item(r, 9)
            if op:
                marg = op["VDS"] - op["VDSAT"]
                if d.triode:
                    m.setForeground(QtGui.QColor(C["muted"]))
                    m.setToolTip("Triode on purpose (Sooch bias): VDS < Vdsat is expected")
                else:
                    m.setForeground(QtGui.QColor(C["error"] if marg < 0 else WARN if marg < 0.05 else C["fg"]))
            for c in (1, 2, 7, 8, 10, 11, 12, 13, 14, 15, 16):
                t.item(r, c).setForeground(QtGui.QColor(C["muted"] if c in (1, 2) else C["fg"]))
        self._filling = False

    def _fill_metrics(self):
        t = self.mtable
        rows = self.ev.metrics.rows if self.ev and self.ev.ok else []
        t.clearSpans()
        t.setRowCount(len(rows))
        bold = QtGui.QFont(t.font())
        bold.setBold(True)
        for i, (name, text, lvl, tip) in enumerate(rows):
            a, b = QtWidgets.QTableWidgetItem(), QtWidgets.QTableWidgetItem()
            if name is None:
                a.setText(text.upper())
                a.setFont(bold)
                a.setForeground(QtGui.QColor(C["head"]))
                t.setItem(i, 0, a)
                t.setItem(i, 1, b)
                t.setSpan(i, 0, 1, 2)
                continue
            color = C["error"] if lvl == "err" else WARN if lvl == "warn" else None
            a.setText(name)
            a.setFont(self.ui_font)
            a.setForeground(QtGui.QColor(C["muted"]))
            b.setText(text)
            b.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            b.setForeground(QtGui.QColor(color or C["fg_hi"]))
            for it in (a, b):
                it.setToolTip(tip or f"{name}: {text}")
            t.setItem(i, 0, a)
            t.setItem(i, 1, b)
        t.setFixedHeight(max(1, len(rows)) * t.verticalHeader().defaultSectionSize() + 4)
        checks = self.ev.checks if self.ev else []
        self.checks.setText("<br>".join(f"<span style='color:{WARN}'>⚠ {x}</span>" for x, _ in checks)
                            if checks else "")
        self.checks.setVisible(bool(checks))

    def _plots(self):
        ev = self.ev
        P = ev.plot if ev and ev.ok else None
        bad = [k for k, r in ev.rows.items() if r["err"]] if ev else []
        err = f"cannot size {', '.join(self.label(k) for k in bad)} (see the table)" if bad else (ev.err if ev else "") or "no data"
        if self.topo.family == "mirror":
            ci, cr = self.cards["iout"], self.cards["rout"]
            if P is None:
                ci.plot([], [], err=err)
                cr.plot([], [], err=err)
            else:
                ci.plot(P["x"], P["i"], P["xop"], P["iop"],
                        f"{fmt(P['iop'], 'A')} @ Vout = {fmt(P['xop'], 'V')}", zero=True)
                cr.plot(P["x"], P["r"], P["xop"], P["rop"], f"Rout = {fmt(P['rop'], 'Ω')}")
                for c in (ci, cr):
                    c.xspan = (float(np.min(P["x"])), float(np.max(P["x"])))
        else:
            cm, cp = self.cards["mag"], self.cards["ph"]
            if P is None:
                cm.plot([], [], err=err)
                cp.plot([], [], err=err)
            else:
                f, fu = P["f"], P["fu"]
                phu = float(np.interp(math.log10(fu), np.log10(f), P["ph"])) if np.isfinite(fu) else np.nan
                cm.plot(f, P["mag"], fu, 0.0 if np.isfinite(fu) else np.nan,
                        f"A0 = {P['a0db']:.1f} dB · fu = {fmt(fu, 'Hz')}")
                cp.plot(f, P["ph"], fu, phu, f"PM = {P['pm']:.1f}°" if np.isfinite(P["pm"]) else "no 0 dB crossing")
                for c in (cm, cp):
                    c.xspan = (float(f[0]), float(f[-1]))
                    if np.isfinite(fu):
                        c.vline.setValue(math.log10(fu))       # log-x view coordinates
            cg, G = self.cards["gm"], (P or {}).get("gm")
            if self.topo.key == "r2r":
                if G is None:
                    cg.plot([], [], err=err)
                    for it in self.gm_parts.values():
                        it.setData([], [])
                else:
                    cg.plot(G["x"], G["G"], G["xop"], G["yop"],
                            f"Gm = {fmt(G['yop'], 'S')} @ Vicm = {fmt(G['xop'], 'V')}", zero=True)
                    for k, it in self.gm_parts.items():
                        it.setData(G["x"], G[k])
                    cg.xspan = (float(G["x"][0]), float(G["x"][-1]))
        for c in self.cards.values():
            if c.follow and c.xspan:
                c.reset_x()
            c.step(snap=True)

    def _crumbs(self):
        st, ev, topo = self.state(), self.ev, self.topo
        parts = [topo.short, topo.pol_names[1 if st["pol"] == "p" else 0]]
        if topo.variants:
            parts.append(dict(topo.variants)[st["variant"]])
        parts.append(f"VDD = {fmt(self.VDD, 'V')}")
        get = lambda name: next((txt for n, txt, _, _ in ev.metrics.rows if n == name), None)
        if ev.ok and ev.plot:
            P = ev.plot
            if topo.family == "mirror":
                parts += [f"Iout = {fmt(P['iop'], 'A')} ({get('Mirror error')})", f"Rout = {fmt(P['rop'], 'Ω')}"]
            else:
                parts += [f"A0 = {P['a0db']:.1f} dB", f"fu = {fmt(P['fu'], 'Hz')}",
                          f"PM = {P['pm']:.1f}°" if np.isfinite(P["pm"]) else "PM —", f"P = {get('Power')}"]
        elif ev.err:
            parts.append(ev.err)
        self.crumbs.setText("  ›  ".join(parts))

    def flash(self, text):
        self._flash = text
        self.msg.setText(text)
        self._publish()

    def _publish(self):
        """Status bar + error label, only while this view is showing."""
        ev = self.ev
        err = self._flash or (ev.err if ev else "")
        self._flash = ""
        self.msg.setText(err)
        if getattr(self.app, "view", 1) != 1:
            return
        a = self.app
        base._flag(a.statusBar(), "error", bool(err))
        a.status_msg.setText(err or ("Load an NMOS and a PMOS LUT to start." if not any(self.luts.values()) else ""))
        op = ev.rows.get(self.sel, {}).get("op") if ev else None
        a.status_op.setText(f"{self.label(self.sel)}: VGS = {op['VGS'] * 1e3:.1f} mV   W = {base.fmt_length(op['W'])}"
                            if op else "")
        a.status_dev.setText("  ".join(f"{NAME[t]} {Path(self.cbN.currentData() if t == 'n' else self.cbP.currentData()).stem}"
                                       for t in ("n", "p") if self.luts[t] is not None))

    def copy_results(self):
        st, ev, topo = self.state(), self.ev, self.topo
        if st is None or ev is None:
            return
        lines = [f"{topo.title_for(st.get('variant'))}  ({topo.pol_names[1 if st['pol'] == 'p' else 0]})",
                 f"VDD = {fmt(self.VDD, 'V')}" + (f", CL = {fmt(self.CL, 'F')}" if topo.family == "ota" else "")
                 + (f", Cc = {fmt(self.Cc, 'F')}, Rz: {self.rz}" if topo.key == "twostage" else "")
                 + (", topology constraints on" if self.lock else ", free bias points"), ""]
        t = self.table
        cols = [c for c in range(len(COLS)) if c != 1]
        cells = [[COLS[c] for c in cols]] + [[t.item(r, c).text() for c in cols] for r in range(t.rowCount())]
        widths = [max(len(row[i]) for row in cells) for i in range(len(cols))]
        lines += ["  ".join(x.ljust(w) for x, w in zip(row, widths)) for row in cells]
        if ev.checks:
            lines += ["", "Topology checks:"] + [f"  ! {x}" for x, _ in ev.checks]
        if ev.ok:
            for name, text, _, _ in ev.metrics.rows:
                lines.append(f"\n[{text}]" if name is None else f"  {name:<26} {text}")
        else:
            lines.append(f"\n{ev.err}")
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))
        self.app.status_msg.setText("Results copied to the clipboard.")
