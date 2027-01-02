import html
from copy import deepcopy

from qtpy.QtCore import QPointF, QSizeF, Qt, QUrl
from qtpy.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPen, QPolygonF
from qtpy.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.conditions import ALL_TRIALS, condition_parameter, split_entry
from mne_nodes.backend.controller import JOINT, OWN, SKIP
from mne_nodes.backend.exception_handling import get_exception_tuple
from mne_nodes.backend.function_meta import (
    FIGURES,
    figure_outputs,
    first_sentence,
    is_subjects_dir,
    offers_figures,
    plain_text,
)
from mne_nodes.backend.joint_datasets import JointController
from mne_nodes.backend.package_utils import unload_source_modules
from mne_nodes.backend.parameter_links import link_type, linked_parameters
from mne_nodes.backend.pipeline_script import DATASET
from mne_nodes.backend.plot_views import VIEW
from mne_nodes.backend.plugin_package import get_plugin_source
from mne_nodes.backend.run_levels import GROUP_LEVELS
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.link_parameters_dialog import LinkParametersDialog
from mne_nodes.gui.dialogs.user_interaction import raise_user_attention
from mne_nodes.gui.function_widgets import FunctionImporter
from mne_nodes.gui.gui_theme import set_style_property, theme_color, theme_window
from mne_nodes.gui.icons import icon, icon_size
from mne_nodes.gui.node.base_node import (
    BaseNode,
    NodeProxyWidget,
    icon_toggle,
    invalidate_layouts,
    title_font,
)
from mne_nodes.gui.node.dataset_switch import DatasetSwitch
from mne_nodes.gui.node.node_defaults import defaults
from mne_nodes.gui.node.pipes import parallel_paths
from mne_nodes.gui.parameter.condition_gui import ConditionGui
from mne_nodes.gui.parameter.param import align_titles
from mne_nodes.gui.parameter.parameter_form import (
    FormParameter,
    ParameterForm,
    ParameterSource,
)
from mne_nodes.gui.widget_registry import dialog_parent

# Nodes showing more parameters scroll them, at most this high.
_SCROLL_PARAMETERS = 8
_MAX_PANEL_HEIGHT = 320
# Names of the scrolled parameters and the button showing more of them
SCROLLED_PARAMETERS = "scrolledParameters"
MORE_PARAMETERS = "moreParameters"


def _set_changed(frame: QFrame, changed: bool) -> None:
    """Mark a parameter row as changed since its node last ran."""
    set_style_property(frame, "changed", changed)


def _more_button(frames: list[QFrame]) -> QToolButton:
    """Return a button to show and hide the rows of further parameters."""
    button = QToolButton()
    button.setObjectName(MORE_PARAMETERS)
    button.setCheckable(True)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setToolTip(
        "Settings > Node Editor defines how many parameters a node shows at first."
    )

    def show_frames(visible):
        button.setText("Show fewer" if visible else f"Show {len(frames)} more")
        button.setArrowType(Qt.ArrowType.UpArrow if visible else Qt.ArrowType.DownArrow)
        for frame in frames:
            frame.setVisible(visible)

    button.toggled.connect(show_frames)
    show_frames(False)
    return button


def _further_parameters(ct, node_name: str, parameters: dict) -> list[str]:
    """Return the parameters to hide behind a button.

    The first parameters are shown up to the number in the settings, without those
    marked as ``advanced``. Changed parameters are always shown.
    """
    settings = getattr(ct, "settings", None)
    limit = settings.get("shown_parameters") if settings else "all"
    if limit == "all":
        return []
    names = [name for name, meta in parameters.items() if not meta.get("advanced")]
    first = names[: int(limit)]
    hidden = [
        name
        for name in parameters
        if name not in first
        and repr(ct.parameter(name, node_name)) == repr(ct.get_default(name, node_name))
    ]
    # The button needs as much space as a single parameter.
    return hidden if len(hidden) > 1 else []


def _shown_parameters(ct, node_name: str) -> dict[str, dict]:
    """Return the configurations of the parameters a node shows by name."""
    func_meta = ct.get_function_meta(node_name)
    parameters = {}
    for param_name, param_kwargs in func_meta["parameters"].items():
        if is_subjects_dir(param_name):
            # Set for the dataset in the BIDS menu
            continue
        if param_name == "overwrite" and ct.writes_subject_files(node_name):
            # Replaced by the overwrite button of the node
            continue
        if param_name == VIEW and func_meta.get("plot_node"):
            # Chosen at the top of the node
            continue
        parameters[param_name] = param_kwargs
    return parameters


def _create_parameter_gui(
    ct, node_name: str, name: str, config: dict, available_conditions, **kwargs
):
    """Create the widget of a parameter of a node."""
    from mne_nodes.gui import parameter

    config = {**deepcopy(config), **kwargs, "groupbox_layout": False}
    # An input can replace the parameter, see PlotNode.
    config.pop("replaced_by", None)
    config.pop("advanced", None)
    config["description"] = ct.get_description(node_name, name)
    gui_class = parameter.gui_class(config.pop("gui"))
    # Importantly use the node name here to include the index suffix
    gui = gui_class(data=ct, name=name, function_name=node_name, **config)
    if isinstance(gui, ConditionGui):
        gui.available_conditions = available_conditions
    return gui


def create_parameter_panel(
    ct, node_name, on_changed, scroll=True, available_conditions=None
):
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
    available_conditions : callable | None
        Returns the conditions a ``ConditionGui`` can select, see
        ``FunctionNode.available_conditions``.

    Returns
    -------
    panel : QWidget
        The panel with one row per parameter.
    guis : dict
        The parameter widgets by name.
    frames : dict
        The rows of the parameters by name, marked when changed.
    """
    content = QWidget()
    content.setObjectName("parameterPanel")
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    guis, frames = {}, {}
    parameters = _shown_parameters(ct, node_name)
    hidden = _further_parameters(ct, node_name, parameters)
    for param_name, param_kwargs in parameters.items():
        parameter_gui = _create_parameter_gui(
            ct, node_name, param_name, param_kwargs, available_conditions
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
    align_titles(guis.values())
    scroll = scroll and len(guis) > _SCROLL_PARAMETERS
    if not scroll and not hidden:
        return content, guis, frames
    panel = QWidget()
    panel.setObjectName("parameterPanel")
    panel_layout = QVBoxLayout(panel)
    panel_layout.setContentsMargins(0, 0, 0, 0)
    panel_layout.setSpacing(2)
    if scroll:
        scroll_area = QScrollArea()
        scroll_area.setObjectName(SCROLLED_PARAMETERS)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setWidget(content)
        content = scroll_area
    panel_layout.addWidget(content)
    if hidden:
        # Below the scrolled parameters, so that it can always be reached
        panel_layout.addWidget(
            _more_button([frames[name] for name in hidden]),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
    return panel, guis, frames


def _accepted_ports(name: str, port_meta: dict) -> list[str]:
    """Return the names a port can be connected to."""
    return [name, *port_meta.get("accepted_ports", [])]


def port_tooltip(port_meta: dict) -> str:
    """Return the data types of a port and whether it can be left unconnected."""
    if port_meta.get("same_as"):
        return f"Same type as {port_meta['same_as']}"
    types = " or ".join(port_meta.get("types") or [])
    return f"{types} (optional)" if types and port_meta.get("optional") else types


class NodeParameters(ParameterSource):
    """The parameters of a node, which are stored in the controller."""

    can_link = True

    def __init__(self, node):
        self.node = node
        super().__init__(node.ct, _shown_parameters(node.ct, node.name))

    def form_parameters(self) -> list[FormParameter]:
        """Return the parameters with their descriptions."""
        parameters = []
        for name, config in self.configs.items():
            description = self.data.get_description(self.node.name, name)
            summary = first_sentence(description)
            if plain_text(description) == summary:
                # There is nothing more to show
                description = ""
            elif not Qt.mightBeRichText(description):
                description = html.escape(description)
            parameters.append(
                FormParameter(
                    name,
                    summary=html.escape(summary),
                    description=description,
                    title=config.get("alias") or "",
                )
            )
        return parameters

    def create_field(self, name: str) -> QWidget:
        """Return the same widget as in the node, without a title."""
        return _create_parameter_gui(
            self.data,
            self.node.name,
            name,
            self.configs[name],
            self.node.shown_conditions,
            show_title=False,
        )

    def is_changed(self, name: str) -> bool:
        """Whether a value differs from the default."""
        value = self.data.parameter(name, self.node.name)
        return repr(value) != repr(self.data.get_default(name, self.node.name))

    def reset(self, name: str) -> None:
        """Use the default value again."""
        default = self.data.get_default(name, self.node.name)
        self.data.set_parameter(name, default, self.node.name)

    def mark_row(self, name: str, row: QFrame) -> None:
        """Show if a parameter changed since the last run or is connected."""
        node_frame = self.node.parameter_frames[name]
        _set_changed(row, bool(node_frame.property("changed")))
        row.setEnabled(node_frame.isEnabled())

    def links(self, name: str) -> list[str] | None:
        """Return the parameters which change with this one, e.g. "filter: l_freq"."""
        viewer = self.node.viewer
        if viewer is None or link_type(self.data, self.node.name, name) is None:
            return None
        return [
            f"{viewer.function_nodes[node].title}: {linked}"
            for node, linked in linked_parameters(self.data, self.node.name, name)
            if node in viewer.function_nodes
        ]

    def edit_links(self, name: str, parent: QWidget) -> None:
        """Let the user choose the linked parameters."""
        viewer = self.node.viewer
        candidates = viewer.link_candidates(self.node, name)
        if not candidates:
            raise_user_attention(
                f"No other parameter in the pipeline has the same type as {name}.",
                message_type="info",
                parent=parent,
            )
            return
        linked = linked_parameters(self.data, self.node.name, name)
        dialog = LinkParametersDialog(
            f"{self.node.title}: {name}",
            candidates,
            [entry for entry in linked if entry in candidates],
            parent.window(),
        )
        dialog.accepted.connect(
            lambda: viewer.link_parameters(self.node, name, dialog.chosen)
        )
        dialog.open()


class ParameterDialog(BaseDialog):
    """Edit the parameters of a node in a window with their descriptions."""

    def __init__(self, node):
        super().__init__(dialog_parent())
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"Parameters of {node.name}")
        self.node = node
        source = NodeParameters(node)
        self.form = ParameterForm(source.form_parameters(), source)
        self.form.parameterChanged.connect(self._parameter_changed)
        self.form.pageChanged.connect(self._mark_rows)
        self._mark_rows()
        if node.viewer is not None:
            node.viewer.ParameterChanged.connect(self._node_changed)
            node.viewer.ParameterLinksChanged.connect(self._links_changed)
        layout = QVBoxLayout(self)
        layout.addWidget(self.form)

    @property
    def frames(self) -> dict[str, QFrame]:
        """The shown rows by parameter."""
        return self.form.rows

    @property
    def guis(self) -> dict[str, QWidget]:
        """The shown parameter widgets by parameter."""
        return {name: row.field for name, row in self.form.rows.items()}

    def _mark_rows(self):
        """Show which parameters have changed since the last run or are connected."""
        for name, frame in self.frames.items():
            self.form.source.mark_row(name, frame)

    def _parameter_changed(self, name):
        self.node.show_changed_value(name)

    def _node_changed(self, node, name):
        """Show a value which was changed here, in the node or by a link."""
        if node is self.node:
            self.form.update_value(name)

    def _links_changed(self):
        for row in self.form.rows.values():
            row.update_state()


# Marks plot nodes not showing their figures in ``save_outputs`` of pipeline files.
# Older versions ignore it there, but drop nodes with unknown keys.
HIDDEN_FIGURES = "hidden_figures"


class FunctionNode(BaseNode):
    """Node for functions with inputs, outputs and parameters."""

    # Whether parameters can differ between datasets
    own_parameters = True

    def __init__(self, ct, **kwargs):
        func_meta = ct.get_function_meta(kwargs["name"])
        # Pipelines before per-output saving overwrite all outputs or none.
        force_overwrite = kwargs.pop("force_overwrite", False)
        save_outputs = kwargs.pop("save_outputs", None)
        overwrite_outputs = kwargs.pop("overwrite_outputs", None)
        # Ports follow the configuration. Saved ports only provide their ids,
        # which restore connections, so ports removed since then are dropped.
        saved_ports = kwargs.pop("ports", None) or []
        if isinstance(saved_ports, dict):
            saved_ports = saved_ports.values()
        old_ids = {
            (port["port_type"], port["name"]): port.get("old_id")
            for port in saved_ports
        }
        super().__init__(ct, startable=False, **kwargs)
        # Buttons to save and overwrite outputs which can be saved, by name
        self.save_buttons = {}
        self.overwrite_buttons = {}
        # Buttons to show the figures of plot nodes and to save images of them
        self.show_button = None
        self.figures_button = None
        # Figure outputs of plot nodes, which are hidden until they are needed, and
        # the button to show them, see update_hidden_outputs
        self.extra_outputs = []
        self.extra_button = None
        # Button of nodes which only write files of the FreeSurfer subject
        self.files_button = None
        if ct.writes_subject_files(self.name):
            self._add_files_button(force_overwrite)
        # The number of routes the node runs for or gets at once, see set_routes
        self._n_routes = 1
        self.route_badge = QLabel()
        self.route_badge.setVisible(False)
        self.header_bar.layout().addWidget(self.route_badge)
        # Set Tooltip
        self.setToolTip(ct.get_description(kwargs["name"]))
        # Initialize inputs and outputs
        self.create_inputs(func_meta["inputs"], old_ids)
        self.create_outputs(func_meta["outputs"], old_ids)
        if offers_figures(self.name, func_meta):
            port = self.add_output(
                FIGURES,
                multi_connection=True,
                accepted_ports=[FIGURES],
                old_id=old_ids.get(("out", FIGURES)),
            )
            port.setToolTip("The figures of this node, to connect to a report")
            self.figures_button = icon_toggle(
                "save_results",
                "Save plots: Store an image of each figure in the folder 'plots' of "
                "the results on every run. The settings define the file format.",
            )
            self.show_button = icon_toggle(
                "show_plots",
                "Show plots: Open the figures in a window. Otherwise, they are only "
                "saved or added to a report, if this is on.",
            )
            self.show_button.setChecked(True)
            buttons = [self.show_button, self.figures_button]
            # Others, e.g. Brain, are made to pass on their figure.
            if "plot" in self.name.lower():
                names = figure_outputs(self.name, func_meta)
                self.extra_outputs = [p for p in self.outputs if p.name in names]
            if self.extra_outputs:
                self.extra_button = QToolButton()
                self.extra_button.setCheckable(True)
                self.extra_button.toggled.connect(
                    lambda _checked: self.update_hidden_outputs()
                )
                buttons.insert(0, self.extra_button)
            self._add_bar(FIGURES, *buttons)
            self.update_hidden_outputs()
        if overwrite_outputs is None:
            overwrite_outputs = list(self.overwrite_buttons) * bool(force_overwrite)
        for name, button in self.overwrite_buttons.items():
            button.setChecked(name in overwrite_outputs)
        if save_outputs is not None:
            self.set_saved_outputs(save_outputs)
        # Shown if several datasets reach the node, see update_dataset_switch
        self.dataset_switch: DatasetSwitch | None = None
        self.switch_proxy = None
        # Initialize the parameters
        self._parameter_dialog = None
        self._create_parameters()
        # In compact nodes, this button in the upper-right corner replaces the
        # parameters in the node and opens them in a window.
        self.parameter_button = QToolButton()
        self.parameter_button.setIcon(icon("parameters"))
        self.parameter_button.setIconSize(icon_size(font=title_font()))
        self.parameter_button.setToolTip("Edit parameters")
        self.parameter_button.clicked.connect(self.open_parameter_dialog)
        self.header_bar.layout().addWidget(self.parameter_button)
        settings = getattr(ct, "settings", None)
        self.set_compact(bool(settings and settings.get("compact_nodes")))

    def create_inputs(self, inputs: dict, old_ids: dict | None = None) -> None:
        """Add the ports of the inputs, or update those which exist."""
        old_ids = old_ids or {}
        for input_name, input_kwargs in inputs.items():
            if input_kwargs.get("shared_with"):
                # Connected to another input, see ``split_sources``
                continue
            accepted_ports = _accepted_ports(input_name, input_kwargs)
            if input_name == "raw":
                accepted_ports += [*self.ct.raw_datatypes]
            if input_kwargs.get("accepts_any"):
                accepted_ports = []
            port = self.add_input(
                input_name,
                multi_connection=True,
                accepted_ports=accepted_ports,
                old_id=old_ids.get(("in", input_name)),
            )
            port.accepted_ports = accepted_ports
            port.types = input_kwargs.get("types") or []
            port.optional = input_kwargs.get("optional", False)
            port.setToolTip(port_tooltip(input_kwargs))

    def create_outputs(self, outputs: dict, old_ids: dict | None = None) -> None:
        """Add the ports of the outputs in their order, and remove others."""
        old_ids = old_ids or {}
        existing = {port.name: port for port in self.outputs}
        for name in existing.keys() - outputs.keys():
            self.remove_port(port=existing[name])
            self.save_buttons.pop(name, None)
            self.overwrite_buttons.pop(name, None)
            if name in self.output_bars:
                self.remove_proxy(self.output_bars.pop(name))
        for name, meta in outputs.items():
            if name in existing:
                continue
            accepted_ports = _accepted_ports(name, meta)
            if name == "raw":
                accepted_ports += [*self.ct.raw_datatypes]
            optional = meta.get("optional", False)
            port = self.add_output(
                name,
                multi_connection=True,
                accepted_ports=accepted_ports,
                optional=optional,
                old_id=old_ids.get(("out", name)),
                types=meta.get("types"),
                same_as=meta.get("same_as"),
            )
            port.optional = optional
            port.setToolTip(port_tooltip(meta))
            candidates = [name, *meta["accepted_ports"], *(meta.get("types") or [])]
            if self.ct.find_io("write", candidates, meta.get("write")):
                self._add_output_bar(name)
        order = list(outputs)
        self._outputs = type(self._outputs)(
            sorted(self._outputs.items(), key=lambda item: order.index(item[1].name))
        )
        if self.scene() is not None:
            self.draw_node()

    def _create_parameters(self) -> None:
        """Show the parameters in the node."""
        self.param_box, self.parameter_guis, self.parameter_frames = (
            create_parameter_panel(
                self.ct,
                self.name,
                self._parameter_changed,
                available_conditions=self.shown_conditions,
            )
        )
        self.param_proxy = self.add_widget(self.param_box)
        self._fit_parameters()
        for port in self.inputs:
            self._update_entered(port)
        for gui in self.parameter_guis.values():
            gui.sizeChanging.connect(self._parameters_resizing)
        if (more := self._more_button()) is not None:
            more.toggled.connect(lambda: self._parameters_resizing(False))

    def _more_button(self) -> QToolButton | None:
        return self.param_box.findChild(QToolButton, MORE_PARAMETERS)

    def set_dataset(self, ct) -> None:
        """Show the parameters for another dataset, given by its controller."""
        self.ct = ct
        if self._parameter_dialog is not None:
            self._parameter_dialog.close()
        self.replace_parameters()

    def shows(self, input_node) -> bool:
        """Whether the parameters shown are for the dataset of an input node."""
        return input_node is None or self._ct.dataset_key == input_node.ct.dataset_key

    def update_dataset_switch(self, datasets: list[tuple], joint: bool = False) -> None:
        """Let the user choose how the node processes each of several datasets.

        ``datasets`` are the names and controllers of those reaching the node. The
        switch is hidden for a single one, which the node then always processes. If
        it is ``joint``, the only one stands for all datasets together.
        """
        shown = joint or len(datasets) > 1
        if shown and self.dataset_switch is None:
            self.dataset_switch = DatasetSwitch(own=self.own_parameters)
            self.dataset_switch.dataset_chosen.connect(self.set_dataset)
            self.dataset_switch.mode_chosen.connect(self._set_dataset_mode)
            self.dataset_switch.settings_requested.connect(
                self.viewer.show_joint_settings
            )
            self.switch_proxy = self.add_widget(self.dataset_switch)
            self.widgets.remove(self.switch_proxy)
            self.widgets.insert(0, self.switch_proxy)
        elif not shown and self.dataset_switch is not None:
            self.widgets.remove(self.switch_proxy)
            self.remove_proxy(self.switch_proxy)
            self.dataset_switch = self.switch_proxy = None
        elif not shown:
            return
        if shown:
            self.dataset_switch.show_datasets(datasets, self._ct, self.name, joint)
        self._enable_parameters()
        if self.scene() is not None:
            self.draw_node()

    def _set_dataset_mode(self, mode: str) -> None:
        """Choose how the node processes the shown dataset, or all of them."""
        joint = JOINT in (mode, self._ct.dataset_mode(self.name))
        if joint and mode != JOINT and self.viewer is not None:
            # The switch shows the datasets again.
            self._ct = self.viewer.input_nodes_of(self)[0].ct
        self._ct.set_dataset_mode(self.name, mode)
        if joint:
            # It has other results now.
            self._dirty.clear()
        self.replace_parameters()
        if self.viewer is not None:
            self.viewer.dataset_mode_changed(self)
            view = self.viewer.joint_view
            if mode == JOINT and view is not None and view.ct.deriv_root is None:
                self.viewer.show_joint_settings()

    def skips(self, ct) -> bool:
        """Whether the node is left out for the dataset of a controller.

        The choice is kept without the switch, but only applies while it is shown.
        """
        return self.dataset_switch is not None and ct.dataset_mode(self.name) == SKIP

    def _enable_parameters(self) -> None:
        self.param_box.setEnabled(not self.skips(self._ct))

    def passed_input(self, output):
        """Return the input an output passes on if the node is skipped, if any.

        It is the input of the same kind of data, e.g. ``raw`` of a filter.
        """
        names = (output.same_as, output.name)
        return next((port for port in self.inputs if port.name in names), None)

    def replace_parameters(self) -> None:
        """Show the parameters of the current metadata instead of the previous ones."""
        previous = self._more_button()
        expanded = previous is not None and previous.isChecked()
        self.widgets.remove(self.param_proxy)
        self.remove_proxy(self.param_proxy)
        self._create_parameters()
        self._enable_parameters()
        if expanded and (more := self._more_button()) is not None:
            more.setChecked(True)
        self.set_compact(self._compact)
        if self.viewer is not None:
            self.viewer.ParametersReplaced.emit()

    def update_shown_parameters(self) -> None:
        """Show as many parameters as the settings define."""
        changed = [
            name
            for name, frame in self.parameter_frames.items()
            if frame.property("changed")
        ]
        self.replace_parameters()
        for name in changed:
            self.set_parameter_dirty(name, True)

    def _add_files_button(self, checked: bool) -> None:
        """Add a button to run a node again whose files are up to date."""
        self.files_button = icon_toggle(
            "overwrite",
            "Overwrite files: Write the files of the FreeSurfer subject on every run. "
            "Otherwise, the node only runs if they are missing or parameters of this "
            "or a previous node changed.",
        )
        parameters = self.ct.get_function_meta(self.name)["parameters"]
        if "overwrite" in parameters and self.ct.parameter("overwrite", self.name):
            # Pipelines before this button have it as a parameter.
            checked = True
            self.ct.set_parameter("overwrite", False, self.name)
        self.files_button.setChecked(bool(checked))
        self.header_bar.layout().addWidget(self.files_button)

    @property
    def overwrite_files(self) -> bool:
        """Whether the node writes files of the subject on every run."""
        return self.files_button is not None and self.files_button.isChecked()

    def _add_output_bar(self, name: str) -> None:
        """Add buttons to save and overwrite an output next to its label."""
        overwrite = icon_toggle(
            "overwrite",
            f"Overwrite {name}: Save it on every run. Otherwise, a saved {name} is "
            "only overwritten if parameters of this or a previous node changed.",
        )
        save = icon_toggle(
            "save_results",
            f"Save {name}: Store it as a derivative. Otherwise, it is only passed "
            "on to the next nodes.",
        )
        overwrite.setEnabled(False)
        save.toggled.connect(overwrite.setEnabled)
        self._add_bar(name, overwrite, save)
        self.save_buttons[name] = save
        self.overwrite_buttons[name] = overwrite

    def _add_bar(self, name: str, *buttons) -> None:
        """Show buttons next to the label of an output."""
        bar = QWidget()
        theme_window(bar)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for button in buttons:
            layout.addWidget(button)
            # Shown buttons count for the size of the bar before it is shown.
            button.show()
        bar.adjustSize()
        proxy = NodeProxyWidget(self, self)
        proxy.setWidget(bar)
        self.output_bars[name] = proxy

    def update_hidden_outputs(self, dragged_input=None) -> None:
        """Hide the figure outputs of a plot node unless they are needed.

        They are easily confused with the output ``figures``. They are shown if they
        are connected, fit to *dragged_input*, or if the user wants to see them.
        """
        if self.extra_button is None:
            return
        unused = [port for port in self.extra_outputs if not port.connected_ports]
        changed = self.extra_button.isHidden() == bool(unused)
        for port in self.extra_outputs:
            visible = (
                port not in unused
                or self.extra_button.isChecked()
                or (dragged_input is not None and port.compatible(dragged_input, False))
            )
            changed |= visible != port.isVisible()
            port.setVisible(visible)
        self.extra_button.setVisible(bool(unused))
        text = f"+{len(unused)}"
        changed |= text != self.extra_button.text()
        self.extra_button.setText(text)
        self.extra_button.setToolTip(
            f"Show or hide: {', '.join(port.name for port in unused)}\n"
            f"Use {FIGURES} for reports. Only nodes that change the plot, e.g. to add "
            "labels, need the figure itself."
        )
        if not changed:
            return
        bar = self.output_bars[FIGURES]
        invalidate_layouts(bar.widget())
        # Otherwise, the bar keeps the minimum size of its previous buttons.
        bar.widget().layout().activate()
        bar.updateGeometry()
        bar.resize(QSizeF(bar.widget().sizeHint()))
        if self.scene() is not None:
            self.draw_node()

    @property
    def saves_figures(self) -> bool:
        """Whether images of the figures of a plot node are saved."""
        return self.figures_button is not None and self.figures_button.isChecked()

    def saved_outputs(self) -> list[str]:
        """Names of the outputs which are saved."""
        return [name for name, bt in self.save_buttons.items() if bt.isChecked()]

    def overwritten_outputs(self) -> list[str]:
        """Names of the saved outputs which are saved on every run."""
        saved = self.saved_outputs()
        return [
            name
            for name, button in self.overwrite_buttons.items()
            if button.isChecked() and name in saved
        ]

    @property
    def shows_figures(self) -> bool:
        """Whether the figures of a plot node are shown."""
        return self.show_button is None or self.show_button.isChecked()

    def save_settings(self) -> list[str]:
        """Names of the saved outputs, including the settings of plot nodes."""
        return [
            *self.saved_outputs(),
            *[FIGURES] * self.saves_figures,
            *[HIDDEN_FIGURES] * (not self.shows_figures),
        ]

    def set_saved_outputs(self, names) -> None:
        """Save exactly the outputs in *names*, see ``save_settings``."""
        if self.figures_button is not None:
            self.figures_button.setChecked(FIGURES in names)
            self.show_button.setChecked(HIDDEN_FIGURES not in names)
        for name, button in self.save_buttons.items():
            button.setChecked(name in names)

    def isChecked(self):
        """Whether any output of this node is saved."""
        return bool(self.saved_outputs())

    def setChecked(self, checked):
        """Save all outputs which can be saved, or none."""
        for button in self.save_buttons.values():
            button.setChecked(checked)

    def _lane_width(self, inputs, outputs):
        """Room for the lines from inputs to the outputs they lead to."""
        if not outputs:
            return 0.0
        return 3.0 * defaults["ports"]["spacing"] if inputs else 24.0

    def paint_lane(self, painter):
        """Show which input an output transforms, or that it is new.

        A line leads from an input to the output of the same type, like raw to
        raw. Outputs of a new type get a spark, with dotted lines from all
        inputs. There is one line per route the node runs for.
        """
        inputs = [p for p in self.inputs if p.isVisible()]
        outputs = [p for p in self.outputs if p.isVisible()]
        if not outputs:
            return
        inset = defaults["nodes"]["label_inset"]
        left = inset + 2 + self._label_width(inputs) if inputs else inset
        right = self._width - self._label_width(outputs) - inset - 8
        right -= self._bar_width(outputs)

        def center(port):
            return port.pos().y() + port.boundingRect().height() / 2

        def type_color(port, alpha=1.0):
            color = port.datatype_color()
            color = QColor(color) if color else theme_color("text_muted")
            color.setAlphaF(alpha)
            return color

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        by_name = {port.name: port for port in inputs}
        size = 5.0
        for output in outputs:
            y = center(output)
            source = by_name.get(output.same_as or output.name)
            end = QPointF(right - size, y)
            if source is not None:
                path = QPainterPath(QPointF(left, center(source)))
                middle = (left + end.x()) / 2
                path.cubicTo(QPointF(middle, center(source)), QPointF(middle, y), end)
                pen = QPen(type_color(output, 0.8), 1.6)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for line in parallel_paths(path, self._n_routes):
                    painter.drawPath(line)
                arrow = QPolygonF(
                    [
                        QPointF(right, y),
                        QPointF(right - size - 1, y - size * 0.7),
                        QPointF(right - size - 1, y + size * 0.7),
                    ]
                )
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(type_color(output, 0.8))
                painter.drawPolygon(arrow)
                continue
            spark = QPointF(right - size, y)
            for port in inputs:
                pen = QPen(type_color(port, 0.45), 1.2, Qt.PenStyle.DotLine)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                path = QPainterPath(QPointF(left, center(port)))
                middle = (left + spark.x()) / 2
                path.cubicTo(
                    QPointF(middle, center(port)),
                    QPointF(middle, y),
                    spark - QPointF(size + 2, 0),
                )
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for line in parallel_paths(path, self._n_routes):
                    painter.drawPath(line)
            side = int(3.2 * size)
            pixmap = icon("created", color=type_color(output)).pixmap(side, side)
            painter.drawPixmap(QPointF(spark.x() - side / 2, y - side / 2), pixmap)
        painter.restore()

    def _fit_parameters(self) -> None:
        """Size the parameters to their contents in the current style and font."""
        align_titles(self.parameter_guis.values())
        scroll_area = self.param_box.findChild(QScrollArea, SCROLLED_PARAMETERS)
        if scroll_area is not None:
            invalidate_layouts(scroll_area)
            hint = scroll_area.widget().sizeHint()
            scrollbar = scroll_area.verticalScrollBar().sizeHint().width()
            scroll_area.setFixedSize(
                hint.width() + scrollbar, min(hint.height(), _MAX_PANEL_HEIGHT)
            )

    def _parameters_resizing(self, changing: bool) -> None:
        """Fit the node to changed parameter widgets without moving other nodes."""
        self._drawing = True
        if changing:
            return
        try:
            self._fit_parameters()
            invalidate_layouts(self.param_box)
            # Otherwise, the previous minimum size keeps the node from shrinking.
            self.param_box.layout().activate()
            self.param_proxy.updateGeometry()
            self.param_proxy.resize(QSizeF(self.param_box.sizeHint()))
        finally:
            self._drawing = False
        if self.scene() is not None:
            self.draw_node()

    def apply_font(self) -> None:
        """Take over a changed application font."""
        self.parameter_button.setIconSize(icon_size(font=title_font()))
        self._fit_parameters()
        super().apply_font()

    def set_compact(self, compact: bool) -> None:
        """Hide the parameters in the node and edit them in a window instead."""
        self._compact = compact
        has_parameters = bool(self.parameter_guis)
        self.param_proxy.setVisible(has_parameters and not compact)
        self.parameter_button.setVisible(has_parameters and compact)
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
        """Whether any output is overwritten even if nothing changed."""
        return self.overwrite_files or any(
            button.isChecked() for button in self.overwrite_buttons.values()
        )

    def get_description(self):
        description, target = super().get_description()
        description["force_overwrite"] = self.force_overwrite
        description["save_outputs"] = self.saved_outputs()
        description["save_figures"] = self.saves_figures
        description["show_figures"] = self.shows_figures
        description["overwrite_outputs"] = self.overwritten_outputs()
        description["overwrite_files"] = self.overwrite_files
        description["condition_inputs"] = self.condition_inputs()
        if isinstance(self.ct, JointController):
            # The datasets each source has data of, None for those of all together
            description["input_datasets"] = {}
            for port in self.inputs:
                keys = self.viewer.joint_sources(port)
                sources = port.execution_connected_ports
                description["input_datasets"][port.name] = [keys[s] for s in sources]
                description["inputs"][port.name] = [
                    DATASET if s.node in self.viewer.input_nodes else s.node.name
                    for s in sources
                ]
        if self.figures_button is not None and not description["outputs"][FIGURES]:
            # Images of the figures are only taken for reports.
            for key in ("outputs", "output_ports"):
                description[key] = {
                    name: value
                    for name, value in description[key].items()
                    if name != FIGURES
                }
        return description, target

    def set_routes(
        self, routes: list[str] | None, combined: list[str] | None = None
    ) -> None:
        """Show the routes the node runs for and those it gets at once.

        ``routes`` are shown as e.g. "×2", ``combined`` as e.g. "Σ2". Nothing is
        shown for a node that runs once with data of one route.
        """
        badges = []
        tips = []
        if routes:
            badges.append(f"\u00d7{len(routes)}")
            tips.append(f"Runs once per route: {', '.join(routes)}")
        if combined and len(combined) > 1:
            badges.append(f"\u03a3{len(combined)}")
            tips.append(f"Gets all routes at once: {', '.join(combined)}")
        text, tip = " ".join(badges), "\n".join(tips)
        if (text, tip) == (self.route_badge.text(), self.route_badge.toolTip()):
            return
        self._n_routes = len(routes or [None])
        self.route_badge.setText(text)
        self.route_badge.setToolTip(tip)
        self.route_badge.setVisible(bool(badges))
        if self.scene() is not None:
            self.draw_node()

    def set_idle_reason(self, reason: str | None) -> None:
        """Mark the node if Run doesn't include it, with the reason as tooltip.

        Its title and ports are dimmed. The widgets are not, as their popups, e.g. of
        combo boxes, would be transparent, too.
        """
        if reason == self.idle_reason:
            return
        self.idle_reason = reason
        for item in (self._title_item, *self.ports):
            item.setOpacity(0.45 if reason else 1.0)
        self.update()
        description = self.ct.get_description(self.name)
        if reason:
            description = f"Doesn't run: {reason}\n\n{description}".strip()
        self.setToolTip(description)

    def runs_for_groups(self) -> bool:
        """Whether the node or one it depends on runs for groups."""
        return self.ct.function_target(self.name) in GROUP_LEVELS or any(
            port.node.runs_for_groups()
            for connected in self.inputs
            for port in connected.connected_ports
            if isinstance(port.node, FunctionNode)
        )

    def used_sources(self, ports: list, input_port) -> list:
        """Leave out results of groups in a report per recording without groups.

        If no group is selected, the report shows its other contents.
        """
        if (
            len(ports) < 2
            or not self.ct.get_function_meta(self.name).get("report")
            or self.ct.function_target(self.name) in GROUP_LEVELS
            or any(
                names
                for scope, names in self.ct.get("selected_inputs").items()
                if scope in self.ct.scopes
            )
        ):
            return ports
        used = [
            port
            for port in ports
            if not (isinstance(port.node, FunctionNode) and port.node.runs_for_groups())
        ]
        return used or ports

    def condition_inputs(self, memo=None) -> list[str]:
        """Return the inputs connected to results per condition.

        These come from nodes selecting conditions or from nodes after them.
        """
        memo = {} if memo is None else memo
        return [
            name
            for port in self.inputs
            for name, sources in self.split_sources(
                port, port.execution_connected_ports
            ).items()
            if any(
                getattr(cp.node, "produces_conditions", lambda _memo: False)(memo)
                for cp in sources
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

    def available_conditions(self, memo=None) -> list[str] | None:
        """Return the conditions of the inputs, None without inputs per condition.

        Inputs combining all conditions are left out. ``memo`` caches the
        conditions of nodes already visited.
        """
        memo = {} if memo is None else memo
        inputs = self.ct.get_function_meta(self.name)["inputs"]
        names = None
        for port in self.inputs:
            if inputs.get(port.name, {}).get("all_conditions"):
                continue
            for cp in port.execution_connected_ports:
                output_conditions = getattr(cp.node, "output_conditions", None)
                conditions = output_conditions(memo) if output_conditions else None
                if conditions is not None:
                    names = [*(names or []), *conditions]
        return None if names is None else list(dict.fromkeys(names))

    def shown_conditions(self) -> list[str] | None:
        """Return the conditions of the inputs for the shown dataset."""
        if self.viewer is None:
            return self.available_conditions()
        with self.viewer.view_dataset(self.viewer.input_node_with(self._ct)):
            return self.available_conditions()

    def output_conditions(self, memo=None) -> list[str] | None:
        """Return the conditions of the results, None if they aren't per condition.

        A node selecting conditions narrows those of its inputs, see
        ``Controller.selected_conditions``.
        """
        memo = {} if memo is None else memo
        if self.id not in memo:
            # Guards against cycles while this node is evaluated.
            memo[self.id] = None
            available = self.available_conditions(memo)
            parameter = condition_parameter(self.ct.get_function_meta(self.name))
            selected = self.ct.parameter(parameter, self.name) if parameter else None
            if selected:
                set_names = {s.name for s in self.ct.condition_sets()}
                names = (split_entry(entry, set_names)[1] for entry in selected)
                selected = list(dict.fromkeys(names))
            if parameter is None:
                memo[self.id] = available
            elif available is None:
                memo[self.id] = list(selected or [ALL_TRIALS])
            else:
                memo[self.id] = [
                    name for name in selected or available if name in available
                ]
        return memo[self.id]

    def reload_conditions(self) -> None:
        """Show the conditions selected in the controller, e.g. after changes."""
        guis = list(self.parameter_guis.values())
        if self._parameter_dialog is not None:
            guis += self._parameter_dialog.guis.values()
        for gui in guis:
            if isinstance(gui, ConditionGui):
                gui.reload_param()

    def to_dict(self):
        # "checked" and "force_overwrite" keep pipelines readable for versions
        # before per-output saving, which save all outputs or none.
        node_dict = super().to_dict()
        node_dict["force_overwrite"] = self.force_overwrite
        node_dict["save_outputs"] = self.save_settings()
        node_dict["overwrite_outputs"] = self.overwritten_outputs()
        return node_dict

    @classmethod
    def from_dict(cls, ct, node_dict):
        """Restore a node, with the saved outputs of newer pipelines."""
        if "save_outputs" not in node_dict:
            return super().from_dict(ct, node_dict)
        kwargs = {
            key: value
            for key, value in node_dict.items()
            if key not in ("class", "pos", "checked")
        }
        node = cls(ct=ct, **kwargs)
        node.xy_pos = node_dict["pos"]
        return node

    def has_value(self, name: str) -> bool:
        """Whether a value is entered for an input that is also a parameter."""
        parameters = self.ct.get_function_meta(self.name)["parameters"]
        return name in parameters and self.ct.parameter(name, self.name) is not None

    def connection_changed(self, input_port) -> None:
        """Disable the parameter of an input while connected data replaces it."""
        self._update_entered(input_port)

    def _update_entered(self, port) -> None:
        """Enable the parameter of an input only without connected data."""
        frames = [self.parameter_frames.get(port.name)]
        if self._parameter_dialog is not None:
            frames.append(self._parameter_dialog.frames.get(port.name))
        for frame in frames:
            if frame is not None:
                frame.setEnabled(not port.connected_ports)

    def show_changed_value(self, parameter_name: str) -> None:
        """Show a value changed in a window, and mark the node to rerun."""
        self.parameter_guis[parameter_name].reload_param()
        self._parameter_changed(parameter_name)

    def show_linked_value(self, parameter_name: str) -> None:
        """Show a value changed with a linked parameter, as far as it is shown."""
        if parameter_name in self.parameter_guis:
            self.parameter_guis[parameter_name].reload_param()
            self._mark_changed(parameter_name)

    def show_parameter(self, parameter_name: str) -> QFrame | None:
        """Return the row of a parameter after making it visible in the node."""
        frame = self.parameter_frames.get(parameter_name)
        if frame is None or self._compact:
            return frame
        if frame.isHidden() and (more := self._more_button()) is not None:
            more.setChecked(True)
        scroll_area = self.param_box.findChild(QScrollArea, SCROLLED_PARAMETERS)
        if scroll_area is not None:
            scroll_area.widget().layout().activate()
            scroll_area.ensureWidgetVisible(frame)
        return frame

    def _mark_changed(self, parameter_name: str) -> None:
        """Mark a changed parameter and tell windows showing it."""
        for port in self.inputs:
            if port.name == parameter_name:
                # Its connection is not missing if a value is entered.
                port.update()
                self.update()
        self.set_parameter_dirty(parameter_name, True)
        if self.viewer is not None:
            self.viewer.ParameterChanged.emit(self, parameter_name)

    def _parameter_changed(self, parameter_name):
        """Mark this parameter and its dependent nodes for rerun."""
        self._mark_changed(parameter_name)
        if self.viewer is not None:
            conditions = condition_parameter(self._ct.get_function_meta(self.name))
            if parameter_name == VIEW:
                # Shared by all datasets, also by those with own parameters
                datasets = [n.ct for n in self.viewer.input_nodes_of(self)]
            elif (
                parameter_name == conditions or self._ct.dataset_mode(self.name) == OWN
            ):
                datasets = [self._ct]
            else:
                datasets = [None]
            for ct in datasets:
                self.viewer.mark_dirty(self, ct, refresh=ct is datasets[-1])
            if isinstance(self.parameter_guis.get(parameter_name), ConditionGui):
                self.viewer.narrow_conditions(self)
            elif parameter_name == "report_per":
                self.viewer._queue_run_controls_refresh()
            self.viewer.update_linked_parameters(self, parameter_name)
        else:
            self.dirty = True

    def set_parameter_dirty(self, parameter_name, dirty):
        """Show whether a parameter has changed since its node last ran."""
        frame = self.parameter_frames.get(parameter_name)
        if frame is None:
            return
        _set_changed(frame, dirty)
        frames = getattr(self._parameter_dialog, "frames", {})
        if parameter_name in frames:
            _set_changed(frames[parameter_name], dirty)

    def mouseDoubleClickEvent(self, event):
        """Open the documentation or the code of the function.

        Functions of a package open in its online documentation if its address is known,
        others in their plugin, editable for local plugin sources.
        """
        super().mouseDoubleClickEvent(event)
        if url := self.ct.api_url(self.name):
            if not QDesktopServices.openUrl(QUrl(url)):
                raise_user_attention(f"Could not open {url}.", message_type="info")
            return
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
