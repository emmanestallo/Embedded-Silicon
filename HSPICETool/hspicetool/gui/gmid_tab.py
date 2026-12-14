"""
gmid_tab.py -- front-end of GMIDTool's gm/Id characterization (gmidlink does the work).

The form is a gmidlink.GmidForm, stored in setup.gmid (to_dict) on every edit; a new setup starts
from gmidlink.suggest(netlist) without writing anything until the engineer changes a field.
Characterize: gmidlink.prepare (testbench copies + configs, in a worker thread), then
gmidlink.commands through a JobRunner (one gmid_char.py at a time: each starts its own n_jobs
simulator processes); output goes to the log, status per corner into the table.
Open LUTs: gmidlink.explorer_command, started detached.
"""
import os
import subprocess
from collections import OrderedDict

from pyqtgraph.Qt import QtCore, QtWidgets

from .. import deck
from .. import gmidlink as gl
from ..runner import Job
from .widgets import (CheckedEdit, PathEdit, button, combo, hint, err_label, make_table, text_item, ROLE)

Qt = QtCore.Qt

__all__ = ["GmidTab", "CONTRACT"]

CONTRACT = ("Testbench contract (GMIDTool README, 'The testbench netlist'): NMOS gate = vgs, drain = vds, "
            "source = bulk = 0; PMOS gate = vdd − vgs, drain = vdd − vds, source = bulk = vdd. Every device "
            "under test has l = L (the length parameter); W and nf are fixed in the schematic. vgs, vds, vdd and "
            "the length parameter(s) must be used by the netlist (source values, l = ...); a .PARAM definition of "
            "them is optional, because gmid_char.py defines them. vdd is held fixed, so for PMOS the swept values "
            "are VSG and VSD: all voltages in the LUTs are magnitudes. For noise runs the device's first node must "
            "be the drain. gmid_char.py removes the netlist's analyses, .temp and output options and adds its own.")


class GmidTab(QtWidgets.QWidget):
    D_COLS = ("name", "type", "instance", "W", "nf")

    def __init__(self, win, parent=None):
        super(GmidTab, self).__init__(parent)
        self.win = win
        self._busy = False
        self.form = gl.GmidForm()
        self.runner = None
        self._jobs = {}                  # job id -> label
        self._open = set()               # job ids whose `finished` event is not handled yet
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)

        loc = QtWidgets.QGroupBox("GMIDTool")
        f = QtWidgets.QFormLayout(loc)
        f.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.tool = PathEdit("", "dir", "Choose the GMIDTool folder (contains gmid_char.py)")
        self.tool.edit.setPlaceholderText("auto: $GMIDTOOL_HOME or ../GMIDTool")
        self.tool.changed.connect(self._tool_changed)
        f.addRow("Location", self.tool)
        self.tool_status = hint("")
        f.addRow(self.tool_status)
        lay.addWidget(loc)

        frm = QtWidgets.QGroupBox("Characterization")
        g = QtWidgets.QFormLayout(frm)
        g.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.p_L = combo([], editable=True)
        self.p_L.setToolTip("Length parameter(s), several separated by blanks (all set to the same L)")
        self.p_vgs = combo([], editable=True)
        self.p_vds = combo([], editable=True)
        self.p_vdd = combo([], editable=True)
        for cb in (self.p_L, self.p_vgs, self.p_vds, self.p_vdd):
            cb.editTextChanged.connect(lambda _t: self._edited())
        row = QtWidgets.QHBoxLayout()
        for lab, cb in (("L", self.p_L), ("vgs", self.p_vgs), ("vds", self.p_vds), ("vdd", self.p_vdd)):
            row.addWidget(QtWidgets.QLabel(lab))
            row.addWidget(cb, 1)
        g.addRow("Parameters", row)
        self.L = CheckedEdit(tip="Lengths in um, e.g. 0.1 0.2 0.5")
        self.vgs = CheckedEdit(tip="start stop step in V")
        self.vds = CheckedEdit(tip="start stop step in V")
        self.vdd = CheckedEdit(tip="Supply in V")
        for w in (self.L, self.vgs, self.vds, self.vdd):
            w.edited.connect(lambda _t: self._edited())
        g.addRow("L list [um]", self.L)
        g.addRow("vgs sweep [V]", self.vgs)
        g.addRow("vds sweep [V]", self.vds)
        g.addRow("vdd [V]", self.vdd)

        self.devices = make_table(["Name", "Type", "Instance", "W [um]", "nf"], stretch=2, min_rows=2)
        self.devices.itemChanged.connect(lambda _it: self._edited())
        g.addRow(QtWidgets.QLabel("Devices"))
        g.addRow(self.devices)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(button("Add", self.add_device))
        row.addWidget(button("Delete", self.delete_devices))
        row.addWidget(button("Suggest from netlist", self.suggest,
                             tip="Fill parameters and devices from the netlist (gmidlink.suggest)"))
        row.addStretch(1)
        g.addRow(row)
        self.probes = CheckedEdit(tip="Probe map NAME=expression (ID, GM and GDS are required)")
        self.probes.edited.connect(lambda _t: self._edited())
        g.addRow("Probes", self.probes)
        self.noise = QtWidgets.QGroupBox("Noise characterization")
        self.noise.setCheckable(True)
        self.noise.toggled.connect(lambda _on: self._edited())
        nf = QtWidgets.QFormLayout(self.noise)
        self.noise_edits = OrderedDict()
        for k, v in gl.DEFAULT_NOISE.items():
            e = CheckedEdit(placeholder=v)
            e.edited.connect(lambda _t: self._edited())
            nf.addRow(k, e)
            self.noise_edits[k] = e
        g.addRow(self.noise)
        self.n_jobs = QtWidgets.QSpinBox()
        self.n_jobs.setRange(1, 64)
        self.n_jobs.setToolTip("Parallel simulator runs of gmid_char.py; each takes a licence")
        self.n_jobs.valueChanged.connect(lambda _v: self._edited())
        g.addRow("Parallel runs (n_jobs)", self.n_jobs)
        self.lut = PathEdit("", "dir", "Choose the LUT directory")
        self.lut.edit.setPlaceholderText("<netlist dir>/luts")
        self.lut.changed.connect(lambda _p: self._edited())
        g.addRow("LUT directory", self.lut)
        g.addRow(QtWidgets.QLabel("Corners × temperatures (none ticked = all runs)"))
        self.sel = QtWidgets.QListWidget()
        self.sel.setMaximumHeight(110)
        self.sel.itemChanged.connect(lambda _it: self._edited())
        g.addRow(self.sel)
        lay.addWidget(frm)

        self.problems = err_label("")
        lay.addWidget(self.problems)
        row = QtWidgets.QHBoxLayout()
        self.char_btn = button("Characterize", self.characterize, secondary=False,
                               tip="Write the testbench copies and configs, then run gmid_char.py per corner")
        self.stop_btn = button("Stop", self.stop)
        self.stop_btn.setEnabled(False)
        self.explore_btn = button("Open LUTs in gm/Id Explorer", self.open_explorer)
        row.addWidget(self.char_btn)
        row.addWidget(self.stop_btn)
        row.addWidget(self.explore_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.status = make_table(["Run", "Status", "Detail"], stretch=2, min_rows=2)
        self.status.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        lay.addWidget(self.status)
        lay.addWidget(hint(CONTRACT))
        lay.addStretch(1)
        self.load()

    # ---- rendering
    def load(self):
        self._busy = True
        s, nl = self.win.setup, self.win.netlist
        if s.gmid:
            self.form = gl.GmidForm.from_dict(s.gmid)
        elif nl is not None:
            self.form = gl.suggest(nl, s)
            self.form.lut_dir = ""
        else:
            self.form = gl.GmidForm()
        f = self.form
        names = gl.param_names(nl, s) if nl is not None else []
        for cb, val in ((self.p_L, " ".join(f.param_L)), (self.p_vgs, f.param_vgs), (self.p_vds, f.param_vds),
                        (self.p_vdd, f.param_vdd)):
            cb.clear()
            cb.addItems(names)
            cb.setEditText(val)
        self.L.setText(f.L)
        self.vgs.setText(f.vgs)
        self.vds.setText(f.vds)
        self.vdd.setText(f.vdd)
        self._load_devices()
        self.probes.setText(" ".join("%s=%s" % kv for kv in f.probes.items()))
        self.noise.setChecked(f.noise is not None)
        for k, e in self.noise_edits.items():
            e.setText((f.noise or {}).get(k, ""))
        self.n_jobs.setValue(max(1, int(f.n_jobs)))
        self.tool.setText(f.gmidtool_path)
        self.lut.setText(f.lut_dir)
        self._load_selection()
        self._busy = False
        self._update_tool()
        self.validate()

    def _load_devices(self):
        t = self.devices
        t.setRowCount(0)
        for r, d in enumerate(self.form.devices):
            t.insertRow(r)
            for c, k in enumerate(self.D_COLS):
                if k == "type":
                    cb = combo(["nmos", "pmos"])
                    cb.setCurrentText(str(d.get("type", "nmos")).lower())
                    cb.currentIndexChanged.connect(lambda _i: self._edited())
                    t.setCellWidget(r, c, cb)
                else:
                    t.setItem(r, c, text_item(str(d.get(k, ""))))

    def _load_selection(self):
        self.sel.clear()
        try:
            runs = deck.expand_runs(self.win.setup, split_monte=False)
        except Exception:
            runs = []
        chosen = {(str(c).lower(), round(float(t), 6)) for c, t in self.form.selection}
        for r in runs:
            it = QtWidgets.QListWidgetItem("%s at %s °C  (%s)" % (r.corner_name, deck.fmt_temp(r.temp), r.label))
            it.setData(ROLE, (r.corner_name, r.temp))
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if (r.corner_name.lower(), round(r.temp, 6)) in chosen
                             else Qt.CheckState.Unchecked)
            self.sel.addItem(it)

    def _update_tool(self):
        p = gl.find_gmidtool(self.form.gmidtool_path or None)
        if p is None:
            self.tool_status.setText("GMIDTool not found: choose the folder that contains gmid_char.py"
                                     + (" (the folder set above has none)" if self.form.gmidtool_path else ""))
        else:
            self.tool_status.setText("Found: %s" % p)
        self.explore_btn.setEnabled(p is not None)
        return p

    def validate(self):
        nl = self.win.netlist
        if nl is None:
            msgs = ["the netlist has not been read"]
        else:
            try:
                msgs = gl.validate(self.win.setup, nl, self.form)
            except Exception as e:
                msgs = ["cannot check the form: %s" % e]
        if self._update_tool() is None:
            msgs.append("GMIDTool not found")
        blocking = [m for m in msgs if not m.startswith("note:")]
        self.problems.setText("\n".join("• " + m for m in msgs))
        self.problems.setVisible(bool(msgs))
        busy = self.runner is not None and self.runner.busy()
        self.char_btn.setEnabled(not blocking and not busy)
        self.char_btn.setToolTip("\n".join(blocking) if blocking else "Run gmid_char.py for the ticked runs")
        return msgs

    def on_setup_changed(self, what):
        if what == "all":
            self.load()
        elif what in ("netlist", "params"):
            nl = self.win.netlist
            names = gl.param_names(nl, self.win.setup) if nl is not None else []
            self._busy = True
            for cb in (self.p_L, self.p_vgs, self.p_vds, self.p_vdd):
                t = cb.currentText()
                cb.clear()
                cb.addItems(names)
                cb.setEditText(t)
            self._busy = False
            if not self.win.setup.gmid and nl is not None:
                self.load()
            else:
                self.validate()
        elif what in ("corners", "models"):
            self._busy = True
            self._load_selection()
            self._busy = False
            self.validate()
        elif what == "simulator":
            self.validate()

    # ---- edits
    def read_form(self):
        f = self.form
        f.param_L = self.p_L.currentText().split()
        f.param_vgs = self.p_vgs.currentText().strip()
        f.param_vds = self.p_vds.currentText().strip()
        f.param_vdd = self.p_vdd.currentText().strip()
        f.L, f.vgs, f.vds, f.vdd = (self.L.text().strip(), self.vgs.text().strip(), self.vds.text().strip(),
                                    self.vdd.text().strip())
        devs = []
        for r in range(self.devices.rowCount()):
            d = OrderedDict()
            for c, k in enumerate(self.D_COLS):
                if k == "type":
                    d[k] = self.devices.cellWidget(r, c).currentText()
                else:
                    it = self.devices.item(r, c)
                    d[k] = it.text().strip() if it is not None else ""
            devs.append(d)
        f.devices = devs
        probes = OrderedDict()
        for tok in self.probes.text().split():
            if "=" in tok:
                k, v = tok.split("=", 1)
                probes[k.strip()] = v.strip()
        self.probes.set_error(None if all("=" in t for t in self.probes.text().split()) else
                              "use NAME=expression pairs")
        f.probes = probes
        if self.noise.isChecked():
            f.noise = OrderedDict((k, e.text().strip() or gl.DEFAULT_NOISE[k]) for k, e in self.noise_edits.items())
        else:
            f.noise = None
        f.n_jobs = self.n_jobs.value()
        f.lut_dir = self.lut.text()
        f.gmidtool_path = self.tool.text()
        sel = []
        for i in range(self.sel.count()):
            it = self.sel.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                c, t = it.data(ROLE)
                sel.append([c, float(t)])
        f.selection = sel
        return f

    def _edited(self):
        if self._busy:
            return
        self.read_form()
        self.win.setup.gmid = self.form.to_dict()
        self.validate()
        self.win.changed("gmid")

    def _tool_changed(self, _p):
        self._edited()

    def add_device(self):
        self.read_form()
        self.form.devices.append(OrderedDict([("name", "dev%d" % (len(self.form.devices) + 1)), ("type", "nmos"),
                                              ("instance", ""), ("W", "1"), ("nf", "1")]))
        self._busy = True
        self._load_devices()
        self._busy = False
        self._edited()

    def delete_devices(self):
        rows = sorted({i.row() for i in self.devices.selectedIndexes()}, reverse=True)
        if not rows:
            self.win.status("Select the devices to delete first.")
            return
        self.read_form()
        for r in rows:
            del self.form.devices[r]
        self._busy = True
        self._load_devices()
        self._busy = False
        self._edited()

    def suggest(self):
        if self.win.netlist is None:
            self.win.status("The netlist has not been read yet.")
            return
        keep = self.read_form()
        f = gl.suggest(self.win.netlist, self.win.setup)
        f.lut_dir, f.gmidtool_path, f.selection, f.n_jobs = keep.lut_dir, keep.gmidtool_path, keep.selection, \
            keep.n_jobs
        self.win.setup.gmid = f.to_dict()
        self.load()
        self.win.changed("gmid")

    # ---- actions
    def characterize(self):
        self.read_form()
        msgs = [m for m in self.validate() if not m.startswith("note:")]
        if msgs:
            self.win.status("gm/Id: %d problem(s); see the gm/Id tab" % len(msgs), error=True)
            return False
        tool = self._update_tool()
        setup, nl, form = self.win.snapshot(), self.win.netlist, gl.GmidForm.from_dict(self.form.to_dict())
        self.char_btn.setEnabled(False)
        self.win.log("gm/Id: writing testbench copies and configs…")
        self.win.tasks.run(lambda: gl.prepare(setup, nl, form),
                           lambda prepared: self._start(prepared, form, tool),
                           lambda e, tb: self._failed("cannot prepare the gm/Id runs", e, tb),
                           title="gm/Id prepare")
        return True

    def _failed(self, what, e, tb):
        self.win.report_error(what, e, tb)
        self.validate()

    def _start(self, prepared, form, tool):
        from ..runner import JobRunner
        bad = [(r.label, p) for r in prepared for p in r.problems if not p.startswith("note:")]
        if bad:
            for lab, p in bad:
                self.win.log("gm/Id %s: %s" % (lab, p))
            self.win.status("gm/Id: not started, %d problem(s) (see the log)" % len(bad), error=True)
            self.validate()
            return
        self.runner = JobRunner(1)
        self._jobs = {}
        self._open = set()
        self.status.setRowCount(0)
        for label, argv, cwd in gl.commands(form, tool, prepared):
            job = Job(argv, cwd, label, "generic")
            r = self.status.rowCount()
            self.status.insertRow(r)
            self.status.setItem(r, 0, text_item(label, False))
            self.status.setItem(r, 1, text_item("queued", False))
            self.status.setItem(r, 2, text_item(" ".join(argv[1:]), False))
            self._jobs[job.id] = r
            self._open.add(job.id)
            self.runner.submit(job)
        self.stop_btn.setEnabled(True)
        self.win.watch_runner(self.runner, self._event)
        self.win.show_log()
        self.win.log("gm/Id: %d run(s) queued, one at a time; LUTs go to %s"
                     % (len(self._jobs), form.resolved_lut_dir(self.win.netlist_path)))

    def _event(self, ev):
        r = self._jobs.get(ev.job_id)
        if ev.kind == "output":
            self.win.log("[%s] %s" % (ev.label, ev.text))
            return
        if r is None:
            return
        if ev.kind == "started":
            self.status.item(r, 1).setText("running")
        elif ev.kind == "finished":
            res = ev.result
            self.status.item(r, 1).setText(res.status)
            if res.first_error:
                self.status.item(r, 2).setText(res.first_error)
            done = ev.job_id in self._open and len(self._open) == 1     # the last `finished` event, handled once
            self._open.discard(ev.job_id)
            if done:
                n_ok = sum(1 for j in self._jobs if self.runner.result(j).status == "ok")
                line = ("PASS: gm/Id %d/%d runs ok" % (n_ok, len(self._jobs)) if n_ok == len(self._jobs)
                        else "FAIL: gm/Id %d of %d runs failed" % (len(self._jobs) - n_ok, len(self._jobs)))
                self.win.log(line)
                self.win.status(line, error=n_ok != len(self._jobs))
                self.stop_btn.setEnabled(False)
                self.validate()

    def busy(self):
        return self.runner is not None and self.runner.busy()

    def stop(self):
        if self.runner is not None:
            self.runner.cancel_all()

    def explorer_argv(self):
        self.read_form()
        tool = self._update_tool()
        if tool is None:
            raise ValueError("GMIDTool not found")
        return gl.explorer_command(self.form, tool, self.win.netlist_path)

    def open_explorer(self):
        try:
            argv, cwd = self.explorer_argv()
            kw = {"start_new_session": True} if os.name == "posix" else {}
            subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, **kw)
            self.win.status("gm/Id Explorer started on %s" % argv[-1])
        except Exception as e:
            self.win.report_error("cannot start the gm/Id Explorer", e)
