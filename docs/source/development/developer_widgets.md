# Widgets for developers

`mne_nodes.widgets` contains the widgets of mne-nodes which plugins and other Qt
applications can use. Everything in this module stays compatible in later versions.
The modules in `mne_nodes.gui` are internal and can change at any time, so import only
from `mne_nodes.widgets`.

| Names | Purpose |
| --- | --- |
| `IntGui`, `FloatGui`, `ComboGui`, `ListGui`, `PathGui`, `MultiTypeGui`, ... | Edit a single parameter |
| `Param` | Base class of these widgets, for your own ones |
| `ParameterForm`, `FormParameter`, `ParameterSource` | Edit many parameters, with sections, a search and descriptions |
| `hint_config`, `gui_class` | Choose the widget for a type hint or by its name |
| `EditList`, `CheckList`, `EditDict`, `EditPandasTable`, ... | Edit lists, dictionaries and tables |
| `BaseDialog`, `SimpleDialog`, `dialog_parent`, `fit_to_window` | Dialogs, see the [rules for dialogs](gui_rules.md#dialogs) |
| `icon_button`, `value_preview`, `show_preview`, `icon`, `CodeEditor` | Parts of your own widgets |
| `set_app_theme`, `set_app_font_size`, `theme_window`, `theme_color`, `app_font`, `code_font`, `set_style_property` | The [style](widgets.md#styling) of mne-nodes |

## A single parameter

Parameter widgets read their value from a dictionary and write changes back to it:

```python
from mne_nodes.widgets import FloatGui

settings = {"l_freq": 1.0}
widget = FloatGui(data=settings, name="l_freq", none_select=True, unit="Hz")
widget.paramChanged.connect(print)
```

## A widget for your plugin

Derive it from `Param`, set `data_type`, and implement how the value is shown and read.
In the [configuration of the plugin](plugin_format.md), name it as `"module:class"`,
e.g. `"gui": "my_plugin.widgets:PercentGui"`:

```python
from mne_nodes.widgets import Param
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QHBoxLayout, QSlider


class PercentGui(Param):
    """Choose a percentage with a slider."""

    data_type = int

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.valueChanged.connect(self._on_widget_changed)
        layout = QHBoxLayout()
        layout.addWidget(self.slider)
        self.init_ui(layout)

    def _set_widget_value(self, value):
        self.slider.setValue(value)

    def _get_widget_value(self):
        return self.slider.value()
```

These methods and `_on_widget_changed` belong to the public interface, too, despite
their underscore.

## A form for many parameters

`ParameterForm` is also the window with the parameters of a node. `hint_config` returns
the widget for a type hint, in the format of plugin configurations:

```python
from typing import Literal

from mne_nodes.widgets import (
    FormParameter,
    ParameterForm,
    ParameterSource,
    hint_config,
    set_app_theme,
    theme_window,
)
from qtpy.QtWidgets import QApplication

app = QApplication([])
set_app_theme()
configs = {
    "l_freq": {**hint_config(float | None), "default": None},
    "method": {**hint_config(Literal["fir", "iir"]), "default": "fir"},
    "n_jobs": {"gui": "IntGui", "default": 1, "min_val": 1},
}
parameters = [
    FormParameter("l_freq", ("Filter",), summary="The lower frequency in Hz."),
    FormParameter("method", ("Filter",), summary="The kind of filter."),
    FormParameter("n_jobs", ("General",), summary="Number of parallel jobs."),
]
values = {"l_freq": 1.0}
form = ParameterForm(parameters, ParameterSource(values, configs))
theme_window(form)
form.show()
app.exec()
print(values)
```

To keep the values elsewhere, e.g. in a file, derive from `ParameterSource` and override
its methods. To let the user link parameters, set `can_link` and implement `links` and
`edit_links`.
