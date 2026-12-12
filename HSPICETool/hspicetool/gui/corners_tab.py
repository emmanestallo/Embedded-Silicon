"""
corners_tab.py -- model files and corners x temperatures.

Model files: enabled, path, kind lib/include, default section (editable combo filled in the
background from netlist.lib_sections, cached per (path, mtime, size)).
Corners: enabled, name, one column per model file (section, '(default)' or '(omit)'),
temperatures, parameter overrides. The run-count line comes from deck.expand_runs (and the job count, when a
repeated analysis type gives several decks per run, from deck.analysis_parts).
"""
import os
import re
from collections import OrderedDict

from pyqtgraph.Qt import QtCore, QtWidgets

from .. import deck
from ..netlist import lib_sections, split_kv, tokenize
from ..setup import Corner
from ..units import parse_eng
from .widgets import (EngEdit, PathEdit, Spinner, button, check_item, combo, exec_, hint, is_checked,
                      make_table, set_combo_text, text_item)

Qt = QtCore.Qt

__all__ = ["CornersTab", "SectionCache", "TypicalSetDialog", "parse_temps", "parse_params", "DEFAULT", "OMIT"]

DEFAULT, OMIT = "(default)", "(omit)"
TYPICAL = ("TT", "SS", "FF", "SF", "FS")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# ======================================================================== parsing of cell text
def parse_temps(text):
    """('27, 125' -> ([27.0, 125.0], None)); ([], None) for empty; (None, message) when invalid."""
    toks = [t for t in re.split(r"[\s,;]+", (text or "").strip()) if t]
    out = []
    for t in toks:
        try:
            out.append(float(t))
        except ValueError:
            try:
                out.append(parse_eng(t))
            except ValueError:
                return None, "%r is not a temperature in °C" % t
    return out, None


def parse_params(text):
    """('vdd=0.72 ibias=9u' -> (OrderedDict, None)); (None, message) when a token is not name=value."""
    out = OrderedDict()
    for tok in tokenize((text or "").strip()):
        kv = split_kv(tok)
        if kv is None or not _IDENT.match(kv[0].strip()) or not kv[1].strip():
            return None, "%r is not name=value" % tok
        out[kv[0].strip()] = kv[1].strip()
    return out, None


def format_params(d):
    return " ".join("%s=%s" % (k, v) for k, v in d.items())


def format_temps(temps):
    return " ".join(deck.fmt_temp(t) for t in temps)


# ======================================================================== section cache
class SectionCache(QtCore.QObject):
    """lib_sections() of model files in a worker thread, cached per (path, mtime, size)."""
    updated = QtCore.Signal(str)

    def __init__(self, tasks, parent=None):
        super(SectionCache, self).__init__(parent)
        self.tasks = tasks
        self._data = {}
        self._pending = set()

    @staticmethod
    def _key(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (os.path.abspath(path), st.st_mtime_ns, st.st_size)

    def get(self, path):
        """('ok', [names]) | ('loading', None) | ('error', message) | ('none', None)."""
        if not path:
            return "none", None
        key = self._key(path)
        if key is None:
            return "error", "file not found: %s" % path
        if key in self._data:
            return self._data[key]
        if key not in self._pending:
            self._pending.add(key)
            self.tasks.run(lambda: lib_sections(key[0]),
                           lambda names, k=key: self._store(k, ("ok", list(names))),
                           lambda e, tb, k=key: self._store(k, ("error", "could not read: %s" % e)),
                           title="sections of %s" % os.path.basename(path))
        return "loading", None

    def _store(self, key, value):
        self._pending.discard(key)
        self._data[key] = value
        self.updated.emit(key[0])


# ======================================================================== typical set dialog
def guess_section(corner, sections):
    c = corner.lower()
    for s in sections:
        if s.lower() == c:
            return s
    for s in sections:
        if re.search(r"(^|[^a-z])%s([^a-z]|$)" % c, s.lower()):
            return s
    return ""


class TypicalSetDialog(QtWidgets.QDialog):
    """Map section names to TT/SS/FF/SF/FS and give a temperature list."""

    def __init__(self, models, sections_of, parent=None):
        super(TypicalSetDialog, self).__init__(parent)
        self.setWindowTitle("Add a typical corner set")
        self.models = [m for m in models if m.kind == "lib" and m.enabled]
        self.sections_of = sections_of
        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.model = combo([os.path.basename(m.path) or m.id for m in self.models],
                           data=[m.id for m in self.models])
        self.model.currentIndexChanged.connect(lambda _i: self._fill())
        form.addRow("Model library", self.model)
        self.rows = {}
        for c in TYPICAL:
            chk = QtWidgets.QCheckBox(c)
            chk.setChecked(True)
            cb = combo([], editable=True)
            cb.setMinimumWidth(160)
            form.addRow(chk, cb)
            self.rows[c] = (chk, cb)
        self.temps = EngEdit("-40 27 125")
        self.temps.set_check(lambda t: parse_temps(t)[1])
        form.addRow("Temperatures [°C]", self.temps)
        lay.addLayout(form)
        self.note = hint("Sections found in the library are listed; the closest name is preselected. "
                         "An empty section uses the file's default section.")
        lay.addWidget(self.note)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                        | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._fill()

    def _fill(self):
        mid = self.model.currentData()
        m = next((x for x in self.models if x.id == mid), None)
        secs = self.sections_of(m.path) if m is not None else []
        for c, (chk, cb) in self.rows.items():
            cb.clear()
            cb.addItems([""] + list(secs))
            cb.setEditText(guess_section(c, secs))

    def corners(self):
        """[Corner] for the checked rows (names TT, SS, ...)."""
        temps, err = parse_temps(self.temps.text())
        temps = temps or []
        mid = self.model.currentData()
        out = []
        for c, (chk, cb) in self.rows.items():
            if not chk.isChecked():
                continue
            sec = cb.currentText().strip()
            secs = OrderedDict([(mid, sec)]) if (mid and sec) else OrderedDict()
            out.append(Corner(c, True, secs, list(temps), OrderedDict()))
        return out


# ======================================================================== tab
class CornersTab(QtWidgets.QWidget):
    def __init__(self, win, parent=None):
        super(CornersTab, self).__init__(parent)
        self.win = win
        self.cache = SectionCache(win.tasks, self)
        self.cache.updated.connect(self._sections_arrived)
        self._busy = False
        self._section_widgets = []         # (model id, QComboBox, Spinner or None, kind 'default'|'corner')
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)

        lay.addWidget(QtWidgets.QLabel("Model files"))
        self.models = make_table(["On", "File", "Kind", "Default section"], stretch=1, min_rows=2, max_rows=6)
        self.models.setColumnWidth(0, 36)
        self.models.setColumnWidth(2, 90)
        self.models.setColumnWidth(3, 190)
        self.models.itemChanged.connect(self._model_item_changed)
        lay.addWidget(self.models)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(button("Add model file…", self.add_model_dialog))
        row.addWidget(button("Remove", self.remove_models, tip="Remove the selected model files"))
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(hint("lib: written as .LIB 'file' section; include: .INCLUDE 'file'. Each corner picks a "
                           "section per library in its own column below."))

        lay.addSpacing(6)
        lay.addWidget(QtWidgets.QLabel("Corners"))
        self.corners = make_table(["On", "Name"], min_rows=3, max_rows=10)
        self.corners.itemChanged.connect(self._corner_item_changed)
        lay.addWidget(self.corners)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(button("Add", self.add_corner))
        row.addWidget(button("Duplicate", self.duplicate_corner))
        row.addWidget(button("Delete", self.delete_corners))
        row.addWidget(button("Add typical set…", self.typical_dialog,
                             tip="Create TT/SS/FF/SF/FS corners from the sections of a library"))
        row.addStretch(1)
        row.addWidget(QtWidgets.QLabel("Nominal temperature [°C]"))
        self.tnom = EngEdit(allow_empty=False, allow_param=False)
        self.tnom.setMaximumWidth(80)
        self.tnom.setToolTip("Used by corners without temperatures and when no corner exists")
        self.tnom.edited.connect(self._tnom_edited)
        row.addWidget(self.tnom)
        lay.addLayout(row)
        lay.addWidget(hint("Temperatures: a list such as '-40 27 125' (empty: the nominal temperature). "
                           "Parameters: overrides such as 'vdd=0.72 ibias=9u' (they win over the design "
                           "variables). Section '(default)' uses the file's default section, '(omit)' leaves "
                           "the file out of that corner."))
        self.summary = QtWidgets.QLabel("")
        self.summary.setObjectName("summary")
        lay.addWidget(self.summary)
        lay.addStretch(1)
        self.load()

    # ---- sections
    def sections_of(self, path):
        st, names = self.cache.get(path)
        return names if st == "ok" else []

    def _fill_section_combo(self, cb, spinner, path, kind, extra=()):
        st, val = self.cache.get(path) if kind == "lib" else ("none", None)
        cur = cb.currentText()
        cb.blockSignals(True)
        cb.clear()
        cb.addItems(list(extra) + (val if st == "ok" else []))
        cb.setEditText(cur)
        cb.blockSignals(False)
        if spinner is not None:
            if st == "loading":
                spinner.start("reading the sections of %s…" % path)
            elif st == "error":
                spinner.stop("⚠", val)
            elif st == "ok":
                spinner.stop("", "%d section(s) found" % len(val))
            else:
                spinner.stop("", "")
        tip = {"loading": "reading sections…", "error": val or "", "ok": "sections: " + ", ".join(val or []),
               "none": "an .INCLUDE file has no sections" if kind == "include" else ""}[st]
        cb.setToolTip(tip)

    def _sections_arrived(self, path):
        self._busy = True
        for mid, cb, sp, which in self._section_widgets:
            m = self.win.setup.model(mid)
            if m is not None and os.path.abspath(m.path) == path:
                self._fill_section_combo(cb, sp, m.path, m.kind, () if which == "default" else (DEFAULT, OMIT))
        self._busy = False

    # ---- rendering
    def load(self):
        self._busy = True
        self._section_widgets = []
        self._load_models()
        self._load_corners()
        self.tnom.setText(deck.fmt_temp(self.win.setup.temp_nominal))
        self._busy = False
        self.update_summary()

    def _load_models(self):
        s = self.win.setup
        t = self.models
        t.setRowCount(0)
        for r, m in enumerate(s.models):
            t.insertRow(r)
            t.setItem(r, 0, check_item(m.enabled, "include this model file"))
            pe = PathEdit(m.path, "file", "Choose a model file", "Model files (*.lib *.l *.inc *.sp *.mdl *.txt);;"
                          "All files (*)")
            pe.changed.connect(lambda p, mid=m.id: self._model_path(mid, p))
            t.setCellWidget(r, 1, pe)
            k = combo(["lib", "include"])
            set_combo_text(k, m.kind)
            k.currentIndexChanged.connect(lambda _i, mid=m.id, c=k: self._model_kind(mid, c.currentText()))
            t.setCellWidget(r, 2, k)
            w = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(2)
            cb = combo([], editable=True)
            cb.setEditText(m.section)
            cb.setEnabled(m.kind == "lib")
            sp = Spinner()
            h.addWidget(cb, 1)
            h.addWidget(sp)
            t.setCellWidget(r, 3, w)
            self._section_widgets.append((m.id, cb, sp, "default"))
            self._fill_section_combo(cb, sp, m.path, m.kind)
            cb.setEditText(m.section)
            cb.editTextChanged.connect(lambda txt, mid=m.id: self._model_section(mid, txt))

    def model_columns(self):
        return [m.id for m in self.win.setup.models]

    def _col_temps(self):
        return 2 + len(self.win.setup.models)

    def _load_corners(self):
        s = self.win.setup
        t = self.corners
        heads = ["On", "Name"]
        names = [os.path.basename(m.path) or "(no file)" for m in s.models]
        for m, n in zip(s.models, names):
            heads.append(n if names.count(n) == 1 else "%s: %s" % (m.id, n))
        heads += ["Temperatures [°C]", "Parameters"]
        t.setRowCount(0)
        t.setColumnCount(len(heads))
        t.setHorizontalHeaderLabels(heads)
        for c, m in enumerate(s.models):
            hi = t.horizontalHeaderItem(2 + c)
            if hi is not None:
                hi.setToolTip("%s (%s)" % (m.path, m.kind))
        hh = t.horizontalHeader()
        for c in range(len(heads)):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(len(heads) - 1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        t.setColumnWidth(0, 36)
        t.setColumnWidth(1, 90)
        for c in range(len(s.models)):
            t.setColumnWidth(2 + c, 130)
        t.setColumnWidth(self._col_temps(), 130)
        for r, c in enumerate(s.corners):
            self._corner_row(r, c)

    def _corner_row(self, r, c):
        s = self.win.setup
        t = self.corners
        t.insertRow(r)
        t.setItem(r, 0, check_item(c.enabled, "run this corner"))
        t.setItem(r, 1, text_item(c.name))
        for j, m in enumerate(s.models):
            cb = combo([], editable=True)
            cb.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
            self._fill_section_combo(cb, None, m.path, m.kind, (DEFAULT, OMIT))
            v = (c.sections.get(m.id, "") or "").strip()
            cb.setEditText(DEFAULT if v == "" else OMIT if v == "-" else v)
            cb.editTextChanged.connect(lambda txt, ci=r, mid=m.id: self._corner_section(ci, mid, txt))
            t.setCellWidget(r, 2 + j, cb)
            self._section_widgets.append((m.id, cb, None, "corner"))
        t.setItem(r, self._col_temps(), text_item(format_temps(c.temps)))
        t.setItem(r, self._col_temps() + 1, text_item(format_params(c.params)))
        self._mark_corner(r)

    def _mark_corner(self, r):
        from pyqtgraph.Qt import QtGui
        col = QtGui.QColor(self.win.color("error"))
        t = self.corners
        checks = {1: (lambda x: None if x.strip() else "a corner needs a name"),
                  self._col_temps(): (lambda x: parse_temps(x)[1]),
                  self._col_temps() + 1: (lambda x: parse_params(x)[1])}
        for c, fn in checks.items():
            it = t.item(r, c)
            if it is None:
                continue
            msg = fn(it.text())
            it.setData(Qt.ItemDataRole.ForegroundRole, QtGui.QBrush(col) if msg else None)
            it.setToolTip(("Problem: " + msg) if msg else "")

    def update_summary(self):
        s = self.win.setup
        try:
            base = deck.expand_runs(s, split_monte=False)
            full = deck.expand_runs(s)
            nparts = len(deck.analysis_parts(s))
        except Exception as e:
            self.summary.setText("cannot count the runs: %s" % e)
            return
        corners = [c for c in s.corners if c.enabled] if s.corners else [None]
        ntemps = {len(c.temps) if (c is not None and c.temps) else 1 for c in corners}
        nc = len(corners)
        if not base:
            text = "No run: every corner is disabled."
        elif len(ntemps) == 1:
            nt = ntemps.pop()
            text = "%d corner%s × %d temperature%s = %d run%s" % (
                nc, "" if nc == 1 else "s", nt, "" if nt == 1 else "s", len(base), "" if len(base) == 1 else "s")
        else:
            text = "%d corners, %d corner × temperature pairs = %d runs" % (nc, len(base), len(base))
        if s.corners == []:
            text += " (no corner: one nominal run)"
        if len(full) != len(base) and base:
            text += " (%d with Monte Carlo split ×%d)" % (len(full), len(full) // len(base))
        if nparts > 1 and full:
            text += "; %d simulator jobs (%d decks per run: an analysis type is repeated)" % (len(full) * nparts,
                                                                                            nparts)
        self.summary.setText(text)
        self.summary.setToolTip("Runs: " + ", ".join(r.label for r in full[:40]) + (" …" if len(full) > 40 else ""))

    def run_counts(self):
        return len(deck.expand_runs(self.win.setup, split_monte=False)), len(deck.expand_runs(self.win.setup))

    def on_setup_changed(self, what):
        if what == "all":
            self.load()
        elif what in ("analyses", "monte"):
            self.update_summary()

    # ---- model edits
    def _model_item_changed(self, it):
        if self._busy or it.column() != 0:
            return
        m = self.win.setup.models[it.row()]
        m.enabled = is_checked(it)
        self.win.changed("models")

    def _model_path(self, mid, path):
        m = self.win.setup.model(mid)
        if m is None:
            return
        m.path = os.path.abspath(os.path.expanduser(path)) if path else ""
        self._reload_tables()
        self.win.changed("models")

    def _model_kind(self, mid, kind):
        if self._busy:
            return
        m = self.win.setup.model(mid)
        if m is None:
            return
        m.kind = kind
        self._reload_tables()
        self.win.changed("models")

    def _model_section(self, mid, text):
        if self._busy:
            return
        m = self.win.setup.model(mid)
        if m is not None:
            m.section = text.strip()
            self.win.changed("models")

    def _reload_tables(self):
        self._busy = True
        self._section_widgets = []
        self._load_models()
        self._load_corners()
        self._busy = False
        self.update_summary()

    def add_model_dialog(self):
        p = QtWidgets.QFileDialog.getOpenFileName(self, "Add a model file", self.win.netlist_dir(),
                                                  "Model files (*.lib *.l *.inc *.sp *.mdl *.txt);;All files (*)")
        p = p[0] if isinstance(p, tuple) else p
        if p:
            self.add_model_path(p)

    def add_model_path(self, path, kind=None, section=""):
        if kind is None:
            kind = "include" if os.path.splitext(path)[1].lower() in (".inc", ".sp", ".cir") else "lib"
        m = self.win.setup.add_model(path, kind, section)
        self._reload_tables()
        self.win.changed("models")
        return m

    def remove_models(self, rows=None):
        rows = sorted(rows if rows is not None else {i.row() for i in self.models.selectedIndexes()}, reverse=True)
        if not rows:
            self.win.status("Select the model files to remove first.")
            return
        s = self.win.setup
        for r in rows:
            if 0 <= r < len(s.models):
                mid = s.models[r].id
                del s.models[r]
                for c in s.corners:
                    c.sections.pop(mid, None)
        self._reload_tables()
        self.win.changed("models")

    # ---- corner edits
    def _corner_item_changed(self, it):
        if self._busy:
            return
        r, col = it.row(), it.column()
        s = self.win.setup
        if not 0 <= r < len(s.corners):
            return
        c = s.corners[r]
        if col == 0:
            c.enabled = is_checked(it)
        elif col == 1:
            c.name = it.text().strip()
        elif col == self._col_temps():
            temps, err = parse_temps(it.text())
            if err is None:
                c.temps = temps
        elif col == self._col_temps() + 1:
            params, err = parse_params(it.text())
            if err is None:
                c.params = params
        else:
            return
        self._busy = True
        self._mark_corner(r)
        self._busy = False
        self.update_summary()
        self.win.changed("corners")

    def _corner_section(self, r, mid, text):
        if self._busy:
            return
        s = self.win.setup
        if not 0 <= r < len(s.corners):
            return
        t = text.strip()
        v = "" if t in ("", DEFAULT) else "-" if t == OMIT else t
        c = s.corners[r]
        if v:
            c.sections[mid] = v
        else:
            c.sections.pop(mid, None)
        self.win.changed("corners")

    def set_cell(self, row, col, text):
        """Edit a text cell as the user would (tests)."""
        self.corners.item(row, col).setText(text)

    def add_corner(self):
        s = self.win.setup
        names = {c.name.lower() for c in s.corners}
        n = len(s.corners) + 1
        while "corner%d" % n in names:
            n += 1
        s.corners.append(Corner("corner%d" % n, True, OrderedDict(), [], OrderedDict()))
        self._reload_tables()
        self.win.changed("corners")

    def duplicate_corner(self):
        rows = sorted({i.row() for i in self.corners.selectedIndexes()})
        s = self.win.setup
        if not rows:
            self.win.status("Select a corner to duplicate first.")
            return
        import copy
        for r in reversed(rows):
            c = copy.deepcopy(s.corners[r])
            c.name = c.name + "_copy"
            s.corners.insert(r + 1, c)
        self._reload_tables()
        self.win.changed("corners")

    def delete_corners(self, rows=None):
        rows = sorted(rows if rows is not None else {i.row() for i in self.corners.selectedIndexes()}, reverse=True)
        if not rows:
            self.win.status("Select the corners to delete first.")
            return
        for r in rows:
            if 0 <= r < len(self.win.setup.corners):
                del self.win.setup.corners[r]
        self._reload_tables()
        self.win.changed("corners")

    def typical_dialog(self):
        dlg = TypicalSetDialog(self.win.setup.models, self.sections_of, self)
        if exec_(dlg) == QtWidgets.QDialog.DialogCode.Accepted:
            self.add_corners(dlg.corners())

    def add_corners(self, corners):
        s = self.win.setup
        names = {c.name.lower() for c in s.corners}
        for c in corners:
            base, n = c.name, 2
            while c.name.lower() in names:
                c.name = "%s_%d" % (base, n)
                n += 1
            names.add(c.name.lower())
            s.corners.append(c)
        self._reload_tables()
        self.win.changed("corners")

    def _tnom_edited(self, text):
        if self._busy or not self.tnom.valid():
            return
        try:
            self.win.setup.temp_nominal = parse_eng(text)
        except ValueError:
            return
        self.update_summary()
        self.win.changed("corners")
