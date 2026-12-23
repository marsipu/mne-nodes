"""Spin boxes which can also hold None, shown as an empty field."""

from qtpy.QtCore import QEvent, QSignalBlocker, Signal
from qtpy.QtWidgets import QDoubleSpinBox, QSpinBox, QToolButton


class _OptionalValue:
    """Behavior shared by the optional spin boxes.

    An empty field with a gray "None" means None. Clearing the field with its
    clear button, or deleting the number, sets None. Typing a number or
    pressing the arrows sets a value again; the arrows start from the last one.
    """

    def _init_optional(self, optional: bool) -> None:
        self._optional = optional
        self._none = False
        # Typed into an empty field: the unit comes back when editing ends.
        self._typed_after_none = False
        self._suffix = ""
        self._special_text = ""
        self._hints = None
        self.valueChanged.connect(self._value_changed)
        self.editingFinished.connect(self._editing_finished)
        if optional:
            edit = self.lineEdit()
            edit.setPlaceholderText("None")
            edit.setClearButtonEnabled(True)
            edit.textEdited.connect(self._text_edited)

    def setSuffix(self, suffix: str) -> None:
        """Set the unit after the number, hidden while the value is None."""
        self._suffix = suffix
        if not self._none:
            super().setSuffix(suffix)

    def setSpecialValueText(self, text: str) -> None:
        """Set the text for the minimum, hidden while the value is None."""
        self._special_text = text
        if not self._none:
            super().setSpecialValueText(text)

    def textFromValue(self, value) -> str:
        """Show nothing for None, so that the placeholder appears."""
        return "" if self._none else super().textFromValue(value)

    def sizeHint(self):
        """Keep the size of a value, so that None does not shrink the field."""
        return self._hints[0] if self._none else super().sizeHint()

    def minimumSizeHint(self):
        """Keep the minimum size of a value also for None."""
        return self._hints[1] if self._none else super().minimumSizeHint()

    def changeEvent(self, event) -> None:
        """Measure the kept size again in a new style or font."""
        super().changeEvent(event)
        types = (QEvent.Type.StyleChange, QEvent.Type.FontChange)
        # Qt can already send events before _init_optional.
        if event.type() in types and getattr(self, "_none", False):
            with QSignalBlocker(self):
                self._show_none(False)
                self._hints = (super().sizeHint(), super().minimumSizeHint())
                self._show_none(True)
            self.updateGeometry()

    def showEvent(self, event) -> None:
        """Show the clear button also for a value set before."""
        super().showEvent(event)
        self._refresh_clear_button()

    def stepBy(self, steps: int) -> None:
        """Bring back the last value from None, otherwise step."""
        if self._none:
            self._set_none(False)
        else:
            super().stepBy(steps)

    def value_or_none(self):
        """Return the value, or None for an empty field."""
        return None if self._none else self.value()

    def set_value_or_none(self, value) -> None:
        """Show *value*, or an empty field for None."""
        if value is None:
            self._set_none(True)
        else:
            self._set_none(False, emit=False)
            self.setValue(value)

    def _set_none(self, none: bool, emit: bool = True) -> None:
        if none == self._none:
            return
        if none:
            self._hints = (super().sizeHint(), super().minimumSizeHint())
        self._typed_after_none = False
        self._show_none(none)
        self._refresh_clear_button()
        if emit:
            self.optionalValueChanged.emit()

    def _show_none(self, none: bool) -> None:
        self._none = none
        super().setSpecialValueText("" if none else self._special_text)
        # Updates the text, which is empty for None.
        super().setSuffix("" if none else self._suffix)

    def _refresh_clear_button(self) -> None:
        # Qt shows the clear button only after typing, not for values set in
        # code, which update the text without signals. Adding it anew does.
        edit = self.lineEdit()
        button = edit.findChild(QToolButton)
        if button is not None and button.isVisibleTo(edit) != bool(edit.text()):
            edit.setClearButtonEnabled(False)
            edit.setClearButtonEnabled(True)

    def _text_edited(self, text: str) -> None:
        number = text.strip()
        unit = self._suffix.strip()
        if unit and number.endswith(unit):
            number = number[: -len(unit)].strip()
        if not number:
            self._set_none(True)
        elif self._none:
            # Keep what is typed; the unit follows when editing ends.
            self._none = False
            self._typed_after_none = True

    def _editing_finished(self) -> None:
        if self._typed_after_none:
            self._typed_after_none = False
            super().setSuffix(self._suffix)
            self.optionalValueChanged.emit()

    def _value_changed(self, _value) -> None:
        if not self._none:
            if self._optional:
                self._refresh_clear_button()
            self.optionalValueChanged.emit()


class OptionalSpinBox(_OptionalValue, QSpinBox):
    """Integer spin box which can also hold None if *optional*."""

    #: Emitted when the value or whether it is None changes.
    optionalValueChanged = Signal()

    def __init__(self, optional: bool = False, parent=None):
        super().__init__(parent)
        self._init_optional(optional)


class OptionalDoubleSpinBox(_OptionalValue, QDoubleSpinBox):
    """Decimal spin box which can also hold None if *optional*."""

    #: Emitted when the value or whether it is None changes.
    optionalValueChanged = Signal()

    def __init__(self, optional: bool = False, parent=None):
        super().__init__(parent)
        self._init_optional(optional)
