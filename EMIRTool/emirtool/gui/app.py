"""
app.py -- entry point of the window: main(setup_path, overrides=None, theme_name=None) -> exit code.

Called by emirtool.cli (python3 emir.py [SETUP]). Without PyQt5, or with a setup file that cannot be read, a message
goes to stderr, the exit code is 2 and no window opens; the setup file is left as it is. The same with a release of
PyQt5 that is known to be faulty (qtenv.FAULTY), with exit code 1. ready() and run() start the window of the results
viewer (viewer.py) in the same way.
"""
import os
import sys
import traceback
import weakref

from ..setup import Setup, SetupError
from . import qtenv

__all__ = ["main", "open_setup", "ready", "run"]


def open_setup(setup_path, overrides=None):
    """The Setup the window starts with: the file, or the defaults when there is none (nothing is written). The
    overrides {setup field: value} (Setup.apply) are in the form and reach the file with the next edit."""
    setup = Setup.load(setup_path) if os.path.lexists(setup_path) else Setup.new(setup_path)
    setup.apply(overrides)
    return setup


def ready():
    """The environment for Qt; may start this program again, so it comes before the first import of Qt. False, with a
    message, when the installed PyQt5 cannot be used."""
    problem = qtenv.fault(qtenv.pyqt5_version())
    if problem:
        print("the window does not open: %s" % problem, file=sys.stderr)
        return False
    qtenv.apply()
    return True


def main(setup_path, overrides=None, theme_name=None):
    if not ready():
        return 1
    try:
        setup = open_setup(setup_path, overrides)
    except SetupError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2

    def window():
        from .mainwindow import MainWindow
        win = MainWindow(setup)
        if qtenv.note():
            win.log(qtenv.note())
        return win
    return run(window, theme_name, "; --print, --prep, --print-run, --run and --unchecked work without it")


def run(window, theme_name=None, without=""):
    """Show the window that window() makes, until it is closed; the exit code, 2 when Qt cannot be loaded. The window
    has report_error(title, exc, tb_text). without: end of the message on a missing Qt."""
    try:
        from .qt import QtWidgets
    except Exception as e:                    # not installed, or a system library of Qt is missing
        print("the GUI cannot start (%s): build and enable the environment with setup_emirpy.sh, which installs "
              "PyQt5 from requirements.txt%s" % (e, without), file=sys.stderr)
        return 2
    from . import theme
    from .widgets import exec_

    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv[:1])
        app.setApplicationName("EMIRTool")
        app.setOrganizationName("EmbeddedSilicon")
    theme.apply(app, theme_name, persist=bool(theme_name))
    win = window()
    win.show()
    ref = weakref.ref(win)
    old_hook = sys.excepthook

    def hook(tp, val, tb):
        """An exception in a slot: one line in the status bar, the traceback in the log."""
        w = ref()
        try:
            if w is not None:
                w.report_error("unexpected error", val, "".join(traceback.format_exception(tp, val, tb)))
                return
        except Exception:
            pass
        old_hook(tp, val, tb)
    sys.excepthook = hook
    try:
        rc = exec_(app)
    finally:
        sys.excepthook = old_hook
    return int(rc or 0)
