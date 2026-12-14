"""GUI tests of the waveform viewer, offscreen, on the closed-form demo data (no simulator, no design data).

Run: PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 -m unittest tests.test_viewer_gui -v
The tests assert on the model and on computed values, not on pixels. Qt messages, uncaught exceptions in
slots and Python warnings are collected for the whole run and must be empty (last test). Two performance
numbers are printed (8 × 1 M point redraw, 500-member Monte Carlo family).
"""
import io
import json
import math
import os
import sys
import tempfile
import time
import unittest
import warnings

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYQTGRAPH_QT_LIB", "PyQt5")

try:
    import pyqtgraph as pg
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets
    HAVE_QT = True
except Exception as _e:                                  # no Qt binding: every GUI test is skipped
    HAVE_QT = False
    _QT_ERROR = str(_e)

TWO_PI = 2 * math.pi
PROBLEMS = []                    # Qt warnings, uncaught exceptions, Python warnings
IGNORED_QT = ("propagateSizeHints",)     # the offscreen platform plugin reports this for every shown window
APP = None


def setUpModule():
    global APP
    if not HAVE_QT:
        return

    def handler(mode, ctx, msg):
        if not any(s in msg for s in IGNORED_QT):
            PROBLEMS.append("Qt: %s" % msg)
    QtCore.qInstallMessageHandler(handler)

    def hook(tp, val, tb):
        import traceback
        PROBLEMS.append("exception: " + "".join(traceback.format_exception(tp, val, tb)))
    sys.excepthook = hook
    warnings.simplefilter("always")
    _orig = warnings.showwarning

    def show(message, category, filename, lineno, file=None, line=None):
        PROBLEMS.append("warning: %s:%d: %s" % (filename, lineno, message))
    warnings.showwarning = show
    APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from hspicetool.gui.viewer import style
    style.apply(APP, "dark", persist=False)
    style.configure_pyqtgraph()


def pump(n=3):
    for _ in range(n):
        APP.processEvents()


@unittest.skipUnless(HAVE_QT, "Qt not available")
class ViewerTestBase(unittest.TestCase):
    def setUp(self):
        from hspicetool.gui.viewer import WaveViewer
        from hspicetool.gui.viewer import demo, compute, model, style
        self.demo, self.C, self.M, self.style = demo, compute, model, style
        self.win = WaveViewer()
        self.win.resize(1500, 900)
        self.win.show()
        pump()

    def tearDown(self):
        self.win.runner.wait(5000)
        self.win.close()
        self.win.deleteLater()
        pump(5)
        import gc
        gc.collect()

    def view(self, g=None):
        g = g or self.win.current_graph()
        return self.win.views[g.id]

    def scene_pos(self, sw, x, y):
        v = sw.gview
        return sw.vb.mapViewToScene(QtCore.QPointF(v.vx(x), v.vy(sw.model, y)))


class PlotAndCursorTest(ViewerTestBase):
    def setUp(self):
        super(PlotAndCursorTest, self).setUp()
        self.src = self.win.open_demo(mc=False)
        pump()

    def test_browser_plotting(self):
        b = self.win.browser
        item = b.find_signal_item("tt_27", "tran", "v(out)")
        self.assertIsNotNone(item, "signal listed under its analysis after lazy expansion")
        b._double(item, 0)
        g = self.win.current_graph()
        self.assertEqual((g.kind, g.analysis, g.title), ("sweep", "tran", "Transient"))
        self.assertEqual([t.source for t in g.traces()], ["v(out)"])
        # hierarchical grouping: x1.x2. group node holds v(x1.x2.net5)
        it = b.find_signal_item("tt_27", "tran", "v(x1.x2.net5)")
        self.assertEqual(it.parent().text(0), "x1.x2.")
        # filter (glob, case-insensitive) and type toggles
        b.filter.setText("*NET*")
        b._refilter()
        shown = [i.data(0, 256)["name"] for i in b._iter_items() if isinstance(i.data(0, 256), dict)
                 and i.data(0, 256).get("type") == "signal" and not i.isHidden()]
        self.assertTrue(shown and all("net" in s for s in shown))
        b.filter.setText("")
        b._refilter()
        # drag payload onto a strip and onto the new-strip band
        v = self.view()
        payload = json.dumps([{"dataset": "tt_27", "analysis": "tran", "name": "v(in)"}])
        self.win.drop_signals(v, 0, payload)
        self.assertEqual(len(g.strips), 1)
        self.win.drop_signals(v, "new", payload)
        self.assertEqual(len(g.strips), 2)
        # multi-selection: two signals into one new strip
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(sin)"},
                               {"dataset": "tt_27", "analysis": "tran", "name": "i(vdd)"}], "new")
        self.assertEqual(len(g.strips), 3)
        self.assertEqual(self.view().strips[2].pi.getAxis("left").labelText, "mixed units: V, A")
        # Plot for All Runs: one trace per run with the run colour
        ts = self.win.plot_for_all_runs([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}])
        self.assertEqual(sorted(t.dataset for t in ts), ["ff_m40", "ss_125", "tt_27"])
        self.assertEqual([t.slots[0] for t in ts], [self.win.session.run_slot(t.dataset) for t in ts])
        # names with odd characters and an empty-state hint in a fresh graph
        self.assertTrue(self.view().empty.isHidden())

    def test_cursors_and_table(self):
        ts = self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(sin)"},
                                    {"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}], "new")
        v = self.view()
        v.fit()
        pump()
        xa, xb = 33.3e-9, 71.7e-9
        v.place_cursor("A", xa)
        v.place_cursor("B", xb)
        pump()
        s = self.win.session
        self.assertEqual((s.cursor("time", "A"), s.cursor("time", "B")), (xa, xb))
        self.assertIn("Δx 38.4 ns", v.header.text())
        self.assertIn("1/Δx 26.04", v.header.text())
        tau = self.demo.CORNERS[0][2]
        fsin = lambda t: 0.5 * math.sin(TWO_PI * self.demo.F_SIN * t)
        fout = lambda t: float(self.demo.rc_step(t, tau))
        tab = self.win.table
        for t, f in ((ts[0], fsin), (ts[1], fout)):
            c = self.win.result(v.graph, t).curves[0]
            vals = tab.values_for(t, c, None, xa, xb, v.view_x(), True, False)
            self.assertAlmostEqual(vals["A"], f(xa), delta=3e-4)       # linear interpolation on a 50 ps grid
            self.assertAlmostEqual(vals["B"], f(xb), delta=3e-4)
            self.assertAlmostEqual(vals["d"], f(xb) - f(xa), delta=6e-4)
            self.assertAlmostEqual(vals["slope"], (f(xb) - f(xa)) / (xb - xa), delta=6e-4 / (xb - xa))
        # statistics over the visible window equal wavemath on the clipped waveform
        v.set_view({"x": [20e-9, 180e-9], "y": {}})
        pump()
        x0, x1 = v.view_x()
        F = self.win.result(v.graph, ts[0]).curves[0]
        from hspicetool.wavemath import FUNCTIONS
        from hspicetool.results.dataset import Waveform
        cl = FUNCTIONS["clip"].fn(Waveform(F.x, F.y, unit="V", xname="time", xunit="s"), x0, x1)
        vals = tab.values_for(ts[0], F, None, None, None, (x0, x1), True, False)
        for key, fn in (("min", "ymin"), ("max", "ymax"), ("pp", "pp"), ("mean", "average"), ("rms", "rms")):
            self.assertEqual(vals[key], float(FUNCTIONS[fn].fn(cl)), key)
        self.assertAlmostEqual(vals["rms"], 0.5 / math.sqrt(2), delta=1e-3)
        tab.update_values()
        row = [r for r in tab._rows if r[1].id == ts[0].id][0][0]
        from hspicetool.gui.viewer.plotarea import eng
        self.assertEqual(row.text(11), eng(vals["mean"], "V", 5))
        self.assertEqual(row.text(12), eng(vals["rms"], "V", 5))
        self.assertEqual(len(tab.tsv().splitlines()), tab.tree.topLevelItemCount() + 1)
        # cursor drag through the line object moves the shared cursor
        sw = v.strips[0]
        sw.lines["A"].setValue(50e-9)
        pump()
        self.assertAlmostEqual(s.cursor("time", "A"), 50e-9, delta=1e-15)
        # hover: values at the mouse in the chips and the tooltip
        v.hover(sw, self.scene_pos(sw, 40e-9, 0.0))
        self.assertAlmostEqual(v.hover_x, 40e-9, delta=1e-9)
        self.assertTrue(sw.tip.isVisible())
        v.hover(None, None)
        # zoom history: box zoom, previous, next
        v.fit()
        v.zoom_box(sw, (v.vx(10e-9), v.vx(30e-9)), None)
        self.assertAlmostEqual(v.view_x()[0], 10e-9, delta=1e-15)
        v.prev_zoom()
        self.assertLess(v.view_x()[0], 1e-9)
        v.next_zoom()
        self.assertAlmostEqual(v.view_x()[0], 10e-9, delta=1e-15)
        v.zoom_to_cursors()
        self.assertLess(v.view_x()[0], 50e-9)
        v.clear_cursors()
        self.assertIsNone(s.cursor("time", "A"))
        # horizontal cursors
        v.toggle_hcursors(0)
        self.assertIn("Δy", v.header.text())

    def test_complex_modes(self):
        t = self.win.plot_signals([{"dataset": "tt_27", "analysis": "ac", "name": "v(out)"}], "new")[0]
        v = self.view()
        self.assertTrue(v.graph.logx, "AC graph starts with log x")
        p1 = self.demo.CORNERS[0][3]
        f = 2e4
        h = complex(self.demo.ac_two_pole(f, p1))
        expect = {"db20": 20 * math.log10(abs(h)), "mag": abs(h), "phase": math.degrees(math.atan2(h.imag, h.real)),
                  "real": h.real, "imag": h.imag}
        for m, ref in expect.items():
            self.win.set_mode(t.id, m)
            c = self.win.result(v.graph, t).curves[0]
            y = self.C.value_at(c, f, logx=True)
            self.assertAlmostEqual(y, ref, delta=0.01 * max(1.0, abs(ref)), msg=m)
            self.assertIn("[%s]" % self.M.MODE_LABELS[m], v.strips[0].chips[t.id].text)
        self.win.set_mode(t.id, "gd")
        self.assertEqual(self.win.result(v.graph, t).curves[0].unit, "s")
        # Bode: dB and phase strips
        t1, t2 = self.win.bode({"dataset": "tt_27", "analysis": "ac", "name": "v(out)"})
        self.assertEqual((t1.mode, t2.mode), ("db20", "phase"))
        # noise strips log y, dB quantities not
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "noise", "name": "onoise"}], "new")
        self.assertTrue(self.win.current_graph().strips[0].logy)
        # log axes ignore non-positive values (no warnings): log y on a strip with negative values
        tt = self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(sin)"}], "new")[0]
        v = self.view()
        v.set_logy(0, True)
        v.fit()
        pump()
        self.assertTrue(v.graph.strips[0].logy)

    def test_rf_views(self):
        g = self.win.rf_plot([{"dataset": "load_rl", "analysis": "sparam", "name": "s11"}], "smith")
        sv = self.view(g)
        tid = g.traces()[0].id
        for i in (0, 100, 198):
            r = sv.readout_at(tid, 0, i)
            self.assertAlmostEqual(r["z"].real, self.demo.R_LOAD, delta=1e-6)
            self.assertEqual(r["series"][0], "L")
            self.assertAlmostEqual(r["series"][1], self.demo.L_LOAD, delta=1e-15)
        sv.z0_edit.setText("25")
        sv._z0_changed()
        self.assertEqual(sv.z0(), 25.0)
        gp = self.win.rf_plot([{"dataset": "load_rl", "analysis": "sparam", "name": "s21"}], "polar")
        pv = self.view(gp)
        r = pv.readout_at(gp.traces()[0].id, 0, 0)
        self.assertAlmostEqual(r["mag"], abs(0.9 / (1 + 1j * 100e6 / 6e9)), delta=1e-9)
        go = self.win.sparam_overview("load_rl", "sparam")
        self.assertEqual(sorted(t.source for t in go.strips[-1].traces), ["s11", "s12", "s21", "s22"])

    def test_spectrum_and_eye(self):
        base = self.M.Trace(dataset="adc_test", analysis="tran", source="v(adc)")
        g = self.win.add_spectrum(base, {"window": "hann", "n": 0, "x1": None, "x2": None, "scale": "dBV"})
        sv = self.view(g)
        info = self.win.spectrum_info(g, g.traces()[0])
        self.assertLess(abs(info["thd_db"] - self.demo.adc_thd_db()), 0.1)
        self.assertTrue(sv.readout.isVisible())
        self.assertIn("THD", sv.readout.text())
        self.assertGreaterEqual(len(sv._marks), 3, "harmonic markers drawn")
        eb = self.M.Trace(dataset="serdes", analysis="tran", source="v(rx)")
        ge = self.win.add_eye(eb, {"period": self.demo.UI, "offset": 0.0, "nui": 1, "threshold": None})
        ev = self.view(ge)
        info = self.win.eye_info(ge, ge.traces()[0])
        self.assertEqual(info["segments"], self.demo.EYE_BITS)
        items = ev.strips[0].items[ge.traces()[0].id]
        self.assertEqual(len(items), 1, "all eye segments in one curve item")
        self.assertAlmostEqual(info["metrics"]["height"], 0.8, delta=1e-6)

    def test_hb_stems_reconstruction_and_sweep(self):
        t = self.win.plot_signals([{"dataset": "pa_hb", "analysis": "hb", "name": "v(out)"}], "new",
                                  members=[6])[0]
        v = self.view()
        self.assertTrue(v.graph.params.get("stem"))
        self.assertFalse(v.graph.logx)
        items = v.strips[0].items[t.id]
        self.assertEqual(len(items), 2, "stem lines + markers")
        xs, ys = items[0].getData()
        n = self.demo.HB_NH + 1
        self.assertEqual(xs.size, 3 * n)
        self.assertTrue(np.all(np.isnan(ys[2::3])))
        base = ys[0]
        self.assertTrue(np.all(ys[0::3] == base))
        # hover snaps to the harmonic and reports phase and index
        sw = v.strips[0]
        v.hover(sw, self.scene_pos(sw, 3.2e9, -20.0))
        self.assertEqual(v.hover_x, 3e9)
        self.assertIn("k = 3", sw.tip.toHtml())
        v.place_cursor("A", 2.1e9)
        self.assertEqual(self.win.session.cursor(v.graph.xkey, "A"), 2e9)
        # time reconstruction against the generating function
        g2 = self.win.reconstruct(t.id)
        tr = g2.traces()[0]
        c = self.win.result(g2, tr).curves[0]
        self.assertEqual(c.xunit, "s")
        err = float(np.max(np.abs(c.y - self.demo.hb_wave(c.x, self.demo.HB_PIN[6]))))
        self.assertLess(err, 0.03)
        # harmonic vs sweep (fundamental and 3rd)
        g3 = self.win.harmonic_vs_sweep(t.id, index=1, mode="db20")
        self.win.harmonic_vs_sweep(t.id, index=3, mode="db20")
        ts = g3.traces()
        self.assertEqual(len(ts), 2)
        for tr, k in zip(ts, (1, 3)):
            c = self.win.result(g3, tr).curves[0]
            ref = [20 * math.log10(abs(self.demo.hb_harmonics(p)[k])) for p in self.demo.HB_PIN]
            self.assertLess(float(np.max(np.abs(c.y - ref))), 1e-9)
            self.assertEqual(c.xname, "pin")

    def test_phase_noise_jitter(self):
        t = self.win.plot_signals([{"dataset": "vco_pn", "analysis": "pn", "name": "phnoise"}], "new")[0]
        v = self.view()
        self.assertTrue(v.graph.logx)
        self.assertFalse(v.graph.strips[0].logy, "dBc/Hz is drawn linear in dB")
        c = self.win.result(v.graph, t).curves[0]
        self.assertEqual(c.unit, "dBc/Hz")
        self.assertAlmostEqual(self.C.value_at(c, 1e6, logx=True), float(self.demo.pn_of(1e6)), delta=1e-9)
        f1, f2 = 1e4, 1e7
        v.place_cursor("A", f1)
        v.place_cursor("B", f2)
        self.assertEqual(self.win.carrier_of("vco_pn"), self.demo.PN_F0)
        idx = self.win.add_jitter(t, self.demo.PN_F0, f1, f2)
        rows = self.win._meas_rows[idx]
        A = 10 ** (self.demo.PN_L1M / 10.0) * 1e12
        fc = self.demo.PN_FC
        integral = A * ((1 / f1 - 1 / f2) + fc / 2.0 * (1 / f1 ** 2 - 1 / f2 ** 2))
        ref = math.sqrt(2 * integral) / (TWO_PI * self.demo.PN_F0)
        self.assertAlmostEqual(rows[0].value / ref, 1.0, delta=0.01)
        self.assertEqual(rows[0].unit, "s")
        top = self.win.measurements.tree.topLevelItem(0)
        self.assertIn("√", top.toolTip(0))
        self.assertTrue(top.text(0).startswith("jitter rms"))

    def test_text_files(self):
        d = tempfile.mkdtemp(prefix="viewer_text_", dir=os.environ.get("VIEWER_SCRATCH") or None)
        lis = os.path.join(d, "x.lis")
        with open(lis, "w") as fh:
            fh.write("title\n" + "line\n" * 20 + " **warning** something\n" + "line\n" * 5 + " **error** bad\nend\n")
        tv = self.win.open_text(lis)
        self.assertEqual(tv.next_marker(tv.ERR), 27)
        self.assertEqual(tv.next_marker(tv.WARN), 21)
        self.assertTrue(tv.find_next("bad"))
        big = os.path.join(d, "big.print0")
        with open(big, "w") as fh:
            row = "0123456789 " * 9 + "\n"
            for _ in range(60000):
                fh.write(row)
        tb = self.win.open_text(big)
        self.assertIn("showing the first and last 2 MB", tb.notice.text())
        for p in (lis, big):
            os.remove(p)
        os.rmdir(d)


class FamilyMeasureTest(ViewerTestBase):
    def test_family_bundle_one_item_and_timing(self):
        ds = self.demo.monte_carlo(n=500, npts=2000)
        self.win.open_datasets([ds], "mc")
        pump()
        t0 = time.perf_counter()
        t = self.win.plot_signals([{"dataset": "mc_tt", "analysis": "tran", "name": "v(out)"}], "new")[0]
        v = self.view()
        v.fit()
        v.splitter.grab()
        dt = time.perf_counter() - t0
        print("\nPERF Monte Carlo family 500 members x 2000 points plotted as one curve item: %.3f s" % dt)
        items = v.strips[0].items[t.id]
        sizes = [it.getData()[0].size for it in items if it.getData()[0] is not None]
        self.assertEqual(sorted(sizes)[-1], 500 * 2000 + 499, "one bundle item, NaN-separated")
        self.assertEqual(len([s for s in sizes if s > 2000]), 1)
        self.assertLess(dt, 0.5)
        # hover highlights one member and names it
        sw = v.strips[0]
        c7 = self.win.result(v.graph, t).curves[7]
        y7 = self.C.value_at(c7, 15e-9)
        v.hover(sw, self.scene_pos(sw, 15e-9, y7))
        k = v.highlighted[1]
        self.assertAlmostEqual(self.C.value_at(self.win.result(v.graph, t).curves[k], 15e-9), y7, delta=5e-3)
        self.assertIn("monte=", sw.tip.toHtml())
        # members dialog result: 5 members -> individual traces with their own slots
        self.win.apply_members(t.id, [0, 1, 2, 3, 4], envelope=False)
        self.assertEqual(len(t.slots), 5)
        self.assertEqual(len(v.strips[0].items[t.id]), 5)
        # envelope of the full family
        self.win.apply_members(t.id, None, envelope=True)
        env = self.win.envelope(v.graph, t)
        self.assertIsNotNone(env)
        # histogram of the Monte Carlo measure: counts sum to n, yield = direct count
        self.win.set_specs({"offset": (-3e-3, 3e-3, "V")})
        hv = self.win.histogram_scalar("mc_tt", "offset")
        self.assertEqual(int(hv.counts.sum()), 500)
        vals = ds.scalars["offset"]
        direct = np.count_nonzero((vals >= -3e-3) & (vals <= 3e-3)) / 500.0
        self.assertIn("yield   %.2f %%" % (100 * direct), hv.stats_label.text())
        cnt, cum = hv.readout_at(0.0)
        self.assertAlmostEqual(cum, 100.0 * np.count_nonzero(vals <= 0.0) / 500, delta=1e-9)
        hv.bins.setValue(7)
        self.assertEqual(len(hv.counts), 7)
        hv.scatter.setChecked(True)
        # Measures tab: Monte Carlo statistics row
        mv = self.win.measures_view
        mv.refresh()
        self.assertTrue(any(m["name"] == "offset" for m in mv.mc_rows))

    def test_plot_vs_sweep_bw_temperature(self):
        self.win.open_datasets([self.demo.temp_sweep()], "temp")
        pump()
        self.win.plot_signals([{"dataset": "temp_sweep", "analysis": "ac", "name": "v(out)"}], "new")
        self.assertEqual(self.win.evaluate_calc("bw(v(out))"), "scalar")
        self.assertTrue(self.win.btn_vs_sweep.isVisibleTo(self.win))
        idx = self.win.session.measurements.index({"expr": "bw(v(out))", "analysis": "ac"})
        g = self.win.plot_vs_sweep(idx)
        c = self.win.result(g, g.traces()[0]).curves[0]
        ref = np.array([self.demo.bw3_of_temp(T) for T in c.x])
        self.assertEqual(len(c.x), 31)
        self.assertLess(float(np.max(np.abs(c.y / ref - 1))), 2e-3)
        self.assertEqual(self.view(g).strips[0].pi.getAxis("bottom").labelText, "temperature (°C)")
        hv = self.win.histogram_of(idx)
        self.assertEqual(int(hv.counts.sum()), 31)
        # calculator: errors in red, waveform results become traces
        self.assertIsNone(self.win.evaluate_calc("bw(v(nothing))"))
        self.assertEqual(self.win.calc_msg.objectName(), "calcError")
        self.assertEqual(self.win.evaluate_calc("db20(v(out))"), "wave")

    def test_measures_tab_specs(self):
        self.win.open_demo(mc=False)
        self.win.set_specs(self.demo.SPECS)
        mv = self.win.measures_view
        heads = [mv.table.horizontalHeaderItem(k).text() for k in range(mv.table.columnCount())]
        r = [mv.table.item(i, 0).text() for i in range(mv.table.rowCount())].index("iq [A]")
        cells = dict((heads[j], mv.table.item(r, j).text()) for j in range(mv.table.columnCount()))
        self.assertTrue(cells["tt_27"].endswith("✓"))
        self.assertTrue(cells["ss_125"].endswith("✗"))
        self.assertTrue(cells["ff_m40"].startswith("failed"))
        self.assertEqual(cells["Status"], "fail ✗")
        bad = self.style.status_colors()[1]
        self.assertEqual(mv.table.item(r, heads.index("ss_125")).background().color().rgba(), bad.rgba())
        self.assertIn("iq", mv.csv_text())


class TwoPortNoiseGuiTest(ViewerTestBase):
    """.LIN noise data in the viewer: vs-bias plot, LNA summary, noise circles, vs sweep at a frequency."""

    def setUp(self):
        super(TwoPortNoiseGuiTest, self).setUp()
        self.win.open_datasets([self.demo.lna_bias(), self.demo.lna_freq()], "lna")
        pump()

    def test_double_click_plots_against_bias(self):
        b = self.win.browser
        item = b.find_signal_item("lna_bias", "ac", "nfmin")
        self.assertIsNotNone(item)
        b._double(item, 0)
        g = self.win.current_graph()
        self.assertEqual((g.kind, g.analysis, g.title), ("sweep", "ac@points", "AC vs vg"))
        self.assertFalse(g.logx)
        t = g.traces()[0]
        self.assertEqual(t.mode, "db10")
        c = self.win.result(g, t).curves[0]
        self.assertEqual(c.unit, "dB")
        self.assertAlmostEqual(float(c.x[int(np.argmin(c.y))]), self.demo.LNA_VG_OPT, places=9)
        self.assertIn("[dB10]", self.view(g).chip_text(t, self.win.result(g, t)))
        menu = QtWidgets.QMenu()
        self.win.trace_menu(menu, t.id)
        labels = [a.text() for a in menu.actions()]
        self.assertIn("dB10", labels)
        self.assertIn("Ratio", labels)
        self.win.set_mode(t.id, "ratio")
        c = self.win.result(g, t).curves[0]
        self.assertAlmostEqual(float(np.min(c.y)), 10 ** 0.045, places=12)
        self.assertEqual(self.win.evaluate_calc("xmin(nfmin)"), "scalar")       # calculator on NFmin(bias)
        rows = self.win.refresh_measurements(highlight=self.win._last_measure)
        self.assertAlmostEqual(rows[0].value, self.demo.LNA_VG_OPT, places=9)

    def test_lna_summary_action(self):
        g = self.win.lna_summary("lna_bias", "ac")
        self.assertEqual(g.analysis, "ac@points")
        self.assertEqual([[t.source for t in st.traces] for st in g.strips], [["nfmin", "nf"], ["s21(db)", "g_as"]])
        self.assertEqual([t.mode for st in g.strips for t in st.traces], ["db10", "db10", "db20", "db10"])
        self.assertAlmostEqual(self.win.session.cursor(g.xkey, "A"), self.demo.LNA_VG_OPT, places=9)
        data = dict((m["expr"], rows) for _, m, rows in self.win.measurement_rows())
        by_run = lambda key: dict((r.run, r) for r in data["lna:" + key])
        self.assertAlmostEqual(by_run("nfmin_db")["lna_bias"].value, 0.45, places=9)
        self.assertAlmostEqual(by_run("at")["lna_bias"].value, self.demo.LNA_VG_OPT, places=9)
        self.assertAlmostEqual(by_run("rn")["lna_bias"].value, 8.0, places=9)
        self.assertAlmostEqual(by_run("gopt_mag")["lna_bias"].value, 0.55, places=9)
        self.assertEqual(len(self.win.session.measurements), 5)
        # axis titles by quantity; units on the swept source, plain numbers without unit
        pump()
        v = self.view(g)
        self.assertEqual([sw.pi.getAxis("left").labelText for sw in v.strips], ["noise figure (dB)", "gain (dB)"])
        self.assertEqual(v.strips[-1].pi.getAxis("bottom").labelText, "voltage (mV)")
        self.assertEqual(by_run("at")["lna_bias"].text(), "560 mV")
        self.assertEqual(by_run("gopt_mag")["lna_bias"].text(), "0.55")

    def test_unitless_axis_without_prefix(self):
        """|Γopt| (no unit) against the bias: the axis is titled without '(m)' and ticked 0.55 …, not 550 …"""
        ts = self.win.plot_signals([{"dataset": "lna_bias", "analysis": "ac", "name": "gamma_opt"}], "new")
        g = self.win.current_graph()
        self.win.set_mode(ts[0].id, "mag")
        pump()
        c = self.win.result(g, ts[0]).curves[0]
        self.assertEqual(c.unit, "")
        self.assertTrue(0.4 < float(np.max(c.y)) < 1.0)
        v = self.view(g)
        v.fit()
        pump()
        ax = v.strips[0].pi.getAxis("left")
        self.assertEqual((ax.labelText, ax.factor, ax.plain), ("", 1.0, True))
        ticks = ax.tickStrings([0.5, 0.6, 0.7], 1.0, 0.1)
        self.assertEqual(ticks, ["0.5", "0.6", "0.7"])
        ax.set_plain(False)                                        # a log axis with a unit keeps 1m, 10m …
        ax.logMode = True
        self.assertEqual(ax.tickStrings([-3.0], 1.0, 1.0), ["1m"])
        ax.set_plain(True)
        self.assertEqual(ax.tickStrings([-3.0], 1.0, 1.0), ["0.001"])
        ax.logMode = False

    def test_noise_circles_and_vs_sweep_at(self):
        v = self.win.noise_circles_dialog("lna_bias", "ac", {"member": 13, "freq": 2.4e9,
                                                             "levels": [0.25, 0.5, 1.0, 2.0]})
        self.assertEqual(v.graph.kind, "smith")
        pump()
        self.assertEqual([round(x[0], 3) for x in v.noise_info], [0.25, 0.5, 1.0, 2.0])
        fmin, rn, gopt, f, _ = v.noise_data()
        self.assertAlmostEqual(10 * math.log10(fmin), 0.45, places=9)     # member 13 = vg 0.56
        self.assertAlmostEqual(rn, 8.0 / 50.0, places=12)
        for lv, fi, c, r in v.noise_info:
            g = c + r * np.exp(1j * np.linspace(0, 2 * np.pi, 7))
            self.assertLess(float(np.max(np.abs(self.C.noise_factor(g, fmin, rn, gopt) - fi))), 1e-9)
        v._remove_noise()
        self.assertIsNone(v.noise_info)
        ts = self.win.vs_sweep_at_dialog({"dataset": "lna_freq", "analysis": "ac", "name": "nfmin"}, x=2.4e9)
        g = self.win.current_graph()
        self.assertEqual(g.analysis, "ac@at=2400000000.0")
        c = self.win.result(g, ts[0]).curves[0]
        np.testing.assert_allclose(c.x, self.demo.LNA_VG_COARSE)
        ref = 10 * np.log10(self.demo.lna_noise(np.array(self.demo.LNA_VG_COARSE), self.demo.LNA_F0)["nfmin"])
        np.testing.assert_allclose(c.y, ref, atol=1e-12)


class TwoPortNoiseFormsGuiTest(ViewerTestBase):
    """The same LNA data in the observed form of the server (postfile O4: nfmin(db nf(db gamma_op(mag ...), read from
    synthetic .ac0 files: LNA summary and noise circles show the guide form's numbers; |Γopt| alone is refused
    with a status line naming the probes to add."""

    def setUp(self):
        super(TwoPortNoiseFormsGuiTest, self).setUp()
        from hspicetool.results import synth
        from hspicetool.results.dataset import Dataset
        from hspicetool.results.postfile import open_post
        self._td = tempfile.TemporaryDirectory(prefix="lna_forms_gui_")
        mem = []
        for v in self.demo.LNA_VG:
            z = self.demo.lna_noise(v, np.array([self.demo.LNA_F0]))
            mem.append({"nfmin": z["nfmin"], "nf": z["nf"], "rn": z["rn"], "gamma_opt": z["gamma_opt"],
                        "g_as": z["g_as"], "s21": 10 ** (z["s21(db)"] / 20.0) + 0j,
                        "s11": 10 ** (z["s11(db)"] / 20.0) + 0j, "s22": np.array([0.5 + 0j]),
                        "k_stability_factor": z["k_stability_factor"]})
        dss = []
        for label, phase in (("lna_obs", True), ("lna_mag", False)):
            p = os.path.join(self._td.name, label + ".ac0")
            synth.write_lin_noise_post(p, "vg", self.demo.LNA_VG, [self.demo.LNA_F0], mem, phase=phase)
            tab = open_post(p, kind="ac", xname="hertz", n_sweep=1)[0]
            tab.sweep_unit = "V"
            dss.append(Dataset(label, p, [tab]))
        self.win.open_datasets(dss, "lna forms")
        pump()

    def tearDown(self):
        super(TwoPortNoiseFormsGuiTest, self).tearDown()
        self._td.cleanup()

    def test_lna_summary_observed_form(self):
        g = self.win.lna_summary("lna_obs", "ac")
        # both runs have this table shape, so each role is plotted for lna_obs and lna_mag
        self.assertEqual([[t.source for t in st.traces][::2] for st in g.strips], [["nfmin(db", "nf(db"],
                                                                                  ["s21(db", "g_as(mag"]])
        self.assertEqual([t.mode for st in g.strips for t in st.traces][::2], ["db20", "db20", "db20", "db10"])
        c = self.win.result(g, g.strips[0].traces[0]).curves[0]
        self.assertAlmostEqual(float(np.min(c.y)), 0.45, places=5)       # dB as written, not 10*log10 of dB
        data = dict((m["expr"], rows) for _, m, rows in self.win.measurement_rows())
        row = [r for r in data["lna:nfmin_db"] if r.run == "lna_obs"][0]
        self.assertAlmostEqual(row.value, 0.45, places=5)
        pump()
        v = self.view(g)
        self.assertEqual([sw.pi.getAxis("left").labelText for sw in v.strips], ["noise figure (dB)", "gain (dB)"])

    def test_noise_circles_observed_forms(self):
        v = self.win.noise_circles_dialog("lna_obs", "ac", {"member": 13, "freq": 2.4e9,
                                                            "levels": [0.25, 0.5, 1.0, 2.0]})
        self.assertEqual(v.graph.kind, "smith")
        self.assertEqual(v.graph.traces()[0].source, "gamma_opt")          # built from magnitude and phase
        pump()
        self.assertEqual(len(v.noise_info), 4)
        fmin, rn, gopt, f, _ = v.noise_data()
        z = self.demo.lna_noise(self.demo.LNA_VG_OPT, self.demo.LNA_F0)
        self.assertAlmostEqual(10 * math.log10(fmin), 0.45, places=5)
        self.assertLess(abs(gopt - complex(z["gamma_opt"])), 1e-6)
        self.assertTrue(v.curves[v.graph.traces()[0].id][0].wave.is_complex)
        self.assertIsNone(self.win.noise_circles_dialog("lna_mag", "ac", {"member": 13, "freq": 2.4e9,
                                                                         "levels": [1.0]}))
        msg = self.win.status_label.text()
        self.assertIn("gamma_op(mag", msg)
        self.assertIn("add .PROBE AC gamma_opt(m) gamma_opt(p)", msg)


class SessionReloadThemeTest(ViewerTestBase):
    def test_reload_keeps_traces(self):
        src = self.win.open_demo(mc=False)
        keep, gone = self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"},
                                            {"dataset": "tt_27", "analysis": "tran", "name": "v(x1.n3)"}], "new")
        v = self.view()
        v.set_view({"x": [30e-9, 60e-9], "y": {}})
        pump()
        src.version = 1                                    # re-simulated: slower, x1.n3 gone, v(new) added
        self.win.reload()
        pump()
        v = self.view()
        g = self.win.current_graph()
        self.assertEqual([t.id for t in g.traces()], [keep.id, gone.id])
        self.assertEqual(self.win.result(g, gone).status, "missing")
        self.assertIn("missing", v.strips[0].chips[gone.id].text)
        c = self.win.result(g, keep).curves[0]
        tau = self.demo.CORNERS[0][2] * 1.2
        self.assertAlmostEqual(self.C.value_at(c, 40e-9), float(self.demo.rc_step(40e-9, tau)), delta=2e-3)
        x0, x1 = v.view_x()
        self.assertAlmostEqual(x0, 30e-9, delta=1e-15)
        self.assertAlmostEqual(x1, 60e-9, delta=1e-15)
        self.assertIsNotNone(self.win.browser.find_signal_item("tt_27", "tran", "v(new)"))
        src.version = 0
        self.win.reload()
        self.assertEqual(self.win.result(self.win.current_graph(), gone).status, "ok")

    def test_state_round_trip_and_pending(self):
        self.win.open_demo(mc=False)
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}], "new")
        t = self.win.plot_signals([{"dataset": "tt_27", "analysis": "ac", "name": "v(out)"}], "new")[0]
        self.win.set_mode(t.id, "phase")
        self.view().place_cursor("A", 1e5)
        self.win.evaluate_calc("pm(v(out))")
        got = []
        self.win.stateChanged.connect(lambda: got.append(1))
        d1 = json.loads(json.dumps(self.win.state()))
        from hspicetool.gui.viewer import WaveViewer
        w2 = WaveViewer()
        try:
            w2.restore_state(d1)
            g = w2.session.graphs[1]
            self.assertEqual(w2.result(g, g.traces()[0]).status, "pending")
            self.assertEqual(json.loads(json.dumps(w2.state())), d1)
            w2.open_demo(mc=False)
            self.assertEqual(w2.result(g, g.traces()[0]).status, "ok")
            self.assertEqual(w2.session.graphs[1].traces()[0].mode, "phase")
            rows = w2._meas_rows[0]
            self.assertTrue(rows and rows[0].ok)
        finally:
            w2.close()
            w2.deleteLater()
            pump()
        deadline = time.time() + 2
        while not got and time.time() < deadline:
            pump()
            time.sleep(0.02)
        self.assertTrue(got, "stateChanged is emitted (debounced)")

    def test_theme_switch_and_contrast(self):
        self.win.open_demo(mc=False)
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}], "new")
        self.win.rf_plot([{"dataset": "load_rl", "analysis": "sparam", "name": "s11"}], "smith")
        self.win.histogram_scalar("tt_27", "gain_db")
        st = self.style
        for name in ("light", "dark"):
            st.apply(APP, name, persist=False)
            pump()
            col = st.c()
            g = self.win.session.graphs[0]
            sw = self.win.views[g.id].strips[0]
            self.assertEqual(sw.backgroundBrush().color().name().upper(), col["plotBG"].upper())
            self.assertGreaterEqual(st.contrast_ratio(col["plotFG"], col["plotBG"]), 4.5)
            self.assertGreaterEqual(st.contrast_ratio(col["fg"], col["editor"]), 4.5)
            for tc in st.palette():
                self.assertGreaterEqual(st.contrast_ratio(tc, col["plotBG"]), 3.0, "%s on %s" % (tc, name))
            pen = st.trace_pen(g.traces()[0])
            self.assertEqual(pen.color().name().upper(), st.palette()[0].upper())

    def test_export_csv_png_and_session_file(self):
        self.win.open_demo(mc=False)
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}], "new")
        v = self.view()
        v.fit()
        d = tempfile.mkdtemp(prefix="viewer_export_")
        try:
            p = self.win.export_csv(os.path.join(d, "t.csv"), window=False)
            with open(p) as fh:
                lines = fh.read().splitlines()
            self.assertEqual(len(lines), self.demo.N_TRAN + 1)
            img = v.grab_image(2.0)
            self.assertEqual(img.width(), 2 * v.splitter.width())
            self.assertTrue(self.win.save_image("png", os.path.join(d, "g.png")))
            self.assertTrue(self.win.save_image("svg", os.path.join(d, "g.svg")))
            with open(os.path.join(d, "g.svg")) as fh:
                svg = fh.read()
            self.assertIn("<polyline", svg)
            self.assertTrue(svg.rstrip().endswith("</svg>"))
            s = self.win.save_session(os.path.join(d, "s.json"))
            self.win.load_session(s)
            self.assertEqual(len(self.win.session.graphs), 1)
        finally:
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))
            os.rmdir(d)

    def test_many_signals_filter(self):
        self.win.open_datasets([self.demo.many_signals(2000)], "many")
        b = self.win.browser
        t0 = time.perf_counter()
        b.filter.setText("n1999")
        b._refilter()
        dt = time.perf_counter() - t0
        it = b.find_signal_item("many", "tran", "v(x4.x10.n1999)")
        self.assertIsNotNone(it)
        self.assertLess(dt, 0.5)

    def test_selftest_entry(self):
        from hspicetool.gui.viewer import main
        out = io.StringIO()
        old = sys.stdout
        sys.stdout = out
        try:
            rc = main(["--demo", "--selftest"])
        finally:
            sys.stdout = old
        self.assertEqual(rc, 0)
        self.assertIn("viewer selftest PASS", out.getvalue())

    def test_close_while_loading(self):
        import threading
        ev = threading.Event()
        self.win.runner.submit(lambda cancel: (ev.wait(2.0), 1)[1], lambda r: PROBLEMS.append("late result"),
                               None, "slow load")
        self.win.close()
        ev.set()
        QtCore.QThreadPool.globalInstance().waitForDone(3000)
        pump(5)


class RealLoadingTest(ViewerTestBase):
    """loading.py through results/collect.py on the synthetic run set written by results/synth.demo_output."""

    def setUp(self):
        super(RealLoadingTest, self).setUp()
        from hspicetool.results import synth
        self.dir = tempfile.mkdtemp(prefix="viewer_synth_")
        synth.demo_output(self.dir, "amp")

    def tearDown(self):
        super(RealLoadingTest, self).tearDown()
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_output_dir_runs_measures_files_and_autoreload(self):
        self.win.set_output(self.dir, "amp")
        pump()
        labels = self.win.ctx.labels()
        self.assertEqual(labels[:3], ["ff_m40", "ss_125", "tt_27"])
        self.assertIn("tt_27__mc1-15", labels)
        tt = self.win.ctx.get("tt_27")
        self.assertEqual(len(tt.scalars["trise [mc]"]), 30, "Monte Carlo chunks merged in sample order")
        self.assertIsInstance(tt.scalars["trise"], float, "the nominal value is kept")
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(out"}], "new")
        g = self.win.current_graph()
        self.assertEqual(self.win.result(g, g.traces()[0]).status, "ok")
        hv = self.win.histogram_scalar("tt_27", "trise [mc]")
        self.assertEqual(int(hv.counts.sum()), 30)
        b = self.win.browser
        files = [i for i in b._iter_items() if isinstance(i.data(0, 256), dict) and i.data(0, 256).get("type") == "file"
                 and i.data(0, 256)["dataset"] == "tt_27"]
        self.assertEqual(sorted(i.text(0) for i in files), ["amp.lis", "amp.sp"])
        tv = self.win.open_text(files[0].data(0, 256)["path"])
        self.assertGreater(tv.edit.blockCount(), 3)
        # auto-reload: a changed file (size/mtime) triggers a reload, the plot stays
        self.win.set_auto_reload(True)
        sig0 = self.win._sig
        with open(os.path.join(self.dir, "tt_27", "amp.lis"), "a") as fh:
            fh.write("* appended line\n")
        self.win._poll()
        self.assertNotEqual(self.win._sig, sig0)
        self.assertEqual(len(self.win.session.graphs[0].traces()), 1)
        self.win.set_auto_reload(False)

    def test_open_single_files(self):
        tr0 = os.path.join(self.dir, "tt_27", "amp.tr0")
        mt0 = os.path.join(self.dir, "tt_27", "amp.mt0")
        self.win.open_paths([tr0, mt0])
        self.assertEqual(self.win.ctx.labels(), ["amp.tr0", "amp.mt0"])
        self.assertIn("trise", self.win.ctx.get("amp.mt0").scalars)
        from hspicetool.results.touchstone import write_touchstone
        f = np.linspace(1e8, 1e10, 50)
        sp = os.path.join(self.dir, "load.s1p")
        write_touchstone(sp, f, self.demo.s11_rl(f), z0=50.0)
        self.win.open_paths([sp])
        self.assertIn("load.s1p", self.win.ctx.labels())
        g = self.win.rf_plot([{"dataset": "load.s1p", "analysis": "sparam", "name": "s11"}], "smith")
        r = self.view(g).readout_at(g.traces()[0].id, 0, 10)
        self.assertAlmostEqual(r["z"].real, self.demo.R_LOAD, delta=1e-3)
        self.assertAlmostEqual(r["series"][1], self.demo.L_LOAD, delta=1e-13)
        self.win.open_paths([os.path.join(self.dir, "no_such_file.tr0")])
        self.assertIn("no such file", " ".join(self.win.warnings))


class DialogsAndBackgroundTest(ViewerTestBase):
    def test_dialogs_collect(self):
        """Every dialog builds and returns its values without being shown (no modal loop in a test)."""
        from hspicetool.gui.viewer import dialogs as D
        self.win.open_demo(mc=False)
        t = self.win.plot_signals([{"dataset": "temp_sweep", "analysis": "ac", "name": "v(out)"}], "new")[0]
        d = D.TraceStyleDialog(self.win, t)
        d.width.setCurrentIndex(2)
        d.dash.setCurrentIndex(2)
        r = d.collect()
        self.assertEqual((r["width"], r["dash"], r["color"]), (2.5, "dashed", None))
        self.win.apply_style(t.id, r)
        self.assertEqual((t.width, t.dash), (2.5, "dashed"))
        d.deleteLater()
        tab = self.win.ctx.table("temp_sweep", "ac")
        d = D.FamilyMembersDialog(self.win, tab, t)
        d.indices.setText("0, 2-4")
        d.values.setText("125")
        d._apply()
        r = d.collect()
        self.assertEqual(r["members"], [0, 2, 3, 4, 30])
        d.deleteLater()
        d = D.SpectrumDialog(self.win, "v(adc)", 0.0, 4e-6)
        d.window.setCurrentText("kaiser12")
        self.assertEqual(d.collect()["window"], "kaiser12")
        d.window.setCurrentText("triangle")
        with self.assertRaises(ValueError):
            d.collect()
        d.deleteLater()
        self.assertEqual(D._eng(1e6), "1meg")
        d = D.EyeDialog(self.win, "v(rx)", freq_fn=lambda: 2.5e8)
        d._from_freq()
        self.assertAlmostEqual(d.collect()["period"], 4e-9, delta=1e-18)
        d.deleteLater()
        for dlg, ok in ((D.PlotAgainstDialog(self.win, "v(out)", ["v(in)"]), None),
                        (D.HarmonicDialog(self.win, "v(out)", [0.0, 1e9, 2e9], "pin"), {"index": 1, "mode": "db20"}),
                        (D.JitterDialog(self.win, 1e9, 1e3, 1e6), {"f0": 1e9, "f1": 1e3, "f2": 1e6}),
                        (D.ExportCsvDialog(self.win, "x.csv"), {"path": "x.csv", "window": True})):
            if ok is None:
                with self.assertRaises(ValueError):
                    dlg.collect()
            else:
                self.assertEqual(dlg.collect(), ok)
            dlg.deleteLater()
        menu = QtWidgets.QMenu()
        self.win.trace_menu(menu, t.id)
        texts = [a.text() for a in menu.actions()]
        for want in ("dB20", "Phase", "Group delay", "Style…", "Family Members…", "Smith Chart", "Delete"):
            self.assertIn(want, texts)
        menu.deleteLater()

    def test_calculator_history_and_menu(self):
        self.win.open_demo(mc=False)
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}], "new")
        for e in ("ymax(v(out))", "ymin(v(out))"):
            self.win.calc.setText(e)
            self.win.evaluate_calc()
        self.win.calc.clear()
        up = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Up, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(self.win.calc, up)
        self.assertEqual(self.win.calc.text(), "ymin(v(out))")
        QtWidgets.QApplication.sendEvent(self.win.calc, up)
        self.assertEqual(self.win.calc.text(), "ymax(v(out))")
        fx = [b for b in self.win.findChildren(QtWidgets.QToolButton) if b.text() == "ƒx"][0]
        n = sum(len(m.actions()) for m in fx.menu().findChildren(QtWidgets.QMenu))
        from hspicetool.wavemath import FUNCTIONS
        self.assertEqual(n, sum(1 for i in FUNCTIONS.values() if i.alias_of is None))

    def test_large_fft_in_background(self):
        self.win.open_demo(mc=False)
        base = self.M.Trace(dataset="adc_test", analysis="tran", source="v(adc)")
        g = self.win.add_spectrum(base, {"window": "hann", "n": 1 << 19, "x1": None, "x2": None, "scale": "dBV"})
        t = g.traces()[0]
        self.assertEqual(self.win.result(g, t).status, "pending")
        self.assertTrue(self.win.runner.wait(10000))
        pump()
        info = self.win.spectrum_info(g, t)
        self.assertEqual(info["n"], 1 << 19)
        self.assertLess(abs(info["thd_db"] - self.demo.adc_thd_db()), 0.5)


class _Ev(object):
    """Minimal stand-in for pyqtgraph's wheel/drag/click events (offscreen tests cannot move a real mouse)."""

    def __init__(self, pos, delta=0, mods=None, button=None, down=None, finish=True, double=False, scene=None):
        self._pos, self._delta, self._mods, self._button = pos, delta, mods, button
        self._down, self._finish, self._double, self._scene = down, finish, double, scene

    def delta(self):
        return self._delta

    def modifiers(self):
        return self._mods if self._mods is not None else QtCore.Qt.NoModifier

    def pos(self):
        return self._pos

    def lastPos(self):
        return self._down

    def buttonDownPos(self):
        return self._down

    def button(self):
        return self._button

    def isFinish(self):
        return self._finish

    def double(self):
        return self._double

    def scenePos(self):
        return self._scene

    def accept(self):
        pass

    def ignore(self):
        pass


class MouseModelTest(ViewerTestBase):
    def test_wheel_box_and_double_click(self):
        self.win.open_demo(mc=False)
        self.win.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(sin)"}], "new")
        v = self.view()
        v.fit()
        sw = v.strips[0]
        vb = sw.vb
        (x0, x1), (y0, y1) = vb.viewRange()
        vb.wheelEvent(_Ev(vb.mapFromView(QtCore.QPointF(0.5 * (x0 + x1), 0.0)), delta=120))
        (a, b), (c, d) = vb.viewRange()
        self.assertAlmostEqual((b - a) / (x1 - x0), 0.8, delta=1e-6)          # x zoomed in around the mouse
        self.assertAlmostEqual(d - c, y1 - y0, delta=1e-12)                    # y untouched
        vb.wheelEvent(_Ev(vb.mapFromView(QtCore.QPointF(0.5 * (a + b), 0.0)), delta=120,
                          mods=QtCore.Qt.ControlModifier))
        (a2, b2), (c2, d2) = vb.viewRange()
        self.assertAlmostEqual((d2 - c2) / (d - c), 0.8, delta=1e-6)           # Ctrl: y zoom only
        self.assertAlmostEqual(b2 - a2, b - a, delta=1e-15)
        vb.wheelEvent(_Ev(vb.mapFromView(QtCore.QPointF(a2, 0.0)), delta=120, mods=QtCore.Qt.ShiftModifier))
        (a3, b3), _ = vb.viewRange()
        self.assertAlmostEqual(a3 - a2, -0.1 * (b2 - a2), delta=1e-15)          # Shift: pan x
        # flat box -> x only; tall box -> x and y
        p0 = vb.mapFromView(QtCore.QPointF(50e-9, 0.2))
        p1 = vb.mapFromView(QtCore.QPointF(80e-9, 0.2))
        p1 = QtCore.QPointF(p1.x(), p0.y() + 5)
        _, (yy0, yy1) = vb.viewRange()
        vb.mouseDragEvent(_Ev(p1, button=QtCore.Qt.LeftButton, down=p0))
        (bx0, bx1), (by0, by1) = vb.viewRange()
        self.assertAlmostEqual(bx0, 50e-9, delta=1e-10)
        self.assertAlmostEqual(bx1, 80e-9, delta=1e-10)
        self.assertEqual((by0, by1), (yy0, yy1))
        q0 = vb.mapFromView(QtCore.QPointF(55e-9, 0.3))
        q1 = vb.mapFromView(QtCore.QPointF(70e-9, -0.3))
        vb.mouseDragEvent(_Ev(q1, button=QtCore.Qt.LeftButton, down=q0))
        _, (cy0, cy1) = vb.viewRange()
        self.assertAlmostEqual(cy0, -0.3, delta=1e-3)
        self.assertAlmostEqual(cy1, 0.3, delta=1e-3)
        depth = v.graph.zoom_depth()[0]
        self.assertGreaterEqual(depth, 3)
        vb.mouseClickEvent(_Ev(q0, button=QtCore.Qt.LeftButton, double=True, scene=vb.mapToScene(q0)))
        (fx0, fx1), _ = vb.viewRange()
        self.assertLess(fx0, 1e-9)
        self.assertGreater(fx1, 199e-9)
        # click near the curve selects it
        t = v.graph.traces()[0]
        self.win.select_trace(None)
        y = self.C.value_at(sw.curves[t.id][0], 100e-9)
        vb.mouseClickEvent(_Ev(None, button=QtCore.Qt.LeftButton, scene=self.scene_pos(sw, 100e-9, y)))
        self.assertEqual(self.win.selected, t.id)


class PerformanceTest(ViewerTestBase):
    def test_pan_zoom_8x1M(self):
        ds = self.demo.big_dataset(8, 1000000)
        self.win.open_datasets([ds], "big")
        names = [{"dataset": "big", "analysis": "tran", "name": "v(n%d)" % k} for k in range(8)]
        self.win.plot_signals(names, "new")
        v = self.view()
        v.fit()
        pump()
        v.splitter.grab()
        sw = v.strips[0]
        (a, b), _ = sw.vb.viewRange()
        times = []
        for k in range(12):
            span = (b - a) * (0.3 if k % 2 else 0.6)
            x0 = a + (b - a - span) * (k / 11.0)
            t0 = time.perf_counter()
            sw.vb.setXRange(x0, x0 + span, padding=0)
            v.splitter.grab()
            times.append(time.perf_counter() - t0)
        med = sorted(times)[len(times) // 2]
        print("\nPERF 8 traces x 1M points pan/zoom redraw: median %.1f ms, max %.1f ms per frame"
              % (1e3 * med, 1e3 * max(times)))
        self.assertLess(med, 0.05)


class OpenNamesGuiTest(ViewerTestBase):
    """HSPICE writes names without the closing parenthesis (`v(op`); the reader stores them so. The viewer shows
    `v(op)` everywhere (browser, trace label, trace table, chips, titles, inserted calculator text), while
    Trace.source, the saved state and the lookups keep the stored form."""

    NAMES = ["v(op", "v(on", "i(vdd", "v(x1.n5", "v(in", "v(op"]       # the second v(op is stored as v(op#2

    def setUp(self):
        super(OpenNamesGuiTest, self).setUp()
        from hspicetool.results import synth
        from hspicetool.results.dataset import Dataset
        from hspicetool.results.postfile import open_post
        self._td = tempfile.TemporaryDirectory(prefix="open_names_gui_")
        t = np.linspace(0.0, 1e-7, 201)
        self.cols = {"v(op": 0.4 + 0.3 * np.sin(TWO_PI * 2e7 * t), "v(on": 0.4 - 0.3 * np.sin(TWO_PI * 2e7 * t),
                     "i(vdd": -1e-3 * (1 + 0.1 * np.sin(TWO_PI * 2e7 * t)), "v(x1.n5": 0.2 + 0 * t, "v(in": t * 1e7}
        p = os.path.join(self._td.name, "amp.tr0")
        synth.write_post(p, "TIME", self.NAMES, [((), t, self.cols)])
        self.tab = open_post(p)[0]
        self.assertEqual(self.tab.names, ["v(op", "v(on", "i(vdd", "v(x1.n5", "v(in", "v(op#2"])
        self.win.open_datasets([Dataset("open", p, [self.tab])], "open names")
        pump()

    def tearDown(self):
        super(OpenNamesGuiTest, self).tearDown()
        self._td.cleanup()

    def _plot(self, name):
        return self.win.plot_signals([{"dataset": "open", "analysis": "tran", "name": name}], "new")[0]

    def test_browser_shows_closed_names(self):
        b = self.win.browser
        it = b.find_signal_item("open", "tran", "v(op")                  # found by the stored name (item data)
        self.assertIsNotNone(it)
        self.assertEqual(it.text(0), "v(op)   [V]")
        self.assertTrue(it.toolTip(0).startswith("v(op) in tran of open"), it.toolTip(0))
        self.assertEqual(it.data(0, 256)["name"], "v(op")
        self.assertEqual(b.find_signal_item("open", "tran", "v(op#2").text(0), "v(op)#2   [V]")
        self.assertEqual(b.find_signal_item("open", "tran", "i(vdd").text(0), "i(vdd)   [A]")
        grp = b.find_signal_item("open", "tran", "v(x1.n5")
        self.assertEqual((grp.text(0), grp.parent().text(0)), ("v(x1.n5)   [V]", "x1."))     # grouped by instance
        md = b.tree.mimeData([it, b.find_signal_item("open", "tran", "v(op#2")])
        self.assertEqual(md.text(), "v(op)\n'v(op)#2'")                  # what a drop types into the calculator
        self.assertEqual([p["name"] for p in json.loads(bytes(md.data(self.M_MIME())).decode("utf-8"))],
                         ["v(op", "v(op#2"])
        self.assertEqual(b.selected_payload(), [])
        b.filter.setText("v(op)")                                        # the shown spelling filters too
        b._refilter()
        shown = sorted(i.data(0, 256)["name"] for i in b._iter_items() if isinstance(i.data(0, 256), dict)
                       and i.data(0, 256).get("type") == "signal" and not i.isHidden())
        self.assertEqual(shown, ["v(op", "v(op#2"])
        b.filter.setText("")
        b._refilter()

    @staticmethod
    def M_MIME():
        from hspicetool.gui.viewer.plotarea import MIME
        return MIME

    def test_trace_label_table_chip_and_state(self):
        from hspicetool.gui.viewer.tracetable import C_NAME
        t = self._plot("v(op")
        self.assertEqual((t.source, t.label), ("v(op", "v(op)"))
        pump()
        v = self.view()
        self.assertTrue(v.strips[0].chips[t.id].text.startswith("v(op)"), v.strips[0].chips[t.id].text)
        self.win.table.refresh()
        row = [r for r in self.win.table._rows if r[1].id == t.id][0][0]
        self.assertEqual(row.text(C_NAME), "v(op)")
        self.assertEqual(self.win.result(v.graph, t).status, "ok")
        st = self.win.state()
        self.assertEqual(st["graphs"][0]["strips"][0]["traces"][0]["source"], "v(op")
        self.win.rename_trace(t.id, "out (p")                            # a rename is shown as typed
        self.win.table.refresh()
        row = [r for r in self.win.table._rows if r[1].id == t.id][0][0]
        self.assertEqual(row.text(C_NAME), "out (p")
        self.assertTrue(self.view().strips[0].chips[t.id].text.startswith("out (p"))
        self.win.rename_trace(t.id, "")
        miss = self._plot("v(gone")
        res = self.win.result(self.win.current_graph(), miss)
        self.assertEqual(res.status, "missing")
        self.assertIn("signal v(gone) is not in", res.message)

    def test_state_written_before_the_change_restores(self):
        old = {"version": 1, "active_graph": 0, "graphs": [
            {"id": "g1", "kind": "sweep", "title": "Transient", "analysis": "tran", "xkey": "time", "logx": False,
             "grid": True, "points": False, "xrange": None, "params": {}, "active": 0,
             "strips": [{"id": "s2", "logy": False, "height": 1.0, "yrange": None, "hcursors": [None, None],
                         "traces": [{"id": "t3", "dataset": "open", "analysis": "tran", "source": "v(op",
                                     "kind": "signal", "mode": "db20", "name": None, "visible": True, "slots": [0]},
                                    {"id": "t4", "dataset": "open", "analysis": "tran", "source": "v(op#2",
                                     "kind": "signal", "mode": "db20", "name": None, "visible": True,
                                     "slots": [1]}]}]}]}
        self.win.restore_state(json.loads(json.dumps(old)))
        pump()
        g = self.win.current_graph()
        ts = g.traces()
        self.assertEqual([(t.source, t.label) for t in ts], [("v(op", "v(op)"), ("v(op#2", "v(op)#2")])
        for t in ts:
            r = self.win.result(g, t)
            self.assertEqual(r.status, "ok", r.message)
        np.testing.assert_allclose(self.win.result(g, ts[0]).curves[0].y, self.tab.wave("v(op").y)
        self.assertEqual([x["source"] for x in self.win.state()["graphs"][0]["strips"][0]["traces"]],
                         ["v(op", "v(op#2"])

    def test_calculator_inserts_the_closed_form(self):
        self.win._update_completer()
        words = self.win._completer_model.stringList()
        self.assertIn("v(op)", words)
        self.assertIn("'v(op)#2'", words)
        self.assertNotIn("v(op", words)
        b = self.win.browser
        md = b.tree.mimeData([b.find_signal_item("open", "tran", "v(op")])
        self.win.calc.setText(md.text() + " - v(on)")                    # dropped text plus typed text
        self.assertEqual(self.win.evaluate_calc(), "wave")
        e = self.win.current_graph().traces()[-1]
        self.assertEqual((e.kind, e.source, e.label), ("expr", "v(op) - v(on)", "v(op) - v(on)"))
        c = self.win.result(self.win.current_graph(), e).curves[0]
        np.testing.assert_allclose(c.y, self.tab.wave("v(op").y - self.tab.wave("v(on").y)
        self.win.calc.setText("v(op)")
        self.win.evaluate_calc()
        e = self.win.current_graph().traces()[-1]
        np.testing.assert_array_equal(self.win.result(self.win.current_graph(), e).curves[0].y,
                                      self.tab.wave("v(op").y)
        self.win.calc.setText("'v(op' * 2")                              # an expression is shown as typed
        self.win.evaluate_calc()
        self.assertEqual(self.win.current_graph().traces()[-1].label, "'v(op' * 2")

    def test_plot_against_titles_and_export(self):
        from hspicetool.gui.viewer import dialogs as D
        t = self._plot("v(op")
        seen = {}

        class Stub(object):
            def __init__(self, parent, label, names):
                seen["label"], seen["names"] = label, list(names)

            def run(self):
                return {"x": seen["names"][4], "all_runs": False}
        orig = D.PlotAgainstDialog
        D.PlotAgainstDialog = Stub
        try:
            g = self.win.plot_against(t.id)
        finally:
            D.PlotAgainstDialog = orig
        self.assertEqual(seen["label"], "v(op)")
        self.assertEqual(seen["names"], ["v(op)", "v(on)", "i(vdd)", "v(x1.n5)", "v(in)", "'v(op)#2'"])
        xy = g.traces()[0]
        self.assertEqual((xy.source, xy.x_source, xy.label), ("v(op)", "v(in)", "v(op) vs v(in)"))
        r = self.win.result(g, xy)
        self.assertEqual(r.status, "ok", r.message)
        np.testing.assert_allclose(r.curves[0].x, self.tab.wave("v(in").y)
        pump()
        self.assertIn("v(in)", self.view(g).strips[-1].pi.getAxis("bottom").labelText)
        sg = self.win.add_spectrum(self.M.Trace(dataset="open", analysis="tran", source="v(op"),
                                   {"window": "hann", "n": 0, "x1": None, "x2": None, "scale": "dBV"})
        self.assertEqual(sg.title, "Spectrum · v(op)")
        self.assertEqual(self.win.result(sg, sg.traces()[0]).curves[0].wave.name, "spectrum(v(op))")
        self.assertEqual(sg.traces()[0].source, "v(op")
        self.win._show_graph(self.win.session.graphs[0])
        d = tempfile.mkdtemp(prefix="viewer_open_export_")
        try:
            p = self.win.export_csv(os.path.join(d, "t.csv"), window=False)
            with open(p) as fh:
                head = fh.readline().strip()
            self.assertIn("v(op) [V]", head)
            self.assertNotIn("v(op [V]", head)
        finally:
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))
            os.rmdir(d)


class SnSpectrumGuiTest(ViewerTestBase):
    """The .snf0 of .SNOSC (postfile O8) in a run directory: read without a skip warning, drawn as harmonic stems
    with the HB default mode, titled 'SN spectrum'; n0/f0 are table facts (tree item and tooltip), not listed
    signals, still usable in expressions; f0 is the jitter dialog's default carrier; no time reconstruction."""

    F0 = 1e9

    def setUp(self):
        super(SnSpectrumGuiTest, self).setUp()
        from hspicetool.results import synth
        self._td = tempfile.TemporaryDirectory(prefix="viewer_snf_")
        self.run = os.path.join(self._td.name, "osc_run")
        os.makedirs(self.run)
        k = np.arange(88, dtype=float)
        self.ph = 0.5 / (1 + k * k) * (np.cos(k) - 1j * np.sin(k))
        synth.write_snosc_post(os.path.join(self.run, "osc.snf0"), self.F0, self.ph, form="voltage")
        t = np.linspace(0, 1e-8, 11)
        synth.write_post(os.path.join(self.run, "osc.tr0"), "TIME", ["f0", "v(a"], [((), t, {"f0": t, "v(a": t})])
        self.win.open_paths([self.run])
        self.win.runner.wait(5000)
        pump()

    def tearDown(self):
        super(SnSpectrumGuiTest, self).tearDown()
        self._td.cleanup()

    def _signals(self, analysis):
        b = self.win.browser
        b.expand_analysis("osc_run", analysis)
        return [i.data(0, 256)["name"] for i in b._iter_items() if isinstance(i.data(0, 256), dict)
                and i.data(0, 256).get("type") == "signal" and i.data(0, 256)["analysis"] == analysis]

    def _analysis_item(self, analysis):
        for i in self.win.browser._iter_items():
            d = i.data(0, 256)
            if isinstance(d, dict) and d.get("type") == "analysis" and d["analysis"] == analysis:
                return i
        return None

    def test_load_tree_and_facts(self):
        self.assertEqual(self.win.ctx.labels(), ["osc_run"])
        tab = self.win.ctx.table("osc_run", "snf")
        self.assertIsNotNone(tab, self.win.warnings)
        self.assertEqual(tab.names, ["v(out)", "n0", "f0"])
        self.assertFalse([w for w in self.win.warnings if "snf0" in w and ("not readable" in w or "fits" in w)],
                         self.win.warnings)
        it = self._analysis_item("snf")
        self.assertTrue(it.text(0).startswith("SN spectrum"), it.text(0))
        self.assertIn("f0 = 1 GHz · 87 harmonics", it.text(0))
        tip = it.toolTip(0)
        self.assertIn("1 signals against HERTZ", tip)
        self.assertIn("f0 = 1 GHz, highest harmonic index n0 = 87", tip)
        self.assertIn("oscillation frequency of .HBOSC / .SNOSC", tip)
        self.assertIn("index columns not listed as signals (usable in expressions): n0, f0", tip)
        self.assertEqual(self._signals("snf"), ["v(out)"])               # n0 f0 are not offered as signals
        self.assertEqual(self._signals("tran"), ["f0", "v(a"])           # a transient signal named f0 still is
        self.assertEqual(self.win.carrier_of("osc_run"), self.F0)

    def test_stems_mode_status_and_no_reconstruction(self):
        t = self.win.plot_signals([{"dataset": "osc_run", "analysis": "snf", "name": "v(out)"}], "new")[0]
        g = self.win.current_graph()
        self.assertEqual(g.title, "SN spectrum")
        self.assertTrue(g.params.get("stem"))
        self.assertFalse(g.logx)
        self.assertEqual(t.mode, "db20")
        self.assertEqual(t.mode, self.win._default_mode("hb", "v(out)"))   # the HB spectrum's default
        self.assertEqual([x.source for x in g.traces()], ["v(out)"])        # nothing else plotted with it
        pump()
        items = self.view(g).strips[0].items[t.id]
        self.assertEqual(len(items), 2, "stem lines + markers")
        xs, ys = items[0].getData()
        self.assertEqual(xs.size, 3 * 88)
        np.testing.assert_array_equal(xs[0::3], np.arange(88) * self.F0)
        top = 20 * math.log10(abs(self.ph[1]))
        self.assertAlmostEqual(float(ys[4]), top, delta=1e-3)               # stem top of harmonic 1 in dBV
        self.assertIn("f0 = 1 GHz", self.win.status_label.text())
        # no time reconstruction for the SN spectrum (HB peak-phasor convention only)
        self.assertIsNone(self.win.reconstruct(t.id))
        self.assertIn(".sn#", self.win.status_label.text())
        menu = QtWidgets.QMenu()
        self.win.trace_menu(menu, t.id)
        texts = [a.text() for a in menu.actions()]
        self.assertNotIn("Reconstruct Time Waveform", texts)
        self.assertIn("dB20 (dBV)", texts)
        self.assertNotIn("Spectrum…", texts)
        bm = QtWidgets.QMenu()
        p = {"dataset": "osc_run", "analysis": "snf", "name": "v(out)"}
        self.win.browser_menu(bm, [p], dict(p, type="signal"))
        self.assertNotIn("Reconstruct Time Waveform", [a.text() for a in bm.actions()])
        self.assertIsNone(self.win._recon_payload(p))
        menu.deleteLater()
        bm.deleteLater()
        # the index column stays usable in expressions
        self.win.calc.setText("f0")
        self.assertEqual(self.win.evaluate_calc(), "wave")
        e = self.win.current_graph().traces()[-1]
        c = self.win.result(self.win.current_graph(), e).curves[0]
        np.testing.assert_array_equal(c.y, np.full(88, self.F0))


@unittest.skipUnless(HAVE_QT, "Qt not available")
class ZZNoProblemsTest(unittest.TestCase):
    def test_no_qt_warnings_or_tracebacks(self):
        pump(5)
        self.assertEqual(PROBLEMS, [], "\n".join(PROBLEMS[:10]))


if __name__ == "__main__":
    unittest.main()
