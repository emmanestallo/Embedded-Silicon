"""
outputs_tab.py -- signals to save (.PROBE) and measurements (.MEASURE) with specs.

The analysis keyword combos list only the keywords some enabled analysis produces
(analyses.PROBE_KEYWORDS / MEASURE_KEYWORDS). The preview under the tables shows the .PROBE and
.MEASURE lines of the deck exactly as deck.build_deck wrote them for the first run.
"""
import re

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import analyses as an
from ..setup import Measure, Probe
from ..units import parse_eng
from .pickers import NetlistBrowser
from .widgets import (button, check_item, combo, exec_, fit_text, hint, is_checked, make_table, set_combo_text,
                      text_item)

Qt = QtCore.Qt

__all__ = ["OutputsTab", "measure_name", "deck_lines"]


def measure_name(label, existing):
    base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:14] or "meas"
    if not base[0].isalpha():
        base = "m_" + base
    base = base[:14]
    have = {e.lower() for e in existing}
    name, n = base, 2
    while name.lower() in have:
        name = "%s%d" % (base[:14 - len(str(n))], n)
        n += 1
    return name


def deck_lines(text, prefix):
    """Logical statement (with its '+' lines) of a deck text whose first line starts with prefix."""
    out = []
    lines = (text or "").splitlines()
    p = prefix.lower()
    for i, ln in enumerate(lines):
        if ln.lower().startswith(p):
            out.append(ln)
            j = i + 1
            while j < len(lines) and lines[j].startswith("+"):
                out.append(lines[j])
                j += 1
            break
    return out


def deck_block(text, name):
    """Lines of the '* ---- name ----' block of a deck."""
    out, on = [], False
    for ln in (text or "").splitlines():
        if ln.startswith("* ---- "):
            on = ln.strip() == "* ---- %s ----" % name
            continue
        if ln.strip().upper() == ".END":
            on = False
        if on:
            out.append(ln)
    return out


def _spec_check(t):
    t = (t or "").strip()
    if not t:
        return None
    try:
        parse_eng(t)
        return None
    except ValueError:
        return "%r is not a number such as 1.5, 60, 2n, 3meg" % t


class OutputsTab(QtWidgets.QWidget):
    P_ON, P_KW, P_EXPR = 0, 1, 2
    M_ON, M_NAME, M_KW, M_BODY, M_MIN, M_MAX, M_UNIT = range(7)

    def __init__(self, win, parent=None):
        super(OutputsTab, self).__init__(parent)
        self.win = win
        self._busy = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)

        lay.addWidget(QtWidgets.QLabel("Signals to save"))
        self.save_all = QtWidgets.QRadioButton("All node voltages and source currents (HSPICE default)")
        self.save_probes = QtWidgets.QRadioButton("Only the probes below (.OPTION PROBE)")
        grp = QtWidgets.QButtonGroup(self)
        grp.addButton(self.save_all)
        grp.addButton(self.save_probes)
        self.save_all.toggled.connect(self._probe_option)
        lay.addWidget(self.save_all)
        lay.addWidget(self.save_probes)
        self.probes = make_table(["On", "Analysis", "Expression"], stretch=2, min_rows=3)
        self.probes.setColumnWidth(0, 36)
        self.probes.setColumnWidth(1, 120)
        self.probes.itemChanged.connect(self._probe_item)
        self.probes.itemSelectionChanged.connect(self.update_preview)
        lay.addWidget(self.probes)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("New rows use"))
        self.new_kw = combo([])
        self.new_kw.setToolTip("Analysis keyword of probes and measures added with the buttons and templates")
        self.new_kw.setMinimumWidth(110)
        row.addWidget(self.new_kw)
        row.addWidget(button("Add", self.add_probe))
        row.addWidget(button("Add from netlist…", self.add_from_netlist,
                             tip="Choose nodes and elements: v(node), v(a,b) for two nodes, i(element)"))
        self.p_tpl = QtWidgets.QPushButton("Template ▾")
        self.p_tpl.setProperty("secondary", True)
        self.p_menu = QtWidgets.QMenu(self.p_tpl)
        self.p_menu.setToolTipsVisible(True)
        self.p_menu.aboutToShow.connect(lambda: self._fill_menu(self.p_menu, an.PROBE_TEMPLATES, self.add_probe))
        self.p_tpl.setMenu(self.p_menu)
        row.addWidget(self.p_tpl)
        row.addWidget(button("Delete", self.delete_probes))
        row.addStretch(1)
        lay.addLayout(row)
        self.p_preview = QtWidgets.QPlainTextEdit()
        self.p_preview.setReadOnly(True)
        self.p_preview.setToolTip(".PROBE lines of the deck of the first run")
        lay.addWidget(self.p_preview)

        lay.addSpacing(6)
        lay.addWidget(QtWidgets.QLabel("Measurements"))
        self.meas = make_table(["On", "Name", "Analysis", "Body", "Spec min", "Spec max", "Unit"], stretch=3,
                               min_rows=3)
        for c, w in ((0, 36), (1, 100), (2, 90), (4, 70), (5, 70), (6, 50)):
            self.meas.setColumnWidth(c, w)
        self.meas.itemChanged.connect(self._meas_item)
        self.meas.itemSelectionChanged.connect(self.update_preview)
        lay.addWidget(self.meas)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(button("Add", self.add_measure))
        self.m_tpl = QtWidgets.QPushButton("Template ▾")
        self.m_tpl.setProperty("secondary", True)
        self.m_menu = QtWidgets.QMenu(self.m_tpl)
        self.m_menu.setToolTipsVisible(True)
        self.m_menu.aboutToShow.connect(lambda: self._fill_menu(self.m_menu, an.MEASURE_TEMPLATES,
                                                                self.add_measure_template))
        self.m_tpl.setMenu(self.m_menu)
        row.addWidget(self.m_tpl)
        row.addWidget(button("Delete", self.delete_measures))
        row.addStretch(1)
        lay.addLayout(row)
        self.m_preview = QtWidgets.QPlainTextEdit()
        self.m_preview.setReadOnly(True)
        self.m_preview.setToolTip("The .MEASURE line of the selected row as written into the deck of the first run")
        lay.addWidget(self.m_preview)
        lay.addWidget(hint("Specs (engineering notation, e.g. 60, 1.2meg, 2n) are passed to the waveform viewer, "
                           "which marks each run pass or fail. Measure names: letters, digits and _, at most 16 "
                           "characters."))
        lay.addStretch(1)
        self.load()

    # ---- keywords
    def probe_keywords(self):
        types = self.win.enabled_types()
        return sorted(k for k, prov in an.PROBE_KEYWORDS.items() if prov & types)

    def measure_keywords(self):
        types = self.win.enabled_types()
        return sorted(k for k, prov in an.MEASURE_KEYWORDS.items() if prov & types)

    def _kw_combo(self, kws, value, slot):
        items = list(kws)
        if value and value not in items:
            items.append(value)
        cb = combo([k if k in kws else "%s (no analysis)" % k for k in items], data=items)
        set_combo_text(cb, None, value)
        if not value and items:
            cb.setCurrentIndex(0)
        cb.currentIndexChanged.connect(lambda _i, c=cb: slot(c))
        return cb

    # ---- rendering
    def load(self):
        self._busy = True
        s = self.win.setup
        (self.save_probes if s.options.probe else self.save_all).setChecked(True)
        pk, mk = self.probe_keywords(), self.measure_keywords()
        cur_new = self.new_kw.currentData()
        self.new_kw.clear()
        for k in sorted(set(pk) | set(mk)):
            self.new_kw.addItem(k, k)
        if cur_new:
            set_combo_text(self.new_kw, None, cur_new)
        t = self.probes
        t.setRowCount(0)
        for r, p in enumerate(s.probes):
            t.insertRow(r)
            t.setItem(r, self.P_ON, check_item(p.enabled))
            t.setCellWidget(r, self.P_KW, self._kw_combo(pk, p.analysis_keyword,
                                                         lambda c, row=r: self._probe_kw(row, c)))
            t.setItem(r, self.P_EXPR, text_item(p.expr))
        t = self.meas
        t.setRowCount(0)
        for r, m in enumerate(s.measures):
            t.insertRow(r)
            t.setItem(r, self.M_ON, check_item(m.enabled))
            t.setItem(r, self.M_NAME, text_item(m.name))
            t.setCellWidget(r, self.M_KW, self._kw_combo(mk, m.analysis_keyword,
                                                         lambda c, row=r: self._meas_kw(row, c)))
            t.setItem(r, self.M_BODY, text_item(m.body_text))
            t.setItem(r, self.M_MIN, text_item(m.spec_min))
            t.setItem(r, self.M_MAX, text_item(m.spec_max))
            t.setItem(r, self.M_UNIT, text_item(m.unit))
            self._mark_meas(r)
        self._busy = False
        self.update_preview()

    def _mark_meas(self, r):
        err = QtGui.QBrush(QtGui.QColor(self.win.color("error")))
        for c in (self.M_MIN, self.M_MAX):
            it = self.meas.item(r, c)
            msg = _spec_check(it.text())
            it.setData(Qt.ItemDataRole.ForegroundRole, err if msg else None)
            it.setToolTip(("Problem: " + msg) if msg else "")
        it = self.meas.item(r, self.M_NAME)
        name = it.text().strip()
        msg = None if re.match(r"^[A-Za-z_]\w*$", name) else "%r is not a valid measure name" % name
        it.setData(Qt.ItemDataRole.ForegroundRole, err if msg else None)
        it.setToolTip(("Problem: " + msg) if msg else "")

    def update_preview(self):
        text = self.win.first_deck_text()
        probes = deck_block(text, "probes")
        self.p_preview.setPlainText("\n".join(probes) if probes else
                                    ("(no probe)" if text else "(the deck preview is computed in the background)"))
        rows = sorted({i.row() for i in self.meas.selectedIndexes()})
        s = self.win.setup
        lines = []
        for r in (rows or range(len(s.measures)))[:6]:
            if 0 <= r < len(s.measures):
                m = s.measures[r]
                found = deck_lines(text, ".MEASURE %s %s " % (m.analysis_keyword.strip().upper(), m.name.strip()))
                if found:
                    lines += found
                elif not m.enabled:
                    lines.append("* %s: disabled (not written)" % m.name)
        self.m_preview.setPlainText("\n".join(lines) if lines else
                                    ("(no measurement)" if not s.measures else "(updating…)"))
        fit_text(self.p_preview, 1, 5)
        fit_text(self.m_preview, 1, 4)

    def on_setup_changed(self, what):
        if what == "all":
            self.load()
        elif what == "analyses":
            types = frozenset(self.win.enabled_types())
            if types != getattr(self, "_types", None):        # keyword lists change only with the types
                self._types = types
                self.load()
        elif what == "deck":
            self.update_preview()

    # ---- probe edits
    def _probe_option(self, _on=None):
        if self._busy:
            return
        self.win.setup.options.probe = self.save_probes.isChecked()
        self.win.changed("outputs")

    def _probe_item(self, it):
        if self._busy:
            return
        r = it.row()
        s = self.win.setup
        if not 0 <= r < len(s.probes):
            return
        if it.column() == self.P_ON:
            s.probes[r].enabled = is_checked(it)
        elif it.column() == self.P_EXPR:
            s.probes[r].expr = it.text().strip()
        self.win.changed("outputs")

    def _probe_kw(self, r, cb):
        if self._busy or not 0 <= r < len(self.win.setup.probes):
            return
        self.win.setup.probes[r].analysis_keyword = cb.currentData() or ""
        self.win.changed("outputs")

    def new_keyword(self, kws):
        k = self.new_kw.currentData()
        if k in kws:
            return k
        return kws[0] if kws else (k or "TRAN")

    def add_probe(self, expr="", keyword=None):
        kw = keyword or self.new_keyword(self.probe_keywords())
        self.win.setup.probes.append(Probe(kw, expr or "v()", True))
        self.load()
        self.probes.selectRow(len(self.win.setup.probes) - 1)
        self.win.changed("outputs")

    def add_probes(self, exprs, keyword=None):
        kw = keyword or self.new_keyword(self.probe_keywords())
        for e in exprs:
            self.win.setup.probes.append(Probe(kw, e, True))
        self.load()
        self.win.changed("outputs")

    def add_from_netlist(self):
        if self.win.netlist is None:
            self.win.status("The netlist has not been read yet.")
            return
        dlg = NetlistBrowser(self.win.netlist, "probe", self)
        if exec_(dlg) == QtWidgets.QDialog.DialogCode.Accepted and dlg.expressions():
            self.add_probes(dlg.expressions())

    def delete_probes(self):
        rows = sorted({i.row() for i in self.probes.selectedIndexes()}, reverse=True)
        if not rows:
            self.win.status("Select the probes to delete first.")
            return
        for r in rows:
            del self.win.setup.probes[r]
        self.load()
        self.win.changed("outputs")

    def _fill_menu(self, menu, table, slot):
        menu.clear()
        kws = self.probe_keywords() if table is an.PROBE_TEMPLATES else self.measure_keywords()
        kw = self.new_keyword(kws)
        others = [k for k in kws if k != kw and table.get(k)]

        def add_items(m, k):
            items = table.get(k) or []
            if not items:
                a = m.addAction("(no templates for %s)" % k)
                a.setEnabled(False)
            for label, tpl, hlp in items:
                a = m.addAction("%s:  %s" % (label, tpl))
                a.setToolTip(hlp or tpl)
                a.triggered.connect(lambda _c=False, k_=k, t=tpl, lab=label: slot(t, k_, lab)
                                    if slot is self.add_measure_template else slot(t, k_))
        sec = menu.addSection("%s templates" % kw)
        sec.setEnabled(False)
        add_items(menu, kw)
        if others:
            menu.addSeparator()
            for k in others:
                add_items(menu.addMenu(k), k)

    # ---- measure edits
    def _meas_item(self, it):
        if self._busy:
            return
        r, c = it.row(), it.column()
        s = self.win.setup
        if not 0 <= r < len(s.measures):
            return
        m = s.measures[r]
        t = it.text().strip()
        if c == self.M_ON:
            m.enabled = is_checked(it)
        elif c == self.M_NAME:
            m.name = t
        elif c == self.M_BODY:
            m.body_text = t
        elif c == self.M_MIN:
            if _spec_check(t) is None:
                m.spec_min = t
        elif c == self.M_MAX:
            if _spec_check(t) is None:
                m.spec_max = t
        elif c == self.M_UNIT:
            m.unit = t
        self._busy = True
        self._mark_meas(r)
        self._busy = False
        self.win.changed("outputs")

    def _meas_kw(self, r, cb):
        if self._busy or not 0 <= r < len(self.win.setup.measures):
            return
        self.win.setup.measures[r].analysis_keyword = cb.currentData() or ""
        self.win.changed("outputs")

    def add_measure(self, body="", keyword=None, name=None):
        kw = keyword or self.new_keyword(self.measure_keywords())
        s = self.win.setup
        nm = name or measure_name("meas", [m.name for m in s.measures])
        s.measures.append(Measure(nm, kw, body, True))
        self.load()
        self.meas.selectRow(len(s.measures) - 1)
        self.win.changed("outputs")

    def add_measure_template(self, body, keyword, label):
        self.add_measure(body, keyword, measure_name(label, [m.name for m in self.win.setup.measures]))

    def delete_measures(self):
        rows = sorted({i.row() for i in self.meas.selectedIndexes()}, reverse=True)
        if not rows:
            self.win.status("Select the measurements to delete first.")
            return
        for r in rows:
            del self.win.setup.measures[r]
        self.load()
        self.win.changed("outputs")

    def specs(self):
        """{name: (lo, hi, unit)} of the enabled measures with a spec (None = no limit)."""
        out = {}
        for m in self.win.setup.measures:
            if not m.enabled or not (m.spec_min.strip() or m.spec_max.strip()):
                continue

            def num(t):
                try:
                    return parse_eng(t) if t.strip() else None
                except ValueError:
                    return None
            out[m.name] = (num(m.spec_min), num(m.spec_max), m.unit)
        return out
