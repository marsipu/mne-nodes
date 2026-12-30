from math import log10
from typing import Any

from qtpy.QtWidgets import QAbstractSpinBox

from mne_nodes.gui.widgets.optional_spinbox import OptionalDoubleSpinBox

from .param import Param, number_row


class DualTupleGui(Param):
    """Edit a pair of numbers, each of which can also be None.

    An empty field means None, so pairs like ``(None, 0.3)`` are possible. If
    *none_select*, a checkbox sets the whole pair to None.
    """

    data_type = tuple

    def __init__(
        self,
        min_val: float = -1000.0,
        max_val: float = 1000.0,
        step: float = 0.1,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self._external_set = False
        self.param_widget1 = self._number_field(min_val, max_val, step)
        self.param_widget2 = self._number_field(min_val, max_val, step)
        self.init_ui(number_row(self.param_widget1, self.param_widget2))

    def _number_field(self, min_val, max_val, step) -> OptionalDoubleSpinBox:
        widget = OptionalDoubleSpinBox(optional=True)
        widget.setDecimals(int(-log10(step)))
        # The arrow keys still work, but two fields with buttons are too wide.
        widget.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        widget.setToolTip(
            f"MinValue = {min_val}\nMaxVal = {max_val}\nStep = {step}\nEmpty = None"
        )
        widget.setMinimum(min_val)
        widget.setMaximum(max_val)
        widget.setSingleStep(step)
        # Commit typed numbers on Enter or focus loss rather than per keystroke.
        widget.setKeyboardTracking(False)
        if self.unit:
            widget.setSuffix(f" {self.unit}")
        widget.optionalValueChanged.connect(self._on_widget_changed)
        return widget

    def _set_widget_value(self, value):
        if not len(value) == 2:
            raise ValueError(
                f"Expected a tuple of length 2, got {len(value)} elements."
            )
        self._external_set = True
        try:
            self.param_widget1.set_value_or_none(value[0])
            self.param_widget2.set_value_or_none(value[1])
        except TypeError:
            pass
        self._external_set = False
        self._on_widget_changed()

    def _get_widget_value(self):
        return self.param_widget1.value_or_none(), self.param_widget2.value_or_none()

    def _on_widget_changed(self):
        if not self._external_set:
            super()._on_widget_changed()
