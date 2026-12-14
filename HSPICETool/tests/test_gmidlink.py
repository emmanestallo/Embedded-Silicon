"""Tests of hspicetool.gmidlink; the generated config is parsed by GMIDTool's own load_config."""
import importlib.util
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

from hspicetool import gmidlink as G  # noqa: E402
from hspicetool import netlist as N  # noqa: E402
from hspicetool import setup as S  # noqa: E402

TB = """gm/Id testbench
.param len_n=0.1u len_p=0.1u vvgs=0.4 vvds=0.4 vvdd=0.8 other=3
.option post=2 runlvl=5
vdd vdd 0 vvdd
vg g 0 vvgs
vd d 0 vvds
vgp gp 0 'vvdd-vvgs'
vdp dp 0 'vvdd-vvds'
xnm0 d g 0 0 nch_mac l=len_n w=0.5u nf=1
xpm6 dp gp vdd vdd pch_mac l=len_p w=0.5u nf=1
.dc vvgs 0 0.8 0.01
.temp 25
.end
"""


def load_gmid_char():
    d = G.find_gmidtool()
    if d is None:
        return None, None
    spec = importlib.util.spec_from_file_location("gmid_char_under_test", str(d / "gmid_char.py"))
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True          # GMIDTool is read-only here: no __pycache__ entry
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return d, mod


class GmidLink(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.d = self._td.name
        os.makedirs(os.path.join(self.d, "models"))
        self.lib = os.path.join(self.d, "models", "fake.lib")
        with open(self.lib, "w") as fh:
            fh.write(".lib tt\n.endl tt\n.lib ss\n.endl ss\n")
        self.inc = os.path.join(self.d, "models", "extra.inc")
        with open(self.inc, "w") as fh:
            fh.write("* extra\n")
        self.nl_path = os.path.join(self.d, "tb.sp")
        with open(self.nl_path, "w") as fh:
            fh.write(TB)
        self.nl = N.scan(self.nl_path)
        s = S.Setup.new(self.nl_path)
        lib = s.add_model(self.lib, "lib", "tt")
        s.add_model(self.inc, "include")
        s.corners = [S.Corner("TT", True, {}, [27.0]), S.Corner("SS", True, {lib.id: "ss"}, [-40.0, 125.0],
                                                                  {"other": "4"})]
        s.params = [S.Param("other", "5"), S.Param("vvgs", "0.3")]
        s.options.values["runlvl"] = "6"
        self.s = s

    def tearDown(self):
        self._td.cleanup()

    def test_suggest(self):
        f = G.suggest(self.nl)
        self.assertEqual(f.param_L, ["len_n", "len_p"])
        self.assertEqual((f.param_vgs, f.param_vds, f.param_vdd), ("vvgs", "vvds", "vvdd"))
        self.assertEqual(f.vdd, "0.8")
        self.assertEqual([(d["instance"], d["type"], d["W"]) for d in f.devices],
                         [("xnm0", "nmos", "0.5"), ("xpm6", "pmos", "0.5")])
        self.assertEqual(f.lut_dir, os.path.join(self.d, "luts"))
        self.assertEqual(G.GmidForm.from_dict(f.to_dict()).to_dict(), f.to_dict())

    def test_find_gmidtool(self):
        with tempfile.TemporaryDirectory(prefix="hsp gmid ") as g:
            open(os.path.join(g, "gmid_char.py"), "w").close()
            self.assertEqual(str(G.find_gmidtool(g)), os.path.realpath(g))
            old = os.environ.get("GMIDTOOL_HOME")
            os.environ["GMIDTOOL_HOME"] = g
            try:
                self.assertEqual(str(G.find_gmidtool()), os.path.realpath(g))
            finally:
                if old is None:
                    del os.environ["GMIDTOOL_HOME"]
                else:
                    os.environ["GMIDTOOL_HOME"] = old
        self.assertIsNone(G.find_gmidtool(os.path.join(self.d, "nowhere")))

    def test_build_and_prepare(self):
        f = G.suggest(self.nl)
        f.noise = {"fmin": "1", "fmax": "1e6", "points": "2"}
        runs = G.selected_runs(self.s, f)
        self.assertEqual([r.label for r in runs], ["TT_27C", "SS_m40C", "SS_125C"])
        f.selection = [["SS", -40.0]]
        self.assertEqual([r.label for r in G.selected_runs(self.s, f)], ["SS_m40C"])
        prepared = G.prepare(self.s, self.nl, f)
        self.assertEqual(len(prepared), 1)
        r = prepared[0]
        self.assertEqual(r.problems, [], r.problems)
        self.assertEqual(r.testbench, os.path.join(self.d, "output", "gmid", "SS_m40C", "tb_gmid.sp"))
        with open(r.testbench) as fh:
            tb = fh.read()
        lines = tb.splitlines()
        self.assertTrue(lines[0].startswith("* gm/Id testbench | HSPICETool gm/Id SS_m40C"))
        self.assertIn(".LIB '%s' ss" % self.lib, lines)
        self.assertIn(".INCLUDE '%s'" % self.inc, lines)
        self.assertIn(".OPTION runlvl=6", lines)
        self.assertNotIn(".option runlvl=5", lines)           # the setup's option wins
        self.assertIn(".PARAM other=4", lines)                # corner wins
        self.assertNotIn(".PARAM vvgs=0.3", lines)            # swept parameters belong to gmid_char.py
        self.assertIn("*HSPICETool* .dc vvgs 0 0.8 0.01", lines)
        self.assertEqual(lines[-1], ".END")
        self.assertFalse([l for l in lines if l.lower().startswith(".param") and "len_n" in l])
        cmds = G.commands(f, "/opt/GMIDTool", prepared)
        self.assertEqual(cmds, [("gmid SS_m40C", [sys.executable, "gmid_char.py", r.config], "/opt/GMIDTool")])
        argv, cwd = G.explorer_command(f, "/opt/GMIDTool")
        self.assertEqual(argv[1:], [os.path.join("gui_qt", "gmid_gui_qt.py"), os.path.join(self.d, "luts")])

    def test_config_parsed_by_gmidtool(self):
        gdir, gc = load_gmid_char()
        if gc is None:
            self.skipTest("GMIDTool not found next to HSPICETool (or GMIDTOOL_HOME); config parse not checked")
        f = G.suggest(self.nl)
        f.noise = {"fmin": "1", "fmax": "1e6", "points": "2", "vgs_step": "0.1", "vds_step": "0.1"}
        f.n_jobs = 3
        f.L = "0.1, 0.2 0.5"
        run = G.selected_runs(self.s, f)[1]
        prepared = G.prepare(self.s, self.nl, G.GmidForm.from_dict(dict(f.to_dict(), selection=[["SS", -40.0]])))
        cfg = gc.load_config(prepared[0].config)
        self.assertEqual(cfg["process"], {"lib": "", "corner": "SS", "temp": -40.0})
        self.assertEqual(cfg["netlist"]["file"], prepared[0].testbench)
        self.assertEqual(cfg["netlist"]["L"], ["len_n", "len_p"])
        self.assertEqual((cfg["netlist"]["vgs"], cfg["netlist"]["vds"], cfg["netlist"]["vdd"]),
                         ("vvgs", "vvds", "vvdd"))
        self.assertEqual(cfg["simulator"]["command"], "hspice")
        self.assertEqual(cfg["simulator"]["n_jobs"], 3)
        self.assertEqual(cfg["simulator"]["workdir"], os.path.join(self.d, "output", "gmid", "SS_m40C", "gmid_runs"))
        self.assertEqual(cfg["simulator"]["outdir"], os.path.join(self.d, "luts"))
        self.assertEqual(cfg["sweep"]["L"], [0.1, 0.2, 0.5])
        self.assertEqual(cfg["sweep"]["vgs"], [0.0, 0.8, 0.001])
        self.assertEqual(cfg["vdd"], 0.8)
        self.assertEqual([d["instance"] for d in cfg["devices"]], ["xnm0", "xpm6"])
        self.assertEqual(cfg["devices"][1]["type"], "pmos")
        self.assertEqual(cfg["devices"][0]["W"], 0.5)
        self.assertEqual(list(cfg["probes"]), ["ID", "GM", "GDS", "CGG", "CGD", "CGS"])
        self.assertEqual(cfg["noise"]["points"], 2)
        # the testbench copy survives gmid_char's rewriting
        deck = gc.prepare_netlist(cfg, 0.2)
        dl = deck.splitlines()
        self.assertIn(".LIB '%s' ss" % self.lib, dl)
        self.assertIn(".INCLUDE '%s'" % self.inc, dl)
        self.assertIn("xnm0 d g 0 0 nch_mac l=len_n w=0.5u nf=1", dl)
        self.assertIn(".PARAM other=4", dl)
        ends = [l for l in dl if re.match(r"(?i)^\s*\.end\s*$", l)]
        self.assertEqual(ends, [".end"])
        self.assertEqual(dl[-1], ".end")
        self.assertEqual(len([l for l in dl if re.match(r"(?i)^\s*\.temp\b", l)]), 1)
        self.assertEqual(len([l for l in dl if re.match(r"(?i)^\s*\.dc\b", l)]), 1)
        self.assertIn(".param len_n=0.2u len_p=0.2u vvgs=0 vvds=0 vvdd=0.8", dl)
        self.assertFalse([l for l in dl if re.match(r"(?i)^\s*\.option\b", l) and "post=2 " in l
                          and "gmid" not in l and l != ".option post=2 post_version=2001 probe"])
        nz = gc.prepare_noise_netlist(cfg, 0.2, cfg["devices"][0])   # raises if xnm0 is not found
        self.assertIn("vgmid_sense d gmid_dsense dc 0 ac 1", nz)

    def test_validate(self):
        f = G.suggest(self.nl)
        self.assertEqual(G.validate(self.s, self.nl, f), [])
        self.s.simulator.command = "bsub -I hspice"
        f.devices[0]["instance"] = "xnope"
        f.param_vgs = "nothere"
        del f.probes["GDS"]
        f.vgs = "0 0.8"
        f.noise = {"fmin": "1", "fmax": "5e6"}
        txt = "\n".join(G.validate(self.s, self.nl, f))
        for needle in ("one executable", "xnope not found", "nothere does not occur in the netlist", "GDS",
                       "start stop step", "whole number of decades"):
            self.assertIn(needle, txt)


# no .PARAM line: gmid_char.py defines the swept names itself
TB_USED = """* gm/Id testbench, params used but not defined
vdd vdd 0 dc vvdd
vgn gn 0 dc vvgs
vdn dn 0 dc vvds
vgp gp 0 dc 'vvdd-vvgs'
vdp dp 0 dc 'vvdd-vvds'
xmn dn gn 0 0 nch_dev l=len_n w=1u nf=nf
xmp dp gp vdd vdd pch_dev l=len_p w=1u nf=nf
.end
"""

TB_USED_M = """* gm/Id testbench, M elements, sources without dc
vdd vdd 0 vvdd
vgn gn 0 vvgs
vdn dn 0 vvds
vgp gp 0 'vvdd-vvgs'
vdp dp 0 'vvdd-vvds'
mn dn gn 0 0 nch l=len_n w=1u nf=nf
mp dp gp vdd vdd pch l=len_p w=1u nf=nf
.end
"""


class GmidUsedNames(unittest.TestCase):
    """Swept names recognised by their use in the netlist, not only by a .PARAM definition."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp used ")
        self.d = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def scan(self, text, name="tb.sp"):
        p = os.path.join(self.d, name)
        with open(p, "w") as fh:
            fh.write(text)
        return N.scan(p)

    def setup_for(self, nl, params=()):
        s = S.Setup.new(nl.path)
        s.corners = [S.Corner("TT", True, {}, [27.0])]
        s.params = [S.Param(k, v) for k, v in params]
        return s

    def test_used_names(self):
        nl = self.scan(TB_USED)
        self.assertEqual(G.used_names(nl), ["vvdd", "vvgs", "vvds", "len_n", "nf", "len_p"])
        self.assertEqual(G.used_names(nl, sources_only=True), ["vvdd", "vvgs", "vvds"])
        nl = self.scan("* expressions and subcircuits\n"
                       ".param gw=2u ga='gb*2'\n"
                       ".subckt wrap d g s b l=1u wl=gw\n"
                       "mx d g s b nch l=l w='wl*k2' nf=nfin\n"
                       ".param k2=2\n"
                       ".ends\n"
                       "vgn g 0 pulse(0 vamp 1n) $ comment vnot\n"
                       "vsn s 0 dc 'v(x)*vvgs+sin(0)+1e-3+2.5u'\n"
                       "x1 d g 0 0 wrap l={len_n}\n"
                       "r1 d 0 rmod 1k\n"
                       ".dc vsweep 0 1 0.1\n"
                       ".end\n")
        u = G.used_names(nl)
        self.assertEqual(u, ["gb", "gw", "nfin", "vamp", "vvgs", "len_n"])
        for absent in ("l", "wl", "k2", "x", "sin", "pulse", "dc", "vsweep", "rmod", "vnot", "u"):
            self.assertNotIn(absent, [n.lower() for n in u])

    def test_suggest_by_use(self):
        for text in (TB_USED, TB_USED_M):
            nl = self.scan(text)
            f = G.suggest(nl)
            self.assertEqual(f.param_L, ["len_n", "len_p"], text)
            self.assertEqual((f.param_vgs, f.param_vds, f.param_vdd), ("vvgs", "vvds", "vvdd"), text)
            self.assertEqual(f.vdd, "0.8")                  # no definition anywhere: the default stays
            self.assertEqual([d["W"] for d in f.devices], ["1", "1"])
            self.assertEqual([d["nf"] for d in f.devices], ["", ""])     # nf=nf unresolved: empty
            self.assertEqual(G.validate(self.setup_for(nl, [("nf", "2")]), nl, G.suggest(nl, self.setup_for(
                nl, [("nf", "2")]))), [])

    def test_length_value_forms(self):
        for lval, want in (("'len_p'", ["len_p"]), ("{len_p}", ["len_p"]), ("'len_n*1'", ["len_n"]),
                           ("'lmin*kfac'", ["L"]), ("'len_n*kfac'", ["len_n"]), ("0.1u", ["L"])):
            nl = self.scan("* l forms\nvg g 0 vgs\nvd d 0 vds\nmn d g 0 0 nch l=%s w=1u\n.end\n" % lval)
            self.assertEqual(G.suggest(nl).param_L, want, lval)
        nl = self.scan("* two devices, one length\nmn d g 0 0 nch l=lch w=1u\nmn2 d g 0 0 nch l='lch' w=1u\n.end\n")
        self.assertEqual(G.suggest(nl).param_L, ["lch"])

    def test_w_nf_resolution(self):
        text = "* w and nf by name\nvg g 0 vgs\nvd d 0 vds\nvs s 0 vdd\nmn d g 0 0 nch l=lch w=wn nf=nf\n%s.end\n"
        nl = self.scan(text % ".param wn=0.5u nf=4\n")
        self.assertEqual((G.suggest(nl).devices[0]["W"], G.suggest(nl).devices[0]["nf"]), ("0.5", "4"))
        nl = self.scan(text % ".param wn=wbase nf=2 wbase=2u\n")       # followed through a second name
        self.assertEqual((G.suggest(nl).devices[0]["W"], G.suggest(nl).devices[0]["nf"]), ("2", "2"))
        nl = self.scan(text % "")
        s = self.setup_for(nl, [("wn", "0.3u"), ("nf", "3")])
        d = G.suggest(nl, s).devices[0]
        self.assertEqual((d["W"], d["nf"]), ("0.3", "3"))
        s.params[0].enabled = False                                    # a disabled variable does not count
        self.assertEqual(G.suggest(nl, s).devices[0]["W"], "")
        nl = self.scan(text % ".param wn=1u nf=2\n")                   # the design variable replaces it in the copy
        d = G.suggest(nl, self.setup_for(nl, [("wn", "0.3u")])).devices[0]
        self.assertEqual((d["W"], d["nf"]), ("0.3", "2"))
        nl = self.scan(text % ".param nf=1.5 wn='2*wu'\n")             # not an integer / an expression
        d = G.suggest(nl).devices[0]
        self.assertEqual((d["W"], d["nf"]), ("", ""))
        nl = self.scan(text % "")
        f = G.suggest(nl)
        self.assertEqual((f.devices[0]["W"], f.devices[0]["nf"]), ("", ""))
        txt = "\n".join(G.validate(self.setup_for(nl), nl, f))
        self.assertIn("W must be a positive number", txt)
        self.assertIn("nf must be an integer", txt)
        self.assertIn("note: instance mn uses parameter wn", txt)
        self.assertIn("note: instance mn uses parameter nf", txt)
        nl = self.scan("* no nf\nvg g 0 vgs\nvd d 0 vds\nvs s 0 vdd\nmn d g 0 0 nch l=lch w=1u\n.end\n")
        self.assertEqual(G.suggest(nl).devices[0]["nf"], "1")

    def test_vdd_value_from_definition(self):
        nl = self.scan(TB_USED.replace("xmn", ".param vvdd=1.2\nxmn"))
        f = G.suggest(nl)
        self.assertEqual((f.vdd, f.vgs, f.vds), ("1.2", "0 1.2 0.001", "0 1.2 0.01"))
        nl = self.scan(TB_USED)
        f = G.suggest(nl, self.setup_for(nl, [("vvdd", "0.9")]))
        self.assertEqual((f.vdd, f.vgs), ("0.9", "0 0.9 0.001"))
        f = G.suggest(nl, self.setup_for(nl, [("vsup2", "0.9")]))
        self.assertEqual(f.param_vdd, "vvdd")                          # the source's name wins

    def test_prefers_source_name(self):
        nl = self.scan("* a defined but unused vgs\n.param vgs=0.3\nvg g 0 vgs_in\nvd d 0 vds\n"
                       "mn d g 0 0 nch l=lch w=1u\n.end\n")
        self.assertEqual(G.suggest(nl).param_vgs, "vgs_in")

    def test_validate_by_use(self):
        nl = self.scan(TB_USED)
        s = self.setup_for(nl, [("nf", "1")])
        f = G.suggest(nl, s)
        self.assertEqual(G.validate(s, nl, f), [])                    # used, not defined: no problem
        f.param_vgs = "nowhere"
        msgs = G.validate(s, nl, f)
        self.assertEqual([m for m in msgs if not m.startswith("note:")],
                         ["parameter nowhere does not occur in the netlist (no element, source or .PARAM uses or "
                          "defines it); check the name on the form"])
        s.params.append(S.Param("nowhere", "0.4"))                     # defined but unreferenced: a note
        msgs = G.validate(s, nl, f)
        self.assertEqual(len(msgs), 1, msgs)
        self.assertTrue(msgs[0].startswith("note: parameter nowhere is defined but no element"), msgs)
        nl = self.scan(TB_USED.replace("xmn", ".param vunused=0.3\nxmn"))
        f = G.suggest(nl, s)
        f.param_vds = "vunused"
        msgs = G.validate(s, nl, f)
        self.assertEqual([m for m in msgs if not m.startswith("note:")], [])
        self.assertIn("vunused", "".join(msgs))
        s.corners[0].params["nf"] = "2"                                 # a corner parameter defines nf too
        s.params = []
        self.assertEqual([m for m in G.validate(s, nl, G.suggest(nl, s)) if "nf" in m and "instance" in m], [])

    def test_prepare_without_definitions(self):
        nl = self.scan(TB_USED)
        s = self.setup_for(nl, [("nf", "2")])
        lib = os.path.join(self.d, "fake.lib")
        with open(lib, "w") as fh:
            fh.write(".lib tt\n.endl tt\n")
        m = s.add_model(lib, "lib", "tt")
        s.corners = [S.Corner("TT", True, {m.id: "tt"}, [27.0])]
        f = G.suggest(nl, s)
        self.assertEqual([d["nf"] for d in f.devices], ["2", "2"])
        prepared = G.prepare(s, nl, f)
        self.assertEqual(len(prepared), 1)
        r = prepared[0]
        self.assertEqual(r.problems, [], r.problems)
        with open(r.testbench) as fh:
            tb = fh.read().splitlines()
        self.assertIn(".PARAM nf=2", tb)
        self.assertIn("xmn dn gn 0 0 nch_dev l=len_n w=1u nf=nf", tb)
        self.assertEqual([l for l in tb if l.lower().startswith(".param") and "nf" not in l], [])
        with open(r.config) as fh:
            cfg_text = fh.read()
        for line in ("param_L = len_n len_p", "param_vgs = vvgs", "param_vds = vvds", "param_vdd = vvdd", "nf = 2"):
            self.assertIn(line, cfg_text.splitlines())
        gdir, gc = load_gmid_char()
        if gc is None:
            self.skipTest("GMIDTool not found next to HSPICETool (or GMIDTOOL_HOME); gmid_char check not run")
        cfg = gc.load_config(r.config)
        self.assertEqual(cfg["netlist"]["L"], ["len_n", "len_p"])
        self.assertEqual((cfg["netlist"]["vgs"], cfg["netlist"]["vds"], cfg["netlist"]["vdd"]),
                         ("vvgs", "vvds", "vvdd"))
        deck = gc.prepare_netlist(cfg, 0.2).splitlines()
        pl = [l for l in deck if re.match(r"(?i)^\s*\.param\b", l)]
        defs = [kv.split("=")[0].lower() for l in pl for kv in l.split()[1:] if "=" in kv]
        for n in ("len_n", "len_p", "vvgs", "vvds", "vvdd"):
            self.assertEqual(defs.count(n), 1, (n, pl))
        self.assertIn(".param len_n=0.2u len_p=0.2u vvgs=0 vvds=0 vvdd=0.8", deck)
        self.assertIn("xmp dp gp vdd vdd pch_dev l=len_p w=1u nf=nf", deck)


if __name__ == "__main__":
    unittest.main()
