"""The viewer of the result tables in both of its hosts, the tab Results and the window of emirview.py: offscreen Qt and
synthetic result files (mapfiles.py). The base class and its rules are those of test_gui.py: a Qt message, an exception
in a slot or a text on stderr fails the test. What only one host has is in test_results_tab.py and test_viewer.py."""
import os
import random
import subprocess
import sys
import threading
import unittest
import weakref

import mapfiles as F
import test_gui
from common import ROOT, wait_for
from test_gui import GuiBase, spin

from emirtool import asciimap as A
from emirtool import mapview as M

try:
    from PyQt5 import QtCore, QtGui, QtTest, QtWidgets
except Exception:                                     # setUpModule skips the tests
    pass

LINES = [("M1", 10, 10, 90, 10, 4, 3), ("M1", 10, 30, 90, 30, 4, 10), ("M10", 20, 0, 20, 60, 6, 6),
         ("M2", 60, 0, 60, 60, 6, 9), ("V1", 60, 30, 60, 30, 2, 8)]
TAB = 3


def setUpModule():
    test_gui.setUpModule()


def threads():
    return [t.name for t in threading.enumerate() if t.name.startswith("emirtool-")]


class Viewer(GuiBase):
    """The viewer in the tab Results; InWindow has the other host."""
    view = None

    def tearDown(self):
        super(Viewer, self).tearDown()
        self.assertEqual(threads(), [])
        self.win = self.view = None               # a window that stays is styled again with every theme.apply()
        test_gui.APP.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    def host(self, folder):
        """Open the host on a folder, None for none; returns the viewer."""
        w = self.win or self.ready()
        w.tabs.setCurrentIndex(TAB)
        if folder:
            w.results.view.folder.setText(folder)
            w.results.view.scan_btn.click()
        return w.results.view

    def results(self, **files):
        """The viewer on a folder of files {name without prefix and suffix: text}."""
        for name, text in files.items():
            self.write("out/xa-%s.ascii" % name, text.encode())
        self.view = self.host(self.path("out"))
        self.finish()
        return self.view

    def names(self):
        t = self.view.files
        return [[t.item(r, c).text() for c in range(3)] for r in range(t.rowCount())]

    def choose(self, net, analysis):
        """Select a table by the first two columns, the analysis without its kind."""
        row = next(k for k, r in enumerate(self.names()) if (r[0], r[1].split(" (")[0]) == (net, analysis))
        self.view.files.setCurrentCell(row, 0)

    def finish(self):
        v = self.view
        spin(lambda: v.task is None and v.search is None and not v.map.busy())

    def loaded(self, text, name="NETA_irms"):
        v = self.results(**{name: text})
        v.load_btn.click()
        self.finish()
        return v

    def picture(self):
        """The picture on screen, as RGB bytes; it belongs to the view."""
        view, image = self.view.map.picture
        self.assertEqual((view, (image.width(), image.height())), (self.view.map.view, view.size))
        line = 3 * image.width()
        raw = image.convertToFormat(QtGui.QImage.Format.Format_RGB888)
        bits = raw.constBits().asstring(raw.sizeInBytes())
        return b"".join(bits[k * raw.bytesPerLine():k * raw.bytesPerLine() + line] for k in range(image.height()))

    def expected(self, layers=None, highlight=None):
        """The same from mapgeom.render, coloured pixel by pixel."""
        from emirtool import mapgeom as G
        from emirtool.gui import theme
        view, c = self.view.map.view, theme.colors()
        image, dimmed = G.render(self.view.data.shapes, view.box, view.size, layers, highlight)
        colors = [bytes(M.rgb(color)) for _, color in M.LEVEL_COLORS]
        ground, grey = bytes(M.rgb(c["editor"])), bytes(M.rgb(M.DIMMED[c["dark"]]))
        return b"".join(colors[k - 1] if k else grey if d else ground
                        for k, d in zip(image.ravel().tolist(), dimmed.ravel().tolist()))

    def layer(self, name):
        """(row in the list, layer id)."""
        t = self.view.layers
        row = next(k for k in range(t.rowCount()) if t.item(k, 1).text() == name)
        return row, t.ids[row]

    def click_layer(self, name, column=1, key=None):
        t = self.view.layers
        at = t.visualItemRect(t.item(self.layer(name)[0], column))
        where = QtCore.QPoint(at.left() + 9, at.center().y()) if column == 0 else at.center()
        QtTest.QTest.mouseClick(t.viewport(), QtCore.Qt.MouseButton.LeftButton,
                                key or QtCore.Qt.KeyboardModifier.NoModifier, where)
        self.finish()

    def click_map(self, x, y):
        """A click at a point in um."""
        at = self.view.map.view.pixel(x * 1e4, y * 1e4)
        QtTest.QTest.mouseClick(self.view.map, QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                QtCore.QPoint(int(at[0]), int(at[1])))

    def fields(self, k=None):
        """{title: text} of a row of the list below the map, by default the selected one; {} for none."""
        t = self.view.rows
        k = t.currentRow() if k is None else k
        return dict((t.horizontalHeaderItem(c).text(), t.item(k, c).text()) for c in range(t.columnCount())) \
            if k >= 0 else {}

    def listed(self):
        """(title of the list below the map, number of rows, selected row, button Worst rows visible)."""
        v = self.view
        return v.rows_title.full_text(), v.rows.rowCount(), v.rows.currentRow(), v.worst_btn.isVisible()

    def notices(self):
        """The text behind Details… of the line above the map, '' when the line is not there."""
        v = self.view
        if not v.notice_row.isVisible():
            return ""
        v.notice_btn.click()
        return self.shown[-1][1]

    def key(self, w, key, modifier=None):
        w.setFocus()
        QtTest.QTest.keyClick(w, key, modifier or QtCore.Qt.KeyboardModifier.NoModifier)

    def hold(self, choose=lambda path, kind: True):
        """Replace the reader: the files chosen are held until the task is cancelled. Returns (event that a file is
        held, function that gives the reader back)."""
        from emirtool import mapdata
        real, gate = mapdata.read, threading.Event()

        def read(path, kind, progress, cancel, **args):
            if choose(path, kind):
                gate.set()
                wait_for(cancel.is_set)
            return real(path, kind, progress, cancel, **args)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        return gate, lambda: setattr(mapdata, "read", real)


class InWindow(object):
    """Mixed into a class of tests: the viewer in the window of its own."""

    def host(self, folder):
        from emirtool.gui.viewerwindow import ViewerWindow
        if self.win is not None:
            self.win.close()
        w = self.win = ViewerWindow(folder or self.d)
        w.running = False                                                 # for the base class
        w.choose_file = lambda title, start, directory=False: self.file
        w.show_text = lambda title, text, note="": (self.shown.append((title, text)), self.notes.append(note))
        w.show()
        test_gui.APP.processEvents()
        return w.view


def both(cls):
    """The tests of a class for the tab, and once more for the window."""
    name = cls.__name__ + "InWindow"
    globals()[name] = type(name, (InWindow, cls), {"__module__": __name__})
    return cls


@both
@unittest.skipIf(A.np is None, "no numpy")
class Folder(Viewer):
    def test_files_of_a_folder(self):
        text = F.em([F.EM_ROW])
        v = self.results(NETB_irms=text, NETA_vmax="x" * 2500, NETA_imax=text, NETA_foo="", NETA_bar="")
        want = [["NETA", "vmax (IR drop)", "2.5 kB"], ["NETA", "imax (EM)", "%d B" % len(text)],
                ["NETB", "irms (EM)", "%d B" % len(text)]]
        self.assertEqual(self.names(), want)
        self.assertEqual((v.files.currentRow(), v.load_btn.text(), v.load_btn.isEnabled(), v.bar.isVisible()),
                         (0, "Load", True, False))
        self.assertIsNone(v.data)                                         # nothing is read yet
        self.assertEqual((v.map.text, v.subfolder_row.isVisible(), v.scan_note.isVisible(), v.notice_row.isVisible()),
                         ("Select a table and press Load.", False, False, False))
        self.assertEqual(self.status(), "3 result tables in %s" % self.path("out"))
        self.assertTrue(v.unknown_row.isVisible())
        self.assertEqual(v.unknown.text(), "2 files not recognised")
        v.unknown_btn.click()
        title, text = self.shown[-1]
        self.assertEqual((title, [x.split(": ")[0] for x in text.splitlines()]),
                         ("Files not recognised", ["xa-NETA_bar.ascii", "xa-NETA_foo.ascii"]))
        self.assertIn("'foo' is not an analysis", text)
        for name in ("foo", "bar"):
            os.unlink(self.path("out", "xa-NETA_%s.ascii" % name))
        v.files.setCurrentCell(2, 0)
        self.key(v.files, QtCore.Qt.Key.Key_F5)
        self.finish()
        self.assertEqual((self.names(), v.unknown_row.isVisible(), v.files.currentRow()), (want, False, 2))
        self.file = self.d
        self.key(v.files, QtCore.Qt.Key.Key_O, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.finish()
        self.assertEqual((v.folder.text(), self.names(), v.files.currentRow()), (self.d, want, 2))
        v.folder.setText(self.path("out"))
        self.key(v.folder, QtCore.Qt.Key.Key_Return)
        self.finish()
        self.assertEqual((v.top, self.names()), (self.path("out"), want))
        self.file = ""                                                    # Browse… was cancelled
        v.browse_btn.click()
        self.assertEqual((v.folder.text(), v.search), (self.path("out"), None))

    def test_folder_that_cannot_be_read(self):
        v = self.results(NETA_irms=F.em([F.EM_ROW]))
        v.folder.setText(self.path("none"))
        v.scan_btn.click()
        self.finish()
        self.assertEqual((self.names(), v.load_btn.isEnabled()), ([], False))
        self.assertIn("none cannot be read: No such file", v.map.text)
        self.assertEqual((self.status(), v.folder.property("error")), (v.map.text, True))
        self.assertIn(v.map.text, v.folder.toolTip())
        v.folder.setText("  ")
        v.scan_btn.click()
        self.assertEqual((v.search, v.check_btn.isEnabled()), (None, False))
        self.assertIn("enter a folder", v.map.text)
        v.folder.setText(self.path("out"))
        v.scan_btn.click()
        self.finish()
        self.assertEqual((len(self.names()), bool(v.folder.property("error"))), (1, False))

    def test_no_table(self):
        """One sentence with the folder and the depth; with a map on screen it stands above the list."""
        v = self.results(NETA_irms=F.em([F.EM_ROW]))
        os.makedirs(self.path("empty", "a"))
        v.folder.setText(self.path("empty"))
        v.scan_btn.click()
        self.finish()
        text = "No result table (.ascii) in %s, searched 4 levels deep." % self.path("empty")
        self.assertEqual((v.map.text, self.status(), v.scan_note.isVisible()), (text, text, False))
        v.open_folder(self.path("out"))
        self.finish()
        self.assertEqual(v.map.text, "Select a table and press Load.")
        v.load()
        self.finish()
        for depth, how in ((1, "searched 1 level deep"), (0, "searched without its subfolders")):
            v.depth = depth
            v.open_folder(self.path("empty"))
            self.finish()
            self.assertEqual((v.scan_note.isVisible(), v.scan_note.full_text()),
                             (True, "No result table (.ascii) in %s, %s." % (self.path("empty"), how)))
            self.assertIsNotNone(v.map.view)                              # the map stays
        self.win.grab()

    def test_subfolders(self):
        """A list only with more than one folder; the one with the newest table is on screen."""
        text = F.em([F.EM_ROW]).encode()
        for k, name in enumerate(("run2/xa-NETA_irms", "run10/xa-NETB_irms", "run3/deep/xa-NETC_imax", "run4/xa_foo")):
            path = self.write("out/%s.ascii" % name, text)
            os.utime(path, (100 + (k == 1), 100 + (k == 1)))
        v = self.results()
        c = v.subfolder
        self.assertTrue(v.subfolder_row.isVisible())
        self.assertEqual(([c.itemText(k) for k in range(c.count())], c.currentText()),
                         (["run2", "run3/deep", "run4", "run10"], "run10"))
        self.assertEqual((self.names()[0][0], c.toolTip()), ("NETB", self.path("out", "run10")))
        self.assertEqual(self.status(), "3 result tables in %s, 4 folders" % self.path("out"))
        c.setCurrentIndex(1)
        self.assertEqual(self.names()[0][0], "NETC")
        c.setCurrentIndex(2)
        self.assertEqual((self.names(), v.load_btn.isEnabled(), v.unknown.text()), ([], False, "1 file not recognised"))
        c.setCurrentIndex(0)
        v.check_btn.click()                                               # of the folder on screen
        self.finish()
        self.assertEqual(self.shown[-1][1].splitlines()[0], "result folder: " + self.path("out", "run2"))
        os.utime(self.write("out/xa-NETD_irms.ascii", text), (300, 300))
        v.scan_btn.click()
        self.finish()
        self.assertEqual((c.count(), c.currentText(), self.names()[0][0]), (5, ".", "NETD"))
        v.open_folder(self.path("out", "run2"))
        self.finish()
        self.assertEqual((v.subfolder_row.isVisible(), self.names()[0][0]), (False, "NETA"))

    def test_a_long_subfolder(self):
        """The name of the run at the end of the path is seen, whatever the width."""
        text = F.em([F.EM_ROW]).encode()
        for k in (1, 2):
            self.write("out/some_long_cell_name/emir/some_long_cell_name/run00%d/xa-NETA_irms.ascii" % k, text)
        v = self.results()
        self.win.resize(900, 600)
        test_gui.APP.processEvents()
        seen = []
        for k in (0, 1):
            v.subfolder.setCurrentIndex(k)
            self.assertRegex(v.subfolder.shown_text()[0], r"^some.*….*run00%d$" % (k + 1))
            v.subfolder.clearFocus()
            seen.append(v.subfolder.grab().toImage())
            image = seen[-1]
            right = [image.pixel(x, y) for x in range(image.width() - 18, image.width() - 5)
                     for y in range(6, image.height() - 6)]
            self.assertGreater(len(set(right)), 1)                        # the arrow of a list
        self.assertNotEqual(*seen)

    def test_what_the_search_left_out(self):
        """Said in one line above the list."""
        from emirtool import results as R
        v = self.results(NETA_irms=F.em([F.EM_ROW]))
        real = R.scan
        self.addCleanup(setattr, R, "scan", real)
        for visited, unreadable, cut, text in (
                (5000, 0, True, "Stopped after 5,000 folders: there may be more."),
                (7, 1, False, "1 folder could not be read."),
                (4990, 10, True, "Stopped after 5,000 folders: there may be more. 10 folders could not be read.")):
            R.scan = lambda *a, **k: real(*a, **k)._replace(visited=visited, unreadable=unreadable, cut=cut)
            v.scan_btn.click()
            self.finish()
            self.assertEqual((v.scan_note.isVisible(), v.scan_note.full_text()), (True, text))
        R.scan = real
        v.scan_btn.click()
        self.finish()
        self.assertFalse(v.scan_note.isVisible())

    def test_a_slow_search(self):
        """The window goes on; Esc stops it, another folder takes its place, and none is left at the end."""
        from emirtool import results as R
        v = self.results(NETA_irms=F.em([F.EM_ROW]))
        real, slow = R.scan, self.path("slow")
        os.mkdir(slow)
        self.addCleanup(setattr, R, "scan", real)

        def scan(top, *args, **kw):
            if top == slow:
                wait_for(kw["cancel"].is_set)
            return real(top, *args, **kw)
        R.scan = scan
        v.open_folder(slow)
        self.assertEqual((self.names(), v.load_btn.isEnabled(), v.check_btn.isEnabled()), ([], False, False))
        self.assertEqual(v.map.text, "Looking for result tables in %s. Esc stops the search." % slow)
        self.key(v.folder, QtCore.Qt.Key.Key_Escape)
        self.finish()
        self.assertEqual((v.map.text, v.esc.isEnabled()), ("The search was stopped. Rescan repeats it.", False))
        v.open_folder(slow)
        v.open_folder(self.path("out"))
        self.finish()
        self.assertEqual((len(self.names()), v.map.text), (1, "Select a table and press Load."))
        v.open_folder(slow)
        self.assertTrue(self.win.close())
        self.assertEqual(threads(), [])

    def test_two_runs_in_a_folder(self):
        """The prefix is shown when there are several, and no table is offered to one of another run."""
        v = self.results(NETA_vmax="", NETA_imax="")
        self.assertEqual([r[0] for r in self.names()], ["NETA"] * 2)
        for name in ("ya-NETA_vmax", "ya_irms", "my-run-NETB_vmax"):
            self.write("out/%s.ascii" % name, b"")
        v.scan_btn.click()
        self.finish()
        self.assertEqual([r[:2] for r in self.names()], [
            ["my-run-NETB", "vmax (IR drop)"], ["xa-NETA", "vmax (IR drop)"], ["xa-NETA", "imax (EM)"],
            ["ya (all nets)", "irms (EM)"], ["ya-NETA", "vmax (IR drop)"]])
        self.choose("ya-NETA", "vmax")
        self.assertFalse(v.partner_row.isVisible())
        self.choose("xa-NETA", "vmax")
        self.assertTrue(v.partner_row.isVisible())

    def test_check_result_files(self):
        """The text of the command line."""
        v = self.results(NETA_irms=F.em([F.EM_ROW]), NETA_vmax=F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW)
        v.check_btn.click()
        self.assertEqual((v.load_btn.text(), v.check_btn.isEnabled(), v.bar.isVisible()), ("Cancel", False, True))
        self.finish()
        title, text = self.shown[-1]
        want = subprocess.run([sys.executable, os.path.join(ROOT, "emir.py"), "--results", self.path("out")],
                              stdout=subprocess.PIPE, universal_newlines=True).stdout

        def strip(t):                                                     # without the times
            return [x.split(", read in")[0] for x in t.splitlines()]
        self.assertEqual((title, strip(text)), ("Check of the result files", strip(want)))
        last = "RESULTS PASS: 2 of 2 files good, 2 rows, 0 with I/Imax >= 1, 0 not recognised"
        self.assertEqual((text.splitlines()[-1], self.status()), (last, last))
        self.write("out/xa-NETB_irms.ascii", b"nothing\n")
        v.check_btn.click()
        self.finish()
        self.assertTrue(self.status().startswith("RESULTS FAIL: 2 of 3 files good"))
        self.assertTrue(self.win.statusBar().property("error"))


@both
@unittest.skipIf(A.np is None, "no numpy")
class Loading(Viewer):
    def test_after_loading(self):
        """One line with the numbers, one with the first notice; the whole text on request."""
        from emirtool import mapdata
        v = self.results(NETA_irms=F.ends(LINES), NETA_imax=F.em([F.EM_ROW]))
        self.choose("NETA", "irms")
        v.load_btn.click()
        self.assertEqual((v.load_btn.text(), v.load_btn.isEnabled(), v.check_btn.isEnabled(), v.bar.isVisible()),
                         ("Cancel", True, False, True))
        self.assertEqual(v.map.text, "Loading xa-NETA_irms.ascii…")
        self.finish()
        self.assertEqual((v.load_btn.text(), v.check_btn.isEnabled(), v.bar.isVisible()), ("Load", True, False))
        self.assertEqual((v.title.full_text(), v.summary.full_text()), (
            "xa-NETA_irms.ascii", "5 rows, 1 net, largest I/Imax 1.111, 2 rows with I/Imax >= 1"))
        self.assertEqual(self.status(), "Loaded xa-NETA_irms.ascii: 5 rows")
        notes = v.data.table.notes                                        # titles that are not confirmed
        self.assertEqual((v.data.notices, v.notice.full_text(), v.notice_count.text()),
                         ([], "Note: " + notes[0], "%d notices" % len(notes)))
        self.assertGreater(len(notes), 1)
        self.assertEqual((self.notices(), self.shown[-1][0]),
                         (mapdata.summary_text(v.data), "Notices on xa-NETA_irms.ascii"))
        self.assertTrue(self.notices().startswith(
            "NETA, irms: 5 rows, 1 net, largest I/Imax 1.111, 2 rows with I/Imax >= 1, loaded in "))
        self.choose("NETA", "imax")
        v.files.itemDoubleClicked.emit(v.files.currentItem())
        self.finish()
        self.assertEqual((v.data.table.rows, v.summary.full_text()),
                         (1, "1 row, 1 net, largest I/Imax 0.64, 0 rows with I/Imax >= 1"))
        self.assertEqual((v.notice.full_text(), v.notice_count.text()), (mapdata.POINTS, "1 notice"))
        self.assertEqual(self.notices(), mapdata.summary_text(v.data))
        self.assertFalse(v.notice.property("error"))

    def test_a_table_without_notices(self):
        """No line at all: nothing to say, no room taken."""
        text = F.power_grid().replace("X2 ", "x2 ").replace("Y2 ", "y2 ")
        v = self.loaded(text)
        v.data.table.notes[:] = []
        v._loaded(v.data)
        self.finish()
        self.assertEqual((v.data.notices, v.notice_row.isVisible()), ([], False))

    def test_ways_to_load(self):
        v = self.results(NETA_irms=F.ends(LINES), NETB_irms=F.ends(LINES[:2]))
        for how in ("Return", "Enter", "double"):
            for net, rows in (("NETA", 5), ("NETB", 2)):
                self.choose(net, "irms")
                if how == "double":
                    at = v.files.visualItemRect(v.files.currentItem()).center()
                    for act in (QtTest.QTest.mouseClick, QtTest.QTest.mouseDClick):
                        act(v.files.viewport(), QtCore.Qt.MouseButton.LeftButton,
                            QtCore.Qt.KeyboardModifier.NoModifier, at)
                else:
                    self.key(v.files, getattr(QtCore.Qt.Key, "Key_" + how))
                self.assertIsNotNone(v.task, how)
                self.finish()
                self.assertEqual(v.data.table.rows, rows)
        gate, _ = self.hold()
        QtTest.QTest.mouseClick(v.load_btn, QtCore.Qt.MouseButton.LeftButton)
        QtTest.QTest.mouseDClick(v.load_btn, QtCore.Qt.MouseButton.LeftButton)       # the second press of two
        spin(gate.is_set)
        self.assertFalse(v.task.is_set())
        self.key(v.files, QtCore.Qt.Key.Key_Return)                       # nor does Return
        self.assertFalse(v.task.is_set())
        v.load_btn.click()
        self.finish()

    def test_ir_drop(self):
        v = self.loaded(F.IRD_HEADER + F.NET % "NETA" + (F.IRD_ROW + "\n") * 2, "NETA_vmax")
        self.assertEqual(v.notice.full_text(), "IR-drop table: the ends of the resistors are drawn as points.")
        self.assertEqual(v.summary.full_text(), "2 rows, 1 net, largest IR drop 4.9 mV")
        self.assertEqual(self.picture(), self.expected())
        v.rows.setCurrentCell(1, 0)
        f = self.fields()
        self.assertEqual([f[t] for t in ("Time(ns)", "IRDrop(mV)", "Vmax(V)", "IRDrop(%)", "X (um)")],
                         ["80.500ns", "4.90000", "0.750000", "0.65", "12.300"])

    def test_progress(self):
        """The bar follows the bytes that were read."""
        v = self.results(NETA_irms=F.em([F.EM_ROW]))
        gate, seen = threading.Event(), threading.Event()

        def work(task):
            task.progress(3 << 40, 4 << 40)
            seen.set()
            gate.wait(10)
            return []
        done = []
        v._start(work, done.append)
        spin(lambda: v.bar.value() == 750)
        gate.set()
        self.finish()
        self.assertEqual((done, v.bar.isVisible()), ([[]], False))

    def test_cancel(self):
        """Without a map before it there is none after it; the reader is held after its first part."""
        v = self.results(NETA_irms=F.em([F.EM_ROW] * 3))
        real, gate = A.read, threading.Event()

        def read(path, kind, progress, cancel):
            def held(done, total):
                progress(done, total)
                gate.set()
                wait_for(cancel.is_set)
            return real(path, kind, held, cancel, 64)
        from emirtool import mapdata
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        v.load_btn.click()
        spin(gate.is_set)
        self.assertEqual(v.load_btn.text(), "Cancel")
        v.load_btn.click()
        self.finish()
        self.assertEqual((self.status(), v.data, v.map.view, v.map.text), (
            "Cancelled. No table is loaded.", None, None, "Select a table and press Load."))
        mapdata.read = real
        v.load_btn.click()
        self.finish()
        self.assertEqual(v.data.table.rows, 3)

    def test_cancel_leaves_the_loaded_map(self):
        """With the button and with Esc, wherever the focus is; a large table is freed before the next one is read."""
        from emirtool.gui import results_view
        v = self.results(NETA_irms=F.ends(LINES), NETB_irms=F.ends(LINES[:2]))
        v.load()
        self.finish()
        data, picture, texts = v.data, self.picture(), (v.title.full_text(), v.notice.full_text())
        self.click_layer("M1")
        self.choose("NETB", "irms")
        for cancel in (v.load_btn.click, lambda: self.key(v.layers, QtCore.Qt.Key.Key_Escape),
                       lambda: self.key(v.map, QtCore.Qt.Key.Key_Escape)):
            gate, back = self.hold()
            v.load()
            spin(gate.is_set)
            self.assertIs(v.data, data)
            cancel()
            self.finish()
            back()
            self.assertEqual(self.status(), "Cancelled. The loaded map stays.")
            self.assertIs(v.data, data)
            self.assertEqual((v.title.full_text(), v.notice.full_text()), texts)
            self.assertEqual(v.layers.selected(), [self.layer("M1")[1]])  # Esc did not reach the list
        self.key(v.layers, QtCore.Qt.Key.Key_Escape)                      # now it does
        self.finish()
        self.assertEqual((v.layers.selected(), self.picture()), ([], picture))
        data = None
        old, results_view.KEEP_ROWS = results_view.KEEP_ROWS, 4
        self.addCleanup(setattr, results_view, "KEEP_ROWS", old)
        gate, back = self.hold()
        v.load()
        self.assertEqual((v.data, v.map.text), (None, "Loading xa-NETB_irms.ascii…"))
        spin(gate.is_set)
        v.load_btn.click()
        self.finish()
        self.assertEqual((self.status(), v.data, v.map.text), (
            "Cancelled. No table is loaded.", None, "Select a table and press Load."))

    def test_file_with_a_fault(self):
        """The line above the map says it; no map of another table stays below it."""
        v = self.results(NETA_irms=F.em([F.EM_ROW, F.EM_ROW + " 1"]), NETB_irms=F.em([F.EM_ROW]))
        for before in (False, True):
            self.choose("NETA", "irms")
            v.load_btn.click()
            self.finish()
            self.assertIn("xa-NETA_irms.ascii, line 7: 16 fields, expected 15", v.notice.full_text())
            self.assertTrue(v.notice_row.isVisible() and v.notice.property("error"))
            self.assertFalse(v.notice_count.isVisible())
            self.assertEqual((self.notices(), self.shown[-1][0]), (v.notice.full_text(), "Table not loaded"))
            self.assertEqual(self.status(), "results not read: " + v.notice.full_text())
            self.assertEqual((v.data, v.map.view, v.title.full_text(), v.rows.rowCount()), (None, None, "", 0))
            self.choose("NETB", "irms")
            v.load_btn.click()
            self.finish()
            self.assertEqual((v.data.table.rows, bool(v.notice.property("error"))), (1, False))

    def test_a_table_without_rows(self):
        v = self.loaded(F.EM_HEADER)
        self.assertIn("the file holds no rows", self.notices())
        self.assertEqual((v.summary.full_text(), self.listed()), (
            "0 rows, 0 nets, 0 rows with I/Imax >= 1", ("0 worst rows of 0", 0, -1, False)))
        self.assertEqual((v.map.text, v.layers.rowCount(), v.rows.rowCount()), ("The file holds no rows.", 0, 0))
        v.map.fit()
        v.map.zoom(2)
        self.win.grab()

    def test_one_table_at_a_time(self):
        v = self.results(NETA_irms=F.ends(LINES), NETB_irms=F.ends(LINES[:2]))
        from emirtool.gui import results_view
        old, results_view.KEEP_ROWS = results_view.KEEP_ROWS, 4           # this one is large
        self.addCleanup(setattr, results_view, "KEEP_ROWS", old)
        v.load_btn.click()
        self.finish()
        v.rows.setCurrentCell(0, 0)
        table, shapes = weakref.ref(v.data.table), weakref.ref(v.data.shapes)
        from emirtool import mapdata
        real, alive = mapdata.read, []

        def read(*args):
            alive.append((table(), shapes()))
            return real(*args)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        self.choose("NETB", "irms")
        v.load_btn.click()
        self.finish()
        self.assertEqual(alive, [(None, None)])                           # gone before the next file is read
        self.assertEqual((v.data.table.rows, v.rows.currentRow(), v.map.mark), (2, -1, None))

    def test_close_during_a_load(self):
        v = self.results(NETA_irms=F.em([F.EM_ROW] * 50))
        from emirtool import mapdata
        real, gate = mapdata.read, threading.Event()

        def read(path, kind, progress, cancel):
            gate.set()
            wait_for(cancel.is_set)
            return real(path, kind, progress, cancel)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        v.load_btn.click()
        spin(gate.is_set)
        self.assertEqual(threads(), ["emirtool-task"])
        self.assertTrue(self.win.close())
        self.assertEqual(threads(), [])

    def test_close_during_a_picture(self):
        v = self.loaded(F.ends(LINES))
        gate, real = threading.Event(), v.map.work.compute

        def compute(job):
            gate.set()
            threading.Event().wait(0.2)
            return real(job)
        v.map.work.compute = compute
        v.map.zoom(0.5)
        spin(gate.is_set)
        self.assertTrue(self.win.close())
        self.assertEqual(threads(), [])
        test_gui.APP.processEvents()


@both
@unittest.skipIf(A.np is None, "no numpy")
class Map(Viewer):
    def test_layers(self):
        """The picture is that of mapgeom.render through the palette, for each state of the list."""
        v = self.loaded(F.ends(LINES))
        t = v.layers
        self.assertEqual([(t.item(k, 1).text(), t.item(k, 2).text()) for k in range(t.rowCount())],
                         [("M1", "2"), ("M2", "1"), ("M10", "1"), ("V1", "1")])
        full = self.picture()
        self.assertEqual(full, self.expected())
        self.assertGreater(len(set(full[k:k + 3] for k in range(0, len(full), 3))), 4)
        m1, m2, m10, v1 = (self.layer(n)[1] for n in ("M1", "M2", "M10", "V1"))
        counts = [k for k in range(1, 11) if v.legend.rows[k].text() != "0"]
        self.assertEqual(counts, [3, 6, 8, 9, 10])
        self.click_layer("M1", 0)                                         # hidden, and not highlighted by the click
        self.assertEqual((v.layers.visible(), v.layers.selected()), ([m2, m10, v1], []))
        hidden = self.picture()
        self.assertEqual(hidden, self.expected([m2, m10, v1]))
        self.assertNotEqual(hidden, full)
        self.assertEqual(v.legend.rows[10].text(), "0")
        self.click_layer("M1", 0)
        self.assertEqual(self.picture(), full)
        self.click_layer("M1")
        self.assertEqual(v.layers.selected(), [m1])
        one = self.picture()
        self.assertEqual(one, self.expected(None, [m1]))
        self.assertNotIn(one, (full, hidden))
        self.assertEqual([k for k in range(1, 11) if v.legend.rows[k].text() != "0"], [3, 10])
        self.assertEqual(v.legend_of.full_text(), "rows of M1")
        self.click_layer("V1", 1, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.picture(), self.expected(None, [m1, v1]))
        self.click_layer("M2")
        self.assertEqual(v.layers.selected(), [m2])
        self.click_layer("M2")                                            # again: no highlight
        self.assertEqual((v.layers.selected(), self.picture()), ([], full))
        self.click_layer("M10")
        QtTest.QTest.keyClick(t, QtCore.Qt.Key.Key_Escape)
        self.assertEqual(v.layers.selected(), [])
        v.none_btn.click()
        self.finish()
        self.assertEqual((v.layers.visible(), len(set(self.picture()))), ([], 1))
        self.assertEqual(v.legend.rows[10].text(), "0")
        v.all_btn.click()
        self.finish()
        self.assertEqual(self.picture(), full)

    def test_what_is_painted(self):
        """The widget itself, away from frame, scale bar and mark; then with a stale picture below a moved view."""
        v = self.loaded(F.ends(LINES))
        m = v.map
        full, w = self.expected(), m.width()

        def rows(image):
            """Bytes of the upper two thirds, without 30 pixels at each side."""
            image = image.convertToFormat(QtGui.QImage.Format.Format_RGB888)
            bits = image.constBits().asstring(image.sizeInBytes())
            return [bits[y * image.bytesPerLine():(y + 1) * image.bytesPerLine()][90:3 * w - 90]
                    for y in range(2, m.height() * 2 // 3)]
        want = [full[y * 3 * w:(y + 1) * 3 * w] for y in range(m.height())]
        self.assertEqual(rows(m.grab().toImage()), [x[90:-90] for x in want[2:m.height() * 2 // 3]])
        gate, real = threading.Event(), m.work.compute
        m.work.compute = lambda job: (gate.wait(10), real(job))[1]
        m._show(m.view.moved(17, 0))
        moved = rows(m.grab().toImage())
        self.assertTrue(m.busy())
        self.assertEqual(moved, [x[90 - 51:-90 - 51] for x in want[2:m.height() * 2 // 3]])
        gate.set()
        self.finish()
        self.assertEqual(self.picture(), self.expected())

    def test_stale_picture(self):
        """Two requests in a row; the older result, arriving last, is not shown."""
        v = self.loaded(F.ends(LINES))
        m, gate = v.map, threading.Event()
        real = m.work.compute
        m.work.compute = lambda job: (gate.wait(10), real(job))[1]
        first = m.view.moved(10, 0)
        m.view = first
        m.repaint_map()
        older = m.work.newest
        m.view = first.moved(10, 0)
        m.repaint_map()
        self.assertEqual(m.work.newest, older + 1)
        shown = m.picture
        m.work.deliver(older, (first, real(tab_job(m, first))[1]))
        m._look()
        self.assertIs(m.picture, shown)
        gate.set()
        self.finish()
        self.assertEqual(m.picture[0], first.moved(10, 0))
        newest = m.picture
        m.work.deliver(older, (first, b""))
        m._look()
        self.assertIs(m.picture, newest)

    def test_moves_while_a_picture_is_computed(self):
        """A long drag: the picture that is computed is shown, then one of the last view."""
        v = self.loaded(F.ends(LINES))
        m, gate, jobs = v.map, threading.Event(), []
        real = m.work.compute
        m.work.compute = lambda job: (jobs.append(job.view), gate.wait(10), real(job))[2]
        views = []
        for _ in range(5):
            m._show(m.view.moved(3, 1))
            views.append(m.view)
        gate.set()
        self.finish()
        self.assertEqual((jobs, m.picture[0]), ([views[0], views[-1]], views[-1]))

    def test_zoom_pan_fit(self):
        v = self.loaded(F.ends(LINES))
        m = v.map
        fitted = m.view
        self.assertEqual(fitted, M.fit(v.data.box, m.width(), m.height()))
        at = QtCore.QPointF(m.width() * 0.3, m.height() * 0.7)
        before = m.view.point(at.x(), at.y())
        for delta, factor in ((120, 0.8), (120, 0.8), (-120, 1.25), (240, 0.64)):
            scale = m.view.scale
            wheel = QtGui.QWheelEvent(at, m.mapToGlobal(at.toPoint()), QtCore.QPoint(), QtCore.QPoint(0, delta),
                                      QtCore.Qt.MouseButton.NoButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                      QtCore.Qt.ScrollPhase.NoScrollPhase, False)
            QtWidgets.QApplication.sendEvent(m, wheel)
            self.assertAlmostEqual(m.view.scale / scale, factor, 6)
            x, y = m.view.pixel(*before)
            self.assertLess(max(abs(x - at.x()), abs(y - at.y())), 1)
        self.finish()
        self.assertEqual(self.picture(), self.expected())
        view = m.view
        button, none = QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier
        QtTest.QTest.mousePress(m, button, none, QtCore.QPoint(100, 100))
        for x, y in ((102, 100), (150, 90), (160, 80)):
            ev = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, QtCore.QPointF(x, y), button, button, none)
            QtWidgets.QApplication.sendEvent(m, ev)
        QtTest.QTest.mouseRelease(m, button, none, QtCore.QPoint(160, 80))
        self.assertEqual((m.view.scale, v.at_point), (view.scale, False))        # a drag selects nothing
        x, y = m.view.pixel(*view.point(102, 100))
        self.assertLess(max(abs(x - 160), abs(y - 80)), 3.5)
        self.assertRegex(v.cursor.full_text(), r"^x -?\d+\.\d{3}  y -?\d+\.\d{3} um$")
        for key, better in ((QtCore.Qt.Key.Key_Plus, True), (QtCore.Qt.Key.Key_Minus, False)):
            scale = m.view.scale
            m.setFocus()
            QtTest.QTest.keyClick(m, key)
            self.assertEqual(m.view.scale < scale, better)
        QtTest.QTest.keyClick(m, QtCore.Qt.Key.Key_F)
        self.assertEqual(m.view, fitted)
        for _ in range(60):
            v.in_btn.click()
        self.assertEqual(m.view.scale, 1.0)
        for _ in range(60):
            v.out_btn.click()
        self.assertEqual(m.view.scale, m.most())
        v.fit_btn.click()
        self.assertEqual(m.view, fitted)
        self.win.resize(1300, 900)                                        # still shows everything
        spin(lambda: m.width() != fitted.width)
        self.assertEqual(m.view, M.fit(v.data.box, m.width(), m.height()))
        self.finish()

    def test_click(self):
        v = self.loaded(F.ends(LINES))
        worst = self.listed()
        self.assertEqual(worst, ("5 worst rows of 5", 5, -1, False))
        self.click_map(80, 30)
        self.assertEqual((v.at, self.listed()), ([1], ("1 row at this point", 1, 0, True)))
        f = self.fields()
        self.assertEqual([f[t] for t in ("Net", "Resistor", "Layer", "Violation Level", "X2 (um)", "Width (um)")],
                         ["NETA", "R1_1", "M1", "10", "90", "4"])
        self.assertEqual(len(f), len(v.data.table.fields) + 1)
        self.assertEqual(v.map.mark, (100000, 280000, 900000, 320000))
        self.click_map(60, 30)                                            # M1 level 10, M2 level 9, V1 level 8
        self.assertEqual((v.at, self.listed()), ([1, 3, 4], ("3 rows at this point", 3, 0, True)))
        self.assertEqual([self.fields(k)["Layer"] for k in range(3)], ["M1", "M2", "V1"])
        view = v.map.view
        v.rows.setCurrentCell(2, 0)
        self.assertEqual((v.map.mark, v.map.view), ((590000, 290000, 610000, 310000), view))     # marked, not centred
        for zoom in (1e-6, 1e6):
            v.map.zoom(zoom, *v.map.view.pixel(600000, 300000))
            self.assertGreaterEqual(min(v.map.mark_rect().width(), v.map.mark_rect().height()), 14)
            self.finish()
            before = v.map.grab().toImage()
            v.map.set_mark(None)
            self.assertNotEqual(before, v.map.grab().toImage())
            v.map.set_mark((590000, 290000, 610000, 310000))
        v.map.fit()
        v.map._show(v.map.view.moved(5000, 0))
        self.assertIsNone(v.map.mark_rect())                              # out of the view
        v.map.fit()
        self.click_layer("V1")
        self.click_map(60, 30)                                            # the highlighted layer goes first
        self.assertEqual(v.at, [4])
        self.click_layer("V1", 0)                                         # hidden: the others, V1 not among them
        self.click_map(60, 30)
        self.assertEqual(v.at, [1, 3])
        self.click_map(40, 45)
        self.assertEqual((v.at, self.fields(), v.map.mark, self.listed()),
                         ([], {}, None, ("No row at this point", 0, -1, True)))
        v.worst_btn.click()
        self.assertEqual((self.listed(), v.map.mark), (worst, None))
        self.assertEqual(self.fields(0)["Resistor"], "R1_1")

    def test_many_rows_at_a_point(self):
        """The 100 worst of them, the worst first."""
        rng, levels = random.Random(5), []
        for _ in range(1234):
            levels.append(rng.randint(1, 10))
        v = self.loaded(F.ends([("M%d" % (1 + k % 3), 10, 10, 20, 10, 2, n) for k, n in enumerate(levels)]
                               + [("M1", 90, 90, 95, 90, 2, 10)]))
        self.click_map(15, 10)
        self.assertEqual(self.listed(), ("100 worst of 1,234 rows at this point", 100, 0, True))
        shown = [int(self.fields(k)["Violation Level"]) for k in range(100)]
        self.assertEqual(shown, sorted(levels, reverse=True)[:100])
        v.rows.setCurrentCell(99, 0)
        self.assertEqual(v.map.mark, (100000, 90000, 200000, 110000))
        self.click_map(92, 90)
        self.assertEqual(self.listed()[0], "1 row at this point")
        self.finish()

    def test_changed_file(self):
        """The fields are read from the file: a file that changed is named."""
        v = self.loaded(F.ends(LINES))
        self.write("out/xa-NETA_irms.ascii", F.ends(LINES * 2).encode())
        self.click_map(80, 30)
        self.assertIn("changed after it was read: load it again", v.rows_title.full_text())
        self.assertEqual((v.rows_title.property("error"), self.status()), (True, v.rows_title.full_text()))
        self.assertEqual((self.fields(), v.rows.rowCount(), v.map.mark), ({}, 0, None))
        v.worst_btn.click()                                               # these are in memory
        self.assertEqual((v.rows.rowCount(), v.rows_title.property("error")), (5, False))

    def test_worst_rows(self):
        v = self.loaded(F.power_grid())
        t, m = v.rows, v.map
        self.assertEqual((t.rowCount(), t.columnCount()), (100, len(v.data.table.fields) + 1))
        head = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
        at = head.index("I/Imax")
        values = [float(t.item(k, at).text()) for k in range(100)]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertAlmostEqual(values[0], max(v.data.table.data["i_imax"].tolist()), 6)
        t.setCurrentCell(7, 0)
        row = v.data.worst[7]
        self.assertEqual((v.at, self.listed()), (v.data.worst, ("100 worst rows of %s" % format(
            v.data.table.rows, ","), 100, 7, False)))
        self.assertEqual(self.fields()["Resistor"], v.data.table.row(row)["resname"])
        x, y = m.view.pixel((m.mark[0] + m.mark[2]) / 2.0, (m.mark[1] + m.mark[3]) / 2.0)
        self.assertLess(max(abs(x - m.width() / 2.0), abs(y - m.height() / 2.0)), 1)
        self.assertLess(m.view.scale, M.fit(v.data.box, m.width(), m.height()).scale)
        m.fit()
        t.cellClicked.emit(7, 0)                                          # the same row once more
        self.assertNotEqual(m.view, M.fit(v.data.box, m.width(), m.height()))
        self.finish()
        self.assertEqual(self.picture(), self.expected())

    def test_theme(self):
        from emirtool.gui import theme
        v = self.loaded(F.ends(LINES))
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        self.click_layer("M1")
        dark = self.picture()
        theme.apply(test_gui.APP, "light", persist=False)
        self.finish()
        self.assertNotEqual(self.picture(), dark)
        self.assertEqual(self.picture(), self.expected(None, [self.layer("M1")[1]]))

    def test_fits_the_default_size(self):
        """No label or button is cut at 1200 x 820 and 900 x 600, and the window can still be 760 x 480."""
        from emirtool.gui import theme
        from emirtool.gui.widgets import ElidedLabel
        v = self.loaded(F.power_grid())
        self.write("out/xa-NETA_foo.ascii", b"")
        v.scan_btn.click()
        self.finish()
        v._pointed((1999999, 1499999))
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        for name, size in ((name, size) for name in ("light", "dark") for size in ((900, 600), (1200, 820))):
            theme.apply(test_gui.APP, name, persist=False)
            self.win.resize(*size)
            for _ in range(3):
                test_gui.APP.processEvents()
            self.assertEqual((self.win.width(), self.win.height()), size)
            self.assertEqual(v.cursor.text(), v.cursor.full_text())
            for w in v.findChildren(QtWidgets.QLabel) + v.findChildren(QtWidgets.QAbstractButton):
                if w.isVisible() and not isinstance(w, ElidedLabel) and not (
                        isinstance(w, QtWidgets.QLabel) and w.wordWrap()):
                    self.assertGreaterEqual(w.width(), w.minimumSizeHint().width(), w.text())
        self.assertGreater(v.map.height(), 300)
        self.win.resize(760, 480)
        test_gui.APP.processEvents()
        self.assertEqual((self.win.width(), self.win.height()), (760, 480))
        self.finish()


@both
@unittest.skipIf(A.np is None, "no numpy")
class SecondTable(Viewer):
    """Two crossing wires, a chain of two wires, a via, and one resistor only one table has."""
    EM = [("NETA", "R1_1", "M1", 100000, 100000, 500000, 100000, 40000, 2),
          ("NETA", "R1_2", "M1", 500000, 100000, 900000, 100000, 40000, 3),
          ("NETA", "R1_3", "V1", 500000, 100000, 500000, 100000, 30000, 4),
          ("NETA", "R1_4", "M2", 500000, 100000, 500000, 600000, 60000, 5),
          ("NETA", "R1_5", "M3", 100000, 500000, 900000, 500000, 50000, 6)]
    IRD = [("NETA", "R1_4", "M2", 500000, 600000, 10, 9.0), ("NETA", "R1_2", "M1", 900000, 100000, 8, 7.0),
           ("NETA", "R1_3", "V1", 500000, 100000, 7, 6.5), ("NETA", "R1_3", "V1", 500000, 100000, 7, 6.4),
           ("NETA", "R1_4", "M2", 500000, 100000, 7, 6.3), ("NETA", "R1_1", "M1", 500000, 100000, 6, 5.0),
           ("NETA", "R1_9", "M1", 200000, 300000, 4, 3.0), ("NETA", "R1_2", "M1", 500000, 100000, 3, 2.0),
           ("NETA", "R1_1", "M1", 100000, 100000, 1, 1.0)]

    def load_pair(self, analysis, ends=True, partner=None):
        """Load one table of the pair; partner: the text of the entry, None for the default."""
        pair = F.pair_of(self.EM, self.IRD, ends)
        v = self.results(NETA_imax=pair.em, NETA_vmax=pair.ird)
        self.choose("NETA", analysis)
        if partner:
            self.assertGreaterEqual(v.partner.findText(partner), 0)
            v.partner.setCurrentIndex(v.partner.findText(partner))
        v.load_btn.click()
        self.finish()
        return v

    def drawn(self, rows, points=(), layers=None, highlight=None):
        """The picture of shapes given as rows of the pair, the last number their level (0: grey), and of points, in the
        view on screen: through a file with x2 and y2 and mapgeom, coloured as expected() does it."""
        from emirtool import mapgeom as G
        rows = [r[2:] for r in rows] + [(r[2], r[3], r[4], r[3], r[4], 1, r[5]) for r in points]
        text = F.ends([(r[0],) + tuple("%.4f" % (v / 1e4) for v in r[1:6]) + (max(1, r[6]),) for r in rows])
        table = A.read(self.write("expected.ascii", text.encode()), "em")
        table.data["level"][:] = [r[6] for r in rows]
        ids = dict((name, i) for i, name in enumerate(table.layers))
        real, self.view.data = self.view.data, type("Data", (), {"shapes": G.make_shapes(table)})
        try:
            return self.expected(*(v and [ids[n] for n in v] for v in (layers, highlight)))
        finally:
            self.view.data = real

    def test_the_list(self):
        """Its label says what the second table gives; it is there only when one is needed and one is there."""
        ends, plain, ird = F.pair_of(self.EM, self.IRD, True).em, F.pair_of(self.EM, []).em, F.pair_of([], self.IRD).ird
        v = self.results(NETA_vmax=ird, NETA_acpc=plain, NETA_irms=ends, NETA_iabs=plain, NETB_vmax=ird,
                         NETC_vmax=ird, NETC_iavg=plain, NETC_imax="nothing", NETC_irms="", NETD_imax=plain)
        c = v.partner
        em, none, drop = " (EM)", "none", "vmax (IR drop)"
        for net, analysis, label, want in (
                ("NETA", "vmax", "Shapes from", ["irms" + em, "iabs" + em, "acpc" + em, none]),
                ("NETA", "iabs", "Ends from", [drop, none]),
                ("NETA", "irms", "", [none]),                             # it has x2 and y2
                ("NETC", "vmax", "Shapes from", ["imax" + em, "irms" + em, "iavg" + em, none]),
                ("NETB", "vmax", "", [none]), ("NETD", "imax", "", [none]),          # there is no other table
                ("NETC", "imax", "", [none])):                            # its header has a fault: Load says so
            self.choose(net, analysis)
            self.assertEqual(([c.itemText(k) for k in range(c.count())], c.currentIndex()), (want, 0), (net, analysis))
            self.assertEqual((v.partner_row.isVisible(), v.partner_label.isVisible()), (bool(label),) * 2)
            if label:
                self.assertEqual(v.partner_label.text(), label)
                self.assertIn("one row per end" if analysis == "vmax" else "one point per resistor", c.toolTip())
        self.assertIsNone(v.data)
        v.open_folder(self.path("none"))
        self.finish()
        self.assertEqual((v.partners, v.partner_row.isVisible()), ([None], False))

    def test_ir_drop_with_partner(self):
        """The resistors in the colour of their worse end, one without a row in grey, one without a shape as a point."""
        level = {"R1_1": 6, "R1_2": 8, "R1_3": 7, "R1_4": 10, "R1_5": 0}
        shapes = [r[:8] + (level[r[1]],) for r in self.EM]
        for ends in (True, False):                                        # False: also the ends from the IR-drop table
            if not ends:
                shapes[4] = shapes[4][:5] + shapes[4][3:5] + shapes[4][7:]
            v = self.load_pair("vmax", ends)
            self.assertEqual(v.partner.currentText(), "imax (EM)")
            full = self.picture()
            self.assertEqual(full, self.drawn(shapes, self.IRD[6:7]))
            for part in ("Shapes from xa-NETA_imax.ascii: 4 resistors drawn", "1 resistor without an IR-drop row",
                         "1 IR-drop row without an EM row"):
                self.assertIn(part, self.notices())
            self.assertTrue(v.notice.full_text().startswith("Shapes from xa-NETA_imax.ascii: 4 resistors drawn"))
            self.assertEqual("EM rows without x2 and y2 drawn between" in self.notices(), not ends)
            self.assertEqual([(v.layers.item(k, 1).text(), v.layers.item(k, 2).text()) for k in range(4)],
                             [("M1", "5"), ("M2", "2"), ("M3", "0"), ("V1", "2")])
            grey = v.legend.unrated
            self.assertEqual((grey[1].text(), grey[2].text(), grey[2].isVisible()), ("no IR-drop row", "1", True))
            self.click_layer("M1")
            self.assertEqual(self.picture(), self.drawn(shapes, self.IRD[6:7], None, ["M1"]))
            self.assertEqual((grey[2].text(), v.legend.rows[8].text(), v.legend.rows[10].text()), ("0", "1", "0"))
            self.click_layer("M3")
            self.assertEqual(self.picture(), self.drawn(shapes, self.IRD[6:7], None, ["M3"]))
            self.click_layer("M3")
            self.click_layer("M3", 0)
            self.assertEqual(self.picture(), self.drawn(shapes, self.IRD[6:7], ["M1", "M2", "V1"]))
            self.assertNotEqual(self.picture(), full)

    def test_em_with_partner(self):
        """Wires between the ends; the resistor without ends is a square at its point."""
        v = self.load_pair("imax", False)
        self.assertEqual(v.partner.currentText(), "vmax (IR drop)")
        rows = self.EM[:4] + [self.EM[4][:5] + self.EM[4][3:5] + self.EM[4][7:]]
        self.assertEqual(self.picture(), self.drawn(rows))
        self.assertIn("Ends from xa-NETA_vmax.ascii: 3 EM rows without x2 and y2 drawn between the two ends",
                      self.notices())
        self.assertIn("node positions, an approximation of the drawn shape", self.notices())
        self.assertIn("2 EM rows drawn as squares at one point: 1 with both ends there, as a via, 1 with none.",
                      self.notices())
        self.assertNotIn("not the real shape", self.notices())
        self.assertFalse(v.legend.unrated[2].isVisible())
        self.click_map(70, 10)
        self.assertEqual((v.at, self.fields()["Resistor"]), ([1], "R1_2"))

    def test_none(self):
        """The entry none: the maps of the two tables alone."""
        v = self.load_pair("vmax", True, "none")
        self.assertEqual(self.picture(), self.drawn([], self.IRD))
        self.assertIn("the ends of the resistors are drawn as points", v.notice.full_text())
        self.assertNotIn("xa-NETA_imax", self.notices())
        v = self.load_pair("imax", False, "none")
        self.assertEqual(self.picture(), self.drawn([r[:5] + r[3:5] + r[7:] for r in self.EM]))
        self.assertIn("not the real shape", v.notice.full_text())
        v = self.load_pair("imax", True)                                  # x2 and y2 in the file: nothing is offered
        self.assertEqual((v.partner_row.isVisible(), v.data.partner), (False, None))
        self.assertEqual(self.picture(), self.drawn(self.EM))
        self.assertNotIn("xa-NETA_vmax", self.notices())

    def test_click_and_worst_rows(self):
        v = self.load_pair("vmax")
        self.click_map(70, 10)                                            # R1_2, away from its ends
        self.assertEqual((v.at, self.listed()), ([1, 7], ("2 rows at this point", 2, 0, True)))
        for k in (0, 1):
            v.rows.setCurrentCell(k, 0)
            self.assertEqual((self.fields()["Resistor"], v.map.mark), ("R1_2", (500000, 80000, 900000, 120000)))
        self.click_map(50, 10.5)                                          # four resistors: each with all its rows
        self.assertEqual([(self.fields(k)["Resistor"], self.fields(k)["Level"]) for k in range(v.rows.rowCount())], [
            ("R1_4", "10"), ("R1_4", "7"), ("R1_2", "8"), ("R1_2", "3"), ("R1_3", "7"), ("R1_3", "7"), ("R1_1", "6"),
            ("R1_1", "1")])
        self.click_map(80, 50)                                            # grey: no row to show, but a shape
        self.assertEqual((v.at, self.listed(), v.map.mark), (
            [], ("A resistor of the EM table without an IR-drop row", 0, -1, True), (100000, 475000, 900000, 525000)))
        self.click_map(80, 30)                                            # nothing
        self.assertEqual((v.at, self.listed(), v.map.mark), ([], ("No row at this point", 0, -1, True), None))
        self.click_layer("M3", 0)                                         # hidden
        self.click_map(80, 50)
        self.assertEqual((v.rows_title.full_text(), v.map.mark), ("No row at this point", None))
        self.click_layer("M3", 0)
        self.click_map(20, 30)                                            # the point
        self.assertEqual((v.at, v.map.mark), ([6], (200000, 300000, 200001, 300001)))
        v.worst_btn.click()
        for line, box in ((7, (500000, 80000, 900000, 120000)), (0, (470000, 100000, 530000, 600000)),
                          (6, (200000, 300000, 200001, 300001))):
            v.rows.setCurrentCell(line, 0)
            self.assertEqual((v.at[line], v.map.mark), (line, box))       # the table is sorted by the drop
            x, y = v.map.view.pixel((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
            self.assertLess(max(abs(x - v.map.width() / 2.0), abs(y - v.map.height() / 2.0)), 1)
        self.finish()

    def test_nothing_overlaps_at_any_size(self):
        """No part covers another one or is cut, from the smallest window on, with all the viewer can show."""
        from emirtool.gui import theme
        for name in ("run/xa-NETA_vmax", "xa-NETA_foo", "yy-NETA_vmax"):
            self.write("out/%s.ascii" % name, b"")
            os.utime(self.path("out", name + ".ascii"), (1, 1))
        pair = F.pair_of(self.EM, self.IRD)
        v = self.results(NETA_imax=pair.em, NETA_vmax=pair.ird)
        self.choose("xa-NETA", "vmax")
        v.load()
        self.finish()
        v.scan_note.set_full_text("Stopped after 5,000 folders: there may be more.")
        v.scan_note.show()
        self.click_map(70, 10)
        v._pointed((123456, 654321))
        v.bar.show()
        for w in (v.subfolder_row, v.scan_note, v.unknown_row, v.partner_row, v.bar, v.notice_row, v.worst_btn,
                  v.cursor):
            self.assertTrue(w.isVisible())
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        legend, page = v.legend, v.legend_page
        for name in ("light", "dark"):
            theme.apply(test_gui.APP, name, persist=False)
            for size in ((760, 480), (900, 600), (1200, 820)):
                self.win.resize(*size)
                for _ in range(5):
                    test_gui.APP.processEvents()
                self.assertEqual((self.win.width(), self.win.height()), size)
                self.assertGreater(self.whole(v, size), 40)
                for table in (v.files, v.rows, v.layers):                 # a whole row at least
                    self.assertGreaterEqual(table.viewport().height(), table.rowHeight(0))
                self.assertGreaterEqual(v.map.height(), 0.5 * v.high.height())
                view, bar = page.viewport(), page.verticalScrollBar()
                self.assertEqual((legend.width(), bar.value()), (view.width(), 0))
                self.assertGreaterEqual(legend.width(), legend.minimumSizeHint().width())
                self.assertGreaterEqual(legend.height(), legend.minimumSizeHint().height())
                self.assertTrue(all(self.in_view(legend.rows[k], view) for k in (10, 9, 8)), size)
                bar.setValue(bar.maximum())                               # the last line can be reached
                self.assertTrue(self.in_view(legend.unrated[2], view), size)
                bar.setValue(0)
        self.assertEqual(bar.maximum(), 0)                                # the whole legend at 1200 x 820
        self.assertEqual(v.high.sizes()[1], 180)
        self.finish()

    def whole(self, box, size):
        """Every visible widget lies in its parent, beside the others and at its smallest size or more; the number."""
        leaf = (QtWidgets.QAbstractScrollArea, QtWidgets.QAbstractButton, QtWidgets.QLineEdit, QtWidgets.QComboBox,
                QtWidgets.QSplitterHandle, QtWidgets.QLabel)
        direct = QtCore.Qt.FindChildOption.FindDirectChildrenOnly
        shown = [w for w in box.findChildren(QtWidgets.QWidget, options=direct) if w.isVisible() and not isinstance(w, QtWidgets.QSplitterHandle)]
        for k, w in enumerate(shown):
            at, least = w.geometry(), w.minimumSizeHint().expandedTo(w.minimumSize())
            if w.maximumHeight() < 100:                                   # the bar: thinner than its style wants it
                least.setHeight(w.maximumHeight())
            self.assertTrue(box.rect().contains(at), (size, w, at, box.rect()))
            self.assertGreaterEqual(at.height(), least.height(), (size, w))
            if not hasattr(w, "full_text"):                               # an elided text gives up width
                self.assertGreaterEqual(at.width(), least.width(), (size, w))
            for other in shown[:k]:
                self.assertFalse(at.intersects(other.geometry()), (size, w, other))
        return len(shown) + sum(self.whole(w, size) for w in shown if not isinstance(w, leaf))

    def test_legend_follows_its_content(self):
        """The line for the resistors without a row comes and goes with the table: no scrolling, no gap, without a new
        size of the window."""
        v = self.load_pair("vmax")
        page, heights = v.legend_page, []
        for partner in ("none", "imax (EM)", "none", "imax (EM)"):
            v.partner.setCurrentIndex(v.partner.findText(partner))
            v.load_btn.click()
            self.finish()
            for _ in range(5):
                test_gui.APP.processEvents()
            self.assertEqual((page.verticalScrollBar().maximum(), page.height()), (0, v.legend.sizeHint().height()))
            heights.append(page.height())
        self.assertEqual(heights[:2], heights[2:])
        self.assertLess(heights[0], heights[1])

    @staticmethod
    def in_view(w, view):
        return view.rect().contains(QtCore.QRect(w.mapTo(view, QtCore.QPoint(0, 0)), w.size()))

    def test_division_of_map_and_worst_rows(self):
        """Without a drag the lower part has its height back after a small window; a drag of the user is kept."""
        v = self.load_pair("vmax")

        def lower(*size):
            self.win.resize(*size)
            for _ in range(5):
                test_gui.APP.processEvents()
            return v.high.sizes()[1]
        first = lower(1200, 820)
        self.assertEqual((first, lower(1200, 1000)), (180, 180))          # more room is for the map
        self.assertLess(lower(760, 480), 140)
        self.assertEqual(lower(1200, 820), first)
        v.high.moveSplitter(v.high.height() - 300, 1)
        moved = v.high.sizes()[1]
        self.assertGreater(moved, 290)
        small = lower(900, 560)
        self.assertTrue(100 < small < moved, small)
        self.assertEqual(lower(1200, 820), moved)
        self.finish()

    def test_a_larger_pair(self):
        """A random pair in the window: the picture is that of the shapes made without the reader's keys."""
        for seed in (1, 2):
            p = F.pair(random.Random(seed), 300, odd=False, ends=True)
            self.EM, self.IRD = p.em_rows, p.ird_rows
            worst = {}
            for r in p.ird_rows:
                worst[r[1]] = max(worst.get(r[1], 0), r[5])
            self.load_pair("vmax", seed == 1)
            self.assertEqual(self.picture(), self.drawn([r[:8] + (worst[r[1]],) for r in p.em_rows]))

    def test_cancel_in_the_partner(self):
        v = self.results(NETA_vmax=F.pair_of([], self.IRD).ird, NETA_imax=F.pair_of(self.EM, []).em)
        from emirtool import mapdata
        real, gate = mapdata.read, threading.Event()

        def read(path, kind, progress, cancel, **args):
            if kind == "em":
                gate.set()
                wait_for(cancel.is_set)
            return real(path, kind, progress, cancel, **args)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        v.load_btn.click()
        self.assertEqual((v.map.text, self.status()), ("Loading xa-NETA_vmax.ascii and xa-NETA_imax.ascii…",) * 2)
        spin(gate.is_set)
        spin(lambda: v.bar.value() > 0)                                 # the first file is done, the bar is not full
        self.assertLess(v.bar.value(), 900)
        v.load_btn.click()
        self.finish()
        self.assertEqual((self.status(), v.data, v.map.view), ("Cancelled. No table is loaded.", None, None))
        mapdata.read = real
        v.load_btn.click()
        self.finish()
        self.assertEqual((v.data.table.rows, v.data.partner.analysis), (9, "imax"))

    def test_partner_with_a_fault(self):
        pair = F.pair_of(self.EM, self.IRD)
        v = self.results(NETA_vmax=pair.ird, NETA_imax=pair.em + "R1_6 M1 0.5\n")
        v.load_btn.click()
        self.finish()
        for part in ("the second table cannot be used: ", "xa-NETA_imax.ascii, line 11: 3 fields, expected 7",
                     "Set 'Shapes from' to 'none' to see the map without it"):
            self.assertIn(part, v.notice.full_text())
        self.assertTrue(v.notice.property("error"))
        self.assertIsNone(v.data)
        v.partner.setCurrentIndex(1)
        v.load_btn.click()
        self.finish()
        self.assertEqual((v.data.table.rows, v.data.partner), (9, None))
        self.assertFalse(v.notice.property("error"))

    def test_the_partner_is_freed(self):
        from emirtool import mapdata
        real, seen = mapdata.read, []

        def read(*args, **more):
            table = real(*args, **more)
            seen.append((table.kind, weakref.ref(table)))
            return table
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        v = self.load_pair("vmax")
        self.assertEqual([(kind, ref() is None) for kind, ref in seen], [("ird", False), ("em", True)])
        self.assertIs(seen[0][1](), v.data.table)


def tab_job(m, view):
    from emirtool.mapdata import Job
    return Job(m.shapes, view, None, None, "#000000", "#111111")


@both
class WithoutNumpy(Viewer):
    def test_message(self):
        """The viewer says why, and the window is there."""
        self.write("out/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        old = A.np, A._NO_NUMPY
        A.np, A._NO_NUMPY = None, "ImportError: blocked"
        try:
            v = self.host(None)
            self.assertIn("The results need numpy, which cannot be imported in Python", v.missing.text())
            self.assertIn("ImportError: blocked", v.missing.text())
            self.assertTrue(v.missing.isVisible())
            self.assertFalse(v.body.isEnabled() or v.load_btn.isEnabled() or v.scan_btn.isEnabled())
            self.assertEqual((v.folder.text(), v.search, v.files.rowCount()), ("", None, 0))
            self.win.grab()
            self.assertTrue(self.win.close())
        finally:
            A.np, A._NO_NUMPY = old


if __name__ == "__main__":
    unittest.main()
