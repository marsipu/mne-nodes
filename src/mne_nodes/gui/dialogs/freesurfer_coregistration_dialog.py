"""Dialog for FreeSurfer reconstructions and coregistration."""

import subprocess
from typing import ClassVar

from qtpy.QtCore import QSize, Signal
from qtpy.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.freesurfer import delete_freesurfer_subjects, start_freeview
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs.coreg_dialog import CoregWidget
from mne_nodes.gui.dialogs.freesurfer_dialogs import FreeSurferImportDialog
from mne_nodes.gui.dialogs.user_interaction import ask_user, warning_message
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import SimpleList
from mne_nodes.gui.widgets.misc_widgets import LinkLabel


class ReconstructionsWidget(QWidget):
    """Show, import and delete the available FreeSurfer subjects."""

    subjects_changed = Signal()
    folders_requested = Signal()
    delete_requested = Signal()
    # Keep the processes of FreeView, whose windows stay open without the dialog
    processes: ClassVar[list[subprocess.Popen]] = []

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        layout = QVBoxLayout(self)
        self.subjects = SimpleList(
            [], extended_selection=True, title="Available subjects"
        )
        self.subjects.view.doubleClicked.connect(self.open_freeview)
        layout.addWidget(self.subjects, 1)
        self.location = LinkLabel(
            "Are they in another folder?", "Choose it in the dataset folders"
        )
        self.location.clicked.connect(self.folders_requested)
        layout.addWidget(self.location)
        self.empty = QLabel(
            "No reconstructions found. Import them, choose the folder containing them "
            "or create them with the FreeSurfer nodes."
        )
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        self.import_button = QPushButton(icon("brain"), "Import FreeSurfer subjects...")
        self.import_button.clicked.connect(self._import_subjects)
        self.freeview_button = QPushButton(icon("overview"), "Open in FreeView")
        self.freeview_button.setToolTip(
            "Show the T1 image with the white (yellow) and pial (red) surfaces, the BEM "
            "surfaces and the segmentation (hidden) of the selected subject, if they "
            "exist."
        )
        self.freeview_button.clicked.connect(self.open_freeview)
        self.delete_button = QPushButton(icon("delete"), "Delete selected...")
        self.delete_button.clicked.connect(self.delete_requested)
        buttons = QHBoxLayout()
        buttons.addWidget(self.import_button)
        buttons.addWidget(self.freeview_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.refresh_subjects()

    def _import_subjects(self) -> None:
        dialog = FreeSurferImportDialog(self.ct, self)
        dialog.subjects_imported.connect(self.subjects_changed)
        dialog.open()

    def delete_selected(self) -> None:
        """Delete the selected subjects after a confirmation."""
        subjects = self.subjects.get_selected()
        subjects_dir = self.ct.subjects_dir
        if not subjects or subjects_dir is None:
            return
        prompt = (
            f"Delete {len(subjects)} FreeSurfer subject(s) from {subjects_dir}? This "
            "deletes all their files, including BEM surfaces, and cannot be undone."
            f"\n\n{', '.join(subjects)}\n\nRecordings using them need another brain "
            "for source analysis. Transformations and pipeline results are kept."
        )
        if not subjects_dir.resolve().is_relative_to(self.ct.bids_root.resolve()):
            prompt += (
                "\n\nThis folder is outside of the dataset, so other datasets may "
                "use these subjects too."
            )
        if not ask_user(prompt, cancel_allowed=False, parent=self):
            return
        try:
            BackgroundTask.run(
                self,
                delete_freesurfer_subjects,
                title="Deleting FreeSurfer subjects",
                dialog=True,
                subjects=subjects,
                subjects_dir=subjects_dir,
            )
        except OSError as error:
            warning_message(
                "Not all subjects could be deleted. Close programs using their files, "
                f"e.g. FreeView, and try again.\n\n{error}",
                parent=self,
            )
        self.subjects_changed.emit()

    def open_freeview(self) -> None:
        """Open the selected subject, reporting problems of the setup as a warning."""
        # Not the current one, which is unset until a subject is clicked.
        selected = self.subjects.get_selected()
        if not selected:
            return
        subject = selected[0]
        try:
            process = BackgroundTask.run(
                self,
                start_freeview,
                title=f"Opening {subject} in FreeView",
                subject=subject,
                subjects_dir=self.ct.subjects_dir,
                distribution=self.ct.settings.get("wsl_distribution"),
            )
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            warning_message(
                f"{error}\n\nCheck the installation in Settings > FreeSurfer.",
                parent=self,
            )
            return
        self.processes[:] = [p for p in self.processes if p.poll() is None]
        self.processes.append(process)

    def refresh_subjects(self) -> None:
        """Show the subjects in the subjects directory."""
        self.location.setToolTip(str(self.ct.subjects_dir or ""))
        subjects = self.ct.get_datatype_items("subject")
        self.subjects.replace_data(subjects)
        self.subjects.select(subjects[:1])
        self.freeview_button.setEnabled(bool(subjects))
        self.delete_button.setEnabled(bool(subjects))
        self.empty.setVisible(not subjects)
        self.import_button.setEnabled(self.ct.bids_root is not None)


class FreeSurferDialog(BaseDialog):
    """Manage everything needed for source analysis in tabs.

    Parameters
    ----------
    controller : Controller
        The controller of the dataset.
    parent : QWidget | None
        Parent widget.
    tab : str
        The tab to open, a key of ``tab_widgets``.
    """

    # The available FreeSurfer subjects or their assignments changed
    subjects_changed = Signal()
    # The FreeSurfer setup belongs to the device, so it is in the settings
    setup_requested = Signal()
    # The folders are chosen in the dialog of the dataset folders
    folders_requested = Signal()

    def __init__(self, controller, parent=None, tab: str = "reconstructions") -> None:
        super().__init__(parent)
        self.setWindowTitle("FreeSurfer and coregistration")
        self._recordings_read = False
        self.reconstructions = ReconstructionsWidget(controller)
        self.coregistration = CoregWidget(controller)
        self.tab_widgets = {
            "reconstructions": self.reconstructions,
            "coregistration": self.coregistration,
        }
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.reconstructions, icon("brain"), "Reconstructions")
        self.tabs.addTab(self.coregistration, icon("coregistration"), "Coregistration")
        self.tabs.setCurrentWidget(self.tab_widgets[tab])
        layout.addWidget(self.tabs)
        setup = LinkLabel(
            "Creating reconstructions needs FreeSurfer.",
            "Set up FreeSurfer in the settings",
        )
        setup.clicked.connect(self.setup_requested)
        layout.addWidget(setup)
        self.tabs.currentChanged.connect(self._read_recordings)
        self.reconstructions.folders_requested.connect(self._request_folders)
        self.reconstructions.delete_requested.connect(self._delete_subjects)
        for widget in (self.reconstructions, self.coregistration):
            widget.subjects_changed.connect(self._refresh_subjects)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Leave space for the lists."""
        return super().sizeHint().expandedTo(QSize(900, 650))

    def open(self) -> None:
        """Open the dialog and read the recordings if its tab needs them."""
        super().open()
        self._read_recordings()

    def _read_recordings(self, _index: int = 0) -> None:
        """Read the headers of all recordings when they are first needed."""
        if self._recordings_read or (
            self.tabs.currentWidget() is not self.coregistration
        ):
            return
        self._recordings_read = True
        self.coregistration.update_widgets()

    def _request_folders(self) -> None:
        # A running coregistration saves to the current folders.
        if self.coregistration.busy:
            warning_message("Close the coregistration operation first.", parent=self)
        else:
            self.folders_requested.emit()

    def _delete_subjects(self) -> None:
        # A running coregistration reads the files of its subject.
        if self.coregistration.busy:
            warning_message("Close the coregistration operation first.", parent=self)
        else:
            self.reconstructions.delete_selected()

    def reload(self) -> None:
        """Read everything again, since the folders or the dataset changed."""
        # Otherwise, recordings of the previous dataset get a subject in the new one.
        self.coregistration.clear_groups()
        self._refresh_subjects()
        self._recordings_read = False
        self._read_recordings()

    def _refresh_subjects(self) -> None:
        self.reconstructions.refresh_subjects()
        self.coregistration.refresh_subjects()
        self.subjects_changed.emit()

    def reject(self) -> None:
        """Apply the running-operation close guard to Escape."""
        self.close()

    def closeEvent(self, event) -> None:
        """Keep worker and manual-GUI resources alive until their operations finish."""
        if self.coregistration.busy:
            warning_message("Close the coregistration operation first.", parent=self)
            event.ignore()
        else:
            event.accept()
