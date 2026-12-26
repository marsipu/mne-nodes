"""Dialog to view, import and manage the recordings of the dataset."""

from pathlib import Path

from qtpy.QtCore import QSize, QTimer, Signal
from qtpy.QtWidgets import QTabWidget, QVBoxLayout

from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs.data_overview_dialog import DataOverviewWidget
from mne_nodes.gui.dialogs.example_dataset_dialog import ExampleDatasetWidget
from mne_nodes.gui.dialogs.recording_editor_dialog import RecordingEditorWidget
from mne_nodes.gui.dialogs.recording_import_dialog import RecordingImportWidget
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_registry import dialog_parent


class RecordingsDialog(BaseDialog):
    """View, import, relabel and remove recordings, or add an example dataset.

    Parameters
    ----------
    controller : Controller
        The controller of the dataset.
    parent : QWidget | None
        Parent widget.
    tab : str | None
        The tab to open, a key of ``tab_widgets``. Without it, the overview opens
        if a dataset is selected, otherwise the import.
    """

    # Recordings were imported or an example dataset was selected
    dataset_changed = Signal()

    def __init__(self, controller, parent=None, tab: str | None = None) -> None:
        super().__init__(dialog_parent(parent))
        self.setWindowTitle("Recordings")
        self.overview = DataOverviewWidget(controller)
        self.importer = RecordingImportWidget(controller)
        self.editor = RecordingEditorWidget(controller)
        self.examples = ExampleDatasetWidget(controller)
        self.tab_widgets = {
            "overview": self.overview,
            "import": self.importer,
            "manage": self.editor,
            "examples": self.examples,
        }
        # Tabs whose recordings have to be read when they are shown
        self._outdated = {self.overview, self.editor}
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.overview, icon("overview"), "Overview")
        self.tabs.addTab(self.importer, icon("import"), "Import")
        self.tabs.addTab(self.editor, icon("manage"), "Relabel or remove")
        self.tabs.addTab(self.examples, icon("sample"), "Example datasets")
        if tab is None:
            tab = "import" if controller.bids_root is None else "overview"
        self.tabs.setCurrentWidget(self.tab_widgets[tab])
        layout.addWidget(self.tabs)
        self.tabs.currentChanged.connect(self._read_recordings)
        self.editor.recordings_changed.connect(
            lambda: self._outdated.add(self.overview)
        )
        self.importer.imported.connect(self._finish)
        self.examples.dataset_added.connect(self._finish)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Leave space for the tables."""
        return super().sizeHint().expandedTo(QSize(1000, 650))

    def open(self, sources: list[Path] | None = None) -> None:
        """Open the dialog, reading what its tab shows, and add *sources*."""
        super().open()
        if sources:
            # Return first, since reading the recordings can take a while.
            QTimer.singleShot(0, self, lambda: self.importer.add_sources(sources))
        self._read_recordings()

    def _read_recordings(self, _index: int = 0) -> None:
        """Read the recordings only when their tab is shown and they changed."""
        widget = self.tabs.currentWidget()
        if widget not in self._outdated:
            return
        self._outdated.remove(widget)
        if widget is self.editor:
            self.editor.reload()
        else:
            self.overview.update_widgets()

    def _finish(self) -> None:
        """Close after the dataset changed, unless label edits should be kept."""
        self._outdated |= {self.overview, self.editor}
        self.dataset_changed.emit()
        self.close()

    def reject(self) -> None:
        """Ask before unapplied label edits are discarded, also with Escape."""
        self.close()

    def closeEvent(self, event) -> None:
        """Ask before unapplied label edits are discarded."""
        if self.editor.confirm_discard():
            event.accept()
        else:
            event.ignore()
