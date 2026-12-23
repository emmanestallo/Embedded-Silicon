"""Reader of the violation maps against a plain line-by-line parser and with one case per rule."""
import math
import os
import random
import struct
import tempfile
import threading
import unittest
from collections import OrderedDict

import mapfiles as F
from common import ROOT  # noqa: F401  (sets the module path)

from emirtool import asciimap as A
from emirtool.core import FlowError


def single(value):
    return struct.unpack("f", struct.pack("f", value))[0]


def reference(data, columns):
    """The specification as a simple loop: {column: list}, nets, layers."""
    out = OrderedDict((c, []) for c in columns if c in A.STORED + ("offset", "net"))
    out["net"], out["offset"] = [], []
    nets, layers, net, offset, body = [], [], None, 0, False
    for raw in data.split(b"\n"):
        line = raw.decode()
        words = line.split()
        if line.strip().startswith("Processing net:"):
            net, body = line.split(":", 1)[1].strip(), True
            if net not in nets:
                nets.append(net)
        elif words and (body or words[0].startswith("R") and words[0] != "Resistor"):
            body = True
            assert len(words) == len(columns)
            name = net or ""
            if name not in nets:
                nets.append(name)
            out["net"].append(nets.index(name))
            out["offset"].append(offset)
            for c, w in zip(columns, words):
                if c == "layer":
                    if w not in layers:
                        layers.append(w)
                    out[c].append(layers.index(w))
                elif c == "level":
                    out[c].append(int(w))
                elif c in ("x", "y", "x2", "y2"):
                    out[c].append(int(round(float(w) * 10000)))        # half to even, as numpy.rint
                elif c in out:
                    out[c].append(single(float(w[:-2] if w.endswith("ns") else w)))
        offset += len(raw) + 1
    return out, nets, layers


@unittest.skipIf(A.np is None, "no numpy")
class Maps(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="emir map ")
        self.addCleanup(td.cleanup)
        self.path = os.path.join(td.name, "xa-NETA_irms.ascii")

    def read(self, text, kind="", **args):
        with open(self.path, "wb") as fh:
            fh.write(text if isinstance(text, bytes) else text.encode())
        return A.read(self.path, kind, **args)

    def fails(self, text, *parts, **args):
        """The message names the file and all parts, in this order."""
        with self.assertRaises(FlowError) as e:
            self.read(text, **args)
        message, at = str(e.exception), 0
        for part in (self.path,) + parts:
            self.assertIn(part, message[at:], message)
            at = message.index(part, at) + len(part)
        return message


class Oracle(Maps):
    def compare(self, text, columns, kind, chunk=A.CHUNK):
        t = self.read(text, kind, chunk=chunk)
        want, nets, layers = reference(text.encode(), columns)
        self.assertEqual((t.kind, t.nets, t.layers, t.rows), (kind, nets, layers, len(want["offset"])))
        self.assertEqual(set(t.data), set(want))
        for c, v in want.items():
            self.assertEqual(t.data[c].tolist(), v, (c, chunk))
        return t

    def test_random_files(self):
        rng = random.Random(20261223)
        for k in range(120):
            kind, columns = (("em", F.EM_COLUMNS), ("ird", F.IRD_COLUMNS))[k % 2]
            text = F.random_map(rng, kind, rng.randint(0, 60), early=k % 5 == 0, crlf=k % 3 == 0, last=k % 4 != 0)
            t = self.compare(text, columns, kind, rng.choice([1, 7, 100, 1000, 5000, A.CHUNK]))
            for i in rng.sample(range(t.rows), min(3, t.rows)):
                line = text.encode()[t.data["offset"][i]:].split(b"\n")[0].decode().split()
                self.assertEqual(list(t.row(i).items()), list(zip(columns, line)))

    def test_every_chunk_boundary(self):
        rng = random.Random(5)
        for kind, columns in (("em", F.EM_COLUMNS), ("ird", F.IRD_COLUMNS)):
            text = F.random_map(rng, kind, 5, early=True, crlf=True, last=False)
            for chunk in range(1, len(text) + 2):
                self.compare(text, columns, kind, chunk)

    def test_both_paths_agree(self):
        """The line-by-line path alone gives the same table."""
        rng, fast = random.Random(8), A._Rows._fast
        for kind, columns in (("em", F.EM_COLUMNS), ("ird", F.IRD_COLUMNS)):
            text = F.random_map(rng, kind, 200, early=True)
            calls = []
            try:
                A._Rows._fast = lambda *a: calls.append(1)
                self.compare(text, columns, kind, 3000)
            finally:
                A._Rows._fast = fast
            self.assertGreater(len(calls), 3)

    def test_fast_path_is_used(self):
        slow = A._Rows._slow
        try:
            A._Rows._slow = None
            for kind in ("em", "ird"):
                self.assertEqual(self.read(F.random_map(random.Random(3), kind, 300), kind).rows, 300)
        finally:
            A._Rows._slow = slow

    def test_types_and_memory(self):
        em, ird = self.read(F.em([F.EM_ROW])), self.read(F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW)
        self.assertEqual([str(ird.data[c].dtype) for c in ("x", "dV", "level", "offset")],
                         ["int32", "float32", "uint8", "int64"])
        self.assertLessEqual(max(em.bytes_per_row(), ird.bytes_per_row()), 60)
        stored = "net offset layer level width length area current threshold i_imax time".split()
        everything = sum(A._dtype(c)().itemsize for c in A.COORDS + tuple(stored))
        self.assertEqual(everything, 59)                                  # an EM table with all stored columns
        self.assertEqual([len(a) for a in em.data.values()], [1] * len(em.data))


class Header(Maps):
    def columns(self, t):
        return [f.column for f in t.fields]

    def test_reported_headers(self):
        t = self.read(F.em([F.EM_ROW]))
        self.assertEqual((self.columns(t), t.kind, t.notes, t.unknown), (F.EM_COLUMNS, "em", [], []))
        self.assertTrue(all(f.verified for f in t.fields))
        self.assertEqual([f.unit for f in t.fields][:9], ["", "", "uA", "", "uA", "um", "um", "", "um"])
        self.assertEqual((t.data["x"][0], t.data["level"][0], t.row(0)["emlen"]), (101234, 7, "30.25"))
        t = self.read(F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW)
        self.assertEqual((self.columns(t), t.kind, t.unknown), (F.IRD_COLUMNS, "ird", []))
        self.assertEqual(t.notes, ["unit not stated in the header: %s, taken as um" % c for c in "XY"])
        self.assertTrue(all(f.verified for f in t.fields))
        self.assertEqual(t.data["time"].tolist(), [80.5])

    def test_guessed_titles(self):
        t = self.read(F.ends([("M1", 1, 2, 3, 2, 0.5, 4)]))
        self.assertEqual(t.unknown, [])
        self.assertEqual([f.column for f in t.fields if not f.verified], ["x2", "y2", "area"])
        self.assertIn("the title 'X2' is read as the column x2, which is not confirmed", t.notes)
        for title, unit in (("Time", "(ns)"), ("Time(ns)", "")):
            text = F.em([F.EM_ROW + " 5.5ns"], F.EM_TITLES + "  " + title, F.EM_UNITS + "  " + unit)
            t = self.read(text, "em")
            self.assertEqual((t.data["time"].tolist(), t.fields[-1].verified, t.unknown), ([5.5], False, []))
        for unit in ("(um^2)", "(um2)", ""):                               # the unit is a guess as well
            t = self.read(F.em([F.EM_ROW + " 0.02"], F.EM_TITLES + "  Area", F.EM_UNITS + "  " + unit))
            self.assertAlmostEqual(float(t.data["area"][0]), 0.02, 6)
        self.fails(F.em([F.EM_ROW + " 0.02"], F.EM_TITLES + "  Area", F.EM_UNITS + "  (nm)"),
                   "line 2", "'Area'", "(nm)", "(um*um)")
        t = self.read(F.em([F.EM_ROW + " 3"], F.EM_TITLES + "  nvias"))
        self.assertEqual((t.fields[-1].column, t.fields[-1].known, t.fields[-1].verified), ("nvias", True, False))

    def test_unknown_title(self):
        """Kept as an extra column, with or without a unit, in every place."""
        for title, unit in (("Peak Load", ""), ("Peak Load", " (pF)"), ("Fancy", ""), ("Fancy(pF)", "")):
            for k in (0, 5, 15):
                titles, units, row = F.EM_TITLES.split("  "), F.EM_UNITS.split(), F.EM_ROW.split()
                titles = [x.strip() for x in titles if x.strip()]
                titles.insert(k, title)
                units.insert({0: 0, 5: 2, 15: 12}[k], unit)
                row.insert(k, "abc")
                t = self.read(F.em([" ".join(row)], "  ".join(titles), " ".join(units)))
                self.assertEqual((t.unknown, self.columns(t)[k]), ([title], title))
                self.assertEqual([c for c in self.columns(t) if c != title], F.EM_COLUMNS)
                self.assertEqual((t.row(0)[title], t.data["x"][0]), ("abc", 101234))
                self.assertIn("unknown title '%s': kept as an extra column" % title, t.notes)
        t = self.read(F.em([F.EM_ROW], units=F.EM_UNITS + "  Rest"))
        self.assertEqual(t.unknown, ["Rest"])

    def test_words_of_unknown_titles(self):
        """Two unknown titles one blank apart: the rows decide that they are two."""
        t = self.read(F.em([F.EM_ROW + " 1 2"], F.EM_TITLES + "  Foo Bar"))
        self.assertEqual(self.columns(t)[-2:], ["Foo", "Bar"])
        t = self.read(F.em([F.EM_ROW + " 1"], F.EM_TITLES + "  Foo Bar"))
        self.assertEqual(self.columns(t)[-1], "Foo Bar")

    def test_tight_titles(self):
        t = self.read(F.em([F.EM_ROW], " ".join(F.EM_TITLES.split())))
        self.assertEqual((self.columns(t), t.unknown), (F.EM_COLUMNS, []))

    def test_count_mismatch(self):
        self.fails(F.em([F.EM_ROW + " 1"]), "line 6", "16 fields", "expected 15", "line 1", "Wire Width2")
        self.fails(F.em([F.EM_ROW.rsplit(None, 1)[0]]), "line 6", "14 fields", "expected 15")
        self.fails(F.em(["Total 5"]), "line 6", "2 fields", "expected 15")

    def test_units(self):
        self.fails(F.em([F.EM_ROW], units=F.EM_UNITS.replace("(uA)", "(mA)", 1)),
                   "line 2", "'I,current'", "(mA)", "(uA)")
        self.fails(F.em([F.EM_ROW], units=F.EM_UNITS[::-1].replace(")mu(", ")mn(", 1)[::-1]), "line 2", "'Wire Width2'",
                   "(nm)", "(um)")
        self.fails(F.em([F.EM_ROW], units=F.EM_UNITS.replace("(uA)", "", 1)), "line 2", "'I,threshold'", "(um)", "(uA)")
        self.fails(F.em([F.EM_ROW], units=F.EM_UNITS + " (um)"), "line 2", "(um) belongs to no column")
        self.fails(F.em([F.EM_ROW], units=F.EM_UNITS.rsplit(None, 1)[0]), "line 2", "'Wire Width2'", "missing", "(um)")
        ird = F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW
        self.fails(ird.replace("IRDrop(mV)", "IRDrop(V)"), "line 1", "'IRDrop'", "(V)", "(%) or (mV)")
        self.fails(ird.replace("Voltage(V)", "Voltage(mV)"), "line 1", "'Voltage'", "(mV)", "(V)")
        t = self.read(F.em([F.EM_ROW], units="   Level"))
        self.assertEqual(len([n for n in t.notes if n.startswith("unit not stated")]), 11)

    def test_kind(self):
        self.fails(F.em([F.EM_ROW]), "line 1", "an EM table", "an IR-drop table", kind="ird")
        self.fails(F.IRD_HEADER + F.IRD_ROW, "line 1", "an IR-drop table", "an EM table", kind="em")
        short = "Resistor  Layer  X  Y  Level\n\nR1_1 M1 1 2 3\n"
        self.assertEqual([self.read(short, k).kind for k in ("em", "ird", "")], ["em", "ird", "em"])
        self.fails("Resistor  Layer  X  Y  Level  I/Imax  Voltage(V)\nR1_1 M1 1 2 3 4 5\n",
                   "line 1", "an EM", "an IR-drop")

    def test_missing_column(self):
        self.fails("Resistor  Layer  X  Y\nR1_1 M1 1 2\n", "line 1", "column level", "asciicols em")
        self.fails(F.em([F.EM_ROW], units=F.EM_UNITS.replace("Level", "")), "column level")

    def test_repeated_title(self):
        t = self.read("Resistor  Layer  X  Y  Level  Layer\nR1_1 M1 1 2 3 M9\n")
        self.assertEqual((self.columns(t)[-1], t.layers, t.unknown), ("Layer", ["M1"], ["Layer"]))

    def test_lines_above_the_titles(self):
        t = self.read("Version 1.2 of 3\n" + F.em([F.EM_ROW]))
        self.assertEqual(t.notes, ["line 1 stands above the titles and is not used: Version 1.2 of 3"])

    def test_no_table(self):
        self.fails("", "holds no text (0 bytes)")
        self.fails("\n \n", "holds no text (3 bytes)")
        self.fails("one\ntwo\n", "no line with column titles")
        self.fails(F.NET % "NETA" + F.EM_ROW, "no line with column titles before line 3")
        self.fails("x\n" * 300, "line 201", "Processing net:")
        self.fails(b"\x1f\x8b\x08abc", "compressed")
        self.fails(b"x" * (A.MAX_LINE + 2), "line 1", "longer than")
        with self.assertRaisesRegex(FlowError, "does not exist"):
            A.read(self.path + "x")
        with self.assertRaisesRegex(FlowError, "cannot be read"):
            A.read(os.path.dirname(self.path))

    def test_header_only(self):
        for text in (F.EM_HEADER, F.EM_HEADER + F.NET % "NETA", F.EM_HEADER.rstrip()):
            t = self.read(text)
            self.assertEqual((t.rows, t.notes, len(t.data["x"])), (0, ["the file holds no rows"], 0))
            s = t.summary()
            self.assertEqual((s.rows, s.box, s.largest, s.violations, sum(s.levels.values())), (0, None, None, 0, 0))
            self.assertEqual(t.worst(5).tolist(), [])
        self.assertEqual(self.read(F.EM_HEADER + F.NET % "NETA").summary().nets, {"NETA": 0})

    def test_unchecked_report(self):
        text = "\n".join(A.unchecked_report())
        for t in A.TITLES:
            self.assertEqual(t.verified, t.source == A.ENGINEER)
            self.assertEqual("  %s " % t.text in text and "column %s of %s" % (t.column, " and ".join(t.kinds)) in text,
                             not t.verified, t)
        names = set(t.column for t in A.TITLES)
        manual = ("resname current curdns j_jmax layer x y x2 y2 width length area time level emlen eflow threshold "
                  "i_imax area_new emwirelen1 emwirelen2 emwirewidth1 emwirewidth2 netname pulse_width signal_period "
                  "dratio nvias apw pass nodename dV volt vmax vmin vavg dVavg time_vmax time_vmin dVperc reff")
        self.assertEqual(names, set(manual.split()))


class RowErrors(Maps):
    def rows(self, n=400):
        return [F.EM_ROW.replace("1001", str(k)) for k in range(n)]

    def test_field_count_in_a_large_chunk(self):
        for change, count in ((lambda r: r + " 9", 16), (lambda r: r.rsplit(None, 1)[0], 14)):
            rows = self.rows()
            rows[250] = change(rows[250])
            self.fails(F.em(rows), "line %d:" % (6 + 250), "%d fields" % count, "expected 15")
            self.fails(F.em(rows), "line %d:" % (6 + 250), "%d fields" % count, chunk=100)

    def test_compensating_rows(self):
        """One field too many and one too few: the sum fits, the rows do not."""
        for a, b in ((100, 101), (101, 100), (20, 300)):
            rows = self.rows()
            rows[a], rows[b] = rows[a] + " 9", rows[b].rsplit(None, 1)[0]
            self.fails(F.em(rows), "line %d:" % (6 + min(a, b)), "expected 15")
        rows = self.rows()                                                # every text would convert
        rows[100], rows[101] = rows[100] + " 9", rows[101].split(None, 1)[1]
        self.fails(F.em(rows), "line 106:", "16 fields", "expected 15")

    def test_values(self):
        for old, new, column, expected in (
                ("12.5000", "12.5x", "current", "a number"), ("0.640", "nan", "i_imax", "a number"),
                ("0.640", "inf", "i_imax", "a number"), ("0.640", "1_0", "i_imax", "a number"),
                ("0.640", "1e39", "i_imax", "up to 3.4e38"), ("10.12345", "--", "x", "a number"),
                ("   7  ", "  11  ", "level", "from 1 to 10"), ("   7  ", "   0  ", "level", "from 1 to 10"),
                ("   7  ", "  2.5  ", "level", "from 1 to 10"),
                ("250.50000", "214748.3648", "y", "up to 214748.3647 um"), ("250.50000", "-1e30", "y", "up to 214748")):
            rows = self.rows()
            rows[300] = rows[300].replace(old, new)
            self.fails(F.em(rows), "line %d:" % (6 + 300), "column %s holds '%s'" % (column, new.strip()), expected)
        rows = self.rows()
        rows[1] = rows[1].replace("250.50000", "-214748.3647").replace("   7  ", "  7.0  ")
        t = self.read(F.em(rows))
        self.assertEqual((t.data["y"][1], t.data["level"][1]), (-(2 ** 31 - 1), 7))

    def test_control_character(self):
        rows = self.rows()
        rows[7] = rows[7].replace(" V2 ", " V\x01 ")
        self.assertEqual(self.read(F.em(rows)).layers, ["V2", "V\x01"])

    def test_net_words_inside_a_row(self):
        self.fails(F.em(self.rows() + [F.EM_ROW + " Processing net: NETB"]), "line 406:", "18 fields")

    def test_time_units(self):
        rows = [F.IRD_ROW] * 50
        head = F.IRD_HEADER + F.NET % "NETA"
        for new, value in (("80.500", 80.5), ("8.05e1ns", 80.5)):         # mixed with the suffix
            t = self.read(head + "\n".join(rows + [F.IRD_ROW.replace("80.500ns", new)]))
            self.assertEqual(t.data["time"].tolist(), [80.5] * 50 + [value])
        self.fails(head + "\n".join(rows + [F.IRD_ROW.replace("80.500ns", "80500ps")]), "line 55:", "time", "80500ps",
                   "the unit ns")
        self.fails(head + F.IRD_ROW.replace("80.500ns", "ns"), "line 5:", "'ns'", "a number")
        self.fails(head + F.IRD_ROW.replace("0.745100", "0.7451V"), "line 5:", "volt", "a number")

    def test_early_rows(self):
        t = self.read(F.em([F.EM_ROW] * 2, net=None) + F.NET % "NETA" + F.EM_ROW)
        self.assertEqual((t.nets, t.data["net"].tolist()), (["", "NETA"], [0, 0, 1]))
        self.assertEqual(t.notes, ["2 rows before the first 'Processing net:' line: kept with an empty net name"])


class Use(Maps):
    def test_progress_and_cancel(self):
        text, seen = F.em([F.EM_ROW] * 100), []
        self.read(text, chunk=500, progress=lambda *a: seen.append(a))
        self.assertGreater(len(seen), 10)
        self.assertEqual((seen, seen[-1]), (sorted(seen), (len(text), len(text))))
        stop, seen = threading.Event(), []

        def progress(done, total):
            seen.append(done)
            if len(seen) == 3:
                stop.set()
        with self.assertRaises(A.Cancelled):
            self.read(text, chunk=500, progress=progress, cancel=stop)
        self.assertEqual(len(seen), 3)
        self.assertEqual(self.read(text, cancel=threading.Event()).rows, 100)

    def test_changed_file(self):
        t = self.read(F.em([F.EM_ROW]))
        with open(self.path, "ab") as fh:
            fh.write(b"\n")
        with self.assertRaisesRegex(FlowError, "changed after it was read"):
            t.row(0)

        def progress(done, total):
            with open(self.path, "ab") as fh:
                fh.write(b"\n")
        with self.assertRaisesRegex(FlowError, "changed while it was read"):       # and it ends
            A.read(self.path, progress=progress, chunk=1)
        with open(self.path, "wb") as fh:
            fh.write(F.em([F.EM_ROW] * 100)[:-20].encode())               # a run that has written half a line

        def rest(done, total):
            with open(self.path, "ab") as fh:
                fh.write(b" ")
        with self.assertRaisesRegex(FlowError, "changed while it was read"):
            A.read(self.path, progress=rest, chunk=500)
        with self.assertRaisesRegex(FlowError, "line 105: 13 fields, expected 15"):
            A.read(self.path)
        os.remove(self.path)
        with self.assertRaisesRegex(FlowError, "changed after it was read"):
            t.row(0)
        for i in (-1, 1):
            with self.assertRaises(IndexError):
                t.row(i)

    def test_summary_and_worst(self):
        rng = random.Random(11)
        for kind, columns, ranked in (("em", F.EM_COLUMNS, "i_imax"), ("ird", F.IRD_COLUMNS, "dV")):
            text = F.random_map(rng, kind, 300)
            t, (want, nets, layers) = self.read(text, kind), reference(text.encode(), columns)
            s, v = t.summary(), want[ranked]
            self.assertEqual((s.rows, s.ranked, s.largest), (300, ranked, max(v)))
            self.assertEqual(s.violations, sum(1 for x in v if x >= 1) if kind == "em" else None)
            self.assertEqual(list(s.nets.items()), [(n, want["net"].count(k)) for k, n in enumerate(nets)])
            self.assertEqual(list(s.layers.items()), [(n, want["layer"].count(k)) for k, n in enumerate(layers)])
            self.assertEqual(list(s.levels.items()), [(k, want["level"].count(k)) for k in range(1, 11)])
            self.assertEqual(s.box, (min(want["x"]), min(want["y"]), max(want["x"]), max(want["y"])))
            order = sorted(range(300), key=lambda i: (-v[i], i))
            for n in (0, 1, 2, 57, 299, 300, 1000):
                self.assertEqual(t.worst(n).tolist(), order[:n])
        s = self.read(F.ends([("M1", 5, 6, 1, 9, 0.5, 4)])).summary()
        self.assertEqual(s.box, (10000, 60000, 50000, 90000))             # both ends of the centre line

    def test_without_the_ranked_column(self):
        t = self.read("Resistor  Layer  X  Y  Level\nR1_1 M1 1 2 3\n", "em")
        self.assertEqual((t.summary().largest, t.summary().violations, t.summary().ranked), (None, None, None))
        with self.assertRaisesRegex(FlowError, "no column i_imax"):
            t.worst(1)


class Reference(unittest.TestCase):
    def test_reference_rounds_as_the_reader(self):
        """round() of Python and numpy.rint both round half to even."""
        self.assertEqual([round(x) for x in (0.5, 1.5, 2.5, -0.5)], [0, 2, 2, 0])
        self.assertFalse(math.isnan(single(1.0)))


if __name__ == "__main__":
    unittest.main()
