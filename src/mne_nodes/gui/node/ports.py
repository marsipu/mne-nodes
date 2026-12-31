import math
from collections import OrderedDict

from qtpy.QtCore import QRectF, Qt
from qtpy.QtGui import QColor, QPainter, QPen
from qtpy.QtWidgets import QApplication, QGraphicsItem, QGraphicsTextItem

from mne_nodes.backend.data_types import NAMED_TYPES, ports_match
from mne_nodes.gui.colors import datatype_color
from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.gui.node.node_defaults import defaults
from mne_nodes.gui.node.pipes import Pipe
from mne_nodes.logger import logger


def route_key(port) -> tuple:
    """Return the sort key of a converging route: its node from top to bottom."""
    x, y = port.node.xy_pos
    return y, x, port.node.name


def route_order(ports: list) -> list:
    """Return outputs converging on an input in their order on the canvas.

    The routes they start reach a node in this order, from top to bottom.
    """
    return sorted(ports, key=route_key)


class PortText(QGraphicsTextItem):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.apply_font()
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

    def apply_font(self):
        """Use the application font, slightly smaller."""
        font = QApplication.font()
        font.setPointSizeF(max(font.pointSizeF() - 1, 6))
        font.setItalic(self.font().italic())
        self.setFont(font)

    def set_italic(self, italic: bool) -> None:
        """Slant the text, or not."""
        font = self.font()
        font.setItalic(italic)
        self.setFont(font)


class Port(QGraphicsItem):
    """A graphical representation of a port in a node-based interface.

    This class represents a port which can be an input or output port of a node.
    It supports hover events, multiple connections, and connection compatibility checks.
    It also handles the drawing of the port and its connections.

    Parameters
    ----------
    node : Node
        The node this port is part of.
    name : str
        The name of the port.
    port_type : "in" | "out"
        The type of the port, can be either 'in' or 'out'.
    multi_connection : bool
        Whether the port supports multiple connections or not, defaults to False.
    accepted_ports : list
        List of port names that this port can connect to.
        If empty list, it can connect to any port. Used for ports without types.
    optional : bool, optional
        Whether the port is optional. Default is False.
    old_id : int, None, optional
        old id for reestablishing connections.
    types : list, optional
        The data types the port provides or accepts, see ``data_types``.
    same_as : str, optional
        The input whose data an output has the type of.
    """

    def __init__(
        self,
        node,
        name,
        port_type,
        multi_connection=False,
        accepted_ports=None,
        optional=False,
        old_id=None,
        types=None,
        same_as=None,
    ):
        super().__init__(node)

        # init Qt graphics item
        self.setAcceptHoverEvents(True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setFlag(self.GraphicsItemFlag.ItemIsSelectable, False)
        self.setFlag(self.GraphicsItemFlag.ItemSendsScenePositionChanges, True)
        self.setZValue(2)

        # init text item
        self.text = PortText(name, self)

        # (hidden) attributes
        self.node = node
        self.id = id(self)
        self.old_id = old_id
        self._name = name
        self._port_type = port_type
        self.multi_connection = multi_connection
        self.connected_ports = []
        self.connected_pipes = OrderedDict()
        self.accepted_ports = accepted_ports or []
        self.optional = optional
        self.types = types or []
        self.same_as = same_as

        self._width = defaults["ports"]["size"]
        self._height = defaults["ports"]["size"]
        self._hovered = False
        self._connection_highlight: bool | None = None

    def type_color(self) -> QColor:
        """Color of the port's datatype, or the neutral port color of the theme."""
        color = self.datatype_color()
        return QColor(color) if color is not None else theme_color("port")

    def datatype_color(self) -> str | None:
        """Color of the port's datatype, None if it is unknown."""
        return datatype_color(self.name, self.data_types() or self.accepted_ports)

    @property
    def optional(self) -> bool:
        """Whether the port can stay unconnected, which inputs show."""
        return self._optional

    @optional.setter
    def optional(self, optional: bool) -> None:
        self._optional = optional
        if self.port_type == "in":
            self.text.set_italic(optional)
        self.update_text_color()
        self.update()

    def update_text_color(self) -> None:
        """Use the color of the theme, a stronger one for required inputs."""
        required = self.port_type == "in" and not self.optional
        color = theme_color("node_text" if required else "text_muted")
        self.text.setDefaultTextColor(color)

    def update_datatype_color(self) -> None:
        """Repaint the port, e.g. after its name or accepted ports changed."""
        self.update()

    # --------------------------------------------------------------------------------------
    # Properties
    # --------------------------------------------------------------------------------------
    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        self._name = value
        self.text.setPlainText(value)
        self.update_datatype_color()

    @property
    def port_type(self):
        return self._port_type

    @port_type.setter
    def port_type(self, value):
        if value not in ["in", "out"]:
            raise ValueError(f"Invalid port type: {value}")
        self._port_type = value

    @property
    def width(self):
        return self._width

    @width.setter
    def width(self, width):
        width = max(width, defaults["ports"]["size"])
        self._width = width

    @property
    def height(self):
        return self._height

    @height.setter
    def height(self, height):
        height = max(height, defaults["ports"]["size"])
        self._height = height

    @property
    def hovered(self):
        return self._hovered

    @hovered.setter
    def hovered(self, hovered):
        self._hovered = hovered
        self.update()

    @property
    def connection_highlight(self):
        return self._connection_highlight

    @property
    def missing_connection(self) -> bool:
        """Whether a required input has no data connected and no value entered."""
        if self.port_type != "in" or self.optional:
            return False
        sources = self.connected_ports
        if getattr(self.node.viewer, "dataset_view", None) is not None:
            sources = self._sources()
        sources = self.node.split_sources(self, sources)[self.name]
        return not sources and not self.node.has_value(self.name)

    # --------------------------------------------------------------------------------------
    # Qt methods
    # --------------------------------------------------------------------------------------
    def boundingRect(self):
        # NodeViewer.port_position_scene() depends
        # on the position of boundingRect to be (0, 0).
        return QRectF(
            0.0, 0.0, self._width + defaults["ports"]["click_falloff"], self._height
        )

    def setPos(self, x, y):
        super().setPos(x, y)
        # Labels are inside the node, next to the port on its border.
        rect = self.boundingRect()
        text_rect = self.text.boundingRect()
        inset = defaults["nodes"]["label_inset"]
        if self.port_type == "in":
            text_x = rect.width() / 2 + inset - 4
        else:
            text_x = rect.width() / 2 - inset + 4 - text_rect.width()
        self.text.setPos(text_x, (rect.height() - text_rect.height()) / 2)

    def paint(self, painter, option, widget=None):
        """Draw the port as a ring, filled when connected.

        The ring of optional inputs is dashed until they are connected.

        Parameters
        ----------
        painter : QtGui.QPainter
            Painter used for drawing the item.
        option : QtGui.QStyleOptionGraphicsItem
            Option used to describe the parameters needed to draw.
        widget : QtWidgets.QWidget, optional
            Unused.
        """
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        center = self.boundingRect().center()
        radius = defaults["ports"]["radius"]
        color = self.type_color()
        fill = color if self.connected_pipes else theme_color("node")
        if self._connection_highlight is not None:
            radius *= defaults["ports"]["highlight_scale"]
            color = theme_color("success" if self._connection_highlight else "danger")
            fill = color
        elif self.missing_connection:
            color = theme_color("danger")
        if self._hovered or self._connection_highlight:
            halo = QColor(color)
            halo.setAlphaF(0.3)
            painter.setPen(QPen(halo, 4.0))
            painter.setBrush(fill)
            painter.drawEllipse(center, radius + 2, radius + 2)
        pen = QPen(color, 2.0)
        if self.port_type == "in" and self.optional and not self.connected_pipes:
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            # Six dashes around the ring, in units of the width of the pen
            dash = 2 * math.pi * radius / pen.widthF() / 6
            pen.setDashPattern([0.55 * dash, 0.45 * dash])
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawEllipse(center, radius, radius)
        painter.restore()

    def redraw_connected_pipes(self):
        if len(self.connected_pipes) == 0:
            return
        for pipe in self.connected_pipes.values():
            if self.port_type == "in":
                pipe.draw_path(self, pipe.output_port)
            elif self.port_type == "out":
                pipe.draw_path(pipe.input_port, self)

    def itemChange(self, change, value):
        if change == self.GraphicsItemChange.ItemScenePositionHasChanged:
            self.redraw_connected_pipes()
            scene = self.scene()
            viewer = scene.viewer() if scene is not None else None
            if viewer is not None and hasattr(viewer, "schedule_pipe_redraw"):
                viewer.schedule_pipe_redraw()
        return super().itemChange(change, value)

    def hoverEnterEvent(self, event):
        self._hovered = True
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hovered = False
        super().hoverLeaveEvent(event)

    # --------------------------------------------------------------------------------------
    # Logic methods
    # --------------------------------------------------------------------------------------
    def to_dict(self):
        port_dict = {
            "name": self.name,
            "port_type": self.port_type,
            "multi_connection": self.multi_connection,
            "accepted_ports": self.accepted_ports,
            "old_id": self.id,
        }
        if self.types:
            port_dict["types"] = self.types
        return port_dict

    def add_accepted_ports(self, ports):
        if isinstance(ports, list):
            self.accepted_ports.extend(ports)
        elif isinstance(ports, str):
            self.accepted_ports.append(ports)
        else:
            raise TypeError("Invalid port type")
        self.update_datatype_color()

    def set_connection_highlight(self, accepted: bool | None = None):
        """Set the temporary live-connection highlight state for this port."""
        self._connection_highlight = accepted
        self.update()

    def connected(self, target_port):
        """Check whether the specified port is connected to this port.

        Parameters
        ----------
        target_port : Port | str | int
            Port object, port name, or port id.

        Returns
        -------
        bool
            ``True`` when the port is connected, otherwise ``False``.
        """
        if isinstance(target_port, str):
            if target_port in [port.name for port in self.connected_ports]:
                return True
        elif isinstance(target_port, int):
            if target_port in [port.id for port in self.connected_ports]:
                return True
        elif isinstance(target_port, Port):
            if target_port in self.connected_ports:
                return True
        else:
            logger.warning(
                "Invalid port type for connection check "
                "(only port object, port name or port id accepted)."
            )
        return False

    def _source(self):
        """Return the input an output has the data type of, if any."""
        if self.same_as is None:
            return None
        return next((p for p in self.node.inputs if p.name == self.same_as), None)

    def data_types(self) -> list[str]:
        """Return the data types, for ``same_as`` those of the connected data."""
        source = self._source()
        if source is not None:
            connected = [t for p in source.connected_ports for t in p.data_types()]
            if connected:
                return list(dict.fromkeys(connected))
        if self.types:
            return self.types
        # E.g. "eeg" of the input node, if the name stands for a single type
        named = NAMED_TYPES.get(self.name.lower(), ())
        return list(named) if len(named) == 1 else []

    @property
    def type_open(self) -> bool:
        """Whether the data type depends on an input which isn't connected yet."""
        source = self._source()
        if source is None:
            return False
        ports = source.connected_ports
        return not ports or any(port.type_open for port in ports)

    def plot_type(self) -> str | None:
        """Return the type of the data for plot nodes, see ``Controller.data_type``."""
        return self.node.ct.data_type(self.name, self.accepted_ports, self.data_types())

    def connected_types(self) -> list[str]:
        """Return the data types of the first output connected to an input."""
        for port in self.execution_connected_ports:
            return port.data_types()
        return []

    def _dependent_outputs(self) -> list:
        """Return the outputs with the data type of this input."""
        return [p for p in self.node.outputs if p.same_as == self.name]

    def port_meta(self, types=None) -> dict:
        """Return the metadata deciding what the port can be connected to."""
        if types is None:
            types = self.data_types() if self.types else []
        return {"types": types, "accepted_ports": self.accepted_ports}

    def _fits_downstream(self, types: list[str]) -> bool:
        """Whether nodes after this input also accept its new data types."""
        return all(
            ports_match(
                output.name, output.port_meta(types), port.name, port.port_meta()
            )
            and port._fits_downstream(types)
            for output in self._dependent_outputs()
            for port in output.connected_ports
            # Plot nodes adapt to other data.
            if port.node.accepts(port, output) is None
        )

    def refresh_types(self) -> None:
        """Update the outputs whose data type depends on this input."""
        for output in self._dependent_outputs():
            output.update()
            for port in output.connected_ports:
                port.node.connection_changed(port)
                port.refresh_types()

    def _fits(self, port) -> bool:
        """Whether the data types of an output and an input fit."""
        output, input_ = (self, port) if self.port_type == "out" else (port, self)
        # Some nodes decide it themselves, e.g. plot nodes by their views.
        fits = input_.node.accepts(input_, output)
        if fits is None:
            meta = output.port_meta()
            fits = ports_match(output.name, meta, input_.name, input_.port_meta())
        if not fits:
            return False
        types = output.data_types()
        return not types or input_._fits_downstream(types)

    def compatible(self, port, verbose=True):
        """Check whether the specified port is compatible with this port.

        Parameters
        ----------
        port : Port
            Port to test.
        verbose : bool
            Whether to log compatibility details.

        Returns
        -------
        bool
            ``True`` if the ports are compatible, otherwise ``False``.
        """
        # check if the ports are the same.
        if self is port:
            if verbose:
                logger.debug("Can't connect the same port.")
        # check if the ports are from the same node.
        elif self.node is port.node:
            if verbose:
                logger.debug("Can't connect ports from the same node.")
        # check if the ports are from the same type (can't connect input to input).
        elif self.port_type == port.port_type:
            if verbose:
                logger.debug("Can't connect the same port type.")
        # check if the ports are already connected.
        elif self.connected(port):
            if verbose:
                logger.debug("Ports are already connected.")
        # check if the ports are compatible.
        elif not self._fits(port):
            if verbose:
                logger.debug("Ports are not compatible.")
        else:
            if verbose:
                logger.debug("Ports are compatible.")
            return True
        return False

    def connect_to(self, target_port=None):
        """Create a connection to the specified port.

        Parameters
        ----------
        target_port : Port | None
            Target port.

        Notes
        -----
        Emits the :attr:`NodeGraph.port_connected` signal from the parent
        node graph.
        """
        if target_port is None:
            for pipe in self.connected_pipes.values():
                pipe.delete()
            logger.debug("No target port specified.")
            return

        # validate accept connection.
        if not self.compatible(target_port):
            return

        # Remove existing connections from this port and the target port,
        # if not multi-connection.
        for port in [self, target_port]:
            if not port.multi_connection and len(port.connected_ports) > 0:
                for d_port in list(port.connected_ports):
                    port.disconnect_from(d_port)

        # Add to connected_ports
        for port, trg_port in [(self, target_port), (target_port, self)]:
            if trg_port not in port.connected_ports:
                port.connected_ports.append(trg_port)

        if self.port_type == "in":
            input_port = self
            output_port = target_port
        else:
            input_port = target_port
            output_port = self
        output_port.node.update_hidden_outputs()
        # Draw pipe
        if self.scene():
            pipe = Pipe(input_port, output_port)
            input_port.connected_pipes[output_port.id] = pipe
            output_port.connected_pipes[input_port.id] = pipe
            self.scene().addItem(pipe)
            pipe.draw_path(input_port, output_port)
            if self.node.isSelected() or target_port.node.isSelected():
                pipe.highlight()
            if not self.node.isVisible() or not target_port.node.isVisible():
                pipe.hide()
        else:
            logger.warning(
                f"Scene not found, could not draw pipe from "
                f"{self.name} to {target_port.name}."
            )

        # Emit Signal
        self.node.viewer.PortConnected.emit(input_port, output_port)

        input_port.refresh_types()
        input_port.node.connection_changed(input_port)
        input_port.node.update()
        self.update()
        target_port.update()
        logger.debug(
            f"Connected {self.node.name}/{self.name} to "
            f"{target_port.node.name}/{target_port.name}"
        )

    def _sources(self) -> list:
        """Return the outputs an input uses, only of one dataset if there are more."""
        viewer = self.node.viewer
        sources = self.connected_ports
        if getattr(viewer, "uses_datasets", False):
            sources = viewer.dataset_sources(self)
        return self.node.used_sources(sources, self)

    @property
    def execution_connected_ports(self):
        """Return the connected ports, outputs converging on an input in route order.

        See ``route_order``. Outputs a report doesn't use now are left out, see
        ``FunctionNode.used_sources``. Of several datasets, only the connections of
        one are returned, see ``NodeViewer.view_dataset``.
        """
        if self.port_type == "out":
            viewer = self.node.viewer
            targets = self.connected_ports
            if getattr(viewer, "uses_datasets", False):
                targets = viewer.dataset_targets(self)
            return [port for port in targets if self in port._sources()]
        sources = self._sources()
        return route_order(sources) if len(sources) > 1 else sources

    def disconnect_from(self, target_port=None):
        """Disconnect from the specified port.

        Parameters
        ----------
        target_port : Port | None
            Target port.

        Notes
        -----
        Emits the :attr:`NodeGraph.port_disconnected` signal from the parent
        node graph.
        """
        if not target_port:
            return

        # Remove ids from connected ports of this port and the target port.
        for port, trg_port in [(self, target_port), (target_port, self)]:
            port.connected_ports.remove(trg_port)

        # Remove the pipe connected to target_port
        rm_pipe = self.connected_pipes.pop(target_port.id, None)
        if rm_pipe is not None:
            rm_pipe.delete()
        (self if self.port_type == "out" else target_port).node.update_hidden_outputs()
        input_port = self if self.port_type == "in" else target_port

        # emit signal
        if self.port_type == "in":
            self.node.viewer.PortDisconnected.emit(self, target_port)
        else:
            self.node.viewer.PortDisconnected.emit(target_port, self)

        input_port = self if self.port_type == "in" else target_port
        input_port.refresh_types()
        input_port.node.connection_changed(input_port)
        input_port.node.update()
        self.update()
        target_port.update()
        logger.debug(
            f"Disconnected {self.node.name}/{self.name} from "
            f"{target_port.node.name}/{target_port.name}"
        )

    def clear_connections(self):
        """Disconnect from all port connections and emit the
        :attr:`NodeGraph.port_disconnected` signals from the node graph."""
        # Copy to avoid iteration failure
        remove_ports = list(self.connected_ports)
        for port in remove_ports:
            self.disconnect_from(port)
