"""
viewerwindow.py -- the window of the results viewer (viewer.py): the widget of results_view.py, a status bar for its
messages with the theme button, and its dialogs. choose_file and show_text are plain attributes, so that tests and
scripts can replace the dialogs.
"""
import os
import sys
import weakref

from ..blockfiles import printable
from ..results import DEPTH
from . import theme
from .qt import QtWidgets
from .results_view import ResultsView
from .widgets import TextDialog, flag, shortcut, tool_button

__all__ = ["ViewerWindow"]


class ViewerWindow(QtWidgets.QMainWindow):
    def __init__(self, folder, depth=DEPTH, prefix=None, parent=None):
        """The search of the folder has started when this returns. depth, prefix: as for results.scan."""
        super(ViewerWindow, self).__init__(parent)
        self.dialogs = []                         # open text dialogs
        self.choose_file = self._folder_dialog
        self.show_text = self._text_dialog
        self.resize(1200, 820)
        self.setMinimumSize(760, 480)
        here = os.getcwd()
        self.view = ResultsView(self, lambda: here, depth=depth, prefix=prefix)
        self.view.listed.connect(self._name)
        self.setCentralWidget(self.view)
        self.theme_btn = tool_button("", lambda: theme.toggle(QtWidgets.QApplication.instance()),
                                     "Switch between the dark and the light theme")
        self.statusBar().addPermanentWidget(self.theme_btn)
        self.statusBar().setSizeGripEnabled(False)
        self._theme_text()
        shortcut("Ctrl+Q", self, self.close)
        self._name(os.path.abspath(folder))
        ref = weakref.ref(self)

        def on_theme(_name):
            w = ref()
            if w is not None:
                w._theme_text()
                w.view.recolor()
        self._theme_cb = theme.on_change(on_theme)
        if self.view.shown():
            self.view.open_folder(os.path.abspath(folder), focus=True)

    def _name(self, path):
        self.setWindowTitle("EMIR results - %s" % printable(path))

    def _theme_text(self):
        self.theme_btn.setText("Light theme" if theme.colors()["dark"] else "Dark theme")

    def message(self, text, error=False):
        bar = self.statusBar()
        flag(bar, "error", error)
        bar.showMessage(text)
        bar.setToolTip(text)

    def log(self, *lines):
        """There is no log here: what is reported is in the status bar and the dialogs."""

    def report_error(self, title, exc=None, tb_text=""):
        self.message("%s: %s" % (title, exc) if exc is not None else title, error=True)
        if tb_text:
            print(tb_text, file=sys.stderr)

    def _folder_dialog(self, title, start, directory=True):
        return QtWidgets.QFileDialog.getExistingDirectory(self, title, start)

    def _text_dialog(self, title, text, note=""):
        self.dialogs = [d for d in self.dialogs if d.isVisible()]
        dlg = TextDialog(title, text, self, note)
        self.dialogs.append(dlg)
        dlg.show()
        return dlg

    def closeEvent(self, ev):
        self.view.stop()
        theme.remove_callback(self._theme_cb)
        for d in self.dialogs:
            d.close()
        super(ViewerWindow, self).closeEvent(ev)
