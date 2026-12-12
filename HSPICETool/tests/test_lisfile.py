"""Tests of hspicetool.results.lisfile on synthetic listings written by the tests."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool.results.lisfile import scan_lis  # noqa: E402
from hspicetool.results.postfile import ResultError  # noqa: E402
from hspicetool.results import synth  # noqa: E402

TYPED = """ ****** HSPICE -- typed listing ******
  Input File: amp.sp
* my amplifier testbench
 **warning** (amp.sp:12) the model card
    has an unusual parameter
    second continuation line

 ****** transient analysis tnom=  25.000 temp=  25.000 ******
 falltime= 3.7885E-08 targ= 7.0408E-08      trig= 3.2524E-08
 vmax= 1.2m
 tfail= failed
 x= 1 y= 2
          ***** job concluded
  total cpu time            0.09 seconds
"""


class LisTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="lis_test_")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def path(self, name):
        return os.path.join(self.dir, name)

    def test_typed(self):
        p = self.path("t.lis")
        with open(p, "w") as fh:
            fh.write(TYPED)
        li = scan_lis(p)
        self.assertEqual(li.status, "warning")
        self.assertEqual(li.concluded, 1)
        self.assertFalse(li.aborted)
        self.assertEqual(li.input_file, "amp.sp")
        self.assertEqual(li.title, "my amplifier testbench")
        self.assertEqual(li.n_warnings, 1)
        ln, text = li.warnings[0]
        self.assertEqual(ln, 4)
        self.assertEqual(text.splitlines(), ["**warning** (amp.sp:12) the model card", "has an unusual parameter",
                                             "second continuation line"])
        self.assertEqual(li.measures, [("falltime", 3.7885e-08, 9), ("vmax", 1.2e-3, 10), ("tfail", None, 11)])
        self.assertEqual(li.times, ["total cpu time            0.09 seconds"])

    def test_concluded(self):
        p = self.path("ok.lis")
        synth.write_lis(p, "concluded", measures=[("trise", 2.2e-6)], sections=2)
        li = scan_lis(p)
        self.assertEqual((li.status, li.concluded, li.n_errors, li.n_warnings), ("ok", 2, 0, 0))
        self.assertEqual(li.measure_dict(), {"trise": [2.2e-6, 2.2e-6]})
        self.assertEqual(len(li.times), 4)

    def test_error(self):
        p = self.path("err.lis")
        synth.write_lis(p, "error", n_errors=2)
        li = scan_lis(p)
        self.assertEqual(li.status, "error")
        self.assertTrue(li.aborted)
        self.assertEqual(li.n_errors, 2)
        self.assertIn("floating", li.errors[0][1])

    def test_warning_only(self):
        p = self.path("w.lis")
        synth.write_lis(p, "warning", n_warnings=250)
        li = scan_lis(p)
        self.assertEqual(li.status, "warning")
        self.assertEqual(li.n_warnings, 250)
        self.assertEqual(len(li.warnings), 200)
        self.assertEqual(li.concluded, 1)

    def test_empty_and_truncated(self):
        p = self.path("e.lis")
        synth.write_lis(p, "empty")
        li = scan_lis(p)
        self.assertEqual(li.status, "empty")
        self.assertFalse(li.aborted)
        p = self.path("a.lis")
        synth.write_lis(p, "aborted")
        li = scan_lis(p)
        self.assertEqual(li.status, "aborted")
        self.assertTrue(li.aborted)
        # a second section that never finished after a concluded one
        p = self.path("b.lis")
        synth.write_lis(p, "concluded")
        with open(p, "a") as fh:
            fh.write(" ****** transient analysis tnom=  25.000 temp=  25.000 ******\n 0.1 0.2\n")
        li = scan_lis(p)
        self.assertEqual(li.concluded, 1)
        self.assertTrue(li.aborted)

    def test_missing(self):
        self.assertRaises(ResultError, scan_lis, self.path("none.lis"))


if __name__ == "__main__":
    unittest.main()
