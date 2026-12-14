"""
dialogs.py -- small dialogs of the viewer: trace style, family members, spectrum, eye diagram, plot against,
harmonic vs sweep, frequency of a harmonic vs sweep, integrated jitter and CSV export. Each returns plain values;
the window applies them.
"""
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from ...units import parse_eng, format_eng, format_spice
from . import compute as C
from . import style
from .style import E

WINDOWS = ("hann", "rect", "hamming", "blackman", "blackmanharris", "flattop", "kaiser8.6", "kaiser16")
WIDTHS = ((1.0, "thin (1 px)"), (1.5, "normal (1.5 px)"), (2.5, "bold (2.5 px)"))


def _eng(v, unit=""):
    """Field text that parse_eng reads back: SPICE suffixes ('1meg', not '1M' which SPICE reads as milli)."""
    return "" if v is None else format_spice(v)


def _num(text, allow_empty=True):
    t = (text or "").strip()
    if not t:
        if allow_empty:
            return None
        raise ValueError("a value is needed")
    return parse_eng(t)


class _Dialog(QtWidgets.QDialog):
    def __init__(self, parent, title):
        super(_Dialog, self).__init__(parent)
        self.setWindowTitle(title)
        self.lay = QtWidgets.QVBoxLayout(self)
        self.form = QtWidgets.QFormLayout()
        self.lay.addLayout(self.form)
        self.err = QtWidgets.QLabel("")
        self.err.setObjectName("calcError")
        self.err.setWordWrap(True)

    def finish(self, buttons=None, hint=None):
        if hint:
            h = QtWidgets.QLabel(hint)
            h.setObjectName("hint")
            h.setWordWrap(True)
            self.lay.addWidget(h)
        self.lay.addWidget(self.err)
        self.bb = QtWidgets.QDialogButtonBox(buttons or (E.Ok | E.Cancel))
        self.bb.accepted.connect(self._ok)
        self.bb.rejected.connect(self.reject)
        self.lay.addWidget(self.bb)

    def _ok(self):
        try:
            self.result_value = self.collect()
        except ValueError as e:
            self.err.setText(str(e))
            return
        self.accept()

    def collect(self):
        return None

    def run(self):
        """exec the dialog -> collected value or None."""
        if style.exec_(self) == E.DialogAccepted:
            return self.result_value
        return None


# ============================================================================ trace style
class _Preview(QtWidgets.QWidget):
    def __init__(self, dlg):
        super(_Preview, self).__init__()
        self.dlg = dlg
        self.setMinimumHeight(28)

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), style.qcolor(style.c("plotBG")))
        p.setRenderHint(E.Antialiasing, True)
        p.setPen(self.dlg.preview_pen())
        y = self.height() // 2
        p.drawLine(10, y, self.width() - 10, y)
        p.end()


class TraceStyleDialog(_Dialog):
    """Colour (a palette slot that follows the theme, or a custom colour), width, line style, sample markers."""

    def __init__(self, parent, trace):
        super(TraceStyleDialog, self).__init__(parent, "Trace style — %s" % trace.label)
        self.trace = trace
        self.custom = trace.color
        self.colour = QtWidgets.QComboBox()
        for k, col in enumerate(style.palette()):
            pm = QtGui.QPixmap(16, 12)
            pm.fill(style.qcolor(col))
            self.colour.addItem(QtGui.QIcon(pm), "palette %d" % (k + 1), k)
        self.colour.addItem("custom…", -1)
        slot = trace.slots[0] % 8 if trace.slots else 0
        self.colour.setCurrentIndex(self.colour.count() - 1 if trace.color else slot)
        self.colour.activated.connect(self._colour)
        self.form.addRow("Colour", self.colour)
        self.width = QtWidgets.QComboBox()
        for w, txt in WIDTHS:
            self.width.addItem(txt, w)
        self.width.setCurrentIndex(min(range(len(WIDTHS)), key=lambda i: abs(WIDTHS[i][0] - trace.width)))
        self.form.addRow("Width", self.width)
        self.dash = QtWidgets.QComboBox()
        for d in ("auto", "solid", "dashed", "dotted"):
            self.dash.addItem(d, d)
        self.dash.setCurrentIndex(["auto", "solid", "dashed", "dotted"].index(trace.dash))
        self.form.addRow("Style", self.dash)
        self.markers = QtWidgets.QCheckBox("Show the samples as dots")
        self.markers.setChecked(bool(trace.markers))
        self.form.addRow("Markers", self.markers)
        self.preview = _Preview(self)
        self.form.addRow("Preview", self.preview)
        for w in (self.width, self.dash):
            w.currentIndexChanged.connect(lambda *_: self.preview.update())
        self.markers.toggled.connect(lambda *_: self.preview.update())
        self.finish(E.Ok | E.Cancel | E.Reset)
        self.bb.button(E.Reset).clicked.connect(self._reset)

    def _colour(self, idx):
        if self.colour.itemData(idx) == -1:
            c = QtWidgets.QColorDialog.getColor(style.qcolor(self.custom or style.trace_color(0)), self, "Trace colour")
            if c.isValid():
                self.custom = c.name()
        else:
            self.custom = None
        self.preview.update()

    def _reset(self):
        self.custom = None
        self.colour.setCurrentIndex(self.trace.slots[0] % 8 if self.trace.slots else 0)
        self.width.setCurrentIndex(1)
        self.dash.setCurrentIndex(0)
        self.markers.setChecked(False)
        self.preview.update()

    def preview_pen(self):
        d = self.dash.currentData()
        col = self.custom if self.colour.currentData() == -1 and self.custom else style.trace_color(
            max(0, self.colour.currentData()))
        return style.pen(col, self.width.currentData(), "solid" if d == "auto" else d, cosmetic=False)

    def collect(self):
        slot = self.colour.currentData()
        return {"color": self.custom if slot == -1 else None, "slot": None if slot == -1 else slot,
                "width": self.width.currentData(), "dash": self.dash.currentData(), "markers": self.markers.isChecked()}


# ============================================================================ family members
class FamilyMembersDialog(_Dialog):
    """Members of a swept signal by index list or value list/range; optional mean ± 3σ envelope."""

    def __init__(self, parent, table, trace):
        super(FamilyMembersDialog, self).__init__(parent, "Family members — %s" % trace.label)
        self.table = table
        n = table.n_members()
        self.list = QtWidgets.QListWidget()
        sel = set(range(n)) if trace.members is None else set(trace.members)
        for m in range(n):
            lab = table.member_label(m).replace(" @ ", "") or "member %d" % m
            it = QtWidgets.QListWidgetItem("%d   %s" % (m, lab))
            it.setFlags(E.ItemIsEnabled | E.ItemIsUserCheckable)
            it.setCheckState(E.Checked if m in sel else E.Unchecked)
            self.list.addItem(it)
        self.lay.insertWidget(0, self.list, 1)
        self.indices = QtWidgets.QLineEdit()
        self.indices.setPlaceholderText("e.g. 0, 3, 5-9")
        self.form.addRow("Indices", self.indices)
        self.values = QtWidgets.QLineEdit()
        self.values.setPlaceholderText("e.g. 27, 85   or   0..50   (%s)" % (table.sweep_name or "sweep value"))
        self.form.addRow("Values", self.values)
        row = QtWidgets.QHBoxLayout()
        for txt, fn in (("All", lambda: self._check(range(n))), ("None", lambda: self._check([])),
                        ("Apply list", self._apply)):
            b = QtWidgets.QPushButton(txt)
            b.setProperty("secondary", True)
            b.clicked.connect(fn)
            row.addWidget(b)
        self.lay.addLayout(row)
        self.envelope = QtWidgets.QCheckBox("Mean ± 3σ envelope across the members (common x grid, interpolated)")
        self.envelope.setChecked(bool(trace.envelope))
        self.lay.addWidget(self.envelope)
        self.finish(hint="Up to 12 members are drawn as separate traces; more become one semi-transparent bundle "
                         "with the member under the mouse highlighted.")

    def _check(self, members):
        s = set(members)
        for m in range(self.list.count()):
            self.list.item(m).setCheckState(E.Checked if m in s else E.Unchecked)

    def _apply(self):
        try:
            picks = set()
            if self.indices.text().strip():
                picks.update(C.parse_indices(self.indices.text(), self.list.count()))
            if self.values.text().strip():
                picks.update(C.select_by_values(self.values.text(), self.table.sweep_values))
            self._check(picks)
            self.err.setText("")
        except ValueError as e:
            self.err.setText(str(e))

    def collect(self):
        members = [m for m in range(self.list.count()) if self.list.item(m).checkState() == E.Checked]
        if not members:
            raise ValueError("select at least one member")
        return {"members": None if len(members) == self.list.count() else members,
                "envelope": self.envelope.isChecked()}


# ============================================================================ spectrum
class SpectrumDialog(_Dialog):
    def __init__(self, parent, trace_label, x1, x2, defaults=None):
        super(SpectrumDialog, self).__init__(parent, "Spectrum — %s" % trace_label)
        d = defaults or {}
        self.window = QtWidgets.QComboBox()
        self.window.setEditable(True)
        self.window.addItems(WINDOWS)
        self.window.setCurrentText(d.get("window", "hann"))
        self.window.setToolTip("rect, hann, hamming, blackman, blackmanharris, flattop or kaiser<beta>")
        self.form.addRow("Window", self.window)
        self.n = QtWidgets.QLineEdit(str(d.get("n", 0)))
        self.n.setToolTip("0: the samples as they are when uniform, else the next power of two (at most 2^20)")
        self.form.addRow("Points (0 = auto)", self.n)
        self.x1 = QtWidgets.QLineEdit(_eng(x1))
        self.x2 = QtWidgets.QLineEdit(_eng(x2))
        self.form.addRow("From", self.x1)
        self.form.addRow("To", self.x2)
        self.scale = QtWidgets.QComboBox()
        self.scale.addItems(["dBV", "dBc", "linear"])
        self.scale.setCurrentText(d.get("scale", "dBV"))
        self.form.addRow("Y scale", self.scale)
        self.finish(hint="The window [From, To] is the record (default: cursors A–B if both are set, else the visible "
                         "x range). For clean THD/SNR use coherent sampling: an integer number of signal periods in "
                         "the record and a uniform time step (.tran with a fixed step and .option delmax); otherwise "
                         "leakage spreads the tone and the window choice matters (flattop for amplitudes, "
                         "blackmanharris for a low noise floor). dBV is 20·log10 of the peak amplitude in volts.")

    def collect(self):
        try:
            win = self.window.currentText().strip() or "hann"
            from ...wavemath.spectrum import parse_window
            parse_window(win)
        except Exception as e:
            raise ValueError(str(e))
        n = int(parse_eng(self.n.text() or "0"))
        x1, x2 = _num(self.x1.text()), _num(self.x2.text())
        if x1 is not None and x2 is not None and not x1 < x2:
            raise ValueError("From must be below To")
        return {"window": win, "n": n, "x1": x1, "x2": x2, "scale": self.scale.currentText()}


# ============================================================================ eye diagram
class EyeDialog(_Dialog):
    def __init__(self, parent, trace_label, period=None, offset=0.0, nui=1, threshold=None, freq_fn=None):
        super(EyeDialog, self).__init__(parent, "Eye diagram — %s" % trace_label)
        self.freq_fn = freq_fn
        row = QtWidgets.QHBoxLayout()
        self.period = QtWidgets.QLineEdit(_eng(period))
        self.period.setPlaceholderText("e.g. 1n")
        row.addWidget(self.period, 1)
        b = QtWidgets.QPushButton("from frequency()")
        b.setProperty("secondary", True)
        b.setToolTip("UI = 1/frequency(trace): the mean period between rising threshold crossings. Exact for a "
                     "clock; for NRZ data it is the mean spacing of rising edges (a multiple of the UI) — check it.")
        b.clicked.connect(self._from_freq)
        row.addWidget(b)
        self.form.addRow("Period (UI)", row)
        self.offset = QtWidgets.QLineEdit(_eng(offset))
        self.form.addRow("Offset", self.offset)
        self.nui = QtWidgets.QComboBox()
        self.nui.addItems(["1", "2"])
        self.nui.setCurrentText(str(nui))
        self.form.addRow("UI shown", self.nui)
        self.threshold = QtWidgets.QLineEdit(_eng(threshold))
        self.threshold.setPlaceholderText("(max + min)/2")
        self.form.addRow("Threshold", self.threshold)
        from .special import EYE_DEFINITION
        self.finish(hint=EYE_DEFINITION)

    def _from_freq(self):
        if self.freq_fn is None:
            return
        try:
            f = self.freq_fn()
            if f and f > 0:
                self.period.setText(_eng(1.0 / f))
                self.err.setText("")
            else:
                self.err.setText("frequency() found fewer than two rising crossings")
        except Exception as e:
            self.err.setText(str(e))

    def collect(self):
        p = _num(self.period.text(), allow_empty=False)
        if not p > 0:
            raise ValueError("the period must be positive")
        return {"period": p, "offset": _num(self.offset.text()) or 0.0, "nui": int(self.nui.currentText()),
                "threshold": _num(self.threshold.text())}


# ============================================================================ plot against
class PlotAgainstDialog(_Dialog):
    def __init__(self, parent, trace_label, names):
        super(PlotAgainstDialog, self).__init__(parent, "Plot %s against…" % trace_label)
        self.x = QtWidgets.QComboBox()
        self.x.setEditable(True)
        self.x.addItems(list(names))
        self.x.setCurrentText("")
        self.form.addRow("x signal or expression", self.x)
        self.all_runs = QtWidgets.QCheckBox("for all runs")
        self.form.addRow("", self.all_runs)
        self.finish(hint="The curve is yvsy(y, x): drawn in sample order over the sweep of y.")

    def collect(self):
        x = self.x.currentText().strip()
        if not x:
            raise ValueError("enter the x signal or an expression")
        return {"x": x, "all_runs": self.all_runs.isChecked()}


# ============================================================================ harmonic vs sweep
class HarmonicDialog(_Dialog):
    def __init__(self, parent, trace_label, freqs, sweep_name):
        super(HarmonicDialog, self).__init__(parent, "Harmonic vs %s — %s" % (sweep_name or "sweep", trace_label))
        self.combo = QtWidgets.QComboBox()
        f1 = min([f for f in freqs if f > 0] or [1.0])
        for i, f in enumerate(freqs):
            k = f / f1
            self.combo.addItem("#%d   %s   (%s)" % (i, format_eng(f, 5, "Hz"),
                                                    ("k = %d" % round(k)) if abs(k - round(k)) < 1e-6 else
                                                    ("k ≈ %.3g" % k)), i)
        self.combo.setCurrentIndex(1 if len(freqs) > 1 else 0)
        self.form.addRow("Harmonic / mixing product", self.combo)
        self.mode = QtWidgets.QComboBox()
        for m, txt in (("db20", "dB20 (dBV)"), ("mag", "magnitude"), ("phase", "phase"), ("dbm", "dBm (power signals)")):
            self.mode.addItem(txt, m)
        self.form.addRow("Show", self.mode)
        self.finish(hint="One value per sweep member at the chosen frequency index (index 0 is the first frequency "
                         "of the list, DC when present).")

    def collect(self):
        return {"index": self.combo.currentData(), "mode": self.mode.currentData()}


class HarmonicFrequencyDialog(_Dialog):
    """The harmonic whose frequency is plotted against the sweep: an integer 1 … highest (0 = DC is not offered)."""

    def __init__(self, parent, table_label, sweep_name, highest, harmonic=1):
        super(HarmonicFrequencyDialog, self).__init__(parent, "Frequency vs %s — %s" % (sweep_name or "sweep",
                                                                                         table_label))
        self.highest = max(1, int(highest))
        self.spin = QtWidgets.QSpinBox()
        self.spin.setRange(1, self.highest)
        self.spin.setValue(min(max(1, int(harmonic)), self.highest))
        self.form.addRow("Harmonic", self.spin)
        self.finish(hint="One point per sweep member: the frequency of the row whose harmonic index n0 equals the "
                         "chosen harmonic (1 = the fundamental f0, 2 = the second harmonic …; at most %d, the highest "
                         "n0 of the results)." % self.highest)

    def collect(self):
        k = int(self.spin.value())
        if not 1 <= k <= self.highest:
            raise ValueError("the harmonic must be 1 … %d" % self.highest)
        return {"harmonic": k}


# ============================================================================ integrated jitter
class JitterDialog(_Dialog):
    def __init__(self, parent, f0=None, f1=None, f2=None):
        super(JitterDialog, self).__init__(parent, "Integrated jitter between cursors")
        self.f0 = QtWidgets.QLineEdit(_eng(f0))
        self.f0.setPlaceholderText("carrier frequency, e.g. 2.4g")
        self.form.addRow("Carrier f0", self.f0)
        self.f1 = QtWidgets.QLineEdit(_eng(f1))
        self.f2 = QtWidgets.QLineEdit(_eng(f2))
        self.form.addRow("From (offset)", self.f1)
        self.form.addRow("To (offset)", self.f2)
        self.finish(hint=C.JITTER_FORMULA + ". The band defaults to cursors A–B.")

    def collect(self):
        f0 = _num(self.f0.text(), allow_empty=False)
        f1 = _num(self.f1.text(), allow_empty=False)
        f2 = _num(self.f2.text(), allow_empty=False)
        if not (f0 > 0 and 0 < f1 < f2):
            raise ValueError("need f0 > 0 and 0 < From < To")
        return {"f0": f0, "f1": f1, "f2": f2}


# ============================================================================ noise circles
class NoiseCircleDialog(_Dialog):
    """Sweep member, frequency and NF levels above NFmin (dB) of the constant-noise-figure circles."""

    def __init__(self, parent, member_labels, member=0, freq=None, levels=(0.25, 0.5, 1.0, 2.0)):
        super(NoiseCircleDialog, self).__init__(parent, "Noise circles on the Smith chart")
        self.member = QtWidgets.QComboBox()
        self.member.addItems([str(x) for x in member_labels] or ["(not swept)"])
        self.member.setCurrentIndex(max(0, min(int(member), self.member.count() - 1)))
        self.form.addRow("Sweep member", self.member)
        self.freq = QtWidgets.QLineEdit(_eng(freq))
        self.freq.setPlaceholderText("frequency, e.g. 2.4g")
        self.form.addRow("Frequency", self.freq)
        self.levels = QtWidgets.QLineEdit(" ".join("%g" % x for x in levels))
        self.levels.setToolTip("NF above NFmin in dB, separated by blanks")
        self.form.addRow("NF − NFmin [dB]", self.levels)
        self.finish(hint=C.NOISE_CIRCLE_FORMULA + ". Defaults: the member and frequency of the smallest NFmin, "
                                                  "or cursor A. z0 is the Smith chart's reference impedance.")

    def collect(self):
        f = _num(self.freq.text(), allow_empty=False)
        try:
            lv = [float(parse_eng(t)) for t in self.levels.text().replace(",", " ").split()]
        except ValueError:
            raise ValueError("levels: numbers in dB, e.g. 0.25 0.5 1 2")
        if not lv or any(x <= 0 for x in lv):
            raise ValueError("levels must be positive dB values above NFmin")
        return {"member": self.member.currentIndex(), "freq": f, "levels": lv}


# ============================================================================ export
class ExportCsvDialog(_Dialog):
    def __init__(self, parent, default_path):
        super(ExportCsvDialog, self).__init__(parent, "Export visible traces as CSV")
        self.window = QtWidgets.QRadioButton("visible x window")
        self.full = QtWidgets.QRadioButton("full x range")
        self.window.setChecked(True)
        self.form.addRow("Range", self.window)
        self.form.addRow("", self.full)
        row = QtWidgets.QHBoxLayout()
        self.path = QtWidgets.QLineEdit(default_path)
        row.addWidget(self.path, 1)
        b = QtWidgets.QPushButton("…")
        b.setProperty("secondary", True)
        b.clicked.connect(self._browse)
        row.addWidget(b)
        self.form.addRow("File", row)
        self.finish(hint="One x column when all traces share the x samples, else an x/y column pair per trace; "
                         "complex traces as real and imaginary columns.")

    def _browse(self):
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "CSV file", self.path.text(), "CSV (*.csv)")
        if p:
            self.path.setText(p)

    def collect(self):
        p = self.path.text().strip()
        if not p:
            raise ValueError("choose a file")
        return {"path": p, "window": self.window.isChecked()}
