"""Tests of hspicetool.results.touchstone on synthetic files written by the tests."""
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool.results.dataset import WaveError  # noqa: E402
from hspicetool.results.touchstone import read_touchstone, write_touchstone, sparam_names  # noqa: E402

Z0 = 50.0


def random_s(nf, n, seed):
    rng = np.random.RandomState(seed)
    return (rng.uniform(-1, 1, (nf, n, n)) + 1j * rng.uniform(-1, 1, (nf, n, n))) * 0.7


def stack(ds, n):
    tab = ds.table("sparam")
    names = sparam_names(n)
    s = np.zeros((tab.x(0).size, n, n), dtype=complex)
    for i in range(n):
        for j in range(n):
            s[:, i, j] = tab.wave(names[i * n + j]).y
    return tab.x(0), s


class TouchstoneTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ts_test_")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def path(self, name):
        return os.path.join(self.dir, name)

    def write_text(self, name, text):
        p = self.path(name)
        with open(p, "w") as fh:
            fh.write(text)
        return p

    def test_round_trip_formats_and_ports(self):
        f = np.linspace(1e8, 5e9, 17)
        for n in (1, 2, 3, 4, 5):
            s = random_s(f.size, n, n)
            for fmt in ("RI", "MA", "DB"):
                for fu in ("Hz", "MHz", "GHz"):
                    p = self.path("t%d_%s_%s.s%dp" % (n, fmt, fu, n))
                    write_touchstone(p, f, s, z0=Z0, fmt=fmt, freq_unit=fu)
                    ds = read_touchstone(p)
                    ff, ss = stack(ds, n)
                    np.testing.assert_allclose(ff, f, rtol=1e-14)
                    np.testing.assert_allclose(ss, s, rtol=1e-12, atol=1e-14, err_msg="%d-port %s %s" % (n, fmt, fu))
                    self.assertEqual(ds.scalars["z0"], Z0)
                    tab = ds.table("sparam")
                    self.assertEqual(tab.xname, "hertz")
                    self.assertEqual(tab.xunit, "Hz")
                    self.assertTrue(tab.wave(sparam_names(n)[0]).is_complex)

    def test_two_port_order(self):
        p = self.write_text("order.s2p", "# GHz S RI R 50\n1 0.11 0 0.21 0 0.12 0 0.22 0\n")
        tab = read_touchstone(p).table("sparam")
        for nm, v in (("s11", 0.11), ("s21", 0.21), ("s12", 0.12), ("s22", 0.22)):
            self.assertAlmostEqual(tab.wave(nm).y[0].real, v)
        np.testing.assert_allclose(tab.x(0), [1e9])

    def test_three_port_row_major_and_wrapping(self):
        # 3-port: rows on separate lines, then the same data wrapped arbitrarily
        vals = [[(i * 10 + j) / 100.0 for j in range(1, 4)] for i in range(1, 4)]
        rows = ["%s" % " ".join("%g 0" % v for v in r) for r in vals]
        txt = "! comment\n# MHz S RI\n100 " + rows[0] + "\n" + rows[1] + "  ! row 2\n" + rows[2] + "\n"
        p = self.write_text("a.s3p", txt)
        tab = read_touchstone(p).table("sparam")
        self.assertAlmostEqual(tab.wave("s23").y[0].real, 0.23)
        self.assertAlmostEqual(tab.wave("s32").y[0].real, 0.32)
        flat = "100 " + " ".join(rows)
        toks = flat.split()
        wrapped = "# MHz S RI\n" + "\n".join(" ".join(toks[k:k + 5]) for k in range(0, len(toks), 5)) + "\n"
        tab2 = read_touchstone(self.write_text("b.s3p", wrapped)).table("sparam")
        for nm in sparam_names(3):
            self.assertEqual(tab.wave(nm).y[0], tab2.wave(nm).y[0])

    def test_ten_port_names(self):
        f = np.array([1e9, 2e9])
        s = random_s(2, 10, 3)
        p = self.path("ten.s10p")
        write_touchstone(p, f, s)
        ds = read_touchstone(p)
        tab = ds.table("sparam")
        self.assertIn("s1_10", tab.names)
        self.assertIn("s10_1", tab.names)
        self.assertEqual(len(tab.names), 100)
        np.testing.assert_allclose(tab.wave("s3_7").y, s[:, 2, 6], rtol=1e-13)

    def test_infer_ports_without_extension(self):
        f = np.linspace(1e9, 2e9, 4)
        for n in (1, 2, 3, 4, 6):
            s = random_s(f.size, n, 10 + n)
            p = self.path("noext_%d.dat" % n)
            write_touchstone(p, f, s)
            ff, ss = stack(read_touchstone(p), n)
            np.testing.assert_allclose(ss, s, rtol=1e-13, err_msg="inferred %d-port" % n)

    def test_series_element_y_file(self):
        # series impedance Z between port 1 and port 2: Y = (1/Z)[[1,-1],[-1,1]], v1 files store y = Y·R
        f = np.array([1e6, 1e8, 1e9])
        R = 75.0
        Z = 30.0 + 1j * 2 * np.pi * f * 5e-9                    # R + jωL
        y = R / Z
        lines = ["# Hz Y RI R %g" % R]
        for k in range(f.size):
            m = [y[k], -y[k], -y[k], y[k]]                       # y11 y21 y12 y22
            lines.append("%.17g " % f[k] + " ".join("%.17g %.17g" % (c.real, c.imag) for c in m))
        ds = read_touchstone(self.write_text("series.s2p", "\n".join(lines) + "\n"))
        tab = ds.table("sparam")
        s11 = Z / (Z + 2 * R)
        s21 = 2 * R / (Z + 2 * R)
        np.testing.assert_allclose(tab.wave("s11").y, s11, rtol=1e-12)
        np.testing.assert_allclose(tab.wave("s21").y, s21, rtol=1e-12)
        np.testing.assert_allclose(tab.wave("s12").y, s21, rtol=1e-12)
        np.testing.assert_allclose(tab.wave("s22").y, s11, rtol=1e-12)

    def test_shunt_element_z_file(self):
        # shunt admittance Y to ground: Z = (1/Y)[[1,1],[1,1]], v1 files store z = Z/R
        f = np.array([1e6, 1e9])
        R = 50.0
        Y = 1 / 100.0 + 1j * 2 * np.pi * f * 1e-12               # G + jωC
        z = 1.0 / (Y * R)
        lines = ["# Hz Z MA R 50"]
        for k in range(f.size):
            lines.append("%.17g " % f[k] + " ".join("%.17g %.17g" % (abs(z[k]), np.degrees(np.angle(z[k])))
                                                    for _ in range(4)))
        tab = read_touchstone(self.write_text("shunt.s2p", "\n".join(lines) + "\n")).table("sparam")
        yn = Y * R
        np.testing.assert_allclose(tab.wave("s11").y, -yn / (2 + yn), rtol=1e-12)
        np.testing.assert_allclose(tab.wave("s21").y, 2 / (2 + yn), rtol=1e-12)

    def test_one_port_z(self):
        # 1-port Z file: S = (z - 1)/(z + 1)
        tab = read_touchstone(self.write_text("z.s1p", "# kHz Z RI R 50\n1 2 0\n2 1 1\n")).table("sparam")
        np.testing.assert_allclose(tab.wave("s11").y, [(2 - 1) / 3.0, (1j) / (2 + 1j)], rtol=1e-14)
        np.testing.assert_allclose(tab.x(0), [1e3, 2e3])

    def test_noise_block(self):
        f = np.array([1e9, 2e9, 3e9])
        s = random_s(3, 2, 5)
        nf = np.array([0.5e9, 1e9, 3e9])
        nfmin = np.array([0.4, 0.6, 1.1])
        gopt = np.array([0.5 * np.exp(1j * 0.3), 0.4 * np.exp(1j * 1.0), 0.3 * np.exp(-1j * 2.0)])
        rn = np.array([10.0, 12.0, 15.0])
        p = self.path("noisy.s2p")
        write_touchstone(p, f, s, z0=Z0, fmt="MA", noise=(nf, nfmin, gopt, rn), freq_unit="GHz")
        ds = read_touchstone(p)
        self.assertEqual([t.analysis for t in ds.tables], ["sparam", "noiseparam"])
        nt = ds.table("noiseparam")
        np.testing.assert_allclose(nt.x(0), nf)
        np.testing.assert_allclose(nt.wave("nfmin").y, nfmin)
        np.testing.assert_allclose(nt.wave("gammaopt").y, gopt, rtol=1e-12)
        np.testing.assert_allclose(nt.wave("rn").y, rn, rtol=1e-12)
        self.assertEqual(nt.units["nfmin"], "dB")
        ff, ss = stack(ds, 2)
        np.testing.assert_allclose(ss, s, rtol=1e-12)

    def test_noise_block_without_extension(self):
        f = np.array([1e9, 2e9])
        s = random_s(2, 2, 8)
        p = self.path("noisy_dat.txt")
        write_touchstone(p, f, s, noise=([1e9, 2e9], [0.5, 0.7], [0.3 + 0.1j, 0.2j], [20.0, 25.0]))
        ds = read_touchstone(p)
        self.assertEqual(len(ds.tables), 2)
        np.testing.assert_allclose(ds.table("noiseparam").wave("rn").y, [20.0, 25.0], rtol=1e-12)
        ff, ss = stack(ds, 2)
        np.testing.assert_allclose(ss, s, rtol=1e-13)

    def test_defaults_ghz_ma(self):
        # no option line: GHz, S, MA, R 50
        tab = read_touchstone(self.write_text("d.s1p", "1.5 0.5 90\n")).table("sparam")
        np.testing.assert_allclose(tab.x(0), [1.5e9])
        np.testing.assert_allclose(tab.wave("s11").y, [0.5j], atol=1e-15)

    def test_errors(self):
        p = self.write_text("h.s2p", "! hdr\n# GHz H RI R 50\n1 0 0 0 0 0 0 0 0\n")
        with self.assertRaises(WaveError) as cm:
            read_touchstone(p)
        self.assertIn("h.s2p:2", str(cm.exception))
        self.assertIn("H parameters", str(cm.exception))
        p = self.write_text("bad.s1p", "# GHz S RI\n1 0.5 0\n2 0.5 x\n")
        with self.assertRaises(WaveError) as cm:
            read_touchstone(p)
        self.assertIn("bad.s1p:3", str(cm.exception))
        p = self.write_text("short.s2p", "# GHz S RI\n1 0 0 0 0 0 0 0 0\n2 0 0 0\n")
        with self.assertRaises(WaveError) as cm:
            read_touchstone(p)
        self.assertIn("short.s2p:3", str(cm.exception))
        p = self.write_text("order.s1p", "# GHz S RI\n2 0 0\n1 0 0\n")
        with self.assertRaises(WaveError) as cm:
            read_touchstone(p)
        self.assertIn("order.s1p:3", str(cm.exception))
        p = self.write_text("opt.s1p", "# GHz S XY\n1 0 0\n")
        with self.assertRaises(WaveError) as cm:
            read_touchstone(p)
        self.assertIn("opt.s1p:1", str(cm.exception))
        p = self.write_text("v2.s1p", "[Version] 2.0\n# GHz S RI\n1 0 0\n")
        with self.assertRaises(WaveError) as cm:
            read_touchstone(p)
        self.assertIn("Touchstone 2", str(cm.exception))
        with self.assertRaises(WaveError):
            read_touchstone(self.path("missing.s2p"))
        with self.assertRaises(WaveError):
            read_touchstone(self.write_text("empty.s2p", "! nothing\n"))

    def test_writer_keeps_file_on_error(self):
        p = self.write_text("keep.s1p", "original")
        with self.assertRaises(WaveError):
            write_touchstone(p, [1.0, 2.0], [0.1, 0.2], fmt="XX")
        with open(p) as fh:
            self.assertEqual(fh.read(), "original")
        self.assertEqual(sorted(os.listdir(self.dir)), ["keep.s1p"])


if __name__ == "__main__":
    unittest.main()
