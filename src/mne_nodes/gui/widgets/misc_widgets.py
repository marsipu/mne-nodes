import re
from html import escape

from qtpy.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from qtpy.QtGui import QIcon
from qtpy.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.gui_theme import app_font
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.dict_widgets import EditDict
from mne_nodes.gui.widgets.list_widgets import EditList, MarkList, SimpleList


class ComboBox(QComboBox):
    def __init__(self, scrollable=False, **kwargs):
        self.scrollable = scrollable
        super().__init__(**kwargs)

    def wheelEvent(self, event):
        if self.scrollable:
            super().wheelEvent(event)


class IconComboBox(ComboBox):
    """Combo box showing only the icon of its choice, and the texts in its list."""

    def sizeHint(self) -> QSize:
        """Leave space for the icon and the arrow."""
        height = super().sizeHint().height()
        return QSize(self.iconSize().width() + 36, height)

    minimumSizeHint = sizeHint

    def showPopup(self) -> None:
        """Open the list wide enough for the texts."""
        view = self.view()
        view.setMinimumWidth(view.sizeHintForColumn(0) + 2 * view.frameWidth() + 8)
        super().showPopup()

    def paintEvent(self, _event) -> None:
        """Draw the combo box with the icon in place of the text."""
        painter = QStylePainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        # The space the style leaves for the label is too narrow for the icon.
        rect = QRect(QPoint(8, 0), self.iconSize())
        rect.moveTop((self.height() - rect.height()) // 2)
        mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
        self.itemIcon(self.currentIndex()).paint(painter, rect, mode=mode)


class CollapsibleSection(QWidget):
    """A title that shows or hides the widget below it, which starts hidden.

    While it is hidden, the title is followed by the summary, if one is set.
    """

    def __init__(self, title: str, content: QWidget, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title = title
        self._summary = ""
        self.button = QToolButton()
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button.clicked.connect(lambda: self.set_expanded(content.isHidden()))
        layout.addWidget(self.button)
        self.content = content
        layout.addWidget(content)
        self.set_expanded(False)

    def set_expanded(self, expanded: bool) -> None:
        """Show or hide the content."""
        self.content.setVisible(expanded)
        self.button.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self._update_title()

    def set_summary(self, summary: str) -> None:
        """Set the text describing the content while it is hidden."""
        self._summary = summary
        self._update_title()

    def _update_title(self) -> None:
        summary = self._summary if self.content.isHidden() else ""
        self.button.setText(f"{self.title}: {summary}" if summary else self.title)


class LinkLabel(QLabel):
    """A text ending with a link, e.g. to the dialog where something is set."""

    clicked = Signal()

    def __init__(self, text: str, link: str, parent=None) -> None:
        super().__init__(f'{escape(text)} <a href="#">{escape(link)}</a>', parent)
        self.setWordWrap(True)
        self.linkActivated.connect(lambda _link: self.clicked.emit())


class ChipList(QScrollArea):
    """Small bubbles with a button to remove them, in as many rows as needed.

    The area is as high as its rows, up to ``MAX_ROWS``, and can be scrolled then.
    """

    # The key of the item whose button was clicked
    removeRequested = Signal(object)
    MAX_ROWS = 3
    SPACING = 4

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(QWidget())
        self._items: list[tuple] = []
        self._chips: list[QFrame] = []
        self.hide()

    def set_items(self, items: list[tuple]) -> None:
        """Show items given as ``(key, text, tooltip)``."""
        if items == self._items:
            return
        self._items = items
        for chip in self._chips:
            chip.hide()
            chip.deleteLater()
        self._chips = [self._add_chip(*item) for item in items]
        self.setVisible(bool(items))
        self.arrange()

    def _add_chip(self, key, text: str, tooltip: str) -> QFrame:
        chip = QFrame(self.widget())
        chip.setObjectName("chip")
        chip.setToolTip(tooltip)
        layout = QHBoxLayout(chip)
        layout.setContentsMargins(8, 1, 4, 1)
        layout.setSpacing(4)
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        # Long texts are cut off, so that the button stays visible.
        label.setMinimumWidth(1)
        layout.addWidget(label)
        button = QToolButton()
        button.setIcon(icon("close"))
        button.setToolTip("Remove from the selection")
        button.clicked.connect(lambda: self.removeRequested.emit(key))
        layout.addWidget(button)
        chip.show()
        return chip

    def _place(self, width: int) -> int:
        """Place the chips in rows of a width and return the height of all rows."""
        x = y = height = 0
        for chip in self._chips:
            size = chip.sizeHint().boundedTo(QSize(width, chip.sizeHint().height()))
            if x and x + size.width() > width:
                x, y = 0, y + height + self.SPACING
            chip.setGeometry(x, y, size.width(), size.height())
            x += size.width() + self.SPACING
            height = size.height()
        return y + height

    def arrange(self) -> None:
        """Place the chips again, e.g. after the width or the font changed."""
        if not self._chips:
            return
        row = self._chips[0].sizeHint().height() + self.SPACING
        limit = self.MAX_ROWS * row - self.SPACING
        width = self.width()
        height = self._place(width)
        if height > limit:
            width -= self.verticalScrollBar().sizeHint().width()
            height = self._place(width)
        self.widget().resize(width, height)
        self.setFixedHeight(min(height, limit))

    def resizeEvent(self, event) -> None:
        """Fill the new width."""
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.arrange()


class SimpleDialog(BaseDialog):
    def __init__(
        self,
        widget,
        parent=None,
        modal=True,
        scroll=False,
        title=None,
        window_title=None,
    ):
        # Opened from a node, the dialog is still a separate window.
        parent = dialog_parent(parent)
        super().__init__(parent)

        # Make sure, the dialog is deleted when closed
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(modal)

        layout = QVBoxLayout()

        if title:
            layout.addWidget(QLabel(title))

        if window_title:
            self.setWindowTitle(window_title)

        if scroll:
            scroll_area = QScrollArea()
            scroll_area.setWidget(widget)
            layout.addWidget(scroll_area)
        else:
            layout.addWidget(widget)

        self.setLayout(layout)

    def showEvent(self, event):
        """Open no larger than the screen allows, e.g. for long contents."""
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)


class AssignWidget(QWidget):
    """Widget for assigning items to editable properties."""

    def __init__(
        self,
        items,
        properties,
        assignments,
        properties_editable=False,
        parent=None,
        title=None,
        subtitles=None,
    ):
        super().__init__(parent)
        self.title = title
        self.subtitles = subtitles

        self.items = items
        self.props = properties
        self.assignments = assignments
        self.props_editable = properties_editable

        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout()

        list_layout = QHBoxLayout()
        if self.subtitles is not None and len(self.subtitles) == 2:
            subtitle1, subtitle2 = self.subtitles
        else:
            subtitle1, subtitle2 = None, None

        self.items_w = MarkList(
            {item: item in self.assignments for item in self.items},
            extended_selection=True,
            title=subtitle1,
        )
        self.items_w.selectionChanged.connect(self.items_selected)
        list_layout.addWidget(self.items_w)

        if self.props_editable:
            self.props_w = EditList(
                self.props, extended_selection=False, title=subtitle2
            )
        else:
            self.props_w = SimpleList(
                self.props, extended_selection=False, title=subtitle2
            )
        list_layout.addWidget(self.props_w)
        layout.addLayout(list_layout)

        bt_layout = QHBoxLayout()
        assign_bt = QPushButton(icon("assign"), "Assign")
        assign_bt.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        assign_bt.setFont(app_font(13))
        assign_bt.clicked.connect(self.assign)
        bt_layout.addWidget(assign_bt)

        show_assign_bt = QPushButton(icon("list"), "Show Assignments")
        show_assign_bt.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        show_assign_bt.setFont(app_font(13))
        show_assign_bt.clicked.connect(self.show_assignments)
        bt_layout.addWidget(show_assign_bt)
        layout.addLayout(bt_layout)

        if self.title:
            super_layout = QVBoxLayout()
            title_label = QLabel(self.title)
            title_label.setFont(app_font(14))
            super_layout.addWidget(title_label, alignment=Qt.AlignmentFlag.AlignHCenter)
            super_layout.addLayout(layout)
            self.setLayout(super_layout)
        else:
            self.setLayout(layout)

    def items_selected(self, selected):
        # Get all unique values of selected items
        values = {self.assignments[key] for key in selected if key in self.assignments}
        self.props_w.select(values)

    def assign(self):
        sel_items = self.items_w.get_selected()
        sel_prop = self.props_w.get_current()

        for item in sel_items:
            self.assignments[item] = sel_prop

        self.items_w.replace_data(
            {item: item in self.assignments for item in self.items}
        )

    def show_assignments(self):
        self._assignments_dialog = SimpleDialog(
            EditDict(self.assignments), parent=self, modal=False
        )
        self._assignments_dialog.show()


class TimedMessageBox(QMessageBox):
    def __init__(
        self, timeout=10, step_length=1000, title=None, text=None, *args, **kwargs
    ):
        super().__init__(*args, **kwargs)

        if title is not None:
            self.setWindowTitle(title)
        if text is not None:
            self.setText(text)

        self._got_clicked = False
        self.buttonClicked.connect(lambda: setattr(self, "_got_clicked", True))

        self.timeout = timeout
        self._update_timeout_text()

        # Start timer
        self.timer = QTimer()
        self.timer.timeout.connect(self.countdown)
        self.timer.start(step_length)

    def _update_timeout_text(self):
        text = self.text()
        match = re.match(r"(.*)\nTimeout: \d+", text)
        if match:
            text = match.group(1)
        self.setText(f"{text}\nTimeout: {self.timeout}")

    def countdown(self):
        self._update_timeout_text()
        self.timeout -= 1
        if self.timeout <= 0:
            self.timer.stop()
            if self.defaultButton() is not None:
                self.defaultButton().click()
            else:
                self.close()

    @staticmethod
    def _static_setup(icon, timeout, parent, title, text, buttons, defaultButton):
        cls = TimedMessageBox(
            timeout=timeout, title=title, text=text, icon=icon, parent=parent
        )

        cls._update_timeout_text()
        cls.setStandardButtons(buttons)
        cls.setDefaultButton(defaultButton)
        ans = cls.exec()

        # Make sure ans is the default button if timeout is reached
        if not cls._got_clicked:
            ans = cls.defaultButton()

        return ans

    @staticmethod
    def critical(
        timeout=10,
        parent=None,
        title=None,
        text=None,
        buttons=QMessageBox.StandardButton.Ok,
        defaultButton=QMessageBox.StandardButton.NoButton,
    ):
        return TimedMessageBox._static_setup(
            QMessageBox.Icon.Critical,
            timeout,
            parent,
            title,
            text,
            buttons,
            defaultButton,
        )

    @staticmethod
    def information(
        timeout=10,
        parent=None,
        title=None,
        text=None,
        buttons=QMessageBox.StandardButton.Ok,
        defaultButton=QMessageBox.StandardButton.NoButton,
    ):
        return TimedMessageBox._static_setup(
            QMessageBox.Icon.Information,
            timeout,
            parent,
            title,
            text,
            buttons,
            defaultButton,
        )

    @staticmethod
    def question(
        timeout=10,
        parent=None,
        title=None,
        text=None,
        buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        defaultButton=QMessageBox.StandardButton.No,
    ):
        return TimedMessageBox._static_setup(
            QMessageBox.Icon.Question,
            timeout,
            parent,
            title,
            text,
            buttons,
            defaultButton,
        )

    @staticmethod
    def warning(
        timeout=10,
        parent=None,
        title=None,
        text=None,
        buttons=QMessageBox.StandardButton.Ok,
        defaultButton=QMessageBox.StandardButton.NoButton,
    ):
        return TimedMessageBox._static_setup(
            QMessageBox.Icon.Warning,
            timeout,
            parent,
            title,
            text,
            buttons,
            defaultButton,
        )
