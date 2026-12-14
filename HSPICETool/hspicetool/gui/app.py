"""
app.py -- entry point of the setup window: main(netlist_path, theme=None, setup_path=None, restore=False) -> exit code.

Called by hspicetool.cli (python3 hspice.py <netlist.sp>). PyQt5 is the primary binding: when
PYQTGRAPH_QT_LIB is not set and PyQt5 is installed, it is selected before pyqtgraph is imported.
"""
import importlib.util
import os
import sys
import traceback
import weakref

__all__ = ["main"]


def _prefer_pyqt5():
    if "PYQTGRAPH_QT_LIB" not in os.environ and "pyqtgraph" not in sys.modules:
        if importlib.util.find_spec("PyQt5") is not None:
            os.environ["PYQTGRAPH_QT_LIB"] = "PyQt5"


def main(netlist_path, theme_name=None, setup_path=None, restore=False):
    """Open the setup window; setup_path replaces <netlist>.hspicetool.json (loaded at start, autosaved). Without
    setup_path and restore the window starts with an empty setup (MainWindow). A netlist that is a deck written by
    HSPICETool is refused: message on stderr, exit code 2, no window."""
    _prefer_pyqt5()
    from pyqtgraph.Qt import QtWidgets
    from ..netlist import NetlistError
    from . import theme
    from .mainwindow import MainWindow
    from .widgets import exec_

    app = QtWidgets.QApplication.instance()
    own = app is None
    if own:
        app = QtWidgets.QApplication(sys.argv[:1])
        app.setApplicationName("HSPICETool")
        app.setOrganizationName("EmbeddedSilicon")
    theme.apply(app, theme_name, persist=bool(theme_name))
    try:
        win = MainWindow(netlist_path, setup_path=setup_path, restore=restore)
    except NetlistError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    win.show()
    ref = weakref.ref(win)
    old_hook = sys.excepthook

    def hook(tp, val, tb):
        """An exception in a slot: one line in the status bar, the traceback in the log window."""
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
