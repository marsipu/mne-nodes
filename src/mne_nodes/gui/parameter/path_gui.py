from pathlib import Path
from typing import Any, Literal

from qtpy import compat
from qtpy.QtWidgets import QHBoxLayout, QLabel, QPushButton

from mne_nodes.gui.widget_registry import dialog_parent

from .param import Param


class PathGui(Param):
    data_type = Path

    def __init__(self, pick_mode: Literal["file", "directory"] = "file", **kwargs: Any):
        super().__init__(**kwargs)

        self.pick_mode = pick_mode
        self._path = None
        layout = QHBoxLayout()
        self.display_widget = QLabel()
        layout.addWidget(self.display_widget)
        self.param_widget = QPushButton("Pick Path")
        self.param_widget.clicked.connect(self._pick_path)
        layout.addWidget(self.param_widget)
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
        self.display_widget.setText(str(value))

    def _get_widget_value(self):
        if self._path in (None, ""):
            return None
        return Path(self._path)
