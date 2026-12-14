"""Dialog for resolving function names shared by different plugins."""

import keyword

import pandas as pd
from qtpy.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.pandas_widgets import EditPandasTable

# Resolutions by their text in the table
RESOLUTIONS = {
    "Choose...": "",
    "Keep existing": "existing",
    "Use incoming": "incoming",
    "Keep both: node alias": "alias",
    "Keep both: rename Python source": "source",
}
_COLUMNS = (
    "Function",
    "Existing plugin / source",
    "Incoming plugin / source",
    "Resolution",
    "New name",
)


class FunctionConflictDialog(QDialog):
    """Choose a plugin implementation or retain both with a unique name."""

    def __init__(
        self,
        conflicts: dict[str, tuple[str, str]],
        occupied: set[str],
        parent: QWidget | None = None,
        *,
        source_renamable: set[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Conflicting Plugin Functions")
        self.resize(1000, 400)
        self.choices: dict[str, tuple[str, str]] | None = None
        self.occupied = occupied
        self.source_renamable = source_renamable or set()
        layout = QVBoxLayout(self)
        label = QLabel(
            "These plugins provide the same node name, not necessarily identical "
            "code. Choose an implementation or rename the incoming function.\n"
            "Aliases only affect this pipeline. Source renames update local Python "
            "and JSON files, keeping the old Python name as a compatibility alias. "
            "Enter a new name only to keep both."
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        rows = [
            [name, *origins, "Choose...", ""] for name, origins in conflicts.items()
        ]
        self.table = EditPandasTable(
            pd.DataFrame(rows, columns=_COLUMNS),
            ui_buttons=False,
            parent=self,
            resize_rows=True,
            resize_columns=True,
            read_only_columns=_COLUMNS[:3],
            parse_values=False,
            choices={"Resolution": self.options},
        )
        self.table.view.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        layout.addWidget(self.table)
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def options(self, row: int) -> list[str]:
        """Return the resolutions for the function in a row of the table."""
        name = self.table.dataframe["Function"].iloc[row]
        return [
            text
            for text, mode in RESOLUTIONS.items()
            if mode != "source" or name in self.source_renamable
        ]

    def accept(self) -> None:
        """Require an explicit choice and unique, valid names before accepting."""
        choices = {}
        occupied = set(self.occupied)
        resolutions = self.table.dataframe[["Function", "Resolution", "New name"]]
        for name, resolution, new_name in resolutions.itertuples(index=False):
            mode = RESOLUTIONS[resolution]
            new_name = new_name.strip()
            if not mode:
                self.error.setText(f"Choose a resolution for {name}.")
                return
            if mode in ("alias", "source"):
                if not new_name.isidentifier() or keyword.iskeyword(new_name):
                    self.error.setText(f"Enter a valid Python identifier for {name}.")
                    return
                if new_name in occupied:
                    self.error.setText(f"The name {new_name!r} is already in use.")
                    return
                occupied.add(new_name)
            else:
                new_name = ""
            choices[name] = (mode, new_name)
        self.choices = choices
        super().accept()


def resolve_function_conflicts(
    conflicts: dict[str, tuple[str, str]],
    occupied: set[str],
    parent: QWidget | None = None,
    *,
    source_renamable: set[str] | None = None,
) -> dict[str, tuple[str, str]] | None:
    """Return explicit resolutions, or None if loading was cancelled."""
    dialog = FunctionConflictDialog(
        conflicts, occupied, dialog_parent(parent), source_renamable=source_renamable
    )
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.choices
    return None
