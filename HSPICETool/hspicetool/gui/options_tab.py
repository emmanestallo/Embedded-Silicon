"""
options_tab.py -- simulator command, .OPTION settings, extra lines and the netlist-strip report.

The Options model knows post, post_version, probe (Outputs tab), values (key -> text, '' = bare
key) and raw_lines. The common keys below are presentation only: they edit `values`; every
other key is kept in the 'more options' field. The strip report is the rewrite report of the
deck of the first run (deck.build_deck -> netlist.rewrite_body), so nothing is stripped silently.
"""
import re
from collections import OrderedDict

from pyqtgraph.Qt import QtCore, QtWidgets

from ..netlist import OWNED_OPTION_KEYS, split_kv, tokenize
from .widgets import CheckedEdit, combo, hint, set_combo_text

Qt = QtCore.Qt

__all__ = ["OptionsTab", "COMMON_OPTIONS"]

# (key, label, kind, choices, help) -- standard HSPICE .OPTION keys; values are written as typed
COMMON_OPTIONS = (
    ("RUNLVL", "Run level", "choice", ("", "1", "2", "3", "4", "5", "6"),
     "Speed/accuracy trade-off of the transient time step control; empty = HSPICE default."),
    ("METHOD", "Integration method", "choice", ("", "TRAP", "GEAR", "BDF"), "Transient integration method."),
    ("ACCURATE", "ACCURATE", "bool", (), "Tighter accuracy settings (written as the bare key)."),
    ("SCALE", "SCALE", "num", (), "Element scale factor for W, L, AD ... (e.g. 1e-6 when sizes are in um)."),
)
_COMMON_KEYS = {k.lower() for k, *_ in COMMON_OPTIONS}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse_options(text):
    """'key=value key2 ...' -> (OrderedDict, None) or (None, message)."""
    out = OrderedDict()
    for tok in tokenize((text or "").strip()):
        kv = split_kv(tok)
        k, v = (kv[0], kv[1]) if kv else (tok, "")
        if not _IDENT.match(k):
            return None, "%r is not an option name" % k
        if k.lower() in OWNED_OPTION_KEYS:
            return None, "%s is set by HSPICETool (POST / POST_VERSION here, PROBE on the Outputs tab)" % k
        if k.lower() in _COMMON_KEYS:
            return None, "%s has its own control above" % k
        out[k] = v
    return out, None


class OptionsTab(QtWidgets.QWidget):
    def __init__(self, win, parent=None):
        super(OptionsTab, self).__init__(parent)
        self.win = win
        self._busy = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)

        sim = QtWidgets.QGroupBox("Simulator")
        f = QtWidgets.QFormLayout(sim)
        f.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.command = CheckedEdit(check=lambda t: None if t.strip() else "the simulator command is empty",
                                   tip="Command line of the simulator, e.g. hspice, a full path or a queue "
                                       "wrapper. HSPICETool adds -i <deck>.sp -o <deck> [-mt N].")
        self.command.edited.connect(self._sim_edited)
        f.addRow("Command", self.command)
        self.extra_args = CheckedEdit(tip="Further arguments appended to every simulator call")
        self.extra_args.edited.connect(self._sim_edited)
        f.addRow("Extra arguments", self.extra_args)
        self.threads = QtWidgets.QSpinBox()
        self.threads.setRange(0, 256)
        self.threads.setSpecialValueText("off")
        self.threads.setToolTip("-mt N: threads per simulation (0 = not given)")
        self.threads.valueChanged.connect(lambda _v: self._sim_edited())
        f.addRow("Threads (-mt)", self.threads)
        pj = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(pj)
        h.setContentsMargins(0, 0, 0, 0)
        self.parallel = QtWidgets.QSpinBox()
        self.parallel.setRange(1, 64)
        self.parallel.valueChanged.connect(lambda _v: self._sim_edited())
        h.addWidget(self.parallel)
        h.addWidget(hint("each job takes a licence", wrap=False))
        h.addStretch(1)
        f.addRow("Parallel jobs", pj)
        lay.addWidget(sim)

        opt = QtWidgets.QGroupBox(".OPTION")
        g = QtWidgets.QFormLayout(opt)
        g.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.post = combo(["2: ASCII (read by the waveform viewer)", "1: binary (not read by the viewer)",
                           "0: no waveform files"], data=[2, 1, 0])
        self.post.setToolTip("POST: waveform file format")
        self.post.currentIndexChanged.connect(lambda _i: self._opt_edited())
        g.addRow("POST", self.post)
        self.post_version = combo(["2001", "9601"], data=[2001, 9601])
        self.post_version.setToolTip("POST_VERSION of the waveform files")
        self.post_version.currentIndexChanged.connect(lambda _i: self._opt_edited())
        g.addRow("POST_VERSION", self.post_version)
        self.common = {}
        for key, label, kind, choices, hlp in COMMON_OPTIONS:
            if kind == "choice":
                w = combo([c or "(default)" for c in choices], data=list(choices))
                w.currentIndexChanged.connect(lambda _i: self._opt_edited())
            elif kind == "bool":
                w = QtWidgets.QCheckBox()
                w.toggled.connect(lambda _on: self._opt_edited())
            else:
                w = CheckedEdit(placeholder="(default)")
                w.edited.connect(lambda _t: self._opt_edited())
            w.setToolTip(hlp)
            lab = QtWidgets.QLabel(label)
            lab.setToolTip(hlp)
            g.addRow(lab, w)
            self.common[key] = w
        self.more = CheckedEdit(check=lambda t: parse_options(t)[1], placeholder="key=value key ...",
                                tip="Further options written into the .OPTION line (a bare key is a flag)")
        self.more.edited.connect(lambda _t: self._opt_edited())
        g.addRow("More options", self.more)
        g.addRow(QtWidgets.QLabel("Other option lines (written verbatim, one per line)"))
        self.raw = QtWidgets.QPlainTextEdit()
        self.raw.setPlaceholderText(".OPTION ...")
        self.raw.setMaximumHeight(60)
        self.raw.textChanged.connect(self._raw_edited)
        g.addRow(self.raw)
        lay.addWidget(opt)

        ex = QtWidgets.QGroupBox("Extra lines")
        v = QtWidgets.QVBoxLayout(ex)
        v.addWidget(hint("Written after the netlist and the design variables, before the analyses: stimuli, "
                         ".IC/.NODESET, .DATA blocks, RF sources (RF Analyses > Insert source…)."))
        self.extra = QtWidgets.QPlainTextEdit()
        self.extra.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.extra.setMinimumHeight(110)
        self.extra.textChanged.connect(self._extra_edited)
        v.addWidget(self.extra)
        lay.addWidget(ex)

        st = QtWidgets.QGroupBox("Netlist controls")
        v = QtWidgets.QVBoxLayout(st)
        self.strip = QtWidgets.QCheckBox("Comment out analyses, .TEMP, probes, measures and output options found "
                                         "in the netlist")
        self.strip.toggled.connect(self._strip_toggled)
        v.addWidget(self.strip)
        v.addWidget(hint("Every change made to the netlist text in the deck (first run) is listed here with its "
                         "line number and reason:"))
        self.report = QtWidgets.QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.report.setMinimumHeight(90)
        v.addWidget(self.report)
        lay.addWidget(st)
        lay.addStretch(1)
        self.load()

    # ---- rendering
    def load(self):
        self._busy = True
        s = self.win.setup
        self.command.setText(s.simulator.command)
        self.extra_args.setText(s.simulator.extra_args)
        self.threads.setValue(s.simulator.threads)
        self.parallel.setValue(s.simulator.parallel_jobs)
        o = s.options
        if not set_combo_text(self.post, None, o.post):
            self.post.addItem("%d" % o.post, o.post)
            self.post.setCurrentIndex(self.post.count() - 1)
        if not set_combo_text(self.post_version, None, o.post_version):
            self.post_version.addItem("%d" % o.post_version, o.post_version)
            self.post_version.setCurrentIndex(self.post_version.count() - 1)
        low = OrderedDict((k.lower(), (k, v)) for k, v in o.values.items())
        for key, label, kind, choices, hlp in COMMON_OPTIONS:
            w = self.common[key]
            present = key.lower() in low
            val = low[key.lower()][1] if present else ""
            if kind == "choice":
                if not set_combo_text(w, None, val):
                    w.addItem(val, val)
                    w.setCurrentIndex(w.count() - 1)
            elif kind == "bool":
                w.setChecked(present and val.strip().lower() not in ("0", "no", "false", "off"))
            else:
                w.setText(val)
        self.more.setText(" ".join(k if v == "" else "%s=%s" % (k, v) for k, v in o.values.items()
                                   if k.lower() not in _COMMON_KEYS))
        self.raw.setPlainText("\n".join(o.raw_lines))
        if self.extra.toPlainText() != s.extra_lines:
            self.extra.setPlainText(s.extra_lines)
        self.strip.setChecked(s.strip_netlist_controls)
        self._busy = False
        self.update_report()

    def update_report(self):
        rep = self.win.first_deck_report()
        if rep is None:
            self.report.setPlainText("(computed in the background once the netlist has been read)")
        else:
            self.report.setPlainText("\n".join(str(c) for c in rep) if rep else "(no change)")

    def on_setup_changed(self, what):
        if what == "all":
            self.load()
        elif what == "extra":
            if self.extra.toPlainText() != self.win.setup.extra_lines:
                self._busy = True
                self.extra.setPlainText(self.win.setup.extra_lines)
                self._busy = False
        elif what == "deck":
            self.update_report()

    def focus_extra(self):
        self.extra.setFocus()
        c = self.extra.textCursor()
        c.movePosition(c.MoveOperation.End if hasattr(c, "MoveOperation") else c.End)
        self.extra.setTextCursor(c)
        self.extra.ensureCursorVisible()

    # ---- edits
    def _sim_edited(self, *_a):
        if self._busy:
            return
        sim = self.win.setup.simulator
        sim.command = self.command.text().strip() or sim.command
        sim.extra_args = self.extra_args.text().strip()
        sim.threads = self.threads.value()
        sim.parallel_jobs = self.parallel.value()
        self.win.changed("simulator")

    def _opt_edited(self):
        if self._busy:
            return
        o = self.win.setup.options
        o.post = int(self.post.currentData())
        o.post_version = int(self.post_version.currentData())
        vals = OrderedDict()
        for key, label, kind, choices, hlp in COMMON_OPTIONS:
            w = self.common[key]
            if kind == "choice":
                v = w.currentData() or ""
                if v:
                    vals[key] = v
            elif kind == "bool":
                if w.isChecked():
                    vals[key] = ""
            elif w.text().strip():
                vals[key] = w.text().strip()
        more, err = parse_options(self.more.text())
        if err is not None:          # keep the previous extra keys while the field is invalid
            more = OrderedDict((k, v) for k, v in o.values.items() if k.lower() not in _COMMON_KEYS)
        vals.update(more)
        o.values = vals
        self.win.changed("options")

    def _raw_edited(self):
        if self._busy:
            return
        self.win.setup.options.raw_lines = [ln.rstrip() for ln in self.raw.toPlainText().splitlines()
                                            if ln.strip()]
        self.win.changed("options")

    def _extra_edited(self):
        if self._busy:
            return
        self.win.setup.extra_lines = self.extra.toPlainText()
        self.win.changed("extra", source=self)

    def _strip_toggled(self, on):
        if self._busy:
            return
        self.win.setup.strip_netlist_controls = bool(on)
        self.win.changed("options")
