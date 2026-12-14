"""Tests of hspicetool.deck: run expansion, deck text (golden structure checks), write_run."""
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool import deck as D  # noqa: E402
from hspicetool import netlist as N  # noqa: E402
from hspicetool import setup as S  # noqa: E402
from hspicetool.analyses import Sweep  # noqa: E402

NETLIST = """Two-stage amplifier test bench
* schematic-only netlist with a few stray controls
.param vdd=0.8 wn=1u
+ ln=0.1u lp=0.1u
.include 'blocks/bias.inc'
.option post=1 runlvl=5 accurate
.subckt inv in out vdd vss
mp out in vdd vdd zz_pfet l=lp w='2*wn'
mn out in vss vss zz_nfet l=ln w=wn
.ends inv
vdd vdd 0 'vdd'
vin in 0 dc 0.4 ac 1 pulse(0 0.8 1n 10p 10p 5n 10n)
ibias vdd nb 10u
xbias nb vdd 0 bias
m1 out in 0 0 zz_nfet l=ln w=wn m=2
x1 out out2 vdd 0 inv
cl out2 0 10f
.tran 1p 1n
.end
"""
BIAS = """.subckt bias nb vdd vss
mb nb nb vss vss zz_nfet l=1u w=1u
.ends bias
"""
BLOCKS = ["title", "temperature", "model files", "parameters", "netlist", "extra lines", "options",
          "analyses", "probes", "measures"]


def make_tree(d):
    os.makedirs(os.path.join(d, "blocks"))
    os.makedirs(os.path.join(d, "models"))
    with open(os.path.join(d, "amp.sp"), "w") as fh:
        fh.write(NETLIST)
    with open(os.path.join(d, "blocks", "bias.inc"), "w") as fh:
        fh.write(BIAS)
    with open(os.path.join(d, "models", "zz.lib"), "w") as fh:
        fh.write(".lib tt\n.model zz_nfet nmos\n.endl tt\n.lib ss\n.endl ss\n.lib ff\n.endl ff\n")
    with open(os.path.join(d, "models", "extra.inc"), "w") as fh:
        fh.write("* extra models\n")
    return os.path.join(d, "amp.sp")


def golden_setup(nl_path, d):
    s = S.Setup.new(nl_path)
    lib = s.add_model(os.path.join(d, "models", "zz.lib"), "lib", "tt")
    s.add_model(os.path.join(d, "models", "extra.inc"), "include")
    s.corners = [S.Corner("tt", True, {}, [27.0, 85.0]),
                 S.Corner("ss", True, {lib.id: "ss"}, [-40.0, 125.0], {"vdd": "0.72"}),
                 S.Corner("ff", True, {lib.id: "ff"}, [-40.0, 125.0], {"vdd": "0.88", "wn": "2u"})]
    s.params = [S.Param("wn", "1.5u"), S.Param("cload", "10f")]
    s.options.values["runlvl"] = "6"
    s.monte.seed = "7"
    s.monte.split_jobs = 3
    s.add_analysis("TRAN", {"tstep": "1p", "tstop": "20n"}, Sweep("monte", count="100"))
    s.add_analysis("AC", {"fsweep": "DEC 10 1k 10G"})
    s.add_analysis("NOISE", {"output": "v(out2)", "input": "vin"})
    s.add_analysis("OP")
    s.probes = [S.Probe("TRAN", "v(out) v(out2)"), S.Probe("AC", "vdb(out2)"), S.Probe("TRAN", "i(vdd)")]
    s.measures = [S.Measure("tdel", "TRAN", "TRIG v(in) VAL=0.4 RISE=1 TARG v(out2) VAL=0.4 RISE=1"),
                  S.Measure("gain", "AC", "FIND vdb(out2) AT=1k")]
    return s


def code_lines(text):
    return [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("*")]


class Golden(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.d = self._td.name
        self.nl_path = make_tree(self.d)
        self.nl = N.scan(self.nl_path)
        self.s = golden_setup(self.nl_path, self.d)

    def tearDown(self):
        self._td.cleanup()

    def test_runs_and_decks(self):
        runs = D.expand_runs(self.s)
        self.assertEqual(len(runs), 3 * 2 * 3)                 # corners x temps x Monte chunks
        labels = [r.label for r in runs]
        self.assertEqual(len(set(labels)), len(labels))
        self.assertIn("ss_m40C__mc1-34", labels)
        self.assertIn("ff_125C__mc68-100", labels)
        chunks = {}
        for run in runs:
            res = D.build_deck(self.s, self.nl, run, timestamp=False)
            self.assertEqual(res.problems, [], (run.label, res.problems))
            text = res.text
            lines = text.splitlines()
            # 1. title line first
            self.assertEqual(lines[0], "* Two-stage amplifier test bench | HSPICETool %s" % run.label)
            # block order
            pos = [0] + [next(i for i, l in enumerate(lines) if l.startswith("* ---- " + b)) for b in BLOCKS[1:]]
            self.assertEqual(pos, sorted(pos), run.label)
            # exactly one .END, as the last line
            code = code_lines(text)
            self.assertEqual([l for l in code if l.strip().lower().startswith(".end")
                              and not l.strip().lower().startswith((".ends", ".endl", ".enddata"))], [".END"])
            self.assertEqual(lines[-1], ".END")
            # no uncommented stripped statement: one .TRAN (ours), no .option post from the netlist
            self.assertEqual(sum(1 for l in code if l.lower().startswith(".tran")), 1)
            self.assertFalse([l for l in code if l.lower().startswith(".option") and "post=1" in l.lower()])
            self.assertIn("*HSPICETool* .tran 1p 1n", lines)
            self.assertIn(".option accurate", lines)            # keys the tool does not set stay
            self.assertNotIn("runlvl=5", " ".join(code))       # runlvl is set by the setup
            # .TEMP
            self.assertIn(".TEMP %s" % D.fmt_temp(run.temp), lines)
            # absolute include / lib paths
            for l in code:
                m = re.match(r"(?i)^\.(include|inc|lib)\s+'([^']*)'", l)
                if m:
                    self.assertTrue(os.path.isabs(m.group(2)), l)
                    self.assertTrue(os.path.exists(m.group(2)), l)
            self.assertIn(".include '%s'" % os.path.join(self.d, "blocks", "bias.inc"), lines)
            sec = {"tt": "tt", "ss": "ss", "ff": "ff"}[run.corner_name]
            self.assertIn(".LIB '%s' %s" % (os.path.join(self.d, "models", "zz.lib"), sec), lines)
            self.assertIn(".INCLUDE '%s'" % os.path.join(self.d, "models", "extra.inc"), lines)
            # parameters: tool params dropped from the netlist .param, corner wins
            netparam = [l for l in code if l.startswith(".param ")]      # the netlist's own (lower case)
            self.assertEqual(netparam, [".param ln=0.1u lp=0.1u"] if run.corner_name != "tt"
                             else [".param vdd=0.8 ln=0.1u lp=0.1u"])
            params = [l for l in code if l.startswith(".PARAM ")]
            if run.corner_name == "ff":
                self.assertIn(".PARAM wn=2u", params)
                self.assertNotIn(".PARAM wn=1.5u", params)
                self.assertIn(".PARAM vdd=0.88", params)
                self.assertLess(params.index(".PARAM wn=2u"), params.index(".PARAM cload=10f"))  # user order
                self.assertIn("* wn: corner value replaces 1.5u", lines)
            else:
                self.assertIn(".PARAM wn=1.5u", params)
            self.assertEqual(len([p for p in params if p.startswith(".PARAM wn=")]), 1)
            # analyses, probes, measures
            self.assertIn(".AC DEC 10 1k 10G", lines)
            self.assertIn(".NOISE v(out2) vin", lines)
            self.assertIn(".OP", lines)
            self.assertIn(".PROBE TRAN v(out) v(out2) i(vdd)", lines)
            self.assertIn(".PROBE AC vdb(out2)", lines)
            self.assertIn(".MEASURE TRAN tdel TRIG v(in) VAL=0.4 RISE=1 TARG v(out2) VAL=0.4 RISE=1", lines)
            self.assertIn(".OPTION POST=2 POST_VERSION=2001 runlvl=6 SEED=7", lines)
            tran = [l for l in code if l.startswith(".TRAN")][0]
            m = re.search(r"SWEEP MONTE=(\d+) firstrun=(\d+)$", tran)
            self.assertIsNotNone(m, tran)
            n, first = int(m.group(1)), int(m.group(2))
            self.assertEqual(run.monte_chunk, (first, n))
            chunks.setdefault((run.corner_name, run.temp), []).extend(range(first, first + n))
            self.assertTrue(all(len(l) <= 1000 for l in lines))
        self.assertEqual(len(chunks), 6)
        for key, samples in chunks.items():
            self.assertEqual(sorted(samples), list(range(1, 101)), key)

    def test_deterministic(self):
        run = D.expand_runs(self.s)[0]
        a = D.build_deck(self.s, self.nl, run, timestamp=False).text
        b = D.build_deck(self.s, N.scan(self.nl_path), run, timestamp=False).text
        self.assertEqual(a, b)
        c = D.build_deck(self.s, self.nl, run, timestamp=True).text
        diff = [x for x in zip(a.splitlines(), c.splitlines()[:1] + c.splitlines()[2:]) if x[0] != x[1]]
        self.assertEqual(diff, [])
        self.assertTrue(c.splitlines()[1].startswith("* generated "))

    def test_write_run_removes_only_previous_results(self):
        run = D.expand_runs(self.s)[0]
        rd = D.run_dir(self.nl_path, run.label)
        os.makedirs(os.path.join(rd, "amp.keepdir"))
        rf = ("amp.printhb0", "amp.hb0", "amp.hr0", "amp.snpn0", "amp.printsnpn0", "amp.mb0", "amp.mp0",
              "amp.s2p", "amp.S2P0", "amp.p2d0", "amp.snft1", "amp.printjt0", "amp.ic0", "amp.sc0")
        for name in ("amp.lis", "amp.tr0", "amp.ms0_D.csv", "amp.console.log", "notes.txt", "amp",
                     "ampx.tr0") + rf:
            with open(os.path.join(rd, name), "w") as fh:
                fh.write("old")
        p, = D.write_run(self.s, self.nl, run)                  # one deck: no repeated analysis type
        self.assertEqual(str(p), os.path.join(self.d, "output", run.label, "amp.sp"))
        self.assertEqual(sorted(os.listdir(rd)), ["amp", "amp.keepdir", "amp.sp", "ampx.tr0", "notes.txt"])
        with open(p) as fh:
            self.assertTrue(fh.read().endswith(".END\n"))


class Labels(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(D.temp_label(-40), "m40")
        self.assertEqual(D.temp_label(27.5), "27p5")
        self.assertEqual(D.temp_label(-0.25), "m0p25")
        s = S.Setup.new("/x/a.sp")
        self.assertEqual([r.label for r in D.expand_runs(s)], ["nominal_27C"])
        s.corners = [S.Corner("a b", True, temps=[27.0]), S.Corner("a_b", True, temps=[27.0]),
                     S.Corner("x/y", True, temps=[27.5, -40.0]), S.Corner("off", False)]
        self.assertEqual([r.label for r in D.expand_runs(s)],
                         ["a_b_27C", "a_b_27C_2", "x_y_27p5C", "x_y_m40C"])
        s.corners = [S.Corner("off", False)]
        self.assertEqual(D.expand_runs(s), [])

    def test_monte_plan(self):
        s = S.Setup.new("/x/a.sp")
        s.add_analysis("TRAN", {}, Sweep("monte", count="10"))
        s.monte.split_jobs = 4
        self.assertEqual(D.monte_plan(s)[0], [(1, 3), (4, 3), (7, 2), (9, 2)])
        s.monte.split_jobs = 20
        self.assertEqual(len(D.monte_plan(s)[0]), 10)
        s.add_analysis("AC", {}, Sweep("monte", count="12"))
        chunks, note = D.monte_plan(s)
        self.assertIsNone(chunks)
        self.assertIn("different sample counts", note)
        s.analyses[1].sweep = Sweep("monte", list="1:5")
        self.assertIn("plain sample counts", D.monte_plan(s)[1])


class Problems(unittest.TestCase):
    def test_problems(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = make_tree(d)
            with open(p, "a") as fh:
                fh.write("")
            nl = N.scan(p)
            s = S.Setup.new(p)
            run = D.expand_runs(s)[0]
            probs = D.build_deck(s, nl, run, timestamp=False).problems
            self.assertIn("no enabled analysis", probs)
            s.add_analysis("TRAN")
            lib = s.add_model(os.path.join(d, "models", "missing.lib"), "lib", "")
            s.add_model(os.path.join(d, "models", "it's.inc"), "include")
            s.corners = [S.Corner("c1", True, {"m9": "ss"}, [27.0]),
                         S.Corner("c2", True, {lib.id: "ss"}, [27.0])]
            s.models[0].enabled = True
            s.params = [S.Param("1bad", "1"), S.Param("ok", "2*x")]
            s.measures = [S.Measure("Gain", "AC", "MAX vdb(out)"), S.Measure("gain", "TRAN", "MAX v(out)"),
                          S.Measure("averyveryverylongname", "TRAN", "MAX v(out)")]
            s.probes = [S.Probe("NOISE", "onoise"), S.Probe("BOGUS", "v(a)")]
            runs = D.expand_runs(s)
            r1 = D.build_deck(s, nl, runs[0], timestamp=False)
            txt = "\n".join(r1.problems)
            for needle in ("model file not found", "single quote", "model id 'm9'", "needs a section",
                           "'1bad' is not a valid identifier", "duplicate .MEASURE name gain",
                           ".MEASURE AC: unknown" if False else "no enabled analysis for it",
                           ".PROBE NOISE: no enabled analysis", ".PROBE BOGUS: unknown"):
                self.assertIn(needle, txt)
            self.assertTrue(any("longer than 16" in n for n in r1.notes))
            self.assertIn(".PARAM ok='2*x'", r1.text.splitlines())
            s.models[0].enabled = False
            r2 = D.build_deck(s, nl, D.expand_runs(s)[1], timestamp=False)
            self.assertTrue(any("disabled model file" in x for x in r2.problems))

    def test_rf_notes_are_not_problems(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.param sel=1\n.if (sel == 1)\nr1 a 0 1\n.endif\nv1 a 0 hb 1 0 1 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("HB", {"tones": "1g", "nharms": "5"})
            s.add_analysis("SENS", {"outputs": "v(a)"})
            s.probes = [S.Probe("HB", "v(a)[1]"), S.Probe("HB", "lx7(m1)")]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertEqual(res.problems, [])
            txt = "\n".join(res.notes)
            for want in (".SENS", "element-template", ".IF/.ELSE"):
                self.assertIn(want, txt)
            self.assertIn(".PROBE HB v(a)[1] lx7(m1)", res.text.splitlines())

    def test_extra_end_with_comment_is_problem(self):
        # item 3: '.END comment' in the extra lines would cut the deck before the analyses
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\nr1 a 0 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            for line, bad in ((".END  end of extras", True), (".end", True), ("  .End\t", True),
                              (".ENDS sub", False), (".ENDL tt", False), (".ENDDATA", False), (".ENDIF", False),
                              ("+ .end", False), ("* .end", False)):
                s.extra_lines = "r2 a 0 1\n%s\n" % line
                res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
                self.assertEqual(any(".END" in x for x in res.problems), bad, line)
                if bad:
                    self.assertIn("*HSPICETool* " + line.rstrip(), res.text.splitlines())

    def test_params_before_body_and_use_before_definition(self):
        # item 4: one definition per name, before the body; note when a tool value uses a body-only name
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.param vdd=0.8 rb=1k\n.param ib='vdd/rb'\nr1 a 0 rb\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.params = [S.Param("vdd", "0.9"), S.Param("w2", "'2*rb'"), S.Param("vdd", "1.0")]
            s.corners = [S.Corner("ss", True, {}, [27.0], {"vdd": "0.72", "extra": "3"})]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            lines = res.text.splitlines()
            ip = lines.index("* ---- parameters ----")
            ib = next(i for i, l in enumerate(lines) if l.startswith("* ---- netlist"))
            self.assertLess(ip, ib)
            block = lines[ip + 1:ib]
            self.assertEqual(block, ["* vdd: corner value replaces 0.9", ".PARAM vdd=0.72", ".PARAM w2='2*rb'",
                                     ".PARAM extra=3"])
            self.assertEqual(sum(1 for l in lines if re.match(r"(?i)^\.param\s+vdd=", l)), 1)
            self.assertIn(".param rb=1k", lines)                     # netlist keeps its own other params
            self.assertTrue(any("defined twice" in x for x in res.problems))
            self.assertTrue(any("w2" in n and "rb" in n and "sa p.49" in n for n in res.notes), res.notes)
            self.assertFalse(any("parameter vdd" in n for n in res.notes))

    def test_options_after_user_lines(self):
        # item 7: the last .OPTION wins, so the tool's line comes after body, models and extra lines
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.option post=1 accurate\nr1 a 0 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.extra_lines = ".option measform=1\n"
            lines = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False).text.splitlines()
            tool = lines.index(".OPTION POST=2 POST_VERSION=2001")
            for other in (".option accurate", ".option measform=1"):
                self.assertLess(lines.index(other), tool)
            self.assertEqual(lines[tool + 1], "* ---- analyses ----")
            s.strip_netlist_controls = False
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertIn(".option post=1 accurate", res.text.splitlines())
            self.assertTrue(any("not stripped" in n and "comes later" in n for n in res.notes))

    def test_body_lines_never_wrapped(self):
        # item 9: a long netlist line with a $ comment stays exactly as written
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            long_line = "x1 " + " ".join("n%d" % i for i in range(250)) + " sub $ comment words here"
            with open(p, "w") as fh:
                fh.write("t\n%s\n.end\n" % long_line)
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.extra_lines = long_line.replace("x1", "x2") + "\n"
            lines = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False).text.splitlines()
            self.assertIn(long_line, lines)
            self.assertIn(long_line.replace("x1", "x2"), lines)
            self.assertFalse(any(l.startswith("+ ") and "comment" in l for l in lines))

    def test_long_path_note(self):
        # item 10: a path over 256 characters after making it absolute gets a note
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            sub = os.path.join(d, *(["a" * 60] * 4))
            os.makedirs(sub)
            rel = os.path.relpath(os.path.join(sub, "m.inc"), d)
            with open(os.path.join(sub, "m.inc"), "w") as fh:
                fh.write("* m\n")
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\n.include '%s'\nr1 a 0 1\n.end\n" % rel)
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertTrue(any("256" in n and "m.inc" in n for n in res.notes), res.notes)
            self.assertEqual(res.problems, [])

    def test_param_number_checks(self):
        # item 12: exponent + scale letter and µ are problems; names and expressions stay valid
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\nr1 a 0 1\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.params = [S.Param("a", "1e-9n"), S.Param("b", "2µ"), S.Param("c", "'1e-9*k'"), S.Param("d", "vdd"),
                        S.Param("e", "1.5e-6"), S.Param("f", "2u"), S.Param("g", "1d-3")]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            txt = "\n".join(res.problems)
            self.assertIn("parameter a", txt)
            self.assertIn("parameter b", txt)
            for ok in ("parameter c", "parameter d", "parameter e", "parameter f", "parameter g"):
                self.assertNotIn(ok, txt)

    def test_alter_and_long_lines(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "t.sp")
            with open(p, "w") as fh:
                fh.write("t\nr1 a 0 1\n.alter\nr1 a 0 2\n.end\n")
            nl = N.scan(p)
            s = S.Setup.new(p)
            s.add_analysis("OP")
            s.add_analysis("DC", {"var1": "TEMP", "start1": "0", "stop1": "100", "step1": "10"})
            s.probes = [S.Probe("DC", " ".join("v(node_%d)" % i for i in range(300)))]
            res = D.build_deck(s, nl, D.expand_runs(s)[0], timestamp=False)
            self.assertTrue(any(".ALTER" in x for x in res.problems))
            lines = res.text.splitlines()
            self.assertTrue(all(len(l) <= 1000 for l in lines))
            i = next(i for i, l in enumerate(lines) if l.startswith(".PROBE DC"))
            self.assertTrue(lines[i + 1].startswith("+ "))


class FrequencyProbes(unittest.TestCase):
    """Bare hertz in a harmonic frequency-domain probe (problem) and an SN analysis without SNFD probe (note)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hsp tool ")
        p = os.path.join(self.tmp.name, "osc.sp")
        with open(p, "w") as fh:
            fh.write("osc\nr1 out 0 1k\nc1 out 0 1p\nv1 out 0 sin(0 1 1g)\n.end\n")
        self.path, self.nl = p, N.scan(p)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, probes, analyses=(("SNOSC", {"oscnode": "out"}),)):
        s = S.Setup.new(self.path)
        for key, vals in analyses:
            s.add_analysis(key, vals)
        s.probes = probes
        return D.build_deck(s, self.nl, D.expand_runs(s)[0], timestamp=False)

    @staticmethod
    def hertz_problems(res):
        return [p for p in res.problems if "harmonic index" in p]

    def test_bare_hertz_under_snfd_is_one_problem(self):
        res = self.build([S.Probe("SNFD", "v(out)[1]"), S.Probe("SNFD", "hertz")])
        probs = self.hertz_problems(res)
        self.assertEqual(len(probs), 1, res.problems)
        self.assertTrue(probs[0].startswith(".PROBE SNFD hertz: hertz needs a harmonic index (hertz[1])"), probs[0])
        self.assertIn("par(hertz)", probs[0])
        self.assertIn("f0", probs[0])
        self.assertEqual(res.problems, probs)
        self.assertIn(".PROBE SNFD v(out)[1] hertz", res.text.splitlines())      # the deck text is unchanged

    def test_indexed_or_quoted_hertz_is_no_problem(self):
        for expr in ("hertz[1]", "hertz[1][1]", "hertz[1,0]", "v(out)[1]", "par('hertz*2')", "par(hertz)",
                     "HERTZ[1] v(out)[2]"):
            res = self.build([S.Probe("SNFD", expr)])
            self.assertEqual(res.problems, [], expr)

    def test_bare_hertz_among_other_expressions(self):
        for expr in ("v(out)[1] hertz", "HERTZ v(out)[1]", "v(out)[1],hertz vm(out)[2]"):
            res = self.build([S.Probe("SNFD", expr)])
            self.assertEqual(len(self.hertz_problems(res)), 1, (expr, res.problems))
        res = self.build([S.Probe("SNFD", "v(out)[1] hertz hertz"), S.Probe("SNFD", "Hertz")])
        self.assertEqual(len(self.hertz_problems(res)), 1, res.problems)            # one problem per .PROBE line

    def test_disabled_row_is_no_problem(self):
        res = self.build([S.Probe("SNFD", "v(out)[1]"), S.Probe("SNFD", "hertz", False)])
        self.assertEqual(res.problems, [])

    def test_bare_hertz_under_hb_keywords(self):
        hb = (("HB", {"tones": "1g", "nharms": "5"}),)
        res = self.build([S.Probe("HB", "v(out)[1] hertz")], hb)
        probs = self.hertz_problems(res)
        self.assertEqual(len(probs), 1, res.problems)
        self.assertTrue(probs[0].startswith(".PROBE HB hertz: "), probs[0])
        self.assertEqual(self.build([S.Probe("HB", "hertz[1]")], hb).problems, [])
        self.assertEqual(self.build([S.Probe("SN", "v(out)")]).problems, [])          # time domain: not checked
        self.assertEqual(self.build([S.Probe("HBTRAN", "hertz")], hb).problems, [])

    def test_sn_without_snfd_probe_gives_note(self):
        sn = {"mode": "period", "tres": "10p", "period": "1n"}
        for analyses in ((("SNOSC", {"oscnode": "out"}),), (("SN", sn),)):
            res = self.build([S.Probe("SN", "v(out)")], analyses)
            self.assertEqual(res.problems, [], analyses)
            notes = [n for n in res.notes if "no .PROBE SNFD output" in n]
            self.assertEqual(len(notes), 1, (analyses, res.notes))
            self.assertIn(".snf#", notes[0])
            self.assertIn("f0", notes[0])
            self.assertIn("." + analyses[0][0], notes[0])
        res = self.build([S.Probe("SN", "v(out)"), S.Probe("SNFD", "v(out)[1]")])
        self.assertFalse(any("SNFD" in n for n in res.notes), res.notes)
        res = self.build([S.Probe("SNFD", "v(out)[1]", False)])                     # a disabled SNFD row: note
        self.assertTrue(any("no .PROBE SNFD output" in n for n in res.notes), res.notes)
        res = self.build([S.Probe("TRAN", "v(out)")], (("TRAN", {"tstep": "1p", "tstop": "1n"}),))
        self.assertFalse(any("SNFD" in n for n in res.notes), res.notes)
        s = S.Setup.new(self.path)
        s.add_analysis("SNOSC", {"oscnode": "out"}).enabled = False
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "1n"})
        res = D.build_deck(s, self.nl, D.expand_runs(s)[0], timestamp=False)
        self.assertFalse(any("SNFD" in n for n in res.notes), res.notes)               # disabled SNOSC: no note


def block(lines, name):
    """Code lines of one `* ---- <name> ----` block of a deck."""
    i = next(k for k, l in enumerate(lines) if l.startswith("* ---- %s" % name))
    out = []
    for l in lines[i + 1:]:
        if l.startswith("* ---- ") or l == ".END":
            break
        out.append(l)
    return out


class Parts(unittest.TestCase):
    """A repeated primary analysis type goes into a deck of its own (deck parts)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.d = self._td.name
        self.nl_path = make_tree(self.d)
        self.nl = N.scan(self.nl_path)

    def tearDown(self):
        self._td.cleanup()

    def two_tran(self):
        s = S.Setup.new(self.nl_path)
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "20n"})
        s.add_analysis("AC", {"fsweep": "DEC 10 1k 10G"})
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "20n"}, Sweep("param", var="wn", type="POI", values="1u 2u"))
        s.probes = [S.Probe("TRAN", "v(out)"), S.Probe("AC", "vdb(out2)")]
        s.measures = [S.Measure("tdel", "TRAN", "TRIG v(in) VAL=0.4 RISE=1 TARG v(out2) VAL=0.4 RISE=1"),
                      S.Measure("gain", "AC", "FIND vdb(out2) AT=1k")]
        return s

    def test_two_tran_two_parts(self):
        s = self.two_tran()
        run = D.expand_runs(s)[0]
        res = D.build_deck(s, self.nl, run, timestamp=False)
        self.assertEqual(res.problems, [])
        self.assertEqual([(p.index, p.stem, p.types) for p in res.parts],
                         [(1, "amp", ("TRAN", "AC")), (2, "amp__p2", ("TRAN",))])
        self.assertEqual(res.text, res.parts[0].text)
        one, two = (p.text.splitlines() for p in res.parts)
        self.assertEqual(one[0], "* Two-stage amplifier test bench | HSPICETool nominal_27C | deck 1 of 2 (TRAN AC)")
        self.assertEqual(two[0], "* Two-stage amplifier test bench | HSPICETool nominal_27C | deck 2 of 2 (TRAN)")
        # the same head (temperature, models, parameters, netlist, extra lines, options) in both parts
        ia, ib = one.index("* ---- analyses ----"), two.index("* ---- analyses ----")
        self.assertEqual(one[1:ia], two[1:ib])
        self.assertIn(".OPTION POST=2 POST_VERSION=2001", one[1:ia])
        self.assertEqual(block(one, "analyses"), [".TRAN 1p 20n", ".AC DEC 10 1k 10G"])
        self.assertEqual(block(two, "analyses"), [".TRAN 1p 20n SWEEP wn POI 2 1u 2u"])
        self.assertEqual(block(one, "probes"), [".PROBE TRAN v(out)", ".PROBE AC vdb(out2)"])
        self.assertEqual(block(two, "probes"), [".PROBE TRAN v(out)"])
        tdel = ".MEASURE TRAN tdel TRIG v(in) VAL=0.4 RISE=1 TARG v(out2) VAL=0.4 RISE=1"
        self.assertEqual(block(one, "measures"), [tdel, ".MEASURE AC gain FIND vdb(out2) AT=1k"])
        self.assertEqual(block(two, "measures"), [tdel])           # a .MEASURE TRAN goes with every .TRAN
        self.assertEqual([l for l in one + two if l == ".END"], [".END", ".END"])
        self.assertTrue(any("each run is written as 2 decks" in n and "TRAN x2" in n for n in res.notes), res.notes)
        self.assertFalse(any("depend on another" in n for n in res.notes))     # nothing depends on a .TRAN here
        self.assertEqual([D.job_label(run.label, p) for p in res.parts], ["nominal_27C", "nominal_27C [TRAN #2]"])
        prev = D.deck_preview(res)
        self.assertTrue(prev.startswith("* ==== deck 1 of 2: amp.sp (TRAN AC) ====\n" + res.parts[0].text))
        self.assertIn("* ==== deck 2 of 2: amp__p2.sp (TRAN) ====\n" + res.parts[1].text, prev)
        # one .TRAN disabled: one part, no part note, the title of earlier versions
        s.analyses[2].enabled = False
        res1 = D.build_deck(s, self.nl, run, timestamp=False)
        self.assertEqual(len(res1.parts), 1)
        self.assertEqual(res1.text.splitlines()[0], "* Two-stage amplifier test bench | HSPICETool nominal_27C")
        self.assertEqual(D.deck_preview(res1), res1.text)
        self.assertFalse(any("decks" in n for n in res1.notes))
        self.assertEqual(D.analysis_parts(s), [[s.analyses[0], s.analyses[1]]])

    def test_three_tran_two_ac_one_noise(self):
        s = S.Setup.new(self.nl_path)
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "1n"})
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "2n"})
        s.add_analysis("AC", {"fsweep": "DEC 10 1k 10G"})
        s.add_analysis("NOISE", {"output": "v(out2)", "input": "vin"})
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "3n"})
        s.add_analysis("AC", {"fsweep": "LIN 10 1k 10k"})
        s.probes = [S.Probe("NOISE", "onoise"), S.Probe("AC", "vdb(out2)")]
        res = D.build_deck(s, self.nl, D.expand_runs(s)[0], timestamp=False)
        self.assertEqual(res.problems, [])
        self.assertEqual([p.types for p in res.parts], [("TRAN", "AC", "NOISE"), ("TRAN", "AC"), ("TRAN",)])
        self.assertEqual([p.stem for p in res.parts], ["amp", "amp__p2", "amp__p3"])
        an = [block(p.text.splitlines(), "analyses") for p in res.parts]
        self.assertEqual(an, [[".TRAN 1p 1n", ".AC DEC 10 1k 10G", ".NOISE v(out2) vin"],
                              [".TRAN 1p 2n", ".AC LIN 10 1k 10k"], [".TRAN 1p 3n"]])
        pr = [block(p.text.splitlines(), "probes") for p in res.parts]
        self.assertEqual(pr, [[".PROBE NOISE onoise", ".PROBE AC vdb(out2)"], [".PROBE AC vdb(out2)"], []])
        notes = "\n".join(res.notes)
        self.assertIn("TRAN x3, AC x2", notes)
        self.assertIn("each run is written as 3 decks", notes)
        self.assertIn("run with the first analysis of their host type only: NOISE (with the first AC)", notes)
        self.assertEqual(D.job_label("tt_27C", res.parts[1]), "tt_27C [TRAN #2, AC #2]")
        self.assertEqual(D.job_label("tt_27C", res.parts[2]), "tt_27C [TRAN #3]")

    def test_split_single_and_lin(self):
        """Two .OP (one per simulation) are split, so no 'only the last one' problem; .LIN stays in part 1."""
        s = S.Setup.new(self.nl_path)
        s.add_analysis("OP")
        s.add_analysis("OP")
        s.add_analysis("AC", {"fsweep": "DEC 10 1k 10G"})
        s.add_analysis("LIN", {})
        s.add_analysis("AC", {"fsweep": "LIN 10 1k 10k"})
        res = D.build_deck(s, self.nl, D.expand_runs(s)[0], timestamp=False)
        self.assertFalse(any("only the last" in p for p in res.problems), res.problems)
        self.assertEqual([p.types for p in res.parts], [("OP", "AC", "LIN"), ("OP", "AC")])
        self.assertIn(".LIN", block(res.parts[0].text.splitlines(), "analyses"))
        self.assertIn("LIN (with the first AC)", "\n".join(res.notes))

    def test_monte_carlo_chunks_per_part(self):
        s = S.Setup.new(self.nl_path)
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "1n"}, Sweep("monte", count="10"))
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "2n"}, Sweep("monte", count="10"))
        s.monte.split_jobs = 2
        runs = D.expand_runs(s)
        self.assertEqual([r.label for r in runs], ["nominal_27C__mc1-5", "nominal_27C__mc6-10"])
        for run, first in zip(runs, (1, 6)):
            res = D.build_deck(s, self.nl, run, timestamp=False)
            self.assertEqual(res.problems, [])
            self.assertEqual(len(res.parts), 2)
            for p, stop in zip(res.parts, ("1n", "2n")):
                self.assertEqual(block(p.text.splitlines(), "analyses"),
                                 [".TRAN 1p %s SWEEP MONTE=5 firstrun=%d" % (stop, first)])
                self.assertIn("Monte Carlo samples %d-%d" % (first, first + 4), p.text)

    def test_write_removes_stale_parts(self):
        s = self.two_tran()
        run = D.expand_runs(s)[0]
        rd = D.run_dir(self.nl_path, run.label)
        os.makedirs(os.path.join(rd, "amp__p3.keepdir"))
        old = ("amp.tr0", "amp.mt1", "amp__p2.tr0", "amp__p2.lis", "amp__p3.sp", "amp__p3.mt0", "amp__p12.tr0",
               "amp__p2", "amp__px.tr0", "amp__p.tr0", "ampx__p2.tr0", "notes.txt")
        for name in old:
            with open(os.path.join(rd, name), "w") as fh:
                fh.write("old")
        paths = D.write_run(s, self.nl, run, timestamp=False)
        self.assertEqual([str(p) for p in paths], [os.path.join(rd, "amp.sp"), os.path.join(rd, "amp__p2.sp")])
        self.assertEqual(sorted(os.listdir(rd)), ["amp.sp", "amp__p.tr0", "amp__p2", "amp__p2.sp", "amp__p3.keepdir",
                                                  "amp__px.tr0", "ampx__p2.tr0", "notes.txt"])
        res = D.build_deck(s, self.nl, run, timestamp=False)
        for p, part in zip(paths, res.parts):
            with open(str(p)) as fh:
                self.assertEqual(fh.read(), part.text)
        # the setup no longer repeats .TRAN: the stale part 2 deck goes too
        s.analyses[2].enabled = False
        self.assertEqual([os.path.basename(str(p)) for p in D.write_run(s, self.nl, run)], ["amp.sp"])
        self.assertNotIn("amp__p2.sp", os.listdir(rd))

    def test_netlist_stem_refused(self):
        for name, bad in (("amp__p2.sp", True), ("amp__p17.sp", True), ("amp__p.sp", False), ("amp_p2.sp", False),
                          ("amp__p2x.sp", False)):
            p = os.path.join(self.d, name)
            with open(p, "w") as fh:
                fh.write("t\nr1 a 0 1\n.end\n")
            s = S.Setup.new(p)
            s.add_analysis("OP")
            probs = D.build_deck(s, N.scan(p), D.expand_runs(s)[0], timestamp=False).problems
            self.assertEqual(any("ends in __p<number>" in x for x in probs), bad, (name, probs))


EXAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "examples", "rc_check")


class GeneratedDecks(unittest.TestCase):
    """A deck written by HSPICETool is recognised (and refused as a netlist elsewhere); a netlist is not."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.d = self._td.name
        self.nl_path = make_tree(self.d)
        self.nl = N.scan(self.nl_path)

    def tearDown(self):
        self._td.cleanup()

    def write(self, name, text, newline="\n"):
        p = os.path.join(self.d, name)
        with open(p, "w", newline=newline) as fh:
            fh.write(text)
        return p

    def test_every_written_deck_is_detected(self):
        """Two decks per run (a repeated .TRAN) times a Monte Carlo split over two corners: every file write_run
        writes names its run label and the netlist; with and without the time line."""
        s = S.Setup.new(self.nl_path)
        lib = s.add_model(os.path.join(self.d, "models", "zz.lib"), "lib", "tt")
        s.corners = [S.Corner("tt", True, {}, [27.0]), S.Corner("ss", True, {lib.id: "ss"}, [-40.0])]
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "1n"}, Sweep("monte", count="10"))
        s.add_analysis("TRAN", {"tstep": "1p", "tstop": "2n"}, Sweep("monte", count="10"))
        s.monte.split_jobs = 2
        runs = D.expand_runs(s)
        self.assertEqual(len(runs), 4)
        seen = []
        for stamp in (True, False):
            for run in runs:
                paths = D.write_run(s, self.nl, run, timestamp=stamp)
                self.assertEqual(len(paths), 2)
                for p in paths:
                    info = D.generated_deck_info(str(p))
                    self.assertIsNotNone(info, str(p))
                    self.assertEqual((info.label, info.source, info.netlist), (run.label, self.nl_path, self.nl_path))
                    self.assertEqual(D.generated_deck_source(str(p)), self.nl_path)
                    seen.append(os.path.basename(str(p)))
        self.assertEqual(sorted(set(seen)), ["amp.sp", "amp__p2.sp"])
        msg = D.generated_deck_message(D.generated_deck_info(str(paths[1])))
        self.assertIn("is a deck written by HSPICETool for run %s, not a netlist" % runs[-1].label, msg)
        self.assertIn("generated from %s; open that netlist instead" % self.nl_path, msg)
        # CRLF line ends (a deck copied through another system) are recognised too
        with open(str(paths[0])) as fh:
            crlf = self.write("copied.sp", fh.read(), newline="\r\n")
        self.assertEqual(D.generated_deck_source(crlf), self.nl_path)

    def test_deck_of_a_deck(self):
        s = S.Setup.new(self.nl_path)
        s.add_analysis("OP")
        run = D.expand_runs(s)[0]
        first = str(D.write_run(s, self.nl, run)[0])
        inner = N.scan(first)                                        # the mistake: the deck opened as a netlist
        s2 = S.Setup.new(first)
        s2.add_analysis("OP")
        second = str(D.write_run(s2, inner, D.expand_runs(s2)[0])[0])
        self.assertEqual(second, os.path.join(self.d, "output", "nominal_27C", "output", "nominal_27C", "amp.sp"))
        with open(second) as fh:
            self.assertEqual(fh.readline().count(D.TITLE_TAG), 2)
        info = D.generated_deck_info(second)
        self.assertEqual((info.label, info.source, info.netlist), ("nominal_27C", first, self.nl_path))
        msg = D.generated_deck_message(info)
        self.assertIn("generated from %s, itself a deck written by HSPICETool; open the original netlist %s instead"
                      % (first, self.nl_path), msg)
        # a cycle (two decks naming each other) ends the walk
        a = self.write("a.sp", "* t | HSPICETool r1\n* netlist: %s\n* corner c, temperature 27 C\n"
                       % os.path.join(self.d, "b.sp"))
        self.write("b.sp", "* t | HSPICETool r2\n* netlist: %s\n* corner c, temperature 27 C\n" % a)
        self.assertEqual(D.generated_deck_info(a).netlist, a)

    def test_netlists_are_not_decks(self):
        examples = sorted(f for f in os.listdir(EXAMPLES) if f.endswith(".sp"))
        self.assertGreaterEqual(len(examples), 5)
        for f in examples:
            self.assertIsNone(D.generated_deck_info(os.path.join(EXAMPLES, f)), f)
        self.assertIsNone(D.generated_deck_info(self.nl_path))
        nl = os.path.join(self.d, "output", "nominal_27C", "amp.sp")
        cases = {
            "comments.sp": ("* amplifier | HSPICETool notes for the team\n* netlist: amp.sp\n"
                            "* corner tt, temperature 27 C\nr1 a 0 1\n"),
            "no_title_tag.sp": "* amplifier\n* generated today\n* netlist: %s\n* corner tt, temperature 27 C\n" % nl,
            "no_corner.sp": "* amp | HSPICETool tt_27C\n* netlist: %s\n* ---- temperature ----\n" % nl,
            "no_netlist.sp": "* amp | HSPICETool tt_27C\n* generated x\n* corner tt, temperature 27 C\n",
            "late_header.sp": "amp\n* amp | HSPICETool tt_27C\n* netlist: %s\n* corner tt, temperature 27 C\n" % nl,
            "title_not_comment.sp": "amp | HSPICETool tt_27C\n* netlist: %s\n* corner tt, temperature 27 C\n" % nl,
            "empty_source.sp": "* amp | HSPICETool tt_27C\n* netlist: \n* corner tt, temperature 27 C\n",
            "empty.sp": "",
            "binary.sp": "\x00\xff\xfe* | HSPICETool x\n",
        }
        for name, text in sorted(cases.items()):
            # "comments.sp" carries the title tag, but its label is followed by more words, like ordinary prose
            self.assertIsNone(D.generated_deck_info(self.write(name, text)), name)
        self.assertIsNone(D.generated_deck_info(os.path.join(self.d, "missing.sp")))
        self.assertIsNone(D.generated_deck_info(self.d))                           # a directory


if __name__ == "__main__":
    unittest.main()
