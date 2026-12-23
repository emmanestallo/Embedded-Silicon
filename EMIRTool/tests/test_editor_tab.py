"""The tab with the text files of the block folders: offscreen Qt, invented files. The base class and its rules are
those of test_gui.py: a Qt message, an exception in a slot or a text on stderr fails the test."""
import os
import stat
import sys
import unittest

import test_gui
from test_gui import GuiBase

from emirtool import blockfiles as F

try:
    from PyQt5 import QtCore, QtGui, QtTest, QtWidgets
    KEY = QtCore.Qt.Key
    CTRL, SHIFT = QtCore.Qt.KeyboardModifier.ControlModifier, QtCore.Qt.KeyboardModifier.ShiftModifier
except Exception:                                     # setUpModule skips the tests
    pass

RA = b"# setup\nalpha 1\n\tbeta 2\ngamma 3\n"
ROOT_USER = hasattr(os, "geteuid") and os.geteuid() == 0


def setUpModule():
    test_gui.setUpModule()


class Services(object):
    """What the tab needs of the window: answers in order, the questions are kept."""

    def __init__(self, case):
        self.case, self.answers, self.asked, self.during = case, [], [], None
        self.names, self.named = [], []           # answers to ask_text and (title, text, value, error) of its calls

    def ask(self, title, text, choices):
        self.asked.append((title, text))
        if self.during:
            self.during()
        key = self.answers.pop(0)
        self.case.assertIn(key, [k for k, _ in choices])
        return key


    def ask_text(self, title, text, value, error, ok):
        self.named.append((title, text, value, error))
        if self.during:
            self.during()
        name = self.names.pop(0)
        return name() if callable(name) else name


class Tab(GuiBase):
    def setUp(self):
        super(Tab, self).setUp()
        self.ra = self.write("emir_runs/blk_a/ra.ratcl", RA)
        self.cfg = self.write("emir_runs/blk_a/xa.cfg", b"option 1\n")
        self.deck = self.write("emir_runs/blk_b/blk_b_emir.sp", b"* deck\r\n.end\r\n")
        self.write("emir_runs/blk_a/core.bin", b"\0")
        self.write("emir_runs/blk_a/out/big.log", b"x\n")
        self.window = None

    def tearDown(self):
        if self.window is not None:
            self.assertEqual(self.services.answers + self.services.names, [], "a question was not asked")
            self.window.close()
            self.window.deleteLater()
            test_gui.APP.sendPostedEvents(None, 0)
            test_gui.APP.processEvents()
        super(Tab, self).tearDown()

    def tab(self, open_=None, root="emir_runs"):
        """The tab in a window that has a Ctrl+S of its own, as the main window."""
        from emirtool.gui.editor_tab import EditorTab
        from emirtool.gui.widgets import shortcut
        self.services = Services(self)
        self.window = QtWidgets.QMainWindow()
        self.t = EditorTab(self.services)
        self.window.setCentralWidget(self.t)
        self.window_saves = []
        shortcut("Ctrl+S", self.window, lambda: self.window_saves.append(1))
        self.window.resize(1000, 600)
        self.window.show()
        test_gui.APP.processEvents()
        if root:
            self.t.set_root(self.path(root))
        if open_:
            self.click(open_)
            self.assertEqual(self.t.path, open_)
        return self.t

    def click(self, path):
        """A click on the file in the tree."""
        tree, item = self.t.tree, self.t.tree.files[path]
        item.parent().setExpanded(True)
        QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.MouseButton.LeftButton,
                                pos=tree.visualItemRect(item).center())

    def type(self, text):
        QtTest.QTest.keyClicks(self.t.edit, text)

    def selected(self):
        return self.t.tree.currentItem().data(0, QtCore.Qt.ItemDataRole.UserRole)

    def said(self):
        return self.t.last_message

    def on_disk(self, path):
        with open(path, "rb") as fh:
            return fh.read()


class Tree(Tab):
    def test_content(self):
        t = self.tab()
        tops = [t.tree.topLevelItem(k) for k in range(t.tree.topLevelItemCount())]
        self.assertEqual([it.text(0) for it in tops], ["blk_a (2)", "blk_b (1)"])
        self.assertEqual([tops[0].child(k).text(0) for k in range(tops[0].childCount())],
                         ["core.bin", "ra.ratcl", "xa.cfg"])
        self.assertEqual(t.root_label.full_text(), self.path("emir_runs"))
        self.assertEqual(self.said(), "2 blocks, 3 text files")
        grey = tops[0].child(0)
        self.assertTrue(grey.isDisabled())
        self.assertIn("Not shown as text: binary file", grey.toolTip(0))
        self.click(grey.data(0, QtCore.Qt.ItemDataRole.UserRole))
        self.assertIsNone(t.path)

    def test_missing_and_no_folder(self):
        t = self.tab(root="none")
        self.assertIs(t.stack.currentWidget(), t.empty)
        self.assertIn("The folder %s does not exist yet." % self.path("none"), t.empty.text())
        t.set_root(None)
        self.assertIn("No folder", t.empty.text())
        t.set_root(self.path("CDLOUT"))
        self.assertIn("holds no block folder yet", t.empty.text())
        self.assertFalse(t.save_btn.isEnabled() or t.revert_btn.isEnabled() or t.find_btn.isEnabled())
        t.set_root(self.path("none"))
        os.makedirs(self.path("none", "blk_c"))
        t.set_root(self.path("none"))                              # the same folder has appeared
        self.assertIs(t.stack.currentWidget(), t.tree)
        self.assertEqual(self.services.asked, [])

    def test_select_block(self):
        t = self.tab()
        self.assertTrue(t.select_block("blk_b"))
        self.assertEqual(t.tree.currentItem().text(0), "blk_b (1)")
        self.assertTrue(t.tree.currentItem().isExpanded())
        self.assertFalse(t.select_block("blk_c"))
        self.click(self.deck)
        t.select_block("blk_b")
        self.assertEqual(self.selected(), self.deck)
        t.tree.blocks["blk_a"].setExpanded(False)
        self.assertTrue(t.select_block("blk_a"))                   # only expanded: a file of another block is open
        self.assertTrue(t.tree.blocks["blk_a"].isExpanded())
        self.assertEqual((self.selected(), t.path), (self.deck, self.deck))

    def test_return_opens_and_arrows_only_move(self):
        t = self.tab()
        t.select_block("blk_b")
        QtTest.QTest.keyClick(t.tree, KEY.Key_Down)
        self.assertEqual((self.selected(), t.path), (self.deck, None))
        QtTest.QTest.keyClick(t.tree, KEY.Key_Return)
        self.assertEqual(t.path, self.deck)

    def test_rescan(self):
        t = self.tab(self.ra)
        t.edit.go(2, 3, 0)
        self.write("emir_runs/blk_a/stim.vec", b"1\n")
        t.rescan_btn.click()
        self.assertIn(self.path("emir_runs", "blk_a", "stim.vec"), t.tree.files)
        self.assertEqual((t.path, t.edit.place()[:2], self.selected()), (self.ra, (2, 3), self.ra))
        self.assertTrue(t.tree.blocks["blk_a"].isExpanded())
        self.assertFalse(t.tree.blocks["blk_b"].isExpanded())
        self.assertEqual(self.said(), "2 blocks, 4 text files")


class Edit(Tab):
    def test_open(self):
        t = self.tab(self.ra)
        self.assertEqual(t.edit.text(), RA.decode())
        self.assertEqual((t.name.full_text(), t.kind.text()), ("blk_a/ra.ratcl", "UTF-8, LF line endings"))
        self.assertFalse(t.mark.isVisible() or t.save_btn.isEnabled() or t.notice.isVisible())
        t.edit.go(1, 2, 0)
        self.assertEqual(t.position.text(), "Line 2, column 3")
        self.click(self.deck)
        self.assertEqual((t.edit.text(), t.kind.text()), ("* deck\n.end\n", "UTF-8, CRLF line endings"))

    def test_type_and_save(self):
        t = self.tab(self.deck)
        self.type("ab\t")
        self.assertTrue(t.has_unsaved() and t.mark.isVisible() and t.save_btn.isEnabled())
        self.assertEqual(self.on_disk(self.deck), b"* deck\r\n.end\r\n")
        t.save_btn.click()
        self.assertEqual(self.on_disk(self.deck), b"ab\t* deck\r\n.end\r\n")
        self.assertFalse(t.has_unsaved() or t.mark.isVisible() or t.save_btn.isEnabled())
        self.assertEqual(self.said(), "saved blk_b/blk_b_emir.sp, 17 bytes")
        t.edit.undo()                                              # the history goes on beyond a save
        self.assertTrue(t.has_unsaved())
        t.edit.redo()
        self.assertFalse(t.has_unsaved())
        self.type("c")
        t.save_btn.click()                                         # the state after a save is the one on disk
        self.assertEqual(self.on_disk(self.deck)[:4], b"ab\tc")

    def test_every_character_survives(self):
        for data in (b"a\xa0b\xe9\n", "a\u2028b\x0c\u00a0\U0001f600\n".encode(), b"a\r\nb\nc\rd", b"", b"\n\n"):
            with open(self.cfg, "wb") as fh:
                fh.write(data)
            t = self.tab(self.cfg)
            self.type("x")
            self.assertTrue(t.save())
            self.assertEqual(self.on_disk(self.cfg), b"x" + data)
            self.window.close()

    def test_mixed_line_endings_are_visible(self):
        with open(self.cfg, "wb") as fh:
            fh.write(b"a\r\nb\n")
        t = self.tab(self.cfg)
        self.assertEqual(t.edit.toPlainText(), "a\u240d\nb\n")
        self.assertEqual(t.kind.text(), "UTF-8, mixed line endings")
        t.edit.go(1, 1, 0)
        QtTest.QTest.keyClick(t.edit, KEY.Key_Return)
        t.save()
        self.assertEqual(self.on_disk(self.cfg), b"a\r\nb\n\n")

    def test_text_the_editor_cannot_hold_is_not_editable(self):
        data = "a\u2029b\n".encode()
        with open(self.cfg, "wb") as fh:
            fh.write(data)
        t = self.tab(self.cfg)
        self.assertTrue(t.edit.isReadOnly())
        self.assertIn("cannot keep", t.notice.text())
        t.save()
        self.assertEqual(self.on_disk(self.cfg), data)
        self.click(self.ra)
        self.assertFalse(t.edit.isReadOnly())

    def test_character_the_encoding_lacks(self):
        with open(self.cfg, "wb") as fh:
            fh.write(b"\xe9\n")
        t = self.tab(self.cfg)
        t.edit.insertPlainText("€")
        self.assertFalse(t.save())
        self.assertIn("U+20AC", self.said())
        self.assertTrue(t.has_unsaved() and t.last_error)
        self.assertEqual(self.on_disk(self.cfg), b"\xe9\n")

    def test_revert(self):
        t = self.tab(self.ra)
        self.type("x")
        self.services.answers = ["cancel", "revert"]
        t.revert_btn.click()
        self.assertEqual(t.edit.text(), "x" + RA.decode())
        t.revert_btn.click()
        self.assertEqual((t.edit.text(), t.has_unsaved()), (RA.decode(), False))
        t.revert_btn.click()                                       # nothing modified: no question
        self.assertEqual(len(self.services.asked), 2)

    @unittest.skipIf(ROOT_USER, "root writes everything")
    def test_read_only_file(self):
        os.chmod(self.ra, 0o444)
        t = self.tab(self.ra)
        self.assertEqual(t.notice.text(), "Read-only: no write permission for the file.")
        self.assertTrue(t.notice.isVisible())
        self.type("x")
        self.assertEqual((t.edit.text(), t.has_unsaved()), (RA.decode(), False))
        self.assertFalse(t.save())
        os.chmod(self.ra, 0o644)
        t.shown()                                                  # the permission has come
        self.assertFalse(t.notice.isVisible() or t.edit.isReadOnly())

    @unittest.skipIf(ROOT_USER, "root writes everything")
    def test_write_permission_lost_while_open(self):
        t = self.tab(self.ra)
        self.type("x")
        folder = os.path.dirname(self.ra)
        os.chmod(folder, 0o555)
        self.addCleanup(os.chmod, folder, stat.S_IRWXU)
        self.assertFalse(t.save())
        self.assertIn("no write permission in the folder", self.said())
        self.assertEqual((t.edit.text(), t.has_unsaved()), ("x" + RA.decode(), True))

    def test_keys_reach_the_tab_and_not_the_window(self):
        t = self.tab(self.ra)
        self.window.activateWindow()
        for w in (t.edit, t.tree, t.find_btn):
            w.setFocus()
            t.edit.insertPlainText("x")
            QtTest.QTest.keyClick(w, KEY.Key_S, CTRL)
            self.assertFalse(t.has_unsaved(), w)
        self.assertEqual((self.on_disk(self.ra), self.window_saves), (b"xxx" + RA, []))
        QtTest.QTest.keyClick(t.edit, KEY.Key_F, CTRL)
        self.assertTrue(t.find_bar.isVisible())
        QtTest.QTest.keyClick(t.find_field, KEY.Key_Escape)
        self.assertFalse(t.find_bar.isVisible())

    def test_wrap_and_line_numbers(self):
        t = self.tab(self.ra)
        modes = QtWidgets.QPlainTextEdit.LineWrapMode
        self.assertEqual(t.edit.lineWrapMode(), modes.NoWrap)
        t.wrap_box.click()
        self.assertEqual(t.edit.lineWrapMode(), modes.WidgetWidth)
        width = t.edit.gutter.width()
        t.edit.set_text("\n" * 12345)
        self.assertGreater(t.edit.gutter.width(), width)
        self.assertEqual(t.edit.viewport().x(), t.edit.gutter.geometry().right() + 1)

    def test_theme(self):
        from emirtool.gui import theme
        t = self.tab(self.ra)
        for name in ("light", "dark"):
            theme.apply(test_gui.APP, name, persist=False)
            image = t.edit.grab().toImage()
            self.assertEqual(QtGui.QColor(image.pixel(3, image.height() // 2)).name(),
                             theme.colors()["sidebar"].lower())
            self.assertEqual(t.edit.palette().color(QtGui.QPalette.ColorRole.HighlightedText).name(),
                             theme.colors()["editorFG"].lower())


class Unsaved(Tab):
    """The question Save, Discard, Cancel."""

    def modified(self, *answers):
        t = self.tab(self.ra)
        self.type("x")
        self.services.answers = list(answers)
        return t

    def test_another_file(self):
        t = self.modified("cancel", "save")
        self.click(self.cfg)
        self.assertEqual((t.path, t.edit.text(), self.selected()), (self.ra, "x" + RA.decode(), self.ra))
        self.assertEqual(self.on_disk(self.ra), RA)
        self.click(self.cfg)
        self.assertEqual((t.path, self.on_disk(self.ra)), (self.cfg, b"x" + RA))
        self.assertEqual(self.services.asked[0], (
            "Unsaved changes", "blk_a/ra.ratcl is modified. Save it before opening blk_a/xa.cfg?"))

    def test_another_file_discard(self):
        t = self.modified("discard")
        self.click(self.cfg)
        self.assertEqual((t.path, t.has_unsaved(), self.on_disk(self.ra)), (self.cfg, False, RA))

    def test_discard_but_the_other_file_cannot_be_read(self):
        t = self.modified("discard")
        os.unlink(self.cfg)
        self.click(self.cfg)
        self.assertEqual((t.path, t.edit.text(), t.has_unsaved()), (self.ra, "x" + RA.decode(), True))
        self.assertEqual(self.selected(), self.ra)
        self.assertIn("Not opened", self.said())

    def test_rescan(self):
        """The text stays without a question; one comes only when the file was changed on disk too."""
        t = self.modified()
        self.write("emir_runs/blk_a/stim.vec", b"1\n")
        t.rescan_btn.click()
        self.assertEqual((t.has_unsaved(), t.edit.text(), len(t.tree.files)), (True, "x" + RA.decode(), 5))
        self.assertEqual((self.selected(), self.said()), (self.ra, "2 blocks, 4 text files"))
        self.type("y")                                             # the cursor stayed
        self.assertEqual(t.edit.text(), "xy" + RA.decode())
        self.assertEqual((self.services.asked, self.on_disk(self.ra)), ([], RA))
        self.write("emir_runs/blk_a/ra.ratcl", b"theirs\n")
        self.services.answers = ["keep"]
        t.rescan_btn.click()
        t.rescan_btn.click()                                       # the same change does not ask again
        self.assertEqual(([a[0] for a in self.services.asked], t.has_unsaved()), (["Changed on disk"], True))
        self.write("emir_runs/blk_a/ra.ratcl", b"theirs again\n")
        self.services.answers = ["reload"]
        t.rescan_btn.click()
        self.assertEqual((t.edit.text(), t.has_unsaved()), ("theirs again\n", False))

    def test_every_save_is_signalled_once(self):
        t = self.modified()
        seen = []
        t.saved.connect(lambda path, size: seen.append((path, size)))
        t.save()
        t.save()                                                   # nothing to save
        self.assertEqual(seen, [(self.ra, len(RA) + 1)])
        self.type("y")
        os.unlink(self.ra)
        self.services.answers = ["cancel"]
        self.assertFalse(t.save())
        self.assertEqual(len(seen), 1)

    def test_close(self):
        t = self.modified("cancel", "discard", "save")
        self.assertFalse(t.confirm_close())
        self.assertTrue(t.confirm_close())
        self.assertTrue(t.has_unsaved())                           # the window may still decide to stay open
        self.assertEqual(self.on_disk(self.ra), RA)
        self.assertTrue(t.confirm_close())
        self.assertEqual(self.on_disk(self.ra), b"x" + RA)
        self.assertTrue(t.confirm_close())                         # no question

    def test_close_when_save_fails(self):
        t = self.modified("save", "cancel")
        os.unlink(self.ra)
        self.assertFalse(t.confirm_close())
        self.assertEqual([a[0] for a in self.services.asked], ["Unsaved changes", "File deleted"])
        self.assertTrue(t.has_unsaved())

    def test_another_folder(self):
        self.write("other/blk_c/f", b"1\n")
        """set_root never asks; Rescan does."""
        t = self.modified()
        settled = []
        t.settled.connect(lambda: settled.append(1))
        for name in ("o", "oth", "other", "other"):
            self.assertFalse(t.set_root(self.path(name)))
            self.assertEqual((t.root, t.path, t.has_unsaved()), (self.path("emir_runs"), self.ra, True))
            self.assertEqual(self.said(), "Still showing %s: blk_a/ra.ratcl is not saved. Rescan changes to %s." % (
                self.path("emir_runs"), self.path(name)))
        self.assertEqual(self.services.asked, [])
        self.services.answers = ["cancel", "discard"]
        t.rescan_btn.click()
        self.assertEqual((t.root, t.has_unsaved(), self.said()[:13]), (self.path("emir_runs"), True, "Still showing"))
        t.rescan_btn.click()
        self.assertEqual((t.root, t.path, t.edit.text()), (self.path("other"), None, ""))
        self.assertEqual((list(t.tree.blocks), self.said()), (["blk_c"], "1 block, 1 text file"))
        self.assertEqual((self.on_disk(self.ra), len(self.services.asked), settled), (RA, 2, []))

    def test_another_folder_after_the_text_was_saved(self):
        self.write("other/blk_c/f", b"1\n")
        t = self.modified()
        settled = []
        t.settled.connect(lambda: settled.append(1))
        t.set_root(self.path("other"))
        t.set_root(self.path("emir_runs"))                         # back again: nothing is waiting
        self.assertEqual(self.said(), "Showing %s" % self.path("emir_runs"))
        t.save()
        self.assertEqual(settled, [])
        self.type("y")
        t.set_root(self.path("other"))
        t.save()
        self.assertEqual((settled, t.root), ([1], self.path("emir_runs")))
        self.assertTrue(t.set_root(self.path("other")))
        self.assertEqual((t.root, t.path, self.services.asked), (self.path("other"), None, []))

    def test_texts_for_the_status_bar(self):
        """At once after an action here; those of set_root and shown wait for news()."""
        t = self.tab(self.ra)
        sent = []
        self.services.message = lambda text, error=False: sent.append((text, error))
        t.news()
        self.write("emir_runs/blk_a/ra.ratcl", b"new\n")
        t.shown()
        self.assertEqual((sent, t.news(), t.news()), ([], "reloaded: changed on disk: blk_a/ra.ratcl", ""))
        self.click(self.cfg)
        t.rescan()
        os.unlink(self.cfg)
        t.rescan()
        self.assertEqual(sent, [("opened blk_a/xa.cfg, 9 bytes", False), ("2 blocks, 3 text files", False),
                                ("2 blocks, 2 text files", False), (t.last_message, True)])
        self.assertEqual((t.news(), "deleted on disk" in t.last_message), ("", True))

    def test_nothing_happens_while_a_question_is_open(self):
        t = self.modified("cancel")

        def timers():
            self.write("emir_runs/blk_a/ra.ratcl", b"theirs\n")
            t.shown()
            self.assertEqual([t.set_root(None), t.rescan(), t.save(), t.confirm_close(), t.open_file(self.cfg)],
                             [False] * 5)
        self.services.during = timers
        self.click(self.cfg)
        self.assertEqual((t.path, t.edit.text(), len(self.services.asked)), (self.ra, "x" + RA.decode(), 1))


class Disk(Tab):
    """The open file is changed by another program."""

    def test_not_modified_here(self):
        t = self.tab(self.ra)
        t.edit.go(1, 4, 0)
        self.write("emir_runs/blk_a/ra.ratcl", b"new\nlonger line\n")
        t.shown()
        self.assertEqual((t.edit.text(), t.edit.place()[:2]), ("new\nlonger line\n", (1, 4)))
        self.assertEqual(self.said(), "reloaded: changed on disk: blk_a/ra.ratcl")
        self.write("emir_runs/blk_a/ra.ratcl", b"n\n")
        self.click(self.ra)                                        # selected again
        self.assertEqual((t.edit.text(), t.edit.place()[:2]), ("n\n", (1, 0)))
        self.assertEqual(self.services.asked, [])

    def test_modified_here(self):
        t = self.tab(self.ra)
        self.type("x")
        self.write("emir_runs/blk_a/ra.ratcl", b"theirs\n")
        self.services.answers = ["keep"]
        t.shown()
        t.shown()                                                  # the same change does not ask again
        self.assertEqual((t.edit.text(), self.on_disk(self.ra)), ("x" + RA.decode(), b"theirs\n"))
        self.services.answers = ["cancel", "overwrite"]
        self.assertFalse(t.save())
        self.assertEqual(self.on_disk(self.ra), b"theirs\n")
        self.assertTrue(t.save())
        self.assertEqual(self.on_disk(self.ra), b"x" + RA)
        self.assertEqual([a[0] for a in self.services.asked], ["Changed on disk"] * 3)
        self.type("y")
        self.write("emir_runs/blk_a/ra.ratcl", b"theirs again\n")
        self.services.answers = ["reload"]
        self.click(self.ra)
        self.assertEqual((t.edit.text(), t.has_unsaved()), ("theirs again\n", False))

    def test_reload_instead_of_save(self):
        t = self.tab(self.ra)
        self.type("x")
        self.write("emir_runs/blk_a/ra.ratcl", b"theirs\n")
        self.services.answers = ["reload"]
        self.assertFalse(t.save())
        self.assertEqual((t.edit.text(), t.has_unsaved(), self.on_disk(self.ra)), ("theirs\n", False, b"theirs\n"))

    def test_deleted(self):
        t = self.tab(self.ra)
        os.unlink(self.ra)
        t.rescan_btn.click()
        self.assertNotIn(self.ra, t.tree.files)
        self.assertEqual((t.edit.text(), t.has_unsaved()), (RA.decode(), True))
        self.assertIn("deleted on disk", self.said())
        self.services.answers = ["cancel", "create"]
        self.assertFalse(t.save())
        self.assertFalse(os.path.exists(self.ra))
        self.assertTrue(t.save())
        self.assertEqual((self.on_disk(self.ra), t.has_unsaved()), (RA, False))

    def test_folder_deleted(self):
        t = self.tab(self.deck)
        self.type("x")
        os.unlink(self.deck)
        os.rmdir(os.path.dirname(self.deck))
        self.services.answers = ["create"]
        self.assertFalse(t.save())
        self.assertIn("does not exist", self.said())
        self.assertEqual(t.edit.text(), "x* deck\n.end\n")

    def test_grown_beyond_the_limit_or_binary(self):
        t = self.tab(self.ra)
        for data, why in ((b"a" * (F.LIMIT + 1), "larger than 2 MiB"), (b"\0", "binary file")):
            self.write("emir_runs/blk_a/ra.ratcl", data)
            t.shown()
            self.assertIn(why, self.said())
            self.assertEqual(t.edit.text(), RA.decode())
        self.type("x")
        self.services.answers = ["reload", "overwrite"]
        self.assertFalse(t.save())
        self.assertEqual(t.edit.text(), "x" + RA.decode())
        self.assertTrue(t.save())
        self.assertEqual(self.on_disk(self.ra), b"x" + RA)


class Find(Tab):
    def test_next_previous_and_wrap_around(self):
        with open(self.cfg, "wb") as fh:
            fh.write(b"Net a\nnet b\nother\nNET c\n")
        t = self.tab(self.cfg)
        t.find_btn.click()
        t.find_field.setText("net")
        seen = []
        for _ in range(4):
            QtTest.QTest.keyClick(t.find_field, KEY.Key_Return)
            seen.append(t.edit.textCursor().blockNumber())
        self.assertEqual(seen, [0, 1, 3, 0])
        self.assertEqual(self.said(), "Found in line 1, continued from the top")
        QtTest.QTest.keyClick(t.find_field, KEY.Key_Return, SHIFT)
        self.assertEqual(self.said(), "Found in line 4, continued from the end")
        QtTest.QTest.keyClick(t.edit, KEY.Key_F3, SHIFT)
        self.assertEqual(self.said(), "Found in line 2")
        t.case_box.setChecked(True)
        QtTest.QTest.keyClick(t.edit, KEY.Key_F3)
        self.assertEqual(self.said(), "Found in line 2, continued from the top")
        t.find_field.setText("absent")
        self.assertFalse(t.find_next())
        self.assertEqual((self.said(), t.edit.textCursor().selectedText()), ("Not found: absent", "net"))
        self.assertFalse(t.has_unsaved())


class NewFile(Tab):
    def test_button(self):
        t = self.tab()
        self.assertEqual((t.new_btn.isEnabled(), t.new_btn.toolTip()), (
            False, "Select a block, or a file of it: the new file goes there"))
        self.assertFalse(t.new_file())
        self.assertEqual((self.said(), t.last_error), (
            "Not created: select a block, or a file of it: the new file goes there", True))
        t.select_block("blk_b")
        self.assertEqual((t.new_btn.isEnabled(), t.new_btn.toolTip()), (
            True, "Create an empty file in the block blk_b (Ctrl+N)"))
        self.click(self.ra)
        self.assertEqual(t.new_btn.toolTip(), "Create an empty file in the block blk_a (Ctrl+N)")
        t.rescan()
        self.assertTrue(t.new_btn.isEnabled())
        t.set_root(None)
        self.assertFalse(t.new_btn.isEnabled() or t.rename_btn.isEnabled())

    def test_selected_block_stays_after_rescan(self):
        t = self.tab()
        t.select_block("blk_b")
        t.rescan()
        self.assertIs(t.tree.currentItem(), t.tree.blocks["blk_b"])
        self.assertTrue(t.new_btn.isEnabled())

    def test_new_file(self):
        t = self.tab()
        made = []
        t.created.connect(made.append)
        t.select_block("blk_b")
        self.services.names = ["my notes.txt"]
        t.new_btn.click()
        path = self.path("emir_runs/blk_b/my notes.txt")
        self.assertEqual((t.path, self.selected(), made), (path, path, [path]))
        self.assertEqual((self.on_disk(path), t.edit.text(), t.has_unsaved()), (b"", "", False))
        self.assertEqual((self.said(), t.name.full_text()), ("created blk_b/my notes.txt", "blk_b/my notes.txt"))
        self.assertIs(self.window.focusWidget(), t.edit)
        self.assertEqual(self.services.named, [("New file", "Name of the new file in the block blk_b:", "", "")])
        self.type("line")
        self.assertTrue(t.save())
        self.assertEqual(self.on_disk(path), b"line")

    def test_unsaved_text(self):
        for answer, asked, disk in (("cancel", 0, RA), ("save", 1, b"x" + RA), ("discard", 1, RA)):
            with self.subTest(answer):
                if self.window is not None:
                    self.window.close()
                    os.unlink(self.path("emir_runs/blk_a/new"))
                self.write("emir_runs/blk_a/ra.ratcl", RA)
                t = self.tab(self.ra)
                self.type("x")
                self.services.answers, self.services.names = [answer], ["new"] * asked
                self.assertEqual(t.new_file(), bool(asked))
                self.assertEqual(self.services.asked, [
                    ("Unsaved changes", "blk_a/ra.ratcl is modified. Save it before creating a file?")])
                self.assertEqual((len(self.services.named), self.on_disk(self.ra)), (asked, disk))
                self.assertEqual(os.path.exists(self.path("emir_runs/blk_a/new")), bool(asked))
                if not asked:
                    self.assertEqual((t.path, t.edit.text()), (self.ra, "x" + RA.decode()))
                    self.write("emir_runs/blk_a/new", b"")

    def test_discard_then_no_name(self):
        """Nothing is dropped before the new file is there."""
        t = self.tab(self.ra)
        self.type("x")
        self.services.answers, self.services.names = ["discard"], [None]
        self.assertFalse(t.new_file())
        self.assertEqual((t.path, t.edit.text(), t.has_unsaved()), (self.ra, "x" + RA.decode(), True))

    def test_refused_name_is_asked_again(self):
        t = self.tab(self.ra)
        self.services.names = ["", "a/b", "xa.cfg", "out", None]
        self.assertFalse(t.new_file())
        self.assertEqual([(v, e) for _, _, v, e in self.services.named], [
            ("", ""), ("", "The name is empty."), ("a/b", "The name holds a /: it is a name, not a path."),
            ("xa.cfg", "The name xa.cfg is taken by a file."), ("out", "The name out is taken by a folder.")])
        self.assertEqual((t.path, self.on_disk(self.cfg)), (self.ra, b"option 1\n"))
        self.assertEqual(sorted(os.listdir(self.path("emir_runs/blk_a"))), ["core.bin", "out", "ra.ratcl", "xa.cfg"])

    @unittest.skipIf(ROOT_USER, "root may write everywhere")
    def test_folder_without_write_permission(self):
        t = self.tab(self.ra)
        os.chmod(self.path("emir_runs/blk_a"), 0o555)
        self.addCleanup(os.chmod, self.path("emir_runs/blk_a"), 0o755)
        self.services.names = ["new", "new"]
        self.assertFalse(t.new_file())
        self.assertEqual((self.said(), t.last_error), ("Not created: new is not created: Permission denied", True))
        self.assertFalse(t.rename_file())
        self.assertEqual(self.said(), "Not renamed: ra.ratcl is not renamed: Permission denied")
        self.assertEqual(t.path, self.ra)

    def test_another_folder_waits(self):
        """The next file that is shown would change the folder."""
        t = self.tab(self.ra)
        self.type("x")
        t.set_root(self.path("other"))
        self.assertFalse(t.new_file())
        self.assertIn("Still showing", self.said())
        self.assertEqual((self.services.asked, self.services.named), ([], []))

    def test_nothing_else_happens_during_the_question(self):
        t = self.tab(self.ra)
        self.services.during = lambda: self.assertEqual(
            [t.new_file(), t.rename_file(), t.set_root(self.path("other")), t.save(), t.rescan()], [False] * 5)
        self.services.names = [None, None]
        self.assertFalse(t.new_file() or t.rename_file())
        self.assertEqual((t.root, len(self.services.named)), (self.path("emir_runs"), 2))


class Rename(Tab):
    def test_button(self):
        t = self.tab()
        t.select_block("blk_a")
        self.assertEqual((t.rename_btn.isEnabled(), t.rename_btn.toolTip()), (False, "Select a file to rename it"))
        self.assertFalse(t.rename_file())
        self.assertEqual((self.said(), t.last_error), ("Not renamed: select a file to rename it", True))
        self.click(self.ra)
        self.assertEqual((t.rename_btn.isEnabled(), t.rename_btn.toolTip()), (
            True, "Give blk_a/ra.ratcl another name (F2)"))

    def test_grey_file(self):
        """It cannot be selected, so Rename never means it."""
        t = self.tab()
        t.select_block("blk_a")
        self.click(self.path("emir_runs/blk_a/core.bin"))
        self.assertFalse(t.rename_btn.isEnabled())
        self.click(self.cfg)
        self.click(self.path("emir_runs/blk_a/core.bin"))
        self.assertEqual((self.selected(), t.rename_btn.toolTip()), (
            self.cfg, "Give blk_a/xa.cfg another name (F2)"))

    def test_open_file(self):
        t = self.tab(self.ra)
        seen = []
        t.renamed.connect(lambda old, new: seen.append((old, new)))
        self.services.names = ["my rules.ratcl"]
        t.rename_btn.click()
        new = self.path("emir_runs/blk_a/my rules.ratcl")
        self.assertEqual((t.path, self.selected(), seen), (new, new, [(self.ra, new)]))
        self.assertEqual((self.said(), t.name.full_text()), (
            "renamed blk_a/ra.ratcl to my rules.ratcl", "blk_a/my rules.ratcl"))
        self.assertEqual(self.services.named, [("Rename", "New name of blk_a/ra.ratcl:", "ra.ratcl", "")])
        self.assertFalse(os.path.exists(self.ra) or t.has_unsaved())
        t.shown()
        self.assertEqual((t.news(), t.edit.text()), ("", RA.decode()))      # no change by another program

    def test_open_file_with_unsaved_text(self):
        t = self.tab(self.ra)
        self.type("x")
        self.services.names = ["new.ratcl"]
        self.assertTrue(t.rename_file())
        new = self.path("emir_runs/blk_a/new.ratcl")
        self.assertEqual((t.edit.text(), t.has_unsaved(), t.mark.isVisible()), ("x" + RA.decode(), True, True))
        self.assertEqual((t.name.full_text(), self.on_disk(new)), ("blk_a/new.ratcl", RA))
        t.shown()
        self.assertTrue(t.save())
        self.assertEqual((self.services.asked, self.on_disk(new)), ([], b"x" + RA))
        self.assertFalse(os.path.exists(self.ra))

    def test_another_file_than_the_open_one(self):
        t = self.tab(self.ra)
        self.type("x")
        t.tree.select(t.tree.files[self.cfg])
        self.services.names = ["xa2.cfg"]
        self.assertTrue(t.rename_file())
        new = self.path("emir_runs/blk_a/xa2.cfg")
        self.assertEqual((t.path, t.edit.text(), t.has_unsaved(), self.selected()), (
            self.ra, "x" + RA.decode(), True, new))
        self.assertEqual((self.on_disk(new), os.path.exists(self.cfg)), (b"option 1\n", False))

    def test_refused_name_is_asked_again(self):
        t = self.tab(self.ra)
        self.services.names = ["xa.cfg", "ra.ratcl", None]
        self.assertFalse(t.rename_file())
        self.assertEqual([(v, e) for _, _, v, e in self.services.named], [
            ("ra.ratcl", ""), ("xa.cfg", "The name xa.cfg is taken by a file."),
            ("ra.ratcl", "This is the present name.")])
        self.assertEqual((t.path, self.on_disk(self.ra), self.on_disk(self.cfg)), (self.ra, RA, b"option 1\n"))

    def test_changed_on_disk(self):
        for answer in ("reload", "keep"):
            with self.subTest(answer):
                if self.window is not None:
                    self.window.close()
                self.write("emir_runs/blk_a/ra.ratcl", RA)
                t = self.tab(self.ra)
                self.type("x")
                self.write("emir_runs/blk_a/ra.ratcl", b"other\n")
                self.services.answers, self.services.names = [answer], ["new"]
                self.assertTrue(t.rename_file())
                new = self.path("emir_runs/blk_a/new")
                self.assertEqual((t.path, self.on_disk(new)), (new, b"other\n"))
                self.assertEqual(t.edit.text(), "other\n" if answer == "reload" else "x" + RA.decode())
                t.shown()                                                   # `Keep mine` holds
                if answer == "keep":
                    self.services.answers = ["cancel"]                      # and Save still asks before it overwrites
                    self.assertFalse(t.save())
                self.assertEqual((self.on_disk(new), len(self.services.asked)), (b"other\n", 1 + (answer == "keep")))
                os.unlink(new)

    def test_changed_during_the_question(self):
        """The rename must not hide a change by another program."""
        t = self.tab(self.ra)
        self.services.names = [lambda: self.write("emir_runs/blk_a/ra.ratcl", b"other\n") and "new"]
        self.assertTrue(t.rename_file())
        t.shown()
        self.assertEqual((t.edit.text(), t.news()), ("other\n", "reloaded: changed on disk: blk_a/new"))

    def test_deleted(self):
        t = self.tab(self.ra)
        os.unlink(self.ra)
        self.assertFalse(t.rename_file())
        self.assertIn("was deleted on disk", self.said())
        self.assertEqual((self.services.named, t.path, t.has_unsaved()), ([], self.ra, True))
        t.tree.select(t.tree.files[self.cfg])
        self.services.names = [lambda: os.unlink(self.cfg) or "new"]
        self.assertFalse(t.rename_file())
        self.assertIn("does not exist", self.said())

    def test_deleted_during_the_question(self):
        t = self.tab(self.ra)
        self.services.names = [lambda: os.unlink(self.ra) or "new"]
        self.assertFalse(t.rename_file())
        self.assertIn("was deleted on disk", self.said())
        self.assertTrue(t.has_unsaved())

    def test_link(self):
        link = self.path("emir_runs/blk_b/l.ratcl")
        os.symlink(self.ra, link)
        t = self.tab(link)
        self.type("x")
        self.services.names = ["m.ratcl"]
        self.assertTrue(t.rename_file())
        new = self.path("emir_runs/blk_b/m.ratcl")
        self.assertEqual((os.readlink(new), os.path.lexists(link), self.on_disk(self.ra)), (self.ra, False, RA))
        self.assertTrue(t.save())
        self.assertEqual((os.path.islink(new), self.on_disk(self.ra)), (True, b"x" + RA))

    @unittest.skipUnless(sys.platform.startswith("linux"), "this file system takes no undecodable names")
    def test_undecodable_name(self):
        path = self.write("emir_runs/blk_a/" + os.fsdecode(b"a\xff.txt"), b"1\n")
        t = self.tab(path)
        self.services.names = ["b.txt"]
        self.assertTrue(t.rename_file())
        self.assertEqual(self.on_disk(self.path("emir_runs/blk_a/b.txt")), b"1\n")

    def test_block_of_a_run(self):
        t = self.tab(self.ra)
        os.symlink(self.path("emir_runs/blk_a"), self.path("emir_runs/blk_l"))
        t.rescan()
        for busy, blocked in ((["emir_runs/blk_a"], True), (["emir_runs/blk_a/out"], True), (["emir_runs/blk_l"], True),
                              (["verification", "emir_runs/blk_b"], False), (["emir_runs"], False), ([], False)):
            with self.subTest(busy):
                t.set_busy([self.path(b) for b in busy])
                self.assertEqual((t.rename_btn.isEnabled(), t.new_btn.isEnabled()), (not blocked, True))
                if blocked:
                    self.assertEqual(t.rename_btn.toolTip(), "The active run works in the block blk_a: rename its "
                                                             "files after the run")
                    self.assertFalse(t.rename_file())
                    self.assertIn("Not renamed: the active run", self.said())
        self.assertEqual(self.services.named, [])


if __name__ == "__main__":
    unittest.main()
