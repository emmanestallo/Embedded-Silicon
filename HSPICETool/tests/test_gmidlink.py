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
        for needle in ("one executable", "xnope not found", "nothere is not defined", "GDS",
                       "start stop step", "whole number of decades"):
            self.assertIn(needle, txt)


if __name__ == "__main__":
    unittest.main()
