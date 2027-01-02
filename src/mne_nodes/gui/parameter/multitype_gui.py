from collections.abc import Sequence
from datetime import UTC, datetime
from functools import reduce
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from qtpy.QtCore import Qt
from qtpy.QtGui import QAction
from qtpy.QtWidgets import QHBoxLayout, QMenu

from mne_nodes.backend.controller import Controller
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_registry import dialog_parent, screen_position

from .array_gui import ArrayGui
from .bool_gui import BoolGui
from .callable_gui import CallableGui, check_function_code
from .checklist_gui import CheckListGui
from .color_gui import ColorGui
from .colormap_gui import ColormapGui
from .combo_gui import ComboGui
from .dataframe_gui import DataFrameGui
from .datetime_gui import DateTimeGui
from .dict_gui import DictGui
from .dual_tuple_gui import DualTupleGui
from .float_gui import FloatGui
from .int_gui import IntGui
from .list_gui import ListGui
from .param import Param, icon_button
from .path_gui import PathGui
from .slice_gui import SliceGui
from .slider_gui import SliderGui
from .string_gui import StringGui
from .tuple_gui import TupleGui


def _is_pair(value: Any) -> bool:
    """Whether a value is a pair of numbers, each of which can be None."""
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and all(
            item is None
            or (isinstance(item, int | float) and not isinstance(item, bool))
            for item in value
        )
    )


class MultiTypeGui(Param):
    """Parameter GUI for values of several types, with a widget for each type."""

    def __init__(
        self,
        types: Sequence[str] | None = None,
        type_kwargs: dict[str, dict[str, Any]] | None = None,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self.types = (
            # Type hints and docstrings name the class
            ["dataframe" if name == "DataFrame" else name for name in types]
            if types
            else [
                "int",
                "float",
                "bool",
                "str",
                "list",
                "dict",
                "tuple",
                "combo",
                "checklist",
                "slider",
                "array",
                "path",
                "slice",
                "dataframe",
                "datetime",
                "color",
                "colormap",
                "callable",
            ]
        )
        self.type_defaults = {
            "int": 0,
            "float": 0.0,
            "bool": False,
            "str": "",
            "list": [],
            "dict": {},
            "tuple": (0, 0),
            "combo": "",
            "checklist": [],
            "slider": 0.0,
            "array": np.empty(0),
            "path": Path(),
            "slice": slice(None),
            "dataframe": pd.DataFrame(),
            "datetime": datetime.now(tz=UTC),
            "color": "#000000",
            "colormap": "viridis",
            "callable": "def function(data):\n    return data\n",
        }
        self.type_kwargs = type_kwargs or {
            "combo": {"options": [""], "editable": True},
            "checklist": {"options": [], "one_check": False},
        }

        self.gui_types = {
            "int": "IntGui",
            "float": "FloatGui",
            "bool": "BoolGui",
            "str": "StringGui",
            "list": "ListGui",
            "dict": "DictGui",
            # Pairs like (fmin, fmax) are edited in place, other tuples in a dialog,
            # e.g. (colormap, interactive)
            "tuple": (
                "DualTupleGui"
                if "colormap" not in self.types
                and all(
                    _is_pair(value)
                    for value in (self.default, self._stored_value())
                    if isinstance(value, tuple)
                )
                else "TupleGui"
            ),
            "combo": "ComboGui",
            "checklist": "CheckListGui",
            "slider": "SliderGui",
            "array": "ArrayGui",
            "path": "PathGui",
            "slice": "SliceGui",
            "dataframe": "DataFrameGui",
            "datetime": "DateTimeGui",
            "color": "ColorGui",
            "colormap": "ColormapGui",
            "callable": "CallableGui",
        }
        self.gui_class_map = {
            "IntGui": IntGui,
            "FloatGui": FloatGui,
            "BoolGui": BoolGui,
            "StringGui": StringGui,
            "ListGui": ListGui,
            "DictGui": DictGui,
            "DualTupleGui": DualTupleGui,
            "TupleGui": TupleGui,
            "ComboGui": ComboGui,
            "CheckListGui": CheckListGui,
            "SliderGui": SliderGui,
            "ArrayGui": ArrayGui,
            "PathGui": PathGui,
            "SliceGui": SliceGui,
            "DataFrameGui": DataFrameGui,
            "DateTimeGui": DateTimeGui,
            "ColorGui": ColorGui,
            "ColormapGui": ColormapGui,
            "CallableGui": CallableGui,
        }
        self.gui_widgets = {}
        self._type_menu = None
        # Whether the widget of the type takes over the value of this one
        self._updating = False
        self.type_layout = QHBoxLayout()

        param_types = [
            self.gui_class_map[self.gui_types[t]].data_type for t in self.types
        ]
        self.data_type = reduce(lambda a, b: a | b, param_types)
        self.read_param()
        self._previous_value = self.value

        self.param_type = self._value_type()

        self.param_widget = None
        # Hidden widgets take no space, unlike in a QStackedLayout.
        self.widget_layout = QHBoxLayout()
        self.type_layout.addLayout(self.widget_layout, stretch=1)
        # Behind the value, so that the values of all parameters are aligned
        self.type_button = icon_button("type_str", "", self._choose_type)
        self.type_layout.addWidget(
            self.type_button, alignment=Qt.AlignmentFlag.AlignTop
        )
        self._init_type_guis()
        self._update_type_button()
        self.init_ui(self.type_layout)

    def _value_type(self) -> str:
        """Return the type whose widget shows the current value."""
        if self.value is None:
            return self.types[0]
        # Functions are stored as code, so other strings are only shown by the
        # callable widget if no other one fits, e.g. not "mean".
        types = sorted(self.types, key="callable".__eq__)
        if (
            isinstance(self.value, str)
            and "callable" in types
            and check_function_code(self.value)[0] is None
        ):
            return "callable"
        name = type(self.value).__name__
        if name in types:
            return name
        return next(
            (
                name
                for name in types
                if isinstance(
                    self.value, self.gui_class_map[self.gui_types[name]].data_type
                )
            ),
            self.types[0],
        )

    def _init_type_guis(self):
        for type_name in self.types:
            gui_class_name = self.gui_types[type_name]
            gui_class = self.gui_class_map[gui_class_name]
            is_callable_default = callable(self.default) or (
                type_name == "callable"
                and isinstance(self.default, str)
                and self.default.strip().startswith("lambda")
            )
            if (type_name == "callable" and is_callable_default) or (
                type_name != "callable"
                and isinstance(self.default, gui_class.data_type)
            ):
                default = self.default
            else:
                default = self.type_defaults[type_name]
            kwargs = {
                "data": {},
                "name": self.name,
                "function_name": self.function_name,
                "alias": self.alias,
                "default": default,
                "groupbox_layout": False,
                "none_select": False,
                "show_title": False,
                "description": self.description,
                "unit": self.unit,
                "parent_widget": self,
            }
            if type_name in self.type_kwargs:
                kwargs.update(self.type_kwargs[type_name])
            gui_instance = gui_class(**kwargs)
            gui_instance.data = self.data
            gui_instance.paramChanged.connect(self._child_changed)
            gui_instance.sizeChanging.connect(self.sizeChanging)
            self.gui_widgets[type_name] = gui_instance
            self.widget_layout.addWidget(gui_instance)
        if self.param_type not in self.gui_widgets:
            self.param_widget = self.gui_widgets[self.types[0]]
        else:
            self.param_widget = self.gui_widgets[self.param_type]
        for gui in self.gui_widgets.values():
            if gui is not self.param_widget:
                gui.hide()

    def _stored_value(self) -> Any:
        """Return the value in the data source without checking its type."""
        if isinstance(self.data, Controller):
            return self.data.parameter(self.name, function_name=self.function_name)
        return self.data.get(self.name, self.default)

    def _child_changed(self, value: Any) -> None:
        """Take over a value edited in the widget of the current type."""
        if self._updating or self.sender() is not self.param_widget:
            return
        self._value = value
        if value is not None:
            self._previous_value = value
        self.paramChanged.emit(value)

    def _fits(self, type_name: str, value: Any) -> bool:
        """Whether the widget of a type can show *value*."""
        gui_class = self.gui_class_map[self.gui_types[type_name]]
        if type_name == "callable":
            return isinstance(value, str) or callable(value)
        if gui_class is DualTupleGui:
            return _is_pair(value)
        if isinstance(value, bool):
            return type_name == "bool"
        return isinstance(value, gui_class.data_type)

    def _update_type_button(self) -> None:
        self.type_button.setIcon(icon(f"type_{self.param_type}"))
        self.type_button.setToolTip(
            f"Type: {self.param_type}. Click to choose another type."
        )
        self.type_button.setVisible(len(self.types) > 1)

    def _choose_type(self) -> None:
        """Open a menu with the types."""
        # With a parent inside a node, it would be drawn into the canvas.
        menu = QMenu(dialog_parent(self))
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        for index, name in enumerate(self.types):
            action = QAction(icon(f"type_{name}"), name, menu)
            action.setCheckable(True)
            action.setChecked(name == self.param_type)
            action.triggered.connect(lambda _=False, i=index: self.change_type(i))
            menu.addAction(action)
        self._type_menu = menu
        button = self.type_button
        menu.popup(screen_position(button, button.rect().bottomLeft()))

    def _show_type(self, type_name: str) -> None:
        """Show the widget of a type."""
        self.param_type = type_name
        self.param_widget.hide()
        self.param_widget = self.gui_widgets[type_name]
        self.param_widget.show()
        self._update_type_button()

    def change_type(self, type_idx: int) -> None:
        """Show the widget of another type, converting the value if possible."""
        self.sizeChanging.emit(True)
        try:
            self._show_type(self.types[type_idx])
            value = self.param_widget._load_from_data(self.name)
            if not self._fits(self.param_type, value):
                value = self.param_widget.default
            self.value = value
        finally:
            self.sizeChanging.emit(False)

    def _set_enabled(self, enabled: bool) -> None:
        """Disable only the value, as choosing a type sets a value again."""
        for gui in self.gui_widgets.values():
            gui.setEnabled(enabled)

    def _set_widget_value(self, value: Any) -> None:
        if not self._fits(self.param_type, value):
            fitting = next((t for t in self.types if self._fits(t, value)), None)
            if fitting is None:
                raise TypeError(
                    f"Value must be of type {self.data_type}, but got {type(value)}"
                )
            # E.g. a previous value or one set outside of this widget
            self.sizeChanging.emit(True)
            self._show_type(fitting)
            self.sizeChanging.emit(False)
        self._updating = True
        try:
            self.param_widget.value = value
        finally:
            self._updating = False
        # Some type widgets (e.g. CallableGui) transform the assigned value
        # (code string -> callable); keep self._value in sync with that.
        self._value = self.param_widget.value

    def _get_widget_value(self) -> Any:
        return self.param_widget.value

    def _save_to_data(self, name: str, value: Any) -> None:
        if value is not None and self.param_type == "callable":
            # Stored as code
            self.param_widget._save_to_data(name, value)
        else:
            super()._save_to_data(name, value)
