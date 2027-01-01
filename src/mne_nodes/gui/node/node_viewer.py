import math
import re
import sys
import textwrap
from collections import OrderedDict
from contextlib import contextmanager
from enum import Enum
from functools import partial
from itertools import pairwise
from typing import TypeGuard

from mne_bids import BIDSPath
from qtpy.QtCore import (
    QEvent,
    QMimeData,
    QPoint,
    QPointF,
    QProcess,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from qtpy.QtGui import QAction, QColor, QCursor, QPainter, QPainterPath, QWheelEvent
from qtpy.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QGraphicsPathItem,
    QGraphicsProxyWidget,
    QGraphicsTextItem,
    QGraphicsView,
    QMenu,
    QRubberBand,
)

from mne_nodes import debug_mode
from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.code_node import CODE, CODE_NODE
from mne_nodes.backend.conditions import split_entry
from mne_nodes.backend.console_data import plan_console_data, saved_outputs
from mne_nodes.backend.controller import SAME
from mne_nodes.backend.data_types import ANY
from mne_nodes.backend.exception_handling import (
    ExceptionTuple,
    get_exception_tuple,
    gui_error,
)
from mne_nodes.backend.function_meta import FIGURES, figure_outputs
from mne_nodes.backend.joint_datasets import JointController
from mne_nodes.backend.node_search import (
    BUILTIN_NODES,
    NodeEntry,
    count_use,
    mark_general,
    node_entries,
    view_entries,
)
from mne_nodes.backend.parameter_links import link_type, set_links, sync_links
from mne_nodes.backend.pipeline_script import node_identifier
from mne_nodes.backend.plot_views import DATA, PLOT_NODE
from mne_nodes.backend.provenance import (
    ParameterConflict,
    SavedParameterHistory,
    adopt_legacy_result,
)
from mne_nodes.backend.provenance import (
    parameter_conflicts as summarize_parameter_conflicts,
)
from mne_nodes.backend.routes import member_names, pair_routes, route_names
from mne_nodes.backend.run_levels import (
    FILE,
    GROUP_LEVELS,
    SUBJECT,
    empty_sequence,
    inherited_level,
)
from mne_nodes.backend.selection_analysis import (
    ASSOCIATED_DATA,
    HistoryNode,
    RunItems,
    RunPlan,
    inspect_selection_history,
    missing_associated_data,
    plan_run,
    stale_recordings,
)
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.data_console import DataConsole
from mne_nodes.gui.dialogs.error_dialog import ErrorDialog
from mne_nodes.gui.dialogs.joint_datasets_dialog import JointDatasetsDialog
from mne_nodes.gui.dialogs.user_interaction import get_user_input, raise_user_attention
from mne_nodes.gui.gui_theme import font_points, set_style_property, theme_color
from mne_nodes.gui.gui_utils import is_function_import_mime, recording_mime_paths
from mne_nodes.gui.icons import icon
from mne_nodes.gui.node.base_node import BaseNode
from mne_nodes.gui.node.code_node_widget import CodeNode
from mne_nodes.gui.node.function_node import CommandNode, FunctionNode
from mne_nodes.gui.node.input_node import DatasetNode, InputNode
from mne_nodes.gui.node.joint_view import JointView, joined_sources
from mne_nodes.gui.node.layout import (
    LayoutEdge,
    LayoutNode,
    free_move,
    layered_layout,
    make_room,
    snap_offset,
)
from mne_nodes.gui.node.node_defaults import defaults
from mne_nodes.gui.node.node_picker import BUILTIN_ICONS, NodePicker
from mne_nodes.gui.node.node_scene import NodeScene
from mne_nodes.gui.node.pipes import LivePipeItem, Pipe, SlicerPipeItem
from mne_nodes.gui.node.plot_node import PlotNode
from mne_nodes.gui.node.ports import Port, route_key, route_order
from mne_nodes.gui.node.routing import separate_overlaps
from mne_nodes.gui.parameter.condition_gui import ConditionGui
from mne_nodes.gui.widget_registry import dialog_parent, get_widget, widget_registry
from mne_nodes.logger import logger

# Available pipe layouts with their display names.
PIPE_LAYOUTS = {
    "curved": "Curved",
    "straight": "Straight",
    "angle": "Angled",
    "routed": "Routed Around Nodes",
}
# Viewport panning direction for each arrow key.
ARROW_KEY_DIRECTIONS = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, -1),
    Qt.Key.Key_Down: (0, 1),
}


class MissingInputError(ValueError):
    """A function node has an unconnected required input."""


class GraphState(Enum):
    """Whether the viewer shows the active pipeline's saved graph."""

    # Not loaded yet: setup is incomplete or another pipeline was activated.
    WAITING = "waiting"
    LOADED = "loaded"
    # Loading raised, so the saved graph is kept unchanged and not shown.
    FAILED = "failed"


def _port_height(port) -> float:
    """Height of the center of *port*, where its pipes start, in the scene."""
    return port.scenePos().y() + port.boundingRect().height() / 2


class NodeViewer(QGraphicsView):
    """The NodeGraph displays the nodes and connections and manages them.

    This class provides a graphical interface for viewing and
    manipulating node graphs with support for zooming, panning, node
    selection, and connection management.
    """

    ####################################################################################
    # Signals
    ####################################################################################
    NodesCreated = Signal(list)
    NodesDeleted = Signal(list)
    NodeDoubleClicked = Signal(BaseNode)
    PortConnected = Signal(Port, Port)
    PortDisconnected = Signal(Port, Port)
    DataDropped = Signal(QMimeData, QPointF)

    MovedNodes = Signal(object)
    ConnectionChanged = Signal(list, list)
    GraphStateChanged = Signal(object)
    # A function node and the name of its parameter with a new value
    ParameterChanged = Signal(object, str)
    ParameterLinksChanged = Signal()
    # Function nodes were added, removed or renamed, or show other parameters
    ParametersReplaced = Signal()
    NodeNameChanged = Signal(str, str)

    def __init__(self, ct, parent=None):
        super().__init__(parent)
        self._ct = None
        # The input nodes of further datasets with their connected signals
        self._dataset_nodes: dict[DatasetNode, list[tuple]] = {}
        # The datasets seen by nodes using them together, see joint_view
        self._joint_view: JointView | None = None
        # Whether a run of a pipeline with several datasets is going on
        self.run_active = False
        # The input node of the dataset looked at, see view_dataset
        self.dataset_view: InputNode | None = None
        # Whether nodes run for the dataset looked at
        self._view_runs: dict[BaseNode, bool] = {}
        # Whether saved connections are being restored, one by one
        self._restoring = False
        self.ct = ct

        self.default_x_distance = 120
        self.default_y_distance = 50

        widget_registry().register("viewer", self, retain=parent is None)

        # attributes
        self._nodes: OrderedDict[object, BaseNode] = OrderedDict()
        self._input_node: InputNode | None = None
        # The Python console of each dataset by its key, None for the first
        self._data_consoles: dict[str | None, DataConsole] = {}
        self._function_nodes: dict[str, FunctionNode] = {}
        # New names of functions whose plugin is about to be reloaded
        self._renamed_functions: dict[str, str] = {}
        self._dirty_revisions: dict[FunctionNode, int] = {}
        # The node and parameter marked by highlight_parameter
        self._highlighted: tuple[FunctionNode, str] | None = None
        # Names of nodes dropped by the last load, e.g. from a missing plugin.
        self._removed_nodes: list[str] = []
        # Saving an unloaded or partly loaded graph would overwrite the pipeline.
        self._graph_state = GraphState.WAITING
        self._pipe_layout = defaults["viewer"]["pipe_layout"]
        self._pipe_redraw_pending = False
        self._nodes_moving = False
        # Where the left button was pressed, and the nodes dragged from there.
        self._press_scene_pos = QPointF()
        self._press_node_positions: dict[BaseNode, QPointF] = {}
        self._dragged_nodes: list[BaseNode] = []
        # Dropped nodes snap to the grid and to straight pipes.
        self.snap_nodes = True
        settings = getattr(ct, "settings", None)
        if settings is not None:
            layout = settings.get("pipe_layout", self._pipe_layout)
            if layout in PIPE_LAYOUTS:
                self._pipe_layout = layout
            self.snap_nodes = bool(settings.get("snap_nodes", True))
        self._last_size = self.size()
        self._detached_port: Port | None = None
        self._start_port: Port | None = None
        self._origin_pos: QPoint | None = None
        self._previous_pos = QPoint(int(self.width() / 2), int(self.height() / 2))
        self._prev_selection_nodes: list[BaseNode] = []
        self._prev_selection_pipes: list[Pipe] = []
        self.LMB_state = False
        self.RMB_state = False
        self.MMB_state = False
        self._rmb_dragged = False
        self._rubber_band_active = False

        # init QGraphicsView
        self.setScene(NodeScene(self))
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setCacheMode(QGraphicsView.CacheModeFlag.CacheBackground)
        self.setOptimizationFlag(
            QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing
        )
        self._accepts_drop = False
        self.setAcceptDrops(True)
        # Also set on the viewport where Qt delivers drag/drop events.
        self.viewport().setAcceptDrops(True)

        # initialize debug coordinate system (grid + axes)
        self._coord_grid = QGraphicsPathItem()
        self._coord_grid.setZValue(-6)
        grid_pen = self._coord_grid.pen()
        grid_pen.setColor(QColor(0, 200, 0, 50))
        grid_pen.setWidth(0)
        self._coord_grid.setPen(grid_pen)
        self._coord_grid.setPath(QPainterPath())
        self._coord_grid.setVisible(False)
        self._coord_grid.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._coord_grid.setFlag(
            self._coord_grid.GraphicsItemFlag.ItemIsSelectable, False
        )
        self.scene().addItem(self._coord_grid)

        self._coord_axes = QGraphicsPathItem()
        self._coord_axes.setZValue(-5)
        axes_pen = self._coord_axes.pen()
        axes_pen.setColor(QColor(0, 200, 0, 160))
        axes_pen.setWidth(0)
        self._coord_axes.setPen(axes_pen)
        self._coord_axes.setPath(QPainterPath())
        self._coord_axes.setVisible(False)
        self._coord_axes.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._coord_axes.setFlag(
            self._coord_axes.GraphicsItemFlag.ItemIsSelectable, False
        )
        self.scene().addItem(self._coord_axes)

        # tick label items for debug grid
        self._coord_tick_labels = []

        # set initial range
        self._scene_range = QRectF(0, 0, self.size().width(), self.size().height())
        self._update_scene()

        # initialize rubberband
        self._rubber_band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        # initialize cursor text
        text_color = theme_color("text_muted", 0.5)
        self._cursor_text = QGraphicsTextItem()
        self._cursor_text.setFlag(
            self._cursor_text.GraphicsItemFlag.ItemIsSelectable, False
        )
        self._cursor_text.setDefaultTextColor(text_color)
        self._cursor_text.setZValue(-2)
        font = self._cursor_text.font()
        font.setPointSizeF(font_points(7))
        self._cursor_text.setFont(font)
        self.scene().addItem(self._cursor_text)

        # initialize live pipe
        self._LIVE_PIPE = LivePipeItem()
        self._LIVE_PIPE.setVisible(False)
        self.scene().addItem(self._LIVE_PIPE)

        # initialize slicer pipe
        self._SLICER_PIPE = SlicerPipeItem()
        self._SLICER_PIPE.setVisible(False)
        self.scene().addItem(self._SLICER_PIPE)

        # initialize debug path
        self._debug_path = QGraphicsPathItem()
        self._debug_path.setZValue(1)
        pen = self._debug_path.pen()
        pen.setColor(QColor(255, 0, 0, 255))
        pen.setWidth(2)
        self._debug_path.setPen(pen)
        self._debug_path.setPath(QPainterPath())
        self.scene().addItem(self._debug_path)

        # show immediately if in debug mode
        if debug_mode():
            self._update_coord_axes()
            self._set_grid_visible(True)
        self._planning = False
        # Whether the pipeline changed while its run was planned
        self._plan_outdated = False
        # Whether the next refresh plans the run or only marks idle nodes
        self._plan_queued = False
        self._planned_order: dict[int, list[int]] = {}
        self._execution_refresh_timer = QTimer(self)
        self._execution_refresh_timer.setSingleShot(True)
        self._execution_refresh_timer.setInterval(150)
        self._execution_refresh_timer.timeout.connect(self._refresh_run_controls)
        self._execution_refresh_timer.timeout.connect(self.update_route_badges)
        self._execution_refresh_timer.timeout.connect(self.update_group_marks)
        # Routes are ordered by the position of their nodes.
        self.MovedNodes.connect(self.update_route_badges)
        self.MovedNodes.connect(self._nodes_moved)
        self.PortConnected.connect(self._update_datasets)
        self.PortDisconnected.connect(self._update_datasets)
        self.PortConnected.connect(self._queue_run_controls_refresh)
        self.PortDisconnected.connect(self._queue_run_controls_refresh)
        # Routed pipes share their channels with the other pipes.
        self.PortConnected.connect(self.schedule_pipe_redraw)
        self.PortDisconnected.connect(self.schedule_pipe_redraw)

    ####################################################################################
    # Properties
    ####################################################################################
    @property
    def nodes(self):
        """Return list of nodes in the node graph.

        Returns
        -------
        OrderedDict
            The nodes are stored in an OrderedDict with the node id as the key.
        """
        return self._nodes

    @property
    def input_node(self):
        """Return the input node of the first dataset. Ensures it exists.

        Returns
        -------
        InputNode
            The input node in the node graph.
        """
        if self._input_node is None:
            self.add_input_node()
        return self._input_node

    @input_node.setter
    def input_node(self, input_node):
        """Set the input node in the node graph.
        Parameters
        ----------
        input_node : InputNode
            The input node to set in the node graph.
        """
        if self._input_node is not None:
            logger.info("Replacing existing input node.")
            self.remove_node(self._input_node, force=True)
        self._input_node = input_node

    @property
    def input_nodes(self) -> list[InputNode]:
        """Return the input nodes of all datasets, that of the first one first."""
        first = [] if self._input_node is None else [self._input_node]
        return [*first, *self._dataset_nodes]

    @property
    def uses_datasets(self) -> bool:
        """Whether nodes can process several datasets."""
        return bool(self._dataset_nodes)

    @property
    def joint_view(self) -> JointView | None:
        """The datasets as nodes using them together see them, None without any.

        It takes the place of an input node, e.g. in ``view_dataset``.
        """
        names = self.ct.joint_nodes() if self._dataset_nodes else []
        found = {
            input_node
            for name in names
            if name in self.function_nodes
            for input_node in self.input_nodes_of(self.function_nodes[name])
        }
        input_nodes = [
            n for n in self.input_nodes if n in found and not n.missing_dataset
        ]
        if len(input_nodes) < 2:
            return None
        if self._joint_view is None or not self._joint_view.is_of(input_nodes):
            self._joint_view = JointView(self.ct, input_nodes)
        return self._joint_view

    def is_joint(self, node: BaseNode) -> bool:
        """Whether a node uses several datasets together, or one before it does."""
        names = self.ct.joint_nodes() if self._dataset_nodes else []
        return bool(names) and any(
            n.name in names and len(self.input_nodes_of(n)) > 1
            for n in self._connected_nodes(node, "in")
            if isinstance(n, FunctionNode)
        )

    def input_node_with(self, ct) -> InputNode | JointView | None:
        """Return the input node of the dataset of a controller."""
        if isinstance(ct, JointController) and self.joint_view is not None:
            return self.joint_view
        return next((n for n in self.input_nodes if n.ct is ct), self._input_node)

    @staticmethod
    def _connected_nodes(node: BaseNode, direction: str) -> dict[BaseNode, None]:
        """Return a node and those before ("in") or after it ("out"), as drawn."""
        found, pending = {}, [node]
        while pending:
            current = pending.pop()
            if current not in found:
                found[current] = None
                ports = current.inputs if direction == "in" else current.outputs
                pending += [p.node for port in ports for p in port.connected_ports]
        return found

    def input_nodes_of(self, node: BaseNode) -> list[InputNode]:
        """Return the input nodes of the datasets a node processes.

        Nodes without inputs, e.g. with code, process those of the nodes after
        them. Nodes which aren't connected belong to the first dataset.
        """
        if not self._dataset_nodes:
            return self.input_nodes
        found = self._connected_nodes(node, "in")
        if not any(isinstance(n, InputNode) for n in found):
            after = self._connected_nodes(node, "out")
            found = {n for a in after for n in self._connected_nodes(a, "in")}
        return [n for n in self.input_nodes if n in found] or self.input_nodes[:1]

    def nodes_of(self, input_node: InputNode | None) -> list[BaseNode]:
        """Return the nodes processing the dataset of an input node."""
        if not self._dataset_nodes:
            return list(self.nodes.values())
        reached = {n: self._connected_nodes(n, "out") for n in self.input_nodes}
        others = set(self.nodes.values()).difference(*reached.values())
        return [
            node
            for node in self.nodes.values()
            if node in reached.get(input_node, ())
            or (node in others and input_node in self.input_nodes_of(node))
        ]

    def selected_input_node(self) -> InputNode | None:
        """Return the input node of the selected nodes, if they share only one."""
        selected = {
            n for node in self.selected_nodes() for n in self.input_nodes_of(node)
        }
        return selected.pop() if len(selected) == 1 else None

    @contextmanager
    def view_dataset(self, input_node: InputNode | None):
        """Look at the nodes as a run of one dataset does.

        Meanwhile, their controller is that of the dataset, and the ports return
        only the connections used for it. Don't open dialogs or start background
        tasks inside, since events processed there would see this dataset, too.
        """
        previous = self.dataset_view, self._view_runs
        self.dataset_view = input_node if self.uses_datasets else None
        self._view_runs = {}
        try:
            yield
        finally:
            self.dataset_view, self._view_runs = previous

    def runs_in_view(self, node: BaseNode) -> bool:
        """Whether a node runs for the dataset looked at.

        It doesn't if it is skipped, or if a connected input has no data of the
        dataset, e.g. since a node before it is skipped.
        """
        if self.dataset_view is None or not isinstance(node, FunctionNode):
            return True
        if node not in self._view_runs:
            # Guards against cycles while the node is evaluated.
            self._view_runs[node] = False
            joint_view = isinstance(self.dataset_view, JointView)
            if joint_view and not self.is_joint(node):
                # It provides the data of each dataset it runs for.
                self._view_runs[node] = True
            elif joint_view or not self.is_joint(node):
                self._view_runs[node] = not node.skips(node.ct) and all(
                    port.optional
                    or not port.connected_ports
                    or self.dataset_sources(port)
                    for port in node.inputs
                )
        return self._view_runs[node]

    def dataset_sources(self, port: Port) -> list[Port]:
        """Return the outputs an input gets data of the dataset looked at from.

        Those of a skipped node are replaced by its own source, if it passes on
        the same kind of data. Without a dataset looked at, inputs connected to
        several datasets show the connections of the first one.
        """
        view = self.dataset_view
        if isinstance(view, JointView):
            return list(self.joint_sources(port))
        sources: dict[Port, None] = {}
        for source in port.connected_ports:
            node = source.node
            if isinstance(node, InputNode):
                if view in (None, node):
                    sources[source] = None
            elif view is None or self.runs_in_view(node):
                sources[source] = None
            elif node.skips(node.ct):
                passed = node.passed_input(source)
                if passed is not None:
                    sources.update(dict.fromkeys(self.dataset_sources(passed)))
        return list(sources) if view is not None else self._one_dataset(list(sources))

    def joint_sources(self, port: Port) -> dict[Port, list[str] | None]:
        """Return the outputs an input gets data of several datasets from.

        With each are the keys of the datasets it has data of, or None if it is of a
        node using them together.
        """
        sources: dict[Port, list[str] | None] = {
            source: None
            for source in port.connected_ports
            if self.is_joint(source.node) and self.runs_in_view(source.node)
        }
        for input_node in self.joint_view.input_nodes:
            with self.view_dataset(input_node):
                for source in self.dataset_sources(port):
                    sources.setdefault(source, []).append(
                        input_node.ct.dataset_key or ""
                    )
        return sources

    def _one_dataset(self, sources: list[Port]) -> list[Port]:
        """Leave out the outputs of all input nodes but the first one."""
        inputs = [s.node for s in sources if isinstance(s.node, InputNode)]
        first = next((n for n in self.input_nodes if n in inputs), None)
        return [
            s for s in sources if not isinstance(s.node, InputNode) or s.node is first
        ]

    def dataset_targets(self, port: Port) -> list[Port]:
        """Return the inputs an output can pass data of the dataset looked at to."""
        targets: dict[Port, None] = {}
        for target in port.connected_ports:
            node = target.node
            if self.dataset_view is None or self.runs_in_view(node):
                targets[target] = None
            elif node.skips(node.ct):
                for output in node.outputs:
                    if node.passed_input(output) is target:
                        targets.update(dict.fromkeys(self.dataset_targets(output)))
        return list(targets)

    def _update_datasets(self, *_args) -> None:
        """Let function nodes offer the datasets they are connected to."""
        if self._restoring:
            return
        members = {n: set(self.nodes_of(n)) for n in self.input_nodes}
        joint_view = self.joint_view
        for node in self.function_nodes.values():
            input_nodes = [n for n, nodes in members.items() if node in nodes]
            datasets = [(n.name, n.ct) for n in input_nodes]
            joint = joint_view is not None and self.is_joint(node)
            if joint:
                datasets = [(joint_view.name, joint_view.ct)]
            controllers = [ct for _, ct in datasets]
            if controllers and node.ct not in controllers:
                node.set_dataset(controllers[0])
            node.update_dataset_switch(datasets, joint=joint)
            if self._dataset_nodes:
                node.enable_start(
                    any(n.run_enabled for n in input_nodes) and not self.run_active
                )

    def dataset_mode_changed(self, node: FunctionNode) -> None:
        """Rerun a node and those after it for the dataset with another mode."""
        input_node = self.input_node_with(node.ct)
        self._update_datasets()
        for current in self._connected_nodes(node, "out"):
            if isinstance(current, FunctionNode):
                view = self.joint_view if self.is_joint(current) else input_node
                self._set_dirty(current, view)
        self._queue_run_controls_refresh()

    def show_joint_settings(self) -> None:
        """Choose the results folder of nodes using several datasets together."""
        if self.joint_view is not None:
            parent = dialog_parent(self)
            dialog = JointDatasetsDialog(self.joint_view.ct, parent)
            dialog.changed.connect(self._joint_settings_changed)
            dialog.open()

    def _joint_settings_changed(self) -> None:
        """Rerun nodes using the datasets together, whose items can differ now."""
        for node in self.function_nodes.values():
            if self.is_joint(node):
                self._set_dirty(node, self.joint_view)
        self._queue_run_controls_refresh()

    @property
    def data_console(self) -> DataConsole | None:
        """The open Python console of the first dataset."""
        return self._data_consoles.get(None)

    @data_console.setter
    def data_console(self, console: DataConsole) -> None:
        self._data_consoles[None] = console

    @property
    def function_nodes(self):
        """Return the function nodes in the node graph.

        Returns
        -------
        dict
            Dictionary of FunctionNode instances with the function name as the
            first key and the node id as the second key.
        """
        return self._function_nodes

    @property
    def pipe_layout(self):
        """Return the pipe layout mode.

        Returns
        -------
        str
            Pipe layout mode (one of ``PIPE_LAYOUTS``).
        """
        return self._pipe_layout

    @pipe_layout.setter
    def pipe_layout(self, layout):
        """Set the pipe layout mode and redraw all pipes.

        Parameters
        ----------
        layout : str
            Pipe layout mode (one of ``PIPE_LAYOUTS``).
        """
        if layout not in PIPE_LAYOUTS:
            logger.warning(
                f"{layout} is not a valid pipe layout, defaulting to 'curved'."
            )
            layout = "curved"
        self._pipe_layout = layout
        self.redraw_pipes()

    @property
    def nodes_moving(self):
        """Return True while nodes are dragged with the mouse."""
        return self._nodes_moving

    def apply_theme(self):
        """Repaint the canvas, nodes and pipes in the current theme colors."""
        self.scene().apply_theme()
        self.resetCachedContent()
        for node in self.nodes.values():
            node.draw_node()
            for port in node.ports:
                port.update()
        for pipe in self.all_pipes():
            if pipe.isSelected() or pipe.highlighted():
                pipe.highlight()
            else:
                pipe.reset()
        self.viewport().update()

    def apply_font(self):
        """Redraw the nodes with a changed application font."""
        for node in self.nodes.values():
            node.apply_font()
        self.apply_theme()
        self.auto_layout_nodes()

    def set_compact_nodes(self, compact: bool):
        """Show parameters in the function nodes, or only a button to open them.

        Input nodes hide their selection and options.
        """
        kinds = (FunctionNode, InputNode)
        nodes = [n for n in self.nodes.values() if isinstance(n, kinds)]
        for node in nodes:
            node.set_compact(compact)
        if nodes:
            self.auto_layout_nodes()

    def update_shown_parameters(self) -> None:
        """Show as many parameters in the function nodes as the settings define."""
        nodes = [n for n in self.nodes.values() if isinstance(n, FunctionNode)]
        for node in nodes:
            node.update_shown_parameters()
        if nodes:
            self.auto_layout_nodes()

    def redraw_pipes(self):
        """Redraw completed connections, excluding the cursor-driven live pipe.

        Routed pipes are routed together, so that overlapping parallel
        segments can be spread apart by ``defaults["pipes"]["padding"]``.
        """
        self._pipe_redraw_pending = False
        pipes = [
            pipe
            for pipe in self.all_pipes()
            if pipe is not self._LIVE_PIPE
            and pipe.input_port is not None
            and pipe.output_port is not None
        ]
        if self._pipe_layout != "routed" or self._nodes_moving:
            for pipe in pipes:
                pipe.draw_path(pipe.input_port, pipe.output_port)
            return
        routed, routes = [], []
        for pipe in pipes:
            route = pipe.compute_route() if pipe.isVisible() else None
            if route is None:
                pipe.draw_path(pipe.input_port, pipe.output_port)
            else:
                routed.append(pipe)
                routes.append(route)
        routes = separate_overlaps(
            routes,
            defaults["pipes"]["padding"],
            max_offset=defaults["pipes"]["route_margin"] * 0.8,
            obstacles=self._node_rects(self.nodes.values()),
        )
        for pipe, route in zip(routed, routes, strict=True):
            pipe.set_route(route)

    def schedule_pipe_redraw(self):
        """Redraw all pipes once control returns to the event loop.

        Routed pipes depend on the position of all nodes, not only on
        the nodes they connect. While nodes are dragged, re-routing is
        postponed until the mouse is released.
        """
        if (
            self._pipe_layout != "routed"
            or self._pipe_redraw_pending
            or self._nodes_moving
        ):
            return
        self._pipe_redraw_pending = True
        QTimer.singleShot(0, self.redraw_pipes)

    ####################################################################################
    # Backend
    ####################################################################################
    def _adjust_node(self, node, direction="y"):
        """Adjust node position to avoid overlapping with other nodes."""
        max_iterations = 1000
        iteration = 0

        while iteration < max_iterations:
            node_rect = node.sceneBoundingRect()
            overlapping = False
            for other_node in self._nodes.values():
                if other_node.id == node.id:
                    continue
                other_rect = other_node.sceneBoundingRect()
                if node_rect.intersects(other_rect):
                    overlapping = True
                    # Position node at exact default distance from the overlapping node
                    if direction == "y":
                        new_x = node_rect.left()
                        new_y = other_rect.bottom() + self.default_y_distance
                    else:
                        new_x = other_rect.right() + self.default_x_distance
                        new_y = node_rect.top()
                    new_pos = QPointF(new_x, new_y)
                    node.setPos(new_pos)
                    break

            if not overlapping:
                break

            iteration += 1

    def add_node(self, node, pos=None, connected=None):
        """Add a node to the node graph.

        Parameters
        ----------
        node : BaseNode
            The node to add to the node graph.
        pos : QPointF | None, optional
            The position to place the node at. If None, the node is placed at the
            center of the current view.
        connected : dict, optional
            Dictionary of connected ports to create connections for the node.
        Returns
        -------
        BaseNode
            The added node.

        See Also
        --------
        NodeGraph.registered_nodes : To list all node types
        """
        self.scene().addItem(node)
        # Draw the node once it is in the scene, but add it afterwards: it has no
        # place yet to make room for.
        node.draw_node()
        self._nodes[node.id] = node
        connections: list[tuple[Port, Port]] = []
        for port_config in (connected or {}).values():
            target_port = port_config["port_to"]
            port_from = node.matching_port(target_port)
            if port_from is not None:
                connections.append((port_from, target_port))
        if pos is None:
            pos = (
                self.mapToScene(self.viewport().rect().center())
                - node.boundingRect().center()
            )
            if connections:
                port_from, target_port = connections[0]
                target_rect = target_port.node.sceneBoundingRect()
                rect = node.boundingRect()
                if target_port.port_type == "in":
                    x = target_rect.left() - self.default_x_distance - rect.right()
                else:
                    x = target_rect.right() + self.default_x_distance - rect.left()
                y = (
                    target_port.sceneBoundingRect().center().y()
                    - port_from.mapToParent(port_from.boundingRect().center()).y()
                )
                pos = QPointF(x, y)
        node.setPos(pos)
        # Adjust position to avoid overlapping with other nodes
        self._adjust_node(node, direction="y")
        for port_from, target_port in connections:
            output, input_ = (
                (port_from, target_port)
                if port_from.port_type == "out"
                else (target_port, port_from)
            )
            if self._validate_execution_connection(output, input_, port_from):
                port_from.connect_to(target_port)
        # Shows whether Run includes the node.
        if self._affects_runs(node):
            self._queue_run_controls_refresh()
        else:
            self._execution_refresh_timer.start()
        return node

    def add_input_node(self, node=None, pos=None, connected=None, **kwargs):
        """Add the input node of the first dataset, replacing an existing one.

        See :meth:`add_dataset_node` for further datasets.

        Parameters
        ----------
        node : InputNode, optional
            The input node to add to the node graph. If None, create one.
        pos : QPointF | None, optional
            The position to place the node at. If None, the node is placed at the
            center of the current view.
        connected : dict, optional
            Dictionary of connected ports to create connections for the input node.
        **kwargs : dict, optional
            Additional keyword arguments to pass to the BaseNode constructor.

        Returns
        -------
        InputNode
            The created input node.

        Raises
        ------
        ValueError
            If data_type is not in the available input data types.
        """
        if node is None:
            node = InputNode(ct=self.ct, **kwargs)
        self.input_node = node
        self.add_node(node, pos=pos, connected=connected)
        self.ct.check_selection_enable()

        return node

    def add_dataset(self, bids_root=None, pos=None) -> DatasetNode | None:
        """Add an input node for a further dataset, asking for its folder if None.

        Returns None if it is canceled or the pipeline has the dataset already.
        """
        if bids_root is None:
            bids_root = get_user_input(
                "Select the BIDS root directory of the further dataset",
                "folder",
                cancel_allowed=True,
            )
            if bids_root is None:
                return None
        ct = self.ct.add_dataset(bids_root)
        if ct is None:
            return None
        return self.add_dataset_node(DatasetNode(ct), pos)

    def add_dataset_node(self, node: DatasetNode, pos=None) -> DatasetNode:
        """Add the input node of a further dataset to the node graph."""
        slots = {
            "dataset_changed": self._dataset_changed,
            "conditions_changed": self._reload_conditions,
            "selection_replaced": self._selection_replaced,
            "selection_changed": self.enable_start_buttons,
            "outputs_changed": self._outputs_changed,
        }
        connections = []
        for name, slot in slots.items():
            signal = getattr(node.ct.signals, name)
            slot = partial(slot, input_node=node)
            signal.connect(slot)
            connections.append((signal, slot))
        self._dataset_nodes[node] = connections
        self.add_node(node, pos=pos)
        self._update_datasets()
        node.ct.check_selection_enable()
        return node

    def _keep_datasets(self) -> None:
        """Remove datasets without an input node from the pipeline."""
        self.ct.keep_datasets({node.ct.dataset_key for node in self._dataset_nodes})

    def add_function_node(
        self, function_name=None, node=None, pos=None, connected=None, **kwargs
    ):
        """Add a new function node to the project.

        Parameters
        ----------
        function_name : str, optional
            Name of the function to create a node for. If the name already exists,
            a numbered suffix is added to the name. Can be None only if node is provided.
        node : FunctionNode, optional
            The function node to add to the node graph. If None, create one.
        pos : QPointF | None, optional
            The position to place the node at. If None, the node is placed at the
            center of the current view.
        connected : dict, optional
            Dictionary of connected ports to create connections for the function node.
        **kwargs : dict, optional
            Additional keyword arguments to pass to the FunctionNode constructor.

        Returns
        -------
        FunctionNode
            The created function node.
        """
        if node is None:
            if function_name in self.function_nodes:
                # Add the first unused index to the name
                index = 1
                while f"{function_name}-{index}" in self.function_nodes:
                    index += 1
                function_name = f"{function_name}-{index}"
                logger.info(
                    f"Function node '{function_name}' already exists. Creating another instance called {function_name}."
                )
            self.ct.forget_node(function_name)
            node_class = self._node_class(self.ct.get_function_meta(function_name))
            if node_class is PlotNode:
                # Not the view of an earlier node with this name
                kwargs.setdefault("view", None)
            node = node_class(self.ct, name=function_name, **kwargs or {})
        else:
            function_name = node.name
        if function_name is None:
            raise ValueError("Function node name cannot be None.")
        self.function_nodes[function_name] = node
        self.add_node(node, pos=pos, connected=connected)
        self.watch_save_buttons(node, node.save_buttons)
        if node.files_button is not None:
            node.files_button.toggled.connect(self._queue_run_controls_refresh)
        self.ParametersReplaced.emit()

        return node

    def watch_save_buttons(self, node: FunctionNode, outputs) -> None:
        """Update the run controls when saving of the given outputs is changed."""
        for name in outputs:
            for button in (node.save_buttons[name], node.overwrite_buttons[name]):
                button.toggled.connect(self._queue_run_controls_refresh)

    @staticmethod
    def _node_class(meta: dict) -> type[FunctionNode]:
        """Return the class of the nodes of a function."""
        if meta.get("plot_node"):
            return PlotNode
        if meta.get("code_node"):
            return CodeNode
        return CommandNode if "command" in meta else FunctionNode

    def open_data_console(self, port: Port | None = None, input_node=None) -> None:
        """Open the Python console with the code loading the data of a port.

        The user runs the code with Enter, as loading can take long. For an input, it
        is the data of the connected outputs. The first time, one recording of the run is chosen, or one group if the
        data is computed for groups. Each dataset has its own console, that of
        ``input_node`` is opened if there is no port.
        """
        with gui_error():
            outputs = [] if port is None else self._console_sources(port)
            if outputs:
                input_node = self._shown_input(outputs[0].node)
            input_node = input_node or self._input_node
            ct = self.ct if input_node is None else input_node.ct
            key = ct.dataset_key
            if key not in self._data_consoles:
                # Its process starts while the data to load is planned.
                console = self._data_consoles[key] = DataConsole(ct, dialog_parent())
                if key is not None:
                    console.setWindowTitle(f"Python Console - {input_node.name}")
                console.destroyed.connect(partial(self._data_console_closed, key))
                console.sidebar.load_button.clicked.connect(
                    lambda: self.load_console_data(input_node=input_node)
                )
                console.sidebar.selectionChanged.connect(
                    lambda: self._console_selection_changed(input_node)
                )
                self._update_data_console(input_node)
            console = self._data_consoles[key]
            # Before the data is planned, which can take a while
            console.show()
            console.raise_()
            console.activateWindow()
            if outputs:
                self._preselect_console_data(outputs[0])
                sidebar = console.sidebar
                variables = [
                    sidebar.add_output(
                        output.node.name,
                        output.name,
                        isinstance(output.node, InputNode),
                    )
                    for output in outputs
                ]
                self.load_console_data(variables, input_node, run=False)

    def _console_sources(self, port: Port) -> list[Port]:
        """Return the outputs whose data the console loads for a port."""
        outputs = [port] if port.port_type == "out" else port.connected_ports
        # The outputs of one dataset, as each has its own console
        shown = [self._shown_input(output.node) for output in outputs]
        return [
            output
            for output, input_node in zip(outputs, shown, strict=True)
            if input_node is shown[0]
            and not CodeGenerator.is_figures(self.ct, output.node.name, output.name)
        ]

    def _shown_input(self, node: BaseNode) -> InputNode | None:
        """Return the input node of the dataset a node shows."""
        return node if isinstance(node, InputNode) else self.input_node_with(node.ct)

    def _data_console_closed(self, key: str | None, *_args) -> None:
        self._data_consoles.pop(key, None)

    def _console(self, input_node: InputNode | None) -> DataConsole | None:
        """Return the open Python console of the dataset of an input node."""
        key = None if input_node is None else input_node.ct.dataset_key
        return self._data_consoles.get(key)

    def close_data_console(self) -> None:
        """Close the Python consoles and end their processes."""
        for console in list(self._data_consoles.values()):
            console.close()

    def close_console_plots(self) -> None:
        """Close the plot windows of the Python consoles."""
        for console in self._data_consoles.values():
            console.close_plots()

    def _preselect_console_data(self, output) -> None:
        """Choose a recording or, for outputs of groups, a group if there is none."""
        input_node = self._shown_input(output.node) or self.input_node
        ct = input_node.ct
        sidebar = self._console(input_node).sidebar
        for_groups = (
            isinstance(output.node, FunctionNode)
            and output.node.get_description()[1] in GROUP_LEVELS
        )
        if sidebar.selection() and (sidebar.scope is not None or not for_groups):
            return
        if not for_groups:
            recordings = [r.basename for r in ct.selected_recordings()]
            recordings = recordings or input_node.input_widget.recordings
            sidebar.select(None, recordings[:1])
            return
        selected = {
            scope: names
            for scope, names in ct.get("selected_inputs").items()
            if scope in ct.scopes and names
        }
        scope, names = next(iter(selected.items()), ("subject", None))
        names = names or list(ct.get_group_by(scope))
        sidebar.select(scope, names[:1])

    def _update_data_console(self, input_node: InputNode | None = None) -> None:
        """Show the recordings and groups of the dataset in the Python console."""
        input_node = input_node or self._input_node
        console = self._console(input_node)
        if console is not None and input_node is not None:
            console.sidebar.set_recordings(input_node.input_widget.recordings)

    def _console_selection_changed(self, input_node: InputNode | None) -> None:
        """Offer saved outputs and let code waiting for Enter load the new choice."""
        self.find_saved_outputs(input_node)
        console = self._console(input_node)
        if console is not None and console.waiting_variables():
            self.load_console_data(console.waiting_variables(), input_node, run=False)

    def load_console_data(
        self,
        variables: list[str] | None = None,
        input_node: InputNode | None = None,
        *,
        run: bool = True,
    ) -> None:
        """Load variables of the Python console, all checked ones by default.

        With ``run=False``, the code only waits in the console until the user presses
        Enter. If they can't be loaded, the reason is shown.
        """
        input_node = input_node or self.input_node
        ct = input_node.ct
        console = self._console(input_node)
        sidebar = console.sidebar
        nodes = {
            name: (n, sidebar.outputs[name])
            for name, n in self._console_nodes(input_node)
        }
        sidebar.remove_outputs([name for name in sidebar.outputs if name not in nodes])
        if variables is None:
            variables = list(sidebar.variables)
        selection = sidebar.selection()
        outputs = []
        memo: dict = {}
        with self.view_dataset(input_node):
            for name in variables:
                node, output = nodes[name]
                output.per_condition = isinstance(node, FunctionNode) and bool(
                    node.produces_conditions(memo)
                )
                outputs.append(output)
            upstream = [
                n
                for n in self.upstream_nodes(
                    [nodes[name][0] for name in variables], include_start=True
                )
                if isinstance(n, FunctionNode)
            ]
            message = None
            if not variables:
                message = (
                    "Check a variable to load, or add one from the menu of an output."
                )
            elif not selection:
                message = "Check a recording or group to load first."
            elif missing := [
                n.name for n in upstream if any(p.missing_connection for p in n.inputs)
            ]:
                message = f"Connect the required inputs of {', '.join(missing)} first."
            else:
                connected = set(
                    self.downstream_nodes(self.run_starts(input_node), True)
                )
                if idle := [n.name for n in upstream if n not in connected]:
                    message = f"Connect {', '.join(idle)} to the input node first."
                elif conflicts := set(upstream) & set(self.node_routes()[1]):
                    names = ", ".join(sorted(n.name for n in conflicts))
                    message = f"The inputs of {names} come from different routes."
        if message is None:
            if ct.prepare_process() is None:
                return
            plan = BackgroundTask.run(
                self,
                plan_console_data,
                title="Planning the data to load",
                controller=ct.analysis_copy(),
                nodes=self._history_nodes(upstream, input_node),
                outputs=outputs,
                selection=selection,
                config_path=ct.config_path,
            )
            if plan["saved"] or plan["computed"]:
                console.load_data(plan, run=run)
                return
            message = "\n".join(dict.fromkeys(plan["problems"].values()))
        raise_user_attention(message, message_type="warning", parent=self)

    def find_saved_outputs(self, input_node: InputNode | None = None) -> None:
        """Offer the outputs saved for the checked recordings in the console."""
        input_node = input_node or self._input_node
        console = self._console(input_node)
        if console is None or input_node is None:
            return
        selection = console.sidebar.selection()
        if not selection or input_node.ct.bids_root is None:
            self._show_saved_outputs(input_node, selection, [])
            return
        task = BackgroundTask(
            self,
            saved_outputs,
            title="Finding saved results",
            guard_input=False,
            controller=input_node.ct.analysis_copy(),
            nodes=self._history_nodes(input_node=input_node),
            selection=selection,
        )
        task.finished.connect(partial(self._show_saved_outputs, input_node, selection))

    def _show_saved_outputs(
        self, input_node: InputNode, selection: dict, saved
    ) -> None:
        if isinstance(saved, ExceptionTuple):
            ErrorDialog(saved, self)
            return
        # The console may be closed or show other recordings by now.
        console = self._console(input_node)
        if console is None or input_node not in self.input_nodes:
            return
        sidebar = console.sidebar
        if sidebar.selection() != selection:
            return
        outputs = [(node, port, False) for node, port in saved]
        # The raw data, if it is the same output for all recordings
        datatypes = [name for name in selection if name in input_node.ct.raw_types]
        if len(datatypes) == 1:
            outputs.insert(0, (input_node.name, datatypes[0], True))
        sidebar.set_saved(outputs)

    def _console_nodes(self, input_node: InputNode):
        """Yield the variables of the Python console with the nodes they are from."""
        for name, output in self._console(input_node).sidebar.outputs.items():
            if output.dataset:
                node = input_node
            else:
                node = self.function_nodes.get(output.node)
            if (
                node is not None
                and input_node in self.input_nodes_of(node)
                and any(p.name == output.port for p in node.outputs)
            ):
                yield name, node

    def remove_node(self, node=None, force=False, refresh=True, **kwargs):
        """Remove a node from the node graph.

        Parameters
        ----------
        node : BaseNode, optional
            Node instance to remove.
        force : bool
            Also remove nodes that are not deletable, e.g. the input node.
        refresh : bool
            Update the run controls. Removing several nodes, refresh once after
            all of them are removed, as the others may no longer be valid.
        **kwargs : dict
            Keyword arguments to find node with self.node by index, name, or id.
        """
        if node is None:
            node = self.node(**kwargs)
        if node is None:
            return
        if node.deletable is False and not force:
            logger.warning(f"Node '{node.name}' is not deletable.")
            return
        refresh = refresh and self._affects_runs(node)
        # Remove connected pipes
        for port in node.ports:
            for connected_port in list(port.connected_ports):
                port.disconnect_from(connected_port)
        # Remove node
        self._press_node_positions.pop(node, None)
        self._dragged_nodes = [n for n in self._dragged_nodes if n is not node]
        if node in self.scene().items():
            self.scene().removeItem(node)
        self.schedule_pipe_redraw()
        # Deliberately with room for KeyError to detect,
        # if nodes are not correctly added in the first place
        self.nodes.pop(node.id)
        # Also remove from unction-nodes container
        if isinstance(node, FunctionNode):
            function_name = node.name
            if function_name in self.function_nodes:
                del self.function_nodes[function_name]
            self._dirty_revisions.pop(node, None)
            self.ParametersReplaced.emit()
        elif isinstance(node, DatasetNode):
            for signal, slot in self._dataset_nodes.pop(node):
                signal.disconnect(slot)
            console = self._console(node)
            if console is not None:
                console.close()
            for function_node in self.function_nodes.values():
                function_node.forget_dirty(node.ct.dataset_key)
            if self.graph_loaded:
                self._keep_datasets()
            self._update_datasets()
        elif isinstance(node, InputNode):
            self._input_node = None
        # Ensure all node internals are explicitly torn down.
        node.delete()
        if refresh:
            self._queue_run_controls_refresh()

    def rename_node(self, node: BaseNode) -> None:
        """Ask for the title of a node, an empty one brings back the default."""
        title = get_user_input(
            f"New name for the node '{node.title}'. Its results and the pipeline file "
            f"still use '{node.name}'. Leave it empty to show the original name.",
            text=node.title,
            parent=self,
        )
        if title is not None and title != node.title:
            node.alias = title
            self.ParametersReplaced.emit()

    # Parameters #######################################################################
    def ordered_function_nodes(self) -> list[FunctionNode]:
        """Return the function nodes in the order of the pipeline."""
        nodes = dict.fromkeys(self.downstream_nodes(self.input_nodes))
        nodes |= dict.fromkeys(self.function_nodes.values())
        return [node for node in nodes if isinstance(node, FunctionNode)]

    def link_candidates(
        self, node: FunctionNode, name: str
    ) -> dict[tuple[str, str], str]:
        """Return the parameters of the same type with a label, same names first."""
        kind = link_type(node._ct, node.name, name)
        found = [
            (other, other_name)
            for other in self.ordered_function_nodes()
            for other_name in other.parameter_guis
            if (other, other_name) != (node, name)
            and link_type(other._ct, other.name, other_name) == kind
        ]
        found.sort(key=lambda entry: entry[1] != name)
        labels = {}
        for other, other_name in found:
            value = textwrap.shorten(
                str(other._ct.parameter(other_name, other.name)), 40, placeholder="..."
            )
            label = f"{other.title}: {other_name} = {value}"
            if label in labels.values():
                label += f" ({other.name})"
            labels[other.name, other_name] = label
        return labels

    def link_parameters(self, node: FunctionNode, name: str, partners: list) -> None:
        """Let parameters of other nodes change together with one of a node."""
        self._show_linked(set_links(node._ct, node.name, name, partners))
        self.ParameterLinksChanged.emit()

    def update_linked_parameters(self, node: FunctionNode, name: str) -> None:
        """Give linked parameters the new value of a parameter."""
        self._show_linked(sync_links(node._ct, node.name, name))

    def _show_linked(self, changed: list[tuple[str, str, str | None]]) -> None:
        """Show changed parameters and mark their nodes to rerun."""
        for node_name, name, dataset in changed:
            node = self.function_nodes.get(node_name)
            if node is None:
                continue
            if node._ct.own_parameters_key(node_name) == dataset:
                node.show_linked_value(name)
            cts = [
                n.ct for n in self.input_nodes if (n.ct.dataset_key or "") == dataset
            ]
            if dataset is None or cts:
                self.mark_dirty(node, cts[0] if cts else None)

    def highlight_parameter(
        self, node: FunctionNode | None, name: str = "", covered: QRect | None = None
    ) -> None:
        """Select a node, mark one of its parameters and move it into view.

        Parameters
        ----------
        node : FunctionNode | None
            The node, None to remove the mark.
        name : str
            The name of the parameter.
        covered : QRect | None
            The area of the screen with a window in front of the nodes.
        """
        if self._highlighted is not None:
            previous, previous_name = self._highlighted
            self._highlighted = None
            if previous in self.function_nodes.values():
                frame = previous.parameter_frames.get(previous_name)
                if frame is not None:
                    set_style_property(frame, "selected", False)
        if node is None:
            return
        self._highlighted = (node, name)
        self.clear_selection()
        node.setSelected(True)
        frame = node.show_parameter(name)
        if frame is not None:
            set_style_property(frame, "selected", True)
        self._show_beside(node.sceneBoundingRect(), covered)

    def _show_beside(self, rect: QRectF, covered: QRect | None) -> None:
        """Pan until a scene rectangle is visible, if possible not below a window."""
        self.ensure_visible(rect)
        view = self.viewport().rect()
        if covered is None:
            return
        covered = QRect(
            self.viewport().mapFromGlobal(covered.topLeft()), covered.size()
        )
        shown = self.mapFromScene(rect).boundingRect()
        if not covered.intersects(shown):
            return
        left, top, right, bottom = QRect(view).getCoords()
        free = [
            QRect(QPoint(left, top), QPoint(covered.left() - 1, bottom)),
            QRect(QPoint(covered.right() + 1, top), QPoint(right, bottom)),
            QRect(QPoint(left, top), QPoint(right, covered.top() - 1)),
            QRect(QPoint(left, covered.bottom() + 1), QPoint(right, bottom)),
        ]
        free = [area.intersected(view) for area in free if area.isValid()]
        area = max(free, key=lambda a: a.width() * a.height(), default=QRect())
        if area.width() < 50 or area.height() < 50:
            return
        offset = rect.center() - self.mapToScene(area.center())
        self._set_viewer_pan(offset.x(), offset.y())

    def node(self, node_idx=None, node_name=None, node_id=None, old_id=None):
        """Get a node from the node graph based on either its index, name, or
        id.

        Parameters
        ----------
        node_idx : int, optional
            Index of the node in the node graph.
        node_name : str, optional
            Name of the node in the node graph.
        node_id : str, optional
            Unique identifier of the node in the node graph.
        old_id : int, optional
            Old id of the node for reestablishing connections.

        Returns
        -------
        BaseNode or None
            The node that matches the provided index, name, or id. If multiple
            parameters are provided, the method will prioritize them in
            the following order: node_idx, node_name, node_id, old_id.
            If no parameters are provided or if no match is found,
            the method will return None.
        """
        if node_idx is not None:
            return list(self.nodes.values())[node_idx]
        elif node_name is not None:
            node_list = [n for n in self.nodes.values() if n.name == node_name]
            if len(node_list) == 0:
                logger.warning(f"No node found with name '{node_name}'.")
            else:
                if len(node_list) > 1:
                    logger.warning(
                        f"Multiple nodes found with name '{node_name}'. Returning the first one."
                    )
                return node_list[0]
        elif node_id is not None:
            return self.nodes[node_id]
        elif old_id is not None:
            for node in self.nodes.values():
                if node.old_id == old_id:
                    return node
        logger.warning("No node found with the provided parameters.")
        return None

    def get_node_by_function(self, name):
        """Get all nodes of a function.

        Parameters
        ----------
        name : str
            Name of the function.

        Returns
        -------
        list of FunctionNode
            The node(s) that match the provided function name.
        """
        func_nodes = [
            self.function_nodes[fn]
            for fn in self.function_nodes
            if re.fullmatch(rf"{re.escape(name)}(-\d+)?", fn)
        ]
        if len(func_nodes) == 0:
            raise KeyError(f"Function '{name}' not found in project.")
        return func_nodes

    def refresh_function_nodes(self, old_functions: dict[str, dict]) -> None:
        """Refresh function nodes after their plugin metadata was reloaded.

        Nodes of functions that no longer exist are removed. Nodes whose
        metadata or name changed are rebuilt in place, keeping position, checked
        state and every connection that is still compatible with the new ports.

        Parameters
        ----------
        old_functions : dict
            Function metadata before the reload, keyed by function name.
        """
        updated = False
        changed_views = {
            *old_functions,
            *(self._renamed_functions.get(name) for name in old_functions),
        }
        for name, node in list(self.function_nodes.items()):
            if isinstance(node, PlotNode) and node.view in changed_views:
                node.reload_view()
                updated = True
            base_name = name
            if base_name not in old_functions:
                match = re.fullmatch(r"(.+)-\d+", name)
                if match is None or match.group(1) not in old_functions:
                    continue
                base_name = match.group(1)
            new_base = self._renamed_functions.get(base_name, base_name)
            new_name = new_base + name.removeprefix(base_name)
            new_meta = self.ct.function_meta.get(new_base)
            if new_name == name and new_meta == old_functions[base_name]:
                continue
            updated = True
            if new_meta is None:
                self.remove_node(node, force=True, refresh=False)
                continue
            new_node = self._node_class(new_meta)(
                self.ct,
                name=new_name,
                save_outputs=node.save_settings(),
                overwrite_outputs=node.overwritten_outputs(),
                force_overwrite=node.force_overwrite,
            )
            new_node.alias = node.alias
            connections = [
                (port.port_type, port.name, connected_port)
                for port in node.ports
                for connected_port in port.connected_ports
            ]
            pos = node.pos()
            self.remove_node(node, force=True, refresh=False)
            self.add_function_node(node=new_node, pos=pos)
            new_node.setPos(pos)
            for port_type, port_name, connected_port in connections:
                port = new_node.port(
                    port_type=port_type, port_name=port_name, ignore_warnings=True
                )
                if port is not None and port.compatible(connected_port, False):
                    port.connect_to(connected_port)
                else:
                    logger.info(
                        f"Removed invalid connection {name}/{port_name} -> "
                        f"{connected_port.node.name}/{connected_port.name}."
                    )
        for name in old_functions:
            self._renamed_functions.pop(name, None)
        if updated:
            self._queue_run_controls_refresh()

    def _functions_renamed(self, renames: dict[str, str]) -> None:
        """Remember new function names until their plugin is reloaded."""
        self._renamed_functions.update(renames)

    def enable_start_buttons(self, enable=True, input_node=None):
        """Enable or disable the start buttons of the nodes of a dataset.

        Parameters
        ----------
        enable : bool, optional
            If True, enable the start buttons. If False, disable them.
            Default is True.
        input_node : InputNode, optional
            The input node of the dataset, by default that of the first one.
        """
        for node in self.nodes_of(input_node or self._input_node):
            others = [n.run_enabled for n in self.input_nodes_of(node)]
            if isinstance(node, InputNode):
                node.enable_start(enable)
                continue
            enabled = enable if len(others) < 2 else any(others)
            node.enable_start(enabled and not self.run_active)

    def port(self, **kwargs):
        """Get a port from the node graph based on its properties.

        Parameters
        ----------
        **kwargs : dict
            Keyword arguments to find the port by its properties, such as
            node_id, port_id, or old_id.

        Returns
        -------
        Port or list of Port or None
            The port that matches the provided properties. If multiple ports matcht the properties, a list of matching ports is returned.If no match is found,
            returns None.
        """
        ports = [
            node.port(ignore_warnings=True, **kwargs)
            for node in self.nodes.values()
            if node.port(ignore_warnings=True, **kwargs) is not None
        ]
        if len(ports) == 0:
            logger.warning("No port found with the provided parameters.")
            return None
        elif len(ports) == 1:
            return ports[0]
        else:
            logger.warning(f"Found {len(ports)} ports with the provided parameters.")
            return ports

    def to_dict(self, input_node=None):
        """Serialize the node viewer to a dictionary.

        Parameters
        ----------
        input_node : InputNode, optional
            Only include the nodes of its dataset, as the first of a pipeline.
            Skipped nodes are left out, and those around them connected.

        Returns
        -------
        dict
            Dictionary containing nodes and connections data.
        """
        nodes = self.nodes.values()
        if input_node is not None:
            nodes = [
                node
                for node in self.nodes_of(input_node)
                if not isinstance(node, FunctionNode)
                or not (node.skips(input_node.ct) or self.is_joint(node))
            ]
        viewer_dict = {}
        viewer_dict["nodes"] = {node.id: node.to_dict() for node in nodes}
        if input_node is not None:
            input_dict = viewer_dict["nodes"][input_node.id]
            input_dict["class"] = "InputNode"
            input_dict.pop("dataset", None)

        # Save connections
        connections = viewer_dict["connections"] = {}
        ids = viewer_dict["nodes"].keys()
        for node in nodes:
            connections[node.id] = {}
            for port in node.ports:
                connections[node.id][port.id] = {}
                connected_ports = port.connected_ports
                if input_node is not None:
                    with self.view_dataset(input_node):
                        around_skipped = port.execution_connected_ports
                    connected_ports = [*connected_ports, *around_skipped]
                for connected_port in connected_ports:
                    if connected_port.node.id not in ids:
                        continue
                    connections[node.id][port.id][connected_port.node.id] = (
                        connected_port.id
                    )
        # Outputs converging on an input are routes, see _migrate_implicit_chains.
        viewer_dict["converging"] = "routes"
        # Not in the nodes, since older versions can't load nodes with unknown keys
        viewer_dict["closed_sections"] = {
            node.id: node.input_widget.closed_sections
            for node in nodes
            if isinstance(node, InputNode)
        }
        viewer_dict["aliases"] = {node.id: node.alias for node in nodes if node.alias}
        return viewer_dict

    def from_dict(self, viewer_dict):
        """Load node viewer from a dictionary.

        Parameters
        ----------
        viewer_dict : dict
            Dictionary containing nodes and connections data.
        """
        self.clear()
        self._restoring = True
        self._removed_nodes = []
        node_classes = {
            "InputNode": InputNode,
            "DatasetNode": DatasetNode,
            "FunctionNode": FunctionNode,
            "CommandNode": CommandNode,
            "PlotNode": PlotNode,
            "CodeNode": CodeNode,
        }
        # A node that cannot be loaded is reported and removed with its connections.
        for node_id, node_info in viewer_dict["nodes"].items():
            node = None
            if isinstance(node_info, dict):
                node_class = node_classes.get(node_info.get("class"))
                try:
                    if node_class is not None:
                        node = node_class.from_dict(self.ct, node_info)
                except (KeyError, TypeError, ValueError, AttributeError) as error:
                    logger.warning(f"Could not load node '{node_id}': {error!r}")
            if node is None:
                name = node_info.get("name") if isinstance(node_info, dict) else None
                self._removed_nodes.append(str(name or node_id))
            elif isinstance(node, DatasetNode):
                self.add_dataset_node(node, pos=node.pos())
            elif isinstance(node, InputNode):
                self.add_input_node(node=node, pos=node.pos())
            else:
                self.add_function_node(node=node, pos=node.pos())
        closed_sections = viewer_dict.get("closed_sections", {})
        for input_node in self.input_nodes:
            names = closed_sections.get(input_node.old_id)
            if names is not None:
                input_node.input_widget.set_closed_sections(names)
        aliases = viewer_dict.get("aliases", {})
        for node in self.nodes.values():
            node.alias = aliases.get(node.old_id, "")
        if self._removed_nodes:
            raise_user_attention(
                "These nodes could not be loaded, e.g. because their plugin is "
                f"missing or the pipeline file is damaged: "
                f"{', '.join(self._removed_nodes)}. "
                "They were removed from the pipeline.",
                parent=self,
            )
        unfitting = {}
        for node_id, port_id, con_node_id, con_port_id in self._saved_connections(
            viewer_dict["connections"]
        ):
            node = self.node(old_id=node_id)
            connected_node = self.node(old_id=con_node_id)
            if node is None or connected_node is None:
                continue
            port = node.port(old_id=port_id)
            connected_port = connected_node.port(old_id=con_port_id)
            if port is None or not isinstance(connected_port, Port):
                continue
            port.connect_to(connected_port)
            if not port.connected(connected_port):
                # E.g. evoked data for an input that only takes epochs
                pair = sorted((port, connected_port), key=lambda p: p.port_type)
                ends = [f"{end.node.name}/{end.name}" for end in reversed(pair)]
                unfitting[" to ".join(ends)] = None
        if unfitting:
            raise_user_attention(
                "These connections were removed, because the data types don't fit: "
                f"{', '.join(unfitting)}.",
                parent=self,
            )
        if viewer_dict.get("converging") != "routes":
            self._migrate_implicit_chains()
        self._restoring = False
        self._update_datasets()
        self.update_route_badges()

        # Check if an input node exists
        if self.input_node is None:
            self.add_input_node()

    @staticmethod
    def _saved_connections(connections: dict):
        """Yield the saved connections as tuples, skipping malformed entries."""
        for node_id, port_dict in connections.items():
            if not isinstance(port_dict, dict):
                continue
            for port_id, connected_dict in port_dict.items():
                if not isinstance(connected_dict, dict):
                    continue
                for con_node_id, con_port_id in connected_dict.items():
                    yield node_id, port_id, con_node_id, con_port_id

    def get_unique_functions(self):
        func_names = [
            n.name
            for n in self.nodes.values()
            if isinstance(n, FunctionNode) and not re.match(r".*-\d+$", n.name or "")
        ]

        return func_names

    @property
    def ct(self):
        """The controller whose pipeline this viewer shows."""
        return self._ct

    @ct.setter
    def ct(self, ct) -> None:
        connections = {
            "pipeline_switched": self._pipeline_switched,
            "saving": self.store_graph,
            "dataset_changed": self._dataset_changed,
            "conditions_changed": self._reload_conditions,
            "selection_replaced": self._selection_replaced,
            "selection_changed": self.enable_start_buttons,
            "outputs_changed": self._outputs_changed,
            "functions_changed": self.refresh_function_nodes,
            "functions_renamed": self._functions_renamed,
            "functions_removed": self._remove_function_nodes,
        }
        old_signals = getattr(self._ct, "signals", None)
        new_signals = getattr(ct, "signals", None)
        for name, slot in connections.items():
            if old_signals is not None:
                getattr(old_signals, name).disconnect(slot)
            if new_signals is not None:
                getattr(new_signals, name).connect(slot)
        self._ct = ct

    @property
    def graph_state(self) -> GraphState:
        """Whether the active pipeline's graph is loaded, pending or broken."""
        return self._graph_state

    def _set_graph_state(self, state: GraphState) -> None:
        if state is not self._graph_state:
            self._graph_state = state
            self.GraphStateChanged.emit(state)

    @property
    def graph_loaded(self) -> bool:
        """Whether the viewer shows the active pipeline's saved graph."""
        return self._graph_state is GraphState.LOADED

    def load_nodes(self, config: dict) -> bool:
        """Replace the graph with a saved one and return whether that worked.

        If loading fails, the error is shown and the graph is not marked as
        loaded, so the saved graph is not overwritten.
        """
        self._set_graph_state(GraphState.WAITING)
        nodes = config.get("nodes") if isinstance(config, dict) else None
        connections = config.get("connections") if isinstance(config, dict) else None
        if not isinstance(nodes, dict) or not isinstance(connections, dict):
            # A broken graph must not lock the canvas, which setup cannot fix.
            # Its valid part is kept, since the loaded graph is saved on closing.
            logger.warning("Invalid node configuration, loading only its valid part.")
            config = {
                "nodes": nodes if isinstance(nodes, dict) else {},
                "connections": connections if isinstance(connections, dict) else {},
            }
        try:
            self.from_dict(config)
        except Exception:  # noqa: BLE001
            self.clear()
            ErrorDialog(
                get_exception_tuple(),
                dialog_parent(self),
                "Could not load the node graph.",
            ).open()
            self._set_graph_state(GraphState.FAILED)
            return False
        self._set_graph_state(GraphState.LOADED)
        if self._removed_nodes:
            # Remove them from the pipeline file, so they are only reported once.
            self.store_graph()
        self.ct.check_selection_enable()
        self.zoom_to_nodes()
        return True

    def load_active_graph(self) -> bool:
        """Load the graph of the controller's active pipeline."""
        return self.load_nodes(self.ct.get("node_config"))

    def store_graph(self) -> None:
        """Write the shown graph into the pipeline's config, if it belongs to it."""
        if self.graph_loaded:
            self.ct.set("node_config", self.to_dict())
            self._keep_datasets()

    def clear(self):
        """Clear the node graph.

        Notes
        -----
        This removes all nodes from the graph. List conversion is necessary
        because self.nodes is mutated during iteration.
        """
        # An empty canvas must not be saved over the pipeline.
        self._set_graph_state(GraphState.WAITING)
        # list conversion necessary because self.nodes is mutated
        nodes = list(self.nodes.values())
        for node in nodes:
            self.remove_node(node, force=True, refresh=False)
        if nodes:
            self._queue_run_controls_refresh()

    def _pipeline_switched(self) -> None:
        # The shown graph belongs to the previous pipeline until the new one loads.
        self._set_graph_state(GraphState.WAITING)

    def _dataset_changed(self, input_node: InputNode | None = None) -> None:
        input_node = input_node or self._input_node
        if input_node is not None:
            input_node.update_widgets()
            # Its name may have changed.
            self._update_datasets()
        self._update_data_console(input_node)
        # The conditions nodes select are stored with each dataset.
        self._reload_conditions(input_node)

    def _reload_conditions(self, input_node: InputNode | None = None) -> None:
        for node in self.nodes_of(input_node or self._input_node):
            if isinstance(node, FunctionNode):
                node.reload_conditions()
        self._queue_run_controls_refresh()

    def group_conditions(self, nodes=None) -> dict[FunctionNode, list[str]]:
        """Return the conditions of the group nodes that run per condition.

        Group nodes pair the conditions of their members by name.
        """
        memo = {}
        conditions = {}
        for node in self.function_nodes.values() if nodes is None else nodes:
            target = self.ct.function_target(node.name)
            if not isinstance(node, FunctionNode) or target not in GROUP_LEVELS:
                continue
            names = node.output_conditions(memo)
            if names is not None:
                conditions[node] = names
        return conditions

    def update_idle_nodes(self) -> None:
        """Dim the function nodes Run doesn't include, with the reason.

        Nodes processing several datasets are dimmed if none of them is run.
        """
        reasons: dict[FunctionNode, list[str | None]] = {}
        for input_node in self.input_nodes:
            with self.view_dataset(input_node):
                for node, reason in self._idle_reasons(input_node).items():
                    reasons.setdefault(node, []).append(reason)
        if (joint_view := self.joint_view) is not None:
            with self.view_dataset(joint_view):
                for node in self.function_nodes.values():
                    if self.is_joint(node):
                        reasons[node] = [self._joint_idle_reason(node)]
        for node, found in reasons.items():
            node.set_idle_reason(None if None in found else found[0])

    @staticmethod
    def _has_groups(input_node: InputNode) -> bool:
        """Whether any group of the dataset is selected."""
        ct = input_node.ct
        selected = ct.get("selected_inputs")
        return any(names for scope, names in selected.items() if scope in ct.scopes)

    def _idle_reasons(self, input_node: InputNode) -> dict[FunctionNode, str | None]:
        """Return why nodes don't run for the dataset looked at, None if they do."""
        ct = input_node.ct
        connected = set(self.downstream_nodes(self.run_starts(input_node), True))
        selected = ct.get("selected_inputs")
        groups = self._has_groups(input_node)
        # Members of selected groups run per recording, too.
        recordings = groups or any(
            names for datatype, names in selected.items() if datatype in ct.raw_types
        )
        reasons: dict[FunctionNode, str | None] = {}
        for node in self.nodes_of(input_node):
            if not isinstance(node, FunctionNode):
                continue
            reasons[node] = None
            if node.skips(ct):
                reasons[node] = "it is skipped."
            elif not self.runs_in_view(node):
                reasons[node] = (
                    "an input has no data, since a node before it is skipped or its "
                    "inputs come from different datasets. To use these in one node, "
                    "choose Together next to the names of the datasets."
                )
            elif node not in connected:
                reasons[node] = "it isn't connected to the input node."
            elif self._node_target(node) in GROUP_LEVELS and not groups:
                reasons[node] = (
                    "it runs for groups, but no group is checked in the Groups "
                    "tab of the input node."
                )
            elif not recordings:
                reasons[node] = "no recordings are selected in the input node."
        return reasons

    def _joint_idle_reason(self, node: FunctionNode) -> str | None:
        """Return why a node doesn't run for several datasets together, if so."""
        ct = self.dataset_view.ct
        level = self._node_target(node)
        if ct.deriv_root is None:
            return (
                "it needs a folder for the results of all datasets. Choose it with "
                "the button next to the names of the datasets."
            )
        if level in (FILE, SUBJECT) and not ct.same_participants:
            return (
                "it runs per recording or participant, but the datasets have "
                "different participants. Change this with the button next to the "
                "names of the datasets, or use a node for groups."
            )
        if not self.runs_in_view(node):
            return "an input has no data, since a node before it is skipped."
        if not ct.items(level):
            return (
                "it runs for groups, but no group is checked in the input nodes."
                if level in GROUP_LEVELS
                else "no selected recordings of the datasets belong together."
            )
        return None

    def update_group_marks(self) -> None:
        """Mark recordings of custom groups without the conditions of group nodes."""
        for input_node in self.input_nodes:
            if input_node.input_widget is None:
                continue
            with self.view_dataset(input_node):
                nodes = [
                    node
                    for node in self.nodes_of(input_node)
                    if isinstance(node, FunctionNode) and self.runs_in_view(node)
                ]
                conditions = self.group_conditions(nodes)
            names = {name for names in conditions.values() for name in names}
            input_node.input_widget.mark_without_conditions(sorted(names))

    def narrow_conditions(self, node, input_node: InputNode | None = None) -> None:
        """Drop the conditions of later nodes that ``node`` no longer passes on.

        This is for the dataset of ``input_node``, by default the one ``node`` shows.
        """
        self._queue_run_controls_refresh()
        input_node = input_node or self.input_node_with(node.ct)
        changed = []
        with self.view_dataset(input_node):
            set_names = {s.name for s in node.ct.condition_sets()}
            for current in self.downstream_nodes([node]):
                if not isinstance(current, FunctionNode):
                    continue
                available = current.available_conditions()
                if available is None:
                    continue
                for name, gui in current.parameter_guis.items():
                    if not isinstance(gui, ConditionGui):
                        continue
                    # The node may show the conditions of another dataset.
                    shown = current.shows(input_node)
                    value = (
                        gui.value if shown else current.ct.parameter(name, current.name)
                    )
                    narrowed = [
                        entry
                        for entry in value or []
                        if split_entry(entry, set_names)[1] in available
                    ]
                    if value and narrowed != value:
                        current.ct.set_parameter(name, narrowed, current.name)
                        changed.append((current, name, shown))
        # Both also narrow the nodes after it.
        for current, name, shown in changed:
            if shown:
                current.reload_conditions()
                current._parameter_changed(name)
            else:
                self.mark_dirty(current, input_node.ct, refresh=False)
                self.narrow_conditions(current, input_node)

    def _selection_replaced(self, input_node: InputNode | None = None) -> None:
        input_node = input_node or self._input_node
        if input_node is not None:
            input_node.input_widget.update_widgets()

    def _outputs_changed(
        self, selection_only: bool, input_node: InputNode | None = None
    ) -> None:
        input_node = input_node or self._input_node
        if input_node is not None:
            input_node.update_output_availability(selection_only=selection_only)
        if not selection_only:
            # Also after changes of the custom groups
            self._update_data_console(input_node)
            # Another brain or transformation outdates saved results.
            self._queue_run_controls_refresh()

    def _remove_function_nodes(self, function_names: list[str]) -> None:
        removed = False
        for name, node in list(self.function_nodes.items()):
            # Further nodes of a function have numbered names, e.g. "filter-1".
            match = re.fullmatch(r"(.+)-\d+", name)
            if name in function_names or (match and match.group(1) in function_names):
                self.remove_node(node, force=True, refresh=False)
                removed = True
            elif isinstance(node, PlotNode) and node.view in function_names:
                node.reload_view()
        if removed:
            self._queue_run_controls_refresh()

    def run_sequence(self, node_sequence, input_node=None, others=None, joint=None):
        """Generate the pipeline code and run it in the main window's console.

        ``others`` are the sequences of further datasets by their input nodes,
        ``joint`` that of the nodes using the datasets together.
        """
        ct = (input_node or self.input_node).ct
        if others is None:
            arguments = ct.prepare_run(node_sequence)
        else:
            arguments = ct.prepare_run(
                node_sequence,
                [(node.ct, sequence) for node, sequence in others.items()],
                None if joint is None else (self.joint_view.ct, joint),
            )
        if arguments is None:
            return None
        main_window = get_widget("main_window")
        if main_window is None:
            raise RuntimeError("Pipelines run in the console of the main window.")
        return main_window.console_dock.start_process(
            sys.executable, arguments, ct.deriv_root
        )

    def _connected_inputs(self) -> dict[Port, list[Port]]:
        """Return the outputs connected to each input port, as drawn."""
        return {
            port: list(port.connected_ports)
            for node in self.nodes.values()
            for port in node.inputs
        }

    def _datatype(self, port: Port) -> str:
        """Return the data type of an output, its name if there isn't a single one."""
        if port.name in self.ct.raw_types:
            return "raw"
        types = port.data_types()
        return types[0] if len(types) == 1 else port.name

    def node_routes(self, inputs=None):
        """Return the routes of the results of each node, None if not per route.

        Outputs of the same data type converging on an input are routes, see
        ``mne_nodes.backend.routes``. ``inputs`` maps input ports to their
        connected outputs, by default as drawn. Also returns the nodes whose
        inputs come from different routes, which cannot run, the routes each node
        gets at once through inputs marked ``all_routes``, and the new names of the
        routes of inputs named after those of another input, see ``pair_routes``.
        """
        if isinstance(self.dataset_view, JointView):
            # Data of different datasets is joined, not a route.
            inputs = {
                port: [next(iter(group.values())) for group in joined]
                for node in self.nodes.values()
                for port in node.inputs
                if (joined := joined_sources(self.joint_sources(port)))
            }
        elif self.uses_datasets and inputs is None:
            inputs = {
                port: self.dataset_sources(port)
                for node in self.nodes.values()
                for port in node.inputs
            }
        elif self.uses_datasets:
            # Outputs of several datasets are no routes, each has its own run.
            inputs = {port: self._one_dataset(p) for port, p in inputs.items()}
        elif inputs is None:
            inputs = self._connected_inputs()
        # All outputs the data of each node comes from, by route, or by None if it
        # isn't per route.
        origins: dict[BaseNode, dict[str | None, set]] = {}
        conflicts = []
        combined: dict[BaseNode, list[str]] = {}
        matched: dict[BaseNode, dict[str, dict[str, str]]] = {}

        def origins_of(node):
            if node not in origins:
                # Guards against cycles while the node is evaluated.
                origins[node] = {None: set()}
                if isinstance(node, FunctionNode):
                    origins[node] = find_origins(node)
            return origins[node]

        def find_origins(node):
            meta = self.ct.get_function_meta(node.name)["inputs"]
            found = None
            # Data used by all routes
            shared = set()
            arguments = [
                (port, name, route_order(sources))
                for port in node.inputs
                for name, sources in node.split_sources(
                    port, inputs.get(port, [])
                ).items()
            ]
            for port, argument, sources in arguments:
                if argument not in meta or not sources:
                    # Not used by the view of a plot node, or not connected
                    continue
                labels = self._joined_routes(node, port)
                if labels is not None:
                    port_routes = {label: {label} for label in labels}
                else:
                    members = [
                        {
                            route: {*used, s}
                            for route, used in origins_of(s.node).items()
                        }
                        for s in sources
                    ]
                    if len(sources) == 1:
                        port_routes = members[0]
                    else:
                        names = member_names([(s.node.name, s.name) for s in sources])
                        qualified = route_names(
                            [
                                (name, None if None in member else list(member))
                                for name, member in zip(names, members, strict=True)
                            ]
                        )
                        used = [u for member in members for u in member.values()]
                        port_routes = {
                            name: outputs
                            for (name, _), outputs in zip(qualified, used, strict=True)
                        }
                if None in port_routes:
                    shared |= port_routes[None]
                elif meta[argument].get("all_routes"):
                    combined.setdefault(node, []).extend(port_routes)
                    shared.update(*port_routes.values())
                elif found is None:
                    found = port_routes
                elif (names := pair_routes(found, port_routes)) is None:
                    conflicts.append(node)
                else:
                    if list(port_routes) != list(found):
                        matched.setdefault(node, {})[argument] = names
                    found = {
                        new: found[new] | port_routes[old] for old, new in names.items()
                    }
            if found is None:
                return {None: shared}
            return {route: used | shared for route, used in found.items()}

        routes = {
            node: None if None in origins_of(node) else list(origins_of(node))
            for node in self.nodes.values()
        }
        return routes, conflicts, combined, matched

    def _joined_routes(self, node: BaseNode, port: Port) -> list[str] | None:
        """Return the datasets whose recordings are joined as routes, if they are."""
        view = self.dataset_view
        if (
            not isinstance(view, JointView)
            or not self.is_joint(node)
            or self._node_target(node) != FILE
        ):
            return None
        keys = {
            key for found in self.joint_sources(port).values() for key in found or ()
        }
        labels = [label for key, label in view.ct.labels.items() if key in keys]
        return labels if len(labels) > 1 else None

    def update_route_badges(self) -> None:
        """Show the routes on each function node and as parallel lines of the pipes."""
        routes, _, combined, _ = self.node_routes()
        for node in self.function_nodes.values():
            node.set_routes(routes.get(node), combined.get(node))
            for port in node.outputs:
                for pipe in port.connected_pipes.values():
                    pipe.set_routes(routes.get(node))

    def _migrate_implicit_chains(self) -> None:
        """Connect transforms that older versions chained implicitly in sequence.

        Before converging outputs were routes, same-type transforms of the same
        source converging on one input ran one after another, from top to
        bottom on the canvas. Overlapping groups, which could not run, are left.
        """
        inputs = self._connected_inputs()
        groups_by_sink = {}
        members = {}
        for sink, sources in inputs.items():
            groups = {}
            for output in sources:
                if not isinstance(output.node, FunctionNode):
                    continue
                candidates = []
                for port in output.node.inputs:
                    if len(inputs.get(port, [])) != 1:
                        continue
                    upstream = inputs[port][0]
                    datatype = upstream.name
                    if getattr(upstream.node, "provides_dataset", False) and (
                        datatype in self.ct.raw_types or datatype == "raw_er"
                    ):
                        datatype = "raw"
                    if datatype == output.name and (
                        port.name == output.name or output.name in port.accepted_ports
                    ):
                        candidates.append(port)
                if len(candidates) == 1:
                    port = candidates[0]
                    groups.setdefault((inputs[port][0], output.name), []).append(
                        (port, output)
                    )
            groups = [group for group in groups.values() if len(group) > 1]
            for group in groups:
                for port, _ in group:
                    members.setdefault(port, []).append(sink)
            groups_by_sink[sink] = groups
        for sink, groups in groups_by_sink.items():
            for group in groups:
                if any(len(members[port]) > 1 for port, _ in group):
                    continue
                group.sort(key=lambda pair: route_key(pair[1]))
                source = inputs[group[0][0]][0]
                for (_, previous), (port, _) in pairwise(group):
                    source.disconnect_from(port)
                    previous.connect_to(port)
                for _, output in group[:-1]:
                    output.disconnect_from(sink)
                logger.info(
                    "Connected the converging transforms "
                    f"{', '.join(port.node.name for port, _ in group)} one after "
                    "another, as earlier versions ran them."
                )

    @staticmethod
    def _neighbor_nodes(node, direction):
        """Return unique connected nodes upstream ("in") or downstream ("out").

        Neighbors are returned in port order (and connection order within a
        port) so that the resulting execution order is deterministic.
        """
        ports = node.inputs if direction == "in" else node.outputs
        neighbors = dict.fromkeys(
            cp.node
            for port in ports
            for cp in port.execution_connected_ports
            if cp.node is not node
        )
        return list(neighbors)

    def _collect_nodes(self, start_nodes, direction, include_start):
        """Collect all nodes reachable from start_nodes in depth-first order."""
        collected = {}
        stack = list(reversed(start_nodes))
        while stack:
            node = stack.pop()
            if node in collected:
                continue
            collected[node] = None
            # Reverse so that the first neighbor is visited first (DFS order).
            stack.extend(reversed(self._neighbor_nodes(node, direction)))
        if not include_start:
            for node in start_nodes:
                collected.pop(node, None)
        return list(collected)

    def run_starts(self, input_node: InputNode | None = None) -> list[BaseNode]:
        """Return the nodes a run of a dataset starts from.

        These are its input node and code nodes without inputs.
        """
        input_node = input_node or self.input_node
        if isinstance(input_node, JointView):
            starts = [self.run_starts(n) for n in input_node.input_nodes]
            return list(dict.fromkeys(node for nodes in starts for node in nodes))
        code_nodes = [
            n
            for n in self.function_nodes.values()
            if isinstance(n, CodeNode)
            and not n.inputs
            and input_node in self.input_nodes_of(n)
            and not n.skips(input_node.ct)
        ]
        return [input_node, *code_nodes]

    def upstream_nodes(self, nodes, include_start=False):
        """Return all nodes upstream of ``nodes`` in depth-first discovery order."""
        return self._collect_nodes(nodes, "in", include_start)

    def downstream_nodes(self, nodes, include_start=False):
        """Return all nodes downstream of ``nodes`` in depth-first discovery order."""
        return self._collect_nodes(nodes, "out", include_start)

    def resolve_execution_order(self, nodes):
        """Resolve the nodes to execute when starting from ``nodes``.

        Nodes downstream of another node in ``nodes`` are executed as its
        descendants. The execution starts from the remaining start nodes and
        includes every node downstream of them and every upstream dependency
        of those downstream nodes, which is not already an upstream dependency
        of a start node (data from those is loaded from disk, as it is for
        the start nodes themselves).

        The selected nodes are ordered topologically, which guarantees that
        a node is only executed after all of its connected (and selected)
        upstream nodes. Among independent branches, the order follows the
        depth-first discovery order downstream from the start nodes, with
        nodes without output ports preferred so side-effect-only branches run
        first.

        Parameters
        ----------
        nodes : list of BaseNode
            The nodes to start the execution from.

        Returns
        -------
        list of BaseNode
            The nodes in execution order (including nodes without a
            function target, like the input node).

        Raises
        ------
        RuntimeError
            If the connections between the selected nodes contain a cycle.
        """

        def cycle_error(*cycle_nodes):
            names = ", ".join(f"'{node.title}'" for node in cycle_nodes)
            return RuntimeError(
                f"The node connections contain a cycle involving {names}, "
                "the execution order can not be resolved."
            )

        given = set(nodes)
        start_nodes = [
            node for node in nodes if given.isdisjoint(self.upstream_nodes([node]))
        ]
        downstream = self.downstream_nodes(start_nodes, include_start=True)
        start_ancestors = set(self.upstream_nodes(start_nodes))
        selected = dict.fromkeys(downstream)
        selected.update(
            dict.fromkeys(
                node
                for node in self.upstream_nodes(downstream)
                if node not in start_ancestors
            )
        )

        # Depth-first topological sort (upstream nodes first) with cycle check.
        order = {}
        visiting = set()

        def visit(node):
            visiting.add(node)
            for up_node in self._neighbor_nodes(node, "in"):
                if up_node in visiting:
                    raise cycle_error(up_node, node)
                if up_node in selected and up_node not in order:
                    visit(up_node)
            visiting.discard(node)
            order[node] = None

        def has_results(node):
            return any(
                not CodeGenerator.is_figures(self.ct, node.name, port.name)
                for port in node.outputs
            )

        for node in sorted(selected, key=has_results):
            if node not in order:
                visit(node)
        # Given nodes are only missing, if each of them has a given ancestor.
        missing = [node for node in nodes if node not in order]
        if missing:
            raise cycle_error(*missing)

        return list(order)

    def get_node_sequence(
        self, nodes, *, execution_nodes=None, input_node=None, only_runnable=False
    ):
        """Create the execution sequence when starting from ``nodes``.

        See :meth:`resolve_execution_order` for which nodes are executed in
        which order. The nodes are split by what they run for, see
        ``backend.run_levels``. Nodes after those for groups run for groups, too.
        ``run_levels.run_stages`` orders the nodes of different levels. Handling of different node types and
        activated/deactivated nodes should be done in Controller.
        If ``execution_nodes`` is supplied, only those nodes are emitted, while
        execution order and inherited group targets are resolved for the graph.
        ``input_node`` is that of the dataset to run, by default of the first one.
        With ``only_runnable``, nodes for groups after ``nodes`` are left out if no
        group is selected and their required inputs aren't connected.
        """
        if isinstance(nodes, BaseNode):
            nodes = [nodes]
        if isinstance(input_node, JointView):
            joint = {n for n in self.function_nodes.values() if self.is_joint(n)}
            execution_nodes = joint & set(execution_nodes or joint)
        input_node = input_node or self._input_node
        with self.view_dataset(input_node):
            order = self.resolve_execution_order(nodes)
            if (
                only_runnable
                and isinstance(input_node, InputNode)
                and not self._has_groups(input_node)
            ):
                incomplete = {
                    node
                    for node in order
                    if node not in nodes
                    and any(port.missing_connection for port in node.inputs)
                    and self._node_target(node) in GROUP_LEVELS
                }
                execution_nodes = set(execution_nodes or order) - incomplete
            return self._get_node_sequence(order, execution_nodes=execution_nodes)

    def _get_node_sequence(self, execution_order, *, execution_nodes=None):
        missing = [
            f"{node.title}: {port.name}"
            for node in execution_order
            if isinstance(node, FunctionNode)
            and (execution_nodes is None or node in execution_nodes)
            for port in node.inputs
            if port.missing_connection
        ]
        if missing:
            raise MissingInputError(
                "Connect the required input ports before running or exporting:\n"
                + "\n".join(missing)
            )
        node_sequence = empty_sequence()
        targets = {}
        matched = self.node_routes()[3]
        for node in execution_order:
            description, target = node.get_description()
            if node in matched:
                description["matched_routes"] = matched[node]
            # Nodes outside the execution order contribute their own target.
            upstream_targets = {
                up.name: targets[up] if up in targets else up.get_description()[1]
                for up in self._neighbor_nodes(node, "in")
            }
            target = inherited_level(target, upstream_targets.values())
            description["upstream_levels"] = upstream_targets
            targets[node] = target
            if target and (execution_nodes is None or node in execution_nodes):
                node_sequence[target].append(description)

        return node_sequence

    def get_selected_node_sequence(self, nodes=None):
        """Build a combined execution sequence for selected nodes and descendants."""
        if nodes is None:
            nodes = self.selected_nodes()
        return self.get_node_sequence(nodes)

    def mark_dirty(self, node, ct=None, *, refresh=True):
        """Mark a node and all of its downstream function nodes for rerun.

        With the controller of a dataset, they are only marked for this dataset.
        """
        input_nodes = self.input_nodes_of(node)
        if ct is not None:
            input_nodes = [self.input_node_with(ct)]
        elif len(input_nodes) > 1:
            # Those with own parameters don't use the changed ones.
            input_nodes = [
                n for n in input_nodes if n.ct.dataset_mode(node.name) == SAME
            ]
        joint_view = self.joint_view
        if joint_view is not None:
            joint = self.is_joint(node)
            input_nodes = [*(() if joint else input_nodes), joint_view]
        for input_node in dict.fromkeys(input_nodes or [None]):
            with self.view_dataset(input_node):
                nodes = self.downstream_nodes([node], include_start=True)
            for current in nodes:
                if isinstance(current, FunctionNode) and (
                    input_node is None
                    or self.is_joint(current) == (input_node is joint_view)
                ):
                    self._set_dirty(current, input_node)
        if refresh:
            self._queue_run_controls_refresh()

    def _set_dirty(self, node: FunctionNode, input_node: InputNode | None) -> None:
        """Mark one node for rerun with the dataset of an input node."""
        with self.view_dataset(input_node):
            node.dirty = True
        self._dirty_revisions[node] = self._dirty_revisions.get(node, 0) + 1

    def _update_run_controls(self) -> None:
        """Plan the runs again, or after the current planning if one is running."""
        if self._planning:
            self._plan_outdated = True
            return
        for input_node in self.input_nodes:
            input_node.update_run_controls()

    def _queue_run_controls_refresh(self, *_args) -> None:
        """Plan the run again soon, once for several changes in a row."""
        self._plan_queued = True
        self._execution_refresh_timer.start()

    def _refresh_run_controls(self) -> None:
        """Plan the runs again if needed, otherwise only mark idle nodes."""
        if self._plan_queued:
            self._plan_queued = False
            self._update_run_controls()
        else:
            self.update_idle_nodes()

    @staticmethod
    def _affects_runs(node: BaseNode) -> bool:
        """Return whether adding or removing the node can change a run.

        Function nodes without connections don't run, except for those without
        inputs, e.g. code nodes, which can start a run.
        """
        return (
            not isinstance(node, FunctionNode)
            or not node.inputs
            or any(port.connected_ports for port in node.ports)
        )

    def _converging_order(self) -> dict[tuple[int, int], list[int]]:
        """Return the order in which outputs converging on an input are run.

        It is given by the input node of each dataset and the input.
        """
        order = {}
        for input_node in self.input_nodes:
            with self.view_dataset(input_node):
                for node in self.nodes.values():
                    for port in node.inputs:
                        if len(port.connected_ports) > 1:
                            sources = port.execution_connected_ports
                            order[input_node.id, port.id] = [s.id for s in sources]
        return order

    def _nodes_moved(self, _moved) -> None:
        """Plan the run again only if the move changed the order of routes."""
        if self._converging_order() != self._planned_order:
            self._queue_run_controls_refresh()

    def cancel_pending_refresh(self) -> None:
        """Drop a queued run-control refresh, e.g. before the window closes."""
        self._execution_refresh_timer.stop()

    def changed_nodes(self, input_node: InputNode | None = None) -> list[FunctionNode]:
        """Return connected function nodes affected by pending parameter changes."""
        input_node = input_node or self._input_node
        if input_node is None:
            return []
        reports = []
        if not self.ct.get("allow_mixed_parameters"):
            reports = self.parameter_history(input_node=input_node)
        with self.view_dataset(input_node):
            changed = [
                node
                for node in self.downstream_nodes(self.run_starts(input_node), True)
                if isinstance(node, FunctionNode) and node.dirty
            ]
            changed += [
                self.function_nodes[report.node]
                for report in reports
                if report.state != "current"
            ]
            return [
                node
                for node in self.downstream_nodes(changed, include_start=True)
                if isinstance(node, FunctionNode)
            ]

    def _node_target(self, node: FunctionNode) -> str:
        return inherited_level(
            node.get_description()[1],
            [up.get_description()[1] for up in self.upstream_nodes([node])],
        )

    def parameter_history(
        self,
        recordings: list[BIDSPath] | None = None,
        input_node: InputNode | None = None,
    ) -> list[SavedParameterHistory]:
        """Inspect selected inputs, or explicit recordings without selected groups."""
        input_node = input_node or self._input_node
        if input_node is None:
            return []
        nodes = self._history_nodes(input_node=input_node)
        if not any(node.inspect_output for node in nodes):
            return []
        return BackgroundTask.run(
            self,
            inspect_selection_history,
            title="Checking saved parameters",
            controller=input_node.ct.analysis_copy(),
            nodes=nodes,
            recordings=recordings,
        )

    def _history_nodes(
        self, only=None, input_node: InputNode | None = None
    ) -> list[HistoryNode]:
        """Describe the function nodes in execution order, or ``only`` some."""
        joint = isinstance(input_node, JointView)
        with self.view_dataset(input_node):
            nodes = self._dataset_history_nodes(input_node) if joint else []
            starts = self.run_starts(input_node)
            connected = self.downstream_nodes(starts, True)
            routes = self.node_routes()[0]
            for node in self.resolve_execution_order(starts):
                if not isinstance(node, FunctionNode) or (
                    only is not None and node not in only
                ):
                    continue
                if joint and not self.is_joint(node):
                    continue
                description, _ = node.get_description()
                description["dirty"] = node.dirty
                nodes.append(
                    HistoryNode(
                        node.name,
                        description,
                        self._node_target(node),
                        self._joint_ancestors(node)
                        if joint
                        else [
                            ancestor.name
                            for ancestor in self.upstream_nodes(
                                [node], include_start=True
                            )
                            if isinstance(ancestor, FunctionNode)
                        ],
                        node.saved_outputs(),
                        # Results per route are saved to one file per route, too.
                        node.produces_conditions() or routes.get(node) is not None,
                        node in connected and node.isChecked(),
                        node in connected,
                    )
                )
            return nodes

    def _dataset_history_nodes(self, joint_view: JointView) -> list[HistoryNode]:
        """Describe the nodes each dataset runs before those using them together."""
        nodes = []
        for input_node in joint_view.input_nodes:
            key = input_node.ct.dataset_key or ""
            for node in self._history_nodes(input_node=input_node):
                node.ancestors = [f"{key}/{name}" for name in node.ancestors]
                node.dataset = key
                node.outputs = []
                node.inspect_output = node.connected = False
                nodes.append(node)
        return nodes

    def _joint_ancestors(self, node: FunctionNode) -> list[str]:
        """Return the identifiers of the history nodes before a joint one."""
        found: dict[str, None] = {}
        for current in self.upstream_nodes([node], include_start=True):
            if not isinstance(current, FunctionNode) or not self.is_joint(current):
                continue
            found[current.name] = None
            for port in current.inputs:
                for input_node in self.dataset_view.input_nodes:
                    key = input_node.ct.dataset_key or ""
                    with self.view_dataset(input_node):
                        sources = [s.node for s in self.dataset_sources(port)]
                        for before in self.upstream_nodes(sources, True):
                            if isinstance(before, FunctionNode):
                                found[f"{key}/{before.name}"] = None
        return list(found)

    def run_plan(self, input_node: InputNode | None = None) -> RunPlan:
        """Preview saved derivative changes and the exact per-recording run scope."""
        input_node = input_node or self._input_node
        self._planned_order = self._converging_order()
        if isinstance(input_node, JointView):
            empty = input_node.ct.deriv_root is None
        else:
            empty = input_node is None or not any(
                input_node.ct.get("selected_inputs").values()
            )
        if empty:
            return RunPlan()
        self._planning = True
        try:
            return BackgroundTask.run(
                self,
                plan_run,
                title="Planning derivative updates",
                controller=input_node.ct.analysis_copy(),
                nodes=self._history_nodes(input_node=input_node),
                estimate=True,
            )
        finally:
            self._planning = False
            if self._plan_outdated:
                self._plan_outdated = False
                self._queue_run_controls_refresh()

    def run_pipeline(
        self, input_node: InputNode | None = None, *, recording_only: bool = False
    ) -> dict[str, list] | None:
        """Create missing derivatives and update changed results, reusing the rest."""
        input_node = input_node or self.input_node
        sequence = self._planned_sequence(input_node, recording_only)
        if sequence is None:
            return None
        if not any(sequence.values()):
            logger.info("All selected derivatives are unchanged; nothing to run.")
            return sequence
        return self._start_sequence(sequence, input_node)

    def run_all(self) -> dict[InputNode | JointView, dict[str, list]] | None:
        """Run the pipeline for all datasets at once, sharing the CPU cores.

        Nodes using the datasets together run after those of each dataset. Returns the
        sequence of each dataset, or None if the run doesn't start.
        """
        views = [n for n in self.input_nodes if not n.missing_dataset]
        if self.joint_view is not None and self.joint_view.ct.deriv_root is not None:
            views.append(self.joint_view)
        sequences = {}
        for view in views:
            if not isinstance(view, JointView) and not view.run_enabled:
                sequences[view] = empty_sequence()
                continue
            sequence = self._planned_sequence(view)
            if sequence is None:
                return None
            sequences[view] = sequence
        return self._start_sequences(sequences)

    def _planned_sequence(
        self, input_node: InputNode | JointView, recording_only: bool = False
    ) -> dict[str, list] | None:
        """Return the nodes to run for a dataset with the items that need them."""
        sequence = self._runnable_sequence(
            self.run_starts(input_node), input_node=input_node
        )
        if sequence is None:
            return None
        plan = self.run_plan(input_node)
        # Results saved before desc-<node> get their new names, also when reused.
        for output in plan.outputs:
            if output.legacy is not None:
                adopt_legacy_result(
                    output.legacy, output.path, output.node, output.per_condition
                )
        for target, descriptions in sequence.items():
            sequence[target] = [
                {
                    **description,
                    "run_items": plan.runs[description["name"]],
                    "save_outputs_by_item": plan.writes.get(description["name"], {}),
                }
                for description in descriptions
                if description["name"] in plan.runs
                and (not recording_only or target not in GROUP_LEVELS)
            ]
        return sequence

    def parameter_conflicts(
        self, input_node: InputNode | None = None
    ) -> list[ParameterConflict]:
        """Show conflicting settings and all affected downstream processing steps."""
        input_node = input_node or self._input_node
        conflicts = summarize_parameter_conflicts(
            self.parameter_history(input_node=input_node)
        )
        with self.view_dataset(input_node):
            for conflict in conflicts:
                node = self.function_nodes.get(conflict.node)
                if node is not None:
                    conflict.affected_nodes = list(
                        dict.fromkeys(
                            [
                                current.name
                                for current in self.downstream_nodes(
                                    [node], include_start=True
                                )
                                if isinstance(current, FunctionNode)
                            ]
                            + conflict.affected_nodes
                        )
                    )
        return conflicts

    def recordings_needing_update(
        self, input_node: InputNode | None = None
    ) -> list[BIDSPath]:
        """Find stale or unverifiable recordings across the whole dataset."""
        input_node = input_node or self.input_node
        with self.view_dataset(input_node):
            dirty = {
                node.name
                for node in self.downstream_nodes(self.run_starts(input_node), True)
                if isinstance(node, FunctionNode) and node.dirty
            }
        return BackgroundTask.run(
            self,
            stale_recordings,
            title="Finding recordings to update",
            controller=input_node.ct.analysis_copy(),
            nodes=self._history_nodes(input_node=input_node),
            dirty=dirty,
        )

    def set_parameter_policy(self, allow_mixed: bool) -> None:
        """Switch the policy of all datasets.

        Enabling enforcement selects stale recordings, but doesn't start a run.
        """
        self.ct.set("allow_mixed_parameters", allow_mixed)
        for input_node in self.input_nodes:
            input_node.input_widget.show_parameter_policy()
            if not allow_mixed and not input_node.missing_dataset:
                input_node.ct.set_selected_recordings(
                    self.recordings_needing_update(input_node)
                )
        self.ct.flush()
        self._queue_run_controls_refresh()

    def apply_parameters(
        self, recordings: list[BIDSPath], input_node: InputNode | None = None
    ) -> dict[str, list] | None:
        """Apply current parameters to the chosen recordings, but not to groups.

        With nodes for subjects, this includes all recordings of their participants.
        """
        if self.ct.get("allow_mixed_parameters"):
            raise ValueError("Enable parameter enforcement before applying parameters.")
        if not recordings:
            raise ValueError("Select at least one recording to apply parameters.")
        input_node = input_node or self.input_node
        input_node.ct.set_selected_recordings(recordings)
        return self.run_pipeline(input_node, recording_only=True)

    def _can_load_upstream(
        self,
        node: FunctionNode,
        port: Port,
        upstream: FunctionNode,
        recordings: list[BIDSPath],
        history_reports: list[SavedParameterHistory],
    ) -> bool:
        description, _ = node.get_description()
        outputs = [
            cp.name for cp in port.execution_connected_ports if cp.node is upstream
        ]
        if not port.accepted_ports:
            # Each source of a report is read by its own type.
            description["input_ports"][port.name] = outputs
            types = description["source_types"][port.name]
            sources = zip(port.execution_connected_ports, types, strict=True)
            description["input_types"][port.name] = next(
                (names for source, names in sources if source.node is upstream), []
            )
        # These inputs are loaded from the dataset, not derivatives, by codegen.
        if (
            port.name
            in {"raw", "raw_er", "event_id", "info", "anat", "subject", "trans"}
            or len(
                outputs if not port.accepted_ports else port.execution_connected_ports
            )
            != 1
            or upstream.dirty
            or node.ct.deriv_root is None
            or not any(
                cp.node is upstream and cp.name in upstream.saved_outputs()
                for cp in port.execution_connected_ports
            )
            or upstream.get_description()[1] != "file"
            or any(
                ancestor.get_description()[1] in GROUP_LEVELS
                for ancestor in self.upstream_nodes([upstream])
            )
        ):
            return False
        match, fields, _ = CodeGenerator.resolve_read(
            node.ct, node.name, port.name, description
        )
        if match is None or fields is None or not recordings:
            return False
        fields = CodeGenerator.saved_fields(node.ct, fields, upstream.name, outputs[0])
        for recording in recordings:
            path = (
                recording.copy()
                .update(**fields, root=node.ct.deriv_root, check=False)
                .fpath
            )
            report = next(
                (
                    report
                    for report in history_reports
                    if report.path == path and report.item == recording.basename
                ),
                None,
            )
            if (
                report is None
                or report.node != upstream.name
                or not report.exists
                or not report.history_readable
                or report.state == "missing"
            ):
                return False
            if not node.ct.get("allow_mixed_parameters") and report.state != "current":
                return False
        return True

    def _include_required_dependencies(
        self, selected: set[FunctionNode], input_node: InputNode | None = None
    ) -> list[FunctionNode]:
        input_node = input_node or self.input_node
        nodes = self._history_nodes(input_node=input_node)
        recordings = RunItems(
            input_node.ct, [node for node in nodes if node.connected]
        ).recordings
        history_reports = (
            self.parameter_history(recordings, input_node) if recordings else []
        )
        with self.view_dataset(input_node):
            pending = list(selected)
            added = []
            while pending:
                node = pending.pop()
                for port in node.inputs:
                    for connected in port.execution_connected_ports:
                        upstream = connected.node
                        if (
                            isinstance(upstream, FunctionNode)
                            and upstream not in selected
                            and not self._can_load_upstream(
                                node, port, upstream, recordings, history_reports
                            )
                        ):
                            selected.add(upstream)
                            added.append(upstream)
                            pending.append(upstream)
        return added

    def update_changed_nodes(
        self, input_node: InputNode | None = None
    ) -> dict[str, list] | None:
        """Update selected inputs according to their parameter-history policy."""
        input_node = input_node or self.input_node
        changed = self.changed_nodes(input_node)
        if not changed:
            logger.info("No parameter changes pending; no update started.")
            return empty_sequence()
        selected = set(changed)
        self._include_required_dependencies(selected, input_node)
        return self._start_nodes(self.run_starts(input_node), input_node, selected)

    def _runnable_sequence(self, nodes, execution_nodes=None, input_node=None):
        """Return the node sequence, or warn about missing inputs and return None."""
        try:
            return self.get_node_sequence(
                nodes,
                execution_nodes=execution_nodes,
                input_node=input_node,
                only_runnable=True,
            )
        except MissingInputError as error:
            raise_user_attention(str(error), message_type="warning", parent=self)
            return None

    def start_nodes(self, nodes, *, execution_nodes=None):
        """Run the selected nodes and their downstream nodes for their datasets."""
        by_dataset: dict[InputNode, list[BaseNode]] = {}
        for input_node in self.input_nodes or [self.input_node]:
            with self.view_dataset(input_node):
                by_dataset[input_node] = [
                    node
                    for node in nodes
                    if input_node in self.input_nodes_of(node)
                    and self.runs_in_view(node)
                ]
        if len(by_dataset) > 1:
            by_dataset = {
                n: found for n, found in by_dataset.items() if found and n.run_enabled
            }
        joint = self._joint_nodes_after(nodes, execution_nodes)
        if len(by_dataset) == 1 and not joint:
            ((input_node, found),) = by_dataset.items()
            return self._start_nodes(found, input_node, execution_nodes)
        sequences = {
            n: empty_sequence() for n in self.input_nodes if not n.missing_dataset
        }
        for input_node, found in by_dataset.items():
            sequence = self._sequence_from(found, input_node, execution_nodes)
            if sequence is None:
                return None
            sequences[input_node] = sequence
        if joint:
            if reason := self._joint_problem(joint):
                raise_user_attention(reason, message_type="warning", parent=self)
                return None
            view = self.joint_view
            sequence = self._runnable_sequence(joint, set(joint), view)
            if sequence is None:
                return None
            sequences[view] = sequence
        if self._start_sequences(sequences) is None:
            return None
        return {
            level: [node for sequence in sequences.values() for node in sequence[level]]
            for level in empty_sequence()
        }

    def _joint_nodes_after(self, nodes, execution_nodes=None) -> list[FunctionNode]:
        """Return the nodes using datasets together among nodes and those after."""
        if self.joint_view is None:
            return []
        with self.view_dataset(self.joint_view):
            after = self.downstream_nodes(nodes, include_start=True)
        return [
            node
            for node in after
            if self.is_joint(node)
            and (execution_nodes is None or node in execution_nodes)
        ]

    def _joint_problem(self, nodes: list[FunctionNode]) -> str | None:
        """Return why nodes don't run for several datasets together, if so."""
        with self.view_dataset(self.joint_view):
            for node in nodes:
                if reason := self._joint_idle_reason(node):
                    return f"{node.title} doesn't run: {reason}"
        return None

    def _start_nodes(self, nodes, input_node, execution_nodes=None):
        node_sequence = self._sequence_from(nodes, input_node, execution_nodes)
        if node_sequence is None:
            return None
        return self._start_sequence(node_sequence, input_node)

    def _sequence_from(self, nodes, input_node, execution_nodes=None):
        """Return the sequence from nodes, with missing results they depend on."""
        node_sequence = self._runnable_sequence(nodes, execution_nodes, input_node)
        if node_sequence is None:
            return None
        if not self.ct.get("allow_mixed_parameters"):
            selected = {
                self.function_nodes[description["name"]]
                for descriptions in node_sequence.values()
                for description in descriptions
            }
            added = self._include_required_dependencies(selected, input_node)
            if added:
                node_sequence = self._runnable_sequence(
                    [*nodes, *added], selected, input_node
                )
                if node_sequence is None:
                    return None
        return node_sequence

    def _unavailable_inputs(self, nodes, input_node) -> list[str]:
        """Describe inputs of nodes whose data no selected recording has."""
        with self.view_dataset(input_node):
            connected = {
                source.name
                for node in nodes
                for port in node.inputs
                for source in port.execution_connected_ports
                if source.node is input_node
                and source.name in ASSOCIATED_DATA
                and not source.isEnabled()
            }
        if not connected:
            return []
        missing = BackgroundTask.run(
            self,
            missing_associated_data,
            title="Checking connected inputs",
            controller=input_node.ct.analysis_copy(),
            datatypes=list(connected),
        )
        with self.view_dataset(input_node):
            return [
                f"{node.title}: {port.name} ({missing[source.name]})"
                for node in nodes
                for port in node.inputs
                for source in port.execution_connected_ports
                if source.node is input_node and source.name in missing
            ]

    def _start_sequence(self, node_sequence, input_node=None):
        """Run a sequence for one dataset, None if a problem prevents it."""
        input_node = input_node or self.input_node
        return self._start_sequences({input_node: node_sequence}) and node_sequence

    def _start_sequences(
        self, sequences: dict[InputNode | JointView, dict[str, list]]
    ) -> dict[InputNode | JointView, dict[str, list]] | None:
        """Run the sequences of datasets in one run, None if a problem prevents it."""
        if not any(any(sequence.values()) for sequence in sequences.values()):
            logger.info("All selected derivatives are unchanged; nothing to run.")
            return sequences
        executed = {
            input_node: {
                self.function_nodes[description["name"]]
                for descriptions in sequence.values()
                for description in descriptions
            }
            for input_node, sequence in sequences.items()
        }
        for input_node, nodes in executed.items():
            if nodes and (problem := self._start_problem(nodes, input_node)):
                raise_user_attention(problem, message_type="warning", parent=self)
                return None
        revisions = {
            input_node: {node: self._dirty_revisions.get(node, 0) for node in nodes}
            for input_node, nodes in executed.items()
        }
        (first, sequence), *others = sequences.items()
        if others:
            others = dict(others)
            joint = others.pop(self.joint_view, None)
            process = self.run_sequence(sequence, first, others, joint)
        else:
            process = self.run_sequence(sequence, first)
        if process is not None and hasattr(process, "allFinished"):
            self._set_run_active(self.uses_datasets)
            process.allFinished.connect(partial(self._run_finished, revisions))
        return sequences

    def _run_finished(self, revisions, exit_code, exit_status) -> None:
        """Offer the next run and clear rerun indicators after a successful one."""
        self._set_run_active(False)
        if exit_code == 0 and exit_status == QProcess.ExitStatus.NormalExit:
            for input_node, node_revisions in revisions.items():
                self._mark_sequence_clean(node_revisions, input_node)

    def _set_run_active(self, active: bool) -> None:
        """Disable all buttons starting a run during one with several datasets."""
        if active == self.run_active:
            return
        self.run_active = active
        for input_node in self.input_nodes:
            input_node.update_run_buttons()
            self.enable_start_buttons(input_node.run_enabled, input_node)

    def _start_problem(self, nodes, input_node) -> str | None:
        """Return why nodes can't run for a dataset, None if they can."""
        ct = input_node.ct
        if isinstance(input_node, JointView):
            unsaved = self._unsaved_inputs(nodes)
            if unsaved:
                return (
                    "Nodes using several datasets together read the results of each "
                    "dataset from files. Save these outputs first:\n"
                    + "\n".join(sorted(unsaved))
                )
        elif unavailable := self._unavailable_inputs(nodes, input_node):
            return (
                "These inputs are connected to data that none of the selected "
                "recordings has. Add the data or connect another input:\n"
                + "\n".join(sorted(unavailable))
            )
        with self.view_dataset(input_node):
            conflicts = nodes & set(self.node_routes()[1])
            conditions = self.group_conditions(nodes)
        if conflicts:
            return (
                f"The inputs of {', '.join(sorted(n.name for n in conflicts))} come "
                "from different routes. Connect inputs of a node to the same "
                "routes, or combine routes in a node first."
            )
        groups = ct.selected_groups()
        for node, names in conditions.items():
            for group, members in groups.items():
                lacking = [r.basename for r in ct.without_conditions(names, members)]
                if not lacking:
                    continue
                shown = ", ".join(lacking[:3])
                if len(lacking) > 3:
                    shown += f" and {len(lacking) - 3} more"
                return (
                    f"In the group {group}, {shown} have none of the conditions "
                    f"{', '.join(names)} of {node.title}. Each member of a group "
                    "needs at least one of them. Define them for these recordings "
                    "in BIDS > Events and conditions, or remove the recordings "
                    "from the group."
                )
        return None

    def _unsaved_inputs(self, nodes) -> set[str]:
        """Return the results of datasets that joint nodes need but aren't saved."""
        with self.view_dataset(self.joint_view):
            return {
                f"{source.node.title}: {source.name}"
                for node in nodes
                for port in node.inputs
                for source, keys in self.joint_sources(port).items()
                if keys is not None
                and isinstance(source.node, FunctionNode)
                and source.name not in source.node.saved_outputs()
                and not CodeGenerator.is_figures(self.ct, source.node.name, source.name)
            }

    def _mark_sequence_clean(self, node_revisions, input_node=None):
        """Clear rerun indicators for nodes that completed successfully."""
        for node, revision in node_revisions.items():
            if (
                self.nodes.get(node.id) is not node
                or self._dirty_revisions.get(node, 0) != revision
            ):
                continue
            with self.view_dataset(input_node):
                node.dirty = False
            # It can still have to run for another dataset.
            if isinstance(node, FunctionNode) and not node.dirty:
                for parameter_name in node.parameter_frames:
                    node.set_parameter_dirty(parameter_name, False)
        self._queue_run_controls_refresh()

    ####################################################################################
    # Frontend
    ####################################################################################
    def _set_viewer_zoom(self, value, sensitivity=None, pos=None):
        """Set the zoom level.

        Parameters
        ----------
        value : float
            Zoom factor.
        sensitivity : float, optional
            Zoom sensitivity.
        pos : QPoint, optional
            Mapped position for zoom center.
        """
        if pos:
            pos = self.mapToScene(pos)
        if sensitivity is None:
            scale = 1.001**value
            self.scale(scale, scale, pos)
            return

        if value == 0.0:
            return

        scale = (0.9 + sensitivity) if value < 0.0 else (1.1 - sensitivity)
        zoom = self.get_zoom()
        if defaults["viewer"]["zoom_min"] >= zoom and scale == 0.9:
            return
        if defaults["viewer"]["zoom_max"] <= zoom and scale == 1.1:
            return
        self.scale(scale, scale, pos)

    def _set_viewer_pan(self, pos_x, pos_y):
        """Set the viewer in panning mode.

        Parameters
        ----------
        pos_x : float
            X position offset.
        pos_y : float
            Y position offset.
        """
        self._scene_range.adjust(pos_x, pos_y, pos_x, pos_y)
        self._update_scene()

    def scale(self, sx, sy, pos=None):
        """Scale the viewer.

        Parameters
        ----------
        sx : float
            X scale factor.
        sy : float
            Y scale factor.
        pos : QPointF, optional
            Center position for scaling.
        """
        scale = [sx, sx]
        center = pos or self._scene_range.center()
        w = self._scene_range.width() / scale[0]
        h = self._scene_range.height() / scale[1]
        self._scene_range = QRectF(
            center.x() - (center.x() - self._scene_range.left()) / scale[0],
            center.y() - (center.y() - self._scene_range.top()) / scale[1],
            w,
            h,
        )
        self._update_scene()

    def _update_scene(self):
        """Redraw the scene.

        Notes
        -----
        This method updates the scene rectangle and fits the view.
        """
        self.setSceneRect(self._scene_range)
        self.fitInView(self._scene_range, Qt.AspectRatioMode.KeepAspectRatio)

        # Update debug coordinate system (grid + axes)
        if debug_mode():
            self._update_coord_axes()
            self._set_grid_visible(True)
        else:
            self._set_grid_visible(False)

    def _combined_rect(self, nodes):
        """Return a QRectF with the combined size of the provided node items.

        Parameters
        ----------
        nodes : list of AbstractNodeItem
            List of node graphics items.

        Returns
        -------
        QRectF
            Combined bounding rectangle.
        """
        rect = QRectF()
        for node in nodes:
            rect = rect | node.sceneBoundingRect()
        # Add padding
        rect.setX(rect.x() - 20)
        rect.setY(rect.y() - 20)
        rect.setWidth(rect.width() + 20)
        rect.setHeight(rect.height() + 20)

        return rect

    def _items_near(self, pos, width=20, height=20):
        """Return the node graph items around the specified position.

        Parameters
        ----------
        pos : QPointF
            Scene position.
        width : int, optional
            Distance searched to the left and right, by default 20.
        height : int, optional
            Distance searched above and below, by default 20.

        Returns
        -------
        list
            Graphics items from the scene within the specified area.
        """
        rect = QRectF(pos.x() - width, pos.y() - height, 2 * width, 2 * height)
        items = []
        excl = [self._LIVE_PIPE, self._SLICER_PIPE]
        # exclude debug helpers from hit-tests
        if hasattr(self, "_coord_grid"):
            excl.append(self._coord_grid)
        if hasattr(self, "_coord_axes"):
            excl.append(self._coord_axes)
        if hasattr(self, "_debug_path"):
            excl.append(self._debug_path)
        for item in self.scene().items(rect):
            if item in excl:
                continue
            items.append(item)
        return items

    # Reimplement events
    def resizeEvent(self, event):
        w, h = self.size().width(), self.size().height()
        if 0 in [w, h]:
            self.resize(self._last_size)
        # Fit the same part of the scene. Zooming in addition would add up, since
        # the canvas is also resized when the status bar changes its height.
        self._update_scene()
        self._last_size = self.size()
        super().resizeEvent(event)

    def contextMenuEvent(self, event):
        if self._rmb_dragged:
            self._rmb_dragged = False
            event.accept()
            return
        port = self._port_at_view_pos(event.pos())
        if port is not None:
            self._show_port_context_menu(port, event)
            event.accept()
            return
        # On macOS trackpads, context-menu gestures may not deliver a matching
        # right-button release to the view, so clear stale RMB state here.
        self.RMB_state = False

        pos = event.pos()
        menu = QMenu(self)

        def add_action(icon_name, text, slot, enabled=True):
            action = QAction(icon(icon_name), text, menu)
            action.triggered.connect(lambda: slot())
            action.setEnabled(enabled)
            menu.addAction(action)

        add_action(
            "add",
            "Add node...",
            lambda: self.open_node_picker(self.viewport().mapToGlobal(pos)),
        )
        for name in self._builtin_nodes():
            add_action(
                BUILTIN_ICONS[name],
                BUILTIN_NODES[name],
                partial(self.add_function_node, name, pos=self.mapToScene(pos)),
            )
        menu.addSeparator()
        add_action(
            "console",
            "Open Python console",
            lambda: self.open_data_console(input_node=self.selected_input_node()),
        )
        items = self._items_near(self.mapToScene(pos), 1, 1)
        node = next((item for item in items if self.isnode(item)), None)
        if node is not None:
            add_action("rename", "Rename node...", partial(self.rename_node, node))
        if self.selected_nodes():
            add_action(
                "start",
                "Start selected nodes",
                lambda: self.start_nodes(self.selected_nodes()),
                any(
                    input_node.run_enabled
                    for node in self.selected_nodes()
                    for input_node in self.input_nodes_of(node)
                ),
            )
        menu.addSeparator()
        add_action(
            "bids_root",
            "Add dataset...",
            lambda: self.add_dataset(pos=self.mapToScene(pos)),
            self.graph_loaded,
        )
        add_action("auto_layout", "&Auto-Layout Nodes", self.auto_layout_nodes)
        menu.exec(event.globalPos())
        event.accept()

    def _builtin_nodes(self) -> list[str]:
        """Return the built-in nodes to offer first, unless a plugin replaces them."""
        return [
            name
            for name in BUILTIN_NODES
            if self.ct.function_meta.get(name, {}).get("builtin")
        ]

    def open_node_picker(
        self, pos: QPoint, port: Port | None = None, scene_pos: QPointF | None = None
    ) -> NodePicker:
        """Open a popup to add a node, connected to ``port`` if it is given.

        Parameters
        ----------
        pos : QPoint
            The global position to open it at.
        port : Port | None
            Offer only nodes which can be connected to this port.
        scene_pos : QPointF | None
            Where to add the node. By default, next to the node of ``port`` or else
            at ``pos``.
        """
        ct = self.ct
        builtin = self._builtin_nodes()
        views, console, data = [], None, None
        if port is None:
            entries = node_entries(ct)
            console = "Open the Python console"
            if scene_pos is None:
                scene_pos = self.mapToScene(self.viewport().mapFromGlobal(pos))
            if PLOT_NODE in builtin:
                views = view_entries(ct)
        else:
            data = port.name
            args = port.name, port.port_meta(), port.port_type
            functions = ct.get_matching_functions(*args)
            entries = mark_general(node_entries(ct, functions), ct, *args)
            if port.port_type == "out":
                kind = None if port.type_open else port.plot_type()
                if PLOT_NODE in builtin and kind is not None:
                    views = view_entries(ct, kind)
                # The code gets the data of the port as an input.
                fitting = {*functions, CODE_NODE}
                if views or port.type_open:
                    fitting.add(PLOT_NODE)
                builtin = [name for name in builtin if name in fitting]
            else:
                builtin = [name for name in builtin if name in functions]
            if self._console_sources(port):
                console = f"Load {port.name} in the Python console"
        picker = NodePicker(ct, entries, builtin, views, data, console, self)
        picker.chosen.connect(partial(self._add_picked_node, port, scene_pos))
        picker.console_requested.connect(partial(self.open_data_console, port))
        picker.open_at(pos)
        return picker

    def _add_picked_node(
        self, port: Port | None, pos: QPointF | None, entry: NodeEntry
    ) -> None:
        """Add the node of an entry of the node picker."""
        with gui_error():
            count_use(entry.function)
            connected = None
            if port is not None:
                port_type = "in" if port.port_type == "out" else "out"
                connected = {port.name: {"type": port_type, "port_to": port}}
            if entry.function == CODE_NODE and port is not None:
                self._add_code_node(port, pos)
                return
            kwargs = {} if entry.view is None else {"view": entry.view}
            self.add_function_node(
                entry.function, pos=pos, connected=connected, **kwargs
            )

    def _add_code_node(self, port: Port, pos: QPointF | None) -> None:
        """Add a code node using the data of an output or providing that of an input."""
        name = node_identifier(port.name)
        node = self.add_function_node(CODE_NODE, pos=pos)
        if port.port_type == "out":
            code = f"data = {name}\n"
        else:
            code = f"{name} = None\n"
        node.parameter_guis[CODE].value = code
        node.update_ports()
        ports = node.inputs if port.port_type == "out" else node.outputs
        output, input_ = (
            (port, ports[0]) if port.port_type == "out" else (ports[0], port)
        )
        if pos is None:
            gap = self.default_x_distance
            rect, target = node.boundingRect(), port.node.sceneBoundingRect()
            x = (
                target.right() + gap - rect.left()
                if port.port_type == "out"
                else target.left() - gap - rect.right()
            )
            node.setPos(QPointF(x, target.top()))
            self._adjust_node(node, direction="y")
        if self._validate_execution_connection(output, input_, ports[0]):
            ports[0].connect_to(port)

    def _port_at_view_pos(self, pos: QPoint, tolerance: int = 8) -> Port | None:
        """Return the top-most port under a view position."""
        scene_pos = self.mapToScene(pos)
        for item in self._items_near(scene_pos, tolerance, tolerance):
            port = self._port_from_item(item)
            if port is not None:
                return port
        return None

    def _show_port_context_menu(self, port: Port, event) -> None:
        """Offer the nodes fitting a port and to load its data in the console."""
        if not port.isEnabled():
            raise_user_attention(
                port.toolTip() or "This output is unavailable.", message_type="info"
            )
            event.accept()
            return
        self.open_node_picker(event.globalPos(), port)
        self.RMB_state = False
        event.accept()

    def mouseDoubleClickEvent(self, event):
        """Add a node on the empty canvas, else also start a drag.

        The drag starts with the second of two quick presses.
        """
        if (
            event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and not self.connecting
            and not self._items_near(self.mapToScene(event.pos()), 3, 3)
        ):
            self.open_node_picker(event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.LMB_state = True
            self._reset_drag(self.mapToScene(event.pos()))
        super().mouseDoubleClickEvent(event)

    def _reset_drag(self, scene_pos: QPointF) -> None:
        """Start a new drag, also if the end of the last one was missed.

        E.g. a window opening during a drag can take the release of the button.
        """
        self._finish_node_move()
        self._rubber_band_active = False
        self._rubber_band.hide()
        grabber = self.scene().mouseGrabberItem()
        if grabber is not None and self.isnode(grabber):
            grabber.ungrabMouse()
        self._press_scene_pos = scene_pos
        self._press_node_positions = {n: n.pos() for n in self.nodes.values()}

    @property
    def connecting(self) -> bool:
        """Whether a connection is being drawn from a port."""
        return self._LIVE_PIPE.isVisible()

    def drag_nodes(self, node: BaseNode, scene_pos: QPointF) -> None:
        """Move *node* and the selected nodes with the mouse, but not over others."""
        if node not in self._press_node_positions or self.connecting:
            return
        if not self._nodes_moving:
            # A click with a slightly moving mouse is no drag.
            moved = self.mapFromScene(scene_pos) - self.mapFromScene(
                self._press_scene_pos
            )
            if moved.manhattanLength() < QApplication.startDragDistance():
                return
            # Pipes are re-routed once the drag ends (see _finish_node_move).
            self._nodes_moving = True
            self._dragged_nodes = list(dict.fromkeys([*self.selected_nodes(), node]))
        offset = self._press_node_positions[node] + scene_pos - self._press_scene_pos
        offset -= node.pos()
        dx, dy = self._free_move(self._dragged_nodes, offset.x(), offset.y())
        for dragged in self._dragged_nodes:
            dragged.moveBy(dx, dy)

    @staticmethod
    def _node_rects(nodes) -> list[tuple[float, float, float, float]]:
        """Return the edges of the visible *nodes* in the scene."""
        return [n.sceneBoundingRect().getCoords() for n in nodes if n.isVisible()]

    def make_room(self, node) -> None:
        """Move the nodes away which *node* covers after it grew."""
        nodes = [n for n in self.nodes.values() if n.isVisible()]
        if node not in nodes:
            return
        rects = dict(zip(nodes, self._node_rects(nodes), strict=True))
        for other, shift in make_room(rects, node, defaults["nodes"]["gap"]).items():
            other.moveBy(*shift)
        self.schedule_pipe_redraw()

    def _free_move(self, nodes, dx: float, dy: float) -> tuple[float, float]:
        """Return how far *nodes* can move together without covering others."""
        others = [node for node in self.nodes.values() if node not in nodes]
        return free_move(
            self._node_rects(nodes),
            self._node_rects(others),
            dx,
            dy,
            defaults["nodes"]["gap"],
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.LMB_state = True
            self._reset_drag(self.mapToScene(event.pos()))
        elif event.button() == Qt.MouseButton.RightButton:
            self.RMB_state = True
            self._rmb_dragged = False
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.MMB_state = True

        self._origin_pos = event.pos()
        self._previous_pos = event.pos()
        self._prev_selection_nodes, self._prev_selection_pipes = self.selected_items()

        # cursor pos.
        map_pos = self.mapToScene(event.pos())

        # debug path
        if debug_mode() and self.LMB_state:
            path = self._debug_path.path()
            path.moveTo(map_pos)
            self._debug_path.setPath(path)

        # pipe slicer enabled.
        if self.LMB_state and event.modifiers() == (
            Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            self._SLICER_PIPE.draw_path(map_pos, map_pos)
            self._SLICER_PIPE.setVisible(True)
            return

        # pan mode.
        if event.modifiers() == Qt.KeyboardModifier.AltModifier:
            return

        items = self._items_near(map_pos, 5, 5)
        nodes = [i for i in items if self.isnode(i)]

        if len(nodes) > 0:
            self.MMB_state = False

        # show selection marquee.
        if self.LMB_state and not items:
            rect = QRect(self._previous_pos, QSize())
            rect = rect.normalized()
            map_rect = self.mapToScene(rect).boundingRect()
            self.scene().update(map_rect)
            self._rubber_band.setGeometry(rect)
            self._rubber_band_active = True

        super().mousePressEvent(event)

    def _finish_node_move(self):
        """Snap nodes and re-route pipes after nodes were dragged."""
        positions, self._press_node_positions = self._press_node_positions, {}
        self._dragged_nodes = []
        if not self._nodes_moving:
            return
        self._nodes_moving = False
        moved = [node for node, pos in positions.items() if node.pos() != pos]
        if moved:
            if self.snap_nodes:
                self._snap(moved)
            self.schedule_pipe_redraw()
            self.MovedNodes.emit(
                {node: [positions[node].x(), positions[node].y()] for node in moved}
            )

    def _snap(self, nodes) -> None:
        """Move dropped *nodes* together onto the grid or to straight pipes."""
        moved = set(nodes)
        heights = []
        for node in moved:
            for port in node.inputs + node.outputs:
                if not port.isVisible():
                    continue
                for other in port.connected_ports:
                    if other.node not in moved and other.isVisible():
                        heights.append((_port_height(port), _port_height(other)))
        anchor = min(nodes, key=lambda node: (node.pos().x(), node.pos().y()))
        grid = self.scene().grid_size
        dx, dy = snap_offset(
            (anchor.pos().x(), anchor.pos().y()), heights, grid, grid / 2
        )
        for move in ((dx, dy), (dx, 0.0), (0.0, dy)):
            # Only snap to places which are free.
            if self._free_move(nodes, *move) == move:
                for node in moved:
                    node.moveBy(*move)
                break

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.LMB_state = False
            self._finish_node_move()
        elif event.button() == Qt.MouseButton.RightButton:
            self.RMB_state = False
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.MMB_state = False

        # hide pipe slicer.
        if self._SLICER_PIPE.isVisible():
            for i in self.scene().items(self._SLICER_PIPE.path()):
                if (
                    self.ispipe(i)
                    and i != self._LIVE_PIPE
                    and i.input_port is not None
                    and i.output_port is not None
                ):
                    i.input_port.disconnect_from(i.output_port)
            p = QPointF(0.0, 0.0)
            self._SLICER_PIPE.draw_path(p, p)
            self._SLICER_PIPE.setVisible(False)

        # hide selection marquee
        if self._rubber_band_active:
            self._rubber_band_active = False
            if self._rubber_band.isVisible():
                rect = self._rubber_band.rect()
                map_rect = self.mapToScene(rect).boundingRect()
                self._rubber_band.hide()
                self.scene().update(map_rect)
                return

        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        # Keep internal mouse-button state aligned with the currently pressed
        # buttons to avoid stale state when native context menus steal release events.
        buttons = event.buttons()
        self.LMB_state = bool(buttons & Qt.MouseButton.LeftButton)
        self.RMB_state = bool(buttons & Qt.MouseButton.RightButton)
        self.MMB_state = bool(buttons & Qt.MouseButton.MiddleButton)
        if not self.LMB_state:
            self._finish_node_move()

        alt_modifier = event.modifiers() == Qt.KeyboardModifier.AltModifier
        origin_pos = self._origin_pos or event.pos()
        if debug_mode() and self.LMB_state:
            # Debug mouse
            to_pos = self.mapToScene(event.pos())
            path = self._debug_path.path()
            path.lineTo(to_pos)
            self._debug_path.setPath(path)

        # Draw slicer
        if self.LMB_state and event.modifiers() == (
            Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            if self._SLICER_PIPE.isVisible():
                p1 = self._SLICER_PIPE.path().pointAtPercent(0)
                p2 = self.mapToScene(self._previous_pos)
                self._SLICER_PIPE.draw_path(p1, p2)
                self._SLICER_PIPE.show()
            self._previous_pos = event.pos()
            super().mouseMoveEvent(event)
            return

        # Pan view
        if (
            self.MMB_state
            or (self.LMB_state and alt_modifier and not self._LIVE_PIPE.isVisible())
            or self.RMB_state
        ):
            if self.RMB_state:
                drag_distance = QApplication.startDragDistance()
                moved_distance = abs(event.pos().x() - origin_pos.x()) + abs(
                    event.pos().y() - origin_pos.y()
                )
                if moved_distance >= drag_distance:
                    self._rmb_dragged = True
            previous_pos = self.mapToScene(self._previous_pos)
            current_pos = self.mapToScene(event.pos())
            delta = previous_pos - current_pos
            self._set_viewer_pan(delta.x(), delta.y())

        if self.LMB_state and self._rubber_band_active:
            rect = QRect(origin_pos, event.pos()).normalized()
            # if the rubber band is too small, do not show it.
            if max(rect.width(), rect.height()) > 5:
                if not self._rubber_band.isVisible():
                    self._rubber_band.show()
                map_rect = self.mapToScene(rect).boundingRect()
                path = QPainterPath()
                path.addRect(map_rect)
                self._rubber_band.setGeometry(rect)
                self.scene().setSelectionArea(
                    path, mode=Qt.ItemSelectionMode.IntersectsItemShape
                )
                self.scene().update(map_rect)

        self._previous_pos = event.pos()
        super().mouseMoveEvent(event)

    def _scroll_area_at(self, event):
        """Return the scrollable area in a node under the wheel and its position.

        Only areas that can scroll in the wheel's direction count, so the
        viewer still zooms over everything else.
        """
        item = self.itemAt(event.position().toPoint())
        if not isinstance(item, QGraphicsProxyWidget) or item.widget() is None:
            return None, None
        top = item.widget()
        pos = item.mapFromScene(self.mapToScene(event.position().toPoint())).toPoint()
        delta = event.angleDelta()
        vertical = abs(delta.y()) >= abs(delta.x())
        widget = top.childAt(pos) or top
        while widget is not None:
            if isinstance(widget, QAbstractScrollArea):
                bar = (
                    widget.verticalScrollBar()
                    if vertical
                    else widget.horizontalScrollBar()
                )
                if bar.maximum() > bar.minimum():
                    viewport = widget.viewport()
                    return viewport, QPointF(viewport.mapFrom(top, pos))
            if widget is top:
                break
            widget = widget.parentWidget()
        return None, None

    def wheelEvent(self, event):
        viewport, pos = self._scroll_area_at(event)
        if viewport is not None:
            # Scroll the area under the cursor instead of zooming. The event
            # goes to the area directly, so the viewer never pans at its ends.
            QApplication.sendEvent(
                viewport,
                QWheelEvent(
                    pos,
                    event.globalPosition(),
                    event.pixelDelta(),
                    event.angleDelta(),
                    event.buttons(),
                    event.modifiers(),
                    event.phase(),
                    event.inverted(),
                    event.source(),
                ),
            )
            event.accept()
            return
        delta = event.angleDelta().y() or event.angleDelta().x()
        self._set_viewer_zoom(delta, pos=event.position().toPoint())

    def dropEvent(self, event):
        pos = self.mapToScene(event.pos())
        # enforce copy action for external drops
        event.setDropAction(Qt.DropAction.CopyAction)
        mime = event.mimeData()
        self.DataDropped.emit(mime, QPointF(pos.x(), pos.y()))
        event.accept()

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        # Checked once per drag, since recording paths are checked on disk.
        self._accepts_drop = bool(
            is_function_import_mime(mime) or recording_mime_paths(mime)
        )
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if self._accepts_drop:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        event.ignore()

    def embedded_focus_widget(self):
        """Return the enabled widget focused inside a node, if any."""
        scene = self.scene()
        item = scene.focusItem() if scene is not None else None
        if not isinstance(item, QGraphicsProxyWidget) or item.widget() is None:
            return None
        widget = item.widget().focusWidget()
        if widget is not None and widget.isEnabled() and widget.hasFocus():
            return widget
        return None

    def pan_with_key(self, key, modifiers) -> bool:
        """Pan with an arrow key; Shift pans further. Return whether it panned."""
        direction = ARROW_KEY_DIRECTIONS.get(key)
        modifiers &= ~Qt.KeyboardModifier.KeypadModifier
        if direction is None or modifiers not in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.ShiftModifier,
        ):
            return False
        step = 200 if modifiers == Qt.KeyboardModifier.ShiftModifier else 50
        self.pan_view(direction[0] * step, direction[1] * step)
        return True

    def event(self, event):
        """Open the node picker with Tab, unless a widget in a node is focused.

        The scene would use Tab to focus the widgets of the nodes.
        """
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Tab
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and not self.connecting
            and self.embedded_focus_widget() is None
        ):
            pos = QCursor.pos()
            if not self.viewport().rect().contains(self.viewport().mapFromGlobal(pos)):
                pos = self.viewport().mapToGlobal(self.viewport().rect().center())
            self.open_node_picker(pos)
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        # Editors embedded in nodes need Backspace, Delete and arrow keys.
        if self.embedded_focus_widget() is not None:
            super().keyPressEvent(event)
            return

        if self.pan_with_key(event.key(), event.modifiers()):
            event.accept()
            return

        if event.key() in [Qt.Key.Key_Delete, Qt.Key.Key_Backspace]:
            # delete selected nodes and pipes
            for node in self.selected_nodes():
                self.remove_node(node, refresh=False)
            self._queue_run_controls_refresh()
            for pipe in self.selected_pipes():
                if pipe.input_port is not None and pipe.output_port is not None:
                    pipe.input_port.disconnect_from(pipe.output_port)
            return

        if event.key() == Qt.Key.Key_F2 and len(self.selected_nodes()) == 1:
            self.rename_node(self.selected_nodes()[0])
            return

        if self._LIVE_PIPE.isVisible():
            super().keyPressEvent(event)
            return

        # show cursor text
        overlay_text = None
        self._cursor_text.setVisible(False)

        if (
            event.modifiers()
            == Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            overlay_text = "\n    ALT + SHIFT:\n    Pipe Slicer Enabled"
        if overlay_text:
            self._cursor_text.setPlainText(overlay_text)
            self._cursor_text.setPos(self.mapToScene(self._previous_pos))
            self._cursor_text.setVisible(True)

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        # hide and reset cursor text.
        self._cursor_text.setPlainText("")
        self._cursor_text.setVisible(False)

        super().keyReleaseEvent(event)

    ####################################################################################
    # Scene Events
    ####################################################################################

    def sceneMouseMoveEvent(self, event):
        """Handle mouse move event for the scene.

        This method redraws the live connection pipe during node connections.

        Parameters
        ----------
        event : QtWidgets.QGraphicsSceneMouseEvent
            The event handler from the QtWidgets.QGraphicsScene.
        """
        if not self._LIVE_PIPE.isVisible():
            return
        if not self._start_port:
            return

        pos = event.scenePos()
        pointer_color = None
        for item in self.scene().items(pos):
            item = self._port_from_item(item)
            if item is None:
                continue

            x = item.boundingRect().width() / 2
            y = item.boundingRect().height() / 2
            pos = item.scenePos()
            pos.setX(pos.x() + x)
            pos.setY(pos.y() + y)
            if item == self._start_port:
                break
            if self._ports_can_connect(self._start_port, item):
                pointer_color = theme_color("success")
            else:
                pointer_color = theme_color("danger")
            break

        self._LIVE_PIPE.draw_path(self._start_port, cursor_pos=pos, color=pointer_color)

    def sceneMousePressEvent(self, event):
        """Handle mouse press event for the scene.

        This method takes priority over viewer events and detects selected
        pipes to start connections.

        Parameters
        ----------
        event : QtWidgets.QGraphicsScenePressEvent
            The event handler from the QtWidgets.QGraphicsScene.
        """
        # pipe slicer enabled.
        if event.modifiers() == (
            Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            return

        # viewer pan mode.
        if event.modifiers() == Qt.KeyboardModifier.AltModifier:
            return

        if self._LIVE_PIPE.isVisible():
            self.apply_live_connection(event)
            return

        pos = event.scenePos()
        items = self._items_near(pos, 3, 3)

        # filter from the selection stack in the following order
        # "node, port, pipe" this is to avoid selecting items under items.
        node, port, pipe = None, None, None
        for item in items:
            if self.isnode(item):
                node = item
            elif self.isport(item):
                port = item
            elif self.ispipe(item):
                pipe = item
            if any([node, port, pipe]):
                break

        if port:
            # Right-click opens the port menu and the middle button pans.
            if event.button() in (
                Qt.MouseButton.RightButton,
                Qt.MouseButton.MiddleButton,
            ):
                return
            if not port.multi_connection and len(port.connected_ports) > 0:
                # ToDo: Might cause problems with multi-connections
                self._detached_port = port.connected_ports[0]
            self.start_live_connection(port)
            if not port.multi_connection:
                [p.delete() for p in port.connected_pipes.values()]
            return

        if pipe:
            # Just let Qt handle pipe selection via super().mousePressEvent()
            # in NodeScene. Deletion is handled by the Del key.
            return

    def sceneMouseReleaseEvent(self, event):
        """Handle mouse release event for the scene.

        Parameters
        ----------
        event : QtWidgets.QGraphicsSceneMouseEvent
            The event handler from the QtWidgets.QGraphicsScene.
        """
        if event.button() != Qt.MouseButton.MiddleButton:
            self.apply_live_connection(event)

    def apply_live_connection(self, event):
        """Apply live connection for mouse press/release events.

        This method verifies the live connection pipe, makes a connection
        pipe if valid, and emits the "connection changed" signal.

        Parameters
        ----------
        event : QtWidgets.QGraphicsSceneMouseEvent
            The event handler from the QtWidgets.QGraphicsScene.
        """
        if not self._LIVE_PIPE.isVisible():
            return
        start_port = self._start_port
        if start_port is None:
            self.end_live_connection()
            return
        origin_pos = self._origin_pos or self._previous_pos

        start_port.hovered = False

        # find the end port with tolerance and parent traversal so dropping
        # on labels/children still resolves to the parent port.
        end_port = None
        for item in self.scene().items(event.scenePos()):
            candidate = self._port_from_item(item)
            if candidate is not None:
                end_port = candidate
                break

        if end_port is None:
            for item in self._items_near(event.scenePos(), 12, 12):
                candidate = self._port_from_item(item)
                if candidate is not None:
                    end_port = candidate
                    break

        # if port disconnected from existing pipe.
        if end_port is None:
            if self._detached_port and not self._LIVE_PIPE.shift_selected:
                dist = math.hypot(
                    self._previous_pos.x() - origin_pos.x(),
                    self._previous_pos.y() - origin_pos.y(),
                )
                if dist <= 2.0:  # cursor pos threshold.
                    self._restore_detached_connection(start_port)
                else:
                    start_port.disconnect_from(self._detached_port)

            detached, self._detached_port = self._detached_port, None
            self.end_live_connection()
            if detached is None and self._dropped_on_canvas(event, start_port):
                self.open_node_picker(event.screenPos(), start_port, event.scenePos())
            return

        else:
            if start_port is end_port:
                return

        # Normalize connection direction so compatibility is evaluated
        # consistently as output -> input, independent of gesture direction.
        if start_port.port_type == "out":
            output_port = start_port
            input_port = end_port
        else:
            output_port = end_port
            input_port = start_port

        # constrain check
        compatible = self._ports_can_connect(start_port, end_port, verbose=True)

        # restore connection if ports are not compatible or the flow is ambiguous
        if not compatible or not self._validate_execution_connection(
            output_port, input_port, start_port
        ):
            self._restore_detached_connection(start_port)
            self.end_live_connection()
            return

        # end connection if starting port is already connected.
        if output_port.multi_connection and output_port.connected(input_port):
            self._detached_port = None
            self.end_live_connection()
            logger.debug("Target Port is already connected.")
            return

        # disconnect target port from its connections if not multi connection.
        if not end_port.multi_connection and len(end_port.connected_ports) > 0:
            end_port.clear_connections()

        # Connect from detached port if available.
        if self._detached_port:
            start_port.disconnect_from(self._detached_port)

        # Make connection
        output_port.connect_to(input_port)

        self._detached_port = None
        self.end_live_connection()

    def _restore_detached_connection(self, start_port: Port) -> None:
        """Redraw the connection whose pipe was removed when dragging started."""
        if self._detached_port is None:
            return
        # The ports are still connected, only the pipe was deleted on press.
        if start_port.connected(self._detached_port):
            start_port.disconnect_from(self._detached_port)
        start_port.connect_to(self._detached_port)
        self._detached_port = None

    @staticmethod
    def _closes_cycle(inputs, source, target) -> bool:
        """Return whether *source* is downstream of *target* in *inputs*."""
        downstream = {}
        for input_port, outputs in inputs.items():
            for output in outputs:
                downstream.setdefault(output.node, set()).add(input_port.node)
        seen, pending = set(), [target]
        while pending:
            node = pending.pop()
            if node is source:
                return True
            if node not in seen:
                seen.add(node)
                pending.extend(downstream.get(node, ()))
        return False

    def _validate_execution_connection(
        self, output_port: Port, input_port: Port, start_port: Port
    ) -> bool:
        """Warn and return False if the connection makes the data flow invalid.

        Connections must not form a cycle, outputs converging on an input must
        have the same data type, unless it accepts any, and the inputs of a node must not come from
        different routes. Reports need the output ``figures`` of plot nodes, as they
        can't show each figure passed on by another output.
        """
        source, target = output_port.node, input_port.node
        if (
            isinstance(source, FunctionNode)
            and isinstance(target, FunctionNode)
            and self.ct.get_function_meta(target.name).get("report")
            and output_port.name
            in figure_outputs(source.name, self.ct.get_function_meta(source.name))
        ):
            raise_user_attention(
                f"Connect the output {FIGURES} of {source.name} to the report instead "
                f"of {output_port.name}. It works for all kinds of plots.",
                message_type="info",
                parent=self,
            )
            return False
        inputs = self._connected_inputs()
        if (detached := self._detached_port) is not None:
            old_output, old_input = (
                (start_port, detached)
                if start_port.port_type == "out"
                else (detached, start_port)
            )
            if old_output in inputs.get(old_input, []):
                inputs[old_input].remove(old_output)
        if not input_port.multi_connection:
            inputs[input_port] = []
        if not output_port.multi_connection:
            for sources in inputs.values():
                if output_port in sources:
                    sources.remove(output_port)
        if output_port not in inputs[input_port]:
            inputs[input_port].append(output_port)
        if isinstance(target, PlotNode) and input_port.name == DATA:
            datatypes = {
                target.type_of(port) or port.name for port in inputs[input_port]
            }
        else:
            datatypes = {self._datatype(port) for port in inputs[input_port]} - {ANY}
            if len({port.name for port in inputs[input_port]}) == 1:
                datatypes = set()
        message = None
        if self._closes_cycle(inputs, output_port.node, input_port.node):
            message = (
                f"Connecting {output_port.node.title} to {input_port.node.title} "
                "would form a cycle, which can't run."
            )
        elif len(datatypes) > 1 and input_port.accepted_ports:
            message = (
                f"Only outputs of the same data type can converge on the input "
                f"{input_port.name} of {input_port.node.title}, not "
                f"{', '.join(sorted(datatypes))}."
            )
        else:
            conflicts = set(self.node_routes(inputs)[1])
            new = conflicts - set(self.node_routes()[1])
            if new:
                message = (
                    f"The inputs of {', '.join(sorted(n.name for n in new))} would "
                    "come from different routes. Connect inputs of a node to the "
                    "same routes, or combine routes in a node first."
                )
        if message is not None:
            raise_user_attention(message, message_type="warning", parent=self)
            return False
        return True

    def _dropped_on_canvas(self, event, port: Port) -> bool:
        """Whether a connection was dragged from a port to the empty canvas."""
        if (
            event.type() != QEvent.Type.GraphicsSceneMouseRelease
            or event.button() != Qt.MouseButton.LeftButton
            or any(self.isnode(i) for i in self._items_near(event.scenePos(), 3, 3))
        ):
            return False
        # A click with a slightly moving mouse is no drag.
        start = self.mapFromScene(port.sceneBoundingRect().center())
        moved = self.mapFromScene(event.scenePos()) - start
        return moved.manhattanLength() > 3 * QApplication.startDragDistance()

    def start_live_connection(self, selected_port: Port | None):
        """Create new pipe for the connection.

        Shows the live pipe visibility from the port following the cursor position.

        Parameters
        ----------
        selected_port : Port
            The port to start the connection from.
        """
        if not selected_port or not selected_port.isEnabled():
            return
        start_port = selected_port
        self._start_port = start_port
        self._LIVE_PIPE.input_port = (
            start_port if start_port.port_type == "in" else None
        )
        self._LIVE_PIPE.output_port = (
            start_port if start_port.port_type == "out" else None
        )
        self._LIVE_PIPE.setVisible(True)
        if start_port.port_type == "in" and start_port.accepted_ports:
            for node in self.nodes.values():
                node.update_hidden_outputs(start_port)
        self._set_live_connection_port_highlights(start_port)
        origin_pos = self._origin_pos or self._previous_pos
        self._LIVE_PIPE.draw_index_pointer(selected_port, self.mapToScene(origin_pos))

    def _port_from_item(self, item) -> Port | None:
        while item is not None:
            if self.isport(item):
                return item
            if not hasattr(item, "parentItem"):
                break
            item = item.parentItem()
        return None

    def end_live_connection(self):
        """Delete live connection pipe and reset start port.

        Notes
        -----
        This hides the live pipe and clears its temporary port references.
        """
        self._clear_live_connection_port_highlights()
        self._LIVE_PIPE.input_port = None
        self._LIVE_PIPE.output_port = None
        self._LIVE_PIPE.reset_path()
        self._LIVE_PIPE.setVisible(False)
        self._LIVE_PIPE.shift_selected = False
        self._start_port = None
        for node in self.nodes.values():
            node.update_hidden_outputs()

    def _ports_can_connect(
        self, start_port: Port, end_port: Port, verbose=False
    ) -> bool:
        if not start_port.isEnabled() or not end_port.isEnabled():
            return False
        if start_port is end_port:
            return False
        if start_port.node is end_port.node:
            return False
        if start_port.port_type == end_port.port_type:
            return False
        if start_port.port_type == "out":
            output_port = start_port
            input_port = end_port
        else:
            output_port = end_port
            input_port = start_port
        return output_port.compatible(input_port, verbose=verbose)

    def _set_live_connection_port_highlights(self, start_port: Port) -> None:
        for node in self.nodes.values():
            for port in node.ports:
                if port is start_port:
                    port.set_connection_highlight()
                    continue
                port.set_connection_highlight(self._ports_can_connect(start_port, port))

    def _clear_live_connection_port_highlights(self) -> None:
        for node in self.nodes.values():
            for port in node.ports:
                port.set_connection_highlight()

    def isnode(self, item) -> TypeGuard[BaseNode]:
        """Check if the item is a node.

        Parameters
        ----------
        item : QGraphicsItem
            The graphics item to check.

        Returns
        -------
        bool
            True if the item is a node.
        """
        # For some reason, issubclass(item.__class__, BaseNode) does not work
        return item in self.nodes.values()

    def isport(self, item) -> TypeGuard[Port]:
        """Check if the item is a port.

        Parameters
        ----------
        item : QGraphicsItem
            The graphics item to check.

        Returns
        -------
        bool
            True if the item is a port.
        """
        return isinstance(item, Port)

    def ispipe(self, item) -> TypeGuard[Pipe]:
        """Check if the item is a pipe.

        Parameters
        ----------
        item : QGraphicsItem
            The graphics item to check.

        Returns
        -------
        bool
            True if the item is a pipe.
        """
        return isinstance(item, Pipe)

    def all_pipes(self):
        """Return all pipe graphics items.

        Returns
        -------
        list of PipeItem
            Instances of pipe items in the scene.
        """
        return [i for i in self.scene().items() if self.ispipe(i)]

    def selected_nodes(self):
        """Return selected node graphics items.

        Returns
        -------
        list of AbstractNodeItem
            Instances of selected node items.
        """
        return [i for i in self.scene().selectedItems() if self.isnode(i)]

    def selected_pipes(self):
        """Return selected pipe graphics items.

        Returns
        -------
        list of Pipe
            Selected pipe items.
        """
        return [i for i in self.scene().selectedItems() if self.ispipe(i)]

    def selected_items(self):
        """Return selected graphics items in the scene.

        Returns
        -------
        tuple of (list of AbstractNodeItem, list of Pipe)
            Selected node items and pipe items.
        """
        nodes = [i for i in self.scene().selectedItems() if self.isnode(i)]
        pipes = [i for i in self.scene().selectedItems() if self.ispipe(i)]

        return nodes, pipes

    def move_nodes(self, nodes, pos=None, offset=None):
        """Globally move specified nodes.

        Parameters
        ----------
        nodes : list of AbstractNodeItem
            Node items to move.
        pos : tuple or list, optional
            Custom x, y position.
        offset : tuple or list, optional
            X, y position offset.
        """
        group = self.scene().createItemGroup(nodes)
        group_rect = group.boundingRect()
        if pos:
            x, y = pos
        else:
            pos = self.mapToScene(self._previous_pos)
            x = pos.x() - group_rect.center().x()
            y = pos.y() - group_rect.center().y()
        if offset:
            x += offset[0]
            y += offset[1]
        group.setPos(x, y)
        self.scene().destroyItemGroup(group)

    def center_selection(self, nodes=None):
        """Center on the given nodes or all nodes by default.

        Parameters
        ----------
        nodes : list of AbstractNodeItem, optional
            A list of node items. If None, uses selected nodes or all nodes.
        """
        nodes = nodes or self.selected_nodes() or self.nodes.values()
        if not nodes:
            return

        rect = self._combined_rect(nodes)
        self._scene_range.translate(rect.center() - self._scene_range.center())
        self.setSceneRect(self._scene_range)

    def clear_selection(self):
        """Clear the selected items in the scene."""
        for node in self.nodes.values():
            node.setSelected(False)

    def reset_zoom(self, cent=None):
        """Reset the viewer zoom level.

        Parameters
        ----------
        cent : QtCore.QPoint, optional
            Specified center point.
        """
        self._scene_range = QRectF(0, 0, self.size().width(), self.size().height())
        if cent:
            self._scene_range.translate(cent - self._scene_range.center())
        self._update_scene()

    def get_zoom(self):
        """Return the viewer zoom level.

        Returns
        -------
        float
            Current zoom level.
        """
        transform = self.transform()
        cur_scale = (transform.m11(), transform.m22())
        return float(f"{cur_scale[0] - 1.0:0.2f}")

    def set_zoom(self, value=0.0):
        """Set the viewer zoom level.

        Parameters
        ----------
        value : float, optional
            Zoom level, by default 0.0.
        """
        if value == 0.0:
            self.reset_zoom()
            return
        zoom = self.get_zoom()
        if zoom < 0.0:
            if not (
                defaults["viewer"]["zoom_min"] <= zoom <= defaults["viewer"]["zoom_max"]
            ):
                return
        else:
            if not (
                defaults["viewer"]["zoom_min"]
                <= value
                <= defaults["viewer"]["zoom_max"]
            ):
                return
        value = value - zoom
        self._set_viewer_zoom(value, 0.0)

    def pan_view(self, dx: float, dy: float) -> None:
        """Pan the view by a distance in viewport pixels."""
        scale = self.transform().m11() or 1.0
        self._set_viewer_pan(dx / scale, dy / scale)

    def ensure_visible(self, rect: QRectF, margin: int = 30) -> None:
        """Pan, and zoom out if required, until a scene rectangle is visible.

        Parameters
        ----------
        rect : QRectF
            Scene rectangle which should be fully visible.
        margin : int, optional
            Free space in viewport pixels kept around ``rect``, by default 30.
        """
        visible = self.mapToScene(self.viewport().rect()).boundingRect()
        if visible.isEmpty() or rect.isEmpty():
            return
        scene_margin = margin / (self.transform().m11() or 1.0)
        target = rect.adjusted(-scene_margin, -scene_margin, scene_margin, scene_margin)
        if visible.contains(target):
            return
        factor = max(
            target.width() / visible.width(), target.height() / visible.height()
        )
        if factor > 1.0:
            self.scale(1 / factor, 1 / factor, target.center())
            visible = self.mapToScene(self.viewport().rect()).boundingRect()
        dx = dy = 0.0
        if target.width() > visible.width() or target.left() < visible.left():
            dx = target.left() - visible.left()
        elif target.right() > visible.right():
            dx = target.right() - visible.right()
        if target.height() > visible.height() or target.top() < visible.top():
            dy = target.top() - visible.top()
        elif target.bottom() > visible.bottom():
            dy = target.bottom() - visible.bottom()
        if dx or dy:
            self._set_viewer_pan(dx, dy)

    def zoom_to_nodes(self, nodes=None):
        """Zoom to fit the specified nodes.

        Parameters
        ----------
        nodes : list of BaseNode, optional
            Nodes to zoom to. If None, uses all nodes in the graph.
        """
        nodes = nodes or list(self.nodes.values())
        self._scene_range = self._combined_rect(nodes)
        self._update_scene()

        if self.get_zoom() > 0.1:
            self.reset_zoom(self._scene_range.center())

    def fit_to_selection(self):
        """Set the zoom level to fit selected nodes.

        Notes
        -----
        If no nodes are selected then all nodes in the graph will be framed.
        """
        nodes = self.selected_nodes() or self.nodes.values()
        if not nodes:
            return
        self.zoom_to_nodes(nodes)

    def force_update(self):
        """Redraw the current node graph scene."""
        self._update_scene()

    def scene_rect(self):
        """Return the scene rect size.

        Returns
        -------
        list of float
            Scene rectangle as [x, y, width, height].
        """
        return [
            self._scene_range.x(),
            self._scene_range.y(),
            self._scene_range.width(),
            self._scene_range.height(),
        ]

    def set_scene_rect(self, rect):
        """Set the scene rect and redraw the scene.

        Parameters
        ----------
        rect : list of float
            Scene rectangle as [x, y, width, height].
        """
        self._scene_range = QRectF(*rect)
        self._update_scene()

    def scene_center(self):
        """Get the center x,y position from the scene.

        Returns
        -------
        list of float
            Center position as [x, y].
        """
        cent = self._scene_range.center()
        return [cent.x(), cent.y()]

    def scene_cursor_pos(self):
        """Return the cursor last position mapped to the scene.

        Returns
        -------
        QtCore.QPoint
            Cursor position in scene coordinates.
        """
        return self.mapToScene(self._previous_pos)

    def nodes_rect_center(self, nodes):
        """Get the center x,y position from the specified nodes.

        Parameters
        ----------
        nodes : list of AbstractNodeItem
            List of node graphics items.

        Returns
        -------
        list of float
            Center position as [x, y].
        """
        cent = self._combined_rect(nodes).center()
        return [cent.x(), cent.y()]

    def use_OpenGL(self):
        """Use QOpenGLWidget as the viewer.

        Notes
        -----
        This method enables OpenGL rendering for better performance.
        """
        from qtpy.QtOpenGLWidgets import QOpenGLWidget

        self.setViewport(QOpenGLWidget())

    def node_position_scene(self, **node_kwargs):
        node = self.node(**node_kwargs)
        if node is None:
            raise ValueError("No node found with the provided parameters.")
        scene_pos = node.scenePos() + node.boundingRect().center()

        return scene_pos

    def node_position_view(self, **node_kwargs):
        scene_pos = self.node_position_scene(**node_kwargs)
        view_pos = self.mapFromScene(scene_pos)

        return view_pos

    def port_position_scene(
        self,
        port_type=None,
        port_idx=None,
        port_name=None,
        port_id=None,
        node_idx=None,
        node_name=None,
        node_id=None,
    ):
        node = self.node(node_idx, node_name, node_id)
        if node is None:
            raise ValueError("No node found with the provided parameters.")
        port = node.port(port_type, port_idx, port_name, port_id)
        if not isinstance(port, Port):
            raise TypeError("No port found with the provided parameters.")
        scene_pos = port.scenePos() + port.boundingRect().center()
        # Convert to float point
        scene_pos = QPointF(scene_pos)

        return scene_pos

    def port_position_view(self, **port_node_kwargs):
        scene_pos = self.port_position_scene(**port_node_kwargs)
        view_pos = self.mapFromScene(scene_pos)
        # Convert to float point
        view_pos = QPointF(view_pos)

        return view_pos

    # --------------------------------------------------------------------------------------
    # AutoLayout
    # --------------------------------------------------------------------------------------

    def auto_layout_nodes(self, nodes=None, down_stream=True, start_nodes=None):
        """Lay out nodes in left-to-right layers with short, straight pipes.

        Layers are chosen to keep the horizontal span of pipes small. Pipes
        spanning several layers reserve a channel through the layers in
        between. Within each layer, nodes are ordered to reduce crossings and
        placed vertically to minimize the (squared) vertical pipe distances.
        The graph center and the current view are preserved.

        Parameters
        ----------
        nodes : list of BaseNode, optional
            List of nodes to auto layout, by default all nodes.
        down_stream : bool, optional
            False to rank the layers starting from the last nodes.
        start_nodes : list of BaseNode, optional
            Nodes placed first (top) within their layer.
        """
        nodes = list(nodes or self.nodes.values())
        if not nodes:
            return
        preferred = [node for node in (start_nodes or []) if node in nodes]
        nodes = list(dict.fromkeys([*preferred, *nodes]))
        nodes_center_0 = self.nodes_rect_center(nodes)

        layout_nodes = {}
        for index, node in enumerate(nodes):
            rect = node.sceneBoundingRect()
            # Preferred nodes sort first in the initial order.
            y = rect.top() if node not in preferred else -1e9 + index
            layout_nodes[node] = LayoutNode(
                key=node, width=rect.width(), height=rect.height(), y=y
            )
        edges = []
        for pipe in self.all_pipes():
            source, target = pipe.output_port, pipe.input_port
            if source is None or target is None:
                continue
            if source.node not in layout_nodes or target.node not in layout_nodes:
                continue
            source_node, target_node = (
                layout_nodes[source.node],
                layout_nodes[target.node],
            )
            edges.append(
                LayoutEdge(
                    source_node,
                    target_node,
                    source.sceneBoundingRect().center().y()
                    - source.node.sceneBoundingRect().top(),
                    target.sceneBoundingRect().center().y()
                    - target.node.sceneBoundingRect().top(),
                )
            )
        # Restore real positions after using them to encode the start nodes.
        for node in preferred:
            layout_nodes[node].y = node.sceneBoundingRect().top()

        positions = layered_layout(
            list(layout_nodes.values()),
            edges,
            self.default_x_distance,
            self.default_y_distance,
            down_stream=down_stream,
        )
        for node, (left, top) in positions.items():
            rect = node.sceneBoundingRect()
            node.setPos(node.x() + left - rect.left(), node.y() + top - rect.top())

        nodes_center_1 = self.nodes_rect_center(nodes)
        dx = nodes_center_0[0] - nodes_center_1[0]
        dy = nodes_center_0[1] - nodes_center_1[1]
        for node in nodes:
            node.setPos(node.x() + dx, node.y() + dy)
        self.schedule_pipe_redraw()

    def _update_coord_axes(self):
        """Update the debug coordinate system (grid + axes) in the scene."""
        if not debug_mode():
            self._set_grid_visible(False)
            return

        # Use the current visible viewport in scene coordinates to cover full view
        visible_rect = self.mapToScene(self.viewport().rect()).boundingRect()
        left, right = visible_rect.left(), visible_rect.right()
        top, bottom = visible_rect.top(), visible_rect.bottom()

        # Build grid path
        grid_path = QPainterPath()
        step = 100.0

        # Qt.Orientation.Vertical grid lines
        start_x = math.floor(left / step) * step
        x = start_x
        while x <= right:
            grid_path.moveTo(x, top)
            grid_path.lineTo(x, bottom)
            x += step

        # Qt.Orientation.Horizontal grid lines
        start_y = math.floor(top / step) * step
        y = start_y
        while y <= bottom:
            grid_path.moveTo(left, y)
            grid_path.lineTo(right, y)
            y += step

        self._coord_grid.setPath(grid_path)

        # Build axes path (x=0 and y=0) if within current rect
        axes_path = QPainterPath()
        if left <= 0.0 <= right:
            axes_path.moveTo(0.0, top)
            axes_path.lineTo(0.0, bottom)
        if top <= 0.0 <= bottom:
            axes_path.moveTo(left, 0.0)
            axes_path.lineTo(right, 0.0)
        self._coord_axes.setPath(axes_path)

        # Update numeric tick labels (top and left edges)
        # Clear old labels
        if self._coord_tick_labels:
            for t in self._coord_tick_labels:
                if t.scene() is self.scene():
                    self.scene().removeItem(t)
            self._coord_tick_labels = []

        # Color and font for ticks
        tick_color = QColor(0, 200, 0, 160)
        # Offsets in scene units approximating a few pixels
        # Convert a 10px Qt.Orientation.Vertical and 6px Qt.Orientation.Horizontal offset to scene units
        dy_scene = (
            self.mapToScene(QPoint(0, 10)).y() - self.mapToScene(QPoint(0, 0)).y()
        )
        dx_scene = self.mapToScene(QPoint(6, 0)).x() - self.mapToScene(QPoint(0, 0)).x()

        # X ticks along the top
        x = start_x
        while x <= right:
            txt = QGraphicsTextItem(f"{int(x)}")
            txt.setDefaultTextColor(tick_color)
            txt.setZValue(-4)
            # Keep text a constant size regardless of zoom
            txt.setFlag(txt.GraphicsItemFlag.ItemIgnoresTransformations, True)
            txt.setFlag(txt.GraphicsItemFlag.ItemIsSelectable, False)
            txt.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            txt.setPos(QPointF(x + 2 * dx_scene, top + dy_scene))
            self.scene().addItem(txt)
            self._coord_tick_labels.append(txt)
            x += step

        # Y ticks along the left
        y = start_y
        while y <= bottom:
            txt = QGraphicsTextItem(f"{int(y)}")
            txt.setDefaultTextColor(tick_color)
            txt.setZValue(-4)
            txt.setFlag(txt.GraphicsItemFlag.ItemIgnoresTransformations, True)
            txt.setFlag(txt.GraphicsItemFlag.ItemIsSelectable, False)
            txt.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            txt.setPos(QPointF(left + dx_scene, y + 0.2 * dy_scene))
            self.scene().addItem(txt)
            self._coord_tick_labels.append(txt)
            y += step

    def _set_grid_visible(self, visible):
        """Show/hide the debug grid and axes."""
        self._coord_grid.setVisible(bool(visible))
        self._coord_axes.setVisible(bool(visible))
        # toggle tick labels
        for t in getattr(self, "_coord_tick_labels", []) or []:
            t.setVisible(bool(visible))

    def update_debug_grid(self):
        """Enable or disable debug mode."""
        if debug_mode():
            self._update_coord_axes()
            self._set_grid_visible(True)
        else:
            self._set_grid_visible(False)
            # also clear labels to avoid stale items
            for t in getattr(self, "_coord_tick_labels", []) or []:
                if t.scene() is self.scene():
                    self.scene().removeItem(t)
            self._coord_tick_labels = []
