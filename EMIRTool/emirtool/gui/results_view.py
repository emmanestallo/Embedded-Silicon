"""
results_view.py -- the viewer of the result tables, one widget for two hosts: the tab Results of the main window
(results_tab.py) and the window of its own (viewer.py).

On the left the tables of a folder, in the middle the map above a list of rows, on the right layers and legend. A line
above the map says what is loaded, a second one, only when it is needed, how the drawing differs from the layout.

The tables of the folder and its subfolders are looked for in a background.Task (self.search); loading and the check
of the files run in another one, one at a time (self.task). A QTimer looks at both. One table is in memory
(self.data, a mapdata.Loaded). While another one is read, a table of up to KEEP_ROWS rows stays, so that Cancel leaves
its map; a larger one is freed first. asciimap.py and mapdata.py bring numpy in and are imported by shown() and later.
"""
import os

from .. import mapview as M
from .. import results as R
from ..background import Task
from ..blockfiles import printable
from ..core import FlowError
from .mapwidget import MapWidget
from .qt import QtCore, QtWidgets, Signal
from .results_parts import LAYERS_TIP, EndElided, FitLabel, LayerTable, Legend, LegendPage, LoadButton, MapSplitter, \
    PathChoice, name_label, number_item, read_only, size_text
from .widgets import FieldEdit, flag, hint, make_table, shortcut, text_item, tool_button

Qt = QtCore.Qt

__all__ = ["ResultsView", "KEEP_ROWS"]

GAP = 6                                           # pixels: every margin and every space between two widgets
POLL_MS = 30
NEAR = 3                                          # pixels: tolerance of a click
STOP_S = 15.0                                     # longest wait for a thread when the window closes
KEEP_ROWS = 5000000                               # about 400 MB
SCALE = 1000                                      # of the progress bar
KINDS = {R.EM: "EM", R.IRD: "IR drop"}
NONE = "none"
CHECK_TITLE = "Check of the result files"
SELECT = "Select a table and press Load."
GREY = "A resistor of the EM table without an IR-drop row"
WHY = {R.IRD: "An IR-drop table has one row per end of a resistor and no width: alone it gives points. The EM table of "
              "the same net has the shape of each resistor. The two are joined by the names of the resistors.",
       R.EM: "This EM table has one point per resistor, because its header lacks x2 and y2. The IR-drop table of the "
             "same net has the two ends. The two are joined by the names of the resistors."}


def _count(n, word):
    return "%s %s%s" % (format(n, ","), word, "" if n == 1 else "s")


def _row(*widgets):
    """The widgets side by side in one widget, which can be hidden as a whole."""
    box = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(GAP)
    for w in widgets:
        lay.addWidget(w)
    return box


def _column(left, right):
    """(widget, its layout) of a column, with a gap to the handle of the splitter on the sides named."""
    box = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(box)
    lay.setContentsMargins(GAP * left, 0, GAP * right, 0)
    lay.setSpacing(GAP)
    return box, lay


def _choice():
    """A list whose entries do not set its width."""
    box = PathChoice([], "")
    box.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(8)
    return box


def _labelled(text, box):
    lab = QtWidgets.QLabel(text)
    lab.setBuddy(box)
    row = _row(lab, box)
    row.layout().setStretch(1, 1)
    return lab, row


class ResultsView(QtWidgets.QWidget):
    listed = Signal(str)                          # a folder was searched, and its tables are in the list

    def __init__(self, services, base, extra=(), depth=R.DEPTH, prefix=None, parent=None):
        """services: the window (choose_file, show_text, message, log, report_error). base(): the folder a relative path
        is seen from. extra: buttons of the host for the row of the folder. depth, prefix: as for results.scan."""
        super(ResultsView, self).__init__(parent)
        self.services, self.base, self.depth, self.prefix = services, base, depth, prefix
        self.ready = None                         # None: not shown yet; False: no numpy
        self.top = ""                             # the folder that was searched last
        self.folders = []                         # results.Folder of each entry of the list Subfolder
        self.found = R.Found([], [])              # of the folder on screen
        self.data = None                          # mapdata.Loaded of the table in memory
        self.search, self.task = None, None       # background.Task: looks for tables; reads tables
        self._done = None                         # what gets the value of self.task
        self._old = []                            # searches that were given up and may still run
        self._keep = ""                           # path of the table that was selected before a new search
        self._focus = False                       # the list gets the focus when it is filled
        self._idle = ""                           # text of the map while no table is loaded
        self._details = ("", "")                  # title and text behind the line above the map
        self.at, self.at_point = [], False        # rows in the list below the map; are they those of a click
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP, GAP, GAP, GAP)
        lay.setSpacing(GAP)
        self.missing = QtWidgets.QLabel("")
        self.missing.setObjectName("err")
        self.missing.setWordWrap(True)
        self.missing.hide()
        lay.addWidget(self.missing)
        self.body = QtWidgets.QWidget()
        lay.addWidget(self.body, 1)
        inner = QtWidgets.QVBoxLayout(self.body)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(GAP)
        inner.addWidget(self._folder_row(extra))
        self.split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        for k, part in enumerate((self._left(), self._middle(), self._right())):
            self.split.addWidget(part)
            self.split.setStretchFactor(k, int(k == 1))
        self.split.setSizes([262, 720, 206])
        inner.addWidget(self.split, 1)
        for keys, slot in (("F", self.map.fit), ("+", self._zoom_in), ("=", self._zoom_in), ("-", self._zoom_out),
                           ("F5", self.rescan), ("Ctrl+O", self.browse)):
            shortcut(keys, self, slot).setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.esc = shortcut("Esc", self, self.cancel)        # only while something runs: Esc also ends a highlight
        self.esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        for keys in ("Return", "Enter"):
            shortcut(keys, self.files, self.load).setContext(Qt.ShortcutContext.WidgetShortcut)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._look)
        self._forget()
        self._show_list(self.found)
        self._show_buttons()

    # ================================================================ construction
    def _folder_row(self, extra):
        self.folder = FieldEdit("Folder with the result tables (.ascii) of an EM/IR run. Its subfolders are searched "
                                "too. Return searches it.")
        self.folder.returnPressed.connect(self.rescan)
        lab = QtWidgets.QLabel("Folder")
        lab.setBuddy(self.folder)
        self.browse_btn = tool_button("Browse…", self.browse, "Choose the folder (Ctrl+O)", True)
        self.scan_btn = tool_button("Rescan", self.rescan, "Look for the result tables again (F5)", True)
        self.check_btn = tool_button(
            "Check result files", self.check_files, "Read every table of the folder once and report columns, rows and "
            "notes. Command line: emir.py --results", True)
        row = _row(lab, self.folder, self.browse_btn, *(list(extra) + [self.scan_btn, self.check_btn]))
        row.layout().setStretch(1, 1)
        row.layout().insertSpacing(row.layout().count() - 1, 2 * GAP)
        return row

    def _left(self):
        box, lay = _column(0, 1)
        self.subfolder = _choice()
        self.subfolder.currentIndexChanged.connect(self._show_folder)
        self.subfolder_row = _labelled("Subfolder", self.subfolder)[1]
        lay.addWidget(self.subfolder_row)
        self.scan_note = EndElided()
        self.scan_note.setObjectName("hint")
        lay.addWidget(self.scan_note)
        self.files = read_only(make_table(["Net", "Analysis", "Size"], 0, 1))
        for c, w in ((1, 106), (2, 66)):
            self.files.setColumnWidth(c, w)
        self.files.itemSelectionChanged.connect(self._show_buttons)
        self.files.currentCellChanged.connect(lambda row, _c, old, _o: self._file_chosen() if row != old else None)
        self.files.itemDoubleClicked.connect(lambda _it: self.load())
        lay.addWidget(self.files, 1)
        self.unknown = hint("", False)
        self.unknown_btn = tool_button("Details…", self._show_unknown, "The names and the reasons", True)
        self.unknown_row = _row(self.unknown, self.unknown_btn)
        self.unknown_row.layout().setStretch(0, 1)
        lay.addWidget(self.unknown_row)
        self.partner = _choice()
        self.partners = [None]                    # results.Result of each entry
        self.partner_label, self.partner_row = _labelled("", self.partner)
        lay.addWidget(self.partner_row)
        self.load_btn = LoadButton(self._press)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, SCALE)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        row = _row(self.load_btn, self.bar)
        row.layout().setStretch(1, 1)
        row.layout().addStretch(0)                # takes the room of the hidden bar
        lay.addWidget(row)
        box.setMinimumWidth(228)
        return box

    def _middle(self):
        box, lay = _column(1, 1)
        self.title = FitLabel("name", 0, 300)
        self.summary = EndElided()
        self.summary.setMinimumWidth(0)
        self.cursor = FitLabel("hint", 150, 240, keep=True)      # goes before the other two in a narrow window
        self.cursor.MODE = Qt.TextElideMode.ElideRight           # never a number without its middle
        self.cursor.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.map = MapWidget()
        self.map.setMinimumHeight(96)             # room for the lines around it in the smallest window
        self.map.clicked.connect(self._clicked)
        self.map.pointed.connect(self._pointed)
        self.map.failed.connect(lambda text: self.services.report_error("the map could not be drawn", tb_text=text))
        self.fit_btn = tool_button("Fit", self.map.fit, "Show everything (F)", True)
        self.in_btn = tool_button("+", self._zoom_in, "Zoom in (+)", True)
        self.out_btn = tool_button("−", self._zoom_out, "Zoom out (-)", True)
        head = _row(self.title, self.summary, self.cursor, self.fit_btn, self.in_btn, self.out_btn)
        head.layout().setStretch(1, 1)
        lay.addWidget(head)
        self.notice = EndElided()
        self.notice.setObjectName("hint")
        self.notice_count = hint("", False)
        self.notice_btn = tool_button("Details…", lambda: self.services.show_text(*self._details),
                                      "The whole text", True)
        self.notice_row = _row(self.notice, self.notice_count, self.notice_btn)
        self.notice_row.layout().setStretch(0, 1)
        lay.addWidget(self.notice_row)
        below, low = _column(0, 0)
        low.setContentsMargins(0, GAP, 0, 0)
        self.rows_title = EndElided()
        self.rows_title.setObjectName("name")
        self.worst_btn = tool_button("Worst rows", self.show_worst, "Back to the worst rows of the table", True)
        policy = self.worst_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)      # the table does not move
        self.worst_btn.setSizePolicy(policy)
        head = _row(self.rows_title, self.worst_btn)
        head.layout().setStretch(0, 1)
        low.addWidget(head)
        self.rows = read_only(make_table([""], 0, 1))
        self.rows.setMinimumHeight(self.rows.minimumHeight() + self.rows.horizontalScrollBar().sizeHint().height())
        self.rows.cellClicked.connect(lambda row, _c: self._row_chosen(row))
        self.rows.currentCellChanged.connect(lambda row, _c, old, _o: self._row_chosen(row) if row != old else None)
        low.addWidget(self.rows, 1)
        self.high = MapSplitter(self.map, below, 180, 520)
        lay.addWidget(self.high, 1)
        return box

    def _right(self):
        box, lay = _column(1, 0)
        title = name_label("Layers")
        title.setToolTip(LAYERS_TIP)
        self.layers = LayerTable()
        self.layers.edited.connect(self._layers_changed)
        self.all_btn = tool_button("All", lambda: self.layers.show_all(True), "Show every layer", True)
        self.none_btn = tool_button("None", lambda: self.layers.show_all(False), "Hide every layer", True)
        head = _row(title, self.all_btn, self.none_btn)
        head.layout().setStretch(0, 1)
        lay.addWidget(head)
        lay.addWidget(self.layers, 1)
        lay.addWidget(name_label("Violation level"))
        self.legend_of = EndElided()
        self.legend_of.setObjectName("hint")
        lay.addWidget(self.legend_of)
        self.legend = Legend()
        self.legend_page = LegendPage(self.legend)
        lay.addWidget(self.legend_page)
        box.setMinimumWidth(200)
        return box

    # ================================================================ the folder
    def shown(self):
        """The viewer is on screen. The first time: is numpy there. False when it is not, and nothing works."""
        if self.ready is None:
            from ..asciimap import need_numpy
            try:
                need_numpy()
                self.ready = True
            except FlowError as e:
                self.ready = False
                self.missing.setText("%s." % (str(e)[0].upper() + str(e)[1:]))
                self.missing.show()
                self.body.setEnabled(False)
        return self.ready

    def open_folder(self, path, focus=False):
        """Show a folder; focus: its list gets the focus, so that Return loads the selected table."""
        self.folder.set_value(path)
        self._focus = focus
        self.rescan()

    def browse(self):
        path = self.services.choose_file("Folder with result tables", self.folder.text() or self.base(),
                                         directory=True)
        if path:
            self.open_folder(path)

    def rescan(self):
        """Look for the tables of the folder and its subfolders; only names, sizes and times are read."""
        text = self.folder.text().strip()
        if not text:
            self.no_folder("The field Folder is empty: enter a folder, or press Browse….", True)
            return
        row = self.files.currentRow()
        if row >= 0:
            self._keep = self.found.files[row].path
        self._drop_search()
        self._show_folders([])
        self.folder.set_problem("")
        self.top = top = os.path.abspath(os.path.join(self.base(), os.path.expanduser(text)))
        depth, prefix = self.depth, self.prefix
        self._set_idle("Looking for result tables in %s. Esc stops the search." % printable(top))
        self.search = Task(lambda task: R.scan(top, depth, prefix, cancel=task))
        self._timer.start()
        self._show_buttons()

    def _drop_search(self):
        """Give up the search that runs. A folder that does not answer may hold its thread for a while."""
        self._old = [t for t in self._old if not t.finished()]
        if self.search is not None:
            self.search.cancel()
            self._old.append(self.search)
            self.search = None

    def no_folder(self, text, error=False):
        """Nothing to list, and why."""
        self._drop_search()
        self.top = ""
        self._show_folders([])
        self._say_empty(text, error)
        self._show_buttons()

    def _say_empty(self, text, error=False):
        """The list is empty: said in the map, or above the list when the map shows a table."""
        self._set_idle(text)
        if self.data is not None:
            self.scan_note.set_full_text(text)
            self.scan_note.show()
        self.services.message(text, error)

    def _set_idle(self, text):
        self._idle = text
        if self.data is None and self.task is None:
            self.map.clear(text)

    def _searched(self, task):
        from ..asciimap import Cancelled
        if isinstance(task.error, Cancelled):
            self._say_empty("The search was stopped. Rescan repeats it.")
        elif isinstance(task.error, FlowError):
            self.folder.set_problem(str(task.error))
            self._say_empty(str(task.error), True)
        elif task.error is not None:
            self._say_empty("The folder was not searched: %s" % task.error, True)
            self.services.report_error("folder not searched", task.error, task.trace)
        else:
            self._show_scan(task.value)
        self.listed.emit(self.top)

    def _show_scan(self, scan):
        self._show_folders(scan.folders)
        notes = ["Stopped after %s: there may be more." % _count(scan.visited + scan.unreadable, "folder")] * scan.cut
        if scan.unreadable:
            notes.append("%s could not be read." % _count(scan.unreadable, "folder"))
        self.scan_note.set_full_text(" ".join(notes))
        self.scan_note.setVisible(bool(notes))
        n = sum(len(f.found.files) for f in scan.folders)
        if n:
            self._set_idle(SELECT)
            self.services.message("%s in %s%s" % (_count(n, "result table"), printable(self.top), "" if len(
                scan.folders) == 1 else ", %d folders" % len(scan.folders)))
        else:
            self._say_empty(" ".join(["No result table (.ascii) in %s, %s." % (
                printable(self.top), "searched %s deep" % _count(self.depth, "level") if self.depth else
                "searched without its subfolders")] + notes), True)
        if self._focus:
            (self.files if n else self.folder).setFocus()
        self._focus = False

    def _show_folders(self, folders):
        """The folders with tables into the list Subfolder, the one with the newest table on screen."""
        self.folders = folders
        box = self.subfolder
        old = box.blockSignals(True)
        box.clear()
        for k, f in enumerate(folders):
            box.addItem(printable(f.name))
            box.setItemData(k, printable(f.path), Qt.ItemDataRole.ToolTipRole)
        box.view().setMinimumWidth(min(600, box.view().sizeHintForColumn(0) + 24) if folders else 0)
        box.setCurrentIndex(R.latest(folders))
        box.blockSignals(old)
        self.subfolder_row.setVisible(len(folders) > 1)
        self.scan_note.hide()
        self._show_folder(box.currentIndex())

    def _show_folder(self, k):
        self.subfolder.setToolTip(printable(self.folders[k].path) if k >= 0 else "")
        self._show_list(self.folders[k].found if k >= 0 else R.Found([], []))

    def _show_list(self, found):
        """The tables of one folder; the one selected before stays selected when it is there."""
        self.found, files = found, found.files
        several = len(set(r.prefix for r in files)) > 1
        old = self.files.blockSignals(True)
        self.files.setRowCount(0)
        self.files.setRowCount(len(files))
        for k, r in enumerate(files):
            net = r.net or "(all nets)"
            if several:
                net = r.prefix + ("-" if r.net else " ") + net
            for c, it in enumerate((text_item(net, tip=r.path), text_item("%s (%s)" % (r.analysis, KINDS[r.kind])),
                                    number_item(size_text(r.size)))):
                self.files.setItem(k, c, it)
        if files:
            self.files.setCurrentCell(next((k for k, r in enumerate(files) if r.path == self._keep), 0), 0)
        self.files.blockSignals(old)
        self.unknown.setText("%s not recognised" % _count(len(found.unknown), "file"))
        self.unknown_row.setVisible(bool(found.unknown))
        self._file_chosen()

    def _show_unknown(self):
        self.services.show_text("Files not recognised", "\n".join(
            "%s: %s" % (printable(os.path.basename(p)), why) for p, why in self.found.unknown),
            "Files .ascii whose names are not those of a result table, with the reasons.")

    def _file_chosen(self):
        """Offer the tables that have what the selected one lacks. Nothing is offered when it lacks nothing."""
        row, found, kind = self.files.currentRow(), [], R.EM
        if 0 <= row < len(self.found.files):
            result = self.found.files[row]
            found, kind = R.partners(self.found.files, result), result.kind
            if found and kind == R.EM:
                from ..mapdata import lacks_ends
                try:
                    found = found if lacks_ends(result) else []
                except FlowError:                 # Load says what is wrong with the file
                    found = []
        self.partners = found + [None]
        self.partner.clear()
        self.partner.addItems(["%s (%s)" % (r.analysis, KINDS[r.kind]) for r in found] + [NONE])
        for k, r in enumerate(found):
            self.partner.setItemData(k, r.path, Qt.ItemDataRole.ToolTipRole)
        self.partner.setCurrentIndex(0)
        self.partner_label.setText(R.GIVES[kind])
        for w in (self.partner_label, self.partner):
            w.setToolTip(WHY[kind])
        self.partner_row.setVisible(bool(found))
        self._show_buttons()

    # ================================================================ background work
    def _show_buttons(self):
        busy = self.task is not None
        self.load_btn.show_busy(busy)
        self.load_btn.setEnabled(busy or self.files.currentRow() >= 0)
        self.bar.setVisible(busy)
        self.check_btn.setEnabled(not busy and self.search is None and bool(self.top))
        self.esc.setEnabled(busy or self.search is not None)

    def _start(self, work, done):
        self._done = done
        self.bar.setValue(0)
        self.task = Task(work)
        self._timer.start()
        self._show_buttons()

    def _look(self):
        """Progress of the tasks, or their end."""
        search, task = self.search, self.task
        if search is not None and search.finished():
            self.search = None
            self._searched(search)
            self._show_buttons()
        if task is not None and not task.finished():
            self.bar.setValue(int(task.share * SCALE))
        elif task is not None:
            done, self.task, self._done = self._done, None, None
            self._show_buttons()
            self._ended(task, done)
        if self.search is None and self.task is None:
            self._timer.stop()

    def _ended(self, task, done):
        from ..asciimap import Cancelled
        if isinstance(task.error, Cancelled):
            self._set_idle(self._idle)            # takes the place of "Loading"
            self.services.message("Cancelled. %s" % (
                "No table is loaded." if self.data is None else "The loaded map stays."))
        elif task.error is None:
            done(task.value)
        else:
            known = isinstance(task.error, (FlowError, OSError, MemoryError))
            text = str(task.error) or type(task.error).__name__
            if done == self._loaded:              # the map on screen is not the one that was asked for
                self._forget()
                self._show_notice([text], "Table not loaded", text, True)
            self._set_idle(self._idle)
            self.services.report_error("results not read", text, "" if known else task.trace)

    def _press(self):
        if self.task is None:
            self.load()
        else:
            self.task.cancel()

    def cancel(self):
        """Esc: stop reading, otherwise the search for tables."""
        task = self.task or self.search
        if task is not None:
            task.cancel()

    def load(self):
        """Read the selected table, and the one that has what it lacks."""
        row = self.files.currentRow()
        if self.task is not None or row < 0:
            return
        result, partner = self.found.files[row], self.partners[self.partner.currentIndex()]
        if self.data is not None and self.data.table.rows > KEEP_ROWS:
            self._forget()
        text = "Loading %s…" % " and ".join(os.path.basename(r.path) for r in (result, partner) if r)
        if self.data is None:
            self.map.clear(text)
        self.services.message(text)
        wait = self.map.work.join                 # a picture that is still computed holds the old shapes

        def work(task):
            from ..mapdata import load
            wait()
            return load(result, task.progress, task, partner)
        self._start(work, self._loaded)

    def _forget(self):
        """No table: everything that shows one is empty."""
        self.data = None
        self.map.clear(self._idle)
        self.layers.set_layers([])
        self._show_counts()
        self.title.set_full_text("")
        self.summary.set_full_text("")
        self.cursor.set_full_text("")
        self._show_notice([])
        self.show_worst()
        self._show_map_buttons()

    def _show_map_buttons(self):
        for b in (self.fit_btn, self.in_btn, self.out_btn, self.all_btn, self.none_btn):
            b.setEnabled(self.data is not None)

    def _loaded(self, data):
        from .. import mapdata
        self._forget()
        self.data = data
        name = os.path.basename(data.result.path)
        self.layers.set_layers([(i, data.names[i], sum(data.counts[i][1:])) for i in data.layers])
        self.title.set_full_text(name)
        self.title.setToolTip(data.result.path)
        self.summary.set_full_text(mapdata.headline(data))
        self._show_notice(mapdata.remarks(data), "Notices on %s" % name, mapdata.summary_text(data))
        self.show_worst()
        self.map.set_map(data.shapes, data.box)
        self._show_counts()
        self._show_map_buttons()
        self.services.message("Loaded %s: %s" % (name, _count(data.table.rows, "row")))

    def _show_notice(self, lines, title="", text="", error=False):
        """The line above the map: the first of the lines and their number; title and text of its Details…."""
        self._details = title, text
        self.notice.set_full_text(lines[0] if lines else "")
        flag(self.notice, "error", error)
        self.notice_count.setText("" if error else _count(len(lines), "notice"))
        self.notice_count.setVisible(not error)
        self.notice_row.setVisible(bool(lines))

    def check_files(self):
        """The check of the command line (--results) for the folder on screen; its text goes into a dialog."""
        if self.task is not None or not self.top:
            return
        k, prefix = self.subfolder.currentIndex(), self.prefix
        path = self.folders[k].path if k >= 0 else self.top

        def work(task):
            lines = []
            R.check(path, lines.append, task.progress, task, prefix)
            return lines
        self.services.message("Checking the result files of %s…" % printable(path))
        self._start(work, self._checked)

    def _checked(self, lines):
        good = lines[-1].startswith("RESULTS PASS")
        self.services.log(*lines)
        self.services.message(lines[-1], error=not good)
        self.services.show_text(CHECK_TITLE, "\n".join(lines), "Every result file was read once. The last line is the "
                                                               "verdict; ? marks a title that is not confirmed.")

    def stop(self):
        """Before the window closes: end the threads. The reader looks at the request after each part of the file."""
        self._timer.stop()
        self._drop_search()
        task, self.task, self._done = self.task, None, None
        if task is not None:
            task.cancel()
            self._old.append(task)
        for t in self._old:
            t.join(STOP_S)
        self.map.stop(STOP_S)

    # ================================================================ layers
    def _shown_layers(self):
        """(visible layers, highlighted ones or None for all visible)."""
        visible, chosen = self.layers.visible(), self.layers.selected()
        return visible, [i for i in chosen if i in visible] if chosen else None

    def _layers_changed(self):
        if self.data is not None:
            self.map.set_layers(*self._shown_layers())
            self._show_counts()

    def _show_counts(self):
        if self.data is None:
            self.legend.set_counts(None)
            self.legend_of.set_full_text("rows of the highlighted layers")
            return
        visible, highlight = self._shown_layers()
        ids = visible if highlight is None else highlight
        counts = [self.data.counts[i] for i in ids]
        self.legend.set_counts([sum(c) for c in zip(*counts)] if counts else [0] * (len(M.LEVEL_COLORS) + 1),
                               self.data.shapes.owner is not None)
        names = [self.data.names[i] for i in ids]
        self.legend_of.set_full_text("rows of all visible layers" if highlight is None else
                                     "rows of " + (", ".join(names) or "no layer"))

    # ================================================================ map and rows
    def _zoom_in(self):
        self.map.zoom(1 / 1.5)

    def _zoom_out(self):
        self.map.zoom(1.5)

    def _pointed(self, at):
        self.cursor.set_full_text("" if at is None or self.data is None else "x %.3f  y %.3f um" % tuple(
            v / float(R.DBU_PER_UM) for v in at))

    def _clicked(self, x, y, scale):
        """The rows at a point of the map into the list, the worst first; the first one is marked."""
        if self.data is None:
            return
        from ..mapdata import WORST, grey_at, row_box, rows_at
        visible, highlight = self._shown_layers()
        rows = rows_at(self.data, (x, y), NEAR * scale, visible, highlight)
        n, mark = len(rows), None
        if n:
            title = "%s at this point" % _count(n, "row") if n <= WORST else "%d worst of %s at this point" % (
                WORST, _count(n, "row"))
            mark = row_box(self.data.shapes, rows[0])
        else:
            mark = grey_at(self.data, (x, y), NEAR * scale, visible)
            title = GREY if mark else "No row at this point"
        try:
            texts = [self.data.table.row(i) for i in rows[:WORST]]
        except FlowError as e:                    # the fields are read from the file: it has changed or gone
            self._fill_rows([], [], str(e), True, True)
            self.map.set_mark(None)
            self.services.message(str(e), True)
            return
        self._fill_rows(rows[:WORST], texts, title, True)
        self.map.set_mark(mark)

    def show_worst(self):
        """The worst rows of the whole table into the list; none is selected."""
        self.map.set_mark(None)
        if self.data is None:
            self._fill_rows([], [], "", False)
        else:
            n = len(self.data.worst)
            self._fill_rows(self.data.worst, self.data.texts, "%d worst row%s of %s" % (
                n, "" if n == 1 else "s", format(self.data.table.rows, ",")), False)

    def _fill_rows(self, rows, texts, title, at_point, error=False):
        """The list below the map: the net and all fields of each row. The first row of a point is selected."""
        self.at, self.at_point, t = rows, at_point, self.rows
        self.rows_title.set_full_text(title)
        flag(self.rows_title, "error", error)
        self.worst_btn.setVisible(at_point)
        old = t.blockSignals(True)
        t.clear()
        t.setRowCount(0)
        t.setColumnCount(0)
        if self.data is not None:
            table = self.data.table
            titles = ["Net"] + [f.title + (" (%s)" % f.unit if f.unit and "(%s)" % f.unit not in f.title else "")
                                for f in table.fields]
            t.setColumnCount(len(titles))
            t.setHorizontalHeaderLabels(titles)
            t.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
            t.setRowCount(len(rows))
            for k, (row, fields) in enumerate(zip(rows, texts)):
                t.setItem(k, 0, text_item(table.nets[int(table.data["net"][row])] or "(no net)"))
                for c, f in enumerate(table.fields):
                    t.setItem(k, c + 1, text_item(fields.get(f.column, "")))
            t.resizeColumnsToContents()
            t.setCurrentCell(0 if at_point and rows else -1, 0 if at_point and rows else -1)
        t.blockSignals(old)

    def _row_chosen(self, k):
        """Mark a row of the list; one of the worst rows is also brought to the centre of the map."""
        if self.data is not None and 0 <= k < len(self.at):
            from ..mapdata import row_box
            box = row_box(self.data.shapes, self.at[k])
            self.map.set_mark(box)
            if not self.at_point:
                self.map.show_box(box)

    # ================================================================ theme
    def recolor(self):
        self.legend.recolor()
        self.map.repaint_map()
        self.map.update()
