"""FreeSurfer setup of the settings and the dialog to import FreeSurfer subjects."""

from pathlib import Path

from qtpy.QtCore import QSize, Qt, Signal
from qtpy.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes import iswin
from mne_nodes.backend.exception_handling import ExceptionTuple, gui_error
from mne_nodes.backend.freesurfer import (
    FreeSurferCheck,
    check_freesurfer,
    find_freesurfer_subjects,
    import_freesurfer_subjects,
    is_freesurfer_subject,
)
from mne_nodes.backend.settings import Settings
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import get_user_input, warning_message
from mne_nodes.gui.gui_utils import add_close_button, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.misc_widgets import CollapsibleSection

_LINKS = {
    "wsl": "https://learn.microsoft.com/windows/wsl/install",
    "freesurfer": "https://surfer.nmr.mgh.harvard.edu/fswiki/DownloadAndInstall",
    "license": "https://surfer.nmr.mgh.harvard.edu/registration.html",
    "miniforge": "https://conda-forge.org/download/",
    "docs": "https://marsipu.github.io/mne-nodes/user-guide/freesurfer.html"
    "#run-freesurfer-from-mne-nodes",
}


def _installation_steps() -> str:
    """Return the installation steps for this platform as rich text."""
    freesurfer = f'<a href="{_LINKS["freesurfer"]}">FreeSurfer</a>'
    if iswin:
        steps = [
            f'Install <a href="{_LINKS["wsl"]}">WSL</a> with Ubuntu.',
            f"Inside Ubuntu, install {freesurfer} for Linux and its license.",
            (
                f'Inside Ubuntu, install <a href="{_LINKS["miniforge"]}">Miniforge</a> '
                "and create an environment with MNE:<br><code>conda create -n mne "
                "--override-channels -c conda-forge mne-base nibabel</code>"
            ),
        ]
    else:
        steps = [f"Install {freesurfer} and its license."]
    items = "".join(f"<li>{step}</li>" for step in steps)
    return (
        f'<ol style="margin: 0px 0px 0px -20px;">{items}</ol>'
        f'<p><a href="{_LINKS["docs"]}">More about the setup</a></p>'
    )


class FreeSurferSetupWidget(QWidget):
    """Discover FreeSurfer/WSL and explain installation without changing the OS."""

    def __init__(self, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        layout = QVBoxLayout(self)
        steps = QLabel(_installation_steps())
        steps.setWordWrap(True)
        steps.setOpenExternalLinks(True)
        steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.instructions = CollapsibleSection("Installation instructions", steps)
        layout.addWidget(self.instructions)

        form = QFormLayout()
        self.distribution = QLineEdit()
        self.read_settings()
        self.distribution.editingFinished.connect(self._save_distribution)
        self.distribution.setPlaceholderText("Default distribution")
        form.addRow("WSL distribution:", self.distribution)
        if not iswin:
            form.setRowVisible(self.distribution, False)
        self.freesurfer_path = QLineEdit()
        self.python_path = QLineEdit()
        for label, field in (
            ("FreeSurfer:", self.freesurfer_path),
            ("Python with MNE:", self.python_path),
        ):
            field.setReadOnly(True)
            field.setPlaceholderText("Not checked yet")
            form.addRow(label, field)
        layout.addLayout(form)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setOpenExternalLinks(True)
        self.status.hide()
        layout.addWidget(self.status)
        # The output of the shell can be long, so it scrolls.
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFixedHeight(130)
        self.details.hide()
        layout.addWidget(self.details)
        layout.addStretch()
        self.discover_button = QPushButton(icon("search"), "Check FreeSurfer")
        self.discover_button.setToolTip(
            "Search for FreeSurfer and Python and run a short FreeSurfer command, "
            "which needs a valid license. Nothing is installed or changed."
        )
        self.discover_button.clicked.connect(self.discover)
        layout.addWidget(self.discover_button, alignment=Qt.AlignmentFlag.AlignRight)

    def read_settings(self) -> None:
        """Show the saved distribution, which another dialog may have changed."""
        self.distribution.setText(str(self.settings.get("wsl_distribution") or ""))

    def _save_distribution(self) -> None:
        if iswin:
            self.settings.set(
                "wsl_distribution", self.distribution.text().strip() or None
            )

    def _show_result(
        self,
        freesurfer: str = "",
        python: str = "",
        *,
        missing: str = "Not found",
        status: str = "",
        details: str = "",
    ) -> None:
        """Show found paths, or *missing* in empty fields, and a message."""
        for field, path in (
            (self.freesurfer_path, freesurfer),
            (self.python_path, python),
        ):
            field.setPlaceholderText(missing)
            field.setText(path)
            field.setToolTip(path)
        self.status.setText(status)
        self.status.setVisible(bool(status))
        self.details.setPlainText(details)
        self.details.setVisible(bool(details))

    def discover(self) -> None:
        """Check installations in a worker so WSL startup cannot block Qt."""
        self._save_distribution()
        self.discover_button.setEnabled(False)
        self._show_result(missing="Checking...")
        # The dialog of the task also keeps this widget alive until it finished.
        task = BackgroundTask(
            self,
            check_freesurfer,
            distribution=self.settings.get("wsl_distribution"),
            title="Checking FreeSurfer",
            dialog=True,
        )
        task.finished.connect(self._discovered)

    def _discovered(self, result: FreeSurferCheck | ExceptionTuple) -> None:
        self.discover_button.setEnabled(True)
        if isinstance(result, ExceptionTuple):
            self._show_result(
                status="The check failed:", details=str(result[1]).strip()
            )
            self.instructions.set_expanded(True)
            return
        status = "FreeSurfer works. A test command ran successfully."
        if "license" in result.error.lower():
            status = (
                "FreeSurfer was found, but not a valid license. Get a "
                f'<a href="{_LINKS["license"]}">free license</a> and save it as '
                "<code>license.txt</code> in the FreeSurfer folder, or set "
                "<code>FS_LICENSE</code> to its path in the startup file of your "
                "shell."
            )
        elif result.error:
            status = "FreeSurfer was found, but a test command failed:"
        if not result.runtime.python:
            status += " Python functions need a Python with MNE."
        self._show_result(
            result.runtime.fs_path,
            result.runtime.python or "",
            status=status,
            details=result.error,
        )


class FreeSurferImportDialog(QDialog):
    """Select and copy one or multiple existing FreeSurfer reconstructions."""

    subjects_imported = Signal()

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        self.sources: dict[str, Path] = {}
        self.checked: list[str] = []
        self.setWindowTitle("Import FreeSurfer subjects")
        self.resize(fit_to_window(self, preferred=QSize(650, 450)))
        layout = QVBoxLayout(self)
        description = QLabel(
            "Copy existing reconstructions into the FreeSurfer subjects directory of "
            "this dataset. The originals are not changed and existing subjects are "
            "not overwritten."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        choices = QHBoxLayout()
        self.single_button = QPushButton(icon("folder"), "Choose subject folder...")
        self.single_button.clicked.connect(self._choose_subject)
        choices.addWidget(self.single_button)
        self.directory_button = QPushButton(
            icon("browse"), "Choose subjects directory..."
        )
        self.directory_button.clicked.connect(self._choose_directory)
        choices.addWidget(self.directory_button)
        choices.addStretch()
        layout.addLayout(choices)
        self.subjects = CheckList([], checked=self.checked, ui_button_pos="bottom")
        self.subjects.checkedChanged.connect(self._selection_changed)
        layout.addWidget(self.subjects)
        self.status = QLabel("Choose an existing subject or a directory of subjects.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.import_button = QPushButton(icon("import"), "Import selected subjects")
        self.import_button.clicked.connect(self._import)
        self.import_button.setEnabled(False)
        layout.addWidget(self.import_button, alignment=Qt.AlignmentFlag.AlignRight)
        add_close_button(self, layout)

    def _choose_subject(self) -> None:
        self._choose_source(single=True)

    def _choose_directory(self) -> None:
        self._choose_source(single=False)

    def _choose_source(self, *, single: bool) -> None:
        selected = get_user_input(
            "Select a FreeSurfer subject folder"
            if single
            else "Select a FreeSurfer subjects directory",
            "folder",
            cancel_allowed=True,
        )
        if selected is None:
            return
        with gui_error():
            source = Path(selected)
            if single:
                if not is_freesurfer_subject(source):
                    raise ValueError(
                        f"Expected mri, surf and label directories in {source}."
                    )
                sources = [source]
            else:
                sources = find_freesurfer_subjects(source)
            if not sources:
                warning_message(
                    "No subjects with mri, surf and label directories found.",
                    parent=self,
                )
                return
            self.sources = {path.name: path for path in sources}
            self.checked.clear()
            self.checked.extend(self.sources)
            self.subjects.replace_data(list(self.sources))
            self.subjects.content_changed()
            self._selection_changed()
            self.status.setText(f"Source: {source}")

    def _selection_changed(self, _selected=None) -> None:
        self.import_button.setEnabled(bool(self.checked))

    def _import(self) -> None:
        if not self.checked:
            warning_message("Select at least one subject to import.", parent=self)
            return
        with gui_error():
            destination = self.ct.ensure_subjects_dir()
            result = BackgroundTask(
                self,
                import_freesurfer_subjects,
                sources=[self.sources[name] for name in self.checked],
                destination=destination,
                cancelable=True,
                title="Importing FreeSurfer subjects",
            ).wait()
            if isinstance(result, ExceptionTuple):
                self.status.setText(
                    f"Import failed. Completed subjects, if any, remain in {destination}."
                )
                ErrorDialog(result, parent=self).exec()
                self.subjects_imported.emit()
                return
            canceled = "Import canceled. " if len(result) < len(self.checked) else ""
            self.status.setText(
                f"{canceled}Imported {len(result)} of {len(self.checked)} subject(s) into "
                f"{destination}. Originals were not modified."
            )
            if result:
                completed = {path.name for path in result}
                self.checked[:] = [
                    name for name in self.checked if name not in completed
                ]
                self.subjects.content_changed()
                self._selection_changed()
                self.subjects_imported.emit()
