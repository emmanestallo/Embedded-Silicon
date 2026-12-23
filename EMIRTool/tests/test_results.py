"""Result files, the mode --results, and EMIRTool without numpy and without ctypes."""
import os
import random
import subprocess
import sys
import threading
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
        self.assertEqual(set(r.prefix for r in found.files), {"xa"})
        self.assertEqual(self.names(R.find(self.path("out"), "xa")), self.names(found))
        self.assertEqual(self.names(R.find(self.path("out"), "xa-NET")), [])

    def test_any_prefix(self):
        """The prefix ends at the first '-'; a head without one is a table of all nets."""
        for name, prefix, net in (("run_7-NET_A", "run_7", "NET_A"), ("top.x-A-b_1", "top.x", "A-b_1"),
                                  ("a-b", "a", "b"), ("blk_a", "blk_a", ""), ("x", "x", ""), ("my-run-NETA", "my", "run-NETA"),
                                  ("p--NETA", "p", "-NETA"), ("p-NETA-", "p", "NETA-")):
            self.write("out/%s_vmax.ascii" % name, b"12")
            found = R.find(self.path("out"))
            self.assertEqual([tuple(r) for r in found.files], [
                (self.path("out", name + "_vmax.ascii"), net, "vmax", "ird", 2, prefix)])
            self.assertEqual(found.unknown, [])
            os.unlink(self.path("out", name + "_vmax.ascii"))

    def test_a_given_prefix(self):
        """The remedy for a prefix that holds a '-', and a choice among several."""
        for name in ("my-run-NETA_vmax", "my-run_imax", "my-NETB_vmax", "my-runner-NETC_vmax", "my-run-_vmax"):
            self.write("out/%s.ascii" % name, b"")
        found = R.find(self.path("out"), "my-run")
        self.assertEqual([(r.prefix, r.net, r.analysis) for r in found.files],
                         [("my-run", "", "imax"), ("my-run", "NETA", "vmax")])
        self.assertEqual([os.path.basename(p) for p, _ in found.unknown],
                         ["my-NETB_vmax.ascii", "my-run-_vmax.ascii", "my-runner-NETC_vmax.ascii"])
        for _, why in found.unknown:
            self.assertEqual(why, "the name does not begin with 'my-run-<net>_' or 'my-run_'")

    def test_order_and_partners_with_two_prefixes(self):
        for name in ("b-NETA_vmax", "a-NETB_vmax", "b-NETA_imax", "a-NETA_irms", "a_vmax", "b_imax", "a-NETA_vmax"):
            self.write("out/%s.ascii" % name, b"")
        files = R.find(self.path("out")).files
        self.assertEqual([(r.prefix, r.net, r.analysis) for r in files], [
            ("a", "", "vmax"), ("a", "NETA", "vmax"), ("a", "NETA", "irms"), ("a", "NETB", "vmax"), ("b", "", "imax"),
            ("b", "NETA", "vmax"), ("b", "NETA", "imax")])
        self.assertEqual([[os.path.basename(q.path)[:-6] for q in R.partners(files, r)] for r in files], [
            [], ["a-NETA_irms"], ["a-NETA_vmax"], [], [], ["b-NETA_imax"], ["b-NETA_vmax"]])

    def test_not_recognised(self):
        for name in ("xa-NETA_foo.ascii", "-NETA_irms.ascii", "xa-_irms.ascii", "_irms.ascii", "irms.ascii",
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
        for name in ("-NETA_irms.ascii", "xa-_irms.ascii", "_irms.ascii", "irms.ascii"):
            self.assertEqual("the name does not have the form '<prefix>-<net>_irms' or '<prefix>_irms'", why[name])
        self.assertEqual((why["xa-NETB_irms.ascii"], why["xa-NETC_irms.ascii"]), ("not a file", "not a file"))
        with self.assertRaisesRegex(FlowError, "cannot be read"):
            R.find(self.path("none"))


class Scan(WorkDir):
    def tables(self, *names):
        for name in names:
            self.write(name, b"1")

    def scan(self, *args, **kw):
        """(names of the folders, the scan) of the folder t."""
        s = R.scan(self.path("t"), *args, **kw)
        return [f.name for f in s.folders], s

    def test_depth(self):
        self.tables("t/x_vmax.ascii", "t/a/x_vmax.ascii", "t/b/note.txt", "t/b/c/x_foo.ascii", "t/b/c/d/x_vmax.ascii")
        for depth, names, visited in ((0, ["."], 1), (1, [".", "a"], 3), (2, [".", "a", "b/c"], 4),
                                      (3, [".", "a", "b/c", "b/c/d"], 5), (9, [".", "a", "b/c", "b/c/d"], 5)):
            got, s = self.scan(depth)
            self.assertEqual((got, s.visited, s.unreadable, s.cut), (names, visited, 0, False), depth)
        self.assertEqual(s.folders[0].path, self.path("t"))
        self.assertEqual([len(f.found.files) for f in s.folders], [1, 1, 0, 1])
        self.assertEqual(len(s.folders[2].found.unknown), 1)
        for f in s.folders:
            self.assertEqual(f.found, R.find(f.path))
        self.assertEqual(R.scan(self.path("t")), R.scan(self.path("t") + "/."))

    def test_order(self):
        self.tables(*("t/%s/x_vmax.ascii" % n for n in ("run10", "run2", "run2/b", "run2-x", "Run1", "a/z", "run2/a10",
                                                        "run2/a9")))
        self.assertEqual(self.scan()[0], ["a/z", "Run1", "run2", "run2/a9", "run2/a10", "run2/b", "run2-x", "run10"])
        self.tables("t/x_vmax.ascii")
        self.assertEqual(self.scan()[0][0], ".")
        self.tables("t/\u00b2/x_vmax.ascii", "t/2/x_vmax.ascii")            # a digit that int() does not take
        self.assertEqual(self.scan()[0][:2], [".", "2"])

    def test_what_is_left_out(self):
        self.tables("t/x_vmax.ascii", "t/.old/x_vmax.ascii", "t/a/x_vmax.ascii", "else/x_vmax.ascii")
        os.symlink("..", self.path("t", "a", "up"))                       # a loop
        os.symlink(self.path("else"), self.path("t", "link"))
        os.symlink("a", self.path("t", "x-dir_vmax.ascii"))
        names, s = self.scan(20)
        self.assertEqual((names, s.visited), ([".", "a"], 2))
        os.symlink("t", self.path("way"))                                 # the folder that is asked for may be a link
        self.assertEqual([f.name for f in R.scan(self.path("way")).folders], names)
        self.tables("t/b/my-run-A_vmax.ascii")
        self.assertEqual([(f.name, len(f.found.files)) for f in self.scan(prefix="my-run")[1].folders],
                         [(".", 0), ("a", 0), ("b", 1)])

    def test_unreadable(self):
        self.tables("t/x_vmax.ascii", "t/a/x_vmax.ascii", "t/a/in/x_vmax.ascii", "t/b/x_vmax.ascii")
        with self.assertRaisesRegex(FlowError, "none cannot be read: No such file"):
            R.scan(self.path("none"))
        os.chmod(self.path("t", "a"), 0)
        self.addCleanup(os.chmod, self.path("t", "a"), 0o755)
        try:
            os.listdir(self.path("t", "a"))
            self.skipTest("permissions cannot be taken away here")
        except PermissionError:
            pass
        names, s = self.scan()
        self.assertEqual((names, s.visited, s.unreadable, s.cut), ([".", "b"], 2, 1, False))
        with self.assertRaisesRegex(FlowError, "cannot be read: Permission denied"):
            R.scan(self.path("t", "a"))

    def test_limit(self):
        """The nearest folders come first, and the end of the search is said."""
        self.tables(*("t/%s/x_vmax.ascii" % n for n in ("a", "a/deep", "b", "c")))
        for limit, names, cut in ((1, [], True), (3, ["a", "b"], True), (4, ["a", "b", "c"], True),
                                  (5, ["a", "a/deep", "b", "c"], False), (6, ["a", "a/deep", "b", "c"], False)):
            got, s = self.scan(limit=limit)
            self.assertEqual((got, s.cut, s.visited), (names, cut, min(limit, 5)), limit)

    def test_cancel(self):
        self.tables("t/x_vmax.ascii", "t/a/x_vmax.ascii", "t/b/x_vmax.ascii")
        stop = threading.Event()
        self.assertEqual(len(self.scan(cancel=stop)[0]), 3)
        looks = []

        class Second(object):
            def is_set(self):
                looks.append(1)
                return len(looks) > 1
        with self.assertRaises(A.Cancelled):
            self.scan(cancel=Second())
        self.assertEqual(len(looks), 2)

    def test_newest(self):
        self.tables("t/a/x_vmax.ascii", "t/a/x_imax.ascii", "t/b/x_vmax.ascii", "t/c/x_vmax.ascii", "t/d/x_foo.ascii")
        for name, when in (("a/x_vmax", 50), ("a/x_imax", 70), ("b/x_vmax", 90), ("c/x_vmax", 90), ("d/x_foo", 999)):
            os.utime(self.path("t", name + ".ascii"), (when, when))
        s = self.scan()[1]
        self.assertEqual([f.newest for f in s.folders], [70, 90, 90, 0])  # an unknown file does not count
        self.assertEqual((R.latest(s.folders), R.latest(s.folders[:1]), R.latest([])), (1, 0, -1))

    def test_against_os_walk(self):
        """Random trees: the same folders, order, counts and times as a slow search with os.walk."""
        rng, seen = random.Random(20261224), {"cut": 0, "tables": 0, "hidden": 0}

        def key(name):                                                    # names are letters, then a number
            letters = name.rstrip("0123456789")
            return letters, int(name[len(letters):] or -1)
        for k in range(80):
            top = self.path("w%d" % k)
            os.mkdir(top)
            folders = [()]
            for _ in range(rng.randint(0, 25)):
                way = rng.choice(folders) + ("%s%s" % (rng.choice(["a", "run", "z", ".h"]), rng.choice(
                    ["", rng.randint(0, 12)])),)
                if way not in folders:
                    folders.append(way)
                    os.mkdir(os.path.join(top, *way))
            for way in folders:
                for name in rng.sample(["xa-NETA_vmax", "xa-NETA_imax", "yy_irms", "xa_foo", "notes"], rng.choice(
                        [0, 0, 1, 2])):
                    path = os.path.join(top, *(way + (name + rng.choice([".ascii", ".ascii", ".txt"]),)))
                    with open(path, "w") as fh:
                        fh.write("x" * rng.randint(0, 9))
                    os.utime(path, (rng.randint(1, 5),) * 2)
            if len(folders) > 1 and rng.random() < 0.5:
                os.symlink(top, os.path.join(top, *(rng.choice(folders) + ("link",))))
            depth, limit = rng.randint(0, 5), rng.choice([1, 3, 8, 1000])
            all_of = {}
            for path, _dirs, names in os.walk(top):
                way = tuple(p for p in os.path.relpath(path, top).split(os.sep) if p != ".")
                seen["hidden"] += any(p[0] == "." for p in way)
                if len(way) <= depth and not any(p[0] == "." for p in way):
                    all_of[way] = [n for n in names if n.endswith(".ascii")]
            order = sorted(all_of, key=lambda w: (len(w), [key(p) for p in w]))
            want = []
            for way in sorted(order[:limit], key=lambda w: [key(p) for p in w]):
                if all_of[way]:
                    path = os.path.join(top, *way)
                    known = [n for n in all_of[way] if not n.endswith("_foo.ascii") and n != "notes.ascii"]
                    want.append((path, "/".join(way) or ".", R.find(path), max(
                        [os.path.getmtime(os.path.join(path, n)) for n in known] or [0])))
                    self.assertEqual(sorted(os.path.basename(r.path) for r in want[-1][2].files), sorted(known))
            got = R.scan(top, depth, limit=limit)
            self.assertEqual([tuple(f) for f in got.folders], want)
            self.assertEqual((got.visited, got.unreadable, got.cut), (min(limit, len(order)), 0, len(order) > limit))
            seen["cut"] += got.cut
            seen["tables"] += len(want)
        self.assertGreater(min(seen.values()), 10, seen)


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

    def test_any_prefix(self):
        """--results takes the files of every prefix; check() of one alone."""
        for name in ("xa-NETA", "other-NETA", "other"):
            self.write("out/%s_irms.ascii" % name, F.em([F.EM_ROW]).encode())
        rc, out = self.emir("--results", "out")
        self.assertEqual((rc, out[-1][:31]), (0, "RESULTS PASS: 3 of 3 files good"), out)
        lines = []
        self.assertTrue(R.check(self.path("out"), lines.append, prefix="other"))
        self.assertIn("RESULTS PASS: 2 of 2 files good, 2 rows, 0 with I/Imax >= 1, 1 not recognised", lines)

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
