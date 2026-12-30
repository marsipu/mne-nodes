from collections.abc import Sequence
from typing import Any

from qtpy.QtCore import QSize
from qtpy.QtWidgets import QComboBox, QHBoxLayout, QLabel

from mne_nodes.gui.widgets.misc_widgets import ComboBox
from mne_nodes.logger import logger

from .param import Param, field_width, mark_none


class _ComboField(ComboBox):
    """Combo box which does not get wider for long options, only its list does."""

    def sizeHint(self) -> QSize:
        """Return the size of the longest option up to a limit."""
        hint = super().sizeHint()
        return QSize(min(hint.width(), field_width(self, 18) + 16), hint.height())

    minimumSizeHint = sizeHint

    def showPopup(self) -> None:
        """Open the list wide enough for the options."""
        view = self.view()
        margin = view.verticalScrollBar().sizeHint().width() + 8
        view.setMinimumWidth(max(view.sizeHintForColumn(0) + margin, self.width()))
        super().showPopup()


class ComboGui(Param):
    data_type = str
    inline_none = True

    def __init__(self, options: Sequence[str], editable: bool = False, **kwargs: Any):
        super().__init__(**kwargs)
        self.options = list(options)
        self.param_widget = _ComboField(scrollable=False)
        self.param_widget.setEditable(editable)
        self.param_widget.setInsertPolicy(QComboBox.InsertPolicy.InsertAtBottom)
        placeholder = "None" if self.none_select else "Select an option"
        self.param_widget.setPlaceholderText(placeholder)
        self.param_widget.activated.connect(self._on_widget_changed)
        if editable:
            # Also commit typed or deleted text, which Enter ignores when empty.
            edit = self.param_widget.lineEdit()
            edit.setPlaceholderText(placeholder)
            edit.editingFinished.connect(self._on_widget_changed)
        self._init_options()
        layout = QHBoxLayout()
        layout.addWidget(self.param_widget)
        if self.unit is not None:
            layout.addWidget(QLabel(self.unit))
        layout.addWidget(self.clear_button())
        self.init_ui(layout)

    def _init_options(self):
        self.param_widget.clear()
        for option in self.options:
            if not isinstance(option, str):
                raise TypeError(
                    f"Options for {self.name} must be strings, "
                    f"but got type:{type(option)} for  {option}"
                )
            self.param_widget.addItem(str(option))

    def _set_widget_value(self, value):
        if not isinstance(value, str):
            value = str(value)
        if value not in self.options:
            logger.info(
                f"Value '{value}' not in options for {self.alias}. "
                "Adding it to the options."
            )
            self.options.append(value)
            self._init_options()
        self.param_widget.setCurrentText(value)
        mark_none(self.param_widget, False)

    def _set_widget_none(self):
        self.param_widget.setCurrentIndex(-1)
        if self.param_widget.isEditable():
            self.param_widget.clearEditText()
        mark_none(self.param_widget, True)

    def _get_widget_value(self):
        value = self.param_widget.currentText()
        if not value:
            return None if self.none_select else self._value
        if value not in self.options:
            self.options.append(value)
        return value
