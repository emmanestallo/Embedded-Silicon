"""Load and drawing time of the result viewer core on a synthetic EM table; not a unit test.

    python3 tests/bench_results.py [ROWS] [--dir DIR]

ROWS: default 1000000. DIR: where the temporary folder with the file (about 225 bytes per row) is made. Budgets, for the
development machine: load 3 s per million rows, 60 bytes of table per row, 0.5 s for each picture of 1600 x 1000
pixels. Ends with PASS or FAIL.
"""
import argparse
import os
import random
import resource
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
SIZE, LOAD, DRAW, BYTES = (1600, 1000), 3.0, 0.5, 60
FIELD = 2000.0                                        # um


def write(path, rows):
    """Wires of M1 ... M8, alternating in direction, short on the lower layers, and vias V1 ... V7."""
    rng = random.Random(1)
    with open(path, "w") as fh:
        fh.write(HEADER)
        block = []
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
            if len(block) == 20000 or i == rows - 1:
                fh.write("".join(block))
                block = []


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("rows", nargs="?", type=int, default=1000000)
    p.add_argument("--dir")
    args = p.parse_args()
    bad = []

    def result(name, value, limit, unit):
        good = value <= limit
        print("%s %s: %.3f %s (budget %.3f)" % ("PASS" if good else "FAIL", name, value, unit, limit))
        if not good:
            bad.append(name)
    with tempfile.TemporaryDirectory(prefix="emir_bench_", dir=args.dir) as folder:
        path = os.path.join(folder, "xa-NETA_irms.ascii")
        write(path, args.rows)
        print("%d rows, file of %.1f MB, Python %d.%d.%d, numpy %s" % (
            (args.rows, os.path.getsize(path) / 1e6) + sys.version_info[:3] + (A.np.__version__,)))
        t0 = time.perf_counter()
        table = A.read(path, "em")
        t1 = time.perf_counter()
    if table.rows != args.rows:
        bad.append("rows")
        print("FAIL rows: %d, expected %d" % (table.rows, args.rows))
    result("load", t1 - t0, LOAD * args.rows / 1e6, "s")
    result("table memory", table.bytes_per_row(), BYTES, "bytes per row")
    t0 = time.perf_counter()
    shapes = G.make_shapes(table)
    t1 = time.perf_counter()
    table.summary()
    print("info shapes: %.3f s, summary: %.3f s" % (t1 - t0, time.perf_counter() - t1))
    full = [int(-A.DBU_PER_UM), int(-A.DBU_PER_UM), int(FIELD * 1.1 * A.DBU_PER_UM), int(FIELD * 1.1 * A.DBU_PER_UM)]
    for zoom in (1, 10, 1000):
        middle, half = (full[0] + full[2]) // 2, (full[2] - full[0]) // (2 * zoom)
        view = (middle - half, middle - half, middle + half, middle + half)
        t0 = time.perf_counter()
        image, _ = G.render(shapes, view, SIZE)
        t1 = time.perf_counter()
        result("render zoom %dx" % zoom, t1 - t0, DRAW, "s, %d pixels drawn" % A.np.count_nonzero(image))
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    print("info peak memory of the process: %.0f MB" % (peak / 1e6))
    print("BENCH %s" % ("FAIL: " + ", ".join(bad) if bad else "PASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
