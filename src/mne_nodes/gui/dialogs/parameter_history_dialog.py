"""Inspect actual saved parameters and ancestry for the selected recordings."""

import json

from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QDialog,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.provenance import SavedParameterHistory
from mne_nodes.gui.widget_registry import dialog_parent


class ParameterHistoryDialog(QDialog):
    """Display saved histories without treating intentional differences as errors."""

    def __init__(
        self, reports: list[SavedParameterHistory], *, allow_mixed: bool, parent=None
    ) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Saved parameter history")
        self.resize(1000, 650)
        layout = QVBoxLayout(self)
        description = QLabel(
            "Different saved parameters are allowed. Updates may reuse these results."
            if allow_mixed
            else "Current parameters are enforced for all selected recordings. "
            "Updates recompute results with different or unverifiable histories."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Recording / group", "Node", "Saved history"])
        splitter.addWidget(self.tree)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        splitter.addWidget(self.details)
        layout.addWidget(splitter)
        for report in reports:
            item = QTreeWidgetItem(
                [report.item, report.node, report.state.capitalize()]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, report)
            item.setToolTip(2, report.explanation)
            self.tree.addTopLevelItem(item)
        self.tree.currentItemChanged.connect(self._show_history)
        for column in range(3):
            self.tree.resizeColumnToContents(column)
        if reports:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        else:
            self.details.setPlainText(
                "No saved-output nodes for the selected recordings. "
                "Enable Save on a processing node to retain its data and provenance."
            )
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        layout.addWidget(close)

    def _show_history(self, item: QTreeWidgetItem | None) -> None:
        if item is None:
            return
        report = item.data(0, Qt.ItemDataRole.UserRole)
        self.details.setPlainText(
            f"{report.path}\n\n{report.explanation}\n\n"
            + json.dumps(
                {"Saved history": report.recorded, "Current pipeline": report.expected},
                cls=TypedJSONEncoder,
                indent=2,
            )
        )
