"""Dialog to delete saved results of pipeline nodes."""

from pathlib import Path

from qtpy.QtCore import QLocale
from qtpy.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from mne_nodes.backend.derivative_cleanup import (
    SavedResult,
    find_results,
    trash_results,
)
from mne_nodes.backend.exception_handling import gui_error
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs.user_interaction import ask_user, raise_user_attention
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.tree_widgets import TreeWidget


def _size(results: list[SavedResult]) -> str:
    return QLocale().formattedDataSize(sum(result.size for result in results))


class DerivativeCleanupDialog(BaseDialog):
    """List the saved results per recording and move checked ones to the trash."""

    def __init__(self, controller, deriv_root: Path, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Clean Up Results")
        self.ct = controller
        self.deriv_root = deriv_root
        self.results: list[SavedResult] = []
        self.kinds: list[str] = []
        self.shown_kinds: list[str] = []
        self.checked: list[int] = []

        layout = QVBoxLayout(self)
        help_text = QLabel(
            "Check the saved results to delete. To delete everything except some "
            "types of results, uncheck those types and choose <b>Check all</b>, or "
            f"check what to keep and choose <b>Invert</b>.<br>Folder: {deriv_root}"
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        lists = QHBoxLayout()
        self.kind_list = CheckList(
            self.kinds,
            self.shown_kinds,
            ui_button_pos="bottom",
            title="Types of results",
        )
        self.kind_list.checkedChanged.connect(self._show_results)
        lists.addWidget(self.kind_list, 2)
        self.tree = TreeWidget(
            {}, ["Result"], title="Recordings", item_counts=False, checked=self.checked
        )
        self.tree.view.setHeaderHidden(True)
        self.tree.checkedChanged.connect(self._update_summary)
        lists.addWidget(self.tree, 3)
        layout.addLayout(lists)
        self.summary = QLabel()
        layout.addWidget(self.summary)

        buttons = QHBoxLayout()
        check_all = QPushButton("Check all")
        check_all.clicked.connect(lambda: self._check(self._shown()))
        buttons.addWidget(check_all)
        invert = QPushButton("Invert")
        invert.clicked.connect(
            lambda: self._check(
                [index for index in self._shown() if index not in self.checked]
            )
        )
        buttons.addWidget(invert)
        buttons.addStretch()
        self.delete_button = QPushButton(icon("delete"), "Move to recycle bin...")
        self.delete_button.clicked.connect(self._delete)
        buttons.addWidget(self.delete_button)
        layout.addLayout(buttons)
        self.load()

    def load(self) -> None:
        """Read the saved results again and check none of them."""
        with gui_error():
            self.results = BackgroundTask.run(
                self, find_results, deriv_root=self.deriv_root, title="Reading results"
            )
        self.checked.clear()
        self.kinds[:] = sorted({result.kind for result in self.results})
        self.shown_kinds[:] = self.kinds
        self.kind_list.content_changed()
        self._show_results()

    def _shown(self) -> list[int]:
        return [
            index
            for index, result in enumerate(self.results)
            if result.kind in self.shown_kinds
        ]

    def _show_results(self, *_args) -> None:
        tree = {}
        shown = self._shown()
        for index in shown:
            result = self.results[index]
            entries = tree.setdefault(result.recording, {})
            label = f"{result.kind}, {_size([result])}"
            # E.g. the same node saves data and a plot of it.
            number = 2
            while label in entries:
                label = f"{result.kind} {number}, {_size([result])}"
                number += 1
            entries[label] = index
        # Only what is shown can be deleted.
        self.checked[:] = [index for index in self.checked if index in shown]
        self.tree.model._data = tree
        self.tree.content_changed()
        self.tree.expand_all()
        self._update_summary()

    def _check(self, indexes: list[int]) -> None:
        self.checked[:] = indexes
        self.tree.model.checked_changed()
        self._update_summary()

    def _update_summary(self, *_args) -> None:
        selected = [self.results[index] for index in self.checked]
        if not self.results:
            text = "There are no saved results."
        else:
            text = f"{len(selected)} of {len(self.results)} results checked"
            text += f", {_size(selected)}." if selected else "."
        self.summary.setText(text)
        self.delete_button.setEnabled(bool(selected))

    def _delete(self) -> None:
        selected = [self.results[index] for index in self.checked]
        question = (
            f"Move {len(selected)} results ({_size(selected)}) to the recycle bin?"
        )
        if not ask_user(question, cancel_allowed=False, parent=self):
            return
        failed = []
        with gui_error():
            failed = BackgroundTask.run(
                self,
                trash_results,
                results=selected,
                deriv_root=self.deriv_root,
                title="Moving results to the recycle bin",
                dialog=True,
            )
        self.ct.refresh_input_outputs()
        self.load()
        if failed:
            names = "\n".join(str(file) for file in failed[:10])
            raise_user_attention(
                f"{len(failed)} files could not be moved to the recycle bin and were "
                f"kept, e.g. because they are in use or the drive has none:\n{names}",
                parent=self,
            )
