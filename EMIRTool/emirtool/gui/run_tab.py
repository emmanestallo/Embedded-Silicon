"""
run_tab.py -- the Run tab: the settings of the XA run on the left, on the right what the run would do now (deck,
command, notes). Everything on the right and every state line comes from xarun.plan(); nothing is written here.
"""
from .. import core
from .. import deck as D
from .. import extract as E
from .. import xa as XA
from .. import xarun
from . import theme
from .forms import Form, align
from .qt import QtCore, QtWidgets
from .widgets import ElidedLabel, FileState, Preview, Section, hint, scroll_page, tool_button

Qt = QtCore.Qt

__all__ = ["RunTab", "STATE_TEXT"]

STATE_TEXT = {"": "", "absent": "not there yet", "same": "up to date", "owned": "updated at the next run",
              "foreign": "not written by EMIRTool: the run will ask"}
_MODES = (("initial", XA.MODE_TITLES["initial"],
           "Transient only, to find the time windows of the peak supply current."),
          ("emir", XA.MODE_TITLES["emir"], "Transient and EM/IR analysis of the supplies in the time windows."))


def _color():
    return theme.colors()["error"]


class RunTab(QtWidgets.QWidget):
    def __init__(self, setup, binder, services, parent=None):
        """services: the window (choose_file, report_error, message, jump)."""
        super(RunTab, self).__init__(parent)
        self.setup, self.binder, self.services = setup, binder, services
        self.states = {}
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        self.split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        lay.addWidget(self.split)
        page = QtWidgets.QWidget()
        self.lay = QtWidgets.QVBoxLayout(page)
        self.lay.setContentsMargins(0, 0, 8, 4)
        self.lay.setSpacing(4)
        for build in (self._mode, self._run, self._simulation, self._supplies, self._control, self._windows,
                      self._result, self._texts):
            build()
        self.lay.addStretch(1)
        align(self.groups)
        self.page = scroll_page(page)
        self.page.setMinimumWidth(300)
        self.split.addWidget(self.page)
        self.split.addWidget(self._preview())
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([620, 560])

    # ---- the form
    groups = ()

    def _group(self, title):
        box = QtWidgets.QGroupBox(title)
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(4, 4, 4, 2)
        form = Form(self.binder, 2)
        lay.addWidget(form)
        self.lay.addWidget(box)
        form.box = box
        self.groups = self.groups + (form,)
        return form

    def _mode(self):
        self.mode = self._group("Mode").wide(self.binder.radio("run.mode", _MODES))

    def _run(self):
        f = self._group("Run")
        f.short("run.xa", "run.format")
        f.long("run.extra_args")
        f.long("run.env", widget=self.binder.box("run.env", 2))
        f.long("run.deck_file")
        f.long("run.output")

    def _simulation(self):
        f = self._group("Simulation")
        f.short("run.tran_step", "run.tran_stop")
        f.short("run.temp", ("run.model_syntax", self.binder.choice("run.model_syntax", ["spectre", "spice"])))
        f.long("run.models", "Models file", state=True)
        f.long("run.netlist", state=True)
        self.vector = self.binder.check("run.use_vec")
        f.grid.addWidget(self.vector, f.row, 0, 1, 2)
        mode = self.binder.line("run.vec_mode")
        f.label("run.vec_mode", mode, f.row, 2)
        f.grid.addWidget(mode, f.row, 3)
        f.row += 1
        self.vector_file = f.info("Vector file", FileState(), "Set in the step Vector file of the preprocessing.")
        self.wave_text = f.wide(self.binder.check("run.wave_text"))
        self.states.update(f.states)

    def _supplies(self):
        f = self._group("Supplies")
        self.supplies = f.wide(self.binder.rows("run.supplies", [("Net", ""), ("Voltage", ""), ("Analyse", False)],
                                                _color))
        row = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        self.instance = ElidedLabel()
        lay.addWidget(self.instance, 1)
        lay.addWidget(tool_button("Open step", lambda: self.services.jump("subckt.instance"),
                                  "Go to the step Instance file", True))
        f.info("Instance name", row, "Set in the step Instance file of the preprocessing.")

    def _control(self):
        f = self._group("Control files")
        f.long("run.xa_cfg", "XA command file", state=True)
        self.in_force = f.info("In force", ElidedLabel(), "Analyses and RA Tcl file set in the command file.")
        f.long("run.ratcl", "RA Tcl file", state=True)
        self.ratcl_lines = f.info("Lines", hint(""), "Lines of the file that concern the run.")
        self.states.update(f.states)

    def _windows(self):
        f = self._group("Time windows")
        self.windows = f.wide(self.binder.rows("run.windows", [("Start", ""), ("Stop", "")], _color))
        self.from_file = self.windows.add_button("From file", self.load_windows,
                                                 "Replace the rows by the windows of the RA Tcl file")
        self.change = f.wide(hint(""))
        self.windows_box = f.box

    def _result(self):
        f = self._group("Result check")
        f.long("run.done_text")
        self.expect = {}
        for mode in XA.MODES:
            key = "run.expect_" + mode
            self.expect[mode] = (self.binder.box(key, 2), f.row)
            f.long(key, widget=self.expect[mode][0])
        self.result_form = f

    def _texts(self):
        f = Form(self.binder, 2)
        for key, lines in (("run.header", 5), ("run.probes", 4), ("run.extra_lines", 4)):
            f.long(key, widget=self.binder.box(key, lines))
        f.setContentsMargins(10, 0, 4, 0)
        self.groups = self.groups + (f,)
        self.texts = Section("Deck text", f)
        self.lay.addWidget(self.texts)

    # ---- what the run would do
    def _preview(self):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(8, 2, 0, 0)
        lay.setSpacing(4)
        head = QtWidgets.QHBoxLayout()
        name = QtWidgets.QLabel("Deck")
        name.setObjectName("name")
        head.addWidget(name)
        self.deck_state = FileState()
        head.addWidget(self.deck_state, 1)
        lay.addLayout(head)
        self.deck = Preview(None, wrap=False, copy_tip="Copy the deck")
        lay.addWidget(self.deck, 1)
        name = QtWidgets.QLabel("Command")
        name.setObjectName("name")
        lay.addWidget(name)
        self.command = Preview(3, copy_tip="Copy the command")
        lay.addWidget(self.command)
        name = QtWidgets.QLabel("Notes")
        name.setObjectName("name")
        lay.addWidget(name)
        self.notes = Preview(5, copy_tip="Copy the notes")
        lay.addWidget(self.notes)
        box.setMinimumWidth(280)
        return box

    # ---- actions
    def load_windows(self):
        """The windows of the RA Tcl file into the table."""
        self.windows.commit()
        try:
            rows = xarun.windows_in(D.resolve(self.setup, "ratcl"))
        except core.FlowError as e:
            self.services.report_error("windows not loaded", e)
            return
        self.windows.replace(rows, 0)
        self.services.message("Loaded %d window%s from the RA Tcl file" % (len(rows), "" if len(rows) == 1 else "s"))

    # ---- display
    def _file(self, what):
        """(path, state) of a file the run reads."""
        try:
            read = D.path_of if what in ("models", "netlist", "vector") else D.resolve
            path = read(self.setup, what)
            return (path, core.file_state(path)) if what != "models" or self.setup.run.models else ("", "")
        except (core.FlowError, ValueError) as e:
            return str(e), ""

    def refresh(self, by_field):
        """Everything that depends on files or on the whole setup; by_field is not needed, the binder marks fields."""
        setup, run = self.setup, self.setup.run
        emir = run.mode == "emir"
        plan = xarun.plan(setup)
        self.deck_state.show_file(plan.deck_path, STATE_TEXT[plan.deck_state])
        self.deck.set_text(plan.deck_text.rstrip("\n") or "no deck", bool(plan.deck_text))
        self.command.set_text(core.command_line(plan.argv) or "no command", bool(plan.argv))
        self.notes.set_text("\n".join(xarun.notes(setup, plan)))
        for name in ("models", "netlist", "xa_cfg", "ratcl"):
            self.states["run." + name].show_file(*self._file(name))
        self.vector_file.show_file(*self._file("vector"))
        netlist = self.binder.widgets["run.netlist"][0]
        try:
            netlist.setPlaceholderText(D.seen(setup, E.resolve(setup.extraction, setup.extraction.cdl_file)))
        except core.FlowError:
            netlist.setPlaceholderText(setup.extraction.cdl_file)
        self.instance.set_full_text(setup.subckt.instance)
        self.in_force.set_full_text(xarun.in_force(plan.xa_cfg))
        info = plan.ratcl
        rows = [] if info is None else info.windows + ["%s %s" % (e.name, t) for e, found in (
            (XA.RATCL_TEMP, info.temps), (XA.RATCL_SOURCE, info.sources)) for t in found]
        self.ratcl_lines.setText("\n".join(rows) or "none read")
        self.binder.widgets["run.vec_mode"][0].setEnabled(run.use_vec)
        self.windows_box.setEnabled(emir)
        self.change.setText("At the start of the run: %s" % xarun.window_change(setup, plan) if emir else
                            "Used by the EM/IR run only.")
        for mode, (box, row) in self.expect.items():
            for w in (box, self.result_form.labels["run.expect_" + mode]):
                w.setVisible(mode == run.mode)

    def focus_field(self, field):
        self.binder.focus(field, self)
