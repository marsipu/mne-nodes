"""Choose and prepare one of the example datasets."""

from pathlib import Path

from qtpy.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.example_datasets import EXAMPLE_DATASETS, example_dataset_root
from mne_nodes.backend.settings import Settings
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.widget_registry import dialog_parent


class ExampleDatasetDialog(BaseDialog):
    """Choose an example dataset, seeing which need a download.

    After acceptance, ``dataset`` is a key of ``EXAMPLE_DATASETS``.

    Parameters
    ----------
    settings : Settings
        Settings with the folders of datasets prepared before.
    parent : QWidget | None
        Parent of the dialog.
    title, prompt, accept_text, reject_text : str
        Window title, introduction and button labels.
    """

    close_button = False  # The dialog has a button to cancel.

    def __init__(
        self,
        settings: Settings,
        parent: QWidget | None = None,
        *,
        title: str = "Add Example Dataset",
        prompt: str = "Which dataset would you like to use?",
        accept_text: str = "Add dataset",
        reject_text: str = "Cancel",
    ):
        super().__init__(dialog_parent(parent))
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        prompt_label = QLabel(prompt)
        prompt_label.setWordWrap(True)
        layout.addWidget(prompt_label)
        self._group = QButtonGroup(self)
        self._buttons: dict[str, QRadioButton] = {}
        for key, dataset in EXAMPLE_DATASETS.items():
            if dataset.is_complete(example_dataset_root(settings, key)):
                status = "Ready to use"
            elif dataset.is_downloaded():
                status = "No download needed"
            else:
                status = dataset.size
            button = QRadioButton(f"{dataset.title} ({status})")
            button.setChecked(not self._buttons)
            self._group.addButton(button)
            self._buttons[key] = button
            layout.addWidget(button)
            description = QLabel(dataset.description)
            description.setWordWrap(True)
            description.setIndent(24)
            layout.addWidget(description)

        buttons = QDialogButtonBox()
        accept_button = buttons.addButton(
            accept_text, QDialogButtonBox.ButtonRole.AcceptRole
        )
        accept_button.setDefault(True)
        buttons.addButton(reject_text, QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    @property
    def dataset(self) -> str:
        """The chosen dataset, a key of ``EXAMPLE_DATASETS``."""
        return next(key for key, b in self._buttons.items() if b.isChecked())


def choose_example_dataset(
    settings: Settings, parent: QWidget | None = None, **kwargs
) -> str | None:
    """Return the key of the dataset the user chooses, or None if canceled."""
    dialog = ExampleDatasetDialog(settings, parent, **kwargs)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    key = dialog.dataset if accepted else None
    dialog.deleteLater()
    return key


def prepare_example_dataset(
    settings: Settings, parent: QWidget | None, key: str, root: Path
) -> None:
    """Write an example dataset to ``root``, unless it is there, and remember it.

    Raises the error if the dataset cannot be downloaded or written.
    """
    dataset = EXAMPLE_DATASETS[key]
    if not dataset.is_complete(root):
        if not dataset.can_write_to(root):
            raise FileExistsError(
                f"{root} contains other files. Choose an empty folder for the "
                f"{dataset.title}."
            )
        BackgroundTask.run(
            parent,
            dataset.load,
            title=f"Loading {dataset.title}",
            console=True,
            bids_root=root,
        )
        if not dataset.is_complete(root):
            raise RuntimeError(f"{dataset.title} was not successfully written.")
    settings.set(f"{key}_bids_root", root)
