"""
analysis_tab.py -- one widget class for the Analyses tab (tab='main') and the RF Analyses tab (tab='rf').

Left: the analyses of this tab in setup order (checkbox = enabled, name, one-line statement), the
Add menu grouped by topic, Duplicate, Delete (Ctrl+Z restores the last deletion), drag to reorder.
Right: the generated form of the selected analysis (forms.AnalysisForm).
The RF tab adds `Insert source…` (analyses.SOURCE_TEMPLATES appended to the extra lines).
"""
import copy

from pyqtgraph.Qt import QtCore, QtWidgets

from .. import analyses as an
from ..setup import new_id
from .forms import AnalysisForm, one_line, summary
from .widgets import ROLE, button, exec_, hint, scroll_page, shortcut

Qt = QtCore.Qt

__all__ = ["AnalysisTab", "GROUPS", "SourceDialog", "groups_for"]

# Add-menu groups (presentation only); definitions of the tab not listed here go to "Other".
GROUPS = {
    "main": [("DC & operating point", ("OP", "DC", "TF", "SENS")),
             ("AC & noise", ("AC", "NOISE", "PZ", "LSTB", "DISTO")),
             ("Transient", ("TRAN", "TRANNOISE", "FOUR", "FFT")),
             ("Statistical & matching", ("DCMATCH", "ACMATCH")),
             ("Other", ())],
    "rf": [("Linear S-parameters & noise", ("LIN", "LINNF")),
           ("Harmonic balance", ("HB", "HBAC", "HBNOISE", "HBXF", "HBLSP", "HBLIN")),
           ("Shooting Newton", ("SN", "SNAC", "SNNOISE", "SNXF", "SNFT", "PTDNOISE")),
           ("Oscillators & phase noise", ("HBOSC", "SNOSC", "PHASENOISE", "ACPHASENOISE")),
           ("Envelope", ("ENV", "ENVOSC", "ENVFFT")),
           ("Other", ())],
}


def groups_for(tab):
    """[(group title, [AnalysisDef])] covering every definition of the tab exactly once."""
    defs = an.defs(tab)
    keys = [d.key for d in defs]
    used = set()
    out = []
    for title, members in GROUPS[tab]:
        ds = [an.get(k) for k in members if k in keys and k not in used]
        used.update(d.key for d in ds)
        if title == "Other":
            ds += [d for d in defs if d.key not in used]
            used.update(d.key for d in ds)
        if ds:
            out.append((title, ds))
    return out


class _List(QtWidgets.QListWidget):
    """List with internal drag-and-drop; `reordered` after a drop."""
    reordered = QtCore.Signal()

    def __init__(self, parent=None):
        super(_List, self).__init__(parent)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrap(False)

    def dropEvent(self, ev):
        super(_List, self).dropEvent(ev)
        self.reordered.emit()


class SourceDialog(QtWidgets.QDialog):
    """Pick one of analyses.SOURCE_TEMPLATES."""

    def __init__(self, parent=None):
        super(SourceDialog, self).__init__(parent)
        self.setWindowTitle("Insert an RF source into the extra lines")
        self.resize(640, 420)
        lay = QtWidgets.QVBoxLayout(self)
        row = QtWidgets.QHBoxLayout()
        self.list = QtWidgets.QListWidget()
        for label, text, hlp in an.SOURCE_TEMPLATES:
            it = QtWidgets.QListWidgetItem(label)
            it.setToolTip(hlp)
            self.list.addItem(it)
        self.list.setMaximumWidth(240)
        row.addWidget(self.list)
        right = QtWidgets.QVBoxLayout()
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumHeight(90)
        self.help = hint("")
        right.addWidget(self.text)
        right.addWidget(self.help)
        right.addStretch(1)
        row.addLayout(right, 1)
        lay.addLayout(row, 1)
        lay.addWidget(hint(getattr(an, "SOURCE_TEMPLATES_NOTE", "")))
        lay.addWidget(hint("The line is appended to the extra lines on the Options tab; edit node names and "
                           "values there."))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                        | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Insert")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.list.currentRowChanged.connect(self._show)
        self.list.itemDoubleClicked.connect(lambda _it: self.accept())
        self.list.setCurrentRow(0)

    def _show(self, row):
        if 0 <= row < len(an.SOURCE_TEMPLATES):
            _, text, hlp = an.SOURCE_TEMPLATES[row]
            self.text.setPlainText(text)
            self.help.setText(hlp)

    def index(self):
        return self.list.currentRow()


class AnalysisTab(QtWidgets.QWidget):
    def __init__(self, win, tab="main", parent=None):
        super(AnalysisTab, self).__init__(parent)
        self.win = win
        self.tab = tab
        self.form = None
        self._deleted = None            # (entry, index in setup.analyses)
        self._busy = False
        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        outer.addWidget(split)

        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 4, 0)
        btns = QtWidgets.QHBoxLayout()
        self.add_btn = QtWidgets.QPushButton("Add ▾")
        self.add_menu = QtWidgets.QMenu(self.add_btn)
        self.add_menu.setToolTipsVisible(True)
        for title, ds in groups_for(tab):
            sec = self.add_menu.addSection(title)
            sec.setEnabled(False)
            for d in ds:
                desc = one_line(d)
                if len(desc) > 60:
                    desc = desc[:57].rstrip() + "…"
                act = self.add_menu.addAction("%s (%s) — %s" % (d.label, d.statement, desc))
                act.setData(d.key)
                act.setToolTip(one_line(d))
                act.triggered.connect(lambda _c=False, k=d.key: self.add(k))
        self.add_btn.setMenu(self.add_menu)
        self.dup_btn = button("Duplicate", self.duplicate, tip="Copy the selected analysis")
        self.del_btn = button("Delete", self.delete, tip="Delete the selected analysis (Ctrl+Z restores it)")
        btns.addWidget(self.add_btn)
        btns.addWidget(self.dup_btn)
        btns.addWidget(self.del_btn)
        btns.addStretch(1)
        ll.addLayout(btns)
        self.list = _List()
        self.list.currentRowChanged.connect(self._select_row)
        self.list.itemChanged.connect(self._item_changed)
        self.list.reordered.connect(self._reordered)
        ll.addWidget(self.list, 1)
        self.empty = hint("No analysis yet: choose one with Add ▾.")
        ll.addWidget(self.empty)
        ll.addWidget(hint("Checkbox: enabled. Drag to reorder. Ctrl+Z restores the last deleted analysis."))
        if tab == "rf":
            self.src_btn = button("Insert source…", self.insert_source_dialog,
                                  tip="Append an HB/HBAC/SNAC source or port line to the extra lines")
            ll.addWidget(self.src_btn)
            ll.addWidget(hint("RF analyses run with the plain hspice command set on the Options tab "
                              "(the unified binary, D-2010.03 and later; an HSPICE RF licence or a second "
                              "HSPICE licence)."))
        left.setMinimumWidth(220)
        self.list.setMinimumHeight(90)
        split.addWidget(scroll_page(left))

        self.right = QtWidgets.QWidget()
        self.right_lay = QtWidgets.QVBoxLayout(self.right)
        self.right_lay.setContentsMargins(0, 0, 0, 0)
        self.placeholder = hint("Select an analysis on the left to edit it.")
        self.right_lay.addWidget(self.placeholder)
        self.right_lay.addStretch(1)
        self.scroll = scroll_page(self.right)
        split.addWidget(self.scroll)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 560])
        shortcut("Ctrl+Z", self, self.undo_delete, Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut("Delete", self.list, self.delete, Qt.ShortcutContext.WidgetShortcut)
        self.load()

    # ---- data
    def entries(self):
        out = []
        for e in self.win.setup.analyses:
            try:
                if an.get(e.type).tab == self.tab:
                    out.append(e)
            except KeyError:
                if self.tab == "main":          # unknown types are shown on the main tab
                    out.append(e)
        return out

    def entry(self, eid):
        return next((e for e in self.win.setup.analyses if e.id == eid), None)

    def current_entry(self):
        it = self.list.currentItem()
        return self.entry(it.data(ROLE)) if it is not None else None

    # ---- rendering
    def load(self, select_id=None):
        """Re-render the list from the setup; keeps (or sets) the selection."""
        cur = select_id or (self.current_entry().id if self.current_entry() is not None else None)
        self._busy = True
        self.list.clear()
        for e in self.entries():
            it = QtWidgets.QListWidgetItem()
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
                        | Qt.ItemFlag.ItemIsDragEnabled)
            it.setData(ROLE, e.id)
            it.setCheckState(Qt.CheckState.Checked if e.enabled else Qt.CheckState.Unchecked)
            self.list.addItem(it)
        self._busy = False
        self.refresh_items()
        ids = [self.list.item(i).data(ROLE) for i in range(self.list.count())]
        row = ids.index(cur) if cur in ids else (0 if ids else -1)
        self.empty.setVisible(not ids)
        self._busy = True
        self.list.setCurrentRow(row)
        self._busy = False
        self._show_form(self.entry(ids[row]) if row >= 0 else None)

    def refresh_items(self):
        ctx = self.win.analysis_context()
        self._busy = True
        for i in range(self.list.count()):
            it = self.list.item(i)
            e = self.entry(it.data(ROLE))
            if e is None:
                continue
            try:
                label = an.get(e.type).label
            except KeyError:
                label = e.type
            probs = an.validate(e, ctx) if e.enabled else []
            text = "%s%s   %s" % ("⚠ " if probs else "", label, summary(e, ctx))
            it.setText(text)
            tip = summary(e, ctx)
            if probs:
                tip += "\n\n" + "\n".join("• " + p for p in probs)
            if not e.enabled:
                tip += "\n\n(disabled: not written to the deck)"
            it.setToolTip(tip)
        self._busy = False

    def _show_form(self, e):
        if self.form is not None:
            self.right_lay.removeWidget(self.form)
            self.form.setParent(None)
            self.form.deleteLater()
            self.form = None
        self.placeholder.setVisible(e is None)
        if e is None:
            return
        try:
            self.form = AnalysisForm(self.win, e)
        except Exception as exc:                       # an unknown type or a registry problem
            self.win.report_error("cannot build the form of %s" % e.type, exc)
            self.placeholder.setText("Cannot edit %s: %s" % (e.type, exc))
            self.placeholder.setVisible(True)
            return
        self.form.changed.connect(self._form_changed)
        self.right_lay.insertWidget(0, self.form)

    def on_setup_changed(self, what):
        if what in ("netlist", "extra", "analyses", "params", "all"):
            if what == "all":                    # a new setup (Load Saved Setup): no undo into it
                self._deleted = None
                self.load()
                return
            self.refresh_items()
            if self.form is not None:
                self.form.refresh()

    # ---- actions
    def _select_row(self, row):
        if self._busy:
            return
        self._show_form(self.entry(self.list.item(row).data(ROLE)) if row >= 0 else None)

    def select(self, eid):
        for i in range(self.list.count()):
            if self.list.item(i).data(ROLE) == eid:
                self.list.setCurrentRow(i)
                return True
        return False

    def _item_changed(self, it):
        if self._busy:
            return
        e = self.entry(it.data(ROLE))
        if e is None:
            return
        on = it.checkState() == Qt.CheckState.Checked
        if e.enabled != on:
            e.enabled = on
            self.win.changed("analyses")

    def _form_changed(self):
        self.refresh_items()
        self.win.changed("analyses", source=self)

    def _reordered(self):
        ids = [self.list.item(i).data(ROLE) for i in range(self.list.count())]
        mine = [e.id for e in self.entries()]
        if ids == mine or sorted(ids) != sorted(mine):
            return
        by_id = {e.id: e for e in self.win.setup.analyses}
        it = iter(ids)
        new = []
        for e in self.win.setup.analyses:
            new.append(by_id[next(it)] if e.id in mine else e)
        self.win.setup.analyses[:] = new
        self.win.changed("analyses")

    def add(self, key):
        e = self.win.setup.add_analysis(key)
        added = self.win.setup.add_default_probes(key)
        self.load(select_id=e.id)
        self.win.changed("analyses")
        if added:
            outputs = getattr(self.win, "outputs_tab", None)
            if outputs is not None:
                outputs.load()                      # the probe table shows the added rows
            self.win.status("Added the default probes of %s: %s" % (an.get(key).label, "; ".join(added)))
        return e

    def duplicate(self):
        e = self.current_entry()
        if e is None:
            return None
        c = copy.deepcopy(e)
        c.id = new_id("a", [x.id for x in self.win.setup.analyses])
        lst = self.win.setup.analyses
        lst.insert(lst.index(e) + 1, c)
        self.load(select_id=c.id)
        self.win.changed("analyses")
        return c

    def delete(self):
        e = self.current_entry()
        if e is None:
            return None
        lst = self.win.setup.analyses
        idx = lst.index(e)
        row = self.list.currentRow()
        self._deleted = (e, idx)
        del lst[idx]
        self.load()
        if self.list.count():
            self.list.setCurrentRow(min(row, self.list.count() - 1))
        self.win.changed("analyses")
        self.win.status("Deleted %s; Ctrl+Z restores it." % an.get(e.type).label if e.type in an.REGISTRY
                        else "Deleted %s." % e.type)
        return e

    def undo_delete(self):
        if self._deleted is None:
            self.win.status("Nothing to restore.")
            return None
        e, idx = self._deleted
        self._deleted = None
        lst = self.win.setup.analyses
        if any(x.id == e.id for x in lst):
            e.id = new_id("a", [x.id for x in lst])
        lst.insert(min(idx, len(lst)), e)
        self.load(select_id=e.id)
        self.win.changed("analyses")
        self.win.status("Restored the deleted analysis.")
        return e

    def insert_source_dialog(self):
        dlg = SourceDialog(self)
        if exec_(dlg) == QtWidgets.QDialog.DialogCode.Accepted and dlg.index() >= 0:
            self.insert_source(dlg.index())

    def insert_source(self, index):
        label, text, _ = an.SOURCE_TEMPLATES[index]
        s = self.win.setup
        cur = s.extra_lines.rstrip("\n")
        s.extra_lines = (cur + "\n" if cur else "") + "* %s (edit nodes and values)\n%s\n" % (label, text)
        self.win.changed("extra")
        self.win.show_tab("options", focus="extra")
        self.win.status("Inserted '%s' into the extra lines." % label)
