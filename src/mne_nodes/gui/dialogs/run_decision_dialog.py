"""Explains why a run processes several recordings in parallel or not."""

import pandas as pd
from qtpy.QtCore import QSize, Qt
from qtpy.QtWidgets import QHeaderView, QLabel, QVBoxLayout

from mne_nodes.backend.process_log import rough_duration
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.pandas_widgets import SimplePandasTable


class RunDecisionDialog(BaseDialog):
    """Show how the recordings of a run were divided among processes.

    ``decision`` is that of ``mne_nodes.backend.performance.RunPerformance.decide``.
    """

    def __init__(self, decision: dict, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Recordings in parallel")
        layout = QVBoxLayout(self)
        reason = QLabel(f"{decision['reason']}.")
        font = reason.font()
        font.setBold(True)
        reason.setFont(font)
        details = QLabel("\n\n".join(f"{text}." for text in decision["details"]))
        for label in (reason, details):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        details.setVisible(bool(decision["details"]))
        if decision["options"]:
            layout.addWidget(QLabel("Expected time for these recordings:"))
            self.table = SimplePandasTable(
                pd.DataFrame(
                    [
                        (
                            option["workers"],
                            option["cores"],
                            rough_duration(option["seconds"]),
                        )
                        for option in decision["options"]
                    ],
                    columns=["In parallel", "CPU cores each", "Expected time"],
                )
            )
            self.table.view.horizontalHeader().setSectionResizeMode(
                QHeaderView.ResizeMode.Stretch
            )
            self.table.view.verticalHeader().hide()
            layout.addWidget(self.table, 1)
        groups = QLabel(
            "Groups are always processed one after another, when their recordings "
            "are finished."
        )
        groups.setWordWrap(True)
        layout.addWidget(groups)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Prefer showing whole headers and few line breaks."""
        return super().sizeHint().expandedTo(QSize(560, 0))
