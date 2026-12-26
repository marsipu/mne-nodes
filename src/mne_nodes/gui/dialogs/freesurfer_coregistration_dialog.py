"""Dialog for FreeSurfer reconstructions and coregistration."""

from qtpy.QtCore import QSize, Signal
from qtpy.QtWidgets import QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget

from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs.coreg_dialog import CoregWidget
from mne_nodes.gui.dialogs.dataset_folders_dialog import FolderRows
from mne_nodes.gui.dialogs.freesurfer_dialogs import FreeSurferImportDialog
from mne_nodes.gui.dialogs.user_interaction import warning_message
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import SimpleList


class ReconstructionsWidget(QWidget):
    """Show the available FreeSurfer subjects and where they are."""

    subjects_changed = Signal()

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        layout = QVBoxLayout(self)
        self.folder = FolderRows(controller, ("subjects_dir",), parent=self)
        layout.addWidget(self.folder)
        self.subjects = SimpleList([], title="Available subjects")
        layout.addWidget(self.subjects, 1)
        self.empty = QLabel(
            "No reconstructions found. Import them, choose the folder containing them "
            "or create them with the FreeSurfer nodes."
        )
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        self.import_button = QPushButton(icon("brain"), "Import FreeSurfer subjects...")
        self.import_button.clicked.connect(self._import_subjects)
        layout.addWidget(self.import_button)
        self.refresh_subjects()

    def _import_subjects(self) -> None:
        dialog = FreeSurferImportDialog(self.ct, self)
        dialog.subjects_imported.connect(self.subjects_changed)
        dialog.open()

    def refresh_subjects(self) -> None:
        """Show the subjects directory and the subjects in it."""
        self.folder.refresh()
        subjects = self.ct.get_datatype_items("subject")
        self.subjects.replace_data(subjects)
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

    folder_changed = Signal(str)
    # The available FreeSurfer subjects or their assignments changed
    subjects_changed = Signal()
    # The FreeSurfer setup belongs to the device, so it is in the settings
    setup_requested = Signal()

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
        setup = QLabel(
            'Creating reconstructions needs FreeSurfer. <a href="#">Set up '
            "FreeSurfer in the settings</a>"
        )
        setup.setWordWrap(True)
        setup.linkActivated.connect(lambda _link: self.setup_requested.emit())
        layout.addWidget(setup)
        self.tabs.currentChanged.connect(self._read_recordings)
        self.reconstructions.folder.folder_changed.connect(self._folder_changed)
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

    def _folder_changed(self, key: str) -> None:
        self._refresh_subjects()
        self.folder_changed.emit(key)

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
