"""The tab Results: what it adds to the viewer (test_results_view.py), and its place in the main window. Offscreen Qt
and synthetic result files (mapfiles.py); the base class and its rules are those of test_gui.py."""
import subprocess
import sys
import threading
import unittest

import mapfiles as F
import test_gui
from common import ROOT, wait_for
from test_gui import GuiBase, spin

from emirtool import asciimap as A

try:
    from PyQt5 import QtCore, QtTest
except Exception:                                     # setUpModule skips the tests
    pass

TAB = 3


def setUpModule():
    test_gui.setUpModule()


class Tab(GuiBase):
    def finish(self):
        v = self.win.results.view
        spin(lambda: v.task is None and v.search is None and not v.map.busy())


@unittest.skipIf(A.np is None, "no numpy")
class InTheMainWindow(Tab):
    def test_last_run(self):
        """The folder of the last run when the tab is shown first, and again on request."""
        w = self.ready(**{"run.rundir": "."})
        v = w.results.view
        self.assertEqual(v.folder.text(), "")
        w.tabs.setCurrentIndex(TAB)
        self.assertIn("No result folder: there is no run folder", v.map.text)
        self.assertEqual((self.status(), v.check_btn.isEnabled()), (v.map.text, False))
        run = w.setup.run.output.format(mode=w.setup.run.mode, cell="mycell", run="run001")
        self.write(run + "/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        w.tabs.setCurrentIndex(0)
        w.tabs.setCurrentIndex(TAB)                                       # still empty: looked for again
        self.finish()
        self.assertEqual((v.folder.text(), v.files.rowCount()), (self.path(run), 1))
        v.folder.setText("else")
        w.tabs.setCurrentIndex(0)
        w.tabs.setCurrentIndex(TAB)
        self.assertEqual(v.folder.text(), "else")
        w.results.last_btn.click()
        self.finish()
        self.assertEqual((v.folder.text(), v.files.rowCount()), (self.path(run), 1))
        self.write(run.replace("run001", "run002") + "/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        w.results.last_btn.click()
        self.finish()
        self.assertEqual((v.folder.text(), v.top), (self.path(run.replace("run001", "run002")),) * 2)

    def test_a_folder_seen_from_the_work_area(self):
        self.write("out/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        w = self.ready()
        w.tabs.setCurrentIndex(TAB)
        w.results.view.open_folder("out")
        self.finish()
        self.assertEqual((w.results.view.top, w.results.view.files.rowCount()), (self.path("out"), 1))

    def test_window_on_this_tab(self):
        """No run panel, no problems, Ctrl+R starts nothing; the other tabs get their panel back."""
        w = self.ready(cell="")
        self.assertTrue(w.problems)
        w.tabs.setCurrentIndex(TAB)
        self.assertEqual((w.current(), w.panel.isVisible(), w.badge.text()), ("results", False, "No problems"))
        w.run()
        self.assertFalse(w.running)
        w.show_problems()
        w.tabs.setCurrentIndex(0)
        self.assertTrue(w.panel.isVisible() and w.problems)

    def test_check_goes_to_the_log(self):
        self.write("out/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        w = self.ready()
        w.tabs.setCurrentIndex(TAB)
        w.results.view.open_folder("out")
        self.finish()
        w.results.view.check_btn.click()
        self.finish()
        self.assertIn("RESULTS PASS: 1 of 1 files good, 1 rows, 0 with I/Imax >= 1, 0 not recognised",
                      w.panel.log.lines())

    def test_the_other_tabs_during_a_load(self):
        """The window stays usable, and the keys of the viewer are not those of the other tabs."""
        self.write("out/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        w = self.ready()
        w.tabs.setCurrentIndex(TAB)
        v = w.results.view
        v.open_folder("out")
        self.finish()
        from emirtool import mapdata
        real, gate = mapdata.read, threading.Event()

        def read(path, kind, progress, cancel):
            gate.set()
            wait_for(cancel.is_set)
            return real(path, kind, progress, cancel)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        v.load()
        spin(gate.is_set)
        w.tabs.setCurrentIndex(0)
        self.type("cell", "other")
        self.file = self.path("out")
        for key in (QtCore.Qt.Key.Key_Escape, QtCore.Qt.Key.Key_F5):
            QtTest.QTest.keyClick(self.field("cell"), key)
        QtTest.QTest.keyClick(self.field("cell"), QtCore.Qt.Key.Key_O, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((v.task.is_set(), v.search, v.folder.text()), (False, None, "out"))
        w.tabs.setCurrentIndex(TAB)
        v.load_btn.click()
        self.finish()
        self.assertIsNone(v.data)

    def test_no_key_is_used_twice(self):
        """Two shortcuts of one key that are both active would block each other."""
        from emirtool.gui.qt import QtWidgets
        w = self.ready()
        own = [s.key().toString() for s in w.results.view.findChildren(QtWidgets.QShortcut)
               if s.parent() is w.results.view]
        self.assertEqual(sorted(own), sorted(["F", "+", "=", "-", "F5", "Ctrl+O", "Esc"]))
        rest = [s.key().toString() for s in w.findChildren(QtWidgets.QShortcut) if s.parent() is w]
        self.assertIn("Ctrl+R", rest)
        self.assertEqual(set(own) & set(rest), set())


class WithoutNumpy(Tab):
    def test_the_other_tabs_work(self):
        old = A.np, A._NO_NUMPY
        A.np, A._NO_NUMPY = None, "ImportError: blocked"
        try:
            w = self.ready()
            w.tabs.setCurrentIndex(TAB)
            self.assertTrue(w.results.view.missing.isVisible())
            self.assertFalse(w.results.last_btn.isEnabled())
            w.tabs.setCurrentIndex(0)
            self.run_to_end()
            self.assertEqual([r[1] for r in self.rows()], ["ok"] * 3)
        finally:
            A.np, A._NO_NUMPY = old

    @unittest.skipIf(A.np is None, "no numpy")
    def test_without_ctypes(self):
        """The tab in a process of its own without the module ctypes, as on the server."""
        from test_results import BLOCK
        self.write("out/xa-NETA_irms.ascii", F.power_grid().encode())
        code = BLOCK % (["ctypes", "_ctypes"], ["ctypes", "_ctypes"], ROOT) + """
import time
from emirtool.gui.app import open_setup
from emirtool.gui.qt import QtWidgets
from emirtool.gui.mainwindow import MainWindow
app = QtWidgets.QApplication(["x"])
w = MainWindow(open_setup("new.json"))
w.show()
w.tabs.setCurrentIndex(3)
v, end = w.results.view, time.time() + 20
v.open_folder("out")
while v.search is not None and time.time() < end:
    app.processEvents()
v.load()
while (v.data is None or v.map.busy()) and time.time() < end:
    app.processEvents()
v.rows.setCurrentCell(0, 0)
print(v.data.table.rows, v.rows.rowCount(), v.rows.columnCount(), v.map.picture is not None, v.map.mark is not None)
w.close()
print(sorted(m for m in sys.modules if m.split(".")[0] in ("ctypes", "_ctypes")))
"""
        p = subprocess.run([sys.executable, "-c", code], cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        rows = F.power_grid().count("\nR")
        self.assertEqual((p.returncode, p.stdout.splitlines()), (0, ["%d 100 13 True True" % rows, "[]"]), p.stderr)


if __name__ == "__main__":
    unittest.main()
