"""
pickers.py -- netlist browser dialog: nodes, instances, sources, ports and parameters.

The hierarchy is loaded lazily, one level per expansion, through Netlist.children(path), so a
deep or recursive hierarchy costs nothing until it is opened. Paths are HSPICE hierarchical
names ('x1.x2.n1'). The filter matches the loaded items (case-insensitive substring); a parent
stays visible while one of its children matches.

Modes (what can be selected, what value() returns):
  node / nodes         node paths ('nodes': several, space-separated)
  outvar / outvars     nodes and instances -> v(n), v(a,b) for two nodes, i(element)
  probe                like outvars, the result is a list of expressions (expressions())
  element              instance paths
  source / vsource / isource   independent sources of the top level
  port                 P elements; value() is the port number
  param                top-level .PARAM names
  sweepvar             sources, parameters and TEMP
"""
from pyqtgraph.Qt import QtCore, QtWidgets

from .widgets import exec_, hint, ROLE

Qt = QtCore.Qt

__all__ = ["NetlistBrowser", "expressions_for", "MODES"]

MODES = ("node", "nodes", "outvar", "outvars", "probe", "element", "source", "vsource", "isource", "port",
         "param", "sweepvar")
_MULTI = ("nodes", "outvars", "probe", "outvar")
_TITLES = {
    "node": "Choose a node", "nodes": "Choose nodes", "outvar": "Choose a node pair or an element",
    "outvars": "Choose output signals", "probe": "Add signals from the netlist", "element": "Choose an element",
    "source": "Choose an independent source", "vsource": "Choose a voltage source",
    "isource": "Choose a current source", "port": "Choose a port (P element)", "param": "Choose a parameter",
    "sweepvar": "Choose a source, parameter or TEMP",
}
_HELP = {
    "outvar": "One node gives v(node), two nodes v(a,b) in the order they were selected, an element i(element).",
    "outvars": "Each node gives v(node), two nodes v(a,b), each element i(element).",
    "probe": "Each node gives v(node); exactly two nodes give v(a,b) in the order selected; each element "
             "gives i(element). Expand subcircuit instances to reach hierarchical names such as x1.x2.n1.",
}


def expressions_for(selection, pair_two_nodes=True):
    """Output expressions of [(kind, path)] in selection order: v(n), v(a,b), i(e)."""
    nodes = [p for k, p in selection if k == "node"]
    insts = [p for k, p in selection if k == "instance"]
    out = []
    if pair_two_nodes and len(nodes) == 2:
        out.append("v(%s,%s)" % (nodes[0], nodes[1]))
    else:
        out += ["v(%s)" % n for n in nodes]
    out += ["i(%s)" % e for e in insts]
    return out


class NetlistBrowser(QtWidgets.QDialog):
    def __init__(self, netlist, mode="node", parent=None, multi=None):
        super(NetlistBrowser, self).__init__(parent)
        if mode not in MODES:
            raise ValueError("unknown picker mode %r" % mode)
        self.netlist = netlist
        self.mode = mode
        self.multi = (mode in _MULTI) if multi is None else bool(multi)
        self._order = []                     # selection order of (kind, path)
        self.setWindowTitle(_TITLES.get(mode, "Netlist browser"))
        self.resize(520, 480)
        lay = QtWidgets.QVBoxLayout(self)
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("Filter (substring of the name)")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.apply_filter)
        lay.addWidget(self.filter)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Name", "Kind", "Details"])
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection if self.multi
                                   else QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(0, 200)
        self.tree.setColumnWidth(1, 80)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.itemSelectionChanged.connect(self._sel_changed)
        self.tree.itemDoubleClicked.connect(self._double)
        lay.addWidget(self.tree, 1)
        self.info = hint(_HELP.get(mode, ""))
        lay.addWidget(self.info)
        self.preview = hint("")
        lay.addWidget(self.preview)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                        | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.ok_button = bb.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self._populate()
        self._sel_changed()

    # ---- population
    def _selectable_kinds(self):
        m = self.mode
        if m in ("node", "nodes"):
            return {"node"}
        if m in ("outvar", "outvars", "probe"):
            return {"node", "instance"}
        if m in ("element",):
            return {"instance"}
        if m in ("source", "vsource", "isource"):
            return {"source"}
        if m == "port":
            return {"port"}
        if m == "param":
            return {"param"}
        return {"source", "param", "temp"}

    def _item(self, parent, name, kind, detail, path, selectable, expandable=False):
        it = QtWidgets.QTreeWidgetItem([name, kind, detail])
        it.setData(0, ROLE, (self._kind_key(kind), path))
        it.setToolTip(0, path)
        it.setToolTip(2, detail)
        flags = Qt.ItemFlag.ItemIsEnabled
        if selectable:
            flags |= Qt.ItemFlag.ItemIsSelectable
        it.setFlags(flags)
        if expandable:
            it.setChildIndicatorPolicy(QtWidgets.QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            it.setData(1, ROLE, "unloaded")
        if parent is None:
            self.tree.addTopLevelItem(it)
        else:
            parent.addChild(it)
        return it

    @staticmethod
    def _kind_key(kind):
        k = kind.lower()
        if k == "node":
            return "node"
        if k in ("parameter",):
            return "param"
        if k == "temp":
            return "temp"
        if k.startswith("port"):
            return "port"
        if k.startswith("source"):
            return "source"
        return "instance"

    def _populate(self):
        nl = self.netlist
        self.tree.clear()
        if nl is None:
            self.info.setText("The netlist has not been read (see the log).")
            return
        m = self.mode
        if m in ("node", "nodes", "outvar", "outvars", "probe", "element"):
            self._add_children(None, "")
        elif m in ("source", "vsource", "isource", "sweepvar"):
            letters = {"vsource": "v", "isource": "i"}.get(m, "vi")
            for i in nl.instances:
                if i.letter in letters:
                    self._item(None, i.name, "source %s" % i.letter.upper(), " ".join(i.nodes) + "  " + i.value,
                               i.name, True)
        if m == "port":
            for p in nl.ports():
                self._item(None, p.name, "port", "port=%s  %s" % (p.port if p.port is not None else "?",
                                                                  " ".join(p.nodes)), p.name, True)
        if m in ("param", "sweepvar"):
            for prm in nl.params.values():
                self._item(None, prm.name, "parameter", "= " + prm.value, prm.name, True)
        if m == "sweepvar":
            self._item(None, "TEMP", "temp", "circuit temperature", "TEMP", True)

    def _add_children(self, parent_item, path):
        kinds = self._selectable_kinds()
        show_insts = "instance" in kinds
        show_nodes = "node" in kinds
        for ch in self.netlist.children(path):
            if ch.kind == "node":
                if show_nodes:
                    self._item(parent_item, ch.name, "node", "", ch.path, True)
                continue
            inst = ch.instance
            detail = ("%s %s" % (inst.model, " ".join(inst.nodes))).strip() if inst is not None else ""
            if ch.expandable or show_insts:
                self._item(parent_item, ch.name, "%s instance" % (inst.letter.upper() if inst else "?"),
                           detail, ch.path, show_insts, ch.expandable)

    def _expand(self, item):
        if item.data(1, ROLE) != "unloaded":
            return
        item.setData(1, ROLE, "loaded")
        _, path = item.data(0, ROLE)
        self._add_children(item, path)
        if not item.childCount():
            item.setChildIndicatorPolicy(QtWidgets.QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicator)
        self.apply_filter(self.filter.text())

    # ---- filter
    def apply_filter(self, text=""):
        t = (text or "").strip().lower()

        def walk(it):
            visible_child = False
            for i in range(it.childCount()):
                if walk(it.child(i)):
                    visible_child = True
            match = not t or t in it.text(0).lower() or t in it.toolTip(0).lower()
            it.setHidden(not (match or visible_child))
            return match or visible_child
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

    # ---- selection
    def _sel_changed(self):
        cur = []
        for it in self.tree.selectedItems():
            d = it.data(0, ROLE)
            if d is not None:
                cur.append(tuple(d))
        self._order = [x for x in self._order if x in cur] + [x for x in cur if x not in self._order]
        self.ok_button.setEnabled(bool(self._order))
        v = self.value()
        self.preview.setText(("Result: " + v) if v else "")

    def _double(self, item, col):
        if not self.multi and item.flags() & Qt.ItemFlag.ItemIsSelectable:
            self.accept()

    def selection(self):
        return list(self._order)

    def expressions(self):
        return expressions_for(self._order)

    def value(self):
        """Text for the field that opened the browser ('' = nothing chosen)."""
        sel = self._order
        if not sel:
            return ""
        m = self.mode
        if m in ("outvar",):
            ex = self.expressions()
            return ex[0] if ex else ""
        if m in ("outvars", "probe"):
            return " ".join(self.expressions())
        if m == "nodes":
            return " ".join(p for _, p in sel)
        if m == "port":
            inst = self.netlist.instance(sel[0][1]) if self.netlist is not None else None
            return str(inst.port) if inst is not None and inst.port is not None else sel[0][1]
        return sel[0][1]

    # ---- programmatic use (tests, preselection)
    def find(self, path):
        """Tree item of a hierarchical path, expanding its parents; None when not found."""
        parts = path.split(".")
        items = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        found = None
        for n in range(1, len(parts) + 1):
            want = ".".join(parts[:n]).lower()
            found = next((it for it in items if it.data(0, ROLE) and it.data(0, ROLE)[1].lower() == want), None)
            if found is None:
                return None
            if n < len(parts):
                found.setExpanded(True)
                self._expand(found)
                items = [found.child(i) for i in range(found.childCount())]
        return found

    def select_paths(self, paths):
        self.tree.clearSelection()
        self._order = []
        for p in paths:
            it = self.find(p)
            if it is not None:
                it.setSelected(True)
                self._sel_changed()
        return self.selection()

    def all_paths(self):
        out = []

        def walk(it):
            d = it.data(0, ROLE)
            if d:
                out.append(tuple(d))
            for i in range(it.childCount()):
                walk(it.child(i))
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
        return out

    @classmethod
    def pick(cls, parent, netlist, mode):
        """Modal pick; returns the value text or None when cancelled."""
        dlg = cls(netlist, mode, parent)
        if exec_(dlg) == QtWidgets.QDialog.DialogCode.Accepted:
            return dlg.value()
        return None
