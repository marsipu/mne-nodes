from collections import OrderedDict

from qtpy.QtCore import QRectF, QSizeF, Qt, QTimer
from qtpy.QtGui import QColor, QFont, QPainterPath, QPen
from qtpy.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsProxyWidget,
    QGraphicsTextItem,
    QHBoxLayout,
    QLayout,
    QToolButton,
    QWidget,
)

from mne_nodes.backend.data_types import known_types
from mne_nodes.gui.gui_theme import theme_color, theme_window
from mne_nodes.gui.icons import icon, icon_size
from mne_nodes.gui.node.node_defaults import defaults
from mne_nodes.gui.node.ports import Port
from mne_nodes.logger import logger


def title_font() -> QFont:
    """Return the font of node titles, larger and bolder than the text."""
    font = QFont(QApplication.font())
    font.setPointSizeF(font.pointSizeF() + 2)
    font.setWeight(QFont.Weight.DemiBold)
    return font


def invalidate_layouts(widget: QWidget) -> None:
    """Let all layouts of *widget* measure their contents again.

    Otherwise, nested layouts keep earlier sizes until events are processed.
    """
    for child in widget.findChildren(QWidget):
        child.updateGeometry()
    for layout in widget.findChildren(QLayout):
        layout.invalidate()


def icon_toggle(icon_name: str, tooltip: str) -> QToolButton:
    """Return an on/off button with an icon, colored by the accent when on."""
    button = QToolButton()
    button.setCheckable(True)
    button.setIcon(icon(icon_name, color_on=theme_color("accent")))
    button.setToolTip(tooltip)
    return button


class NodeTextItem(QGraphicsTextItem):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setFont(title_font())


# Above the ports in a node, and above selected nodes and pipes in the scene
_POPUP_Z = 10


class NodeProxyWidget(QGraphicsProxyWidget):
    """Proxy widget that notifies its node when its own size changes."""

    def __init__(self, node, parent=None):
        super().__init__(parent)
        self._node = node

    def setWidget(self, widget):
        if widget is not None:
            # Widgets in the graph don't inherit the style of the main window.
            theme_window(widget)
            # Show the node body behind the widget instead of a window color.
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        super().setWidget(widget)

    def itemChange(self, change, value):
        """Notice a popup of the widget, e.g. the opened list of a combo box."""
        if change == self.GraphicsItemChange.ItemChildAddedChange:
            # The popup is still being created.
            QTimer.singleShot(0, self, self._watch_popups)
        return super().itemChange(change, value)

    def _watch_popups(self) -> None:
        for item in self.childItems():
            popup = item.toGraphicsObject()
            if popup is not None:
                popup.visibleChanged.connect(
                    self._raise_popup, Qt.ConnectionType.UniqueConnection
                )
        self._raise_popup()

    def _raise_popup(self) -> None:
        """Draw an opened popup over the other widgets of its node and other nodes.

        Popups belong to the item of their widget, so everything drawn after this
        item, like the parameters below it, would cover them.
        """
        opened = any(item.isVisible() for item in self.childItems())
        self.setZValue(_POPUP_Z if opened else 0)
        if self._node is not None:
            self._node.raise_popup(opened)

    def setGeometry(self, rect):
        old_size = self.size()
        super().setGeometry(rect)
        if self.size() != old_size and self._node is not None:
            self._node._on_proxywidget_resized()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._node is not None:
            self._node._on_proxywidget_resized()


# ToDo:
# - color-coding of running and completed/error
# - optionally show parameters (maybe even slide-out down to avoid recalculation of node-layout)
class BaseNode(QGraphicsItem):
    """Base class for all nodes in the NodeGraph.

    Parameters
    ----------
    ct : Controller
        A Controller-instance, where all session information is stored and managed.
    name : str
        Name of the node.
    ports : dict, list
        Dictionary with keys as (old) port id and values as dictionaries which contain kwargs for the :meth:`BaseNode.add_port()`.
        Can also be just a list with kwargs for the :meth:`BaseNode.add_port()`.
    old_id : int, None, optional
        Old id for reestablishing connections.
    startable : bool, optional
        If True, the node has a start button. Default is False.
    deletable: bool, optional
        If True, the node can be deleted. Default is True.
    """

    # Why Run doesn't include the node, see ``FunctionNode.set_idle_reason``
    idle_reason: str | None = None

    def __init__(
        self, ct, name=None, ports=None, old_id=None, startable=False, deletable=True
    ):
        self.ct = ct
        # Initialize QGraphicsItem
        super().__init__()
        self.setFlags(
            self.GraphicsItemFlag.ItemIsSelectable
            | self.GraphicsItemFlag.ItemIsMovable
            | self.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setZValue(1)

        # Initialize hidden attributes for properties (with node_defaults)
        self._name = name
        self.old_id = old_id
        self.id = id(self)
        self.startable = startable
        self.deletable = deletable

        self._width = defaults["nodes"]["width"]
        self._height = defaults["nodes"]["height"]
        self._header_height = 0.0
        # The keys of the datasets to rerun this node for, None for the first one
        self._dirty: set[str | None] = set()
        # Ignore resizes of embedded widgets caused by drawing the node.
        self._drawing = False

        self._default_title = self._name or ""
        self._alias = ""
        # None as text selects the constructor without text, dropping the parent.
        self._title_item = NodeTextItem(self._default_title, self)
        self._inputs = OrderedDict()
        self._outputs = OrderedDict()
        self._widgets = []
        # Proxies of buttons next to outputs by output name, see align_ports
        self.output_bars = {}

        # Initialize iports
        ports = ports or []
        # If old id is added for reestablishing connections
        if isinstance(ports, dict):
            for port_kwargs in ports.values():
                self.add_port(**port_kwargs)
        else:
            for port_kwargs in ports:
                self.add_port(**port_kwargs)

        # Buttons and checkboxes on the right of the title.
        # Subclasses can add further widgets to header_bar.
        self.header_bar = QWidget()
        bar_layout = QHBoxLayout(self.header_bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(4)
        self.header_proxy = NodeProxyWidget(self, self)
        self.header_proxy.setWidget(self.header_bar)
        # Initialize play-button
        if self.startable:
            self.start_button = QToolButton()
            self.start_button.setIcon(icon("start"))
            self.start_button.setIconSize(icon_size(font=title_font()))
            self.start_button.setToolTip("Start from Node")
            self.start_button.clicked.connect(self.start_clicked)
            bar_layout.addWidget(self.start_button)
        else:
            self.start_button = None

    def __repr__(self):
        des, _ = self.get_description()
        return (
            f"{des['name']} ({des['class']}), "
            f"inputs: {len(des['inputs'])} ({[*des['inputs']]}), "
            f"outputs: {len(des['outputs'])} ({[*des['outputs']]}), "
        )

    @property
    def title(self) -> str:
        """The name shown on the node, which can differ from its name."""
        return self._title_item.toPlainText()

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, name):
        self._name = name
        self.set_default_title(name)

    def set_default_title(self, title: str) -> None:
        """Set the title shown unless the user renamed the node."""
        self._default_title = title
        self._update_title()

    @property
    def alias(self) -> str:
        """The title chosen by the user, empty for the default one.

        It is only shown. The name still identifies the node, e.g. in the pipeline
        file and in the names of its results.
        """
        return self._alias

    @alias.setter
    def alias(self, alias: str) -> None:
        alias = alias.strip()
        self._alias = "" if alias == self._default_title else alias
        self._update_title()
        if self.scene() is not None:
            self.draw_node()

    def _update_title(self) -> None:
        self._title_item.setPlainText(self._alias or self._default_title)
        self._title_item.setToolTip(self._name if self._alias else "")

    @property
    def width(self):
        return self._width

    @width.setter
    def width(self, width):
        width = max(width, defaults["nodes"]["width"])
        self._width = width

    @property
    def height(self):
        return self._height

    @height.setter
    def height(self, height):
        height = max(height, defaults["nodes"]["height"])
        self._height = height

    @property
    def ct(self):
        """The controller, of several datasets that of the one viewed or shown."""
        return self._ct if self._dataset_view is None else self._dataset_view.ct

    @ct.setter
    def ct(self, ct) -> None:
        self._ct = ct

    @property
    def _dataset_view(self):
        """The input node of the dataset the viewer looks at, if any."""
        return getattr(self.viewer, "dataset_view", None)

    @property
    def dirty(self):
        """Whether this node needs to be rerun, for the viewed dataset or any."""
        if self._dataset_view is None:
            return bool(self._dirty)
        return self.ct.dataset_key in self._dirty

    @dirty.setter
    def dirty(self, dirty):
        if dirty:
            self._dirty.add(getattr(self.ct, "dataset_key", None))
        elif self._dataset_view is None:
            self._dirty.clear()
        else:
            self._dirty.discard(self.ct.dataset_key)
        self.update()

    def forget_dirty(self, dataset_key: str | None) -> None:
        """Don't mark this node to rerun for a removed dataset."""
        self._dirty.discard(dataset_key)
        self.update()

    @property
    def inputs(self):
        """Returns the input ports in a list (self._inputs is an OrderedDict
        and can be accessed internally when necessary)"""
        return list(self._inputs.values())

    @property
    def outputs(self):
        """Returns the output ports in a list (self._outputs is an OrderedDict
        and can be accessed internally when necessary)"""
        return list(self._outputs.values())

    @property
    def ports(self):
        """Returns all ports in a list."""
        return list(self._inputs.values()) + list(self._outputs.values())

    @property
    def widgets(self):
        return self._widgets

    @property
    def xy_pos(self):
        """Return the item scene postion. ("node.pos" conflicted with
        "QGraphicsItem.pos()" so it was refactored to "xy_pos".)

        Returns:
            list[float]: x, y scene position.
        """
        return [float(self.scenePos().x()), float(self.scenePos().y())]

    @xy_pos.setter
    def xy_pos(self, pos=None):
        """Set the item scene postion. ("node.pos" conflicted with
        "QGraphicsItem.pos()" so it was refactored to "xy_pos".)
        """
        pos = pos or (0.0, 0.0)
        self.setPos(*pos)

    @property
    def viewer(self):
        if self.scene():
            return self.scene().viewer()

    # ----------------------------------------------------------------------------------
    # Logic methods
    # ----------------------------------------------------------------------------------
    def add_port(
        self,
        name,
        port_type,
        multi_connection=False,
        accepted_ports=None,
        optional=False,
        old_id=None,
        warn_existing=True,
        types=None,
        same_as=None,
    ):
        """Adds a Port QGraphicsItem into the node.

        Parameters
        ----------
        name : str
            name for the port.
        port_type : str
            "in" or "out".
        multi_connection : bool
            allow multiple connections.
        accepted_ports : list, None
            list of accepted port names, if empty all ports are accepted. Defaults to None.
        optional : bool, optional
            whether the port is optional. Default is False.
        old_id : int, None, optional
            old port id for reestablishing connections.
        warn_existing : bool
            whether to warn if the port already exists. Default is True.
        types : list, optional
            the data types of the port, see :class:`Port`.
        same_as : str, optional
            the input whose data an output has the type of.


        Returns
        -------
        PortItem
            Port QGraphicsItem.
        """
        # Check port type
        if port_type not in ["in", "out"]:
            raise ValueError(f"Invalid port type: {port_type}")
        # port names must be unique for inputs/outputs
        existing = self.inputs if port_type == "in" else self.outputs
        if name in [p.name for p in existing]:
            if warn_existing:
                logger.debug(
                    f"Port '{name}' already exists for '{port_type}'. Returning existing port."
                )
            return self.port(port_type=port_type, port_name=name)
        # Create port
        port = Port(
            self,
            name,
            port_type,
            multi_connection,
            accepted_ports,
            optional,
            old_id=old_id,
            types=types,
            same_as=same_as,
        )
        # Add port to port-container
        ports = self._inputs if port_type == "in" else self._outputs
        ports[port.id] = port
        # Update scene
        if self.scene():
            self.draw_node()

        return port

    def remove_port(self, port=None, **port_kwargs):
        port = port or self.port(**port_kwargs)
        if port is None:
            return
        port.clear_connections()
        ports = self._inputs if port.port_type == "in" else self._outputs
        ports.pop(port.id)
        port.setParentItem(None)
        if port.scene() is not None:
            port.scene().removeItem(port)
        if self.scene():
            self.draw_node()

    def clear_ports(self):
        for port in self.ports:
            self.remove_port(port=port)

    def add_input(self, name, **kwargs):
        """Adds a Port QGraphicsItem into the node as input.

        Parameters
        ----------
        name : str
            name for the port.

        Returns
        -------
        PortItem
            Port QGraphicsItem.

        Notes
        -----
        Additional keyword arguments will be passed to
        :meth:`BaseNode.add_port()`.
        """
        port = self.add_port(name, port_type="in", **kwargs)

        return port

    def add_output(self, name, **kwargs):
        """Adds a Port QGraphicsItem into the node as output.

        Parameters
        ----------
        name : str
            name for the port.

        Returns
        -------
        PortItem
            Port QGraphicsItem.

        Notes
        -----
        Additional keyword arguments will be passed to
        :meth:`BaseNode.add_port()`.
        """
        port = self.add_port(name, port_type="out", **kwargs)

        return port

    def port(
        self,
        port_type=None,
        port_idx=None,
        port_name=None,
        port_id=None,
        old_id=None,
        ignore_warnings=False,
    ):
        """Get port by the name or index.

        Parameters
        ----------
        port_type : str, None
            "in" or "out". If None, inputs and outputs will be searched.
        port_idx : int
            Index of the port.
        port_name : str, optional
            Name of the port.
        port_id : int, optional
            Id of the port.
        old_id : int, optional
            Old id of the port for reestablishing connections.
        ignore_warnings : bool
            If True, warnings will be ignored when port is not found. Default is False.
        include_accepted : bool
            If True and no port with a matching name is found, fall back to a
            port compatible via ``accepted_ports``: either a candidate whose
            own ``accepted_ports`` contains ``port_name`` or is empty, or (if
            ``accepted_ports`` is given) a candidate whose name is in it.
            Default is False.
        accepted_ports : list, optional
            The ``accepted_ports`` of the port being matched against, used
            together with ``include_accepted`` to also match candidates by
            name (mirrors :meth:`Port.compatible`'s bidirectional check).

        Returns
        -------
        Port
            The port that matches the provided index, name, or id. If multiple
            parameters are provided, the method will prioritize them in
            the following order: port_idx, port_name, port_id, old_id.
            If no parameters are provided or if no match is found.
            the method will return None.
        """
        if port_type is None:
            ports = self._inputs | self._outputs
        elif port_type not in ["in", "out"]:
            raise ValueError(f"Invalid port type: {port_type}")
        else:
            ports = self._inputs if port_type == "in" else self._outputs
        port_list = list(ports.values())

        if port_idx is not None:
            if not isinstance(port_idx, int):
                raise ValueError(f"Invalid port index: {port_idx}")
            if port_idx < len(port_list):
                return port_list[port_idx]
            else:
                if not ignore_warnings:
                    logger.warning(f"{port_type} port {port_idx} not found.")
        elif port_name is not None:
            if not isinstance(port_name, str):
                raise ValueError(f"Invalid port name: {port_name}")
            port_names = [p for p in port_list if p.name == port_name]
            if len(port_names) > 2:
                logger.warning(
                    "More than two ports with the same name. This should not be allowed."
                )
            elif len(port_names) == 0:
                if not ignore_warnings:
                    logger.warning(f"{port_type} port {port_name} not found.")
            else:
                return port_names[0]
        elif port_id is not None:
            if not isinstance(port_id, int):
                raise ValueError(f"Invalid port id: {port_id}")
            if port_id in ports:
                return ports[port_id]
            else:
                if not ignore_warnings:
                    logger.warning(f"{port_type} port {port_id} not found.")
        elif old_id is not None:
            if not isinstance(old_id, int):
                raise ValueError(f"Invalid old port id: {old_id}")
            old_id_ports = [p for p in port_list if p.old_id == old_id]
            if len(old_id_ports) > 1:
                logger.warning(
                    "More than one port with the same old id. This should not be allowed."
                )
            elif len(old_id_ports) == 0:
                if not ignore_warnings:
                    logger.warning(f"{port_type} port with old id {old_id} not found.")
            else:
                return old_id_ports[0]
        else:
            logger.warning("No port identifier provided.")
        return None

    def has_value(self, name: str) -> bool:
        """Whether a value is entered for an input instead of connecting it."""
        return False

    def input(self, **port_kwargs):
        """Get input port by the name, index, id, or old id as in port()."""
        return self.port(port_type="in", **port_kwargs)

    def output(self, **port_kwargs):
        """Get output port by the name, index, id, or old id as in port()."""
        return self.port(port_type="out", **port_kwargs)

    def connected_inputs(self):
        """Returns connected inputs by name."""
        inputs = {
            p.name: [cp.node.name for cp in p.execution_connected_ports]
            for p in self.inputs
        }

        return inputs

    def connected_input_ports(self):
        """Returns connected input ports mapping input port name to list of connected upstream port names."""
        return {
            p.name: [cp.name for cp in p.execution_connected_ports] for p in self.inputs
        }

    def connected_outputs(self):
        """Returns connected outputs by name."""
        outputs = {
            p.name: [cp.node.name for cp in p.execution_connected_ports]
            for p in self.outputs
        }

        return outputs

    def connected_output_ports(self):
        """Returns connected output ports mapping output port name to list of connected downstream port names."""
        return {
            p.name: [cp.name for cp in p.execution_connected_ports]
            for p in self.outputs
        }

    def used_sources(self, ports: list, input_port) -> list:
        """Return the outputs connected to an input which the node uses."""
        return ports

    def split_sources(self, input_port, ports: list) -> dict[str, list]:
        """Return the outputs connected to an input by the argument they are for."""
        return {input_port.name: ports}

    def accepts(self, input_port, output_port) -> bool | None:
        """Whether an input of this node takes an output, None to compare their names."""
        return None

    def connection_changed(self, input_port) -> None:
        """React to an output connected to or disconnected from an input."""

    def matching_port(self, target_port):
        """Return a port fitting to that of another node, by name if possible."""
        ports = self.inputs if target_port.port_type == "out" else self.outputs
        fitting = [port for port in ports if port.compatible(target_port, False)]
        named = [port for port in fitting if port.name == target_port.name]
        # A setting that can also be entered fits less than data.
        fitting.sort(key=lambda port: port.optional)
        return next(iter([*named, *fitting]), None)

    def update_hidden_outputs(self, dragged_input=None) -> None:
        """Show or hide outputs which are only shown when needed."""

    def get_description(self):
        """Returns node description."""
        description = {
            "name": self.name,
            "class": self.__class__.__name__,
            "inputs": self.connected_inputs(),
            "input_ports": self.connected_input_ports(),
            "input_types": {
                port.name: known_types(port.connected_types()) for port in self.inputs
            },
            # Of each output connected to an input, as those of a report can differ
            "source_types": {
                port.name: [
                    known_types(p.data_types()) for p in port.execution_connected_ports
                ]
                for port in self.inputs
            },
            "dataset_inputs": [
                port.name
                for port in self.inputs
                if port.execution_connected_ports
                and all(
                    getattr(cp.node, "provides_dataset", False)
                    for cp in port.execution_connected_ports
                )
            ],
            "outputs": self.connected_outputs(),
            "output_ports": self.connected_output_ports(),
            "checked": self.isChecked(),
            "function_meta": None,
        }
        try:
            func_meta = self.ct.get_function_meta(self.name)
        except KeyError:
            target = None
        else:
            description["function_meta"] = func_meta
            target = self.ct.function_target(self.name)

        return description, target

    def enable_start(self, enable=True):
        if self.start_button is not None:
            self.start_button.setEnabled(enable)

    def start_clicked(self):
        if self.viewer is not None:
            self.viewer.start_nodes([self])

    def add_widget(self, widget):
        """Add widget to the node."""
        proxy_widget = NodeProxyWidget(self, self)
        proxy_widget.setWidget(widget)
        self.widgets.append(proxy_widget)
        return proxy_widget

    def raise_popup(self, opened: bool) -> None:
        """Draw the node over the others while a popup in it is open."""
        self.setZValue(_POPUP_Z if opened else 2 if self.isSelected() else 1)

    def _on_proxywidget_resized(self):
        """Update the node after a widget in it was resized."""
        if self.scene() is None or self._drawing:
            return

        self.draw_node()

    @staticmethod
    def remove_proxy(proxy) -> None:
        """Remove an embedded widget from the scene and delete it."""
        widget = proxy.widget()
        if widget is not None:
            # Detached, it would be a visible window until it is deleted.
            widget.hide()
            proxy.setWidget(None)
            widget.deleteLater()
        proxy.setParentItem(None)
        if proxy.scene() is not None:
            proxy.scene().removeItem(proxy)

    def delete(self):
        """Remove node and owned graphics/widget objects from the scene."""
        # Remove ports and any connected pipes first.
        self.clear_ports()

        # Explicitly detach embedded widgets from proxy items to avoid
        # lingering QWidget ownership chains during Qt teardown.
        proxy_widgets = [*self.widgets, *self.output_bars.values(), self.header_proxy]
        for proxy in proxy_widgets:
            if proxy is not None:
                self.remove_proxy(proxy)

        self.widgets.clear()
        self.output_bars.clear()
        self.header_proxy = None
        self.header_bar = None
        self.start_button = None

        if self.scene() is not None:
            self.scene().removeItem(self)

    def isChecked(self):
        """Whether the node saves results; only function nodes can."""
        return False

    def setChecked(self, checked):
        """Save the results of the node, if it can."""

    def to_dict(self):
        node_dict = {
            "name": self.name,
            "class": self.__class__.__name__,
            "pos": self.xy_pos,
            "ports": {p.id: p.to_dict() for p in self.ports},
            "old_id": self.id,
            "checked": self.isChecked(),
        }

        return node_dict

    @classmethod
    def from_dict(cls, ct, node_dict):
        node_kwargs = {
            k: v for k, v in node_dict.items() if k not in ["class", "pos", "checked"]
        }
        node = cls(ct=ct, **node_kwargs)
        node.xy_pos = node_dict["pos"]
        node.setChecked(node_dict["checked"])

        return node

    # ----------------------------------------------------------------------------------
    # Qt methods
    # ----------------------------------------------------------------------------------
    def boundingRect(self):
        # NodeViewer.node_position_scene() depends
        # on the position of boundingRect to be (0, 0).
        return QRectF(0, 0, self.width, self.height)

    def accent_color(self) -> QColor | None:
        """Color of the line on top: the datatype of the first typed port."""
        for port in self.outputs + self.inputs:
            color = port.datatype_color()
            if color is not None:
                return QColor(color)
        return None

    def paint(self, painter, option, widget=None):
        painter.save()
        radius = defaults["nodes"]["radius"]
        rect = self.boundingRect().adjusted(1.0, 1.0, -1.0, -1.0)
        body = QPainterPath()
        body.addRoundedRect(rect, radius, radius)

        # Body and header
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillPath(body, theme_color("node"))
        header_rect = QRectF(rect.left(), rect.top(), rect.width(), self._header_height)
        header = QPainterPath()
        header.addRect(header_rect)
        header = header.intersected(body)
        if not self.idle_reason:
            painter.fillPath(header, theme_color("node_header"))
        if any(port.missing_connection for port in self.inputs):
            painter.fillPath(header, theme_color("danger", 0.18))
        accent = self.accent_color()
        if accent is not None and not self.idle_reason:
            accent_path = QPainterPath()
            accent_path.addRect(
                QRectF(
                    rect.left(),
                    rect.top(),
                    rect.width(),
                    defaults["nodes"]["accent_height"],
                )
            )
            painter.fillPath(accent_path.intersected(body), accent)
        painter.setPen(QPen(theme_color("node_border"), 1.0))
        painter.drawLine(header_rect.bottomLeft(), header_rect.bottomRight())
        self.paint_lane(painter)

        # Border showing the state of the node.
        if self.isSelected():
            pen = QPen(theme_color("accent"), 2.0)
        elif self.dirty:
            pen = QPen(theme_color("warning"), 2.0)
        else:
            pen = QPen(theme_color("node_border"), 1.0)
        if self.idle_reason:
            pen.setStyle(Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawPath(body)
        painter.restore()

    def paint_lane(self, painter):
        """Draw between the input and output labels, see _lane_width."""

    def mousePressEvent(self, event):
        """Re-implemented to ignore the event if it started a connection.

        Hovered ports don't tell this, since their labels count as hovered too.

        Parameters
        ----------
        event : QtWidgets.QGraphicsSceneMouseEvent
            Mouse event.
        """
        viewer = self.viewer
        if viewer is not None and viewer.connecting:
            event.ignore()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """Re-implemented to keep dragged nodes off other nodes.

        Qt would also move nodes relative to where an earlier drag started, if
        it missed the end of that drag, which made nodes jump over the canvas.
        """
        if self.viewer is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.viewer.drag_nodes(self, event.scenePos())

    def mouseReleaseEvent(self, event):
        """Re-implemented to ignore the event when Alt is pressed.

        Parameters
        ----------
        event : QtWidgets.QGraphicsSceneMouseEvent
            Mouse event.
        """
        if event.modifiers() == Qt.KeyboardModifier.AltModifier:
            event.ignore()
            return
        super().mouseReleaseEvent(event)

    def itemChange(self, change, value):
        """Re-implemented to update pipes when selection changes.

        Parameters
        ----------
        change : QGraphicsItem.GraphicsItemChange
            Item change type.
        value : Any
            New value.
        """
        if change == self.GraphicsItemChange.ItemSelectedChange and self.scene():
            self.reset_pipes()
            if value:
                self.highlight_pipes()
            if self.isSelected():
                self.setZValue(1)
            else:
                self.setZValue(2)

        return super().itemChange(change, value)

    def _set_text_color(self):
        """Apply the text colors of the theme to the title and port labels."""
        for port in self.inputs + self.outputs:
            port.update_text_color()
        self._title_item.setDefaultTextColor(theme_color("node_text"))

    def activate_pipes(self):
        """Active pipe color."""
        ports = self.inputs + self.outputs
        for port in ports:
            for pipe in port.connected_pipes.values():
                pipe.activate()

    def highlight_pipes(self):
        """Highlight pipe color."""
        ports = self.inputs + self.outputs
        for port in ports:
            for pipe in port.connected_pipes.values():
                pipe.highlight()

    def reset_pipes(self):
        """Reset all the pipe colors."""
        ports = self.inputs + self.outputs
        for port in ports:
            for pipe in port.connected_pipes.values():
                pipe.reset()

    @staticmethod
    def _label_width(ports):
        """Width of the widest port label, 0 without visible ports."""
        widths = [p.text.boundingRect().width() for p in ports if p.isVisible()]
        return max(widths, default=0.0)

    def _visible_widgets(self):
        return [w for w in self.widgets if w.isVisible()]

    def _visible_items(self):
        """Visible inputs, outputs and widgets, and whether they are stacked.

        With ports on both sides, the widgets go below the rows of ports, so
        that the node is only as wide as the wider of both. Without ports on
        one side, the widgets take that side.
        """
        inputs = [p for p in self.inputs if p.isVisible()]
        outputs = [p for p in self.outputs if p.isVisible()]
        widgets = self._visible_widgets()
        return inputs, outputs, widgets, bool(inputs and outputs and widgets)

    def _header_size(self):
        """Width and height of the title and the buttons next to it."""
        padding = defaults["nodes"]["padding"]
        title_rect = self._title_item.boundingRect()
        height = title_rect.height() + padding
        width = title_rect.width() + 2 * padding
        if self.header_proxy.isVisible():
            bar = self.header_proxy.boundingRect()
            width += bar.width() + padding
            height = max(height, bar.height() + padding)
        return width, height

    def _output_bars(self, outputs):
        """Proxies of the buttons next to the visible outputs."""
        return [
            self.output_bars[port.name]
            for port in outputs
            if port.name in self.output_bars
        ]

    def _bar_width(self, outputs):
        """Width of the column of buttons next to the output labels."""
        bars = self._output_bars(outputs)
        return max((bar.boundingRect().width() for bar in bars), default=0.0)

    def _port_spacing(self):
        """Distance between rows of ports, high enough for their buttons."""
        bars = self._output_bars(self.outputs)
        height = max((bar.boundingRect().height() for bar in bars), default=0.0)
        return max(defaults["ports"]["spacing"], height + 2)

    def _lane_width(self, inputs, outputs):
        """Width between input and output labels, which subclasses draw on."""
        return 0.0

    def _ports_width(self, inputs, outputs):
        """Width of the rows of ports with their labels and buttons."""
        padding = defaults["nodes"]["padding"]
        inset = defaults["nodes"]["label_inset"]
        width = self._label_width(inputs) + inset if inputs else 0.0
        if outputs:
            width += self._label_width(outputs) + inset
            bar_width = self._bar_width(outputs)
            width += bar_width + 4 * bool(bar_width)
        return width + self._lane_width(inputs, outputs) + 2 * padding

    def calc_size(self):
        """Return width, height and the header height of the node."""
        padding = defaults["nodes"]["padding"]
        header_width, header_height = self._header_size()
        inputs, outputs, widgets, stacked = self._visible_items()
        widget_width = max((w.boundingRect().width() for w in widgets), default=0.0)
        widget_height = sum(w.boundingRect().height() for w in widgets)
        ports_height = self._port_spacing() * max(len(inputs), len(outputs))
        ports_width = self._ports_width(inputs, outputs)
        if stacked:
            # Body: rows of ports, the widgets below them
            body_width = max(ports_width, widget_width + 2 * padding)
            body_height = ports_height + widget_height + 2 * padding
        else:
            # Body: the widgets next to the ports of one side
            body_width = ports_width + widget_width + padding * bool(widgets)
            body_height = max(ports_height, widget_height)
            body_height += 2 * padding * bool(widgets)
        body_height = max(body_height, defaults["ports"]["spacing"])
        width = max(defaults["nodes"]["width"], body_width + 2, header_width)
        height = max(defaults["nodes"]["height"], header_height + body_height + 4)
        return width, height, header_height

    def _update_header(self):
        """Show the header bar only with visible widgets, at its preferred size."""
        children = self.header_bar.findChildren(
            QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly
        )
        # Widgets added to the bar count as hidden until Qt shows them later;
        # only widgets hidden on purpose do not need the bar.
        explicit = Qt.WidgetAttribute.WA_WState_ExplicitShowHide
        visible = any(
            not (child.isHidden() and child.testAttribute(explicit))
            for child in children
        )
        self.header_proxy.setVisible(visible)
        hint = self.header_bar.sizeHint()
        if visible and self.header_bar.size() != hint:
            self.header_bar.resize(hint)

    def align_title(self):
        padding = defaults["nodes"]["padding"]
        rect = self._title_item.boundingRect()
        self._title_item.setPos(padding, (self._header_height - rect.height()) / 2)
        if self.header_proxy.isVisible():
            bar = self.header_proxy.boundingRect()
            x = self._width - bar.width() - padding
            self.header_proxy.setPos(x, (self._header_height - bar.height()) / 2)

    def _body_center(self):
        """Vertical center of the node body below the header."""
        return (self._header_height + self._height) / 2

    def _ports_center(self, inputs, outputs, stacked):
        """Vertical center of the ports."""
        if not stacked:
            return self._body_center()
        rows = max(len(inputs), len(outputs))
        padding = defaults["nodes"]["padding"]
        return self._header_height + padding / 2 + self._port_spacing() * rows / 2

    def align_widgets(self):
        inputs, outputs, widgets, stacked = self._visible_items()
        if not widgets:
            return
        padding = defaults["nodes"]["padding"]
        if stacked:
            rows = max(len(inputs), len(outputs))
            y = self._header_height + padding * 1.5 + self._port_spacing() * rows
            for widget in widgets:
                rect = widget.boundingRect()
                widget.setPos((self._width - rect.width()) / 2, y)
                y += rect.height()
            return
        ports_width = self._ports_width(inputs, outputs) - padding
        left = ports_width if inputs else padding
        right = self._width - (ports_width if outputs else padding)
        y = self._body_center() - sum(w.boundingRect().height() for w in widgets) / 2
        for widget in widgets:
            rect = widget.boundingRect()
            x = left if not inputs else right - rect.width()
            widget.setPos(x, y)
            y += rect.height()

    def align_ports(self):
        """Spread the ports evenly around the vertical center of each side.

        The buttons of outputs form a column left of the output labels.
        """
        spacing = self._port_spacing()
        inputs, outputs, _, stacked = self._visible_items()
        center = self._ports_center(inputs, outputs, stacked)
        inset = defaults["nodes"]["label_inset"]
        bar_right = self._width - self._label_width(outputs) - inset - 4
        for ports, x in ((inputs, 0.0), (outputs, self._width)):
            y = center - spacing * (len(ports) - 1) / 2
            for port in ports:
                rect = port.boundingRect()
                port.setPos(x - rect.width() / 2, y - rect.height() / 2)
                bar = self.output_bars.get(port.name) if x else None
                if bar is not None:
                    bar_rect = bar.boundingRect()
                    bar.setPos(bar_right - bar_rect.width(), y - bar_rect.height() / 2)
                y += spacing
        visible = {port.name for port in outputs}
        for name, bar in self.output_bars.items():
            bar.setVisible(name in visible)

    def apply_font(self):
        """Take over a changed application font."""
        self._title_item.setFont(title_font())
        for port in self.ports:
            port.text.apply_font()
        if self.startable:
            self.start_button.setIconSize(icon_size(font=title_font()))
        self._drawing = True
        try:
            for proxy in (*self.widgets, *self.output_bars.values()):
                widget = proxy.widget()
                invalidate_layouts(widget)
                # The proxy would set a resized widget back to its own size.
                proxy.updateGeometry()
                proxy.resize(QSizeF(widget.sizeHint()))
        finally:
            self._drawing = False

    def draw_node(self):
        if self.scene() is None:
            logger.warning("Node not in scene.")
            return
        drawing, self._drawing = self._drawing, True
        try:
            self._update_header()
        finally:
            self._drawing = drawing
        width, height, header_height = self.calc_size()
        grown = width > self._width or height > self._height
        if (width, height, header_height) != (
            self._width,
            self._height,
            self._header_height,
        ):
            self.prepareGeometryChange()
        self._width, self._height = width, height
        self._header_height = header_height
        self._set_text_color()
        self.align_title()
        self.align_ports()
        self.align_widgets()
        self.update()
        if grown and self.viewer is not None:
            self.viewer.make_room(self)
