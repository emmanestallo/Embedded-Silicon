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
    prep_extraction_plain.png  Preprocessing tab, step Parasitic extraction without the config file, after its run
    prep_extraction.png   the same with the config file, after a chain in which every step ended 'ok'
    prep_overwrite.png    the question before a run that finds result files
    prep_signals.png      Preprocessing tab, step Signal file
    waves_tab.png         Waves tab after an initial run with the text waveform file: the first peak of the supply
                          current between the cursors
    run_setup.png         Run tab in EM/IR mode, before a run, with the time windows added from the Waves tab
    run_result.png        Run tab after a passing run, scrolled to the control files and the time windows
    results_map.png       Results tab with an invented power grid that has a hot spot
    results_layer.png     the same with one layer highlighted and the worst row selected
    results_irdrop.png    an IR-drop map of the same grid with the shapes of an EM table, after a click in the map
    viewer.png            the window of emirview.py on the folder of all runs, with the same IR-drop map
    files_tab.png         Files tab with a modified file of the block of the cell
Prints one line per image and the final line
    PASS: 12/12 screenshots written, <total> MB in <dir>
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

NAMES = ("prep_extraction_plain", "prep_extraction", "prep_overwrite", "prep_signals", "waves_tab", "run_setup",
         "run_result", "results_map", "results_layer", "results_irdrop", "viewer", "files_tab")
SIZE = (1200, 820)
QT_NOISE = ("propagateSizeHints", "does not support raise()", "does not support grabbing")
# the files a real flow brings along, all invented: the work area `work` with the config file of the extraction and the
# rule file at its top and one block folder per cell, which is the EMIR folder of the run and is shown by the tab Files
RA_TCL = """# EM/IR setup, synthetic
temp 125
source ../../rules.tcl

# time windows of the peak supply current
swin 1n 2n
"""
DECK = "* synthetic deck\n.include 'I0.subckt'\n.tran 10n 2.5u\n.end\n"
STIMULUS = "* synthetic stimulus\nVA A 0 PWL 0 0 10n 0 10.1n 0.9\nVB B 0 0.9\n"
XA_CFG = "set_ra_option -pwra 1 -ratcl ra.ratcl\n"
FILES = {"work/emir.cfg": "# synthetic\nTARGET_PWRA: YES\n", "work/rules.tcl": "# synthetic\n",
         "work/models.list": "// synthetic\n"}
BLOCKS = {                                                # the deck of mycell is written by the run
    "mycell/mycell.pins.sig": "#in A\n#in VDD\n#in VSS\n#out B<3:0>\n",
    "mycell/mycell.vcd": "$timescale 1ps $end\n$scope module tb $end\n$scope module dut $end\n$upscope $end\n"
                         "$upscope $end\n$enddefinitions $end\n#0\n",
    "mycell/stimulus.sp": STIMULUS, "mycell/ra.ratcl": RA_TCL, "mycell/xa.cfg": XA_CFG, "mycell/waves.bin": "\0\1\2",
    "blk_a/blk_a_emir.sp": DECK, "blk_a/ra.ratcl": RA_TCL, "blk_a/xa.cfg": XA_CFG,
    "blk_b/blk_b_emir.sp": DECK, "blk_b/stimulus.sp": STIMULUS,
}
BLOCK_LINK = ("mycell/models.list", "../../models.list")                      # (link, file it leads to)
SETUP = {
    "version": 5,
    "extraction": {"lib": "mylib", "cell": "mycell"},
    "sig": {"vih": "0.9", "voh": "0.9", "scope": "tb.dut"},
    "vec": {"vcd_file": "{cell}.vcd"},
    "run": {"rundir": "emir_runs/{cell}", "mode": "initial", "wave_text": True, "tran_step": "10n", "tran_stop": "2.5u",
            "models": "models.list", "use_vec": True, "supplies": [["VSS", "0", False], ["VDD", "0.9", True]],
            "done_text": "run complete"},
}


def make_demo_dir():
    """(temporary directory, setup file): the stubs on PATH, Qt settings kept inside."""
    top = os.path.realpath(tempfile.mkdtemp(prefix="emir_demo_", dir="/tmp"))        # the images show this path
    for name in ("bin", "work/verification/CDLOUT", "work/verification/STREAMOUT"):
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
                       "FAKE_XCALIBRE_CFG_DIR": os.path.join(top, "work"),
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
        from emirtool import prep
        from emirtool.gui import theme
        from emirtool.gui.app import open_setup
        from emirtool.gui.mainwindow import MainWindow
        from emirtool.gui.viewerwindow import ViewerWindow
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

        def load(view, analysis):
            """Load the table of an analysis in a viewer once its search has ended; False when that fails."""
            if not spin(app, lambda: view.search is None and view.found is not None, 20):
                return False
            view.files.setCurrentCell([r.analysis for r in view.found.files].index(analysis), 0)
            view.load()
            if spin(app, lambda: view.task is None and not view.map.busy(), 20) and view.data is not None:
                return True
            print("error: the map of %s did not load: %s" % (analysis, view.notice.full_text()))
            return False

        checked = QtCore.Qt.CheckState
        win.prep.select("lpe")                    # as the tool starts: the three extraction steps, no config file
        if passes("PREP PASS"):
            save(NAMES[0])
        for name in ("CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds"):
            os.unlink(os.path.join(top, "work", "verification", name))
        for row in range(len(prep.STEPS)):
            win.prep.table.item(row, 0).setCheckState(checked.Checked)
        win.binder.widgets["target_pwra"][0].click()          # the check box of the config file
        win.refresh()
        good = passes("PREP PASS")
        win.prep.select("lpe")
        if good:
            save(NAMES[1])
            win.prep.select("sig")
            save(NAMES[3])
            win.prep.select("lpe")                # the question comes last: it leaves its answer in the status bar
            QtCore.QTimer.singleShot(300, question)
            win.run()                             # returns after the question
        win.tabs.setCurrentIndex(1)               # the initial run, with the check box of the waveform file on
        if passes("RUN PASS"):
            win.tabs.setCurrentIndex(2)           # fills in the folder of that run
            tab = win.waves
            tab.load()
            if spin(app, lambda: tab.data is not None and tab.task is None, 20):
                tab.plot.set_cursor(0, 540)
                tab.plot.set_cursor(1, 660)
                save(NAMES[4])
                tab.add_window()
                tab.plot.set_cursor(0, 1640)      # the second peak of fake_xa.py
                tab.plot.set_cursor(1, 1760)
                tab.add_window()                  # the status bar names the row
            else:
                print("error: the waveforms did not load: %s" % tab.state.text())
        win.tabs.setCurrentIndex(1)
        for key, value in (("run.mode", "emir"), ("run.wave_text", False)):
            win.binder.edit(key, value)
        win.refresh()
        save(NAMES[5])
        good = passes("RUN PASS")
        bar = win.run_tab.page.verticalScrollBar()
        bar.setValue(bar.maximum())
        if good:
            save(NAMES[6])
        grid = mapfiles.power_grid()              # all tables of a run list the same resistors
        for name, text in (("irms", grid), ("imax", grid), ("vmax", mapfiles.grid_drops(grid))):
            with open(os.path.join(win.last_output, "xa-NETA_%s.ascii" % name), "w", encoding="utf-8") as fh:
                fh.write(text)
        win.tabs.setCurrentIndex(3)               # fills in the folder of the run above
        view = win.results.view
        if load(view, "irms"):
            save(NAMES[7])
            view.layers.selectRow(3)
            view.rows.setCurrentCell(0, 0)
            spin(app, lambda: not view.map.busy(), 20)
            save(NAMES[8])
        if load(view, "vmax"):                    # 'Shapes from' is filled in: the first EM table
            view._clicked(1275000, 875000, view.map.view.scale)       # a via and its wires at the hot spot
            save(NAMES[9])
        other = os.path.join(top, "work", "emir_runs", "blk_a", "emir", "blk_a", "run001")       # an older run
        os.makedirs(other)
        shutil.copy(os.path.join(win.last_output, "xa-NETA_imax.ascii"), other)
        os.utime(os.path.join(other, "xa-NETA_imax.ascii"), (1, 1))
        viewer = ViewerWindow(os.path.join(top, "work", "emir_runs"))
        viewer.resize(*SIZE)
        viewer.show()
        if load(viewer.view, "vmax"):
            save(NAMES[10], viewer)
        viewer.close()
        win.tabs.setCurrentIndex(4)               # shows the block of the cell
        tab = win.files
        if tab.open_file(os.path.join(tab.root, "mycell", "ra.ratcl")):
            tab.tree.select(tab.tree.files[tab.path])
            tab.edit.go(5, 0, 0)
            tab.edit.insertPlainText("# read off the initial run on the tab Waves\n")
            save(NAMES[11])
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
