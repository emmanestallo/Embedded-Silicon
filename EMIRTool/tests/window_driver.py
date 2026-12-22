"""Started by test_qtenv.py as a program of its own: python window_driver.py RECORD ARG...

Runs `emir.py ARG...` in this process. RECORD gets one JSON line per event: "start" (this process began, with its
environment), "exec" (it is about to be replaced), "window" (the window is open, with the text of its log) and "end"
(with the log after both tabs were run). The window is not used by hand: the driver runs the preprocessing, then XA,
then closes it.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from emirtool import cli  # noqa: E402
from emirtool.gui import qtenv  # noqa: E402


def record(event, **data):
    with open(sys.argv[1], "a") as fh:
        fh.write(json.dumps(dict(data, event=event, pid=os.getpid())) + "\n")


def execve(path, args, env, real=os.execve):
    record("exec", args=args)
    real(path, args, env)


def scenario(app):
    from emirtool.gui.mainwindow import MainWindow
    win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
    record("window", log=win.panel.log.toPlainText())
    win.ask = lambda title, text, choices: choices[0][0]
    for tab in (0, 1):
        win.tabs.setCurrentIndex(tab)
        win.run()
        while win.running:
            app.processEvents()
    record("end", log=win.panel.log.toPlainText())
    win.close()
    return 0


def apply(real=qtenv.apply):
    real()
    from emirtool.gui import widgets
    widgets.exec_ = scenario


if __name__ == "__main__":
    record("start", env=dict(os.environ), qt=[m for m in sys.modules if m.startswith("PyQt5")])
    os.execve, qtenv.apply = execve, apply
    sys.exit(cli.main(sys.argv[2:]))
