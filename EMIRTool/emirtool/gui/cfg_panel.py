"""
cfg_panel.py -- the table of the extraction config file (emir.cfg): its keys and values in file order, with the
buttons that edit, load and write it. The text of the file, its rules and its state come from extract.py.
"""
from .. import extract as E
from .. import xcalibre as X
from . import theme
from .qt import QtCore, QtGui, QtWidgets
from .widgets import EditTable, ElidedLabel, flag, hint, make_table, text_item, tool_button

Qt = QtCore.Qt

__all__ = ["CfgPanel", "CFG_STATE_TEXT"]

# what the file on disk is: what the next run does with it when it passes the file
CFG_STATE_TEXT = {
    "absent": "not there yet: written by the next extraction",
    "same": "up to date",
    "owned": "written by EMIRTool and differs: updated at the next run",
    "foreign": "not written by EMIRTool and differs: the run will ask",
}
_ERROR_ROLE = Qt.ItemDataRole.ForegroundRole


class CfgPanel(QtWidgets.QGroupBox):
    """The [key, value] pairs of the setup as a table in file order; as wide as its keys and buttons need."""
    KEY, VALUE = 0, 1

    def __init__(self, setup, changed, services, parent=None):
        super(CfgPanel, self).__init__("Config file", parent)
        self.setup, self.changed, self.services = setup, changed, services
        self._marks = {}                  # row -> (tooltip, colour) as shown
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 0)
        lay.setSpacing(4)
        self.table = make_table(["Key", "Value"], self.VALUE, 8, EditTable())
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
                ("Defaults", self.defaults, "Replace the table by the default keys and values (asks first)"),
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
        self.use = hint("", False)                            # display only: the switch is a row of the table
        lay.addWidget(self.use)

    @property
    def ex(self):
        return self.setup.extraction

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
            force = E.cfg_state(self.ex) == "foreign"
            if force and self.services.ask("Config file not written by EMIRTool", "%s exists, was not written by "
                                           "EMIRTool and differs from the table. Overwrite it?" % E.cfg_path(self.ex),
                                           [("overwrite", "Overwrite"), ("cancel", "Cancel")]) != "overwrite":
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
        self.services.show_text("Config file", E.cfg_text(self.ex), note)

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
            text = CFG_STATE_TEXT[E.cfg_state(self.ex)]
            self.state.setText(text if self.ex.power_extract else text.partition(":")[0])
        except (E.ExtractError, ValueError) as e:
            self.path.set_full_text(str(e))
            self.state.setText("")
        self.use.setText(E.cfg_use(self.ex))
