"""
prep_tab.py -- the Preprocessing tab: the six steps on the left (check box = runs, state of the last run), the form
of the selected step on the right. Every form ends with what the step gives: the command, or the text of the file.

Commands, file texts, file states and pin comparisons come from prep.py; the fields are bound by forms.Binder.
"""
from .. import core
from .. import extract as E
from .. import prep as P
from .. import signals
from .. import vcd2vec as V
from .. import xcalibre as X
from . import theme
from .cfg_panel import CfgPanel
from .forms import Form, align, texts
from .qt import QtCore, QtGui, QtWidgets
from .widgets import ElidedLabel, FileState, Preview, button, exec_, flag, hint, make_table, scroll_page, set_problem, \
    text_item, tool_button

Qt = QtCore.Qt

__all__ = ["PrepTab", "ScopeDialog", "ABOUT", "step_of"]

ABOUT = {
    "cdl": "Exports the netlist of the schematic. Needs the library and the cell.",
    "gds": "Exports the layout. Needs the library and the cell.",
    "lpe": "Extracts the parasitics into the SPF file, or with %s: YES in the config table into the power SPF file. "
           "Needs the CDL and GDS files." % X.POWER_KEY,
    "subckt": "Writes the line that places the cell at the top level of the simulation. Needs the CDL file and the "
              "power SPF file, with the same pins in the same order.",
    "sig": "Writes the signal file for the vector conversion. Needs the raw pin file from Virtuoso.",
    "vec": "Converts the VCD file into the vector file. Needs the VCD file and the signal file.",
}
_EXTERNAL = [s for s in P.STEPS if s not in P.INTERNAL]


def step_of(field):
    """The step whose form holds a field, '' for a field of the design row or of the Run tab."""
    section, _, name = field.rpartition(".")
    if section in P.STEPS:
        return section
    if section:
        return ""
    if field.startswith("extra_args:"):
        return field.split(":")[1]
    if field in E.RESULTS or field in ("cfg_file", "cfg") or field.startswith("cfg:"):
        return "lpe"
    steps = [s.step for s in X.field_switches(name)] if name else []
    if name in ("lib", "cell") or not steps:
        return ""
    return X.producer(name) or steps[0]


class ScopeDialog(QtWidgets.QDialog):
    """The scopes of a VCD file with a filter line."""
    MOST = 2000                                   # rows shown at a time

    def __init__(self, scopes, parent=None):
        super(ScopeDialog, self).__init__(parent)
        self.setWindowTitle("Scope of the cell")
        self.resize(620, 420)
        self.scopes = scopes
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(hint("Instance path of the cell in the VCD file. Double-click a line to take it over."))
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("Filter: part of the path")
        lay.addWidget(self.filter)
        self.list = QtWidgets.QListWidget()
        lay.addWidget(self.list, 1)
        self.count = hint("", False)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.count, 1)
        self.ok = button("Use scope", self.accept, secondary=False)
        row.addWidget(self.ok)
        row.addWidget(button("Cancel", self.reject))
        lay.addLayout(row)
        self.filter.textChanged.connect(self.fill)
        self.list.itemDoubleClicked.connect(lambda _it: self.accept())
        self.fill("")

    def fill(self, text):
        found = [s for s in self.scopes if text.strip().lower() in s[0].lower()]
        self.list.clear()
        for path, kind in found[:self.MOST]:
            it = QtWidgets.QListWidgetItem("%s   (%s)" % (path, kind))
            it.setData(Qt.ItemDataRole.UserRole, path)
            self.list.addItem(it)
        self.list.setCurrentRow(0)
        self.count.setText("%d of %d scopes%s" % (len(found), len(self.scopes), ", first %d shown" % self.MOST
                                                  if len(found) > self.MOST else ""))
        self.ok.setEnabled(bool(found))

    def path(self):
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else ""


class PrepTab(QtWidgets.QWidget):
    def __init__(self, setup, binder, services, parent=None):
        """services: the window (ask, choose_file, show_text, pick_scope, report_error, message)."""
        super(PrepTab, self).__init__(parent)
        self.setup, self.binder, self.services = setup, binder, services
        self.forms, self.pages, self.previews, self.status = {}, {}, {}, {}
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 4)
        self.split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        lay.addWidget(self.split)
        self.split.addWidget(self._list())
        self.stack = QtWidgets.QStackedWidget()
        self.stack.setMinimumWidth(300)
        for step in P.STEPS:
            form = self.forms[step] = Form(binder, 2)
            form.head(P.TITLES[step], ABOUT[step])
            getattr(self, "_" + step)(form)
            form.setContentsMargins(8, 0, 8, 4)
            self.pages[step] = scroll_page(form)
            self.stack.addWidget(self.pages[step])
        self.split.addWidget(self.stack)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([270, 900])
        self.select("cdl")

    # ---- the list
    def _list(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 4, 0)
        self.table = make_table(["Step", "Last run"], 0, len(P.STEPS))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setMinimumHeight(120)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setRowCount(len(P.STEPS))
        for row, step in enumerate(P.STEPS):
            it = text_item(P.TITLES[step], tip="Checked: the step runs. Command line: --steps %s" % step)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if P.step_on(self.setup, step) else Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, it)
            self.table.setItem(row, 1, text_item(""))
        self.table.setColumnWidth(1, 92)
        self.table.itemChanged.connect(self._checked)
        self.table.currentCellChanged.connect(lambda row, *_: self._selected(row))
        lay.addWidget(self.table, 1)
        lay.addWidget(hint("Checked steps run from top to bottom. Each needs the one before it to end ok."))
        box.setMinimumWidth(210)
        return box

    def _checked(self, it):
        if it.column() == 0:
            P.set_step(self.setup, P.STEPS[it.row()], it.checkState() == Qt.CheckState.Checked)
            self.binder.changed()

    def _selected(self, row):
        if row >= 0:
            self.stack.setCurrentWidget(self.pages[P.STEPS[row]])
            self.refresh_form()

    def step(self):
        """The step on screen."""
        return P.STEPS[max(0, self.table.currentRow())]

    def select(self, step):
        self.table.setCurrentCell(P.STEPS.index(step), 0)

    def set_status(self, step, text, color):
        """State of the last run of a step; '' clears it."""
        it = self.table.item(P.STEPS.index(step), 1)
        self.status[step] = text
        it.setText(text)
        it.setData(Qt.ItemDataRole.ForegroundRole, QtGui.QBrush(QtGui.QColor(color)) if text else None)

    # ---- the forms
    def _give(self, form, step, lines, title, stretch=0):
        """What the step gives, read-only with Copy, at the end of the form."""
        prev = self.previews[step] = Preview(lines, wrap=step in _EXTERNAL, copy_tip="Copy the text")
        form.wide(QtWidgets.QLabel(title))
        form.wide(prev, stretch)
        if not stretch:
            form.end()

    def _cdl(self, form):
        form.long("xcalibre")
        form.long("schematic_view")
        form.long("cdl_file", state=True)
        form.long("extra_args:cdl")
        self._give(form, "cdl", 3, "Command")

    def _gds(self, form):
        form.long("xcalibre")
        form.long("layout_view")
        form.long("gds_file", state=True)
        form.long("extra_args:gds")
        self._give(form, "gds", 3, "Command")

    def _lpe(self, form):
        inner = Form(self.binder, 2)
        inner.long("xcalibre")
        inner.short("mode", ("corner", self.binder.pick("corner")))
        inner.short("res", "cap")
        inner.short("temp", "inc")
        inner.long("cfg_file")
        inner.exchange(*E.RESULTS)
        self.inputs = {}
        for name in [s.field for s in X.switches("lpe") if s.role == "input"]:
            label, tip, _ = texts(name)
            self.inputs[name] = inner.info(label, FileState(), tip + "\nSet in the form of the step that writes it.")
        inner.long("extra_args:lpe")
        prev = self.previews["lpe"] = Preview(4, copy_tip="Copy the command")
        inner.wide(QtWidgets.QLabel("Command"))
        inner.wide(prev)
        inner.end()
        form.states, self.results = inner.states, inner
        self.cfg = CfgPanel(self.setup, self.binder.changed, self.services)
        row = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(inner, 1)
        lay.addWidget(self.cfg)
        form.wide(row, 1)

    def _subckt(self, form):
        form.long("subckt.instance")
        form.long("subckt.subckt_file", state=True)
        self.sources = {}
        for name in ("CDL definition", "SPF definition", "Comparison"):
            lab = self.sources[name] = ElidedLabel()
            lab.setObjectName("state")
            form.info(name, lab)
        self._give(form, "subckt", None, "Text of the instance file", 1)

    def _sig(self, form):
        def group(title, per_row):
            box = QtWidgets.QGroupBox(title)
            lay = QtWidgets.QVBoxLayout(box)
            lay.setContentsMargins(4, 4, 4, 2)
            inner = Form(self.binder, per_row)
            lay.addWidget(inner)
            form.wide(box)
            return inner
        one = group("1. In Virtuoso", 1)
        one.long("sig.get_pins", "SKILL file")
        one.long("sig.sig_raw", state=True)
        self.ciw = one.info("Type in the CIW", Preview(3, wrap=False, copy_tip="Copy both lines"),
                            "Two lines to type in the command window of Virtuoso. EMIRTool does not start Virtuoso.")
        two = group("2. Parameters", 4)
        names = [d.field for d in V.parameters()]
        two.short(*["sig." + n for n in names[:4]])
        two.short(*["sig." + n for n in names[4:7]])
        self.pick_btn = tool_button("Pick…", self.pick_scope, "Choose from the scopes of the VCD file", True)
        two.long("sig.scope", buttons=(self.pick_btn,))
        two.long("sig.sig_file", state=True)
        self.removed = two.info("Pins removed", ElidedLabel(), "The supplies of the Run tab are no signals.")
        align([one, two])
        form.states = dict(one.states, **two.states)
        self._give(form, "sig", 8, "Text of the signal file")

    def _vec(self, form):
        form.long("vec.vcd2vec")
        form.long("vec.vcd_file", "VCD file", state=True)
        self.signal_file = form.info(texts("sig.sig_file")[0], FileState(), "Set in the step %s." % P.TITLES["sig"])
        form.long("vec.vec_file", state=True)
        form.long("vec.extra_args")
        self._give(form, "vec", 3, "Command")

    # ---- the scope picker
    def pick_scope(self):
        """Fill the scope from the header of the VCD file; asks for the file when the field is empty."""
        key = "vec.vcd_file"
        if not self.setup.get(key) and not self.binder.browse(key, "VCD file"):
            return
        try:
            path = next(f.path for f in P.step_files(self.setup, "vec") if f.field == key)
            QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                scopes = signals.vcd_scopes(path)
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
        except core.FlowError as e:
            self.services.report_error("no scopes", e)
            return
        path = self.services.pick_scope(scopes)
        if path:
            self.binder.edit("sig.scope", path)

    def scope_dialog(self, scopes):
        dlg = ScopeDialog(scopes, self)
        return dlg.path() if exec_(dlg) == QtWidgets.QDialog.DialogCode.Accepted else ""

    # ---- display
    def commit(self):
        self.cfg.commit()

    def refresh(self, by_field):
        """Marks of the list and of the config table, and the form on screen; by_field: {Issue.field: text}."""
        why = by_field.get("steps", "")
        set_problem(self.table, why)
        bad = set(step_of(f) or (self.step() if f == "xcalibre" else "") for f in by_field)
        color = QtGui.QColor(theme.colors()["error"])
        old = self.table.blockSignals(True)
        for row, step in enumerate(P.STEPS):
            self.table.item(row, 0).setData(Qt.ItemDataRole.ForegroundRole,
                                            QtGui.QBrush(color) if step in bad else None)
        self.table.blockSignals(old)
        self.cfg.refresh(dict((k, [t]) for k, t in by_field.items()))
        self.refresh_form()

    def refresh_form(self):
        """File states and preview of the step on screen."""
        step, setup = self.step(), self.setup
        files = dict((f.field, f) for f in P.step_files(setup, step))
        for key, line in self.forms[step].states.items():
            if key in files:                                  # else the result field that does not apply
                line.show_file(files[key].path, files[key].state)
        if step == "lpe":
            self.results.show_only(E.result_field(setup.extraction))
            for key, line in self.inputs.items():
                line.show_file(files[key].path, files[key].state)
        elif step == "vec":
            self.signal_file.show_file(files["sig.sig_file"].path, files["sig.sig_file"].state)
        elif step == "subckt":
            for name, good, text in P.instance_info(setup):
                lab = self.sources[name]
                lab.set_full_text(text)
                flag(lab, "good", good is True)
                flag(lab, "error", good is False)
        elif step == "sig":
            try:
                self.ciw.set_text("\n".join(P.ciw_lines(setup)))
            except core.FlowError as e:
                self.ciw.set_text("no lines: %s" % e, False)
            self.removed.set_full_text("%s (supplies of the Run tab)" % (", ".join(P.supply_nets(setup)) or "none"))
        prev = self.previews[step]
        try:
            if step in P.INTERNAL:
                item = P.file_texts(setup, [step])[0]
                prev.set_text(item.state if item.text is None else item.text.rstrip("\n"), item.text is not None)
            else:
                prev.set_text(core.command_line(P.step_command(setup, step)))
        except core.FlowError as e:
            prev.set_text("no command: %s" % e, False)

    def focus_field(self, field):
        """Select the step of an Issue.field and focus its widget."""
        if field == "steps":
            self.table.setFocus()
            return
        if step_of(field):
            self.select(step_of(field))
        elif field == "xcalibre" and self.step() not in X.STEPS:
            self.select(next(s for s in P.selected_steps(self.setup) + ["cdl"] if s in X.STEPS))
        ex = self.setup.extraction
        if field in E.RESULTS and field != E.result_field(ex):          # not on screen: the row that changes it
            self.cfg.select(next((n for n, pair in enumerate(ex.cfg) if pair[0] == X.POWER_KEY), 0))
            self.cfg.table.setFocus()
        elif field == "cfg" or field.startswith("cfg:"):
            self.cfg.select(int(field.split(":")[1]) if ":" in field else 0)
            self.cfg.table.setFocus()
        else:
            self.binder.focus(field, self.pages[self.step()])
