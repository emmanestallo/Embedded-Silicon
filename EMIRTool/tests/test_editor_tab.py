"""The tab with the text files of the block folders: offscreen Qt, invented files. The base class and its rules are
those of test_gui.py: a Qt message, an exception in a slot or a text on stderr fails the test."""
import os
import stat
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

    def ask(self, title, text, choices):
        self.asked.append((title, text))
        if self.during:
            self.during()
        key = self.answers.pop(0)
        self.case.assertIn(key, [k for k, _ in choices])
        return key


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
            self.assertEqual(self.services.answers, [], "a question was not asked")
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


if __name__ == "__main__":
    unittest.main()
