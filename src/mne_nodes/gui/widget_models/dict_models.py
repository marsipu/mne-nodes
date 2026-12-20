from ast import literal_eval

from qtpy.QtCore import QAbstractItemModel, QAbstractTableModel, QModelIndex, Qt

from mne_nodes.logger import logger


class BaseDictModel(QAbstractTableModel):
    """Basic Model for Dictonaries.

    Parameters
    ----------
    data : dict | OrderedDict | None
        Dictionary with keys and values to be displayed,
         default to empty Dictionary

    Notes
    -----
    Python 3.7 is required to ensure order in dictionary
     when inserting a normal dict (or use OrderedDict)
    """

    def __init__(self, data=None, **kwargs):
        super().__init__(**kwargs)
        if data is None:
            self._data = {}
        elif not isinstance(data, dict):
            logger.warning(
                "BaseDictModel expects a dict for 'data', got %s. Initializing empty dict.",
                type(data).__name__,
            )
            self._data = {}
        else:
            self._data = data

    def getData(self, index):
        if not index.isValid() or not 0 <= index.row() < len(self._data):
            return None
        if index.column() == 0:
            return list(self._data.keys())[index.row()]
        if index.column() == 1:
            return list(self._data.values())[index.row()]
        return None

    def data(self, index, role=None):
        if role == Qt.ItemDataRole.DisplayRole or role == Qt.ItemDataRole.EditRole:
            return str(self.getData(index))

    def headerData(self, idx, orientation, role=None):
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                if idx == 0:
                    return "Key"
                elif idx == 1:
                    return "Value"
            elif orientation == Qt.Orientation.Vertical:
                return str(idx)

    def rowCount(self, parent=None, *args, **kwargs):
        return len(self._data)

    def columnCount(self, parent=None, *args, **kwargs):
        return 2


class EditDictModel(BaseDictModel):
    """An editable model for Dictionaries.

    Parameters
    ----------
    data : dict | OrderedDict | None
        Dictionary with keys and values to be displayed,
         default to empty Dictionary

    only_edit : 'keys' | 'values' | None
        Makes only keys or only values editable. Both are editable if None.
    fixed_rows : int
        The number of first rows that are disabled, e.g. entries coming from
        elsewhere, unless ``fixed_editable``.
    fixed_editable : bool
        Whether the fixed rows can be edited.

    Notes
    -----
    Python 3.7 is required to ensure order in dictionary
     when inserting a normal dict (or use OrderedDict)
    """

    def __init__(
        self, data=None, only_edit=None, fixed_rows=0, fixed_editable=False, **kwargs
    ):
        super().__init__(data, **kwargs)
        self.only_edit = only_edit
        self.fixed_rows = fixed_rows
        self.fixed_editable = fixed_editable

    def _set_items(self, items):
        """Replace the items in order, keeping the dictionary reference."""
        self._data.clear()
        self._data.update(items)

    def setData(self, index, value, role=None):
        if role == Qt.ItemDataRole.EditRole:
            try:
                value = literal_eval(value)
            except (SyntaxError, ValueError):
                pass
            items = list(self._data.items())
            key, old_value = items[index.row()]
            if index.column() == 0:
                # Another key with this name would be overwritten.
                if value != key and value in self._data:
                    logger.warning("The key %r exists already.", value)
                    return False
                items[index.row()] = (value, old_value)
            elif index.column() == 1:
                items[index.row()] = (key, value)
            else:
                return False
            # Keep the order instead of moving a renamed key to the end.
            self._set_items(items)
            self.dataChanged.emit(index, index, [role])
            return True

        return False

    def flags(self, index):
        if index.row() < self.fixed_rows and not self.fixed_editable:
            return Qt.ItemFlag.NoItemFlags
        if (
            not self.only_edit
            or index.column() == 0
            and self.only_edit == "keys"
            or index.column() == 1
            and self.only_edit == "values"
        ):
            return QAbstractItemModel.flags(self, index) | Qt.ItemFlag.ItemIsEditable
        else:
            return QAbstractItemModel.flags(self, index)

    def insertRows(self, row, count, parent=None, *args, **kwargs):
        self.beginInsertRows(parent or QModelIndex(), row, row + count - 1)
        items = list(self._data.items())
        keys = set(self._data)
        n = 0
        for position in range(row, row + count):
            # An empty key to enter, or a placeholder if that is taken
            key = ""
            while key in keys:
                key = f"__new{n}__"
                n += 1
            keys.add(key)
            items.insert(position, (key, ""))
        self._set_items(items)
        self.endInsertRows()

        return True

    def removeRows(self, row, count, parent=None, *args, **kwargs):
        self.beginRemoveRows(parent or QModelIndex(), row, row + count - 1)
        items = list(self._data.items())
        del items[row : row + count]
        self._set_items(items)
        self.endRemoveRows()

        return True
