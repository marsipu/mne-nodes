from typing import Any

from mne_nodes.gui.widgets.optional_spinbox import OptionalSpinBox

from .param import Param, number_row


class IntGui(Param):
    data_type = int
    inline_none = True

    def __init__(
        self,
        min_val: int | None = None,
        max_val: int | None = None,
        special_value_text: str | None = None,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        # Without explicit limits, the range grows to fit values
        self._limits = (min_val, max_val)
        min_val = 0 if min_val is None else min_val
        max_val = 1000 if max_val is None else max_val

        self.param_widget = OptionalSpinBox(optional=self.none_select)
        self.param_widget.setMinimum(min_val)
        self.param_widget.setMaximum(max_val)
        # Commit typed numbers on Enter or focus loss rather than per keystroke.
        self.param_widget.setKeyboardTracking(False)
        self.param_widget.setToolTip(f"MinValue = {min_val}\nMaxValue = {max_val}")
        if special_value_text:
            self.param_widget.setSpecialValueText(special_value_text)
        if self.unit:
            self.param_widget.setSuffix(f" {self.unit}")
        self.param_widget.optionalValueChanged.connect(self._on_widget_changed)

        self.init_ui(number_row(self.param_widget))

    def _set_widget_value(self, value):
        # Fit the range to values like n_fft=2048, which the spin box would
        # otherwise clamp, up to its 32-bit limit
        value = max(-(2**31), min(int(value), 2**31 - 1))
        widget = self.param_widget
        if self._limits[0] is None and value < widget.minimum():
            widget.setMinimum(value)
        if self._limits[1] is None and value > widget.maximum():
            widget.setMaximum(value)
        widget.set_value_or_none(value)

    def _set_widget_none(self):
        self.param_widget.set_value_or_none(None)

    def _get_widget_value(self):
        return self.param_widget.value_or_none()
