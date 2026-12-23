"""Started by test_viewer.py as a program of its own: python viewer_driver.py RECORD ARG...

Runs `emirview.py ARG...` in this process. RECORD gets one JSON line per event: "window" (what the viewer lists after
its search), "loaded" (after the key Return in the list) and "end". The window is not used by hand: the driver closes it.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import emirview  # noqa: E402
from emirtool.gui import qtenv  # noqa: E402


def record(event, **data):
    with open(sys.argv[1], "a") as fh:
        fh.write(json.dumps(dict(data, event=event)) + "\n")


def scenario(app):
    from emirtool.gui.qt import QtCore, QtGui, QtWidgets
    from emirtool.gui.viewerwindow import ViewerWindow
    win = next(w for w in app.topLevelWidgets() if isinstance(w, ViewerWindow))
    v, t_end = win.view, time.monotonic() + 30

    def wait(done):
        while not done() and time.monotonic() < t_end:
            app.processEvents()
    wait(lambda: v.search is None)
    record("window", title=win.windowTitle(), visible=win.isVisible(), missing=v.missing.text(), text=v.map.text,
           folders=[f.name for f in v.folders], prefixes=sorted(set(r.prefix for r in v.found.files)),
           files=[[v.files.item(r, c).text() for c in (0, 1)] for r in range(v.files.rowCount())],
           focus=v.files.hasFocus(), theme=win.theme_btn.text())
    if v.files.rowCount():
        for kind in (QtCore.QEvent.Type.KeyPress, QtCore.QEvent.Type.KeyRelease):
            QtWidgets.QApplication.sendEvent(win.windowHandle(), QtGui.QKeyEvent(
                kind, QtCore.Qt.Key.Key_Return, QtCore.Qt.KeyboardModifier.NoModifier, "\r"))
        wait(lambda: v.data is not None and not v.map.busy())
        record("loaded", title=v.title.full_text(), rows=v.data.table.rows,
               partner=v.data.partner and v.data.partner.analysis, status=win.statusBar().currentMessage())
        raise_in_a_slot(win)
        record("hook", status=win.statusBar().currentMessage(), visible=win.isVisible())
    win.close()
    record("end", modules=sorted(m for m in sys.modules if m in ("emirtool.setup", "emirtool.gui.mainwindow")))
    return 0


def raise_in_a_slot(win):
    """The exception hook of the program: the window reports and goes on."""
    win.view.listed.connect(lambda _top: 1 / 0)
    win.view.listed.emit("")


def apply(real=qtenv.apply):
    real()
    from emirtool.gui import widgets
    widgets.exec_ = scenario


if __name__ == "__main__":
    qtenv.apply = apply
    sys.exit(emirview.main(sys.argv[2:]))
