"""Tests of hspicetool.results.collect on synthetic run directories written by the tests."""
import csv
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool.results import synth  # noqa: E402
from hspicetool.results.collect import (find_outputs, hints_from_deck, load_run, load_output, stats,  # noqa: E402
                                        check_spec, export_csv, export_measures_csv)
from hspicetool.results.dataset import Waveform  # noqa: E402
from hspicetool.results.touchstone import write_touchstone  # noqa: E402

DECK = """* typed deck title
*HSPICETool* .tran 1n 10n
.param vdd=1.2
.tran 1p 10n
+ sweep monte=20 firstrun=1
.ac dec 10 1 1g sweep data=bias $ bias points
.data bias
+ vgs vds
+ 0.5 0.6
.enddata
.dc vin 0 1.2 0.01
.dc vgs 0 1.2 0.05 vds 0.2 1.2 0.2
.DC XVAL 1K 10K .5K SWEEP TEMP LIN 5 25 125
.dc data=bias
.TRAN 1n 10n
.end
"""


def touch(path, text="x\n"):
    with open(path, "w") as fh:
        fh.write(text)


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="collect_test_")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def small_post(self, path, xname="TIME", n=5):
        x = np.arange(1, n + 1) * 1e-9
        synth.write_post(path, xname, ["v(a"], [((), x, {"v(a": x * 2})])

    def test_load_run_sn_spectrum(self):
        """A run directory with <stem>.snf0 of .SNOSC (postfile O8, both observed forms): table kind snf, no
        'cannot be read' / 'not readable' warning; the deck gives no hint for it (as for .hb0)."""
        k = np.arange(88, dtype=float)
        ph = 0.5 / (1 + k * k) * (np.cos(k) - 1j * np.sin(k))
        for form, names in (("observed", ["par(hertz)", "v(out)", "n0", "f0"]), ("voltage", ["v(out)", "n0", "f0"])):
            d = self.path("snf_" + form)
            os.makedirs(d)
            synth.write_snosc_post(os.path.join(d, "osc.snf0"), 1e9, ph, form=form)
            synth.write_deck(os.path.join(d, "osc.sp"), [".snosc tones=1g nharms=87 trinit=10n oscnode=out"])
            ds = load_run(d, "osc")
            self.assertEqual([t.analysis for t in ds.tables], ["snf"], ds.warnings)
            tab = ds.table("snf")
            self.assertEqual(tab.names, names)
            self.assertFalse([w for w in ds.warnings if "cannot" in w or "not readable" in w or "fits" in w],
                             ds.warnings)
            self.assertEqual(tab.info["index_values"]["f0"], [1e9])
            np.testing.assert_array_equal(tab.x(0), k * 1e9)

    def test_find_outputs(self):
        d = self.path("run")
        os.makedirs(d)
        self.small_post(os.path.join(d, "amp.tr1"))
        self.small_post(os.path.join(d, "amp.tr0"))
        self.small_post(os.path.join(d, "amp.hb0"), "HERTZ")
        self.small_post(os.path.join(d, "amp2.tr0"))
        self.small_post(os.path.join(d, "amp.x.tr0"))
        for name in ("amp.mt0", "amp.ma0", "amp.mb0", "amp.msnpn0", "amp.lis", "amp.sc0", "amp.printhb0",
                     "amp.printpn0", "amp.printsnpn0", "amp.p2d0", "amp.st0", "amp.sp", "amp.ms0_D.csv"):
            touch(os.path.join(d, name))
        write_touchstone(os.path.join(d, "amp.s2p"), [1e9, 2e9], np.zeros((2, 2, 2)) + 0.1)
        with open(os.path.join(d, "amp.sw0"), "wb") as fh:
            fh.write(b"\x00\x00\x00\x04binary")
        files = find_outputs(d, "amp")
        got = [(os.path.basename(f.path), f.kind, f.number, f.format) for f in files]
        self.assertEqual(got, [
            ("amp.ma0", "ac", 0, "measure"),
            ("amp.ms0_D.csv", "dc", 0, "measure-csv"),
            ("amp.sw0", "dc", 0, "unreadable"),
            ("amp.hb0", "hb", 0, "ascii"),
            ("amp.mb0", "hb", 0, "measure"),
            ("amp.printhb0", "hb", 0, "text"),
            ("amp.p2d0", "hblsp", 0, "text"),
            ("amp.sc0", "lin", 0, "smodel"),
            ("amp.lis", "lis", None, "lis"),
            ("amp.printpn0", "pn", 0, "text"),
            ("amp.msnpn0", "snpn", 0, "measure"),
            ("amp.printsnpn0", "snpn", 0, "text"),
            ("amp.s2p", "sparam", None, "touchstone"),
            ("amp.st0", "st", 0, "other"),
            ("amp.mt0", "tran", 0, "measure"),
            ("amp.tr0", "tran", 0, "ascii"),
            ("amp.tr1", "tran", 1, "ascii"),
        ])

    def test_hints_from_deck(self):
        p = self.path("deck.sp")
        touch(p, DECK)
        h = hints_from_deck(p)
        self.assertEqual([(x.kind, x.xname, x.n_sweep) for x in h], [
            ("tran", "time", 1), ("ac", "hertz", 2), ("dc", "vin", 0), ("dc", "vgs", 1), ("dc", "xval", 1),
            ("dc", None, None), ("tran", "time", 0)])
        self.assertTrue(h[0].statement.startswith(".tran 1p 10n sweep monte=20"))

    def test_load_run_demo(self):
        d = self.path("tt")
        synth.demo_run(d, "amp", seed=5)
        ds = load_run(d, "amp")
        self.assertEqual([t.analysis for t in ds.tables], ["ac", "dc", "hb", "pn", "tran", "tran#1"])
        self.assertEqual(ds.warnings, [w for w in ds.warnings if "inferred" in w])    # only RF inference notes
        # lazy: nothing converted yet
        for t in ds.tables:
            self.assertTrue(all(b._x is None for b in t._blocks), t.analysis)
        self.assertEqual(ds.table("tran#1").n_members(), 30)
        self.assertAlmostEqual(ds.scalars["trise"], 1e3 * 1e-9 * np.log(9.0), delta=1e-12)
        self.assertEqual(len(ds.scalars["gain_dc"]), 2)                  # swept .ac -> per-row list
        self.assertEqual(len(ds.scalars["id_max"]), 6)
        self.assertEqual(len(ds.scalars["trise#1"]), 30)                 # Monte Carlo .mt1, same name as .mt0
        self.assertNotIn("vgs_ac", ds.scalars)                            # sweep column, not a measure
        self.assertEqual(ds.info["lis"].status, "ok")
        self.assertEqual([h.kind for h in ds.info["hints"]], ["tran", "ac", "dc", "tran"])
        self.assertEqual(ds.table("dc").wave("i(vdd)", 2).unit, "A")
        self.assertTrue(ds.table("ac").wave("V(OUT)").is_complex)

    def test_bad_files_do_not_stop_the_run(self):
        d = self.path("bad")
        synth.demo_run(d, "amp", seed=1, monte=False)
        touch(os.path.join(d, "amp.tr3"), "* header\n 1\nTIME v(a\n$&%#\n0.1000000E+010.2000000E+01\n"
                                          "0.3000000E+010.1000000E+31\n0.1000000E+01\n")   # odd table: no layout fits
        touch(os.path.join(d, "amp.fe0"), "* x\n 1\nHERTZ v(a\n$&%#\n0.1000000E+010.2000000E+010.3000000E+01"
                                          "0.1000000E+31\n0.1000000E+010.2000000E+010.3000000E+010.4000000E+01"
                                          "0.1000000E+31\n")                                  # RF file, no layout
        touch(os.path.join(d, "amp.ma1"), "$DATA1 x\n.TITLE 't'\n a b\n 1.0 zz\n")             # bad measure
        with open(os.path.join(d, "amp.ac1"), "wb") as fh:
            fh.write(b"\x04\x00\x00\x00binary")
        ds = load_run(d, "amp")
        w = "\n".join(ds.warnings)
        self.assertIn("amp.tr3", w)
        self.assertIn("amp.fe0: not readable yet", w)
        self.assertIn("amp.ma1", w)
        self.assertIn("amp.ac1: not an ASCII post file", w)
        self.assertEqual([t.analysis for t in ds.tables], ["ac", "dc", "hb", "pn", "tran"])
        self.assertIn("gain_dc", ds.scalars)

    def test_scalar_name_clashes(self):
        d = self.path("clash")
        os.makedirs(d)
        for name, title in (("amp.mt0", "a"), ("amp.mt1", "b"), ("amp.ma0", "c")):
            synth.write_measure(os.path.join(d, name), [(title, ["gain", "only_" + title, "temper", "alter#"],
                                                         [[1.0 if title == "a" else 2.0, 5.0, 25.0, 1.0]])])
        ds = load_run(d, "amp")
        self.assertEqual(sorted(ds.scalars), ["ac:gain", "only_a", "only_b", "only_c", "tran:gain", "tran:gain#1"])
        self.assertEqual(ds.scalars["tran:gain"], 1.0)
        self.assertEqual(ds.scalars["tran:gain#1"], 2.0)

    def test_touchstone_in_run(self):
        d = self.path("ts")
        os.makedirs(d)
        write_touchstone(os.path.join(d, "amp.s2p"), [1e9, 2e9], np.zeros((2, 2, 2)) + 0.25j)
        ds = load_run(d, "amp")
        self.assertEqual([t.analysis for t in ds.tables], ["sparam"])
        np.testing.assert_allclose(ds.table("sparam").wave("s21").y, [0.25j, 0.25j])

    def test_runset_monte_and_stats(self):
        out = self.path("output")
        synth.demo_output(out, "amp", seed=2)
        rs = load_output(out, "amp")
        self.assertEqual(rs.labels, ["ff_m40", "ss_125", "tt_27"])
        names, labels, arr = rs.measure_table()
        self.assertEqual(names, ["trise", "tdelay", "vfinal"])
        self.assertEqual(arr.shape, (3, 3))
        j = labels.index("ss_125")
        self.assertAlmostEqual(arr[0, j], 1.15e3 * 1e-9 * np.log(9.0), delta=1e-12)
        mc = rs.monte_table("trise")
        self.assertEqual(list(mc), ["tt_27"])
        self.assertEqual(mc["tt_27"].size, 30)
        # sample order: chunk 1-15 then 16-30, rows in file order (the index column of the chunks says so)
        idx = np.concatenate([np.asarray(ds.info["measures"]["amp.mt0"].as_columns()["index"])
                              for _, _, ds in rs.chunks["tt_27"]])
        np.testing.assert_array_equal(idx, np.arange(1, 31))
        st = stats(list(mc["tt_27"]) + [None, float("nan")])
        v = mc["tt_27"]
        self.assertEqual((st["n"], st["n_failed"]), (30, 2))
        self.assertAlmostEqual(st["mean"], float(np.mean(v)), places=20)
        self.assertAlmostEqual(st["std"], float(np.std(v, ddof=1)), places=20)
        self.assertEqual((st["min"], st["max"], st["median"]), (float(v.min()), float(v.max()), float(np.median(v))))
        self.assertTrue(np.isnan(stats([])["mean"]))
        self.assertTrue(np.isnan(stats([1.0])["std"]))
        self.assertEqual(check_spec(1.0, 0.5, 1.5), "pass")
        self.assertEqual(check_spec(2.0, None, 1.5), "fail")
        self.assertEqual(check_spec(0.1, 0.5, None), "fail")
        # a missing or failed value with a limit set is a fail (the specification is not demonstrated)
        self.assertEqual(check_spec(None, 0, 1), "fail")
        self.assertEqual(check_spec(float("nan"), 0, 1), "fail")
        self.assertEqual(check_spec(float("nan"), None, 1), "fail")
        self.assertEqual(check_spec("failed", 0, None), "fail")
        self.assertEqual(check_spec(1.0, None, None), "n/a")
        self.assertEqual(check_spec(None, None, None), "n/a")
        self.assertEqual(check_spec(float("nan"), None, None), "n/a")
        p = self.path("m.csv")
        export_measures_csv(p, rs, {"trise": (1e-9, 2.4e-6), "tdelay": {"lo": 0.0, "hi": 1.0}})
        with open(p) as fh:
            rows = list(csv.DictReader(fh))
        r = [x for x in rows if x["measure"] == "trise" and x["run"] == "ss_125"][0]
        self.assertEqual((r["kind"], r["result"]), ("scalar", "fail"))        # 2.53 us > 2.4 us
        r = [x for x in rows if x["measure"] == "trise" and x["kind"] == "monte"][0]
        self.assertEqual((r["run"], r["n"]), ("tt_27", "30"))
        self.assertEqual(float(r["value"]), float(np.mean(v)))
        self.assertEqual(r["result"], "fail")                                # max 2.44 us > 2.4 us

        # a failed measure with a spec is a fail (as in the viewer); a run without the measure stays n/a
        def results(specs):
            export_measures_csv(p, rs, specs)
            with open(p) as fh:
                return dict(((x["measure"], x["run"], x["kind"]), x["result"]) for x in csv.DictReader(fh))
        self.assertEqual(results({"trise": (1e-9, 3e-6)})[("trise", "tt_27", "monte")], "pass")
        rs.runs["ss_125"].scalars["vfinal"] = float("nan")
        del rs.runs["ff_m40"].scalars["vfinal"]
        rs.chunks["tt_27"][0][2].scalars["trise"][3] = float("nan")     # one failed Monte Carlo sample
        res = results({"trise": (1e-9, 3e-6), "vfinal": (0.0, None)})
        self.assertEqual(res[("vfinal", "ss_125", "scalar")], "fail")
        self.assertEqual(res[("vfinal", "ff_m40", "scalar")], "n/a")
        self.assertEqual(res[("vfinal", "tt_27", "scalar")], "pass")
        self.assertEqual(res[("trise", "tt_27", "monte")], "fail")
        rs.runs["ss_125"].scalars["tdelay"] = [1e-9, float("nan")]            # per-sample values in one run
        res = results({"tdelay": (0.0, 1e-6)})
        self.assertEqual(res[("tdelay", "ss_125", "scalar")], "n/a")         # judged in its monte row
        self.assertEqual(res[("tdelay", "ss_125", "monte")], "fail")         # one failed sample

    def test_monte_chunk_order_independent_of_dir_names(self):
        out = self.path("o2")
        synth.demo_run(os.path.join(out, "c__mc16-20"), "amp", seed=1, nominal=False, mc_samples=5, mc_first=16)
        synth.demo_run(os.path.join(out, "c__mc1-15"), "amp", seed=2, nominal=False, mc_samples=15, mc_first=1)
        rs = load_output(out, "amp")
        self.assertEqual(rs.labels, ["c"])
        self.assertEqual([c[0] for c in rs.chunks["c"]], [1, 16])
        self.assertEqual(rs.monte_table("tdelay")["c"].size, 20)
        self.assertFalse(rs.warnings)

    def test_sweep_unit_of_a_swept_source(self):
        """The deck in the run directory says vg is a top-level V source: the sweep carries V (560 mV, not 560 m);
        a parameter sweep keeps no unit; TEMP is °C; a .DC source sweep gets V on its x axis."""
        from hspicetool.gui.viewer import compute as C
        vg = [0.50, 0.56, 0.62]
        for var, src_line, unit in (("vg", "vg g 0 dc 0.6", "V"), ("ibias", "ibias d 0 dc 1m", "A"),
                                    ("wn", ".param wn=1u", ""), ("TEMP", "", "°C"),
                                    ("vsub", ".subckt cell a\nvsub a 0 1\n.ends", "")):
            d = self.path("run_" + var)
            os.makedirs(d)
            synth.write_deck(os.path.join(d, "lna.sp"), [l for l in (src_line, "p1 in 0 port=1", "p2 out 0 port=2",
                             ".AC POI 1 2.4G SWEEP %s POI 3 0.5 0.56 0.62" % var, ".LIN noisecalc=1") if l])
            tables = [((v,), np.array([2.4e9]), {"nfmin": np.array([1.30 + abs(v - 0.56)])})
                      for v in vg]
            synth.write_post(os.path.join(d, "lna.ac0"), "HERTZ", ["nfmin"], tables, sweep_names=[var])
            tab = load_run(d, "lna").table("ac")
            self.assertIsNotNone(tab, var)
            self.assertEqual(tab.sweep_unit, unit, var)
            s = C.lna_summary(tab)
            self.assertEqual(s["at_unit"], unit if unit else "", var)
            self.assertAlmostEqual(s["at"], 0.56, places=6)
            self.assertEqual(C.derived_table(tab, "points").xunit, unit, var)
            row = C._lna_rows("at", C.DataContext([load_run(d, "lna", label="r")]), "ac", ["r"])[0]
            if unit != "°C":                                 # (a temperature of 0.56 °C is not a realistic case)
                self.assertEqual(row.text(), {"V": "560 mV", "A": "560 mA", "": "0.56"}[unit], var)
        # .DC of a source: the x axis carries V
        d = self.path("run_dc")
        os.makedirs(d)
        synth.write_deck(os.path.join(d, "amp.sp"), ["vin in 0 dc 0", ".dc vin 0 1.2 0.6"])
        x = np.array([0.0, 0.6, 1.2])
        synth.write_post(os.path.join(d, "amp.sw0"), "vin", ["v(out"], [((), x, {"v(out": x / 2})])
        self.assertEqual(load_run(d, "amp").table("dc").xunit, "V")

    def test_observed_dc_volts(self):
        """(i) .sw0 written with x VOLTS for `.DC vin 0 1 0.1` (first server run): read through the deck hint, x unit
        V, the deck's sweep variable kept in info['deck_sweep'], nothing inferred. The unit comes from the deck's
        variable when the file's x name differs (rule test on synthetic names: current source A, .PARAM none)."""
        x = np.round(np.arange(11) * 0.1, 10)
        for var, lines, unit in (("vin", ["vin in 0 dc 1"], "V"), ("iin", ["iin 0 in dc 1m"], "A"),
                                 ("pv", [".param pv=1"], "")):
            d = self.path("run_" + var)
            os.makedirs(d)
            synth.write_deck(os.path.join(d, "rc.sp"), lines + [".dc %s 0 1 0.1" % var])
            synth.write_post(os.path.join(d, "rc.sw0"), "VOLTS", ["v(in", "v(out", "i(vin"],
                             [((), x, {"v(in": x, "v(out": x, "i(vin": np.zeros(11)})])
            ds = load_run(d, "rc")
            tab = ds.table("dc")
            self.assertIsNotNone(tab, ds.warnings)
            self.assertEqual((tab.xname, tab.xunit, tab.info["deck_sweep"]), ("VOLTS", unit, var))
            self.assertEqual(tab.info["n_sweep"], 0)
            np.testing.assert_array_equal(tab.x(0), x)
            self.assertFalse([w for w in ds.warnings if "inferred" in w], ds.warnings)

    def test_missing_measure_file_warning(self):
        """(v) two .TRAN statements with .MEASURE TRAN lines and only .mt1 present: a warning names rc.mt0."""
        d = self.path("meas")
        os.makedirs(d)
        deck = ["vin in 0 dc 1", ".TRAN 10n 10u", ".TRAN 10n 10u SWEEP cval POI 3 0.5n 1n 2n", ".AC DEC 20 1k 100MEG",
                ".MEASURE TRAN trise TRIG v(out) VAL=0.1 RISE=1 TARG v(out) VAL=0.9 RISE=1",
                ".MEASURE AC gdc FIND vdb(out) AT=1k"]
        synth.write_deck(os.path.join(d, "rc.sp"), deck)
        rows = [[c, 2.2e-6 * c / 1e-9, 27.0, 1.0] for c in (0.5e-9, 1e-9, 2e-9)]
        synth.write_measure(os.path.join(d, "rc.mt1"), [("rc", ["cval", "trise", "temper", "alter#"], rows)])
        synth.write_measure(os.path.join(d, "rc.ma0"), [("rc", ["gdc", "temper", "alter#"], [[-1e-4, 27.0, 1.0]])])
        ds = load_run(d, "rc")
        w = [x for x in ds.warnings if "missing: the deck has" in x]
        self.assertEqual(len(w), 1, ds.warnings)
        self.assertTrue(w[0].startswith("rc.mt0 missing: the deck has 2 .TRAN statement(s) and .MEASURE TRAN lines"),
                        w[0])
        self.assertIn("found: rc.mt1", w[0])
        self.assertIn("measures of statement 1 (.TRAN 10n 10u) are not available", w[0])
        # .ma0 missing as well
        os.unlink(os.path.join(d, "rc.ma0"))
        w = [x for x in load_run(d, "rc").warnings if "missing: the deck has" in x]
        self.assertEqual([x.split(" ")[0] for x in w], ["rc.mt0", "rc.ma0"])
        # every file present, or no .MEASURE line of that type: no warning
        synth.write_measure(os.path.join(d, "rc.mt0"), [("rc", ["trise", "temper", "alter#"], [[2.2e-6, 27.0, 1.0]])])
        synth.write_measure(os.path.join(d, "rc.ma0"), [("rc", ["gdc", "temper", "alter#"], [[-1e-4, 27.0, 1.0]])])
        self.assertFalse([x for x in load_run(d, "rc").warnings if "missing: the deck has" in x])
        os.unlink(os.path.join(d, "rc.mt0"))
        synth.write_deck(os.path.join(d, "rc.sp"), deck[:4] + deck[5:])
        self.assertFalse([x for x in load_run(d, "rc").warnings if "missing: the deck has" in x])

    def _two_tran_files(self, d, layout, swept):
        """Results of a setup with two .TRAN (the second swept over cval when `swept`) and one .AC, written either
        as one deck (layout 'one': rc.tr0 rc.tr1 rc.mt0 rc.mt1) or as two deck parts (layout 'parts': rc.* and
        rc__p2.*, as deck.write_run writes them). Same numbers in both layouts."""
        os.makedirs(d)
        tr2 = ".TRAN 10n 10u" + (" SWEEP cval POI 3 0.5n 1n 2n" if swept else "")
        meas = [".MEASURE TRAN trise TRIG v(out) VAL=0.1 RISE=1 TARG v(out) VAL=0.9 RISE=1",
                ".MEASURE TRAN vfinal FIND v(out) AT=9u", ".MEASURE AC gdc FIND vdb(out) AT=1k"]
        x = np.arange(1, 6) * 1e-9
        f = np.array([1e3, 1e4, 1e5])
        cs = (0.5e-9, 1e-9, 2e-9)
        if swept:
            tabs2 = [((c,), x, {"v(out": x * c * 1e9}) for c in cs]
            rows2 = [[c, 2.2e-6 * c / 1e-9, 0.99, 27.0, 1.0] for c in cs]
            cols2 = ["cval", "trise", "vfinal", "temper", "alter#"]
        else:
            tabs2 = [((), x, {"v(out": x * 3})]
            rows2 = [[4.4e-6, 0.98, 27.0, 1.0]]
            cols2 = ["trise", "vfinal", "temper", "alter#"]
        p1 = lambda s: os.path.join(d, "rc." + s)
        p2 = (lambda s: os.path.join(d, "rc__p2." + s)) if layout == "parts" else None
        if layout == "one":
            synth.write_deck(p1("sp"), [".TRAN 10n 10u", tr2, ".AC DEC 20 1k 100MEG"] + meas)
        else:
            synth.write_deck(p1("sp"), [".TRAN 10n 10u", ".AC DEC 20 1k 100MEG"] + meas)
            synth.write_deck(p2("sp"), [tr2] + meas[:2])
        synth.write_post(p1("tr0"), "TIME", ["v(out"], [((), x, {"v(out": x})])
        synth.write_post(p1("ac0"), "HERTZ", ["v(out"], [((), f, {"v(out": f * (1 + 1j)})])
        synth.write_measure(p1("mt0"), [("rc", ["trise", "vfinal", "temper", "alter#"], [[2.2e-6, 0.999, 27.0, 1.0]])])
        synth.write_measure(p1("ma0"), [("rc", ["gdc", "temper", "alter#"], [[-1e-4, 27.0, 1.0]])])
        synth.write_lis(p1("lis"), "concluded")
        if layout == "one":
            synth.write_post(p1("tr1"), "TIME", ["v(out"], tabs2, sweep_names=["cval"] if swept else ())
            synth.write_measure(p1("mt1"), [("rc", cols2, rows2)])
        else:
            synth.write_post(p2("tr0"), "TIME", ["v(out"], tabs2, sweep_names=["cval"] if swept else ())
            synth.write_measure(p2("mt0"), [("rc", cols2, rows2)])
            synth.write_lis(p2("lis"), "error")

    def test_load_run_parts(self):
        """Two deck parts load into one dataset named as the one-deck layout was: tables tran, tran#1, ac; the
        measures of part 2's .mt0 where an .mt1's were ('trise#1'); RunSet.measure_table() as before."""
        for swept in (True, False):
            sets = {}
            for layout in ("one", "parts"):
                out = self.path("%s_%s" % (layout, swept), "output")
                self._two_tran_files(os.path.join(out, "nominal_27C"), layout, swept)
                ds = load_run(os.path.join(out, "nominal_27C"), "rc")
                sets[layout] = (ds, load_output(out, "rc"))
            one, parts = sets["one"][0], sets["parts"][0]
            self.assertEqual([t.analysis for t in parts.tables], ["ac", "tran", "tran#1"])
            self.assertEqual([t.analysis for t in parts.tables], [t.analysis for t in one.tables])
            self.assertEqual(os.path.basename(parts.table("tran#1").info["path"]), "rc__p2.tr0")
            self.assertEqual(parts.table("tran#1").n_members(), 3 if swept else 1)
            self.assertEqual(list(parts.scalars), list(one.scalars))
            for k in one.scalars:
                np.testing.assert_allclose(parts.scalars[k], one.scalars[k], rtol=1e-6)
            self.assertIn("trise#1", parts.scalars)
            self.assertEqual(isinstance(parts.scalars["trise#1"], list), swept)
            self.assertEqual(sorted(parts.info["measures"]), ["rc.ma0", "rc.mt0", "rc__p2.mt0"])
            if swept:                                              # the sweep column of part 2's .mt0 is cval
                self.assertEqual(parts.info["measures"]["rc__p2.mt0"].sweep_columns, ["cval"])
            # per-part record: deck path, listing facts, files; part 1's listing stays in info['lis']
            recs = parts.info["parts"]
            self.assertEqual([(r["index"], r["stem"]) for r in recs], [(1, "rc"), (2, "rc__p2")])
            self.assertEqual([os.path.basename(r["deck"]) for r in recs], ["rc.sp", "rc__p2.sp"])
            self.assertEqual([r["lis"].status for r in recs], ["ok", "error"])
            self.assertEqual(parts.info["lis"].status, "ok")
            self.assertEqual([[os.path.basename(f.path) for f in r["files"]] for r in recs],
                             [["rc.ac0", "rc.ma0", "rc.lis", "rc.mt0", "rc.tr0"],      # find_outputs order
                              ["rc__p2.lis", "rc__p2.mt0", "rc__p2.tr0"]])
            self.assertEqual([h.kind for h in recs[1]["hints"]], ["tran"])
            self.assertTrue(any(w.startswith("rc__p2.lis: listing status error") for w in parts.warnings))
            self.assertFalse([w for w in parts.warnings if "missing: the deck has" in w], parts.warnings)
            n1, l1, a1 = sets["one"][1].measure_table()
            n2, l2, a2 = sets["parts"][1].measure_table()
            self.assertEqual((n2, l2), (n1, l1))
            np.testing.assert_allclose(a2, a1, rtol=1e-6)
            self.assertEqual(sorted(n2), ["gdc", "trise", "vfinal"] if swept
                             else ["gdc", "trise", "trise#1", "vfinal", "vfinal#1"])

    def test_part_without_deck_not_loaded(self):
        d = self.path("output", "r")
        self._two_tran_files(d, "parts", True)
        os.unlink(os.path.join(d, "rc__p2.sp"))
        touch(os.path.join(d, "rc__p02.sp"))                      # not a part name (leading zero)
        touch(os.path.join(d, "rc__p1.sp"))                       # part 1 is rc.sp
        ds = load_run(d, "rc")
        self.assertEqual([r["stem"] for r in ds.info["parts"]], ["rc"])
        self.assertEqual([t.analysis for t in ds.tables], ["ac", "tran"])
        self.assertNotIn("rc__p2.mt0", ds.info["measures"])
        self.assertNotIn("trise#1", ds.scalars)

    def test_export_csv(self):
        x = np.linspace(0, 1, 7) * 1e-9
        a = Waveform(x, np.sin(x * 1e9) / 3.0, name="v(a)", unit="V", xname="TIME", xunit="s")
        b = Waveform(x, np.exp(1j * x * 1e9) / 7.0, name="v(b)", unit="V", xname="TIME", xunit="s")
        p = self.path("w.csv")
        export_csv(p, [a, b])
        with open(p) as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], ["TIME [s]", "v(a) [V]", "v(b) [V] (re)", "v(b) [V] (im)"])
        arr = np.array([[float(v) for v in r] for r in rows[1:]])
        np.testing.assert_array_equal(arr[:, 0], x)
        np.testing.assert_array_equal(arr[:, 1], a.y)
        np.testing.assert_array_equal(arr[:, 2] + 1j * arr[:, 3], b.y)
        c = Waveform(x[:4] * 2, x[:4], name="v(c)", xname="TIME", xunit="s")
        export_csv(p, [a, c])
        with open(p) as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], ["TIME [s] (v(a))", "v(a) [V]", "TIME [s] (v(c))", "v(c)"])
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[-1][2:], ["", ""])


if __name__ == "__main__":
    unittest.main()
