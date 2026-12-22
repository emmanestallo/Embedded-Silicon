"""
extract_tab.py -- the Extraction tab: the form of one setup.Extraction, the command previews and the cfg table.

The form is derived from the registry (xcalibre.SWITCHES): each field appears once, in the group of the step that
writes it (CDL and GDS file), of the only step that uses it, or in Design when several steps read it (library, cell).
Every edit goes straight into the Extraction object, then `changed()` is called; the window validates, saves and calls
refresh(), which updates the previews, the file states and the error marks. Commands and cfg text come from extract.py.
"""
import os
import time

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import extract as E
from .. import xcalibre as X
from . import theme
from .widgets import ElidedLabel, FieldEdit, Preview, flag, hint, make_table, set_problem, text_item, \
    tool_button

Qt = QtCore.Qt

__all__ = ["ExtractTab", "CfgPanel", "field_group", "CFG_STATE_TEXT"]

CFG_STATE_TEXT = {
    "absent": "not there yet: written when a run includes the LPE step",
    "same": "up to date",
    "owned": "written by EMIRTool and differs: updated at the next run",
    "foreign": "not written by EMIRTool and differs: the run will ask",
}
# fields that belong to no switch: label, tooltip, placeholder
OWN_FIELDS = {
    "workdir": ("Work directory", "The commands are started here; relative paths of the form are seen from here.", ""),
    "xcalibre": ("xcalibre command", "Command name, full path or wrapper with arguments. No shell is used: an alias "
                                     "is not visible to the tool.", ""),
    "lpe_output": (E.OUTPUT_LABEL, "Path or pattern (* and ?) of the file the LPE step writes, seen from the work "
                                   "directory; {cell} and {lib} are replaced. Its name is not known to the tool: "
                                   "without it the LPE step ends 'unverified'.",
                   "path or pattern of the file the LPE writes; without it the step cannot be verified"),
}
_ERROR_ROLE = Qt.ItemDataRole.ForegroundRole


def field_group(field):
    """'design' or the step whose group shows a registry field."""
    steps = [s.step for s in X.field_switches(field)]
    return X.producer(field) or (steps[0] if len(steps) == 1 else "design")


def _tip(field):
    """Tooltip of a registry field: its switches with their notes, the source, checked or not."""
    lines = ["%s (%s): %s" % (s.name, X.STEP_TITLES[s.step], s.note) for s in X.field_switches(field)]
    s = X.field_switches(field)[0]
    if s.kind == "file":
        lines.append("{cell} and {lib} are replaced; relative to the work directory.")
    if not s.required:
        lines.append("Empty: the switch is left out.")
    return "\n".join(lines + ["Source: %s; %s." % (s.source, "checked" if s.verified else "unchecked")])


def _file_state(path):
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return "not there yet"
    return "exists, modified " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))


class ExtractTab(QtWidgets.QWidget):
    def __init__(self, setup, changed, services, parent=None):
        """changed(): called after every edit. services: the window (ask, choose_file, show_text, report_error,
        message, refresh)."""
        super(ExtractTab, self).__init__(parent)
        self.setup, self.changed, self.services = setup, changed, services
        self.fields = {}                  # Extraction field, 'extra_args:<step>' -> FieldEdit
        self.checks = {}                  # step -> QCheckBox
        self.previews = {}                # step -> Preview
        self.inputs = {}                  # LPE input field -> (ElidedLabel path, QLabel state)
        self._order = []                  # tab order
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(6, 0, 6, 4)
        lay.setSpacing(8)
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(self._design())
        exports = QtWidgets.QHBoxLayout()
        exports.setSpacing(8)
        exports.addWidget(self._step("cdl", 1), 1)
        exports.addWidget(self._step("gds", 1), 1)
        left.addLayout(exports)
        left.addWidget(self._step("lpe", 3))
        left.addStretch(1)
        lay.addLayout(left, 1)
        self.cfg = CfgPanel(setup, changed, services)
        lay.addWidget(self.cfg)
        self._order += self.cfg.tab_widgets()
        for a, b in zip(self._order, self._order[1:]):
            QtWidgets.QWidget.setTabOrder(a, b)
        self.load()

    @property
    def ex(self):
        return self.setup.extraction

    # ---- construction
    def _group(self, title):
        box = QtWidgets.QGroupBox(title)
        grid = QtWidgets.QGridLayout(box)
        grid.setContentsMargins(4, 2, 4, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)
        return box, grid

    def _add(self, grid, field, row, col, span=1, label=None, tip=None, placeholder=""):
        """Label and line edit of a field at label column `col`; the edit spans `span` columns."""
        if label is None:
            label, tip = X.field_switches(field)[0].label, _tip(field)
        edit = FieldEdit(tip, placeholder)
        lab = QtWidgets.QLabel(label)
        lab.setToolTip(tip)
        lab.setBuddy(edit)
        grid.addWidget(lab, row, col)
        grid.addWidget(edit, row, col + 1, 1, span)
        edit.textEdited.connect(lambda text, f=field: self._edited(f, text))
        self.fields[field] = edit
        self._order.append(edit)
        return edit

    def _design(self):
        box, grid = self._group("Design")
        design = list(dict.fromkeys(s.field for s in X.SWITCHES if s.field and field_group(s.field) == "design"))
        label, tip, _ = OWN_FIELDS["workdir"]
        edit = self._add(grid, "workdir", 0, 0, 1, label, tip)          # the full width: a path is long
        edit.editingFinished.connect(lambda: edit.setText(self.ex.workdir))
        browse = tool_button("Browse…", self.browse_workdir, "Choose the work directory", True)
        grid.addWidget(browse, 0, 2)
        self._order.append(browse)
        names = QtWidgets.QGridLayout()                       # columns of its own, not those of row 0
        names.setHorizontalSpacing(6)
        for k, field in enumerate(design):                    # the names that change per design, then the command
            self._add(names, field, 0, 2 * k)
            names.setColumnStretch(2 * k + 1, 20)             # names are long, the command is usually one word
        label, tip, _ = OWN_FIELDS["xcalibre"]
        self._add(names, "xcalibre", 0, 2 * len(design), 1, label, tip)
        names.setColumnStretch(2 * len(design) + 1, 11)
        grid.addLayout(names, 1, 0, 1, 3)
        return box

    def _step(self, step, per_row):
        """Group of a step: check box, short fields `per_row` in a row, file fields, extra arguments, preview."""
        box, grid = self._group("%d. %s" % (X.STEPS.index(step) + 1, X.STEP_TITLES[step]))
        last = 2 * per_row                                    # columns after the first label
        check = QtWidgets.QCheckBox("Run this step")
        check.toggled.connect(lambda on, s=step: self._toggled(s, on))
        self.checks[step] = check
        self._order.append(check)
        grid.addWidget(check, 0, 0, 1, 2)
        mine = list(dict.fromkeys(s.field for s in X.switches(step) if s.field and field_group(s.field) == step))
        files = [f for f in mine if X.field_switches(f)[0].kind == "file"]
        short = [f for f in mine if f not in files]
        extra = ("extra_args:" + step, "Extra arguments",
                 "Further arguments of this step, added at the end of the command (quotes as in a shell).")
        if per_row == 1:                                      # narrow group: one field per row
            grid.setColumnStretch(1, 1)
            row = 1
            for f in short + files:
                self._add(grid, f, row, 0)
                row += 1
            self._add(grid, extra[0], row, 0, 1, extra[1], extra[2])
            row += 1
        else:
            for c in range(per_row):
                grid.setColumnStretch(2 * c + 1, 1)
            for k, f in enumerate(files):                     # beside the check box: one config file, extra arguments
                self._add(grid, f, 0, 2 + 2 * k)
            self._add(grid, extra[0], 0, 2 + 2 * len(files), 1, extra[1], extra[2])
            row = 1
            for k, f in enumerate(short):
                self._add(grid, f, row + k // per_row, 2 * (k % per_row))
            row += (len(short) + per_row - 1) // per_row
        if step == "lpe":
            for s in X.switches(step):
                if s.role != "input":
                    continue
                lab = QtWidgets.QLabel(s.label)
                lab.setToolTip("%s: %s. Set in the group of the step that writes it." % (s.name, s.note))
                path, state = ElidedLabel(), hint("", False)
                cell = QtWidgets.QHBoxLayout()
                cell.setContentsMargins(0, 0, 0, 0)
                cell.addWidget(path, 1)
                cell.addWidget(state)
                grid.addWidget(lab, row, 0)
                grid.addLayout(cell, row, 1, 1, last - 1)
                self.inputs[s.field] = (path, state)
                row += 1
            label, tip, placeholder = OWN_FIELDS["lpe_output"]
            self._add(grid, "lpe_output", row, 0, last - 1, label, tip, placeholder)
            row += 1
        prev = Preview(3, copy_tip="Copy the command")          # two lines for short names, three for long ones
        self.previews[step] = prev
        self._order.append(prev.copy_btn)
        grid.addWidget(prev, row, 0, 1, last)
        return box

    # ---- edits
    def _edited(self, field, text):
        ex = self.ex
        if field.startswith("extra_args:"):
            ex.extra_args[field.split(":")[1]] = text
        elif field == "workdir":
            self._set_workdir(text)
        else:
            setattr(ex, field, text)
        self.changed()

    def _set_workdir(self, text):
        """Absolute in memory; a relative one is seen from the setup file, as in the file. Empty stays a problem."""
        text = os.path.expanduser(text.strip())
        base = os.path.dirname(self.setup.path) if self.setup.path else os.getcwd()
        self.ex.workdir = os.path.normpath(os.path.join(base, text)) if text else ""

    def _toggled(self, step, on):
        if self.ex.steps.get(step, True) != on:
            self.ex.steps[step] = on
            self.changed()

    def browse_workdir(self):
        path = self.services.choose_file("Work directory", self.ex.workdir, directory=True)
        if path:
            self._set_workdir(path)
            self.fields["workdir"].setText(self.ex.workdir)
            self.changed()

    def commit(self):
        """Take over a table cell that is still being edited."""
        self.cfg.commit()

    # ---- display
    def load(self):
        """All widgets from the Extraction object."""
        ex = self.ex
        for field, edit in self.fields.items():
            edit.setText(ex.extra_args.get(field.split(":")[1], "") if field.startswith("extra_args:")
                         else getattr(ex, field))
            edit.setCursorPosition(0)
        for step, check in self.checks.items():
            check.setChecked(bool(ex.steps.get(step, True)))
        self.cfg.load()

    def refresh(self, problems):
        """Previews, states of files and error marks for the current setup; problems: list of extract.Issue."""
        ex, by_field = self.ex, {}
        for p in problems:
            by_field.setdefault(p.field, []).append(p.text)
        for field, edit in self.fields.items():
            edit.set_problem("\n".join(by_field.get(field, [])))
        for check in self.checks.values():
            set_problem(check, "\n".join(by_field.get("steps", [])))
        for step, prev in self.previews.items():
            try:
                prev.set_text(E.command_line(E.step_command(ex, step)))
            except E.ExtractError as e:
                prev.set_text("no command: %s" % e, False)
        for field, (path, state) in self.inputs.items():
            try:
                full = E.resolve(ex, getattr(ex, field))
                path.set_full_text(full)
                state.setText(_file_state(full))
            except (E.ExtractError, ValueError) as e:
                path.set_full_text(str(e))
                state.setText("")
        self.cfg.refresh(by_field)

    def focus_field(self, field):
        """Focus the widget of an Issue.field."""
        if field == "steps":
            w = self.checks[X.STEPS[0]]
        elif field == "cfg" or field.startswith("cfg:"):
            self.cfg.select(int(field.split(":")[1]) if ":" in field else 0)
            w = self.cfg.table
        else:
            w = self.fields.get(field)
        if w is not None:
            w.setFocus()
            if isinstance(w, QtWidgets.QLineEdit):
                w.selectAll()


# ======================================================================== emir.cfg
class _CfgTable(QtWidgets.QTableWidget):
    def editors(self):
        """Open cell editors (a closed one stays a hidden child until the event loop deletes it)."""
        return [e for e in self.viewport().findChildren(QtWidgets.QLineEdit) if not e.isHidden()]

    def commit(self):
        """Close an open cell editor and keep its text."""
        for editor in self.editors():
            self.commitData(editor)
            self.closeEditor(editor, QtWidgets.QAbstractItemDelegate.EndEditHint.NoHint)


class CfgPanel(QtWidgets.QGroupBox):
    """The [key, value] pairs of the setup as a table in file order; as wide as its keys and buttons need."""
    KEY, VALUE = 0, 1

    def __init__(self, setup, changed, services, parent=None):
        super(CfgPanel, self).__init__("LPE config file", parent)
        self.setup, self.changed, self.services = setup, changed, services
        self._marks = {}                  # row -> (tooltip, colour) as shown
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 0)
        lay.setSpacing(4)
        self.table = make_table(["Key", "Value"], self.VALUE, len(X.CFG_KEYS), _CfgTable())
        self.table.setTabKeyNavigation(False)
        self.table.itemChanged.connect(self._item_changed)
        self._fit_table()
        lay.addWidget(self.table, 1)
        rows = [QtWidgets.QHBoxLayout() for _ in range(2)]    # one row would be wider than the table
        self.buttons = {}
        for k, (name, slot, tip) in enumerate((
                ("Add", self.add, "Add a key below the selected one"),
                ("Remove", self.remove, "Remove the selected key"),
                ("Up", lambda: self.move(-1), "Move the selected key up"),
                ("Down", lambda: self.move(1), "Move the selected key down"),
                ("Defaults", self.defaults, "Replace the table by the keys and values of the engineer's flow "
                                            "description (asks first)"),
                ("Load file…", self.load_file, "Read the keys of an existing config file into the table"),
                ("Write file", self.write_file, "Write the config file now, without a run"),
                ("Text…", self.show_text, "Show the text of the file as it will be written, with its path"))):
            b = tool_button(name, slot, tip, True)
            b.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
            self.buttons[name] = b
            rows[k // 4].addWidget(b)
        for row in rows:                                      # the rows of the table, then the file
            row.setSpacing(4)
            lay.addLayout(row)
        self.path = ElidedLabel()
        lay.addWidget(self.path)
        self.state = hint("", False)
        lay.addWidget(self.state)

    @property
    def ex(self):
        return self.setup.extraction

    def tab_widgets(self):
        return [self.table] + list(self.buttons.values())

    def _fit_table(self):
        """Key column for the widest default key; value column for the widest default value or a check box with its
        word, beside a vertical scroll bar (a longer key of the user is cut off, the column can be dragged)."""
        t = self.table
        t.ensurePolished()
        fm, style = t.fontMetrics(), t.style()

        def width(texts):
            return max(fm.boundingRect(s).width() for s in texts) + 14                     # margins of a cell
        box = style.pixelMetric(QtWidgets.QStyle.PixelMetric.PM_IndicatorWidth, None, t) + 10
        key = width(k.name for k in X.CFG_KEYS)
        value = max(width(v for _, v in X.cfg_defaults()), box + width(["YES"]))
        t.setColumnWidth(self.KEY, key)
        t.setMinimumWidth(key + value + 2 * t.frameWidth()
                          + style.pixelMetric(QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent, None, t))

    # ---- table <-> setup
    @staticmethod
    def _is_switch(pair):
        entry = X.cfg_key(pair[0])
        return entry is not None and entry.kind == "yesno" and pair[1] in ("YES", "NO")

    @staticmethod
    def _tips(pair):
        entry = X.cfg_key(pair[0])
        if entry is None:
            return "Not in the registry: unchecked."
        return "%s; default %s.%s\nSource: %s; %s." % (
            {"yesno": "YES or NO", "int": "Whole number", "text": "Text"}[entry.kind], entry.default,
            " " + entry.note if entry.note else "", entry.source, "checked" if entry.verified else "unchecked")

    def _show_value(self, row):
        """Value cell of a row: a check box with the word for a valid YES/NO key, else editable text. The item is
        changed in place: this also runs while Qt is handling its itemChanged signal."""
        pair = self.ex.cfg[row]
        it = self.table.item(row, self.VALUE)
        if it is None:
            it = text_item("")
            self.table.setItem(row, self.VALUE, it)
        it.setText(pair[1])
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if self._is_switch(pair):
            it.setFlags(base | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if pair[1] == "YES" else Qt.CheckState.Unchecked)
        else:
            it.setFlags(base | Qt.ItemFlag.ItemIsEditable)
            it.setData(Qt.ItemDataRole.CheckStateRole, None)

    def load(self):
        old = self.table.blockSignals(True)
        self._marks = {}
        try:
            self.table.setRowCount(len(self.ex.cfg))
            for row, pair in enumerate(self.ex.cfg):
                self.table.setItem(row, self.KEY, text_item(pair[0], True))
                self._show_value(row)
        finally:
            self.table.blockSignals(old)

    def _item_changed(self, item):
        row, pair = item.row(), self.ex.cfg[item.row()]
        if item.column() == self.KEY:
            pair[0] = item.text().strip()
        elif item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            pair[1] = "YES" if item.checkState() == Qt.CheckState.Checked else "NO"
        else:
            pair[1] = item.text().strip()
        old = self.table.blockSignals(True)
        try:
            self.table.item(row, self.KEY).setText(pair[0])
            self._show_value(row)
        finally:
            self.table.blockSignals(old)
        self.changed()

    def commit(self):
        self.table.commit()

    def select(self, row):
        if 0 <= row < self.table.rowCount():
            self.table.setCurrentCell(row, self.VALUE)

    # ---- buttons
    def _replace(self, pairs, row=0):
        self.ex.cfg = [list(p) for p in pairs]
        self.load()
        self.select(min(row, len(pairs) - 1))
        self.changed()

    def add(self):
        self.commit()
        row = self.table.currentRow() + 1 if self.table.currentRow() >= 0 else len(self.ex.cfg)
        self._replace(self.ex.cfg[:row] + [["", ""]] + self.ex.cfg[row:], row)
        self.table.setCurrentCell(row, self.KEY)
        self.table.editItem(self.table.item(row, self.KEY))

    def remove(self):
        self.commit()
        row = self.table.currentRow()
        if row >= 0:
            self._replace(self.ex.cfg[:row] + self.ex.cfg[row + 1:], row)

    def move(self, step):
        self.commit()
        row, pairs = self.table.currentRow(), list(self.ex.cfg)
        if row >= 0 and 0 <= row + step < len(pairs):
            pairs[row], pairs[row + step] = pairs[row + step], pairs[row]
            self._replace(pairs, row + step)

    def defaults(self):
        self.commit()
        if self.services.ask("Default config", "Replace all keys and values of the table by the defaults?",
                             [("yes", "Replace"), ("no", "Cancel")]) == "yes":
            self._replace(X.cfg_defaults())

    def load_file(self):
        try:
            start = E.cfg_path(self.ex)
        except (E.ExtractError, ValueError):
            start = self.ex.workdir
        path = self.services.choose_file("Load a config file", start)
        if path:
            self.load_pairs(path)

    def load_pairs(self, path):
        """Table := pairs of the file; False (and the reasons in a dialog) when a line cannot be read."""
        self.commit()
        try:
            with open(path, "r", encoding="utf-8", newline="") as fh:
                pairs, problems = E.parse_cfg(fh.read())
        except (OSError, UnicodeDecodeError) as e:
            self.services.report_error("cannot read %s" % path, e)
            return False
        lines = [str(p) for p in problems] or ([] if pairs else ["the file holds no KEY: VALUE line"])
        if lines:
            self.services.message("Not loaded: %d problem(s) in %s" % (len(lines), path), error=True)
            self.services.show_text("Config file not loaded", "\n".join([path] + lines),
                                    "The table is unchanged. Every line must be empty or KEY: VALUE.")
            return False
        self._replace(pairs)
        self.services.message("Loaded %d keys from %s" % (len(pairs), path))
        return True

    def write_file(self):
        """Write now; a file the tool did not write is a question."""
        self.commit()
        try:
            problems, _ = E.validate_cfg(self.ex)
            if problems:
                raise E.ExtractError("; ".join(map(str, problems)))
            force = self.services.ask_foreign()
            if force is None:
                return
            path = E.write_cfg(self.ex, force)
        except (ValueError, OSError) as e:
            self.services.report_error("config file not written", e)
            return
        self.changed()                                        # the ownership hash goes into the setup file
        self.services.message("Written: %s" % path)

    def show_text(self):
        """The text of the file as it will be written; the note names the file."""
        self.commit()
        problems, _ = E.validate_cfg(self.ex)
        if problems:
            note = "Not written before these problems are solved: %s" % "; ".join(map(str, problems))
        else:
            note = "Text of %s as it will be written." % E.cfg_path(self.ex)
        self.services.show_text("LPE config file", E.cfg_text(self.ex), note)

    # ---- display
    def refresh(self, by_field):
        ex = self.ex
        error = theme.colors()["error"]
        old = self.table.blockSignals(True)
        try:
            for row, pair in enumerate(ex.cfg):
                why = "\n".join(by_field.get("cfg:%d" % row, []))
                mark = (self._tips(pair) + ("\n\nProblem: " + why if why else ""), error if why else "")
                if self._marks.get(row) == mark:              # touching a cell would reset its open editor
                    continue
                self._marks[row] = mark
                for col in (self.KEY, self.VALUE):
                    it = self.table.item(row, col)
                    it.setData(_ERROR_ROLE, QtGui.QBrush(QtGui.QColor(error)) if why else None)
                    it.setToolTip(mark[0])
        finally:
            self.table.blockSignals(old)
        flag(self.table, "error", any(f == "cfg" or f.startswith("cfg:") for f in by_field))
        self.table.setToolTip("\n".join(by_field.get("cfg", [])))
        self.refresh_state()

    def refresh_state(self):
        try:
            self.path.set_full_text(E.cfg_path(self.ex))
            self.state.setText(CFG_STATE_TEXT[E.cfg_state(self.ex)])
        except (E.ExtractError, ValueError) as e:
            self.path.set_full_text(str(e))
            self.state.setText("")
