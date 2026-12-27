"""Dialog for choosing between functions shared by different plugins."""

import pandas as pd
from qtpy.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.gui_utils import fit_to_window
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.pandas_widgets import EditPandasTable

UNDECIDED = "Choose..."


class FunctionConflictDialog(BaseDialog):
    """Choose which plugin's version of each shared function to use."""

    close_button = False

    def __init__(
        self, conflicts: dict[str, tuple[str, str]], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Functions in Several Plugins")
        self.conflicts = conflicts
        self.choices: dict[str, str] | None = None
        layout = QVBoxLayout(self)
        label = QLabel(
            "Several plugins provide these functions. Which version should this "
            "pipeline use?"
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        self.table = EditPandasTable(
            pd.DataFrame(
                [[name, UNDECIDED] for name in conflicts],
                columns=["Function", "Use version of"],
            ),
            ui_buttons=False,
            parent=self,
            resize_rows=True,
            resize_columns=True,
            read_only_columns=["Function"],
            parse_values=False,
            choices={"Use version of": self.options},
        )
        view = self.table.view
        view.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        view.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        view.horizontalHeader().setStretchLastSection(True)
        view.verticalHeader().hide()
        layout.addWidget(self.table)
        if len(conflicts) > 1:
            all_layout = QHBoxLayout()
            all_layout.addWidget(QLabel("Use all of:"))
            for plugin in dict.fromkeys(p for pair in conflicts.values() for p in pair):
                button = QPushButton(plugin)
                button.setAutoDefault(False)
                button.clicked.connect(lambda _, plugin=plugin: self.use_all(plugin))
                all_layout.addWidget(button)
            all_layout.addStretch()
            layout.addLayout(all_layout)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.model.dataChanged.connect(self._update_ok)
        self._update_ok()
        self.resize(fit_to_window(self, (0.5, 0.7)))

    def options(self, row: int) -> list[str]:
        """Return the plugins providing the function in a row of the table."""
        return [UNDECIDED, *self.conflicts[self.table.dataframe["Function"].iloc[row]]]

    def use_all(self, plugin: str) -> None:
        """Choose a plugin for all functions it provides."""
        for row, plugins in enumerate(self.conflicts.values()):
            if plugin in plugins:
                self.table.model.set_row(row, {"Use version of": plugin})
        self._update_ok()

    def _chosen(self) -> dict[str, str]:
        table = self.table.dataframe
        return dict(zip(table["Function"], table["Use version of"], strict=True))

    def _update_ok(self) -> None:
        self.ok_button.setEnabled(UNDECIDED not in self._chosen().values())

    def accept(self) -> None:
        """Keep the choices, which are complete once **OK** is enabled."""
        self.choices = self._chosen()
        super().accept()


def ask_function_conflicts(
    conflicts: dict[str, tuple[str, str]],
) -> dict[str, str] | None:
    """Return the chosen plugins, or None if loading was cancelled."""
    dialog = FunctionConflictDialog(conflicts, dialog_parent(None))
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.choices
    return None
