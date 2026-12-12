"""Tests of hspicetool.units (SPICE numbers)."""
import math
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool.units import parse_eng, format_eng, si_scale, format_spice, format_plain, format_value  # noqa: E402


class ParseEng(unittest.TestCase):
    def test_suffixes(self):
        cases = {
            "1": 1.0, "1.5": 1.5, ".5": 0.5, "-2": -2.0, "+3": 3.0, "1e-9": 1e-9, "2.5E3": 2500.0,
            "1t": 1e12, "1g": 1e9, "1meg": 1e6, "1x": 1e6, "1k": 1e3, "1m": 1e-3, "1mil": 25.4e-6,
            "1u": 1e-6, "1µ": 1e-6, "1μ": 1e-6, "1n": 1e-9, "1p": 1e-12, "1f": 1e-15, "1a": 1e-18,
        }
        for text, val in cases.items():
            self.assertAlmostEqual(parse_eng(text) / val, 1.0, places=14, msg=text)

    def test_case_and_units(self):
        self.assertAlmostEqual(parse_eng("10pF"), 10e-12, delta=1e-24)
        self.assertAlmostEqual(parse_eng("1.5mV"), 1.5e-3, delta=1e-18)
        self.assertAlmostEqual(parse_eng("2megHz"), 2e6)
        self.assertEqual(parse_eng("3v"), 3.0)
        self.assertAlmostEqual(parse_eng("1M"), 1e-3)            # M is milli
        self.assertAlmostEqual(parse_eng("1MEG"), 1e6)
        self.assertAlmostEqual(parse_eng("10ns"), 10e-9, delta=1e-22)
        self.assertAlmostEqual(parse_eng("1e3k"), 1e6)
        self.assertAlmostEqual(parse_eng("  4.7K  "), 4700.0)
        self.assertAlmostEqual(parse_eng("5mils"), 5 * 25.4e-6)
        self.assertEqual(parse_eng(2), 2.0)

    def test_errors(self):
        for bad in ("", "abc", "1.2.3", "k1", "1 k", "10pF2", "--1", None):
            with self.assertRaises(ValueError) as cm:
                parse_eng(bad)
            self.assertIn(repr(bad) if bad is not None else "None", str(cm.exception))


class FormatEng(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(format_eng(1.234e-9, unit="s"), "1.234 ns")
        self.assertEqual(format_eng(1500, unit="Hz"), "1.5 kHz")
        self.assertEqual(format_eng(2e-6, unit="A"), "2 µA")
        self.assertEqual(format_eng(2e-6, unit="A", plain_u=True), "2 uA")
        self.assertEqual(format_eng(0), "0")
        self.assertEqual(format_eng(0, unit="V"), "0 V")
        self.assertEqual(format_eng(12), "12")
        self.assertEqual(format_eng(-3.3e6, digits=3, unit="V"), "-3.3 MV")
        self.assertEqual(format_eng(999.99996, digits=4), "1 k")
        self.assertEqual(format_eng(float("nan")), "—")
        self.assertEqual(format_eng(float("inf"), unit="V"), "∞ V")
        self.assertEqual(format_eng(1e-21, digits=3), "1.00e-21")
        self.assertEqual(format_eng(123456, digits=6), "123.456 k")

    def test_si_scale(self):
        self.assertEqual(si_scale(3.2e-9), (1e-9, "n"))
        self.assertEqual(si_scale(0), (1.0, ""))
        self.assertEqual(si_scale(float("nan")), (1.0, ""))
        self.assertEqual(si_scale(4.5e6), (1e6, "M"))
        self.assertEqual(si_scale(1e-6, plain_u=True), (1e-6, "u"))
        self.assertEqual(si_scale(-800), (1.0, ""))


class FormatSpice(unittest.TestCase):
    def test_known(self):
        self.assertEqual(format_spice(1e6), "1meg")
        self.assertEqual(format_spice(1.5e-12), "1.5p")
        self.assertEqual(format_spice(0.5), "0.5")
        self.assertEqual(format_spice(1000), "1k")
        self.assertEqual(format_spice(0), "0")
        self.assertEqual(format_spice(-2.2e-9), "-2.2n")
        self.assertEqual(format_spice(1e-21), "1e-21")
        self.assertEqual(format_spice(1e15), "1e15")
        self.assertNotIn("M", format_spice(3.3e6))
        with self.assertRaises(ValueError):
            format_spice(float("nan"))

    def test_round_trip(self):
        rng = np.random.RandomState(7)
        vals = list(10.0 ** rng.uniform(-20, 16, 400) * rng.choice([-1, 1], 400))
        vals += [1.0 / 3, 2.0 / 3 * 1e-9, 123456789012.0, 1e-18, 999.9999999999, math.pi * 1e5]
        for v in vals:
            s = format_spice(v)
            self.assertEqual("%.12g" % parse_eng(s), "%.12g" % v, msg="%r -> %r" % (v, s))
            self.assertNotIn(" ", s)
            self.assertEqual(s, s.lower(), msg=s)



class NoPrefixOnLogUnits(unittest.TestCase):
    def test_db_and_degrees_without_si_prefix(self):
        self.assertEqual(format_eng(0.45, 4, "dB"), "0.45 dB")             # not '450 mdB'
        self.assertEqual(format_eng(0.5676, 4, "dB"), "0.5676 dB")
        self.assertEqual(format_eng(-126.02, 5, "dB"), "-126.02 dB")
        self.assertEqual(format_eng(0.005, 3, "°"), "0.005 °")
        self.assertEqual(format_eng(-109.59, 5, "dBc/Hz"), "-109.59 dBc/Hz")
        self.assertEqual(format_eng(4.5e-3, 3, "V"), "4.5 mV")              # other units keep the prefix


class PlainWithoutUnit(unittest.TestCase):
    def test_unitless_values_are_plain_numbers(self):
        self.assertEqual(format_value(0.55, 5, ""), "0.55")                 # not '550 m'
        self.assertEqual(format_value(0.55, 5, "V"), "550 mV")              # a unit keeps its SI prefix
        self.assertEqual(format_value(560e-3, 4, "V"), "560 mV")
        for v, want in ((0.55, "0.55"), (61, "61"), (-0.3, "-0.3"), (0.30000000000000004, "0.3"), (1e-4, "0.0001"),
                        (123456, "123456"), (999999.4, "999999"), (0, "0"), (-0.0, "0"),
                        (2e-5, "2e-05"), (1e6, "1e+06"), (999999.7, "1e+06"), (1.5e-21, "1.5e-21"),
                        (float("nan"), "—"), (float("inf"), "∞"), (float("-inf"), "-∞")):
            self.assertEqual(format_plain(v), want, v)
        self.assertEqual(format_plain(123456, 4), "123500")
        self.assertEqual(format_plain(0.123456789, 4), "0.1235")
        with self.assertRaises(ValueError):
            format_plain("x")


if __name__ == "__main__":
    unittest.main()
