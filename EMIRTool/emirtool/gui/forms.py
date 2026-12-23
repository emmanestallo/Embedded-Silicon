"""
forms.py -- the texts of the setup fields, the binder between fields and widgets, and the grid of a form.

A field is named as in Setup.get() and Issue.field: 'cell', 'extra_args:cdl', 'sig.scope', 'run.temp'. Several
widgets may show the same field (the xcalibre command, the raw pin file): an edit in one of them reaches the setup and
the others. Label and tooltip of a switch or directive come from its registry, the others from OWN.
"""
import os

from .. import core
from .. import deck as D
from .. import extract as E
from .. import prep as P
from .. import vcd2vec as V
from .. import xa as XA
from .. import xcalibre as X
from ..setup import Run
from .qt import QtCore, QtWidgets
from .widgets import CheckField, ChoiceField, FieldEdit, FileState, Preview, PickEdit, RadioField, RowsField, TextBox, \
    hint, tool_button

Qt = QtCore.Qt

__all__ = ["OWN", "texts", "align", "Binder", "Form"]

_COMMAND = "Command name, full path or wrapper with arguments. No shell is used: an alias is not visible to the tool."
_EXTRA = "Further arguments, added at the end of the command (quotes as in a shell)."
_NAMES = "{cell} and {lib} are replaced; relative to the verification folder."
_CFG_NAMES = "{cell} and {lib} are replaced; relative to the work area, though the command gets the text as typed."
_EMIR_NAMES = "{cell} and {lib} are replaced; relative to the EMIR folder."
_RUN_NAMES = "{cell}, {lib} and {mode} are replaced; relative to the EMIR folder."
_WINDOWS = "`%s`" % XA.RATCL_WINDOWS.name

# field -> (label, tooltip, placeholder); the fields that belong to no switch
OWN = {
    "workdir": ("Work area", "Directory of the user: holds the verification folder and the EMIR folder.", ""),
    "verif_dir": ("Verification folder", "Must exist with the folders in it: EMIRTool makes none of them. Relative to "
                  "the work area. The steps %s, %s and %s start here and their files are seen from here." % tuple(
                      P.TITLES[s] for s in X.STEPS), ""),
    "lib_dir": ("Libraries folder", "Folder of the design libraries; relative to the work area. The lists of Library "
                "and Cell come from the names of the folders in it; no file is read. Empty: no lists.", ""),
    "target_pwra": (X.PWRA_LABEL, "On: the extraction gets the config file (%s) and is expected to write the power SPF "
                    "file; the config file must be at the top of the work area and hold %s: YES. Off: it runs without "
                    "that file and writes the SPF file. EMIRTool neither writes the config file nor checks what it "
                    "holds." % (X.CFG_SWITCH, X.PWRA_KEY), ""),
    "xcalibre": ("xcalibre command", _COMMAND + " One setting for the three steps that use it.", ""),
    "subckt.instance": ("Instance name", "Name of the cell instance at the top level; starts with X.", ""),
    "subckt.subckt_file": ("Instance file", "File this step writes; the deck includes it. " + _EMIR_NAMES, ""),
    "sig.get_pins": ("SKILL file", "SKILL script that lists the pins of the cell, as Virtuoso finds it.", ""),
    "sig.sig_raw": ("Raw pin file", "File the SKILL script writes. " + _EMIR_NAMES, ""),
    "vec.vcd2vec": ("vcd2vec command", _COMMAND, ""),
    "vec.extra_args": ("Extra arguments", _EXTRA, ""),
    "run.mode": ("Mode", "What the deck contains; both decks share all other settings.", ""),
    "run.rundir": ("EMIR folder", "Folder of this EM/IR run, beside the verification folder; relative to the work "
                   "area. {cell} and {lib} are replaced, so that the folder follows the cell. Default: %s. The step %s "
                   "and xa start here; the instance, signal and vector files and all files of the Run tab are seen "
                   "from here." % (Run().rundir, P.TITLES[V.STEP]), "a folder beside the verification folder"),
    "run.xa": ("xa command", _COMMAND, ""),
    "run.format": ("Format switch", "Switch that names the netlist format: %s (unchecked)." % XA.FORMAT.note, ""),
    "run.extra_args": ("Extra arguments", _EXTRA, ""),
    "run.env": ("Environment", "Variables for xa, one NAME=VALUE per line. $NAME and ${NAME} are replaced.",
                "NAME=VALUE, one per line"),
    "run.deck_file": ("Deck file", "Simulation deck this tool writes. " + _RUN_NAMES, ""),
    "run.output": ("Output directory", "Directory of the results. " + _RUN_NAMES + " {run} becomes the first unused "
                   "run001, run002, ...", ""),
    "run.temp": ("Temperature", "Simulation temperature in degrees Celsius.", ""),
    "run.tran_step": ("Transient step", "Time step of the transient, as in SPICE (10n).", "10n"),
    "run.tran_stop": ("Transient stop", "End of the transient, as in SPICE (2.5u; M is milli).", "2.5u"),
    "run.models": ("Models file", "File that includes the device models. " + _RUN_NAMES, ""),
    "run.model_syntax": ("Models syntax", "Language of the models file: spectre, or spice for a plain include line.",
                         ""),
    "run.use_vec": ("Vector stimulus", "Drive the inputs with the vector file of the preprocessing.", ""),
    "run.wave_text": ("Text waveform file (.out) for the tab Waves", "The deck gets the line %s, so that xa writes "
                      "the waveforms as text in place of the binary file. Meant for the initial run." % XA.deck_command(
                          XA.WAVE_FORMAT, XA.WAVE_TEXT), ""),
    "run.vec_mode": ("Vector mode", XA.VECTOR_MODE.note[0].upper() + XA.VECTOR_MODE.note[1:] + ".", ""),
    "run.netlist": ("Netlist", "Netlist of the cell. " + _RUN_NAMES + " Empty: the CDL file of the extraction.", ""),
    "run.supplies": ("Supplies", "One voltage source per row. The nets marked here are analysed for EM and IR drop.",
                     ""),
    "run.xa_cfg": ("XA command file", "Command file of the engineer; it is read and never changed. " + _RUN_NAMES, ""),
    "run.ratcl": ("RA Tcl file", "Tcl file of the engineer; only its %s line is changed. %s" % (_WINDOWS, _RUN_NAMES),
                  ""),
    "run.windows": ("Time windows", "Start and stop of each window, written into the %s line when the EM/IR run "
                    "starts. No row: the file stays as it is." % _WINDOWS, ""),
    "run.done_text": ("Completion text", "Text near the end of the log that marks a complete run. Without it the run "
                      "ends 'unverified'.", "text that ends the log of a complete run"),
    "run.expect_initial": ("Result files", "Patterns of files the initial run must write into the output directory, "
                           "one per line; empty: none is checked.", "pattern, one per line"),
    "run.expect_emir": ("Result files", "Patterns of files the EM/IR run must write into the output directory, one per "
                        "line.", "pattern, one per line"),
    "run.header": ("Header lines", "First lines of the deck, copied as they are.", ""),
    "run.probes": ("Probes", "Probe lines, copied as they are; the current of each analysed supply is added.", ""),
    "run.extra_lines": ("Additional lines", "Last lines of the deck, copied as they are.", ""),
}
OWN.update((field, (label, "Path or pattern (* and ?) of the %s this step writes %s the config file. %s {date} is any "
                    "run date, eight digits; {corner}, {temp} (-40 is m40) and {mode} are the values of this form. Of "
                    "several matches the one modified last is used. Empty: the step ends 'unverified'."
                    % (label.replace("Power", "power"), use, _NAMES),
                    "path or pattern of the file this step writes"))
           for (field, label), use in zip(E.RESULTS.items(), ("with", "without")))
OWN.update(("extra_args:" + s, ("Extra arguments", _EXTRA, "")) for s in X.STEPS)
_OPTIONS = {"workdir": "--workarea", "verif_dir": "--verif-dir", "lib_dir": "--lib-dir", "lib": "--lib",
            "cell": "--cell", "xcalibre": "--xcalibre", "spf_file": "--spf", "target_pwra": "--target-pwra",
            "run.rundir": "--rundir",
            "run.mode": "--mode"}


def _registry(key):
    """Switches and directives whose value is the field."""
    section, _, name = key.rpartition(".")
    return ([s for s in X.SWITCHES + V.SWITCHES if s.field == name
             and s.section == (section or "extraction")]
            + [d for d in V.parameters() if section == "sig" and d.field == name])


def texts(key):
    """(label, tooltip, placeholder) of a field."""
    entries = _registry(key)
    if key in OWN:
        label, tip, placeholder = OWN[key]
        lines = [tip]
    else:
        label, placeholder = entries[0].label, ""
        lines = ["%s%s: %s" % (e.name, " (%s)" % P.TITLES[e.step] if hasattr(e, "step") else "", e.note)
                 for e in entries]
        if getattr(entries[0], "kind", "") == "file":
            lines.append(_CFG_NAMES if key == "cfg_file" else _NAMES if entries[0].section == "extraction" else
                         _EMIR_NAMES)
        if not getattr(entries[0], "required", True):
            lines.append("Empty: the switch is left out.")
        sources = {}
        for e in entries:
            sources.setdefault("Source: %s; %s." % (e.source, "checked" if e.verified else "unchecked"), []).append(e)
        lines += [t if len(sources) == 1 else "%s: %s" % (P.TITLES[es[0].step], t) for t, es in sources.items()]
    lines.append("Setting: %s%s" % (key, "; command line: " + _OPTIONS[key] if key in _OPTIONS else ""))
    return label, "\n".join(lines), placeholder


def align(forms):
    """Give the first label column of forms below each other one width."""
    labels = [f.grid.itemAtPosition(row, 0) for f in forms for row in range(f.row)]
    width = max(it.widget().sizeHint().width() for it in labels if it is not None and isinstance(
        it.widget(), QtWidgets.QLabel) and not it.widget().wordWrap())
    for f in forms:
        f.grid.setColumnMinimumWidth(0, width)


class Binder(object):
    """All field widgets of the window by field name."""

    def __init__(self, setup, changed, services):
        self.setup, self.changed, self.services = setup, changed, services
        self.widgets = {}                 # field -> [widget]
        self.marked = {}                  # field -> problem text, as shown

    # ---- widgets
    def add(self, key, widget):
        widget.setProperty("field", key)
        self.widgets.setdefault(key, []).append(widget)
        widget.edited.connect(lambda value, k=key, w=widget: self.edit(k, value, w))
        widget.set_value(self.setup.get(key))
        return widget

    def line(self, key):
        _, tip, placeholder = texts(key)
        w = self.add(key, FieldEdit(tip, placeholder))
        if key == "workdir":
            w.editingFinished.connect(lambda: self.load(key))         # shows the absolute path
        return w

    def pick(self, key, opening=lambda: None):
        """A line edit with a list of names, at first the known values of the registry; opening(): called before the
        whole list opens, to read it again."""
        _, tip, placeholder = texts(key)
        w = self.add(key, PickEdit(opening, tip, placeholder))
        w.set_names([c for s in _registry(key)[:1] for c in s.choices])
        return w

    def box(self, key, lines=3):
        _, tip, placeholder = texts(key)
        return self.add(key, TextBox(tip, placeholder, lines))

    def check(self, key):
        label, tip, _ = texts(key)
        return self.add(key, CheckField(label, tip))

    def choice(self, key, choices):
        return self.add(key, ChoiceField(choices, texts(key)[1]))

    def radio(self, key, choices):
        return self.add(key, RadioField(choices, texts(key)[1]))

    def rows(self, key, columns, color, rows=3):
        return self.add(key, RowsField(columns, texts(key)[1], rows, color))

    # ---- values
    def edit(self, key, value, source=None):
        """An edit of the user: into the setup and the other widgets of the field."""
        if key == "workdir":
            value = self._directory(value)
        self.setup.apply({key: value})
        for w in self.widgets.get(key, []):
            if w is not source:
                w.set_value(value)
        self.changed()

    def _directory(self, text):
        """Absolute in memory; a relative one is seen from the setup file, as in the file. Empty stays empty."""
        text = os.path.expanduser(text.strip())
        base = os.path.dirname(self.setup.path) if self.setup.path else os.getcwd()
        return os.path.normpath(os.path.join(base, text)) if text else ""

    def load(self, key=None):
        for k in [key] if key else self.widgets:
            for w in self.widgets[k]:
                w.set_value(self.setup.get(k))

    def commit(self):
        """Take over table cells that are still being edited."""
        for widgets in self.widgets.values():
            for w in widgets:
                if isinstance(w, RowsField):
                    w.commit()

    # ---- problems
    def mark(self, by_field):
        """Error look of every field; by_field: {Issue.field: text}, 'field:<n>' for a row."""
        for key, widgets in self.widgets.items():
            for w in widgets:
                if isinstance(w, RowsField):
                    w.set_problem(by_field.get(key, ""), dict(
                        (int(k.rpartition(":")[2]), t) for k, t in by_field.items() if k.startswith(key + ":")))
                else:
                    w.set_problem(by_field.get(key, ""))

    def focus(self, key, page=None):
        """Focus the widget of an Issue.field, the one on `page` when there are several; False when there is none."""
        name, _, row = (key, "", "") if key in self.widgets else key.partition(":")
        found = self.widgets.get(name, [])
        if not found:
            return False
        w = next((w for w in found if page is not None and page.isAncestorOf(w)), found[0])
        parent = w.parentWidget()
        while parent is not None:                                     # a folded section hides its fields
            if hasattr(parent, "open") and hasattr(parent, "body"):
                parent.open()
            if isinstance(parent, QtWidgets.QScrollArea):
                parent.ensureWidgetVisible(w)
            parent = parent.parentWidget()
        if isinstance(w, RowsField):
            if row:
                w.table.setCurrentCell(int(row), 0)
            w = w.table
        elif isinstance(w, RadioField):
            w = next(iter(w.buttons.values()))
        w.setFocus()
        if isinstance(w, QtWidgets.QLineEdit):
            w.selectAll()
        return True

    # ---- files
    def base(self, key):
        """Folder the paths of a field are seen from; '' when it has no name yet."""
        try:
            return P.base(self.setup, key)
        except core.FlowError:
            return ""

    def browse(self, key, title, directory=False):
        """Ask for a file or directory; the field gets the path as seen from its base. Returns the path or ''."""
        ex = self.setup.extraction
        base, start = self.base(key), self.setup.get(key)
        try:
            start = core.join(base or ex.workdir, core.expand(start, D.names(self.setup)))
        except core.FlowError:
            start = base or ex.workdir
        path = self.services.choose_file(title, start, directory=directory)
        if path:
            self.edit(key, path if directory or not base else core.seen_from(base, path, E.area(ex)))
            self.load(key)
        return path


class Form(QtWidgets.QWidget):
    """Grid of labelled fields: up to `per_row` short fields side by side, a long one over the whole row."""

    def __init__(self, binder, per_row=2, parent=None):
        super(Form, self).__init__(parent)
        self.binder, self.per_row, self.states, self.labels = binder, per_row, {}, {}
        self.grid = QtWidgets.QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(5)
        for c in range(per_row):
            self.grid.setColumnStretch(2 * c + 1, 1)
        self.last = 2 * per_row                       # number of columns
        self.row = 0

    def label(self, key, widget, row, col):
        text, tip, _ = texts(key)
        lab = self.labels[key] = QtWidgets.QLabel(text)
        lab.setToolTip(tip)
        lab.setBuddy(widget)
        top = isinstance(widget, (TextBox, RowsField))
        self.grid.addWidget(lab, row, col, Qt.AlignmentFlag.AlignTop if top else Qt.AlignmentFlag.AlignVCenter)
        if top:
            lab.setContentsMargins(0, 5, 0, 0)

    def short(self, *keys):
        """One row of short fields; an item is a field name or (field name, widget)."""
        for k, item in enumerate(keys):
            key, widget = item if isinstance(item, tuple) else (item, None)
            widget = widget or self.binder.line(key)
            self.label(key, widget, self.row, 2 * k)
            self.grid.addWidget(widget, self.row, 2 * k + 1)
        self.row += 1

    def long(self, key, browse="", state=False, widget=None, directory=False, buttons=()):
        """A field over the whole row; browse: title of the file dialog; state: a line with the file and its state,
        "below": the state on a line of its own."""
        widget = widget or self.binder.line(key)
        self.label(key, widget, self.row, 0)
        cell = QtWidgets.QHBoxLayout()
        cell.setSpacing(6)
        cell.addWidget(widget, 1)
        if browse:
            buttons = (tool_button("Browse…", lambda: self.binder.browse(key, browse, directory), browse, True),
                       ) + tuple(buttons)
        for b in buttons:
            cell.addWidget(b)
        self.grid.addLayout(cell, self.row, 1, 1, self.last - 1)
        self.row += 1
        if state:
            self.states[key] = FileState(state == "below")
            self.grid.addWidget(self.states[key], self.row, 1, 1, self.last - 1)
            self.row += 1
        return widget

    def exchange(self, *keys):
        """Fields of which show_only() shows one; the rows of the others take no room."""
        self.shared = {}
        for key in keys:
            widget = self.long(key, state="below")
            self.shared[key] = (self.labels[key], widget, self.states[key])

    def show_only(self, key):
        for k, widgets in self.shared.items():
            for w in widgets:
                w.setVisible(k == key)

    def info(self, title, widget, tip=""):
        """A read-only row."""
        lab = QtWidgets.QLabel(title)
        lab.setToolTip(tip)
        tall = isinstance(widget, Preview) or (isinstance(widget, QtWidgets.QLabel) and widget.wordWrap())
        self.grid.addWidget(lab, self.row, 0, Qt.AlignmentFlag.AlignTop if tall else Qt.AlignmentFlag.AlignVCenter)
        self.grid.addWidget(widget, self.row, 1, 1, self.last - 1)
        self.row += 1
        return widget

    def wide(self, widget, stretch=0):
        """A widget over all columns."""
        self.grid.addWidget(widget, self.row, 0, 1, self.last)
        self.grid.setRowStretch(self.row, stretch)
        self.row += 1
        return widget

    def note(self, text=""):
        lab = hint(text)
        self.grid.addWidget(lab, self.row, 1, 1, self.last - 1)
        self.row += 1
        return lab

    def head(self, title, text):
        name = QtWidgets.QLabel(title)
        name.setObjectName("title")
        self.wide(name)
        self.wide(hint(text))

    def end(self):
        """Free space below the last row."""
        self.grid.setRowStretch(self.row, 1)
