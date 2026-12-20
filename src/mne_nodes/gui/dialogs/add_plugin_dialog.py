"""Dialog to add a plugin from a folder or a GitHub repository."""

import sys
from pathlib import Path
from urllib.parse import urlsplit

from qtpy.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.plugin_package import find_plugin_config
from mne_nodes.gui.dialogs.user_interaction import get_user_input, raise_user_attention
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon


class AddPluginDialog(QDialog):
    """Choose a plugin folder or a GitHub repository to add.

    After acceptance, either ``config_path`` or ``repository_url`` is set.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Add Plugin")
        self.config_path: Path | None = None
        self.repository_url: str | None = None
        layout = QVBoxLayout(self)
        grid = QGridLayout()
        layout.addLayout(grid)

        self.folder_choice = QRadioButton("Plugin folder")
        self.folder_choice.setChecked(True)
        grid.addWidget(self.folder_choice, 0, 0, 1, 2)
        self.config_edit = QLineEdit()
        self.config_edit.setPlaceholderText("The folder of the plugin")
        grid.addWidget(self.config_edit, 1, 0)
        self.browse_button = QPushButton(icon("browse"), "Browse...")
        self.browse_button.clicked.connect(self._browse)
        grid.addWidget(self.browse_button, 1, 1)

        self.github_choice = QRadioButton("GitHub repository")
        grid.addWidget(self.github_choice, 2, 0, 1, 2)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://github.com/owner/plugin")
        grid.addWidget(self.url_edit, 3, 0, 1, 2)
        if getattr(sys, "frozen", False):
            note = (
                "The standalone application cannot install plugins from GitHub. "
                "Download the plugin folder instead."
            )
            self.github_choice.setEnabled(False)
        else:
            note = (
                "A plugin from GitHub is installed into the Python environment and "
                "added automatically."
            )
        note_label = QLabel(note)
        note_label.setWordWrap(True)
        grid.addWidget(note_label, 4, 0, 1, 2)

        self.folder_choice.toggled.connect(self._choice_changed)
        self._choice_changed(True)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def _choice_changed(self, folder: bool) -> None:
        self.config_edit.setEnabled(folder)
        self.browse_button.setEnabled(folder)
        self.url_edit.setEnabled(not folder)

    def _browse(self) -> None:
        path = get_user_input(
            "Select the plugin folder.", input_type="folder", parent=self
        )
        if path is not None:
            self.config_edit.setText(str(path))

    def accept(self) -> None:
        """Keep the dialog open until a valid source is given."""
        if self.folder_choice.isChecked():
            text = self.config_edit.text().strip()
            try:
                if not text:
                    raise FileNotFoundError("Select the folder of the plugin.")
                self.config_path = find_plugin_config(Path(text))
            except (OSError, ValueError) as error:
                raise_user_attention(str(error), parent=self)
                return
        else:
            url = self.url_edit.text().strip()
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise_user_attention(
                    "Enter the URL of the repository, e.g. "
                    "https://github.com/owner/plugin.",
                    parent=self,
                )
                return
            self.repository_url = url
        super().accept()
