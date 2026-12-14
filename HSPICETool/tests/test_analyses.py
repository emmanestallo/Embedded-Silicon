"""Tests of hspicetool.analyses: every registry entry emits a well-formed statement and validates."""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool import analyses as A  # noqa: E402
from hspicetool import netlist as N  # noqa: E402

# a sample value per field kind (used where a required field has no default)
SAMPLE = {"num": "1n", "int": "2", "bool": "1", "text": "x", "node": "n1", "nodes": "n1 n2",
          "outvar": "v(out)", "outvars": "v(out) v(a,b)", "vsource": "vin", "isource": "iin",
          "source": "vin", "element": "r1", "port": "1", "param": "p1", "sweepvar": "vin",
          "freqsweep": "DEC 10 1 1g", "numlist": "1 2", "choice": None}
SPECIAL = {("LSTB", "vsource"): "vlstb", ("PTDNOISE", "time"): "lin 3 0 2n",
           ("ENVOSC", "probenode"): "n1,n2,0.5", ("DISTO", "rload"): "rload"}
DC_MIN = {"var1": "vin", "start1": "0", "stop1": "1", "step1": "0.1"}


def entry(key, values=None, sweep=None, enabled=True):
    return SimpleNamespace(type=key, enabled=enabled, values=dict(values or {}), sweep=sweep)


def minimal(d):
    vals = A.default_values(d.key)
    for f in d.fields:
        if f.required and not vals.get(f.name):
            vals[f.name] = SPECIAL.get((d.key, f.name), f.choices[0] if f.choices else SAMPLE[f.kind])
    if d.key == "DC":
        vals.update(DC_MIN)
    return vals


def prereqs(d):
    return [entry(group[0], minimal(A.get(group[0]))) for group in d.requires]


class Registry(unittest.TestCase):
    def test_tabs_and_keys(self):
        main = {d.key for d in A.defs("main")}
        rf = {d.key for d in A.defs("rf")}
        self.assertEqual(main, {"OP", "DC", "AC", "NOISE", "TRAN", "TRANNOISE", "TF", "PZ", "SENS", "DCMATCH",
                                "ACMATCH", "LSTB", "DISTO", "FFT", "FOUR", "STATEYE"})
        self.assertEqual(rf, {"LIN", "LINNF", "HB", "HBOSC", "HBAC", "HBNOISE", "HBXF", "HBLSP", "HBLIN", "SN", "SNOSC",
                              "SNAC", "SNNOISE", "SNXF", "SNFT", "PHASENOISE", "ACPHASENOISE", "PTDNOISE",
                              "ENV", "ENVOSC", "ENVFFT"})
        for d in A.defs():
            self.assertTrue(d.help and d.label and d.statement.startswith("."), d.key)
            self.assertIn("Syntax", d.help, d.key)
            for f in d.fields:
                self.assertTrue(f.label, (d.key, f.name))
                self.assertIn(f.kind, SAMPLE, (d.key, f.name))
                self.assertIn(f.emit, ("pos", "kw", "kwsp", "flag", "none"))
                if f.kind == "choice":
                    self.assertTrue(f.choices)

    def test_every_analysis_emits_and_round_trips(self):
        for d in A.defs():
            e = entry(d.key, minimal(d))
            ctx = A.Context([e] + prereqs(d))
            lines = A.emit(e, ctx)
            self.assertTrue(lines, d.key)
            self.assertEqual(N.tokenize(lines[-1])[0].upper(), d.statement, d.key)
            for ln in lines:
                self.assertTrue(N.balanced(ln), ln)
                toks = N.tokenize(ln)
                self.assertEqual(N.tokenize(" ".join(toks)), toks, ln)
                self.assertNotIn("\n", ln)
            self.assertEqual(A.validate(e, ctx), [], (d.key, lines))

    def test_validate_flags_missing_required_and_prereqs(self):
        for d in A.defs():
            full = minimal(d)
            for f in d.fields:
                if not f.required:
                    continue
                vals = dict(full)
                vals[f.name] = ""
                e = entry(d.key, vals)
                probs = A.validate(e, A.Context([e] + prereqs(d)))
                self.assertIn("%s is required" % f.label, probs, (d.key, f.name))
            if d.requires:
                e = entry(d.key, full)
                probs = A.validate(e, A.Context([e]))
                self.assertEqual(sum("needs an enabled" in p for p in probs), len(d.requires), (d.key, probs))
                # a disabled prerequisite does not count
                pre = [entry(g[0], minimal(A.get(g[0])), enabled=False) for g in d.requires]
                probs = A.validate(e, A.Context([e] + pre))
                self.assertTrue(any("needs an enabled" in p for p in probs), d.key)

    def test_specific_prerequisites(self):
        def needs(key, ctx_keys):
            e = entry(key, minimal(A.get(key)))
            return [p for p in A.validate(e, A.Context([e] + [entry(k, minimal(A.get(k))) for k in ctx_keys]))
                    if "needs an enabled" in p]
        self.assertTrue(needs("NOISE", []))
        self.assertFalse(needs("NOISE", ["AC"]))
        self.assertTrue(needs("FFT", ["AC"]))
        self.assertFalse(needs("FFT", ["TRAN"]))
        for k in ("HBAC", "HBNOISE", "HBXF"):
            self.assertTrue(needs(k, []))
            self.assertFalse(needs(k, ["HB"]))
            self.assertFalse(needs(k, ["HBOSC"]))
        for k in ("SNAC", "SNNOISE", "SNXF", "PTDNOISE"):
            self.assertTrue(needs(k, ["HB"]))
            self.assertFalse(needs(k, ["SN"]))
        self.assertTrue(needs("PHASENOISE", ["HB", "SN"]))
        self.assertFalse(needs("PHASENOISE", ["HBOSC"]))
        self.assertFalse(needs("PHASENOISE", ["SNOSC"]))


class RF(unittest.TestCase):
    def test_rf_templates(self):
        for kw, items in A.PROBE_TEMPLATES.items():
            if items:
                self.assertIn(kw, A.PROBE_KEYWORDS, kw)
            for label, tpl, hlp in items:
                toks = N.tokenize(tpl)
                self.assertEqual(N.tokenize(" ".join(toks)), toks, tpl)
        for kw in ("HB", "HBTRAN", "HBNOISE", "HBXF", "HBLIN", "HBLSP", "SN", "SNFD", "SNNOISE", "SNXF",
                   "PHASENOISE", "ACPHASENOISE", "PTDNOISE", "ENV", "TRANNOISE"):
            self.assertTrue(A.PROBE_TEMPLATES.get(kw), kw)
        hb = [t[1] for t in A.PROBE_TEMPLATES["HB"]]
        for want in ("p(rload)[2,-1]", "hertz[1]", "vm(out)[1]", "v(out)[1,-1]",
                     "par('10.*LOG(P(rload)[1,0]/1.e-3)')"):
            self.assertIn(want, hb)
        self.assertIn("v(out)[1,-1]", N.tokenize(".PROBE HB v(out)[1,-1] p(r1)[2, -1]"))
        for kw in ("HB", "HBNOISE", "PHASENOISE", "ACPHASENOISE", "PTDNOISE", "HBTRAN"):
            self.assertTrue(A.MEASURE_TEMPLATES.get(kw), kw)
        bodies = [t[1] for items in A.MEASURE_TEMPLATES.values() for t in items]
        self.assertIn("FIND '10.*LOG(P(Rload)[1,0]/1.e-3)' AT=1e-5", bodies)
        self.assertIn("RMSJITTER phnoise from 1K to 100K units = rad", bodies)
        everything = " ".join(t[1] for tab in (A.PROBE_TEMPLATES, A.MEASURE_TEMPLATES)
                              for items in tab.values() for t in items)
        for typo in ("phnz", "ssnf ssnf", "trstab"):                 # manual typos are not generated
            self.assertNotIn(typo, everything.lower())

    def test_source_templates(self):
        text = " ".join(t[1].lower() for t in A.SOURCE_TEMPLATES)
        for want in (" hb ", "hbac", "snac", "tranforhb=1", "power=1", "power=dbm", "hboscvprobe",
                     "hb pin:w 0 1 2", "hb 0.2 0. 1 1 -1 2"):
            self.assertIn(want, text)
        for label, tpl, hlp in A.SOURCE_TEMPLATES:
            self.assertTrue(hlp, label)
            for line in tpl.splitlines():
                self.assertTrue(N.balanced(line), line)
        self.assertIn("starting at 1", A.SOURCE_TEMPLATES_NOTE)
        self.assertIn("90", A.SOURCE_TEMPLATES_NOTE)

    def test_only_last_one_used(self):
        for key, pre in (("HBAC", "HB"), ("SNAC", "SN"), ("HBXF", "HB")):
            a, b = entry(key, minimal(A.get(key))), entry(key, minimal(A.get(key)))
            ctx = A.Context([a, b] + ([entry(pre, minimal(A.get(pre)))] if pre else []))
            self.assertTrue(any("only the last one is used" in p for p in A.validate(a, ctx)), key)
            b.enabled = False
            self.assertFalse(any("only the last" in p for p in A.validate(a, ctx)), key)
        for key in ("HB", "SN"):          # no requirement: a repeated one goes into a deck of its own (deck.py)
            self.assertTrue(A.splits_repeats(A.get(key)), key)
            a, b = entry(key, minimal(A.get(key))), entry(key, minimal(A.get(key)))
            self.assertFalse(any("only the last" in p for p in A.validate(a, A.Context([a, b]))), key)

    def test_sweeps_belong_on_hb(self):
        e = entry("HBAC", minimal(A.get("HBAC")), A.Sweep("param", var="pin", type="LIN", start="0",
                                                          stop="1", step="3"))
        probs = A.validate(e, A.Context([e, entry("HB", minimal(A.get("HB")))]))
        self.assertTrue(any(".HB / .SN" in p for p in probs), probs)
        hb = entry("HB", {"tones": "900MEG 910MEG", "nharms": "11 11", "intmodmax": "7"},
                   A.Sweep("param", var="Pin:dBm", type="STEP", start="-50.0", stop="0.0", step="2.0"))
        self.assertEqual(A.emit(hb), [".HB TONES=900MEG 910MEG NHARMS=11,11 INTMODMAX=7 SWEEP Pin:dBm -50.0 0.0 2.0"])
        self.assertEqual(A.validate(hb, A.Context([hb])), [])

    def test_indexed_outputs_validate(self):
        e = entry("ENVFFT", minimal(A.get("ENVFFT")))
        self.assertEqual(A.emit(e), [".ENVFFT v(out)[1]"])
        self.assertEqual(A.validate(e, A.Context([e, entry("ENV", minimal(A.get("ENV")))])), [])

    def test_hblsp_two_ports(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "n.sp")
            with open(p, "w") as fh:
                fh.write("t\np1 a 0 port=1\np2 b 0 port=2\np3 c 0 port=3\n.end\n")
            nl = N.scan(p)
        e = entry("HBLSP", minimal(A.get("HBLSP")))
        self.assertTrue(any("two-port" in m for m in A.validate(e, A.Context([e], nl))))

    def test_rf_notes(self):
        hb = entry("HB", minimal(A.get("HB")))
        self.assertEqual(A.rf_notes([entry("SENS"), entry("TRAN")], ["lx7(m1)"]), [])
        notes = A.rf_notes([hb, entry("SENS"), entry("DCMATCH"), entry("DISTO")],
                           ["v(out)[1] lx7(m1)", "par('lx7(x1.m1)/lx4(x1.m1)') m1:cggbo"])
        txt = "\n".join(notes)
        for want in (".SENS", ".DCMATCH", ".DISTO", "element-template", "lx7(m1)", "m1:cggbo"):
            self.assertIn(want, txt)
        self.assertFalse(any("v(out)[1]" in n for n in notes))
        env = A.rf_notes([hb, entry("ENV", minimal(A.get("ENV")))])
        self.assertTrue(any("HB_WARN.10" in n for n in env))
        disabled = entry("HB", minimal(A.get("HB")), enabled=False)
        self.assertEqual(A.rf_notes([disabled, entry("SENS")]), [])


class ReviewFixes(unittest.TestCase):
    def test_sn_modes_exclusive(self):                                   # item 1
        for key in ("SN", "SNOSC"):
            extra = {"oscnode": "n1"} if key == "SNOSC" else {}
            per = entry(key, dict(A.default_values(key), mode="period", tres="10p", period="1n", **extra))
            line = A.emit(per)[0]
            self.assertIn("TRES=10p PERIOD=1n", line)
            self.assertNotIn("TONE=", line)
            self.assertNotIn("NHARMS=", line)
            self.assertEqual(A.validate(per), [])
            per.values["tres"] = ""
            self.assertTrue(any("TRES" in p for p in A.validate(per)))
            tone = entry(key, dict(A.default_values(key), mode="tone", tres="10p", period="1n", **extra))
            line = A.emit(tone)[0]
            self.assertIn("TONE=1G NHARMS=8", line)
            self.assertNotIn("TRES=", line)
            self.assertNotIn("PERIOD=", line)
            tone.values["tres"] = "garbage("                           # unused mode: not validated
            self.assertEqual(A.validate(tone), [])
            tone.values["nharms"] = ""
            self.assertTrue(any("NHARMS" in p for p in A.validate(tone)))

    def test_mode_excluded_fields_public(self):
        """Public helper used by the GUI form; the old private name stays an alias."""
        self.assertIs(A._mode_excluded, A.mode_excluded_fields)
        self.assertIn("mode_excluded_fields", A.__all__)
        for key in ("SN", "SNOSC"):
            d = A.get(key)
            self.assertEqual(A.mode_excluded_fields(d, entry(key, {"mode": "period"})), {"tone", "nharms"})
            self.assertEqual(A.mode_excluded_fields(d, {"mode": "tone"}), {"tres", "period"})   # plain dict
            self.assertEqual(A.mode_excluded_fields(d, {"mode": "TONE"}), {"tres", "period"})
            default_mode = d.field("mode").default.lower()
            self.assertEqual(A.mode_excluded_fields(d, {}), A.mode_excluded_fields(d, {"mode": default_mode}))
        self.assertEqual(A.mode_excluded_fields(A.get("TRAN"), {}), set())
        self.assertEqual(A.mode_excluded_fields(A.get("HB"), entry("HB")), set())

    def test_lin_sweep_never_dropped(self):                              # item 2
        lin = entry("LIN", {"fsweep": "dec 10 1meg 10g"}, A.Sweep("param", var="cl", type="LIN", start="1p",
                                                                  stop="2p", step="3"))
        ac = entry("AC", {"fsweep": "lin 11 1g 2g"})
        ctx = A.Context([ac, lin])
        self.assertEqual(A.emit(ac, ctx), [".AC LIN 11 1g 2g SWEEP cl LIN 3 1p 2p"])
        self.assertEqual(A.emit(lin, ctx), [".LIN"])
        self.assertEqual(A.validate(lin, ctx), [])
        ac.sweep = A.Sweep("data", data="d1")
        probs = A.validate(lin, ctx)
        self.assertTrue(any("own SWEEP" in p for p in probs), probs)
        self.assertEqual(A.emit(ac, ctx), [".AC LIN 11 1g 2g SWEEP DATA=d1"])
        # a second AC entry does not get the LIN sweep
        ac.sweep = None
        ac2 = entry("AC", {"fsweep": "dec 1 1 10"})
        self.assertEqual(A.emit(ac2, A.Context([ac, ac2, lin])), [".AC DEC 1 1 10"])
        # NOISE / LSTB / DISTO next to a LIN-generated .AC: no "needs .AC"
        for key in ("NOISE", "LSTB", "DISTO", "ACMATCH", "ACPHASENOISE"):
            e = entry(key, minimal(A.get(key)))
            probs = A.validate(e, A.Context([lin, e]))
            self.assertFalse(any("needs an enabled" in p for p in probs), (key, probs))
        lin.enabled = False
        e = entry("NOISE", minimal(A.get("NOISE")))
        self.assertTrue(any("needs an enabled" in p for p in A.validate(e, A.Context([lin, e]))))

    def test_outputs_element_and_par(self):                              # item 5
        hb = entry("HB", minimal(A.get("HB")))
        sn = entry("SN", minimal(A.get("SN")))
        osc = entry("HBOSC", minimal(A.get("HBOSC")))
        tr = entry("TRAN", minimal(A.get("TRAN")))
        cases = [("HBNOISE", "output", "rout", hb), ("SNNOISE", "output", "rout", sn),
                 ("PHASENOISE", "output", "rload", osc), ("TRANNOISE", "output", "r1", tr),
                 ("FFT", "output", "par('v(1) + v(2)')", tr), ("SNFT", "output", "par('v(1)-v(2)')", sn)]
        for key, fld, val, pre in cases:
            e = entry(key, dict(minimal(A.get(key)), **{fld: val}))
            self.assertEqual(A.validate(e, A.Context([e, pre])), [], (key, val))
        e = entry("TF", dict(minimal(A.get("TF")), output="rout"))
        self.assertTrue(any("not an output variable" in p for p in A.validate(e)))
        e = entry("FFT", dict(minimal(A.get("FFT")), output="rout"))
        self.assertTrue(any("not an output variable" in p for p in A.validate(e, A.Context([e, tr]))))

    def test_index_term_brackets(self):                                  # item 6
        # syntax line: output insrc sweep [indices] (the manual also has examples with the term before the sweep)
        e = entry("SNNOISE", {"output": "v(vo)", "insrc": "vsin", "indices": "0,1", "fsweep": "dec 100 1e6 1e9"})
        self.assertEqual(A.emit(e), [".SNNOISE v(vo) vsin DEC 100 1e6 1e9 [0,1]"])
        for txt in ("[0,1]", "0 1", " [0, 1] "):
            e.values["indices"] = txt
            self.assertEqual(A.emit(e), [".SNNOISE v(vo) vsin DEC 100 1e6 1e9 [0,1]"])
        e = entry("HBNOISE", {"output": "rout", "insrc": "rsrc", "indices": "1,-1", "fsweep": "lin 11 0.90g 0.92g",
                              "listcount": "3"})
        self.assertEqual(A.emit(e), [".HBNOISE rout rsrc LIN 11 0.90g 0.92g [1,-1] LISTCOUNT=3"])
        for key in ("HBNOISE", "SNNOISE"):
            names = [f.name for f in A.get(key).fields]
            self.assertEqual(names[:4], ["output", "insrc", "fsweep", "indices"], key)
            self.assertIn("before the sweep", A.get(key).field("indices").help)
        e.values["indices"] = "1,x"
        self.assertTrue(any("index term" in p for p in A.validate(e, A.Context([e, entry("HB", minimal(A.get("HB")))]))))
        rep = A.unchecked_report()
        self.assertFalse(any("Frequency index" in x for x in rep))
        # sweep clauses of .SN and .HBOSC and the HB requirement of .HBLIN are confirmed; .SNOSC's sweep is not
        self.assertFalse(any(x.startswith(".HBLIN") for x in rep))
        self.assertFalse(any(x.startswith(".SN ") and "SWEEP" in x for x in rep))
        self.assertTrue(any(x.startswith(".SNOSC") and "SWEEP" in x for x in rep))
        # .HBOSC with TONE= and the HB probe keyword ran on the server (postfile O7): no longer listed
        self.assertFalse(any(x.startswith(".HBOSC") for x in rep))
        self.assertFalse(any(x.startswith(".PHASENOISE") or "osc_pn" in x or "cur='" in x for x in rep))
        self.assertIn("nlp_l(f)", A.get("PHASENOISE").outputs_hint)
        self.assertFalse(any("re-checked" in x or "reviewer" in x for x in rep))

    def test_snfd_hertz_template(self):
        """The SNFD hertz[1] template says that f0 needs no probe, that a bare hertz gives zeros, and is unchecked."""
        label, tpl, hlp = next(t for t in A.PROBE_TEMPLATES["SNFD"] if t[0] == "Oscillation frequency")
        self.assertEqual(tpl, "hertz[1]")
        for want in ("n0 f0 without this probe", "bare hertz", "par(hertz) with 0", "unchecked: whether hertz[1]"):
            self.assertIn(want, hlp)
        rep = [x for x in A.unchecked_report() if "hertz[1]" in x and "SNFD" in x]
        self.assertEqual(len(rep), 1, rep)
        self.assertIn("installed version", rep[0])
        self.assertEqual(A.HARMONIC_PROBE_KEYWORDS, ("HB", "HBOSC", "SNFD"))
        self.assertTrue(all(k in A.PROBE_KEYWORDS for k in A.HARMONIC_PROBE_KEYWORDS))
        self.assertTrue(all(t[1].lower() != "hertz" for k in A.HARMONIC_PROBE_KEYWORDS
                            for t in A.PROBE_TEMPLATES.get(k, [])))       # no template writes a bare hertz

    def test_hb_monte_firstrun_unchecked(self):                          # item 8
        self.assertTrue(any(".HB sweep documents only MONTE=val" in x for x in A.unchecked_report()))
        hb = entry("HB", minimal(A.get("HB")), A.Sweep("monte", count="10"))
        self.assertEqual(A.notes(hb), [])
        self.assertTrue(A.notes(hb, A.Context([hb], monte_chunk=(1, 5))))

    def test_dc_unlisted_forms(self):                                    # item 11
        def dc(v, sw=None):
            return entry("DC", v, sw)
        step = {"var1": "v1", "start1": "0", "stop1": "1", "step1": "0.1"}
        typed = {"var1": "v1", "type1": "DEC", "start1": "1", "stop1": "10", "step1": "5"}
        listed = [dc(dict(step, var2="v2", start2="0", stop2="1", step2="0.5")),
                  dc(dict(step, var2="v2", type2="LIN", start2="0", stop2="1", step2="3")),
                  dc(typed, A.Sweep("monte", count="9")), dc(typed, A.Sweep("data", data="d")),
                  dc({}, A.Sweep("data", data="d")), dc({}, A.Sweep("monte", count="3")),
                  dc({"var2": "v2", "start2": "0", "stop2": "1", "step2": "0.5"}, A.Sweep("data", data="d"))]
        for e in listed:
            self.assertEqual((A.validate(e), A.notes(e)), ([], []), (e.values, e.sweep))
        self.assertEqual(A.emit(listed[-1]), [".DC DATA=d SWEEP v2 0 1 0.5"])
        unlisted = [dc(dict(typed, var2="v2", start2="0", stop2="1", step2="0.5")),
                    dc(dict(typed, var2="v2", type2="LIN", start2="0", stop2="1", step2="3")),
                    dc(step, A.Sweep("monte", count="9")), dc(step, A.Sweep("data", data="d")),
                    dc({"var2": "v2", "type2": "LIN", "start2": "0", "stop2": "1", "step2": "3"},
                       A.Sweep("data", data="d"))]
        for e in unlisted:
            self.assertEqual(A.validate(e), [], (e.values, e.sweep))
            self.assertTrue(A.notes(e) and "unchecked" in A.notes(e)[0], (e.values, e.sweep))
        self.assertTrue(any(".DC forms not listed" in x for x in A.unchecked_report()))

    def test_numbers(self):                                              # item 12
        for bad in ("1e-9n", "2.5E3k", "1e6meg", "3µ", "1d-3p"):
            self.assertIsNotNone(A.number_problem(bad), bad)
            e = entry("TRAN", {"tstep": bad, "tstop": "10n"})
            self.assertTrue(A.validate(e), bad)
        self.assertIn("instead of", A.number_problem("3µ"))
        for good in ("1e-9", "1n", "2.5meg", "vdd", "'1e-9*k'", "{a*2}", "-40", "1d-3", "10pF", "1e3Hz"):
            self.assertIsNone(A.number_problem(good), good)
        e = entry("AC", {"fsweep": "DEC 10 1e3k 1g"})
        self.assertTrue(A.validate(e))

    def test_poi_listfreq_ac_var(self):                                  # item 13
        self.assertEqual(A.format_freqsweep("POI 2 5 10"), "POI 2 5 10")
        e = entry("AC", {"fsweep": "POI 2 5 10"})
        self.assertEqual(A.emit(e), [".AC POI 2 5 10"])
        self.assertEqual(A.validate(e), [])
        for bad in ("POI 3 5 10", "POI 5 10", "POI 1k 2k"):
            e.values["fsweep"] = bad
            self.assertTrue(A.validate(e), bad)
        n = entry("NOISE", {"output": "v(out)", "input": "vin", "listfreq": "1k 1meg"})
        self.assertIn("LISTFREQ=(1k 1meg)", A.emit(n)[0])
        n.values["listfreq"] = "none"
        self.assertIn("LISTFREQ=none", A.emit(n)[0])
        ph = entry("PHASENOISE", dict(minimal(A.get("PHASENOISE")), listfreq="(1k 10k)"))
        self.assertIn("LISTFREQ=(1k 10k)", A.emit(ph)[0])
        # no netlist: names starting with V/I are accepted unless they are tool parameters
        for var, params, bad in (("vdd", (), False), ("ibias", (), False), ("cl", (), False), ("TEMP", (), False),
                                 ("vdd", ("vdd",), True), ("ibias", ("IBIAS",), True), ("cl", ("cl",), False)):
            e = entry("AC", {"fsweep": "dec 10 1 1g"}, A.Sweep("param", var=var, type="LIN", start="1",
                                                               stop="2", step="3"))
            ctx = A.Context([e], None, "", None, params)
            self.assertEqual(any("starts with V or I" in p for p in A.validate(e, ctx)), bad, (var, params))

    def test_ac_sweep_variable_rule_with_netlist(self):                 # item 13, corrected rule
        with tempfile.TemporaryDirectory(prefix="hsp an ") as d:
            p = os.path.join(d, "lna.sp")
            with open(p, "w") as fh:
                fh.write("* lna\n.param vbias=0.6 ibias=1m wn=1u\nvg g 0 dc 'vbias'\nidd vdd d 'ibias'\n"
                         "p1 in 0 port=1\np2 out 0 port=2\nm1 d g 0 0 nch w=wn l=0.1u\n.end\n")
            nl = N.scan(p)
        for key in ("AC", "LIN", "LINNF"):
            for var, want in (("vg", None), ("VG", None), ("idd", None), ("TEMP", None), ("temp", None),
                              ("wn", None), ("vbias", "parameter whose name starts with V or I"),
                              ("ibias", "parameter whose name starts with V or I"),
                              ("vmissing", "not an independent source"), ("x1.vg", None)):
                e = entry(key, {"fsweep": "POI 1 2.4g"}, A.Sweep("param", var=var, type="STEP", start="0.3",
                                                                 stop="0.9", step="0.1"))
                probs = [m for m in A.validate(e, A.Context([e], nl)) if m.startswith("sweep")]
                if want is None:
                    self.assertEqual(probs, [], (key, var))
                else:
                    self.assertTrue(any(want in m for m in probs), (key, var, probs))
                    self.assertTrue(all(m.startswith("sweep: variable") for m in probs))
        # the rule is specific to the .AC sweep clause: a DC/TRAN sweep of vbias stays accepted
        e = entry("TRAN", {"tstep": "1n", "tstop": "10n"}, A.Sweep("param", var="vbias", type="LIN", start="0",
                                                                   stop="1", step="3"))
        self.assertEqual([m for m in A.validate(e, A.Context([e], nl)) if m.startswith("sweep")], [])

    def test_linnf_entry(self):
        with tempfile.TemporaryDirectory(prefix="hsp an ") as d:
            p = os.path.join(d, "lna.sp")
            with open(p, "w") as fh:
                fh.write("* lna\nvg g 0 dc 0.6\np1 in 0 port=1 z0=50\np2 out 0 port=2 z0=50\n"
                         "m1 out g 0 0 nch w=1u l=0.1u\n.end\n")
            nl = N.scan(p)
            p1 = os.path.join(d, "one.sp")
            with open(p1, "w") as fh:
                fh.write("* one port\nvg g 0 dc 0.6\np1 in 0 port=1\nr1 in 0 50\n.end\n")
            nl1 = N.scan(p1)
            p3 = os.path.join(d, "three.sp")
            with open(p3, "w") as fh:
                fh.write("* three\nvg g 0 dc 0.6\np1 a 0 port=1\np2 b 0 port=2\np3 c 0 port=3\n.end\n")
            nl3 = N.scan(p3)
        d_ = A.get("LINNF")
        self.assertEqual(d_.tab, "rf")
        self.assertEqual(d_.sweep_kinds, ("none", "param", "data"))
        self.assertEqual(dict(d_.sweep_labels)["param"], "Bias or parameter sweep")
        self.assertEqual(d_.default_probes, (("AC", "nfmin nf rn gamma_opt(m) gamma_opt(p) g_as s21(db) s11(db) "
                                                    "s22(db) k_stability_factor"),))
        self.assertFalse(any("gamma_opt(m) gamma_opt(p)" in ln and not ln.startswith(".PROBE HBLSP")
                             for ln in A.unchecked_report()))       # observed for .LIN (postfile O5), not for HBLSP
        self.assertFalse(d_.unchecked or any(f.unchecked for f in d_.fields))
        sw = A.Sweep("param", var="vg", type="STEP", start="0.3", stop="0.9", step="0.01")
        e = entry("LINNF", A.default_values("LINNF"), sw)
        ctx = A.Context([e], nl)
        self.assertEqual(A.emit(e, ctx), [".AC POI 1 2.4G SWEEP vg 0.3 0.9 0.01", ".LIN noisecalc=1"])
        self.assertEqual(A.validate(e, ctx), [])
        self.assertEqual(A.notes(e, ctx), [])
        # the same text as LIN with noisecalc=1 (shared emit code)
        lin = entry("LIN", {"fsweep": "POI 1 2.4G", "noisecalc": "1"}, sw)
        self.assertEqual(A.emit(lin, A.Context([lin], nl)), A.emit(e, ctx))
        e.values["listfreq"] = "none"
        self.assertEqual(A.emit(e, ctx)[1], ".LIN noisecalc=1 LISTFREQ=none")
        del e.values["listfreq"]
        # one .LIN per deck
        both = A.Context([e, lin], nl)
        self.assertTrue(any("only one .LIN per deck" in m for m in A.validate(e, both)))
        self.assertTrue(any("noisecalc=1 on the LIN entry" in m for m in A.validate(lin, both)))
        lin.enabled = False
        self.assertFalse(any("only one .LIN" in m for m in A.validate(e, A.Context([e, lin], nl))))
        # reuse rule of LIN: an enabled AC entry is reused; both with a SWEEP is a problem
        ac = entry("AC", {"fsweep": "POI 1 1G"})
        ctx2 = A.Context([ac, e], nl)
        self.assertEqual(A.emit(e, ctx2), [".LIN noisecalc=1"])
        self.assertEqual(A.emit(ac, ctx2), [".AC POI 1 1G SWEEP vg 0.3 0.9 0.01"])
        self.assertTrue(any("frequency sweep of the noise-figure entry is not written" in n
                            for n in A.notes(e, ctx2)))
        ac.sweep = A.Sweep("param", var="vg", type="STEP", start="0", stop="1", step="0.5")
        self.assertTrue(any("own SWEEP" in m and "LINNF" in m for m in A.validate(e, ctx2)))
        # ports
        self.assertTrue(any("port=2" in m for m in A.validate(e, A.Context([e], nl1))))
        self.assertTrue(any("terminated" in n for n in A.notes(e, A.Context([e], nl3))))
        # monte is not offered
        e.sweep = A.Sweep("monte", count="5")
        self.assertTrue(any("not available" in m for m in A.validate(e, A.Context([e], nl))))
        # probe and measure keywords
        self.assertIn("LINNF", A.PROBE_KEYWORDS["AC"])
        self.assertIn("LINNF", A.MEASURE_KEYWORDS["AC"])
        tpl = {t[0]: t for t in A.MEASURE_TEMPLATES["AC"]}
        for label in ("NFmin at a frequency", "Minimum of NFmin over the sweep axis"):
            self.assertIn("in dB (observed)", tpl[label][2])                # the .ac# form, not a ratio claim
            self.assertIn("what .MEASURE returns is not observed", tpl[label][2])
            self.assertNotIn("(db)", tpl[label][1].lower())
        # the entry and its typed Gamma_opt probes are observed (postfile O5): nothing of LINNF is listed
        self.assertEqual([ln.split(":")[0] for ln in A.unchecked_report() if "LINNF" in ln], [])

    def test_ac_measure_template_unchecked(self):                        # item 14
        t = [x for x in A.MEASURE_TEMPLATES["AC"] if "gain_db-3" in x[1]][0]
        self.assertIn("unchecked", t[2])
        self.assertTrue(any("gain_db-3" in x for x in A.unchecked_report()))


class SweepVariables(unittest.TestCase):
    def test_typed_sweep_points_are_a_count(self):
        def probs(typ, step):
            e = entry("TRAN", {"tstep": "1n", "tstop": "10n"},
                      A.Sweep("param", var="vg", type=typ, start="0.3", stop="0.9", step=step))
            return [m for m in A.validate(e) if m.startswith("sweep")]
        bad = probs("LIN", "0.01")
        self.assertEqual(len(bad), 1, bad)
        self.assertIn("number of points", bad[0])
        self.assertIn("STEP takes start, stop, step", bad[0])
        for typ, step in (("LIN", "61"), ("DEC", "10"), ("OCT", "'np'"), ("LIN", "npts"), ("STEP", "0.01")):
            self.assertEqual(probs(typ, step), [], (typ, step))
        for typ, step in (("DEC", "0"), ("OCT", "2.5"), ("LIN", "1k")):
            self.assertTrue(probs(typ, step), (typ, step))
        # the same rule on the two .DC sweeps
        dc = entry("DC", {"var1": "vg", "type1": "LIN", "start1": "0.3", "stop1": "0.9", "step1": "0.01"})
        self.assertTrue(any("number of points" in m for m in A.validate(dc)))
        dc.values["step1"] = "61"
        self.assertEqual(A.validate(dc), [])
        dc.values.update({"var2": "vd", "type2": "DEC", "start2": "1", "stop2": "10", "step2": "0.5"})
        self.assertTrue(any(m.startswith("sweep vd:") and "number of points" in m for m in A.validate(dc)))
        dc.values.update({"type2": "STEP"})
        self.assertEqual(A.validate(dc), [])

    def test_unknown_sweep_variable_note(self):
        with tempfile.TemporaryDirectory(prefix="hsp an ") as d:
            p = os.path.join(d, "amp.sp")
            with open(p, "w") as fh:
                fh.write("* amp\n.param wn=1u\nvg g 0 dc 0.6\nm1 out g 0 0 nch w=wn l=0.1u\nrl out 0 1k\n.end\n")
            nl = N.scan(p)
        want = "is not a parameter or source of the netlist or the Variables tab"
        for var, params, noted in (("out", (), True), ("vg", (), False), ("wn", (), False), ("cl", ("cl",), False),
                                   ("ccorner", ("CCORNER",), False), ("TEMP", (), False), ("temp", (), False),
                                   ("rl", (), False), ("x1.cl", (), False)):
            e = entry("TRAN", {"tstep": "1n", "tstop": "10n"},
                      A.Sweep("param", var=var, type="STEP", start="0", stop="1", step="0.5"))
            n = [m for m in A.notes(e, A.Context([e], nl, "", None, params)) if want in m]
            self.assertEqual(bool(n), noted, (var, params, n))
            if noted:
                self.assertEqual(n, ["sweep variable 'out' %s (it must then be defined in a model file or an "
                                     "included file)" % want])
                self.assertEqual([m for m in A.validate(e, A.Context([e], nl)) if "out" in m], [])  # not a problem
            # no netlist loaded: no note
            self.assertEqual(A.notes(e, A.Context([e], None, "", None, params)), [])
        dc = entry("DC", {"var1": "vg", "start1": "0", "stop1": "1", "step1": "0.1", "var2": "nbias",
                          "start2": "0", "stop2": "1", "step2": "0.5"})
        self.assertEqual([m for m in A.notes(dc, A.Context([dc], nl)) if want in m],
                         ["sweep variable 'nbias' %s (it must then be defined in a model file or an included file)"
                          % want])


class Emit(unittest.TestCase):
    def test_dc_forms(self):
        e = entry("DC", {"var1": "vds", "start1": "0", "stop1": "10", "step1": "0.5",
                         "var2": "vgs", "start2": "0", "stop2": "5", "step2": "1"})
        self.assertEqual(A.emit(e), [".DC vds 0 10 0.5 vgs 0 5 1"])
        e = entry("DC", {"var1": "xval", "start1": "1k", "stop1": "10k", "step1": ".5k",
                         "var2": "TEMP", "type2": "LIN", "start2": "25", "stop2": "125", "step2": "5"})
        self.assertEqual(A.emit(e), [".DC xval 1k 10k .5k SWEEP TEMP LIN 5 25 125"])
        e = entry("DC", {"var1": "par1", "type1": "DEC", "start1": "1k", "stop1": "100k", "step1": "10"},
                  A.Sweep("monte", count="30"))
        self.assertEqual(A.emit(e), [".DC par1 DEC 10 1k 100k SWEEP MONTE=30"])
        e = entry("DC", {}, A.Sweep("monte", count="30"))
        self.assertEqual(A.emit(e), [".DC MONTE=30"])
        e = entry("DC", {}, A.Sweep("data", data="d1"))
        self.assertEqual(A.emit(e), [".DC DATA=d1"])
        self.assertEqual(A.validate(e), [])
        e = entry("DC", {"var1": "v1", "type1": "POI", "values1": "0 0.5 1"})
        self.assertEqual(A.emit(e), [".DC v1 POI 3 0 0.5 1"])
        e = entry("DC", {"var1": "v1", "start1": "0", "stop1": "1", "step1": "0.1", "var2": "v2",
                         "type2": "LIN", "start2": "0", "stop2": "1", "step2": "3"}, A.Sweep("monte", count="5"))
        self.assertTrue(any("one SWEEP clause" in p for p in A.validate(e)))

    def test_tran_sweeps_and_monte_chunk(self):
        e = entry("TRAN", {"tstep": "1n", "tstop": "60n", "start": "5n", "uic": "1"},
                  A.Sweep("param", var="cl", type="LIN", start="1p", stop="5p", step="5"))
        self.assertEqual(A.emit(e), [".TRAN 1n 60n START=5n UIC SWEEP cl LIN 5 1p 5p"])
        e.sweep = A.Sweep("param", var="cl", type="STEP", start="1p", stop="5p", step="1p")
        self.assertEqual(A.emit(e), [".TRAN 1n 60n START=5n UIC SWEEP cl 1p 5p 1p"])
        e.sweep = A.Sweep("data", data="corners")
        self.assertEqual(A.emit(e)[0].split()[-2:], ["SWEEP", "DATA=corners"])
        e.sweep = A.Sweep("monte", count="100")
        self.assertTrue(A.emit(e)[0].endswith("SWEEP MONTE=100"))
        self.assertTrue(A.emit(e, A.Context(monte_chunk=(35, 33)))[0].endswith("SWEEP MONTE=33 firstrun=35"))
        e.sweep = A.Sweep("monte", list="1:10 15")
        self.assertTrue(A.emit(e)[0].endswith("SWEEP MONTE=list(1:10 15)"))
        self.assertTrue(A.emit(e, A.Context(monte_chunk=(1, 5)))[0].endswith("MONTE=list(1:10 15)"))
        e.sweep = A.Sweep("monte", count="10", firstrun="21")
        self.assertTrue(A.emit(e)[0].endswith("SWEEP MONTE=10 firstrun=21"))
        self.assertTrue(A.monte_is_plain(A.Sweep("monte", count="7")))
        self.assertFalse(A.monte_is_plain(A.Sweep("monte", count="7", firstrun="3")))
        e = entry("TRAN", {"tstep": "1n", "tstop": "10n", "intervals": "10p"})
        self.assertTrue(any("pairs" in p for p in A.validate(e)))

    def test_freqsweep_and_lists(self):
        self.assertEqual(A.format_freqsweep("POI 3 1k 2k 3k"), "POI 3 1k 2k 3k")
        self.assertEqual(A.format_freqsweep("dec 10 1 1g"), "DEC 10 1 1g")
        e = entry("AC", {"fsweep": "dec 10 1"})
        self.assertTrue(any("points start stop" in p for p in A.validate(e)))
        e = entry("HB", {"tones": "1g 1.1g", "nharms": "4 4"})
        self.assertEqual(A.emit(e), [".HB TONES=1g 1.1g NHARMS=4,4"])
        e = entry("HB", {"tones": "1g 1.1g", "nharms": "4"})
        self.assertTrue(any("one entry per tone" in p for p in A.validate(e)))
        e = entry("LSTB", {"mode": "diff", "vsource": "vp vn"})
        self.assertEqual(A.emit(e), [".LSTB mode=diff vsource=vp,vn"])
        self.assertEqual(A.validate(e, A.Context([e, entry("AC")])), [])
        e = entry("LSTB", {"mode": "diff", "vsource": "vp"})
        self.assertTrue(any("needs 2" in p for p in A.validate(e, A.Context([e, entry("AC")]))))
        e = entry("NOISE", {"output": "v(out)", "input": "vin", "listfreq": "(1k 1meg)"})
        self.assertEqual(A.emit(e), [".NOISE v(out) vin LISTFREQ=(1k 1meg)"])
        e = entry("DISTO", {"rload": "rl", "refpwr": "1m"})
        self.assertTrue(any("positional" in p for p in A.validate(e, A.Context([e, entry("AC")]))))
        e = entry("PTDNOISE", {"output": "v(out1)", "time": "lin 3 0 2n", "tdelta": ".1n", "fsweep": "dec 5 1e5 1e10"})
        self.assertEqual(A.emit(e), [".PTDNOISE v(out1) TIME=lin 3 0 2n TDELTA=.1n DEC 5 1e5 1e10"])
        e = entry("HBLSP", {"nharms": "5", "freqsweep": "lin 3 1g 2g", "powersweep": "lin 11 -20 0"})
        self.assertEqual(A.emit(e), [".HBLSP NHARMS=5 FREQSWEEP LIN 3 1g 2g POWERSWEEP LIN 11 -20 0"])

    def test_lin_writes_or_reuses_ac(self):
        lin = entry("LIN", {"fsweep": "dec 10 1meg 10g", "format": "touchstone"})
        self.assertEqual(A.emit(lin, A.Context([lin])), [".AC DEC 10 1meg 10g", ".LIN format=touchstone"])
        ac = entry("AC", {"fsweep": "lin 11 1g 2g"})
        self.assertEqual(A.emit(lin, A.Context([ac, lin])), [".LIN format=touchstone"])
        ac.enabled = False
        self.assertEqual(len(A.emit(lin, A.Context([ac, lin]))), 2)

    def test_netlist_checks(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "n.sp")
            with open(p, "w") as fh:
                fh.write("t\nvin in 0 dc 0\nr1 in out 1k\np1 out 0 port=1\np2 in 0 port=3\n.end\n")
            nl = N.scan(p)
        ac = entry("AC", {"fsweep": "dec 10 1 1g"})
        self.assertTrue(any("AC value" in m for m in A.validate(ac, A.Context([ac], nl))))
        self.assertFalse(any("AC value" in m for m in A.validate(ac, A.Context([ac], nl, "vx a 0 ac 1"))))
        noise = entry("NOISE", {"output": "v(out)", "input": "vnope"})
        self.assertTrue(any("not found" in m for m in A.validate(noise, A.Context([ac, noise], nl))))
        noise.values["input"] = "r1"
        self.assertTrue(any("not an independent" in m for m in A.validate(noise, A.Context([ac, noise], nl))))
        lin = entry("LIN", {"fsweep": "dec 10 1 1g"})
        self.assertTrue(any("without gaps" in m for m in A.validate(lin, A.Context([lin], nl))))
        two = [entry("OP"), entry("OP")]                         # split into two decks (deck.analysis_parts)
        self.assertFalse(any("only one" in m for m in A.validate(two[0], A.Context(two))))
        two = [entry("NOISE", {"output": "v(out)", "input": "vin"}) for _ in range(2)]     # stays in deck 1
        self.assertTrue(any("only one" in m for m in A.validate(two[0], A.Context([ac] + two, nl))))

    def test_templates_and_report(self):
        for kw, items in A.PROBE_TEMPLATES.items():
            for t in items:
                self.assertEqual(len(t), 3)
                self.assertTrue(N.balanced(t[1]), t)
        for kw, items in A.MEASURE_TEMPLATES.items():
            self.assertIn(kw, A.MEASURE_KEYWORDS)
            for t in items:
                self.assertEqual(len(t), 3)
                self.assertTrue(N.balanced(t[1]), t)
        self.assertTrue(any("lx7(m1)/lx4(m1)" in t[1] for t in A.PROBE_TEMPLATES["DC"]))
        rep = A.unchecked_report()
        self.assertTrue(rep and all(isinstance(x, str) for x in rep))
        self.assertFalse(any(x.startswith(".HBOSC") for x in rep))               # observed (postfile O7)
        self.assertFalse(any(x.startswith(".HBAC") for x in rep))                # item 15
        self.assertFalse(any(x.startswith(".STATEYE") or x.startswith(".SNXF") for x in rep))

    def test_unknown_type(self):
        self.assertTrue(A.validate(entry("NOPE"))[0].startswith("unknown analysis type"))
        with self.assertRaises(KeyError):
            A.emit(entry("NOPE"))


if __name__ == "__main__":
    unittest.main()
