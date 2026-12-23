"""The Waves tab: offscreen Qt and synthetic waveform files (wavefiles.py). The base class and its rules are those of
test_gui.py: a Qt message, an exception in a slot or a text on stderr fails the test."""
import os
import threading
import unittest
from unittest import mock

import test_gui
import wavefiles as F
from common import wait_for
from test_gui import GuiBase, spin

from emirtool import wavefile as W
from emirtool import waves as V
from emirtool.core import FlowError

try:
    from PyQt5 import QtCore, QtGui, QtTest, QtWidgets
except Exception:                                     # setUpModule skips the tests
    pass
try:
    W.need_numpy()
except FlowError:
    pass
RUN, TAB = 1, 2
RUNS = "{mode}/{cell}/{run}"
VDD = "i(vvdd)"


def setUpModule():
    test_gui.setUpModule()


def threads():
    """The threads of the tab. Those of the maps (emirtool-latest) are left out: a change of the theme makes the windows
    that test_results_tab.py left behind draw once more."""
    return [t.name for t in threading.enumerate() if t.name == "emirtool-task"]


class Tab(GuiBase):
    def tearDown(self):
        super(Tab, self).tearDown()
        self.assertEqual(threads(), [])

    def waves(self, data=None, name="xa.out", **run):
        """The window on the Waves tab, with a waveform file of the last run."""
        self.data = F.supply_run() if data is None else data
        self.file_path = self.write("initial/mycell/run001/" + name, self.data.encode())
        w = self.flow(**dict({"output": RUNS, "mode": "initial"}, **run))
        w.tabs.setCurrentIndex(TAB)
        self.tab = w.waves
        return self.tab

    def finish(self):
        spin(lambda: self.tab.task is None)

    def loaded(self, *args, **kw):
        tab = self.waves(*args, **kw)
        tab.load_btn.click()
        self.finish()
        self.assertIsNotNone(tab.data, tab.state.text())
        return tab

    def points(self, name=VDD):
        """The curve as the slow reader sees it."""
        return F.parse(self.data)[next(s.index for s in self.tab.head.signals if s.name == name)]

    def row(self, name):
        t = self.tab.signals
        return next(k for k in range(t.rowCount()) if t.item(k, 1).text() == name)

    def check(self, name, on=True):
        """A click on the box of a signal."""
        t = self.tab.signals
        it = t.item(self.row(name), 0)
        t.scrollToItem(it)
        at = t.visualItemRect(it)
        self.assertNotEqual(it.checkState() == QtCore.Qt.CheckState.Checked, on)
        QtTest.QTest.mouseClick(t.viewport(), QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                QtCore.QPoint(at.left() + 9, at.center().y()))

    def plotted(self):
        return [t.name for t in self.tab.plot.traces]

    def at(self, t):
        """A point of the plot at a time in ns."""
        p = self.tab.plot
        return QtCore.QPoint(int(round(p.x_of(t))), p.height() // 2)

    def drag(self, t1, t2, key=None, button=None, steps=4):
        p, key = self.tab.plot, key or QtCore.Qt.KeyboardModifier.NoModifier
        button = button or QtCore.Qt.MouseButton.LeftButton
        a, b = self.at(t1), self.at(t2)
        QtTest.QTest.mousePress(p, button, key, a)
        for k in range(1, steps + 1):
            here = a + (b - a) * (k / float(steps))
            ev = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, QtCore.QPointF(here), QtCore.Qt.MouseButton.NoButton,
                                   button, key)
            test_gui.APP.sendEvent(p, ev)
        QtTest.QTest.mouseRelease(p, button, key, b)

    def values(self, name=VDD):
        """The row of a signal in the table below the plot, as numbers."""
        t = self.tab.values
        k = next(k for k in range(t.rowCount()) if t.item(k, 0).text() == name)
        return [float(t.item(k, c).toolTip()) if t.item(k, c).toolTip() else None for c in range(1, 7)]


@unittest.skipIf(W.np is None, "no numpy")
class Loading(Tab):
    def test_from_the_box_to_the_window(self):
        """What the engineer does: box on, initial run, tab Waves, Load, Peak, two cursors, Add window."""
        w = self.on_run_tab(mode="initial", output=RUNS)
        box = self.field("run.wave_text")
        self.assertFalse(box.isChecked())
        self.assertNotIn("set_waveform_option", w.run_tab.deck.text())
        box.click()
        self.settle()
        self.assertTrue(w.setup.run.wave_text)
        self.assertIn('.option xa_cmd="set_waveform_option -format out"', w.run_tab.deck.text())
        w.panel.run_btn.click()
        spin(lambda: not w.running)
        self.assertTrue(w.statusBar().currentMessage().startswith("RUN PASS"))
        w.tabs.setCurrentIndex(TAB)
        tab = self.tab = w.waves
        folder = self.path("initial/mycell/run001")
        self.assertEqual((tab.folder.text(), tab.table.rowCount(), tab.table.item(0, 0).text()), (folder, 1, "xa.out"))
        self.assertFalse(w.panel.isVisible())
        tab.load_btn.click()
        self.finish()
        self.assertEqual(self.plotted(), ["i(vvss)", VDD, "isub(xi0.vdd)"])
        self.assertIn("Time in ns, from the stop time of the run, 2.5u.", tab.state.text())
        self.assertIn("Supply currents found: i(vvss), i(vvdd), isub(xi0.vdd).", tab.state.text())
        self.assertFalse(tab.state.edit.property("error"))
        tab.values.setCurrentCell(1, 0)
        tab.peak_btn.click()
        self.assertAlmostEqual(tab.plot.cursors[0], 1700)
        self.drag(1640, 1760)
        tab.window_btn.click()
        [[a, b]] = w.setup.run.windows
        unit = (tab.plot.view[1] - tab.plot.view[0]) / tab.plot._area()[1]        # ns per pixel
        self.assertAlmostEqual(float(V.core.spice_number(a)) * 1e9, 1640, delta=unit)
        self.assertAlmostEqual(float(V.core.spice_number(b)) * 1e9, 1760, delta=unit)
        self.assertEqual(w.statusBar().currentMessage(), "Time windows on the tab Run: row 1 added, %s to %s" % (a, b))
        t = w.run_tab.windows.table
        self.assertEqual((t.rowCount(), t.item(0, 0).text(), t.item(0, 1).text()), (1, a, b))
        w.save()
        from emirtool.setup import Setup
        self.assertEqual(Setup.load(self.setup_path).run.windows, [[a, b]])

    def test_no_file(self):
        w = self.flow(output=RUNS)
        w.tabs.setCurrentIndex(TAB)
        tab = self.tab = w.waves
        self.assertIn("No waveform folder: there is no run folder", tab.state.text())
        self.assertEqual([b.isEnabled() for b in (tab.load_btn, tab.plot_btn, tab.check_btn, tab.shape_btn, tab.peak_btn,
                                                  tab.window_btn, tab.cancel_btn)], [False] * 7)
        self.write("initial/mycell/run001/xa.fsdb", b"\0")
        tab.last_btn.click()
        self.assertIn("Check the box Text waveform file on the tab Run", tab.state.text())
        self.assertTrue(tab.state.edit.property("error"))
        tab.folder.setText(self.path("none"))
        QtTest.QTest.keyClick(tab.folder, QtCore.Qt.Key.Key_Return)
        self.assertIn("cannot be read", tab.state.text())
        tab.folder.setText("")
        tab.read_btn.click()
        self.assertIn("The waveform folder is empty", tab.state.text())
        self.write("w/a.out.1", b"x")
        self.write("w/a.out", b"x")
        self.file = self.path("w")
        tab.browse_btn.click()
        self.assertEqual((tab.folder.text(), tab.table.rowCount()), (self.path("w"), 2))
        self.assertIn("The parts of a split file are not put together", tab.state.text())

    def test_wrong_file(self):
        """An error names file and line; the plot of the file before stays."""
        tab = self.loaded()
        for data, text in (("TIME v(a)\n", "line 1: a line that is not known"),
                           (F.supply_run() + "9 9\n", "the index 9 is not declared in the header")):
            self.write("initial/mycell/run002/xa.out", data.encode())
            tab.last_btn.click()
            tab.load_btn.click()
            self.finish()
            self.assertIn(text, tab.state.text())
            self.assertTrue(tab.state.edit.property("error"))
            self.assertIn("waveforms not read", self.win.statusBar().currentMessage())
            self.assertEqual((tab.data.path, len(self.plotted())), (self.file_path, 3))

    def test_cancel_keeps_the_plot(self):
        tab = self.loaded()
        tab.plot.set_cursor(0, 700)
        old, view, seen = tab.data, tab.plot.view, threading.Event()
        self.check("v(clk)")

        def slow(path, indices, progress, cancel, chunk=0):
            progress(1, 2)
            seen.set()
            wait_for(cancel.is_set)
            raise W.Cancelled("")
        with mock.patch.object(W, "read", slow):
            tab.plot_btn.click()
            spin(seen.is_set)
            spin(lambda: tab.bar.value() == 500)
            self.assertTrue(tab.cancel_btn.isEnabled())
            self.assertFalse(tab.check_btn.isEnabled())
            tab.cancel_btn.click()
            self.finish()
        self.assertIs(tab.data, old)
        self.assertEqual((tab.plot.view, tab.plot.cursors[0], len(self.plotted())), (view, 700, 3))
        self.assertEqual(tab.state.text(), "Cancelled. The plot still shows xa.out.")
        tab.plot_btn.click()
        self.finish()
        self.assertEqual((len(self.plotted()), tab.plot.cursors[0]), (4, 700))

    def test_second_load_replaces_the_first(self):
        tab = self.loaded()
        real, first = W.read, []

        def slow(path, indices, progress, cancel, chunk=W.CHUNK):
            if not first:
                first.append(cancel)
                wait_for(cancel.is_set)
                raise W.Cancelled("")
            return real(path, indices, progress, cancel)
        self.write("initial/mycell/run002/xa.out", F.supply_run(step=10).encode())
        with mock.patch.object(W, "read", slow):
            self.check("v(clk)")
            tab.plot_btn.click()
            spin(lambda: bool(first))
            tab.last_btn.click()
            tab.load_btn.click()
            self.finish()
        self.assertTrue(first[0].is_set())
        self.assertEqual((tab.data.path, tab.data.waves.times), (self.path("initial/mycell/run002/xa.out"), 251))
        spin(lambda: not threads())

    def test_close_while_reading(self):
        tab, seen = self.loaded(), threading.Event()

        def slow(path, indices, progress, cancel, chunk=0):
            seen.set()
            wait_for(cancel.is_set)
            raise W.Cancelled("")
        with mock.patch.object(W, "read", slow):
            self.check("v(clk)")
            tab.plot_btn.click()
            spin(seen.is_set)
            self.win.close()
        self.assertEqual(threads(), [])

    def test_check_and_describe(self):
        tab = self.waves()
        tab.check_btn.click()
        self.finish()
        (title, text) = self.shown[-1]
        self.assertEqual(title, "Check of the waveform file")
        self.assertIn("pass on the text of Describe file and the name of the failed check with its line number, not the "
                      "FAIL line itself", self.notes[-1])
        self.assertTrue(text.split("\n")[-1].startswith("WAVES PASS: 3 voltages and 3 currents"), text)
        self.assertEqual(self.win.statusBar().currentMessage(), text.split("\n")[-1])
        self.assertIn(text.split("\n")[-1], self.win.panel.log.lines())
        tab.shape_btn.click()
        (title, text) = self.shown[-1]
        self.assertEqual(title, "Shape of the waveform file")
        self.assertIn(self.notes[-1], text.split("\n")[0])
        self.assertIn("6 x keyword .index + text + integer + letter", text)
        self.assertNotIn("vdd", text)
        self.write("initial/mycell/run001/xa.out", F.supply_run(1200).encode())
        tab.read_btn.click()
        tab.check_btn.click()
        self.finish()
        self.assertTrue(tab.state.text().startswith("WAVES FAIL: "))
        self.assertTrue(self.win.statusBar().property("error"))

    def test_without_numpy(self):
        with mock.patch.object(W, "need_numpy", side_effect=FlowError("the waveforms need numpy, which ...")):
            tab = self.waves()
        self.assertEqual((tab.missing.isVisible(), tab.missing.text(), tab.body.isEnabled()), (
            True, "The waveforms need numpy, which ....", False))


@unittest.skipIf(W.np is None, "no numpy")
class Signals(Tab):
    def names(self):
        t = self.tab.signals
        return [t.item(k, 1).text() for k in range(t.rowCount())]

    def test_filter(self):
        tab = self.loaded(F.supply_run(extra=["v(n%d)" % k for k in range(700)]))
        chosen = ["i(vvss)", VDD, "isub(xi0.vdd)"]
        self.assertEqual((self.names()[:3], len(self.names())), (chosen, 500))
        self.assertEqual(tab.count.text(), "706 signals, the first 500 are shown")
        for text, more, fit in (("N69?)", ["v(n69%d)" % k for k in range(10)], 10), ("n699", ["v(n699)"], 1),
                                ("i(v*", [], 2), ("*clk*", ["v(clk)"], 1), ("nothing", [], 0)):
            tab.filter.clear()
            QtTest.QTest.keyClicks(tab.filter, text if "*" in text or "?" not in text else "*" + text)
            self.assertEqual(self.names(), chosen + more, text)
            self.assertEqual(tab.count.text(), "%d of 706 signals fit" % fit)

    def test_check_and_uncheck(self):
        tab = self.loaded()
        colors = dict((t.name, t.color) for t in tab.plot.traces)
        self.check("i(vvss)", False)                                       # at once
        self.assertEqual(self.plotted(), [VDD, "isub(xi0.vdd)"])
        self.assertEqual(dict((t.name, t.color) for t in tab.plot.traces), dict(
            (n, c) for n, c in colors.items() if n != "i(vvss)"))          # the others keep their colours
        self.check("i(vvss)")                                              # it is still in memory
        self.assertEqual(len(self.plotted()), 3)
        with mock.patch.object(W, "read", side_effect=AssertionError):     # v(vdd) was read for the check of the unit
            self.check("v(vdd)")
            self.assertEqual((len(self.plotted()), tab.task), (4, None))
        self.check("v(clk)")
        self.assertNotIn("v(clk)", self.plotted())
        tab.plot_btn.click()
        self.finish()
        self.assertEqual(self.plotted()[-1], "v(clk)")
        self.assertEqual([k for k, _ in tab.plot.panels()], ["i", "v"])
        for name in list(self.plotted()):
            self.check(name, False)
        self.assertEqual((self.plotted(), tab.plot_btn.isEnabled(), tab.plot.view), ([], False, None))

    def test_at_most_eight(self):
        tab = self.loaded(F.supply_run(extra=["v(n%d)" % k for k in range(8)]))
        for k in range(5):
            self.check("v(n%d)" % k)
        box = tab.signals.item(self.row("v(n7)"), 0)
        box.setCheckState(QtCore.Qt.CheckState.Checked)
        self.assertEqual((box.checkState(), len(tab.chosen)), (QtCore.Qt.CheckState.Unchecked, 8))
        self.assertIn("At most 8 signals", self.win.statusBar().currentMessage())
        self.assertEqual(sorted(tab.chosen.values()), list(range(8)))

    def test_no_supply_current(self):
        tab = self.waves(F.supply_run().replace("vdd", "x1").replace("vss", "x2"))
        tab.load_btn.click()
        self.finish()
        self.assertIsNone(tab.data)
        self.assertIn("none of them the current of a supply of the setup", tab.state.text())
        self.check("i(vx1)")
        tab.plot_btn.click()
        self.finish()
        self.assertEqual(self.plotted(), ["i(vx1)"])


@unittest.skipIf(W.np is None, "no numpy")
class Cursors(Tab):
    def compare(self, name=VDD):
        """The table against the slow calculation at the cursors."""
        a, b = self.tab.plot.cursors
        points = self.points(name)
        want = [F.value(points, a), F.value(points, b)] + list(F.stats(points, min(a, b), max(a, b)))
        for x, y in zip(want, self.values(name)):
            self.assertAlmostEqual(x, y, delta=1e-8)

    def test_click_and_drag(self):
        tab = self.loaded()
        p, left = tab.plot, QtCore.Qt.MouseButton.LeftButton
        unit = 2500.0 / p._area()[1]
        self.assertEqual((p.cursors, tab.window_btn.isEnabled()), ([None, None], False))
        self.assertEqual(self.values(), [None] * 6)
        QtTest.QTest.mouseClick(p, left, QtCore.Qt.KeyboardModifier.NoModifier, self.at(600))
        self.assertAlmostEqual(p.cursors[0], 600, delta=unit)
        self.assertEqual((p.cursors[1], self.values()[1:]), (None, [None] * 5))
        QtTest.QTest.mouseClick(p, left, QtCore.Qt.KeyboardModifier.NoModifier, self.at(1000))
        self.assertAlmostEqual(p.cursors[1], 1000, delta=unit)
        self.compare()
        self.compare("isub(xi0.vdd)")
        QtTest.QTest.mouseClick(p, left, QtCore.Qt.KeyboardModifier.NoModifier, self.at(700))      # the nearer one
        self.assertAlmostEqual(p.cursors[0], 700, delta=unit)
        self.drag(p.cursors[1], 550)                                       # grabbed and moved past the other one
        self.assertAlmostEqual(p.cursors[1], 550, delta=unit)
        self.compare()
        self.assertIn("t2 − t1 = -", tab.times.full_text())
        self.drag(1650, 1750)                                              # both
        self.assertAlmostEqual(p.cursors[0], 1650, delta=unit)
        self.assertAlmostEqual(p.cursors[1], 1750, delta=unit)
        self.compare()
        self.drag(1700, 9000)                                              # not beyond the file
        self.assertEqual(p.cursors[1], 2500)

    def test_zoom_and_pan(self):
        tab = self.loaded()
        p = tab.plot
        self.drag(500, 700, QtCore.Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(p.cursors, [None, None])
        self.assertAlmostEqual(p.view[0], 500, delta=5)
        self.assertAlmostEqual(p.view[1], 700, delta=5)
        a, b = p.view
        self.drag(600, 650, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertAlmostEqual(p.view[0], a - 50, delta=2)
        self.assertAlmostEqual(p.view[1] - p.view[0], b - a, places=6)
        self.drag(600, 550, button=QtCore.Qt.MouseButton.MiddleButton)
        self.assertAlmostEqual(p.view[0], a, delta=2)
        x = p.x_of(600)
        wheel = QtGui.QWheelEvent(QtCore.QPointF(x, 50), QtCore.QPointF(x, 50), QtCore.QPoint(), QtCore.QPoint(0, 120),
                                  QtCore.Qt.MouseButton.NoButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                  QtCore.Qt.ScrollPhase.NoScrollPhase, False)
        test_gui.APP.sendEvent(p, wheel)
        self.assertAlmostEqual(p.view[1] - p.view[0], (b - a) / 1.25, places=6)
        self.assertAlmostEqual(p.x_of(600), x, places=6)                   # the time below the pointer stays
        for _ in range(200):
            p.zoom(0.5)
        self.assertGreater(p.view[1], p.view[0])
        p.grab()
        p.setFocus()
        QtTest.QTest.keyClick(p, QtCore.Qt.Key.Key_F)
        self.assertEqual(p.view, (0, 2500))
        tab.in_btn.click()
        self.assertAlmostEqual(p.view[1] - p.view[0], 2500 / 1.5)
        tab.out_btn.click()
        tab.out_btn.click()
        self.assertEqual(p.view, (0, 2500))

    def test_peak_in_view(self):
        """The larger peak of the whole transient, the smaller one when only that is in view."""
        tab = self.loaded()
        tab.values.setCurrentCell(1, 0)
        tab.peak_btn.click()
        self.assertAlmostEqual(tab.plot.cursors[0], 1700)
        self.assertAlmostEqual(self.values()[0], -0.14)
        self.assertIn("Peak of i(vvdd): -0.14 (unit not confirmed) at 1.7us", self.win.statusBar().currentMessage())
        tab.plot._show(400, 900)
        tab.peak_btn.click()
        self.assertAlmostEqual(tab.plot.cursors[0], 600)

    def test_units_of_the_table(self):
        """mV in the file, V in the table."""
        tab = self.loaded(F.supply_run(volt=1e-3))
        self.check("v(vdd)")
        tab.plot.set_cursor(0, 100)
        self.assertAlmostEqual(self.values("v(vdd)")[0], 0.9)
        self.assertEqual(tab.plot.axis_title("v"), "voltage (V)")
        self.assertIn("unit not confirmed", tab.plot.axis_title("i"))


@unittest.skipIf(W.np is None, "no numpy")
class Window(Tab):
    def test_rows(self):
        """The table keeps its rows; a cell that is being edited there is taken over first."""
        tab, w = self.loaded(windows=[["100n", "200n"]], mode="initial"), self.win
        tab.plot.set_cursor(0, 660)
        tab.plot.set_cursor(1, 540)
        tab.window_btn.click()
        self.assertEqual(w.setup.run.windows, [["100n", "200n"], ["540n", "660n"]])
        tab.window_btn.click()
        self.assertIn("540n 660n is there already, as row 2", w.statusBar().currentMessage())
        w.tabs.setCurrentIndex(RUN)
        t = w.run_tab.windows.table
        self.assertEqual([t.item(1, c).text() for c in (0, 1)], ["540n", "660n"])
        w.setup.apply({"run.mode": "emir"})
        w.binder.load("run.mode")
        w.refresh()
        t.editItem(t.item(0, 1))
        t.editors()[0].setText("210n")
        tab.plot.set_cursor(0, 1640)
        tab.plot.set_cursor(1, 1760)
        tab.add_window()
        self.assertEqual(w.setup.run.windows, [["100n", "210n"], ["540n", "660n"], ["1.64u", "1.76u"]])
        self.assertEqual(t.rowCount(), 3)

    def test_overlap_is_said(self):
        tab = self.loaded(windows=[["500n", "600n"]])
        tab.plot.set_cursor(0, 540)
        tab.plot.set_cursor(1, 660)
        tab.window_btn.click()
        self.assertEqual(self.win.statusBar().currentMessage(), "Time windows on the tab Run: row 2 added, 540n to 660n; "
                                                                "row 2 starts before the end of an earlier one")

    def test_refused_without_a_time_unit(self):
        tab = self.loaded(F.supply_run(1200))                              # ends before the stop time
        self.assertIn("Time unit not confirmed: no time window can be added.", tab.state.text())
        self.assertTrue(tab.state.edit.property("error"))
        self.assertIn("units of the file", tab.plot.time_axis()[1])
        tab.plot.set_cursor(0, 300)
        tab.plot.set_cursor(1, 400)
        self.assertIn("t1 = 300 units of the file", tab.times.full_text())
        tab.window_btn.click()
        self.assertEqual(self.win.setup.run.windows, [])
        message = self.win.statusBar().currentMessage()
        self.assertTrue(message.startswith("window not added: the time unit of the file is not confirmed"), message)
        self.assertTrue(self.win.statusBar().property("error"))

    def test_refused_at_one_time(self):
        tab = self.loaded()
        tab.plot.set_cursor(0, 300)
        tab.plot.set_cursor(1, 300)
        tab.window_btn.click()
        self.assertEqual(self.win.setup.run.windows, [])
        self.assertIn("both cursors stand at the same time", self.win.statusBar().currentMessage())


@unittest.skipIf(W.np is None, "no numpy")
class Picture(Tab):
    def pixels(self, place):
        """{(x, y)} of the pixels in the colour of a trace, inside the panel of the currents."""
        from emirtool.gui import plotwidget
        p = self.tab.plot
        image = p.grab().toImage().convertToFormat(QtGui.QImage.Format.Format_RGB32)
        want, box = QtGui.QColor(plotwidget.color(place)).rgb(), p.panels()[0][1]
        return [(x, y) for x in range(box.left() + 1, box.right()) for y in range(box.top() + 1, box.bottom())
                if image.pixel(x, y) == want]

    def test_spike_is_on_the_screen(self):
        """One point among 100,000 at 50 times the level around it: its column is drawn up to it at every zoom."""
        n, at = 100000, 61234
        body = "".join("%d\n2 %d\n" % (k, 1000000 if k == at else 20000 * (k % 2)) for k in range(n + 1))
        tab = self.loaded(F.text([("v(vdd)", 1, "v"), (VDD, 2, "i")], [], time="0.025") + body)
        p = tab.plot
        self.assertEqual(tab.data.units.time_name, "ns")
        for wide in (n, n // 3, 5000, 1500):
            p._show(0.025 * (at - wide * 0.37), 0.025 * (at + wide * 0.63))
            box, drawn = p.panels()[0][1], self.pixels(0)
            low, high = p.columns(p.traces[0])
            x = box.left() + int(high.argmax())
            self.assertAlmostEqual(x, p.x_of(0.025 * at), delta=1.5)
            top = min(y for a, y in drawn if a == x)
            self.assertLess(top, box.top() + 0.1 * box.height(), wide)     # the peak, 6 % below the border
            others = [y for a, y in drawn if abs(a - x) > 3]
            self.assertGreater(min(others), box.top() + 0.8 * box.height(), wide)
            self.assertEqual(max(high), 1.0)

    def test_themes_and_sizes(self):
        """No Qt message at any size, nothing covered or cut, two panels, both themes."""
        from emirtool.gui import theme
        tab = self.loaded()
        self.check("v(vdd)")
        tab.plot.set_cursor(0, 540)
        tab.plot.set_cursor(1, 660)
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        left, below = tab.table.parentWidget(), tab.values.parentWidget()
        columns = ((left, [tab.table, tab.load_btn, tab.cancel_btn, tab.bar, tab.state, tab.filter, tab.plot_btn,
                           tab.signals, tab.count], 1),
                   (tab.high.parentWidget(), [tab.title, tab.mouse, tab.fit_btn, tab.in_btn, tab.out_btn, tab.high], 0),
                   (tab.high, [tab.plot, below], 0), (below, [tab.times, tab.peak_btn, tab.window_btn, tab.values], 0),
                   (tab.body, [tab.folder, tab.browse_btn, tab.last_btn, tab.read_btn, tab.check_btn, tab.shape_btn,
                               tab.split], 1))
        for name in ("light", "dark"):
            theme.apply(test_gui.APP, name, persist=False)
            for size in ((760, 480), (1200, 820), (1600, 1000)):
                self.win.resize(*size)
                for _ in range(5):
                    test_gui.APP.processEvents()
                self.assertEqual((self.win.width(), self.win.height()), size)
                for column, parts, more in columns:
                    self.no_overlap(column, parts, more, size)
                self.assertEqual(left.parentWidget().width(), left.width())
                for table in (tab.table, tab.signals, tab.values):         # a whole row at least
                    self.assertGreaterEqual(table.viewport().height(), table.rowHeight(0))
                self.assertGreaterEqual(tab.plot.height(), 0.5 * tab.high.height())
                panels = [box for _, box in tab.plot.panels()]
                self.assertEqual(len(panels), 2)
                self.assertFalse(panels[0].intersects(panels[1]))
                self.assertTrue(all(tab.plot.rect().contains(box) and box.height() >= 20 for box in panels), size)
                self.assertGreater(len(self.pixels(1)), 20)                # drawn in the colour of this theme
        self.assertGreaterEqual(tab.values.columnWidth(0), 60)

    def no_overlap(self, column, parts, more, size):
        direct = QtCore.Qt.FindChildOption.FindDirectChildrenOnly
        shown = [w for w in column.findChildren(QtWidgets.QWidget, options=direct)
                 if w.isVisible() and not isinstance(w, QtWidgets.QSplitterHandle)]
        self.assertEqual(([w for w in parts if w not in shown], len(shown)), ([], len(parts) + more), size)
        for k, w in enumerate(shown):
            box = w.geometry()
            self.assertTrue(column.rect().contains(box), (size, w, box))
            self.assertGreaterEqual(box.height(), w.minimumHeight() or w.minimumSizeHint().height(), (size, w))
            for other in shown[:k]:
                self.assertFalse(box.intersects(other.geometry()), (size, w, other))

    def test_colours(self):
        """Every colour of the signals stands out from the background of its theme, and none occurs twice."""
        from emirtool.gui import plotwidget, theme

        def light(color):
            c = [int(color[k:k + 2], 16) / 255.0 for k in (1, 3, 5)]
            c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        for k, name in enumerate(("light", "dark")):
            ground = light(theme.THEMES[name]["editor"])
            colors = [pair[k] for pair in plotwidget.SERIES]
            self.assertEqual(len(set(colors)), 8)
            for color in colors:
                high, low = max(light(color), ground) + 0.05, min(light(color), ground) + 0.05
                self.assertGreaterEqual(high / low, 2.0, (name, color))

    def test_ticks(self):
        from emirtool.gui.plotwidget import number, ticks
        self.assertEqual(ticks(0, 2.5, 5), ([0, 0.5, 1.0, 1.5, 2.0, 2.5], 0.5))
        self.assertEqual(ticks(3, 3, 5)[0], [3])
        self.assertEqual([number(v, 0.05) for v in ticks(-0.1, 0.1, 4)[0]], ["-0.1", "-0.05", "0", "0.05", "0.1"])
        self.assertEqual([number(v, 0.001) for v in (1.234, 1.2, 10.0)], ["1.234", "1.2", "10"])
        for low, high in ((-1e-9, 3e-9), (1e6, 1.0001e6), (-7, 1234)):
            found, step = ticks(low, high, 6)
            self.assertTrue(1 <= len(found) <= 7 and all(low - step * 1e-6 <= v <= high + step * 1e-6 for v in found))
            self.assertEqual(len(set(number(v, step) for v in found)), len(found))


if __name__ == "__main__":
    unittest.main()
