"""Base parameter GUI class."""

from collections.abc import MutableMapping
from pathlib import Path
from types import NoneType
from typing import Any, get_args

from qtpy.QtCore import QSize, Qt, Signal
from qtpy.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from mne_nodes.backend.controller import Controller
from mne_nodes.backend.settings import Settings
from mne_nodes.gui import icons
from mne_nodes.logger import logger

_NEIGHBORING_TYPES: dict[type, type] = {
    int: float,
    float: int,
    tuple: list,
    list: tuple,
    Path: str,
    str: Path,
}


def field_width(widget: QWidget, characters: int = 14) -> int:
    """Return the preferred width of a field, which keeps nodes narrow."""
    return widget.fontMetrics().averageCharWidth() * characters + 14


class LineEdit(QLineEdit):
    """Line edit with a preferred width of only some characters."""

    def __init__(self, characters: int = 14, parent: QWidget | None = None):
        super().__init__(parent)
        self._characters = characters

    def sizeHint(self) -> QSize:
        """Return a narrower size than that of Qt."""
        return QSize(field_width(self, self._characters), super().sizeHint().height())


class ValuePreview(QLabel):
    """Read-only field with a value edited elsewhere, shortened to its width."""

    def __init__(self):
        super().__init__()
        self._full_text = ""
        self._tooltip = None
        self.setObjectName("valuePreview")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def show_text(self, text: str, tooltip: str | None = None) -> None:
        """Show *text*, which is also the default tooltip if it is too long."""
        self._full_text = text
        self._tooltip = tooltip
        self._elide()

    def sizeHint(self) -> QSize:
        """Return the same size for all values, so that nodes don't jump."""
        return QSize(field_width(self), super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        """Leave space for some characters."""
        return QSize(field_width(self, 6), super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        """Shorten the text to the new width."""
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        text = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, self.contentsRect().width()
        )
        self.setText(text)
        shortened = text != self._full_text
        self.setToolTip(self._tooltip or (self._full_text if shortened else ""))


def value_preview() -> ValuePreview:
    """Return a read-only field showing a value that is edited elsewhere."""
    return ValuePreview()


def icon_button(icon: str, tooltip: str, slot=None) -> QToolButton:
    """Return a compact button with an *icon* from ``icons.ICONS`` or qtawesome next to a value."""
    button = QToolButton()
    button.setIcon(icons.icon(icon))
    button.setToolTip(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot is not None:
        button.clicked.connect(slot)
    return button


def keep_space(widget: QWidget, keep: bool = True) -> None:
    """Keep the space of a hidden widget, so that those around it stay aligned."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(keep)
    widget.setSizePolicy(policy)


def mark_none(widget: QWidget, none: bool) -> None:
    """Draw the text of *widget* muted while it shows ``None``."""
    widget.setProperty("none", none)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def show_preview(
    label: ValuePreview, text: str | None, tooltip: str | None = None
) -> None:
    """Show *text* in a value preview, or a muted "None" for ``None``."""
    label.show_text("None" if text is None else text, tooltip)
    mark_none(label, text is None)


def number_row(*widgets: QWidget | None) -> QHBoxLayout:
    """Return a row with number fields as wide as their range, not wider."""
    layout = QHBoxLayout()
    for widget in filter(None, widgets):
        if isinstance(widget, QAbstractSpinBox):
            widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout.addWidget(widget)
    layout.addStretch()
    return layout


def align_titles(guis) -> None:
    """Align the values of parameter widgets behind their widest title."""
    titles = [gui.title_widget for gui in guis if gui.title_widget is not None]
    width = max((title.sizeHint().width() for title in titles), default=0)
    for title in titles:
        title.setMinimumWidth(width)


class Param(QWidget):
    """Base-Class Parameter-GUIs.

    Parameters
    ----------
    data : MutableMapping[str, Any] | Controller | Settings
        The data source the parameter value is loaded from and saved to.
    name : str
        The key under which the value is stored in *data*.
    function_name : str | None
        Name of the function the parameter belongs to. Required when *data*
        is a :class:`~mne_nodes.backend.controller.Controller`.
    alias : str | None
        Display name shown in the GUI. Defaults to *name*.
    default : object | None
        Value used when *name* is not present in *data* or cannot be converted
        from a neighboring type (int/float, tuple/list, or str/Path).
        Floats are converted to integers only if they are integral.
    unit : str | None
        Unit label displayed alongside the value.
    groupbox_layout : bool
        If ``True``, wrap the widget in a checkable :class:`~qtpy.QtWidgets.QGroupBox`
        (used for none-selection). If ``False``, use a plain label/checkbox layout.
    none_select : bool
        If ``True``, allow the value to be set to ``None``. Widgets with
        :attr:`inline_none` show ``None`` as an empty field with a clear button,
        the others get a checkbox or a checkable groupbox.
    show_title : bool
        Whether to display *alias* as a title/label.
    description : str | None
        Tooltip text shown for the widget.
    parent_widget : QWidget | None
        Parent widget passed to :class:`~qtpy.QtWidgets.QWidget`.
    """

    data_type = object
    #: Whether the widget shows ``None`` itself, as an empty field, instead of
    #: a None-checkbox. Such widgets implement :meth:`_set_widget_none` and
    #: return ``None`` from :meth:`_get_widget_value` for an empty field.
    inline_none = False
    #: Whether the widget needs a row of its own in a :class:`ParameterForm`.
    wide = False
    paramChanged = Signal(object)
    #: Emitted with True before and False after the widget changes its size, e.g.
    #: when it shows an editor, so that nodes can adapt.
    sizeChanging = Signal(bool)

    @classmethod
    def accepts(cls, value: Any) -> bool:
        """Whether the widget can hold *value*, also converted from a neighbor."""
        if value is None or cls.data_type is object:
            return True
        types = get_args(cls.data_type) or (cls.data_type,)
        if isinstance(value, bool):
            return bool in types
        return isinstance(value, types) or any(
            target in types and isinstance(value, source)
            for target, source in _NEIGHBORING_TYPES.items()
        )

    def __init__(
        self,
        data: MutableMapping[str, Any] | Controller | Settings,
        name: str,
        function_name: str | None = None,
        alias: str | None = None,
        default: object | None = None,
        unit: str | None = None,
        groupbox_layout: bool = True,
        none_select: bool = False,
        show_title: bool = True,
        description: str | None = None,
        parent_widget: QWidget | None = None,
        *args: Any,
        **kwargs: Any,
    ):
        """Initialize the parameter GUI and load its value from *data*."""
        super().__init__(*args, parent=parent_widget, **kwargs)
        if isinstance(data, Controller) and function_name is None:
            raise RuntimeError(
                "Function name must be provided when using Controller as data source."
            )
        self.data = data
        self.name = name
        self.function_name = function_name
        self.alias = alias if alias else self.name
        self._value = None
        self._previous_value = None
        self.default = default
        self.unit = unit
        self.groupbox_layout = groupbox_layout
        self.none_select = none_select
        self.show_title = show_title
        self.description = description
        if description is not None:
            self.setToolTip(description)
        self.group_box = None
        self.none_chkbx = None
        # The button setting an inline None, see clear_button().
        self.clear_bt = None
        self.param_layout = None
        # The label or None-checkbox showing the alias, aligned by containers.
        self.title_widget = None

        self._value = self._load_from_data(self.name)
        if self._value is not None:
            self._previous_value = self._value

    def read_param(self):
        """Reload the current value from the data source."""
        self._value = self._load_from_data(self.name)

    def reload_param(self):
        """Reload the current value from the data source and show it."""
        self.read_param()
        self._update_gui()

    def set_param(self, value):
        """Set the parameter value (equivalent to assigning to :attr:`value`)."""
        self.value = value

    def _set_param(self):
        """Push the current value through the update pipeline without changing it."""
        self._update_param()

    @property
    def value(self):
        """Return the current parameter value."""
        return self._value

    @value.setter
    def value(self, new_value):
        """Set the parameter value, updating the GUI and persisting it to data."""
        self._value = new_value
        if new_value is not None:
            self._previous_value = new_value
        self._update_param()

    def _update_param(self):
        """Refresh the widget, persist the value and emit :attr:`paramChanged`."""
        self._update_gui()
        self._save_to_data(self.name, self._value)
        self.paramChanged.emit(self._value)

    def _update_gui(self):
        """Sync the none-checkbox/groupbox state and widget value with :attr:`value`."""
        self._check_none_state()
        if self._value is not None:
            self._set_widget_value(self._value)
        elif self._inline_none():
            self._set_widget_none()
        if self.clear_bt is not None:
            self.clear_bt.setVisible(self._inline_none() and self._value is not None)

    def _on_widget_changed(self):
        """Handle changes originating from the underlying widget."""
        if self.none_select and not self._is_enabled():
            self.value = None
        else:
            widget_value = self._get_widget_value()
            if widget_value != self._value:
                self.value = widget_value

    def _on_none_changed(self, checked=None):
        """Handle toggling of the none-checkbox/groupbox."""
        if checked == Qt.CheckState.Checked or checked is True:
            self._set_enabled(True)
            if self._value is None:
                restored_value = self._previous_value
                if restored_value is None:
                    restored_value = self._get_widget_value()
                self.value = restored_value
        else:
            self.value = None
            self._set_enabled(False)

    def _set_enabled(self, enabled):
        """Enable or disable the parameter widget(s) (non-groupbox layout only)."""
        if not self.groupbox_layout and self.param_layout is not None:
            for i in range(self.param_layout.count()):
                widget = self.param_layout.itemAt(i).widget()
                if widget is not None:
                    widget.setEnabled(enabled)

    def _inline_none(self) -> bool:
        """Return whether ``None`` is shown in the widget instead of a checkbox."""
        return self.none_select and self.inline_none

    def clear_button(self) -> QToolButton:
        """Return a button setting the value to ``None``.

        It is shown only for :attr:`inline_none` and while there is a value.
        """
        self.clear_bt = icon_button(
            "clear", "Set to None", lambda: self.set_param(None)
        )
        # Keep the space, so that fields of a column stay as wide with None.
        keep_space(self.clear_bt, self._inline_none())
        self.clear_bt.setVisible(False)
        return self.clear_bt

    def restore_value(self) -> None:
        """Bring back the last value from ``None``, before it is edited."""
        if self._value is None:
            self.value = self._get_widget_value()

    def _is_enabled(self):
        """Return whether the parameter widget is currently enabled."""
        if self.groupbox_layout and self.group_box and self.group_box.isCheckable():
            return self.group_box.isChecked()
        if self.none_chkbx:
            return self.none_chkbx.isChecked()
        return True

    def _check_none_state(self):
        """Sync the none-checkbox/groupbox checked state with :attr:`value`."""
        if self.none_select and not self.inline_none:
            checked = self._value is not None
            if self.groupbox_layout:
                self.group_box.setChecked(checked)
            else:
                self.none_chkbx.setChecked(checked)
                self._set_enabled(checked)

    def _load_from_data(self, name):
        """Load and validate the value stored under *name* in the data source."""
        if isinstance(self.data, Controller):
            value = self.data.parameter(name, function_name=self.function_name)
        elif isinstance(self.data, (MutableMapping, Settings)):
            value = self.data.get(name, self.default)
        else:
            logger.warning(
                f"Parameter {name} not found in data source, using default value."
            )
            value = self.default

        dt = self.data_type
        if self.none_select:
            dt = dt | NoneType
        if not isinstance(value, dt):
            target_types = get_args(dt) or (dt,)
            for target_type, source_type in _NEIGHBORING_TYPES.items():
                if (
                    target_type not in target_types
                    or not isinstance(value, source_type)
                    or isinstance(value, bool)
                ):
                    continue
                if target_type is int and not value.is_integer():
                    continue
                try:
                    value = target_type(value)
                except (TypeError, ValueError, OverflowError) as error:
                    logger.warning(
                        f"Could not convert parameter {name} to {target_type}: {error}"
                    )
                break
        if not isinstance(value, dt):
            logger.warning(
                f"Data for {name} has to be of type {dt}, "
                f"but is of type {type(value)} instead!\n"
                f"Using default value {self.default} instead."
            )
            value = self.default
        return value

    def _save_to_data(self, name, value):
        """Persist *value* under *name* in the data source."""
        if isinstance(self.data, Controller):
            self.data.set_parameter(name, value, function_name=self.function_name)
        elif isinstance(self.data, MutableMapping):
            self.data[name] = value
        elif isinstance(self.data, Settings):
            self.data.set(name, value)

    def is_key(self, key):
        """Return whether *key* exists in the data source."""
        if isinstance(self.data, Controller):
            return self.data.has_parameter(key, self.function_name)
        if isinstance(self.data, MutableMapping):
            return key in self.data
        if isinstance(self.data, Settings):
            return key in self.data
        return False

    def _get_widget_value(self) -> Any:
        """Return the value currently displayed by the widget (subclass hook)."""

    def _set_widget_value(self, value):
        """Display *value* in the widget (subclass hook)."""

    def _set_widget_none(self):
        """Show ``None`` in the widget, for :attr:`inline_none` (subclass hook)."""

    def init_ui(self, layout):
        """Build the surrounding groupbox/checkbox/label layout around *layout*."""
        self.param_layout = layout
        layout.setSpacing(4)
        main_layout = QHBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(8)
        if self.groupbox_layout:
            layout.setContentsMargins(6, 4, 6, 4)
            self.group_box = QGroupBox(self.alias)
            self.group_box.setLayout(layout)

            if self.none_select and not self.inline_none:
                self.group_box.setCheckable(True)
                self.group_box.toggled.connect(self._on_none_changed)
            else:
                self.group_box.setCheckable(False)
            main_layout.addWidget(self.group_box)
        else:
            layout.setContentsMargins(0, 0, 0, 0)
            if self.none_select and not self.inline_none:
                self.none_chkbx = QCheckBox(self.alias if self.show_title else "")
                self.none_chkbx.setToolTip("Uncheck to pass None")
                self.none_chkbx.checkStateChanged.connect(self._on_none_changed)
                self.title_widget = self.none_chkbx
            elif self.show_title:
                self.title_widget = QLabel(self.alias)
                self.title_widget.setObjectName("paramLabel")
            if self.title_widget is not None:
                main_layout.addWidget(self.title_widget)
            main_layout.addLayout(layout, stretch=1)

        self.setLayout(main_layout)
        self._update_gui()
