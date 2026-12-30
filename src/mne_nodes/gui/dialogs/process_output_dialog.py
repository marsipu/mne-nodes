"""Output of one of the processes of a parallel run, shown while it runs."""

from qtpy.QtCore import QSize
from qtpy.QtWidgets import QVBoxLayout, QWidget

from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.widget_registry import dialog_parent


class ProcessOutputDialog(BaseDialog):
    """Show the console of a process, which goes on while the dialog is closed."""

    def __init__(self, process: int, console: QWidget, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.process = process
        self.console = console
        self.setWindowTitle(f"Process {process}")
        QVBoxLayout(self).addWidget(console)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def set_item(self, name: str) -> None:
        """Show which recording is processed."""
        self.setWindowTitle(f"Process {self.process}: {name}")

    def sizeHint(self) -> QSize:
        """Prefer showing whole lines of output."""
        return super().sizeHint().expandedTo(QSize(800, 500))
