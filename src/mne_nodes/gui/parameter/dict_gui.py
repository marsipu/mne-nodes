from typing import Any

from qtpy.QtWidgets import QHBoxLayout

from mne_nodes.gui.widgets.dict_widgets import EditDict
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog

from .param import Param, icon_button, show_preview, value_preview
from .utils import convert_dict_to_string


class DictGui(Param):
    data_type = dict
    inline_none = True

    def __init__(self, value_string_length: int | None = 30, **kwargs: Any):
        super().__init__(**kwargs)
        self.value_string_length = value_string_length
        self.cached_value = None

        dict_layout = QHBoxLayout()
        self.value_label = value_preview()
        dict_layout.addWidget(self.value_label)
        self.param_widget = icon_button("edit", "Edit the entries", self.open_dialog)
        dict_layout.addWidget(self.param_widget)
        dict_layout.addWidget(self.clear_button())
        self.init_ui(dict_layout)

    def open_dialog(self):
        self.restore_value()
        dlg = SimpleDialog(
            EditDict(self.value),
            self,
            title=f"Setting {self.alias}",
            window_title=self.alias,
        )
        dlg.finished.connect(self._update_param)
        dlg.open()

    def _set_widget_value(self, value):
        if value is not None:
            self.cached_value = value
        show_preview(
            self.value_label,
            convert_dict_to_string(value, self.unit, self.value_string_length),
        )

    def _set_widget_none(self):
        show_preview(self.value_label, None)

    def _get_widget_value(self):
        if self.value is None:
            if self.cached_value:
                value = self.cached_value
            else:
                value = {}
        else:
            value = self.value

        return value
