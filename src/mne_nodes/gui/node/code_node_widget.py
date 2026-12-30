"""The node running Python code written in it."""

from qtpy.QtWidgets import QHBoxLayout, QPushButton, QWidget

from mne_nodes.backend.code_node import (
    CODE,
    INPUTS,
    OUTPUTS,
    RESERVED,
    code_inputs,
    code_outputs,
)
from mne_nodes.gui.dialogs.user_interaction import raise_user_attention
from mne_nodes.gui.icons import icon
from mne_nodes.gui.node.function_node import FunctionNode


class CodeNode(FunctionNode):
    """Node with an editor for its code, whose names are the ports."""

    # The code defines the ports, which are the same for all datasets.
    own_parameters = False

    def __init__(self, ct, **kwargs):
        super().__init__(ct, **kwargs)
        self.update_button = QPushButton(icon("refresh"), "Update ports")
        self.update_button.setToolTip(
            "Look for the names the code assigns, as outputs, and those it only uses, "
            "as inputs, without running it. Connections of remaining names stay."
        )
        self.update_button.clicked.connect(self.update_ports)
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.addWidget(self.update_button)
        layout.addStretch()
        self.add_widget(row)

    def update_ports(self) -> None:
        """Take over the names used and assigned in the code as inputs and outputs."""
        code = self.ct.parameter(CODE, self.name)
        try:
            names = {"in": code_inputs(code), "out": code_outputs(code)}
        except (SyntaxError, ValueError) as error:
            raise_user_attention(
                f"The ports of {self.name} were not updated, as its code is not "
                f"valid: {error}",
                parent=self,
            )
            return
        if reserved := RESERVED.intersection(names["in"]):
            raise_user_attention(
                f"The ports of {self.name} were not updated, as these names can't be "
                f"inputs: {', '.join(sorted(reserved))}. Use other names in the code.",
                parent=self,
            )
            return
        previous = [port.name for port in self.outputs]
        if names == {"in": [port.name for port in self.inputs], "out": previous}:
            return
        removed = [p for p in self.ports if p.name not in names[p.port_type]]
        if connected := [port.name for port in removed if port.connected_ports]:
            raise_user_attention(
                f"The code of {self.name} no longer uses or assigns "
                f"{', '.join(connected)}. The connections of these ports were removed.",
                message_type="info",
                parent=self,
            )
        for port in removed:
            if port.port_type == "in":
                self.remove_port(port=port)
        self.ct.set_parameter(INPUTS, names["in"], self.name)
        self.ct.set_parameter(OUTPUTS, names["out"], self.name)
        meta = self.ct.get_function_meta(self.name)
        self.create_inputs(meta["inputs"])
        self._inputs = type(self._inputs)(
            sorted(
                self._inputs.items(), key=lambda item: names["in"].index(item[1].name)
            )
        )
        self.create_outputs(meta["outputs"])
        if self.viewer is not None:
            added = [name for name in self.save_buttons if name not in previous]
            self.viewer.watch_save_buttons(self, added)
        self._parameter_changed(CODE)

    def mouseDoubleClickEvent(self, event):
        """Open a larger editor, as the code is not in a plugin."""
        self.open_parameter_dialog()
