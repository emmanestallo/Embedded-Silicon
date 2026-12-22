#!/usr/bin/env python3
"""
make_screenshots.py -- regenerate the screenshots of README.md.

Synthetic data only: library `mylib`, cell `mycell`, tests/fake_xcalibre.py as the wrapper (started through a script
named `xcalibre` on a temporary PATH) and a temporary work directory. No extraction tool and no design data is used.
Qt settings go to the temporary directory (XDG_CONFIG_HOME), so the user's settings are not touched.

Usage (from the EMIRTool directory):

    PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 docs/make_screenshots.py [--out DIR]

    --out DIR      output directory (default docs/screenshots beside this script)

Output, light theme, window 1200 x 820: extraction.png (form filled, before the run), extraction_run.png (after a run
in which every step ended 'ok'). Prints one line per image and the final line
    PASS: 2/2 screenshots written, <total> MB in <dir>
or FAIL with the reason. Exit code 0 PASS, 1 FAIL.
"""
import argparse
import os
import shlex
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

NAMES = ("extraction", "extraction_run")
SIZE = (1200, 820)
QT_NOISE = ("propagateSizeHints", "does not support raise()", "does not support grabbing")


def make_demo_dir():
    """(temporary directory, work directory): the stub as `xcalibre` on PATH, Qt settings kept inside."""
    top = os.path.realpath(tempfile.mkdtemp(prefix="emir_demo_"))
    work = os.path.join(top, "extraction")
    os.makedirs(os.path.join(top, "bin"))
    os.makedirs(os.path.join(work, "spf"))
    script = os.path.join(top, "bin", "xcalibre")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write('#!/bin/sh\nexec %s %s "$@"\n' % (shlex.quote(sys.executable),
                                                   shlex.quote(os.path.join(ROOT, "tests", "fake_xcalibre.py"))))
    os.chmod(script, 0o755)
    os.environ["PATH"] = os.path.dirname(script) + os.pathsep + os.environ.get("PATH", "")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(top, "config")
    os.environ["FAKE_XCALIBRE"] = "sleep=0.4"
    os.environ["FAKE_XCALIBRE_LPE_OUT"] = "spf/mycell.spf"
    os.environ.pop("FAKE_XCALIBRE_TRACE", None)
    return top, work


def spin(app, cond, timeout):
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def shoot(out):
    """Write the images into out; returns the names written."""
    top, work = make_demo_dir()              # before Qt: the environment is set here
    written = []
    try:
        from pyqtgraph.Qt import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["make_screenshots"])

        def handler(mode, context, message):
            if not any(m in message for m in QT_NOISE):
                sys.stderr.write("Qt: %s\n" % message)
        QtCore.qInstallMessageHandler(handler)
        from emirtool.gui import theme
        from emirtool.gui.app import open_setup
        from emirtool.gui.mainwindow import MainWindow
        theme.apply(app, "light", persist=False)
        win = MainWindow(open_setup(os.path.join(work, "emirtool.json"), {
            "lib": "mylib", "cell": "mycell", "lpe_output": "spf/{cell}.spf"}))
        win.resize(*SIZE)
        win.show()

        def save(name):
            spin(app, lambda: False, 0.3)
            path = os.path.join(out, name + ".png")
            if win.grab().save(path, "PNG"):
                written.append(name)
                print("%-20s %4d x %-4d %7.1f kB" % (name + ".png", win.width(), win.height(),
                                                     os.path.getsize(path) / 1024.0))
        save(NAMES[0])
        win.run()
        done = spin(app, lambda: not win.running, 60)
        if done and all(r.status == "ok" for r in win.results.values()) and len(win.results) == 3:
            save(NAMES[1])
        else:
            print("error: the demo run did not pass: %s" % win.statusBar().currentMessage())
        win.close()
        QtCore.qInstallMessageHandler(None)
    finally:
        shutil.rmtree(top, ignore_errors=True)
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description="Regenerate the README screenshots (synthetic data only).")
    ap.add_argument("--out", default=os.path.join(HERE, "screenshots"), help="output directory")
    out = os.path.abspath(ap.parse_args(argv).out)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYQTGRAPH_QT_LIB", "PyQt5")
    os.makedirs(out, exist_ok=True)
    written = shoot(out)
    if len(written) != len(NAMES):
        print("FAIL: %d/%d screenshots written, missing: %s" % (len(written), len(NAMES),
                                                                 " ".join(n for n in NAMES if n not in written)))
        return 1
    total = sum(os.path.getsize(os.path.join(out, n + ".png")) for n in NAMES) / 1e6
    print("PASS: %d/%d screenshots written, %.2f MB in %s" % (len(written), len(NAMES), total, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
