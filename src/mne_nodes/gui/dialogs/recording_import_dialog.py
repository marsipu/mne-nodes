"""Import original recordings into a persistent BIDS source dataset."""

from dataclasses import replace
from pathlib import Path

import pandas as pd
from qtpy.QtCore import QSize, Qt, QTimer
from qtpy.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from mne_nodes.backend.bids_conversion import (
    RAW_FILE_EXTENSIONS,
    RecordingImport,
    RecordingInfo,
    convert_recordings,
    existing_subjects,
    find_recordings,
)
from mne_nodes.backend.bids_mapping import (
    BIDSRecording,
    convert_run_labels,
    infer_bids_sessions,
    recordings_from_pattern,
)
from mne_nodes.backend.exception_handling import gui_error
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.dialogs.user_interaction import (
    ask_user,
    information_message,
    warning_message,
)
from mne_nodes.gui.gui_utils import (
    DIALOG_MAX_SCREEN_SHARE,
    fit_to_window,
    recording_mime_paths,
)
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_registry import dialog_parent, get_widget
from mne_nodes.gui.widgets.pandas_widgets import EditPandasTable

# Table columns of the BIDS labels, in the order of BIDSRecording
_LABEL_COLUMNS = ("Participant", "Task", "Session", "Run")
_READ_ONLY_COLUMNS = ("Recording", "Type")
_COLUMNS = (*_READ_ONLY_COLUMNS, *_LABEL_COLUMNS, "Line Hz")


class RecordingImportDialog(QDialog):
    """Choose original files and supply only missing BIDS recording labels."""

    def __init__(self, controller, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.ct = controller
        self._infos: dict[str, RecordingInfo] = {}
        self.setWindowTitle("Import recordings into BIDS")
        self._accepts_drop = False
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        help_text = QLabel(
            "Create a source BIDS dataset or add to an existing one. Original files "
            "are not changed. Participant and task are required; session and run "
            "distinguish repeated recordings. Suggested participant IDs and the "
            "task label are placeholders: review them before importing. You can "
            "also drop recordings or folders onto this dialog.\n"
            "The converted data are not anonymized and may contain personal information."
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        destination = QHBoxLayout()
        destination.addWidget(QLabel("BIDS source folder:"))
        self.destination = QLineEdit(str(controller.bids_root or ""))
        self.destination.setPlaceholderText("Choose an empty folder or BIDS dataset")
        destination.addWidget(self.destination)
        browse = QPushButton(icon("browse"), "Browse...")
        browse.clicked.connect(self._choose_destination)
        destination.addWidget(browse)
        layout.addLayout(destination)

        buttons = QHBoxLayout()
        files = QPushButton(icon("file"), "Add recordings...")
        files.clicked.connect(self._choose_files)
        buttons.addWidget(files)
        folder = QPushButton(icon("folder"), "Add folder...")
        folder.setToolTip(
            "Add the readable recordings in a folder and its subfolders, or a "
            "directory-based recording such as a CTF .ds folder."
        )
        folder.clicked.connect(self._choose_folder)
        buttons.addWidget(folder)
        remove = QPushButton(icon("delete"), "Remove selected")
        remove.clicked.connect(self._remove_selected)
        buttons.addWidget(remove)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.table = EditPandasTable(
            pd.DataFrame(columns=_COLUMNS),
            ui_buttons=False,
            parent=self,
            read_only_columns=_READ_ONLY_COLUMNS,
            parse_values=False,
        )
        view = self.table.view
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Show the end of the path with the file name.
        view.setTextElideMode(Qt.TextElideMode.ElideLeft)
        view.verticalHeader().hide()
        view.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        table_help = QLabel(
            "Labels use letters and digits only. Run is a positive number. "
            "Line Hz is the power-line frequency; leave it empty if unknown."
        )
        table_help.setWordWrap(True)
        layout.addWidget(table_help)

        assistance = QGroupBox("Label assistance", self)
        assist_layout = QVBoxLayout(assistance)
        assist_help = QLabel(
            "Use a filename pattern such as {subject}_{task}_{run}, or named "
            "regular-expression groups. The pattern matches the complete filename "
            "without its extension. Infer sessions groups recordings of the same "
            "participant using digitization points, then measurement dates."
        )
        assist_help.setWordWrap(True)
        assist_layout.addWidget(assist_help)
        pattern_row = QHBoxLayout()
        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText("Filename pattern")
        pattern_row.addWidget(self.pattern)
        apply_pattern = QPushButton(icon("apply"), "Apply pattern")
        apply_pattern.clicked.connect(self._apply_pattern)
        pattern_row.addWidget(apply_pattern)
        infer = QPushButton(icon("auto"), "Infer sessions")
        infer.clicked.connect(self._infer_sessions)
        pattern_row.addWidget(infer)
        assist_layout.addLayout(pattern_row)
        self.pattern_status = QLabel()
        self.pattern_status.setWordWrap(True)
        assist_layout.addWidget(self.pattern_status)
        layout.addWidget(assistance)
        footer = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        footer.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        footer.accepted.connect(self._import)
        footer.rejected.connect(self.reject)
        layout.addWidget(footer)

    @property
    def infos(self) -> list[RecordingInfo]:
        """The recordings in the order of the table rows."""
        return [self._infos[source] for source in self.table.dataframe["Recording"]]

    def sizeHint(self) -> QSize:
        """Prefer a readable table without exceeding the available screen."""
        return super().sizeHint().expandedTo(QSize(900, 480))

    def showEvent(self, event) -> None:
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def _choose_destination(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "Choose an empty folder or existing BIDS dataset",
            self.destination.text(),
        )
        if path:
            self.destination.setText(path)

    def _choose_files(self) -> None:
        patterns = " ".join(f"*{extension}" for extension in RAW_FILE_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Choose original recordings",
            "",
            f"Recordings ({patterns});;All files (*)",
        )
        if paths:
            self.add_sources([Path(path) for path in paths])

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Choose a folder with recordings or a directory-based recording"
        )
        if path:
            self.add_sources([Path(path)])

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        # Checked once per drag, since recording paths are checked on disk.
        self._accepts_drop = bool(recording_mime_paths(mime))
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event) -> None:
        if self._accepts_drop:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        paths = recording_mime_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        # Return to the file manager before reading, which may take a while.
        QTimer.singleShot(0, lambda: self.add_sources(paths))

    def add_sources(self, sources: list[Path]) -> None:
        """Add the readable recordings in files and folders to the table."""
        with gui_error():
            resolved = [source.expanduser().resolve(strict=True) for source in sources]
            selected = {info.source for info in self.infos}
            sources = list(
                dict.fromkeys(source for source in resolved if source not in selected)
            )
            if not sources:
                warning_message(
                    "These recordings have already been added.", parent=self
                )
                return
            infos, skipped = BackgroundTask.run(
                self,
                find_recordings,
                sources=sources,
                title="Reading recordings",
                dialog=True,
                cancelable=True,
            )
            infos = [info for info in infos if info.source not in selected]
            self._report_skipped(skipped)
            if not infos:
                if not skipped:
                    warning_message(
                        "No new readable recordings were found.", parent=self
                    )
                return
            root = Path(self.destination.text().strip()).expanduser()
            used = (
                BackgroundTask.run(
                    self, existing_subjects, root=root, title="Checking participants"
                )
                if self.destination.text().strip()
                else set()
            )
            used.update(
                subject.strip() for subject in self.table.dataframe["Participant"]
            )
            number = 1
            rows = []
            for info in infos:
                while f"{number:03}" in used:
                    number += 1
                subject = f"{number:03}"
                used.add(subject)
                self._infos[str(info.source)] = info
                frequency = info.info["line_freq"]
                rows.append(
                    [
                        str(info.source),
                        info.datatype.upper(),
                        subject,
                        "task",
                        "",
                        "",
                        "" if frequency is None else str(frequency),
                    ]
                )
            self.table.model.append_rows(pd.DataFrame(rows, columns=_COLUMNS))
            self.table.view.resizeColumnsToContents()

    def _report_skipped(self, skipped: dict[Path, str], limit: int = 10) -> None:
        """Tell the user which files could not be read as recordings."""
        if not skipped:
            return
        lines = [
            f"{path.name}: {reason.splitlines()[0] if reason else ''}"
            for path, reason in list(skipped.items())[:limit]
        ]
        if len(skipped) > limit:
            lines.append(f"... and {len(skipped) - limit} more")
        warning_message(
            f"Skipped {len(skipped)} file(s) that could not be read as MEG, EEG "
            "or intracranial EEG recordings:\n" + "\n".join(lines),
            parent=self,
        )

    def _remove_selected(self) -> None:
        self.table.remove_row()

    def _mapping(self, *, filenames: bool = False) -> list[BIDSRecording]:
        labels = self.table.dataframe[list(_LABEL_COLUMNS)]
        labels = labels.itertuples(index=False)
        return [
            BIDSRecording(
                (
                    info.source.name[:-7]
                    if info.source.name.lower().endswith(".fif.gz")
                    else info.source.stem
                )
                if filenames
                else str(info.source),
                *(label.strip() for label in row),
            )
            for info, row in zip(self.infos, labels)
        ]

    def _apply_pattern(self) -> None:
        with gui_error():
            original = self._mapping(filenames=True)
            matched, skipped, entities = recordings_from_pattern(
                original, self.pattern.text()
            )
            if "run" in entities:
                matched_names = {recording.name for recording in matched}
                convert_run_labels(
                    matched
                    + [
                        replace(recording)
                        for recording in original
                        if recording.name not in matched_names
                        and recording.run.isdigit()
                    ]
                )
            iterator = iter(matched)
            matched_names = {recording.name for recording in matched}
            for row, recording in enumerate(original):
                if recording.name not in matched_names:
                    continue
                result = next(iterator)
                labels = (result.subject, result.task, result.session, result.run)
                self.table.model.set_row(row, dict(zip(_LABEL_COLUMNS, labels)))
            self.pattern_status.setText(
                f"Matched {len(matched)} recording(s)."
                + (f" Not matched: {', '.join(skipped)}" if skipped else "")
            )

    def _infer_sessions(self) -> None:
        with gui_error():
            recordings = self._mapping()
            if not recordings:
                raise ValueError("Choose recordings first.")
            infos = {str(info.source): info.info for info in self.infos}
            inferred = BackgroundTask.run(
                self,
                infer_bids_sessions,
                recordings=recordings,
                infos=infos,
                title="Inferring sessions",
            )
            self.table.model.set_column(
                "Session", [recording.session for recording in inferred]
            )

    def _import(self) -> None:
        with gui_error():
            destination = self.destination.text().strip()
            if not destination:
                raise ValueError("Choose a BIDS source folder.")
            if not self.infos:
                raise ValueError("Choose at least one original recording.")
            root = Path(destination).expanduser().resolve(strict=True)
            mappings = self._mapping()
            recordings = []
            frequencies = self.table.dataframe["Line Hz"]
            for info, mapping, text in zip(self.infos, mappings, frequencies):
                text = text.strip()
                try:
                    frequency = float(text) if text else None
                except ValueError as error:
                    raise ValueError(
                        f"Line frequency for {info.source.name} must be a number."
                    ) from error
                recordings.append(
                    RecordingImport(
                        info.source,
                        mapping.subject,
                        mapping.task,
                        mapping.session,
                        mapping.run,
                        frequency,
                    )
                )
            subjects = BackgroundTask.run(
                self, existing_subjects, root=root, title="Checking participants"
            )
            shared = sorted(subjects & {recording.subject for recording in recordings})
            if shared and not ask_user(
                "The dataset already contains participant labels "
                f"{', '.join(shared)}. Only continue if these recordings belong "
                "to those same participants.",
                parent=self,
            ):
                return
            written = BackgroundTask.run(
                self,
                convert_recordings,
                recordings=recordings,
                root=root,
                title="Converting recordings to BIDS",
                dialog=True,
                console=True,
            )
            self.ct.bids_root = root
            if self.ct.bids_root != root:
                information_message(
                    f"Recordings were imported to {root}, but the dataset was not selected.",
                    parent=self,
                )
                self.accept()
                return
            selected = self.ct.get("selected_inputs")
            for path in written:
                names = selected.setdefault(path.datatype, [])
                if path.basename not in names:
                    names.append(path.basename)
            self.ct.set("selected_inputs", selected)
            viewer = get_widget("viewer")
            if viewer is not None and viewer.input_node is not None:
                viewer.input_node.input_widget.update_widgets()
                self.ct.refresh_input_outputs()
            self.accept()
