import math
from typing import Any

from mne_nodes.gui.widgets.optional_spinbox import OptionalDoubleSpinBox

from .param import Param, number_row


class FloatGui(Param):
    data_type = float
    inline_none = True

    def __init__(
        self,
        min_val: float | None = None,
        max_val: float | None = None,
        step: float = 0.1,
        decimals: int = 2,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        # Without explicit limits, the range grows to fit values
        self._limits = (min_val, max_val)
        min_val = -1000.0 if min_val is None else min_val
        max_val = 1000.0 if max_val is None else max_val
        self.param_widget = OptionalDoubleSpinBox(optional=self.none_select)
        self.param_widget.setMinimum(min_val)
        self.param_widget.setMaximum(max_val)
        self.param_widget.setSingleStep(step)
        self.param_widget.setDecimals(decimals)
        # Commit typed numbers on Enter or focus loss rather than per keystroke.
        self.param_widget.setKeyboardTracking(False)
        self.param_widget.setToolTip(f"MinValue = {min_val}\nMaxVal = {max_val}")
        if self.unit:
            self.param_widget.setSuffix(f" {self.unit}")
        self.param_widget.optionalValueChanged.connect(self._on_widget_changed)

        self.init_ui(number_row(self.param_widget))

    def _set_widget_value(self, value):
        value = float(value)
        # Fit range and decimals to values like np.inf or 1e-6, which the spin
        # box would otherwise clamp or round
        widget = self.param_widget
        if self._limits[0] is None and value < widget.minimum():
            widget.setMinimum(value)
        if self._limits[1] is None and value > widget.maximum():
            widget.setMaximum(value)
        decimals = widget.decimals()
        while (
            math.isfinite(value) and decimals < 15 and round(value, decimals) != value
        ):
            decimals += 1
        widget.setDecimals(decimals)
        widget.set_value_or_none(value)

    def _set_widget_none(self):
        self.param_widget.set_value_or_none(None)

    def _get_widget_value(self):
        return self.param_widget.value_or_none()
