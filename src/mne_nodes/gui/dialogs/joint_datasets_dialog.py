"""Dialog with the settings of nodes using several datasets together."""

from pathlib import Path

from qtpy.QtCore import QSize, Signal
from qtpy.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs.user_interaction import get_user_input, raise_user_attention
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon


class JointDatasetsDialog(BaseDialog):
    """Choose the results folder and whether the datasets have the same participants.

    Parameters
    ----------
    controller : JointController
        The controller of the nodes using the datasets together.
    parent : QWidget | None
        Parent widget.
    """

    # A setting changed, which applies immediately.
    changed = Signal()

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ct = controller
        self.setWindowTitle("Datasets together")
        layout = QVBoxLayout(self)
        names = ", ".join(controller.labels.values())
        description = QLabel(
            f"Some nodes use the data of several datasets together: {names}. Their "
            "results are saved in a folder of their own, which none of the datasets "
            "uses. Existing files are not moved if you change it."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        row = QHBoxLayout()
        row.addWidget(QLabel("Results folder:"))
        self.folder_edit = QLineEdit()
        self.folder_edit.setReadOnly(True)
        self.folder_edit.setPlaceholderText("Not selected")
        row.addWidget(self.folder_edit, 1)
        choose = QPushButton(icon("folder"), "Choose...")
        choose.setAutoDefault(False)
        choose.clicked.connect(self._choose_folder)
        row.addWidget(choose)
        layout.addLayout(row)
        self.same_checkbox = QCheckBox("The datasets have the same participants")
        self.same_checkbox.setChecked(controller.same_participants)
        self.same_checkbox.toggled.connect(self._same_changed)
        layout.addWidget(self.same_checkbox)
        explanation = QLabel(
            "Then, sub-01 is the same person in all datasets, and nodes can also use "
            "their recordings together per participant or recording. Otherwise, "
            "participants with the same label are different people."
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        layout.addStretch()
        self._show_folder()
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Leave space for long paths."""
        return super().sizeHint().expandedTo(QSize(650, 0))

    def _show_folder(self) -> None:
        root = self.ct.deriv_root
        self.folder_edit.setText("" if root is None else str(root))
        self.folder_edit.setToolTip(self.folder_edit.text())

    def _choose_folder(self) -> None:
        folder = get_user_input(
            "Select a folder for the results of all datasets",
            "folder",
            parent=self,
            cancel_allowed=True,
        )
        if folder is not None:
            self.set_folder(Path(folder))

    def set_folder(self, folder: Path) -> None:
        """Save the results in a folder, unless a dataset uses it."""
        problem = self.ct.root_problem(folder)
        if problem is not None:
            raise_user_attention(problem, message_type="warning", parent=self)
            return
        self.ct.deriv_root = folder
        self._show_folder()
        self.changed.emit()

    def _same_changed(self, same: bool) -> None:
        self.ct.set_same_participants(same)
        self.changed.emit()
