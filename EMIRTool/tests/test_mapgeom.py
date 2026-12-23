"""Shapes, picture and selection against brute force on small random cases."""
import os
import random
import tempfile
import unittest
from fractions import Fraction

import mapfiles as F
from common import ROOT  # noqa: F401  (sets the module path)

from emirtool import asciimap as A
from emirtool import mapgeom as G
from emirtool.core import FlowError

D = 1e4                                               # database units per um


@unittest.skipIf(A.np is None, "no numpy")
class Geometry(unittest.TestCase):
    def table(self, text, kind="em"):
        with tempfile.TemporaryDirectory(prefix="emir geom ") as d:
            path = os.path.join(d, "xa-NETA_irms.ascii")
            with open(path, "w") as fh:
                fh.write(text)
            return A.read(path, kind)

    def shapes(self, rows):
        """rows: (layer, x, y, x2, y2, width, level) in database units."""
        return G.make_shapes(self.table(F.ends([(r[0],) + tuple("%.4f" % (v / D) for v in r[1:6]) + (r[6],)
                                                for r in rows])))

    def boxes(self, s):
        return list(zip(*(a.tolist() for a in (s.x1, s.y1, s.x2, s.y2))))

    def random_shapes(self, rng, n, span=100):
        rows = []
        for _ in range(n):
            x, y, w = rng.randint(-span, span), rng.randint(-span, span), rng.choice([0, 1, 2, 3, rng.randint(1, 40)])
            kind = rng.choice("hvps")
            x2 = x + (rng.randint(-60, 60) if kind in "hs" else 0)
            y2 = y + (rng.randint(-60, 60) if kind in "vs" else 0)
            rows.append((rng.choice(["M1", "M2", "V1", "M3"]), x, y, x2, y2, w, rng.randint(1, 10)))
        return rows


class Rectangles(Geometry):
    def test_forms(self):
        s = self.shapes([("M1", 100, 50, 300, 50, 20, 1), ("M1", 300, 50, 100, 50, 21, 1),
                         ("M2", 10, 400, 10, -100, 4, 2), ("V1", 7, 8, 7, 8, 6, 3), ("V1", 7, 8, 7, 8, 1, 3)])
        self.assertEqual(self.boxes(s), [(100, 40, 300, 60), (100, 40, 300, 61), (8, -100, 12, 400), (4, 5, 10, 11),
                                         (7, 8, 8, 9)])
        self.assertEqual((s.points, s.slanted, s.thin, s.index, s.rows, len(s)), (False, 0, 0, None, 5, 5))

    def test_no_width(self):
        s = self.shapes([("M1", 100, 50, 300, 50, 0, 1), ("V1", 5, 5, 5, 5, 0, 1), ("V1", 5, 5, 5, 5, 2, 1)])
        self.assertEqual((self.boxes(s)[:2], s.thin), ([(100, 50, 300, 51), (5, 5, 6, 6)], 2))
        s = G.make_shapes(self.table("Resistor  Layer  X  Y  Level\nR1_1 M1 1 2 3\nR1_2 M1 0 0 3\n"))
        self.assertEqual((self.boxes(s), s.thin, s.points), ([(10000, 20000, 10001, 20001), (0, 0, 1, 1)], 2, True))

    def test_points(self):
        s = G.make_shapes(self.table(F.em([F.EM_ROW])))                   # x 10.12345, y 250.5, width 0.2
        self.assertEqual((self.boxes(s), s.points, s.thin), ([(100234, 2504000, 102234, 2506000)], True, 0))
        s = G.make_shapes(self.table(F.IRD_HEADER + F.IRD_ROW, "ird"))
        self.assertEqual((self.boxes(s), s.points, s.thin), ([(123000, 401000, 123001, 401001)], True, 1))

    def test_slanted(self):
        s = self.shapes([("M1", 0, 0, 10, 0, 2, 1), ("M8", 0, 0, 100, -50, 20, 9), ("M1", 0, 0, 0, 10, 2, 1)])
        self.assertEqual((s.slanted, s.rows, len(s), s.index.tolist()), (1, 3, 8, [0] + [1] * 6 + [2]))
        self.assertEqual(self.boxes(s)[1:7], [(20 * k - 10, -10 * k - 10, 20 * k + 10, -10 * k + 10) for k in range(6)])
        self.assertEqual((s.level.tolist(), s.layer.tolist()), ([1] + [9] * 6 + [1], [0] + [1] * 6 + [0]))
        s = self.shapes([("M8", 0, 0, 10 ** 6, 10 ** 6, 1, 9)])            # bounded
        self.assertEqual((len(s), self.boxes(s)[0], self.boxes(s)[-1]),
                         (G.MAX_CHAIN, (0, 0, 1, 1), (10 ** 6, 10 ** 6, 10 ** 6 + 1, 10 ** 6 + 1)))
        rng = random.Random(4)
        for _ in range(100):                                              # neighbours touch: no gaps
            x, y, w = rng.randint(1, 99), rng.randint(1, 99), rng.randint(1, 30)
            b = self.boxes(self.shapes([("M1", 0, 0, x, y, w, 1)]))
            self.assertTrue(all(p[2] >= q[0] and p[3] >= q[1] for p, q in zip(b, b[1:])), (x, y, w))

    def test_slanted_from_both_ends(self):
        """The same squares whichever end comes first, also where a centre lies in the middle of two units, and those of
        exact fractions, rounded half to even."""
        rng = random.Random(8)
        lines = [(271, -167, 37), (393, 6, 22), (167, -198, 37)]          # a rounded quotient differs here
        lines += [(rng.randint(-900, 900), rng.randint(-900, 900), rng.randint(1, 60)) for _ in range(300)]
        for p, q, w in lines:
            if p == q:
                continue
            for y, v in ((p, q), (-p, -q)):                               # rising and falling
                there = self.boxes(self.shapes([("M1", p, y, q, v, w, 1)]))
                back = self.boxes(self.shapes([("M1", q, v, p, y, w, 1)]))
                self.assertEqual(there, back[::-1], (p, q, w))
                steps = -(-abs(q - p) // w)
                centres = [round(Fraction(p * steps + (q - p) * k, steps)) for k in range(steps + 1)]
                self.assertEqual([b[0] + w // 2 for b in there], centres)

    def test_ends_of_the_range(self):
        m = A.COORD_MAX
        s = self.shapes([("M1", m, m, m, m, 1, 1), ("M1", -m, -m, -m, -m, 9, 1), ("M1", m, m, m, m, 9, 1)])
        self.assertEqual(self.boxes(s), [(m - 1, m - 1, m, m), (-m, -m, 5 - m, 5 - m), (m - 4, m - 4, m, m)])
        for view in ((-m, -m, m, m), (-2 ** 40, -2 ** 40, 2 ** 40, 2 ** 40)):
            self.assertGreater(int((G.render(s, view, (50, 40))[0] > 0).sum()), 0)

    def test_no_rows(self):
        s = G.make_shapes(self.table(F.EM_HEADER))
        image, dimmed = G.render(s, (0, 0, 10, 10), (4, 3))
        self.assertEqual((len(s), image.shape, image.any(), dimmed.any()), (0, (3, 4), False, False))
        self.assertEqual(G.pick(s, (0, 0), 5).tolist(), [])


class Picture(Geometry):
    def brute(self, s, view, size, layers, highlight):
        """The pixel rule with exact fractions."""
        (x1, y1, x2, y2), (width, height) = view, size
        dx, dy = Fraction(x2 - x1, width), Fraction(y2 - y1, height)
        image, dimmed = [[0] * width for _ in range(height)], [[False] * width for _ in range(height)]
        items = list(zip(self.boxes(s), s.level.tolist(), s.layer.tolist()))
        for r in range(height):
            low, high = y2 - (r + 1) * dy, y2 - r * dy
            for c in range(width):
                left, right = x1 + c * dx, x1 + (c + 1) * dx
                for b, level, layer in items:
                    if (layers is None or layer in layers) and (
                            b[0] < right and b[2] > left and b[1] < high and b[3] > low):
                        if highlight is None or layer in highlight:
                            image[r][c] = max(image[r][c], level)
                        else:
                            dimmed[r][c] = True
        return image, dimmed

    def test_against_brute_force(self):
        rng = random.Random(20261223)
        filled = dims = 0
        views = [(-170, -170, 170, 170), (-1000, -900, 1100, 1000), (0, 0, 7, 5), (20, -30, 21, -29),
                 (-50, -50, 60, 40), (500, 500, 600, 600), (-9000, -9000, 9000, 9000)]
        block = G.BLOCK
        try:
            for k in range(70):
                G.BLOCK = rng.choice([1, 3, block])
                s = self.shapes(self.random_shapes(rng, rng.randint(1, 25)))
                view, size = views[k % 7], (rng.randint(1, 17), rng.randint(1, 13))
                for layers, highlight in ((None, None), ([0, 2], None), (None, [1]), ([0, 1], [1, 3]), ([], None),
                                          (None, []), ([99], [0])):
                    image, dimmed = G.render(s, view, size, layers, highlight)
                    self.assertEqual((image.shape, str(image.dtype), str(dimmed.dtype)), (size[::-1], "uint8", "bool"))
                    self.assertEqual((image.tolist(), dimmed.tolist()), self.brute(s, view, size, layers, highlight),
                                     (k, view, size, layers, highlight))
                    filled, dims = filled + int(image.any()), dims + int(dimmed.any())
        finally:
            G.BLOCK = block
        self.assertGreater(min(filled, dims), 50)

    def test_small_shapes_and_orientation(self):
        s = self.shapes([("V1", 0, 0, 0, 0, 1, 3), ("V1", 999999, 999999, 999999, 999999, 1, 10)])
        image, _ = G.render(s, (0, 0, 10 ** 6, 10 ** 6), (4, 3))
        self.assertEqual(image.tolist(), [[0, 0, 0, 10], [0, 0, 0, 0], [3, 0, 0, 0]])

    def test_edges_do_not_count(self):
        s = self.shapes([("M1", 10, 10, 20, 10, 10, 5)])                   # x 10 ... 20, y 5 ... 15
        image, _ = G.render(s, (0, 0, 30, 30), (3, 6))
        self.assertEqual(image.tolist(), [[0, 0, 0]] * 3 + [[0, 5, 0]] * 2 + [[0, 0, 0]])
        self.assertFalse(G.render(s, (20, 0, 30, 30), (3, 3))[0].any())

    def test_wrong_view(self):
        s = self.shapes([("M1", 0, 0, 0, 0, 1, 3)])
        for view, size in (((0, 0, 0, 5), (4, 4)), ((0, 5, 5, 0), (4, 4)), ((0, 0, 5, 5), (0, 4))):
            with self.assertRaisesRegex(FlowError, "nothing to draw"):
                G.render(s, view, size)


class Pick(Geometry):
    def test_against_brute_force(self):
        rng, hits = random.Random(7), 0
        for _ in range(60):
            rows = self.random_shapes(rng, 40, 25)
            s = self.shapes(rows)
            index = range(len(s)) if s.index is None else s.index.tolist()
            x, y, t = rng.choice([rng.uniform(-30, 30), rng.randint(-30, 30)]), rng.randint(-30, 30), rng.choice([0, 1, 7.5])
            for layers in (None, [0, 1]):
                found = set(i for i, b, layer in zip(index, self.boxes(s), s.layer.tolist())
                            if b[0] - t <= x < b[2] + t and b[1] - t <= y < b[3] + t
                            and (layers is None or layer in layers))
                want = sorted(found, key=lambda i: (-rows[i][6], i))
                self.assertEqual(G.pick(s, (x, y), t, layers).tolist(), want)
                hits += len(want)
        self.assertGreater(hits, 100)


if __name__ == "__main__":
    unittest.main()
