from copy import deepcopy

import qtawesome as qta
from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QCheckBox,
    QFrame,
    QGroupBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.conditions import condition_parameter
from mne_nodes.backend.exception_handling import get_exception_tuple
from mne_nodes.backend.package_utils import unload_source_modules
from mne_nodes.backend.plugin_package import get_plugin_source
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import raise_user_attention
from mne_nodes.gui.function_widgets import FunctionImporter
from mne_nodes.gui.node.base_node import BaseNode
from mne_nodes.gui.widget_registry import dialog_parent


class FunctionNode(BaseNode):
    """Node for functions with inputs, outputs and parameters."""

    def __init__(self, ct, **kwargs):
        from mne_nodes.gui import parameter

        func_meta = ct.get_function_meta(kwargs["name"])
        if any(
            ct.find_io("write", [name, *meta["accepted_ports"]], meta.get("write"))
            for name, meta in func_meta["outputs"].items()
        ):
            checkbox = "Save"
        else:
            checkbox = None
        force_overwrite = kwargs.pop("force_overwrite", False)
        # Ports follow the configuration. Saved ports only provide their ids,
        # which restore connections, so ports removed since then are dropped.
        saved_ports = kwargs.pop("ports", None) or []
        if isinstance(saved_ports, dict):
            saved_ports = saved_ports.values()
        old_ids = {
            (port["port_type"], port["name"]): port.get("old_id")
            for port in saved_ports
        }
        super().__init__(ct, checkbox=checkbox, startable=False, **kwargs)
        self.overwrite_widget = None
        if self.checkbox_widget is not None:
            self._add_overwrite_checkbox(force_overwrite)
        # Set Tooltip
        self.setToolTip(ct.get_description(kwargs["name"]))
        # Initialize inputs and outputs
        for input_name, input_kwargs in func_meta["inputs"].items():
            accepted_ports = [input_name, *input_kwargs.get("accepted_ports", [])]
            if input_name == "raw":
                accepted_ports += [*ct.raw_datatypes]
            optional = input_kwargs.get("optional", False)
            port = self.add_input(
                input_name,
                multi_connection=True,
                accepted_ports=accepted_ports,
                optional=optional,
                old_id=old_ids.get(("in", input_name)),
            )
            port.optional = optional
        for output_name, output_kwargs in func_meta["outputs"].items():
            accepted_ports = [output_name, *output_kwargs.get("accepted_ports", [])]
            if output_name == "raw":
                accepted_ports += [*ct.raw_datatypes]
            optional = output_kwargs.get("optional", False)
            port = self.add_output(
                output_name,
                multi_connection=True,
                accepted_ports=accepted_ports,
                optional=optional,
                old_id=old_ids.get(("out", output_name)),
            )
            port.optional = optional
        # Initialize the parameters
        self.parameter_guis = {}
        self.parameter_frames = {}
        self.param_box = QGroupBox("Parameters")
        if len(func_meta["parameters"]) > 5:
            box_layout = QVBoxLayout(self.param_box)
            scroll_area = QScrollArea()
            scroll_area.setWidgetResizable(True)
            box_layout.addWidget(scroll_area)
            scroll_widget = QWidget()
            scroll_area.setWidget(scroll_widget)
            layout = QVBoxLayout(scroll_widget)
        else:
            layout = QVBoxLayout(self.param_box)
        for param_name, param_kwargs in func_meta["parameters"].items():
            param_kwargs = deepcopy(param_kwargs)
            param_kwargs["groupbox_layout"] = False
            param_kwargs["description"] = ct.get_description(kwargs["name"], param_name)
            gui_name = param_kwargs.pop("gui")
            gui = getattr(parameter, gui_name)
            # Importantly use self.name here to include the index suffix
            parameter_gui = gui(
                data=self.ct, name=param_name, function_name=self.name, **param_kwargs
            )
            parameter_frame = QFrame()
            parameter_layout = QVBoxLayout(parameter_frame)
            parameter_layout.setContentsMargins(2, 2, 2, 2)
            parameter_layout.setSpacing(0)
            parameter_layout.addWidget(parameter_gui)
            layout.addWidget(parameter_frame)
            self.parameter_guis[param_name] = parameter_gui
            self.parameter_frames[param_name] = parameter_frame
            parameter_gui.paramChanged.connect(
                lambda _value, name=param_name: self._parameter_changed(name)
            )
        self.add_widget(self.param_box)

    def _add_overwrite_checkbox(self, checked):
        """Add a checkbox next to Save to always overwrite saved results."""
        # An icon instead of a label keeps the node title visible.
        self.overwrite_widget = QCheckBox()
        self.overwrite_widget.setIcon(qta.icon("mdi6.file-replace-outline"))
        self.overwrite_widget.setToolTip(
            "Overwrite: Save results on every run. Otherwise, saved results are "
            "only overwritten if parameters of this or a previous node changed."
        )
        self.overwrite_widget.setChecked(checked)
        self.overwrite_widget.setEnabled(self.checkbox_widget.isChecked())
        self.checkbox_widget.toggled.connect(self.overwrite_widget.setEnabled)
        self.checkbox_bar.layout().insertWidget(0, self.overwrite_widget)

    @property
    def force_overwrite(self):
        """Whether saved results are overwritten even if nothing changed."""
        return self.overwrite_widget is not None and self.overwrite_widget.isChecked()

    def get_description(self):
        description, target = super().get_description()
        description["force_overwrite"] = self.force_overwrite
        description["condition_inputs"] = self.condition_inputs()
        return description, target

    def condition_inputs(self, memo=None) -> list[str]:
        """Return the inputs connected to results per condition.

        These come from nodes selecting conditions or from nodes after them.
        """
        memo = {} if memo is None else memo
        return [
            port.name
            for port in self.inputs
            if any(
                getattr(cp.node, "produces_conditions", lambda _memo: False)(memo)
                for cp in port.execution_connected_ports
            )
        ]

    def produces_conditions(self, memo=None) -> bool:
        """Whether the results of this node are per condition.

        ``memo`` caches the answers of nodes already visited.
        """
        memo = {} if memo is None else memo
        if self.id not in memo:
            # Guards against cycles while this node is evaluated.
            memo[self.id] = False
            func_meta = self.ct.get_function_meta(self.name)
            # Inputs combining all conditions do not run the node per condition.
            memo[self.id] = condition_parameter(func_meta) is not None or any(
                not func_meta["inputs"].get(name, {}).get("all_conditions")
                for name in self.condition_inputs(memo)
            )
        return memo[self.id]

    def to_dict(self):
        node_dict = super().to_dict()
        node_dict["force_overwrite"] = self.force_overwrite
        return node_dict

    def _parameter_changed(self, parameter_name):
        """Mark this parameter and its dependent nodes for rerun."""
        self.set_parameter_dirty(parameter_name, True)
        if self.viewer is not None:
            self.viewer.mark_dirty(self)
        else:
            self.dirty = True

    def set_parameter_dirty(self, parameter_name, dirty):
        """Show whether a parameter has changed since its node last ran."""
        frame = self.parameter_frames.get(parameter_name)
        if frame is None:
            return
        frame.setObjectName("changedParameter" if dirty else "")
        frame.setStyleSheet(
            "QFrame#changedParameter { border: 2px solid #ff7828; }" if dirty else ""
        )

    def mouseDoubleClickEvent(self, event):
        """Open the function in its plugin, editable for local plugin sources."""
        super().mouseDoubleClickEvent(event)
        plugin_name = self.ct.get_plugin_from_function(self.name)
        try:
            function = self.ct.get_function_source(self.name)
            source = get_plugin_source(self.ct.plugin_paths(plugin_name))
        except (OSError, TypeError) as error:
            raise_user_attention(
                f"The source code of this function is not available: {error}",
                message_type="info",
            )
            return
        ct = self.ct

        def reload_plugin(_config_path):
            # The function may be in a helper module outside the plugin namespace.
            if function.editable:
                unload_source_modules([function.path])
            ct.reload_plugins(plugin_name)

        try:
            importer = FunctionImporter(
                parent=dialog_parent(),
                source=source,
                function=function,
                on_saved=reload_plugin,
            )
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), dialog_parent(), "Could not open the plugin."
            ).open()
            return
        importer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        importer.open()


class CommandNode(FunctionNode):
    """Node whose configured parameters form an executable argument vector."""

    def mouseDoubleClickEvent(self, event):
        metadata = self.ct.get_function_meta(self.name)
        raise_user_attention(
            "This node runs a command, not a Python function:\n"
            + " ".join(metadata["command"])
            + "\nEdit command/command_args in the plugin JSON configuration.",
            message_type="info",
            parent=self,
        )
