import re
from collections.abc import Sequence
from typing import Any, Literal

from qtpy.QtCore import Qt
from qtpy.QtGui import QColor, QIcon, QPainter, QPixmap
from qtpy.QtWidgets import QColorDialog, QComboBox, QHBoxLayout, QToolButton

from mne_nodes.gui.widget_registry import dialog_parent

from .param import Param

_OUTPUT_FORMATS = ("hex", "rgb", "rgba")
_RGB_PATTERN = re.compile(r"rgb\((\d+), (\d+), (\d+)\)")
_RGBA_PATTERN = re.compile(r"rgba\((\d+), (\d+), (\d+), ([\d.]+)\)")


def _get_color(color_spec: Any) -> QColor:
    """Convert a stored or Matplotlib color specification to a ``QColor``."""
    match = _RGBA_PATTERN.fullmatch(color_spec) if isinstance(color_spec, str) else None
    if match:
        red, green, blue, alpha = match.groups()
        return QColor.fromRgbF(
            int(red) / 255, int(green) / 255, int(blue) / 255, float(alpha)
        )

    match = _RGB_PATTERN.fullmatch(color_spec) if isinstance(color_spec, str) else None
    if match:
        red, green, blue = match.groups()
        return QColor(int(red), int(green), int(blue))

    from matplotlib.colors import to_rgba

    return QColor.fromRgbF(*to_rgba(color_spec))


def _swatch_button(slot) -> QToolButton:
    """Return a button showing a color swatch and its value, picking on click."""
    button = QToolButton()
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setObjectName("colorSwatch")
    button.setToolTip("Pick a color")
    button.clicked.connect(slot)
    return button


def _show_color(button: QToolButton, color_spec: Any) -> None:
    """Show *color_spec* as swatch and text on *button*, or 'None'."""
    if color_spec is None:
        button.setIcon(QIcon())
        button.setText("None")
        return
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(0, 0, 0, 60))
    painter.setBrush(_get_color(color_spec))
    painter.drawRoundedRect(0.5, 0.5, 15, 15, 4, 4)
    painter.end()
    button.setIcon(QIcon(pixmap))
    button.setText(str(color_spec))


class ColorGui(Param):
    """Parameter GUI for picking a single color.

    Parameters
    ----------
    output_format : "hex" | "rgb" | "rgba"
        String representation the picked color is stored/output as.
    """

    data_type = str

    def __init__(
        self, output_format: Literal["hex", "rgb", "rgba"] = "hex", **kwargs: Any
    ):
        if output_format not in _OUTPUT_FORMATS:
            raise ValueError(
                f"output_format must be one of {_OUTPUT_FORMATS}, "
                f"but got {output_format!r}."
            )
        self.output_format = output_format
        super().__init__(**kwargs)
        self._init_ui()

    def _init_ui(self):
        layout = QHBoxLayout()
        self.param_widget = _swatch_button(self._pick_color)
        layout.addWidget(self.param_widget)
        layout.addStretch()
        self.init_ui(layout)

    def _color_to_str(self, color) -> str:
        if self.output_format == "hex":
            return color.name()
        if self.output_format == "rgb":
            return f"rgb({color.red()}, {color.green()}, {color.blue()})"
        return (
            f"rgba({color.red()}, {color.green()}, {color.blue()}, "
            f"{round(color.alphaF(), 2)})"
        )

    def _open_color_dialog(self, previous_value: str | None):
        """Open a color picker dialog, pre-filled with *previous_value* if given."""
        kwargs = {
            "parent": dialog_parent(self),
            "title": f"Pick a color for {self.name}",
        }
        if previous_value:
            kwargs["initial"] = _get_color(previous_value)
        return QColorDialog.getColor(**kwargs)

    def _pick_color(self):
        color = self._open_color_dialog(self._value)
        if color.isValid():
            self.value = self._color_to_str(color)

    def _set_widget_value(self, value):
        _show_color(self.param_widget, value)

    def _get_widget_value(self):
        return self._value


class ColorDictGui(ColorGui):
    """Parameter GUI for picking colors for a fixed set of keys, e.g. channel types."""

    data_type = dict

    def __init__(
        self,
        keys: dict[str, str] | Sequence[str] | str | None,
        fallback_colors: dict[str, str] | None = None,
        **kwargs: Any,
    ):
        self._keys_arg = keys
        # Colors shown for keys without a value, e.g. defaults of a setting.
        self.fallback_colors = fallback_colors or {}
        super().__init__(**kwargs)

    def _init_ui(self):
        if isinstance(self._keys_arg, str):
            self.keys = self._load_from_data(self._keys_arg)
        else:
            self.keys = list(self._keys_arg) if self._keys_arg is not None else []
        self._cached_value = None

        layout = QHBoxLayout()
        self.select_widget = QComboBox()
        self.select_widget.setEditable(True)
        self.select_widget.addItems([str(k) for k in self.keys])
        self.select_widget.currentIndexChanged.connect(self._change_display_color)
        layout.addWidget(self.select_widget, stretch=1)
        self.param_widget = _swatch_button(self._pick_color)
        layout.addWidget(self.param_widget)
        self.init_ui(layout)

    def _change_display_color(self):
        if self._cached_value is None:
            return
        key = self._get_selected_key()
        color = self._cached_value.get(key, self.fallback_colors.get(key))
        _show_color(self.param_widget, color)

    def _set_widget_value(self, value):
        self._cached_value = value
        self.keys = value.keys()
        self._change_display_color()

    def _get_widget_value(self):
        return self._cached_value

    def _get_selected_key(self):
        text = self.select_widget.currentText()
        return next((key for key in self._cached_value if str(key) == text), text)

    def _pick_color(self):
        key = self._get_selected_key()
        previous_value = self._cached_value.get(key, self.fallback_colors.get(key))
        color = self._open_color_dialog(previous_value)
        if color.isValid():
            self._cached_value[key] = self._color_to_str(color)
            self.value = self._cached_value
