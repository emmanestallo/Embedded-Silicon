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
