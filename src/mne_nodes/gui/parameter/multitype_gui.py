from collections.abc import Sequence
from datetime import UTC, datetime
from functools import reduce
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from qtpy.QtCore import Signal
from qtpy.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy

from .array_gui import ArrayGui
from .bool_gui import BoolGui
from .callable_gui import CallableGui
from .checklist_gui import CheckListGui
from .color_gui import ColorGui
from .combo_gui import ComboGui
from .dataframe_gui import DataFrameGui
from .datetime_gui import DateTimeGui
from .dict_gui import DictGui
from .dual_tuple_gui import DualTupleGui
from .float_gui import FloatGui
from .int_gui import IntGui
from .list_gui import ListGui
from .param import Param
from .path_gui import PathGui
from .slice_gui import SliceGui
from .slider_gui import SliderGui
from .string_gui import StringGui
from .tuple_gui import TupleGui


class MultiTypeGui(Param):
    """Parameter GUI for values of several types, with a widget for each type."""

    # Emitted with True before and False after showing the widget of another type,
    # which has another size
    typeChanging = Signal(bool)

    def __init__(
        self,
        types: Sequence[str] | None = None,
        type_kwargs: dict[str, dict[str, Any]] | None = None,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self.types = (
            list(types)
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
            "callable": "lambda: None",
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
            # Pairs like (fmin, fmax) are edited in place, other tuples in a dialog
            "tuple": (
                "TupleGui"
                if isinstance(self.default, tuple) and len(self.default) != 2
                else "DualTupleGui"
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
            "CallableGui": CallableGui,
        }
        self.gui_widgets = {}
        self.type_layout = QHBoxLayout()

        if "type" in self.types or type in self.types:
            pass
        for t in self.types:
            if t not in self.gui_types:
                pass
        param_types = [
            self.gui_class_map[self.gui_types[t]].data_type for t in self.types
        ]
        self.data_type = reduce(lambda a, b: a | b, param_types)
        self.read_param()
        self._previous_value = self.value

        self.param_type = type(self.value).__name__
        if self.param_type == "NoneType":
            self.param_type = self.types[0]
        elif self.param_type not in self.types:
            self.param_type = next(
                (
                    name
                    for name in self.types
                    if isinstance(
                        self.value, self.gui_class_map[self.gui_types[name]].data_type
                    )
                ),
                self.types[0],
            )

        self.param_widget = None
        self.type_cmbx = QComboBox()
        self.type_cmbx.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum
        )
        self.type_cmbx.addItems(self.types)
        self.type_cmbx.activated.connect(self.change_type)
        self.type_cmbx.setCurrentText(self.param_type)
        self.type_layout.addWidget(self.type_cmbx)
        # Hidden widgets take no space, unlike in a QStackedLayout.
        self.widget_layout = QHBoxLayout()
        self.type_layout.addLayout(self.widget_layout)
        self._init_type_guis()
        self.init_ui(self.type_layout)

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
            gui_instance.paramChanged.connect(lambda x: self.paramChanged.emit(x))
            self.gui_widgets[type_name] = gui_instance
            self.widget_layout.addWidget(gui_instance)
        if self.param_type not in self.gui_widgets:
            self.param_widget = self.gui_widgets[self.types[0]]
        else:
            self.param_widget = self.gui_widgets[self.param_type]
        for gui in self.gui_widgets.values():
            if gui is not self.param_widget:
                gui.hide()

    def change_type(self, type_idx):
        self.typeChanging.emit(True)
        try:
            self.param_type = self.types[type_idx]
            self.param_widget.hide()
            self.param_widget = self.gui_widgets[self.param_type]
            self.param_widget.show()
            self.value = self.param_widget._load_from_data(self.name)
        finally:
            self.typeChanging.emit(False)

    def _set_widget_value(self, value):
        if not isinstance(value, self.param_widget.data_type):
            raise TypeError(
                f"Value must be of type {self.param_widget.data_type}, "
                f"but got {type(value)}"
            )
        self.param_widget.value = value
        # Some type widgets (e.g. CallableGui) transform the assigned value
        # (code string -> callable); keep self._value in sync with that.
        self._value = self.param_widget.value

    def _get_widget_value(self):
        return self.param_widget.value
