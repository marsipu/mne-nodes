"""A combo box whose items can be found by typing a part of their text."""

from qtpy.QtCore import Qt
from qtpy.QtWidgets import QComboBox, QCompleter


class SearchComboBox(QComboBox):
    """A combo box to choose one of many items by typing any part of it.

    Typing only searches: the current item changes when one is chosen, and text
    matching no item is replaced by the current item again.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        completer = QCompleter(self.model(), self)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setMaxVisibleItems(15)
        self.setCompleter(completer)
        self.lineEdit().returnPressed.connect(self._choose_match)

    def _choose_match(self) -> None:
        """Choose the match selected in the list or else the first one."""
        text = self.lineEdit().text()
        selected = self.completer().popup().currentIndex()
        if selected.isValid():
            text = selected.data()
        elif text and self.findText(text, Qt.MatchFlag.MatchExactly) < 0:
            self.completer().setCompletionPrefix(text)
            text = self.completer().currentCompletion()
        self.setCurrentText(text)
        self._show_current()

    def _show_current(self) -> None:
        self.setEditText(self.itemText(self.currentIndex()))

    def keyPressEvent(self, event):
        """Keep Enter from pressing the default button of a dialog."""
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()

    def focusOutEvent(self, event):
        """Drop a search without a choice, but not to show its matches."""
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:
            self._show_current()

    def setCurrentText(self, text: str) -> None:
        """Choose the item with this text, if there is one."""
        index = self.findText(text, Qt.MatchFlag.MatchExactly)
        if index >= 0:
            self.setCurrentIndex(index)
