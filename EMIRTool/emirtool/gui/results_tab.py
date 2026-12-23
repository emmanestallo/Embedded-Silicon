"""
results_tab.py -- the tab Results: the viewer of the result tables (results_view.py), with a button for the output
folder of the last run.
"""
from .. import results as R
from ..core import FlowError
from .qt import QtWidgets
from .results_view import ResultsView
from .widgets import tool_button

__all__ = ["ResultsTab"]


class ResultsTab(QtWidgets.QWidget):
    def __init__(self, setup, services, parent=None):
        """services: the window, as for ResultsView."""
        super(ResultsTab, self).__init__(parent)
        self.setup = setup
        self.last_btn = tool_button("Last run", self.last_run, "The output folder of the last run of the tab Run", True)
        self.view = ResultsView(services, lambda: self.setup.extraction.workdir, [self.last_btn])
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view)

    def shown(self):
        """The tab comes to the front. While no folder is entered, the one of the last run is looked for."""
        if self.view.shown() and not self.view.folder.text():
            self.last_run()

    def last_run(self):
        """The output folder of the last run, and its tables."""
        try:
            path = R.default_folder(self.setup)
        except (FlowError, OSError) as e:
            self.view.no_folder("No result folder: %s." % e)
        else:
            self.view.open_folder(path)

    def stop(self):
        """Before the window closes."""
        self.view.stop()

    def recolor(self):
        self.view.recolor()
