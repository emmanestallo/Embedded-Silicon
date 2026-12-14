"""Tests of hspicetool.results.postfile on synthetic files written by the tests (no simulator output)."""
import importlib.util
import os
import resource
import shutil
import sys
import tempfile
import time
import tracemalloc
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

from hspicetool.results.postfile import (ResultError, open_post, is_post_file, kind_from_suffix,  # noqa: E402
                                         split_suffix, parse_number, unit_of, default_xname, suffix_label)
from hspicetool.results import synth  # noqa: E402

GMID = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, "GMIDTool", "gmid_char.py"))

Q = np.vectorize(synth.quantize)


def q(a, digits=7):
    a = np.asarray(a)
    if np.iscomplexobj(a):
        return Q(a.real, digits) + 1j * Q(a.imag, digits)
    return Q(a, digits).astype(float)


# ------------------------------------------------------------------------------ hand-typed fixtures
# Laid out as GMIDTool/gmid_char.py::read_sw0 reads them: header ending in $&%#, the independent
# variable first in the name list, outer-sweep names last; 13-character fields packed without
# separator; negative numbers as -.ddddddd; 3-digit exponents without E; tables end with 1e30.
SW0_TYPED = """* hand-typed .sw0-style header
       1       1       1       1
vgs              i(vdd            m_gm             vds
$&%#
0.1000000E+000.0000000E+00-.1234567-1010.0000000E+00
0.5000000E+00-.2500000E-040.1000000E-030.1000000E+01
-.1000000E-030.2000000E-030.1000000E+31
0.2000000E+000.0000000E+00-.2000000E-990.1000000E-99
0.5000000E+00-.3000000E-040.1200000E-030.1000000E+01
-.1200000E-030.2400000E-030.1000000E+31
"""
SW0_X = [0.0, 0.5, 1.0]
SW0_I = [[-1.234567e-102, -2.5e-5, -1.0e-4], [-2.0e-100, -3.0e-5, -1.2e-4]]
SW0_GM = [[0.0, 1.0e-4, 2.0e-4], [1.0e-100, 1.2e-4, 2.4e-4]]

AC0_TYPED = """* hand-typed .ac0-style header, SWEEP DATA with two columns, last table cut short
       1       1       1       1       1
hertz            v(out            onoise(mag       vgs              vds
$&%#
0.6000000E+000.9000000E+000.1000000E+040.1000000E+02
-.5000000E+000.1234567-1200.1000000E+050.9000000E+01
-.4000000E+010.2000000E-080.1000000E+31
0.7000000E+000.9000000E+000.1000000E+040.1100000E+02
-.6000000E+000.2345678-1200.1000000E+050.8000000E+01
-.4500000E+010.21"""

TRAN_SWEEP_TYPED = """* hand-typed transient sweep: tables of different lengths
       1       1       1
TIME             v(a              tsweep
$&%#
0.1000000E+010.0000000E+000.0000000E+000.1000000E-09
0.5000000E+000.2000000E-090.1000000E+010.1000000E+31
0.2000000E+010.0000000E+000.0000000E+000.1500000E-09
0.7500000E+000.1000000E+31
"""


# The .ev# header as printed in the HSPICE RF user guide (p.274), with read_sw0-style data blocks:
# env_time first, rows of hertz, v(in) re/im, v(out) re/im, n0 f0 n1 f1, a 1e30 end value per block.
EV_TYPED = """* hand-typed .ev#-style file
       1       1       1       1       1       1       1
hertz    v(in)    v(out)    n0   f0    n1   f1   sweep    env_time     $&%#
0.0000000E+000.0000000E+000.0000000E+000.0000000E+00
0.1000000E+000.0000000E+000.0000000E+000.1000000E+10
0.0000000E+000.1100000E+100.1000000E+100.1000000E+01
0.0000000E+000.2000000E+01-.5000000E+000.1000000E+01
0.1000000E+100.0000000E+000.1100000E+100.1000000E+31
0.1000000E-080.0000000E+000.0000000E+000.0000000E+00
0.1000000E+000.0000000E+000.0000000E+000.1000000E+10
0.0000000E+000.1100000E+100.1000000E+100.1000000E+01
0.0000000E+000.2100000E+01-.4000000E+000.1000000E+01
0.1000000E+100.0000000E+000.1100000E+100.1000000E+31
"""


class PostFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="post_test_")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def path(self, name):
        return os.path.join(self.dir, name)

    def typed(self, name, text):
        p = self.path(name)
        with open(p, "w", newline="\n") as fh:
            fh.write(text)
        return p

    # ------------------------------------------------------------------ helpers
    def test_suffixes_and_numbers(self):
        self.assertEqual(kind_from_suffix("tr0"), "tran")
        self.assertEqual(kind_from_suffix(".SW12"), "dc")
        self.assertEqual(kind_from_suffix("ac3"), "ac")
        self.assertEqual(kind_from_suffix("hb0"), "hb")
        self.assertEqual(split_suffix("p2d4"), ("p2d", 4))
        self.assertEqual(split_suffix("lis"), ("lis", None))
        self.assertEqual(parse_number("0.1234567-101"), 1.234567e-102)
        self.assertEqual(parse_number("-.1216721E-15"), -1.216721e-16)
        self.assertEqual(parse_number("0.1234567+100"), 1.234567e99)
        self.assertEqual(unit_of("TIME"), "s")
        self.assertEqual(unit_of("HERTZ"), "Hz")
        self.assertEqual(unit_of("v(out"), "V")
        self.assertEqual(unit_of("i(vdd"), "A")
        self.assertEqual(unit_of("onoise(mag"), "V/sqrt(Hz)")
        self.assertEqual(unit_of("vdb(out"), "dB")
        self.assertEqual(unit_of("vp(out"), "deg")
        self.assertEqual(unit_of("m_gm"), "")

    def test_format_value_layout(self):
        self.assertEqual(synth.format_value(0.3242995e-15), "0.3242995E-15")
        self.assertEqual(synth.format_value(-0.1216721e-15), "-.1216721E-15")
        self.assertEqual(synth.format_value(1.234567e-102), "0.1234567-101")
        self.assertEqual(synth.format_value(1e30), "0.1000000E+31")
        self.assertEqual(len(synth.format_value(-1.5e200)), 13)

    # ------------------------------------------------------------------ hand-typed fixtures
    def test_typed_sw0(self):
        p = self.typed("typed.sw0", SW0_TYPED)
        self.assertTrue(is_post_file(p))
        tab = open_post(p)[0]
        self.assertEqual(tab.analysis, "dc")
        self.assertEqual(tab.xname, "vgs")
        self.assertEqual(tab.sweep_name, "vds")
        self.assertEqual(tab.sweep_values, [0.1, 0.2])
        self.assertEqual(tab.n_members(), 2)
        for m in range(2):
            np.testing.assert_array_equal(tab.x(m), SW0_X)
            np.testing.assert_array_equal(tab.wave("I(VDD)", m).y, SW0_I[m])
            np.testing.assert_array_equal(tab.wave("m_gm", m).y, SW0_GM[m])
        self.assertEqual(tab.wave("i(vdd)").unit, "A")
        self.assertTrue(any("inferred" in w for w in tab.warnings))
        # with the deck hint the layout is not inferred
        tab2 = open_post(p, kind="dc", xname="vgs", n_sweep=1)[0]
        self.assertFalse(tab2.warnings)

    def test_typed_ac0_truncated_decorated(self):
        p = self.typed("typed.ac0", AC0_TYPED)
        tab = open_post(p)[0]
        self.assertEqual(tab.xname, "hertz")
        self.assertEqual(tab.sweep_name, "vgs,vds")
        self.assertEqual(tab.sweep_values, [(0.6, 0.9), (0.7, 0.9)])
        self.assertEqual(tab.n_members(), 2)
        np.testing.assert_array_equal(tab.x(0), [1e3, 1e4])
        np.testing.assert_array_equal(tab.wave("V(OUT)", 0).y, [10.0 - 0.5j, 9.0 - 4.0j])
        np.testing.assert_array_equal(tab.wave("onoise", 0).y, [1.234567e-121, 2.0e-9])
        self.assertEqual(tab.wave("onoise").name, "onoise(mag")
        self.assertEqual(tab.wave("onoise").unit, "V/sqrt(Hz)")
        self.assertFalse(tab.wave("onoise").is_complex)
        # last table: no end marker, cut inside a field -> its one complete row, and warnings
        np.testing.assert_array_equal(tab.x(1), [1e3])
        np.testing.assert_array_equal(tab.wave("v(out)", 1).y, [11.0 - 0.6j])
        self.assertTrue(any("no end marker" in w for w in tab.warnings))
        self.assertTrue(any("incomplete" in w and "1 complete rows" in w for w in tab.warnings))

    def test_typed_tran_sweep_unequal(self):
        p = self.typed("typed.tr0", TRAN_SWEEP_TYPED)
        tab = open_post(p)[0]
        self.assertEqual(tab.xname, "TIME")
        self.assertEqual(tab.sweep_name, "tsweep")
        self.assertEqual(tab.sweep_values, [1.0, 2.0])
        np.testing.assert_array_equal(tab.x(0), [0.0, 1e-10, 2e-10])
        np.testing.assert_array_equal(tab.x(1), [0.0, 1.5e-10])
        np.testing.assert_array_equal(tab.wave("v(a)", 0).y, [0.0, 0.5, 1.0])
        np.testing.assert_array_equal(tab.wave("v(a)", 1).y, [0.0, 0.75])
        fam = tab.family("v(a)")
        self.assertEqual(fam[1].name, "v(a @ tsweep=2")

    # ------------------------------------------------------------------ round trips
    def roundtrip(self, name, xname, names, tables, sweep_names=(), digits=7, sep="", per_line=6, **kw):
        p = self.path(name)
        synth.write_post(p, xname, names, tables, sweep_names, digits=digits, sep=sep, per_line=per_line)
        tab = open_post(p, **kw)[0]
        self.assertEqual(tab.n_members(), len(tables))
        for m, (sweep, x, cols) in enumerate(tables):
            np.testing.assert_array_equal(tab.x(m), q(x, digits))
            for n in names:
                y = tab.wave(n, m).y
                self.assertEqual(np.iscomplexobj(y), np.iscomplexobj(cols[n]), n)
                np.testing.assert_array_equal(y, q(cols[n], digits))
            if sweep_names:
                exp = [synth.quantize(v, digits) for v in sweep]
                self.assertEqual(tab.sweep_values[m], exp[0] if len(exp) == 1 else tuple(exp))
        return tab

    def test_roundtrip_tran(self):
        rng = np.random.RandomState(1)
        t = np.cumsum(rng.uniform(1e-12, 1e-10, 500))
        cols = {"v(in": np.sin(t * 1e10), "v(out": rng.standard_normal(500) * 1e-120, "i(vin": -rng.uniform(0, 1e-3, 500)}
        tab = self.roundtrip("rt.tr0", "TIME", ["v(in", "v(out", "i(vin"], [((), t, cols)])
        for typed in ("V(OUT)", "v( out )", "v(out)", "V(Out"):
            self.assertEqual(tab.resolve(typed), "v(out", typed)
        self.assertEqual(tab.wave("v(in)").unit, "V")
        self.assertEqual(tab.xunit, "s")

    def test_roundtrip_ac_complex_and_noise(self):
        f = 10.0 ** np.linspace(0, 9, 37)
        h = 100.0 / ((1 + 1j * f / 1e4) * (1 + 1j * f / 1e7))
        cols = {"v(out": h, "i(vin": h * 1e-3j, "vdb(out": 20 * np.log10(abs(h)), "onoise": 1e-8 / np.sqrt(f),
                "inoise": 1e-130 * np.ones_like(f)}
        names = ["v(out", "i(vin", "vdb(out", "onoise", "inoise"]
        tables = [((0.6, 0.9), f, cols), ((0.7, 0.9), f, dict((k, v * 1.1) for k, v in cols.items()))]
        tab = self.roundtrip("rt.ac0", "HERTZ", names, tables, ["vgs", "vds"])
        self.assertEqual(sorted(tab.info["complex"]), ["i(vin", "v(out"])
        self.assertEqual(tab.wave("vdb(out)").unit, "dB")

    def test_roundtrip_dc_nested(self):
        vgs = np.linspace(0, 1.2, 25)
        tables = [((vd,), vgs, {"i(vdd": -1e-3 * vgs ** 2 * (1 + vd), "m_gm": 2e-3 * vgs * (1 + vd)})
                  for vd in (0.2, 0.4, 0.6, 0.8)]
        tab = self.roundtrip("rt.sw0", "vgs", ["i(vdd", "m_gm"], tables, ["vds"])
        self.assertEqual(tab.sweep_name, "vds")
        self.assertEqual(tab.xunit, "")

    def test_roundtrip_monte_unequal(self):
        rng = np.random.RandomState(2)
        tables = []
        for k in range(12):
            n = 50 + rng.randint(0, 30)
            t = np.cumsum(rng.uniform(1e-12, 1e-10, n))
            tables.append(((k + 1.0,), t, {"v(out": 1 - np.exp(-t / 1e-9)}))
        tab = self.roundtrip("rt.tr1", "TIME", ["v(out"], tables, ["monte_carlo"])
        self.assertEqual(len(set(tab.x(m).size for m in range(12))) > 1, True)

    def test_roundtrip_space_separated_and_wide(self):
        """Regex tokenizer path (separator) and fixed path with 16-character fields."""
        t = np.linspace(0, 1e-9, 40)
        cols = {"v(a": np.cos(t * 1e10) * 1e-101}
        tab = self.roundtrip("sp.tr0", "TIME", ["v(a"], [((), t, cols)], sep=" ", per_line=5)
        self.assertEqual(tab.info["regex_chunks"], 1)
        tab = self.roundtrip("wide.tr0", "TIME", ["v(a"], [((), t, cols)], digits=10)
        self.assertEqual(tab.info["fixed_chunks"], 1)

    def test_flat_nested_dc(self):
        """read_sw0's second branch: one table holding all outer points, no outer values in the file."""
        vgs = np.linspace(0, 1, 11)
        x = np.concatenate([vgs] * 3)
        y = np.concatenate([vgs * k for k in (1.0, 2.0, 3.0)])
        p = self.path("flat.sw0")
        synth.write_post(p, "vgs", ["i(vd"], [((), x, {"i(vd": y})])
        tab = open_post(p, kind="dc", xname="vgs", n_sweep=(0, 1))[0]
        self.assertEqual(tab.n_members(), 3)
        np.testing.assert_array_equal(tab.x(2), q(vgs))
        np.testing.assert_array_equal(tab.wave("i(vd)", 2).y, q(vgs * 3.0))
        self.assertTrue(any("segments" in w for w in tab.warnings))

    def test_duplicate_names(self):
        p = self.path("dup.tr0")
        t = np.linspace(0, 1, 5)
        synth.write_post(p, "TIME", ["v(a", "v(a"], [((), t, {"v(a": t})])
        tab = open_post(p)[0]
        self.assertEqual(tab.names, ["v(a", "v(a#2"])
        self.assertTrue(any("more than once" in w for w in tab.warnings))

    def test_display_names_are_found(self):
        """Stored names stay as written (N1-N5); the display form of each (dataset.display_name: `v(op)`,
        `v(op)#2`) is found by the table's lookup and gives the same column."""
        from hspicetool.results.dataset import display_name
        p = self.path("open.tr0")
        t = np.linspace(0, 1e-9, 7)
        cols = {"v(op": np.sin(t * 1e9), "i(vdd": -1e-3 * t / t[-1], "par(v(x1.n5": 0.25 + t * 1e8,
                "nlp_l(f": -100.0 - t * 1e9}
        names = ["v(op", "i(vdd", "par(v(x1.n5", "nlp_l(f", "v(op"]
        synth.write_post(p, "TIME", names, [((), t, cols)])
        tab = open_post(p)[0]
        stored = ["v(op", "i(vdd", "par(v(x1.n5", "nlp_l(f", "v(op#2"]
        self.assertEqual(tab.names, stored)
        self.assertEqual([display_name(n) for n in tab.names],
                         ["v(op)", "i(vdd)", "par(v(x1.n5))", "nlp_l(f)", "v(op)#2"])
        for n in stored:
            d = display_name(n)
            self.assertEqual(tab.resolve(d), n, d)
            self.assertEqual(tab.resolve(d.upper()), n, d)
            np.testing.assert_array_equal(tab.wave(d).y, tab.wave(n).y)
        np.testing.assert_array_equal(tab.wave("par(v(x1.n5))").y, q(cols["par(v(x1.n5"]))

    def test_unknown_suffix_opened_with_its_letters(self):
        p = self.path("rf.hb0")
        f = np.linspace(1e9, 5e9, 5)
        synth.write_post(p, "HERTZ", ["v(o"], [((), f, {"v(o": f * (1 + 1j)})])
        tab = open_post(p)[0]
        self.assertEqual(tab.analysis, "hb")
        np.testing.assert_array_equal(tab.wave("v(o)").y, q(f * (1 + 1j)))

    # ------------------------------------------------------------------ HSPICE RF files
    def test_typed_envelope_with_sweep_keyword(self):
        p = self.typed("typed.ev0", EV_TYPED)
        tab = open_post(p)[0]
        self.assertEqual(tab.analysis, "env")
        self.assertEqual(tab.names, ["v(in)", "v(out)", "n0", "f0", "n1", "f1"])
        self.assertEqual(tab.sweep_name, "env_time")
        self.assertEqual(tab.sweep_values, [0.0, 1e-9])
        self.assertEqual(sorted(tab.info["complex"]), ["v(in)", "v(out)"])
        np.testing.assert_array_equal(tab.x(1), [0.0, 1e9])
        np.testing.assert_array_equal(tab.wave("V(OUT)", 0).y, [0.1, 2.0 - 0.5j])
        np.testing.assert_array_equal(tab.wave("v(out)", 1).y, [0.1, 2.1 - 0.4j])
        np.testing.assert_array_equal(tab.wave("n0", 1).y, [0.0, 1.0])
        np.testing.assert_array_equal(tab.wave("f1", 0).y, [1.1e9, 1.1e9])

    def test_hb_mixing_products_relaxed_x(self):
        f = np.array([0.0, 0.9e9, 1.0e9, 0.1e9, 1.9e9])          # mixing products, not sorted
        tables = []
        for pin in (1e-5, 1e-4, 1e-3):
            tables.append(((pin,), f, {"v(out)": (1 + 1j) * np.arange(1, 6) * pin, "p(rl)": (0.5 + 0j) * f * pin,
                                       "vdb(out)": 20 * np.log10(np.arange(1, 6) * pin)}))
        tab = self.roundtrip("mix.hb0", "HERTZ", ["v(out)", "p(rl)", "vdb(out)"], tables, ["pin"])
        self.assertEqual(tab.analysis, "hb")
        self.assertTrue(any("harmonic" in w for w in tab.warnings))
        self.assertEqual(sorted(tab.info["complex"]), ["p(rl)", "v(out)"])
        # the same file as a .tr# (strict x) is refused with the detailed report
        shutil.copy(self.path("mix.hb0"), self.path("mix.tr0"))
        with self.assertRaises(ResultError) as cm:
            open_post(self.path("mix.tr0"))
        self.assertIn("not monotonic", str(cm.exception))

    def test_phase_noise_real(self):
        fo = 10.0 ** np.linspace(3, 8, 11)
        tab = self.roundtrip("osc.pn0", "HERTZ", ["phnoise", "onoise", "nf"],
                             [((), fo, {"phnoise": -100 - 20 * np.log10(fo / 1e4), "onoise": 1e-9 / fo, "nf": 3 + 0 * fo})])
        self.assertEqual(tab.info["complex"], [])
        self.assertEqual(tab.wave("phnoise").unit, "dBc/Hz")
        self.assertEqual(tab.wave("nf").unit, "dB")
        self.assertEqual(kind_from_suffix("snpn0"), "snpn")
        self.assertEqual(kind_from_suffix("hr0"), "hbtran")
        self.assertEqual(default_xname("hbtran"), "time")
        self.assertIn("Harmonic balance", suffix_label("hb0"))

    # ------------------------------------------------------------------ errors and laziness
    def test_not_a_post_file(self):
        p = self.typed("x.tr0", "just some text\nwithout terminator\n")
        self.assertFalse(is_post_file(p))
        with self.assertRaises(ResultError) as cm:
            open_post(p)
        self.assertIn("post=2", str(cm.exception))
        b = self.path("bin.tr0")
        with open(b, "wb") as fh:
            fh.write(b"\x04\x00\x00\x00" * 8 + b"0" * 64)
        self.assertFalse(is_post_file(b))
        with self.assertRaises(ResultError) as cm:
            open_post(b)
        self.assertIn("binary", str(cm.exception))
        e = self.typed("empty.tr0", "")
        self.assertRaises(ResultError, open_post, e)

    def test_no_layout_fits_report(self):
        bad = SW0_TYPED.replace("-.1000000E-030.2000000E-030.1000000E+31", "0.1000000E+31", 1)
        p = self.typed("bad.sw0", bad)
        with self.assertRaises(ResultError) as cm:
            open_post(p)
        msg = str(cm.exception)
        self.assertIn("no layout fits", msg)
        self.assertIn("vgs i(vdd m_gm vds", msg)
        self.assertIn("sizes", msg)
        self.assertIn("tried", msg)

    def test_header_only(self):
        p = self.typed("hdr.tr0", "* x\n 1 1\nTIME v(a\n$&%#\n")
        tab = open_post(p)[0]
        self.assertEqual(tab.n_members(), 0)
        self.assertTrue(any("no data" in w for w in tab.warnings))

    def test_lazy_corrupt_data_fails_on_access(self):
        n = 8000
        t = np.linspace(0, 1e-6, n)
        p = self.path("corrupt.tr0")
        synth.write_post(p, "TIME", ["v(a", "v(b", "v(c"], [((), t, {"v(a": t * 1e6 + 0.5, "v(b": t, "v(c": t})])
        with open(p, "rb") as fh:
            data = fh.read()
        pos = data.rfind(b"0.", 0, len(data) - 200)          # a field near the end of the table
        pos = data.rfind(b"\n", 0, pos) + 1                    # first field of that line
        data = data[:pos + 4] + b"x" + data[pos + 5:]
        with open(p, "wb") as fh:
            fh.write(data)
        tab = open_post(p)[0]                                 # opening does not convert the data
        with self.assertRaises(ResultError) as cm:
            tab.wave("v(a)")
        self.assertIn("byte %d" % pos, str(cm.exception))

    # ------------------------------------------------------------------ differential test
    def test_against_gmid_read_sw0(self):
        """Main acceptance check: identical numbers to the engineer's reader GMIDTool/gmid_char.py::read_sw0."""
        if not os.path.isfile(GMID):
            self.skipTest("GMIDTool/gmid_char.py not found next to HSPICETool (%s); differential test skipped" % GMID)
        spec = importlib.util.spec_from_file_location("gmid_char_under_test", GMID)
        gm = importlib.util.module_from_spec(spec)
        dwb, sys.dont_write_bytecode = sys.dont_write_bytecode, True      # no GMIDTool/__pycache__ from this import
        spec.loader.exec_module(gm)
        sys.dont_write_bytecode = dwb
        rng = np.random.RandomState(7)
        # nested DC .sw0: inner vgs, outer vds
        vgs = np.round(np.arange(0.0, 1.2001, 0.05), 10)
        vds = [0.1, 0.4, 0.7, 1.0, 1.3, 1.6]
        tables = []
        for vd in vds:
            tables.append(((vd,), vgs, {"m_nch_gm": 1e-3 * vgs * (1 + vd) + rng.uniform(0, 1e-6, vgs.size),
                                         "m_nch_id": -1e-4 * vgs ** 2 * vd - 1e-110,
                                         "m_nch_gds": rng.uniform(1e-9, 1e-6, vgs.size)}))
        p = self.path("tb.sw0")
        synth.write_post(p, "vgs", ["m_nch_gm", "m_nch_id", "m_nch_gds"], tables, ["vds"])
        want = ["m_nch_gm", "m_nch_gds", "m_nch_id"]
        x, outer, data = gm.read_sw0(p, len(vgs), len(vds), "vgs", want)
        tab = open_post(p, kind="dc", xname="vgs", n_sweep=1)[0]
        self.assertEqual(tab.n_members(), len(vds))
        np.testing.assert_array_equal(np.asarray(tab.sweep_values), outer)
        for m in range(len(vds)):
            np.testing.assert_array_equal(tab.x(m), x)
            for k, w in enumerate(want):
                np.testing.assert_array_equal(tab.wave(w, m).y, data[:, m, k])
        # SWEEP DATA .ac0: two leading values per table, complex voltages, real onoise (with 3-digit exponents)
        f = 10.0 ** (np.arange(41) / 10.0)
        rows = [(0.5, 0.2), (0.6, 0.2), (0.5, 0.8), (0.6, 0.8)]
        tables = []
        for vg, vd in rows:
            h = (10 * vg) / ((1 + 1j * f / 1e2) * (1 + 1j * f / 1e3))
            tables.append(((vg, vd), f, {"v(out": h, "v(in": np.ones_like(f) * (1 + 0j),
                                         "onoise": 1e-9 * np.sqrt(1 + 1e2 / f) * vd * 10.0 ** -rng.randint(0, 120, f.size)}))
        p = self.path("tbn.ac0")
        synth.write_post(p, "HERTZ", ["v(out", "v(in", "onoise"], tables, ["vgs", "vds"])
        x, outer, data = gm.read_sw0(p, len(f), len(rows), "hertz", ["v(out", "onoise", "v(in"], ac=True)
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=2)[0]
        self.assertFalse(tab.warnings)
        np.testing.assert_array_equal(np.asarray(tab.sweep_values), outer)
        for m in range(len(rows)):
            np.testing.assert_array_equal(tab.x(m), x)
            np.testing.assert_array_equal(tab.wave("v(out)", m).y.real, data[:, m, 0])
            np.testing.assert_array_equal(tab.wave("onoise", m).y, data[:, m, 1])
            np.testing.assert_array_equal(tab.wave("v(in)", m).y.real, data[:, m, 2])
        # the imaginary parts are the column after the real one (read_sw0 never returns them)
        x2, _, data2 = gm.read_sw0(p, len(f), len(rows), "hertz", ["onoise"], ac=True)
        np.testing.assert_array_equal(data2[:, :, 0], data[:, :, 1])

    # ------------------------------------------------------------------ shapes of the first server run (2026-12-12)
    def observed_sw0(self, name="obs.sw0", tables=1):
        """.sw0 of `.DC vin 0 1 0.1` as observed: `VOLTS v(in v(out i(vin`, 11 rows x 4 columns per table."""
        x = np.round(np.arange(11) * 0.1, 10)
        p = self.path(name)
        synth.write_post(p, "VOLTS", ["v(in", "v(out", "i(vin"],
                         [((), x, {"v(in": x, "v(out": x, "i(vin": np.zeros(11)})] * tables)
        return p, x

    def test_observed_sw0_volts(self):
        """(i) x written as VOLTS while the deck sweeps vin: the first name is the x column (B1)."""
        p, x = self.observed_sw0()
        for kw in ({"kind": "dc", "xname": "vin", "n_sweep": 0}, {}):
            tab = open_post(p, **kw)[0]
            self.assertEqual(tab.xname, "VOLTS")
            self.assertEqual(tab.xunit, "V")
            self.assertEqual(tab.names, ["v(in", "v(out", "i(vin"])
            self.assertEqual((tab.info["ncols"], tab.info["n_sweep"], tab.n_members()), (4, 0, 1))
            np.testing.assert_array_equal(tab.x(0), q(x))
            np.testing.assert_array_equal(tab.wave("v(out)").y, q(x))
            np.testing.assert_array_equal(tab.wave("i(vin)").y, np.zeros(11))
            self.assertEqual(tab.info["tokenisation"], "plain")
            self.assertEqual(tab.info["joined_names"], [])
        hinted = open_post(p, kind="dc", xname="vin", n_sweep=0)[0]
        self.assertEqual(hinted.warnings, [])                     # the hint is honoured: nothing inferred
        self.assertEqual(unit_of("volts"), "V")

    def test_observed_sw0_ranking(self):
        """(vi) B2 on the observed .sw0 without a hint: VOLTS with 0 sweep values (x strictly increasing) wins over
        VOLTS with 2 (x only non-decreasing), which made the first server run fail with 'several layouts fit'."""
        p, x = self.observed_sw0()
        tab = open_post(p)[0]
        self.assertEqual(tab.info["n_sweep"], 0)
        inf = [w for w in tab.warnings if "layout inferred" in w]
        self.assertEqual(len(inf), 1, tab.warnings)
        self.assertIn("VOLTS with 2 sweep value(s) (x not strictly monotonic)", inf[0])
        # a tie (x non-decreasing in both layouts): one table -> 0 sweep values, the alternative named
        xs = np.repeat(np.arange(6.0), 2)
        q1 = self.path("tie.sw0")
        synth.write_post(q1, "VOLTS", ["v(a", "v(b", "v(c"], [((), xs, {"v(a": xs, "v(b": xs, "v(c": xs})])
        tab = open_post(q1)[0]
        self.assertEqual(tab.info["n_sweep"], 0)
        np.testing.assert_array_equal(tab.x(0), xs)
        self.assertTrue(any("layout inferred" in w and "VOLTS with 2 sweep value(s) (0 sweep values preferred" in w
                            for w in tab.warnings), tab.warnings)
        # the same tie in a file of two tables is refused
        q2 = self.path("tie2.sw0")
        synth.write_post(q2, "VOLTS", ["v(a", "v(b", "v(c"], [((), xs, {"v(a": xs, "v(b": xs, "v(c": xs})] * 2)
        with self.assertRaises(ResultError) as cm:
            open_post(q2)
        self.assertIn("several layouts fit", str(cm.exception))

    def observed_ac0(self, name, **kw):
        f = 1e3 * 10.0 ** (np.arange(101) / 20.0)                 # .AC DEC 20 1k 100MEG
        h = 1.0 / (1.0 + 1j * f / 159.155e3)
        cols = {"v(out": h, "vdb(out": 20 * np.log10(np.abs(h)), "vp(out": np.degrees(np.angle(h)),
                "onoise(mag": 4.07e-9 * np.abs(h), "inoise(mag": 4.07e-9 * np.ones(f.size)}
        names = ["v(out", "vdb(out", "vp(out", "onoise(mag", "inoise(mag"]
        p = self.path(name)
        synth.write_post(p, "HERTZ", names, [((), f, cols)], **kw)
        return p, f, cols

    def check_ac0(self, tab, f, cols):
        self.assertEqual(tab.xname, "HERTZ")
        self.assertEqual(tab.names, ["v(out", "vdb(out", "vp(out", "onoise(mag", "inoise(mag"])
        self.assertEqual(tab.info["ncols"], 7)
        self.assertEqual(tab.info["complex"], ["v(out"])
        self.assertEqual(tab.resolve("inoise"), "inoise(mag")
        self.assertEqual(tab.resolve("onoise"), "onoise(mag")
        np.testing.assert_array_equal(tab.x(0), q(f))
        for n, y in cols.items():
            np.testing.assert_array_equal(tab.wave(n).y, q(y), n)
        self.assertFalse(tab.wave("inoise").is_complex)
        self.assertFalse([w for w in tab.warnings if "inferred" in w], tab.warnings)

    def test_observed_ac0_name_cut_by_fixed_length_lines(self):
        """(ii) header written as a stream of 80-character lines with the break inside inoise(mag (O3)."""
        p, f, cols = self.observed_ac0("wrap.ac0", record=80, straddle=("inoise(mag", 8))
        with open(p) as fh:
            self.assertIn("inoise(m\nag ", fh.read(1000))            # the cut is really there
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=0)[0]
        self.check_ac0(tab, f, cols)
        self.assertEqual(tab.warnings, [])                          # joined is the first try: no warning
        self.assertTrue(tab.info["header_fixed_record"])
        self.assertEqual(tab.info["header_record_length"], 80)
        self.assertEqual(tab.info["tokenisation"], "joined")
        self.assertIn("inoise(m+ag", tab.info["joined_names"])
        self.assertEqual(open_post(p)[0].info["ncols"], 7)          # without the deck hint as well

    def test_observed_ac0_name_cut_in_free_form_header(self):
        """(ii) the same names in a free-form header (unequal lines), inoise(m / ag: read through the fallback."""
        p, f, cols = self.observed_ac0("free.ac0")
        with open(p) as fh:
            text = fh.read()
        head, data = text.split("$&%#", 1)
        self.assertEqual(head.count("inoise(mag"), 1)
        with open(p, "w", newline="\n") as fh:
            fh.write(head.replace("inoise(mag", "inoise(m\nag") + "$&%#" + data)
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=0)[0]
        self.check_ac0(tab, f, cols)
        self.assertFalse(tab.info["header_fixed_record"])
        self.assertEqual(tab.info["tokenisation"], "joined")
        self.assertEqual(tab.info["joined_names"], ["inoise(m+ag"])
        self.assertEqual([w for w in tab.warnings if "joined across line breaks" in w and "inoise(m+ag" in w],
                         tab.warnings)
        self.assertEqual(len(tab.warnings), 1)

    def test_terminator_cut_by_line_break(self):
        """(iii) H4: '$&' + line break + '%#' (LF, and CRLF in a hand-typed file)."""
        p, f, cols = self.observed_ac0("term.ac0", record=80, straddle=("$&%#", 2))
        with open(p) as fh:
            self.assertIn("$&\n%#", fh.read(1000))
        self.assertTrue(is_post_file(p))
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=0)[0]
        self.check_ac0(tab, f, cols)
        self.assertTrue(tab.info["terminator_cut"])
        crlf = self.path("crlf.tr0")
        with open(crlf, "wb") as fh:
            fh.write(b"* typed\r\n 1 1\r\nTIME v(a\r\n$&\r\n%#\r\n0.1000000E+010.2000000E+01\r\n"
                     b"0.2000000E+010.3000000E+010.1000000E+31\r\n")
        self.assertTrue(is_post_file(crlf))
        tab = open_post(crlf, kind="tran", xname="time", n_sweep=0)[0]
        np.testing.assert_array_equal(tab.x(0), [1.0, 2.0])
        np.testing.assert_array_equal(tab.wave("v(a)").y, [2.0, 3.0])
        self.assertTrue(tab.info["terminator_cut"])
        self.assertEqual(tab.warnings, [])

    def test_header_breaks_between_names_are_not_joined_wrongly(self):
        """(iv) a line ending in a name followed by a line starting with a name: still two names (as before)."""
        t = np.arange(1, 6) * 1e-9
        rows = "".join(synth.format_value(v) for k in range(5) for v in (t[k], 2 * t[k], 3 * t[k]))
        data = "\n".join(rows[i:i + 78] for i in range(0, len(rows), 78)) + "0.1000000E+31\n"
        free = self.typed("free.tr0", "* free-form header\n       1       1       1\nTIME v(a\nv(b\n$&%#\n" + data)
        tab = open_post(free, kind="tran", xname="time", n_sweep=0)[0]
        self.assertEqual(tab.names, ["v(a", "v(b"])
        np.testing.assert_array_equal(tab.wave("v(b)").y, q(3 * t))
        self.assertEqual((tab.info["tokenisation"], tab.warnings), ("plain", []))
        # fixed-length lines (12 characters) with the same break: joining is tried first, does not fit, and the
        # plain split is used with a warning naming the pieces
        fixed = self.typed("fixed.tr0", "* fixed hdr \n  1  1  1   \nTIME     v(a\nv(b $&%#\n" + data)
        tab = open_post(fixed, kind="tran", xname="time", n_sweep=0)[0]
        self.assertEqual(tab.names, ["v(a", "v(b"])
        np.testing.assert_array_equal(tab.wave("v(b)").y, q(3 * t))
        self.assertEqual(tab.info["tokenisation"], "plain")
        self.assertTrue(tab.info["header_fixed_record"])
        self.assertEqual(len(tab.warnings), 1)
        self.assertIn("v(a | v(b read as separate tokens", tab.warnings[0])

    # ------------------------------------------------------------------ benchmark
    def test_lin_noise_columns(self):
        """.LIN noisecalc=1 outputs in a swept .ac0 (A3, A9): real scalars one column, gamma_opt and plain s11
        complex, typed forms one column; one frequency point per member and several."""
        vg = [0.3, 0.45, 0.6, 0.75, 0.9]
        names = ["nfmin", "nf", "rn", "gamma_opt", "g_as", "s21(db", "s11", "y(3,1)(m", "k_stability_factor",
                 "vswr(1", "zopt(r", "mu_stability_factor"]
        for npts in (1, 4):
            f = np.linspace(1e9, 4e9, npts) if npts > 1 else np.array([2.4e9])
            tables, want = [], []
            for k, v in enumerate(vg):
                cols = {"nfmin": 1.2 + (v - 0.6) ** 2 + 0 * f, "nf": 1.5 + (v - 0.6) ** 2 + 0.01 * k + 0 * f,
                        "rn": 10 + v + 0 * f, "gamma_opt": (0.4 + 0.1j * v) * np.exp(-1j * f / 1e10),
                        "g_as": 30 - v + 0 * f, "s21(db": 15 - v + 0 * f, "s11": (0.2 - 0.3j) * (1 + v) + 0 * f,
                        "y(3,1)(m": 1e-3 * (1 + v) + 0 * f, "k_stability_factor": 1.1 + v + 0 * f,
                        "vswr(1": 1.5 + 0 * f, "zopt(r": 30 + v + 0 * f, "mu_stability_factor": 1.01 + 0 * f}
                tables.append(((v,), f, cols))
                want.append(cols)
            p = self.path("lna%d.ac0" % npts)
            synth.write_post(p, "HERTZ", names, tables, sweep_names=["vg"])
            tab = open_post(p, n_sweep=1)[0]
            self.assertEqual(tab.n_members(), len(vg))
            self.assertEqual(tab.sweep_name, "vg")
            self.assertEqual([round(x, 6) for x in tab.sweep_values], vg)
            for k in range(len(vg)):
                self.assertEqual(tab.x(k).size, npts)
                for n in names:
                    w = tab.wave(n, k)
                    self.assertEqual(w.is_complex, n in ("gamma_opt", "s11"), n)
                    np.testing.assert_allclose(w.y, want[k][n], rtol=1e-6, err_msg=n)
            for n in ("nfmin", "nf", "g_as", "rn", "gamma_opt", "k_stability_factor"):
                self.assertEqual(tab.units.get(n, ""), "", n)                # power ratios: no unit (A9)
            if npts == 1:
                # one value row per table: without the deck several sweep counts fit, so the reader refuses;
                # the run directory supplies n_sweep from the deck's .AC ... SWEEP line
                with self.assertRaises(ResultError):
                    open_post(p)
                from hspicetool.results import collect
                deck = self.path("lna1.sp")
                synth.write_deck(deck, [".AC POI 1 2.4G SWEEP vg 0.3 0.9 0.15", ".LIN noisecalc=1"])
                h = [x for x in collect.hints_from_deck(deck) if x.kind == "ac"]
                self.assertEqual([(x.xname, x.n_sweep) for x in h], [("hertz", 1)])
        self.assertEqual(unit_of("nf", "hbnoise"), "dB")                    # HB/SN noise figures stay in dB
        self.assertEqual(unit_of("nf", "pn"), "dB")
        self.assertEqual(unit_of("nf", "ac"), "")

    # ------------------------------------------------------------------ O4: .LIN outputs as the server wrote them
    OBSERVED_NAMES = ("HERTZ nfmin(db nf(db rn(mag gamma_op(mag g_as(mag s21(db s11(db s22(db k_stabil(mag "
                      "rser").split()

    def observed_nf(self, name="nf_lin.ac0", phase=False, **kw):
        """The nf case's .ac0 in the observed form (postfile O4), values from the self-check's closed forms."""
        from hspicetool import selfcheck as SC
        members = []
        for r in SC.NF_RSER:
            fmin, zopt = SC.passive_fmin(r, SC.NF_RSHUNT, 300.15)
            members.append(dict((k, np.array([v])) for k, v in (
                ("nfmin", fmin), ("nf", float(SC.passive_noise_factor(50.0, r, SC.NF_RSHUNT, 300.15))),
                ("rn", 20.0 + r), ("gamma_opt", complex((zopt - 50.0) / (zopt + 50.0))),
                ("g_as", float(SC.passive_available_gain(50.0, r, SC.NF_RSHUNT))), ("s21", 0.5 + 0.1j),
                ("s11", -0.3 + 0.0j), ("s22", 0.2 - 0.1j), ("k_stability_factor", 2.0 + r / 50.0))))
        p = self.path(name)
        if kw:
            names, tables = None, []
            for r, m in zip(SC.NF_RSER, members):
                names, cols = synth.lin_noise_signals(m, "observed", phase)
                tables.append(((r,), np.array([1e6]), cols))
            synth.write_post(p, "HERTZ", names, tables, sweep_names=["rser"], **kw)
        else:
            synth.write_lin_noise_post(p, "rser", SC.NF_RSER, [1e6], members, phase=phase)
        return p, members

    def test_observed_lin_noise_ac0(self):
        """O4: the exact observed header (10 tables of 11 values, every signal one real column) opens with the deck
        hint (x hertz, 1 sweep value) and without it (then the header count fields decide, C3)."""
        p, members = self.observed_nf()
        with open(p) as fh:
            head = fh.read().split("$&%#")[0]
        self.assertTrue(head.startswith("000100090001000000002001HSPICETool"))
        self.assertEqual(set(len(ln) for ln in head.split("\n")[:-1]), {80})
        for kw in ({"kind": "ac", "xname": "hertz", "n_sweep": 1}, {}):
            tab = open_post(p, **kw)[0]
            self.assertEqual([tab.xname] + tab.names + [tab.sweep_name], self.OBSERVED_NAMES)
            self.assertEqual((tab.n_members(), tab.info["ncols"], tab.info["n_sweep"]), (10, 10, 1))
            self.assertEqual(tab.info["complex"], [])
            self.assertEqual(tab.info["n_tables"], 10)
            self.assertEqual(tab.info["header_counts"]["fields"], [1, 9, 1, 0, 0, 2001])
            self.assertTrue(tab.info["header_counts"]["matches_names"])
            for k, m in enumerate(members):
                self.assertEqual(tab.x(k).size, 1)
                np.testing.assert_allclose(tab.wave("nf(db", k).y, 10 * np.log10(m["nf"]), rtol=1e-6)
                np.testing.assert_allclose(tab.wave("gamma_op(mag", k).y, np.abs(m["gamma_opt"]), rtol=1e-6)
                np.testing.assert_allclose(tab.wave("k_stabil(mag", k).y, m["k_stability_factor"], rtol=1e-6)
                self.assertFalse(any(tab.wave(n, k).is_complex for n in tab.names))
            self.assertEqual([round(v, 6) for v in tab.sweep_values], [10.0 * k for k in range(1, 11)])
            self.assertEqual((tab.units["nf(db"], tab.units["nfmin(db"], tab.units["s21(db"], tab.units["rn(mag"]),
                             ("dB", "dB", "dB", ""))
        self.assertEqual(open_post(p, kind="ac", xname="hertz", n_sweep=1)[0].warnings, [])
        inf = open_post(p)[0].warnings
        self.assertEqual(len(inf), 1, inf)
        self.assertIn("the header count fields give 1 sweep value(s)", inf[0])

    def test_typed_column_rule_limits(self):
        """O4 rule only for known scalar/.LIN bases: v(mag (a node called mag) and a plain gamma_opt stay complex;
        an unknown type word gives one real column and a warning naming it; a phase gets deg."""
        f = np.array([1e6, 2e6, 3e6])
        cols = {"v(mag": (1 + 2j) * f / 1e6, "gamma_opt": (0.1 - 0.2j) * np.ones(3), "gamma_op(xyz": np.ones(3),
                "gamma_op(phase": 30.0 * np.ones(3), "k_stabil(m)": 2 * np.ones(3)}
        p = self.path("rules.ac0")
        synth.write_post(p, "HERTZ", list(cols), [((), f, cols)])
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=0)[0]
        self.assertEqual(tab.info["complex"], ["v(mag", "gamma_opt"])
        self.assertEqual(tab.info["ncols"], 1 + 2 + 2 + 1 + 1 + 1)
        np.testing.assert_allclose(tab.wave("v(mag)").y, cols["v(mag"], rtol=1e-6)
        np.testing.assert_allclose(tab.wave("gamma_op(xyz").y, 1.0)
        warn = [w for w in tab.warnings if "gamma_op(xyz" in w]
        self.assertEqual(len(warn), 1, tab.warnings)
        self.assertIn("type word 'xyz'", warn[0])
        self.assertEqual(tab.units["gamma_op(phase"], "deg")
        self.assertIsNone(tab.resolve("gamma_opt(m)"))                    # gamma_op(xyz is not a magnitude

    def test_typed_name_aliases(self):
        """N5: typed names found by their full canonical spellings; a plain request only with one typed form."""
        p, _ = self.observed_nf()
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=1)[0]
        for req, st in (("gamma_opt(mag)", "gamma_op(mag"), ("gamma_opt(m)", "gamma_op(mag"),
                        ("GAMMA_OPT(M", "gamma_op(mag"), ("k_stability_factor(mag)", "k_stabil(mag"),
                        ("k_stability_factor(m)", "k_stabil(mag"), ("nfmin(db)", "nfmin(db"), ("nfmin", "nfmin(db"),
                        ("k_stability_factor", "k_stabil(mag"), ("gamma_opt", "gamma_op(mag"), ("rn", "rn(mag")):
            self.assertEqual(tab.resolve(req), st, req)
        q, _ = self.observed_nf("nf_phase.ac0", phase=True)
        tab = open_post(q, kind="ac", xname="hertz", n_sweep=1)[0]
        self.assertEqual(tab.resolve("gamma_opt(p)"), "gamma_op(phase")
        self.assertEqual(tab.resolve("gamma_opt(m)"), "gamma_op(mag")
        self.assertIsNone(tab.resolve("gamma_opt"))                         # two typed forms: ambiguous
        self.assertEqual(tab.resolve("nfmin"), "nfmin(db")

    def test_header_counts_preference(self):
        """C1-C3: the count fields resolve an ambiguous file without a hint; counts that do not sum to the number of
        names are ignored (the file stays ambiguous); a disagreeing deck hint is kept with a warning."""
        p, _ = self.observed_nf()
        self.assertEqual(open_post(p)[0].info["n_sweep"], 1)
        bad, _ = self.observed_nf("bad_counts.ac0", record=80, codes=[10] + [1] * 10, counts=(1, 8, 1, 0, 0, 2001),
                                  title="HSPICETool synthetic")
        with self.assertRaises(ResultError) as cm:
            open_post(bad)
        self.assertIn("several layouts fit", str(cm.exception))
        self.assertFalse(open_post(bad, kind="ac", xname="hertz", n_sweep=1)[0].info["header_counts"]["matches_names"])
        none, _ = self.observed_nf("no_counts.ac0", record=80, codes=[10] + [1] * 10, title="HSPICETool synthetic")
        with self.assertRaises(ResultError):
            open_post(none)                                                  # as before: no counts, no preference
        self.assertIsNone(open_post(none, kind="ac", xname="hertz", n_sweep=1)[0].info["header_counts"])
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=2)[0]           # the hint fits too: it is kept
        self.assertEqual(tab.info["n_sweep"], 2)
        self.assertTrue(any("the deck gives 2 sweep value(s) per table, the header count fields of the file 1" in w
                            for w in tab.warnings), tab.warnings)

    def test_count_widths_fallback(self):
        """C4: an unknown real scalar in the second count group: the name rule (two columns) does not fit, the count
        rule (one real column) reads it, records the rule and warns; counts that do not sum to the names leave the
        behaviour unchanged (no layout fits, as without counts)."""
        f = np.arange(1, 12) * 1e3
        cols = {"v(out)": f * (1 + 0.5j) / 1e3, "myscal": f / 1e4}
        p = self.path("scal.ac0")
        synth.write_post(p, "HERTZ", list(cols), [((), f, cols)], counts=(2, 1, 0, 0, 0, 2001))
        for kw in ({}, {"kind": "ac", "xname": "hertz", "n_sweep": 0}):
            tab = open_post(p, **kw)[0]
            self.assertEqual(tab.info["width_rule"], "counts")
            self.assertEqual(dict(tab.info["widths"]), {"v(out)": (2, 2, 2), "myscal": (1, 2, 1)})
            self.assertEqual(tab.info["complex"], ["v(out)"])
            np.testing.assert_allclose(tab.wave("myscal").y, q(cols["myscal"]))
            np.testing.assert_allclose(tab.wave("v(out)").y, q(cols["v(out)"]))
            warn = [w for w in tab.warnings if "column widths from the header count fields" in w]
            self.assertEqual(len(warn), 1, tab.warnings)
            self.assertIn("myscal (names: complex, counts: real)", warn[0])
            self.assertNotIn("v(out) (names", warn[0])
        for counts in ((2, 2, 0, 0, 0, 2001), None):                      # counts do not sum to the 3 names / none
            synth.write_post(p, "HERTZ", list(cols), [((), f, cols)], counts=counts)
            with self.assertRaises(ResultError) as cm:
                open_post(p, kind="ac", xname="hertz", n_sweep=0)
            self.assertIn("no layout fits", str(cm.exception))
        # a time-domain file is not affected: one column per signal whatever the counts say
        t = self.path("t.tr0")
        synth.write_post(t, "TIME", ["v(a", "v(b"], [((), np.arange(5) * 1e-9, {"v(a": np.ones(5), "v(b": np.zeros(5)})],
                         counts=(3, 0, 0, 0, 0, 2001))
        tab = open_post(t)[0]
        self.assertEqual((tab.info["ncols"], tab.info["width_rule"]), (3, "names"))
        self.assertEqual(dict(tab.info["widths"]), {"v(a": (1, 1, None), "v(b": (1, 1, None)})

    def test_count_widths_both_fit_disagree(self):
        """C4: when the name rule and the count rule both fit and disagree, the name rule is kept with a warning."""
        v = np.arange(1, 21, dtype=float)                 # rows of 4 (x, re, im, real) or of 5: x increases in both
        cols = {"aa": v[1::4] + 1j * v[2::4], "bb": v[3::4]}
        p = self.path("both.ac0")
        synth.write_post(p, "HERTZ", list(cols), [((), v[0::4], cols)], counts=(2, 1, 0, 0, 0, 2001))
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=0)[0]
        self.assertEqual(tab.info["width_rule"], "names")
        self.assertEqual(tab.info["ncols"], 5)
        self.assertEqual(dict(tab.info["widths"]), {"aa": (2, 2, 2), "bb": (2, 2, 1)})
        warn = [w for w in tab.warnings if "both give a layout that fits" in w]
        self.assertEqual(len(warn), 1, tab.warnings)
        self.assertIn("bb (names: complex, counts: real); the name rule is used", warn[0])

    def test_count_widths_observed_shapes(self):
        """O6: the two observed .ac0 shapes (rc.ac0 0002 0004 0000, nf_lin.ac0 0001 0010 0001) give the same widths
        under both rules, no width warning, and the same values as the same files without count fields."""
        f = 1e3 * 10.0 ** (np.arange(0, 21) / 10.0)
        h = 1 / (1 + 1j * f / 1.59e5)
        names = ["v(out", "vdb(out", "vp(out", "onoise(mag", "inoise(mag"]
        cols = {"v(out": h, "vdb(out": 20 * np.log10(np.abs(h)), "vp(out": np.degrees(np.angle(h)),
                "onoise(mag": 4e-9 * np.abs(h), "inoise(mag": 4e-9 * np.ones(f.size)}
        a, b = self.path("rc_counts.ac0"), self.path("rc_plain.ac0")
        synth.write_post(a, "HERTZ", names, [((), f, cols)], record=80, straddle=("inoise(mag", 8),
                         counts=(2, 4, 0, 0, 0, 2001))
        synth.write_post(b, "HERTZ", names, [((), f, cols)], record=80, straddle=("inoise(mag", 8))
        ta, tb = open_post(a, kind="ac", xname="hertz", n_sweep=0)[0], open_post(b, kind="ac", xname="hertz",
                                                                                 n_sweep=0)[0]
        self.assertEqual(ta.info["width_rule"], "names")
        self.assertEqual([w for _, w in ta.info["widths"].items()], [(2, 2, 2)] + [(1, 1, 1)] * 4)
        self.assertEqual(ta.info["header_counts"]["fields"], [2, 4, 0, 0, 0, 2001])
        self.assertFalse([w for w in ta.warnings if "count fields" in w], ta.warnings)
        for n in ta.names:
            np.testing.assert_array_equal(ta.wave(n).y, tb.wave(n).y)
        p, members = self.observed_nf()                       # write_lin_noise_post: counts 1 9 1 (O4/O6 form)
        with open(p) as fh:
            self.assertTrue(fh.read().startswith("000100090001"))
        tab = open_post(p, kind="ac", xname="hertz", n_sweep=1)[0]
        self.assertEqual(tab.info["width_rule"], "names")
        self.assertTrue(all(w == (1, 1, 1) for w in tab.info["widths"].values()), tab.info["widths"])

    def test_observed_pn0(self):
        """O7: the observed .pn0 layout (synth default): 41 points, nlp_l(f) one real column in dBc/Hz found by a
        phnoise request, values exact to the printed digits (x %.7e, y %.6e), carrier_mag kept, no width warning."""
        x = 1e3 * 10.0 ** (np.arange(41) / 20.0)
        y = -132.7974 - 20 * np.log10(x / 1e3)
        p = self.path("osc_pn.pn0")
        self.assertEqual(synth.write_phasenoise_post(p, x, y), "nlp_l(f)")
        with open(p) as fh:
            lines = fh.read().split("\n")
        self.assertEqual([len(ln) for ln in lines[:3]], [80, 80, 80])
        self.assertIn(" 0carrier_mag:1.000020e+00", lines[2])
        self.assertTrue(lines[4].startswith("1.0000000e+03-1.327974e+02"), lines[4])
        self.assertEqual(lines[-2], "1.0000000e+30")
        for kw in ({}, {"kind": "pn"}):
            tab = open_post(p, **kw)[0]
            self.assertEqual((tab.xname, tab.names, tab.n_members()), ("HERTZ", ["nlp_l(f)"], 1))
            self.assertEqual(tab.resolve("phnoise"), "nlp_l(f)")
            self.assertEqual(tab.units["nlp_l(f)"], "dBc/Hz")
            self.assertEqual(tab.info["complex"], [])
            self.assertEqual((tab.info["width_rule"], dict(tab.info["widths"])), ("names", {"nlp_l(f)": (1, 1, 1)}))
            self.assertEqual(tab.info["carrier_mag"], 1.00002)
            self.assertEqual(tab.info["header_counts"]["fields"], [1, 1, 0, 0, 0, 2001])
            self.assertFalse([w for w in tab.warnings if "count fields" in w], tab.warnings)
            w = tab.wave("phnoise")
            self.assertEqual(w.x.size, 41)
            np.testing.assert_array_equal(w.x, [float("%.7e" % v) for v in x])
            np.testing.assert_array_equal(w.y, [float("%.6e" % v) for v in y])

    def test_pn0_glued_member_count_in_both_tokenisations(self):
        """O7: the member count glued to `carrier_mag:...` (one token `0carrier_mag:1.000020e+00`) does not move
        the name list, also when a fixed-length line break cuts that token (joined and plain tokenisation)."""
        x = 1e3 * 10.0 ** (np.arange(41) / 20.0)
        y = -130.0 - 20 * np.log10(x / 1e3)
        p = self.path("cut.pn0")
        synth.write_phasenoise_post(p, x, y)
        with open(p) as fh:
            text = fh.read()
        head, data = text.split("$&%#", 1)
        hl = head.split("\n")
        glued = "0carrier_mag:1.000020e+00"
        words = " ".join(" ".join(hl[:3]).split()).replace(" " + glued, "")     # counts+title, date, copyright
        self.assertLess(len(words), 145)
        for cut in (1, 7, 14):                       # after '0', inside 'carrier_mag', after the colon
            stream = words + " " * (160 - cut - len(words)) + glued       # line 2 ends with glued[:cut]
            stream += " " * (240 - len(stream))
            new = "\n".join(stream[i:i + 80] for i in range(0, 240, 80)) + "\n" + hl[3] + "$&%#" + data
            r = self.path("cut%d.pn0" % cut)
            with open(r, "w", newline="\n") as fh:
                fh.write(new)
            self.assertEqual(new.split("\n")[1][-cut:], glued[:cut])
            from hspicetool.results import postfile as PF
            tks, fixed, _ = PF._tokenisations(new.split("$&%#")[0])
            # cut after the '0': an integer piece before a line that starts with a letter is not glued (H2), so
            # both ways give the same tokens and only one is kept
            self.assertEqual(([tk.label for tk in tks], fixed), (["plain"] if cut == 1 else ["joined", "plain"], True))
            for tk in tks:                                        # both tokenisations give the same name list
                self.assertEqual(tk.tokens[tk.first_name:], ["HERTZ", "nlp_l(f)"], (cut, tk.label))
            tab = open_post(r)[0]
            self.assertEqual((tab.xname, tab.names), ("HERTZ", ["nlp_l(f)"]), cut)
            self.assertEqual(tab.info["carrier_mag"], 1.00002, cut)
            np.testing.assert_array_equal(tab.wave("phnoise").y, [float("%.6e" % v) for v in y])
        r = self.path("no_carrier.pn0")
        synth.write_phasenoise_post(r, x, y, carrier_mag=None)
        self.assertIsNone(open_post(r)[0].info["carrier_mag"])

    def test_observed_hb0_shape(self):
        """O7: the .hb0 of .HBOSC (counts 0004 0000 0000, v(out) complex, n0 f0 real) reads the same under the name
        rule, and the count rule gives n0 and f0 one real column (C4)."""
        p = self.path("osc_pn.hb0")
        ph = np.array([0, 1.0, 0, 0.00625j, 0, 6.5e-5, 0, 7e-7])
        f = synth.write_hbosc_post(p, 1.5913e6, ph)
        tab = open_post(p)[0]
        self.assertEqual(tab.names, ["v(out)", "n0", "f0"])
        self.assertEqual(tab.info["header_counts"]["fields"], [4, 0, 0, 0, 0, 2001])
        self.assertEqual(tab.info["width_rule"], "names")
        self.assertEqual(dict(tab.info["widths"]), {"v(out)": (2, 2, 2), "n0": (1, 1, 1), "f0": (1, 1, 1)})
        self.assertFalse([w for w in tab.warnings if "count fields" in w], tab.warnings)
        np.testing.assert_allclose(tab.wave("v(out)").y, q(ph))
        np.testing.assert_array_equal(tab.wave("n0").y, np.arange(8.0))
        np.testing.assert_allclose(tab.wave("f0").y, 1.5913e6)
        np.testing.assert_allclose(tab.x(0), q(f))

    @staticmethod
    def snf_phasors(n):
        k = np.arange(n, dtype=float)
        return 0.5 / (1 + k * k) * (np.cos(k) - 1j * np.sin(k))

    def test_observed_snf0_layout(self):
        """O8: the .snf0 of .SNOSC with an SNFD voltage and an SNFD frequency probe (five count fields 0005 0000 0000
        0000 9601, par(hertz) a complex pair, 11-character numbers) reads for 88, 12, 13 and 1 rows: x = k*f0, the
        count rule gives the widths, values as written. 616 values do not divide by the name rule's 6 columns; 84
        do, but then x is not monotonic; with 1 row the name rule fits only with 3 sweep values."""
        f0 = 1e9
        for n in (88, 12, 13, 1):
            p = self.path("osc%d.snf0" % n)
            ph = self.snf_phasors(n)
            f = synth.write_snosc_post(p, f0, ph)
            with open(p) as fh:
                text = fh.read()
            self.assertTrue(text.startswith("00050000000000009601"))
            self.assertEqual(text.split("$&%#", 1)[1].split("\n")[1][:22], "0.00000e+000.00000e+00")
            for kw in ({}, {"kind": "snf"}):
                tab = open_post(p, **kw)[0]
                self.assertEqual((tab.analysis, tab.xname, tab.n_members()), ("snf", "HERTZ", 1), n)
                self.assertEqual(tab.names, ["par(hertz)", "v(out)", "n0", "f0"])
                self.assertEqual(tab.info["width_rule"], "counts", (n, tab.warnings))
                self.assertEqual(dict(tab.info["widths"]), {"par(hertz)": (2, 1, 2), "v(out)": (2, 2, 2),
                                                            "n0": (1, 1, 1), "f0": (1, 1, 1)})
                self.assertEqual((tab.info["ncols"], tab.info["n_sweep"]), (7, 0))
                self.assertEqual(tab.info["complex"], ["par(hertz)", "v(out)"])
                self.assertEqual(tab.info["header_counts"]["fields"], [5, 0, 0, 0, 9601])
                self.assertEqual(tab.info["header_counts"]["post_version"], 9601)
                self.assertTrue(tab.info["header_counts"]["matches_names"])
                self.assertEqual(dict(tab.info["index_values"]), {"n0": [0.0], "f0": [f0]})
                self.assertEqual(dict(tab.info["index_max"]), {"n0": [float(n - 1)], "f0": [f0]})
                self.assertEqual(tab.units, {"par(hertz)": "", "v(out)": "V", "n0": "", "f0": "Hz"})
                warn = [w for w in tab.warnings if "column widths from the header count fields" in w]
                self.assertEqual(len(warn), 1, tab.warnings)
                self.assertIn("par(hertz) (names: real, counts: complex)", warn[0])
                x = tab.x(0)
                self.assertEqual(x.size, n)
                np.testing.assert_array_equal(x, f)
                np.testing.assert_array_equal(x, np.arange(n) * f0)
                vo = tab.wave("v(out)").y
                self.assertTrue(np.iscomplexobj(vo))
                np.testing.assert_array_equal(vo.real, [float(synth.field11(v)) for v in ph.real])
                np.testing.assert_array_equal(vo.imag, [float(synth.field11(v)) for v in ph.imag])
                par = tab.wave("par(hertz)").y
                self.assertTrue(np.iscomplexobj(par))
                np.testing.assert_array_equal(par, np.zeros(n))
                np.testing.assert_array_equal(tab.wave("n0").y, np.arange(n, dtype=float))
                np.testing.assert_array_equal(tab.wave("f0").y, np.full(n, f0))

    def test_observed_snf0_without_frequency_probe(self):
        """O8: the same .snf0 without the frequency-probe column (counts 0004, HERTZ v(out) n0 f0) reads as before:
        the name rule, which agrees with the count rule; no count-field warning."""
        ph = self.snf_phasors(88)
        p = self.path("osc_v.snf0")
        f = synth.write_snosc_post(p, 1e9, ph, form="voltage")
        tab = open_post(p)[0]
        self.assertEqual((tab.analysis, tab.names), ("snf", ["v(out)", "n0", "f0"]))
        self.assertEqual(tab.info["width_rule"], "names")
        self.assertEqual(dict(tab.info["widths"]), {"v(out)": (2, 2, 2), "n0": (1, 1, 1), "f0": (1, 1, 1)})
        self.assertEqual(tab.info["header_counts"]["fields"], [4, 0, 0, 0, 9601])
        self.assertFalse([w for w in tab.warnings if "count fields" in w], tab.warnings)
        self.assertEqual([w for w in tab.warnings if "layout inferred" in w],
                         ["layout inferred: independent variable 'HERTZ', 0 sweep value(s) per table"])
        np.testing.assert_array_equal(tab.x(0), f)
        np.testing.assert_array_equal(tab.wave("v(out)").y.real, [float(synth.field11(v)) for v in ph.real])
        np.testing.assert_array_equal(tab.wave("f0").y, np.full(88, 1e9))
        # the identical layout as an .hb0 (O7) gets the same treatment, warning included
        h = self.path("osc_v.hb0")
        shutil.copy(p, h)
        th = open_post(h)[0]
        self.assertEqual((th.analysis, th.names, th.warnings), ("hb", tab.names, tab.warnings))

    def test_header_counts_post_version_9601(self):
        """C1 (O8): five count fields when the fifth is 9601 or 9007 give the same C2-C4 behaviour as six fields; 20
        digits with another fifth field are not count fields."""
        f = np.arange(1, 12) * 1e3
        cols = {"v(out)": f * (1 + 0.5j) / 1e3, "myscal": f / 1e4}
        for counts in ((2, 1, 0, 0, 9601), (2, 1, 0, 0, 9007)):
            p = self.path("scal5.ac0")
            synth.write_post(p, "HERTZ", list(cols), [((), f, cols)], counts=counts)
            tab = open_post(p)[0]
            self.assertEqual(tab.info["header_counts"]["fields"], list(counts))
            self.assertEqual(tab.info["header_counts"]["post_version"], counts[-1])
            self.assertEqual(tab.info["width_rule"], "counts")
            np.testing.assert_allclose(tab.wave("myscal").y, q(cols["myscal"]))
        p = self.path("other.ac0")
        synth.write_post(p, "HERTZ", list(cols), [((), f, cols)], counts=(2, 1, 0, 0, 1234), title=" synthetic")
        with self.assertRaises(ResultError):                  # no counts read: the name rule alone, nothing fits
            open_post(p, kind="ac", xname="hertz", n_sweep=0)
        with self.assertRaises(ValueError):
            synth.write_post(p, "HERTZ", list(cols), [((), f, cols)], counts=(2, 1, 0, 0))

    def test_index_column_units(self):
        """unit_of: f<k> Hz in frequency-domain kinds (and without a kind), n<k> none, par(...) none."""
        self.assertEqual([unit_of("f0", k) for k in ("snf", "hb", "env", None, "tran", "dc")],
                         ["Hz", "Hz", "Hz", "Hz", "", ""])
        self.assertEqual([unit_of(n, "snf") for n in ("n0", "N1", "f1", "par(hertz)", "par(hertz")],
                         ["", "", "Hz", "", ""])
        self.assertEqual(kind_from_suffix("snf0"), "snf")
        self.assertEqual(suffix_label(".snf0"), "Shooting Newton, spectrum (SNFD)")

    def test_benchmark_40mb(self):
        """~40 MB ASCII .tr0: prints MB/s and peak memory; fails only above 5 s or 400 MB peak RSS."""
        nsig, nb, per_line = 8, 3000, 6
        rng = np.random.RandomState(0)
        block = rng.standard_normal((nb, nsig)) * 10.0 ** rng.randint(-15, 3, (nb, nsig))
        fields = [synth.format_value(v) for v in block.ravel()]
        p = self.path("bench.tr0")
        rows = 0
        with open(p, "w", newline="\n") as fh:
            hdr = "* bench\n       1\nTIME " + " ".join("v(n%d" % i for i in range(nsig)) + "\n$&%#\n"
            fh.write(hdr)
            size = len(hdr)
            while size < 40e6:
                vals = []
                for r in range(nb):
                    vals.append(synth.format_value((rows + r) * 1e-12 + 1e-12))
                    vals.extend(fields[r * nsig:(r + 1) * nsig])
                rows += nb
                txt = "\n".join("".join(vals[i:i + per_line]) for i in range(0, len(vals), per_line)) + "\n"
                fh.write(txt)
                size += len(txt)
            fh.write("0.1000000E+31\n")
        mb = os.path.getsize(p) / 1e6
        t0 = time.time()
        tab = open_post(p)[0]
        t1 = time.time()
        y = tab.wave("v(n3)").y
        t2 = time.time()
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
        del tab
        tracemalloc.start()                                   # second read only for the allocation peak
        open_post(p)[0].wave("v(n3)")
        _, peak_py = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print("\n  benchmark: %.1f MB, %d rows: open %.2f s, load %.2f s -> %.1f MB/s; peak traced %.0f MB, "
              "peak RSS %.0f MB (whole test process)" % (mb, rows, t1 - t0, t2 - t1, mb / (t2 - t0), peak_py / 1e6, rss))
        self.assertEqual(y.size, rows)
        np.testing.assert_array_equal(y[:nb], q(block[:, 3]))
        np.testing.assert_array_equal(y[-nb:], q(block[:, 3]))
        self.assertLess(t2 - t0, 5.0)
        self.assertLess(rss, 400.0)


if __name__ == "__main__":
    unittest.main()
