"""Dialog to choose how to export the pipeline code."""

from qtpy.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon

# The kinds of export: label, icon and what it is for
EXPORT_FORMATS = {
    "script": (
        "Python script (.py)",
        "export_python",
        "Run the pipeline without the application, with provenance.",
    ),
    "notebook": (
        "Jupyter notebook (.ipynb)",
        "export_notebook",
        "Run it step by step, one cell per node and item.",
    ),
    "standalone": (
        "Standalone Python script (.py)",
        "export_standalone",
        (
            "Run it with MNE-Python and the plugins only, without mne-nodes. "
            "Results have no provenance and are saved to their own folder."
        ),
    ),
    "project": (
        "Project (.zip)",
        "export_project",
        "Pass on the code, pipeline, dependencies and local plugins.",
    ),
}


class ExportDialog(QDialog):
    """Choose the format of a pipeline export and its options.

    After acceptance, ``export_format`` is a key of ``EXPORT_FORMATS``,
    ``comments`` tells whether the code of each node starts with a comment and
    ``reproducible`` whether a project locks the versions of all packages.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Export Pipeline")
        layout = QVBoxLayout(self)
        formats = QGroupBox("Export as")
        formats_layout = QVBoxLayout(formats)
        self._formats = QButtonGroup(self)
        self._buttons: dict[str, QRadioButton] = {}
        for key, (label, icon_name, description) in EXPORT_FORMATS.items():
            button = QRadioButton(label)
            button.setIcon(icon(icon_name))
            button.setChecked(not self._buttons)
            self._formats.addButton(button)
            self._buttons[key] = button
            formats_layout.addWidget(button)
            hint = QLabel(description)
            hint.setWordWrap(True)
            hint.setIndent(24)
            formats_layout.addWidget(hint)
        layout.addWidget(formats)

        options = QGroupBox("Options")
        options_layout = QVBoxLayout(options)
        self.comments_check = QCheckBox("Comment the code of each node")
        self.comments_check.setToolTip(
            "Start the code of each node with its name and description."
        )
        self.comments_check.setChecked(True)
        options_layout.addWidget(self.comments_check)
        self.lock_check = QCheckBox("Lock all package versions (reproducible)")
        self.lock_check.setToolTip(
            "Pin the exact version of every Python package of a project, so it "
            "installs the same environment later. Needs uv and an internet "
            "connection."
        )
        options_layout.addWidget(self.lock_check)
        layout.addWidget(options)
        self._buttons["project"].toggled.connect(self.lock_check.setEnabled)
        self.lock_check.setEnabled(False)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        export_button = buttons.addButton(
            "Export...", QDialogButtonBox.ButtonRole.AcceptRole
        )
        export_button.setIcon(icon("export"))
        export_button.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    @property
    def export_format(self) -> str:
        """The chosen format, a key of ``EXPORT_FORMATS``."""
        return next(key for key, b in self._buttons.items() if b.isChecked())

    @export_format.setter
    def export_format(self, key: str) -> None:
        self._buttons[key].setChecked(True)

    @property
    def comments(self) -> bool:
        """Whether the code of each node starts with a comment."""
        return self.comments_check.isChecked()

    @property
    def reproducible(self) -> bool:
        """Whether a project locks the versions of all packages."""
        return self.export_format == "project" and self.lock_check.isChecked()
