"""
forms.py -- analysis form generated from an AnalysisDef (fields, sweep editor, statement preview).

Nothing here knows HSPICE syntax: the statement preview is analyses.emit(), the messages are
analyses.validate(); a field is outlined red when a message names its label. The form writes
every edit straight into the AnalysisEntry it was built for (values as text, '' kept explicitly
so a cleared required field stays cleared) and emits `changed`.

The host (the main window) provides: netlist, analysis_context(), pick(mode, parent) -> text|None.
"""
import re

from pyqtgraph.Qt import QtCore, QtWidgets

from .. import analyses as an
from .widgets import CheckedEdit, Section, combo, set_combo_text, hint, err_label, tool_button, fit_text

Qt = QtCore.Qt

__all__ = ["AnalysisForm", "FreqSweepEdit", "SweepEditor", "PICKER_KINDS", "one_line", "summary"]

# field kind -> picker mode of the netlist browser
PICKER_KINDS = {"node": "node", "nodes": "nodes", "outvar": "outvar", "outvars": "outvars",
                "vsource": "vsource", "isource": "isource", "source": "source", "element": "element",
                "port": "port", "param": "param", "sweepvar": "sweepvar"}
_SWEEP_LABELS = (("none", "None"), ("param", "Parameter"), ("data", "Data (.DATA block)"),
                 ("monte", "Monte Carlo"))
_FS_TYPES = ("DEC", "OCT", "LIN", "POI")


def one_line(d):
    """One-line description of a definition: the help text before 'Syntax:'."""
    text = (d.help or "").split("Syntax:")[0].strip()
    return text or d.label


def summary(entry, ctx):
    """Short text of an entry for the list: emit() lines without the leading dot, lower-case keyword."""
    try:
        lines = an.emit(entry, ctx)
    except Exception as e:                       # unknown type etc.
        return "(%s)" % e
    out = []
    for ln in lines:
        parts = ln.split(None, 1)
        if parts:
            out.append(parts[0].lstrip(".").lower() + ((" " + parts[1]) if len(parts) > 1 else ""))
    return "; ".join(out)


def _split(text):
    return [t for t in re.split(r"[\s,]+", (text or "").strip()) if t]


# ======================================================================== freqsweep
class FreqSweepEdit(QtWidgets.QWidget):
    """Compact frequency sweep: type, points, start, stop (POI: a value list). `changed(text)`."""
    changed = QtCore.Signal(str)

    def __init__(self, required=True, unit="Hz", parent=None):
        super(FreqSweepEdit, self).__init__(parent)
        self.required = required
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        items = ([] if required else ["(none)"]) + list(_FS_TYPES) + ["text"]
        self.type = combo(items)
        self.type.setToolTip("DEC/OCT: points per decade/octave; LIN: total points; POI: list of values; "
                             "text: the sweep as typed")
        self.points = CheckedEdit(placeholder="points")
        self.start = CheckedEdit(placeholder="start " + unit)
        self.stop = CheckedEdit(placeholder="stop " + unit)
        self.values = CheckedEdit(placeholder="values, e.g. 1k 10k 100k")
        self.raw = CheckedEdit(placeholder="sweep text")
        self.points.setMaximumWidth(70)
        for w in (self.type, self.points, self.start, self.stop, self.values, self.raw):
            lay.addWidget(w, 1 if w in (self.start, self.stop, self.values, self.raw) else 0)
        self._busy = False
        self.type.currentIndexChanged.connect(self._type_changed)
        for w in (self.points, self.start, self.stop, self.values, self.raw):
            w.edited.connect(lambda _t: self._emit())
        self.set_text("")

    def edits(self):
        return [self.points, self.start, self.stop, self.values, self.raw]

    def set_text(self, text):
        self._busy = True
        toks = _split(text)
        typ = toks[0].upper() if toks else ""
        for w in self.edits():
            w.setText("")
        if not toks:
            self.type.setCurrentIndex(self.type.findText(_FS_TYPES[0] if self.required else "(none)"))
        elif typ in ("DEC", "OCT", "LIN") and len(toks) <= 4:
            self.type.setCurrentIndex(self.type.findText(typ))
            for w, v in zip((self.points, self.start, self.stop), toks[1:]):
                w.setText(v)
        elif typ == "POI":
            vals = toks[1:]
            if len(vals) >= 2 and re.match(r"^\d+$", vals[0]) and int(vals[0]) == len(vals) - 1:
                vals = vals[1:]
            self.type.setCurrentIndex(self.type.findText("POI"))
            self.values.setText(" ".join(vals))
        else:
            self.type.setCurrentIndex(self.type.findText("text"))
            self.raw.setText(" ".join(text.split()))
        self._show()
        self._busy = False

    def text(self):
        t = self.type.currentText()
        if t == "(none)":
            return ""
        if t == "text":
            return self.raw.text().strip()
        if t == "POI":
            v = " ".join(_split(self.values.text()))
            return ("POI " + v) if v else ""
        parts = [w.text().strip() for w in (self.points, self.start, self.stop)]
        if not any(parts):
            return ""
        return " ".join([t] + [p for p in parts if p])

    def set_error(self, on):
        for w in self.edits():
            w.set_error("see the message under the form" if on and not w.isHidden() else None)

    def _show(self):
        t = self.type.currentText()
        for w in (self.points, self.start, self.stop):
            w.setVisible(t in ("DEC", "OCT", "LIN"))
        self.values.setVisible(t == "POI")
        self.raw.setVisible(t == "text")
        self.points.setPlaceholderText({"DEC": "pts/dec", "OCT": "pts/oct"}.get(t, "points"))

    def _type_changed(self, _i):
        if self._busy:
            return
        self._show()
        self._emit()

    def _emit(self):
        if not self._busy:
            self.changed.emit(self.text())


# ======================================================================== sweep editor
class SweepEditor(QtWidgets.QGroupBox):
    """The SWEEP clause of an analysis: None / Parameter / Data / Monte Carlo. Edits entry.sweep."""
    changed = QtCore.Signal()

    def __init__(self, host, d, entry, parent=None):
        super(SweepEditor, self).__init__("Sweep", parent)
        self.host, self.d, self.entry = host, d, entry
        self._cache = {}
        self._busy = True
        # rows are separate widgets (not QFormLayout rows): hidden QFormLayout rows keep their spacing in Qt 5
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(4)

        def add_row(label, w):
            row = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            lab = QtWidgets.QLabel(label)
            lab.setMinimumWidth(96)
            lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(lab)
            h.addWidget(w, 1)
            lay.addWidget(row)
            return lab, row
        own = dict(d.sweep_labels)
        kinds = [(k, own.get(k, lab)) for k, lab in _SWEEP_LABELS if k in d.sweep_kinds]
        self.kind = combo([lab for _, lab in kinds], data=[k for k, _ in kinds])
        self.kind.setToolTip("Second sweep of the analysis (SWEEP clause). Monte Carlo is switched on here.")
        add_row("Kind", self.kind)
        # parameter sweep
        self.var = CheckedEdit(placeholder="parameter, source or TEMP")
        self.var_pick = tool_button("…", lambda: self._pick(self.var, "sweepvar"), "Choose from the netlist")
        self.var_row = self._with_button(self.var, self.var_pick)
        self.ptype = combo(list(an.SWEEP_TYPES))
        self.start = CheckedEdit(placeholder="start")
        self.stop = CheckedEdit(placeholder="stop")
        self.step = CheckedEdit(placeholder="points or step")
        self.values = CheckedEdit(placeholder="values for POI")
        self.data = CheckedEdit(placeholder="name of a .DATA block (extra lines or netlist)")
        self.count = CheckedEdit(placeholder="number of samples")
        self.firstrun = CheckedEdit(placeholder="optional, default 1")
        self.mlist = CheckedEdit(placeholder="optional explicit list, e.g. 1:10 15 20:30")
        self.rows = {}
        for key, label, w in (("var", "Variable", self.var_row), ("type", "Type", self.ptype),
                              ("start", "Start", self.start), ("stop", "Stop", self.stop),
                              ("step", "Points / step", self.step), ("values", "Values", self.values),
                              ("data", "DATA", self.data), ("count", "Samples", self.count),
                              ("firstrun", "First run", self.firstrun), ("list", "Sample list", self.mlist)):
            self.rows[key] = add_row(label, w)
        self.note = hint("")
        lay.addWidget(self.note)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.ptype.currentIndexChanged.connect(lambda _i: self._edited())
        for w in (self.var, self.start, self.stop, self.step, self.values, self.data, self.count, self.firstrun,
                  self.mlist):
            w.edited.connect(lambda _t: self._edited())
        self.load()

    @staticmethod
    def _with_button(edit, btn):
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        h.addWidget(edit, 1)
        h.addWidget(btn)
        return w

    def _pick(self, edit, mode):
        v = self.host.pick(mode, self)
        if v:
            edit.setText(v)
            self._edited()

    def load(self):
        self._busy = True
        sw = self.entry.sweep
        kind = sw.kind if sw is not None and sw.kind in self.d.sweep_kinds else "none"
        set_combo_text(self.kind, None, kind)
        sw = sw or an.Sweep()
        self.var.setText(sw.var)
        set_combo_text(self.ptype, (sw.type or "LIN").upper())
        self.start.setText(sw.start)
        self.stop.setText(sw.stop)
        self.step.setText(sw.step)
        self.values.setText(sw.values)
        self.data.setText(sw.data)
        self.count.setText(sw.count)
        self.firstrun.setText(sw.firstrun)
        self.mlist.setText(sw.list)
        self._show()
        self._busy = False

    def current_kind(self):
        return self.kind.currentData()

    def _show(self):
        k = self.current_kind()
        typ = self.ptype.currentText()
        vis = {"var": k == "param", "type": k == "param", "start": k == "param" and typ != "POI",
               "stop": k == "param" and typ != "POI", "step": k == "param" and typ != "POI",
               "values": k == "param" and typ == "POI", "data": k == "data", "count": k == "monte",
               "firstrun": k == "monte", "list": k == "monte"}
        for key, (lab, w) in self.rows.items():
            lab.setVisible(vis[key])
            w.setVisible(vis[key])
        self.rows["step"][0].setText("Step" if typ == "STEP" else "Points")
        notes = {"monte": "Monte Carlo samples: SWEEP MONTE=n [firstrun=k]. Seed, sampling and the split into "
                          "parallel jobs are on the Variables tab.",
                 "data": "The .DATA block goes into the extra lines (Options tab) or stays in the netlist.",
                 "param": "", "none": ""}
        self.note.setText(notes.get(k, ""))
        self.note.setVisible(bool(self.note.text()))

    def _kind_changed(self, _i):
        if self._busy:
            return
        old = self.entry.sweep
        if old is not None:
            self._cache[old.kind] = old
        self._show()
        self._edited()

    def _edited(self):
        if self._busy:
            return
        self._show()
        k = self.current_kind()
        if k == "none":
            self.entry.sweep = None
        else:
            sw = an.Sweep(kind=k, var=self.var.text().strip(), type=self.ptype.currentText(),
                          start=self.start.text().strip(), stop=self.stop.text().strip(),
                          step=self.step.text().strip(), values=self.values.text().strip(),
                          data=self.data.text().strip(), count=self.count.text().strip(),
                          firstrun=self.firstrun.text().strip(), list=self.mlist.text().strip())
            self.entry.sweep = sw
        self.changed.emit()

    def mark(self, messages):
        sweep_msgs = [m for m in messages if m.startswith("sweep") or m.startswith("Monte Carlo")]
        targets = {"variable": self.var, "start": self.start, "stop": self.stop, "points": self.step,
                   "step": self.step, "POI": self.values, "DATA": self.data, "samples": self.count,
                   "firstrun": self.firstrun, "list": self.mlist}
        for w in targets.values():
            w.set_error(None)
        for m in sweep_msgs:
            for key, w in targets.items():
                if key in m:
                    w.set_error(m)


# ======================================================================== form
class AnalysisForm(QtWidgets.QWidget):
    """Form of one analysis entry. `changed` after every edit (the entry is already updated)."""
    changed = QtCore.Signal()

    def __init__(self, host, entry, parent=None):
        super(AnalysisForm, self).__init__(parent)
        self.host = host
        self.entry = entry
        self.d = an.get(entry.type)
        self.widgets = {}          # field name -> input widget
        self.labels = {}
        self._busy = True
        d = self.d
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 6)
        head = QtWidgets.QLabel("%s  (%s)" % (d.label, d.statement))
        head.setObjectName("title")
        lay.addWidget(head)
        lay.addWidget(hint(one_line(d)))
        if d.unchecked:
            self.unchecked = QtWidgets.QLabel("Syntax not verified against the manual: " + d.unchecked_note)
            self.unchecked.setObjectName("warn")
            self.unchecked.setWordWrap(True)
            lay.addWidget(self.unchecked)
        else:
            self.unchecked = None
        notes = QtWidgets.QLabel(d.help + (("\n\nResult files: " + d.outputs_hint) if d.outputs_hint else ""))
        notes.setWordWrap(True)
        notes.setObjectName("hint")
        notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notes = Section("Syntax and notes", notes, expanded=False)
        lay.addWidget(self.notes)

        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for f in d.fields:
            w, inp = self._field_widget(f)
            lab = QtWidgets.QLabel(self._label_text(f))
            tip = f.help + (("\n\nNot verified against the manual: " + f.unchecked_note) if f.unchecked else "")
            lab.setToolTip(tip)
            if hasattr(inp, "set_tip"):
                inp.set_tip(tip)
            else:
                inp.setToolTip(tip)
            form.addRow(lab, w)
            self.widgets[f.name] = inp
            self.labels[f.name] = lab
        lay.addLayout(form)
        if len(d.sweep_kinds) > 1:
            self.sweep = SweepEditor(host, d, entry)
            self.sweep.changed.connect(self._edited)
            lay.addWidget(self.sweep)
        else:
            self.sweep = None
        lay.addWidget(QtWidgets.QLabel("Statement"))
        self.preview = QtWidgets.QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.preview.setToolTip("Exactly what goes into the deck (analyses.emit)")
        lay.addWidget(self.preview)
        self.messages = err_label("")
        lay.addWidget(self.messages)
        self.ok = hint("")
        lay.addWidget(self.ok)
        lay.addStretch(1)
        self.load()
        self._busy = False
        self.refresh()

    # ---- construction
    @staticmethod
    def _label_text(f):
        t = f.label
        if f.unit:
            t += " [%s]" % f.unit
        if f.required:
            t += " *"
        return t

    def _field_widget(self, f):
        k = f.kind
        if k == "bool":
            cb = QtWidgets.QCheckBox()
            cb.toggled.connect(lambda on, n=f.name: self._set(n, "1" if on else ""))
            return cb, cb
        if k == "choice":
            items, data = [], []
            if not f.required or not f.default:
                items.append("(default)")
                data.append("")
            items += list(f.choices)
            data += list(f.choices)
            cb = combo(items, data=data)
            cb.currentIndexChanged.connect(lambda _i, n=f.name, c=cb: self._set(n, c.currentData() or ""))
            return cb, cb
        if k == "freqsweep":
            fs = FreqSweepEdit(f.required, f.unit or "Hz")
            fs.changed.connect(lambda t, n=f.name: self._set(n, t))
            return fs, fs
        ed = CheckedEdit(placeholder=f.default if f.default and not f.required else "")
        ed.edited.connect(lambda t, n=f.name: self._set(n, t.strip()))
        if k in PICKER_KINDS:
            btn = tool_button("…", lambda n=f.name, m=PICKER_KINDS[k]: self._pick(n, m),
                              "Choose from the netlist")
            w = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)
            h.addWidget(ed, 1)
            h.addWidget(btn)
            return w, ed
        return ed, ed

    def _pick(self, name, mode):
        v = self.host.pick(mode, self)
        if v:
            f = self.d.field(name)
            cur = self.value_text(name)
            if f.kind in ("nodes", "outvars") and cur:
                v = cur + " " + v
            self.set_value(name, v)

    # ---- values
    def value_text(self, name):
        w = self.widgets[name]
        if isinstance(w, QtWidgets.QCheckBox):
            return "1" if w.isChecked() else ""
        if isinstance(w, QtWidgets.QComboBox):
            return w.currentData() or ""
        if isinstance(w, FreqSweepEdit):
            return w.text()
        return w.text().strip()

    def set_value(self, name, text):
        """Set a field as if the user typed it (updates the entry, preview and messages)."""
        self._busy = True
        self._show_value(self.d.field(name), text)
        self._busy = False
        self._set(name, self.value_text(name))

    def _show_value(self, f, v):
        w = self.widgets[f.name]
        if isinstance(w, QtWidgets.QCheckBox):
            w.setChecked(str(v).strip().lower() in ("1", "true", "yes", "on"))
        elif isinstance(w, QtWidgets.QComboBox):
            if not set_combo_text(w, None, v):
                low = {str(c).lower(): c for c in f.choices}
                if str(v).lower() in low:
                    set_combo_text(w, None, low[str(v).lower()])
                elif v:
                    w.addItem("%s (not a listed choice)" % v, v)
                    w.setCurrentIndex(w.count() - 1)
        elif isinstance(w, FreqSweepEdit):
            w.set_text(v)
        else:
            w.setText(v)

    def load(self):
        busy = self._busy
        self._busy = True
        vals = self.entry.values
        for f in self.d.fields:
            v = vals[f.name] if f.name in vals else f.default
            self._show_value(f, "" if v is None else str(v))
        if self.sweep is not None:
            self.sweep.load()
        self._busy = busy

    def _set(self, name, text):
        if self._busy:
            return
        self.entry.values[name] = text
        self._edited()

    def _edited(self):
        if self._busy:
            return
        self.refresh()
        self.changed.emit()

    # ---- preview and messages
    def refresh(self):
        ctx = self.host.analysis_context()
        try:
            text = "\n".join(an.emit(self.entry, ctx))
        except Exception as e:
            text = "(cannot write the statement: %s)" % e
        self.preview.setPlainText(text)
        fit_text(self.preview, 1, 5)
        msgs = an.validate(self.entry, ctx)
        self.mark(msgs)
        self._mode_fields()
        self.messages.setText("\n".join("• " + m for m in msgs))
        self.messages.setVisible(bool(msgs))
        self.ok.setText("" if msgs else "Complete: no problem found in this analysis.")
        self.ok.setVisible(not msgs)
        return msgs

    def _mode_fields(self):
        """Disable the fields of the modes not selected (analyses decides which; SN/SNOSC)."""
        off = an.mode_excluded_fields(self.d, self.entry)
        for f in self.d.fields:
            on = f.name not in off
            self.widgets[f.name].setEnabled(on)
            self.labels[f.name].setEnabled(on)

    def mark(self, msgs):
        for f in self.d.fields:
            bad = [m for m in msgs if m == f.label + " is required" or m.startswith(f.label + ":")]
            w = self.widgets[f.name]
            if isinstance(w, CheckedEdit):
                w.set_error(bad[0] if bad else None)
            elif isinstance(w, FreqSweepEdit):
                w.set_error(bool(bad))
        if self.sweep is not None:
            self.sweep.mark(msgs)

    def preview_text(self):
        return self.preview.toPlainText()

    def message_lines(self):
        t = self.messages.text()
        return [ln[2:] for ln in t.splitlines()] if t else []
