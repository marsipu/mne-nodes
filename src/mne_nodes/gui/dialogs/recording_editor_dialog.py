"""Relabel or remove the recordings of the current BIDS dataset."""

import pandas as pd
from mne_bids import BIDSPath
from qtpy.QtCore import QSize
from qtpy.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from mne_nodes.backend.bids_editing import (
    RecordingLabels,
    dataset_recordings,
    relabel_recordings,
    remove_recordings,
)
from mne_nodes.backend.exception_handling import gui_error
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.dialogs.user_interaction import ask_user, ask_user_custom
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.pandas_widgets import EditPandasTable

# Table columns of the editable labels of a recording
_LABEL_COLUMNS = {
    "subject": "Participant",
    "task": "Task",
    "session": "Session",
    "run": "Run",
}
_READ_ONLY_COLUMNS = ("Recording", "Type")


def _labels(recording: BIDSPath) -> dict[str, str]:
    return {label: getattr(recording, label) or "" for label in _LABEL_COLUMNS}


class RecordingEditorDialog(QDialog):
    """Edit participant, task, session and run of recordings, or remove them."""

    def __init__(self, controller, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.ct = controller
        self.recordings: list[BIDSPath] = []
        self.setWindowTitle("Manage recordings")
        layout = QVBoxLayout(self)
        help_text = QLabel(
            "Edit the labels of recordings in the BIDS dataset or remove them. "
            "Relabelled recordings are rewritten with MNE-BIDS, keeping their "
            "sidecars. Their pipeline results are renamed with them, but are "
            "recomputed at the next pipeline run. Labels use letters and digits "
            "only; run is a positive number."
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter recordings")
        self.filter.textChanged.connect(self._filter)
        layout.addWidget(self.filter)
        self.table = EditPandasTable(
            ui_buttons=False,
            parent=self,
            resize_columns=True,
            read_only_columns=_READ_ONLY_COLUMNS,
            parse_values=False,
        )
        self.table.view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.view.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.view.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        remove = QPushButton("Remove selected...")
        remove.clicked.connect(self._remove_selected)
        buttons.addWidget(remove)
        reset = QPushButton("Reset labels")
        reset.clicked.connect(lambda: self.load())
        buttons.addWidget(reset)
        buttons.addStretch()
        layout.addLayout(buttons)
        footer = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Close
        )
        footer.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(
            self._apply
        )
        footer.rejected.connect(self.reject)
        layout.addWidget(footer)
        self.load()

    def sizeHint(self) -> QSize:
        """Prefer a readable table without exceeding the available screen."""
        return super().sizeHint().expandedTo(QSize(900, 480))

    def showEvent(self, event) -> None:
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def load(self, pending: dict[str, dict[str, str]] | None = None) -> None:
        """Read the recordings of the dataset, keeping ``pending`` label edits."""
        with gui_error():
            root = self.ct.ensure_bids_root()
            self.recordings = BackgroundTask.run(
                self, dataset_recordings, root=root, title="Reading dataset"
            )
        pending = pending or {}
        rows = []
        for recording in self.recordings:
            labels = pending.get(recording.fpath.name, _labels(recording))
            rows.append(
                [recording.fpath.name, recording.datatype.upper()]
                + [labels[label] for label in _LABEL_COLUMNS]
            )
        self.table.replace_data(
            pd.DataFrame(rows, columns=[*_READ_ONLY_COLUMNS, *_LABEL_COLUMNS.values()])
        )
        self._filter(self.filter.text())

    def _edited(self) -> dict[str, dict[str, str]]:
        """Return the changed labels by recording file name."""
        data = self.table.model._data
        edited = {}
        for row, recording in enumerate(self.recordings):
            labels = {
                label: str(data.iloc[row][column]).strip()
                for label, column in _LABEL_COLUMNS.items()
            }
            if labels != _labels(recording):
                edited[recording.fpath.name] = labels
        return edited

    def _filter(self, text: str) -> None:
        text = text.strip().lower()
        for row, recording in enumerate(self.recordings):
            hidden = bool(text) and text not in recording.fpath.name.lower()
            self.table.view.setRowHidden(row, hidden)

    def _apply(self) -> None:
        with gui_error():
            changes = [
                RecordingLabels(recording, **labels)
                for recording in self.recordings
                if (labels := self._edited().get(recording.fpath.name))
            ]
            if not changes or not ask_user(
                f"Relabel {len(changes)} recording(s) and rename their pipeline "
                "results?",
                cancel_allowed=False,
                parent=self,
            ):
                return
            renamed = BackgroundTask.run(
                self,
                relabel_recordings,
                root=self.ct.ensure_bids_root(),
                changes=changes,
                deriv_root=self.ct.deriv_root,
                title="Relabelling recordings",
                dialog=True,
            )
            self.ct.rename_recordings(renamed)
            self.load()

    def _remove_selected(self) -> None:
        with gui_error():
            view = self.table.view
            rows = sorted(
                {
                    index.row()
                    for index in view.selectedIndexes()
                    if not view.isRowHidden(index.row())
                }
            )
            if not rows:
                return
            prompt = (
                f"Remove {len(rows)} recording(s) from the dataset? This deletes "
                "their files and cannot be undone."
            )
            deriv_root = self.ct.deriv_root
            if deriv_root is None:
                if not ask_user(prompt, cancel_allowed=False, parent=self):
                    return
            else:
                answer = ask_user_custom(
                    prompt + " Their pipeline results can be deleted as well.",
                    ["Remove with results", "Keep results"],
                    parent=self,
                )
                if answer is None:
                    return
                if not answer:
                    deriv_root = None
            pending = self._edited()
            removed = BackgroundTask.run(
                self,
                remove_recordings,
                root=self.ct.ensure_bids_root(),
                recordings=[self.recordings[row] for row in rows],
                deriv_root=deriv_root,
                title="Removing recordings",
                dialog=True,
            )
            self.ct.rename_recordings(dict.fromkeys(removed))
            self.load(pending)

    def reject(self) -> None:
        """Close, asking before unapplied label edits are discarded."""
        if self._edited() and not ask_user(
            "Discard the label changes that were not applied?",
            cancel_allowed=False,
            parent=self,
        ):
            return
        super().reject()
