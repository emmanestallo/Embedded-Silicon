"""Tests of hspicetool.results.dataset (Waveform, ResultTable, Dataset)."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool.results.dataset import WaveError, Waveform, ResultTable, Dataset  # noqa: E402


class WaveformTest(unittest.TestCase):
    def test_basic(self):
        w = Waveform([0, 1, 2], [1, 2, 3], name="v(out)", unit="V", xname="time", xunit="s")
        self.assertEqual(len(w), 3)
        self.assertEqual(w.x.dtype, np.float64)
        self.assertEqual(w.y.dtype, np.float64)
        self.assertFalse(w.is_complex)
        self.assertFalse(w.xy)
        c = Waveform([1, 2], [1 + 1j, 2], name="s21")
        self.assertTrue(c.is_complex)
        self.assertEqual(c.y.dtype, np.complex128)

    def test_copy(self):
        w = Waveform([0, 1], [5, 6], name="a", unit="V")
        c = w.copy(name="b")
        self.assertEqual(c.name, "b")
        self.assertEqual(c.unit, "V")
        self.assertIs(c.x, w.x)                       # shallow
        with self.assertRaises(TypeError):
            w.copy(colour="red")

    def test_shape_error(self):
        with self.assertRaises(WaveError) as cm:
            Waveform([0, 1, 2], [1, 2], name="v(x)")
        self.assertIn("v(x)", str(cm.exception))


class ResultTableTest(unittest.TestCase):
    def make(self):
        t = np.linspace(0, 1, 11)
        return ResultTable.from_arrays("tran", "TIME", "s", t, {"v(out)": t * 2, "I(VDD)": -t},
                                       units={"v(out)": "V", "I(VDD)": "A"})

    def test_lookup(self):
        tab = self.make()
        self.assertEqual(tab.names, ["v(out)", "I(VDD)"])
        self.assertEqual(tab.n_members(), 1)
        self.assertEqual(tab.resolve("V(OUT)"), "v(out)")
        self.assertEqual(tab.resolve(" v( out ) "), "v(out)")
        self.assertEqual(tab.resolve("i(vdd)"), "I(VDD)")
        self.assertEqual(tab.resolve("time"), "TIME")
        self.assertIsNone(tab.resolve("v(in)"))
        self.assertTrue(tab.has("V(out)"))
        self.assertFalse(tab.has("v(a,b)"))
        w = tab.wave("V(Out)")
        self.assertEqual(w.name, "v(out)")
        self.assertEqual(w.unit, "V")
        self.assertEqual(w.xname, "TIME")
        self.assertEqual(w.xunit, "s")
        np.testing.assert_allclose(w.y, np.linspace(0, 2, 11))
        tw = tab.wave("time")
        np.testing.assert_allclose(tw.y, tw.x)
        with self.assertRaises(WaveError):
            tab.wave("v(nope)")
        with self.assertRaises(WaveError):
            tab.wave("v(out)", member=1)
        fam = tab.family("v(out)")
        self.assertEqual(len(fam), 1)
        self.assertEqual(fam[0].name, "v(out)")

    def test_sweep_and_lazy(self):
        loads = []

        def loader(k):
            def f():
                loads.append(k)
                x = np.linspace(0, 1, 5 + k)               # blocks of different lengths
                return x, {"V(OUT)": x * (k + 1), "v(in)": x}
            return f

        tab = ResultTable("dc", "v1", "V", ["v(out)", "v(in)"], units={"v(out)": "V"}, sweep_name="temp",
                          sweep_values=[-40, 25, 125], blocks=[loader(k) for k in range(3)])
        self.assertEqual(loads, [])
        self.assertEqual(tab.n_members(), 3)
        w = tab.wave("v(out)", 2)
        self.assertEqual(loads, [2])
        self.assertEqual(len(w), 7)
        tab.wave("v(in)", 2)
        self.assertEqual(loads, [2])                      # cached
        fam = tab.family("V(out)")
        self.assertEqual([len(f) for f in fam], [5, 6, 7])
        self.assertEqual([f.name for f in fam], ["v(out) @ temp=-40", "v(out) @ temp=25", "v(out) @ temp=125"])
        self.assertEqual(sorted(loads), [0, 1, 2])

    def test_bad_blocks(self):
        tab = ResultTable("tran", "time", "s", ["a"], blocks=[(np.arange(3), {"a": np.arange(4)})])
        with self.assertRaises(WaveError) as cm:
            tab.wave("a")
        self.assertIn("'a'", str(cm.exception))
        tab = ResultTable("tran", "time", "s", ["a"], blocks=[(np.arange(3), {"b": np.arange(3)})])
        with self.assertRaises(WaveError):
            tab.wave("a")
        with self.assertRaises(WaveError):
            ResultTable("dc", "v", "V", ["a"], sweep_name="t", sweep_values=[1, 2], blocks=[(np.arange(2), {"a": [0, 1]})])

    def test_from_arrays_blocks(self):
        b = [(np.arange(3), {"x1": np.ones(3)}), (np.arange(4), {"x1": np.zeros(4)})]
        tab = ResultTable.from_arrays("dc", "v", "V", None, None, sweep_name="p", sweep_values=[1.5, 2.5], blocks=b)
        self.assertEqual(tab.names, ["x1"])
        self.assertEqual(tab.family("x1")[1].name, "x1 @ p=2.5")


class PhaseNoiseLookupTest(unittest.TestCase):
    """O7: HSPICE writes the phase noise of `.PROBE PHASENOISE phnoise` (method=0) as nlp_l(f); a request for
    phnoise finds the one stored `<method>_l(f)` signal."""

    def table(self, names):
        x = np.array([1e3, 1e4, 1e5])
        return ResultTable.from_arrays("pn", "HERTZ", "Hz", x, dict((n, -100.0 - np.arange(3)) for n in names),
                                       names=list(names))

    def test_phnoise_finds_the_observed_name(self):
        for stored in ("nlp_l(f)", "NLP_L(F)", "nlp_l(f", "pac_l(f)", "bpn_l(f", "x2_l(f)"):
            self.assertEqual(self.table([stored]).resolve("phnoise"), stored, stored)
            self.assertEqual(self.table([stored]).resolve(" PHNOISE "), stored, stored)

    def test_ambiguous_and_unrelated(self):
        t = self.table(["nlp_l(f)", "pac_l(f)"])
        self.assertIsNone(t.resolve("phnoise"))                      # two candidates: no silent choice
        self.assertEqual(t.resolve("pac_l(f)"), "pac_l(f)")
        self.assertIsNone(self.table(["l(f)", "v(x_l(f)", "nlp_l(g)"]).resolve("phnoise"))
        self.assertEqual(self.table(["phnoise", "nlp_l(f)"]).resolve("phnoise"), "phnoise")   # the guide's name

    def test_message_names_the_candidates(self):
        from hspicetool.wavemath import evaluate, table_resolver
        self.assertAlmostEqual(evaluate("ymax(phnoise)", table_resolver(self.table(["nlp_l(f)"]))), -100.0)
        with self.assertRaises(WaveError) as cm:
            evaluate("ymax(phnoise)", table_resolver(self.table(["nlp_l(f)", "pac_l(f)"])))
        self.assertIn("several phase-noise signals are stored (nlp_l(f), pac_l(f)): name one of them",
                      str(cm.exception))


class DisplayNameTest(unittest.TestCase):
    """display_name: HSPICE writes `v(op` (no closing parenthesis); the viewer shows `v(op)`. A table finds every
    stored name by its display form, so the shown name works as a lookup key and in expressions."""

    CASES = [("v(op", "v(op)"), ("i(vdd", "i(vdd)"), ("nlp_l(f", "nlp_l(f)"), ("nfmin(db", "nfmin(db)"),
             ("v(out#2", "v(out)#2"), ("i(x1.m3#13", "i(x1.m3)#13"), ("par(v(a", "par(v(a))"),
             ("par(v(a)", "par(v(a))"), ("V( Out", "V( Out)"), ("v(out)", "v(out)"), ("v(out)#2", "v(out)#2"),
             ("time", "time"), ("hertz", "hertz"), ("nlp_l(f)", "nlp_l(f)"), ("onoise", "onoise"),
             ("x#2", "x#2"), ("i(vdd#branch", "i(vdd#branch)"), ("v(a,b", "v(a,b)"), ("", "")]

    def test_cases(self):
        from hspicetool.results.dataset import display_name
        for stored, shown in self.CASES:
            self.assertEqual(display_name(stored), shown, stored)

    def test_idempotent_and_reexported(self):
        from hspicetool.results import display_name as reexported
        from hspicetool.results.dataset import display_name
        self.assertIs(reexported, display_name)
        for stored, _ in self.CASES:
            once = display_name(stored)
            self.assertEqual(display_name(once), once, stored)

    def test_table_finds_the_display_form(self):
        from hspicetool.results.dataset import display_name
        names = ["v(op", "v(op#2", "par(v(a", "nlp_l(f", "i(vdd", "time2"]
        cols = dict((n, np.arange(3.0) + k) for k, n in enumerate(names))
        t = ResultTable.from_arrays("tran", "time", "s", np.arange(3.0), cols, names=names)
        self.assertEqual(t.names, names)                              # stored names unchanged
        for n in names:
            self.assertEqual(t.resolve(display_name(n)), n, n)
            self.assertEqual(t.resolve(display_name(n).upper()), n, n)
            np.testing.assert_array_equal(t.wave(display_name(n)).y, cols[n])
            self.assertEqual(t.wave(display_name(n)).name, n)         # the stored name stays the waveform's name
        both = ResultTable.from_arrays("tran", "time", "s", [0, 1], {"v(a": [1, 1], "v(a)": [2, 2]},
                                       names=["v(a", "v(a)"])
        self.assertEqual(both.resolve("v(a)"), "v(a)")                # a stored name wins over a display form
        self.assertEqual(both.resolve("v(a"), "v(a")

    def test_expression_with_the_display_form(self):
        from hspicetool.wavemath import evaluate, table_resolver
        y = np.array([0.1, 0.5, 0.2])
        t = ResultTable.from_arrays("tran", "time", "s", [0.0, 1.0, 2.0], {"v(op": y, "v(op#2": 2 * y})
        np.testing.assert_array_equal(evaluate("v(op)", table_resolver(t)).y, y)
        np.testing.assert_array_equal(evaluate("2*v(op) - 'v(op)#2'", table_resolver(t)).y, 0 * y)
        self.assertAlmostEqual(evaluate("ymax(v(op))", table_resolver(t)), 0.5)


class DatasetTest(unittest.TestCase):
    def test_table(self):
        t1 = ResultTable.from_arrays("tran", "time", "s", [0, 1], {"a": [0, 1]})
        t2 = ResultTable.from_arrays("AC", "hertz", "Hz", [1, 2], {"b": [1j, 2j]})
        ds = Dataset("run1", None, [t1, t2], {"tdelay": 1e-9})
        self.assertIs(ds.table("ac"), t2)
        self.assertIs(ds.table("TRAN"), t1)
        self.assertIsNone(ds.table("noise"))
        self.assertEqual(ds.scalars["tdelay"], 1e-9)


if __name__ == "__main__":
    unittest.main()
