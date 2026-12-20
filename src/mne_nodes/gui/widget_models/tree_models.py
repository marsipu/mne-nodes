from ast import literal_eval

from qtpy.QtCore import QAbstractItemModel, QModelIndex, Qt, Signal

from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.logger import logger


class TreeItem:
    """TreeItem for TreeModel.

    Parameters
    ----------
    data : list
        List with data for the item, first element is the key,
        the rest are empty strings for additional columns
    parent : TreeItem or None
        Parent item, defaults to None for root item
    path : tuple | None
        The keys leading to the item in the nested dictionary, if it has any.
    """

    def __init__(self, data, parent=None, path=None):
        self._data = data
        self._parent = parent
        self._children = []
        self.path = path
        # The values of the leaves at or below this item, if they are checkable
        self.leaves = []

    def set_path(self, path):
        """Set the key path of the item and its children, e.g. after a rename."""
        self.path = path
        for child in self._children:
            if child.path is not None:
                child.set_path((*path, child.path[-1]))

    def child(self, number):
        if 0 <= number < len(self._children):
            return self._children[number]

    def childCount(self):
        return len(self._children)

    def row(self):
        if self._parent:
            return self._parent._children.index(self)
        return 0

    def columnCount(self):
        return len(self._data)

    def data(self, column):
        if 0 <= column < len(self._data):
            return self._data[column]


def _evaluate(text):
    """Return entered text as a Python literal if possible, e.g. a number."""
    try:
        return literal_eval(text)
    except (SyntaxError, ValueError):
        return text


def rename_key(data, old, new):
    """Rename a key of a dictionary in place, keeping its position."""
    items = [(new if key == old else key, value) for key, value in data.items()]
    data.clear()
    data.update(items)


def _is_rows(value):
    """Return whether a value is a non-empty list of rows."""
    return (
        isinstance(value, (list, tuple))
        and bool(value)
        and all(isinstance(row, (list, tuple)) for row in value)
    )


class TreeModel(QAbstractItemModel):
    """A model for displaying hierarchical dictionary data with unlimited
    depth.

    Parameters
    ----------
    data : dict
        Dictionary with hierarchical data to be displayed. A value that is a
        list of lists or tuples is shown as child rows with one column per
        element, e.g. a table grouped by its keys.
    headers : list[str] | None
        Headers for the columns. If None, default headers will be used.
    parent : QWidget | None
        Parent widget
    item_counts : bool
        Show the number of children next to each branch.
    editable : bool
        Edit keys and the values of leaves in place, e.g. by double-clicking.
    icons : dict[str, QIcon] | None
        Icons shown next to cells by their text, e.g. a symbol for a status.
    checked : list | None
        Make leaves checkable: the list holds the values of the checked leaves
        and is edited in place. Checking a branch checks all leaves below it.
    value_tooltips : bool
        Show the value of a leaf as tooltip of its key, e.g. if only keys are
        shown.
    tooltips : dict | None
        Tooltips of leaves by their value.
    dimmed : set of tuple | None
        Key paths of branches shown dimmed with their items, which stay usable,
        e.g. those not applying to the current selection.
    """

    # The checked leaf values, after the user checked or unchecked items
    checkedChanged = Signal(list)

    def __init__(
        self,
        data=None,
        headers=None,
        parent=None,
        item_counts=True,
        editable=False,
        icons=None,
        checked=None,
        value_tooltips=False,
        tooltips=None,
        dimmed=None,
    ):
        super().__init__(parent)
        self.value_tooltips = value_tooltips
        self.tooltips = tooltips or {}
        self.dimmed = dimmed or set()
        self.item_counts = item_counts
        self.editable = editable
        self.icons = icons or {}
        self.checkable = checked is not None
        if self.checkable:
            self._checked = checked
        if data is None:
            self._data = {}
        elif not isinstance(data, dict):
            logger.warning(
                "TreeModel expects a dict for 'data', got %s. Initializing empty dict.",
                type(data).__name__,
            )
            self._data = {}
        else:
            self._data = data

        # Default headers for key-value pairs
        if headers is None:
            self._headers = ["Key", "Value"]
        else:
            self._headers = headers

        self._parent = parent

        # Create the root item
        self.root_item = self._build_tree(self._data)

    def rebuild_tree(self):
        """Rebuild the internal tree from ``self._data`` and notify views."""
        # A reset, since indexes of the old items must not be used any more.
        self.beginResetModel()
        self.root_item = self._build_tree(self._data)
        self.endResetModel()

    def _branch_data(self, key, children):
        return [key, f"{len(children)} items" if self.item_counts else ""]

    def _build_tree(self, data):
        """Build the tree structure from the hierarchical dictionary data."""
        root = TreeItem(self._headers)

        def add_items(parent_item, dict_data, path=()):
            for key, value in dict_data.items():
                item_path = (*path, key)
                # For each key-value pair, create a tree item
                if _is_rows(value):
                    child = TreeItem(
                        self._branch_data(key, value), parent_item, item_path
                    )
                    parent_item._children.append(child)
                    for row in value:
                        child._children.append(TreeItem(list(map(str, row)), child))
                elif isinstance(value, dict):
                    # If value is a dictionary, create a branch
                    child = TreeItem(
                        self._branch_data(key, value), parent_item, item_path
                    )
                    parent_item._children.append(child)
                    # Recursively add children
                    add_items(child, value, item_path)
                else:
                    # If value is not a dictionary, create a leaf
                    child = TreeItem([key, str(value)], parent_item, item_path)
                    child.leaves = [value]
                    parent_item._children.append(child)

        def collect_leaves(item):
            for child in item._children:
                item.leaves += collect_leaves(child)
            return item.leaves

        # Start building the tree
        add_items(root, data)
        if self.checkable:
            collect_leaves(root)
        return root

    def _value(self, path):
        """Return the value at a key path in the nested dictionary."""
        value = self._data
        for key in path:
            value = value[key]
        return value

    def _is_editable(self, index):
        """Return whether a key, or the value of a leaf, is at the index."""
        path = index.internalPointer().path
        if path is None:
            return False
        if index.column() == 0:
            return True
        value = self._value(path)
        return index.column() == 1 and not (isinstance(value, dict) or _is_rows(value))

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        """Rename a key or change the value of a leaf in the dictionary."""
        if role == Qt.ItemDataRole.CheckStateRole and self._is_checkable(index):
            leaves = index.internalPointer().leaves
            # In PyQt5 value is an integer, in PySide6 it is a Qt.CheckState
            if value in (Qt.CheckState.Checked, 2):
                self._checked += [leaf for leaf in leaves if leaf not in self._checked]
            else:
                unchecked = set(leaves)
                self._checked[:] = [
                    leaf for leaf in self._checked if leaf not in unchecked
                ]
            self.checked_changed()
            self.checkedChanged.emit(self._checked)
            return True
        if not (
            role == Qt.ItemDataRole.EditRole
            and self.editable
            and self._is_editable(index)
        ):
            return False
        value = _evaluate(value)
        item = index.internalPointer()
        *parent_path, key = item.path
        parent = self._value(parent_path)
        if index.column() == 0:
            # Another key with this name would be overwritten.
            if value != key and value in parent:
                logger.warning("The key %r exists already.", value)
                return False
            rename_key(parent, key, value)
            item.set_path((*parent_path, value))
            item._data[0] = value
        else:
            parent[key] = value
            item._data[1] = str(value)
        self.dataChanged.emit(index, index)
        return True

    def getData(self, index):
        """Get data at the specified index.

        This method is required by the Base widget class.
        """
        if not index.isValid():
            return None

        item = index.internalPointer()
        return item.data(index.column())

    def data(self, index, role=None):
        if not index.isValid():
            return None

        if role == Qt.ItemDataRole.DisplayRole:
            item = index.internalPointer()
            return item.data(index.column())
        if role == Qt.ItemDataRole.EditRole:
            value = index.internalPointer().data(index.column())
            return "" if value is None else str(value)
        if role == Qt.ItemDataRole.DecorationRole and self.icons:
            return self.icons.get(index.internalPointer().data(index.column()))
        if role == Qt.ItemDataRole.ToolTipRole:
            item = index.internalPointer()
            if not item._children and item.path is not None:
                if self.tooltips and item.leaves:
                    return self.tooltips.get(item.leaves[0])
                if self.value_tooltips:
                    return item.data(1)
        if role == Qt.ItemDataRole.ForegroundRole and self.dimmed:
            path = index.internalPointer().path or ()
            if any(path[:length] in self.dimmed for length in range(1, len(path) + 1)):
                return theme_color("text_disabled")
        if role == Qt.ItemDataRole.CheckStateRole and self._is_checkable(index):
            leaves = index.internalPointer().leaves
            checked = set(self._checked)
            count = sum(leaf in checked for leaf in leaves)
            if count == 0:
                return Qt.CheckState.Unchecked
            if count == len(leaves):
                return Qt.CheckState.Checked
            return Qt.CheckState.PartiallyChecked

        return None

    def _is_checkable(self, index):
        """Whether an item has a check box, in its first column."""
        return self.checkable and index.isValid() and index.column() == 0

    def checked_changed(self):
        """Update the check boxes, e.g. after ``_checked`` changed."""

        def emit(parent):
            if rows := self.rowCount(parent):
                self.dataChanged.emit(
                    self.index(0, 0, parent),
                    self.index(rows - 1, 0, parent),
                    [Qt.ItemDataRole.CheckStateRole],
                )
                for row in range(rows):
                    emit(self.index(row, 0, parent))

        emit(QModelIndex())

    def headerData(self, section, orientation, role=None):
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self._headers)
        ):
            return self._headers[section]
        return None

    def index(self, row, column, parent=None, *args, **kwargs):
        if parent is None:
            parent = QModelIndex()
        if not self.hasIndex(row, column, parent):
            return QModelIndex()

        if not parent.isValid():
            parent_item = self.root_item
        else:
            parent_item = parent.internalPointer()

        child_item = parent_item.child(row)
        if child_item:
            return self.createIndex(row, column, child_item)
        return QModelIndex()

    def parent(self, index=None):
        if not index.isValid():
            return QModelIndex()

        child_item = index.internalPointer()
        parent_item = child_item._parent

        if parent_item == self.root_item:
            return QModelIndex()

        return self.createIndex(parent_item.row(), 0, parent_item)

    def rowCount(self, parent=None, *args, **kwargs):
        if parent is None:
            parent = QModelIndex()
        if parent.column() > 0:
            return 0

        if not parent.isValid():
            parent_item = self.root_item
        else:
            parent_item = parent.internalPointer()

        return parent_item.childCount()

    def columnCount(self, parent=None, *args, **kwargs):
        return len(self._headers)

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags

        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if self.editable and self._is_editable(index):
            flags |= Qt.ItemFlag.ItemIsEditable
        if self._is_checkable(index):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags


class ShallowTreeModel(TreeModel):
    """A model for grouped ``dict[str, list]`` data with checkable keys.

    Top-level dictionary keys are displayed as parent rows and can be checked.
    List values are shown as leaf children under each key.
    """

    def __init__(
        self, data=None, checked=None, headers=None, parent=None, editable=False
    ):
        if checked is None:
            self._checked = []
        elif not isinstance(checked, list):
            logger.warning(
                "ShallowTreeModel expects a list for 'checked', got %s. Initializing empty list.",
                type(checked).__name__,
            )
            self._checked = []
        else:
            self._checked = checked
        # Notes on items by value, shown as tooltip of marked items
        self.item_notes = {}

        super().__init__(data=data, headers=headers, parent=parent, editable=editable)

    def _build_tree(self, data):
        """Build a two-level tree from ``dict[str, list]`` data."""
        root = TreeItem(self._headers)

        for key, values in data.items():
            if isinstance(values, list):
                normalized_values = values
            else:
                logger.warning(
                    "ShallowTreeModel expects list values, got %s for key '%s'. Treating as empty list.",
                    type(values).__name__,
                    key,
                )
                normalized_values = []

            key_item = TreeItem(self._branch_data(key, normalized_values), root)
            root._children.append(key_item)

            for value in normalized_values:
                key_item._children.append(TreeItem([str(value), ""], key_item))

        return root

    def _is_checkable_key(self, index):
        if not index.isValid() or index.column() != 0:
            return False
        item = index.internalPointer()
        return item is not None and item._parent == self.root_item

    def _group_keys(self):
        return list(self._data.keys())

    def _group_key_by_row(self, row):
        group_keys = self._group_keys()
        if 0 <= row < len(group_keys):
            return group_keys[row]
        return None

    def group_key_for_index(self, index):
        """Return the top-level group key represented by ``index``."""
        if index is None or not index.isValid():
            return None

        item = index.internalPointer()
        if item is None:
            return None

        if item._parent == self.root_item:
            return self._group_key_by_row(index.row())

        parent = index.parent()
        if parent.isValid():
            return self._group_key_by_row(parent.row())
        return None

    def is_group_index(self, index):
        """Return ``True`` if index points to a top-level group row."""
        if index is None or not index.isValid():
            return False
        item = index.internalPointer()
        return item is not None and item._parent == self.root_item

    def is_item_index(self, index):
        """Return ``True`` if index points to a leaf item row."""
        if index is None or not index.isValid():
            return False
        item = index.internalPointer()
        if item is None or item._parent is None:
            return False
        return item._parent != self.root_item

    def _next_unique_group_name(self, base="__new_group"):
        n = 0
        group_name = f"{base}{n}__"
        while group_name in self._data:
            n += 1
            group_name = f"{base}{n}__"
        return group_name

    def add_group(self, key=None):
        """Add a new group key with an empty item list.

        Without a key, a placeholder name is used.
        """
        if key is None:
            key = self._next_unique_group_name()
        else:
            key = str(key)
            if key in self._data:
                key = self._next_unique_group_name(base=key)

        self._data[key] = []
        self.rebuild_tree()
        return key

    def remove_groups(self, keys):
        """Remove groups by key and keep ``_checked`` synchronized in place."""
        removed = []
        for key in keys:
            if key in self._data:
                self._data.pop(key)
                removed.append(key)

        if not removed:
            return []

        for key in removed:
            if key in self._checked:
                self._checked.remove(key)

        self.rebuild_tree()
        return removed

    def _next_unique_item_name(self, group_key, base="__new_item"):
        n = 0
        item_name = f"{base}{n}__"
        while item_name in self._data[group_key]:
            n += 1
            item_name = f"{base}{n}__"
        return item_name

    def add_item(self, group_key, item=None):
        """Add an item to a group list."""
        if group_key not in self._data or not isinstance(self._data[group_key], list):
            return None

        if item is None:
            item = self._next_unique_item_name(group_key)
        else:
            item = str(item)

        self._data[group_key].append(item)
        self.rebuild_tree()
        return item

    def remove_items(self, group_key, item_rows):
        """Remove items from a group list by their row indices."""
        if group_key not in self._data or not isinstance(self._data[group_key], list):
            return 0

        items = self._data[group_key]
        removed_count = 0
        for row in sorted(set(item_rows), reverse=True):
            if 0 <= row < len(items):
                items.pop(row)
                removed_count += 1

        if removed_count > 0:
            self.rebuild_tree()
        return removed_count

    def checked_changed(self):
        """Update the check boxes after ``_checked`` changed."""
        if rows := self.rowCount():
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(rows - 1, 0),
                [Qt.ItemDataRole.CheckStateRole],
            )

    def data(self, index, role=None):
        if self.item_notes and role in (
            Qt.ItemDataRole.ToolTipRole,
            Qt.ItemDataRole.ForegroundRole,
        ):
            note = self.is_item_index(index) and self.item_notes.get(
                index.internalPointer().data(0)
            )
            if note:
                if role == Qt.ItemDataRole.ToolTipRole:
                    return note
                return theme_color("warning")
        if role == Qt.ItemDataRole.CheckStateRole and self._is_checkable_key(index):
            key = index.internalPointer().data(0)
            return (
                Qt.CheckState.Checked
                if key in self._checked
                else Qt.CheckState.Unchecked
            )
        return super().data(index, role=role)

    def _is_editable(self, index):
        """Group names and items are editable, not the item counts."""
        return index.column() == 0 and (
            self.is_group_index(index) or self.is_item_index(index)
        )

    def _edit(self, index, value):
        """Rename a group, keeping it checked, or change an item."""
        item = index.internalPointer()
        old = item.data(0)
        if self.is_group_index(index):
            if value != old and value in self._data:
                logger.warning("The group %r exists already.", value)
                return False
            rename_key(self._data, old, value)
            self._checked[:] = [value if key == old else key for key in self._checked]
        else:
            self._data[self.group_key_for_index(index)][index.row()] = value
        item._data[0] = value
        self.dataChanged.emit(index, index)
        return True

    def setData(self, index, value, role=None):
        if role == Qt.ItemDataRole.EditRole:
            if not (self.editable and self._is_editable(index)):
                return False
            return self._edit(index, str(value).strip())
        if role != Qt.ItemDataRole.CheckStateRole or not self._is_checkable_key(index):
            return False

        key = index.internalPointer().data(0)
        if value in [Qt.CheckState.Checked, 2]:
            if key not in self._checked:
                self._checked.append(key)
        elif key in self._checked:
            self._checked.remove(key)

        self.dataChanged.emit(index, index)
        return True

    def flags(self, index):
        flags = super().flags(index)
        if self._is_checkable_key(index):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags
