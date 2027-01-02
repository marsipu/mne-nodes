"""The dialog choosing which parameters of a pipeline change together."""

from qtpy.QtCore import Qt
from qtpy.QtWidgets import QDialogButtonBox, QLabel, QVBoxLayout

from mne_nodes.backend.parameter_links import NodeParameter
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.widgets.list_widgets import CheckList


class LinkParametersDialog(BaseDialog):
    """Choose the parameters linked with one of a node.

    Parameters
    ----------
    title : str
        The name of the parameter with its node.
    candidates : dict
        The labels of the parameters with the same type.
    linked : list of tuple
        Those linked already.
    parent : QWidget
        The parent widget.
    """

    # It has a Cancel button.
    close_button = False

    def __init__(
        self,
        title: str,
        candidates: dict[NodeParameter, str],
        linked: list[NodeParameter],
        parent,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Link parameters")
        self._candidates = candidates
        text = QLabel(
            f"Choose the parameters which change together with {title}. They take over "
            "its value now. Only parameters of the same type are listed."
        )
        text.setTextFormat(Qt.TextFormat.PlainText)
        text.setWordWrap(True)
        self.check_list = CheckList(
            list(candidates.values()), [candidates[entry] for entry in linked]
        )
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addWidget(self.check_list)
        layout.addWidget(buttons)

    @property
    def chosen(self) -> list[NodeParameter]:
        """The checked parameters."""
        checked = self.check_list.model._checked
        return [entry for entry, label in self._candidates.items() if label in checked]
