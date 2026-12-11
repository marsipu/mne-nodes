from qtpy.QtCore import QModelIndex, Qt, Signal
from qtpy.QtGui import QFont
from qtpy.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTreeView,
    QVBoxLayout,
)

from mne_nodes.backend.settings import Settings
from mne_nodes.gui.dialogs.user_interaction import get_user_input, raise_user_attention
from mne_nodes.gui.widget_models.tree_models import ShallowTreeModel, TreeModel
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.base import Base
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.logger import logger


class BaseTree(Base):
    """A tree of a model with ``rebuild_tree``, keeping expanded branches.

    Rebuilding the tree resets the model, which emits ``dataChanged``.
    """

    def __init__(self, model, view, parent=None, title=None):
        super().__init__(model=model, view=view, parent=parent, title=title)
        self._expanded = set()
        self.model.modelAboutToBeReset.connect(self._save_expanded)
        self.model.modelReset.connect(self._restore_expanded)

    def _paths(self, parent=None, path=()):
        """Yield the key paths and indexes of the expanded branches."""
        parent = parent or QModelIndex()
        for row in range(self.model.rowCount(parent)):
            index = self.model.index(row, 0, parent)
            if self.view.isExpanded(index):
                item_path = (*path, self.model.getData(index))
                yield item_path, index
                yield from self._paths(index, item_path)

    def _save_expanded(self):
        self._expanded = {path for path, _ in self._paths()}

    def _restore_expanded(self, parent=None, path=()):
        parent = parent or QModelIndex()
        for row in range(self.model.rowCount(parent)):
            index = self.model.index(row, 0, parent)
            item_path = (*path, self.model.getData(index))
            if item_path in self._expanded:
                self.view.expand(index)
                self._restore_expanded(index, item_path)
        if not path:
            self.dataChanged.emit(None, QModelIndex())

    def content_changed(self):
        """Informs ModelView about external change made in data."""
        self.model.rebuild_tree()


class TreeWidget(BaseTree):
    """A widget to display hierarchical dictionary data with unlimited depth.

    This widget uses a tree view to display hierarchical data like nested dictionaries.
    It can handle dictionaries with unlimited nesting depth.

    Parameters
    ----------
    data : dict
        Dictionary with hierarchical data to be displayed
    headers : list[str] | None
        Headers for the columns. If None, default headers ["Key", "Value"] will be used.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.
    item_counts : bool
        Show the number of children next to each branch.
    editable : bool
        Edit keys and the values of leaves by double-clicking them.

    Notes
    -----
    If you change the contents of data outside of this class,
    call content_changed to update this widget.
    If you change the reference to data, call the appropriate replace_data.
    """

    def __init__(
        self,
        data=None,
        headers=None,
        parent=None,
        title=None,
        item_counts=True,
        editable=False,
    ):
        # Initialize the tree view
        view = QTreeView()
        view.setAlternatingRowColors(True)
        view.setAnimated(True)
        view.setIndentation(20)
        view.setUniformRowHeights(True)

        # Create the model
        model = TreeModel(
            data, headers, parent, item_counts=item_counts, editable=editable
        )

        super().__init__(model=model, view=view, parent=parent, title=title)

        # Expand the first level by default
        self.view.expandToDepth(0)


class ShallowTreeWidget(BaseTree):
    """A shallow grouped tree for ``dict[str, list]`` data with checkable keys.

    Top-level keys are checkable and mirrored in ``checked`` similarly to
    :class:`CheckList`. With ``editable``, group names and items are edited by
    double-clicking them, and added items are edited in place.
    """

    checkedChanged = Signal(list)

    def __init__(
        self,
        data=None,
        checked=None,
        ui_buttons=True,
        ui_button_pos="right",
        headers=None,
        parent=None,
        title=None,
        editable=False,
    ):
        self.ui_buttons = ui_buttons
        self.ui_button_pos = ui_button_pos

        view = QTreeView()
        view.setAlternatingRowColors(True)
        view.setAnimated(True)
        view.setIndentation(20)
        view.setUniformRowHeights(True)
        header = view.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

        model = ShallowTreeModel(
            data=data,
            checked=checked,
            headers=headers,
            parent=parent,
            editable=editable,
        )

        super().__init__(model=model, view=view, parent=parent, title=title)
        self.model.dataChanged.connect(self._checked_changed)

    def init_ui(self):
        if self.ui_button_pos in ["top", "bottom"]:
            layout = QVBoxLayout()
            bt_layout = QHBoxLayout()
        else:
            layout = QHBoxLayout()
            bt_layout = QVBoxLayout()

        if self.ui_buttons:
            add_group_bt = QPushButton("Add Group")
            add_group_bt.setSizePolicy(
                QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum
            )
            add_group_bt.clicked.connect(self.add_group)
            bt_layout.addWidget(add_group_bt)

            rm_group_bt = QPushButton("Remove Group")
            rm_group_bt.setSizePolicy(
                QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum
            )
            rm_group_bt.clicked.connect(self.remove_groups)
            bt_layout.addWidget(rm_group_bt)

            add_item_bt = QPushButton("Add Item")
            add_item_bt.setSizePolicy(
                QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum
            )
            add_item_bt.clicked.connect(self.add_item)
            bt_layout.addWidget(add_item_bt)

            rm_item_bt = QPushButton("Remove Item")
            rm_item_bt.setSizePolicy(
                QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum
            )
            rm_item_bt.clicked.connect(self.remove_items)
            bt_layout.addWidget(rm_item_bt)

            all_bt = QPushButton("All")
            all_bt.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
            all_bt.clicked.connect(self.select_all)
            bt_layout.addWidget(all_bt)

            clear_bt = QPushButton("Clear")
            clear_bt.setSizePolicy(
                QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum
            )
            clear_bt.clicked.connect(self.clear_all)
            bt_layout.addWidget(clear_bt)

            layout.addLayout(bt_layout)

        if self.ui_button_pos in ["top", "left"]:
            layout.addWidget(self.view)
        else:
            layout.insertWidget(0, self.view)

        if self.title:
            super_layout = QVBoxLayout()
            title_label = QLabel(self.title)
            title_label.setFont(QFont(Settings().get("app_font"), 14))
            super_layout.addWidget(title_label, alignment=Qt.AlignmentFlag.AlignHCenter)
            super_layout.addLayout(layout)
            self.setLayout(super_layout)
        else:
            self.setLayout(layout)

    def _checked_changed(self):
        self.checkedChanged.emit(self.model._checked)
        logger.debug("Changed groups: %s", self.model._checked)

    def get_checked(self):
        return self.model._checked

    def _get_selected_group_keys(self):
        group_keys = set()
        for index in self.view.selectionModel().selectedIndexes():
            key = self.model.group_key_for_index(index)
            if key is not None:
                group_keys.add(key)

        if not group_keys:
            key = self.model.group_key_for_index(self.view.currentIndex())
            if key is not None:
                group_keys.add(key)

        return group_keys

    def _get_current_group_key(self):
        return self.model.group_key_for_index(self.view.currentIndex())

    def add_group(self):
        """Add a group, named in place if the tree is editable."""
        if self.model.editable:
            key = self.model.add_group("")
            row = list(self.model._data).index(key)
            self.edit_new_item(self.model.index(row, 0))
            return
        key = get_user_input("New group key:", "string")
        self.model.add_group(key or None)
        self.view.expandToDepth(0)

    def remove_groups(self):
        group_keys = self._get_selected_group_keys()
        removed = self.model.remove_groups(group_keys)
        if removed:
            self.checkedChanged.emit(self.model._checked)

    def add_item(self):
        group_key = self._get_current_group_key()
        if group_key is None:
            return

        if self.model.editable:
            self.model.add_item(group_key, "")
            group = self.model.index(list(self.model._data).index(group_key), 0)
            self.view.expand(group)
            row = len(self.model._data[group_key]) - 1
            self.edit_new_item(self.model.index(row, 0, group))
            return
        item = get_user_input(f"New item for group '{group_key}':", "string")
        self.model.add_item(group_key, item or None)
        self.view.expandToDepth(0)

    def new_item_edited(self, index):
        """Remove a new group or item that was left empty."""
        if index.data(Qt.ItemDataRole.EditRole):
            return
        group_key = self.model.group_key_for_index(index)
        if self.model.is_group_index(index):
            self.model.remove_groups([group_key])
        else:
            self.model.remove_items(group_key, [index.row()])

    def remove_items(self):
        grouped_rows = {}
        for index in self.view.selectionModel().selectedIndexes():
            if not self.model.is_item_index(index):
                continue
            group_key = self.model.group_key_for_index(index)
            grouped_rows.setdefault(group_key, set()).add(index.row())

        current = self.view.currentIndex()
        if not grouped_rows and self.model.is_item_index(current):
            group_key = self.model.group_key_for_index(current)
            grouped_rows[group_key] = {current.row()}

        for group_key, rows in grouped_rows.items():
            self.model.remove_items(group_key, rows)

    def _update_checked(self):
        # Without rows, no check box changes to emit checkedChanged.
        if self.model.rowCount():
            self.model.checked_changed()
        else:
            self._checked_changed()

    def replace_checked(self, new_checked):
        """Replaces ``model._checked`` with a new checked list."""
        self.model._checked = new_checked
        self._update_checked()

    def select_all(self):
        """Check all top-level keys while preserving checked list reference."""
        for key in self.model._data:
            if key not in self.model._checked:
                self.model._checked.append(key)
        self._update_checked()

    def clear_all(self):
        """Uncheck all keys while preserving checked list reference."""
        self.model._checked.clear()
        self._update_checked()


class _SelectFilesDialog(QDialog):
    """Dialog to pick a data-type and one or more of its not yet used files."""

    def __init__(
        self, datatype_items, locked_datatype=None, used_items=None, parent=None
    ):
        super().__init__(parent)
        self.setWindowTitle("Add Items")
        self.datatype_items = datatype_items
        self.used_items = used_items or []
        self._checked = []
        self.file_list = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Data-Type:"))
        self.datatype_cmbx = QComboBox()
        self.datatype_cmbx.addItems(list(datatype_items))
        self.datatype_cmbx.currentTextChanged.connect(self._update_file_list)
        layout.addWidget(self.datatype_cmbx)

        layout.addWidget(QLabel("Files:"))
        self.list_layout = QVBoxLayout()
        layout.addLayout(self.list_layout)

        bt_layout = QHBoxLayout()
        ok_bt = QPushButton("OK")
        ok_bt.clicked.connect(self.accept)
        bt_layout.addWidget(ok_bt)
        cancel_bt = QPushButton("Cancel")
        cancel_bt.clicked.connect(self.reject)
        bt_layout.addWidget(cancel_bt)
        layout.addLayout(bt_layout)

        if locked_datatype is not None:
            self.datatype_cmbx.setCurrentText(locked_datatype)
            self.datatype_cmbx.setEnabled(False)
        self._update_file_list(self.datatype_cmbx.currentText())

    def _update_file_list(self, datatype):
        # Recreate the checklist, since its data (available files) changes.
        if self.file_list is not None:
            self.list_layout.removeWidget(self.file_list)
            self.file_list.deleteLater()
        available = [
            item
            for item in self.datatype_items.get(datatype, [])
            if item not in self.used_items
        ]
        self._checked = []
        self.file_list = CheckList(
            available, checked=self._checked, ui_button_pos="bottom"
        )
        self.list_layout.addWidget(self.file_list)

    def selected_files(self):
        return list(self._checked)


class CustomGroupTreeWidget(ShallowTreeWidget):
    """A :class:`ShallowTreeWidget` for custom groups of BIDS files.

    Items are picked from the available files via a data-type combo-box and
    a checklist instead of free text, and a group may only ever hold files
    of a single data-type (no mixing).
    """

    def __init__(self, datatype_items, data=None, **kwargs):
        self.datatype_items = datatype_items
        super().__init__(data=data, **kwargs)

    def _group_datatype(self, group_key):
        """Return the data-type already used in a group, or None if empty."""
        existing_items = self.model._data.get(group_key, [])
        if not existing_items:
            return None
        for datatype, items in self.datatype_items.items():
            if existing_items[0] in items:
                return datatype
        return None

    def add_item(self):
        group_key = self._get_current_group_key()
        if group_key is None:
            return
        if not any(self.datatype_items.values()):
            raise_user_attention(
                "No files available to add.", message_type="info", parent=self
            )
            return

        locked_datatype = self._group_datatype(group_key)
        used_items = self.model._data.get(group_key, [])
        dialog = _SelectFilesDialog(
            self.datatype_items,
            locked_datatype=locked_datatype,
            used_items=used_items,
            parent=dialog_parent(self),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        items = dialog.selected_files()
        if not items:
            return
        for item in items:
            self.model.add_item(group_key, item)
        self.view.expandToDepth(0)
