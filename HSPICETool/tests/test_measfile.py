"""Tests of hspicetool.results.measfile on synthetic measure files written by the tests."""
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool.results.measfile import read_measure, read_measure_sections  # noqa: E402
from hspicetool.results.postfile import ResultError  # noqa: E402
from hspicetool.results import synth  # noqa: E402

# the layout shown in the reference notes (section G), typed literally
TYPED = """$DATA1 SOURCE='HSPICE' VERSION='A-2008.03 32-BIT'
.TITLE '* example hspice netlist, using a linear cmos amplifier'
 analog_voltage   falltime         temper            alter#
 1.0000         3.788e-08         25.0000            1.0000
 2.0000         1.639e-08         25.0000            1.0000
"""

# variation-block style: `$ DATA1`, a `$` comment line, header wrapped, ending in `status alter#`, rows wrapped
MC_HEAD = """$ DATA1 SOURCE='HSPICE' VERSION='synthetic'
$ This file format is subject to change
.TITLE '* monte carlo'
 index            delay            rise             fall
 power            temper           status           alter#
"""


class MeasureTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="meas_test_")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def path(self, name):
        return os.path.join(self.dir, name)

    def typed(self, name, text):
        p = self.path(name)
        with open(p, "w") as fh:
            fh.write(text)
        return p

    def test_typed_reference_layout(self):
        t = read_measure(self.typed("a.mt0", TYPED), sweep_names=["analog_voltage"])
        self.assertEqual(t.title, "* example hspice netlist, using a linear cmos amplifier")
        self.assertTrue(t.source_line.startswith("$DATA1"))
        self.assertEqual(t.columns, ["analog_voltage", "falltime", "temper", "alter#"])
        self.assertEqual(t.rows, [[1.0, 3.788e-08, 25.0, 1.0], [2.0, 1.639e-08, 25.0, 1.0]])
        self.assertEqual(t.sweep_columns, ["analog_voltage"])
        self.assertEqual(t.measure_columns, ["falltime"])
        self.assertEqual(t.trailing_columns, ["temper", "alter#"])
        # without sweep names the first column is a measure
        t2 = read_measure(self.path("a.mt0"))
        self.assertEqual(t2.measure_columns, ["analog_voltage", "falltime"])

    def test_wrapped_with_failed(self):
        cols = ["m%02d_long_name" % k for k in range(11)] + ["temper", "alter#"]
        rows = [[float(k * 13 + j) * 1e-9 for j in range(11)] + [25.0, 1.0] for k in range(3)]
        rows[1][4] = None
        rows[2][0] = None
        p = self.path("w.mt0")
        synth.write_measure(p, [("* wrapped", cols, rows)])
        with open(p) as fh:
            self.assertTrue(all(len(l.rstrip("\n")) <= 72 for l in fh))
        t = read_measure(p)
        self.assertEqual(t.columns, cols)
        self.assertEqual(t.n_failed, 2)
        self.assertIsNone(t.rows[1][4])
        exp = [[None if v is None else float("%.6e" % v) for v in r] for r in rows]
        self.assertEqual(t.rows, exp)
        c = t.as_columns()
        self.assertTrue(np.isnan(c["m04_long_name"][1]))
        self.assertEqual(c["m01_long_name"][2], float("%.6e" % 27e-9))
        self.assertTrue(any("failed" in w for w in t.warnings))

    def test_failed_as_first_value(self):
        p = self.typed("f.mt0", "$DATA1 SOURCE='HSPICE' VERSION='x'\n.TITLE 't'\n tdelay temper alter#\n failed 25 1\n")
        t = read_measure(p)
        self.assertEqual(t.columns, ["tdelay", "temper", "alter#"])
        self.assertEqual(t.rows, [[None, 25.0, 1.0]])

    def test_monte_carlo_index_many_rows(self):
        lines = [MC_HEAD]
        rng = np.random.RandomState(3)
        vals = []
        for k in range(1, 251):
            r = [float(k), rng.uniform(1e-9, 2e-9), rng.uniform(1e-10, 2e-10), rng.uniform(1e-10, 2e-10),
                 rng.uniform(1e-3, 2e-3), 27.0, 1.0, 1.0]
            vals.append(r)
            f = ["%.5e" % v for v in r]
            if k == 7:
                f[2] = "failed"
            lines.append(" " + " ".join("%-16s" % x for x in f[:4]) + "\n")
            lines.append(" " + " ".join("%-16s" % x for x in f[4:]) + "\n")
        t = read_measure(self.typed("mc.mt0", "".join(lines)))
        self.assertEqual(len(t.rows), 250)
        self.assertEqual(t.sweep_columns, ["index"])
        self.assertEqual(t.measure_columns, ["delay", "rise", "fall", "power"])
        self.assertEqual(t.trailing_columns, ["temper", "status", "alter#"])
        self.assertEqual(t.n_failed, 1)
        self.assertIsNone(t.rows[6][2])
        np.testing.assert_array_equal(t.as_columns()["index"], np.arange(1, 251))
        self.assertEqual(t.rows[100][1], float("%.5e" % vals[100][1]))

    def test_two_alter_sections(self):
        cols = ["gain", "ugf", "temper", "alter#"]
        p = self.path("alt.ma0")
        synth.write_measure(p, [("* run 1", cols, [[60.0, 1e6, 25.0, 1.0]]), ("* run 2", cols, [[58.0, 9e5, 25.0, 2.0]])])
        secs = read_measure_sections(p)
        self.assertEqual(len(secs), 2)
        self.assertEqual(secs[1].title, "* run 2")
        t = read_measure(p)
        self.assertEqual(len(t.sections), 2)
        self.assertEqual(t.rows, [[60.0, 1e6, 25.0, 1.0], [58.0, 9e5, 25.0, 2.0]])
        # different columns: union, None where absent
        synth.write_measure(p, [("* a", ["gain", "temper", "alter#"], [[1.0, 25.0, 1.0]]),
                                ("* b", ["gain", "pm", "temper", "alter#"], [[2.0, 60.0, 25.0, 2.0]])])
        t = read_measure(p)
        self.assertEqual(t.columns, ["gain", "temper", "alter#", "pm"])
        self.assertEqual(t.rows, [[1.0, 25.0, 1.0, None], [2.0, 25.0, 2.0, 60.0]])
        self.assertTrue(any("different columns" in w for w in t.warnings))

    def test_cut_short_row(self):
        p = self.typed("cut.mt0", TYPED + " 3.0000         1.2e-08\n")
        t = read_measure(p)
        self.assertEqual(len(t.rows), 2)
        self.assertTrue(any("last row has 2 of 4" in w for w in t.warnings))

    def test_measform2_pairs(self):
        p = self.typed("p.mt0", "$DATA1 SOURCE='HSPICE' VERSION='x'\n.TITLE 'pairs'\ntdelay = 1.5e-9\ntrise = failed\n"
                                 "tdelay = 1.6e-9\ntrise = 2e-10\n")
        t = read_measure(p)
        self.assertEqual(t.columns, ["tdelay", "trise"])
        self.assertEqual(t.rows, [[1.5e-9, None], [1.6e-9, 2e-10]])

    def test_csv(self):
        p = self.typed("amp.ms0_D.csv", "vin,gain,temper,alter#\n0.1,10.5,25,1\n0.2,failed,25,1\n")
        t = read_measure(p, sweep_names=["vin"])
        self.assertEqual(t.rows, [[0.1, 10.5, 25.0, 1.0], [0.2, None, 25.0, 1.0]])
        self.assertEqual(t.measure_columns, ["gain"])
        bad = self.typed("bad.csv", "0.1,2\n0.3,4\n")
        with self.assertRaises(ResultError) as cm:
            read_measure(bad)
        self.assertIn("measform=0", str(cm.exception))

    def test_errors(self):
        self.assertRaises(ResultError, read_measure, self.typed("e.mt0", "\n\n"))
        self.assertRaises(ResultError, read_measure, self.path("missing.mt0"))
        with self.assertRaises(ResultError) as cm:
            read_measure(self.typed("b.mt0", "$DATA1 x\n.TITLE 't'\n a b\n 1.0 zz\n"))
        self.assertIn("b.mt0:4", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
