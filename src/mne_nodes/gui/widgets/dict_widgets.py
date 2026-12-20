from qtpy.QtCore import QItemSelectionModel, Qt
from qtpy.QtWidgets import QTableView

from mne_nodes.gui.widget_models.dict_models import BaseDictModel, EditDictModel
from mne_nodes.gui.widgets.base import Base, ItemToolBar
from mne_nodes.logger import logger


class BaseDict(Base):
    def __init__(
        self,
        model,
        view,
        parent=None,
        title=None,
        resize_rows=False,
        resize_columns=False,
    ):
        super().__init__(model, view, parent, title)

        if resize_rows:
            model.layoutChanged.connect(self.view.resizeRowsToContents)
            model.layoutChanged.emit()
        if resize_columns:
            model.layoutChanged.connect(self.view.resizeColumnsToContents)
            model.layoutChanged.emit()

    def get_keyvalue_by_index(self, index):
        """For the given index, make an entry in item_dict with the data at
        index as key and a dict as value defining. if data is key or value and
        refering to the corresponding key/value of data depending on its type.

        Parameters
        ----------
        index: Index in Model
        """

        if index.column() == 0:
            counterpart_idx = index.sibling(index.row(), 1)
            key = self.model.getData(index)
            value = self.model.getData(counterpart_idx)
        else:
            counterpart_idx = index.sibling(index.row(), 0)
            key = self.model.getData(counterpart_idx)
            value = self.model.getData(index)

        return key, value

    def get_current(self):
        return self.get_keyvalue_by_index(self.view.currentIndex())

    def _current_changed(self, current_idx, previous_idx):
        current_data = self.get_keyvalue_by_index(current_idx)
        previous_data = self.get_keyvalue_by_index(previous_idx)

        self.currentChanged.emit(current_data, previous_data)

        logger.debug(f"Current changed from {current_data} to {previous_data}")

    def _selected_keyvalue(self, indexes):
        try:
            return {self.get_keyvalue_by_index(idx) for idx in indexes}
        except TypeError:
            return [self.get_keyvalue_by_index(idx) for idx in indexes]

    def get_selected(self):
        return self._selected_keyvalue(self.view.selectedIndexes())

    def _selection_changed(self):
        selected_data = self.get_selected()

        self.selectionChanged.emit(selected_data)

        logger.debug(f"Selection to {selected_data}")

    def select(self, keys, values, clear_selection=True):
        key_indices = [i for i, x in enumerate(self.model._data.keys()) if x in keys]
        value_indices = [
            i for i, x in enumerate(self.model._data.values()) if x in values
        ]

        if clear_selection:
            self.view.selectionModel().clearSelection()

        for idx in key_indices:
            index = self.model.createIndex(idx, 0)
            self.view.selectionModel().select(
                index, QItemSelectionModel.SelectionFlag.Select
            )

        for idx in value_indices:
            index = self.model.createIndex(idx, 1)
            self.view.selectionModel().select(
                index, QItemSelectionModel.SelectionFlag.Select
            )


class SimpleDict(BaseDict):
    """A Widget to display a Dictionary.

    Parameters
    ----------
    data : dict | None
        Input a pandas DataFrame with contents to display.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.
    resize_rows : bool
        Set True to resize the rows to contents.
    resize_columns : bool
        Set True to resize the columns to contents.
    """

    def __init__(
        self,
        data=None,
        parent=None,
        title=None,
        resize_rows=False,
        resize_columns=False,
    ):
        super().__init__(
            model=BaseDictModel(data),
            view=QTableView(),
            parent=parent,
            title=title,
            resize_rows=resize_rows,
            resize_columns=resize_columns,
        )


class EditDict(BaseDict):
    """A Widget to display and edit a Dictionary.

    Parameters
    ----------
    data : dict | None
        Input a pandas DataFrame with contents to display.
    ui_buttons : bool
        If to display Buttons or not.
    ui_button_pos: str
        The side on which to show the buttons,
         'right', 'left', 'top' or 'bottom'.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.
    resize_rows : bool
        Set True to resize the rows to contents.
    resize_columns : bool
        Set True to resize the columns to contents.
    fixed_rows : int
        The number of first rows that can't be removed, see
        ``set_fixed_rows``.
    """

    def __init__(
        self,
        data=None,
        ui_buttons=True,
        ui_button_pos="right",
        parent=None,
        title=None,
        resize_rows=False,
        resize_columns=False,
        fixed_rows=0,
    ):
        self.ui_buttons = ui_buttons
        self.ui_button_pos = ui_button_pos

        super().__init__(
            model=EditDictModel(data, fixed_rows=fixed_rows),
            view=QTableView(),
            parent=parent,
            title=title,
            resize_rows=resize_rows,
            resize_columns=resize_columns,
        )

    def init_ui(self):
        toolbar = None
        if self.ui_buttons:
            toolbar = ItemToolBar(self.ui_button_pos)
            toolbar.add_button("add", "Add an entry", self.add_row)
            toolbar.add_button("remove", "Remove the selected entries", self.remove_row)
        self.build_layout(toolbar)

    def add_row(self):
        """Add an item after the selected ones or at the end, and edit its key."""
        row = self.insert_position()
        self.model.insertRow(row)
        self.edit_new_item(self.model.index(row, 0))

    def new_item_edited(self, index):
        """Continue with the value of a new key, or remove it if empty."""
        if index.data(Qt.ItemDataRole.EditRole) in ("", None):
            self.model.removeRow(index.row())
        else:
            value = index.siblingAtColumn(1)
            self.view.setCurrentIndex(value)
            self.view.edit(value)

    def set_fixed_rows(self, count, editable=False):
        """Fix the first ``count`` rows, e.g. entries coming from elsewhere.

        Fixed rows can't be removed, new rows are added after them, and they are
        disabled unless ``editable``.
        """
        self.view.clearSelection()
        self.model.fixed_rows = count
        self.model.fixed_editable = editable
        self.model.layoutChanged.emit()

    def insert_position(self):
        """Return the row after the selected items and the fixed rows."""
        return max(super().insert_position(), self.model.fixed_rows)

    def remove_row(self):
        # From the bottom, since removing a row moves the rows below it.
        rows = {idx.row() for idx in self.view.selectionModel().selectedIndexes()}
        for row in sorted(rows, reverse=True):
            if row >= self.model.fixed_rows:
                self.model.removeRow(row)
