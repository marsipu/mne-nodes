from copy import deepcopy

from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QScrollArea,
    QToolButton,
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
from mne_nodes.gui.gui_theme import set_style_property
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon, icon_size
from mne_nodes.gui.node.base_node import BaseNode, header_toggle
from mne_nodes.gui.widget_registry import dialog_parent

# Nodes with more parameters scroll them, at most this high.
_SCROLL_PARAMETERS = 8
_MAX_PANEL_HEIGHT = 320


def _set_changed(frame: QFrame, changed: bool) -> None:
    """Mark a parameter row as changed since its node last ran."""
    set_style_property(frame, "changed", changed)


def create_parameter_panel(ct, node_name, on_changed, scroll=True):
    """Create the parameter widgets of a function node.

    Parameters
    ----------
    ct : Controller
        The controller holding the parameter values.
    node_name : str
        Name of the node, including its suffix for duplicate nodes.
    on_changed : callable
        Called with the parameter name when a parameter changes.
    scroll : bool
        Scroll many parameters inside a panel of limited height.

    Returns
    -------
    panel : QWidget
        The panel with one row per parameter.
    guis : dict
        The parameter widgets by name.
    frames : dict
        The rows of the parameters by name, marked when changed.
    """
    from mne_nodes.gui import parameter

    func_meta = ct.get_function_meta(node_name)
    content = QWidget()
    content.setObjectName("parameterPanel")
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    guis, frames = {}, {}
    for param_name, param_kwargs in func_meta["parameters"].items():
        param_kwargs = deepcopy(param_kwargs)
        param_kwargs["groupbox_layout"] = False
        param_kwargs["description"] = ct.get_description(node_name, param_name)
        gui = getattr(parameter, param_kwargs.pop("gui"))
        # Importantly use the node name here to include the index suffix
        parameter_gui = gui(
            data=ct, name=param_name, function_name=node_name, **param_kwargs
        )
        frame = QFrame()
        frame.setObjectName("parameterRow")
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(6, 2, 2, 2)
        frame_layout.setSpacing(0)
        frame_layout.addWidget(parameter_gui)
        layout.addWidget(frame)
        guis[param_name] = parameter_gui
        frames[param_name] = frame
        parameter_gui.paramChanged.connect(
            lambda _value, name=param_name: on_changed(name)
        )
    parameter.align_titles(guis.values())
    if not scroll or len(guis) <= _SCROLL_PARAMETERS:
        return content, guis, frames
    panel = QScrollArea()
    panel.setObjectName("parameterPanel")
    panel.setWidgetResizable(True)
    panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    panel.setWidget(content)
    hint = content.sizeHint()
    scrollbar = panel.verticalScrollBar().sizeHint().width()
    panel.setFixedSize(hint.width() + scrollbar, min(hint.height(), _MAX_PANEL_HEIGHT))
    return panel, guis, frames


class ParameterDialog(QDialog):
    """Edit the parameters of a node in a window, e.g. for compact nodes."""

    def __init__(self, node):
        super().__init__(dialog_parent())
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"Parameters of {node.name}")
        self.node = node
        content, self.guis, self.frames = create_parameter_panel(
            node.ct, node.name, self._parameter_changed, scroll=False
        )
        for name, frame in self.frames.items():
            _set_changed(frame, bool(node.parameter_frames[name].property("changed")))
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setWidget(content)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll_area)
        layout.addWidget(buttons)

    def sizeHint(self):
        hint = super().sizeHint()
        content = self.findChild(QScrollArea).widget().sizeHint()
        hint.setWidth(max(hint.width(), content.width() + 48))
        hint.setHeight(max(hint.height(), content.height() + 80))
        return hint

    def showEvent(self, event):
        """Open at the size of the parameters, at most as large as allowed."""
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def _parameter_changed(self, name):
        # Show the new value also in the node, which marks it to rerun.
        node_gui = self.node.parameter_guis[name]
        node_gui.read_param()
        node_gui._update_gui()
        self.node._parameter_changed(name)


class FunctionNode(BaseNode):
    """Node for functions with inputs, outputs and parameters."""

    def __init__(self, ct, **kwargs):
        func_meta = ct.get_function_meta(kwargs["name"])
        if any(
            ct.find_io("write", [name, *meta["accepted_ports"]], meta.get("write"))
            for name, meta in func_meta["outputs"].items()
        ):
            checkbox = (
                "Save: Store the results of this node as derivatives. Otherwise, "
                "they are only passed on to the next nodes."
            )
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
        self.param_box, self.parameter_guis, self.parameter_frames = (
            create_parameter_panel(ct, self.name, self._parameter_changed)
        )
        self._parameter_dialog = None
        self.param_proxy = self.add_widget(self.param_box)
        # In compact nodes, this button replaces the parameters in the node and
        # opens them in a window.
        self.parameter_button = QToolButton()
        self.parameter_button.setIcon(icon("parameters"))
        self.parameter_button.setIconSize(icon_size(1.5))
        self.parameter_button.setToolTip("Edit parameters")
        self.parameter_button.clicked.connect(self.open_parameter_dialog)
        self.parameter_button_proxy = self.add_widget(self.parameter_button)
        settings = getattr(ct, "settings", None)
        self.set_compact(bool(settings and settings.get("compact_nodes")))

    def _add_overwrite_checkbox(self, checked):
        """Add a button next to Save to always overwrite saved results."""
        self.overwrite_widget = header_toggle(
            "overwrite",
            "Overwrite: Save results on every run. Otherwise, saved results are "
            "only overwritten if parameters of this or a previous node changed.",
        )
        self.overwrite_widget.setChecked(checked)
        self.overwrite_widget.setEnabled(self.checkbox_widget.isChecked())
        self.checkbox_widget.toggled.connect(self.overwrite_widget.setEnabled)
        self.header_bar.layout().insertWidget(0, self.overwrite_widget)

    def set_compact(self, compact: bool) -> None:
        """Hide the parameters in the node and edit them in a window instead."""
        has_parameters = bool(self.parameter_guis)
        self.param_proxy.setVisible(has_parameters and not compact)
        self.parameter_button_proxy.setVisible(has_parameters and compact)
        if self.scene() is not None:
            self.draw_node()

    def open_parameter_dialog(self) -> None:
        """Show the parameters of this node in a separate window."""
        if self._parameter_dialog is None:
            self._parameter_dialog = ParameterDialog(self)
            self._parameter_dialog.destroyed.connect(self._parameter_dialog_closed)
            self._parameter_dialog.show()
        else:
            self._parameter_dialog.raise_()
            self._parameter_dialog.activateWindow()

    def _parameter_dialog_closed(self) -> None:
        self._parameter_dialog = None

    def delete(self):
        if self._parameter_dialog is not None:
            self._parameter_dialog.close()
        super().delete()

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
        _set_changed(frame, dirty)
        if self._parameter_dialog is not None:
            _set_changed(self._parameter_dialog.frames[parameter_name], dirty)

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
