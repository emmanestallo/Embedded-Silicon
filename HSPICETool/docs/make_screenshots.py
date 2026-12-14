#!/usr/bin/env python3
"""
make_screenshots.py -- regenerate the screenshots of the HSPICETool user guide (README.md).

Synthetic data only: a generic demo netlist and model files written into a temporary directory
(tempfile.mkdtemp(prefix="hspice_demo_")), tests/fake_hspice.py as the simulator (started through a
wrapper named `hspice` on a temporary PATH, with the `* FAKE: demo` directive), and the closed-form
data sets of hspicetool/gui/viewer/demo.py. No PDK file, no simulator, no design data is used.
Qt settings go to the temporary directory (XDG_CONFIG_HOME), so the user's settings are not touched.

Usage (from the HSPICETool directory):

    PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 docs/make_screenshots.py [--out DIR]
        [--only NAME ...] [--keep]

    --out DIR      output directory (default docs/screenshots beside this script)
    --only NAME    regenerate only these images (file names without .png)
    --keep         keep the temporary demo directory and print its path

Output: one PNG per name in NAMES, light theme, setup window 860 x 700 (the log window, which the demo run
opens, takes the same size), viewer 1500 x 900, each PNG
saved by Qt and re-compressed losslessly with Pillow when Pillow is installed (optimize=True, native size).
Prints one line per image and the final line
    PASS: <n>/<n> screenshots written, <total> MB in <dir>
or FAIL with the missing names. Exit code 0 PASS, 1 FAIL.
"""
import argparse
import os
import shutil
import stat
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

SETUP_SIZE = (860, 700)
VIEWER_SIZE = (1500, 900)
MAX_TOTAL_MB = 3.0

SETUP_NAMES = ("setup_analyses", "setup_rf", "setup_corners", "setup_variables", "setup_outputs", "setup_options",
               "setup_gmid", "setup_deck", "setup_run", "setup_log")
VIEWER_NAMES = ("viewer_transient", "viewer_bode", "viewer_montecarlo", "viewer_histogram", "viewer_measures",
                "viewer_smith", "viewer_spectrum", "viewer_eye", "viewer_hb", "viewer_phasenoise", "viewer_noisefigure")
NAMES = SETUP_NAMES + VIEWER_NAMES

# ------------------------------------------------------------------------------- demo input files
# A generic two-stage amplifier with level-1 placeholder models: no PDK content.
DEMO_NETLIST = """* two-stage amplifier (HSPICETool demo, generic level-1 models)
.param vdd=0.8 ibias=10u wn=2u wp=4u lch=0.1u cload=50f
vsup vdd 0 dc 'vdd'
vin in 0 dc 0.4 ac 1 pulse(0.35 0.45 1n 20p 20p 2n 4n)
rsrc in a 50
x1 a out vdd 0 ota
cl out 0 'cload'
.subckt ota inp outp vp vn
ib vp nb 'ibias'
mb nb nb vn vn nch w=wn l=lch
m1 n1 inp tail vn nch w=wn l=lch
m2 n2 ref tail vn nch w=wn l=lch
mt tail nb vn vn nch w=wn l=lch
m3 n1 n1 vp vp pch w=wp l=lch
m4 n2 n1 vp vp pch w=wp l=lch
m5 outp n2 vp vp pch w=wp l=lch
m6 outp nb vn vn nch w=wn l=lch
cc n2 outp 100f
vref ref 0 dc 0.4
.ends ota
.tran 10p 5n
.end
"""
# gm/Id testbench following the GMIDTool contract (gate = vgs, drain = vds; PMOS from vdd)
GMID_NETLIST = """* gm/Id testbench (HSPICETool demo, generic level-1 models)
.param vdd=0.8 vgs=0.4 vds=0.4 lch=0.1u
vg g 0 'vgs'
vd d 0 'vds'
vgp gp 0 'vdd-vgs'
vdp dp 0 'vdd-vds'
vsp sp 0 'vdd'
mn d g 0 0 nch w=1u l=lch
mp dp gp sp sp pch w=2u l=lch
.end
"""
MODEL = ".model nch nmos level=1 vto=0.3 kp=200u\n.model pch pmos level=1 vto=-0.3 kp=80u\n"
CORE_LIB = "".join(".lib %s\n%s.endl %s\n" % (s, MODEL, s) for s in ("tt", "ss", "ff", "sf", "fs"))
RES_LIB = "".join(".lib %s\n.endl %s\n" % (s, s) for s in ("res_typ", "res_slow", "res_fast"))


def write(path, text):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def make_demo_dir():
    """Temporary demo directory: netlists, model files, fake `hspice` on PATH, stub GMIDTool, Qt settings."""
    d = tempfile.mkdtemp(prefix="hspice_demo_")
    write(os.path.join(d, "demo_amp.sp"), DEMO_NETLIST)
    write(os.path.join(d, "gmid", "gmid_tb.sp"), GMID_NETLIST)
    write(os.path.join(d, "models", "core.lib"), CORE_LIB)
    write(os.path.join(d, "models", "res.lib"), RES_LIB)
    wrapper = write(os.path.join(d, "bin", "hspice"),
                    '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, os.path.join(ROOT, "tests", "fake_hspice.py")))
    os.chmod(wrapper, os.stat(wrapper).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    write(os.path.join(d, "GMIDTool", "gmid_char.py"), "# stub for the screenshots\n")
    os.makedirs(os.path.join(d, "GMIDTool", "gui_qt"))
    os.environ["PATH"] = os.path.join(d, "bin") + os.pathsep + os.environ.get("PATH", "")
    os.environ["GMIDTOOL_HOME"] = os.path.join(d, "GMIDTool")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(d, "config")
    return d


# ------------------------------------------------------------------------------- Qt helpers
class Shooter(object):
    def __init__(self, app, out_dir, only):
        self.app, self.out, self.only, self.written = app, out_dir, set(only or ()), []

    def wanted(self, *names):
        return not self.only or any(n in self.only for n in names)

    def pump(self, n=8, dt=0.02):
        for _ in range(n):
            self.app.processEvents()
            time.sleep(dt)

    def save(self, widget, name):
        if self.only and name not in self.only:
            return
        self.pump()
        path = os.path.join(self.out, name + ".png")
        if not widget.grab().save(path, "PNG"):
            print("error: cannot save %s" % path)
            return
        optimise(path)
        self.written.append(name)
        print("%-20s %4d x %-4d %7.1f kB" % (name + ".png", widget.width(), widget.height(),
                                             os.path.getsize(path) / 1024.0))


def optimise(path):
    """Lossless re-compression at the native size (Pillow optional)."""
    try:
        from PIL import Image
    except ImportError:
        return
    img = Image.open(path)
    img.load()
    img.save(path, "PNG", optimize=True)


QT_NOISE = ("propagateSizeHints", "does not support raise()", "does not support grabbing")


def quiet_qt():
    """Drop the messages the offscreen platform plugin prints for every window; keep the others."""
    from pyqtgraph.Qt import QtCore

    def handler(mode, context, message):
        if not any(m in message for m in QT_NOISE):
            sys.stderr.write("Qt: %s\n" % message)
    QtCore.qInstallMessageHandler(handler)


def spin(app, cond, timeout):
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return cond()


# ------------------------------------------------------------------------------- setup window
def demo_setup(d):
    from hspicetool import setup as S
    from hspicetool.analyses import Sweep
    nl = os.path.join(d, "demo_amp.sp")
    s = S.Setup.new(nl)
    m1 = s.add_model(os.path.join(d, "models", "core.lib"), "lib", "tt")
    m2 = s.add_model(os.path.join(d, "models", "res.lib"), "lib", "res_typ")
    s.corners = [S.Corner("tt", True, {}, [27.0, 85.0]),
                 S.Corner("ss", True, {m1.id: "ss", m2.id: "res_slow"}, [-40.0, 125.0], {"vdd": "0.72"}),
                 S.Corner("ff", True, {m1.id: "ff", m2.id: "res_fast"}, [-40.0, 27.0], {"vdd": "0.88"})]
    s.params = [S.Param("vdd", "0.8"), S.Param("ibias", "12u"), S.Param("cload", "50f"),
                S.Param("wn", "3u", False)]
    s.add_analysis("TRAN", {"tstep": "10p", "tstop": "5n"}, Sweep("monte", count="30"))
    s.add_analysis("AC", {"fsweep": "DEC 20 1k 10G"})
    s.add_analysis("NOISE", {"output": "v(out)", "input": "vin"})
    s.add_analysis("HB", {"tones": "1G", "nharms": "8"})
    s.add_analysis("HBNOISE", {"output": "v(out)", "insrc": "rsrc", "fsweep": "LIN 11 0.9g 1.1g"})
    s.monte.seed = "17"
    s.monte.split_jobs = 3
    s.probes = [S.Probe("TRAN", "v(out) v(in)"), S.Probe("AC", "vdb(out) vp(out)"), S.Probe("HB", "v(out)[1]")]
    s.measures = [S.Measure("tdelay", "TRAN", "TRIG v(in) VAL=0.4 RISE=1 TARG v(out) VAL=0.4 FALL=1", True,
                            "", "100p", "s"),
                  S.Measure("gain_dc", "AC", "FIND vdb(out) AT=1k", True, "40", "", "dB"),
                  S.Measure("ugf", "AC", "WHEN vdb(out)=0 FALL=1", True, "1g", "", "Hz")]
    s.options.values["RUNLVL"] = "5"
    s.options.raw_lines = [".OPTION INGOLD=2"]
    s.extra_lines = "* stimulus override\n.IC v(out)=0.4\n"
    s.simulator.command = "hspice"
    s.simulator.parallel_jobs = 2
    s.save(S.default_setup_path(nl))
    return nl


def gmid_setup(d):
    from hspicetool import setup as S
    from hspicetool import gmidlink as gl
    from hspicetool.netlist import scan
    nl = os.path.join(d, "gmid", "gmid_tb.sp")
    s = S.Setup.new(nl)
    s.add_model(os.path.join(d, "models", "core.lib"), "lib", "tt")
    m = s.models[0]
    s.corners = [S.Corner("tt", True, {}, [27.0]), S.Corner("ss", True, {m.id: "ss"}, [125.0]),
                 S.Corner("ff", True, {m.id: "ff"}, [-40.0])]
    s.simulator.command = "hspice"
    s.add_analysis("OP")
    form = gl.suggest(scan(nl))
    form.L = "0.1 0.2 0.5 1"
    form.lut_dir = ""
    s.gmid = form.to_dict()
    s.save(S.default_setup_path(nl))
    return nl


def shoot_setup(sh, d):
    from pyqtgraph.Qt import QtWidgets
    from hspicetool.gui.mainwindow import MainWindow
    app = sh.app
    nl = demo_setup(d)
    w = MainWindow(nl, restore=True)                     # the demo setup saved by demo_setup
    w.resize(*SETUP_SIZE)
    w.show()
    if not w.wait_idle(60):
        print("warning: the setup window did not become idle")
    w.ask = lambda *a, **k: "stop"
    tabs = ("analyses", "rf", "corners", "variables", "outputs", "options")
    for key in tabs:
        name = "setup_" + key
        if not sh.wanted(name):
            continue
        w.show_tab(key)
        if key == "analyses":
            w.main_tab.select(next(e.id for e in w.setup.analyses if e.type == "AC"))
        elif key == "rf":
            w.rf_tab.select(next(e.id for e in w.setup.analyses if e.type == "HB"))
        w.wait_idle()
        sh.save(w, name)
    if sh.wanted("setup_deck"):
        runs = __import__("hspicetool.deck", fromlist=["expand_runs"]).expand_runs(w.setup)
        label = next((r.label for r in runs if r.label.startswith("ss_")), runs[0].label)
        dlg = w.show_deck(select=label)
        dlg.resize(900, 680)
        sh.save(dlg, "setup_deck")
        dlg.close()
    if sh.wanted("setup_run", "setup_log"):
        w.setup.extra_lines += "* FAKE: demo\n* FAKE: sleep 0.1\n* FAKE: warn 1\n"
        w.changed("extra")
        w.wait_idle()
        w.panel.open_after.setChecked(False)
        if not w.run():
            print("error: the demo run did not start")
        elif not spin(app, lambda: getattr(w, "last_summary", None), 300):
            print("error: the demo run did not finish")
        w.show_tab("analyses")
        w.main_tab.select(w.setup.analyses[0].id)
        w.panel.table_section.set_expanded(True)
        w._fit_panel()
        w.wait_idle()
        sh.save(w, "setup_run")
        sh.save(w.log_window, "setup_log")         # opened by the run with the setup window's size
    w.close()
    w.deleteLater()
    sh.pump()

    if sh.wanted("setup_gmid"):
        g = MainWindow(gmid_setup(d), restore=True)
        g.resize(*SETUP_SIZE)
        g.show()
        g.wait_idle(60)
        g.show_tab("gmid")
        g.wait_idle()
        sh.save(g, "setup_gmid")
        g.close()
        g.deleteLater()
        sh.pump()
    QtWidgets.QApplication.instance().processEvents()


# ------------------------------------------------------------------------------- waveform viewer
def new_viewer(sh, mc=True, lna=False):
    """Viewer on the demo data; the two LNA noise runs are hidden unless lna (they have no v(out) and would
    add empty rows to the measurements of the other scenes)."""
    from hspicetool.gui.viewer import WaveViewer, demo
    w = WaveViewer()
    w.resize(*VIEWER_SIZE)
    w.show()
    w.open_demo(mc=mc)
    w.set_specs(demo.SPECS)
    if not lna:
        for lb in ("lna_bias", "lna_freq"):
            w.run_hidden(lb, True)
    sh.pump()
    return w


def hover(w, x, y, strip=0):
    from pyqtgraph.Qt import QtCore
    v = w.current_view()
    sw = v.strips[strip]
    pos = sw.vb.mapViewToScene(QtCore.QPointF(v.vx(x), v.vy(sw.model, y)))
    v.hover(sw, pos)


def done(sh, w, name):
    sh.save(w, name)
    w.close()
    w.deleteLater()
    sh.pump()


def shoot_viewer(sh):
    from pyqtgraph.Qt import QtCore
    from hspicetool.gui.viewer import WaveViewer, demo
    from hspicetool.gui.viewer import compute as C
    from hspicetool.gui.viewer.model import Trace

    if sh.wanted("viewer_transient"):
        w = new_viewer(sh, mc=False)             # the three corner runs, without the Monte Carlo set
        w.plot_for_all_runs([{"dataset": "tt_27", "analysis": "tran", "name": "v(out)"}])
        w.plot_signals([{"dataset": "tt_27", "analysis": "tran", "name": "v(sin)"}], "new")
        v = w.current_view()
        v.fit()
        v.place_cursor("A", 25e-9)
        v.place_cursor("B", 45e-9)
        w.evaluate_calc("risetime(v(out))")
        hover(w, 70e-9, 0.6)
        done(sh, w, "viewer_transient")

    if sh.wanted("viewer_bode"):
        w = new_viewer(sh)
        w.bode({"dataset": "tt_27", "analysis": "ac", "name": "v(out)"})
        v = w.current_view()
        v.fit()
        for e in ("pm(v(out))", "ugf(v(out))", "dcgain(v(out))"):
            w.evaluate_calc(e)
        v.place_cursor("A", 2.3e6)
        done(sh, w, "viewer_bode")

    if sh.wanted("viewer_montecarlo"):
        w = WaveViewer()
        w.resize(*VIEWER_SIZE)
        w.show()
        w.open_datasets([demo.monte_carlo()], "mc")
        w.set_specs(demo.SPECS)
        t = w.plot_signals([{"dataset": "mc_tt", "analysis": "tran", "name": "v(out)"}], "new")[0]
        w.apply_members(t.id, None, envelope=True)
        v = w.current_view()
        v.fit()
        sh.pump()
        c = w.result(v.graph, t).curves[17]
        hover(w, 14e-9, C.value_at(c, 14e-9))
        done(sh, w, "viewer_montecarlo")

    if sh.wanted("viewer_histogram"):
        w = WaveViewer()
        w.resize(*VIEWER_SIZE)
        w.show()
        w.open_datasets([demo.monte_carlo()], "mc")
        w.set_specs(demo.SPECS)
        w.histogram_scalar("mc_tt", "offset")
        sh.pump()
        hv = w.current_view()
        hv._moved(hv.pi.vb.mapViewToScene(QtCore.QPointF(1.2e-3, 30)))
        done(sh, w, "viewer_histogram")

    if sh.wanted("viewer_measures"):
        w = new_viewer(sh)
        w.plot_for_all_runs([{"dataset": "tt_27", "analysis": "ac", "name": "v(out)"}])
        w.tabs.setCurrentWidget(w.measures_view)
        done(sh, w, "viewer_measures")

    if sh.wanted("viewer_smith"):
        w = new_viewer(sh)
        w.plot_signals([{"dataset": "load_rl", "analysis": "sparam", "name": "s11"}], "new")
        w.current_view().place_cursor("A", 2e9)
        w.current_view().place_cursor("B", 6e9)
        w.rf_plot([{"dataset": "load_rl", "analysis": "sparam", "name": "s11"},
                   {"dataset": "load_rl", "analysis": "sparam", "name": "s22"}], "smith")
        sv = w.current_view()
        sh.pump()
        gam = demo.s11_rl(5e9)
        sv._moved(sv.pi.vb.mapViewToScene(QtCore.QPointF(gam.real, gam.imag)))
        done(sh, w, "viewer_smith")

    if sh.wanted("viewer_spectrum"):
        w = new_viewer(sh)
        base = Trace(dataset="adc_test", analysis="tran", source="v(adc)")
        w.add_spectrum(base, {"window": "hann", "n": 0, "x1": None, "x2": None, "scale": "dBc"})
        done(sh, w, "viewer_spectrum")

    if sh.wanted("viewer_eye"):
        w = new_viewer(sh)
        base = Trace(dataset="serdes", analysis="tran", source="v(rx)")
        w.add_eye(base, {"period": demo.UI, "offset": -0.5 * demo.UI, "nui": 2, "threshold": None})
        done(sh, w, "viewer_eye")

    if sh.wanted("viewer_hb"):
        w = new_viewer(sh)
        w.plot_signals([{"dataset": "pa_hb", "analysis": "hb", "name": "v(out)"}], "new", members=[5, 6])
        w.plot_signals([{"dataset": "pa_hb", "analysis": "hb", "name": "p(out)"}], "new", members=[6])
        v = w.current_view()
        v.fit()
        hover(w, 3e9, -20)
        done(sh, w, "viewer_hb")

    if sh.wanted("viewer_phasenoise"):
        w = new_viewer(sh)
        t = w.plot_signals([{"dataset": "vco_pn", "analysis": "pn", "name": "phnoise"}], "new")[0]
        v = w.current_view()
        v.fit()
        v.place_cursor("A", 1e4)
        v.place_cursor("B", 1e7)
        w.add_jitter(t, demo.PN_F0, 1e4, 1e7)
        hover(w, 1e6, -110)
        done(sh, w, "viewer_phasenoise")

    if sh.wanted("viewer_noisefigure"):
        w = new_viewer(sh, mc=False, lna=True)
        w.lna_summary("lna_bias", "ac")             # NFmin, NF [dB10] and S21, G_AS against vg; cursor A at the minimum
        sh.pump()
        hover(w, 0.7, 1.0)
        done(sh, w, "viewer_noisefigure")


# ------------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description="Regenerate the HSPICETool documentation screenshots "
                                             "(synthetic data only).")
    ap.add_argument("--out", default=os.path.join(HERE, "screenshots"), help="output directory")
    ap.add_argument("--only", nargs="+", metavar="NAME", choices=NAMES, help="regenerate only these images")
    ap.add_argument("--keep", action="store_true", help="keep the temporary demo directory")
    args = ap.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYQTGRAPH_QT_LIB", "PyQt5")
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    d = make_demo_dir()                      # before Qt: XDG_CONFIG_HOME, PATH and GMIDTOOL_HOME are set here
    try:
        from pyqtgraph.Qt import QtWidgets
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["make_screenshots"])
        app.setApplicationName("HSPICETool")
        app.setOrganizationName("EmbeddedSilicon")
        quiet_qt()
        from hspicetool.gui import theme
        from hspicetool.gui.viewer import style
        theme.apply(app, "light", persist=False)
        style.configure_pyqtgraph()
        sh = Shooter(app, out, args.only)
        if sh.wanted(*SETUP_NAMES):
            shoot_setup(sh, d)
        if sh.wanted(*VIEWER_NAMES):
            shoot_viewer(sh)
    finally:
        if args.keep:
            print("demo directory kept: %s" % d)
        else:
            shutil.rmtree(d, ignore_errors=True)
    wanted = [n for n in NAMES if not args.only or n in args.only]
    missing = [n for n in wanted if n not in sh.written]
    total = sum(os.path.getsize(os.path.join(out, n + ".png")) for n in NAMES
                if os.path.isfile(os.path.join(out, n + ".png"))) / 1e6
    if missing:
        print("FAIL: %d/%d screenshots written, missing: %s" % (len(wanted) - len(missing), len(wanted),
                                                                 " ".join(missing)))
        return 1
    if total > MAX_TOTAL_MB:
        print("FAIL: %d/%d screenshots written, but %.2f MB in %s exceeds %.1f MB" % (
            len(wanted), len(wanted), total, out, MAX_TOTAL_MB))
        return 1
    print("PASS: %d/%d screenshots written, %.2f MB in %s" % (len(wanted), len(wanted), total, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
