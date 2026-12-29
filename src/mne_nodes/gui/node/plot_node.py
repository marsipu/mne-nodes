"""The node showing data of any type with one of the views for it."""

import keyword

from qtpy.QtCore import QSizeF, Qt
from qtpy.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from mne_nodes.backend.array_plot import (
    ARRAY_VIEW,
    argument_name,
    array_plot_module,
    custom_node_config,
    used_parameters,
)
from mne_nodes.backend.function_meta import expand_function_meta
from mne_nodes.backend.plot_views import DATA, VIEW, type_label
from mne_nodes.gui.dialogs.user_interaction import get_user_input, raise_user_attention
from mne_nodes.gui.function_widgets import FunctionImporter
from mne_nodes.gui.node.base_node import NodeProxyWidget
from mne_nodes.gui.node.function_node import FunctionNode
from mne_nodes.gui.parameter.param import icon_button
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.misc_widgets import ComboBox

_KEEP_VIEW = object()


class ViewCombo(ComboBox):
    """Combo box looking up the views again before it opens.

    Views change when plugins are loaded.
    """

    def __init__(self, update_views):
        super().__init__(scrollable=False)
        self._update_views = update_views
        self.setSizeAdjustPolicy(self.SizeAdjustPolicy.AdjustToContents)

    def showPopup(self):
        """Open the list with the current views."""
        self._update_views()
        super().showPopup()


class PlotNode(FunctionNode):
    """Node adapting its inputs and parameters to the connected data and its view.

    The data type of the outputs connected to the input ``data`` defines the views to
    choose from. Inputs which another view needed stay connected, but are not used.

    Parameters
    ----------
    view : str | None
        The view of a new node. Nodes of pipeline files keep the saved view.
    """

    def __init__(self, ct, view=_KEEP_VIEW, **kwargs):
        if view is not _KEEP_VIEW:
            ct.set_view(kwargs["name"], view)
        saved_ports = kwargs.get("ports") or []
        if isinstance(saved_ports, dict):
            saved_ports = saved_ports.values()
        self._deleting = False
        super().__init__(ct, **kwargs)
        self.view_combo = ViewCombo(self._update_view_combo)
        self.view_combo.activated.connect(self._view_chosen)
        self._view_frame = QFrame()
        self._view_frame.setObjectName("parameterRow")
        row = QHBoxLayout(self._view_frame)
        row.setContentsMargins(6, 2, 2, 2)
        row.addWidget(QLabel("View"))
        row.addWidget(self.view_combo, 1)
        self.export_button = icon_button(
            "export_python",
            "Save this plot as a custom node with code of its own...",
            self.export_custom_node,
        )
        row.addWidget(self.export_button)
        panel = QWidget()
        panel.setObjectName("parameterPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._view_frame)
        self.view_proxy = NodeProxyWidget(self, self)
        self.view_proxy.setWidget(panel)
        self.widgets.insert(0, self.view_proxy)
        self.parameter_frames[VIEW] = self._view_frame
        # Connections of inputs which the view doesn't use
        used = self.function_inputs()
        for port in saved_ports:
            if port["port_type"] == "in" and port["name"] not in used:
                self.add_input(
                    port["name"],
                    multi_connection=True,
                    accepted_ports=port["accepted_ports"],
                    old_id=port.get("old_id"),
                )
        self._update_inputs()
        self._update_view_combo()
        self._update_replaced()

    @property
    def view(self) -> str | None:
        """The view of the node, None if no data was connected yet."""
        return self.ct.get("parameters").get(self.name, {}).get(VIEW)

    def function_inputs(self) -> dict:
        """Return the inputs of the view with their options."""
        return self.ct.get_function_meta(self.name)["inputs"]

    # Type of the data ###########################################################
    def type_of(self, output, _visited=()) -> str | None:
        """Return the type of the data of an output, None if it can't be shown.

        Functions for several types of data return the type they get, e.g. their
        output ``inst`` has the type of their input ``inst``.
        """
        kind = self.ct.data_type(output.name, output.accepted_ports)
        if kind is not None or not output.name.startswith("inst"):
            return kind
        for port in output.node.inputs:
            if "inst" not in (port.name, *port.accepted_ports):
                continue
            for source in port.connected_ports:
                if source not in _visited:
                    return self.type_of(source, (*_visited, output))
        return None

    def connected_type(self) -> str | None:
        """Return the type of the connected data."""
        sources = self.input(port_name=DATA).connected_ports
        return next((kind for port in sources if (kind := self.type_of(port))), None)

    def accepts(self, input_port, output_port) -> bool | None:
        """Accept all data with a view."""
        if input_port.name != DATA:
            kind = self.function_inputs().get(input_port.name, {}).get("data_type")
            if kind is None:
                return None
            return self.type_of(output_port) == kind
        # The type of "inst" is not known before its node is connected.
        is_instance = output_port.name.startswith("inst")
        return is_instance or self.type_of(output_port) is not None

    def matching_port(self, target_port):
        """Connect new nodes with their data."""
        data = self.input(port_name=DATA)
        if target_port.port_type == "out" and self.accepts(data, target_port):
            return data
        return super().matching_port(target_port)

    def connection_changed(self, input_port) -> None:
        """Choose a view for data of another type, and hide unused inputs."""
        if self._deleting:
            return
        if input_port.name == DATA:
            kind = self.connected_type()
            views = self.ct.type_views(kind)
            if views and self.view not in views:
                self.set_view(next(iter(views)))
                return
            self._update_view_combo()
            return
        self._update_replaced()
        if input_port.name not in self.function_inputs():
            self._update_inputs()
            if self.scene() is not None:
                self.draw_node()

    # View ########################################################################
    def _update_view_combo(self) -> None:
        """List the views for the connected data, or for data of the chosen view."""
        combo = self.view_combo
        combo.clear()
        kind = self.connected_type() or self.ct.view_type(self.view)
        views = self.ct.type_views(kind)
        if self.view is not None and self.view not in views:
            # E.g. of a plugin which is not installed
            views = {**views, self.view: f"{self.view} (not available)"}
        for view, title in views.items():
            combo.addItem(title, view)
            combo.setItemData(
                combo.count() - 1, view.partition(":")[0], Qt.ItemDataRole.ToolTipRole
            )
        combo.setCurrentIndex(combo.findData(self.view))
        combo.setPlaceholderText("Select a view" if views else "Connect data")
        tip = f"How to show {type_label(kind)}" if kind else "Connect the data to plot"
        combo.setToolTip(tip)
        self.export_button.setVisible(self.view == ARRAY_VIEW)
        self.view_proxy.resize(QSizeF(self.view_proxy.widget().sizeHint()))

    def _view_chosen(self, index: int) -> None:
        if (view := self.view_combo.itemData(index)) != self.view:
            self.set_view(view)

    def set_view(self, view: str | None) -> None:
        """Show the data with another view, whose parameters are kept per view."""
        self.ct.set_view(self.name, view)
        self.reload_view()
        self._parameter_changed(VIEW)

    def reload_view(self) -> None:
        """Take over the inputs and parameters of the view, e.g. after changes."""
        if self._parameter_dialog is not None:
            self._parameter_dialog.close()
        self._drawing = True
        try:
            self._update_inputs()
            self._update_view_combo()
            self.replace_parameters()
        finally:
            self._drawing = False
        self._update_replaced()
        self.parameter_frames[VIEW] = self._view_frame
        self.setToolTip(self.ct.get_description(self.name))
        if self.scene() is not None:
            self.draw_node()

    def _update_replaced(self) -> None:
        """Disable the parameters replaced by a connected input."""
        parameters = self.ct.get_function_meta(self.name)["parameters"]
        connected = {port.name for port in self.inputs if port.connected_ports}
        for name, frame in self.parameter_frames.items():
            replaced_by = parameters.get(name, {}).get("replaced_by")
            if replaced_by is not None:
                frame.setEnabled(replaced_by not in connected)

    def export_custom_node(self) -> None:
        """Open the code of the configured plot to save it as a custom node."""
        parent = dialog_parent()
        name = get_user_input(
            "Name of the function for the new node:", text="plot_lines", parent=parent
        )
        if not name:
            return
        if not name.isidentifier() or keyword.iskeyword(name):
            raise_user_attention(f"'{name}' is no valid name of a function.")
            return
        if name in self.ct.function_meta:
            raise_user_attention(f"There is already a function '{name}'.")
            return
        code, config = self.custom_node(name)
        importer = FunctionImporter(
            parent=parent,
            plugin_name=f"{name}_plugin",
            on_saved=self.ct.load_plugin_path,
        )
        importer.func_config = {name: config}
        importer.analyze_code(code)
        importer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        importer.open()

    def custom_node(self, name: str) -> tuple[str, dict]:
        """Return the code and configuration of the plot as a function."""
        sources = {
            port.name: port.connected_ports[0].name
            for port in self.inputs
            if port.name in self.function_inputs() and port.connected_ports
        }
        y = argument_name(sources.get(DATA, "values"))
        x = argument_name(sources["x"], (y,)) if "x" in sources else None
        parameters = self.ct.func_parameters(self.name)
        code = array_plot_module(name, parameters, y, x)
        config = custom_node_config(
            used_parameters(parameters, x is not None), [y, x] if x else [y]
        )
        config = expand_function_meta(config)
        config["category"] = f"{name}_plugin"
        config["plot"] = True
        return code, config

    def _update_inputs(self) -> None:
        """Add the inputs of the view, and hide those it doesn't use.

        Connections of unused inputs stay in case the user returns to their view.
        """
        used = self.function_inputs()
        self.create_inputs(used)
        for port in self.inputs:
            unused = port.name not in used
            port.setVisible(not unused or bool(port.connected_ports))
            port.setOpacity(0.45 if unused else 1.0)
            port.setToolTip("Not used by this view" if unused else "")
            # The name of the data in the view, e.g. "y"
            port.text.setPlainText(used.get(port.name, {}).get("label", port.name))
            if unused:
                port.optional = True
        order = list(used)
        self._inputs = type(self._inputs)(
            sorted(
                self._inputs.items(),
                key=lambda item: (
                    order.index(item[1].name) if item[1].name in used else len(order)
                ),
            )
        )

    def used_sources(self, ports: list, input_port) -> list:
        """Leave out data for inputs which the view doesn't use."""
        return ports if input_port.name in self.function_inputs() else []

    def get_description(self):
        """Return the description without inputs the view doesn't use."""
        description, target = super().get_description()
        used = self.function_inputs()
        for key in ("inputs", "input_ports"):
            description[key] = {k: v for k, v in description[key].items() if k in used}
        return description, target

    def to_dict(self):
        """Serialize the node without the hidden inputs of other views."""
        node_dict = super().to_dict()
        used = self.function_inputs()
        for port in self.inputs:
            if port.name not in used and not port.connected_ports:
                node_dict["ports"].pop(port.id)
        return node_dict

    def delete(self):
        """Remove the node, keeping its view until then."""
        self._deleting = True
        super().delete()
