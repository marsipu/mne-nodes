"""Shows the device, the installed packages and the time measured for nodes."""

from pathlib import Path

import pandas as pd
from qtpy.QtCore import QSize, Qt
from qtpy.QtWidgets import QAbstractItemView, QLabel, QSplitter, QVBoxLayout

from mne_nodes.backend.exception_handling import ExceptionTuple
from mne_nodes.backend.performance import Measurements, measurements_path
from mne_nodes.backend.system_info import system_info
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs.error_dialog import ErrorDialog
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.pandas_widgets import SimplePandasTable
from mne_nodes.gui.widgets.tree_widgets import TreeWidget

PERFORMANCE_COLUMNS = (
    "Function",
    "Measurements",
    "Median time (s)",
    "Highest memory (GB)",
)


def _collect(path: Path) -> tuple[dict, list[tuple]]:
    return system_info(), Measurements(path).summary()


class SystemInfoDialog(BaseDialog):
    """Show ``mne.sys_info`` and the measurements of earlier runs, if any."""

    def __init__(self, settings, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("About this system")
        layout = QVBoxLayout(self)
        self.status = QLabel("Collecting information about this system...")
        layout.addWidget(self.status)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        self.tree = TreeWidget(
            {}, headers=["Name", "Version or value"], item_counts=False
        )
        splitter.addWidget(self.tree)
        self.table = SimplePandasTable(
            pd.DataFrame(columns=PERFORMANCE_COLUMNS),
            title="Time and memory of nodes measured on this device",
        )
        view = self.table.view
        view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.verticalHeader().hide()
        self.table.hide()
        splitter.addWidget(self.table)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        self._task = BackgroundTask(
            self,
            _collect,
            title="Collecting system information",
            path=measurements_path(settings),
        )
        self._task.finished.connect(self._show_info)

    def sizeHint(self) -> QSize:
        """Prefer room for the versions of most packages."""
        metrics = self.fontMetrics()
        return QSize(metrics.averageCharWidth() * 110, metrics.height() * 45)

    def showEvent(self, event) -> None:
        """Open no larger than the screen allows."""
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def _show_info(self, result: tuple | ExceptionTuple) -> None:
        self._task = None
        if isinstance(result, ExceptionTuple):
            self.status.setText("The system information could not be collected.")
            ErrorDialog(result, parent=self).open()
            return
        self.status.hide()
        info, measured = result
        self.tree.replace_data(info)
        self.tree.view.expandAll()
        self.tree.view.resizeColumnToContents(0)
        if not measured:
            return
        self.table.dataframe = pd.DataFrame(measured, columns=PERFORMANCE_COLUMNS)
        view = self.table.view
        view.setSortingEnabled(True)
        view.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        view.resizeColumnsToContents()
        self.table.show()
