"""Result files, the mode --results, and EMIRTool without numpy and without ctypes."""
import os
import subprocess
import sys
import unittest

import mapfiles as F
from common import ROOT, FlowDir, WorkDir

from emirtool import asciimap as A
from emirtool import results as R
from emirtool.core import FlowError
from emirtool.setup import Setup

EMIR = [sys.executable, os.path.join(ROOT, "emir.py")]
# a finder in front of all others that refuses some modules, then the code
BLOCK = """import sys
class Finder(object):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in %r:
            raise ImportError("blocked: " + name)
for name in %r:
    assert name not in sys.modules, name
sys.meta_path.insert(0, Finder())
sys.path.insert(0, %r)
"""


def python(blocked, code, *args, **kw):
    p = subprocess.run([sys.executable, "-c", BLOCK % (blocked, blocked, ROOT) + code] + list(args),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=120, **kw)
    return p.returncode, p.stdout, p.stderr


class Find(WorkDir):
    def names(self, found):
        return [(r.net, r.analysis, r.kind) for r in found.files]

    def test_names(self):
        for name in ("xa-NET_A_irms.ascii", "xa-NET_A_vmax.ascii", "xa-A-b_1_acpc.ascii", "xa_imax.ascii",
                     "xa-_x_iabs.ascii", "xa-imax_iavg.ascii", "xa-NETA_irms.ragds", "xa.log", "xa-NETA_irms.ascii.gz"):
            self.write("out/" + name, b"123")
        found = R.find(self.path("out"))
        self.assertEqual(self.names(found), [("", "imax", "em"), ("A-b_1", "acpc", "em"), ("NET_A", "vmax", "ird"),
                                             ("NET_A", "irms", "em"), ("_x", "iabs", "em"), ("imax", "iavg", "em")])
        self.assertEqual(found.unknown, [])
        self.assertEqual((found.files[0].path, found.files[0].size), (self.path("out", "xa_imax.ascii"), 3))
        self.assertEqual(R.find(self.path("out")), found)
        self.assertEqual(self.names(R.find(self.path("out"), "xa-NET")), [])

    def test_not_recognised(self):
        for name in ("xa-NETA_foo.ascii", "yy-NETA_irms.ascii", "xa-_irms.ascii", "xaNETA_irms.ascii", "irms.ascii",
                     "xa-NETA_IRMS.ascii", ".ascii"):
            self.write("out/" + name, b"")
        os.mkdir(self.path("out", "xa-NETB_irms.ascii"))
        os.symlink("nothing", self.path("out", "xa-NETC_irms.ascii"))
        found = R.find(self.path("out"))
        self.assertEqual(found.files, [])
        why = dict((os.path.basename(p), text) for p, text in found.unknown)
        self.assertEqual([os.path.basename(p) for p, _ in found.unknown], sorted(why))
        self.assertEqual(len(why), 9)
        self.assertIn("'foo' is not an analysis (known: vmax, imax, irms, iabs, iavg, acpc)", why["xa-NETA_foo.ascii"])
        for name in ("yy-NETA_irms.ascii", "xa-_irms.ascii", "xaNETA_irms.ascii", "irms.ascii"):
            self.assertIn("" if name == "irms.ascii" else "does not begin with 'xa-<net>_' or 'xa_'", why[name])
        self.assertEqual((why["xa-NETB_irms.ascii"], why["xa-NETC_irms.ascii"]), ("not a file", "not a file"))
        with self.assertRaisesRegex(FlowError, "cannot be read"):
            R.find(self.path("none"))


class DefaultFolder(FlowDir):
    def test_last_run(self):
        self.s.run.rundir, self.s.run.output = ".", "o[1]/{cell}/{run}"
        with self.assertRaisesRegex(FlowError, r"no run folder .*/o\[1\]/mycell/run<number> yet"):
            R.default_folder(self.s)
        for name in ("run001", "run003", "run010", "run1000", "runx", "run2000 old"):
            os.makedirs(self.path("o[1]", "mycell", name))
        self.write("o[1]/mycell/run3000", b"a file")
        self.assertEqual(R.default_folder(self.s), self.path("o[1]", "mycell", "run1000"))
        self.s.run.output = "fixed/{cell}"
        self.assertEqual(R.default_folder(self.s), self.path("fixed", "mycell"))
        self.s.run.output = "{nonsense}/{run}"
        with self.assertRaisesRegex(FlowError, "nonsense"):
            R.default_folder(self.s)


@unittest.skipIf(A.np is None, "no numpy")
class Cli(FlowDir):
    def emir(self, *args):
        p = subprocess.run(EMIR + list(args), cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        self.assertEqual(p.stderr, "")
        return p.returncode, p.stdout.splitlines()

    def test_pass(self):
        self.write("out/xa-NETA_irms.ascii", F.em([F.EM_ROW, F.EM_ROW.replace("0.640", "1.250")]).encode())
        self.write("out/xa-NETA_vmax.ascii", (F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW).encode())
        self.write("out/xa-NETA_foo.ascii", b"")
        rc, out = self.emir("--results", "out")
        self.assertEqual((rc, out[-1]), (0, "RESULTS PASS: 2 of 2 files good, 3 rows, 1 with I/Imax >= 1, "
                                            "1 not recognised"))
        self.assertEqual(out[0], "result folder: " + self.path("out"))
        for line in ("  columns: " + " ".join(F.EM_COLUMNS), "  rows per net: NETA 2", "  rows per layer: V2 2",
                     "  area (um): x 10.1234 to 10.1234, y 250.5000 to 250.5000",
                     "  largest i_imax: 1.25, rows with i_imax >= 1: 1", "  largest dV: 4.9",
                     "  note: unit not stated in the header: X, taken as um"):
            self.assertIn(line, out)
        self.assertTrue([x for x in out if x.startswith("not recognised: xa-NETA_foo.ascii: 'foo' is not")])

    def test_fail(self):
        good = F.em([F.EM_ROW]).encode()
        self.write("out/xa-NETA_irms.ascii", good)
        self.write("out/xa-NETB_irms.ascii", F.em([F.EM_ROW, F.EM_ROW + " 1"]).encode())
        rc, out = self.emir("--results", "out")
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].startswith("RESULTS FAIL: 1 of 2 files good, 1 rows, "), out[-1])
        self.assertIn("xa-NETB_irms.ascii, line 7: 16 fields, expected 15", out[-1])
        self.write("new/xa-NETA_irms.ascii", F.em([F.EM_ROW + " 5"], F.EM_TITLES + "  Fancy").encode())
        rc, out = self.emir("--results", "new")
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].endswith("; first: xa-NETA_irms.ascii: 1 unknown title (Fancy)"), out[-1])
        self.write("empty/x.txt", b"")
        for folder, text in (("empty", "no result table (.ascii) in"), ("none", "cannot be read")):
            rc, out = self.emir("--results", folder)
            self.assertEqual((rc, text in out[-1], out[-1][:14]), (1, True, "RESULTS FAIL: "))

    def test_folder_of_the_setup(self):
        self.s.save()
        rc, out = self.emir("--results")
        self.assertEqual((rc, out[-1][:44]), (1, "RESULTS FAIL: there is no run folder " + self.d[:7]))
        self.write("emir/mycell/run002/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        for args in (["--mode", "emir", "--results"], ["emirtool.json", "--mode", "emir", "--results"]):
            rc, out = self.emir(*args)
            self.assertEqual((rc, out[-1][:36]), (0, "RESULTS PASS: 1 of 1 files good, 1 r"), out)
            self.assertIn("result folder: " + self.path("emir", "mycell", "run002"), out)


class WithoutModules(WorkDir):
    def test_no_numpy(self):
        """Every other part works; the results give one clear error."""
        path = self.write("out/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        code = """
import emirtool.cli as C, emirtool.xarun, emirtool.results
assert "numpy" not in sys.modules
sys.exit(C.main(sys.argv[1:]))"""
        Setup(self.ex).save(self.path("emirtool.json"))
        want = "numpy, which cannot be imported in Python %d.%d.%d (ImportError: blocked: numpy)" % sys.version_info[:3]
        for args, rc, text in ((["--unchecked"], 0, "column titles of the ASCII"), (["--print"], 0, "command"),
                               (["--libs"], 1, ""), (["--results", "out"], 1, want)):
            got = python(["numpy"], code, *args, cwd=self.d)
            self.assertNotIn("Traceback", got[2])
            self.assertEqual((got[0], text in got[1] or args == ["--print"] and "xcalibre" in got[1]), (rc, True), got)
        code = """
from emirtool import asciimap, mapgeom
from emirtool.core import FlowError
for call in (lambda: asciimap.read(sys.argv[1]), lambda: mapgeom.make_shapes(None), lambda: mapgeom.pick(None, (0, 0)),
             lambda: mapgeom.render(None, (0, 0, 1, 1), (1, 1))):
    try:
        call()
    except FlowError as e:
        print(e)"""
        rc, out, err = python(["numpy"], code, path)
        self.assertEqual((rc, err, out.count(want)), (0, "", 4), out)

    @unittest.skipIf(A.np is None, "no numpy")
    def test_window_without_numpy(self):
        """The window does not need it either: its modules load."""
        rc, out, err = python(["numpy"], "import emirtool.gui.mainwindow; print('numpy' in sys.modules)",
                              env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        if "PyQt5" in err:
            self.skipTest("no PyQt5")
        self.assertEqual((rc, out), (0, "False\n"), err)
        rc, out, err = python([], "import emirtool.gui.mainwindow; print('numpy' in sys.modules)")       # it is there
        self.assertEqual((rc, out), (0, "False\n"), err)

    @unittest.skipIf(A.np is None, "no numpy")
    def test_no_ctypes(self):
        """The whole feature with numpy in a Python without ctypes, as on the server."""
        text = F.ends([("M1", 1, 2, 9, 2, 0.5, 4), ("M8", 0, 0, 5, 5, 1, 9)])
        path = self.write("out/xa-NETA_irms.ascii", text.encode())
        code = """
import emirtool.cli as C
from emirtool import asciimap, mapgeom
t = asciimap.read(sys.argv[1], "em")
s = mapgeom.make_shapes(t)
image, dimmed = mapgeom.render(s, (-10000, -10000, 100000, 100000), (300, 200), highlight=[0])
print(t.summary().rows, t.worst(1).tolist(), t.row(1)["layer"], image.max(), dimmed.any())
print(mapgeom.pick(s, (20000, 20000), 5).tolist())
code = C.main(["--results", sys.argv[2]])
print(sorted(m for m in sys.modules if m.split(".")[0] in ("ctypes", "_ctypes")))
sys.exit(code)"""
        rc, out, err = python(["ctypes", "_ctypes"], code, path, self.path("out"))
        self.assertEqual((rc, err), (0, ""), out)
        self.assertEqual(out.splitlines()[:2] + out.splitlines()[-1:], ["2 [1] M8 4 True", "[1, 0]", "[]"])
        self.assertIn("\nRESULTS PASS: 1 of 1 files good, 2 rows, 1 with", out)


if __name__ == "__main__":
    unittest.main()
