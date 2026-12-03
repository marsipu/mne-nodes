from collections import OrderedDict

import qtawesome as qta
from qtpy.QtCore import QRectF, Qt
from qtpy.QtGui import QColor, QPainterPath, QPen
from qtpy.QtWidgets import (
    QCheckBox,
    QGraphicsItem,
    QGraphicsProxyWidget,
    QGraphicsTextItem,
    QHBoxLayout,
    QPushButton,
    QWidget,
)

from mne_nodes.gui.gui_utils import format_color
from mne_nodes.gui.node.node_defaults import defaults
from mne_nodes.gui.node.ports import Port
from mne_nodes.logger import logger


class NodeTextItem(QGraphicsTextItem):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)


class NodeProxyWidget(QGraphicsProxyWidget):
    """Proxy widget that notifies its node when its own size changes."""

    def __init__(self, node, parent=None):
        super().__init__(parent)
        self._node = node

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
    checkbox : str | None
        If a string is provided add a checkbox with that name. Default is None (no checkbox).
    startable : bool, optional
        If True, the node has a start button. Default is False.
    deletable: bool, optional
        If True, the node can be deleted. Default is True.
    """

    def __init__(
        self,
        ct,
        name=None,
        ports=None,
        old_id=None,
        checkbox=None,
        startable=False,
        deletable=True,
    ):
        self.ct = ct
        # Initialize QGraphicsItem
        super().__init__()
        self.setFlags(
            self.GraphicsItemFlag.ItemIsSelectable | self.GraphicsItemFlag.ItemIsMovable
        )
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setZValue(1)

        # Initialize hidden attributes for properties (with node_defaults)
        self._name = name
        self.old_id = old_id
        self.id = id(self)
        self.checkbox = checkbox
        self.startable = startable
        self.deletable = deletable

        self._width = defaults["nodes"]["width"]
        self._height = defaults["nodes"]["height"]
        self._color = defaults["nodes"]["color"]
        self._selected_color = defaults["nodes"]["selected_color"]
        self._border_color = defaults["nodes"]["border_color"]
        self._selected_border_color = defaults["nodes"]["selected_border_color"]
        self._text_color = defaults["nodes"]["text_color"]
        self._dirty = False

        self._title_item = NodeTextItem(self._name, self)
        self._inputs = OrderedDict()
        self._outputs = OrderedDict()
        self._widgets = []

        # Initialize iports
        ports = ports or []
        # If old id is added for reestablishing connections
        if isinstance(ports, dict):
            for port_kwargs in ports.values():
                self.add_port(**port_kwargs)
        else:
            for port_kwargs in ports:
                self.add_port(**port_kwargs)

        # Initialize checkbox if checkable
        # Subclasses can add further widgets next to it to checkbox_bar.
        if self.checkbox:
            self.checkbox_widget = QCheckBox(self.checkbox)
            self.checkbox_bar = QWidget()
            bar_layout = QHBoxLayout(self.checkbox_bar)
            bar_layout.setContentsMargins(0, 0, 0, 0)
            bar_layout.addWidget(self.checkbox_widget)
            self.checkbox_proxy = NodeProxyWidget(self, self)
            self.checkbox_proxy.setWidget(self.checkbox_bar)
        else:
            self.checkbox_widget = None
            self.checkbox_bar = None
            self.checkbox_proxy = None

        # Initialize play-button
        if self.startable:
            self.start_button = QPushButton()
            self.start_button.setFixedSize(24, 22)
            self.start_button.setIcon(qta.icon("fa6s.play"))
            self.start_button.setToolTip("Start from Node")
            self.start_button.clicked.connect(self.start_clicked)
            self.start_button_proxy = NodeProxyWidget(self, self)
            self.start_button_proxy.setWidget(self.start_button)
        else:
            self.start_button = None
            self.start_button_proxy = None

    def __repr__(self):
        des, _ = self.get_description()
        return (
            f"{des['name']} ({des['class']}), "
            f"inputs: {len(des['inputs'])} ({[*des['inputs']]}), "
            f"outputs: {len(des['outputs'])} ({[*des['outputs']]}), "
        )

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, name):
        self._name = name
        self._title_item.setPlainText(name)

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
    def color(self):
        return self._color

    @color.setter
    def color(self, color):
        self._color = format_color(color)
        self.update()

    @property
    def dirty(self):
        """Whether this node needs to be rerun."""
        return self._dirty

    @dirty.setter
    def dirty(self, dirty):
        self._dirty = bool(dirty)
        self.update()

    @property
    def selected_color(self):
        return self._selected_color

    @selected_color.setter
    def selected_color(self, color):
        self._selected_color = format_color(color)
        self.update()

    @property
    def border_color(self):
        return self._border_color

    @border_color.setter
    def border_color(self, color):
        self._border_color = format_color(color)
        self.update()

    @property
    def selected_border_color(self):
        return self._selected_border_color

    @selected_border_color.setter
    def selected_border_color(self, color):
        self._selected_border_color = format_color(color)
        self.update()

    @property
    def text_color(self):
        return self._text_color

    @text_color.setter
    def text_color(self, color):
        self._text_color = format_color(color)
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
        include_accepted=False,
        accepted_ports=None,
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
            own ``accepted_ports`` contains ``port_name``, or (if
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
                if include_accepted:
                    accepted_matches = [
                        p
                        for p in port_list
                        if (p.accepted_ports and port_name in p.accepted_ports)
                        or (accepted_ports and p.name in accepted_ports)
                    ]
                    if accepted_matches:
                        return accepted_matches[0]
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

    def input(self, **port_kwargs):
        """Get input port by the name, index, id, or old id as in port()."""
        return self.port(port_type="in", **port_kwargs)

    def output(self, **port_kwargs):
        """Get output port by the name, index, id, or old id as in port()."""
        return self.port(port_type="out", **port_kwargs)

    def connected_nodes(self, port_id=None):
        """Returns all nodes connected to the node.

        Parameters
        ----------
        port_id : int, None
            If None, returns all connected nodes from all ports.

        Returns
        -------
        dict
            List of nodes connected to the node. If port_id is provided,
            returns nodes connected to the specified port.
        """
        nodes = OrderedDict()
        if port_id is None:
            # Return all connected nodes from all ports
            for port in self.inputs + self.outputs:
                nodes[port.id] = [cp.node for cp in port.connected_ports]
            return nodes
        else:
            port = self.port(port_id=port_id)
            nodes[port.id] = [cp.node for cp in port.connected_ports]

        return nodes

    def connected_input_nodes(self):
        """Returns all nodes connected from the input ports.

        Returns:
        --------
        dict or list
            dict: {<input_port_id>: <node_list>}
            Returns a dictionary with input port ids as keys and lists of connected nodes
        """
        nodes = OrderedDict()
        for p in self.inputs:
            nodes[p.id] = [cp.node for cp in p.connected_ports]

        return nodes

    def connected_output_nodes(self):
        """Returns all nodes connected from the output ports.

        Returns:
        --------
        dict or list
            dict: {<output_port_id>: <node_list>}
            Returns a dictionary with output port ids as keys and lists of connected nodes
        """
        nodes = OrderedDict()
        for p in self.outputs:
            nodes[p.id] = [cp.node for cp in p.connected_ports]

        return nodes

    def downstream_node_dict(self, port_id=None):
        """Returns all nodes downstream from the nodes."""
        down_dict = OrderedDict()
        if port_id is None:
            connected_nodes = self.connected_output_nodes()
        else:
            connected_nodes = self.connected_nodes(port_id=port_id)
        for connected_port_id, nodes in connected_nodes.items():
            down_dict[connected_port_id] = {}
            for node in nodes:
                down_dict[connected_port_id][node.id] = node.downstream_node_dict()

        return down_dict

    def upstream_node_dict(self, port_id=None):
        """Returns all nodes upstream from the nodes."""
        up_dict = OrderedDict()
        if port_id is None:
            connected_nodes = self.connected_input_nodes()
        else:
            connected_nodes = self.connected_nodes(port_id=port_id)
        for connected_port_id, nodes in connected_nodes.items():
            up_dict[connected_port_id] = {}
            for node in nodes:
                up_dict[connected_port_id][node.id] = node.upstream_node_dict()

        return up_dict

    def connected_inputs(self):
        """Returns connected inputs by name."""
        inputs = {
            p.name: [cp.node.name for cp in p.connected_ports] for p in self.inputs
        }

        return inputs

    def connected_input_ports(self):
        """Returns connected input ports mapping input port name to list of connected upstream port names."""
        return {p.name: [cp.name for cp in p.connected_ports] for p in self.inputs}

    def connected_outputs(self):
        """Returns connected outputs by name."""
        outputs = {
            p.name: [cp.node.name for cp in p.connected_ports] for p in self.outputs
        }

        return outputs

    def connected_output_ports(self):
        """Returns connected output ports mapping output port name to list of connected downstream port names."""
        return {p.name: [cp.name for cp in p.connected_ports] for p in self.outputs}

    def get_description(self):
        """Returns node description."""
        description = {
            "name": self.name,
            "class": self.__class__.__name__,
            "inputs": self.connected_inputs(),
            "input_ports": self.connected_input_ports(),
            "dataset_inputs": [
                port.name
                for port in self.inputs
                if port.connected_ports
                and all(
                    getattr(cp.node, "provides_dataset", False)
                    for cp in port.connected_ports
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
            target = func_meta.get("target", None)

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

    def _on_proxywidget_resized(self):
        """Update node geometry and auto-layout after embedded widget resize."""
        if self.scene() is None:
            return

        old_size = (self.width, self.height)
        self.draw_node()
        if (self.width, self.height) == old_size:
            return

        viewer = self.viewer
        if viewer is not None:
            viewer.auto_layout_nodes(nodes=list(viewer.nodes.values()))

    def delete(self):
        """Remove node and owned graphics/widget objects from the scene."""
        # Remove ports and any connected pipes first.
        self.clear_ports()

        # Explicitly detach embedded widgets from proxy items to avoid
        # lingering QWidget ownership chains during Qt teardown.
        proxy_widgets = list(self.widgets)
        if self.checkbox_proxy is not None:
            proxy_widgets.append(self.checkbox_proxy)
        if self.start_button_proxy is not None:
            proxy_widgets.append(self.start_button_proxy)

        for proxy in proxy_widgets:
            if proxy is None:
                continue
            widget = proxy.widget()
            if widget is not None:
                proxy.setWidget(None)
                widget.deleteLater()
            proxy.setParentItem(None)
            if proxy.scene() is not None:
                proxy.scene().removeItem(proxy)

        self.widgets.clear()
        self.checkbox_proxy = None
        self.checkbox_widget = None
        self.checkbox_bar = None
        self.start_button_proxy = None
        self.start_button = None

        if self.scene() is not None:
            self.scene().removeItem(self)

    def isChecked(self):
        if self.checkbox_widget is not None:
            return self.checkbox_widget.isChecked()
        else:
            return False

    def setChecked(self, checked):
        if self.checkbox_widget is not None:
            self.checkbox_widget.setChecked(checked)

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

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # base background.
        margin = 1.0
        rect = self.boundingRect()
        rect = QRectF(
            rect.left() + margin,
            rect.top() + margin,
            rect.width() - (margin * 2),
            rect.height() - (margin * 2),
        )

        radius = 4.0
        painter.setBrush(QColor(*self.color))
        painter.drawRoundedRect(rect, radius, radius)

        if any(port.missing_connection for port in self.inputs):
            painter.setBrush(QColor(*defaults["nodes"]["missing_input_color"]))
            painter.drawRoundedRect(rect, radius, radius)

        # light overlay on background when selected.
        if self.isSelected():
            painter.setBrush(QColor(*self.selected_color))
            painter.drawRoundedRect(rect, radius, radius)

        # node name background.
        padding = 3.0, 2.0
        text_rect = self._title_item.boundingRect()
        text_rect = QRectF(
            text_rect.x() + padding[0],
            rect.y() + padding[1],
            rect.width() - padding[0] - margin,
            text_rect.height() - (padding[1] * 2),
        )
        if self.isSelected():
            painter.setBrush(QColor(*self.selected_color))
        else:
            painter.setBrush(QColor(0, 0, 0, 80))
        painter.drawRoundedRect(text_rect, 3.0, 3.0)

        # node border
        if self.isSelected():
            border_width = 1.2
            border_color = QColor(*self.selected_border_color)
        elif self.dirty:
            border_width = 2.0
            border_color = QColor(*defaults["nodes"]["dirty_border_color"])
        else:
            border_width = 0.8
            border_color = QColor(*self.border_color)

        border_rect = QRectF(rect.left(), rect.top(), rect.width(), rect.height())

        pen = QPen(border_color, border_width)
        pen.setCosmetic(True)
        path = QPainterPath()
        path.addRoundedRect(border_rect, radius, radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawPath(path)

        painter.restore()

    def mousePressEvent(self, event):
        """Re-implemented to ignore the event when the left mouse button
        is over the port collision area.

        Parameters
        ----------
        event : QtWidgets.QGraphicsSceneMouseEvent
            Mouse event.
        """
        if event.button() == Qt.MouseButton.LeftButton:
            for p in self.inputs + self.outputs:
                if p.hovered:
                    event.ignore()
                    return
        super().mousePressEvent(event)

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

    def _set_base_size(self, add_w=0.0, add_h=0.0):
        """Set the initial base size for the node.

        Parameters
        ----------
        add_w : float
            Additional width to add.
        add_h : float
            Additional height to add.
        """
        width, height = self.calc_size(add_w, add_h)
        if (width, height) != (self.width, self.height):
            self.prepareGeometryChange()
        self.width, self.height = width, height

    def _set_text_color(self, color):
        """Set text color.

        Parameters
        ----------
        color : tuple
            Color value in ``(r, g, b, a)`` format.
        """
        for port in self.inputs + self.outputs:
            port.text_color = color
        self._title_item.setDefaultTextColor(QColor(*color))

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
    def _get_ports_size(ports):
        width = 0.0
        height = 0.0
        for port in ports:
            if not port.isVisible():
                continue
            port_width = port.boundingRect().width() / 2
            text_width = port.text.boundingRect().width()
            width = max([width, port_width + text_width])
            height += port.boundingRect().height()
        return width, height

    def calc_size(self, add_w=0.0, add_h=0.0):
        # width, height from node name text.
        title_width = self._title_item.boundingRect().width()
        title_height = self._title_item.boundingRect().height()

        # width, height from node ports.
        input_width, input_height = self._get_ports_size(self.inputs)

        # width, height from outputs
        output_width, output_height = self._get_ports_size(self.outputs)

        # width, height from node embedded widgets.
        widget_width = 0.0
        widget_height = 0.0
        for proxy_widget in self.widgets:
            if not proxy_widget.isVisible():
                continue
            w_width = proxy_widget.boundingRect().width()
            w_height = proxy_widget.boundingRect().height()
            widget_width = max([widget_width, w_width])
            widget_height += w_height

        width = input_width + output_width
        height = max([title_height, input_height, output_height, widget_height])
        # add additional width for node widget.
        if widget_width:
            width += widget_width
        # add padding if no inputs or outputs.
        if not self.inputs or not self.outputs:
            width += 10
        # add bottom margin for node widget.
        if widget_height:
            height += 10

        width += add_w
        height += add_h

        width = max([width, title_width])

        return width, height

    def align_title(self):
        rect = self.boundingRect()
        text_rect = self._title_item.boundingRect()
        x = rect.center().x() - (text_rect.width() / 2)
        self._title_item.setPos(x, rect.y())

    def align_widgets(self, v_offset=0.0):
        if not self.widgets:
            return
        rect = self.boundingRect()
        y = rect.y() + v_offset
        inputs = [p for p in self.inputs if p.isVisible()]
        outputs = [p for p in self.outputs if p.isVisible()]
        for widget in self.widgets:
            if not widget.isVisible():
                continue
            widget_rect = widget.boundingRect()
            if not inputs:
                x = rect.left() + 10
            elif not outputs:
                x = rect.right() - widget_rect.width() - 10
            else:
                x = rect.center().x() - (widget_rect.width() / 2)
            widget.setPos(x, y)
            y += widget_rect.height()

    def align_ports(self, v_offset=0.0):
        width = self._width
        spacing = 1

        # adjust input position
        inputs = [p for p in self.inputs if p.isVisible()]
        if inputs:
            port_width = inputs[0].boundingRect().width()
            port_height = inputs[0].boundingRect().height()
            port_x = (port_width / 2) * -1
            port_y = v_offset
            for port in inputs:
                port.setPos(port_x, port_y)
                port_y += port_height + spacing

        # adjust output position
        outputs = [p for p in self.outputs if p.isVisible()]
        if outputs:
            port_width = outputs[0].boundingRect().width()
            port_height = outputs[0].boundingRect().height()
            port_x = width - (port_width / 2)
            port_y = v_offset
            for port in outputs:
                port.setPos(port_x, port_y)
                port_y += port_height + spacing

    def draw_node(self):
        if self.scene():
            height = self._title_item.boundingRect().height() + 4

            # setup initial base size.
            self._set_base_size(add_h=height)
            # set text color when node is initialized.
            self._set_text_color(self.text_color)

            # --- set the initial node layout ---
            # align title text
            self.align_title()
            # arrange input and output ports.
            self.align_ports(v_offset=height)
            # arrange node widgets
            self.align_widgets(v_offset=height)
            # add checkbox top-right if supplied
            rect = self.boundingRect()
            if self.checkbox:
                x = rect.right() - self.checkbox_proxy.boundingRect().width() - 5
                y = rect.top() + 2
                self.checkbox_proxy.setPos(x, y)
            # add play button left next to title
            if self.startable:
                x = (
                    self._title_item.pos().x()
                    - self.start_button_proxy.boundingRect().width()
                    - 5
                )
                y = rect.top() + 5
                self.start_button_proxy.setPos(x, y)
            # Update the widget
            self.update()
        else:
            logger.warning("Node not in scene.")
