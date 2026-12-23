"""The Results tab: offscreen Qt and synthetic result files (mapfiles.py). The base class and its rules are those of
test_gui.py: a Qt message, an exception in a slot or a text on stderr fails the test."""
import os
import random
import subprocess
import sys
import threading
import unittest
import weakref

import mapfiles as F
import test_gui
from common import ROOT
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


class Tab(GuiBase):
    def tearDown(self):
        super(Tab, self).tearDown()
        self.assertEqual(threads(), [])

    def results(self, **files):
        """The window on the Results tab with a folder of files {name without prefix and suffix: text}."""
        for name, text in files.items():
            self.write("out/xa-%s.ascii" % name, text.encode())
        w = self.ready()
        w.tabs.setCurrentIndex(TAB)
        tab = self.tab = w.results
        if files:
            tab.folder.setText(self.path("out"))
            tab.read_btn.click()
        return tab

    def choose(self, net, analysis):
        t = self.tab.files
        row = next(k for k in range(t.rowCount()) if (t.item(k, 0).text(), t.item(k, 1).text()) == (net, analysis))
        t.setCurrentCell(row, 0)

    def finish(self):
        spin(lambda: self.tab.task is None and not self.tab.map.busy())

    def loaded(self, text, name="NETA_irms"):
        tab = self.results(**{name: text})
        tab.load_btn.click()
        self.finish()
        return tab

    def picture(self):
        """The picture on screen, as RGB bytes; it belongs to the view."""
        view, image = self.tab.map.picture
        self.assertEqual((view, (image.width(), image.height())), (self.tab.map.view, view.size))
        line = 3 * image.width()
        raw = image.convertToFormat(QtGui.QImage.Format.Format_RGB888)
        bits = raw.constBits().asstring(raw.sizeInBytes())
        return b"".join(bits[k * raw.bytesPerLine():k * raw.bytesPerLine() + line] for k in range(image.height()))

    def expected(self, layers=None, highlight=None):
        """The same from mapgeom.render, coloured pixel by pixel."""
        from emirtool import mapgeom as G
        from emirtool.gui import theme
        view, c = self.tab.map.view, theme.colors()
        image, dimmed = G.render(self.tab.data.shapes, view.box, view.size, layers, highlight)
        colors = [bytes(M.rgb(color)) for _, color in M.LEVEL_COLORS]
        ground, grey = bytes(M.rgb(c["editor"])), bytes(M.rgb(M.DIMMED[c["dark"]]))
        return b"".join(colors[k - 1] if k else grey if d else ground
                        for k, d in zip(image.ravel().tolist(), dimmed.ravel().tolist()))

    def layer(self, name):
        """(row in the list, layer id)."""
        t = self.tab.layers
        row = next(k for k in range(t.rowCount()) if t.item(k, 1).text() == name)
        return row, t.ids[row]

    def click_layer(self, name, column=1, key=None):
        t = self.tab.layers
        at = t.visualItemRect(t.item(self.layer(name)[0], column))
        where = QtCore.QPoint(at.left() + 9, at.center().y()) if column == 0 else at.center()
        QtTest.QTest.mouseClick(t.viewport(), QtCore.Qt.MouseButton.LeftButton,
                                key or QtCore.Qt.KeyboardModifier.NoModifier, where)
        self.finish()

    def click_map(self, x, y):
        """A click at a point in um."""
        at = self.tab.map.view.pixel(x * 1e4, y * 1e4)
        QtTest.QTest.mouseClick(self.tab.map, QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                QtCore.QPoint(int(at[0]), int(at[1])))

    def details(self):
        t = self.tab.details
        return dict((t.item(k, 0).text(), (t.item(k, 1).text(), t.item(k, 2).text())) for k in range(t.rowCount()))


@unittest.skipIf(A.np is None, "no numpy")
class Folder(Tab):
    def test_files_of_a_folder(self):
        text = F.em([F.EM_ROW])
        tab = self.results(NETB_irms=text, NETA_vmax="x" * 2500, NETA_imax=text, NETA_foo="")
        t = tab.files
        self.assertEqual([[t.item(r, c).text() for c in range(4)] for r in range(t.rowCount())], [
            ["NETA", "vmax", "IR drop", "2.5 kB"], ["NETA", "imax", "EM", "%d B" % len(text)],
            ["NETB", "irms", "EM", "%d B" % len(text)]])
        self.assertTrue(tab.unknown.isVisible())
        self.assertIn("xa-NETA_foo.ascii: 'foo' is not an analysis", tab.unknown.text())
        self.assertEqual(tab.unknown_title.text(), "1 file not recognised:")
        self.assertTrue(tab.load_btn.isEnabled() and not tab.cancel_btn.isEnabled())
        self.assertIsNone(tab.data)                                       # nothing is read yet
        tab.folder.setText("out")                                         # seen from the work area
        QtTest.QTest.keyClick(tab.folder, QtCore.Qt.Key.Key_Return)
        self.assertEqual(t.rowCount(), 3)
        tab.folder.setText(self.path("none"))
        tab.read_btn.click()
        self.assertEqual((t.rowCount(), tab.load_btn.isEnabled()), (0, False))
        self.assertIn("cannot be read", tab.state.text())
        self.assertTrue(tab.state.edit.property("error"))
        self.file = self.path("out")
        tab.browse_btn.click()
        self.assertEqual((tab.folder.text(), t.rowCount()), (self.path("out"), 3))

    def test_last_run(self):
        """The folder of the last run when the tab is shown first, and again on request."""
        w = self.ready(**{"run.rundir": "."})
        self.assertEqual(w.results.folder.text(), "")
        w.tabs.setCurrentIndex(TAB)
        self.assertIn("there is no run folder", w.results.state.text())
        run = w.setup.run.output.format(mode=w.setup.run.mode, cell="mycell", run="run001")
        self.write(run + "/xa-NETA_irms.ascii", F.em([F.EM_ROW]).encode())
        w.tabs.setCurrentIndex(0)
        w.tabs.setCurrentIndex(TAB)                                       # still empty: looked for again
        self.assertEqual((w.results.folder.text(), w.results.files.rowCount()), (self.path(run), 1))
        w.results.folder.setText("else")
        w.tabs.setCurrentIndex(0)
        w.tabs.setCurrentIndex(TAB)
        self.assertEqual(w.results.folder.text(), "else")
        w.results.last_btn.click()
        self.assertEqual(w.results.folder.text(), self.path(run))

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

    def test_check_result_files(self):
        """The text of the command line."""
        tab = self.results(NETA_irms=F.em([F.EM_ROW]), NETA_vmax=F.IRD_HEADER + F.NET % "NETA" + F.IRD_ROW)
        tab.check_btn.click()
        self.assertFalse(tab.load_btn.isEnabled())
        self.finish()
        title, text = self.shown[-1]
        want = subprocess.run([sys.executable, os.path.join(ROOT, "emir.py"), "--results", self.path("out")],
                              stdout=subprocess.PIPE, universal_newlines=True).stdout

        def strip(t):                                                     # without the times
            return [x.split(", read in")[0] for x in t.splitlines()]
        self.assertEqual(strip(text), strip(want))
        last = "RESULTS PASS: 2 of 2 files good, 2 rows, 0 with I/Imax >= 1, 0 not recognised"
        self.assertEqual((text.splitlines()[-1], tab.state.text(), self.status()), (last, last, last))
        self.assertIn(last, self.win.panel.log.lines())
        self.write("out/xa-NETB_irms.ascii", b"nothing\n")
        tab.check_btn.click()
        self.finish()
        self.assertTrue(tab.state.text().startswith("RESULTS FAIL: 2 of 3 files good"))
        self.assertTrue(tab.state.edit.property("error"))


@unittest.skipIf(A.np is None, "no numpy")
class Loading(Tab):
    def test_status_after_loading(self):
        tab = self.results(NETA_irms=F.ends(LINES), NETA_imax=F.em([F.EM_ROW]))
        self.choose("NETA", "irms")
        shares = []
        tab.bar.valueChanged.connect(shares.append)
        tab.load_btn.click()
        self.assertEqual((tab.load_btn.isEnabled(), tab.check_btn.isEnabled(), tab.cancel_btn.isEnabled()),
                         (False, False, True))
        self.finish()
        self.assertTrue(tab.state.text().startswith(
            "NETA, irms: 5 rows, 1 net, largest I/Imax 1.111, 2 rows with I/Imax >= 1, loaded in "), tab.state.text())
        self.assertNotIn("not the real shape", tab.state.text())
        for note in tab.data.table.notes:
            self.assertIn("Note: " + note, tab.state.text())
        self.assertEqual(tab.title.full_text(), "xa-NETA_irms.ascii")
        self.assertTrue(tab.load_btn.isEnabled() and not tab.cancel_btn.isEnabled())
        self.choose("NETA", "imax")
        tab.files.itemDoubleClicked.emit(tab.files.currentItem())
        self.finish()
        self.assertEqual(tab.data.table.rows, 1)
        self.assertIn("each row is drawn as a square at one point, which is not the real shape", tab.state.text())
        self.assertIn("add x2 y2 to `asciicols em` in the RA Tcl file", tab.state.text())

    def test_ir_drop(self):
        tab = self.loaded(F.IRD_HEADER + F.NET % "NETA" + (F.IRD_ROW + "\n") * 2, "NETA_vmax")
        self.assertIn("IR-drop table: the ends of the resistors are drawn as points", tab.state.text())
        self.assertIn("largest IR drop 4.9 mV, loaded", tab.state.text())
        self.assertEqual(self.picture(), self.expected())
        tab.worst.setCurrentCell(1, 0)
        rows = [tuple(tab.details.item(k, c).text() for c in range(3)) for k in range(tab.details.rowCount())]
        self.assertEqual(rows[4:8], [("Time", "80.500ns", "ns"), ("IRDrop", "4.90000", "mV"), ("Vmax", "0.750000", "V"),
                                     ("IRDrop", "0.65", "%")])

    def test_progress(self):
        """The bar follows the bytes that were read."""
        tab = self.results(NETA_irms=F.em([F.EM_ROW]))
        gate, seen = threading.Event(), threading.Event()

        def work(task):
            task.progress(3 << 40, 4 << 40)
            seen.set()
            gate.wait(10)
            return []
        done = []
        tab._start(work, done.append, "x")
        spin(lambda: tab.bar.value() == 750)
        gate.set()
        self.finish()
        self.assertEqual((done, tab.bar.value()), ([[]], 0))

    def test_cancel(self):
        """The reader is held after its first part until Cancel was pressed."""
        tab = self.results(NETA_irms=F.em([F.EM_ROW] * 3))
        real, gate = A.read, threading.Event()

        def read(path, kind, progress, cancel):
            def held(done, total):
                progress(done, total)
                gate.set()
                spin_thread(cancel.is_set)
            return real(path, kind, held, cancel, 64)
        from emirtool import mapdata
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        tab.load_btn.click()
        spin(gate.is_set)
        self.win.tabs.setCurrentIndex(0)                                  # the window stays usable
        self.type("cell", "other")
        self.win.tabs.setCurrentIndex(TAB)
        self.assertIsNotNone(tab.task)
        tab.cancel_btn.click()
        self.finish()
        self.assertEqual((tab.state.text(), tab.data, tab.map.view), ("Cancelled. No table is loaded.", None, None))
        mapdata.read = real
        tab.load_btn.click()
        self.finish()
        self.assertEqual(tab.data.table.rows, 3)

    def test_file_with_a_fault(self):
        tab = self.results(NETA_irms=F.em([F.EM_ROW, F.EM_ROW + " 1"]), NETB_irms=F.em([F.EM_ROW]))
        tab.load_btn.click()
        self.finish()
        self.assertIn("xa-NETA_irms.ascii, line 7: 16 fields, expected 15", tab.state.text())
        self.assertTrue(tab.state.edit.property("error"))
        self.assertIn("results not read", self.status())
        self.choose("NETB", "irms")
        tab.load_btn.click()
        self.finish()
        self.assertEqual((tab.data.table.rows, bool(tab.state.edit.property("error"))), (1, False))

    def test_a_table_without_rows(self):
        tab = self.loaded(F.EM_HEADER)
        self.assertIn("the file holds no rows", tab.state.text())
        self.assertEqual((tab.map.text, tab.layers.rowCount(), tab.worst.rowCount()), ("The file holds no rows.", 0, 0))
        tab.map.fit()
        tab.map.zoom(2)
        self.win.grab()

    def test_one_table_at_a_time(self):
        tab = self.results(NETA_irms=F.ends(LINES), NETB_irms=F.ends(LINES[:2]))
        tab.load_btn.click()
        self.finish()
        tab.worst.setCurrentCell(0, 0)
        table, shapes = weakref.ref(tab.data.table), weakref.ref(tab.data.shapes)
        from emirtool import mapdata
        real, alive = mapdata.read, []

        def read(*args):
            alive.append((table(), shapes()))
            return real(*args)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        self.choose("NETB", "irms")
        tab.load_btn.click()
        self.finish()
        self.assertEqual(alive, [(None, None)])                           # gone before the next file is read
        self.assertEqual((tab.data.table.rows, tab.at, tab.map.mark), (2, [], None))

    def test_close_during_a_load(self):
        tab = self.results(NETA_irms=F.em([F.EM_ROW] * 50))
        from emirtool import mapdata
        real, gate = mapdata.read, threading.Event()

        def read(path, kind, progress, cancel):
            gate.set()
            spin_thread(cancel.is_set)
            return real(path, kind, progress, cancel)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        tab.load_btn.click()
        spin(gate.is_set)
        self.assertEqual(threads(), ["emirtool-task"])
        self.assertTrue(self.win.close())
        self.assertEqual(threads(), [])

    def test_close_during_a_picture(self):
        tab = self.loaded(F.ends(LINES))
        gate, real = threading.Event(), tab.map.work.compute

        def compute(job):
            gate.set()
            threading.Event().wait(0.2)
            return real(job)
        tab.map.work.compute = compute
        tab.map.zoom(0.5)
        spin(gate.is_set)
        self.assertTrue(self.win.close())
        self.assertEqual(threads(), [])
        test_gui.APP.processEvents()


def spin_thread(cond):
    from common import wait_for
    wait_for(cond)


@unittest.skipIf(A.np is None, "no numpy")
class Map(Tab):
    def test_layers(self):
        """The picture is that of mapgeom.render through the palette, for each state of the list."""
        tab = self.loaded(F.ends(LINES))
        t = tab.layers
        self.assertEqual([(t.item(k, 1).text(), t.item(k, 2).text()) for k in range(t.rowCount())],
                         [("M1", "2"), ("M2", "1"), ("M10", "1"), ("V1", "1")])
        full = self.picture()
        self.assertEqual(full, self.expected())
        self.assertGreater(len(set(full[k:k + 3] for k in range(0, len(full), 3))), 4)
        m1, m2, m10, v1 = (self.layer(n)[1] for n in ("M1", "M2", "M10", "V1"))
        counts = [k for k in range(1, 11) if tab.legend.rows[k].text() != "0"]
        self.assertEqual(counts, [3, 6, 8, 9, 10])
        self.click_layer("M1", 0)                                         # hidden, and not highlighted by the click
        self.assertEqual((tab.layers.visible(), tab.layers.selected()), ([m2, m10, v1], []))
        hidden = self.picture()
        self.assertEqual(hidden, self.expected([m2, m10, v1]))
        self.assertNotEqual(hidden, full)
        self.assertEqual(tab.legend.rows[10].text(), "0")
        self.click_layer("M1", 0)
        self.assertEqual(self.picture(), full)
        self.click_layer("M1")
        self.assertEqual(tab.layers.selected(), [m1])
        one = self.picture()
        self.assertEqual(one, self.expected(None, [m1]))
        self.assertNotIn(one, (full, hidden))
        self.assertEqual([k for k in range(1, 11) if tab.legend.rows[k].text() != "0"], [3, 10])
        self.assertEqual(tab.legend_of.full_text(), "rows of M1")
        self.click_layer("V1", 1, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.picture(), self.expected(None, [m1, v1]))
        self.click_layer("M2")
        self.assertEqual(tab.layers.selected(), [m2])
        self.click_layer("M2")                                            # again: no highlight
        self.assertEqual((tab.layers.selected(), self.picture()), ([], full))
        self.click_layer("M10")
        QtTest.QTest.keyClick(t, QtCore.Qt.Key.Key_Escape)
        self.assertEqual(tab.layers.selected(), [])
        tab.none_btn.click()
        self.finish()
        self.assertEqual((tab.layers.visible(), len(set(self.picture()))), ([], 1))
        self.assertEqual(tab.legend.rows[10].text(), "0")
        tab.all_btn.click()
        self.finish()
        self.assertEqual(self.picture(), full)

    def test_what_is_painted(self):
        """The widget itself, away from frame, scale bar and mark; then with a stale picture below a moved view."""
        tab = self.loaded(F.ends(LINES))
        m = tab.map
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
        tab = self.loaded(F.ends(LINES))
        m, gate = tab.map, threading.Event()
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
        tab = self.loaded(F.ends(LINES))
        m, gate, jobs = tab.map, threading.Event(), []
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
        tab = self.loaded(F.ends(LINES))
        m = tab.map
        fitted = m.view
        self.assertEqual(fitted, M.fit(tab.data.box, m.width(), m.height()))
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
        self.assertEqual((m.view.scale, tab.at), (view.scale, []))        # a drag selects nothing
        x, y = m.view.pixel(*view.point(102, 100))
        self.assertLess(max(abs(x - 160), abs(y - 80)), 3.5)
        self.assertIn(" um   y ", tab.cursor.text())
        for key, better in ((QtCore.Qt.Key.Key_Plus, True), (QtCore.Qt.Key.Key_Minus, False)):
            scale = m.view.scale
            m.setFocus()
            QtTest.QTest.keyClick(m, key)
            self.assertEqual(m.view.scale < scale, better)
        QtTest.QTest.keyClick(m, QtCore.Qt.Key.Key_F)
        self.assertEqual(m.view, fitted)
        for _ in range(60):
            tab.in_btn.click()
        self.assertEqual(m.view.scale, 1.0)
        for _ in range(60):
            tab.out_btn.click()
        self.assertEqual(m.view.scale, m.most())
        tab.fit_btn.click()
        self.assertEqual(m.view, fitted)
        self.win.resize(1300, 900)                                        # still shows everything
        spin(lambda: m.width() != fitted.width)
        self.assertEqual(m.view, M.fit(tab.data.box, m.width(), m.height()))
        self.finish()

    def test_click(self):
        tab = self.loaded(F.ends(LINES))
        self.click_map(80, 30)
        self.assertEqual((tab.at, tab.where.full_text()), ([1], "Row 1 of 1 at this point"))
        d = self.details()
        self.assertEqual((d["Net"], d["Resistor"], d["Layer"], d["Violation Level"], d["X2"], d["Width"]),
                         (("NETA", ""), ("R1_1", ""), ("M1", ""), ("10", ""), ("90", "um"), ("4", "um")))
        self.assertEqual(len(d), len(tab.data.table.fields) + 1)
        self.assertEqual(tab.map.mark, (100000, 280000, 900000, 320000))
        self.assertFalse(tab.next_btn.isEnabled())
        self.click_map(60, 30)                                            # M1 level 10, M2 level 9, V1 level 8
        self.assertEqual((tab.at, tab.where.full_text()), ([1, 3, 4], "Row 1 of 3 at this point"))
        tab.next_btn.click()
        tab.next_btn.click()
        self.assertEqual((self.details()["Layer"][0], tab.where.full_text()), ("V1", "Row 3 of 3 at this point"))
        self.assertEqual(tab.map.mark, (590000, 290000, 610000, 310000))
        for zoom in (1e-6, 1e6):
            tab.map.zoom(zoom, *tab.map.view.pixel(600000, 300000))
            self.assertGreaterEqual(min(tab.map.mark_rect().width(), tab.map.mark_rect().height()), 14)
            self.finish()
            before = tab.map.grab().toImage()
            tab.map.set_mark(None)
            self.assertNotEqual(before, tab.map.grab().toImage())
            tab.map.set_mark((590000, 290000, 610000, 310000))
        tab.map.fit()
        tab.map._show(tab.map.view.moved(5000, 0))
        self.assertIsNone(tab.map.mark_rect())                            # out of the view
        tab.map.fit()
        tab.next_btn.click()
        self.assertEqual(self.details()["Layer"][0], "M1")
        self.click_layer("V1")
        self.click_map(60, 30)                                            # the highlighted layer goes first
        self.assertEqual(tab.at, [4])
        self.click_layer("V1", 0)                                         # hidden: the others, V1 not among them
        self.click_map(60, 30)
        self.assertEqual(tab.at, [1, 3])
        self.click_map(40, 45)
        self.assertEqual((tab.at, self.details(), tab.map.mark, tab.where.full_text()),
                         ([], {}, None, "No row at this point"))

    def test_changed_file(self):
        """The fields are read from the file: a file that changed is named."""
        tab = self.loaded(F.ends(LINES))
        self.write("out/xa-NETA_irms.ascii", F.ends(LINES * 2).encode())
        self.click_map(80, 30)
        self.assertIn("changed after it was read: load it again", tab.state.text())
        self.assertEqual(self.details(), {})

    def test_worst_rows(self):
        tab = self.loaded(F.power_grid())
        t, m = tab.worst, tab.map
        self.assertEqual((t.rowCount(), t.columnCount()), (100, len(tab.data.table.fields) + 1))
        head = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
        at = head.index("I/Imax")
        values = [float(t.item(k, at).text()) for k in range(100)]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertAlmostEqual(values[0], max(tab.data.table.data["i_imax"].tolist()), 6)
        t.setCurrentCell(7, 0)
        row = tab.data.worst[7]
        self.assertEqual((tab.at, self.details()["Resistor"][0]), ([row], t.item(7, head.index("Resistor")).text()))
        x, y = m.view.pixel((m.mark[0] + m.mark[2]) / 2.0, (m.mark[1] + m.mark[3]) / 2.0)
        self.assertLess(max(abs(x - m.width() / 2.0), abs(y - m.height() / 2.0)), 1)
        self.assertLess(m.view.scale, M.fit(tab.data.box, m.width(), m.height()).scale)
        m.fit()
        t.cellClicked.emit(7, 0)                                          # the same row once more
        self.assertNotEqual(m.view, M.fit(tab.data.box, m.width(), m.height()))
        self.finish()
        self.assertEqual(self.picture(), self.expected())

    def test_theme(self):
        from emirtool.gui import theme
        tab = self.loaded(F.ends(LINES))
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        self.click_layer("M1")
        dark = self.picture()
        theme.apply(test_gui.APP, "light", persist=False)
        self.finish()
        self.assertNotEqual(self.picture(), dark)
        self.assertEqual(self.picture(), self.expected(None, [self.layer("M1")[1]]))

    def test_fits_the_default_size(self):
        """No label or button is cut at 1200 x 820, and the window can still be 760 x 480."""
        from emirtool.gui import theme
        from emirtool.gui.widgets import ElidedLabel
        tab = self.loaded(F.power_grid())
        self.write("out/xa-NETA_foo.ascii", b"")
        tab.read_btn.click()
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        for name in ("light", "dark"):
            theme.apply(test_gui.APP, name, persist=False)
            test_gui.APP.processEvents()
            self.assertEqual((self.win.width(), self.win.height()), (1200, 820))
            for w in tab.findChildren(QtWidgets.QLabel) + tab.findChildren(QtWidgets.QAbstractButton):
                if w.isVisible() and not isinstance(w, ElidedLabel) and not (
                        isinstance(w, QtWidgets.QLabel) and w.wordWrap()):
                    self.assertGreaterEqual(w.width(), w.minimumSizeHint().width(), w.text())
        self.assertGreater(tab.map.height(), 300)
        self.win.resize(760, 480)
        test_gui.APP.processEvents()
        self.assertEqual((self.win.width(), self.win.height()), (760, 480))
        self.finish()


@unittest.skipIf(A.np is None, "no numpy")
class Partner(Tab):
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
        """Load one file of the pair; partner: the text of the entry, None for the default."""
        pair = F.pair_of(self.EM, self.IRD, ends)
        tab = self.results(NETA_imax=pair.em, NETA_vmax=pair.ird)
        self.choose("NETA", analysis)
        if partner:
            tab.partner.setCurrentIndex(tab.partner.findText(partner))
        tab.load_btn.click()
        self.finish()
        return tab

    def drawn(self, rows, points=(), layers=None, highlight=None):
        """The picture of shapes given as rows of the pair, the last number their level (0: grey), and of points, in the
        view on screen: through a file with x2 and y2 and mapgeom, coloured as expected() does it."""
        from emirtool import mapgeom as G
        rows = [r[2:] for r in rows] + [(r[2], r[3], r[4], r[3], r[4], 1, r[5]) for r in points]
        text = F.ends([(r[0],) + tuple("%.4f" % (v / 1e4) for v in r[1:6]) + (max(1, r[6]),) for r in rows])
        table = A.read(self.write("expected.ascii", text.encode()), "em")
        table.data["level"][:] = [r[6] for r in rows]
        ids = dict((name, i) for i, name in enumerate(table.layers))
        real, self.tab.data = self.tab.data, type("Data", (), {"shapes": G.make_shapes(table)})
        try:
            return self.expected(*(v and [ids[n] for n in v] for v in (layers, highlight)))
        finally:
            self.tab.data = real

    def test_the_list(self):
        """Filled for the selected file; the default follows the kind and the header."""
        ends, plain, ird = F.pair_of(self.EM, self.IRD, True).em, F.pair_of(self.EM, []).em, F.pair_of([], self.IRD).ird
        tab = self.results(NETA_vmax=ird, NETA_acpc=plain, NETA_irms=ends, NETA_iabs=plain, NETB_vmax=ird,
                           NETC_vmax=ird, NETC_iavg=plain, NETC_imax="nothing", NETC_irms="", NETD_imax=plain)
        c = tab.partner
        em, none, drop = " (EM)", "none", "vmax (IR drop)"
        for net, analysis, want, chosen in (
                ("NETA", "vmax", ["irms" + em, "iabs" + em, "acpc" + em, none], "irms" + em),
                ("NETA", "irms", [drop, none], none), ("NETA", "iabs", [drop, none], drop),
                ("NETB", "vmax", [none], none), ("NETD", "imax", [none], none),
                ("NETC", "vmax", ["imax" + em, "irms" + em, "iavg" + em, none], "imax" + em),
                ("NETC", "imax", [drop, none], none)):                    # its header has a fault
            self.choose(net, analysis)
            self.assertEqual(([c.itemText(k) for k in range(c.count())], c.currentText(), c.isEnabled()),
                             (want, chosen, len(want) > 1), (net, analysis))
        self.assertIsNone(tab.data)
        tab.folder.setText(self.path("none"))
        tab.read_btn.click()
        self.assertEqual((c.count(), c.currentText(), c.isEnabled()), (1, none, False))
        tab.folder.setText(self.path("out"))
        tab.read_btn.click()                                              # the first row is selected again
        self.assertEqual(c.currentText(), "irms" + em)

    def test_ir_drop_with_partner(self):
        """The resistors in the colour of their worse end, one without a row in grey, one without a shape as a point."""
        level = {"R1_1": 6, "R1_2": 8, "R1_3": 7, "R1_4": 10, "R1_5": 0}
        shapes = [r[:8] + (level[r[1]],) for r in self.EM]
        for ends in (True, False):                                        # False: also the ends from the IR-drop table
            if not ends:
                shapes[4] = shapes[4][:5] + shapes[4][3:5] + shapes[4][7:]
            tab = self.load_pair("vmax", ends)
            self.assertEqual(tab.partner.currentText(), "imax (EM)")
            full = self.picture()
            self.assertEqual(full, self.drawn(shapes, self.IRD[6:7]))
            for part in ("Partner file xa-NETA_imax.ascii: 4 resistors drawn", "1 resistor without an IR-drop row",
                         "1 IR-drop row without an EM row"):
                self.assertIn(part, tab.state.text())
            self.assertEqual("EM rows without x2 and y2 drawn between" in tab.state.text(), not ends)
            self.assertEqual([(tab.layers.item(k, 1).text(), tab.layers.item(k, 2).text()) for k in range(4)],
                             [("M1", "5"), ("M2", "2"), ("M3", "0"), ("V1", "2")])
            grey = tab.legend.unrated
            self.assertEqual((grey[1].text(), grey[2].text(), grey[2].isVisible()), ("no IR-drop row", "1", True))
            self.click_layer("M1")
            self.assertEqual(self.picture(), self.drawn(shapes, self.IRD[6:7], None, ["M1"]))
            self.assertEqual((grey[2].text(), tab.legend.rows[8].text(), tab.legend.rows[10].text()), ("0", "1", "0"))
            self.click_layer("M3")
            self.assertEqual(self.picture(), self.drawn(shapes, self.IRD[6:7], None, ["M3"]))
            self.click_layer("M3")
            self.click_layer("M3", 0)
            self.assertEqual(self.picture(), self.drawn(shapes, self.IRD[6:7], ["M1", "M2", "V1"]))
            self.assertNotEqual(self.picture(), full)

    def test_em_with_partner(self):
        """Wires between the ends; the resistor without ends is a square at its point."""
        tab = self.load_pair("imax", False)
        self.assertEqual(tab.partner.currentText(), "vmax (IR drop)")
        rows = self.EM[:4] + [self.EM[4][:5] + self.EM[4][3:5] + self.EM[4][7:]]
        self.assertEqual(self.picture(), self.drawn(rows))
        self.assertIn("Partner file xa-NETA_vmax.ascii: 3 EM rows without x2 and y2 drawn between the two ends",
                      tab.state.text())
        self.assertIn("node positions, an approximation of the drawn shape", tab.state.text())
        self.assertIn("2 EM rows drawn as squares at one point: 1 with both ends there, as a via, 1 with none.",
                      tab.state.text())
        self.assertNotIn("not the real shape", tab.state.text())
        self.assertFalse(tab.legend.unrated[2].isVisible())
        self.click_map(70, 10)
        self.assertEqual((tab.at, self.details()["Resistor"][0]), ([1], "R1_2"))

    def test_none(self):
        """The entry none: the maps of the two files alone."""
        tab = self.load_pair("vmax", True, "none")
        self.assertEqual(self.picture(), self.drawn([], self.IRD))
        self.assertIn("the ends of the resistors are drawn as points", tab.state.text())
        self.assertNotIn("artner", tab.state.text())
        tab = self.load_pair("imax", False, "none")
        self.assertEqual(self.picture(), self.drawn([r[:5] + r[3:5] + r[7:] for r in self.EM]))
        self.assertIn("not the real shape", tab.state.text())
        tab = self.load_pair("imax", True)                                     # x2 and y2 in the file: none by itself
        self.assertEqual((tab.partner.currentText(), self.picture()), ("none", self.drawn(self.EM)))
        self.assertNotIn("artner", tab.state.text())
        tab = self.load_pair("imax", True, "vmax (IR drop)")
        self.assertEqual(self.picture(), self.drawn(self.EM))
        self.assertIn("the partner file xa-NETA_vmax.ascii is not needed and was not used", tab.state.text())

    def test_click_and_worst_rows(self):
        tab = self.load_pair("vmax")
        self.click_map(70, 10)                                            # R1_2, away from its ends
        self.assertEqual((tab.at, tab.where.full_text()), ([1, 7], "Row 1 of 2 at this point"))
        self.assertEqual(self.details()["Resistor"][0], "R1_2")
        self.assertEqual(tab.map.mark, (500000, 80000, 900000, 120000))
        tab.next_btn.click()
        self.assertEqual((self.details()["Resistor"][0], tab.map.mark), ("R1_2", (500000, 80000, 900000, 120000)))
        self.click_map(50, 10.5)                                          # four resistors: each with all its rows
        names = []
        for _ in range(8):
            names.append((self.details()["Resistor"][0], self.details()["Level"][0]))
            tab.next_btn.click()
        self.assertEqual(names, [("R1_4", "10"), ("R1_4", "7"), ("R1_2", "8"), ("R1_2", "3"), ("R1_3", "7"),
                                 ("R1_3", "7"), ("R1_1", "6"), ("R1_1", "1")])
        tab.back_btn.click()
        self.assertEqual(self.details()["Resistor"][0], "R1_1")
        self.click_map(80, 50)                                            # grey: no row to show, but a shape
        self.assertEqual((tab.at, tab.where.full_text(), self.details(), tab.map.mark), (
            [], "A resistor of the partner file without an IR-drop row", {}, (100000, 475000, 900000, 525000)))
        self.assertFalse(tab.next_btn.isEnabled() or tab.back_btn.isEnabled())
        self.click_map(80, 30)                                            # nothing
        self.assertEqual((tab.at, tab.where.full_text(), tab.map.mark), ([], "No row at this point", None))
        self.click_layer("M3", 0)                                         # hidden
        self.click_map(80, 50)
        self.assertEqual((tab.where.full_text(), tab.map.mark), ("No row at this point", None))
        self.click_layer("M3", 0)
        self.click_map(20, 30)                                            # the point
        self.assertEqual((tab.at, tab.map.mark), ([6], (200000, 300000, 200001, 300001)))
        for line, box in ((7, (500000, 80000, 900000, 120000)), (0, (470000, 100000, 530000, 600000)),
                          (6, (200000, 300000, 200001, 300001))):
            tab.worst.setCurrentCell(line, 0)
            self.assertEqual((tab.at, tab.map.mark), ([line], box))       # the table is sorted by the drop
            x, y = tab.map.view.pixel((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
            self.assertLess(max(abs(x - tab.map.width() / 2.0), abs(y - tab.map.height() / 2.0)), 1)
        self.finish()

    def test_columns_at_every_size(self):
        """In no column a part covers another one or is cut, from the smallest window on, with all it can show."""
        from emirtool.gui import theme
        tab = self.load_pair("vmax")
        for name in ("foo", "bar", "baz", "qux"):
            self.write("out/xa-NETA_%s.ascii" % name, b"")
        tab.read_btn.click()
        self.click_map(70, 10)
        self.assertEqual(self.details()["Resistor"][0], "R1_2")
        left, below, legend = tab.files.parentWidget(), tab.worst.parentWidget(), tab.legend
        columns = (
            (left, [tab.files, tab.unknown_title, tab.unknown, tab.partner, tab.load_btn, tab.cancel_btn, tab.bar,
                    tab.state, tab.where, tab.back_btn, tab.next_btn, tab.details], 1),        # and a label
            (tab.high.parentWidget(), [tab.title, tab.fit_btn, tab.in_btn, tab.out_btn, tab.high], 1),   # the position
            (tab.high, [tab.map, below], 0), (below, [tab.worst_title, tab.worst], 0),
            (tab.layers.parentWidget(), [tab.layers, tab.all_btn, tab.none_btn, tab.legend_of, tab.legend_page], 3),
            (legend, list(tab.legend.rows.values()) + [tab.legend.other] + list(tab.legend.unrated), 21))
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        seen = {}
        for name in ("light", "dark"):
            theme.apply(test_gui.APP, name, persist=False)
            for size in ((760, 480), (900, 560), (1200, 820)):
                self.win.resize(*size)
                for _ in range(5):
                    test_gui.APP.processEvents()
                self.assertEqual((self.win.width(), self.win.height()), size)
                for column, parts, more in columns:
                    self.no_overlap(column, parts, more, size)
                if tab.fontMetrics().lineSpacing() <= 16 or size[1] > 480:         # else the left column may scroll
                    self.assertEqual(left.parentWidget().rect(), left.geometry())
                self.assertEqual(left.parentWidget().width(), left.width())
                for table in (tab.files, tab.details, tab.worst, tab.layers):      # a whole row at least
                    self.assertGreaterEqual(table.viewport().height(), table.rowHeight(0))
                for text in (tab.unknown, tab.state):                     # a whole line
                    self.assertGreaterEqual(text.edit.viewport().height(), text.edit.fontMetrics().lineSpacing())
                    self.assertTrue(text.rect().contains(text.copy_btn.geometry()))
                self.assertGreaterEqual(tab.map.height(), 0.5 * tab.high.height())
                view, bar = tab.legend_page.viewport(), tab.legend_page.verticalScrollBar()
                self.assertEqual((legend.width(), bar.value()), (view.width(), 0))
                self.assertGreaterEqual(legend.width(), legend.minimumSizeHint().width())
                self.assertGreaterEqual(legend.height(), legend.minimumSizeHint().height())
                self.assertTrue(all(self.in_view(tab.legend.rows[k], view) for k in (10, 9, 8)), size)
                bar.setValue(bar.maximum())                               # the last line can be reached
                self.assertTrue(self.in_view(tab.legend.unrated[2], view), size)
                bar.setValue(0)
                seen[size] = tab.state.height(), tab.unknown.height(), tab.files.height(), bar.maximum()
        most = tab.state.edit.maximumHeight(), tab.unknown.edit.maximumHeight()
        self.assertEqual(seen[1200, 820][:2], most)                       # 7 and 3 lines, as they were made
        self.assertGreaterEqual(most, (7 * 16, 3 * 16))
        self.assertGreater(seen[1200, 820][2], 4 * tab.files.rowHeight(0))
        self.assertEqual(seen[1200, 820][3], 0)                           # the whole legend
        self.assertEqual(below.height(), 150)
        self.finish()

    def test_legend_follows_its_content(self):
        """The line for the resistors without a row comes and goes with the table: no scrolling, no gap, without a new
        size of the window."""
        tab = self.load_pair("vmax")
        page, heights = tab.legend_page, []
        for partner in ("none", "imax (EM)", "none", "imax (EM)"):
            tab.partner.setCurrentIndex(tab.partner.findText(partner))
            tab.load_btn.click()
            self.finish()
            for _ in range(5):
                test_gui.APP.processEvents()
            self.assertEqual((page.verticalScrollBar().maximum(), page.height()), (0, tab.legend.sizeHint().height()))
            heights.append(page.height())
        self.assertEqual(heights[:2], heights[2:])
        self.assertLess(heights[0], heights[1])

    @staticmethod
    def in_view(w, view):
        return view.rect().contains(QtCore.QRect(w.mapTo(view, QtCore.QPoint(0, 0)), w.size()))

    def no_overlap(self, column, parts, more, size):
        """The visible widgets of a column: the parts and `more` others, each whole and beside the others."""
        direct = QtCore.Qt.FindChildOption.FindDirectChildrenOnly
        shown = [w for w in column.findChildren(QtWidgets.QWidget, options=direct)
                 if w.isVisible() and not isinstance(w, QtWidgets.QSplitterHandle)]
        self.assertEqual(([w for w in parts if w not in shown], len(shown)), ([], len(parts) + more), size)
        for k, w in enumerate(shown):
            box = w.geometry()
            self.assertTrue(column.rect().contains(box), (size, w, box))
            self.assertGreaterEqual(box.height(), w.minimumHeight() or w.minimumSizeHint().height(), (size, w))
            if w.hasHeightForWidth():
                self.assertGreaterEqual(box.height(), w.heightForWidth(box.width()), (size, w))
            for other in shown[:k]:
                self.assertFalse(box.intersects(other.geometry()), (size, w, other))

    def test_division_of_map_and_worst_rows(self):
        """Without a drag the lower part has its height back after a small window; a drag of the user is kept."""
        tab = self.load_pair("vmax")

        def lower(*size):
            self.win.resize(*size)
            for _ in range(5):
                test_gui.APP.processEvents()
            return tab.high.sizes()[1]
        first = lower(1200, 820)
        self.assertEqual((first, lower(1200, 1000)), (150, 150))          # more room is for the map
        self.assertLess(lower(760, 480), 100)
        self.assertEqual(lower(1200, 820), first)
        tab.high.moveSplitter(tab.high.height() - 300, 1)
        moved = tab.high.sizes()[1]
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
        tab = self.results(NETA_vmax=F.pair_of([], self.IRD).ird, NETA_imax=F.pair_of(self.EM, []).em)
        from emirtool import mapdata
        real, gate = mapdata.read, threading.Event()

        def read(path, kind, progress, cancel, **args):
            if kind == "em":
                gate.set()
                spin_thread(cancel.is_set)
            return real(path, kind, progress, cancel, **args)
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        tab.load_btn.click()
        self.assertEqual(tab.state.text(), "Loading xa-NETA_vmax.ascii and xa-NETA_imax.ascii…")
        spin(gate.is_set)
        spin(lambda: tab.bar.value() > 0)                                 # the first file is done, the bar is not full
        self.assertLess(tab.bar.value(), 900)
        tab.cancel_btn.click()
        self.finish()
        self.assertEqual((tab.state.text(), tab.data, tab.map.view), ("Cancelled. No table is loaded.", None, None))
        mapdata.read = real
        tab.load_btn.click()
        self.finish()
        self.assertEqual((tab.data.table.rows, tab.data.partner.analysis), (9, "imax"))

    def test_partner_with_a_fault(self):
        pair = F.pair_of(self.EM, self.IRD)
        tab = self.results(NETA_vmax=pair.ird, NETA_imax=pair.em + "R1_6 M1 0.5\n")
        tab.load_btn.click()
        self.finish()
        for part in ("the partner file cannot be used: ", "xa-NETA_imax.ascii, line 11: 3 fields, expected 7",
                     "Set the partner file to 'none'"):
            self.assertIn(part, tab.state.text())
        self.assertTrue(tab.state.edit.property("error"))
        self.assertIsNone(tab.data)
        tab.partner.setCurrentIndex(1)
        tab.load_btn.click()
        self.finish()
        self.assertEqual((tab.data.table.rows, tab.data.partner), (9, None))
        self.assertFalse(tab.state.edit.property("error"))

    def test_the_partner_is_freed(self):
        from emirtool import mapdata
        real, seen = mapdata.read, []

        def read(*args, **more):
            table = real(*args, **more)
            seen.append((table.kind, weakref.ref(table)))
            return table
        mapdata.read = read
        self.addCleanup(setattr, mapdata, "read", real)
        tab = self.load_pair("vmax")
        self.assertEqual([(kind, ref() is None) for kind, ref in seen], [("ird", False), ("em", True)])
        self.assertIs(seen[0][1](), tab.data.table)


def tab_job(m, view):
    from emirtool.mapdata import Job
    return Job(m.shapes, view, None, None, "#000000", "#111111")


class WithoutNumpy(Tab):
    def test_message(self):
        """The tab says why, the others work."""
        old = A.np, A._NO_NUMPY
        A.np, A._NO_NUMPY = None, "ImportError: blocked"
        try:
            tab = self.results()
            self.assertIn("The results need numpy, which cannot be imported in Python", tab.missing.text())
            self.assertIn("ImportError: blocked", tab.missing.text())
            self.assertTrue(tab.missing.isVisible())
            self.assertFalse(tab.body.isEnabled() or tab.load_btn.isEnabled() or tab.last_btn.isEnabled())
            self.assertEqual(tab.folder.text(), "")
            self.win.tabs.setCurrentIndex(0)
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
w.results._fill("out")
w.results.load()
end = time.time() + 20
while (w.results.data is None or w.results.map.busy()) and time.time() < end:
    app.processEvents()
w.results.worst.setCurrentCell(0, 0)
print(w.results.data.table.rows, w.results.details.rowCount(), w.results.map.picture is not None)
w.close()
print(sorted(m for m in sys.modules if m.split(".")[0] in ("ctypes", "_ctypes")))
"""
        p = subprocess.run([sys.executable, "-c", code], cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        rows = F.power_grid().count("\nR")
        self.assertEqual((p.returncode, p.stdout.splitlines()), (0, ["%d 13 True" % rows, "[]"]), p.stderr)


if __name__ == "__main__":
    unittest.main()
