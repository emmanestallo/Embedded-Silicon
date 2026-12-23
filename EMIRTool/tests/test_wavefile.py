"""The reader of the text waveform file against a slow one on random files, the arithmetic of the curves, the strict
grammar. All files are synthetic and in a layout that is not confirmed for the real tool."""
import gzip
import os
import random
import re
import threading
import tracemalloc
import unittest
from unittest import mock

import wavefiles as F
from common import WorkDir

from emirtool import wavefile as W
from emirtool.core import FlowError

try:
    W.need_numpy()
except FlowError:
    pass
np = W.np
SMALL = F.text([("v(a)", 1, "v"), ("i(vvdd)", 2, "i")], [(0, [(1, 900000), (2, -1250)]), (500, [(2, -98000)])])


class Files(WorkDir):
    def file(self, data, name="xa.out"):
        return self.write(name, data if isinstance(data, bytes) else data.encode())

    def fails(self, data, text, line=None, indices=(1, 2)):
        path = self.file(data)
        with self.assertRaisesRegex(FlowError, re.escape(text)) as c:
            W.read(path, indices)
        if line:
            self.assertTrue(str(c.exception).startswith("%s, line %d: " % (path, line)), c.exception)


class Head(Files):
    """Needs no numpy."""

    def test_header(self):
        data = SMALL.replace(".index v(a)", ".something_else 3\n\n  ; more\n.index v(a)", 1)
        h = W.header(self.file(data))
        self.assertEqual(h.signals, [("v(a)", 1, "v"), ("i(vvdd)", 2, "i")])
        self.assertEqual(dict(h.constants), {".time_resolution": "0.001", ".voltage_resolution": "0.000001",
                                             ".current_resolution": "0.000001", ".something_else": "3"})
        self.assertEqual((h.unknown, h.comments, h.lines, h.timed), ([".something_else"], 2, 9, True))
        self.assertEqual((h.count("v"), h.count("i"), h.resolution("t"), h.resolution("i")), (1, 1, 1e-3, 1e-6))
        self.assertEqual(W.header(self.file(gzip.compress(data.encode()), "packed")).signals, h.signals)
        self.assertEqual(W.header(self.file(data.replace("\n", "\r\n"))).signals, h.signals)

    def test_stops_at_the_first_time(self):
        """What comes behind it is not looked at: a file of any size shows its signals at once."""
        path = self.file(SMALL.encode() + b"\xff\x00 nonsense\n" * 100000)
        with mock.patch.object(W._File, "read", side_effect=AssertionError):
            self.assertEqual(len(W.header(path).signals), 2)

    def test_refused(self):
        head = F.HEAD % ("0.001", "0.000001", "0.000001")
        for data, line, text in (
                (head + ".index v(a) 1\n0\n", 5, "expected `.index <name> <index> v|i`"),
                (head + ".index v(a) x v\n0\n", 5, "expected `.index"),
                (head + ".index v(a) 1 q\n0\n", 5, "expected `.index"),
                (head + ".index v(a) 1 v 7\n0\n", 5, "expected `.index"),
                (head + ".index v(a) 1 v\n.index v(b) 1 v\n0\n", 6, "index 1 is declared a second time, before in "
                                                                    "line 5"),
                (head + ".range 0 5\n0\n", 5, "a keyword line that is not known: '.range 0 5'"),
                (head + ".range x\n0\n", 5, "a keyword line that is not known"),
                (head + ".time_resolution 0.001\n0\n", 5, ".time_resolution stands there a second time"),
                (head.replace("0.001", "0") + "0\n", 2, ".time_resolution must be a number above 0: 0"),
                (head.replace("0.001", "-1") + "0\n", 2, "must be a number above 0"),
                (head + "1 5\n0\n", 5, "an entry before the first time: '1 5'"),
                (head + "TIME v(a)\n", 5, "a line that is not known: 'TIME v(a)'"),
                (head.replace(".time_resolution 0.001\n", "") + "0\n", 4, "no line `.time_resolution <number>`"),
                (".time_resolution 1\n.index i(a) 1 i\n0\n", 3, "no line `.current_resolution <number>`"),
                (b"\x00\x01\x02binary\xff\n", 1, "a line that is not known"),
                (b"x" * (W.MAX_LINE + 5), 1, "longer than"),
                (b"", None, "the file is empty")):
            path = self.file(data)
            with self.assertRaisesRegex(FlowError, re.escape(text)) as c:
                W.header(path)
            if line:
                self.assertTrue(str(c.exception).startswith("%s, line %d: " % (path, line)), c.exception)
        with self.assertRaisesRegex(FlowError, "cannot be read"):
            W.header(self.path("none"))
        path = self.file(gzip.compress(SMALL.encode() * 50)[:60])
        with self.assertRaisesRegex(FlowError, "gzip"):
            W.header(path)

    def test_unchecked_report(self):
        text = "\n".join(W.unchecked_report())
        for word in (W.COMMENT, W.TIME, W.INDEX, "not confirmed") + tuple(W.VALUE.values()):
            self.assertIn(word if word != "not confirmed" else "Unchecked: the layout", text)


@unittest.skipIf(np is None, "no numpy")
class Oracle(Files):
    def random_file(self, r):
        n = r.randint(1, 6)
        numbers = r.sample(range(0, 40), n)
        signals = [("n%d" % k, numbers[k], r.choice("vi")) for k in range(n)]
        t, changes = r.randint(0, 5), []
        for _ in range(r.randint(1, 40)):
            chosen = r.sample(numbers, r.randint(0, n))
            changes.append((t, [(i, r.randint(-10 ** 6, 10 ** 6)) for i in chosen]))
            t += r.randint(1, 50)
        return F.text(signals, changes, r.choice(("0.001", "1", "0.5")), r.choice(("0.000001", "0.001")),
                      r.choice(("0.0000001", "0.01")))

    def compare(self, points, curve, r, last):
        if not points:
            self.assertIsNone(curve)
            return
        for (t, v), t2, v2 in zip(points, curve.t, curve.v):
            self.assertAlmostEqual(t, t2, delta=1e-12 * max(1, abs(t)))
            self.assertAlmostEqual(v, v2, delta=1e-12 * max(1, abs(v)))
        self.assertEqual(len(points), len(curve.t))
        size = max(abs(v) for _, v in points) + 1e-30
        times = [r.uniform(0, last) for _ in range(6)] + [r.choice(points)[0] for _ in range(4)]
        for x in times:
            want, got = F.value(points, x), curve.value(x)
            self.assertEqual(want is None, got is None, (x, points))
            if want is not None:
                self.assertAlmostEqual(want, got, delta=1e-9 * size)
        for a, b in zip(times, times[1:]):
            a, b = min(a, b), max(a, b)
            got = curve.stats(a, b)
            if F.value(points, a) is None or F.value(points, b) is None:
                self.assertIsNone(got)
                continue
            for x, y in zip(F.stats(points, a, b), got):
                self.assertAlmostEqual(x, y, delta=1e-9 * size)
            top = curve.peak(a, b)
            self.assertAlmostEqual(abs(top[1]), max(abs(got.low), abs(got.high)), delta=1e-9 * size)
            self.assertTrue(a <= top[0] <= b)
            self.assertAlmostEqual(F.value(points, top[0]), top[1], delta=1e-9 * size)

    def test_random_files(self):
        """Values, statistics and peaks of 300 files, read in chunks of any length, blocks of 4 points."""
        r = random.Random(15)
        with mock.patch.object(W, "BLOCK", 4):
            for n in range(300):
                data = self.random_file(r)
                want = F.parse(data)
                ends = "\r\n" if n % 5 == 0 else "\n"
                raw = data.replace("\n", ends).encode()
                chosen = r.sample(sorted(want), r.randint(0, len(want)))
                w = W.read(self.file(gzip.compress(raw) if n % 7 == 0 else raw), chosen, chunk=r.choice((1, 7, 50, 10000)))
                self.assertEqual(sorted(w.curves), sorted(chosen))
                lines = [x for x in data.split("\n") if x and x[0].isdigit()]
                self.assertEqual((w.times, w.entries), (sum(" " not in x for x in lines), sum(" " in x for x in lines)))
                for index in chosen:
                    self.compare(want[index], w.curves[index], r, w.last)

    def test_long_curve_with_blocks(self):
        """The blocks of the real size, at borders of blocks and next to them."""
        r = random.Random(3)
        n = 3 * W.BLOCK + 1
        for size in (n, n - 1, 2 * W.BLOCK, W.BLOCK, 1, 2):
            t = np.cumsum(np.array([r.randint(1, 9) for _ in range(size)], float))
            v = np.array([r.uniform(-5, 5) for _ in range(size)])
            curve, points = W.Curve(t, v), list(zip(t.tolist(), v.tolist()))
            at = [k for b in range(4) for k in (b * W.BLOCK - 1, b * W.BLOCK, b * W.BLOCK + 1) if 0 <= k < size]
            for i in at:
                for j in at:
                    if j >= i:
                        a, b = t[i], t[j]
                        for x, y in zip(F.stats(points, a, b), curve.stats(a, b)):
                            self.assertAlmostEqual(x, y, places=9)
            self.assertEqual(curve.peak(t[0], t[-1]), max(points, key=lambda p: abs(p[1])))

    def test_average_is_weighted_by_time(self):
        """10 A for 1 s and then 0 A for 9 s, with many points in the first second."""
        t = np.concatenate((np.linspace(0, 1, 1001), [1.0 + 1e-9, 10.0]))
        curve = W.Curve(t, np.concatenate((np.full(1001, 10.0), [0.0, 0.0])))
        s = curve.stats(0, 10)
        self.assertAlmostEqual(s.average, 1.0, places=6)
        self.assertAlmostEqual(s.rms, 10 ** 0.5, places=6)
        ramp = W.Curve(np.array([0.0, 1.0]), np.array([0.0, 3.0])).stats(0, 1)
        self.assertAlmostEqual(ramp.average, 1.5)
        self.assertAlmostEqual(ramp.rms, 3 ** 0.5)

    def test_columns(self):
        """Against the lowest and highest value of the points and the borders of every column, for random views."""
        r = random.Random(8)
        for _ in range(200):
            size = r.randint(1, 400)
            t = np.cumsum(np.array([r.randint(1, 9) for _ in range(size)], float))
            v = np.array([r.uniform(-5, 5) for _ in range(size)])
            points, curve = list(zip(t.tolist(), v.tolist())), W.Curve(t, v)
            a = r.uniform(-20, t[-1])
            b, n = a + r.uniform(0.01, t[-1] * 1.3), r.randint(1, 60)
            low, high = curve.columns(a, b, n)
            for k in range(n):
                p, q = a + (b - a) * k / n, a + (b - a) * (k + 1) / n if k < n - 1 else b
                inside = [y for x, y in points if p <= x <= q] + [y for y in (F.value(points, p), F.value(points, q))
                                                                 if y is not None]
                if not inside:
                    self.assertTrue(np.isnan(low[k]) and np.isnan(high[k]))
                    continue
                self.assertAlmostEqual(low[k], min(inside), places=9)
                self.assertAlmostEqual(high[k], max(inside), places=9)

    def test_spike_of_one_point(self):
        """A peak of a single point is drawn at every zoom that shows it."""
        n = 200001
        v = np.zeros(n)
        v[123457] = -7.0
        curve = W.Curve(np.arange(n, dtype=float), v)
        for wide in (200000, 150000, 9999, 700, 30, 3):
            a = min(n - 1 - wide, 123457 - wide * 0.43) if wide < 123457 else 0
            low, high = curve.columns(a, a + wide, 640)
            self.assertEqual((low.min(), high.max()), (-7.0, 0.0), wide)
            self.assertEqual(int(np.argmin(low)), int((123457 - a) / wide * 640))

    def test_points(self):
        curve = W.Curve(np.arange(10.0), np.arange(10.0))
        self.assertEqual(curve.points(2.5, 5.5, 10)[0].tolist(), [2, 3, 4, 5, 6])
        self.assertIsNone(curve.points(2.5, 5.5, 4))
        self.assertEqual(len(curve.points(-1, 99, 10)[0]), 10)


@unittest.skipIf(np is None, "no numpy")
class Data(Files):
    def test_example(self):
        w = W.read(self.file(SMALL), [2])
        self.assertEqual((w.first, w.last, w.times, w.entries, w.partial, w.grew), (0.0, 0.5, 2, 3, False, False))
        self.assertEqual(w.curves[2].v.tolist(), [-1250 * 1e-6, -98000 * 1e-6])
        self.assertEqual(W.read(self.file(SMALL), [1]).curves[1].t.tolist(), [0.0, 0.5])       # keeps its value

    def test_edges(self):
        one = F.text([("i(a)", 3, "i"), ("i(b)", 4, "i")], [(7, [(3, 5)])], current="1")
        w = W.read(self.file(one), [3, 4])
        self.assertEqual((w.first, w.last, w.curves[4]), (0.007, 0.007, None))
        self.assertEqual((w.curves[3].stats(0.007, 0.007), w.curves[3].peak(0, 1)), ((5, 5, 5, 5), (0.007, 5.0)))
        self.assertEqual([x.tolist() for x in w.curves[3].columns(0, 1, 2)][0][0], 5.0)
        empty = W.read(self.file(F.text([], [(0, []), (5, [])])))
        self.assertEqual((empty.curves, empty.times), ({}, 2))
        with self.assertRaisesRegex(FlowError, "no signal has the index 9"):
            W.read(self.file(SMALL), [9])
        self.fails(SMALL[:SMALL.index("\n0\n") + 1], "the file holds no time")
        self.fails(SMALL[:SMALL.index("\n0\n") + 2], "the file holds no time, its last line has no end")
        late = F.text([("i(a)", 1, "i")], [(0, []), (10, [(1, 5)]), (20, [])])
        c = W.read(self.file(late), [1]).curves[1]
        self.assertEqual((c.value(0.005), c.stats(0, 0.02), c.value(0.015)), (None, None, 5 * 1e-6))

    def test_last_line_without_an_end(self):
        """A file that is still written: the rest of a line is no number to use."""
        for cut, last in ((1, -1250), (4, -1250)):                         # `2 -98000` became `2 -98000`, `2 -98`
            w = W.read(self.file(SMALL[:-cut]), [2])
            self.assertEqual((w.partial, w.curves[2].v.tolist()), (True, [last * 1e-6] * 2))
        w = W.read(self.file(SMALL + "10"), [2])                           # a time, or its first digits
        self.assertEqual((w.partial, w.last), (True, 0.5))

    def test_grows_while_it_is_read(self):
        path, calls = self.file(SMALL), []

        def grow(_done, _total):
            calls.append(1)
            if len(calls) == 1:
                with open(path, "ab") as fh:
                    fh.write(b"\n")
        self.assertTrue(W.read(path, [2], grow).grew)

    def test_packed_data_that_ends_early(self):
        self.fails(gzip.compress(F.supply_run().encode())[:-20], "the packed data (gzip) ends too early")

    def test_refused(self):
        n = SMALL.count("\n")
        for more, text in (("500\n", "the time 500 is not larger than the one before, 500"),
                           ("499\n", "the time 499 is not larger"),
                           ("600\n3 5\n", "the index 3 is not declared in the header"),
                           ("600\n1.0 5\n", "1.0 is not the index of a signal"),
                           ("600\n-1 5\n", "-1 is not the index of a signal"),
                           ("600\n1 2 3\n", "neither a time nor an index with a value: '1 2 3'"),
                           ("600\n1 5v\n", "neither a time nor an index with a value"),
                           ("600\n1 nan\n", "neither a time nor an index with a value"),
                           ("600\n1 1e999\n", "a number that is too large"),
                           ("600\n1 1-2\n", "neither a time nor an index with a value"),
                           ("600\n.index v(z) 9 v\n", "a keyword line behind the first time"),
                           ("600\nv(z) 9\n", "neither a time nor an index with a value"),
                           ("600\n1 5\n1 6\n", "a second value of the signal with the index 1 at the time 600"),
                           ("1 5\n1 6\n", "a second value of the signal with the index 1 at the time 500"),
                           ("600\n1 \x00\n", "neither a time nor an index with a value")):
            bad = n + more.count("\n")
            self.fails(SMALL + more + "700\n1 5\n", text, bad)
            path = self.file(SMALL + "; a comment\n\n" + more)
            with self.assertRaisesRegex(FlowError, "line %d: " % (bad + 2)):
                W.read(path, [1, 2], chunk=5)
        self.fails(SMALL.replace("\n0\n", "\n-5\n"), "", None)

    def test_random_faults(self):
        """One damaged line in a file: it is named, whatever the chunks are."""
        r = random.Random(4)
        lines = F.supply_run(400, 10).split("\n")[:-1]
        first = lines.index("0") + 1
        for _ in range(150):
            k = r.randrange(first, len(lines))
            bad = r.choice(("x", "1 2 3", "99 1", "0", ".x 1", "1e", "1..2 3", "2 5.5.5", "2 0x10", "2,5"))
            path = self.file("\n".join(lines[:k] + [bad] + lines[k:]) + "\n")
            with self.assertRaisesRegex(FlowError, "line %d: " % (k + 1)):
                W.read(path, [2], chunk=r.choice((3, 100, 1 << 20)))

    def test_cancel(self):
        path, stop = self.file(F.supply_run(20000)), threading.Event()
        seen = []

        def step(done, total):
            seen.append((done, total))
            if len(seen) == 3:
                stop.set()
        with self.assertRaises(W.Cancelled):
            W.read(path, [2], step, stop, chunk=1000)
        self.assertEqual((len(seen), seen[0][1]), (3, os.path.getsize(path)))
        self.assertLess(seen[2][0], seen[2][1])

    def test_memory_and_order_of_the_time(self):
        """1e6 lines: the memory follows the points of the chosen signal, not the file."""
        n = 200000
        body = ["%d\n1 %d\n2 7\n3 %d\n4 1" % (k * 5, k % 977, -k % 991) for k in range(n)]
        path = self.file(F.text([("s%d" % k, k, "i") for k in (1, 2, 3, 4)], []) + "\n".join(body) + "\n")
        peaks = []
        for chosen in ((), (1,)):
            tracemalloc.start()
            w = W.read(path, chosen, chunk=1 << 18)
            peaks.append(tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()
        self.assertEqual((w.times, w.entries, len(w.curves[1].t)), (n, 4 * n, n))
        self.assertLess(peaks[0], 40e6)                                    # the chunk alone
        self.assertLess(peaks[1] - peaks[0], 5 * 16 * n)


if __name__ == "__main__":
    unittest.main()
