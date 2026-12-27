"""Dialog with a read-only overview of the auxiliary data of recordings."""

import pandas as pd
from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStyle,
    QVBoxLayout,
)

from mne_nodes.backend.data_overview import (
    DataAvailability,
    DataOverview,
    discover_data_overview,
)
from mne_nodes.backend.exception_handling import ExceptionTuple, gui_error
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.gui_utils import add_close_button
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.pandas_widgets import SimplePandasTable

COLUMNS = (
    "Recording",
    "Anatomy candidates",
    "FreeSurfer subject",
    "Transform",
    "Empty-room",
)


def _display(value: str | DataAvailability) -> str:
    if isinstance(value, str):
        return value
    return "N/A" if value.state == "not_applicable" else ""


def _description(value: str | DataAvailability) -> str:
    if isinstance(value, str):
        return value
    return f"{value.state.replace('_', ' ').capitalize()}: {value.description}"


def _overview_frame(overview: DataOverview) -> pd.DataFrame:
    """Return one row per recording, numbered from 1."""
    recordings = overview.recordings
    return pd.DataFrame(
        recordings, columns=COLUMNS, index=range(1, len(recordings) + 1)
    )


class DataOverviewDialog(QDialog):
    """Show recording associations and all discovered auxiliary data."""

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        self._worker = None
        self.setWindowTitle("Data overview")
        self.resize(1100, 650)
        layout = QVBoxLayout(self)
        description = QLabel(
            "One row per participant recording. Anatomy indicates subject/session "
            "candidates, not a verified MRI association. FreeSurfer subjects use "
            "coregistration mappings. Presence does not verify reconstruction or "
            "alignment quality. Empty-room associations use MNE-BIDS."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        legend = QLabel(
            "Check: present | Cross: missing | Warning: lookup error | "
            "N/A: not applicable. Hover over a cell for details."
        )
        legend.setWordWrap(True)
        layout.addWidget(legend)
        style = self.style()
        icons = {
            state: style.standardIcon(pixmap)
            for state, pixmap in (
                ("present", QStyle.StandardPixmap.SP_DialogApplyButton),
                ("missing", QStyle.StandardPixmap.SP_DialogCancelButton),
                ("error", QStyle.StandardPixmap.SP_MessageBoxWarning),
                ("not_applicable", QStyle.StandardPixmap.SP_DialogHelpButton),
            )
        }
        role = Qt.ItemDataRole
        self.table = SimplePandasTable(
            pd.DataFrame(columns=COLUMNS),
            parent=self,
            formatters={
                role.DisplayRole: _display,
                role.DecorationRole: lambda value: (
                    None if isinstance(value, str) else icons[value.state]
                ),
                role.ToolTipRole: _description,
                role.AccessibleTextRole: _description,
                # Sort by status
                role.UserRole: lambda value: (
                    value if isinstance(value, str) else value.state
                ),
            },
        )
        view = self.table.view
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        view.horizontalHeader().setStretchLastSection(True)
        view.horizontalHeader().setDefaultSectionSize(160)
        view.setColumnWidth(0, 420)
        view.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        view.setSortingEnabled(True)
        view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.refresh_button = QPushButton(icon("refresh"), "Refresh")
        self.refresh_button.clicked.connect(self.update_widgets)
        buttons.addWidget(self.refresh_button)
        add_close_button(self, buttons)
        layout.addLayout(buttons)

    def update_widgets(self) -> None:
        """Scan in a worker so association lookup does not block the application."""
        if self._worker is not None:
            return
        with gui_error():
            self.ct.ensure_bids_root()
            self.status.setText("Scanning dataset...")
            self.refresh_button.setEnabled(False)
            self._worker = BackgroundTask(
                self,
                discover_data_overview,
                controller=self.ct,
                title="Data overview",
                dialog=True,
            )
            self._worker.set_text("Discovering dataset...")
            self._worker.finished.connect(self._discovered)

    def _discovered(self, result: DataOverview | ExceptionTuple) -> None:
        self._worker = None
        self.refresh_button.setEnabled(True)
        if isinstance(result, ExceptionTuple):
            self.table.dataframe = _overview_frame(DataOverview([], {}))
            self.status.setText("Dataset scan failed.")
            ErrorDialog(result, parent=self).exec()
            return
        self.table.dataframe = _overview_frame(result)
        self.status.setText(
            f"{len(result.recordings)} recordings; "
            + "Dataset totals (including unassociated data): "
            + "; ".join(
                f"{kind}: {len(paths)}" for kind, paths in result.inventory.items()
            )
        )
        self.ct.refresh_input_outputs()
