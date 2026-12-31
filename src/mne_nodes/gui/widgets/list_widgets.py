from collections.abc import Hashable
from typing import ClassVar

from qtpy.QtCore import QRectF, Qt, Signal
from qtpy.QtGui import QColor, QIcon
from qtpy.QtWidgets import QListView, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.gui.widget_models.list_models import (
    BaseListModel,
    CheckDictEditModel,
    CheckListModel,
    CheckListProgressModel,
    EditListModel,
    EntryListModel,
    ListEntry,
    MarkListModel,
)
from mne_nodes.gui.widgets.base import BaseList, ItemToolBar
from mne_nodes.logger import logger


class SimpleList(BaseList):
    """A basic List-Widget to display the content of a list.

    Parameters
    ----------
    data : list[str] | None
        Input a list with contents to display.
    extended_selection: bool
        Set True, if you want to select more than one item in the list.
    show_index: bool
        Set True if you want to display the list-index in front of each value.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.

    Notes
    -----
    If you change the contents of data outside of this class,
    call content_changed to update this widget.
    If you change the reference to data, call the appropriate replace_data.
    """

    def __init__(
        self,
        data=None,
        extended_selection=False,
        show_index=False,
        parent=None,
        title=None,
    ):
        super().__init__(
            model=BaseListModel(data, show_index),
            view=QListView(),
            extended_selection=extended_selection,
            parent=parent,
            title=title,
        )


class EntryDelegate(QStyledItemDelegate):
    """Paint the rows of an ``EntryList``."""

    def paint(self, painter, option, index):
        """Paint the color as a stripe, the text and the detail at the right."""
        entry: ListEntry = index.data(Qt.ItemDataRole.UserRole)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style()
        style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget
        )
        painter.save()
        rect = opt.rect.adjusted(6, 0, -8, 0)
        align = Qt.AlignmentFlag.AlignVCenter
        metrics = opt.fontMetrics
        painter.setFont(opt.font)
        if not entry.heading:
            if entry.color is not None:
                painter.setRenderHint(painter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(entry.color))
                stripe = QRectF(rect.left(), rect.top() + 4, 4, rect.height() - 8)
                painter.drawRoundedRect(stripe, 2, 2)
            rect.setLeft(rect.left() + 12)
        painter.setPen(theme_color("text_muted"))
        if entry.detail:
            # The text is more important if both don't fit.
            free = rect.width() - metrics.horizontalAdvance(entry.text) - 12
            detail = metrics.elidedText(
                entry.detail, Qt.TextElideMode.ElideLeft, max(free, 0)
            )
            painter.drawText(rect, align | Qt.AlignmentFlag.AlignRight, detail)
        if not entry.heading:
            painter.setPen(theme_color("text"))
        text = metrics.elidedText(entry.text, Qt.TextElideMode.ElideRight, rect.width())
        painter.drawText(rect, align | Qt.AlignmentFlag.AlignLeft, text)
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(option.fontMetrics.height() + 10)
        return size


class EntryList(BaseList):
    """Choose one of many rows with a color and a detail, optionally below headings.

    Parameters
    ----------
    data : list[ListEntry] | None
        The rows.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.
    """

    # The value of a row that was clicked
    chosen = Signal(object)

    def __init__(self, data=None, parent=None, title=None):
        super().__init__(EntryListModel(data), QListView(), parent=parent, title=title)
        self.view.setItemDelegate(EntryDelegate(self.view))
        self.view.setUniformItemSizes(True)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.clicked.connect(self._clicked)

    def replace_data(self, new_data: list[ListEntry]) -> None:
        """Show other rows and select the first one that can be chosen."""
        self.model.beginResetModel()
        self.model._data = new_data
        self.model.endResetModel()
        self.view.scrollToTop()
        self.move_current(1)

    def move_current(self, step: int) -> None:
        """Select the next row in the direction of ``step`` that can be chosen."""
        rows = self.model._data
        row = self.view.currentIndex().row() + step
        while 0 <= row < len(rows) and rows[row].heading:
            row += 1 if step > 0 else -1
        if not 0 <= row < len(rows):
            # Beyond the end, e.g. with a large step
            choices = [i for i, entry in enumerate(rows) if not entry.heading]
            if not choices:
                return
            row = choices[-1] if step > 0 else choices[0]
        self.view.setCurrentIndex(self.model.index(row, 0))

    def _clicked(self, index) -> None:
        entry = self.model.getData(index)
        if entry is not None and not entry.heading:
            self.chosen.emit(entry.value)


class EditList(BaseList):
    """An editable List-Widget to display and manipulate the content of a list.

    Parameters
    ----------
    data : list[str] | None
        Input a list with contents to display.
    ui_buttons : bool
        If to display Buttons or not.
    ui_button_pos: str
        The side on which to show the buttons,
         'right', 'left', 'top' or 'bottom'.
    show_index: bool
        Set True if you want to display the list-index in front of each value.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.
    model : QAbstractItemModel
        Provide an alternative to EditListModel.
    clear_button : bool
        Add a button removing all items.

    Notes
    -----
    If you change the contents of the list outside of this class,
     call content_changed to update this widget.
    If you change the reference to data, call replace_data.
    """

    def __init__(
        self,
        data=None,
        ui_buttons=True,
        ui_button_pos="right",
        extended_selection=False,
        show_index=False,
        parent=None,
        title=None,
        model=None,
        clear_button=False,
    ):
        self.clear_button = clear_button
        self.ui_buttons = ui_buttons
        self.ui_button_pos = ui_button_pos

        if model is None:
            model = EditListModel(data, show_index=show_index)

        super().__init__(
            model=model,
            view=QListView(),
            extended_selection=extended_selection,
            parent=parent,
            title=title,
        )

    def init_ui(self):
        toolbar = None
        if self.ui_buttons:
            toolbar = ItemToolBar(self.ui_button_pos)
            toolbar.add_button("add", "Add an item", self.add_row)
            toolbar.add_button("remove", "Remove the selected items", self.remove_row)
            if self.clear_button:
                toolbar.add_button("clear", "Remove all items", self.clear_all)
        self.build_layout(toolbar)

    def add_row(self):
        """Add an item after the selected ones, or at the end, and edit it."""
        row = self.insert_position()
        self.model.insertRow(row)
        self.edit_new_item(self.model.index(row, 0))

    def remove_row(self):
        # From the bottom, since removing a row moves the rows below it.
        rows = {index.row() for index in self.view.selectionModel().selectedRows()}
        for row in sorted(rows, reverse=True):
            self.model.removeRow(row)

    def clear_all(self):
        """Remove all items while leaving the reference to the data intact."""
        if self.model.rowCount():
            self.model.removeRows(0, self.model.rowCount())


class CheckList(BaseList):
    """A Widget for a Check-List.

    Parameters
    ----------
    data : list[str] | None
        Input a list with contents to display.
    checked : list[str] | None
        Input a list, which will contain the checked items
        from data (and which intial items will be checked).
    ui_buttons : bool
        If to display Buttons or not.
    one_check : bool
        If only one Item in the CheckList can be checked at the same time.
    show_index: bool
        Set True if you want to display the list-index in front of each value.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title
    model : QAbstractItemModel
        Provide an alternative to CheckListModel.
    movable : bool
        Add buttons moving the current item up or down, which reorder data in
        place, e.g. to choose an order.
    keep_hidden : bool
        Keep checked items that are not in data when unchecking all, e.g. if
        data only shows a part of the items.

    Notes
    -----
    If you change the contents of data outside of this class,
     call content_changed to update this widget.
    If you change the reference to data, call replace_data or replace_checked.
    """

    checkedChanged = Signal(list)

    def __init__(
        self,
        data=None,
        checked=None,
        ui_buttons=True,
        ui_button_pos="right",
        one_check=False,
        show_index=False,
        parent=None,
        title=None,
        model=None,
        movable=False,
        keep_hidden=False,
    ):
        self.keep_hidden = keep_hidden
        self.ui_buttons = ui_buttons
        self.ui_button_pos = ui_button_pos
        self.movable = movable

        model = model or CheckListModel(data, checked, one_check, show_index)
        super().__init__(
            model=model,
            view=QListView(),
            extended_selection=False,
            parent=parent,
            title=title,
        )

        self.model.dataChanged.connect(self._checked_changed)

    def init_ui(self):
        toolbar = None
        if self.ui_buttons:
            toolbar = ItemToolBar(self.ui_button_pos)
            # Checking all items would contradict a single check.
            if not self.model.one_check:
                toolbar.add_button("check_all", "Check all items", self.select_all)
            toolbar.add_button("check_none", "Uncheck all items", self.clear_all)
            if self.movable:
                toolbar.add_separator()
                toolbar.add_button(
                    "move_up", "Move the current item up", lambda: self.move_current(-1)
                )
                toolbar.add_button(
                    "move_down",
                    "Move the current item down",
                    lambda: self.move_current(1),
                )
        self.build_layout(toolbar)

    def move_current(self, step: int) -> None:
        """Move the current item by *step* rows, reordering data in place."""
        row = self.view.currentIndex().row()
        target = row + step
        data = self.model._data
        if row < 0 or not 0 <= target < len(data):
            return
        data[row], data[target] = data[target], data[row]
        self.content_changed()
        self.view.setCurrentIndex(self.model.index(target, 0))

    def _checked_changed(self):
        self.checkedChanged.emit(self.model._checked)
        logger.debug(f"Changed values: {self.model._checked}")

    def replace_checked(self, new_checked):
        """Replaces model._checked with new checked list."""
        self.model._checked = new_checked
        self.content_changed()

    def select_all(self):
        """Select all Items while leaving reference to model._checked
        intact."""
        for item in [i for i in self.model._data if i not in self.model._checked]:
            self.model._checked.append(item)
        # Inform Model about changes
        self.content_changed()
        self._checked_changed()

    def clear_all(self):
        """Deselect all Items while leaving reference to model._checked
        intact."""
        checked = self.model._checked
        shown = self.model._data if self.keep_hidden else checked
        checked[:] = [item for item in checked if item not in shown]
        # Inform Model about changes
        self.content_changed()
        self._checked_changed()


class MarkList(BaseList):
    """Display dictionary keys and mark them with configurable icons.

    Parameters
    ----------
    data : dict[Hashable, str | bool] | None
        Items to display as keys, with string or boolean marks as values.
        Dictionary insertion order determines the display order.
    mark_icons : dict[str | bool, QIcon | str] | None
        Map marks to QIcon objects or QStyle.StandardPixmap names, such as
        "SP_DialogApplyButton". Defaults to the class-level mark_icons mapping.
        Values without a configured icon are displayed without a marking.
    extended_selection : bool
        Allow selecting multiple items.
    show_index: bool
        Set True if you want to display the list-index in front of each value.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.

    Notes
    -----
    If you change the contents of data outside of this class,
     call content_changed to update this widget.
    If you change the reference to data, call replace_data.
    Boolean marks default to apply/cancel icons. Override mark_icons on a
    subclass or pass an instance-specific mapping to configure other marks.
    """

    mark_icons: ClassVar[dict[str | bool, QIcon | str]] = {
        True: "SP_DialogApplyButton",
        False: "SP_DialogCancelButton",
    }

    def __init__(
        self,
        data: dict[Hashable, str | bool] | None = None,
        mark_icons: dict[str | bool, QIcon | str] | None = None,
        extended_selection: bool = False,
        show_index: bool = False,
        parent=None,
        title: str | None = None,
    ) -> None:
        icons = self.mark_icons if mark_icons is None else mark_icons
        super().__init__(
            model=MarkListModel(data, icons, show_index),
            view=QListView(),
            extended_selection=extended_selection,
            parent=parent,
            title=title,
        )

    def replace_data(self, new_data: dict[Hashable, str | bool]) -> None:
        """Replace the item-to-mark dictionary, retaining its reference."""
        self.model.set_data(new_data)
        self.content_changed()

    def content_changed(self) -> None:
        """Validate and refresh externally changed items or markings."""
        self.model.validate_data(self.model._data)
        self.model.refresh_keys()
        super().content_changed()


class CheckDictEditList(EditList):
    """A List-Widget to display the items of a list and mark them depending of
    their appearance in check_dict.

    Parameters
    ----------
    data : list[str] | None
        A list with items to display.
    check_dict : dict | None
        A dictionary that may contain items from data as keys.
    ui_buttons : bool
        If to display Buttons or not.
    ui_button_pos: str
        The side on which to show the buttons,
         'right', 'left', 'top' or 'bottom'.
    show_index: bool
        Set True if you want to display the list-index in front of each value.
    yes_bt: str
        Supply the name for a qt-standard-icon to mark
         the items existing in check_dict.
    no_bt: str
        Supply the name for a qt-standard-icon to mark
        the items not existing in check_dict.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title.

    Notes
    -----
    If you change the contents of data outside of this class,
     call content_changed to update this widget.
    If you change the reference to data, call replace_data.
    If you change the reference to check_dict, call replace_check_dict.

    Names for QT standard-icons:
    https://doc.qt.io/qt-5/qstyle.html#StandardPixmap-enum
    """

    def __init__(
        self,
        data=None,
        check_dict=None,
        ui_buttons=True,
        ui_button_pos="right",
        extended_selection=False,
        show_index=False,
        yes_bt=None,
        no_bt=None,
        parent=None,
        title=None,
    ):
        model = CheckDictEditModel(
            data, check_dict, show_index=show_index, yes_bt=yes_bt, no_bt=no_bt
        )
        super().__init__(
            data=data,
            ui_buttons=ui_buttons,
            ui_button_pos=ui_button_pos,
            extended_selection=extended_selection,
            show_index=show_index,
            parent=parent,
            title=title,
            model=model,
        )

    def replace_check_dict(self, new_check_dict=None):
        """Replaces model.check_dict with new check_dict."""
        if new_check_dict:
            self.model._check_dict = new_check_dict
        self.content_changed()


class ProgressDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        """Paint an item with a progress background while preserving native
        checkbox + text rendering.

        Notes
        -----
        On some styles/backends (notably on Windows), the incoming `option`
        isn't guaranteed to be fully initialized for checkable items, and
        mutating it can result in an empty text rect. We therefore copy and
        initialize a fresh option, paint our background, then delegate the
        actual item drawing to Qt.
        """
        progress = index.data(CheckListProgressModel.ProgressRole) or 0
        try:
            progress = int(progress)
        except (TypeError, ValueError):
            progress = 0
        progress = max(0, min(100, progress))

        # Copy + init style option so checkbox/text geometry is correct.
        self.initStyleOption(option, index)

        # Draw progress background first on copied rect
        bar_rect = option.rect.adjusted(0, 0, 0, 0)
        bar_rect.setWidth(int(bar_rect.width() * (progress / 100)))

        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#4CAF50"))
        painter.drawRect(bar_rect)
        painter.restore()

        # Let the base delegate draw checkbox + icon + text.
        super().paint(painter, option, index)

    def sizeHint(self, option, index):
        opt = type(option)(option)
        self.initStyleOption(opt, index)
        return super().sizeHint(opt, index)


class CheckListProgress(CheckList):
    """A List-Widget to display items with a progress bar for each item. The
    progress in progress_dict is updated on content_changed or by calling
    update_progress.

    Parameters
    ----------
    data : list[str]
        A list with items to display.
    checked : list[str] | None
        Input a list, which will contain the checked items
        from data (and which intial items will be checked).
    progress_dict : dict | None
        A dictionary that may contain items from data as keys and
        their progress (0-100) as values.
    ui_buttons : bool
        If to display Buttons or not.
    one_check : bool
        If only one Item in the CheckList can be checked at the same time.
    show_index: bool
        Set True if you want to display the list-index in front of each value.
    parent : QWidget | None
        Parent Widget (QWidget or inherited) or None if there is no parent.
    title : str | None
        An optional title
    """

    def __init__(
        self,
        data,
        checked=None,
        progress_dict=None,
        ui_buttons=True,
        ui_button_pos="right",
        one_check=False,
        show_index=False,
        parent=None,
        title=None,
    ):
        self.progress_dict = progress_dict or {i: 0 for i in data}
        model = CheckListProgressModel(
            data, checked, progress_dict, one_check=one_check, show_index=show_index
        )
        super().__init__(
            ui_buttons=ui_buttons,
            ui_button_pos=ui_button_pos,
            parent=parent,
            title=title,
            model=model,
        )
        self.view.setItemDelegate(ProgressDelegate(self.view))

    def update_progress(self, item, progress):
        """Update the progress of a specific item.

        Parameters
        ----------
        item : str
            The item to update the progress for.
        progress : int
            The new progress value (0-100).
        """
        self.progress_dict[item] = progress
        self.content_changed()
