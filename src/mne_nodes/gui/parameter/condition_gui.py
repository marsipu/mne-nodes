"""Parameter GUI selecting conditions of the pipeline."""

from typing import Any

from qtpy.QtWidgets import QPushButton, QVBoxLayout, QWidget

from mne_nodes.backend.controller import Controller
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog

from .checklist_gui import CheckListGui


class ConditionGui(CheckListGui):
    """Select conditions defined in **BIDS > Events and conditions**.

    The value is a list of condition names. Without a selection, all trials are
    used.
    """

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("options", [])
        super().__init__(**kwargs)

    def _condition_names(self):
        if isinstance(self.data, Controller):
            return self.data.condition_names()
        return list(self.options)

    def open_dialog(self):
        # The check list edits the value in place.
        if self._value is None:
            self._value = []
        options = self._condition_names()
        # Keep selected conditions, even if they were removed meanwhile.
        options += [name for name in self.value or [] if name not in options]
        widget = QWidget()
        layout = QVBoxLayout(widget)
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

        dialog = ConditionsDialog(self.data, self._dialog)

        def update_options():
            options = self._condition_names()
            options += [name for name in self.value or [] if name not in options]
            check_list.replace_data(options)

        dialog.accepted.connect(update_options)
        dialog.open()
