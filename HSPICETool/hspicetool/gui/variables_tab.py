"""
variables_tab.py -- design variables (global .PARAM overrides) and the Monte Carlo settings.

Design variables override the netlist's top-level .PARAMs (the deck writer removes the netlist's
own definition of an overridden name and reports it); a name not in the netlist is allowed and
marked 'new'. Monte Carlo is switched on in the sweep editor of an analysis; this tab holds the
seed, the sampling method, further options and the split into parallel jobs (deck.monte_plan).
"""
import re
from collections import OrderedDict

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import analyses as an
from .. import deck
from ..netlist import split_kv, tokenize
from ..setup import Param
from .widgets import (CheckedEdit, button, check_item, combo, exec_, hint, is_checked, make_table, text_item)

Qt = QtCore.Qt

__all__ = ["VariablesTab", "ImportParamsDialog"]

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# suggestions only (editable combo); the option itself is marked unchecked in analyses.unchecked_report()
SAMPLING_SUGGESTIONS = ("", "SRS", "LHS", "Factorial", "OFAT", "Sobol", "Niederreiter")


def _check_seed(t):
    t = (t or "").strip()
    if not t or t.lower() == "random":
        return None
    if re.match(r"^\d+$", t) and 1 <= int(t) <= 259200:
        return None
    return "seed must be 1..259200 or 'random'"


def _parse_kv(text):
    out = OrderedDict()
    for tok in tokenize((text or "").strip()):
        kv = split_kv(tok)
        if kv is None:
            if _IDENT.match(tok):
                out[tok] = ""
                continue
            return None, "%r is not name=value" % tok
        if not _IDENT.match(kv[0]):
            return None, "%r is not an option name" % kv[0]
        out[kv[0]] = kv[1]
    return out, None


class ImportParamsDialog(QtWidgets.QDialog):
    """Tick the netlist's top-level .PARAMs to override."""

    def __init__(self, netlist, existing, parent=None):
        super(ImportParamsDialog, self).__init__(parent)
        self.setWindowTitle("Import design variables from the netlist")
        self.resize(460, 420)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(hint("Top-level .PARAM statements of the netlist. Ticked names become design variables "
                           "with the netlist's value; change the value on the Variables tab."))
        self.list = QtWidgets.QListWidget()
        have = {e.lower() for e in existing}
        for p in (netlist.params.values() if netlist is not None else []):
            it = QtWidgets.QListWidgetItem("%s = %s" % (p.name, p.value))
            it.setData(Qt.ItemDataRole.UserRole, (p.name, p.value))
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            if p.name.lower() in have:
                it.setFlags(Qt.ItemFlag.ItemIsUserCheckable)
                it.setToolTip("already a design variable")
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                        | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def set_checked(self, names):
        low = {n.lower() for n in names}
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.ItemDataRole.UserRole)[0].lower() in low and it.flags() & Qt.ItemFlag.ItemIsEnabled:
                it.setCheckState(Qt.CheckState.Checked)

    def chosen(self):
        out = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.checkState() == Qt.CheckState.Checked and it.flags() & Qt.ItemFlag.ItemIsEnabled:
                out.append(it.data(Qt.ItemDataRole.UserRole))
        return out


class VariablesTab(QtWidgets.QWidget):
    def __init__(self, win, parent=None):
        super(VariablesTab, self).__init__(parent)
        self.win = win
        self._busy = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.addWidget(QtWidgets.QLabel("Design variables"))
        self.table = make_table(["On", "Name", "Value", "Netlist"], stretch=3, min_rows=3, max_rows=10)
        self.table.setColumnWidth(0, 36)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 160)
        self.table.itemChanged.connect(self._item_changed)
        lay.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(button("Add", self.add_param))
        row.addWidget(button("Delete", self.delete_params))
        row.addWidget(button("Import from netlist…", self.import_dialog,
                             tip="Choose top-level .PARAMs of the netlist to override"))
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(hint("Each enabled variable is written as .PARAM name=value after the netlist; the "
                           "netlist's own definition of that name is removed (listed in the netlist-strip "
                           "report on the Options tab). Corner parameters override these values."))

        grp = QtWidgets.QGroupBox("Monte Carlo")
        g = QtWidgets.QFormLayout(grp)
        g.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.seed = CheckedEdit(check=_check_seed, placeholder="empty: HSPICE default; 1..259200 or random",
                                tip=".OPTION SEED=")
        self.seed.edited.connect(self._monte_edited)
        g.addRow("Seed", self.seed)
        self.sampling = combo(SAMPLING_SUGGESTIONS, editable=True)
        self.sampling.setToolTip(".OPTION SAMPLING_METHOD= (option name and values from general knowledge, "
                                 "not confirmed by the reference: see hspice.py --unchecked)")
        self.sampling.editTextChanged.connect(lambda _t: self._monte_edited())
        g.addRow("Sampling method", self.sampling)
        self.more = CheckedEdit(check=lambda t: _parse_kv(t)[1], placeholder="further options, name=value ...",
                                tip="Further Monte Carlo options written into the .OPTION line")
        self.more.edited.connect(self._monte_edited)
        g.addRow("Other options", self.more)
        self.split = QtWidgets.QSpinBox()
        self.split.setRange(1, 256)
        self.split.setToolTip("Split every Monte Carlo sweep into N runs (MONTE=n firstrun=k); they can run in "
                              "parallel (Options > parallel jobs). Needs plain sample counts.")
        self.split.valueChanged.connect(lambda _v: self._monte_edited())
        g.addRow("Split into N parallel jobs", self.split)
        self.plan = hint("")
        g.addRow(self.plan)
        expl = hint("Monte Carlo is switched on per analysis: choose 'Monte Carlo' in the Sweep box of an "
                    "analysis that supports it (DC, AC, TRAN, TRANNOISE, LIN, HB) and give the number of "
                    "samples. Statistical variations come from the model files.")
        g.addRow(expl)
        self.jump = button("Go to the first analysis that supports Monte Carlo", self.jump_to_monte)
        g.addRow(self.jump)
        lay.addWidget(grp)
        lay.addStretch(1)
        self.load()

    # ---- rendering
    def load(self):
        self._busy = True
        s = self.win.setup
        t = self.table
        t.setRowCount(0)
        for r, p in enumerate(s.params):
            t.insertRow(r)
            t.setItem(r, 0, check_item(p.enabled))
            t.setItem(r, 1, text_item(p.name))
            t.setItem(r, 2, text_item(p.value_text))
            t.setItem(r, 3, text_item("", editable=False))
        self.mark()
        m = s.monte
        self.seed.setText(m.seed)
        self.sampling.setEditText(m.sampling)
        self.more.setText(" ".join(k if v == "" else "%s=%s" % (k, v) for k, v in m.values.items()))
        self.split.setValue(max(1, m.split_jobs))
        self._busy = False
        self.update_plan()

    def mark(self):
        nl = self.win.netlist
        err = QtGui.QBrush(QtGui.QColor(self.win.color("error")))
        dim = QtGui.QBrush(QtGui.QColor(self.win.color("dimFG")))
        busy, self._busy = self._busy, True
        names = [(self.table.item(r, 1).text().strip().lower() if self.table.item(r, 1) else "")
                 for r in range(self.table.rowCount())]
        for r in range(self.table.rowCount()):
            name_it = self.table.item(r, 1)
            note = self.table.item(r, 3)
            name = name_it.text().strip()
            msg = None
            if not _IDENT.match(name):
                msg = "%r is not a valid parameter name" % name
            elif names.count(name.lower()) > 1:
                msg = "%s is defined twice" % name
            name_it.setData(Qt.ItemDataRole.ForegroundRole, err if msg else None)
            name_it.setToolTip(("Problem: " + msg) if msg else "")
            if nl is None:
                note.setText("")
            elif name.lower() in nl.params:
                note.setText("netlist: %s" % nl.params[name.lower()].value)
                note.setData(Qt.ItemDataRole.ForegroundRole, dim)
            else:
                note.setText("new (not in the netlist)")
                note.setData(Qt.ItemDataRole.ForegroundRole, None)
        self._busy = busy

    def update_plan(self):
        chunks, note = deck.monte_plan(self.win.setup)
        if chunks:
            txt = "Split: %d runs per corner and temperature, samples %s." % (
                len(chunks), ", ".join("%d-%d" % (a, a + n - 1) for a, n in chunks))
        elif note:
            txt = note
        elif self.win.setup.monte.split_jobs > 1:
            txt = "No Monte Carlo sweep is enabled, so nothing is split."
        else:
            txt = ""
        self.plan.setText(txt)
        self.plan.setVisible(bool(txt))
        has = any(self._supports_monte(e) for e in self.win.setup.analyses)
        self.jump.setEnabled(has)
        self.jump.setToolTip("" if has else "No analysis in the setup supports a Monte Carlo sweep yet: add a DC, "
                             "AC or TRAN analysis first.")

    @staticmethod
    def _supports_monte(e):
        try:
            return "monte" in an.get(e.type).sweep_kinds
        except KeyError:
            return False

    def on_setup_changed(self, what):
        if what == "all":
            self.load()
        elif what == "netlist":
            self.mark()
        elif what in ("analyses",):
            self.update_plan()

    # ---- edits
    def _item_changed(self, it):
        if self._busy:
            return
        r, c = it.row(), it.column()
        s = self.win.setup
        if not 0 <= r < len(s.params):
            return
        p = s.params[r]
        if c == 0:
            p.enabled = is_checked(it)
        elif c == 1:
            p.name = it.text().strip()
        elif c == 2:
            p.value_text = it.text().strip()
        else:
            return
        self.mark()
        self.win.changed("params")

    def add_param(self, name="", value=""):
        s = self.win.setup
        if not name:
            have = {p.name.lower() for p in s.params}
            n = 1
            while "var%d" % n in have:
                n += 1
            name = "var%d" % n
        s.params.append(Param(name, value, True))
        self.load()
        self.win.changed("params")

    def delete_params(self, rows=None):
        rows = sorted(rows if rows is not None else {i.row() for i in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            self.win.status("Select the variables to delete first.")
            return
        for r in rows:
            if 0 <= r < len(self.win.setup.params):
                del self.win.setup.params[r]
        self.load()
        self.win.changed("params")

    def import_dialog(self):
        if self.win.netlist is None:
            self.win.status("The netlist has not been read yet.")
            return
        dlg = ImportParamsDialog(self.win.netlist, [p.name for p in self.win.setup.params], self)
        if exec_(dlg) == QtWidgets.QDialog.DialogCode.Accepted:
            self.import_params(dlg.chosen())

    def import_params(self, pairs):
        s = self.win.setup
        have = {p.name.lower() for p in s.params}
        n = 0
        for name, value in pairs:
            if name.lower() not in have:
                s.params.append(Param(name, value, True))
                have.add(name.lower())
                n += 1
        if n:
            self.load()
            self.win.changed("params")
        return n

    def _monte_edited(self, *_a):
        if self._busy:
            return
        m = self.win.setup.monte
        if self.seed.valid():
            m.seed = self.seed.text().strip()
        m.sampling = self.sampling.currentText().strip()
        vals, err = _parse_kv(self.more.text())
        if err is None:
            m.values = vals
        m.split_jobs = self.split.value()
        self.update_plan()
        self.win.changed("monte")

    def jump_to_monte(self):
        for e in self.win.setup.analyses:
            if self._supports_monte(e):
                self.win.show_analysis(e.id)
                return e
        self.win.status("No analysis supports Monte Carlo yet: add a DC, AC or TRAN analysis.")
        return None
