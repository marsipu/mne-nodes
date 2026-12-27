"""Dialogs for FreeSurfer setup and subject import."""

import subprocess
from pathlib import Path
from typing import ClassVar

from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from mne_nodes import iswin
from mne_nodes.backend.exception_handling import ExceptionTuple, gui_error
from mne_nodes.backend.execution import Worker
from mne_nodes.backend.freesurfer import (
    FreeSurferRuntime,
    find_freesurfer_subjects,
    import_freesurfer_subjects,
    is_freesurfer_subject,
    start_freeview,
)
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import get_user_input, warning_message
from mne_nodes.gui.gui_utils import add_close_button, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList, SimpleList

_LINKS = {
    "wsl": "https://learn.microsoft.com/windows/wsl/install",
    "freesurfer": "https://surfer.nmr.mgh.harvard.edu/fswiki/DownloadAndInstall",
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


class FreeSurferSetupDialog(QDialog):
    """Discover FreeSurfer/WSL and explain installation without changing the OS."""

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        self.setWindowTitle("FreeSurfer setup")
        layout = QVBoxLayout(self)
        install_title = QLabel("Installation")
        install_title.setObjectName("sectionTitle")
        layout.addWidget(install_title)
        steps = QLabel(_installation_steps())
        steps.setWordWrap(True)
        steps.setOpenExternalLinks(True)
        steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        layout.addWidget(steps)

        check_title = QLabel("Check")
        check_title.setObjectName("sectionTitle")
        layout.addWidget(check_title)
        form = QFormLayout()
        self.distribution = QLineEdit(
            str(controller.settings.get("wsl_distribution") or "")
        )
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
        self.status.hide()
        layout.addWidget(self.status)
        # The output of the shell can be long, so it scrolls.
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFixedHeight(130)
        self.details.hide()
        layout.addWidget(self.details)
        layout.addStretch()
        self.discover_button = QPushButton(icon("search"), "Discover")
        self.discover_button.setToolTip(
            "Search for FreeSurfer and Python. Nothing is installed or changed."
        )
        self.discover_button.clicked.connect(self.discover)
        layout.addWidget(self.discover_button, alignment=Qt.AlignmentFlag.AlignRight)
        add_close_button(self, layout)
        self.resize(620, self.sizeHint().height())

    def _show_result(self, freesurfer: str, python: str, missing: str, status: str):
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
        self.details.hide()

    def discover(self) -> None:
        """Check installations in a worker so WSL startup cannot block Qt."""
        if iswin:
            self.ct.settings.set(
                "wsl_distribution", self.distribution.text().strip() or None
            )
        self.discover_button.setEnabled(False)
        self._show_result("", "", "Checking...", "")
        self.worker = Worker(self.ct.freesurfer_runtime)
        self.worker.signals.finished.connect(self._discovered)
        self.worker.signals.error.connect(self._discovery_error)
        self.worker.start()

    def _discovered(self, runtime: FreeSurferRuntime) -> None:
        self.discover_button.setEnabled(True)
        status = "FreeSurfer also needs a valid license, which is not checked here."
        if not runtime.python:
            status = f"Python functions need a Python with MNE. {status}"
        self._show_result(runtime.fs_path, runtime.python or "", "Not found", status)

    def _discovery_error(self, error: ExceptionTuple) -> None:
        self.discover_button.setEnabled(True)
        self._show_result("", "", "Not found", "The check failed:")
        self.details.setPlainText(str(error[1]).strip())
        self.details.show()
        height = self.layout().totalHeightForWidth(self.width())
        self.resize(self.width(), max(self.height(), height))


class FreeViewDialog(BaseDialog):
    """Open the FreeSurfer subjects of the dataset in FreeView."""

    # Keep the processes, whose windows stay open without the dialog
    processes: ClassVar[list[subprocess.Popen]] = []

    def __init__(self, controller, subjects: list[str], parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        self.setWindowTitle("Open Subject in FreeView")
        layout = QVBoxLayout(self)
        label = QLabel(
            "FreeView shows the T1 image with the white (yellow) and pial (red) "
            "surfaces, the BEM surfaces and the segmentation (hidden), if they exist."
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        self.subjects = SimpleList(subjects)
        self.subjects.view.doubleClicked.connect(self.open_subject)
        layout.addWidget(self.subjects)
        button = QPushButton(icon("brain"), "Open in FreeView")
        button.clicked.connect(self.open_subject)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignRight)
        self.subjects.select(subjects[:1])
        self.resize(fit_to_window(self, 0.7))

    def open_subject(self) -> None:
        """Open the current subject, reporting problems of the setup as a warning."""
        subject = self.subjects.get_current()
        if subject is None:
            return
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
                f"{error}\n\nCheck the installation with BIDS > FreeSurfer setup...",
                parent=self,
            )
            return
        self.processes[:] = [p for p in self.processes if p.poll() is None]
        self.processes.append(process)


class FreeSurferImportDialog(QDialog):
    """Select and copy one or multiple existing FreeSurfer reconstructions."""

    subjects_imported = Signal()

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ct = controller
        self.sources: dict[str, Path] = {}
        self.checked: list[str] = []
        self.setWindowTitle("Import FreeSurfer subjects")
        self.resize(650, 450)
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
