"""Dialog to choose the folders of the BIDS dataset."""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from qtpy.QtCore import QSize, Signal
from qtpy.QtWidgets import (
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.exception_handling import SetupCanceled, get_exception_tuple
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import get_user_input
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon

# Property of the controller -> title and default inside the dataset
FOLDERS = {
    "bids_root": ("BIDS dataset", None),
    "deriv_root": ("Results (derivatives)", Path("derivatives", "mne-nodes")),
    "code_root": ("Settings and code", Path("code", "mne-nodes")),
    "subjects_dir": ("FreeSurfer subjects", Path("derivatives", "freesurfer")),
}


class FolderRows(QWidget):
    """Show folders of the dataset with buttons to change them immediately.

    Parameters
    ----------
    controller : Controller
        The controller holding the folders.
    folders : tuple of str
        The folders to show, keys of ``FOLDERS``.
    choose_bids_root : callable | None
        Lets the user choose another dataset, required to show ``bids_root``.
    parent : QWidget | None
        Parent widget.
    """

    # Emits the key of the changed folder. The BIDS root changes by itself.
    folder_changed = Signal(str)

    def __init__(
        self,
        controller,
        folders: tuple[str, ...],
        choose_bids_root: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ct = controller
        self._choose_bids_root = choose_bids_root
        self.edits: dict[str, QLineEdit] = {}
        self._buttons: list[QPushButton] = []
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setColumnStretch(1, 1)
        for row, key in enumerate(folders):
            title, default = FOLDERS[key]
            layout.addWidget(QLabel(f"{title}:"), row, 0)
            # A field keeps long paths in one line and lets users copy them.
            edit = QLineEdit()
            edit.setReadOnly(True)
            edit.setPlaceholderText("Not selected")
            self.edits[key] = edit
            layout.addWidget(edit, row, 1)
            choose = QPushButton(icon("folder"), "Choose...")
            choose.setAutoDefault(False)
            choose.clicked.connect(partial(self.choose, key))
            layout.addWidget(choose, row, 2)
            if default is not None:
                reset = QPushButton(icon("reset"), "Default location")
                reset.setAutoDefault(False)
                reset.setToolTip(f"Use {default} in the BIDS dataset.")
                reset.clicked.connect(partial(self.set_folder, key, None))
                layout.addWidget(reset, row, 3)
                self._buttons += [choose, reset]
        self.missing = QLabel()
        self.missing.setWordWrap(True)
        layout.addWidget(self.missing, len(folders), 0, 1, -1)
        self.refresh()

    def _path(self, key: str) -> Path | None:
        """Return the used folder, also if it is missing or not created yet."""
        path = getattr(self.ct, key) or self.ct.settings.get(key)
        default = FOLDERS[key][1]
        if path is None and default is not None and self.ct.bids_root is not None:
            path = self.ct.bids_root / default
        return None if path is None else Path(path)

    def refresh(self) -> None:
        """Show the current folders."""
        missing = []
        root = self.ct.bids_root
        for key, edit in self.edits.items():
            path = self._path(key)
            edit.setText("" if path is None else str(path))
            edit.setToolTip(edit.text())
            # The ends of long paths differ, so show them.
            edit.setCursorPosition(len(edit.text()))
            title, default = FOLDERS[key]
            # Defaults are created when they are needed.
            is_default = root is not None and default and path == root / default
            checked = path is not None and (root is not None or key == "bids_root")
            if checked and not is_default and not path.is_dir():
                missing.append(title)
        self.missing.setText(f"Folder not found: {', '.join(missing)}")
        self.missing.setVisible(bool(missing))
        for button in self._buttons:
            button.setEnabled(root is not None)

    def choose(self, key: str, _checked: bool = False) -> None:
        """Let the user choose a folder."""
        if key == "bids_root":
            self._choose_bids_root()
            self.refresh()
            return
        folder = get_user_input(
            f"Select a folder: {FOLDERS[key][0]}",
            "folder",
            parent=self,
            cancel_allowed=True,
        )
        if folder is not None:
            self.set_folder(key, folder)

    def set_folder(self, key: str, folder: Path | None, _checked: bool = False) -> None:
        """Use another folder, or the default inside the dataset with None."""
        try:
            setattr(self.ct, key, folder)
        except SetupCanceled:
            # The previous folder is kept.
            pass
        except (OSError, ValueError, RuntimeError):
            title = f"Could not change the folder: {FOLDERS[key][0]}"
            ErrorDialog(get_exception_tuple(), self, title).open()
        else:
            self.folder_changed.emit(key)
        self.refresh()


class DatasetFoldersDialog(BaseDialog):
    """Show and change all folders of the dataset, also if setup is incomplete."""

    folder_changed = Signal(str)

    def __init__(
        self, controller, choose_bids_root: Callable[[], None], parent=None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dataset folders")
        layout = QVBoxLayout(self)
        description = QLabel(
            "Changes apply immediately. Existing files are not moved. If the chosen "
            "folder for settings and code already contains settings of the dataset, "
            "they are used. Otherwise, the current settings are saved there."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        self.rows = FolderRows(controller, tuple(FOLDERS), choose_bids_root, self)
        self.rows.folder_changed.connect(self.folder_changed)
        layout.addWidget(self.rows)
        layout.addStretch()
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Leave space for long paths."""
        return super().sizeHint().expandedTo(QSize(850, 0))
