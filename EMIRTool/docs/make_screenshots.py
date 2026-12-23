#!/usr/bin/env python3
"""
make_screenshots.py -- regenerate the screenshots of README.md.

Synthetic data only: library `mylib`, cell `mycell`, the stubs in tests/ as the external commands (started through
scripts named as the default commands on a temporary PATH) and a temporary workspace. No external tool and no design
data is used. Qt settings go to the temporary directory (XDG_CONFIG_HOME), so the user's settings are not touched.

Usage (from the EMIRTool directory):

    QT_QPA_PLATFORM=offscreen python3 docs/make_screenshots.py [--out DIR]

    --out DIR      output directory (default docs/screenshots beside this script)

Output, light theme, window 1200 x 820:
    prep_extraction.png   Preprocessing tab, step Parasitic extraction, after a chain in which every step ended 'ok'
    prep_signals.png      Preprocessing tab, step Signal file
    run_setup.png         Run tab in EM/IR mode, before a run
    run_result.png        Run tab after a passing run, scrolled to the control files and the time windows
    results_map.png       Results tab with an invented power grid that has a hot spot
    results_layer.png     the same with one layer highlighted and the worst row selected
    results_irdrop.png    an IR-drop map of the same grid with an EM file as the partner file
    files_tab.png         Files tab with a modified file of the block of the cell
Prints one line per image and the final line
    PASS: 10/10 screenshots written, <total> MB in <dir>
or FAIL with the reason. Exit code 0 PASS, 1 FAIL.
"""
import argparse
import json
import os
import shlex
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import mapfiles  # noqa: E402  (tests/, synthetic result files)
from emirtool import blockfiles  # noqa: E402  (no Qt)
from emirtool.setup import Extraction  # noqa: E402  (no Qt)

NAMES = ("prep_extraction_plain", "prep_extraction", "prep_overwrite", "prep_signals", "run_setup", "run_result",
         "results_map", "results_layer", "results_irdrop", "files_tab")
SIZE = (1200, 820)
QT_NOISE = ("propagateSizeHints", "does not support raise()", "does not support grabbing")
# the files a real flow brings along, all invented: work area `work`, EMIR folder `emir_mycell`
FILES = {
    "work/emir_mycell/mycell.pins.sig": "#in A\n#in VDD\n#in VSS\n#out B<3:0>\n",
    "work/emir_mycell/mycell.vcd": "$timescale 1ps $end\n$scope module tb $end\n$scope module dut $end\n$upscope $end\n"
                       "$upscope $end\n$enddefinitions $end\n#0\n",
    "work/emir_mycell/models.list": "// synthetic\n",
    "work/emir_mycell/rules.tcl": "# synthetic\n",
    "work/emir_mycell/ra.ratcl": "# synthetic\ntemp 125\nsource rules.tcl\nswin 1n 2n\n",
    "work/emir_mycell/xa.cfg": "set_ra_option -pwra 1 -ratcl ra.ratcl\n",
}
# the block folders of the tab Files, invented too
RA_TCL = """# EM/IR setup of mycell, synthetic
temp 125
source rules.tcl

# time windows of the peak supply current
swin 1.2u 1.3u 1.8u 1.9u
"""
DECK = "* synthetic deck\n.include 'I0.subckt'\n.tran 10n 2.5u\n.end\n"
STIMULUS = "* synthetic stimulus\nVA A 0 PWL 0 0 10n 0 10.1n 0.9\nVB B 0 0.9\n"
BLOCKS = {
    "mycell/mycell_emir.sp": DECK, "mycell/stimulus.sp": STIMULUS, "mycell/ra.ratcl": RA_TCL,
    "mycell/xa.cfg": "set_ra_option -pwra 1 -ratcl ra.ratcl\n", "mycell/waves.bin": "\0\1\2",
    "blk_a/blk_a_emir.sp": DECK, "blk_a/ra.ratcl": RA_TCL, "blk_a/xa.cfg": "set_ra_option -pwra 1\n",
    "blk_b/blk_b_emir.sp": DECK, "blk_b/stimulus.sp": STIMULUS,
}
BLOCK_LINK = ("mycell/models.list", "../../emir_mycell/models.list")          # (link, file it leads to)
SETUP = {
    "version": 4,
    "extraction": {"lib": "mylib", "cell": "mycell"},
    "sig": {"vih": "0.9", "voh": "0.9", "scope": "tb.dut"},
    "vec": {"vcd_file": "{cell}.vcd"},
    "run": {"rundir": "emir_mycell", "mode": "emir", "tran_step": "10n", "tran_stop": "2.5u",
            "models": "models.list", "use_vec": True, "supplies": [["VSS", "0", False], ["VDD", "0.9", True]],
            "windows": [["1.2u", "1.3u"], ["1.8u", "1.9u"]],
            "done_text": "run complete"},
}


def make_demo_dir():
    """(temporary directory, setup file): the stubs on PATH, Qt settings kept inside."""
    top = os.path.realpath(tempfile.mkdtemp(prefix="emir_demo_", dir="/tmp"))        # the images show this path
    for name in ("bin", "work/emir_mycell", "work/verification/CDLOUT", "work/verification/STREAMOUT"):
        os.makedirs(os.path.join(top, name))
    for name in ("mylib/mycell", "mylib/mycell_tb", "mylib/bias", "mylib/buffer", "otherlib/inv"):
        for view in ("schematic", "layout", "symbol"):
            os.makedirs(os.path.join(top, "work", Extraction().lib_dir, name, view))
    for command, stub in (("xcalibre", "fake_xcalibre.py"), ("vcd2vec", "fake_vcd2vec.py"), ("xa", "fake_xa.py")):
        script = os.path.join(top, "bin", command)
        with open(script, "w", encoding="utf-8") as fh:
            fh.write('#!/bin/sh\nexec %s %s "$@"\n' % (shlex.quote(sys.executable),
                                                       shlex.quote(os.path.join(ROOT, "tests", stub))))
        os.chmod(script, 0o755)
    for name, text in FILES.items():
        with open(os.path.join(top, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    blocks = blockfiles.root_of(os.path.join(top, "work"))
    for name, text in BLOCKS.items():
        os.makedirs(os.path.dirname(os.path.join(blocks, name)), exist_ok=True)
        with open(os.path.join(blocks, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    os.symlink(BLOCK_LINK[1], os.path.join(blocks, BLOCK_LINK[0]))
    path = os.path.join(top, "work", "emirtool.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(SETUP, fh)
    os.environ["PATH"] = os.path.join(top, "bin") + os.pathsep + os.environ.get("PATH", "")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(top, "config")
    os.environ.update({"FAKE_XCALIBRE": "sleep=0.4", "FAKE_XCALIBRE_LPE_DATE": "20261223", "_EMIRTOOL_DATE": "20261223",
                       "FAKE_VCD2VEC": "", "FAKE_XA": "sleep=0.4"})
    for name in ("FAKE_XCALIBRE_TRACE", "FAKE_XCALIBRE_LPE_OUT", "FAKE_VCD2VEC_TRACE", "FAKE_XA_TRACE"):
        os.environ.pop(name, None)
    return top, path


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
    top, setup_path = make_demo_dir()        # before Qt: the environment is set here
    written = []
    try:
        from emirtool.gui.qt import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["make_screenshots"])

        def handler(mode, context, message):
            if not any(m in message for m in QT_NOISE):
                sys.stderr.write("Qt: %s\n" % message)
        QtCore.qInstallMessageHandler(handler)
        from emirtool import prep, xcalibre
        from emirtool.gui import theme
        from emirtool.gui.app import open_setup
        from emirtool.gui.mainwindow import MainWindow
        theme.apply(app, "light", persist=False)
        setup = open_setup(setup_path)
        win = MainWindow(setup)
        win.resize(*SIZE)
        win.show()

        def save(name, widget=win):
            spin(app, lambda: False, 0.4)
            path = os.path.join(out, name + ".png")
            if widget.grab().save(path, "PNG"):
                written.append(name)
                print("%-20s %4d x %-4d %7.1f kB" % (name + ".png", widget.width(), widget.height(),
                                                     os.path.getsize(path) / 1024.0))

        def passes(word):
            """Run the current tab; False (and why) when its verdict is not PASS."""
            win.run()
            done = spin(app, lambda: not win.running, 60)
            text = win.statusBar().currentMessage()
            if done and text.startswith(word):
                return True
            print("error: the demo run did not pass: %s" % text)
            return False

        def question():
            """The open question before a second run; it is answered with Cancel."""
            box = app.activeModalWidget()
            if box is not None:
                save(NAMES[2], box)
                box.reject()

        def pwra_row(state):
            """The row of the config table that switches the config file on, set as a click on it does."""
            table = win.prep.cfg.table
            row = [k for k, _ in setup.extraction.cfg].index(xcalibre.PWRA_KEY)
            table.item(row, 1).setCheckState(state)
            table.setCurrentCell(row, 1)
            win.refresh()
        checked = QtCore.Qt.CheckState
        win.prep.select("lpe")                    # as the tool starts: the three extraction steps, no config file
        pwra_row(checked.Unchecked)
        if passes("PREP PASS"):
            save(NAMES[0])
        for name in ("CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds"):
            os.unlink(os.path.join(top, "work", "verification", name))
        for row in range(len(prep.STEPS)):
            win.prep.table.item(row, 0).setCheckState(checked.Checked)
        pwra_row(checked.Checked)
        good = passes("PREP PASS")
        win.prep.select("lpe")
        if good:
            save(NAMES[1])
            QtCore.QTimer.singleShot(300, question)
            win.run()                             # returns after the question
        win.prep.select("sig")
        save(NAMES[3])
        win.tabs.setCurrentIndex(1)
        save(NAMES[4])
        good = passes("RUN PASS")
        bar = win.run_tab.page.verticalScrollBar()
        bar.setValue(bar.maximum())
        if good:
            save(NAMES[5])
        grid = mapfiles.power_grid()              # all tables of a run list the same resistors
        for name, text in (("irms", grid), ("imax", grid), ("vmax", mapfiles.grid_drops(grid))):
            with open(os.path.join(win.last_output, "xa-NETA_%s.ascii" % name), "w", encoding="utf-8") as fh:
                fh.write(text)
        win.tabs.setCurrentIndex(2)               # fills in the folder of the run above
        tab = win.results
        tab.files.setCurrentCell(2, 0)
        tab.load()
        if spin(app, lambda: tab.data is not None and not tab.map.busy(), 20):
            save(NAMES[6])
            tab.layers.selectRow(3)
            tab.worst.setCurrentCell(0, 0)
            spin(app, lambda: not tab.map.busy(), 20)
            save(NAMES[7])
        else:
            print("error: the map did not load: %s" % tab.state.text())
        chosen = [r.analysis for r in tab.found.files].index("vmax")
        tab.files.setCurrentCell(chosen, 0)       # the partner file is filled in: the first EM file
        tab.load()
        if spin(app, lambda: tab.data is not None and tab.data.partner is not None and not tab.map.busy(), 20):
            save(NAMES[8])
        else:
            print("error: the map with a partner file did not load: %s" % tab.state.text())
        win.tabs.setCurrentIndex(3)               # shows the block of the cell
        tab = win.files
        if tab.open_file(os.path.join(tab.root, "mycell", "ra.ratcl")):
            tab.tree.select(tab.tree.files[tab.path])
            tab.edit.go(5, 0, 0)
            tab.edit.insertPlainText("# second window from the initial run\n")
            save(NAMES[9])
            tab.save()                            # the window then closes without a question
        else:
            print("error: the file did not open: %s" % tab.last_message)
        win.close()
        QtCore.qInstallMessageHandler(None)
    finally:
        shutil.rmtree(top, ignore_errors=True)
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description="Regenerate the README screenshots (synthetic data only).")
    ap.add_argument("--out", default=os.path.join(HERE, "screenshots"), help="output directory")
    out = os.path.abspath(ap.parse_args(argv).out)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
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
