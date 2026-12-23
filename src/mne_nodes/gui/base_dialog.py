"""Base class of dialogs, which provides the button to close them on macOS."""

from qtpy.QtWidgets import QBoxLayout, QDialog, QGridLayout, QVBoxLayout

from mne_nodes.gui.gui_utils import add_close_button


class BaseDialog(QDialog):
    """Dialog with a **Close** button below its contents on macOS.

    On macOS, dialogs opened with ``open()`` are sheets without a title bar, so
    they can only be closed with a button of their own (or Escape). Elsewhere,
    the title bar closes them and no button is added, see
    ``gui_utils.add_close_button``.

    The button is added when the dialog is first shown. Call
    ``add_close_button`` before to place it elsewhere. Set ``close_button`` to
    False only if the dialog has a Cancel button, or closes itself.
    """

    close_button = True
    _close_button_placed = False

    def add_close_button(self, layout: QBoxLayout | QGridLayout) -> None:
        """Add the button at the end of a layout, or below a grid, on macOS."""
        self._close_button_placed = True
        add_close_button(self, layout)

    def setVisible(self, visible: bool) -> None:
        """Add the missing button before the size of the dialog is determined."""
        if visible and self.close_button and not self._close_button_placed:
            layout = self.layout()
            if not isinstance(layout, QVBoxLayout | QGridLayout):
                raise TypeError(
                    f"{type(self).__name__} needs a vertical or grid layout for its "
                    "Close button. Place it with add_close_button()."
                )
            self.add_close_button(layout)
        super().setVisible(visible)
