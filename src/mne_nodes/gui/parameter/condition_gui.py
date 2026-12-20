"""Parameter GUI selecting conditions of the pipeline."""

from typing import Any

from qtpy.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from mne_nodes.backend.conditions import ALL_TRIALS
from mne_nodes.backend.controller import Controller
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog

from .checklist_gui import CheckListGui


class ConditionGui(CheckListGui):
    """Select conditions defined in **BIDS > Events and conditions**.

    The value is a list of condition names. Without a selection, all trials are
    used. After nodes selecting conditions, only those can be selected.
    """

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("options", [])
        super().__init__(**kwargs)
        # Returns the conditions passed on by the nodes before, see
        # FunctionNode.available_conditions.
        self.available_conditions = None

    def _available(self):
        """Return the conditions of the inputs, None if they aren't per condition."""
        if self.available_conditions is None:
            return None
        return self.available_conditions()

    def _condition_names(self):
        if not isinstance(self.data, Controller):
            return list(self.options)
        available = self._available()
        if available is not None:
            return [name for name in available if name != ALL_TRIALS]
        return self.data.condition_names()

    def open_dialog(self):
        # The check list edits the value in place.
        if self._value is None:
            self._value = []
        options = self._condition_names()
        # Keep selected conditions, even if they were removed meanwhile.
        options += [name for name in self.value or [] if name not in options]
        widget = QWidget()
        layout = QVBoxLayout(widget)
        if self._available() is not None:
            hint = QLabel(
                "Only the conditions selected by the nodes before this one can be "
                "selected. Without a selection, all of them are used."
            )
            hint.setWordWrap(True)
            layout.addWidget(hint)
        check_list = CheckList(data=options, checked=self.value)
        layout.addWidget(check_list)
        if isinstance(self.data, Controller):
            define_bt = QPushButton(icon("conditions"), "Define conditions…")
            define_bt.clicked.connect(lambda: self._define_conditions(check_list))
            layout.addWidget(define_bt)
        # Without a parent in the node, the dialog is a separate window
        # instead of being drawn into the node graph.
        self._dialog = SimpleDialog(
            widget, title=f"Setting {self.alias}", window_title=self.alias
        )
        self._dialog.finished.connect(self._update_param)
        self._dialog.open()

    def _define_conditions(self, check_list):
        from mne_nodes.gui.dialogs.conditions_dialog import ConditionsDialog

        # Store the conditions checked so far, which follow renames and removals.
        self._save_to_data(self.name, self._value)
        dialog = ConditionsDialog(self.data, self._dialog)

        def update_options():
            # Removed conditions were dropped from the selection, see
            # Controller.set_conditions.
            self.read_param()
            if self._value is None:
                self._value = []
            options = self._condition_names()
            options += [name for name in self._value if name not in options]
            check_list.replace_checked(self._value)
            check_list.replace_data(options)

        dialog.accepted.connect(update_options)
        dialog.open()
