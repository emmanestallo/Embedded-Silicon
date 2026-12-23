"""
mainwindow.py -- the window: header, design block, the tabs Preprocessing, Run, Waves, Results and
Files, run panel, status bar.

The window holds one Setup object (self.setup), the single source of truth: forms.Binder and the tabs edit it and call
changed(), which saves it (debounced 500 ms, atomic) and refreshes the window (debounced 150 ms, because validation and
previews look at files). Badge, red fields and Run button follow the problems of the current tab only.
The tab Files edits files, not the setup. It follows the work area and the cell only while it is on screen, so that no
other tab waits for its folders or shows its questions.
The lists of Library and Cell are read (libscan.py) when their folder changes and when they are opened, in the GUI
thread: one list of 5000 folders takes about 10 ms on a local disk.
Nothing here composes a command, a file text or a verdict: they come from prep.py and xarun.py. The jobs run in
runner.JobRunner, one chain at a time, whose event queue a QTimer polls; the tab Results reads and draws in threads of
background.py, the tab Waves reads in one; every other action is short and runs in the GUI thread.

ask, ask_text, choose_file, show_text and pick_scope are plain attributes, so that tests and scripts can replace the
dialogs.
"""
import os
import queue
import traceback
import weakref

from .. import blockfiles as F
from .. import core
from .. import deck as D
from .. import extract as E
from .. import libscan as S
from .. import prep as P
from .. import runner as runner_mod
from .. import xa as XA
from .. import xarun
from .. import xcalibre as X
from ..setup import SetupError
from . import qtenv, theme
from .editor_tab import EditorTab
from .forms import Binder, texts
from .prep_tab import PrepTab
from .qt import QtCore, QtGui, QtWidgets
from .results_tab import ResultsTab
from .run_tab import RunTab
from .runpanel import STATUS_COLOR, STATUS_TEXT, ProblemsDialog, RunPanel, tail_text
from .waves_tab import WavesTab
from .widgets import ElidedLabel, NameDialog, TextDialog, exec_, flag, shortcut, tool_button

Qt = QtCore.Qt

__all__ = ["MainWindow"]

AUTOSAVE_MS = 500
REFRESH_MS = 150
POLL_MS = 100
TITLES = {"prep": "Preprocessing", "run": "Run", "waves": "Waves", "results": "Results",
          "files": "Files"}               # in the order of the tabs
NO_RUN = ("waves", "results", "files")             # tabs that run nothing: no problems, no run panel
# design fields in the order of the Tab key -> (row, column of the label, columns of the field)
DESIGN = {"workdir": (0, 0, 3), "lib_dir": (0, 4, 3), "verif_dir": (2, 0, 1), "run.rundir": (2, 2, 1), "lib": (2, 4, 1),
          "cell": (2, 6, 1)}
EVENTS_PER_POLL = 5000                    # a chatty command must not freeze the window


def _count(n, word):
    return "%d %s" % (n, word if n == 1 else word[:-1] + "ies" if word.endswith("y") else word + "s")


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, setup, parent=None):
        super(MainWindow, self).__init__(parent)
        self.setup = setup
        self.problems, self.warnings = [], []
        self.runner = None                # the JobRunner of the active or last run
        self.jobs = []                    # its jobs in order
        self.running = ""                 # tab whose chain is active: 'prep', 'run' or ''
        self.entries = {"prep": {}, "run": {}}    # tab -> {row key: [title, job, JobResult or None]}
        self._keys = {}                   # job id -> row key, of the active or last chain
        self._run_folders = []            # folders of the active or last run, as they were at its start
        self.last_output = ""             # output directory of the last XA run
        self._dirty = False
        self._stopping = False            # stop_and_wait is running (a second close is ignored)
        self._closing = False             # closeEvent is asking its questions
        self._files_at = None             # (folder, cell) the tab Files shows
        self._problems_dialog = None
        self.dialogs = []                 # open text dialogs
        self.ask = self._ask_dialog       # ask(title, text, [(key, button text), ...]) -> key; the last one = Escape
        self.ask_text = self._name_dialog         # ask_text(title, text, value, error, ok) -> text, None = cancelled
        self.choose_file = self._file_dialog      # choose_file(title, start, directory=False) -> path or ''
        self.show_text = self._text_dialog        # show_text(title, text, note='')
        self.pick_scope = lambda scopes: self.prep.scope_dialog(scopes)      # -> path or ''
        self.setWindowTitle("EMIRTool — %s" % os.path.basename(setup.path))
        self.resize(1200, 820)
        self.setMinimumSize(760, 480)
        self._save_timer = QtCore.QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(AUTOSAVE_MS)
        self._save_timer.timeout.connect(self.save)
        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(REFRESH_MS)
        self._refresh_timer.timeout.connect(self.refresh)
        self._poll = QtCore.QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._poll_runner)
        self._build()
        ref = weakref.ref(self)

        def on_theme(name, ref=ref):
            w = ref()
            if w is not None:
                w._theme_changed()
        self._theme_cb = theme.on_change(on_theme)
        self.refresh()
        self.log(*("note: " + line for line in setup.notes))
        self.message("Setup: %s" % setup.path if os.path.exists(setup.path) else
                     "New setup: %s is written with the first edit" % setup.path)

    # ================================================================ construction
    def _build(self):
        central = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(8, 4, 8, 4)
        head.setSpacing(8)
        name = QtWidgets.QLabel("EMIRTool")
        name.setObjectName("title")
        head.addWidget(name)
        self.path_label = ElidedLabel(self.setup.path)
        head.addWidget(self.path_label, 1)
        self.theme_btn = tool_button("", self.toggle_theme, "Switch between the dark and the light theme")
        head.addWidget(self.theme_btn)
        self.badge = tool_button("", self.show_problems, "Show the problems and warnings")
        self.badge.setObjectName("badge")
        self.badge.setProperty("problems", False)
        head.addWidget(self.badge)
        lay.addLayout(head)
        self.binder = Binder(self.setup, self.changed, self)
        lay.addLayout(self._design_block())
        self.split = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        self.tabs = QtWidgets.QTabWidget()
        self.prep = PrepTab(self.setup, self.binder, self)
        self.run_tab = RunTab(self.setup, self.binder, self)
        self.waves = WavesTab(self.setup, self)
        self.results = ResultsTab(self.setup, self)
        self.files = EditorTab(self)
        self.files.saved.connect(lambda path, size: self.log("saved %s, %d bytes" % (F.printable(path), size)))
        self.files.created.connect(lambda path: self.log("created %s" % F.printable(path)))
        self.files.renamed.connect(lambda old, new: self.log("renamed %s to %s" % (F.printable(old), F.printable(new))))
        self.files.settled.connect(lambda: self._refresh_timer.start())       # the tab follows the work area now
        pages = (self.prep, self.run_tab, self.waves, self.results, self.files)
        for k, (page, title) in enumerate(zip(pages, TITLES.values())):
            self.tabs.addTab(page, title)
            self.tabs.setTabToolTip(k, "Ctrl+%d" % (k + 1))
            shortcut("Ctrl+%d" % (k + 1), self, lambda k=k: self.tabs.setCurrentIndex(k))
        self.split.addWidget(self.tabs)
        self.panel = RunPanel(lambda token: theme.colors()[token])
        self.split.addWidget(self.panel)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setChildrenCollapsible(False)
        lay.addWidget(self.split, 1)
        self.setCentralWidget(central)
        self.split.setSizes([500, 170])
        self.tabs.currentChanged.connect(self._tab_changed)
        self.panel.run_btn.clicked.connect(lambda _=False: self.run())
        self.panel.stop_btn.clicked.connect(lambda _=False: self.stop())
        self.panel.commands_btn.clicked.connect(lambda _=False: self.show_commands())
        self.panel.folder_btn.clicked.connect(lambda _=False: self.open_run_folder())
        for which, table in self.panel.tables.items():
            table.rowActivated.connect(lambda key, w=which: self.show_entry(w, key))
        for seq, slot in (("Ctrl+R", self.run), ("Ctrl+.", self.stop), ("Ctrl+S", self.save_now),
                          ("Ctrl+Q", self.close)):
            shortcut(seq, self, slot)
        self._theme_text()

    def _design_block(self):
        """Work area and libraries folder on the first row, the other folders and the design on the second; below each
        folder its state, below library and cell the size of their list."""
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(8, 0, 8, 2)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(1)
        self.folder_states, self.list_states = {}, {}
        self._read = {}                   # list -> where it was read: read again when that changes
        readers = {"lib": self.read_libraries, "cell": self.read_cells}
        for key, (row, col, span) in DESIGN.items():
            label, tip, _ = texts(key)
            lab = QtWidgets.QLabel(label)
            lab.setToolTip(tip)
            edit = self.binder.pick(key, readers[key]) if key in readers else self.binder.line(key)
            lab.setBuddy(edit)
            grid.addWidget(lab, row, col)
            if key == "workdir":
                cell = QtWidgets.QHBoxLayout()
                cell.setSpacing(6)
                cell.addWidget(edit, 1)
                self.browse_btn = tool_button(
                    "Browse…", lambda: self.binder.browse("workdir", "Work area", True), "Choose the work area", True)
                cell.addWidget(self.browse_btn)
                grid.addLayout(cell, row, col + 1, 1, span)
            else:
                grid.addWidget(edit, row, col + 1, 1, span)
            state = (self.list_states if key in readers else self.folder_states)[key] = ElidedLabel()
            state.setObjectName("hint")
            grid.addWidget(state, row + 1, col + 1, 1, span)
        for col in (1, 3, 5, 7):
            grid.setColumnStretch(col, 1)
        return grid

    def read_libraries(self):
        """Scan the libraries folder into the list of Library."""
        self._show_list("lib", S.libraries(self.setup.extraction), "library")

    def read_cells(self):
        """Scan the library into the list of Cell."""
        self._show_list("cell", S.cells(self.setup.extraction), "cell")

    def _show_list(self, key, found, word):
        for w in self.binder.widgets[key]:
            w.set_names(found.names)
        text = found.why or _count(len(found.names), word)
        self.list_states[key].set_full_text(text)
        self.list_states[key].setToolTip("\n".join(t for t in (found.path, text) if t))

    def _update_lists(self):
        """Read a list again when its folder is another one, or has appeared or gone; not for any other edit."""
        ex = self.setup.extraction
        top = S.folder(ex)
        for key, where, read in (("lib", (top, os.path.isdir(top)), self.read_libraries),
                                 ("cell", (top, os.path.isdir(top), ex.lib, S.library(ex)), self.read_cells)):
            if self._read.get(key) != where:
                self._read[key] = where
                read()

    def current(self):
        """The tab on screen: a key of TITLES."""
        return list(TITLES)[self.tabs.currentIndex()]

    def _tab_changed(self, _index):
        which = self.current()
        self.panel.setVisible(which not in NO_RUN)    # the room is for the map and the text
        if which in ("waves", "results"):
            (self.waves if which == "waves" else self.results).shown()
        elif which not in NO_RUN:
            self.panel.show_tab(which)
        self.refresh(front=True)

    def _follow(self, front):
        """The tab Files on the block folders of the work area, with the block of the cell. front: the tab has just come
        to the front, so the open file is compared with the disk too, and the status bar shows the state of this tab.
        Only an error takes the place of the message of an active run then."""
        if self._closing:
            return
        ex = self.setup.extraction
        self.files.set_root(F.root_of(ex.workdir))
        at = (self.files.root, ex.cell)
        if front or at != self._files_at:
            self._files_at = at
            self.files.select_block(ex.cell)
        if front:
            self.files.shown()
        news, error = self.files.news(), self.files.last_error
        if front and self.running and not (news and error):
            return
        if front or news:
            self.message(self.files.last_message, error)

    # ================================================================ messages and dialogs
    def message(self, text, error=False):
        bar = self.statusBar()
        flag(bar, "error", error)
        bar.showMessage(text)
        bar.setToolTip(text)

    def log(self, *lines):
        self.panel.log.add([part for line in lines for part in (str(line).splitlines() or [""])])

    def report_error(self, title, exc=None, tb_text=""):
        text = "%s: %s" % (title, exc) if exc is not None else title
        self.message(text, error=True)
        self.log("error: " + text, *([tb_text] if tb_text else []))

    def _ask_dialog(self, title, text, choices):
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(text)
        roles = QtWidgets.QMessageBox.ButtonRole
        made = [(box.addButton(label, roles.RejectRole if k == len(choices) - 1 else roles.AcceptRole), key)
                for k, (key, label) in enumerate(choices)]
        box.setDefaultButton(made[-1][0])
        box.setEscapeButton(made[-1][0])
        exec_(box)
        return next((key for b, key in made if b is box.clickedButton()), choices[-1][0])

    def _name_dialog(self, title, text, value, error, ok):
        dlg = NameDialog(title, text, value, error, ok, self)
        try:
            return dlg.edit.text() if exec_(dlg) else None
        finally:
            dlg.deleteLater()

    def _file_dialog(self, title, start, directory=False):
        if directory:
            return QtWidgets.QFileDialog.getExistingDirectory(self, title, start)
        return QtWidgets.QFileDialog.getOpenFileName(self, title, start, "All files (*)")[0]

    def _text_dialog(self, title, text, note=""):
        self.dialogs = [d for d in self.dialogs if d.isVisible()]
        dlg = TextDialog(title, text, self, note)
        self.dialogs.append(dlg)
        dlg.show()
        return dlg

    def show_problems(self):
        if self._problems_dialog is None:
            self._problems_dialog = ProblemsDialog(self.jump, self)
        self._problems_dialog.show_issues(self.problems, self.warnings, TITLES[self.current()])
        self._problems_dialog.show()
        self._problems_dialog.raise_()

    def jump(self, field):
        """Go to the field of an Issue, on either tab."""
        if not field:
            return
        self.activateWindow()
        if field in DESIGN:
            self.binder.focus(field)
        elif field.startswith("run."):
            self.tabs.setCurrentIndex(1)
            self.run_tab.focus_field(field)
        else:
            self.tabs.setCurrentIndex(0)
            self.prep.focus_field(field)

    def show_commands(self):
        """What the Run button of this tab would start now."""
        self._commit()
        if self.current() == "run":
            p = xarun.plan(self.setup)
            self.show_text("Deck", "\n".join(["# command, started in %s" % p.rundir, core.command_line(p.argv) or
                                              "# no command", ""] + ["# " + n for n in xarun.notes(self.setup, p)]
                                             + ["", "# deck: %s" % p.deck_path, p.deck_text]),
                           "The command, what the run changes, and the text of the deck.")
            return
        lines = []
        for step in P.selected_steps(self.setup):
            try:
                lines += ["# %s, started in %s" % (P.TITLES[step], P.step_dir(self.setup, step)),
                          core.command_line(P.step_command(self.setup, step))]
            except core.FlowError as e:
                lines.append("# %s: no command: %s" % (step, e))
        for f in P.file_texts(self.setup):
            lines += ["", "# %s: %s" % (P.TITLES[f.step], f.path or f.state)] + ([f.text] if f.text else [])
        self.show_text("Commands", "\n".join(lines) or "No step is checked.",
                       "Commands of the checked steps, started one after another, and the files EMIRTool writes for "
                       "them.")

    def show_entry(self, which, key):
        """Checks and end of the console log of a row of a run table."""
        title, job, res = self.entries[which][key]
        lines = ["%s: %s" % (title, self.panel.tables[which].state[key])]
        if res is not None:
            lines += [res.first_error] if res.first_error else []
            lines += [c.line() for c in res.checks]
        path = res.log_path if res is not None else job.log_path
        lines += ["", "Console log: %s" % (path or "none, the command was not started")]
        if path:
            try:
                lines += ["(last 200 lines)", "", tail_text(path)]
            except OSError as e:
                lines.append("not readable: %s" % (e.strerror or e))
        self.show_text(title, "\n".join(lines))

    def open_run_folder(self):
        if self.current() == "run":
            path, none = self.last_output, "No XA run in this session yet"
        else:
            path = E.run_dir(self.setup.extraction) if self.setup.extraction.cell else ""
            none = "No preprocessing run of this cell yet"
        if not path or not os.path.isdir(path):
            self.message(none)
        elif not self._open_folder(path):
            self.message("Folder: %s" % path)

    @staticmethod
    def _open_folder(path):
        """In the file manager; False when none was started. On Linux not by Qt, which passes the window's own
        environment on: the file manager may use another Qt."""
        if not qtenv.on_linux():
            return QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))
        try:
            runner_mod.start_detached(["xdg-open", path])
        except OSError:
            return False
        return True

    # ================================================================ setup
    def changed(self):
        """After every edit: save and refresh soon. Nothing here looks at a file, so typing never waits for one."""
        self._dirty = True
        self._save_timer.start()
        self._refresh_timer.start()

    def refresh(self, front=False):
        """Validation, previews and file states of the current setup; no save. front: the tab has just been selected."""
        self._refresh_timer.stop()
        which = self.current()
        self.problems, self.warnings = ([], []) if which in NO_RUN else (
            P if which == "prep" else xarun).validate(self.setup)
        text = _count(len(self.problems), "problem") if self.problems else "No problems"
        if self.warnings:
            text += ", " + _count(len(self.warnings), "warning")
        self.badge.setText(text)
        flag(self.badge, "problems", bool(self.problems))
        by_field = {}
        for i in self.problems:
            by_field.setdefault(i.field, []).append(i.text)
        by_field = dict((f, "\n".join(t)) for f, t in by_field.items())
        self.binder.mark(by_field)
        self._update_lists()
        for field, path, state in P.folders(self.setup):
            self.folder_states[field].set_full_text(state)
            self.folder_states[field].setToolTip("\n".join(t for t in (path, state) if t))
        if which not in NO_RUN:
            (self.prep if which == "prep" else self.run_tab).refresh(by_field)
        self._update_buttons()
        if self._problems_dialog is not None and self._problems_dialog.isVisible():
            self._problems_dialog.show_issues(self.problems, self.warnings, TITLES[self.current()])
        if which == "files":                          # last: it may ask a question
            self._follow(front)

    def _update_buttons(self):
        self.panel.run_btn.setEnabled(not self.problems and not self.running)
        self.panel.stop_btn.setEnabled(bool(self.running))
        self.files.set_busy(self._run_folders if self.running else ())

    def save(self):
        """Write the setup file when something changed; False when it could not be written."""
        self._save_timer.stop()
        if self._dirty:
            try:
                self.setup.save()
            except SetupError as e:
                self.report_error("setup not saved", e)
                return False
            self._dirty = False
        return True

    def _commit(self):
        """Take over what is still being typed into a table cell."""
        self.binder.commit()

    def save_now(self):
        """Ctrl+S: the setup and, on the tab Files, the open file. With the focus in that tab the key goes to the tab,
        which saves the file only."""
        self._commit()
        done, refused = [], ""
        if self.current() == "files" and self.files.has_unsaved():
            if self.files.save():
                done.append(self.files.short_name())
            else:
                refused = self.files.last_message
        self._dirty = True
        if self.save():
            done.append(self.setup.path)
            self.message("; ".join(t for t in (refused, "Saved: " + " and ".join(done)) if t),
                         bool(refused))

    # ================================================================ run
    def run(self):
        """Run what the current tab describes."""
        if self.running:
            return
        which = self.current()
        if which in NO_RUN:                           # Ctrl+R; the button is on the other tabs
            return
        try:
            self._commit()
            if not self._inputs_saved():
                return
            self.refresh()
            if self.problems:
                self.message("Not started: %s" % self.problems[0], error=True)
                return
            items = (P if which == "prep" else xarun).confirmations(self.setup)
            if items and self.ask("Confirm before the run", "%s\n\nRun anyway?" % "\n\n".join(i.text for i in items),
                                  [("run", "Run anyway"), ("cancel", "Cancel")]) != "run":
                self.message("Cancelled: nothing was started")
                return
            if which == "prep":
                found = P.targets(self.setup)
                if not self._may_overwrite(found):
                    return
                jobs = self._prep_jobs(bool(items), found)
            else:
                jobs = self._xa_job(bool(items))
            if not jobs:
                return
            self.runner = runner_mod.JobRunner()
            self.jobs, self.running = jobs, which
            self._run_folders = self._folders_of(jobs)
            self.message("Running %s in %s" % (("the preprocessing", self.setup.extraction.workdir) if which == "prep"
                                               else ("XA", jobs[0].cwd)))
            self.runner.submit_chain(jobs)
            self._poll.start()
            self.refresh()
        except Exception as e:                        # the status bar and the log name it, the window goes on
            self.report_error("run not started", e, "" if isinstance(e, (core.FlowError, OSError))
                              else traceback.format_exc())
            if not self._poll.isActive():
                self.running = ""
            self._update_buttons()

    def _folders_of(self, jobs):
        """Where a run works: the folders its jobs start in, and the EMIR folder, whose files its steps read."""
        found = [job.cwd for job in jobs]
        try:
            return found + [D.rundir(self.setup)]
        except core.FlowError:                        # a step that does not need the field may run without it
            return found

    def _inputs_saved(self):
        """Ask about the unsaved text of the tab Files; True when the run may start. Before the validation, which reads
        the files on disk too."""
        if not self.files.has_unsaved():
            return True
        key = self.ask("Unsaved changes", "%s is modified in the tab Files and not saved. The run reads the file on "
                       "disk." % self.files.short_name(),
                       [("save", "Save and run"), ("run", "Run without saving"), ("cancel", "Cancel")])
        if key == "save" and not self.files.save():
            self.message("Not started: %s" % self.files.last_message, error=True)
            return False
        if key == "cancel":
            self.message("Cancelled: nothing was started")
        return key != "cancel"

    def _may_overwrite(self, found):
        """Ask about the result files that are in the way of the checked steps; True when the run may start."""
        stuck = [t.refusal() for t in found if t.why]
        if stuck:
            self.message("Not started: %s" % stuck[0], error=True)
            return False
        if not found:
            return True
        base = E.verif_dir(self.setup.extraction)
        files = "\n\n".join("%s: %s\n%s" % (P.TITLES[t.step], core.seen_from(base, t.path), t.detail()) for t in found)
        text = "%s. These files are there already:\n\n%s\n\nOverwrite deletes each file right before its step " \
               "starts. Cancel deletes nothing and starts nothing." % (X.NO_REWRITE, files)
        if self.ask("Files to delete before the run", text, [("overwrite", "Overwrite"), ("cancel", "Cancel")]) \
                == "overwrite":
            return True
        self.message("Cancelled: nothing was deleted or started")
        return False

    def _saved(self):
        self._dirty = True                            # a run always has its setup on disk
        return self.save()

    def _prep_jobs(self, force, overwrite):
        """Setup file, jobs and rows of the checked steps."""
        if not self._saved():
            return []
        jobs = P.build_run(self.setup, setup_path=self.setup.path, force=force, overwrite=overwrite)
        table = self.panel.tables["prep"]
        table.clear_rows()
        self.entries["prep"], self._keys = {}, {}
        for job in jobs:
            table.add(job.label, [P.TITLES[job.label]])
            self.entries["prep"][job.label] = [P.TITLES[job.label], job, None]
            self._keys[job.id] = job.label
            self._step_status(job.label, "queued")
        return jobs

    def _xa_job(self, force):
        """Deck, window line, output directory, job and row of the XA run."""
        if not self._saved():
            return []
        start = xarun.prepare(self.setup, force)
        self.log(*start.notes)
        job = xarun.build_job(self.setup, start, self.setup.path)
        key, mode = str(len(self.entries["run"]) + 1), XA.MODE_TITLES[self.setup.run.mode]
        self.last_output = start.output
        self.panel.tables["run"].add(key, [mode, core.seen_from(job.cwd, start.output)], 0)
        self.entries["run"][key] = ["%s, %s" % (mode, start.output), job, None]
        self._keys = {job.id: key}
        return [job]

    def _step_status(self, step, status):
        self.prep.set_status(step, STATUS_TEXT.get(status, status), theme.colors()[STATUS_COLOR[status]])

    def stop(self):
        if self.running:
            self.message("Stopping…")
            self.runner.cancel_all()

    def _poll_runner(self):
        lines = []
        try:
            for _ in range(EVENTS_PER_POLL):
                self._event(self.runner.events.get_nowait(), lines)
        except queue.Empty:
            pass
        self.log(*lines)
        entries = self.entries.get(self.running, {})
        if self.running and all(entries[self._keys[j.id]][2] is not None for j in self.jobs):
            self._finished()

    def _event(self, ev, lines):
        """One runner event into the run table and `lines` of the log."""
        key, table = self._keys[ev.job_id], self.panel.tables[self.running]
        if ev.kind in ("started", "output"):
            lines.append("[%s] %s" % (ev.label, ev.text))
        if ev.kind == "started":
            status, res = "running", None
        elif ev.kind == "finished":
            res = ev.result
            status = res.status
            self.entries[self.running][key][2] = res
            lines += [c.line() for c in res.checks]
            lines.append("[%s] %s%s" % (ev.label, res.status, ": " + res.first_error if res.first_error else ""))
        else:
            return
        table.set_status(key, status, res)
        if self.running == "prep":
            self._step_status(key, status)

    def _finished(self):
        self._poll.stop()
        which, self.running = self.running, ""
        results = [self.entries[which][self._keys[j.id]][2] for j in self.jobs]
        state, text = P.summary(self.jobs, results) if which == "prep" else xarun.summary(self.jobs[0], results[0])
        self.log(text)
        self.message(text, error=state == "FAIL")
        self.refresh()                                # states of the files the run wrote
        if self.current() == "files" and not self._closing:
            self.files.shown()                        # the XA run writes the time windows into the RA Tcl file
            news = self.files.news()                  # behind the verdict, which must stay
            self.message("; ".join(t for t in (text, news) if t),
                         error=state == "FAIL" or bool(news) and self.files.last_error)

    # ================================================================ theme and window events
    def toggle_theme(self):
        theme.toggle(QtWidgets.QApplication.instance())

    def _theme_text(self):
        self.theme_btn.setText("Light theme" if theme.colors()["dark"] else "Dark theme")

    def _theme_changed(self):
        self._theme_text()
        self.panel.recolor()
        for step in self.entries["prep"]:
            self._step_status(step, self.panel.tables["prep"].state[step])
        self.waves.recolor()
        self.results.recolor()
        self.refresh()

    def changeEvent(self, ev):
        """Files may have changed while another window was in use."""
        super(MainWindow, self).changeEvent(ev)
        if ev.type() == QtCore.QEvent.Type.ActivationChange and self.isActiveWindow() and not self._stopping:
            self.refresh()

    def stop_and_wait(self):
        """Stop the run before the window closes (runner.stop_runners: SIGTERM, a bounded wait, SIGKILL) under a modal
        message, with the window kept painted. Returns the number of processes that had to be killed."""
        grace = self.runner.term_timeout
        dlg = QtWidgets.QProgressDialog("Stopping the run… (at most %g s)" % grace, None, 0, 0, self)
        dlg.setWindowTitle("Stopping the run")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.show()
        app = QtWidgets.QApplication.instance()
        self._stopping = True
        try:
            return runner_mod.stop_runners([self.runner], grace, app.processEvents)
        finally:
            self._stopping = False
            dlg.close()
            dlg.deleteLater()

    def closeEvent(self, ev):
        if self._stopping or self._closing:           # a second close during the first one
            ev.ignore()
            return
        self._closing = True
        try:
            leave = self._may_close()
        finally:
            self._closing = False
        if not leave:
            ev.ignore()
            return
        self.waves.stop()
        self.results.stop()
        self._poll.stop()
        self._save_timer.stop()
        self._refresh_timer.stop()
        theme.remove_callback(self._theme_cb)
        for d in self.dialogs + ([self._problems_dialog] if self._problems_dialog is not None else []):
            d.close()
        super(MainWindow, self).closeEvent(ev)

    def _may_close(self):
        """The questions before the window closes; the run is stopped and the setup saved on the way. The unsaved file
        comes first: Cancel there leaves everything as it is."""
        if not self.files.confirm_close():
            return False
        if self.running:
            if self.ask("A run is active", "%s is still running. Stop it and close the window, or keep it "
                        "running?" % ("The preprocessing" if self.running == "prep" else "The XA run"),
                        [("stop", "Stop and close"), ("wait", "Keep running")]) != "stop":
                return False
            if self.running:                          # it may have ended while the question was open
                self.stop_and_wait()
                self._poll_runner()
        self._commit()
        return self.save() or self.ask(
            "Setup not saved", "%s cannot be written. Close and lose the changes?" % self.setup.path,
            [("close", "Close without saving"), ("keep", "Keep the window open")]) == "close"
