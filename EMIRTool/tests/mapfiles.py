"""Synthetic ASCII violation maps for the tests of the result viewer; all names and numbers are invented. The headers
have the form the engineer described on 2026-12-23."""
import math
from collections import namedtuple

EM_TITLES = ("Resistor       Layer     I,current      I/Imax    I,threshold      X           Y        Violation  EM "
             "Length      Width      Length    Wire Length1  Wire Length2  Wire Width1   Wire Width2")
EM_UNITS = ("                          (uA)                     (uA)           (um)        (um)      Level     "
            "   (um)         (um)        (um)          (um)          (um)          (um)          (um)")
EM_HEADER = EM_TITLES + "\n" + EM_UNITS + "\n\n\n"
EM_COLUMNS = ("resname layer current i_imax threshold x y level emlen width length emwirelen1 emwirelen2 emwirewidth1 "
              "emwirewidth2").split()
EM_ROW = "R1_1001    V2         12.5000       0.640      19.531      10.12345     250.50000   7              " \
         "30.25    0.200000      0          30.25           1         0.1         0.1"
IRD_HEADER = ("Resistor       Layer            Voltage(V)    Time(ns)    IRDrop(mV)      Vmax(V)        IRDrop(%)  "
              "    X           Y       Level \n\n")
IRD_COLUMNS = "resname layer volt time dV vmax dVperc x y level".split()
IRD_ROW = " R1_2001     M1              0.745100      80.500ns     4.90000    0.750000        0.65      12.300      " \
          "40.100     2"
NET = "Processing net: %s\n\n"
LAYERS = ["M%d" % k for k in range(1, 9)] + ["V%d" % k for k in range(1, 8)]


def em(rows, titles=EM_TITLES, units=EM_UNITS, net="NETA"):
    return titles + "\n" + (units + "\n" if units is not None else "") + "\n" + (NET % net if net is not None else "") \
        + "".join(r + "\n" for r in rows)


def ends(rows, extra=""):
    """An EM table with x2, y2 and area: rows of (layer, x, y, x2, y2, width, level) with numbers in um."""
    head = "Resistor  Layer  I/Imax  X  Y  X2  Y2  Area  Violation  Width" + extra
    text = head + "\n    (um) (um) (um) (um) (um*um) Level (um)\n\n" + NET % "NETA"
    for k, (layer, x, y, x2, y2, width, level) in enumerate(rows):
        text += "R1_%d %s %.3f %s %s %s %s 0.01 %d %s\n" % (k, layer, level / 9.0, x, y, x2, y2, level, width)
    return text


def random_map(rng, kind, rows, early=False, crlf=False, last=True):
    """Text of a random table: several nets (one twice, one without rows), blank lines, leading blanks."""
    out = [EM_HEADER if kind == "em" else IRD_HEADER]
    if not early:
        out.append(NET % "NETA")
    for k in range(rows):
        if rng.random() < 0.15:
            out.append(NET % rng.choice(["NETA", "NETB", "NET_C-1/d<3>", "NETD"]))
        if rng.random() < 0.1:
            out.append(rng.choice(["\n", "   \n", "\t\n"]))
        name, layer = "R%d_%d" % (rng.randint(1, 9), rng.randint(1, 10 ** 7)), rng.choice(LAYERS)
        x, y = rng.uniform(-900, 90000), rng.uniform(-900, 90000)
        lead, gap = " " * rng.choice([0, 0, 1, 3]), " " * rng.randint(1, 9)
        if kind == "em":
            f = [name, layer, "%.4f" % rng.uniform(0, 99), "%.3f" % rng.choice([0.5, 1, rng.uniform(0, 3)]),
                 "%.3f" % rng.uniform(0, 99), "%.5f" % x, "%.5f" % y, "%d" % rng.randint(1, 10),
                 "%.2f" % rng.uniform(0, 40), "%.6f" % rng.uniform(0, 5),
                 rng.choice(["0", "1.5e-1", "%.4f" % rng.uniform(0, 9)]), "30.25", "1",
                 "0.1", "0.1"]
        else:
            f = [name, layer, "%.6f" % rng.uniform(0, 1), "%.3fns" % rng.uniform(0, 999),
                 "%.5f" % rng.choice([2, rng.uniform(0, 9)]), "0.750000", "%.2f" % rng.uniform(0, 1), "%.3f" % x,
                 "%.3f" % y, "%d" % rng.randint(1, 10)]
        out.append(lead + gap.join(f) + rng.choice(["", " "]) + "\n")
    if rng.random() < 0.3:
        out.append(NET % "NETE")
    text = "".join(out)
    if not last:
        text = text.rstrip("\n")
    return text.replace("\n", "\r\n") if crlf else text


GRID_TITLES = ("Resistor       Layer     I,current      I/Imax    I,threshold      X           Y           X2          "
               "Y2        Violation  EM Length      Width")
GRID_UNITS = ("                          (uA)                     (uA)           (um)        (um)        (um)        "
              "(um)      Level        (um)         (um)")


def power_grid(wide=200, high=150, hot=(128.0, 88.0)):
    """An EM table with x2 and y2 of an invented power grid: wires of M4 ... M8, alternating in direction, vias where
    they cross, and a hot spot (um). About 5000 rows for the default size."""
    layers = (("M4", 5.0, 0.4), ("M5", 5.0, 0.6), ("M6", 10.0, 1.2), ("M7", 10.0, 1.8), ("M8", 30.0, 5.0))
    limit = {"M4": 60.0, "M5": 90.0, "M6": 180.0, "M7": 270.0, "M8": 750.0}
    rows = []

    def add(layer, x, y, x2, y2, width, share):
        far = math.hypot((x + x2) / 2 - hot[0], (y + y2) / 2 - hot[1])
        ratio = round(share * (0.12 + 0.95 * math.exp(-(far / 22.0) ** 2) + 0.45 * math.exp(-(far / 70.0) ** 2)), 3)
        most = limit.get(layer, 150.0)
        rows.append("R%d_%d    %-4s %12.4f %11.3f %11.3f %13.5f %12.5f %12.5f %12.5f %6d %13.2f %12.6f\n" % (
            1 + len(rows) % 3, 1001 + len(rows), layer, ratio * most, ratio, most, x, y, x2, y2,
            min(10, int(ratio * 9) + 1), max(abs(x2 - x), abs(y2 - y)), width))
    for k, (layer, pitch, width) in enumerate(layers):
        flat = k % 2 == 0
        across, along = (high, wide) if flat else (wide, high)
        crossing = layers[k - 1][1] if k else 5.0     # a wire is cut where the layer below crosses it
        for n in range(int(across // pitch)):
            line = (n + 0.5) * pitch
            for m in range(int(along // crossing) - 1):
                a, b = (m + 0.5) * crossing, (m + 1.5) * crossing
                share = 0.55 + 0.12 * k + 0.03 * ((n * 7 + m * 3) % 5)
                add(layer, *(((a, line, b, line) if flat else (line, a, line, b)) + (width, share)))
                if k:
                    x, y = (a, line) if flat else (line, a)
                    add("V%d" % (k + 3), x, y, x, y, min(width, layers[k - 1][2]), share * 0.9)
    return GRID_TITLES + "\n" + GRID_UNITS + "\n\n\n" + NET % "NETA" + "".join(rows)


def grid_drops(grid, hot=(128.0, 88.0), bare=(45.0, 40.0)):
    """The IR-drop table that goes with the text of power_grid(): a row for each end of a resistor, sorted by the drop,
    the largest at the hot spot. The resistors that begin below `bare` (um, both coordinates) have no row."""
    rows = []
    for line in grid.splitlines():
        f = line.split()
        if len(f) != 12 or not f[0].startswith("R") or f[0] == "Resistor":
            continue
        ends = [(float(f[5]), float(f[6])), (float(f[7]), float(f[8]))]
        if ends[0][0] < bare[0] and ends[0][1] < bare[1]:
            continue
        for x, y in ends:                             # the lower layers are farther from the supply pins
            far = math.hypot(x - hot[0], y - hot[1])
            drop = (3.0 + 39.0 * math.exp(-(far / 60.0) ** 2)) * (1.15 - 0.05 * (int(f[1][1:]) - 4))
            rows.append((-drop, len(rows), f[0], f[1], x, y))
    return IRD_HEADER + NET % "NETA" + "".join(
        " %s     %-4s %12.6f %12.3fns %11.5f %11.6f %11.2f %11.3f %11.3f %5d\n" % (
            name, layer, 0.9 + drop / 1000, 80.5, -drop, 0.9, -drop / 9.0, x, y, min(10, int(-drop / 5.0) + 1))
        for drop, _, name, layer, x, y in sorted(rows))


Pair = namedtuple("Pair", "em ird em_rows ird_rows")
Pair.__doc__ = """An EM and an IR-drop table of the same nets: their texts and their rows in the order of the file,
em_rows: (net, name, layer, x, y, x2, y2, width, level), ird_rows: (net, name, layer, x, y, level, drop in mV). Lengths
are integers in units of 1e-4 um."""


def pair_of(em_rows, ird_rows, ends=False):
    """The Pair of given rows; those of a net must stand together. ends: the EM table has the columns x2 and y2."""
    def um(*values):
        return tuple("%.4f" % (v / 1e4) for v in values)

    def text(head, rows, line):
        out, net = [head], None
        for r in rows:
            if r[0] != net:
                net = r[0]
                out.append(NET % net)
            out.append(line(r))
        return "".join(out)
    head = "Resistor  Layer  I/Imax  X  Y%s  Violation  Width\n   (um) (um)%s Level (um)\n\n" % (
        ("  X2  Y2", " (um) (um)") if ends else ("", ""))
    em = text(head, em_rows, lambda r: "%s   %s  %.3f  %s  %d  %s\n" % (
        r[1], r[2], r[8] / 9.0, "  ".join(um(*r[3:7 if ends else 5])), r[8], um(r[7])[0]))
    line = " %s   %s   0.700000   80.500ns   %.5f   0.750000   0.65   %s   %s   %d\n"
    ird = text(IRD_HEADER, ird_rows, lambda r: line % (r[1:3] + (r[6],) + um(*r[3:5]) + (r[5],)))
    return Pair(em, ird, list(em_rows), list(ird_rows))


def pair(rng, count, ends=False, nets=("NETA",), odd=True, slanted=False, span=300000):
    """A random Pair with `count` resistors per net: wires and vias. The IR-drop rows of a net are sorted by the drop,
    so the two ends of a resistor are far apart, except where their drops are equal. odd: also resistors with one end or
    none in the IR-drop table, some that the EM table lacks, some with a third position, and names that the EM table has
    twice. slanted: also wires in all four slanted directions. The nets use the same names."""
    em, ird = [], []
    for net in nets:
        names = rng.sample(range(1001, 1001 + 20 * count), count)
        rows, drops = [], []
        for n in names:
            layer = rng.choice(LAYERS)
            x, y = rng.randrange(span), rng.randrange(span)
            u, v = x, y
            if layer[0] == "M":
                far = rng.randrange(1, 60000)
                u, v = rng.choice([(x + far, y), (x, y + far)] + (
                    [(x + a * far, y + b * (far // 2 + 1)) for a in (1, -1) for b in (1, -1)] if slanted else []))
            wire = (net, "R%d_%d" % (1 + n % 3, n), layer, x, y, u, v, rng.randrange(400, 9000), rng.randint(1, 10))
            kind = rng.random() if odd else 1.0
            if kind > 0.1:
                rows.append(wire)
            if 0.1 < kind < 0.2:                      # the name once more, with another shape
                rows.append(wire[:3] + (y, x, y, x) + wire[7:])
            at = [(x, y), (u, v)]
            if 0.15 < kind < 0.3:
                at = [rng.choice(at)]
            elif 0.3 < kind < 0.35:
                at = []
            elif 0.35 < kind < 0.4:
                at.append((x + 7, y))
            drop = rng.uniform(0, 9)
            for k, place in enumerate(at):
                if k and rng.random() < 0.8:
                    drop = rng.uniform(0, 9)
                drops.append((net, wire[1], layer) + place + (min(10, 1 + int(drop)), round(drop, 5)))
        rng.shuffle(rows)
        rng.shuffle(drops)
        em += rows
        ird += sorted(drops, key=lambda r: -r[6])
    return pair_of(em, ird, ends)
