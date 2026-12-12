#!/usr/bin/env python3
"""
make_schematics.py -- circuit schematics of the five selfcheck test setups, drawn as SchemX files.

    python3 docs/make_schematics.py              write docs/schematics/<name>.schemx and export .png/.svg
    python3 docs/make_schematics.py --check      exit 1 when a file in docs/schematics is out of date
    python3 docs/make_schematics.py --no-export  only the .schemx files and the checks (no SchemX needed)

Options: --out DIR (default docs/schematics beside this script), --schemx CMD (else $SCHEMX, else `schemx`
on PATH; a command with arguments is split like a shell word list, e.g. "env -u WAYLAND_DISPLAY xvfb-run -a
schemx" on a machine without a display), --font FAMILY (default Google Sans when fontconfig lists it, else
Arial, which fontconfig resolves to an installed metric-compatible family such as Liberation Sans).

Schematics (netlists in examples/rc_check, setups and constants in hspicetool/selfcheck.py):

    rc_main  rc.sp      RC low-pass: main and Monte Carlo cases
    rc_hb    rc_hb.sp   RC low-pass with harmonic-balance source
    rc_lin   rc_lin.sp  RC two-port between 50 Ohm ports (.LIN)
    nf_lin   nf_lin.sp  resistive two-port for noise figure (.LIN noisecalc=1)
    osc_pn   osc_pn.sp  van der Pol LC oscillator for phase noise

Each schematic is a small description (DESCRIPTIONS: element, SchemX kind, netlist nodes, x position, label
side). The values shown are read from the netlist .param lines and the selfcheck.py setups and constants.
Checks, one PASS/FAIL line per schematic, then `PASS: 5 schematics written` or `FAIL: ...` (exit code 0
only on PASS):

  1. description against the netlist: element names, kinds, node pairs (order-insensitive for R, C, L;
     in netlist order for V, G and P, whose drawn polarity, current arrow or reference node depends on it);
     values against the .param values and the selfcheck constants (corner, sweeps, Monte Carlo expression,
     HB amplitude and tone, port impedance, oscillator parameters);
  2. geometry of the written .schemx file, with the pin positions of the SchemX model: every wire end on a
     pin or on another wire, every pin connected, no wire crossing, and the nets formed by wires and pins
     equal to the netlist nets (same element pins on the same nodes, ground symbols on node 0, node-name
     terminals on their node);
  3. text placement, estimated from the font metrics (Pillow) and the SchemX label rules: no label box
     overlaps another label, a symbol or a wire;
  4. export: each file exists and is non-empty, PNG at least MIN_PNG_PX wide, SchemX exit code 0 (the export
     loads the file just written), smallest text at least MIN_SLIDE_PT when the figure is scaled into a
     4.4 in x 3.3 in slide area.

Assumed tool: SchemX for Linux (Electron build, file format version 2) with the command-line export
`schemx --export out.png --scale 4 --margin 10 file.schemx` (also .svg with --outlines). The pin positions
and label rules below come from the SchemX sources linux/src/model/symbols.mjs (buildSymbol, elementGeometry,
analyzeConnectivity), document.mjs (elementTransform, the element and settings keys) and textengine.mjs
(layout: line height 1.22 x size, label anchoring). SchemX exports black on white.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from hspicetool import selfcheck as SC          # noqa: E402
from hspicetool.netlist import scan, unquote    # noqa: E402
from hspicetool.units import parse_eng, format_eng  # noqa: E402

OUT_DIR = os.path.join(HERE, "schematics")
NAMES = ("rc_main", "rc_hb", "rc_lin", "nf_lin", "osc_pn")
TITLES = {
    "rc_main": "RC low-pass: main and Monte Carlo cases",
    "rc_hb": "RC low-pass with harmonic-balance source",
    "rc_lin": "RC two-port between 50 Ω ports (.LIN)",
    "nf_lin": "Resistive two-port for noise figure (.LIN noisecalc=1)",
    "osc_pn": "Van der Pol LC oscillator for phase noise",
}
NETLISTS = {"rc_main": SC.NETLIST, "rc_hb": SC.HB_STEM + ".sp", "rc_lin": SC.LIN_STEM + ".sp",
            "nf_lin": SC.NF_STEM + ".sp", "osc_pn": SC.PN_STEM + ".sp"}

FONT_CHOICES = ("Google Sans", "Arial")
FONT_SIZE = 12.0                # pt (1 SchemX unit = 1 pt)
LINE_WIDTH = 1.5                # pt
DOT_RADIUS = 2.5
SCALE = 4                       # PNG export scale (4 x 72 = 288 dpi)
MARGIN = 10                     # export margin (pt)
MIN_PNG_PX = 1200
SLIDE_W_IN, SLIDE_H_IN = 4.4, 3.3   # figure beside a text column on a slide
MIN_SLIDE_PT = 10.0
UUID_NS = uuid.UUID("5d2c1f0e-7a3b-4c69-9d1e-2f6b8a4c3e10")   # fixed: element ids are stable across runs

# SchemX settings of every drawing: one symbol style set (zigzag resistor, four-hump inductor,
# standard capacitor with flat plates).
SETTINGS = {"lineWidth": LINE_WIDTH, "fontFamily": None, "fontSize": FONT_SIZE, "italic": False,
            "dotRadius": DOT_RADIUS, "mosStyle": "razavi", "resistorStyle": "zigzag", "inductorStyle": "humps4",
            "capStyle": "standard", "bottomPlate": "curved", "mosWeight": 1, "wireJumps": True}

# ------------------------------------------------------------------------- SchemX model (symbols.mjs)
TWO_PIN = ((0.0, -30.0), (0.0, 30.0))
# Local pin positions per kind (y down, origin = element position); ports are written with grounded=false.
PINS = {"resistor": TWO_PIN, "capacitor": TWO_PIN, "inductor": TWO_PIN, "vsource": TWO_PIN, "vac": TWO_PIN,
        "vccs": TWO_PIN, "port": TWO_PIN, "ground": ((0.0, 0.0),), "terminal": ((0.0, 0.0),), "text": ()}
# Local label anchor b.label per kind (zigzag resistor a = 6 -> 12; capacitor 'standard' half 10 -> 14;
# inductor 'humps4' r = 5 -> 5 + 7 = 12; terminal (-6, 0)).
LABEL_AT = {"resistor": (12.0, 0.0), "capacitor": (14.0, 0.0), "inductor": (12.0, 0.0), "vsource": (17.0, 0.0),
            "vac": (17.0, 0.0), "vccs": (18.0, 0.0), "port": (17.0, 0.0), "terminal": (-6.0, 0.0)}
# Local extent of the drawn symbol (leads included), for the label-overlap estimate.
BODY = {"resistor": (-6, -30, 6, 30), "capacitor": (-10, -30, 10, 30), "inductor": (-1, -30, 6, 30),
        "vsource": (-12, -30, 12, 30), "vac": (-12, -30, 12, 30), "vccs": (-14, -30, 14, 30),
        "port": (-12, -30, 12, 30), "ground": (-10, 0, 10, 18), "terminal": (-2.6, -2.6, 2.6, 2.6)}
LETTER = {"resistor": "r", "capacitor": "c", "inductor": "l", "vsource": "v", "vac": "v", "vccs": "g", "port": "p"}
ORDERED = set("vgp")            # netlist letters whose node order is drawn (polarity, arrow, port reference)
# Element keys and defaults of document.mjs newElement (all written, so the file is complete).
ELEMENT_DEFAULTS = {
    "rot": 0, "flip": False, "name": "", "value": "", "showName": True, "showValue": False, "labelOffset": [0, 0],
    "text": "", "width": 60, "height": 40, "plate": "flat", "dashed": False, "swapInputs": False, "fontSize": 0,
    "mark": "+", "rounded": False, "labelAbove": False, "differential": False, "gate": "and", "inputs": 2,
    "showQ": True, "showQbar": True, "bent": False, "hasSet": False, "hasReset": False, "activeLow": False,
    "core": False, "dots": 1, "clocked": False, "hysteresis": False, "grounded": False,
}
LINE_H = 1.22                   # textengine.mjs layout(): line height = 1.22 x size
SCRIPT = 0.7                    # textengine.mjs envSize(): script size factor
TOL = 0.01                      # geometry.mjs isClose / pointKey resolution


def transform(kind_pos_rot_flip, p):
    """document.mjs elementTransform: flip (x -> -x), then rotate by rot quarter turns, then translate."""
    (px, py), rot, flip = kind_pos_rot_flip
    x, y = p
    if flip:
        x = -x
    r = rot % 4
    if r == 1:
        x, y = -y, x
    elif r == 2:
        x, y = -x, -y
    elif r == 3:
        x, y = y, -x
    return (round(x + px, 3) + 0.0, round(y + py, 3) + 0.0)


def element_pins(e):
    pose = ((e["pos"][0], e["pos"][1]), e["rot"], e["flip"])
    return [transform(pose, p) for p in PINS[e["kind"]]]


# ------------------------------------------------------------------------- layout constants (pt, y down)
TOP, BOT = 0.0, 100.0           # signal rail and ground rail
YC = (TOP + BOT) / 2            # centre of shunt elements (pins at YC -+ 30, stubs to the rails)
TERM_UP = 20.0                  # node-name terminal: stub length above the signal rail
H_GAP = 8.0                     # gap between a horizontal element's zigzag and the description below it


@dataclass
class Part:
    name: str                   # netlist element name
    kind: str                   # SchemX kind
    nodes: tuple                # netlist nodes in netlist order
    x: float                    # shunt: x of the element; series: centre between its pins on the signal rail
    series: bool = False
    side: str = "right"         # label side: right/left (shunt), above (series); descriptions follow it


@dataclass
class Description:
    key: str
    parts: list
    terminals: dict             # node name -> x of its terminal on the signal rail
    ground_x: float


DESCRIPTIONS = {
    "rc_main": Description("rc_main", [
        Part("vin", "vsource", ("in", "0"), 0, side="left"),
        Part("r1", "resistor", ("in", "out"), 80, series=True, side="above"),
        Part("c1", "capacitor", ("out", "0"), 160)], {"in": 20, "out": 140}, 80),
    "rc_hb": Description("rc_hb", [
        Part("vin", "vac", ("in", "0"), 0, side="left"),
        Part("r1", "resistor", ("in", "out"), 80, series=True, side="above"),
        Part("c1", "capacitor", ("out", "0"), 160)], {"in": 20, "out": 140}, 80),
    "rc_lin": Description("rc_lin", [
        Part("p1", "port", ("in", "0"), 0, side="left"),
        Part("r1", "resistor", ("in", "out"), 80, series=True, side="above"),
        Part("c1", "capacitor", ("out", "0"), 160),
        Part("p2", "port", ("out", "0"), 240)], {"in": 20, "out": 140}, 80),
    "nf_lin": Description("nf_lin", [
        Part("p1", "port", ("in", "0"), 0, side="left"),
        Part("r1", "resistor", ("in", "out"), 80, series=True, side="above"),
        Part("r2", "resistor", ("out", "0"), 160),
        Part("p2", "port", ("out", "0"), 240)], {"in": 20, "out": 140}, 80),
    "osc_pn": Description("osc_pn", [
        Part("l1", "inductor", ("out", "0"), 0),
        Part("c1", "capacitor", ("out", "0"), 70),
        Part("r1", "resistor", ("out", "0"), 140),
        Part("g1", "vccs", ("out", "0"), 210)], {"out": 30}, 100),
}


class Mismatch(Exception):
    """A check failed; the message names the element or file."""


# ------------------------------------------------------------------------- netlist side
def norm_node(n):
    return "0" if n.lower() in ("0", "gnd", "gnd!", "ground", "!gnd") else n.lower()


def read_netlist(key):
    path = os.path.join(SC.EXAMPLE_DIR, NETLISTS[key])
    if not os.path.isfile(path):
        raise Mismatch("netlist %s not found" % path)
    return path, scan(path)


def compare_description(desc, nl):
    """Problems (list of str) between the description and the netlist: names, kinds, node pairs."""
    problems = []
    net = {i.name.lower(): i for i in nl.instances}
    drawn = {p.name.lower(): p for p in desc.parts}
    for name in sorted(set(net) - set(drawn)):
        problems.append("%s: in the netlist, not in the description" % name)
    for name in sorted(set(drawn) - set(net)):
        problems.append("%s: in the description, not in the netlist" % name)
    for name in sorted(set(net) & set(drawn)):
        inst, part = net[name], drawn[name]
        if LETTER.get(part.kind) != inst.letter:
            problems.append("%s: drawn as %s, netlist element letter %s" % (name, part.kind, inst.letter))
        got = tuple(norm_node(n) for n in part.nodes)
        want = tuple(norm_node(n) for n in inst.nodes[:2])
        same = got == want if inst.letter in ORDERED else sorted(got) == sorted(want)
        if not same:
            problems.append("%s: nodes %s in the description, %s in the netlist%s" % (
                name, " ".join(got), " ".join(want), " (direction)" if sorted(got) == sorted(want) else ""))
    return problems


def _param_value(nl, text, who):
    """(parameter name or None, float) of an element value: a number or a .param name."""
    t = unquote(text.strip()).strip()
    try:
        return None, parse_eng(t)
    except ValueError:
        pass
    p = nl.params.get(t.lower())
    if p is None:
        raise Mismatch("%s: value %r is neither a number nor a .param of the netlist" % (who, text))
    return t.lower(), parse_eng(p.value)


def _close(a, b, rel=1e-9):
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-30)


def _expect(cond, who, what):
    if not cond:
        raise Mismatch("%s: %s" % (who, what))


def _setup(fn, key):
    return fn(os.path.join(SC.EXAMPLE_DIR, NETLISTS[key]))


def _source_spec(text):
    """DC, AC, PULSE (7 values) and HB (4 values) of an independent source value text."""
    t = text.lower()
    out = {}
    m = re.search(r"\bdc\s*=?\s*(\S+)", t)
    if m:
        out["dc"] = parse_eng(m.group(1))
    m = re.search(r"\bac\s*=?\s*(\S+)", t)
    if m:
        out["ac"] = parse_eng(m.group(1))
    m = re.search(r"\bpulse\s*\(([^)]*)\)", t)
    if m:
        out["pulse"] = [parse_eng(v) for v in m.group(1).replace(",", " ").split()]
    m = re.search(r"\bhb\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", t)
    if m:
        out["hb"] = [parse_eng(v) for v in m.groups()]
    return out


def _num(v, unit):
    return format_eng(v, digits=4, unit=unit)


def _in_unit(v, scale, unit):
    """v expressed in a fixed prefix unit, 3 significant digits: _in_unit(6.67e-4, 1e-3, 'mS') == '0.667 mS'."""
    return "%s %s" % (("%.3g" % (v / scale)), unit)


def _rc_values(nl, who_r="r1", who_c="c1"):
    inst = {i.name.lower(): i for i in nl.instances}
    rname, r = _param_value(nl, inst[who_r].value, who_r)
    cname, c = _param_value(nl, inst[who_c].value, who_c)
    _expect(_close(r, parse_eng(SC.R_NOM)), who_r, "netlist value %g differs from selfcheck R_NOM %s" % (r, SC.R_NOM))
    _expect(_close(c, parse_eng(SC.C_NOM)), who_c, "netlist value %g differs from selfcheck C_NOM %s" % (c, SC.C_NOM))
    return rname, r, cname, c


def build_labels(key, nl):
    """{element: (value line, [description lines])} and a short facts string; Mismatch on a disagreement."""
    inst = {i.name.lower(): i for i in nl.instances}
    labels, facts = {}, []
    if key in ("rc_main", "rc_hb"):
        rname, r, cname, c = _rc_values(nl)
        labels["r1"] = (_num(r, "Ω"), [])
        labels["c1"] = (_num(c, "F"), [])
        facts.append("R1 %s, C1 %s" % (_num(r, "Ω"), _num(c, "F")))
        spec = _source_spec(inst["vin"].value)
        if key == "rc_main":
            setup = _setup(SC.make_setup, key)
            # corners: every corner parameter must belong to a drawn element
            r_desc = []
            for corner in setup.corners:
                for pname, pval in corner.params.items():
                    _expect(pname.lower() == rname, "r1", "corner %s sets %s, which no drawn value uses"
                            % (corner.name, pname))
                    _expect((corner.name, ((pname, pval),)) in SC.CORNERS, "r1",
                            "corner %s %s=%s not in selfcheck CORNERS" % (corner.name, pname, pval))
                    r_desc.append("corner %s: %s" % (corner.name, _num(parse_eng(pval), "Ω")))
            # Monte Carlo
            mc = _setup(SC.make_mc_setup, key)
            for p in mc.params:
                _expect(p.name.lower() == rname, "r1", "Monte Carlo parameter %s is no drawn value" % p.name)
                _expect(p.value_text == SC.MC_PARAM, "r1", "Monte Carlo %s differs from MC_PARAM" % p.value_text)
                m = re.match(r"^agauss\(\s*([^,]+),\s*([^,]+),\s*([^,)]+)\)$", p.value_text.strip(), re.I)
                _expect(m is not None, "r1", "Monte Carlo expression %r not agauss(nom,abs,sigma)" % p.value_text)
                _expect(_close(parse_eng(m.group(1)), r), "r1",
                        "Monte Carlo nominal %s differs from the netlist value %g" % (m.group(1), r))
                r_desc += ["Monte Carlo:", "agauss(%s)" % ", ".join(g.strip() for g in m.groups())]
            labels["r1"] = (_num(r, "Ω"), r_desc)
            # swept C
            sw = [a.sweep for a in setup.analyses if a.sweep is not None and a.sweep.kind == "param"]
            _expect(len(sw) == 1 and sw[0].var.lower() == cname, "c1", "expected one parameter sweep of %s" % cname)
            vals = sw[0].values.split()
            _expect(tuple(vals) == tuple(SC.SWEEP_C), "c1", "sweep %s differs from SWEEP_C" % " ".join(vals))
            labels["c1"] = (_num(c, "F"), ["swept:", "%s nF" % " / ".join("%g" % (parse_eng(v) / 1e-9) for v in vals)])
            # source
            pulse = spec.get("pulse")
            _expect(pulse is not None and len(pulse) == 7, "vin", "no PULSE(v1 v2 td tr tf pw per) in the source")
            v1, v2, _td, tr, tf = pulse[:5]
            _expect(_close(tr, SC.T_EDGE) and _close(tf, SC.T_EDGE), "vin",
                    "pulse edges %g/%g s differ from T_EDGE %g s" % (tr, tf, SC.T_EDGE))
            _expect("dc" in spec and "ac" in spec, "vin", "DC or AC value missing")
            labels["vin"] = ("DC %s, AC %s" % (_num(spec["dc"], "V"), _num(spec["ac"], "V")),
                             ["pulse %g to %s" % (v1, _num(v2, "V")), "%s edges" % _num(tr, "s")])
            facts.append("r2k %s, %s, C swept %s, pulse %g→%g V tr=tf=%s" % (
                r_desc[0].split(": ")[1], p.value_text, " ".join(vals), v1, v2, _num(tr, "s")))
        else:
            hb = spec.get("hb")
            _expect(hb is not None, "vin", "no HB amplitude/phase/harmonic/tone in the source")
            amp, phase, harm, tone = hb
            _expect(phase == 0 and harm == 1, "vin", "HB phase %g, harmonic %g (the figure shows phase 0, "
                    "fundamental)" % (phase, harm))
            setup = _setup(SC.make_hb_setup, key)
            tones = [parse_eng(t) for a in setup.analyses if a.type == "HB" for t in a.values["tones"].split(",")]
            _expect(1 <= tone <= len(tones), "vin", "HB tone index %g not among the .HB tones" % tone)
            f = tones[int(tone) - 1]
            _expect(_close(f, SC.HB_TONE), "vin", "HB tone %g Hz differs from HB_TONE %g Hz" % (f, SC.HB_TONE))
            labels["vin"] = ("%s peak" % _num(amp, "V"), ["%s tone" % _num(f, "Hz")])
            facts.append("HB %s peak at %s" % (_num(amp, "V"), _num(f, "Hz")))
    elif key in ("rc_lin", "nf_lin"):
        for pn in ("p1", "p2"):
            p = inst[pn]
            z0 = parse_eng(p.param("z0"))
            _expect(_close(z0, SC.Z0), pn, "z0 %g differs from selfcheck Z0 %g" % (z0, SC.Z0))
            _expect(p.port == int(pn[1:]), pn, "port number %s" % p.port)
            labels[pn] = (_num(z0, "Ω"), [])
        facts.append("ports %s" % _num(SC.Z0, "Ω"))
        if key == "rc_lin":
            _rn, r, _cn, c = _rc_values(nl)
            labels["r1"] = (_num(r, "Ω"), [])
            labels["c1"] = (_num(c, "F"), [])
            facts.append("R1 %s, C1 %s" % (_num(r, "Ω"), _num(c, "F")))
        else:
            sname, _rdefault = _param_value(nl, inst["r1"].value, "r1")
            hname, rsh = _param_value(nl, inst["r2"].value, "r2")
            _expect(_close(rsh, SC.NF_RSHUNT), "r2", "rshunt %g differs from NF_RSHUNT %g" % (rsh, SC.NF_RSHUNT))
            setup = _setup(SC.make_nf_setup, key)
            sw = [a.sweep for a in setup.analyses if a.sweep is not None]
            _expect(len(sw) == 1 and sw[0].var.lower() == sname, "r1", "expected one sweep of %s" % sname)
            a, b, st = (parse_eng(sw[0].start), parse_eng(sw[0].stop), parse_eng(sw[0].step))
            n = int(round((b - a) / st)) + 1
            pts = tuple(a + k * st for k in range(n))
            _expect(len(pts) == len(SC.NF_RSER) and all(_close(x, y) for x, y in zip(pts, SC.NF_RSER)), "r1",
                    "sweep %g..%g step %g differs from NF_RSER" % (a, b, st))
            labels["r1"] = ("%g to %s" % (a, _num(b, "Ω")), ["swept, %s steps" % _num(st, "Ω")])
            labels["r2"] = (_num(rsh, "Ω"), [])
            facts.append("R1 %g..%g Ω step %g (%d points), R2 %s" % (a, b, st, n, _num(rsh, "Ω")))
    elif key == "osc_pn":
        want = {"l1": (SC.PN_L, "H"), "c1": (SC.PN_C, "F"), "r1": (SC.PN_R, "Ω")}
        for en, (v0, unit) in want.items():
            _pn, v = _param_value(nl, inst[en].value, en)
            _expect(_close(v, v0, 1e-6), en, "netlist value %g differs from selfcheck %g" % (v, v0))
            labels[en] = (_num(v, unit), [])
        g = inst["g1"]
        cur = (g.param("cur") or "").strip().strip("'\"").replace(" ", "").lower()
        node = norm_node(g.nodes[0])
        m = re.match(r"^-(\w+)\*v\((\w+)\)\+(\w+)\*v\((\w+)\)\*v\((\w+)\)\*v\((\w+)\)$", cur)
        _expect(m is not None and len(set(m.group(2, 4, 5, 6))) == 1 and m.group(2) == node, "g1",
                "cur=%r is not -a*v(%s)+b*v(%s)^3" % (cur, node, node))
        gneg, gcub = (parse_eng(nl.params[m.group(k)].value) for k in (1, 3))
        _expect(_close(gneg, SC.PN_GNEG, 1e-6) and _close(gcub, SC.PN_GCUB, 1e-6), "g1",
                "gneg/gcub %g/%g differ from PN_GNEG/PN_GCUB" % (gneg, gcub))
        labels["g1"] = ("i = −%s·v + %s·v³" % (m.group(1), m.group(3)),
                        ["v = v(%s)" % node, "%s = %s" % (m.group(1), _in_unit(gneg, 1e-3, "mS")),
                         "%s = %s" % (m.group(3), _in_unit(gcub, 1e-3, "mS/V²"))])
        facts.append("L1 %s, C1 %s, R1 %s, gneg %s, gcub %s" % (labels["l1"][0], labels["c1"][0], labels["r1"][0],
                                                                _in_unit(gneg, 1e-3, "mS"),
                                                                _in_unit(gcub, 1e-3, "mS/V²")))
    return labels, "; ".join(facts)


# ------------------------------------------------------------------------- fonts and text extents
class TextMetrics(object):
    """Widths and vertical metrics of the drawing font (the file fontconfig resolves), at size 1 pt."""

    def __init__(self, family):
        self.family, self.file, self.font, self.note = family, None, None, ""
        try:
            self.file = subprocess.run(["fc-match", "-f", "%{file}", family], capture_output=True, text=True,
                                       timeout=20).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            self.file = None
        try:
            from PIL import ImageFont
            if self.file:
                self.font = ImageFont.truetype(self.file, 1000)
        except (ImportError, OSError):
            self.font = None
        if self.font is not None:
            asc, desc = self.font.getmetrics()
            self.ascent, self.descent = asc / 1000.0, desc / 1000.0
            self.cap = -self.font.getbbox("H", anchor="ls")[1] / 1000.0
            fam = subprocess.run(["fc-match", "-f", "%{family[0]}", family], capture_output=True, text=True,
                                 timeout=20).stdout.strip()
            self.resolved = fam or os.path.basename(self.file)
        else:                       # textengine.mjs DEFAULT_METRICS and an average advance
            self.ascent, self.descent, self.cap = 0.77, 0.23, 0.717
            self.resolved = "unknown (fc-match or Pillow missing)"
            self.note = "text widths estimated at 0.55 em (no font file): alignment and overlap checks approximate"

    def width(self, text, size):
        """Width in pt of label text; X_{ab} / X_a scripts at 0.7 size, braces dropped."""
        total = 0.0
        for part, scale in _script_runs(text):
            if self.font is not None:
                total += self.font.getlength(part) / 1000.0 * size * scale
            else:
                total += 0.55 * len(part) * size * scale
        return total


def _script_runs(text):
    """[(run, size factor)] of a label: `_{...}`, `_x`, `^{...}`, `^x` are scripts."""
    out, i, buf = [], 0, ""
    while i < len(text):
        ch = text[i]
        if ch in "_^" and i + 1 < len(text):
            if buf:
                out.append((buf, 1.0))
                buf = ""
            if text[i + 1] == "{":
                j = text.index("}", i + 2)
                out.append((text[i + 2:j], SCRIPT))
                i = j + 1
            else:
                out.append((text[i + 1], SCRIPT))
                i += 2
            continue
        buf += ch
        i += 1
    if buf:
        out.append((buf, 1.0))
    return out


def text_box(lines, anchor, h, v, size, tm):
    """Bounds (x0, y0, x1, y1) of a text item laid out like textengine.mjs layout() (plain lines)."""
    n = len(lines)
    lh = LINE_H * size
    cap = tm.cap * size
    ytot = (n - 1) * lh
    if v == "top":
        first = anchor[1] + cap
    elif v == "bottom":
        first = anchor[1] - ytot - 0.2 * size
    else:
        first = anchor[1] - (-cap + ytot) / 2
    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    for k, line in enumerate(lines):
        w = tm.width(line, size)
        lx = anchor[0] if h == "left" else (anchor[0] - w if h == "right" else anchor[0] - w / 2)
        base = first + k * lh
        x0, x1 = min(x0, lx), max(x1, lx + w)
        y0, y1 = min(y0, base - tm.ascent * size), max(y1, base + tm.descent * size)
    return (x0, y0, x1, y1)


# ------------------------------------------------------------------------- document builder
def designator(name):
    """Netlist name -> SchemX label: r1 -> R_1, vin -> V_{in}."""
    rest = name[1:]
    return name[0].upper() + ("_" + rest if len(rest) == 1 else "_{%s}" % rest)


def element_id(key, name):
    return str(uuid.uuid5(UUID_NS, "%s/%s" % (key, name))).upper()


def _element(key, ident, kind, pos, **kw):
    e = {"id": element_id(key, ident), "kind": kind, "pos": [float(pos[0]), float(pos[1])]}
    e.update(ELEMENT_DEFAULTS)
    e.update(kw)
    e["labelOffset"] = [round(float(e["labelOffset"][0]), 2), round(float(e["labelOffset"][1]), 2)]
    return e


def _plain(text, who):
    """Description text must not contain SchemX markup characters (it is shown literally)."""
    if re.search(r"[_^$\\{}]", text):
        raise Mismatch("%s: description %r contains a markup character" % (who, text))
    return text


def _label_offset(kind, pos, rot, flip, target, nlines_label, first_base, size, tm):
    """labelOffset placing the first label baseline at `first_base` with the anchor x at target[0].

    SchemX picks the alignment from the anchor relative to pos (|dx| <= 3: centre, |dy| <= 3: middle,
    dy < -3: bottom, dy > 3: top), so each vertical rule is tried and the consistent one is used."""
    base = transform(((pos[0], pos[1]), rot, flip), LABEL_AT[kind])
    lh, cap = LINE_H * size, tm.cap * size
    ytot = (nlines_label - 1) * lh
    cands = (("middle", first_base + (-cap + ytot) / 2), ("bottom", first_base + ytot + 0.2 * size),
             ("top", first_base - cap))
    for v, ay in cands:
        dy = ay - pos[1]
        if (v == "middle" and abs(dy) <= 3) or (v == "bottom" and dy < -3) or (v == "top" and dy > 3):
            return [target[0] - base[0], ay - base[1]], first_base
    # no rule fits exactly: 'middle' with the anchor clamped to pos -+ 3 (the block moves by under a line)
    ay = pos[1] + max(-3.0, min(3.0, cands[0][1] - pos[1]))
    return [target[0] - base[0], ay - base[1]], ay - (-cap + ytot) / 2


def _label_box(kind, pos, rot, off, lines, size, tm):
    """Box of an element label as elementGeometry() places it (alignment from the anchor relative to pos)."""
    base = transform(((pos[0], pos[1]), rot, False), LABEL_AT[kind])
    anchor = (base[0] + off[0], base[1] + off[1])
    dx, dy = anchor[0] - pos[0], anchor[1] - pos[1]
    h = "left" if dx > 3 else ("right" if dx < -3 else "center")
    v = "bottom" if dy < -3 else ("top" if dy > 3 else "middle")
    return text_box(lines, anchor, h, v, size, tm)


def build_document(desc, labels, family, tm):
    """The .schemx document (dict) and the text boxes [(owner, box)] for the overlap estimate."""
    key, size = desc.key, FONT_SIZE
    lh, cap = LINE_H * size, tm.cap * size
    elements, wires, texts = [], [], []
    rail = {}                                   # node -> x positions on its rail
    shunt_x = []

    def add_rail(node, x):
        rail.setdefault(node, []).append(float(x))

    for part in desc.parts:
        value, extra = labels[part.name]
        name = designator(part.name)
        nlab = 2
        kw = {"name": name, "value": value, "showName": True, "showValue": True}
        if part.kind == "port":
            kw.update(text=name, name="Port %d" % int(part.name[1:]), fontSize=round(size / 0.8, 3))
        n0, n1 = (norm_node(n) for n in part.nodes)
        if part.series:
            if "0" in (n0, n1):
                raise Mismatch("%s: a series element on the signal rail cannot connect to node 0" % part.name)
            pos, rot = (part.x, TOP), 3                       # rot 3: pin 0 on the left
            add_rail(n0, part.x - 30)
            add_rail(n1, part.x + 30)
            # name and value above, centred; description centred below the zigzag
            last_base = TOP - 12 - 0.2 * size
            first = last_base - lh
            off, first = _label_offset(part.kind, pos, rot, False, (part.x, 0), nlab, first, size, tm)
            texts.append((part.name, _label_box(part.kind, pos, rot, off, [name, value], size, tm)))
            base0 = TOP + 6 + H_GAP + cap
            desc_lines = [(base0 + k * lh, line, "center", part.x) for k, line in enumerate(extra)]
        else:
            if n1 == "0":
                rot, top_node = 0, n0
            elif n0 == "0":
                rot, top_node = 2, n1                          # pin 0 at the bottom: arrow and + point up
            else:
                raise Mismatch("%s: a shunt element must connect to node 0" % part.name)
            pos = (part.x, YC)
            shunt_x.append(part.x)
            add_rail(top_node, part.x)
            wires.append([[part.x, TOP], [part.x, YC - 30]])
            wires.append([[part.x, YC + 30], [part.x, BOT]])
            gap = LABEL_AT[part.kind][0]
            ax = part.x + gap if part.side == "right" else part.x - gap
            n_all = nlab + len(extra)
            first = YC + (cap - (n_all - 1) * lh) / 2          # block of all lines centred on the element
            off, first = _label_offset(part.kind, pos, rot, False, (ax, 0), nlab, first, size, tm)
            h = "left" if part.side == "right" else "right"
            texts.append((part.name, _label_box(part.kind, pos, rot, off, [name, value], size, tm)))
            desc_lines = [(first + (nlab + k) * lh, line, h, ax) for k, line in enumerate(extra)]
        kw["labelOffset"] = off
        kw["rot"] = rot
        elements.append(_element(key, part.name, part.kind, pos, **kw))
        if part.kind == "port":
            texts.append(("inner:" + part.name, text_box([name], pos, "center", "middle", size, tm)))
        for k, (base, line, h, ax) in enumerate(desc_lines):
            line = _plain(line, part.name)
            w = tm.width(line, size)
            cx = ax + w / 2 if h == "left" else (ax - w / 2 if h == "right" else ax)
            cy = base - cap / 2                                # text kind: centred, middle
            tid = "%s.text%d" % (part.name, k + 1)
            elements.append(_element(key, tid, "text", (round(cx, 2), round(cy, 2)), text=line, showName=False,
                                     name=""))
            texts.append((tid, text_box([line], (cx, cy), "center", "middle", size, tm)))
    # node-name terminals: a stub up from the signal rail
    for node, tx in sorted(desc.terminals.items(), key=lambda kv: kv[1]):
        add_rail(norm_node(node), tx)
        tpos = (tx, TOP - TERM_UP)
        wires.append([[tx, TOP], [tx, TOP - TERM_UP]])
        off = [6.0, -6.0]                                      # anchor (0, -6): centred above the circle
        elements.append(_element(key, "node:" + node, "terminal", tpos, name=node, labelOffset=off))
        texts.append(("node:" + node, text_box([node], (tx, tpos[1] - 6), "center", "bottom", size, tm)))
    # signal rails (one straight wire per node) and the ground rail with one ground symbol
    for node in sorted(rail):
        xs = sorted(set(rail[node]))
        if len(xs) > 1:
            wires.append([[xs[0], TOP], [xs[-1], TOP]])
    gx = sorted(set(shunt_x + [desc.ground_x]))
    if len(gx) > 1:
        wires.append([[gx[0], BOT], [gx[-1], BOT]])
    elements.append(_element(key, "gnd", "ground", (desc.ground_x, BOT), showName=False))
    doc_wires = []
    for k, pts in enumerate(wires):
        doc_wires.append({"id": element_id(key, "wire%d" % (k + 1)),
                          "points": [[float(x), float(y)] for x, y in pts],
                          "arrowStart": False, "arrowEnd": False, "dashed": False})
    settings = dict(SETTINGS)
    settings["fontFamily"] = family
    doc = {"version": 2, "elements": elements, "wires": doc_wires, "settings": settings}
    return doc, texts


def encode(doc):
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# ------------------------------------------------------------------------- geometry check of a .schemx
def _on_segment(p, a, b):
    """p on the closed segment a-b (orthogonal or not), within TOL."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return abs(px - ax) < TOL and abs(py - ay) < TOL
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    qx, qy = ax + t * dx, ay + t * dy
    return (px - qx) ** 2 + (py - qy) ** 2 < TOL * TOL


def _same(p, q):
    return abs(p[0] - q[0]) < TOL and abs(p[1] - q[1]) < TOL


def _interior(p, a, b):
    return _on_segment(p, a, b) and not _same(p, a) and not _same(p, b)


def _cross(s, t):
    """Proper crossing of two segments at a point interior to both (a hop in SchemX, no connection)."""
    (a, b), (c, d) = s, t
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < 1e-9 else (1 if v > 0 else -1)
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return o1 * o2 < 0 and o3 * o4 < 0


def check_geometry(key, doc, nl):
    """Problems and facts of the drawn connectivity against the netlist (works on the parsed .schemx)."""
    problems = []
    names = {element_id(key, i.name.lower()): i.name.lower() for i in nl.instances}
    pins = []                                   # (owner, pin index, point, kind, label)
    for e in doc["elements"]:
        if e["kind"] not in PINS:
            problems.append("element %s: kind %s has no pin table in this script" % (e.get("name"), e["kind"]))
            continue
        if e["kind"] == "port" and e.get("grounded"):
            problems.append("element %s: grounded port (one pin) not supported by the check" % e.get("name"))
        owner = names.get(e["id"], e["kind"] + ":" + e.get("name", ""))
        for k, p in enumerate(element_pins(e)):
            pins.append((owner, k, p, e["kind"], e.get("name", "")))
    segs = []                                   # (wire index, a, b)
    ends = []                                   # (wire index, point)
    for wi, w in enumerate(doc["wires"]):
        pts = [tuple(p) for p in w["points"]]
        if len(pts) < 2:
            problems.append("wire %d has fewer than two points" % (wi + 1))
            continue
        for a, b in zip(pts, pts[1:]):
            segs.append((wi, a, b))
        ends += [(wi, pts[0]), (wi, pts[-1])]
    # union-find over wires (W<i>) and pins (P<j>): O((S + P) * S), S and P below 30 here
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    for wi, _w in enumerate(doc["wires"]):
        find("W%d" % wi)
    for wi, p in ends:
        hit = any(_same(p, pp[2]) for pp in pins) or any(
            _on_segment(p, a, b) for wj, a, b in segs if wj != wi)
        if not hit:
            problems.append("wire %d: end %s lies on no pin and no other wire" % (wi + 1, _pt(p)))
        for wj, a, b in segs:
            if wj != wi and _on_segment(p, a, b):
                union("W%d" % wi, "W%d" % wj)
    for i, s in enumerate(segs):
        for t in segs[i + 1:]:
            if s[0] != t[0] and _cross((s[1], s[2]), (t[1], t[2])):
                problems.append("wires %d and %d cross (drawn as a hop, not connected)" % (s[0] + 1, t[0] + 1))
    for j, (owner, k, p, kind, _lab) in enumerate(pins):
        pid = "P%d" % j
        find(pid)
        touched = False
        for wi, a, b in segs:
            if _on_segment(p, a, b):
                union(pid, "W%d" % wi)
                touched = True
        for j2, other in enumerate(pins):
            if j2 != j and _same(p, other[2]):
                union(pid, "P%d" % j2)
                touched = True
        if not touched:
            problems.append("%s pin %d at %s is not connected" % (owner, k + 1, _pt(p)))
    # nets -> names: ground symbols name node 0, terminals name their node
    net_names = {}
    for j, (owner, k, p, kind, lab) in enumerate(pins):
        if kind in ("ground", "terminal"):
            nm = "0" if kind == "ground" else norm_node(lab)
            net_names.setdefault(find("P%d" % j), set()).add(nm)
    root_of = {}
    for root, nms in net_names.items():
        if len(nms) > 1:
            problems.append("nodes %s are shorted in the drawing" % " and ".join(sorted(nms)))
        for nm in nms:
            if nm in root_of and root_of[nm] != root:
                problems.append("node %s is drawn as two separate nets" % nm)
            root_of[nm] = root
    for i in nl.instances:
        name = i.name.lower()
        drawn = [(k, find("P%d" % j)) for j, (owner, k, _p, _kd, _l) in enumerate(pins) if owner == name]
        if len(drawn) != 2:
            problems.append("%s: %d pins in the drawing, expected 2" % (name, len(drawn)))
            continue
        drawn.sort()
        want = [norm_node(n) for n in i.nodes[:2]]
        for n in want:
            if n not in root_of:
                problems.append("%s: node %s has no terminal or ground symbol in the drawing" % (name, n))
        if any(n not in root_of for n in want):
            continue
        got = [r for _k, r in drawn]
        exp = [root_of[n] for n in want]
        ok = got == exp if i.letter in ORDERED else sorted(got) == sorted(exp)
        if not ok:
            inv = {r: n for n, r in root_of.items()}
            problems.append("%s: drawn between %s, netlist %s%s" % (
                name, " and ".join(inv.get(r, "an unnamed net") for r in got), " and ".join(want),
                " (direction)" if sorted(got) == sorted(exp) else ""))
    used = {find("P%d" % j) for j, pp in enumerate(pins) if pp[0] in {i.name.lower() for i in nl.instances}}
    for root in {find(x) for x in list(parent)}:
        if root not in used:
            problems.append("a drawn net (%s) holds no netlist element pin" % ", ".join(
                sorted(net_names.get(root, {"unnamed"}))))
    dots = _junctions(doc, pins, segs)
    facts = "%d nets, %d wires, %d junction dots" % (len(used), len(doc["wires"]), dots)
    return problems, facts


def _junctions(doc, pins, segs):
    """Number of junction dots SchemX draws (analyzeConnectivity: degree >= 3 at a point a wire touches)."""
    deg, touch = {}, set()

    def k(p):
        return (round(p[0] * 100), round(p[1] * 100))
    for _o, _k, p, kind, _l in pins:
        deg[k(p)] = deg.get(k(p), 0) + 1
    cands = [pp[2] for pp in pins]
    for w in doc["wires"]:
        pts = [tuple(p) for p in w["points"]]
        for p in (pts[0], pts[-1]):
            deg[k(p)] = deg.get(k(p), 0) + 1
            touch.add(k(p))
            cands.append(p)
        for p in pts[1:-1]:
            deg[k(p)] = deg.get(k(p), 0) + 2
            touch.add(k(p))
    seen = set()
    for c in cands:
        if k(c) in seen:
            continue
        seen.add(k(c))
        for _wi, a, b in segs:
            if _interior(c, a, b):
                deg[k(c)] = deg.get(k(c), 0) + 2
                touch.add(k(c))
    return sum(1 for p, n in deg.items() if n >= 3 and p in touch)


def _pt(p):
    return "(%g, %g)" % p


# ------------------------------------------------------------------------- label overlap estimate
def check_overlaps(doc, texts):
    """Label boxes against each other, against symbol bodies and wires (estimate, 0.5 pt tolerance)."""
    problems = []
    eps = 0.5

    def inter(a, b):
        return a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps

    for i, (oa, ba) in enumerate(texts):
        for ob, bb in texts[i + 1:]:
            if inter(ba, bb):
                problems.append("labels of %s and %s overlap" % (oa, ob))
    bodies = []
    for e in doc["elements"]:
        if e["kind"] in BODY:
            x0, y0, x1, y1 = BODY[e["kind"]]
            pose = ((e["pos"][0], e["pos"][1]), e["rot"], e["flip"])
            c = [transform(pose, p) for p in ((x0, y0), (x1, y1))]
            bodies.append((e, (min(c[0][0], c[1][0]), min(c[0][1], c[1][1]),
                               max(c[0][0], c[1][0]), max(c[0][1], c[1][1]))))
    for owner, box in texts:
        for e, bb in bodies:
            own = owner.startswith("inner:") and e["kind"] == "port"
            if own:
                continue
            if inter(box, bb):
                problems.append("label of %s overlaps the %s symbol at %s" % (owner, e["kind"], _pt(tuple(e["pos"]))))
        if owner.startswith("inner:"):
            continue
        for wi, w in enumerate(doc["wires"]):
            for a, b in zip(w["points"], w["points"][1:]):
                sb = (min(a[0], b[0]) - LINE_WIDTH / 2, min(a[1], b[1]) - LINE_WIDTH / 2,
                      max(a[0], b[0]) + LINE_WIDTH / 2, max(a[1], b[1]) + LINE_WIDTH / 2)
                if inter(box, sb):
                    problems.append("label of %s overlaps wire %d" % (owner, wi + 1))
    return problems


# ------------------------------------------------------------------------- SchemX export
def schemx_command(arg):
    text = arg or os.environ.get("SCHEMX", "")
    if text:
        cmd = shlex.split(text)
        if cmd and (shutil.which(cmd[0]) or os.path.isfile(cmd[0])):
            return cmd, "from %s" % ("--schemx" if arg else "$SCHEMX")
        return None, "SchemX command %r not found" % text
    exe = shutil.which("schemx")
    return ([exe], "schemx on PATH") if exe else (None, "schemx not found on PATH (give --schemx or $SCHEMX)")


def export(cmd, src, dst, extra=()):
    """Runs the SchemX export; returns (exit code, output text)."""
    args = list(cmd) + ["--export", dst] + list(extra) + ["--margin", str(MARGIN), src]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)
    return r.returncode, (r.stdout + r.stderr)


def png_info(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size, im.info.get("dpi")


# ------------------------------------------------------------------------- overview sheet
def make_overview(dirpath, out_path, family_file, bold_file):
    """All five PNGs, two columns, each under its title (Pillow, deterministic)."""
    from PIL import Image, ImageDraw, ImageFont
    px_pt = SCALE                            # pixels per pt
    title_pt, gap = 14, 24
    try:
        font = ImageFont.truetype(bold_file or family_file, int(title_pt * px_pt))
    except (OSError, TypeError, ValueError):
        font = ImageFont.load_default()
    imgs = [Image.open(os.path.join(dirpath, n + ".png")).convert("RGB") for n in NAMES]
    cols = 2
    rows = [imgs[i:i + cols] for i in range(0, len(imgs), cols)]
    names = [NAMES[i:i + cols] for i in range(0, len(NAMES), cols)]
    col_w = [max(r[c].size[0] for r in rows if c < len(r)) for c in range(cols)]
    title_h = int(title_pt * px_pt * 1.6)
    pad = gap * px_pt
    W = pad + sum(w + pad for w in col_w)
    row_h = [title_h + max(im.size[1] for im in r) for r in rows]
    H = pad + sum(h + pad for h in row_h)
    sheet = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(sheet)
    y = pad
    for r, ns, rh in zip(rows, names, row_h):
        x = pad
        for c, (im, n) in enumerate(zip(r, ns)):
            draw.text((x, y), TITLES[n], fill=(0x33, 0x33, 0x33), font=font)
            sheet.paste(im, (x, y + title_h))
            x += col_w[c] + pad
        y += rh + pad
    sheet.save(out_path, format="PNG", dpi=(72 * SCALE, 72 * SCALE))
    for im in imgs:
        im.close()
    return sheet.size


# ------------------------------------------------------------------------- driver
def pick_font(requested):
    if requested:
        return requested, "requested with --font"
    try:
        fams = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        fams = ""
    have = {f.strip().lower() for line in fams.splitlines() for f in line.split(",")}
    if FONT_CHOICES[0].lower() in have:
        return FONT_CHOICES[0], "installed"
    return FONT_CHOICES[1], "%s not installed" % FONT_CHOICES[0]


def prepare(key, family, tm, descriptions=None):
    """(document dict, text boxes, facts) or raises Mismatch listing every problem."""
    desc = (descriptions or DESCRIPTIONS)[key]
    _path, nl = read_netlist(key)
    problems = compare_description(desc, nl)
    if problems:
        raise Mismatch("; ".join(problems))
    labels, facts = build_labels(key, nl)
    doc, texts = build_document(desc, labels, family, tm)
    return doc, texts, nl, facts


def main(argv=None):
    ap = argparse.ArgumentParser(description="Write and export the SchemX schematics of the selfcheck setups.")
    ap.add_argument("--out", default=OUT_DIR, help="output directory (default docs/schematics)")
    ap.add_argument("--check", action="store_true", help="only check that the files in --out are up to date")
    ap.add_argument("--no-export", action="store_true", help="write the .schemx files and run the checks only")
    ap.add_argument("--schemx", default=None, help="SchemX command (else $SCHEMX, else schemx on PATH)")
    ap.add_argument("--font", default=None, help="font family of the drawings (default Google Sans, else Arial)")
    args = ap.parse_args(argv)
    out = os.path.abspath(args.out)
    family, why = pick_font(args.font)
    tm = TextMetrics(family)
    print("font: %s (%s; fontconfig resolves it to %s)" % (family, why, tm.resolved))
    if tm.note:
        print("note: " + tm.note)
    cmd, cmd_note = (None, "export skipped (--no-export)") if args.no_export else schemx_command(args.schemx)
    print("SchemX: %s" % (" ".join(cmd) if cmd else "-") + ("" if cmd else "  (%s)" % cmd_note))
    work = tempfile.mkdtemp(prefix="schematics_")
    failed, stale = [], []
    try:
        for key in NAMES:
            ok, facts = _one(key, family, tm, cmd, out, work, args.check, stale)
            print("%s %s: %s" % ("PASS" if ok else "FAIL", key, facts))
            if not ok:
                failed.append(key)
        if cmd and not failed:
            ov = os.path.join(work, "overview.png")
            bold = _fc_file(family + ":bold")
            size = make_overview(work, ov, tm.file, bold)
            if args.check:
                if not _same_bytes(ov, os.path.join(out, "overview.png")):
                    stale.append("overview.png")
            else:
                shutil.copyfile(ov, os.path.join(out, "overview.png"))
            print("overview: %d x %d px" % size)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if failed:
        print("FAIL: %d of %d schematics failed: %s" % (len(failed), len(NAMES), " ".join(failed)))
        return 1
    if args.check and stale:
        print("FAIL: out of date in %s: %s; run python3 docs/make_schematics.py" % (out, " ".join(stale)))
        return 1
    if cmd is None:
        done = "checked" if args.check else "written"
        if args.no_export:
            print("PASS: %d .schemx files %s and checked; export skipped (--no-export)" % (len(NAMES), done))
            return 0
        print("FAIL: %d .schemx files %s, export not done (%s)" % (len(NAMES), done, cmd_note))
        return 1
    print("PASS: %d schematics %s" % (len(NAMES), "up to date" if args.check else "written"))
    return 0


def _fc_file(pattern):
    try:
        return subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True,
                              timeout=20).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _same_bytes(a, b):
    if not (os.path.isfile(a) and os.path.isfile(b)):
        return False
    with open(a, "rb") as fa, open(b, "rb") as fb:
        return fa.read() == fb.read()


def _one(key, family, tm, cmd, out, work, check, stale):
    """Checks, writes and exports one schematic; returns (ok, facts)."""
    try:
        doc, texts, nl, facts = prepare(key, family, tm)
    except Mismatch as e:
        return False, "netlist check: %s" % e
    text = encode(doc)
    src = os.path.join(work, key + ".schemx")
    with open(src, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    with open(src, encoding="utf-8") as fh:
        back = json.load(fh)                        # round trip: what is checked is the file just written
    if back.get("version") != 2:
        return False, "%s.schemx: version %r, expected 2" % (key, back.get("version"))
    gprob, gfacts = check_geometry(key, back, nl)
    if gprob:
        return False, "drawing check: %s" % "; ".join(gprob)
    oprob = check_overlaps(back, texts)
    if oprob:
        return False, "label check (estimate): %s" % "; ".join(oprob)
    facts = "%s; %s; labels clear (estimate)" % (facts, gfacts)
    files = [key + ".schemx"]
    if cmd:
        for ext, extra in (("png", ["--scale", str(SCALE)]), ("svg", ["--outlines"])):
            dst = os.path.join(work, "%s.%s" % (key, ext))
            rc, log = export(cmd, src, dst, extra)
            if rc != 0 or not os.path.isfile(dst) or os.path.getsize(dst) == 0:
                tail = " | ".join(line for line in log.strip().splitlines()[-3:])
                return False, "SchemX export of %s.%s: exit code %d, %s (%s)" % (
                    key, ext, rc, "file missing or empty" if not os.path.isfile(dst) or not os.path.getsize(dst)
                    else "file written", tail)
            files.append("%s.%s" % (key, ext))
        (wpx, hpx), dpi = png_info(os.path.join(work, key + ".png"))
        if wpx < MIN_PNG_PX:
            return False, "%s.png is %d px wide, below %d px" % (key, wpx, MIN_PNG_PX)
        w_pt, h_pt = wpx / float(SCALE), hpx / float(SCALE)
        k = min(SLIDE_W_IN * 72 / w_pt, SLIDE_H_IN * 72 / h_pt)
        eff = FONT_SIZE * k
        if eff < MIN_SLIDE_PT:
            return False, "smallest text %.1f pt when %.0f x %.0f pt is fitted into %.1f x %.1f in (need %.0f pt)" % (
                eff, w_pt, h_pt, SLIDE_W_IN, SLIDE_H_IN, MIN_SLIDE_PT)
        facts += "; png %d x %d px (%s dpi), %.0f x %.0f pt, text %.1f pt at %.1f in wide" % (
            wpx, hpx, "%.0f" % dpi[0] if dpi else "no", w_pt, h_pt, eff, SLIDE_W_IN)
    else:
        facts += "; export not done"
    if check:
        for f in files:
            if not _same_bytes(os.path.join(work, f), os.path.join(out, f)):
                stale.append(f)
    else:
        os.makedirs(out, exist_ok=True)
        for f in files:
            tmp = os.path.join(out, f + ".tmp")
            shutil.copyfile(os.path.join(work, f), tmp)
            os.replace(tmp, os.path.join(out, f))
    return True, facts


if __name__ == "__main__":
    sys.exit(main())
