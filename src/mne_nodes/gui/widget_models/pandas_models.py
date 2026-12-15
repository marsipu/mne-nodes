from ast import literal_eval

import pandas as pd
from qtpy.QtCore import QAbstractItemModel, QAbstractTableModel, QModelIndex, Qt

from mne_nodes.logger import logger


class BasePandasModel(QAbstractTableModel):
    """Basic Model for pandas DataFrame.

    Parameters
    ----------
    data : pandas.DataFrame | None
        pandas DataFrame with contents to be displayed,
        defaults to empty DataFrame
    formatters : dict | None
        Functions returning the data of a cell value for a Qt item role, e.g.
        an icon for ``DecorationRole``. Without one, the display, edit and
        tooltip roles show the value as text. Sorting uses the ``UserRole``
        function as key if there is one.
    """

    def __init__(self, data=None, formatters=None, **kwargs):
        super().__init__(**kwargs)
        self.formatters = formatters or {}
        if data is None:
            self._data = pd.DataFrame([])
        elif not isinstance(data, pd.DataFrame):
            logger.warning(
                "BasePandasModel expects a pandas DataFrame for 'data', got %s. Initializing empty DataFrame.",
                type(data).__name__,
            )
            self._data = pd.DataFrame([])
        else:
            self._data = data

    def getData(self, index):
        if not index.isValid():
            return None
        return self._data.iloc[index.row(), index.column()]

    def data(self, index, role=None):
        if not index.isValid():
            return None
        if role in self.formatters:
            return self.formatters[role](self.getData(index))
        if role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.EditRole,
            Qt.ItemDataRole.ToolTipRole,
        ):
            value = self.getData(index)
            # Missing values, e.g. of new rows, as empty cells instead of "nan"
            if pd.api.types.is_scalar(value) and pd.isna(value):
                return ""
            return str(value)
        return None

    def headerData(self, idx, orientation, role=None):
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                return str(self._data.columns[idx])
            elif orientation == Qt.Orientation.Vertical:
                return str(self._data.index[idx])

    def rowCount(self, parent=None, *args, **kwargs):
        return len(self._data.index)

    def columnCount(self, parent=None, *args, **kwargs):
        return len(self._data.columns)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        """Sort the rows in place by a column, numbers before text."""
        kwargs = {
            "by": self._data.columns[column],
            "ascending": order == Qt.SortOrder.AscendingOrder,
            "kind": "stable",
            "inplace": True,
        }
        sort_key = self.formatters.get(Qt.ItemDataRole.UserRole)
        self.beginResetModel()
        try:
            if sort_key is None:
                self._data.sort_values(**kwargs)
            else:
                self._data.sort_values(
                    key=lambda values: values.map(sort_key), **kwargs
                )
        except TypeError:
            # Numbers and text cannot be compared directly.
            self._data.sort_values(
                key=lambda values: values.map(lambda v: (isinstance(v, str), v)),
                **kwargs,
            )
        self.endResetModel()


class EditPandasModel(BasePandasModel):
    """Editable TableModel for Pandas DataFrames.

    Parameters
    ----------
    data : pandas.DataFrame | None
        pandas DataFrame with contents to be displayed,
         defaults to empty DataFrame
    read_only_columns : Collection[str]
        Names of columns that cannot be edited.
    parse_values : bool
        Convert edited text to Python literals, e.g. numbers. Disable to keep
        text such as labels unchanged. Text in string columns is always kept.

    Notes
    -----
    The reference of the original input-DataFrame is lost
     when edited by this Model,
    you need to retrieve it directly from the model after editing
    """

    def __init__(self, data=None, read_only_columns=(), parse_values=True, **kwargs):
        super().__init__(data, **kwargs)
        self.read_only_columns = set(read_only_columns)
        self.parse_values = parse_values

    def setData(self, index, value, role=None):
        if role == Qt.ItemDataRole.EditRole:
            dtype = self._data.dtypes.iloc[index.column()]
            try:
                if self.parse_values and not isinstance(dtype, pd.StringDtype):
                    value = literal_eval(value)
                # List or Dictionary not allowed here as PandasDataFrame-Item
                if isinstance(value, (dict, list)):
                    value = str(value)
            except (SyntaxError, ValueError):
                pass
            self._data.iloc[index.row(), index.column()] = value
            self.dataChanged.emit(index, index, [role])
            return True

        return False

    def setHeaderData(self, index, orientation, value, role=Qt.ItemDataRole.EditRole):
        if role == Qt.ItemDataRole.EditRole:
            if orientation == Qt.Orientation.Vertical:
                # DataFrame.rename does rename all duplicate indices
                # if existent, that's why the index is reassigned directly
                new_index = list(self._data.index)
                new_index[index] = value
                self._data.index = new_index
                self.headerDataChanged.emit(Qt.Orientation.Vertical, index, index)
                return True

            elif orientation == Qt.Orientation.Horizontal:
                # DataFrame.rename does rename all duplicate columns
                # if existent, that's why the columns are reassigned directly
                new_columns = list(self._data.columns)
                new_columns[index] = value
                self._data.columns = new_columns
                self.headerDataChanged.emit(Qt.Orientation.Horizontal, index, index)
                return True

        return False

    def flags(self, index):
        flags = QAbstractItemModel.flags(self, index)
        if self._data.columns[index.column()] in self.read_only_columns:
            return flags
        return flags | Qt.ItemFlag.ItemIsEditable

    def set_row(self, row, values):
        """Set cells of a row by column label and update the views."""
        for column, value in values.items():
            self._data.iloc[row, self._data.columns.get_loc(column)] = value
        self.dataChanged.emit(
            self.index(row, 0), self.index(row, self.columnCount() - 1)
        )

    def set_column(self, column, values):
        """Set all cells of a column by its label and update the views."""
        position = self._data.columns.get_loc(column)
        self._data.iloc[:, position] = values
        self.dataChanged.emit(
            self.index(0, position), self.index(self.rowCount() - 1, position)
        )

    def append_rows(self, rows):
        """Append the rows of a DataFrame with the same columns."""
        if rows.empty:
            return
        first = len(self._data.index)
        self.beginInsertRows(QModelIndex(), first, first + len(rows.index) - 1)
        self._data = rows if self._data.empty else pd.concat([self._data, rows])
        self.endInsertRows()

    def insertRows(self, row, count, parent=None, *args, **kwargs):
        self.beginInsertRows(parent or QModelIndex(), row, row + count - 1)
        add_data = pd.DataFrame(columns=self._data.columns, index=[*range(count)])
        if row == 0:
            self._data = pd.concat([add_data, self._data])
        elif row == len(self._data.index):
            self._data = pd.concat([self._data, add_data])
        else:
            self._data = pd.concat(
                [self._data.iloc[:row], add_data, self._data.iloc[row:]]
            )
        self.endInsertRows()

        return True

    def insertColumns(self, column, count, parent=None, *args, **kwargs):
        self.beginInsertColumns(parent or QModelIndex(), column, column + count - 1)
        add_data = pd.DataFrame(index=self._data.index, columns=[*range(count)])
        if column == 0:
            self._data = pd.concat([add_data, self._data], axis=1)
        elif column == len(self._data.columns):
            self._data = pd.concat([self._data, add_data], axis=1)
        else:
            self._data = pd.concat(
                [self._data.iloc[:, :column], add_data, self._data.iloc[:, column:]],
                axis=1,
            )
        self.endInsertColumns()

        return True

    def removeRows(self, row, count, parent=None, *args, **kwargs):
        self.beginRemoveRows(parent or QModelIndex(), row, row + count - 1)
        # Can't use DataFrame.drop() here,
        # because there could be rows with similar index-labels
        if row == 0:
            self._data = self._data.iloc[row + count :]
        elif row + count >= len(self._data.index):
            self._data = self._data.iloc[:row]
        else:
            self._data = pd.concat(
                [self._data.iloc[:row], self._data.iloc[row + count :]]
            )
        self.endRemoveRows()

        return True

    def removeColumns(self, column, count, parent=None, *args, **kwargs):
        self.beginRemoveColumns(parent or QModelIndex(), column, column + count - 1)
        # Can't use DataFrame.drop() here,
        # because there could be columns with similar column-labels
        if column == 0:
            self._data = self._data.iloc[:, column + count :]
        elif column + count >= len(self._data.columns):
            self._data = self._data.iloc[:, :column]
        else:
            self._data = pd.concat(
                [self._data.iloc[:, :column], self._data.iloc[:, column + count :]],
                axis=1,
            )
        self.endRemoveColumns()

        return True
