"""The Files tab in the window: offscreen Qt, invented blocks and files. test_editor_tab.py tests the tab by itself; the
base class and its rules are those of test_gui.py: a Qt message, an exception in a slot, a text on stderr or a question
without an answer fails the test."""
import os
import unittest
from unittest import mock

import test_gui
from common import alive, wait_for
from test_gui import GuiBase, spin

from emirtool import blockfiles as F

try:
    from PyQt5 import QtCore, QtGui, QtTest, QtWidgets
    KEY = QtCore.Qt.Key
    CTRL = QtCore.Qt.KeyboardModifier.ControlModifier
except Exception:                                     # setUpModule skips the tests
    pass

RA = b"# setup\ntemp 125\nsource rules.tcl\n  swin 1n 2n\nlast 1\n"
RUN, FILES = 1, 4
OTHER_TABS = (0, 1, 2, 3)


def setUpModule():
    test_gui.setUpModule()


class Tab(GuiBase):
    def setUp(self):
        super(Tab, self).setUp()
        self.ra = self.write("emir_runs/mycell/ra.ratcl", RA)
        self.deck = self.write("emir_runs/blk_b/blk_b_emir.sp", b"* deck\n")

    def tearDown(self):
        if self.win is not None and self.win.isVisible() and self.win.files.has_unsaved():
            self.answers = ["discard"] + (["stop"] if self.win.running else [])
        super(Tab, self).tearDown()
        self.assertEqual(self.answers + self.file_names, [], "a question was not asked")

    def files(self, open_=None, w=None):
        """The window on the Files tab."""
        w = w or self.win or self.ready()
        w.tabs.setCurrentIndex(FILES)
        if open_:
            self.assertTrue(w.files.open_file(open_))
            w.files.tree.select(w.files.tree.files[open_])                # as after a click
        return w.files

    def edited(self, w=None, text="#x\n"):
        """... with an unsaved text at the top of ra.ratcl."""
        t = self.files(self.ra, w)
        t.edit.go(0, 0, 0)
        QtTest.QTest.keyClicks(t.edit, text.rstrip("\n"))
        QtTest.QTest.keyClick(t.edit, KEY.Key_Return)
        self.assertTrue(t.has_unsaved())
        return t

    def in_block(self, **run):
        """The window on the Run tab, with the XA run in the folder of the block: the engineer enters it as the EMIR
        folder. The verification folder is one of its own, so that the paths in the deck are relative."""
        for name in ("xa.cfg", "models.list", "rules.tcl"):
            self.write("emir_runs/mycell/" + name, self.read(name))
        self.extracted()
        for name in ("CDLOUT/mycell.cdl", "mycell.pwr.spf"):
            self.write("verification/" + name, self.read(name))
        self.write("emir_runs/mycell/I0.subckt", self.read("I0.subckt"))
        self.s.extraction.verif_dir = "verification"
        return self.on_run_tab(rundir="emir_runs/mycell", **run)

    def log(self):
        return [x for x in self.win.panel.log.lines() if x.startswith("saved ")]

    def said(self):
        """The text of the tab, which is the one on the status bar."""
        self.assertEqual(self.status(), self.win.files.last_message)
        self.assertEqual(bool(self.win.statusBar().property("error")), self.win.files.last_error)
        return self.status()

    def on_disk(self, path):
        with open(path, "rb") as fh:
            return fh.read()

    def titles(self):
        return [a[0] for a in self.asked]


class Window(Tab):
    def test_tab_and_key(self):
        w = self.ready(cell="")
        self.assertTrue(w.problems)
        self.assertEqual((w.tabs.tabText(FILES), w.tabs.tabToolTip(FILES)), ("Files", "Ctrl+5"))
        w.activateWindow()
        w.prep.table.setFocus()
        QtTest.QTest.keyClick(w.prep.table, KEY.Key_5, CTRL)
        self.assertEqual((w.current(), w.tabs.currentWidget()), ("files", w.files))
        self.assertEqual((w.panel.isVisible(), w.badge.text()), (False, "No problems"))
        QtTest.QTest.keyClick(w.files.tree, KEY.Key_R, CTRL)
        self.assertEqual(w.running, "")
        self.assertNotIn("Not started", self.status())
        w.show_problems()
        w.tabs.setCurrentIndex(0)
        self.assertTrue(w.panel.isVisible() and w.problems)

    def test_ctrl_r_on_a_setup_that_could_run(self):
        w = self.in_block()
        self.assertEqual(w.problems, [])
        t = self.files()
        before = self.status()
        w.activateWindow()
        for start in (lambda: QtTest.QTest.keyClick(t.tree, KEY.Key_R, CTRL), w.run):
            start()
            self.assertEqual((w.running, w.runner, self.status(), self.asked), ("", None, before, []))

    def test_folder_follows_the_work_area_only_on_this_tab(self):
        self.write("area2/emir_runs/blk_c/f", b"1\n")
        w = self.ready()
        with mock.patch.object(F, "scan", side_effect=F.scan) as scan:
            for k in OTHER_TABS:
                w.tabs.setCurrentIndex(k)
                self.type("workdir", self.path("area%d" % (k + 1)))
                w.refresh()
            self.assertEqual((scan.call_count, w.files.root), (0, None))
            self.type("workdir", self.d)
            t = self.files()
            self.assertEqual((scan.call_count, t.root), (1, self.path("emir_runs")))
            self.assertEqual(t.root_label.full_text(), self.path("emir_runs"))
            w.refresh()
            self.assertEqual(scan.call_count, 1)                          # the same folder is not read again
        self.type("workdir", self.path("area2"))
        self.assertEqual(list(t.tree.blocks), ["blk_c"])
        self.type("workdir", "")
        self.assertEqual((t.root, "No folder" in t.empty.text()), (None, True))

    def test_unsaved_text_and_another_work_area(self):
        """Typing and selecting the tab never ask, Rescan does; after Save the tab follows by itself."""
        self.write("area2/emir_runs/blk_c/f", b"1\n")
        w = self.ready()
        t = self.edited()
        old, new = self.path("emir_runs"), self.path("area2", "emir_runs")
        self.type("workdir", self.path("ar"))
        for key in "ea2":                                                 # with a pause after each letter
            QtTest.QTest.keyClicks(self.field("workdir"), key)
            self.settle()
            self.assertEqual((t.root, t.has_unsaved(), self.asked), (old, True, []))
        self.assertEqual(self.said(),
                         "Still showing %s: mycell/ra.ratcl is not saved. Rescan changes to %s." % (old, new))
        w.tabs.setCurrentIndex(0)
        self.files()
        self.assertEqual((t.root, self.asked), (old, []))
        self.answers = ["cancel"]
        t.rescan_btn.click()
        self.assertEqual((self.titles(), t.root, t.has_unsaved()), (["Unsaved changes"], old, True))
        t.save_btn.click()
        self.assertEqual((t.root, self.on_disk(self.ra)), (old, b"#x\n" + RA))
        spin(lambda: t.root == new)                                       # the timer of the window
        self.assertEqual((list(t.tree.blocks), len(self.asked), self.said()),
                         (["blk_c"], 1, "1 block, 1 text file"))

    def test_block_of_the_cell(self):
        w = self.ready()
        t = self.files()
        block = t.tree.blocks["mycell"]
        self.assertTrue(t.tree.currentItem() is block and block.isExpanded())
        self.assertIsNone(t.path)
        self.type("cell", "blk_b")
        self.assertIs(t.tree.currentItem(), t.tree.blocks["blk_b"])
        t.tree.setCurrentItem(block)
        w.refresh()
        self.assertIs(t.tree.currentItem(), block)                        # not moved without a change
        self.type("cell", "blk")                                          # no such block
        self.assertIs(t.tree.currentItem(), block)
        w.tabs.setCurrentIndex(0)
        self.type("cell", "blk_b")
        self.assertIs(t.tree.currentItem(), block)
        self.files()
        self.assertIs(t.tree.currentItem(), t.tree.blocks["blk_b"])

    def test_open_file_stays_selected(self):
        """Also when the tab comes to the front again and the file belongs to another block than the cell."""
        w = self.ready()
        t = self.files(self.deck)
        t.tree.select(t.tree.files[self.deck])
        block = t.tree.blocks["mycell"]
        block.setExpanded(False)
        w.tabs.setCurrentIndex(0)
        self.files()
        self.assertTrue(t.tree.currentItem() is t.tree.files[self.deck] and block.isExpanded())

    def test_status_bar(self):
        """One line: the state of this tab when it is selected, the results of its actions after that."""
        from emirtool.gui.widgets import ElidedLabel
        w = self.ready()
        w.message("a text of another tab", True)
        t = self.files()
        self.assertEqual(self.said(), "2 blocks, 2 text files")
        self.assertTrue(t.open_file(self.ra))
        self.assertEqual(self.said(), "opened mycell/ra.ratcl, %d bytes" % len(RA))
        w.tabs.setCurrentIndex(0)
        w.message("a text of another tab", True)
        self.files()
        self.assertEqual(self.said(), "opened mycell/ra.ratcl, %d bytes" % len(RA))
        self.assertEqual(sorted(x.full_text() for x in t.findChildren(ElidedLabel)),
                         [self.path("emir_runs"), "mycell/ra.ratcl"])
        self.type("workdir", self.path("CDLOUT"))
        self.assertEqual(self.said(), "The folder %s does not exist yet." % self.path("CDLOUT", "emir_runs"))

    def test_the_file_is_checked_when_the_tab_comes_to_the_front(self):
        w = self.ready()
        t = self.files(self.ra)
        w.tabs.setCurrentIndex(0)
        self.write("emir_runs/mycell/ra.ratcl", b"new\n")
        w.refresh()
        self.assertEqual(t.edit.text(), RA.decode())
        self.files()
        self.assertEqual((t.edit.text(), self.said()), ("new\n", "reloaded: changed on disk: mycell/ra.ratcl"))

    def test_themes(self):
        from emirtool.gui import theme
        self.addCleanup(theme.apply, test_gui.APP, "dark", False)
        w = self.ready()
        t = self.files(self.ra)
        seen = []
        for name in ("light", "dark"):
            if theme.colors() is not theme.THEMES[name]:
                w.theme_btn.click()
            test_gui.APP.processEvents()
            colors = theme.colors()
            image = t.edit.grab().toImage()
            y = image.height() - 30                                       # below the last line
            seen.append(tuple(QtGui.QColor(image.pixel(x, y)).name() for x in (3, image.width() // 2)))
            self.assertEqual(seen[-1], (colors["sidebar"].lower(), colors["editor"].lower()), name)
        self.assertNotEqual(*seen)

    def test_fits_the_default_size(self):
        """No label or button is cut at 1200 x 820, and the window can still be 760 x 480."""
        from emirtool.gui.widgets import ElidedLabel
        w = self.ready()
        t = self.edited()
        t.open_find()
        test_gui.APP.processEvents()
        self.assertEqual((w.width(), w.height()), (1200, 820))
        self.assertTrue(t.new_btn.isVisible() and t.rename_btn.isVisible())
        for x in t.findChildren(QtWidgets.QLabel) + t.findChildren(QtWidgets.QAbstractButton):
            if x.isVisible() and not isinstance(x, ElidedLabel) and not (
                    isinstance(x, QtWidgets.QLabel) and x.wordWrap()):
                self.assertGreaterEqual(x.width(), x.minimumSizeHint().width(), x.text())
        w.resize(760, 480)
        test_gui.APP.processEvents()
        self.assertEqual((w.width(), w.height()), (760, 480))
        buttons = (t.new_btn, t.rename_btn, t.rescan_btn)
        for b in buttons:                                                 # whole, side by side and inside the tab
            self.assertGreaterEqual(b.width(), b.minimumSizeHint().width(), b.text())
            self.assertTrue(t.rect().contains(b.geometry()), b.text())
        self.assertEqual([b.x() for b in buttons], sorted(b.x() for b in buttons))
        self.assertLess(t.rename_btn.geometry().right(), t.rescan_btn.x())


class Save(Tab):
    def test_focus_in_the_editor(self):
        """The tab takes the key: one save, one line in the log, and not the save of the window."""
        w = self.ready()
        t = self.edited()
        w.activateWindow()
        t.edit.setFocus()
        with mock.patch.object(F, "write", side_effect=F.write) as write, mock.patch.object(w.setup, "save") as setup:
            QtTest.QTest.keyClick(t.edit, KEY.Key_S, CTRL)
            self.assertEqual((write.call_count, setup.call_count), (1, 0))
        self.assertEqual(self.on_disk(self.ra), b"#x\n" + RA)
        self.assertEqual(self.log(), ["saved %s, %d bytes" % (self.ra, len(RA) + 3)])
        self.assertEqual(self.said(), "saved mycell/ra.ratcl, %d bytes" % (len(RA) + 3))

    def test_focus_in_the_design_block(self):
        w = self.ready()
        t = self.edited()
        w.activateWindow()
        lib = self.field("lib")
        lib.setFocus()
        QtTest.QTest.keyClick(lib, KEY.Key_S, CTRL)
        self.assertEqual((self.on_disk(self.ra), t.has_unsaved(), len(self.log())), (b"#x\n" + RA, False, 1))
        self.assertTrue(os.path.exists(self.setup_path))
        self.assertEqual(self.status(), "Saved: mycell/ra.ratcl and %s" % self.setup_path)
        QtTest.QTest.keyClick(lib, KEY.Key_S, CTRL)                       # nothing modified: the setup only
        self.assertEqual((self.status(), len(self.log())), ("Saved: %s" % self.setup_path, 1))

    def test_file_that_cannot_be_saved(self):
        """The setup is saved, the status bar and the tab say what was not."""
        w = self.ready()
        t = self.edited()
        os.unlink(self.ra)
        self.answers = ["cancel"]
        w.save_now()
        self.assertEqual(self.status(), "Not saved: mycell/ra.ratcl; Saved: %s" % self.setup_path)
        self.assertTrue(w.statusBar().property("error") and t.has_unsaved())
        self.assertEqual((self.log(), os.path.exists(self.ra)), ([], False))

    def test_other_tabs_save_the_setup_only(self):
        w = self.ready()
        t = self.edited()
        w.tabs.setCurrentIndex(0)
        w.save_now()
        self.assertEqual((self.status(), t.has_unsaved(), self.on_disk(self.ra)),
                         ("Saved: %s" % self.setup_path, True, RA))


class Rescan(Tab):
    def test_unsaved_text_stays(self):
        self.ready()
        t = self.edited()
        text = t.edit.text()
        self.write("emir_runs/mycell/stim.vec", b"1\n")
        t.rescan_btn.click()
        self.assertEqual((self.asked, t.edit.text(), t.has_unsaved()), ([], text, True))
        self.assertIn(self.path("emir_runs", "mycell", "stim.vec"), t.tree.files)
        self.write("emir_runs/mycell/ra.ratcl", b"theirs\n")
        self.answers = ["keep"]
        t.rescan_btn.click()
        self.assertEqual((self.titles(), t.edit.text(), t.has_unsaved()), (["Changed on disk"], text, True))


class BeforeARun(Tab):
    QUESTION = ("Unsaved changes", "mycell/ra.ratcl is modified in the tab Files and not saved. The run reads the file "
                                   "on disk.")

    def start(self, key, tab=RUN, answers=()):
        """The Run button with an unsaved ra.ratcl in the EMIR folder."""
        w = self.in_block()
        self.edited(w)
        w.tabs.setCurrentIndex(tab)
        self.answers = [key] + list(answers)
        choices, ask = [], w.ask
        w.ask = lambda title, text, c: (choices.append(c), ask(title, text, c))[1]
        w.run()
        self.assertEqual(self.asked[0], self.QUESTION)
        self.assertEqual(choices[0], [("save", "Save and run"), ("run", "Run without saving"), ("cancel", "Cancel")])
        return w

    def end(self):
        spin(lambda: not self.win.running)
        return self.lines("xa.jsonl")[0]["ratcl"]

    def test_save_and_run(self):
        w = self.start("save")
        self.assertTrue(w.running, self.status())
        self.assertEqual((self.end().encode(), self.on_disk(self.ra)), (b"#x\n" + RA,) * 2)
        self.assertFalse(w.files.has_unsaved())
        self.assertEqual(len(self.log()), 1)

    def test_run_without_saving(self):
        w = self.start("run")
        self.assertTrue(w.running, self.status())
        self.assertEqual((self.end().encode(), self.on_disk(self.ra)), (RA, RA))
        self.assertTrue(w.files.has_unsaved())

    def test_cancel(self):
        for tab in (0, RUN):
            w = self.start("cancel", tab) if tab == 0 else self.win
            if tab == RUN:
                w.tabs.setCurrentIndex(tab)
                self.answers = ["cancel"]
                w.panel.run_btn.click()
            self.assertEqual((w.running, self.status()), ("", "Cancelled: nothing was started"))
        self.assertEqual((self.lines("xa.jsonl"), self.trace(), self.on_disk(self.ra)), ([], [], RA))
        self.assertEqual((w.files.has_unsaved(), len(self.asked)), (True, 2))

    def test_save_fails(self):
        with mock.patch.object(F, "write", side_effect=F.FlowError("no room")):
            w = self.start("save")
        self.assertEqual((w.running, self.status()), ("", "Not started: Not saved: no room"))
        self.assertTrue(w.statusBar().property("error") and w.files.has_unsaved())
        self.assertEqual((self.lines("xa.jsonl"), self.on_disk(self.ra)), ([], RA))

    def test_saved_text_is_validated(self):
        """The text is written before the files are checked: a mistake in it stops the run."""
        w = self.in_block()
        cfg = self.path("emir_runs", "mycell", "xa.cfg")
        t = self.files(cfg)
        t.edit.selectAll()
        QtTest.QTest.keyClicks(t.edit, "# nothing on")
        w.tabs.setCurrentIndex(RUN)
        self.assertEqual(w.problems, [])
        self.answers = ["save"]
        w.run()
        self.assertEqual((w.running, self.on_disk(cfg)), ("", b"# nothing on"))
        self.assertTrue(w.problems and self.status().startswith("Not started: "))

    def test_nothing_modified_no_question(self):
        w = self.in_block()
        self.files(self.ra)
        w.tabs.setCurrentIndex(RUN)
        self.run_to_end()
        self.assertEqual(self.asked, [])


class AfterARun(Tab):
    def running(self):
        """The Files tab with ra.ratcl open during a run of the preprocessing."""
        os.environ["FAKE_XCALIBRE"] = "sleep=0.5"
        w = self.ready()
        self.files(self.ra)
        w.tabs.setCurrentIndex(0)
        w.run()
        self.assertTrue(w.running)
        return w

    def test_on_this_tab(self):
        w = self.running()
        t = self.files()
        self.write("emir_runs/mycell/ra.ratcl", b"swin 3n 4n\n")
        self.assertEqual(t.edit.text(), RA.decode())
        spin(lambda: not w.running)
        self.assertEqual(t.edit.text(), "swin 3n 4n\n")
        self.assertEqual(self.status(), "PREP PASS: 3 of 3 steps ok; reloaded: changed on disk: mycell/ra.ratcl")

    def test_message_of_the_run_stays(self):
        """Selecting the tab leaves it on the status bar, also when the open file is read again; an error does not."""
        w = self.running()
        running = self.status()
        self.assertIn("Running the preprocessing", running)
        t = self.files()
        self.assertEqual(self.status(), running)
        for change in (lambda: self.write("emir_runs/mycell/ra.ratcl", b"new\n"), lambda: os.unlink(self.ra)):
            w.tabs.setCurrentIndex(0)
            change()
            self.files()
            self.assertTrue(w.running)
            if t.last_error:
                self.assertIn("deleted on disk", self.said())
            else:
                self.assertEqual((self.status(), t.edit.text()), (running, "new\n"))
        self.assertTrue(t.last_error)
        spin(lambda: not w.running)
        self.assertTrue(self.status().startswith("PREP PASS"))

    def test_unsaved_text_on_this_tab(self):
        w = self.running()
        t = self.edited(w)
        self.write("emir_runs/mycell/ra.ratcl", b"swin 3n 4n\n")
        self.answers = ["keep"]
        spin(lambda: not w.running)
        self.assertEqual((self.titles(), t.has_unsaved()), (["Changed on disk"], True))

    def test_no_question_on_another_tab(self):
        w = self.running()
        t = self.edited(w)
        w.tabs.setCurrentIndex(0)
        self.write("emir_runs/mycell/ra.ratcl", b"swin 3n 4n\n")
        spin(lambda: not w.running)
        self.assertEqual((self.asked, t.edit.text()), ([], "#x\n" + RA.decode()))
        self.answers = ["reload"]
        self.files()
        self.assertEqual((self.titles(), t.edit.text()), (["Changed on disk"], "swin 3n 4n\n"))

    def test_time_windows_of_the_xa_run(self):
        """The line the run replaces in ra.ratcl is seen in the tab."""
        w = self.in_block(windows=[["3n", "4n"]])
        t = self.files(self.ra)
        w.tabs.setCurrentIndex(RUN)
        w.panel.run_btn.click()
        self.files()
        spin(lambda: not w.running)
        self.assertIn("swin 3n 4n", t.edit.text())
        self.assertEqual((t.edit.text().encode(), t.has_unsaved(), self.asked), (self.on_disk(self.ra), False, []))


class Close(Tab):
    def test_cancel_stops_and_saves_nothing(self):
        os.environ["FAKE_XCALIBRE"] = "sleep=30"
        w = self.ready()
        w.run()
        call = wait_for(self.trace)[0]
        t = self.edited()
        self.type("lib", "other")
        with mock.patch.object(w.setup, "save") as save:
            self.answers = ["cancel"]
            self.assertFalse(w.close())
            self.assertEqual((self.titles(), save.call_count), (["Unsaved changes"], 0))
        self.assertTrue(w.isVisible() and w.running == "prep" and alive(call["pid"]) and w._poll.isActive())
        self.assertEqual((t.edit.text(), self.on_disk(self.ra)), ("#x\n" + RA.decode(), RA))
        self.answers = ["discard", "wait"]                                # Discard, then the window stays after all
        self.assertFalse(w.close())
        self.assertTrue(t.has_unsaved() and alive(call["pid"]))
        self.answers = ["discard", "stop"]
        self.assertTrue(w.close())
        self.assertFalse(alive(call["pid"]))
        self.assertEqual(self.titles()[-2:], ["Unsaved changes", "A run is active"])
        self.assertEqual(self.on_disk(self.ra), RA)

    def test_save(self):
        w = self.ready()
        self.edited()
        w.tabs.setCurrentIndex(0)                                         # asked on every tab
        self.answers = ["save"]
        self.assertTrue(w.close())
        self.assertEqual((w.isVisible(), self.on_disk(self.ra)), (False, b"#x\n" + RA))

    def test_save_fails(self):
        w = self.ready()
        t = self.edited()
        self.answers = ["save"]
        with mock.patch.object(F, "write", side_effect=F.FlowError("no room")):
            self.assertFalse(w.close())
        self.assertTrue(w.isVisible() and t.has_unsaved())

    def test_discard(self):
        w = self.ready()
        self.edited()
        self.answers = ["discard"]
        self.assertTrue(w.close())
        self.assertEqual((w.isVisible(), self.on_disk(self.ra), self.log()), (False, RA, []))

    def test_run_that_ends_during_the_questions(self):
        """After Discard, the end of the run and a new work area ask nothing more about the file."""
        os.environ["FAKE_XCALIBRE"] = "sleep=0.3"
        w = self.ready()
        w.run()
        self.edited()
        self.write("emir_runs/mycell/ra.ratcl", b"swin 3n 4n\n")
        ask = w.ask

        def slow(title, text, choices):
            if title == "A run is active":
                w.closeEvent(QtGui.QCloseEvent())                         # a second close meanwhile
                self.assertTrue(w.isVisible())
                w.setup.extraction.workdir = self.path("CDLOUT")
                w.refresh()
                spin(lambda: not w.running)
            return ask(title, text, choices)
        w.ask = slow
        self.answers = ["discard", "stop"]
        self.assertTrue(w.close())
        self.assertEqual(self.titles(), ["Unsaved changes", "A run is active"])


class NewNames(Tab):
    """New file and Rename in the window."""

    def lines(self):
        return [x for x in self.win.panel.log.lines() if x.startswith(("created ", "renamed ", "saved "))]

    def test_scratch_file_with_keys_log_and_status_bar(self):
        """The steps of the check list in the README."""
        w = self.ready()
        t = self.files()
        w.activateWindow()
        w.prep.table.setFocus()
        self.file_names = ["check.txt", "check2.txt"]
        QtTest.QTest.keyClick(t.tree, KEY.Key_N, CTRL)
        self.assertEqual(self.said(), "created mycell/check.txt")
        self.assertIs(w.focusWidget(), t.edit)
        QtTest.QTest.keyClicks(t.edit, "one line")
        QtTest.QTest.keyClick(t.edit, KEY.Key_S, CTRL)
        self.assertEqual(self.said(), "saved mycell/check.txt, 8 bytes")
        QtTest.QTest.keyClick(t.edit, KEY.Key_F2)
        self.assertEqual(self.said(), "renamed mycell/check.txt to check2.txt")
        old, new = self.path("emir_runs/mycell/check.txt"), self.path("emir_runs/mycell/check2.txt")
        self.assertEqual((new in t.tree.files, old in t.tree.files, self.on_disk(new)), (True, False, b"one line"))
        self.assertEqual(self.lines(), ["created " + old, "saved %s, 8 bytes" % old, "renamed %s to %s" % (old, new)])
        self.assertEqual(self.asked, [])

    def test_keys_only_while_the_tab_is_shown(self):
        w = self.ready()
        self.files(self.ra)
        w.activateWindow()
        for k in OTHER_TABS:
            w.tabs.setCurrentIndex(k)
            for key, mod in ((KEY.Key_N, CTRL), (KEY.Key_F2, QtCore.Qt.KeyboardModifier.NoModifier)):
                QtTest.QTest.keyClick(w.tabs, key, mod)
        self.assertEqual((self.asked_names, self.lines()), ([], []))

    def test_dialog(self):
        """The dialog behind ask_text: field, reason, OK, Esc. exec_ is replaced: nothing waits."""
        from emirtool.gui import mainwindow
        w = self.ready()
        seen = []

        def drive(typed, key):
            def run(dlg):
                dlg.show()
                test_gui.APP.processEvents()
                seen.append((dlg.windowTitle(), dlg.edit.text(), dlg.edit.selectedText(), dlg.error.isVisible(),
                             dlg.error.text(), dlg.ok_btn.text()))
                QtTest.QTest.keyClicks(dlg.edit, typed)
                QtTest.QTest.keyClick(dlg.edit, key)
                self.assertFalse(dlg.isVisible())
                return dlg.result()
            return mock.patch.object(mainwindow, "exec_", run)
        with drive("b.txt", KEY.Key_Return):
            self.assertEqual(w._name_dialog("Rename", "New name:", "a.txt", "", "Rename"), "b.txt")
        with drive("", KEY.Key_Return):
            self.assertEqual(w._name_dialog("New file", "Name:", "", "The name is empty.", "Create"), "")
        with drive("b.txt", KEY.Key_Escape):
            self.assertIsNone(w._name_dialog("Rename", "New name:", "a.txt", "", "Rename"))
        self.assertEqual(seen[:2], [("Rename", "a.txt", "a.txt", False, "", "Rename"),
                                    ("New file", "", "", True, "The name is empty.", "Create")])

    def test_during_the_xa_run(self):
        """The block of the run is the one at its start, also after another cell was entered."""
        os.environ["FAKE_XA"] = "sleep=1"
        w = self.in_block()
        t = self.files(self.ra)
        self.assertTrue(t.rename_btn.isEnabled())
        w.tabs.setCurrentIndex(RUN)
        w.panel.run_btn.click()
        self.assertEqual(w.running, "run", self.status())
        w.setup.run.rundir = "emir_runs/blk_b"
        w.changed()
        self.settle()
        self.files()
        self.assertEqual((t.rename_btn.isEnabled(), t.new_btn.isEnabled()), (False, True))
        self.assertIn("active run works in the block mycell", t.rename_btn.toolTip())
        t.tree.select(t.tree.files[self.deck])
        self.assertTrue(t.rename_btn.isEnabled())
        t.tree.select(t.tree.files[self.ra])
        spin(lambda: not w.running)
        self.assertTrue(t.rename_btn.isEnabled())

    def test_during_the_preprocessing(self):
        os.environ["FAKE_XCALIBRE"] = "sleep=0.5"
        w = self.ready(**{"run.rundir": "emir_runs/{cell}"})
        t = self.files(self.ra)
        w.tabs.setCurrentIndex(0)
        w.run()
        self.assertTrue(w.running, self.status())
        self.files()
        self.assertFalse(t.rename_btn.isEnabled())
        spin(lambda: not w.running)
        self.assertTrue(t.rename_btn.isEnabled())

    def test_setup_does_not_follow(self):
        """A field that names the renamed file keeps its text, and the tab Run reports the missing file."""
        w = self.in_block()
        self.assertEqual(w.problems, [])
        before = repr(w.setup)
        self.files(self.ra)
        self.file_names = ["other.ratcl"]
        self.assertTrue(w.files.rename_file())
        self.assertIn("ra.ratcl", before)
        self.assertEqual(repr(w.setup), before)
        w.tabs.setCurrentIndex(RUN)
        self.assertTrue([p for p in w.problems if "ra.ratcl" in str(p)], w.problems)
        self.assertFalse(w.panel.run_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
