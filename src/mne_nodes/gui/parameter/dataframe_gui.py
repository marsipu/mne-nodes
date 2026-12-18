from typing import Any

import pandas as pd
from qtpy import compat
from qtpy.QtWidgets import QHBoxLayout

from mne_nodes.backend.exception_handling import get_exception_tuple
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog
from mne_nodes.gui.widgets.pandas_widgets import (
    DATAFRAME_FILE_FILTERS,
    EditPandasTable,
    read_dataframe_file,
)

from .param import Param, icon_button, show_preview, value_preview


class DataFrameGui(Param):
    """Parameter GUI to edit a pandas DataFrame or load one from a csv/xlsx file."""

    data_type = pd.DataFrame
    inline_none = True

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        self.cached_value = None
        self._edit_table = None

        df_layout = QHBoxLayout()
        self.value_label = value_preview()
        df_layout.addWidget(self.value_label)

        self.edit_bt = icon_button("table", "Edit the table", self.open_dialog)
        df_layout.addWidget(self.edit_bt)

        self.param_widget = icon_button(
            "open", "Load a table from a file", self.load_file
        )
        df_layout.addWidget(self.param_widget)
        df_layout.addWidget(self.clear_button())

        self.init_ui(df_layout)

    def open_dialog(self):
        self.restore_value()
        self._edit_table = EditPandasTable(self.value)
        dlg = SimpleDialog(
            self._edit_table,
            self,
            title=f"Setting {self.alias}",
            window_title=self.alias,
        )
        dlg.finished.connect(self._dialog_closed)
        dlg.open()

    def _dialog_closed(self):
        self.value = self._edit_table.dataframe
        self._edit_table = None

    def load_file(self):
        path, _ = compat.getopenfilename(
            dialog_parent(self), f"Load {self.alias}", filters=DATAFRAME_FILE_FILTERS
        )
        if not path:
            return
        try:
            data = read_dataframe_file(path)
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), dialog_parent(self), f"Could not load {path}"
            ).open()
            return
        self.value = data

    def _set_widget_value(self, value):
        if value is not None:
            self.cached_value = value
        rows, columns = value.shape
        show_preview(self.value_label, f"{rows} rows x {columns} cols")

    def _set_widget_none(self):
        show_preview(self.value_label, None)

    def _get_widget_value(self):
        if self.value is None:
            if self.cached_value is not None:
                value = self.cached_value
            else:
                value = pd.DataFrame()
        else:
            value = self.value

        return value
