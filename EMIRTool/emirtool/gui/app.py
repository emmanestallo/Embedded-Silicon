"""
app.py -- entry point of the window: main(setup_path, overrides=None, theme_name=None) -> exit code.

Called by emirtool.cli (python3 emir.py [SETUP]). PyQt5 is the primary binding: when PYQTGRAPH_QT_LIB is not set and
PyQt5 is installed, it is selected before pyqtgraph is imported. Without a binding, or with a setup file that cannot
be read, a message goes to stderr, the exit code is 2 and no window opens; the setup file is left as it is.
"""
import importlib.util
import os
import sys
import traceback
import weakref

from ..setup import Setup, SetupError

__all__ = ["main", "open_setup"]


def _prefer_pyqt5():
    if "PYQTGRAPH_QT_LIB" not in os.environ and "pyqtgraph" not in sys.modules:
        if importlib.util.find_spec("PyQt5") is not None:
            os.environ["PYQTGRAPH_QT_LIB"] = "PyQt5"


def open_setup(setup_path, overrides=None):
    """The Setup the window starts with: the file, or the defaults when there is none (nothing is written). The
    overrides {Extraction field: value} are in the form and reach the file with the next edit."""
    setup = Setup.load(setup_path) if os.path.lexists(setup_path) else Setup.new(setup_path)
    for name, value in (overrides or {}).items():
        setattr(setup.extraction, name, value)
    return setup


def main(setup_path, overrides=None, theme_name=None):
    try:
        setup = open_setup(setup_path, overrides)
    except SetupError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    _prefer_pyqt5()
    try:
        from pyqtgraph.Qt import QtWidgets
    except Exception as e:                    # pyqtgraph raises a plain Exception when it finds no binding
        print("the GUI cannot start (%s): install its packages with python3 -m pip install --user -r "
              "requirements.txt; --print, --write-cfg, --extract and --unchecked work without them" % e,
              file=sys.stderr)
        return 2
    from . import theme
    from .mainwindow import MainWindow
    from .widgets import exec_

    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv[:1])
        app.setApplicationName("EMIRTool")
        app.setOrganizationName("EmbeddedSilicon")
    theme.apply(app, theme_name, persist=bool(theme_name))
    win = MainWindow(setup)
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
