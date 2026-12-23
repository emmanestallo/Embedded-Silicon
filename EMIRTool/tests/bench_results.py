"""Load and drawing time of the result viewer core on synthetic tables, alone and with a second table; not a unit test.

    python3 tests/bench_results.py [ROWS] [--dir DIR]

ROWS: resistors, default 1000000; the IR-drop table has twice as many rows, sorted by the drop, so that the two ends of
a resistor are far apart. DIR: where the temporary folder with the files (about 600 bytes per resistor) is made.
Budgets, for the development machine: load 3 s per million rows, 60 bytes of table per row, 0.5 s for each picture of
1600 x 1000 pixels; for a file with its partner 4.5 s per million resistors, 1 s of it for the join. Each load with or
without a partner runs in a process of its own, for its peak memory. Ends with PASS or FAIL.
"""
import argparse
import os
import random
import resource
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from emirtool import asciimap as A  # noqa: E402
from emirtool import mapgeom as G  # noqa: E402

HEADER = """\
Resistor       Layer     I,current      I/Imax    I,threshold      X           Y           X2          Y2        Area      Violation  EM Length      Width      Length    Wire Length1  Wire Length2  Wire Width1   Wire Width2
                          (uA)                     (uA)           (um)        (um)        (um)        (um)      (um*um)    Level        (um)         (um)        (um)          (um)          (um)          (um)          (um)


Processing net: NETA

"""
PLAIN = "Resistor  Layer  I,current(uA)  I/Imax  I,threshold(uA)  X(um)  Y(um)  Violation  Width(um)\n" \
        "                                                                       Level\n\nProcessing net: NETA\n\n"
DROPS = "Resistor       Layer            Voltage(V)    Time(ns)    IRDrop(mV)      Vmax(V)        IRDrop(%)      X  " \
        "         Y       Level \n\nProcessing net: NETA\n\n"
SIZE, LOAD, DRAW, BYTES = (1600, 1000), 3.0, 0.5, 60
BOTH, JOIN = 4.5, 1.0                                 # s per million resistors, for the partner
FIELD = 2000.0                                        # um


def path_of(folder, analysis):
    return os.path.join(folder, "xa-NETA_%s.ascii" % analysis)


def write(folder, rows):
    """Wires of M1 ... M8, alternating in direction, short on the lower layers, and vias V1 ... V7: irms with x2 and y2,
    imax without them, vmax with the ends."""
    rng, ends, layers = random.Random(1), A.np.empty((4, rows)), A.np.empty(rows, A.np.uint8)
    with open(path_of(folder, "irms"), "w") as fh, open(path_of(folder, "imax"), "w") as plain:
        fh.write(HEADER)
        plain.write(PLAIN)
        block, short = [], []
        for i in range(rows):
            layer = rng.randrange(15)
            level = layer // 2 + 1
            x, y, ratio = rng.uniform(0, FIELD), rng.uniform(0, FIELD), rng.random() ** 3 * 1.3
            width = 0.05 * 1.5 ** level
            length = 0.0 if layer % 2 else width * rng.uniform(2, 40)
            x2, y2 = (x + length, y) if level % 2 else (x, y + length)
            block.append("R1_%d    %s%d         %.4f       %.3f      %.3f      %.5f     %.5f     %.5f     %.5f     %.5f   %d"
                         "              %.2f    %.6f      %.4f          %.2f           1         0.1         0.1\n" % (
                             i, "V" if layer % 2 else "M", level, ratio * 20, ratio, 20, x, y, x2, y2, width * length,
                             min(10, int(ratio * 9) + 1), length + 30, width, length, length + 30))
            short.append("R1_%d    %s%d         %.4f       %.3f      %.3f      %.5f     %.5f   %d    %.6f\n" % (
                i, "V" if layer % 2 else "M", level, ratio * 20, ratio, 20, x, y, min(10, int(ratio * 9) + 1), width))
            ends[:, i], layers[i] = (x, y, x2, y2), layer
            if len(block) == 20000 or i == rows - 1:
                fh.write("".join(block))
                plain.write("".join(short))
                block, short = [], []
    drop = A.np.random.default_rng(1).random(2 * rows) ** 3 * 9.99
    order = A.np.argsort(-drop, kind="stable")
    with open(path_of(folder, "vmax"), "w") as fh:
        fh.write(DROPS)
        for a in range(0, 2 * rows, 20000):
            part = order[a:a + 20000]
            i, second = part % rows, part // rows * 2
            fh.write("".join(
                " R1_%d     %s%d              %.6f      80.500ns     %.5f    0.750000        %.2f      %.4f      %.4f  "
                "   %d  \n" % (n, "V" if k % 2 else "M", k // 2 + 1, 0.75 - v / 1000, v, v / 7.5, x, y, int(v) + 1)
                for n, k, v, x, y in zip(i.tolist(), layers[i].tolist(), drop[part].tolist(), ends[second, i].tolist(),
                                         ends[second + 1, i].tolist())))


BAD = []


def result(name, value, limit, unit):
    good = value <= limit
    print("%s %s: %.3f %s (budget %.3f)" % ("PASS" if good else "FAIL", name, value, unit, limit), flush=True)
    if not good:
        BAD.append(name)


def equal(name, got, want):
    if got != want:
        print("FAIL %s: got %s, expected %s" % (name, got, want))
        BAD.append(name)


def pictures(shapes, name=""):
    full = [int(-A.DBU_PER_UM), int(-A.DBU_PER_UM), int(FIELD * 1.1 * A.DBU_PER_UM), int(FIELD * 1.1 * A.DBU_PER_UM)]
    for zoom in (1, 10, 1000):
        middle, half = (full[0] + full[2]) // 2, (full[2] - full[0]) // (2 * zoom)
        view = (middle - half, middle - half, middle + half, middle + half)
        t0 = time.perf_counter()
        image, _ = G.render(shapes, view, SIZE)
        t1 = time.perf_counter()
        result("render %szoom %dx" % (name, zoom), t1 - t0, DRAW, "s, %d pixels drawn" % A.np.count_nonzero(image))


def peak():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024) / 1e6


def with_partner(folder, analysis, partner, rows):
    """Load one file as the window does, partner '' for none."""
    from emirtool import mapdata, results
    files = dict((r.analysis, r) for r in results.find(folder).files)
    name, real, spent = "%s with %s" % (analysis, partner or "none"), mapdata.join, []

    def timed(*args):
        t0 = time.perf_counter()
        try:
            return real(*args)
        finally:
            spent.append(time.perf_counter() - t0)
    mapdata.join = timed
    data = mapdata.load(files[analysis], partner=files.get(partner))
    count = data.table.rows
    equal(name + " rows", count, rows * (2 if analysis == "vmax" else 1))
    if partner:
        result(name + " join", spent[0], JOIN * rows / 1e6, "s")
        result(name + " load", data.seconds, BOTH * rows / 1e6, "s")
        equal(name + " shapes", (len(data.shapes), sum(c[0] for c in data.counts)), (rows, 0))
    else:
        print("info %s load: %.3f s" % (name, data.seconds))
    s = data.shapes
    own = [a for a in (s.x1, s.y1, s.x2, s.y2, s.level, s.layer, s.index, s.owner) if a is not None and not any(
        a is b for b in data.table.data.values())]
    print("info %s memory: %.1f bytes per row for the table, %.1f for the shapes; peak of the process %.0f MB" % (
        name, data.table.bytes_per_row(), sum(a.nbytes for a in own) / float(count), peak()))
    if partner:
        pictures(s, name + " ")
        t0 = time.perf_counter()
        hits = len(mapdata.rows_at(data, (int(FIELD * 5000), int(FIELD * 5000)), 2000, None))
        print("info %s click: %.3f s, %d rows" % (name, time.perf_counter() - t0, hits))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("rows", nargs="?", type=int, default=1000000)
    p.add_argument("--dir")
    p.add_argument("--load", nargs=3, help=argparse.SUPPRESS)              # folder, analysis, partner: one process
    args = p.parse_args()
    if args.load:
        with_partner(*(args.load + [args.rows]))
        return 1 if BAD else 0
    with tempfile.TemporaryDirectory(prefix="emir_bench_", dir=args.dir) as folder:
        path = path_of(folder, "irms")
        write(folder, args.rows)
        print("%d rows, file of %.1f MB, Python %d.%d.%d, numpy %s" % (
            (args.rows, os.path.getsize(path) / 1e6) + sys.version_info[:3] + (A.np.__version__,)))
        print("IR-drop table: %d rows, file of %.1f MB" % (
            2 * args.rows, os.path.getsize(path_of(folder, "vmax")) / 1e6), flush=True)
        for case in (("vmax", ""), ("vmax", "irms"), ("vmax", "imax"), ("imax", ""), ("imax", "vmax")):
            command = [sys.executable, os.path.abspath(__file__), str(args.rows), "--load", folder] + list(case)
            if subprocess.call(command):
                BAD.append("%s with %s" % case)
        t0 = time.perf_counter()
        table = A.read(path, "em")
        t1 = time.perf_counter()
    equal("rows", table.rows, args.rows)
    result("load", t1 - t0, LOAD * args.rows / 1e6, "s")
    result("table memory", table.bytes_per_row(), BYTES, "bytes per row")
    t0 = time.perf_counter()
    shapes = G.make_shapes(table)
    t1 = time.perf_counter()
    table.summary()
    print("info shapes: %.3f s, summary: %.3f s" % (t1 - t0, time.perf_counter() - t1))
    pictures(shapes)
    print("info peak memory of the process: %.0f MB" % peak())
    print("BENCH %s" % ("FAIL: " + ", ".join(BAD) if BAD else "PASS"))
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
