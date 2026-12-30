"""The node running Python code written in it."""

from qtpy.QtWidgets import QHBoxLayout, QPushButton, QWidget

from mne_nodes.backend.code_node import CODE, OUTPUTS, code_outputs
from mne_nodes.gui.dialogs.user_interaction import raise_user_attention
from mne_nodes.gui.icons import icon
from mne_nodes.gui.node.function_node import FunctionNode


class CodeNode(FunctionNode):
    """Node with an editor for its code, whose assigned names are the outputs."""

    def __init__(self, ct, **kwargs):
        super().__init__(ct, **kwargs)
        self.update_button = QPushButton(icon("refresh"), "Update outputs")
        self.update_button.setToolTip(
            "Look for the names assigned in the code, without running it. Connections "
            "of outputs which are still assigned stay."
        )
        self.update_button.clicked.connect(self.update_outputs)
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.addWidget(self.update_button)
        layout.addStretch()
        self.add_widget(row)

    def update_outputs(self) -> None:
        """Take over the names assigned in the code as outputs."""
        try:
            names = code_outputs(self.ct.parameter(CODE, self.name))
        except (SyntaxError, ValueError) as error:
            raise_user_attention(
                f"The outputs of {self.name} were not updated, as its code is not "
                f"valid: {error}",
                parent=self,
            )
            return
        previous = [port.name for port in self.outputs]
        if names == previous:
            return
        removed = [
            port
            for port in self.outputs
            if port.name not in names and port.connected_ports
        ]
        if removed:
            raise_user_attention(
                f"The code of {self.name} no longer assigns "
                f"{', '.join(port.name for port in removed)}. The connections of "
                "these outputs were removed.",
                message_type="info",
                parent=self,
            )
        self.ct.set_parameter(OUTPUTS, names, self.name)
        self.create_outputs(self.ct.get_function_meta(self.name)["outputs"])
        if self.viewer is not None:
            added = [name for name in self.save_buttons if name not in previous]
            self.viewer.watch_save_buttons(self, added)
        self._parameter_changed(CODE)

    def mouseDoubleClickEvent(self, event):
        """Open a larger editor, as the code is not in a plugin."""
        self.open_parameter_dialog()
