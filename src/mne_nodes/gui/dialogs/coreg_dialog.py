"""Coregistration tab of the FreeSurfer and coregistration dialog."""

from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

import mne
from qtpy.QtCore import Signal
from qtpy.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.coregistration import (
    CoregGroup,
    automatic_coregistration,
    discover_coreg_groups,
    save_group_trans,
    trans_path,
)
from mne_nodes.backend.exception_handling import ExceptionTuple, gui_error
from mne_nodes.backend.template_brain import ParticipantBrains, find_participants
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.freesurfer_dialogs import FreeSurferImportDialog
from mne_nodes.gui.dialogs.template_brain_dialog import TemplateBrainDialog
from mne_nodes.gui.dialogs.user_interaction import ask_user, raise_user_attention
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import MarkList


class CoregWidget(QWidget):
    """Manage transformations for raw recordings with verified shared digitization.

    The containing dialog must stay open while the widget is ``busy``.
    """

    # The available FreeSurfer subjects or their assignments changed
    subjects_changed = Signal()

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        self.groups: dict[str, CoregGroup] = {}
        self._worker = None
        self._manual = None
        self._manual_files = None

        layout = QVBoxLayout(self)
        description = QLabel(
            "Recordings of one subject and session with identical digitization "
            "share a group and its transformation. A check mark means that a "
            "transformation exists, not that its alignment is correct."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        self.group_list = MarkList(title="Digitization groups")
        self.group_list.currentChanged.connect(self._group_changed)
        self.recording_list = MarkList(title="Recordings of the group")
        lists = QHBoxLayout()
        lists.addWidget(self.group_list, 1)
        lists.addWidget(self.recording_list, 1)
        layout.addLayout(lists, 1)
        details = QGridLayout()
        details.setColumnStretch(1, 1)
        details.addWidget(QLabel("FreeSurfer subject:"), 0, 0)
        self.mri_subject = QComboBox()
        self.mri_subject.currentTextChanged.connect(self._subject_changed)
        details.addWidget(self.mri_subject, 0, 1)
        self.import_button = QPushButton(icon("brain"), "Import FreeSurfer subjects...")
        self.import_button.clicked.connect(self._import_subjects)
        details.addWidget(self.import_button, 0, 2)
        self.template_button = QPushButton(icon("subjects"), "Assign template brain...")
        self.template_button.setToolTip(
            "Use fsaverage or another brain for participants, also instead of their own."
        )
        self.template_button.clicked.connect(self._find_participants)
        details.addWidget(self.template_button, 0, 3)
        details.addWidget(QLabel("Transformation:"), 1, 0)
        # A field keeps long paths in one line and lets users copy them.
        self.trans_edit = QLineEdit()
        self.trans_edit.setReadOnly(True)
        details.addWidget(self.trans_edit, 1, 1, 1, 3)
        layout.addLayout(details)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.refresh_button = QPushButton(icon("refresh"), "Refresh")
        self.refresh_button.clicked.connect(self.update_widgets)
        self.auto_button = QPushButton(icon("auto"), "Automatic coregistration")
        self.auto_button.clicked.connect(self._automatic)
        self.manual_button = QPushButton(
            icon("coregistration"), "Manual coregistration / inspect"
        )
        self.manual_button.clicked.connect(self._open_manual)
        for button in (self.refresh_button, self.auto_button, self.manual_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self._update_buttons()

    @property
    def busy(self) -> bool:
        """Whether a worker or the manual window is active."""
        return self._worker is not None or self._manual is not None

    def _import_subjects(self) -> None:
        dialog = FreeSurferImportDialog(self.ct, self)
        dialog.subjects_imported.connect(self.subjects_changed)
        dialog.open()

    def _find_participants(self) -> None:
        with gui_error():
            self.ct.ensure_subjects_dir()
            self._start_worker(
                find_participants,
                self._choose_template,
                title="Looking for participants",
                controller=self.ct,
            )

    def _choose_template(self, participants: list[ParticipantBrains] | None):
        if participants is None:
            return
        if not participants:
            raise_user_attention("No recordings found.", "info", parent=self)
            return
        dialog = TemplateBrainDialog(self.ct, participants, self)
        dialog.assigned.connect(self._template_assigned)
        dialog.open()

    def _template_assigned(self, message: str) -> None:
        self.subjects_changed.emit()
        self.status.setText(message)

    def clear_groups(self) -> None:
        """Forget the recordings, e.g. of the previous dataset."""
        self.groups = {}
        self._refresh_marks()
        self._update_buttons()

    def refresh_subjects(self) -> None:
        """List the available subjects and select the one of the current group."""
        selected = self.mri_subject.currentText()
        self.mri_subject.blockSignals(True)
        self.mri_subject.clear()
        self.mri_subject.addItem("")
        self.mri_subject.addItems(sorted(self.ct.get_datatype_items("subject")))
        self.mri_subject.setCurrentText(selected)
        self.mri_subject.blockSignals(False)
        self._group_changed(self.group_list.get_current())

    def update_widgets(self) -> None:
        """Discover recordings in a worker, without loading raw signal samples."""
        with gui_error():
            self.ct.ensure_bids_root()
            self.ct.ensure_deriv_root()
            subjects_dir = self.ct.ensure_subjects_dir()
            self.mri_subject.blockSignals(True)
            self.mri_subject.clear()
            self.mri_subject.addItem("")
            self.mri_subject.addItems(sorted(self.ct.get_datatype_items("subject")))
            self.mri_subject.blockSignals(False)
            self.status.setText(f"FreeSurfer subjects: {subjects_dir}")
            self._start_worker(
                discover_coreg_groups,
                self._discovered,
                title="Checking coregistration data",
                controller=self.ct,
            )

    def _start_worker(self, function, callback, *, title: str, **kwargs) -> None:
        self._worker = BackgroundTask(
            self, function, title=title, cancelable=True, **kwargs
        )
        self._worker.finished.connect(partial(self._worker_finished, callback))
        self._update_buttons()

    def _worker_finished(self, callback, result) -> None:
        self._worker = None
        if isinstance(result, ExceptionTuple):
            ErrorDialog(result, parent=self).exec()
        else:
            callback(result)
        self._update_buttons()

    def _discovered(self, groups: list[CoregGroup]) -> None:
        self.groups = {}
        for group in groups:
            path = group.recordings[0].bids_path
            session = f"ses-{path.session}" if path.session else "no session"
            label = (
                f"sub-{path.subject} / {session} / digitization {len(self.groups) + 1}"
                f" ({len(group.recordings)} recordings)"
            )
            self.groups[label] = group
        self._refresh_marks()
        if self.groups:
            self.group_list.view.setCurrentIndex(self.group_list.model.index(0, 0))
            self._group_changed(self.group_list.get_current())
        else:
            self.status.setText("No raw recordings found.")

    def _current_group(self) -> CoregGroup | None:
        current = self.group_list.get_current()
        return self.groups.get(current) if current is not None else None

    def _refresh_marks(self) -> None:
        self.group_list.replace_data(
            {
                label: group.warning is None
                and all(
                    r.existing_trans is not None and r.existing_trans.is_file()
                    for r in group.recordings
                )
                for label, group in self.groups.items()
            }
        )
        self._show_group(self._current_group())

    def _show_group(self, group: CoregGroup | None) -> None:
        """Show the recordings and the transformation of a group."""
        recordings = group.recordings if group is not None else []
        self.recording_list.replace_data(
            {
                r.bids_path.basename: r.existing_trans is not None
                and r.existing_trans.is_file()
                for r in recordings
            }
        )
        trans = group.trans if group is not None else None
        path = str(trans) if trans else ""
        self.trans_edit.setText(path)
        self.trans_edit.setToolTip(path)
        # The status explains conflicting transformations.
        missing = group is not None and group.warning is None
        self.trans_edit.setPlaceholderText("No transformation yet" if missing else "")

    def _group_changed(self, current, previous=None) -> None:
        group = self.groups.get(current)
        if group is None:
            return
        self._refresh_marks()
        recording = group.recordings[0]
        saved = self.ct.get("coreg_subjects", {}).get(recording.bids_path.basename)
        subject = recording.bids_path.subject
        # Like Controller.resolve_recording_subject: never replace a missing brain,
        # e.g. a deleted template, unasked.
        candidates = (saved,) if saved else (f"sub-{subject}", subject)
        selected = next(
            (s for s in candidates if self.mri_subject.findText(s) >= 0), ""
        )
        self.mri_subject.setCurrentText(selected)
        self._subject_changed(selected)
        self.status.setText(recording.error or group.warning or "")
        self._update_buttons()

    def _subject_changed(self, subject: str) -> None:
        group = self._current_group()
        if group and subject:
            names = [r.bids_path.basename for r in group.recordings]
            self.ct.assign_subject(names, subject)
        self._update_buttons()

    def _update_buttons(self) -> None:
        available = not self.busy
        group = self._current_group()
        usable = available and group is not None and not group.recordings[0].error
        self.refresh_button.setEnabled(available)
        self.import_button.setEnabled(available)
        self.template_button.setEnabled(available)
        self.group_list.setEnabled(available)
        self.mri_subject.setEnabled(available)
        self.auto_button.setEnabled(bool(usable and self.mri_subject.currentText()))
        self.manual_button.setEnabled(bool(usable and self.mri_subject.currentText()))

    def _confirm_overwrite(self, group: CoregGroup) -> bool:
        root = self.ct.ensure_deriv_root(interactive=False)
        existing = any(trans_path(r.bids_path, root).exists() for r in group.recordings)
        return not existing or bool(
            ask_user(
                "Replace existing recording-specific transformations in this group?",
                parent=self,
            )
        )

    def _automatic(self) -> None:
        group = self._current_group()
        if group is None or not self._confirm_overwrite(group):
            return
        self._start_worker(
            automatic_coregistration,
            self._fit_finished,
            title="Coregistration",
            group=group,
            subject=self.mri_subject.currentText(),
            subjects_dir=self.ct.ensure_subjects_dir(interactive=False),
            deriv_root=self.ct.ensure_deriv_root(interactive=False),
            overwrite=True,
        )

    def _fit_finished(self, message: str) -> None:
        self._refresh_marks()
        self.status.setText(message)
        self.ct.refresh_input_outputs()

    def _open_manual(self) -> None:
        group = self._current_group()
        if group is None:
            return
        with gui_error():
            files = TemporaryDirectory(prefix="mne-nodes-coreg-")
            self._manual_files = files
            try:
                # An info FIF preserves BIDS electrode sidecars for non-FIF inputs.
                info_path = Path(files.name) / "recording-info.fif"
                mne.io.write_info(info_path, group.info)
                mne.viz.set_3d_backend("pyvistaqt")
                ui = mne.gui.coregistration(
                    inst=str(info_path),
                    subject=self.mri_subject.currentText(),
                    subjects_dir=self.ct.ensure_subjects_dir(interactive=False),
                    trans=group.trans,
                    show=False,
                    block=False,
                )
                self._manual = ui
                self._route_manual_save(ui, group)
                ui._renderer._window.signal_close.connect(self._manual_closed)
                ui._renderer.show()
            except Exception:
                if self._manual is not None:
                    self._manual.close()
                    self._manual = None
                files.cleanup()
                self._manual_files = None
                raise
            self._update_buttons()

    def _route_manual_save(self, ui, group: CoregGroup) -> None:
        """Replace only this Qt instance's file-picker callback, not MNE globals."""
        button = ui._widgets["save_trans"]._widget
        if not isinstance(button, QPushButton):
            raise TypeError("This MNE version does not expose a Qt save button.")
        button.clicked.disconnect()
        button.clicked.connect(partial(self._save_manual, ui, group))
        button.setText("Save to derivatives")

        def lock_sources(_change=None):
            for name in (
                "subjects_dir",
                "subjects_dir_field",
                "subject",
                "info_file",
                "info_file_field",
                "scaling_mode",
            ):
                ui._widgets[name].set_enabled(False)

        # MNE re-enables input and scaling controls when locking MRI fiducials.
        ui.observe(lock_sources, names="_lock_fids")
        lock_sources()

    def _save_manual(self, ui, group: CoregGroup) -> None:
        with gui_error():
            if not self._confirm_overwrite(group):
                return
            paths = save_group_trans(
                group,
                ui.coreg.trans,
                self.ct.ensure_deriv_root(interactive=False),
                overwrite=True,
            )
            ui._trans_modified = False
            ui._display_message(f"Saved {len(paths)} transformations to derivatives.")
            self._fit_finished(f"Saved {len(paths)} transformations to derivatives.")

    def _manual_closed(self) -> None:
        self._manual = None
        if self._manual_files is not None:
            self._manual_files.cleanup()
            self._manual_files = None
        self._update_buttons()
