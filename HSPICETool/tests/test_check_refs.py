"""Tests of check_refs.py on synthetic netlists and a synthetic library (no PDK, no design data)."""
import contextlib
import io
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

import check_refs as CR  # noqa: E402

TB = """synthetic testbench
.subckt inv in out vdd vss
xm0 out in vdd vdd pdev_mac w=1u l=0.1u
m1 out in vss vss ndev w=1u l=0.1u
.ends
.subckt ring o vdd vss
xi0 a o vdd vss inv
xc0 o vss capcell c=1p
.ends
.model ndev nmos level=1
xi0 o vdd 0 ring
v1 vdd 0 1
.end
"""
LIB = """* synthetic library
.lib tt
.lib 'models.l' tt_mos
.include 'caps.inc'
.endl
.lib tt_mos
.subckt pdev_mac d g s b
.ends
.endl
"""


def run(args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = CR.main(args)
    return code, out.getvalue()


class CheckRefs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.tb = os.path.join(self.d, "tb.sp")
        self.lib = os.path.join(self.d, "models.l")
        with open(self.tb, "w") as fh:
            fh.write(TB)
        with open(self.lib, "w") as fh:
            fh.write(LIB)

    def tearDown(self):
        self.tmp.cleanup()

    def caps(self, text):
        with open(os.path.join(self.d, "caps.inc"), "w") as fh:
            fh.write(text)

    def test_lists_only_the_names_the_netlist_does_not_define(self):
        code, out = run([self.tb])
        self.assertEqual(code, 0, out)
        self.assertIn("names used but not defined in the netlist: 2", out)
        self.assertIn("pdev_mac", out)
        self.assertIn("capcell", out)
        self.assertNotIn("ndev ", out)                      # defined by .MODEL in the netlist
        self.assertNotIn("  inv ", out)                     # defined by .SUBCKT in the netlist
        self.assertIn("CHECK:", out)

    def test_library_search_follows_lib_and_include_and_names_the_section(self):
        self.caps(".subckt othercap a b\n.ends\n")
        code, out = run([self.tb, "--lib", self.lib])
        self.assertEqual(code, 1, out)
        self.assertIn("FOUND in models.l:tt_mos", out)
        self.assertIn("capcell", out)
        self.assertIn("NOT FOUND in the --lib files", out)
        self.assertIn("FAIL: 1 name(s) defined nowhere", out)
        self.caps(".subckt capcell a b\n.ends\n")           # now defined in the included file
        code, out = run([self.tb, "--lib", self.lib])
        self.assertEqual(code, 0, out)
        self.assertIn("FOUND in caps.inc", out)
        self.assertIn("PASS:", out)

    def test_encrypted_block_missing_include_and_missing_netlist(self):
        self.caps(".prot\nxyz\n.unprot\n")
        code, out = run([self.tb, "--lib", self.lib])
        self.assertIn("encrypted block", out)
        with open(self.tb, "w") as fh:
            fh.write(TB.replace(".subckt inv", ".include 'gone.sp'\n.subckt inv", 1))
        code, out = run([self.tb])
        self.assertEqual(code, 1, out)
        self.assertIn("FILE NOT FOUND", out)
        code, out = run([os.path.join(self.d, "nope.sp")])
        self.assertEqual(code, 2, out)


if __name__ == "__main__":
    unittest.main()
