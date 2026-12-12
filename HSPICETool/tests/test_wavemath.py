"""Tests of hspicetool.wavemath on synthetic waveforms with closed-form answers."""
import math
import os
import re
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

from hspicetool.results.dataset import WaveError, Waveform, ResultTable, canonical_name  # noqa: E402
from hspicetool.wavemath import evaluate, FUNCTIONS, GROUPS, describe, table_resolver, window  # noqa: E402

TWO_PI = 2 * math.pi


def fn(name):
    return FUNCTIONS[name].fn


def tw(t, y, name="v(out)", unit="V"):
    return Waveform(t, y, name=name, unit=unit, xname="time", xunit="s")


def fw(f, y, name="h", unit=""):
    return Waveform(f, y, name=name, unit=unit, xname="hertz", xunit="Hz")


class DictResolver(object):
    """Resolver over a dict of Waveforms; records every name it is asked for."""

    def __init__(self, sigs):
        self.sigs = dict((canonical_name(k), v) for k, v in sigs.items())
        self.orig = list(sigs.keys())
        self.calls = []

    def __call__(self, name):
        self.calls.append(name)
        return self.sigs.get(canonical_name(name))

    def names(self):
        return self.orig


def ev(expr, sigs=None, variables=None):
    return evaluate(expr, DictResolver(sigs or {}), variables)


# ============================================================================ parser
class ParserTest(unittest.TestCase):
    def test_numbers_and_precedence(self):
        cases = {
            "1k": 1e3, "10meg": 1e7, "5n": 5e-9, "1e-9": 1e-9, "10ns": 1e-8, "2.5M": 2.5e-3, ".5": 0.5,
            "1+2*3": 7, "(1+2)*3": 9, "10/2/5": 1, "2^3^2": 512, "2**3": 8, "-2^2": -4, "2^-1": 0.5,
            "-(3)": -3, "+4": 4, "--2": 2, "2*-3": -6, "1 - 2 - 3": -4, "pi": math.pi, "twopi": TWO_PI,
            "kb": 1.380649e-23, "q": 1.602176634e-19, "pow(2, 10)": 1024, "abs(-3)": 3, "sqrt(16)": 4,
            "max(2, 5)": 5, "min(2, 5)": 2, "exp(0)": 1, "ln(exp(2))": 2, "log10(1k)": 3, "atan(1)*4": math.pi,
        }
        for e, v in cases.items():
            self.assertAlmostEqual(ev(e), v, places=12, msg=e)

    def test_variables(self):
        self.assertEqual(ev("vdd/2", variables={"VDD": 1.8}), 0.9)
        self.assertEqual(ev("2*Cl", variables={"cl": 1e-12}), 2e-12)
        # a variable shadows a constant, a constant shadows a signal
        self.assertEqual(ev("q", {"q": tw([0, 1], [0, 1])}, {"q": 5}), 5)
        self.assertEqual(ev("q", {"q": tw([0, 1], [0, 1])}), 1.602176634e-19)
        self.assertIsInstance(ev("'q'", {"q": tw([0, 1], [0, 1])}), Waveform)

    def test_signal_names_offered_whole(self):
        t = np.linspace(0, 1, 5)
        names = ["v(out)", "i(x1.m3)", "v(x1.net5)", "par(gmid)", "lx7(m1)", "s11", "onoise", "v(out)[2]",
                 "weird name", "x1.a:b#c"]
        sigs = dict((n, tw(t, t * (k + 1), name=n)) for k, n in enumerate(names))
        for k, n in enumerate(names):
            expr = ("'%s'" % n) if " " in n else n
            r = ev(expr + " * 1", sigs)
            np.testing.assert_allclose(r.y, t * (k + 1), err_msg=n)
        res = DictResolver(sigs)
        evaluate("db20(v(out)) + ymax(i(x1.m3))", res)
        self.assertIn("db20(v(out))", res.calls)              # whole call text offered first
        self.assertIn("v(out)", res.calls)
        self.assertIn("i(x1.m3)", res.calls)
        # whitespace inside a name
        np.testing.assert_allclose(ev("v( out )", sigs).y, t)

    def test_resolver_wins_over_function(self):
        t = np.linspace(0, 1, 3)
        sigs = {"mag(x)": tw(t, [7, 8, 9]), "x": tw(t, [-1, -2, -3])}
        np.testing.assert_allclose(ev("mag(x)", sigs).y, [7, 8, 9])
        np.testing.assert_allclose(ev("mag(x * 1)", sigs).y, [1, 2, 3])

    def test_strings_and_keywords(self):
        t = np.linspace(0, 4, 401)
        sigs = {"v(a)": tw(t, np.sin(TWO_PI * t))}
        a = ev('cross(v(a), 0, 1, "fall")', sigs)
        b = ev('cross(v(a), 0, dir="fall")', sigs)
        c = ev("cross(v(a), level=0, n=-1, dir=\"rise\")", sigs)
        self.assertAlmostEqual(a, 0.5, places=6)
        self.assertEqual(a, b)
        self.assertAlmostEqual(c, 3.0, places=6)

    def test_syntax_errors(self):
        for bad in ("", "1 +", "(1+2", "1+2)", "abs(", "abs(1,)", "1 2", "\"abc", "'abc", "max(1,,2)", "@"):
            with self.assertRaises(WaveError, msg=bad):
                ev(bad)
        with self.assertRaises(WaveError) as cm:
            ev("1 + * 2")
        self.assertIn("column", str(cm.exception))

    def test_no_python_eval(self):
        for bad in ("__import__('os')", "open('x')", "().__class__"):
            with self.assertRaises(WaveError):
                ev(bad)

    def test_unknown_names(self):
        t = np.linspace(0, 1, 3)
        sigs = {"v(out)": tw(t, t), "v(outp)": tw(t, t), "v(in)": tw(t, t)}
        with self.assertRaises(WaveError) as cm:
            ev("v(otu) + 1", sigs)
        msg = str(cm.exception)
        self.assertIn("v(otu)", msg)
        self.assertIn("v(out)", msg)                          # close match listed
        with self.assertRaises(WaveError) as cm:
            ev("vout2", sigs)
        self.assertIn("vout2", str(cm.exception))
        with self.assertRaises(WaveError) as cm:
            ev("foo(1)", sigs)
        self.assertIn("foo", str(cm.exception))
        with self.assertRaises(WaveError) as cm:
            ev("ymax", sigs)
        self.assertIn("ymax(w)", str(cm.exception))

    def test_argument_errors(self):
        t = np.linspace(0, 1, 11)
        sigs = {"v(a)": tw(t, t)}
        with self.assertRaises(WaveError) as cm:
            ev("cross(v(a))", sigs)
        self.assertIn("cross(w, level", str(cm.exception))
        with self.assertRaises(WaveError) as cm:
            ev('cross(v(a), 0.5, 1, "up")', sigs)
        self.assertIn('"rise"', str(cm.exception))
        with self.assertRaises(WaveError):
            ev("cross(v(a), \"x\")", sigs)
        with self.assertRaises(WaveError):
            ev("ymax(3)", sigs)
        with self.assertRaises(WaveError):
            ev("cross(v(a), 0.5, n=1, n=2)", sigs)
        with self.assertRaises(WaveError):
            ev("\"text\"", sigs)
        with self.assertRaises(WaveError):
            ev("v(a) + \"text\"", sigs)

    def test_describe_and_units(self):
        t = np.linspace(0, 1e-6, 101)
        sigs = {"v(a)": tw(t, np.sin(TWO_PI * 3e6 * t)), "i(vdd)": tw(t, t, unit="A")}
        self.assertEqual(describe(ev("v(a)", sigs)), ("wave", "V"))
        self.assertEqual(describe(ev("v(a) + v(a)", sigs)), ("wave", "V"))
        self.assertEqual(describe(ev("v(a) + i(vdd)", sigs)), ("wave", ""))
        self.assertEqual(describe(ev("2 * v(a)", sigs)), ("wave", "V"))
        self.assertEqual(describe(ev("v(a) * i(vdd)", sigs)), ("wave", ""))
        self.assertEqual(describe(ev("v(a) / 2", sigs)), ("wave", "V"))
        self.assertEqual(describe(ev("1 / v(a)", sigs)), ("wave", ""))
        self.assertEqual(describe(ev("db20(v(a))", sigs)), ("wave", "dB"))
        self.assertEqual(describe(ev("ph(v(a))", sigs)), ("wave", "°"))
        self.assertEqual(describe(ev("deriv(v(a))", sigs)), ("wave", "V/s"))
        self.assertEqual(describe(ev("ymax(v(a))", sigs)), ("scalar", "V"))
        self.assertEqual(describe(ev("frequency(v(a))", sigs)), ("scalar", "Hz"))
        self.assertEqual(describe(ev("cross(v(a), 0)", sigs)), ("scalar", "s"))
        self.assertEqual(describe(ev("2*ymax(v(a))", sigs)), ("scalar", ""))
        self.assertEqual(describe(ev("1+1")), ("scalar", ""))
        r = ev("db20(v(a))", sigs)
        self.assertEqual(r.name, "db20(v(a))")


# ============================================================================ registry
class RegistryTest(unittest.TestCase):
    REQUIRED = {
        "Math": "abs sqrt exp ln log10 sin cos tan atan min max pow",
        "Complex / AC": "mag db20 db db10 ph phase phrad real re imag im conj unwrap gd",
        "Waveform": "deriv integ clip shift xscale resample smooth freq period duty tie envelope_hi envelope_lo",
        "Time-domain measure": "ymax ymin xmax xmin pp average avg rms stddev initial final value cross risetime "
                               "falltime slewrate delay overshoot undershoot settling frequency periodjitter dutycycle",
        "AC measure": "dcgain bw ugf pm gainmargin gm gbw peaking fpeak",
        "Spectrum": "fft psd thd thd_db sfdr snr sinad sndr enob",
        "Noise": "rmsnoise intnoise psd2rms",
        "X-Y": "yvsy",
    }

    def test_required_functions(self):
        for group, names in self.REQUIRED.items():
            for n in names.split():
                self.assertIn(n, FUNCTIONS, msg=n)
                info = FUNCTIONS[n]
                self.assertEqual(info.group, group, msg=n)
                self.assertTrue(info.signature.startswith(n + "("), msg=n)
                self.assertTrue(info.doc, msg=n)
        aliases = {"db": "db20", "phase": "ph", "re": "real", "im": "imag", "avg": "average", "gm": "gainmargin",
                   "sndr": "sinad"}
        for a, p in aliases.items():
            self.assertEqual(FUNCTIONS[a].alias_of, p)
            self.assertIs(FUNCTIONS[a].fn, FUNCTIONS[p].fn)

    def test_group_order(self):
        groups = [FUNCTIONS[k].group for k in FUNCTIONS]
        idx = [GROUPS.index(g) for g in groups]
        self.assertEqual(idx, sorted(idx))

    def test_no_qt_imports(self):
        # the wave engine only (the GUI modules of the package may import Qt)
        root = os.path.join(HERE, os.pardir, "hspicetool")
        pat = re.compile(r"PyQt|pyqtgraph|PySide")
        paths = [os.path.join(root, "units.py")]
        for sub in ("wavemath", "results"):
            for d, _, files in os.walk(os.path.join(root, sub)):
                paths += [os.path.join(d, f) for f in files if f.endswith(".py")]
        self.assertGreater(len(paths), 8)
        for p in paths:
            with open(p, encoding="utf-8") as fh:
                self.assertIsNone(pat.search(fh.read()), msg=p)


# ============================================================================ binary operations and resolver
class BinopTest(unittest.TestCase):
    def test_union_grid_and_complex_interp(self):
        xa = np.array([0.0, 1.0, 2.0, 4.0])
        xb = np.array([0.5, 1.5, 3.0, 5.0])
        a = fw(xa, (1 + 2j) * xa, "a")
        b = fw(xb, (3 - 1j) * xb, "b")
        r = ev("a + b", {"a": a, "b": b})
        np.testing.assert_allclose(r.x, [0.5, 1.0, 1.5, 2.0, 3.0, 4.0])  # union inside the overlap 0.5 … 4
        self.assertTrue(r.is_complex)
        np.testing.assert_allclose(r.y, (4 + 1j) * r.x, rtol=1e-14)

    def test_union_grid_includes_overlap_edges(self):
        a = tw([0.0, 1.0, 2.0, 4.0], [0, 1, 2, 4], "a")
        b = tw([0.5, 1.5, 3.0, 5.0], [0.5, 1.5, 3, 5], "b")
        r = ev("a - b", {"a": a, "b": b})
        np.testing.assert_allclose(r.x, [0.5, 1.0, 1.5, 2.0, 3.0, 4.0])
        np.testing.assert_allclose(r.y, 0, atol=1e-15)

    def test_decreasing_x(self):
        a = tw([3.0, 2.0, 1.0, 0.0], [3, 2, 1, 0], "a")
        b = tw([0.0, 1.5, 3.0], [0, 1.5, 3], "b")
        r = ev("a - b", {"a": a, "b": b})
        np.testing.assert_allclose(r.y, 0, atol=1e-15)

    def test_errors(self):
        a = tw([0, 1], [0, 1], "a")
        f = fw([1, 2], [1, 1], "f")
        late = tw([5, 6], [0, 1], "late")
        with self.assertRaises(WaveError) as cm:
            ev("a + f", {"a": a, "f": f})
        self.assertIn("time", str(cm.exception))
        with self.assertRaises(WaveError) as cm:
            ev("a * late", {"a": a, "late": late})
        self.assertIn("overlap", str(cm.exception))

    def test_scalar_ops(self):
        t = np.linspace(0, 1, 5)
        a = tw(t, t + 1)
        np.testing.assert_allclose(ev("2*a - 1", {"a": a}).y, 2 * t + 1)
        np.testing.assert_allclose(ev("1/a", {"a": a}).y, 1 / (t + 1))
        np.testing.assert_allclose(ev("a^2", {"a": a}).y, (t + 1) ** 2)
        np.testing.assert_allclose(ev("-a", {"a": a}).y, -(t + 1))
        self.assertTrue(math.isinf(ev("1/0")))

    def test_table_resolver(self):
        t = np.linspace(0, 1, 6)
        tab = ResultTable.from_arrays("tran", "TIME", "s", t,
                                      {"V(A)": 2 * t, "b": t, "i(vdd": -t, "q1#branch": 3 * t},
                                      units={"V(A)": "V", "b": "V", "i(vdd": "A", "q1#branch": "A"})
        r = table_resolver(tab)
        np.testing.assert_allclose(evaluate("v(a,b)", r).y, t)
        np.testing.assert_allclose(evaluate("V( A , B )", r).y, t)
        np.testing.assert_allclose(evaluate("v(b)", r).y, t)           # stored by node name
        np.testing.assert_allclose(evaluate("v(a, 0)", r).y, 2 * t)
        np.testing.assert_allclose(evaluate("v(gnd, a)", r).y, -2 * t)
        np.testing.assert_allclose(evaluate("i(vdd)", r).y, -t)
        np.testing.assert_allclose(evaluate("I(Q1)", r).y, 3 * t)
        np.testing.assert_allclose(evaluate("a", r).y, 2 * t)            # bare node -> v(a)
        np.testing.assert_allclose(evaluate("time", r).y, t)
        self.assertEqual(evaluate("v(a,b)", r).unit, "V")
        self.assertEqual(evaluate("v(a,b)", r).name, "v(a,b)")
        sw = ResultTable("dc", "v1", "V", ["v(o)"], units={"v(o)": "V"}, sweep_name="temp", sweep_values=[0, 50],
                         blocks=[(t, {"v(o)": t}), (t, {"v(o)": 2 * t})])
        self.assertAlmostEqual(evaluate("ymax(v(o))", table_resolver(sw, 1)), 2.0)
        self.assertAlmostEqual(evaluate("ymax(o)", table_resolver(sw, 0)), 1.0)
        with self.assertRaises(WaveError) as cm:
            evaluate("v(a,c)", r)
        self.assertIn("v(a,c)", str(cm.exception))
        self.assertIn("b", r.names())


# ============================================================================ math, complex, waveform
class TransformTest(unittest.TestCase):
    def test_math_on_waves(self):
        t = np.linspace(0, 1, 11)
        s = {"a": tw(t, t - 0.5)}
        np.testing.assert_allclose(ev("abs(a)", s).y, np.abs(t - 0.5))
        self.assertEqual(ev("abs(a)", s).unit, "V")
        self.assertTrue(np.isnan(ev("sqrt(a)", s).y[0]))
        np.testing.assert_allclose(ev("max(a, 0)", s).y, np.maximum(t - 0.5, 0))
        np.testing.assert_allclose(ev("min(a, -a)", s).y, -np.abs(t - 0.5))
        np.testing.assert_allclose(ev("sin(a)^2 + cos(a)^2", s).y, 1.0)
        np.testing.assert_allclose(ev("tan(atan(a))", s).y, t - 0.5, atol=1e-15)
        with self.assertRaises(WaveError):
            ev("max(a)", s)

    def test_complex(self):
        f = np.array([1.0, 2.0, 3.0])
        z = np.array([1 + 1j, -2j, -3 + 0j])
        s = {"z": fw(f, z, unit="V")}
        np.testing.assert_allclose(ev("mag(z)", s).y, np.abs(z))
        np.testing.assert_allclose(ev("db(z)", s).y, 20 * np.log10(np.abs(z)))
        np.testing.assert_allclose(ev("db10(z)", s).y, 10 * np.log10(np.abs(z)))
        np.testing.assert_allclose(ev("re(z)", s).y, z.real)
        np.testing.assert_allclose(ev("im(z)", s).y, z.imag)
        np.testing.assert_allclose(ev("conj(z)", s).y, np.conj(z))
        np.testing.assert_allclose(ev("ph(z)", s).y, [45, -90, -180])  # unwrapped: -180, not +180
        np.testing.assert_allclose(ev("phrad(z)", s).y, np.radians([45, -90, -180]))
        self.assertEqual(ev("ph(z)", s).unit, "°")
        self.assertAlmostEqual(ev("ph(-1)"), 180.0)

    def test_phase_unwrap_along_x(self):
        f = np.linspace(1, 10, 500)
        h = np.exp(-1j * 2.0 * f)                              # phase -2f rad, many turns
        r = ev("phrad(h)", {"h": fw(f, h)})
        np.testing.assert_allclose(r.y, -2.0 * f, atol=1e-9)
        wrapped = fw(f, np.degrees(np.angle(h)), unit="°")
        np.testing.assert_allclose(ev("unwrap(p)", {"p": wrapped}).y, np.degrees(-2.0 * f), atol=1e-9)

    def test_group_delay_two_pi(self):
        tau = 1.3e-9
        f = np.linspace(1e6, 2e9, 2001)
        r = ev("gd(h)", {"h": fw(f, np.exp(-1j * TWO_PI * f * tau))})
        np.testing.assert_allclose(r.y, tau, rtol=1e-9)
        self.assertEqual(r.unit, "s")
        p = 1e6
        f = np.logspace(3, 9, 1801)
        r = ev("gd(h)", {"h": fw(f, 1 / (1 + 1j * f / p))})
        np.testing.assert_allclose(r.y, (1 / (TWO_PI * p)) / (1 + (f / p) ** 2), rtol=2e-3)
        with self.assertRaises(WaveError):
            ev("gd(mag(h))", {"h": fw(f, 1 / (1 + 1j * f / p))})

    def test_deriv_integ(self):
        rng = np.random.RandomState(1)
        x = np.sort(np.concatenate(([0.0, 2.0], rng.uniform(0, 2, 3000))))
        s = {"w": tw(x, x ** 2)}
        np.testing.assert_allclose(ev("deriv(w)", s).y[1:-1], 2 * x[1:-1], rtol=1e-9, atol=1e-9)
        ig = ev("integ(w)", s)
        self.assertAlmostEqual(ig.y[-1], 8.0 / 3, places=4)
        self.assertEqual(ig.y[0], 0.0)
        np.testing.assert_allclose(ev("integ(deriv(w))", s).y[-1], 4.0, rtol=1e-3)

    def test_clip_shift_xscale_resample_smooth(self):
        x = np.array([0.0, 1.0, 2.0, 3.0])
        s = {"w": tw(x, [0.0, 10.0, 20.0, 30.0])}
        c = ev("clip(w, 0.5, 2.25)", s)
        np.testing.assert_allclose(c.x, [0.5, 1.0, 2.0, 2.25])
        np.testing.assert_allclose(c.y, [5.0, 10.0, 20.0, 22.5])
        np.testing.assert_allclose(ev("clip(w, 2.5)", s).x, [2.5, 3.0])
        with self.assertRaises(WaveError):
            ev("clip(w, 5, 6)", s)
        np.testing.assert_allclose(ev("shift(w, 1n)", s).x, x + 1e-9)
        sc = ev("xscale(w, 1e9)", s)
        np.testing.assert_allclose(sc.x, x * 1e9)
        self.assertEqual(sc.xunit, "")
        r = ev("resample(w, 7)", s)
        np.testing.assert_allclose(r.x, np.linspace(0, 3, 7))
        np.testing.assert_allclose(r.y, np.linspace(0, 30, 7))
        sm = ev("smooth(w, 3)", s)
        np.testing.assert_allclose(sm.y, [5.0, 10.0, 20.0, 25.0])

    def test_per_cycle(self):
        T, n = 1e-6, 20
        dt = T / 1000
        t = (np.arange(int(n * T / dt)) + 0.37) * dt
        sq = ((t % T) < 0.3 * T).astype(float) * 1.8
        s = {"clk": tw(t, sq), "sn": tw(t, np.sin(TWO_PI * t / T))}
        f = ev("freq(clk)", s)
        np.testing.assert_allclose(f.y, 1 / T, rtol=1e-9)
        self.assertEqual(f.unit, "Hz")
        np.testing.assert_allclose(np.diff(f.x), T, rtol=1e-9)
        np.testing.assert_allclose(ev('period(clk, "fall")', s).y, T, rtol=1e-9)
        np.testing.assert_allclose(ev("duty(clk)", s).y, 30.0, atol=1e-6)
        np.testing.assert_allclose(ev("freq(sn)", s).y, 1 / T, rtol=1e-6)
        np.testing.assert_allclose(ev("duty(sn)", s).y, 50.0, atol=1e-3)
        np.testing.assert_allclose(ev("duty(sn, 0.5)", s).y, 100 * (5.0 / 12 - 1.0 / 12), atol=1e-3)
        self.assertAlmostEqual(ev("frequency(clk)", s) * T, 1.0, places=9)
        self.assertAlmostEqual(ev("dutycycle(clk)", s), 30.0, places=6)
        self.assertLess(ev("periodjitter(clk)", s), 1e-18)
        with self.assertRaises(WaveError):
            ev("freq(clip(clk, 0, 0.5u))", s)
        self.assertTrue(math.isnan(ev("frequency(clip(clk, 0, 0.5u))", s)))

    def test_periodjitter(self):
        rng = np.random.RandomState(5)
        T, n = 1.0, 400
        per = T + rng.normal(0, 0.01, n)
        edges = np.concatenate(([0.0], np.cumsum(per)))
        # piecewise-linear clock with crossings exactly at the edges (level 0)
        x = np.empty(2 * edges.size)
        y = np.empty(2 * edges.size)
        x[0::2], x[1::2] = edges - 0.05, edges + 0.05
        y[0::2], y[1::2] = -1.0, 1.0
        xs = np.concatenate([x, edges[:-1] + 0.5, edges[:-1] + 0.55])
        ys = np.concatenate([y, np.ones(n), -np.ones(n)])
        o = np.argsort(xs)
        w = {"c": tw(xs[o], ys[o])}
        self.assertAlmostEqual(ev("periodjitter(c, \"rise\", 0)", w), float(np.std(per)), places=12)

    def test_tie_recovers_phase_modulation(self):
        T = 1e-6
        a = 0.01 * T
        ncyc = 400
        fm = 10.0 / (ncyc * T)
        t = np.arange(ncyc * 400) * (T / 400)
        # edges at t_k = k·T + a·cos(2π·fm·t_k): over whole modulation periods the best-fit clock is k·T
        y = np.sin(TWO_PI / T * (t - a * np.cos(TWO_PI * fm * t)))
        tie = ev("tie(v(c))", {"v(c)": tw(t, y)})
        self.assertEqual(tie.unit, "s")
        self.assertAlmostEqual((tie.y.max() - tie.y.min()) / 2 / a, 1.0, delta=0.01)
        np.testing.assert_allclose(tie.y, a * np.cos(TWO_PI * fm * tie.x), atol=0.02 * a)
        # sine modulation: TIE is the modulation minus its own least-squares line
        y = np.sin(TWO_PI / T * (t - a * np.sin(TWO_PI * fm * t)))
        tie = ev("tie(v(c))", {"v(c)": tw(t, y)})
        k = np.round(tie.x / T)
        planted = a * np.sin(TWO_PI * fm * tie.x)
        expect = planted - np.polyval(np.polyfit(k, planted, 1), k)
        np.testing.assert_allclose(tie.y, expect, atol=1e-3 * a)

    def test_envelope(self):
        fm, fc = 1e3, 1e5
        t = np.linspace(0, 2e-3, 40001)
        env = 1 + 0.5 * np.sin(TWO_PI * fm * t)
        s = {"am": tw(t, env * np.sin(TWO_PI * fc * t))}
        hi = ev("envelope_hi(am)", s)
        lo = ev("envelope_lo(am)", s)
        inner = (t > 0.05e-3) & (t < 1.95e-3)
        self.assertLess(np.max(np.abs(hi.y - env)[inner]), 0.01)
        self.assertLess(np.max(np.abs(lo.y + env)[inner]), 0.01)

    def test_yvsy(self):
        t = np.linspace(0, 1, 101)
        s = {"v(in)": tw(t, 2 * t), "v(out)": tw(t, t ** 2), "v(late)": tw(t[50:], t[50:])}
        xy = ev("yvsy(v(out), v(in))", s)
        self.assertTrue(xy.xy)
        np.testing.assert_allclose(xy.x, 2 * t)
        np.testing.assert_allclose(xy.y, t ** 2)
        np.testing.assert_allclose(xy.p, t)
        self.assertEqual(xy.xname, "v(in)")
        self.assertEqual(xy.pname, "time")
        part = ev("yvsy(v(out), v(late))", s)
        self.assertEqual(len(part), 51)
        np.testing.assert_allclose(part.x, t[50:])
        for f in ("deriv", "average", "rms", "risetime", "fft", "clip"):
            with self.assertRaises(WaveError) as cm:
                ev("%s(yvsy(v(out), v(in))%s)" % (f, ", 0" if f == "clip" else ""), s)
            self.assertIn("X-Y", str(cm.exception), msg=f)
        self.assertAlmostEqual(ev("ymax(yvsy(v(out), v(in)))", s), 1.0)
        np.testing.assert_allclose(ev("2*yvsy(v(out), v(in))", s).y, 2 * t ** 2)
        with self.assertRaises(WaveError):
            ev("yvsy(v(out), v(in)) + v(out)", s)
        with self.assertRaises(WaveError):
            ev("yvsy(yvsy(v(out), v(in)), v(in))", s)


# ============================================================================ time-domain measures
class TimeMeasureTest(unittest.TestCase):
    def test_extremes(self):
        x = np.array([0.0, 1.0, 2.0, 3.0])
        s = {"w": tw(x, [1.0, np.nan, 5.0, -2.0])}
        self.assertEqual(ev("ymax(w)", s), 5.0)
        self.assertEqual(ev("ymin(w)", s), -2.0)
        self.assertEqual(ev("xmax(w)", s), 2.0)
        self.assertEqual(ev("xmin(w)", s), 3.0)
        self.assertEqual(ev("pp(w)", s), 7.0)
        self.assertEqual(ev("initial(w)", s), 1.0)
        self.assertEqual(ev("final(w)", s), -2.0)

    def test_average_rms_nonuniform(self):
        s = {"w": tw([0.0, 1.0, 3.0], [0.0, 2.0, 2.0])}
        self.assertAlmostEqual(ev("average(w)", s), 5.0 / 3, places=14)
        self.assertAlmostEqual(ev("avg(w)", s), 5.0 / 3, places=14)
        self.assertAlmostEqual(ev("rms(w)", s), math.sqrt(28.0 / 9), places=14)
        m = 5.0 / 3
        # ∫(y-m)² exactly: segment 1 from -m to 2-m over 1, segment 2 constant 2-m over 2
        a, b = -m, 2 - m
        var = ((a * a + a * b + b * b) / 3 + 2 * b * b) / 3
        self.assertAlmostEqual(ev("stddev(w)", s), math.sqrt(var), places=14)
        one = {"p": tw([1.0], [-3.0])}
        self.assertEqual(ev("average(p)", one), -3.0)
        self.assertEqual(ev("rms(p)", one), 3.0)
        A = 0.7
        t = np.linspace(0, 1e-6, 20001)
        sn = {"s": tw(t, A * np.sin(TWO_PI * 5e6 * t))}
        self.assertAlmostEqual(ev("rms(s)", sn) / (A / math.sqrt(2)), 1.0, places=6)
        self.assertAlmostEqual(ev("average(s)", sn), 0.0, places=9)

    def test_value(self):
        s = {"w": tw([0.0, 1.0, 3.0], [0.0, 2.0, 4.0])}
        self.assertEqual(ev("value(w, 2)", s), 3.0)
        self.assertTrue(math.isnan(ev("value(w, 5)", s)))

    def test_cross_nonuniform(self):
        s = {"w": tw([0, 1, 2.5, 4, 7], [-1, 1, -2, 3, 0])}
        self.assertAlmostEqual(ev("cross(w, 0)", s), 0.5)
        self.assertAlmostEqual(ev("cross(w, 0, 2)", s), 1.5)
        self.assertAlmostEqual(ev("cross(w, 0, -1)", s), 3.1)
        self.assertAlmostEqual(ev('cross(w, 0, 1, "fall")', s), 1.5)
        self.assertAlmostEqual(ev('cross(w, 0, 2, "rise")', s), 3.1)
        self.assertTrue(math.isnan(ev('cross(w, 0, 2, "fall")', s)))
        with self.assertRaises(WaveError):
            ev("cross(w, 0, 0)", s)
        rng = np.random.RandomState(2)
        x = np.sort(np.concatenate(([0.0, 10.0], rng.uniform(0, 10, 5000))))
        sn = {"s": tw(x, np.sin(x))}
        self.assertAlmostEqual(ev('cross(s, 0, 1, "rise")', sn), 2 * math.pi, places=4)
        self.assertAlmostEqual(ev('cross(s, 0.5, 1, "fall")', sn), 5 * math.pi / 6, places=4)

    def test_step_measures(self):
        tau = 1e-6
        t = np.linspace(0, 20 * tau, 20001)
        s = {"r": tw(t, 1 - np.exp(-t / tau)), "f": tw(t, np.exp(-t / tau))}
        self.assertAlmostEqual(ev("risetime(r)", s) / (tau * math.log(9)), 1.0, places=5)
        self.assertAlmostEqual(ev("risetime(r, 20, 80)", s) / (tau * math.log(4)), 1.0, places=5)
        self.assertAlmostEqual(ev("falltime(f)", s) / (tau * math.log(9)), 1.0, places=5)
        self.assertAlmostEqual(ev("settling(r, 1)", s) / (tau * math.log(100)), 1.0, places=5)
        self.assertAlmostEqual(ev("settling(r, 0.1)", s) / (tau * math.log(1000)), 1.0, places=5)
        self.assertAlmostEqual(ev("slewrate(r)", s) * ev("risetime(r)", s) / 0.8, 1.0, places=5)
        self.assertLess(ev("slewrate(f)", s), 0)
        with self.assertRaises(WaveError):
            ev("risetime(f)", s)
        with self.assertRaises(WaveError):
            ev("falltime(r)", s)
        # geometric (non-uniform) time steps
        tg = np.concatenate(([0.0], np.geomspace(1e-3 * tau, 20 * tau, 4000)))
        g = {"r": tw(tg, 1 - np.exp(-tg / tau))}
        self.assertAlmostEqual(ev("risetime(r)", g) / (tau * math.log(9)), 1.0, places=4)
        self.assertAlmostEqual(ev("settling(r)", g) / (tau * math.log(100)), 1.0, places=4)
        # a linear ramp: slew rate is its slope
        tr = np.linspace(0, 3e-6, 3001)
        ramp = {"p": tw(tr, np.clip((tr - 1e-6) / 1e-6, 0, 1) * 1.8)}
        self.assertAlmostEqual(ev("slewrate(p)", ramp) / 1.8e6, 1.0, places=9)

    def test_overshoot_undershoot(self):
        zeta, wn = 0.3, TWO_PI * 1e6
        wd = wn * math.sqrt(1 - zeta ** 2)
        t = np.linspace(0, 15e-6, 30001)
        y = 1 - np.exp(-zeta * wn * t) * (np.cos(wd * t) + zeta / math.sqrt(1 - zeta ** 2) * np.sin(wd * t))
        s = {"y": tw(t, y), "n": tw(t, -y)}
        os_ = 100 * math.exp(-zeta * math.pi / math.sqrt(1 - zeta ** 2))
        us_ = 100 * math.exp(-2 * zeta * math.pi / math.sqrt(1 - zeta ** 2))
        self.assertAlmostEqual(ev("overshoot(y)", s), os_, delta=0.01)
        self.assertAlmostEqual(ev("undershoot(y)", s), us_, delta=0.01)
        self.assertAlmostEqual(ev("overshoot(n)", s), os_, delta=0.01)
        self.assertAlmostEqual(ev("undershoot(n)", s), us_, delta=0.01)
        mono = {"m": tw(t, 1 - np.exp(-t / 1e-6))}
        self.assertAlmostEqual(ev("overshoot(m)", mono), 0.0, places=9)
        self.assertEqual(ev("undershoot(m)", mono), 0.0)

    def test_delay(self):
        t = np.linspace(0, 10e-9, 10001)
        s = {"a": tw(t, np.clip((t - 1e-9) / 1e-9, 0, 1)), "b": tw(t, 1 - np.clip((t - 4e-9) / 2e-9, 0, 1))}
        self.assertAlmostEqual(ev("delay(a, b)", s) / 3.5e-9, 1.0, places=9)
        self.assertAlmostEqual(ev('delay(a, b, 0.5, 0.5, "rise", "fall")', s) / 3.5e-9, 1.0, places=9)
        self.assertTrue(math.isnan(ev('delay(a, b, 0.5, 0.5, "fall", "fall")', s)))


# ============================================================================ AC measures
class ACMeasureTest(unittest.TestCase):
    f = np.logspace(0, 8, 1601)

    def resp(self, h):
        return {"h": fw(self.f, h, unit="V")}

    def test_one_pole(self):
        A0, p = 100.0, 1e3
        h = A0 / (1 + 1j * self.f / p)
        s = self.resp(h)
        self.assertAlmostEqual(ev("dcgain(h)", s), abs(h[0]), places=10)
        self.assertEqual(ev("dcgain(h)", s).unit, "")                     # a node voltage gives a ratio, not volts
        self.assertEqual(ev("gbw(h)", s).unit, "Hz")
        self.assertEqual(ev("dcgain(i)", {"i": fw(self.f, h, unit="A")}).unit, "A")
        f0 = self.f[0]
        bw = p * math.sqrt((1 + (f0 / p) ** 2) * 10 ** 0.3 - 1)
        self.assertAlmostEqual(ev("bw(h)", s) / bw, 1.0, places=4)
        self.assertAlmostEqual(ev("bw(h, 6)", s) / (p * math.sqrt((1 + (f0 / p) ** 2) * 10 ** 0.6 - 1)), 1.0, places=4)
        fu = p * math.sqrt(A0 ** 2 - 1)
        self.assertAlmostEqual(ev("ugf(h)", s) / fu, 1.0, places=4)
        pm = 180 - math.degrees(math.atan(fu / p))
        self.assertAlmostEqual(ev("pm(h)", s), pm, delta=0.01)
        self.assertAlmostEqual(ev("pm(-h)", {"h": fw(self.f, h)}), pm, delta=0.01)        # inverting
        self.assertTrue(math.isnan(ev("gm(h)", s)))
        self.assertAlmostEqual(ev("gbw(h)", s) / (abs(h[0]) * bw), 1.0, places=4)
        self.assertAlmostEqual(ev("ugf(db20(h))", s) / fu, 1.0, places=4)               # dB input
        with self.assertRaises(WaveError):
            ev("pm(mag(h))", s)
        with self.assertRaises(WaveError):
            ev("bw(v(t))", {"v(t)": tw([0, 1], [1, 0])})

    def test_three_pole(self):
        p = 1e4
        for A0 in (4.0, 100.0):
            h = A0 / (1 + 1j * self.f / p) ** 3
            s = self.resp(h)
            gm = 20 * math.log10(8 / A0)                                         # at f = sqrt(3)·p
            self.assertAlmostEqual(ev("gainmargin(h)", s), gm, delta=0.005, msg=A0)
            self.assertAlmostEqual(ev("gm(-h)", s), gm, delta=0.005, msg=A0)
            fu = p * math.sqrt(A0 ** (2.0 / 3) - 1)
            self.assertAlmostEqual(ev("ugf(h)", s) / fu, 1.0, places=4)
            pm = 180 - 3 * math.degrees(math.atan(fu / p))
            self.assertAlmostEqual(ev("pm(h)", s), pm, delta=0.02, msg=A0)
            self.assertAlmostEqual(ev("pm(-h)", s), pm, delta=0.02, msg=A0)

    def test_type2_pll_loop_gain(self):
        fz, fp, fc = 25e3, 400e3, 100e3
        sj = 1j * TWO_PI * self.f

        def g(f):
            s_ = 1j * TWO_PI * f
            return (1 + s_ / (TWO_PI * fz)) / (s_ ** 2 * (1 + s_ / (TWO_PI * fp)))
        K = 1 / abs(g(fc))
        h = K * (1 + sj / (TWO_PI * fz)) / (sj ** 2 * (1 + sj / (TWO_PI * fp)))
        s = self.resp(h)
        self.assertAlmostEqual(ev("ugf(h)", s) / fc, 1.0, places=4)
        pm = math.degrees(math.atan(fc / fz) - math.atan(fc / fp))
        self.assertAlmostEqual(ev("pm(h)", s), pm, delta=0.02)
        self.assertAlmostEqual(ev("pm(-h)", s), pm, delta=0.02)

    def test_peaking(self):
        fn_, Q = 1e5, 2.0
        r = self.f / fn_
        h = 1 / (1 - r ** 2 + 1j * r / Q)
        s = self.resp(h)
        peak = Q / math.sqrt(1 - 1 / (4 * Q ** 2))
        self.assertAlmostEqual(ev("peaking(h)", s), 20 * math.log10(peak), delta=0.01)
        self.assertAlmostEqual(ev("fpeak(h)", s) / (fn_ * math.sqrt(1 - 1 / (2 * Q ** 2))), 1.0, delta=0.01)


# ============================================================================ spectrum
class SpectrumTest(unittest.TestCase):
    N, fs, J = 4096, 1e6, 101
    WINDOWS = ("rect", "hann", "hamming", "blackman", "blackmanharris", "flattop", "kaiser", "kaiser12")

    def t(self, n=None):
        return np.arange(n or self.N) / self.fs

    def test_coherent_amplitude_phase_dc(self):
        t = self.t()
        f0 = self.J * self.fs / self.N
        A, phi = 0.7, 0.4
        y = 0.2 + A * np.cos(TWO_PI * f0 * t + phi)
        for win in self.WINDOWS:
            sp = fn("fft")(tw(t, y), window=win)
            self.assertEqual(sp.xunit, "Hz")
            self.assertAlmostEqual(sp.x[1], self.fs / self.N)
            self.assertEqual(len(sp), self.N // 2 + 1)
            self.assertAlmostEqual(abs(sp.y[self.J]), A, places=6, msg=win)
            self.assertAlmostEqual(np.angle(sp.y[self.J]), phi, places=6, msg=win)
            self.assertAlmostEqual(abs(sp.y[0]), 0.2, places=6, msg=win)
        # A/sqrt(2): the fft peak and rms() of the AC part agree
        sp = fn("fft")(tw(t, y - 0.2))
        tt = np.linspace(0, self.N / self.fs, 200001)
        rms = ev("rms(s)", {"s": tw(tt, A * np.cos(TWO_PI * f0 * tt + phi))})
        self.assertAlmostEqual(abs(sp.y[self.J]) / math.sqrt(2) / rms, 1.0, places=5)

    def test_flattop_noncoherent(self):
        t = self.t()
        A = 1.3
        for d in np.linspace(0, 0.5, 11):
            f = (self.J + d) * self.fs / self.N
            sp = fn("fft")(tw(t, A * np.sin(TWO_PI * f * t + 1.0)), window="flattop")
            self.assertAlmostEqual(np.abs(sp.y).max() / A, 1.0, delta=1e-3, msg=d)

    def test_resampling_paths(self):
        f0 = self.J * self.fs / self.N
        T = self.N / self.fs
        rng = np.random.RandomState(4)
        x = np.sort(np.concatenate(([0.0, T], rng.uniform(0, T, 60000))))
        sp = fn("fft")(tw(x, np.sin(TWO_PI * f0 * x)), n=self.N, x1=0, x2=T)
        self.assertAlmostEqual(abs(sp.y[self.J]), 1.0, delta=2e-3)
        # default n: next power of two of the sample count, capped
        sp = fn("fft")(tw(x, np.sin(TWO_PI * f0 * x)), x1=0, x2=T)
        self.assertEqual(sp.meta["n"], 65536)
        # a uniform record of 1000 points is used as it is
        t = self.t(1000)
        sp = fn("fft")(tw(t, np.sin(TWO_PI * 50 * self.fs / 1000 * t)), window="rect")
        self.assertEqual(sp.meta["n"], 1000)
        self.assertAlmostEqual(abs(sp.y[50]), 1.0, places=9)
        # a window [x1, x2] on the samples keeps the record uniform
        t = self.t(2 * self.N)
        sp = fn("fft")(tw(t, np.sin(TWO_PI * f0 * t)), x1=t[self.N], x2=t[-1])
        self.assertEqual(sp.meta["n"], self.N)
        with self.assertRaises(WaveError):
            fn("fft")(fw([1, 2, 3, 4], [1j, 1, 1, 1]))
        with self.assertRaises(WaveError):
            fn("fft")(tw(t, t), window="gauss")

    def test_psd_scaling_and_parseval(self):
        rng = np.random.RandomState(11)
        n = 1 << 17
        sigma = 0.3
        y = rng.normal(0, sigma, n)
        t = self.t(n)
        for win in self.WINDOWS:
            p = fn("psd")(tw(t, y), window=win)
            df = p.x[1] - p.x[0]
            self.assertEqual(p.unit, "V²/Hz")
            w, _, _ = window(win, n)
            exact = np.sum((y * w) ** 2) / np.sum(w * w)
            self.assertAlmostEqual(np.sum(p.y) * df / exact, 1.0, places=10, msg=win)       # Parseval identity
            self.assertAlmostEqual(np.sum(p.y) * df / np.var(y), 1.0, delta=0.01, msg=win)  # = variance
            self.assertAlmostEqual(np.mean(p.y[1:-1]) / (2 * sigma ** 2 / self.fs), 1.0, delta=0.02, msg=win)
            self.assertAlmostEqual(ev("psd2rms(p)", {"p": p}) / math.sqrt(exact), 1.0, delta=0.01, msg=win)

    def test_thd_with_aliasing(self):
        t = self.t()
        for J in (self.J, 1500):                         # 1500: 2nd and 3rd harmonics fold back
            f0 = J * self.fs / self.N
            y = np.sin(TWO_PI * f0 * t) + 0.01 * np.sin(TWO_PI * 2 * f0 * t + 0.3) + 0.005 * np.sin(TWO_PI * 3 * f0 * t)
            for win in ("rect", "hann", "blackmanharris", "flattop"):
                s = {"y": tw(t, y)}
                self.assertAlmostEqual(ev('thd(fft(y, 0, "%s"))' % win, s), 100 * math.sqrt(1e-4 + 2.5e-5),
                                       delta=1e-5, msg=(J, win))
                self.assertAlmostEqual(ev('thd_db(fft(y, window="%s"))' % win, s), 10 * math.log10(1.25e-4),
                                       delta=1e-3, msg=(J, win))
                self.assertAlmostEqual(ev('thd(fft(y, window="%s"), nharm=2)' % win, s), 1.0, delta=1e-5)
                self.assertAlmostEqual(ev('sfdr(fft(y, window="%s"))' % win, s), 40.0, delta=1e-3)
            self.assertAlmostEqual(ev("thd(y)", {"y": tw(t, y)}), 100 * math.sqrt(1.25e-4), delta=1e-5)
        with self.assertRaises(WaveError):
            ev("thd(2*fft(y))", {"y": tw(t, y)})

    def test_snr_every_window(self):
        rng = np.random.RandomState(3)
        n = 16384
        t = self.t(n)
        f0 = 1021 * self.fs / n
        sig = np.sin(TWO_PI * f0 * t + 0.3)
        for snr_db, wins in ((60.0, ("rect", "hann", "hamming", "blackman", "blackmanharris", "flattop", "kaiser",
                                     "kaiser12")), (40.0, ("kaiser8.6",))):
            sigma = math.sqrt(0.5 / 10 ** (snr_db / 10))
            y = sig + rng.normal(0, sigma, n)
            textbook = 10 * math.log10(0.5 / np.var(y - sig))
            for win in wins:
                sp = fn("fft")(tw(t, y), window=win)
                self.assertAlmostEqual(fn("snr")(sp), textbook, delta=0.3, msg=win)
                self.assertAlmostEqual(fn("sinad")(sp), textbook, delta=0.3, msg=win)
        self.assertEqual(ev("snr(y)", {"y": tw(t, y)}), ev("snr(fft(y))", {"y": tw(t, y)}))

    def test_enob_quantised_sine(self):
        n = 16384
        t = self.t(n)
        f0 = 1021 * self.fs / n
        for bits in (8, 12):
            q = 2.0 / 2 ** bits
            y = np.round(0.999 * np.sin(TWO_PI * f0 * t) / q) * q
            for win in ("hann", "blackmanharris", "flattop"):
                e = fn("enob")(fn("fft")(tw(t, y), window=win))
                self.assertAlmostEqual(e, bits, delta=0.1, msg=(bits, win))
            self.assertAlmostEqual(ev("enob(y)", {"y": tw(t, y)}), bits, delta=0.1)
            self.assertAlmostEqual(ev("sndr(y)", {"y": tw(t, y)}), 6.02 * bits + 1.76, delta=0.6)


# ============================================================================ noise
class NoiseTest(unittest.TestCase):
    def test_flat(self):
        S = 1e-8
        f = np.logspace(0, 9, 10)
        s = {"onoise": fw(f, np.full(f.size, S), unit="V/sqrt(Hz)")}
        self.assertAlmostEqual(ev("rmsnoise(onoise, 10, 1meg)", s) / (S * math.sqrt(1e6 - 10)), 1.0, places=12)
        r = ev("rmsnoise(onoise)", s)
        self.assertAlmostEqual(r / (S * math.sqrt(1e9 - 1)), 1.0, places=12)
        self.assertEqual(describe(r), ("scalar", "V"))
        self.assertAlmostEqual(ev("final(intnoise(onoise))", s) / r, 1.0, places=12)
        self.assertEqual(ev("intnoise(onoise)", s).unit, "V")

    def test_one_over_f(self):
        S, fc = 3e-9, 1e5
        f = np.logspace(0, 9, 7)                               # sparse: exact anyway
        s = {"n": fw(f, S * np.sqrt(fc / f), unit="V/sqrt(Hz)")}
        for f1, f2 in ((1.0, 1e9), (37.0, 12345.0), (2.0, 3.0)):
            ref = S * math.sqrt(fc * math.log(f2 / f1))
            self.assertAlmostEqual(ev("rmsnoise(n, %r, %r)" % (f1, f2), s) / ref, 1.0, places=11, msg=(f1, f2))
        s2 = {"p": fw(f, (S * np.sqrt(fc / f)) ** 2, unit="V²/Hz")}
        self.assertAlmostEqual(ev("psd2rms(p, 10, 1k)", s2) / (S * math.sqrt(fc * math.log(100))), 1.0, places=11)

    def test_white_plus_flicker_dense(self):
        S, fc = 2e-9, 1e4
        f = np.logspace(0, 8, 801)
        s = {"n": fw(f, S * np.sqrt(1 + fc / f))}
        ref = S * math.sqrt(1e8 - 1 + fc * math.log(1e8))
        self.assertAlmostEqual(ev("rmsnoise(n)", s) / ref, 1.0, delta=1e-4)

    def test_other_slopes_and_dc(self):
        f = np.logspace(1, 5, 5)
        s = {"n": fw(f, 1e-9 * f)}                             # density ∝ f: ∫ f² df
        ref = 1e-9 * math.sqrt((1e15 - 1e3) / 3)
        self.assertAlmostEqual(ev("rmsnoise(n)", s) / ref, 1.0, places=11)
        f0 = np.array([0.0, 1.0, 2.0])
        z = {"n": fw(f0, [1.0, 1.0, 1.0])}
        self.assertAlmostEqual(ev("rmsnoise(n)", z), math.sqrt(2.0), places=12)

    def test_errors(self):
        f = np.logspace(0, 3, 4)
        s = {"n": fw(f, np.ones(4)), "t": tw([0, 1], [1, 1])}
        with self.assertRaises(WaveError):
            ev("rmsnoise(n, 0.1, 10)", s)
        with self.assertRaises(WaveError):
            ev("rmsnoise(n, 100, 10)", s)
        with self.assertRaises(WaveError):
            ev("rmsnoise(t)", s)


if __name__ == "__main__":
    unittest.main()
