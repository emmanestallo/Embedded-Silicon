"""The results viewer as a program of its own, emirview.py: started as a user does, from another folder than the one it
shows, on synthetic result files (mapfiles.py). Its window as a widget is tested in test_results_view.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import mapfiles as F
from common import ROOT, WorkDir

from emirtool import __version__
from emirtool import asciimap as A
from emirtool.gui import qtenv

VIEW = os.path.join(ROOT, "emirview.py")
DRIVER = os.path.join(ROOT, "tests", "viewer_driver.py")
try:
    import PyQt5.QtWidgets  # noqa: F401
    HAS_QT = True
except Exception:
    HAS_QT = False


def listing(top):
    """{path: (size, time of the last change)} of all files and folders of a tree."""
    out = {}
    for d, dirs, names in os.walk(top):
        for path in [d] + [os.path.join(d, n) for n in names]:
            info = os.lstat(path)
            out[os.path.relpath(path, top)] = info.st_size, info.st_mtime_ns
    return out


class Program(WorkDir):
    def setUp(self):
        super(Program, self).setUp()
        other = tempfile.TemporaryDirectory(prefix="emir view ")          # current directory, settings and records
        self.addCleanup(other.cleanup)
        self.other = os.path.realpath(other.name)
        self.here, self.data = os.path.join(self.other, "here"), self.path("data")
        os.mkdir(self.here)
        self.env = dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=os.path.join(self.other, "config"))
        self.env.pop("PYTHONDONTWRITEBYTECODE")                           # as a user has it
        self.env["PYTHONPYCACHEPREFIX"] = os.path.join(self.other, "cache")

    def start(self, *args, **kw):
        p = subprocess.run([sys.executable] + list(args), cwd=self.here, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=120, env=dict(self.env, **kw))
        return p.returncode, p.stdout, p.stderr

    def drive(self, *args):
        """(exit code, stderr, {event: record}) of the driver, and nothing was written into either folder."""
        before = listing(self.d), listing(self.here)
        record = os.path.join(self.other, "events")
        rc, out, err = self.start(DRIVER, record, *args)
        self.assertEqual((listing(self.d), listing(self.here)), before)
        self.assertEqual(out, "")
        with open(record) as fh:
            events = dict((r["event"], r) for r in map(json.loads, fh))
        os.unlink(record)
        return rc, err, events

    def test_help_and_version(self):
        rc, out, err = self.start(VIEW, "--version")
        self.assertEqual((rc, out, err), (0, "EMIRTool %s, results viewer\n" % __version__, ""))
        rc, out, err = self.start(VIEW, "--help")
        self.assertEqual((rc, err), (0, ""))
        for text in ("usage: emirview.py", "DIR", "--depth N", "--prefix NAME", "--theme {dark,light}", "--version",
                     "It writes no file"):
            self.assertIn(text, " ".join(out.split()))

    def test_usage_errors(self):
        """Exit code 2 and a message; Qt is not even looked for."""
        file = self.write("data/x.txt", b"")
        for args, text in (([self.path("none")], "none is not a folder"), ([file], "x.txt is not a folder"),
                           (["--depth", "-1"], "number of levels"), (["--depth", "x"], "number of levels"),
                           (["--prefix", ""], "the name is empty"), (["--theme", "blue"], "invalid choice"),
                           (["a", "b"], "unrecognized arguments")):
            rc, out, err = self.start(VIEW, *args, **{"_EMIRTOOL_PYQT5": "5.15.12"})
            self.assertEqual((rc, out), (2, ""), args)
            self.assertIn(text, err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(listing(self.here).keys(), {"."})

    def test_without_qt(self):
        from test_results import python
        rc, out, err = python(["PyQt5"], "import emirview; sys.exit(emirview.main([sys.argv[1]]))", self.d)
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("the GUI cannot start (blocked: PyQt5", err)
        self.assertIn("setup_emirpy.sh", err)
        self.assertNotIn("--print", err)
        rc, out, err = self.start(VIEW, _EMIRTOOL_PYQT5="5.15.12")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn(qtenv.FAULTY["5.15.12"], err)

    def tables(self):
        pair = F.pair_of([("NETA", "R1_1", "M1", 0, 0, 90000, 0, 4000, 2)],
                         [("NETA", "R1_1", "M1", 0, 0, 3, 2.0), ("NETA", "R1_1", "M1", 90000, 0, 2, 1.0)])
        for name, text in (("a/xa-NETA_vmax", pair.ird), ("a/xa-NETA_imax", pair.em), ("a/my-run-NETB_imax", pair.em),
                           ("b/c/xa_foo", "")):
            self.write("data/%s.ascii" % name, text.encode())

    @unittest.skipUnless(HAS_QT and A.np is not None, "no PyQt5 or no numpy")
    def test_window(self):
        """Lists, loads with Return, closes; an exception in a slot does not end it."""
        self.tables()
        rc, err, events = self.drive(self.data)
        self.assertEqual(rc, 0, err)
        w = events["window"]
        self.assertEqual((w["title"], w["visible"], w["folders"], w["focus"]),
                         ("EMIR results - " + self.data, True, ["a", "b/c"], True))
        self.assertEqual(w["files"], [
            ["my-run-NETB", "imax (EM)"], ["xa-NETA", "vmax (IR drop)"], ["xa-NETA", "imax (EM)"]])
        self.assertEqual((events["loaded"]["title"], events["loaded"]["rows"]), ("my-run-NETB_imax.ascii", 1))
        self.assertTrue(events["hook"]["status"].startswith("unexpected error: division by zero"), events["hook"])
        self.assertTrue(events["hook"]["visible"])
        self.assertIn("ZeroDivisionError", err)

    @unittest.skipUnless(HAS_QT and A.np is not None, "no PyQt5 or no numpy")
    def test_options(self):
        """A relative folder, the current directory by default, depth and prefix."""
        self.tables()
        rc, err, events = self.drive(os.path.relpath(self.data, self.here), "--prefix", "xa")
        self.assertEqual((rc, events["window"]["prefixes"]), (0, ["xa"]), err)
        self.assertEqual((events["loaded"]["title"], events["loaded"]["rows"], events["loaded"]["partner"]),
                         ("xa-NETA_vmax.ascii", 2, "imax"))
        self.assertEqual(events["loaded"]["status"], "Loaded xa-NETA_vmax.ascii: 2 rows")
        rc, err, events = self.drive(self.data, "--depth", "0")
        self.assertEqual((rc, err, events["window"]["files"]), (0, "", []))
        self.assertEqual(events["window"]["text"], "No result table (.ascii) in %s, searched without its subfolders."
                         % self.data)
        rc, err, events = self.drive()
        self.assertEqual((rc, events["window"]["title"]), (0, "EMIR results - " + self.here), err)
        self.assertEqual(events["end"]["modules"], ["emirtool.setup"])    # not the main window


if __name__ == "__main__":
    unittest.main()
