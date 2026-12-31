import re

from mne_bids import get_bids_path_from_fname
from qtpy.QtCore import QModelIndex, QObject, Qt, Signal
from qtpy.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeView,
    QVBoxLayout,
)

from mne_nodes.backend.recording_selection import SELECTION_ENTITIES, recording_tree
from mne_nodes.backend.settings import Settings
from mne_nodes.gui.dialogs.user_interaction import get_user_input, raise_user_attention
from mne_nodes.gui.gui_theme import set_style_property
from mne_nodes.gui.widget_models.tree_models import ShallowTreeModel, TreeModel
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.base import Base, ItemToolBar
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.logger import logger


class BaseTree(Base):
    """A tree of a model with ``rebuild_tree``, keeping expanded branches.

    Rebuilding the tree resets the model, which emits ``dataChanged``.
    """

    def __init__(self, model, view, parent=None, title=None):
        super().__init__(model=model, view=view, parent=parent, title=title)
        self._expanded = set()
        # Whether the user collapsed all branches, which a rebuilt tree keeps
        self._collapsed = False
        self.view.expanded.connect(self._branch_expanded)
        self.model.modelAboutToBeReset.connect(self._save_expanded)
        self.model.modelReset.connect(self._restore_expanded)

    def add_expand_buttons(self, toolbar: ItemToolBar) -> None:
        """Add the buttons expanding and collapsing all branches."""
        toolbar.add_button("expand_all", "Expand all branches", self.expand_all)
        toolbar.add_button("collapse_all", "Collapse all branches", self.collapse_all)

    def _branch_expanded(self, _index) -> None:
        self._collapsed = False

    def expand_all(self) -> None:
        """Show all branches and items."""
        self.view.expandAll()
        self._collapsed = False

    def collapse_all(self) -> None:
        """Show only the first level."""
        self.view.collapseAll()
        self._collapsed = True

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
    icons : dict[str, QIcon] | None
        Icons shown next to cells by their text, e.g. a symbol for a status.
    checked : list | None
        Make leaves checkable, see ``TreeModel``.
    tooltips : dict | None
        Tooltips of leaves by their value.
    dimmed : set of tuple | None
        Key paths of branches shown dimmed, see ``TreeModel``.
    ui_buttons : bool
        Show the buttons expanding and collapsing all branches below the tree.

    Notes
    -----
    If you change the contents of data outside of this class,
    call content_changed to update this widget.
    If you change the reference to data, call the appropriate replace_data.
    """

    # The checked leaf values, after the user checked or unchecked items
    checkedChanged = Signal(list)

    def __init__(
        self,
        data=None,
        headers=None,
        parent=None,
        title=None,
        item_counts=True,
        editable=False,
        icons=None,
        checked=None,
        tooltips=None,
        dimmed=None,
        ui_buttons=True,
    ):
        self.ui_buttons = ui_buttons
        # Initialize the tree view
        view = QTreeView()
        view.setAlternatingRowColors(True)
        view.setAnimated(True)
        view.setIndentation(20)
        view.setUniformRowHeights(True)

        # Create the model
        model = TreeModel(
            data,
            headers,
            parent,
            item_counts=item_counts,
            editable=editable,
            icons=icons,
            checked=checked,
            tooltips=tooltips,
            dimmed=dimmed,
        )

        super().__init__(model=model, view=view, parent=parent, title=title)
        if model.checkable:
            self.model.checkedChanged.connect(self.checkedChanged)

        # Expand the first level by default
        self.view.expandToDepth(0)

    def init_ui(self):
        toolbar = None
        if self.ui_buttons:
            toolbar = ItemToolBar("bottom")
            self.add_expand_buttons(toolbar)
        self.build_layout(toolbar)


class _RecordingLevels(QObject):
    """Announce new levels of recording trees, so that all trees follow them."""

    changed = Signal()


recording_levels = _RecordingLevels()


class _ExpressionEdit(QLineEdit):
    """A line edit whose Enter key doesn't also press the default button."""

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()


class RecordingTreeWidget(BaseTree):
    """Recordings in a tree of their BIDS entities, e.g. subject › session.

    Each level shows one entity, so a recording needs only a short label, e.g.
    ``run-1``. Its file name is its tooltip. **Group by** chooses the entities
    of the levels for all recording trees on this device. Another button shows a
    field to check the recordings matching a regular expression.

    Parameters
    ----------
    recordings : list of BIDSPath
        The recordings to show.
    checked : list of str | None
        The file names of the checked recordings, which is edited in place.
        Checking a branch checks all its recordings. Without a list, the
        recordings have no check boxes.
    ui_buttons : bool
        Show the buttons grouping and expanding the tree and checking all or no
        recordings.
    ui_button_pos : str
        "top" shows the buttons above the tree, any other value below it.
    parent : QWidget | None
        Parent widget.
    title : str | None
        An optional title.
    """

    checkedChanged = Signal(list)

    def __init__(
        self,
        recordings=None,
        checked=None,
        ui_buttons=True,
        ui_button_pos="bottom",
        parent=None,
        title=None,
    ):
        self.recordings = list(recordings or [])
        self.ui_buttons = ui_buttons
        self.ui_button_pos = ui_button_pos
        view = QTreeView()
        view.setHeaderHidden(True)
        view.setUniformRowHeights(True)
        view.setAnimated(True)
        model = TreeModel(
            self._tree(),
            headers=["Recording"],
            parent=parent,
            item_counts=False,
            checked=checked,
            value_tooltips=True,
        )
        super().__init__(model=model, view=view, parent=parent, title=title)
        self.model.checkedChanged.connect(self.checkedChanged)
        recording_levels.changed.connect(self.content_changed)
        self._expand()

    def init_ui(self):
        toolbar = None
        if self.ui_buttons:
            toolbar = ItemToolBar(self.ui_button_pos)
            toolbar.add_button(
                "group_by",
                "Choose the BIDS entities of the levels, e.g. subject, then session",
                self.choose_levels,
                text="Group by",
            )
            self.names_button = toolbar.add_button(
                "file_names",
                "Show the full file names of the recordings",
                self.show_file_names,
            )
            self.names_button.setCheckable(True)
            self.names_button.setChecked(Settings().get("recording_file_names"))
            if self.model.checkable:
                self.regex_button = toolbar.add_button(
                    "regex",
                    "Check recordings by a regular expression for their file names",
                    self.show_expression,
                )
                self.regex_button.setCheckable(True)
            self.add_expand_buttons(toolbar)
            if self.model.checkable:
                toolbar.add_stretch()
                toolbar.add_button("check_all", "Check all recordings", self.select_all)
                toolbar.add_button(
                    "check_none", "Uncheck all recordings", self.clear_all
                )
        self.build_layout(toolbar)
        self.regex_edit = _ExpressionEdit()
        self.regex_edit.setPlaceholderText("e.g. task-rest_run-0[12], then press Enter")
        self.regex_edit.setToolTip(
            "Enter checks only the recordings whose file names match this regular "
            "expression."
        )
        self.regex_edit.hide()
        self.regex_edit.textChanged.connect(self._validate_expression)
        self.regex_edit.returnPressed.connect(self.check_matching)
        layout = self.layout()
        layout.insertWidget(layout.count() - 1, self.regex_edit)

    def _tree(self):
        settings = Settings()
        return recording_tree(
            self.recordings,
            settings.get("recording_levels"),
            file_names=settings.get("recording_file_names"),
        )

    def _expand(self):
        # Small trees are shown completely, large ones by their first level.
        if len(self.recordings) <= 50:
            self.view.expandAll()
        else:
            self.view.expandToDepth(0)

    def content_changed(self):
        """Rebuild the tree, e.g. after the recordings or the levels changed."""
        self.model._data = self._tree()
        self.model.rebuild_tree()
        if self.ui_buttons:
            self.names_button.setChecked(Settings().get("recording_file_names"))
        if not self._collapsed and not any(True for _ in self._paths()):
            self._expand()

    def replace_data(self, recordings):
        """Show other recordings."""
        self.recordings = list(recordings)
        self.content_changed()

    def choose_levels(self):
        """Choose the entities of the levels of all recording trees."""
        dialog = _RecordingLevelsDialog(dialog_parent(self))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            Settings().set("recording_levels", dialog.levels())
            recording_levels.changed.emit()

    def show_file_names(self, show: bool):
        """Label the recordings of all recording trees by their full file names."""
        Settings().set("recording_file_names", show)
        recording_levels.changed.emit()

    def show_expression(self, show: bool):
        """Show or hide the field for a regular expression."""
        self.regex_edit.setVisible(show)
        if show:
            self.regex_edit.setFocus()

    def _validate_expression(self, *_args) -> re.Pattern | None:
        """Return the entered expression, None if it is invalid, and mark it then."""
        try:
            pattern = re.compile(self.regex_edit.text())
        except re.error:
            pattern = None
        set_style_property(self.regex_edit, "invalid", pattern is None)
        return pattern

    def check_matching(self):
        """Check only the recordings matching the entered expression."""
        pattern = self._validate_expression()
        if pattern is None or not pattern.pattern:
            return
        names = [recording.basename for recording in self.recordings]
        self._set_checked([name for name in names if pattern.search(name)])

    def get_checked(self):
        return self.model._checked

    def _set_checked(self, names):
        self.model._checked[:] = names
        self.model.checked_changed()
        self.checkedChanged.emit(self.model._checked)

    def replace_checked(self, new_checked):
        """Use another list of checked file names, which is edited in place."""
        self.model._checked = new_checked
        self.model.checked_changed()

    def select_all(self):
        """Check all recordings, keeping the list of checked file names."""
        self._set_checked([recording.basename for recording in self.recordings])

    def clear_all(self):
        """Uncheck all recordings, keeping the list of checked file names."""
        self._set_checked([])


class _RecordingLevelsDialog(QDialog):
    """Choose and order the entities of the levels of recording trees."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Group recordings by")
        levels = [
            entity
            for entity in Settings().get("recording_levels")
            if entity in SELECTION_ENTITIES
        ]
        self.entities = levels + [e for e in SELECTION_ENTITIES if e not in levels]
        self.checked = list(levels)
        layout = QVBoxLayout(self)
        description = QLabel(
            "Check the entities forming the levels of recording trees and order "
            "them from the top down. An entity with the same value for all "
            "recordings gets no level."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        layout.addWidget(
            CheckList(self.entities, self.checked, ui_button_pos="bottom", movable=True)
        )
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def levels(self) -> list[str]:
        """Return the checked entities in their order."""
        return [entity for entity in self.entities if entity in self.checked]


class ShallowTreeWidget(BaseTree):
    """A shallow grouped tree for ``dict[str, list]`` data with checkable keys.

    Top-level keys are checkable and mirrored in ``checked`` similarly to
    :class:`CheckList`. With ``editable``, group names and items are edited by
    double-clicking them, and added items are edited in place. Without
    ``ui_buttons``, only the buttons to expand and collapse the groups are shown.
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
        toolbar = ItemToolBar(self.ui_button_pos)
        if self.ui_buttons:
            toolbar.add_button(
                "mdi6.folder-plus-outline", "Add a group", self.add_group
            )
            toolbar.add_button(
                "mdi6.folder-remove-outline",
                "Remove the selected groups",
                self.remove_groups,
            )
            toolbar.add_separator()
            toolbar.add_button("add", "Add items to the current group", self.add_item)
            toolbar.add_button("remove", "Remove the selected items", self.remove_items)
            toolbar.add_separator()
        self.add_expand_buttons(toolbar)
        if self.ui_buttons:
            toolbar.add_stretch()
            toolbar.add_button("check_all", "Check all groups", self.select_all)
            toolbar.add_button("check_none", "Uncheck all groups", self.clear_all)
        self.build_layout(toolbar)

    def set_item_notes(self, notes: dict[str, str]) -> None:
        """Mark items with a note by value, e.g. a problem, shown as tooltip."""
        if notes != self.model.item_notes:
            self.model.item_notes = notes
            self.view.viewport().update()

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

    def uncheck(self, key):
        """Uncheck a top-level key while preserving checked list reference."""
        if key in self.model._checked:
            self.model._checked.remove(key)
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
        self.available = []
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
        bt_layout.addStretch()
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
        # The selection widget imports this module.
        from mne_nodes.gui.widgets.recording_selection_widget import (
            RecordingSelectionWidget,
        )

        # Recreate the selection, since the available files change.
        if self.file_list is not None:
            self.list_layout.removeWidget(self.file_list)
            self.file_list.deleteLater()
        self.available = [
            get_bids_path_from_fname(item)
            for item in self.datatype_items.get(datatype, [])
            if item not in self.used_items
        ]
        self.file_list = RecordingSelectionWidget(self.available, [], expand=True)
        self.list_layout.addWidget(self.file_list)

    def selected_files(self):
        """Return the file names of the selected recordings."""
        return [recording.basename for recording in self.file_list.selected()]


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
