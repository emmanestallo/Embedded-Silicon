"""Qt-free tests of the waveform viewer: session model (hspicetool.gui.viewer.model) and the data side
(hspicetool.gui.viewer.compute) on the closed-form demo data of hspicetool.gui.viewer.demo."""
import json
import math
import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

from hspicetool.results.dataset import Waveform, ResultTable, Dataset  # noqa: E402
from hspicetool.wavemath import FUNCTIONS, evaluate, table_resolver  # noqa: E402
from hspicetool.gui.viewer import model as M  # noqa: E402
from hspicetool.gui.viewer import compute as C  # noqa: E402
from hspicetool.gui.viewer import demo  # noqa: E402

TWO_PI = 2 * math.pi


def fn(name):
    return FUNCTIONS[name].fn


def _session_with(n_traces=3):
    s = M.Session()
    g = s.add_graph("sweep", "tran", xkey="time")
    ts = []
    for k in range(n_traces):
        t = M.Trace(dataset="tt_27", analysis="tran", source="v(n%d)" % k)
        s.add_trace(g, t, "new")
        ts.append(t)
    return s, g, ts


class ModelTest(unittest.TestCase):
    def test_add_remove_move_and_slots(self):
        s, g, ts = _session_with(3)
        self.assertEqual([t.slots for t in ts], [[0], [1], [2]])
        self.assertEqual(len(g.strips), 3)
        s.remove_trace(ts[1].id)                         # its strip disappears, slot 1 becomes free
        self.assertEqual(len(g.strips), 2)
        t4 = M.Trace(dataset="tt_27", analysis="tran", source="v(x)")
        s.add_trace(g, t4, "active")
        self.assertEqual(t4.slots, [1], "lowest free slot is reused")
        self.assertEqual(g.strip_of(t4.id), g.active)
        idx = s.move_trace(t4.id, "new")
        self.assertEqual(idx, len(g.strips) - 1)
        self.assertEqual(g.strips[idx].traces, [t4])
        s.move_trace(t4.id, 0)
        self.assertEqual(g.strip_of(t4.id), 0)
        self.assertEqual(len(g.strips), 2, "the emptied strip is removed")
        with self.assertRaises(ValueError):
            s.move_trace(t4.id, 7)

    def test_dashes_beyond_eight(self):
        self.assertEqual([M.slot_dash(k) for k in (0, 7, 8, 15, 16, 23)],
                         ["solid", "solid", "dashed", "dashed", "dotted", "dotted"])
        s, g, ts = _session_with(10)
        self.assertEqual(ts[9].slots, [9])

    def test_family_slots_and_run_colour(self):
        s, g, ts = _session_with(1)
        fam = M.Trace(dataset="tt_27", analysis="tran", source="v(f)")
        s.add_trace(g, fam, "new")
        s.set_slot_count(fam, 4)
        self.assertEqual(fam.slots, [1, 2, 3, 4])
        t = M.Trace(dataset="x", analysis="tran", source="v(z)")
        s.add_trace(g, t, "new")
        self.assertEqual(t.slots, [5])
        s.note_runs(["r0", "r1", "r2"])
        rc = M.Trace(dataset="r2", analysis="tran", source="v(z)", run_color=True)
        s.add_trace(g, rc, "new")
        self.assertEqual(rc.slots, [s.run_slot("r2")])
        self.assertEqual(s.run_slot("r2"), 2)

    def test_merge_split(self):
        s, g, ts = _session_with(3)
        s.merge_strip(g, 2, -1)
        self.assertEqual(len(g.strips), 2)
        self.assertEqual([t.id for t in g.strips[1].traces], [ts[1].id, ts[2].id])
        s.merge_strip(g, 0, 1)
        self.assertEqual(len(g.strips), 1)
        self.assertEqual([t.id for t in g.strips[0].traces], [ts[0].id, ts[1].id, ts[2].id])
        s.split_all(g)
        self.assertEqual(len(g.strips), 3)
        s.merge_all(g)
        self.assertEqual(len(g.strips), 1)
        self.assertEqual(s.merge_strip(g, 0, -1), -1)

    def test_solo(self):
        s, g, ts = _session_with(1)
        a, b = M.Trace(source="a"), M.Trace(source="b")
        s.add_trace(g, a, 0)
        s.add_trace(g, b, 0)
        s.solo(a.id)
        self.assertEqual([t.visible for t in g.strips[0].traces], [False, True, False])
        s.solo(a.id)
        self.assertTrue(all(t.visible for t in g.strips[0].traces))

    def test_session_round_trip(self):
        s, g, ts = _session_with(3)
        ts[0].mode = "phase"
        ts[1].members = [0, 3, 5]
        ts[1].envelope = True
        ts[2].name = "out 'quoted' ü"
        ts[2].x_source = "v(in)"
        g.strips[0].logy = True
        g.strips[1].hcursors = [0.1, 0.9]
        g.xrange = [1e-9, 5e-9]
        s.set_cursor("time", "A", 2e-9)
        s.set_cursor("time", "B", 3e-9)
        s.add_measurement("bw(v(out))", "ac", label="BW", tooltip="tip", unit="Hz")
        s.hidden_runs = ["ss_125"]
        s.specs = {"gain": [40.0, None, "dB"]}
        g2 = s.add_graph("eye", "tran", "Eye", "eye", params={"period": 1e-9, "nui": 2})
        s.add_trace(g2, M.Trace(dataset="serdes", analysis="tran", source="v(rx)", opts={"k": 1}), "new")
        d1 = s.state()
        text = json.dumps(d1)
        s2 = M.Session.from_state(json.loads(text))
        d2 = s2.state()
        self.assertEqual(d1, d2)
        nid = s2.new_id("t")
        self.assertNotIn(nid, [t["id"] for gd in d1["graphs"] for sd in gd["strips"] for t in sd["traces"]])

    def test_restore_tolerant(self):
        bad = {"graphs": [{"kind": "nonsense", "strips": [{"traces": [{"source": "v(a)", "mode": "weird",
                                                                        "slots": ["x", 2]}, "junk", {}]}]},
                          "junk"], "cursors": {"time": {"A": "nan?", "B": 1e-9}}, "measurements": [{}, {"expr": "1"}],
               "active_graph": 99, "unknown": 1}
        s = M.Session.from_state(bad)
        self.assertEqual(len(s.graphs), 1)
        t = s.graphs[0].traces()[0]
        self.assertEqual((t.mode, t.slots), ("db20", [2]))
        self.assertEqual(s.cursors["time"], {"A": None, "B": 1e-9})
        self.assertEqual(len(s.measurements), 1)
        self.assertEqual(s.active_graph, 0)
        self.assertEqual(M.Session.from_state(None).graphs, [])

    def test_zoom_history(self):
        g = M.Graph("g1")
        for k in range(60):
            g.push_zoom({"x": [k, k + 1], "y": {}})
        n, pos = g.zoom_depth()
        self.assertEqual((n, pos), (M.ZOOM_STEPS, M.ZOOM_STEPS - 1))
        self.assertEqual(g.prev_zoom()["x"], [58, 59])
        self.assertEqual(g.prev_zoom()["x"], [57, 58])
        self.assertEqual(g.next_zoom()["x"], [58, 59])
        g.push_zoom({"x": [100, 101], "y": {}})              # drops the redo tail
        self.assertIsNone(g.next_zoom())
        self.assertEqual(g.prev_zoom()["x"], [58, 59])
        g.push_zoom({"x": [58, 59], "y": {}})                # same view: not recorded twice
        for _ in range(100):
            v = g.prev_zoom()
            if v is None:
                break
        self.assertIsNone(g.prev_zoom())

    def test_rebinding_after_reload(self):
        """A trace keeps its (dataset, analysis, source): after the re-simulated data drop one signal and add one,
        the dropped one evaluates as missing, the new one becomes available, the others follow the new values."""
        ctx = C.DataContext(demo.demo_datasets(0, mc=False))
        keep = M.Trace(dataset="tt_27", analysis="tran", source="v(out)")
        gone = M.Trace(dataset="tt_27", analysis="tran", source="v(x1.n3)")
        new = M.Trace(dataset="tt_27", analysis="tran", source="v(new)")
        self.assertEqual(C.evaluate_trace(keep, ctx).status, "ok")
        self.assertEqual(C.evaluate_trace(gone, ctx).status, "ok")
        self.assertEqual(C.evaluate_trace(new, ctx).status, "missing")
        y0 = C.value_at(C.evaluate_trace(keep, ctx).curves[0], 30e-9)
        ctx.set(demo.demo_datasets(1, mc=False))
        self.assertEqual(C.evaluate_trace(gone, ctx).status, "missing")
        self.assertEqual(C.evaluate_trace(new, ctx).status, "ok")
        r = C.evaluate_trace(keep, ctx)
        y1 = C.value_at(r.curves[0], 30e-9)
        tau1 = demo.CORNERS[0][2] * 1.2
        self.assertAlmostEqual(y1, float(demo.rc_step(30e-9, tau1)), delta=2e-3)
        self.assertNotAlmostEqual(y0, y1, places=3)
        cat = C.catalog(ctx)
        self.assertIn("v(new)", cat["tt_27"]["tran"])
        self.assertNotIn("v(x1.n3)", cat["tt_27"]["tran"])
        self.assertEqual(C.evaluate_trace(M.Trace(dataset="nope", analysis="tran", source="v(out)"), ctx).status,
                         "pending")

    def test_duplicate_labels(self):
        ctx = C.DataContext([Dataset("run"), Dataset("run"), Dataset("run")])
        self.assertEqual(ctx.labels(), ["run", "run #2", "run #3"])


class ComputeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = C.DataContext(demo.demo_datasets(0, mc=False))

    def curve(self, run, an, sig, mode="db20", members=None):
        r = C.evaluate_trace(M.Trace(dataset=run, analysis=an, source=sig, mode=mode, members=members), self.ctx)
        self.assertEqual(r.status, "ok", r.message)
        return r

    def test_value_at_and_window_stats(self):
        c = self.curve("tt_27", "tran", "v(sin)").curves[0]
        for t in (3.3e-9, 17.77e-9, 101.1e-9):
            self.assertAlmostEqual(C.value_at(c, t), 0.5 * math.sin(TWO_PI * demo.F_SIN * t), delta=2e-4)
        self.assertTrue(math.isnan(C.value_at(c, -1.0)))
        x0, x1 = 20e-9, 180e-9                             # four periods of 25 MHz
        st = C.window_stats(c, x0, x1, time_domain=True)
        w = Waveform(c.x, c.y, unit="V", xname="time", xunit="s")
        cl = fn("clip")(w, x0, x1)
        for key, f in (("min", "ymin"), ("max", "ymax"), ("pp", "pp"), ("mean", "average"), ("rms", "rms")):
            self.assertEqual(st[key], float(fn(f)(cl)), key)
        self.assertAlmostEqual(st["rms"], 0.5 / math.sqrt(2), delta=1e-4)
        self.assertAlmostEqual(st["mean"], 0.0, delta=1e-4)
        self.assertIsNone(C.window_stats(c, 1.0, 2.0))

    def test_complex_modes(self):
        f = 1e5
        h = complex(demo.ac_two_pole(f, demo.CORNERS[0][3]))
        vals = {}
        for m in ("db20", "mag", "phase", "real", "imag"):
            vals[m] = C.value_at(self.curve("tt_27", "ac", "v(out)", m).curves[0], f, logx=False)
        self.assertAlmostEqual(vals["db20"], 20 * math.log10(abs(h)), delta=0.05)
        self.assertAlmostEqual(vals["mag"], abs(h), delta=0.01 * abs(h))
        self.assertAlmostEqual(vals["phase"], math.degrees(math.atan2(h.imag, h.real)), delta=0.5)
        self.assertAlmostEqual(vals["real"], h.real, delta=0.01 * abs(h))
        self.assertAlmostEqual(vals["imag"], h.imag, delta=0.01 * abs(h))
        gd = self.curve("tt_27", "ac", "v(out)", "gd").curves[0]
        self.assertEqual(gd.unit, "s")

    def test_bw_vs_temperature(self):
        rows = C.evaluate_measure("bw(v(out))", self.ctx, "ac", ["temp_sweep"])
        x, y, xname, xunit = C.plot_vs_sweep(rows, False)
        self.assertEqual((xname, len(x)), ("temp", 31))
        ref = np.array([demo.bw3_of_temp(T) for T in x])
        self.assertLess(float(np.max(np.abs(y / ref - 1))), 2e-3)

    def test_histogram_yield(self):
        v = demo.monte_carlo(n=500, npts=10).scalars["offset"]
        edges, counts = C.histogram(v)
        self.assertEqual(int(counts.sum()), 500)
        self.assertEqual(len(counts), C.fd_bins(v))
        lo, hi = -2e-3, 3e-3
        direct = np.count_nonzero((v >= lo) & (v <= hi)) / 500.0
        self.assertEqual(C.yield_of(v, lo, hi), direct)
        vv = list(v[:10]) + [float("nan")]
        self.assertAlmostEqual(C.yield_of(vv, -1, 1), 10 / 11.0)
        s = C.summary(vv)
        self.assertEqual((s["n"], s["failed"]), (10, 1))
        self.assertAlmostEqual(s["std"], float(np.std(v[:10], ddof=1)))
        self.assertEqual(C.fd_bins([1.0, 1.0, 1.0]), 1)
        self.assertEqual(int(C.histogram([])[1].sum()), 0)

    def test_spectrum_thd(self):
        w = self.ctx.table("adc_test", "tran").wave("v(adc)")
        info = C.spectrum(w)
        self.assertLess(abs(info["thd_db"] - demo.adc_thd_db()), 0.1)
        self.assertAlmostEqual(info["f0"], demo.ADC_K0 * demo.ADC_FS / demo.ADC_N, delta=1.0)
        self.assertAlmostEqual(info["amp"], demo.ADC_A[0], delta=1e-4)
        h2 = info["harmonics"][0]
        self.assertAlmostEqual(h2[1], 2 * info["f0"], delta=1.0)
        self.assertAlmostEqual(20 * math.log10(h2[2] / info["amp"]), -60.0, delta=0.1)

    def test_eye(self):
        w = self.ctx.table("serdes", "tran").wave("v(rx)")
        t, v, n = C.eye_fold(w.x, w.y, demo.UI, 0.0, 1)
        self.assertEqual(n, demo.EYE_BITS)
        self.assertEqual(int(np.count_nonzero(np.isnan(v))), n - 1)
        t2, v2, n2 = C.eye_fold(w.x, w.y, demo.UI, 0.0, 2)
        self.assertEqual(n2, demo.EYE_BITS // 2)
        m = C.eye_metrics(w.x, w.y, demo.UI, 0.0, 0.6)
        self.assertAlmostEqual(m["height"], 0.8, delta=1e-6)          # full swing at the eye centre
        self.assertLess(m["jitter_pp"], 2 * demo.EYE_SJ + 1e-12)
        self.assertGreater(m["width"], demo.UI - 2 * demo.EYE_SJ - 1e-12)
        self.assertEqual(C.eye_fold([0, 1], [0, 1], 5.0)[2], 0)

    def test_smith_series_rl(self):
        g = self.ctx.table("load_rl", "sparam").wave("s11")
        for i in (0, 50, 198):
            z = complex(C.gamma_to_z(g.y[i], 50.0))
            kind, val = C.series_equiv(z, g.x[i])
            self.assertAlmostEqual(z.real, demo.R_LOAD, delta=1e-9)
            self.assertEqual(kind, "L")
            self.assertAlmostEqual(val, demo.L_LOAD, delta=1e-18)
        z = complex(C.gamma_to_z((25 - 1j / (TWO_PI * 1e9 * 1e-12) - 50) / (25 - 1j / (TWO_PI * 1e9 * 1e-12) + 50)))
        self.assertEqual(C.series_equiv(z, 1e9)[0], "C")
        self.assertAlmostEqual(C.series_equiv(z, 1e9)[1], 1e-12, delta=1e-21)

    def test_smith_grid_inside_unit_circle(self):
        lines, labels = C.smith_grid()
        for x, y in lines:
            r = np.hypot(x, y)
            self.assertTrue(np.all(r[np.isfinite(r)] <= 1 + 1e-6))
        self.assertIn(("1", 0.0, 0.0), [(t, round(a, 12), round(b, 12)) for t, a, b in labels])

    def test_member_selection(self):
        self.assertEqual(C.parse_indices("0, 3, 5-7, 99", 10), [0, 3, 5, 6, 7])
        with self.assertRaises(ValueError):
            C.parse_indices("a", 5)
        self.assertEqual(C.select_by_values("27, 85", [-40.0, 27.0, 85.0]), [1, 2])
        self.assertEqual(C.select_by_values("0..50", [-40.0, 27.0, 85.0]), [1])
        with self.assertRaises(ValueError):
            C.select_by_values("26", [27.0])

    def test_hb_reconstruction(self):
        r = C.evaluate_trace(M.Trace(dataset="pa_hb", analysis="hb", source="v(out)", kind="recon", members=[6]),
                             self.ctx)
        c = r.curves[0]
        self.assertEqual((c.xname, c.xunit), ("time", "s"))
        self.assertAlmostEqual(c.x[-1], 2.0 / demo.HB_F1, delta=1e-21)
        a = demo.hb_harmonics(demo.HB_PIN[6])
        k = np.arange(a.size)
        exact = np.real(np.exp(1j * TWO_PI * demo.HB_F1 * np.outer(c.x, k)) @ a)
        self.assertLess(float(np.max(np.abs(c.y - exact))), 1e-12)                       # the formula
        self.assertLess(float(np.max(np.abs(c.y - demo.hb_wave(c.x, demo.HB_PIN[6])))), 0.03)   # 15 harmonics

    def test_harmonic_vs_sweep(self):
        t = M.Trace(dataset="pa_hb", analysis="hb", source="v(out)", kind="harmonic", opts={"index": 1}, mode="db20")
        r = C.evaluate_trace(t, self.ctx)
        c = r.curves[0]
        self.assertEqual(list(c.x), demo.HB_PIN)
        ref = [20 * math.log10(abs(demo.hb_harmonics(p)[1])) for p in demo.HB_PIN]
        self.assertLess(float(np.max(np.abs(c.y - ref))), 1e-9)
        self.assertAlmostEqual(c.y[0], 20 * math.log10(demo.hb_amp(-20.0)), delta=1e-6)   # below clipping: linear
        t.mode = "dbm"
        t.source = "p(out)"
        c = C.evaluate_trace(t, self.ctx).curves[0]
        self.assertAlmostEqual(c.y[0], -20.0, delta=1e-6)                                # input power -20 dBm
        self.assertEqual(c.unit, "dBm")

    def _pn_ctx(self, L):
        f = np.logspace(3, 7, 41)
        t = ResultTable.from_arrays("pn", "hertz", "Hz", f, {"phnoise": L(f)}, units={"phnoise": "dBc/Hz"})
        return C.DataContext([Dataset("vco", None, [t], {"carrier": 1e9})]), t

    def test_jitter_closed_forms(self):
        f0, f1, f2 = 1e9, 1e4, 1e6
        _, t = self._pn_ctx(lambda f: np.full(f.size, -120.0))
        v = evaluate(C.jitter_expression("phnoise", f1, f2, f0), table_resolver(t))
        ref = math.sqrt(2 * 10 ** (-12.0) * (f2 - f1)) / (TWO_PI * f0)
        self.assertAlmostEqual(v / ref, 1.0, delta=1e-9)
        K = 10 ** (-100 / 10.0) * (1e5) ** 2                                      # -100 dBc/Hz at 100 kHz
        _, t = self._pn_ctx(lambda f: 10 * np.log10(K / f ** 2))
        v = evaluate(C.jitter_expression("phnoise", f1, f2, f0), table_resolver(t))
        ref = math.sqrt(2 * K * (1 / f1 - 1 / f2)) / (TWO_PI * f0)
        self.assertAlmostEqual(v / ref, 1.0, delta=1e-9)

    def test_units_and_axis_titles(self):
        self.assertEqual(C.infer_unit("phnoise"), "dBc/Hz")
        self.assertEqual(C.infer_unit("nf"), "dB")
        self.assertEqual(C.infer_unit("p(out)"), "W")
        self.assertEqual(C.infer_unit("x", "V"), "V")
        self.assertEqual(C.axis_title(["V"], 3e-3), ("voltage (mV)", 1e-3))
        self.assertEqual(C.axis_title(["s"], 2e-7), ("time (ns)", 1e-9))
        self.assertEqual(C.axis_title(["V", "A"], 1.0)[0], "mixed units: V, A")
        self.assertEqual(C.axis_title(["dBc/Hz"], 100.0), ("phase noise (dBc/Hz)", 1.0))
        self.assertEqual(C.axis_title([""], 5.0, "temp")[0], "temp")
        self.assertEqual(M.graph_title("tran#1"), "Transient #1")

    def test_measure_matrix(self):
        ctx = C.DataContext(demo.demo_datasets(0, mc=False)[:3] + [demo.monte_carlo(n=50, npts=10)])
        runs, rows, mc = C.measure_matrix(ctx, dict((k, list(v)) for k, v in demo.SPECS.items()))
        names = [r["name"] for r in rows]
        self.assertIn("gain_db", names)
        iq = rows[names.index("iq")]
        self.assertEqual(iq["status"][:3], [True, False, False])              # ss fails, ff failed (None)
        self.assertIsNone(iq["values"][2])
        self.assertEqual(sorted(m["name"] for m in mc), ["offset", "tdelay"])
        off = [m for m in mc if m["name"] == "offset"][0]
        v = off["values"]
        self.assertEqual(off["yield"], np.count_nonzero((v >= -5e-3) & (v <= 5e-3)) / v.size)

    def test_single_point_nan_and_empty(self):
        t = ResultTable.from_arrays("tran", "time", "s", [1e-9], {"v(a)": [0.5]})
        nan = ResultTable.from_arrays("dc", "v", "V", [0, 1, 2, 3], {"v(b)": [0, np.nan, np.inf, 1]})
        empty = ResultTable("ac", "hertz", "Hz", ["v(c)"])
        ctx = C.DataContext([Dataset("odd", None, [t, nan, empty], {})])
        r = C.evaluate_trace(M.Trace(dataset="odd", analysis="tran", source="v(a)"), ctx)
        self.assertEqual((r.status, r.curves[0].x.size), ("ok", 1))
        self.assertEqual(C.value_at(r.curves[0], 1e-9), 0.5)
        r = C.evaluate_trace(M.Trace(dataset="odd", analysis="dc", source="v(b)"), ctx)
        st = C.window_stats(r.curves[0], 0, 3)
        self.assertEqual((st["min"], st["max"]), (0.0, 1.0))
        self.assertEqual(C.evaluate_trace(M.Trace(dataset="odd", analysis="ac", source="v(c)"), ctx).status, "missing")
        r = C.evaluate_trace(M.Trace(dataset="odd", analysis="tran", source="ymax(v(a))", kind="expr"), ctx)
        self.assertEqual(r.status, "error")


class TwoPortNoiseTest(unittest.TestCase):
    """.LIN noisecalc=1 data: power ratios in dB10, values against the bias sweep, LNA summary, noise circles."""

    @classmethod
    def setUpClass(cls):
        cls.ctx = C.DataContext([demo.lna_bias(), demo.lna_freq(), demo.hb_table()])

    def test_power_ratio_rule_and_db10(self):
        for n in ("nfmin", "NF", "g_as", "g_max", "g_msg", "g_tumax", "g_u"):
            self.assertTrue(C.power_ratio(n, "ac"), n)
            self.assertTrue(C.power_ratio(n, "ac@points"), n)
        for n, a in (("nf", "hbnoise"), ("nf", "pn"), ("ssnf", "ac"), ("nf", "snpn"), ("rn", "ac"),
                     ("s21(db)", "ac"), ("nf", "hblin")):
            self.assertFalse(C.power_ratio(n, a), (n, a))
        self.assertEqual(C.infer_unit("nf", "", "hbnoise"), "dB")      # HB/SN noise figures stay dB
        self.assertEqual(C.infer_unit("nfmin", "", "ac"), "")
        w = Waveform([1.0, 2.0], [2.0, 4.0], name="nfmin")
        d = C.display_wave(w, "db10")
        np.testing.assert_allclose(d.y, [3.0102999566398120, 6.0205999132796240], rtol=0, atol=1e-12)
        self.assertEqual(d.unit, "dB")
        np.testing.assert_array_equal(C.display_wave(w, "ratio").y, [2.0, 4.0])
        self.assertAlmostEqual(evaluate("db10(2)", table_resolver(self.ctx.table("lna_bias", "ac"), 0)),
                               3.0102999566, places=9)

    def test_values_against_bias(self):
        tab = self.ctx.table("lna_bias", "ac")
        self.assertTrue(C.single_point_members(tab))
        self.assertFalse(C.single_point_members(self.ctx.table("lna_freq", "ac")))
        pts = self.ctx.table("lna_bias", "ac@points")
        self.assertEqual((pts.xname, pts.n_members()), ("vg", 1))
        np.testing.assert_allclose(pts.x(0), demo.LNA_VG)
        r = C.evaluate_trace(M.Trace(dataset="lna_bias", analysis="ac@points", source="nfmin", mode="db10"), self.ctx)
        self.assertEqual(r.status, "ok", r.message)
        c = r.curves[0]
        ref = 10 * np.log10(demo.lna_noise(np.array(demo.LNA_VG), demo.LNA_F0)["nfmin"])
        np.testing.assert_allclose(c.y, ref, rtol=0, atol=1e-12)
        self.assertEqual(c.unit, "dB")
        self.assertAlmostEqual(float(c.x[int(np.argmin(c.y))]), demo.LNA_VG_OPT, places=9)   # planted minimum
        res = table_resolver(pts, 0)
        self.assertAlmostEqual(evaluate("xmin(nfmin)", res), demo.LNA_VG_OPT, places=9)
        self.assertAlmostEqual(evaluate("db10(ymin(nfmin))", res), 0.45, places=9)
        # several frequencies per member: value at one frequency against the bias
        at = self.ctx.table("lna_freq", "ac@at=2400000000.0")
        np.testing.assert_allclose(at.x(0), demo.LNA_VG_COARSE)
        np.testing.assert_allclose(at.wave("gamma_opt", 0).y,
                                   demo.lna_noise(np.array(demo.LNA_VG_COARSE), demo.LNA_F0)["gamma_opt"], atol=1e-12)
        self.assertIsNone(self.ctx.table("lna_freq", "ac@points"))      # not single-point: no derived table

    def test_lna_summary(self):
        s = C.lna_summary(self.ctx.table("lna_bias", "ac"))
        z = demo.lna_noise(demo.LNA_VG_OPT, demo.LNA_F0)
        gopt = complex(z["gamma_opt"])
        f_gs0 = 10 ** 0.045 + 4 * (8.0 / 50.0) * abs(gopt) ** 2 / abs(1 + gopt) ** 2   # NF(Γs = 0), independent
        self.assertAlmostEqual(s["nfmin_db"], 0.45, places=9)
        self.assertAlmostEqual(s["at"], demo.LNA_VG_OPT, places=9)
        self.assertEqual((s["at_name"], s["at_unit"]), ("vg", "V"))      # the demo table marks vg as a V source
        self.assertAlmostEqual(s["nf_db"], 10 * math.log10(f_gs0), places=9)
        self.assertAlmostEqual(s["rn"], 8.0, places=9)
        self.assertAlmostEqual(s["gopt_mag"], 0.55, places=9)
        s2 = C.lna_summary(self.ctx.table("lna_freq", "ac"))             # min over members and frequencies
        self.assertAlmostEqual(s2["nfmin_db"], 0.45 + 0.15 * (1e9 / demo.LNA_F0 - 1), places=9)
        self.assertAlmostEqual(s2["at"], demo.LNA_VG_OPT, places=9)
        self.assertAlmostEqual(s2["freq"], 1e9)
        rows = C.evaluate_measure("lna:nfmin_db", self.ctx, "ac", ["lna_bias", "lna_freq"])
        self.assertEqual([r.run for r in rows], ["lna_bias", "lna_freq"])
        self.assertAlmostEqual(rows[0].value, 0.45, places=9)
        self.assertEqual(rows[0].unit, "dB")
        bad = C.evaluate_measure("lna:nfmin_db", self.ctx, "hb", ["pa_hb"])
        self.assertIn("nfmin", bad[0].error)

    def test_noise_circles(self):
        fmin, rn, gopt = 10 ** 0.045, 8.0 / 50.0, 0.55 * np.exp(1j * np.radians(35.0))
        self.assertAlmostEqual(float(C.noise_factor(gopt, fmin, rn, gopt)), fmin, places=14)
        circles = C.noise_circles(fmin, rn, gopt, (0.25, 0.5, 1.0, 2.0))
        self.assertEqual([c[0] for c in circles], [0.25, 0.5, 1.0, 2.0])
        for lv, fi, c, r, pts in circles:
            self.assertAlmostEqual(fi, fmin * 10 ** (lv / 10.0), places=14)
            self.assertTrue(np.all(np.abs(pts) < 1.0))                   # inside the unit circle (passive source)
            F = C.noise_factor(pts, fmin, rn, gopt)
            self.assertLess(float(np.max(np.abs(F - fi))), 1e-9, lv)
        # brute force: on a grid, the points with F < F_i are exactly those inside circle i
        g = np.linspace(-0.95, 0.95, 161)
        gs = (g[:, None] + 1j * g[None, :]).ravel()
        gs = gs[np.abs(gs) < 0.95]
        F = C.noise_factor(gs, fmin, rn, gopt)
        for lv, fi, c, r, _ in circles:
            inside = np.abs(gs - c) < r
            sel = np.abs(np.abs(gs - c) - r) > 1e-6
            np.testing.assert_array_equal((F < fi)[sel], inside[sel])
        self.assertEqual(C.noise_circles(fmin, 0.0, gopt), [])


class UnitsTitlesSpecs(unittest.TestCase):
    def test_unitless_axis_and_values(self):
        self.assertEqual(C.axis_title([""], 0.9, "vg"), ("vg", 1.0))           # not 'vg (m)' with ticks 300 … 900
        self.assertEqual(C.axis_title([], 0.9), ("", 1.0))
        self.assertEqual(C.axis_title(["V"], 0.9, "vg"), ("voltage (mV)", 1e-3))
        self.assertEqual(C.fmt(0.55), "0.55")
        self.assertEqual(C.fmt(0.55, "V"), "550 mV")
        self.assertEqual(C.MeasureRow("r", None, "", None, None, value=0.55, unit="").text(), "0.55")

    def test_strip_titles(self):
        self.assertEqual(C.strip_title(["nfmin", "NF"], ["dB"]), "noise figure (dB)")
        self.assertEqual(C.strip_title(["ssnf", "dsnf"], ["dB"]), "noise figure (dB)")
        self.assertEqual(C.strip_title(["s21(db)", "g_as"], ["dB"]), "gain (dB)")
        self.assertEqual(C.strip_title(["s(2,1)", "G_MAX", "g_u", "g_msg", "g_tumax"], ["dB"]), "gain (dB)")
        self.assertIsNone(C.strip_title(["s11(db)", "g_as"], ["dB"]))           # a reflection is not a gain
        self.assertIsNone(C.strip_title(["nfmin", "g_as"], ["dB"]))             # mixed: the unit rule
        self.assertIsNone(C.strip_title(["nfmin"], [""]))                       # shown as a ratio, not in dB
        self.assertIsNone(C.strip_title(["nfmin", ""], ["dB"]))                 # an X-Y or other trace
        self.assertIsNone(C.strip_title([], []))

    def test_spec_status_is_check_spec(self):
        from hspicetool.results.collect import check_spec
        want = {"pass": True, "fail": False, "n/a": None}
        for v in (None, float("nan"), 0.5, 2.0, -1.0):
            for lo, hi in ((None, None), (0.0, 1.0), (None, 1.0), (0.0, None)):
                self.assertIs(C.spec_status(v, lo, hi), want[check_spec(v, lo, hi)], (v, lo, hi))
        self.assertIs(C.spec_status(None, 0.0, None), False)                    # failed measure with a limit
        self.assertIsNone(C.spec_status(None, None, None))                      # no limit: n/a

    def test_sweep_unit_of_a_table(self):
        tab = ResultTable.from_arrays("ac", "hertz", "Hz", None, None, sweep_name="vg", sweep_values=[0.5, 0.6],
                                      blocks=[(np.array([2.4e9]), {"nfmin": np.array([1.2])}),
                                              (np.array([2.4e9]), {"nfmin": np.array([1.1])})])
        self.assertEqual(C.table_sweep_unit(tab), "")
        self.assertEqual(C.derived_table(tab, "points").xunit, "")
        tab.sweep_unit = "V"                                                   # set by results.collect from the deck
        self.assertEqual(C.table_sweep_unit(tab), "V")
        self.assertEqual(C.derived_table(tab, "points").xunit, "V")
        s = C.lna_summary(tab)
        self.assertEqual((s["at"], s["at_unit"]), (0.6, "V"))
        tab.sweep_unit, tab.sweep_name = "", "TEMP"
        self.assertEqual(C.table_sweep_unit(tab), "°C")


if __name__ == "__main__":
    unittest.main()
