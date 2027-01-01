"""Parameter GUI widgets split into dedicated modules."""

from importlib import import_module

from .array_gui import ArrayGui
from .bool_gui import BoolGui
from .callable_gui import CallableGui
from .checklist_gui import CheckListGui
from .code_gui import CodeGui
from .color_gui import ColorDictGui, ColorGui
from .colormap_gui import ColormapGui
from .combo_gui import ComboGui
from .condition_gui import ConditionGui
from .dataframe_gui import DataFrameGui
from .datetime_gui import DateTimeGui
from .dict_gui import DictGui
from .dual_tuple_gui import DualTupleGui
from .float_gui import FloatGui
from .int_gui import IntGui
from .label_gui import LabelDialog, LabelGui
from .list_gui import ListGui
from .multitype_gui import MultiTypeGui
from .param import Param, align_titles
from .parameter_form import FormParameter, ParameterForm, ParameterSource
from .path_gui import PathGui
from .slice_gui import SliceGui
from .slider_gui import SliderGui
from .string_gui import StringGui
from .tuple_gui import TupleGui
from .utils import convert_dict_to_string, convert_list_to_string, eval_param

__all__ = [
    "ArrayGui",
    "BoolGui",
    "CallableGui",
    "CheckListGui",
    "CodeGui",
    "ColorDictGui",
    "ColorGui",
    "ColormapGui",
    "ComboGui",
    "ConditionGui",
    "DataFrameGui",
    "DateTimeGui",
    "DictGui",
    "DualTupleGui",
    "FloatGui",
    "FormParameter",
    "IntGui",
    "LabelDialog",
    "LabelGui",
    "ListGui",
    "MultiTypeGui",
    "Param",
    "ParameterForm",
    "ParameterSource",
    "PathGui",
    "SliceGui",
    "SliderGui",
    "StringGui",
    "TupleGui",
    "align_titles",
    "convert_dict_to_string",
    "convert_list_to_string",
    "eval_param",
    "gui_class",
]


def gui_class(name: str) -> type[Param]:
    """Return the class of a parameter widget named in a plugin configuration.

    Parameters
    ----------
    name : str
        The name of a class exported here, or ``module:class`` for a widget of a
        plugin, e.g. ``my_plugin.widgets:FilterGui``.
    """
    module, separator, class_name = name.partition(":")
    if separator:
        return getattr(import_module(module), class_name)
    return globals()[name]
