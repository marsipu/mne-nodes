"""The public widgets of mne-nodes for plugins and other applications.

Everything listed here keeps working in later versions, unlike the modules in
``mne_nodes.gui``, which can change at any time. See the page "Widgets for developers"
of the documentation for examples.
"""

from mne_nodes.backend.function_parser import hint_config
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.code_editor import CodeEditor
from mne_nodes.gui.gui_theme import (
    CODE_FONT_FAMILY,
    app_font,
    code_font,
    set_app_font_size,
    set_app_theme,
    set_style_property,
    theme_color,
    theme_window,
)
from mne_nodes.gui.gui_utils import fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.parameter import (
    ArrayGui,
    BoolGui,
    CheckListGui,
    CodeGui,
    ColorGui,
    ColormapGui,
    ComboGui,
    DataFrameGui,
    DateTimeGui,
    DictGui,
    DualTupleGui,
    FloatGui,
    FormParameter,
    IntGui,
    ListGui,
    MultiTypeGui,
    Param,
    ParameterForm,
    ParameterSource,
    PathGui,
    SliceGui,
    SliderGui,
    StringGui,
    TupleGui,
    gui_class,
)
from mne_nodes.gui.parameter.param import icon_button, show_preview, value_preview
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets import (
    CheckList,
    EditDict,
    EditList,
    EditPandasTable,
    SimpleDialog,
    SimpleDict,
    SimpleList,
    SimplePandasTable,
)

__all__ = [
    "CODE_FONT_FAMILY",
    "ArrayGui",
    "BaseDialog",
    "BoolGui",
    "CheckList",
    "CheckListGui",
    "CodeEditor",
    "CodeGui",
    "ColorGui",
    "ColormapGui",
    "ComboGui",
    "DataFrameGui",
    "DateTimeGui",
    "DictGui",
    "DualTupleGui",
    "EditDict",
    "EditList",
    "EditPandasTable",
    "FloatGui",
    "FormParameter",
    "IntGui",
    "ListGui",
    "MultiTypeGui",
    "Param",
    "ParameterForm",
    "ParameterSource",
    "PathGui",
    "SimpleDialog",
    "SimpleDict",
    "SimpleList",
    "SimplePandasTable",
    "SliceGui",
    "SliderGui",
    "StringGui",
    "TupleGui",
    "app_font",
    "code_font",
    "dialog_parent",
    "fit_to_window",
    "gui_class",
    "hint_config",
    "icon",
    "icon_button",
    "set_app_font_size",
    "set_app_theme",
    "set_style_property",
    "show_preview",
    "theme_color",
    "theme_window",
    "value_preview",
]
