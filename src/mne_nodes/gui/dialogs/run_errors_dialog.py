"""Overview of the failed and skipped nodes of a pipeline run."""

import pandas as pd
from qtpy.QtCore import QSize, Qt
from qtpy.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QPlainTextEdit,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.run_errors import count_text
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.code_editor import TracebackHighlighter
from mne_nodes.gui.gui_theme import code_font
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.pandas_widgets import SimplePandasTable

COLUMNS = ("Recording or group", "Step", "Status", "Reason")


class RunErrorsView(QWidget):
    """List the errors of a run and show the traceback of the selected one.

    ``entries`` are those of ``mne_nodes.backend.run_errors.RunErrors``.
    """

    def __init__(self, entries: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.entries: list[dict] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel()
        self.label.setWordWrap(True)
        layout.addWidget(self.label)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.table = SimplePandasTable(pd.DataFrame(columns=COLUMNS))
        view = self.table.view
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.horizontalHeader().setStretchLastSection(True)
        view.selectionModel().currentRowChanged.connect(self._show_details)
        splitter.addWidget(self.table)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(code_font(10))
        self.details.highlighter = TracebackHighlighter(self.details.document())
        splitter.addWidget(self.details)
        layout.addWidget(splitter, 1)
        self.set_entries(entries)
        for column, width in enumerate((280, 200, 80)):
            view.setColumnWidth(column, width)

    def set_entries(self, entries: list[dict]) -> None:
        """Show the entries, also while the run adds further ones."""
        row = max(0, self.table.view.currentIndex().row())
        self.entries = list(entries)
        self.label.setText(
            f"{count_text(entries)}. Nodes are skipped if they need a result that is "
            "missing after an error. Select a row to see the full error."
        )
        self.table.dataframe = pd.DataFrame(
            [
                (
                    entry["item"],
                    entry["step"],
                    "Skipped" if entry["skipped"] else "Failed",
                    entry["error"],
                )
                for entry in entries
            ],
            columns=COLUMNS,
            index=range(1, len(entries) + 1),
        )
        if entries:
            self.table.view.selectRow(row)

    def _show_details(self, current, _previous=None) -> None:
        if not 0 <= current.row() < len(self.entries):
            return
        entry = self.entries[current.row()]
        text = entry["traceback"] or f"Skipped, because {entry['error']}."
        if self.details.toPlainText() != text:
            self.details.setPlainText(text)


class RunErrorsDialog(BaseDialog):
    """Show the errors of a run while it continues."""

    def __init__(self, entries: list[dict], parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Errors of the run")
        self.errors = RunErrorsView(entries)
        QVBoxLayout(self).addWidget(self.errors)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Prefer showing whole lines of a traceback."""
        return super().sizeHint().expandedTo(QSize(900, 600))
