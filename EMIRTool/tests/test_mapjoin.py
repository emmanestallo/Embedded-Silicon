"""The join of an EM table with its IR-drop table, and the shapes that come out of it, against plain loops."""
import os
import random
import tempfile
import threading
import unittest

import mapfiles as F
from common import ROOT  # noqa: F401  (sets the module path)

from emirtool import asciimap as A
from emirtool import mapgeom as G
from emirtool import mapjoin as J
from emirtool import results as R
from emirtool.core import FlowError

WORD = (1 << 64) - 1


def key_of(name):
    """asciimap.name_keys for one name, with Python integers."""
    m0, m1, m2 = 0x9E3779B97F4A7C15, 0xBF58476D1CE4E5B9, 0x94D049BB133111EB
    h = len(name) * m0 & WORD
    for k in range(0, len(name), 8):
        h = (h ^ int.from_bytes(name[k:k + 8], "little")) * m0 & WORD
        h = (h ^ h >> 32) * m1 & WORD
        h ^= h >> 29
    h = (h ^ h >> 30) * m1 & WORD
    h = (h ^ h >> 27) * m2 & WORD
    return h ^ h >> 31


def weak(modulus):
    """A bad replacement of name_keys: different names often have the same key."""
    def keys(buf, starts, lengths):
        return A.np.array([sum(buf[s:s + n]) % modulus for s, n in zip(starts.tolist(), lengths.tolist())], A.np.uint64)
    return keys


@unittest.skipIf(A.np is None, "no numpy")
class Joined(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="emir join ")
        self.addCleanup(td.cleanup)
        self.d = td.name

    def write(self, name, text):
        path = os.path.join(self.d, name)
        with open(path, "w") as fh:
            fh.write(text)
        return path

    def tables(self, pair, **args):
        return (A.read(self.write("xa-NETA_imax.ascii", pair.em), "em", keys=True, **args),
                A.read(self.write("xa-NETA_vmax.ascii", pair.ird), "ird", keys=True, **args))

    def result(self, pair, analysis="vmax", other="imax"):
        """mapdata.load of one file with the other one as partner (None: without)."""
        from emirtool import mapdata as D
        self.tables(pair)
        files = dict((r.analysis, r) for r in R.find(self.d).files)
        return D.load(files[analysis], partner=files[other] if other else None)


class Keys(Joined):
    NAMES = ["", "R", "R1_1001", "R1_10012", "R12_10013", "R1_1002", "R1_1001\0", "x/y[3]", "R2_12345678901", "n" * 16,
             "n" * 17, "\u00b5" * 9, "h" * 5000]

    def test_against_python_integers(self):
        raw = [n.encode() for n in self.NAMES]
        self.assertEqual(A.keys_of(raw).tolist(), [key_of(n) for n in raw])
        self.assertEqual(len(set(A.keys_of(raw).tolist())), len(raw))
        self.assertEqual(A.keys_of([b"R1_1001", b"R2_1234567"]).tolist(),         # the same on every machine
                         [18164245550790737856, 13306596554729606933])
        self.assertEqual(A.keys_of([]).tolist(), [])

    def test_position_in_the_buffer(self):
        """A key does not depend on what stands around the name."""
        for before in range(9):
            for after in (b"", b"\n", b"xyzxyzxyz"):
                buf = b"q" * before + b"R12_10013" + after
                got = A.name_keys(buf, A.np.array([before]), A.np.array([9])).tolist()
                self.assertEqual(got, [key_of(b"R12_10013")])

    def test_many_names(self):
        self.assertEqual(len(A.np.unique(A.keys_of([b"R%d_%d" % (k % 7, k) for k in range(400000)]))), 400000)

    def test_in_a_table(self):
        """Both paths of the reader and every chunk size give the keys of the names; the other columns stay."""
        rng, slow = random.Random(2), 0
        fast = A._Rows._fast
        for k in range(40):
            kind = ("em", "ird")[k % 2]
            path = self.write("xa-NETA_irms.ascii", F.random_map(rng, kind, 60, early=k % 3 == 0, crlf=k % 4 == 0,
                                                                 last=k % 5 != 0))
            plain = A.read(path, kind)
            if k % 8 > 5:
                A._Rows._fast, slow = (lambda *a: None), slow + 1
            try:
                t = A.read(path, kind, chunk=rng.choice([1, 50, 700, A.CHUNK]), keys=True)
            finally:
                A._Rows._fast = fast
            names = [t.row(i)["resname"] for i in range(t.rows)]
            self.assertEqual(t.data["key"].tolist(), [key_of(n.encode()) for n in names])
            self.assertEqual(t.names(range(t.rows)), names)
            self.assertEqual((set(t.data) - set(plain.data), t.bytes_per_row()), ({"key"}, plain.bytes_per_row() + 8))
            for c, v in plain.data.items():
                self.assertEqual(t.data[c].tolist(), v.tolist())
        self.assertGreater(slow, 5)

    def test_chosen_columns(self):
        path = self.write("xa-NETA_vmax.ascii", F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW.replace("0.745100", "--"))
        with self.assertRaisesRegex(FlowError, "column volt holds '--'"):
            A.read(path, "ird")
        t = A.read(path, "ird", columns=("x", "y", "width"), keys=True)      # there is no width; volt is not looked at
        self.assertEqual((sorted(t.data), t.bytes_per_row()), (["key", "net", "offset", "x", "y"], 28))
        self.assertEqual((t.data["x"].tolist(), t.row(0)["volt"]), ([123000], "--"))

    def test_no_names(self):
        path = self.write("xa-NETA_imax.ascii", "Layer  X  Y  Level\nM1 1 2 3\n")
        self.assertFalse([n for n in A.read(path, "em").notes if "resname" in n])
        t = A.read(path, "em", keys=True)
        self.assertNotIn("key", t.data)
        self.assertIn("no title for the column resname: the rows cannot be joined with those of another table", t.notes)
        with self.assertRaisesRegex(FlowError, "has no column resname: add it to `asciicols em`"):
            J.join(t, t, True)

    def test_columns_of_a_header(self):
        path = self.write("xa-NETA_imax.ascii", F.em([F.EM_ROW, "broken"]))
        self.assertEqual(A.columns(path, "em"), F.EM_COLUMNS)
        for bad, text in ((path + "x", "cannot be read"), (self.write("x", "nothing\n"), "no line with column titles"),
                          (path, "expected an IR-drop table")):
            with self.assertRaisesRegex(FlowError, text):
                A.columns(bad, "ird")


class Oracle(Joined):
    def expected(self, pair):
        """The join with a dictionary."""
        ends, first = {}, {}
        for i, r in enumerate(pair.ird_rows):
            ends.setdefault(r[:2], []).append(i)
        out = []
        for e, r in enumerate(pair.em_rows):
            first.setdefault(r[:2], e)
            rows = [(i, pair.ird_rows[i]) for i in ends.get(r[:2], [])]
            at = sorted(set(q[3:5] for _, q in rows))
            out.append((len(rows), max([q[5] for _, q in rows] or [0]), max([q[6] for _, q in rows] or [0]),
                        min(rows, key=lambda q: (-q[1][6], q[0]))[0] if rows else -1, min(3, len(at)),
                        at[0] + at[-1] if at else (0,) * 4, first[r[:2]]))
        return out, [first.get(r[:2], -1) for r in pair.ird_rows]

    def got(self, j, rows):
        first = range(rows) if j.first is None else j.first.tolist()
        return list(zip(j.count.tolist(), j.level.tolist(), [round(v, 5) for v in j.drop.tolist()], j.row.tolist(),
                        j.points.tolist(), zip(*(a.tolist() for a in j.ends)), first)), j.owner.tolist()

    def test_random_tables(self):
        rng, seen = random.Random(20261223), set()
        for k in range(60):
            p = F.pair(rng, rng.randint(1, 80), nets=("NETA", "NETB", "NETC")[:1 + k % 3], ends=k % 2 == 0)
            em, ird = self.tables(p)
            before = [em.data["key"].tolist(), ird.data["key"].tolist()]
            j = J.join(em, ird, True)
            want = self.expected(p)
            self.assertEqual(self.got(j, em.rows), want)
            self.assertEqual([em.data["key"].tolist(), ird.data["key"].tolist()], before)
            repeated = len(p.em_rows) - len(set(r[:2] for r in p.em_rows))
            self.assertEqual((j.repeated, j.left_out, len(j.notes)), (repeated, 0, int(repeated > 0)))
            if repeated:
                self.assertEqual(j.notes, [
                    "xa-NETA_imax.ascii: %d row%s with the name of an earlier row, kept: they have the same IR-drop "
                    "rows"
                    % (repeated, "" if repeated == 1 else "s")])
            seen.update(w[4] for w in want[0])
            seen.update(["alone"] if -1 in want[1] else [])
        self.assertEqual(seen, {0, 1, 2, 3, "alone"})

    def test_ends_far_apart(self):
        """All first ends, then all second ends in another order."""
        n = 500
        at = random.Random(3).sample(range(n), n)
        em = [("NETA", "R1_%d" % k, "M1", 10 * k, 0, 10 * k + 5, 0, 400, 1) for k in range(n)]
        ird = [("NETA", "R1_%d" % k, "M1", 10 * k, 0, 2, 2.0) for k in range(n)]
        ird += [("NETA", "R1_%d" % k, "M1", 10 * k + 5, 0, 1, 1.0) for k in at]
        t = self.tables(F.pair_of(em, ird))
        j = J.join(*t, by_net=True)
        self.assertEqual(j.points.tolist(), [2] * n)
        self.assertEqual([a.tolist() for a in j.ends], [[10 * k for k in range(n)], [0] * n,
                                                        [10 * k + 5 for k in range(n)], [0] * n])
        self.assertEqual((j.row.tolist(), j.owner.tolist()), (list(range(n)), list(range(n)) + at))

    def test_coordinates_of_any_sign(self):
        """The ends come back exactly, also at the limits of the reader."""
        m = A.COORD_MAX
        ends = [(-5, -7, -5, 3), (-m, m, m, -m), (-m, -m, -m, m), (0, -1, 0, 0), (m, -m, m, m), (-1, 0, 0, 0)]
        em = [("NETA", "R1_%d" % k, "M1") + e + (400, 1) for k, e in enumerate(ends)]
        ird = [r[:3] + r[at:at + 2] + (2, 1.0) for at in (5, 3) for r in em]
        j = J.join(*self.tables(F.pair_of(em, ird)), by_net=True)
        self.assertEqual((list(zip(*(a.tolist() for a in j.ends))), j.points.tolist()), (ends, [2] * len(ends)))

    def test_empty_tables(self):
        p = F.pair(random.Random(1), 5, odd=False)
        full = self.tables(p)
        none = self.tables(F.pair_of([], []))
        for em, ird in ((full[0], none[1]), (none[0], full[1]), none):
            j = J.join(em, ird, True)
            self.assertEqual((j.count.tolist(), j.owner.tolist()), ([0] * em.rows, [-1] * ird.rows))
            s, _ = G.resistor_shapes(ird, em, j)
            self.assertEqual((len(s), s.owner.tolist()), (em.rows + ird.rows, list(range(ird.rows))))

    def test_nets_by_name(self):
        """The nets of the two files are compared by name, whatever their order; a name in two nets is two resistors."""
        em = [(n, "R1_1", "M1", k, 0, k + 9, 0, 400, 1) for k, n in enumerate(("NETA", "NETB", "NETC"))]
        ird = [(n, "R1_1", "M1", 0, 0, k + 1, 1.0) for k, n in enumerate(("NETC", "NETD", "NETA"))]
        j = J.join(*self.tables(F.pair_of(em, ird)), by_net=True)
        self.assertEqual((j.level.tolist(), j.owner.tolist(), j.first), ([3, 0, 1], [2, -1, 0], None))

    def test_without_the_drop(self):
        """No column dV: the row with the largest level."""
        p = F.pair_of([("NETA", "R1_1", "M1", 0, 0, 9, 0, 400, 1)], [])
        em, _ = self.tables(p)
        path = self.write("xa-NETA_vmax.ascii", "Resistor  Layer  X  Y  Level\n\n" + F.NET % "NETA"
                          + "R1_1 M1 1 2 3\nR1_1 M1 4 5 6\nR1_1 M1 4 5 6\n")
        j = J.join(em, A.read(path, "ird", keys=True), True)
        self.assertEqual((j.drop, j.level.tolist(), j.row.tolist()), (None, [6], [1]))
        j = J.join(em, A.read(path, "ird", keys=True, columns=("x", "y")), True)
        self.assertEqual((j.level.tolist(), j.count.tolist(), j.points.tolist()), ([0], [3], [2]))

    def test_collisions(self):
        """With a bad key: names that share one are left out and named; what is left is right."""
        real, (left, kept) = A.name_keys, (0, 0)
        self.addCleanup(setattr, A, "name_keys", real)
        rng = random.Random(12)
        for k in range(30):
            p = F.pair(rng, 40)
            A.name_keys = weak(10 ** 9)
            em, ird = self.tables(p)
            j = J.join(em, ird, True)
            names = {}
            for r in p.em_rows:
                names.setdefault(sum(r[1].encode()), set()).add(r[1])
            out = [e for e, r in enumerate(p.em_rows) if len(names[sum(r[1].encode())]) > 1]
            good = [e for e in range(em.rows) if e not in out]
            self.assertEqual(j.left_out, len(out))
            self.assertEqual([j.count[e] for e in out], [0] * len(out))
            self.assertFalse(set(j.owner.tolist()) & set(out))
            by_sum = {}                                                   # what the join must find with this key
            for i, r in enumerate(p.ird_rows):
                by_sum.setdefault(sum(r[1].encode()), []).append(i)
            for e in good:
                self.assertEqual(j.count[e], len(by_sum.get(sum(p.em_rows[e][1].encode()), [])))
            text = [n for n in j.notes if "left out of the join" in n]
            self.assertEqual(len(text), int(bool(out)))
            if out:
                self.assertTrue(text[0].startswith(
                    "xa-NETA_imax.ascii: %d rows left out of the join, because different names have the same key: R"
                    % len(out)), text)
                self.assertTrue(any(p.em_rows[e][1] in text[0] for e in out))
            s, _ = G.resistor_shapes(ird, em, j)                          # grey, their ends points
            self.assertEqual(s.owner.tolist(), self.items(j, em.rows))
            left, kept = left + len(out), kept + len(good)
        self.assertGreater(min(left, kept), 100)

    @staticmethod
    def items(j, rows):
        out, free = [], rows
        for e in j.owner.tolist():
            out.append(free if e < 0 else e)
            free += e < 0
        return out

    def test_cancel(self):
        em, ird = self.tables(F.pair(random.Random(1), 50))
        for n in range(4):
            class Stop(object):
                looks = 0

                def is_set(self):
                    self.looks += 1
                    return self.looks > n
            with self.assertRaises(A.Cancelled):
                J.join(em, ird, True, Stop())
        J.join(em, ird, True, threading.Event())

    def test_changed_file(self):
        """The names of a repeated key are read from the file."""
        p = F.pair_of([("NETA", "R1_1", "M1", 0, 0, 9, 0, 400, 1)] * 2, [])
        em, ird = self.tables(p)
        self.write("xa-NETA_imax.ascii", p.em + "\n")
        with self.assertRaisesRegex(FlowError, "changed after it was read"):
            J.join(em, ird, True)


class Server(Joined):
    def test_without_ctypes(self):
        """The join in a Python without the module ctypes, as on the server."""
        from test_results import python
        self.tables(F.pair(random.Random(3), 200))
        rc, out, err = python(["ctypes", "_ctypes"], """
from emirtool import mapdata, results
files = results.find(sys.argv[1]).files
for a, b in (files, files[::-1]):
    d = mapdata.load(a, partner=b)
    print(d.table.kind, d.partner.analysis, d.shapes.points)
print(sorted(m for m in sys.modules if m.split(".")[0] in ("ctypes", "_ctypes")))""", self.d)
        self.assertEqual((rc, out.splitlines(), err), (0, ["ird imax False", "em vmax False", "[]"], ""))


class Shapes(Joined):
    @staticmethod
    def boxes(s):
        return list(zip(*(a.tolist() for a in (s.x1, s.y1, s.x2, s.y2))))

    def same(self, a, b):
        self.assertEqual(self.boxes(a), self.boxes(b))
        self.assertEqual((a.level.tolist(), a.layer.tolist(), a.index is None or a.index.tolist()),
                         (b.level.tolist(), b.layer.tolist(), b.index is None or b.index.tolist()))
        self.assertEqual((a.points, a.slanted, a.thin, len(a)), (b.points, b.slanted, b.thin, len(b)))

    @staticmethod
    def sorted_squares(s):
        """The squares of a row in the order of their position: a wire may begin at its other end."""
        index = range(len(s)) if s.index is None else s.index.tolist()
        order = [i for _, _, i in sorted(zip(index, Shapes.boxes(s), range(len(s))))]
        return G.Shapes([a[order] for a in (s.x1, s.y1, s.x2, s.y2)], s.level[order], s.layer[order], s.index, s.rows,
                        s.points, s.slanted, s.thin)

    def test_ends_give_the_wires(self):
        """An EM table without x2 and y2, with its partner, has the shapes of the same table with them. Slanted wires:
        rising and falling, each from its left and from its right end, the same squares to the last unit."""
        for slanted in (False, True):
            p = F.pair(random.Random(6), 3000 if slanted else 300, odd=False, slanted=slanted)
            em, ird = self.tables(p)
            full, _ = self.tables(F.pair_of(p.em_rows, p.ird_rows, ends=True))
            self.assertNotIn("x2", em.data)
            got, want = G.make_shapes(em, J.join(em, ird, True)), G.make_shapes(full)
            if slanted:
                ways = set((r[5] > r[3], r[6] > r[4]) for r in p.em_rows if r[3] != r[5] and r[4] != r[6])
                self.assertEqual(len(ways), 4)
                got, want = self.sorted_squares(got), self.sorted_squares(want)
            self.same(got, want)
            self.assertEqual(want.slanted > 0, slanted)
            self.same(G.make_shapes(full, J.join(full, ird, True)), G.make_shapes(full))       # its own ends count
            self.assertTrue(G.make_shapes(em).points)

    def test_other_rows_stay_points(self):
        for seed in range(10):
            p = F.pair(random.Random(seed), 200)
            em, ird = self.tables(p)
            j = J.join(em, ird, True)
            got, plain = self.boxes(G.make_shapes(em, j)), self.boxes(G.make_shapes(em))
            two = [k == 2 for k in j.points.tolist()]
            self.assertEqual([g for g, t in zip(got, two) if not t], [q for q, t in zip(plain, two) if not t])
            for (x1, y1, x2, y2), t, e in zip(got, two, zip(*(a.tolist() for a in j.ends))):
                if t:
                    self.assertTrue(x1 <= e[0] and y1 <= e[1] and x2 >= e[2] and y2 >= e[3])

    def reference(self, p, ends):
        """Shapes of the IR-drop map, one resistor after another: {item: (boxes, level, layer name)}, owner."""
        drops, first, out, owner = {}, {}, {}, []
        for i, r in enumerate(p.ird_rows):
            drops.setdefault(r[:2], []).append(r)
        for e, r in enumerate(p.em_rows):
            item, rows = first.setdefault(r[:2], e), drops.get(r[:2], [])
            at = sorted(set(q[3:5] for q in rows))
            line = r[3:7] if ends else at[0] + at[1] if len(at) == 2 else r[3:5] * 2
            w = r[7]
            box = [min(line[0], line[2]), min(line[1], line[3]), max(line[0], line[2]), max(line[1], line[3])]
            for k in (0, 1):
                if line[1 - k] != line[3 - k] or line[0:2] == line[2:4]:
                    box[k], box[k + 2] = line[k] - w // 2, line[k] - w // 2 + w
            worst = max(rows, key=lambda q: q[6]) if rows else None
            boxes = out.setdefault(item, ([], max([q[5] for q in rows] or [0]), worst[2] if rows else r[2]))[0]
            boxes.append(tuple(box))
        free = len(p.em_rows)
        for r in p.ird_rows:
            owner.append(first.get(r[:2], free))
            if r[:2] not in first:
                out[free] = ([(r[3], r[4], r[3] + 1, r[4] + 1)], r[5], r[2])
                free += 1
        return out, owner

    def test_resistors_of_an_ir_drop_map(self):
        for seed in range(40):
            ends, nets = seed % 2 == 0, ("NETA", "NETB")[:1 + seed % 3 // 2]
            p = F.pair(random.Random(seed), 60, ends, nets)
            em, ird = self.tables(p)
            s, names = G.resistor_shapes(ird, em, J.join(em, ird, True))
            want, owner = self.reference(p, ends)
            self.assertEqual(s.owner.tolist(), owner)
            index = range(len(s)) if s.index is None else s.index.tolist()
            got = {}
            for i, b, level, layer in zip(index, self.boxes(s), s.level.tolist(), s.layer.tolist()):
                got.setdefault(i, ([], level, names[layer]))[0].append(b)
            self.assertEqual(got, want)
            self.assertEqual(list(index), sorted(index))
            self.assertEqual(names[:len(ird.layers)], ird.layers)

    def test_layers_of_both_tables(self):
        em = [("NETA", "R1_1", "M3", 0, 0, 9, 0, 400, 1), ("NETA", "R1_2", "M2", 0, 0, 9, 0, 400, 1)]
        ird = [("NETA", "R1_1", "M1", 0, 0, 4, 1.0), ("NETA", "R1_9", "M2", 0, 0, 5, 1.0)]
        t = self.tables(F.pair_of(em, ird, True))
        s, names = G.resistor_shapes(t[1], t[0], J.join(*t, by_net=True))
        self.assertEqual((names, s.layer.tolist(), s.level.tolist()), (["M1", "M2", "M3"], [0, 1, 1], [4, 0, 5]))


class Loading(Joined):
    EM = [("NETA", "R1_1", "M1", 0, 0, 100000, 0, 2000, 1), ("NETA", "R1_2", "M1", 100000, 0, 200000, 0, 2000, 1),
          ("NETA", "R1_3", "V1", 200000, 0, 200000, 0, 3000, 1),
          ("NETA", "R1_4", "M2", 200000, 0, 200000, 90000, 4000, 1),
          ("NETA", "R1_5", "M2", 0, 50000, 0, 90000, 4000, 1)]
    IRD = [("NETA", "R1_2", "M1", 200000, 0, 9, 8.0), ("NETA", "R1_3", "V1", 200000, 0, 9, 7.9),
           ("NETA", "R1_1", "M1", 100000, 0, 5, 4.0), ("NETA", "R1_4", "M2", 200000, 0, 3, 3.0),
           ("NETA", "R1_7", "M2", 300000, 0, 3, 2.9), ("NETA", "R1_3", "V1", 200000, 0, 2, 2.0),
           ("NETA", "R1_2", "M1", 100000, 0, 2, 1.9), ("NETA", "R1_1", "M1", 0, 0, 1, 1.0)]

    def test_ir_drop_with_partner(self):
        from emirtool import mapdata as D
        for ends in (True, False):
            d = self.result(F.pair_of(self.EM, self.IRD, ends))
            n = 3 if ends else 5
            self.assertEqual(d.notices[:3], [
                "Shapes from xa-NETA_imax.ascii: 4 resistors drawn with the shape of the EM row and the largest level "
                "of the ends.", "1 resistor without an IR-drop row: drawn in grey.",
                "1 IR-drop row without an EM row: drawn as points."])
            self.assertEqual(len(d.notices), n, d.notices)
            if not ends:
                self.assertEqual(d.notices[3:], [
                    "2 EM rows without x2 and y2 drawn between the two ends of the resistor. " + D.FROM_ENDS,
                    "3 EM rows drawn as squares at one point: 1 with both ends there, as a via, 1 with one end in the "
                    "IR-drop table, 1 with none."])
            self.assertEqual((d.partner.analysis, sorted(d.table.data)),
                             ("imax", sorted(["layer", "level", "net", "offset", "time", "volt", "dV", "vmax", "dVperc",
                                              "x", "y"])))
            ids = dict((name, i) for i, name in enumerate(d.names))
            self.assertEqual([d.counts[ids["M2"]][k] for k in (0, 3)], [1, 2])
            self.assertEqual(sum(c[0] for c in d.counts), 1)
            self.assertEqual(sum(sum(c[1:]) for c in d.counts), 8)
            box = (100000, -1000, 200000, 1000)
            self.assertEqual([D.row_box(d.shapes, i) for i in (0, 6)], [box, box])       # both ends of R1_2
            self.assertEqual(D.row_box(d.shapes, 4), (300000, 0, 300001, 1))
            # the wires R1_1 and R1_2 meet the via R1_3 and the wire R1_4: the worst resistor first, all its rows
            self.assertEqual(D.rows_at(d, (199500, 0), 0, None), [0, 6, 1, 5, 3])
            self.assertEqual(D.rows_at(d, (100000, 0), 10, None), [0, 6, 2, 7])
            self.assertEqual(D.rows_at(d, (100000, 0), 10, None, [ids["V1"]]), [0, 6, 2, 7])
            self.assertEqual(D.rows_at(d, (199500, 0), 0, None, [ids["V1"]]), [1, 5])
            self.assertEqual(D.rows_at(d, (0, 50000 if not ends else 70000), 0, None), [])        # grey: it has no row
            self.assertIn("\nShapes from xa-NETA_imax.ascii: 4 resistors", D.summary_text(d))

    def test_net_lines_of_files_of_one_net(self):
        """The names of the files say that both are of one net: its spelling in the lines `Processing net:`, and whether
        they are there, play no part, in both directions, as long as each file names one net at most."""
        from emirtool import mapdata as D
        p = F.pair(random.Random(21), 200, odd=False)
        line, seen = F.NET % "NETA", []
        for em, ird in ((line, line), (line, ""), ("", line), ("", ""), (line, F.NET % "neta"),
                        (F.NET % "top/NETA", line), (line * 2, line)):
            files = [self.write("xa-NETA_imax.ascii", p.em.replace(line, em)),
                     self.write("xa-NETA_vmax.ascii", p.ird.replace(line, ird))]
            self.assertEqual([os.path.getsize(f) for f in files],
                             [len(t) - len(line) + len(n) for t, n in ((p.em, em), (p.ird, ird))])
            files = dict((r.analysis, r) for r in R.find(self.d).files)
            d = D.load(files["vmax"], partner=files["imax"])
            self.assertTrue(d.notices[0].startswith("Shapes from xa-NETA_imax.ascii: 200 resistors drawn"), d.notices)
            self.assertEqual((sum(c[0] for c in d.counts), int(d.shapes.owner.max()), len(d.shapes)), (0, 199, 200))
            e = D.load(files["imax"], partner=files["vmax"])
            self.assertNotIn("with none", " ".join(e.notices))
            seen.append((Shapes.boxes(d.shapes), d.shapes.level.tolist(), Shapes.boxes(e.shapes)))
        self.assertEqual([s == seen[0] for s in seen], [True] * len(seen))

    def test_two_nets_below_the_name_of_one(self):
        """A file name can be read wrongly. When either table names two nets, equal names in them stay two resistors,
        whatever the file names say: the shapes, their levels and the rows are those of the slow join per net."""
        from emirtool import mapdata as D
        both, crossed = ("NETA", "NETB"), 0
        for seed in range(12):
            ends = seed % 2 == 0
            p = F.pair(random.Random(seed), 40, ends, both)
            if seed % 3:                                                  # one of the tables has a single net
                rows = [list(p.em_rows), list(p.ird_rows)]
                rows[seed % 3 - 1] = [r for r in rows[seed % 3 - 1] if r[0] == "NETB"]
                p = F.pair_of(rows[0], rows[1], ends)
            names = [set(r[1] for r in p.em_rows + p.ird_rows if r[0] == net) for net in both]
            crossed += len(names[0] & names[1])
            d = self.result(p)
            self.assertEqual((d.result.net, d.partner.net), ("NETA", "NETA"))
            want, owner = Shapes.reference(self, p, ends)
            self.assertEqual(d.shapes.owner.tolist(), owner)
            s, got = d.shapes, {}
            index = range(len(s)) if s.index is None else s.index.tolist()
            for i, b, level, layer in zip(index, Shapes.boxes(s), s.level.tolist(), s.layer.tolist()):
                got.setdefault(i, ([], level, d.names[layer]))[0].append(b)
            self.assertEqual(got, want)
            if not ends:                                                  # the ends of an EM table, the same join
                e = self.result(p, "imax", "vmax")
                at = {}
                for r in p.ird_rows:
                    at.setdefault(r[:2], set()).add(r[3:5])
                for k, r in enumerate(p.em_rows):
                    here = sorted(at.get(r[:2], ()))
                    x1, y1, x2, y2 = D.row_box(e.shapes, k)
                    u1, v1, u2, v2 = here[0] + here[1] if len(here) == 2 else r[3:5] * 2
                    self.assertTrue(x1 <= min(u1, u2) and max(u1, u2) <= x2 and y1 <= min(v1, v2) and max(v1, v2) <= y2)
                    self.assertLessEqual(max(x2 - x1 - abs(u2 - u1), y2 - y1 - abs(v2 - v1)), r[7])        # its width
        self.assertGreater(crossed, 20)

    def test_a_name_twice_in_a_file_of_one_net(self):
        """It is one resistor, not two names with one key."""
        from emirtool import mapdata as D
        em = [("NETA", "R1_1", "M1", 0, 0, 9000, 0, 2000, 1)] * 2
        ird = [("NETA", "R1_1", "M1", x, 0, 5, 4.0) for x in (0, 9000)]
        d = self.result(F.pair_of(em, ird, True))
        self.assertIn("xa-NETA_imax.ascii: 1 row with the name of an earlier row, kept: they have the same IR-drop "
                      "rows", d.table.notes)
        self.assertEqual((d.shapes.level.tolist(), D.row_box(d.shapes, 0)), ([5, 5], (0, -1000, 9000, 1000)))

    def test_files_of_all_nets(self):
        """xa_imax.ascii and xa_vmax.ascii: the same names in two nets stay apart, by the lines."""
        from emirtool import mapdata as D
        em = [(n, "R1_1", "M1", x, 0, x + 9000, 0, 2000, 1) for n, x in (("NETA", 0), ("NETB", 50000))]
        ird = [("NETB", "R1_1", "M1", 50000, 0, 9, 8.0), ("NETB", "R1_1", "M1", 59000, 0, 8, 7.0),
               ("NETA", "R1_1", "M1", 0, 0, 3, 2.0), ("NETA", "R1_1", "M1", 9000, 0, 2, 1.0)]
        p = F.pair_of(em, ird, True)
        self.write("xa_imax.ascii", p.em)
        self.write("xa_vmax.ascii", p.ird)
        files = dict((r.analysis, r) for r in R.find(self.d).files)
        self.assertEqual(R.partners(files.values(), files["vmax"]), [files["imax"]])
        d = D.load(files["vmax"], partner=files["imax"])
        self.assertEqual((d.shapes.level.tolist(), d.shapes.owner.tolist(), d.table.notes[-1:]),
                         ([3, 9], [1, 1, 0, 0], ["second table: the title 'Y2' is read as the column y2, which is not "
                                                 "confirmed"]))

    def test_grey_at(self):
        from emirtool import mapdata as D
        d = self.result(F.pair_of(self.EM, self.IRD, True))
        box = (-2000, 50000, 2000, 90000)
        ids = dict((name, i) for i, name in enumerate(d.names))
        self.assertEqual([D.grey_at(d, (0, 70000), 0, v) for v in (None, [ids["M2"]], [ids["M1"]])], [box, box, None])
        self.assertIsNone(D.grey_at(d, (150000, 0), 0, None))             # it has rows
        self.assertIsNone(D.grey_at(d, (999999, 0), 0, None))
        self.assertIsNone(D.grey_at(self.result(F.pair_of(self.EM, self.IRD), "vmax", None), (0, 70000), 0, None))
        s = d.shapes                                                      # the same with an index of the rectangles
        s.index = A.np.arange(len(s))
        self.assertEqual(D.grey_at(d, (0, 70000), 0, None), box)

    def test_same_drop_and_level(self):
        """Two resistors with equal values at one point: their rows are not mixed."""
        em = [("NETA", "R1_%d" % k, "M1", 0, 0, 9000, 0, 2000, 1) for k in (1, 2)]
        ird = [("NETA", "R1_%d" % k, "M1", x, 0, 5, 4.0) for x in (0, 9000) for k in (2, 1)]
        from emirtool import mapdata as D
        self.assertEqual(D.rows_at(self.result(F.pair_of(em, ird, True)), (50, 0), 0, None), [1, 3, 0, 2])

    def test_rows_at_against_loops(self):
        from emirtool import mapdata as D
        rng, hits = random.Random(9), 0
        for seed in range(12):
            p = F.pair(random.Random(seed), 150, seed % 2 == 0, span=60000)
            d = self.result(p)
            want, owner = Shapes.reference(self, p, seed % 2 == 0)
            level, drop = [r[5] for r in p.ird_rows], d.table.data["dV"].tolist()
            for _ in range(20):
                x, y = rng.randrange(60000), rng.randrange(60000)
                items = [i for i, (boxes, _, _) in want.items() if any(
                    b[0] <= x < b[2] and b[1] <= y < b[3] for b in boxes)]
                rows = dict((i, [r for r, o in enumerate(owner) if o == i]) for i in items)
                items = sorted((i for i in items if rows[i]), key=lambda i: (
                    -max(level[r] for r in rows[i]), -max(drop[r] for r in rows[i]), i))
                flat = [r for i in items for r in sorted(rows[i], key=lambda r: (-drop[r], -level[r], r))]
                self.assertEqual(D.rows_at(d, (x, y), 0, None), flat)
                hits += len(flat)
        self.assertGreater(hits, 200)

    def test_em_with_partner(self):
        from emirtool import mapdata as D
        d = self.result(F.pair_of(self.EM, self.IRD), "imax", "vmax")
        self.assertEqual(d.notices, [
            "Ends from xa-NETA_vmax.ascii: 2 EM rows without x2 and y2 drawn between the two ends of the resistor. "
            + D.FROM_ENDS, "3 EM rows drawn as squares at one point: 1 with both ends there, as a via, 1 with one end "
            "in the IR-drop table, 1 with none."])
        self.assertEqual(D.row_box(d.shapes, 1), (100000, -1000, 200000, 1000))
        self.assertEqual(D.row_box(d.shapes, 3), (198000, -2000, 202000, 2000))
        self.assertEqual((D.rows_at(d, (150000, 0), 0, None), d.shapes.owner), ([1], None))
        self.assertNotIn("key", d.table.data)
        self.assertIn("second table: unit not stated in the header: X, taken as um", d.table.notes)

    def test_partner_not_used(self):
        from emirtool import mapdata as D
        d = self.result(F.pair_of(self.EM, self.IRD, True), "imax", "vmax")
        self.assertEqual((d.partner, d.notices), (None, [
            "The file has the columns x2 and y2: the second table xa-NETA_vmax.ascii is not needed and was not used."]))
        self.write("xa-NETA_imax.ascii", "Layer  X  Y  Level\nM1 1 2 3\n")
        files = R.find(self.d).files
        d = D.load(files[0], partner=files[1])
        self.assertIsNone(d.partner)
        self.assertEqual(d.notices, [
            "The second table xa-NETA_imax.ascii was not used: no column resname in xa-NETA_imax.ascii. Remedy: add it "
            "to `asciicols em` in the RA Tcl file.", D.ENDS])

    def test_without_partner(self):
        """Nothing changes, and no keys are kept."""
        p = F.pair_of(self.EM, self.IRD)
        from emirtool import mapdata as D
        for analysis, notice in (("vmax", "ENDS"), ("imax", "POINTS")):
            d = self.result(p, analysis, None)
            self.assertEqual((d.notices, d.partner, d.shapes.owner), ([getattr(D, notice)], None, None))
            self.assertEqual(d.names, d.table.layers)
            self.assertEqual((sum(c[0] for c in d.counts), "key" in d.table.data), (0, False))

    def test_progress_and_cancel(self):
        """One count of bytes over both files; Cancel works while the partner is read."""
        from emirtool import mapdata as D
        p = F.pair(random.Random(4), 100)
        self.result(p)
        files, seen, real = R.find(self.d).files, [], D.read
        sizes = dict((r.path, r.size) for r in files)
        stop = threading.Event()

        def read(path, kind, progress, cancel, **args):
            if stop_at == path:
                stop.set()
            return real(path, kind, progress, cancel, 500, **args)
        D.read, stop_at = read, None
        self.addCleanup(setattr, D, "read", real)
        D.load(files[0], lambda *a: seen.append(a), stop, files[1])
        total = sum(sizes.values())
        self.assertEqual((seen, seen[-1], set(t for _, t in seen)), (sorted(seen), (total, total), {total}))
        self.assertIn((files[0].size, total), seen)
        stop_at = files[1].path
        with self.assertRaisesRegex(A.Cancelled, "imax.ascii: reading cancelled"):
            D.load(files[0], None, stop, files[1])

    def test_fault_in_the_partner(self):
        from emirtool import mapdata as D
        p = F.pair_of(self.EM, self.IRD)
        self.result(p)
        for text, message in ((p.em + "R1_9 M1\n", "line 11: 2 fields, expected 7"),
                              ("nothing\n", "no line with column")):
            self.write("xa-NETA_imax.ascii", text)
            files = R.find(self.d).files
            with self.assertRaisesRegex(FlowError, "the second table cannot be used: .*xa-NETA_imax.ascii.*%s.*Set "
                                                   "'Shapes from' to 'none'" % message):
                D.load(files[0], partner=files[1])

    def test_partners_of_a_file(self):
        for net, names in (("NETA", "acpc iabs iavg imax irms vmax"), ("NETB", "iabs irms"), ("NETC", "vmax")):
            for a in names.split():
                self.write("xa-%s_%s.ascii" % (net, a), "")
        for name in ("xa_vmax", "yy-NETB_vmax", "yy_imax", "yy-NETA_vmax"):          # yy: another run
            self.write(name + ".ascii", "")
        files = [r for r in R.find(self.d).files if r.prefix == "xa"]
        self.assertEqual(len(R.find(self.d).files), len(files) + 3)
        for r in R.find(self.d).files:
            others = R.partners(R.find(self.d).files, r)
            self.assertEqual([q for q in others if (q.prefix, q.net) != (r.prefix, r.net)], [])
        got = dict(((r.net, r.analysis), [(q.net, q.analysis) for q in R.partners(files, r)]) for r in files)
        self.assertEqual(got["NETA", "vmax"], [("NETA", a) for a in ("imax", "irms", "iavg", "iabs", "acpc")])
        for a in ("acpc", "iabs", "iavg", "imax", "irms"):
            self.assertEqual(got["NETA", a], [("NETA", "vmax")])
        self.assertEqual([got["NETB", "irms"], got["NETC", "vmax"], got["", "vmax"]], [[], [], []])


if __name__ == "__main__":
    unittest.main()
