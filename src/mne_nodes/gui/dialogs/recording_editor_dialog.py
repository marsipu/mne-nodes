"""Relabel or remove the recordings of the current BIDS dataset."""

import pandas as pd
from mne_bids import BIDSPath
from qtpy.QtCore import Signal
from qtpy.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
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
from mne_nodes.gui.icons import icon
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


class RecordingEditorWidget(QWidget):
    """Edit participant, task, session and run of recordings, or remove them."""

    # Recordings were relabelled or removed
    recordings_changed = Signal()

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        self.recordings: list[BIDSPath] = []
        self._root = None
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
        self.filter.textChanged.connect(self.table.filter_rows)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        remove = QPushButton(icon("delete"), "Remove selected...")
        remove.clicked.connect(self._remove_selected)
        buttons.addWidget(remove)
        reset = QPushButton(icon("reset"), "Reset labels")
        reset.clicked.connect(lambda: self.load())
        buttons.addWidget(reset)
        buttons.addStretch()
        apply = QPushButton(icon("apply"), "Apply labels")
        apply.clicked.connect(self._apply)
        buttons.addWidget(apply)
        layout.addLayout(buttons)

    def reload(self) -> None:
        """Read the recordings again, keeping label edits of the same dataset."""
        self.load(self._edited() if self._root == self.ct.bids_root else None)

    def load(self, pending: dict[str, dict[str, str]] | None = None) -> None:
        """Read the recordings of the dataset, keeping ``pending`` label edits."""
        with gui_error():
            root = self.ct.ensure_bids_root()
            self._root = root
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
        self.table.dataframe = pd.DataFrame(
            rows, columns=[*_READ_ONLY_COLUMNS, *_LABEL_COLUMNS.values()]
        )
        self.table.filter_rows(self.filter.text())

    def _edited(self) -> dict[str, dict[str, str]]:
        """Return the changed labels by recording file name."""
        data = self.table.dataframe
        edited = {}
        for row, recording in enumerate(self.recordings):
            labels = {
                label: data.iloc[row][column].strip()
                for label, column in _LABEL_COLUMNS.items()
            }
            if labels != _labels(recording):
                edited[recording.fpath.name] = labels
        return edited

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
            self.recordings_changed.emit()

    def _remove_selected(self) -> None:
        with gui_error():
            rows = self.table.selected_rows()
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
            self.recordings_changed.emit()

    def confirm_discard(self) -> bool:
        """Ask before label edits that were not applied are discarded."""
        return not self._edited() or bool(
            ask_user(
                "Discard the label changes that were not applied?",
                cancel_allowed=False,
                parent=self,
            )
        )
