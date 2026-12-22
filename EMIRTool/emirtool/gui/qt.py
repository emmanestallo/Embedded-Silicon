"""
qt.py -- the one place that imports the Qt binding, PyQt5 in the version of requirements.txt. The other modules of the
window take QtCore, QtGui, QtWidgets and Signal from here; the modules of PyQt5 are passed on as they are.
"""
import sys

from PyQt5 import QtCore, QtGui, QtWidgets

__all__ = ["QtCore", "QtGui", "QtWidgets", "Signal"]

Signal = QtCore.pyqtSignal


def _report(*exc_info):
    sys.__excepthook__(*exc_info)


# PyQt5 aborts the process when an exception leaves a slot and sys.excepthook is the default one. With any other hook
# the exception is reported and the window goes on. app.main() installs one that reports in the window itself.
if sys.excepthook is sys.__excepthook__:
    sys.excepthook = _report
