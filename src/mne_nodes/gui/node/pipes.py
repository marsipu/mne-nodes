import math
from itertools import pairwise

from qtpy.QtCore import QLineF, QPointF, QRectF, Qt
from qtpy.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from qtpy.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsTextItem,
)

from mne_nodes.gui.gui_theme import font_points, theme_color
from mne_nodes.gui.node.node_defaults import defaults
from mne_nodes.gui.node.routing import route_orthogonal


def parallel_paths(path: QPainterPath, count: int) -> list[QPainterPath]:
    """Return ``count`` paths next to each other along a path, e.g. one per route."""
    if count < 2:
        return [path]
    points: list[QPointF] = []
    for polygon in path.toSubpathPolygons():
        for point in (polygon.at(i) for i in range(polygon.count())):
            if not points or QLineF(points[-1], point).length() > 1e-3:
                points.append(point)
    if len(points) < 2:
        return [path]
    # Many lines move together to stay apart from other pipes.
    spacing = min(defaults["pipes"]["route_spacing"], 12 / (count - 1))
    normals = [
        QLineF(start, end).normalVector().unitVector()
        for start, end in pairwise(points)
    ]
    normals = [QPointF(line.dx(), line.dy()) for line in normals]
    shifts = []
    for before, after in zip([normals[0], *normals], [*normals, normals[-1]]):
        middle = before + after
        length = QPointF.dotProduct(middle, middle)
        # At a corner, the lines are further away to keep their distance.
        shifts.append(middle * (2 / length) if length > 0.5 else after)
    paths = []
    for index in range(count):
        offset = (index - (count - 1) / 2) * spacing
        line = QPainterPath(points[0] + shifts[0] * offset)
        for point, shift in zip(points[1:], shifts[1:], strict=True):
            line.lineTo(point + shift * offset)
        paths.append(line)
    return paths


class Pipe(QGraphicsPathItem):
    def __init__(self, input_port=None, output_port=None):
        """Initialize the pipe item.

        Parameters
        ----------
        input_port : Port | None
            Starting port for the pipe.
        output_port : Port | None
            Ending port for the pipe.

        Notes
        -----
        The method ``draw_path`` has to be called at least once after the
        pipe is added to the scene.
        """
        super().__init__()

        # init QGraphicsPathItem
        self.setZValue(-1)
        self.setAcceptHoverEvents(True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

        # Hidden attributes
        self._input_port = input_port
        self._output_port = output_port
        # Last orthogonal route (output to input port) for the routed layout.
        self._route = None
        self._style = defaults["pipes"]["style"]
        self._active = False
        self._highlight = False
        # Whether the path starts at an input, e.g. a live pipe from an input.
        self._reversed = False
        # The number of routes and the line of each
        self._n_routes = 1
        self._lines = [self.path()]

        # Arrow head pointing up (along -y), rotated along the data flow.
        size = 5.0
        self._poly = QPolygonF()
        self._poly.append(QPointF(-size, size))
        self._poly.append(QPointF(0.0, -size))
        self._poly.append(QPointF(size, size))
        self._poly.append(QPointF(0.0, size * 0.4))

        self._dir_pointer = QGraphicsPolygonItem(self)
        self._dir_pointer.setPolygon(self._poly)
        self._dir_pointer.setFlag(self.GraphicsItemFlag.ItemIsSelectable, False)

        self.set_pipe_styling(color=self.color, style=self.style)

    # --------------------------------------------------------------------------------------
    # Properties
    # --------------------------------------------------------------------------------------
    @property
    def input_port(self):
        return self._input_port

    @input_port.setter
    def input_port(self, port):
        self._input_port = port if hasattr(port, "connect_to") else None

    @property
    def output_port(self):
        return self._output_port

    @output_port.setter
    def output_port(self, port):
        self._output_port = port if hasattr(port, "connect_to") else None

    @property
    def color(self) -> QColor:
        """Color of the datatype flowing through the pipe."""
        if self._output_port is not None:
            return self._output_port.type_color()
        return theme_color("pipe")

    @property
    def style(self):
        return self._style

    @style.setter
    def style(self, style):
        self._style = style

    def set_routes(self, routes: list[str] | None) -> None:
        """Draw one line per route whose data flows through the pipe."""
        count = len(routes or [None])
        self.setToolTip(f"Routes: {', '.join(routes)}" if count > 1 else "")
        if count != self._n_routes:
            self.prepareGeometryChange()
            self._n_routes = count
            self._lines = parallel_paths(self.path(), count)
            self.update()

    # ----------------------------------------------------------------------------------
    # Qt methods
    # ----------------------------------------------------------------------------------
    def setPath(self, path):
        """Update the lines of the routes with the path."""
        super().setPath(path)
        self._lines = parallel_paths(path, self._n_routes)

    def boundingRect(self):
        """Include the lines of the routes next to the path."""
        rect = super().boundingRect()
        if self._n_routes < 2:
            return rect
        for line in self._lines:
            rect = rect.united(line.boundingRect())
        width = defaults["pipes"]["highlight_width"]
        return rect.adjusted(-width, -width, width, width)

    def hoverEnterEvent(self, event):
        self.activate()

    def hoverLeaveEvent(self, event):
        self.reset()
        if (
            self.input_port
            and self.output_port
            and (
                self.input_port.node.isSelected() or self.output_port.node.isSelected()
            )
        ):
            self.highlight()
        if self.isSelected():
            self.highlight()

    def itemChange(self, change, value):
        if change == self.GraphicsItemChange.ItemSelectedChange and self.scene():
            if value:
                self.highlight()
            else:
                self.reset()
        return super().itemChange(change, value)

    def paint(self, painter, option, widget):
        """Draw the connection line between nodes.

        Parameters
        ----------
        painter : QtGui.QPainter
            Painter used for drawing the item.
        option : QtGui.QStyleOptionGraphicsItem
            Option used to describe the parameters needed to draw.
        widget : QtWidgets.QWidget
            Unused.
        """
        painter.save()

        pen = self.pen()
        if not self.isEnabled() and not self._active:
            pen.setColor(theme_color("danger"))
            pen.setStyle(Qt.PenStyle.DotLine)
            pen.setWidthF(defaults["pipes"]["highlight_width"])

        painter.setPen(pen)
        painter.setBrush(self.brush())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for line in self._lines:
            painter.drawPath(line)

        # QPaintDevice: Cannot destroy paint device that is being painted.
        painter.restore()

    @staticmethod
    def _calc_distance(p1, p2):
        x = math.pow((p2.x() - p1.x()), 2)
        y = math.pow((p2.y() - p1.y()), 2)
        return math.sqrt(x + y)

    def _draw_direction_pointer(self):
        """Updates the pipe direction pointer arrow."""
        if not (self.input_port and self.output_port):
            self._dir_pointer.setVisible(False)
            return

        if not self.isEnabled() and not (self._active or self._highlight):
            color = theme_color("danger")
            self._dir_pointer.setPen(QPen(color, 1.0))
            self._dir_pointer.setBrush(color)

        path = self.path()
        length = path.length()
        # Hide the arrow on pipes too short to show it next to the ports.
        if length < 40:
            self._dir_pointer.setVisible(False)
            return
        middle = length / 2
        loc_pt = path.pointAtPercent(path.percentAtLength(middle - 2))
        tgt_pt = path.pointAtPercent(path.percentAtLength(middle + 2))
        radians = math.atan2(tgt_pt.y() - loc_pt.y(), tgt_pt.x() - loc_pt.x())
        # The arrow points along the data flow, from the output to the input.
        degrees = math.degrees(radians) + (-90 if self._reversed else 90)
        self._dir_pointer.setRotation(degrees)
        self._dir_pointer.setPos(path.pointAtPercent(path.percentAtLength(middle)))
        self._dir_pointer.setVisible(True)

    def draw_path(self, start_port, end_port=None, cursor_pos=None):
        """Draw the path between ports.

        Parameters
        ----------
        start_port : Port
            Port used to draw the starting point.
        end_port : Port | None
            Port used to draw the end point.
        cursor_pos : QtCore.QPointF | None
            Cursor position if specified; otherwise this is the draw end
            point.
        """
        if not start_port:
            return
        if end_port is not None and cursor_pos is None and start_port.port_type == "in":
            # Draw connected pipes from the output, along the data flow.
            start_port, end_port = end_port, start_port
        self._reversed = start_port.port_type == "in"

        # get start / end positions.
        pos1 = start_port.scenePos()
        pos1.setX(pos1.x() + (start_port.boundingRect().width() / 2))
        pos1.setY(pos1.y() + (start_port.boundingRect().height() / 2))
        if cursor_pos:
            pos2 = cursor_pos
        elif end_port:
            pos2 = end_port.scenePos()
            pos2.setX(pos2.x() + (start_port.boundingRect().width() / 2))
            pos2.setY(pos2.y() + (start_port.boundingRect().height() / 2))
        else:
            return

        # visibility check for connected pipe.
        if self.input_port and self.output_port:
            is_visible = all(
                [
                    self._input_port.isVisible(),
                    self._output_port.isVisible(),
                    self._input_port.node.isVisible(),
                    self._output_port.node.isVisible(),
                ]
            )
            self.setVisible(is_visible)

            # don't draw pipe if a port or node is not visible.
            if not is_visible:
                return

        line = QLineF(pos1, pos2)
        path = QPainterPath()

        path.moveTo(line.x1(), line.y1())

        if self.scene():
            layout = self.scene().viewer().pipe_layout
        else:
            layout = "straight"

        if layout == "routed":
            points = None
            if end_port is not None and cursor_pos is None:
                if self.scene().viewer().nodes_moving:
                    # Routing during a drag is costly and jumpy, so only move
                    # the existing route or draw a simple preview.
                    points = self._translated_route()
                    if points is None:
                        layout = "angle"
                else:
                    points = self.compute_route()
                    self._route = points
            if points is not None:
                if start_port.port_type != "out":
                    points = points[::-1]
                self._add_rounded_polyline(path, [QPointF(*p) for p in points])
            elif layout == "routed":
                layout = "curved"

        if layout == "straight":
            path.lineTo(pos2)
        elif layout == "curved":
            ctr_offset_x1, ctr_offset_x2 = pos1.x(), pos2.x()
            # Handles of half the distance keep the middle of the curve, where
            # the arrow sits, along the data flow instead of a vertical step.
            tangent = abs(ctr_offset_x1 - ctr_offset_x2) / 2
            max_width = start_port.node.boundingRect().width()
            tangent = min(tangent, max_width)
            if start_port.port_type == "in":
                ctr_offset_x1 -= tangent
                ctr_offset_x2 += tangent
            else:
                ctr_offset_x1 += tangent
                ctr_offset_x2 -= tangent

            ctr_point1 = QPointF(ctr_offset_x1, pos1.y())
            ctr_point2 = QPointF(ctr_offset_x2, pos2.y())
            path.cubicTo(ctr_point1, ctr_point2, pos2)
        elif layout == "angle":
            ctr_offset_x1, ctr_offset_x2 = pos1.x(), pos2.x()
            distance = abs(ctr_offset_x1 - ctr_offset_x2) / 2
            if start_port.port_type == "in":
                ctr_offset_x1 -= distance
                ctr_offset_x2 += distance
            else:
                ctr_offset_x1 += distance
                ctr_offset_x2 -= distance

            ctr_point1 = QPointF(ctr_offset_x1, pos1.y())
            ctr_point2 = QPointF(ctr_offset_x2, pos2.y())
            path.lineTo(ctr_point1)
            path.lineTo(ctr_point2)
            path.lineTo(pos2)
        self.setPath(path)

        self._draw_direction_pointer()

    @staticmethod
    def _port_center(port):
        rect = port.boundingRect()
        pos = port.scenePos()
        return pos.x() + rect.width() / 2, pos.y() + rect.height() / 2

    def compute_route(self):
        """Route this pipe around all other visible nodes.

        Returns
        -------
        list of tuple | None
            Orthogonal path points from the output to the input port or None
            if the pipe is not connected or no route was found.
        """
        out_port, in_port = self.output_port, self.input_port
        if out_port is None or in_port is None or self.scene() is None:
            return None
        viewer = self.scene().viewer()
        obstacles = [
            node.sceneBoundingRect().getCoords()
            for node in viewer.nodes.values()
            if node.isVisible() and node not in (out_port.node, in_port.node)
        ]
        return route_orthogonal(
            self._port_center(out_port),
            self._port_center(in_port),
            obstacles,
            out_port.node.sceneBoundingRect().getCoords(),
            in_port.node.sceneBoundingRect().getCoords(),
            margin=defaults["pipes"]["route_margin"],
        )

    def set_route(self, points):
        """Draw the pipe along the given route (from output to input port)."""
        self._route = [tuple(point) for point in points]
        self._reversed = False
        path = QPainterPath()
        self._add_rounded_polyline(path, [QPointF(*p) for p in self._route])
        self.setPath(path)
        self._draw_direction_pointer()

    def _translated_route(self):
        """Return the last route moved along with its ports.

        Returns None if the ports moved by different amounts (only one of the
        connected nodes is dragged).
        """
        route = self._route
        if not route:
            return None
        out_x, out_y = self._port_center(self.output_port)
        in_x, in_y = self._port_center(self.input_port)
        dx, dy = out_x - route[0][0], out_y - route[0][1]
        if abs(in_x - route[-1][0] - dx) > 1e-6 or abs(in_y - route[-1][1] - dy) > 1e-6:
            return None
        return [(x + dx, y + dy) for x, y in route]

    @staticmethod
    def _add_rounded_polyline(path, points, radius=10.0):
        """Add an orthogonal polyline with rounded corners to the path."""
        path.moveTo(points[0])
        for previous, corner, following in zip(points, points[1:], points[2:]):
            in_line = QLineF(corner, previous)
            out_line = QLineF(corner, following)
            r = min(radius, in_line.length() / 2, out_line.length() / 2)
            if r <= 0:
                path.lineTo(corner)
                continue
            in_line.setLength(r)
            out_line.setLength(r)
            path.lineTo(in_line.p2())
            path.quadTo(corner, out_line.p2())
        path.lineTo(points[-1])

    def reset_path(self):
        """Reset the pipe initial path position."""
        path = QPainterPath(QPointF(0.0, 0.0))
        self.setPath(path)
        self._draw_direction_pointer()

    def port_from_pos(self, pos, reverse=False):
        """Return the nearest port for a given scene position.

        Parameters
        ----------
        pos : QtCore.QPointF
            Current scene position.
        reverse : bool
            If ``True``, return the opposite port.

        Returns
        -------
        Port
            Port item.
        """
        inport_pos = self.input_port.scenePos()
        outport_pos = self.output_port.scenePos()
        input_dist = self._calc_distance(inport_pos, pos)
        output_dist = self._calc_distance(outport_pos, pos)
        if input_dist < output_dist:
            port = self.output_port if reverse else self.input_port
        else:
            port = self.input_port if reverse else self.output_port
        return port

    def set_pipe_styling(self, color, width=None, style=Qt.PenStyle.SolidLine):
        """Set the pipe styling.

        Parameters
        ----------
        color : QColor
            Color of the pipe.
        width : float | None
            Pipe width, by default from the node defaults.
        style : Qt.PenStyle
            Pipe style.
        """
        width = width or defaults["pipes"]["width"]
        pen = QPen(QColor(color), width, style)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.setPen(pen)
        self.setBrush(QBrush(Qt.BrushStyle.NoBrush))

        self._dir_pointer.setPen(QPen(QColor(color), 1.0))
        self._dir_pointer.setBrush(QColor(color))

    def activate(self):
        self._active = True
        self.set_pipe_styling(
            color=theme_color("accent"),
            width=defaults["pipes"]["highlight_width"],
            style=defaults["pipes"]["style"],
        )

    def active(self):
        return self._active

    def highlight(self):
        self._highlight = True
        color = QColor(self.color)
        color = color.lighter(125) if color.lightness() < 160 else color.darker(125)
        self.set_pipe_styling(
            color=color,
            width=defaults["pipes"]["highlight_width"],
            style=defaults["pipes"]["style"],
        )

    def highlighted(self):
        return self._highlight

    def reset(self):
        """Reset the pipe state and styling."""
        self._active = False
        self._highlight = False
        self.set_pipe_styling(color=self.color, style=self.style)
        self._draw_direction_pointer()

    def delete(self):
        # Remove pipe from connected_pipes in ports
        if self.input_port:
            self.input_port.connected_pipes.pop(self.output_port.id, None)
        if self.output_port:
            self.output_port.connected_pipes.pop(self.input_port.id, None)
        if self.scene():
            self.scene().removeItem(self)


class LivePipeItem(Pipe):
    """Live Pipe item used for drawing the live connection with the cursor."""

    def __init__(self):
        super().__init__()
        self.setZValue(4)

        self.style = Qt.PenStyle.DashLine
        self.set_pipe_styling(color=self.color, style=self.style)

        self.shift_selected = False

        self._idx_pointer = LivePipePolygonItem(self)
        self._idx_pointer.setPolygon(self._poly)

        self._idx_text = QGraphicsTextItem(self)
        font = self._idx_text.font()
        font.setPointSizeF(max(font.pointSizeF() - 2, 6))
        self._idx_text.setFont(font)

    @property
    def color(self) -> QColor:
        """Live pipes use the accent color of the theme."""
        return theme_color("accent")

    def hoverEnterEvent(self, event):
        """Re-implemented back to the base default behaviour or the pipe will
        lose it styling when another pipe is selected."""
        QGraphicsPathItem.hoverEnterEvent(self, event)

    def draw_path(self, start_port, end_port=None, cursor_pos=None, color=None):
        """Re-implemented to also update the index pointer arrow position.

        Parameters
        ----------
        start_port : Port
            Port used to draw the starting point.
        end_port : Port | None
            Port used to draw the end point.
        cursor_pos : QtCore.QPointF | None
            Cursor position if specified; otherwise this is the draw end
            point.
        color : list[int] | tuple[int, int, int] | None
            Override arrow index pointer color in ``(r, g, b)`` form.
        """
        self.set_pipe_styling(color=self.color, style=self.style)
        super().draw_path(start_port, end_port, cursor_pos)
        self.draw_index_pointer(start_port, cursor_pos, color)

    def draw_index_pointer(self, start_port, cursor_pos, color=None):
        """Update the index pointer arrow position and direction.

        Parameters
        ----------
        start_port : Port
            Start port item.
        cursor_pos : QtCore.QPoint
            Cursor scene position.
        color : QColor | None
            Override arrow index pointer color.
        """
        text_rect = self._idx_text.boundingRect()

        transform = QTransform()
        transform.translate(cursor_pos.x(), cursor_pos.y())
        text_pos = (
            cursor_pos.x() - (text_rect.width() / 2),
            cursor_pos.y() - (text_rect.height() * 1.25),
        )
        # Point along the data flow like the arrow in the middle of the pipe.
        path = self.path()
        p1, p2 = path.pointAtPercent(0.95), path.pointAtPercent(1.0)
        angle = math.degrees(math.atan2(p2.y() - p1.y(), p2.x() - p1.x()))
        transform.rotate(angle + (-90 if start_port.port_type == "in" else 90))
        self._idx_text.setPos(*text_pos)
        self._idx_text.setPlainText(f"{start_port.name}")
        self._idx_text.setDefaultTextColor(theme_color("text_muted"))

        self._idx_pointer.setPolygon(transform.map(self._poly))

        pen_color = QColor(color) if color is not None else theme_color("accent")
        self._idx_pointer.setPen(QPen(pen_color, 1.0))
        self._idx_pointer.setBrush(pen_color)


class LivePipePolygonItem(QGraphicsPolygonItem):
    """Custom live pipe polygon shape."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)

    def paint(self, painter, option, widget):
        """Draw the live pipe polygon.

        Parameters
        ----------
        painter : QtGui.QPainter
            Painter used for drawing the item.
        option : QtGui.QStyleOptionGraphicsItem
            Option used to describe the parameters needed to draw.
        widget : QtWidgets.QWidget
            Unused.
        """
        painter.save()
        painter.setBrush(self.brush())
        painter.setPen(self.pen())
        painter.drawPolygon(self.polygon())
        painter.restore()


class SlicerPipeItem(QGraphicsPathItem):
    """Base item used for drawing the pipe connection slicer."""

    def __init__(self):
        super().__init__()
        self.setZValue(5)

    def paint(self, painter, option, widget):
        """Draw the slicer pipe.

        Parameters
        ----------
        painter : QtGui.QPainter
            Painter used for drawing the item.
        option : QtGui.QStyleOptionGraphicsItem
            Option used to describe the parameters needed to draw.
        widget : QtWidgets.QWidget
            Unused.
        """
        color = theme_color("danger")
        p1 = self.path().pointAtPercent(0)
        p2 = self.path().pointAtPercent(1)
        size = 6.0
        offset = size / 2
        arrow_size = 4.0

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        font = painter.font()
        font.setPointSizeF(font_points(12))
        painter.setFont(font)
        text = "slice"
        text_x = painter.fontMetrics().width(text) / 2
        text_y = painter.fontMetrics().height() / 1.5
        text_pos = QPointF(p1.x() - text_x, p1.y() - text_y)
        text_color = QColor(color)
        text_color.setAlpha(80)
        painter.setPen(
            QPen(text_color, defaults["slicer"]["width"], Qt.PenStyle.SolidLine)
        )
        painter.drawText(text_pos, text)

        painter.setPen(
            QPen(color, defaults["slicer"]["width"], Qt.PenStyle.DashDotLine)
        )
        painter.drawPath(self.path())

        pen = QPen(color, defaults["slicer"]["width"], Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(color)

        rect = QRectF(p1.x() - offset, p1.y() - offset, size, size)
        painter.drawEllipse(rect)

        arrow = QPolygonF()
        arrow.append(QPointF(-arrow_size, arrow_size))
        arrow.append(QPointF(0.0, -arrow_size * 0.9))
        arrow.append(QPointF(arrow_size, arrow_size))

        transform = QTransform()
        transform.translate(p2.x(), p2.y())
        radians = math.atan2(p2.y() - p1.y(), p2.x() - p1.x())
        degrees = math.degrees(radians) - 90
        transform.rotate(degrees)

        painter.drawPolygon(transform.map(arrow))
        painter.restore()

    def draw_path(self, p1, p2):
        path = QPainterPath()
        path.moveTo(p1)
        path.lineTo(p2)
        self.setPath(path)
