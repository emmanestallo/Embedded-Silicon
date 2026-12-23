"""The parts of the result map that need no Qt: colours, view arithmetic, background work, prepared data."""
import gc
import os
import random
import tempfile
import threading
import time
import unittest
import weakref

import mapfiles as F
from common import ROOT, wait_for  # noqa: F401  (sets the module path)

from emirtool import asciimap as A
from emirtool import mapview as M
from emirtool import results as R
from emirtool.background import Latest, Task
from emirtool.gui import theme

View = M.View


def oklab(color):
    """OKLab of a colour, for distances as the eye sees them."""
    r, g, b = [(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for c in (v / 255.0 for v in M.rgb(color))]
    lms = [sum(k * c for k, c in zip(row, (r, g, b))) ** (1 / 3.0) for row in (
        (.4122214708, .5363325363, .0514459929), (.2119034982, .6806995451, .1073969566),
        (.0883024619, .2817188376, .6299787005))]
    return [100 * sum(k * c for k, c in zip(row, lms)) for row in (
        (.2104542553, .7936177850, -.0040720468), (1.9779984951, -2.4285922050, .4505937099),
        (.0259040371, .7827717662, -.8086757660))]


def distance(a, b):
    return sum((p - q) ** 2 for p, q in zip(oklab(a), oklab(b))) ** 0.5


class Colors(unittest.TestCase):
    def test_levels_differ(self):
        colors = [c for _, c in M.LEVEL_COLORS]
        self.assertEqual(len(colors), A.LEVELS)
        self.assertEqual(M.rgb("#1A02FF"), (26, 2, 255))
        self.assertAlmostEqual(oklab("#FFFFFF")[0], 100, 3)
        for k, a in enumerate(colors):
            for b in colors[:k]:
                self.assertGreater(distance(a, b), 16, (a, b))
        self.assertGreater(distance(colors[9], colors[8]), 20)

    def test_against_both_themes(self):
        for name in ("dark", "light"):
            c = theme.colors(name)
            for color in [x for _, x in M.LEVEL_COLORS]:
                self.assertGreater(distance(color, c["editor"]), 18, (name, color))
                self.assertGreater(distance(color, M.DIMMED[c["dark"]]), 14, (name, color))
            self.assertGreater(distance(c["editor"], M.DIMMED[c["dark"]]), 18, name)


class Views(unittest.TestCase):
    def test_pixels_and_points(self):
        v = View(1000, 2000, 10.0, 40, 30)
        self.assertEqual((v.box, v.size), ((1000, 2000, 1400, 2300), (40, 30)))
        self.assertEqual((v.pixel(1000, 2300), v.pixel(1400, 2000), v.pixel(1100, 2200)), ((0, 0), (40, 30), (10, 10)))
        self.assertEqual((v.point(0, 0), v.point(10, 10)), ((1000, 2300), (1100, 2200)))
        self.assertEqual(v.moved(5, -2).box, (950, 1980, 1350, 2280))      # content to the right and up
        self.assertEqual(v.resized(20, 50).box, (1100, 1900, 1300, 2400))  # same centre (1200, 2150)

    def test_fit(self):
        """A box of 920 x 100 um in 1000 x 500 pixels: 1 um per pixel in x, centred, square pixels."""
        v = M.fit((0, 0, 9200000, 1000000), 1000, 500)
        self.assertEqual(v, View(-400000, -2000000, 10000.0, 1000, 500))
        self.assertEqual(M.widest((0, 0, 9200000, 1000000), 1000, 500), 4 * 9200.0)
        v = M.fit((50000, 50000, 50001, 50001), 100, 200)                  # one point: 1 um across the map
        self.assertEqual(round(v.scale, 3), 108.696)
        self.assertLessEqual(max(abs(c - 50000.5) for c in v.point(50, 100)), 0.5)
        self.assertGreaterEqual(M.fit((0, 0, 1, 1), 100000, 100000).scale, 1)
        self.assertEqual(M.fit((0, 0, 9, 9), 0, 0).size, (1, 1))           # a widget without a size yet

    def test_zoom_keeps_the_point(self):
        v = View(0, 0, 100.0, 200, 100)
        self.assertEqual(v.zoomed(0.5, 50, 25, 1e9), View(2500, 3750, 50.0, 200, 100))       # by hand: (5000, 7500)
        rng = random.Random(3)
        for _ in range(3000):
            v = View(rng.randint(-10 ** 9, 10 ** 9), rng.randint(-10 ** 9, 10 ** 9), 10 ** rng.uniform(0, 5),
                     rng.randint(1, 2000), rng.randint(1, 2000))
            px, py = rng.uniform(0, v.width), rng.uniform(0, v.height)
            most = 10 ** rng.uniform(0, 5)
            new = v.zoomed(rng.choice([0.01, 0.8, 1.25, 50]), px, py, most)
            x, y = new.pixel(*v.point(px, py))
            self.assertLess(max(abs(x - px), abs(y - py)), 1, (v, new))
            self.assertTrue(1 <= new.scale <= max(1, most))
            (a, b), box = new.size, new.box
            self.assertLess(abs((box[2] - box[0]) / a - (box[3] - box[1]) / b), 1.01 / min(a, b))      # square

    def test_limits(self):
        v = View(0, 0, 2.0, 100, 100)
        self.assertEqual((v.zoomed(1e-9, 0, 0, 50).scale, v.zoomed(1e9, 0, 0, 50).scale), (1.0, 50.0))

    def test_around(self):
        v = View(0, 0, 9.0, 400, 200).around((1000000, 1000000, 1300000, 1002000), 1e9)
        self.assertEqual((v.scale, v.point(200, 100)), (4500.0, (1150000.0, 1001000.0)))     # 3 x 30 um in 200 pixels
        v = View(0, 0, 9.0, 400, 200).around((0, 0, 1000, 1000), 1e9)
        self.assertEqual(v.scale, 1000.0)                                  # a via: 20 um
        self.assertEqual(View(0, 0, 9.0, 400, 200).around((0, 0, 1000, 1000), 5.0).scale, 5.0)

    def test_overlap(self):
        old = View(0, 0, 10.0, 100, 100)
        self.assertEqual(M.overlap(old, old), ((0, 0, 100, 100), (0, 0, 100, 100)))
        self.assertEqual(M.overlap(old, old.moved(30, 0)), ((0, 0, 70, 100), (30, 0, 70, 100)))
        self.assertEqual(M.overlap(old, View(500, 500, 5.0, 100, 100)), ((50, 0, 50, 50), (0, 0, 100, 100)))
        self.assertEqual(M.overlap(old, View(-500, -500, 20.0, 100, 100)), ((0, 0, 100, 100), (25, 25, 50, 50)))
        self.assertIsNone(M.overlap(old, old.moved(100, 0)))

    def test_scale_bar(self):
        for scale, most, want in ((10000, 140, (100, 100)), (10000, 100, (100, 100)), (10000, 99, (50, 50)),
                                  (10000, 49, (20, 20)), (3000, 140, (20, 66.67)), (1, 140, (0.01, 100))):
            got = M.scale_bar(float(scale), most)
            self.assertEqual((got[0], round(got[1], 2)), want, (scale, most))
        rng = random.Random(5)
        for _ in range(2000):
            length, pixels = M.scale_bar(10 ** rng.uniform(0, 6), 140)
            self.assertTrue(140 / 2.51 < pixels < 140.001, (length, pixels))
            self.assertIn(("%e" % length).split("e")[0], ("1.000000", "2.000000", "5.000000"))

    def test_natural_order(self):
        names = ["V10", "M10", "M2", "m2", "M1", "V1", "", "M2_A", "10", "9", "AP"]
        self.assertEqual(sorted(names, key=M.natural), ["", "9", "10", "AP", "M1", "M2", "m2", "M2_A", "M10", "V1",
                                                        "V10"])


class Background(unittest.TestCase):
    def test_task(self):
        t = Task(lambda task: (task.progress(1, 4), 7)[1])
        self.assertTrue(t.join(5))
        self.assertEqual((t.value, t.error, t.share), (7, None, 0.25))
        t = Task(lambda task: 1 // 0)
        t.join(5)
        self.assertIsInstance(t.error, ZeroDivisionError)
        self.assertIn("ZeroDivisionError", t.trace)
        t = Task(lambda task: wait_for(task.is_set))
        self.assertFalse(t.join(0.05))
        t.cancel()
        self.assertTrue(t.join(5) and t.finished() and t.value)

    def test_only_the_newest_result(self):
        gate, seen = threading.Event(), []

        def compute(job):
            seen.append(job)
            gate.wait(5)
            return job * 10
        w = Latest(compute)
        w.request(1)
        wait_for(lambda: seen)
        w.request(2)                                                      # waits, and is replaced
        self.assertEqual(w.request(3), 3)
        self.assertTrue(w.busy())
        gate.set()
        self.assertTrue(w.join(5))
        self.assertEqual(seen, [1, 3])
        w.deliver(1, "late")                                              # an older result arriving last
        self.assertEqual((w.take(), w.take(), w.busy()), ((3, 30, ""), None, False))
        w.deliver(3, "twice")
        self.assertIsNone(w.take())
        w.request(4)
        w.drop()
        self.assertTrue(w.join(5))
        self.assertEqual((w.take(), w.busy()), (None, False))
        w.compute = lambda job: 1 // 0
        number = w.request(5)
        w.join(5)
        found = w.take()
        self.assertEqual((found[:2], "ZeroDivisionError" in found[2]), ((number, None), True))
        self.assertEqual([t for t in threading.enumerate() if t.name.startswith("emirtool")], [])

    def test_a_job_is_freed(self):
        class Data(object):
            pass
        w, job = Latest(lambda job: 1), Data()
        ref = weakref.ref(job)
        w.request(job)
        del job
        w.join(5)
        gc.collect()
        self.assertIsNone(ref())


@unittest.skipIf(A.np is None, "no numpy")
class Prepared(unittest.TestCase):
    def load(self, text, name="xa-NETA_irms.ascii", **kw):
        from emirtool import mapdata as D
        with tempfile.TemporaryDirectory(prefix="emir map ") as d:
            path = os.path.join(d, name)
            with open(path, "w") as fh:
                fh.write(text)
            return D.load(R.find(d).files[0], **kw)

    def test_loaded(self):
        from emirtool import mapdata as D
        rows = [("M10", 0, 0, 10, 0, 1, 3), ("M2", 0, 5, 10, 5, 2, 9), ("M2", 0, 5, 10, 5, 2, 10),
                ("V1", 1, 1, 1, 1, 1, 10), ("M2", 0, 0, 30, 40, 5, 1)]
        d = self.load(F.ends(rows))
        self.assertEqual([d.table.layers[i] for i in d.layers], ["M2", "M10", "V1"])
        self.assertEqual(d.box, (-25000, -25000, 325000, 425000))
        self.assertEqual(d.counts[d.table.layers.index("M2")], [0, 1] + [0] * 7 + [1, 1])
        self.assertEqual((d.worst, d.texts[0]["resname"], len(d.texts)), ([2, 3, 1, 0, 4], "R1_2", 5))
        self.assertEqual(d.notices, ["1 row slanted: drawn as chains of squares, an approximation."])
        text = D.summary_text(d)
        self.assertTrue(text.startswith("NETA, irms: 5 rows, 1 net, largest I/Imax 1.111, 3 rows with I/Imax >= 1, "),
                        text)
        self.assertIn("\nNote: ", text)
        self.assertEqual(D.row_box(d.shapes, 0), (0, -5000, 100000, 5000))
        self.assertEqual(D.row_box(d.shapes, 4), (-25000, -25000, 325000, 425000))          # all squares of the row
        ids = dict((n, i) for i, n in enumerate(d.table.layers))
        self.assertEqual(D.rows_at(d, (50000, 50000), 0, None), [2, 1, 4])
        self.assertEqual(D.rows_at(d, (12000, 12000), 0, None), [3, 4])
        self.assertEqual(D.rows_at(d, (12000, 12000), 0, None, [ids["M2"]]), [4])
        self.assertEqual(D.rows_at(d, (12000, 12000), 0, None, [ids["M10"]]), [3, 4])        # none there: the others
        self.assertEqual(D.rows_at(d, (12000, 12000), 0, [ids["M10"]]), [])

    def test_worst_of_one_level(self):
        """Rows of level 10 are ordered by their value."""
        from emirtool import mapdata as D
        text = "Resistor  Layer  I/Imax  X  Y  Violation  Width\n    (um) (um) Level (um)\n\n" + F.NET % "NETA"
        text += "".join(
            "R1_%d M1 %s 5 5 %d 1\n" % row for row in ((1, "1.2", 10), (2, "3.5", 10), (3, "0.5", 5), (4, "2.0", 10)))
        d = self.load(text)
        self.assertEqual(D.rows_at(d, (50000, 50000), 0, None), [1, 3, 0, 2])

    def test_notices(self):
        d = self.load(F.em([F.EM_ROW]))
        self.assertEqual(len(d.notices), 1)
        for part in ("not the real shape", "add x2 y2 to `asciicols em` in the RA Tcl file"):
            self.assertIn(part, d.notices[0])
        d = self.load(F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW, "xa-NETA_vmax.ascii")
        self.assertEqual(d.notices, ["IR-drop table: the ends of the resistors are drawn as points."])
        d = self.load(F.EM_HEADER)
        self.assertEqual((d.box, d.worst, d.layers, d.counts), (None, [], [], []))
        d = self.load("Resistor  Layer  X  Y  X2  Y2  Violation\n    (um) (um) (um) (um) Level\n\nR1_1 M1 1 1 2 1 3\n")
        self.assertEqual((d.worst, len(d.notices)), ([], 2))
        self.assertIn("No list of the worst rows", d.notices[1])

    def test_counts_in_blocks(self):
        from emirtool import mapdata as D
        block, D.G.BLOCK = D.G.BLOCK, 7
        try:
            d = self.load(F.power_grid(40, 30))
        finally:
            D.G.BLOCK = block
        t = d.table.data
        for i in range(len(d.table.layers)):
            for k in range(11):
                self.assertEqual(d.counts[i][k], int(((t["layer"] == i) & (t["level"] == k)).sum()))

    def test_cancel(self):
        done = []

        class Stop(object):
            def is_set(self):
                return bool(done)
        with self.assertRaises(A.Cancelled):
            self.load(F.em([F.EM_ROW]), progress=lambda a, b: done.append(a), cancel=Stop())

    def test_paint(self):
        from emirtool import mapdata as D
        image = A.np.array([[0, 1], [10, 0]], A.np.uint8)
        dimmed = A.np.array([[True, True], [False, False]])
        got = D.paint(image, dimmed, "#010203", "#040506")
        self.assertEqual(got, bytes((4, 5, 6) + M.rgb(M.LEVEL_COLORS[0][1]) + M.rgb(M.LEVEL_COLORS[9][1]) + (1, 2, 3)))
        self.assertEqual(image.tolist(), [[0, 1], [10, 0]])


if __name__ == "__main__":
    unittest.main()
