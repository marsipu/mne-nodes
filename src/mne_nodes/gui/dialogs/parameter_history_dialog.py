"""Explain parameter conflicts and apply current settings to chosen recordings."""

from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from mne_nodes.backend.exception_handling import gui_error
from mne_nodes.backend.provenance import ParameterConflict
from mne_nodes.backend.recording_selection import RecordingSelection
from mne_nodes.gui.dialogs.run_dialogs import run_analysis
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.recording_selection_widget import RecordingSelectionWidget


class ParameterHistoryDialog(QDialog):
    """Show only conflicting settings, grouped by recording with affected nodes."""

    def __init__(
        self, conflicts: list[ParameterConflict], *, allow_mixed: bool, parent=None
    ) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Parameter conflicts")
        self.resize(1100, 650)
        layout = QVBoxLayout(self)
        description = QLabel(
            "Different saved parameters are allowed. These results may be reused."
            if allow_mixed
            else "These settings differ from the current pipeline. "
            "Apply current parameters to recompute the affected steps."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(
            [
                "Recording / node",
                "Changed setting",
                "Saved",
                "Current",
                "Affected nodes",
            ]
        )
        self.tree.setWordWrap(True)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.tree)
        recordings = {}
        for conflict in conflicts:
            if conflict.item not in recordings:
                recordings[conflict.item] = QTreeWidgetItem(self.tree, [conflict.item])
            QTreeWidgetItem(
                recordings[conflict.item],
                [
                    conflict.node,
                    conflict.setting,
                    conflict.saved,
                    conflict.current,
                    ", ".join(conflict.affected_nodes),
                ],
            )
        self.tree.expandAll()
        if not conflicts:
            layout.addWidget(
                QLabel(
                    "No saved parameter conflicts were found for the selected inputs. "
                    "Only results from nodes with Save enabled can be compared."
                )
            )
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        layout.addWidget(close)


class ApplyParametersDialog(QDialog):
    """Choose recordings with the shared selector, then apply and run explicitly."""

    def __init__(self, viewer) -> None:
        super().__init__(dialog_parent(viewer))
        self.viewer = viewer
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Apply current parameters")
        self.resize(700, 600)
        layout = QVBoxLayout(self)
        description = QLabel(
            "Recompute affected steps with current parameters for the recordings "
            "chosen below. Other recordings remain unchanged. "
            "Group processing is not included in this recording-only run."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        self.selection = {
            "mode": "recordings",
            "recordings": [
                recording.basename for recording in viewer.ct.selected_recordings()
            ],
        }
        controller = viewer.ct.analysis_copy()
        available_recordings = run_analysis(
            controller.available_recordings,
            parent=viewer,
            title="Finding available recordings",
        )
        self.selector = RecordingSelectionWidget(
            available_recordings, self.selection, expand=True
        )
        layout.addWidget(self.selector, stretch=1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        apply_button = buttons.addButton(
            "Apply and run", QDialogButtonBox.ButtonRole.AcceptRole
        )
        apply_button.setDefault(True)
        buttons.accepted.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _apply(self) -> None:
        with gui_error():
            selection = RecordingSelection.from_dict(self.selection)
            selection.validate()
            recordings = selection.filter(self.selector.recordings)
            self.viewer.apply_parameters(recordings)
            self.accept()
