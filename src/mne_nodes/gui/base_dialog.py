"""Base class of dialogs, which provides the button to close them."""

from qtpy.QtWidgets import (
    QBoxLayout,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QVBoxLayout,
)


class BaseDialog(QDialog):
    """Dialog with a **Close** button below its contents.

    On macOS, dialogs opened with ``open()`` are sheets without a title bar, so
    they can only be closed with a button of their own (or Escape).

    The button is added when the dialog is first shown. Call
    ``add_close_button`` before to place it elsewhere. Set ``close_button`` to
    False only if the dialog has other buttons that close it, or closes itself.
    """

    close_button = True
    _close_box: QDialogButtonBox | None = None

    def add_close_button(self, layout: QBoxLayout | QGridLayout) -> None:
        """Add the button at the end of a layout, or below a grid."""
        self._close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        # Enter in an input field should not close the dialog.
        button = self._close_box.button(QDialogButtonBox.StandardButton.Close)
        button.setAutoDefault(False)
        # Unlike reject(), close() runs the checks in closeEvent().
        self._close_box.rejected.connect(self.close)
        if isinstance(layout, QGridLayout):
            layout.addWidget(self._close_box, layout.rowCount(), 0, 1, -1)
        else:
            layout.addWidget(self._close_box)

    def setVisible(self, visible: bool) -> None:
        """Add the missing button before the size of the dialog is determined."""
        if visible and self.close_button and self._close_box is None:
            layout = self.layout()
            if not isinstance(layout, QVBoxLayout | QGridLayout):
                raise TypeError(
                    f"{type(self).__name__} needs a vertical or grid layout for its "
                    "Close button. Place it with add_close_button()."
                )
            self.add_close_button(layout)
        super().setVisible(visible)
