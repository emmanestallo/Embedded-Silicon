"""
mainwindow.py -- the window: header, tabs (one per stage), run panel, status bar.

The window holds one Setup object (self.setup), the single source of truth: the tab edits it and calls changed(), which
validates it (problems badge, red fields, Run button), refreshes the previews and saves it (debounced 500 ms, atomic).
Nothing here composes a command, a cfg line or a verdict: they come from extract.py. The steps run in
runner.JobRunner, whose event queue a QTimer polls; every other action is short and runs in the GUI thread.

ask, choose_file and show_text are plain attributes, so that tests and scripts can replace the dialogs.
"""
import os
import queue
import traceback
import weakref

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import extract as E
from .. import runner as runner_mod
from .. import xcalibre as X
from ..setup import SetupError
from . import theme
from .extract_tab import ExtractTab
from .runpanel import ProblemsDialog, RunPanel, tail_text
from .widgets import ElidedLabel, TextDialog, exec_, flag, scroll_page, shortcut, tool_button

Qt = QtCore.Qt

__all__ = ["MainWindow"]

AUTOSAVE_MS = 500
POLL_MS = 100
EVENTS_PER_POLL = 5000                    # a chatty command must not freeze the window


def _count(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, setup, parent=None):
        super(MainWindow, self).__init__(parent)
        self.setup = setup
        self.problems, self.warnings = [], []
        self.runner = None                # the JobRunner of the active or last run
        self.jobs = []                    # its jobs in order
        self.results = {}                 # step -> JobResult
        self.running = False
        self._dirty = False
        self._stopping = False            # stop_and_wait is running (a second close is ignored)
        self._problems_dialog = None
        self.dialogs = []                 # open text dialogs
        self.ask = self._ask_dialog       # ask(title, text, [(key, button text), ...]) -> key; the last one = Escape
        self.choose_file = self._file_dialog      # choose_file(title, start, directory=False) -> path or ''
        self.show_text = self._text_dialog        # show_text(title, text, note='')
        self.setWindowTitle("EMIRTool — %s" % os.path.basename(setup.path))
        self.resize(1200, 820)
        self.setMinimumSize(760, 480)
        self._save_timer = QtCore.QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(AUTOSAVE_MS)
        self._save_timer.timeout.connect(self.save)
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
        self.split = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        self.tabs = QtWidgets.QTabWidget()
        self.tab = ExtractTab(self.setup, self.changed, self)
        self.tabs.addTab(scroll_page(self.tab), "Extraction")
        self.split.addWidget(self.tabs)
        self.panel = RunPanel(lambda token: theme.colors()[token])
        self.split.addWidget(self.panel)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setChildrenCollapsible(False)
        lay.addWidget(self.split, 1)
        self.setCentralWidget(central)
        self.split.setSizes([self.tab.sizeHint().height() + self.tabs.tabBar().sizeHint().height() + 4, 200])
        self.panel.run_btn.clicked.connect(lambda _=False: self.run())
        self.panel.stop_btn.clicked.connect(lambda _=False: self.stop())
        self.panel.commands_btn.clicked.connect(lambda _=False: self.show_commands())
        self.panel.folder_btn.clicked.connect(lambda _=False: self.open_run_folder())
        self.panel.rowActivated.connect(self.show_step)
        for seq, slot in (("Ctrl+R", self.run), ("Ctrl+.", self.stop), ("Ctrl+S", self.save_now),
                          ("Ctrl+Q", self.close)):
            shortcut(seq, self, slot)
        self._theme_text()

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
        self._problems_dialog.show_issues(self.problems, self.warnings)
        self._problems_dialog.show()
        self._problems_dialog.raise_()

    def jump(self, field):
        if field:
            self.tabs.setCurrentIndex(0)
            self.activateWindow()
            self.tab.focus_field(field)

    def show_commands(self):
        ex = self.setup.extraction
        lines = []
        for step in E.selected_steps(ex):
            try:
                lines.append(E.command_line(E.step_command(ex, step)))
            except E.ExtractError as e:
                lines.append("# %s: no command: %s" % (step, e))
        lines += ["", "# %s" % ex.cfg_file, E.cfg_text(ex)]
        self.show_text("Commands", "\n".join(lines), "Commands of the selected steps, started one after another in "
                       "%s, and the text of the config file." % ex.workdir)

    def show_step(self, step):
        """Checks and end of the console log of a row of the run table."""
        job = next((j for j in self.jobs if j.label == step), None)
        if job is None:
            return
        res = self.results.get(step)
        lines = ["%s: %s" % (X.STEP_TITLES[step], self.panel.state[step])]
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
        self.show_text(X.STEP_TITLES[step], "\n".join(lines))

    def open_run_folder(self):
        path = E.run_dir(self.setup.extraction)
        if not (self.setup.extraction.cell and os.path.isdir(path)):
            self.message("No run of this cell yet: %s does not exist" % path)
        elif not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path)):
            self.message("Run folder: %s" % path)

    # ================================================================ setup
    def changed(self):
        """After every edit: check, refresh, save soon."""
        self._dirty = True
        self._save_timer.start()
        self.refresh()

    def refresh(self):
        """Validation, previews and file states of the current setup; no save."""
        self.problems, self.warnings = E.validate(self.setup.extraction)
        text = _count(len(self.problems), "problem") if self.problems else "No problems"
        if self.warnings:
            text += ", " + _count(len(self.warnings), "warning")
        self.badge.setText(text)
        flag(self.badge, "problems", bool(self.problems))
        self.tab.refresh(self.problems)
        self._update_buttons()
        if self._problems_dialog is not None and self._problems_dialog.isVisible():
            self._problems_dialog.show_issues(self.problems, self.warnings)

    def _update_buttons(self):
        self.panel.run_btn.setEnabled(not self.problems and not self.running)
        self.panel.stop_btn.setEnabled(self.running)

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

    def save_now(self):
        self.tab.commit()
        self._dirty = True
        if self.save():
            self.message("Saved: %s" % self.setup.path)

    # ================================================================ run
    def ask_foreign(self):
        """What to do with the config file on disk: False = write it (absent or the tool's own), True = overwrite a
        foreign one, None = do not write (cancelled, or its keys were loaded into the table)."""
        ex = self.setup.extraction
        if E.cfg_state(ex) != "foreign":
            return False
        path = E.cfg_path(ex)
        ans = self.ask("Config file not written by EMIRTool",
                       "%s exists, was not written by EMIRTool and differs from the table.\n\nOverwrite it, or load "
                       "its keys into the table (nothing is started then)?" % path,
                       [("overwrite", "Overwrite"), ("load", "Load the file into the setup"), ("cancel", "Cancel")])
        if ans == "overwrite":
            return True
        if ans == "load":
            self.tab.cfg.load_pairs(path)
        else:
            self.message("Cancelled: %s is unchanged" % path)
        return None

    def run(self):
        """Run the selected steps: config file, setup file, jobs."""
        if self.running:
            return
        try:
            self.tab.commit()
            self.refresh()
            if self.problems:
                self.message("Not started: %s" % self.problems[0], error=True)
                return
            ex = self.setup.extraction
            if "lpe" in E.selected_steps(ex):
                force = self.ask_foreign()
                if force is None:
                    return
                self.log("config file: %s" % E.write_cfg(ex, force))
            self._dirty = True                        # the ownership hash; a run always has its setup on disk
            if not self.save():
                return
            jobs = E.build_run(ex, setup_path=self.setup.path)
            self.runner = runner_mod.JobRunner()
            self.jobs, self.results, self.running = jobs, {}, True
            self.panel.begin([(j.label, X.STEP_TITLES[j.label]) for j in jobs])
            self.message("Running in %s" % ex.workdir)
            self.runner.submit_chain(jobs)
            self._poll.start()
            self.refresh()
        except Exception as e:                        # the status bar and the log name it, the window goes on
            self.report_error("run not started", e, "" if isinstance(e, (E.ExtractError, OSError))
                              else traceback.format_exc())
            if not self._poll.isActive():
                self.running = False
            self._update_buttons()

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
        if self.running and len(self.results) == len(self.jobs):
            self._finished()

    def _event(self, ev, lines):
        """One runner event into the run table and `lines` of the log."""
        if ev.kind in ("started", "output"):
            lines.append("[%s] %s" % (ev.label, ev.text))
        if ev.kind == "started":
            self.panel.set_status(ev.label, "running")
        elif ev.kind == "finished":
            res = ev.result
            self.results[ev.label] = res
            self.panel.set_status(ev.label, res.status, res)
            lines += [c.line() for c in res.checks]
            lines.append("[%s] %s%s" % (ev.label, res.status, ": " + res.first_error if res.first_error else ""))

    def _finished(self):
        self._poll.stop()
        self.running = False
        state, text = E.summary(self.jobs, [self.results[j.label] for j in self.jobs])
        self.log(text)
        self.message(text, error=state == "FAIL")
        self.refresh()                                # states of the files the run wrote

    # ================================================================ theme and window events
    def toggle_theme(self):
        theme.toggle(QtWidgets.QApplication.instance())

    def _theme_text(self):
        self.theme_btn.setText("Light theme" if theme.colors()["dark"] else "Dark theme")

    def _theme_changed(self):
        self._theme_text()
        self.panel.recolor()
        self.tab.refresh(self.problems)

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
        if self._stopping:                            # a second close while the run is being stopped
            ev.ignore()
            return
        if self.running:
            if self.ask("A run is active", "A step is still running. Stop it and close the window, or keep it "
                        "running?", [("stop", "Stop and close"), ("wait", "Keep running")]) != "stop":
                ev.ignore()
                return
            if self.running:                          # it may have ended while the question was open
                self.stop_and_wait()
                self._poll_runner()
        self.tab.commit()
        if not self.save() and self.ask(
                "Setup not saved", "%s cannot be written. Close and lose the changes?" % self.setup.path,
                [("close", "Close without saving"), ("keep", "Keep the window open")]) != "close":
            ev.ignore()
            return
        self._poll.stop()
        self._save_timer.stop()
        theme.remove_callback(self._theme_cb)
        for d in self.dialogs + ([self._problems_dialog] if self._problems_dialog is not None else []):
            d.close()
        super(MainWindow, self).closeEvent(ev)
