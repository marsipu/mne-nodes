from pathlib import Path
from typing import Any, Literal

from qtpy import compat
from qtpy.QtWidgets import QHBoxLayout

from mne_nodes.gui.widget_registry import dialog_parent

from .param import Param, icon_button, show_preview, value_preview


class PathGui(Param):
    data_type = Path
    inline_none = True

    def __init__(self, pick_mode: Literal["file", "directory"] = "file", **kwargs: Any):
        super().__init__(**kwargs)

        self.pick_mode = pick_mode
        self._path = None
        layout = QHBoxLayout()
        self.display_widget = value_preview()
        layout.addWidget(self.display_widget)
        icon = "file" if pick_mode == "file" else "folder"
        self.param_widget = icon_button(icon, f"Choose a {pick_mode}", self._pick_path)
        layout.addWidget(self.param_widget)
        layout.addWidget(self.clear_button())
        self.init_ui(layout)

    def _pick_path(self):
        if self.pick_mode == "file":
            self._path = compat.getopenfilename(
                dialog_parent(self), self.description or ""
            )[0]
        else:
            self._path = compat.getexistingdirectory(
                dialog_parent(self), self.description or ""
            )
        self.value = Path(self._path)

    def _set_widget_value(self, value):
        self._path = str(value)
        show_preview(self.display_widget, Path(value).name or str(value))
        self.display_widget.setToolTip(str(value))

    def _set_widget_none(self):
        self._path = None
        show_preview(self.display_widget, None)
        self.display_widget.setToolTip("")

    def _get_widget_value(self):
        if self._path in (None, ""):
            return None
        return Path(self._path)
