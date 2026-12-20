from qtpy.QtCore import QLineF, Qt
from qtpy.QtGui import QPainter, QPen
from qtpy.QtWidgets import QGraphicsScene

from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.gui.node.node_defaults import defaults


class NodeScene(QGraphicsScene):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._grid_mode = defaults["viewer"]["grid_mode"]
        self._grid_size = defaults["viewer"]["grid_size"]
        self.apply_theme()

    def apply_theme(self):
        """Take the canvas colors from the current theme."""
        self.setBackgroundBrush(theme_color("canvas"))
        self.update()

    @property
    def grid_mode(self):
        return self._grid_mode

    @grid_mode.setter
    def grid_mode(self, mode=None):
        if mode is None:
            mode = defaults["viewer"]["grid_mode"]
        self._grid_mode = mode

    @property
    def grid_size(self):
        return self._grid_size

    @grid_size.setter
    def grid_size(self, size=None):
        if size is None:
            size = defaults["viewer"]["grid_size"]
        self._grid_size = size

    def _draw_grid(self, painter, rect, pen, grid_size):
        """Draw the grid lines in the scene.

        Parameters
        ----------
        painter : QPainter
            Painter object.
        rect : QRectF
            Scene rectangle.
        pen : QPen
            Pen object.
        grid_size : int
            Grid size.
        """
        left = int(rect.left())
        right = int(rect.right())
        top = int(rect.top())
        bottom = int(rect.bottom())

        first_left = left - (left % grid_size)
        first_top = top - (top % grid_size)

        lines = []
        lines.extend(
            [QLineF(x, top, x, bottom) for x in range(first_left, right, grid_size)]
        )
        lines.extend(
            [QLineF(left, y, right, y) for y in range(first_top, bottom, grid_size)]
        )

        painter.setPen(pen)
        painter.drawLines(lines)

    def _draw_dots(self, painter, rect, pen, grid_size):
        """Draw the grid dots in the scene.

        Parameters
        ----------
        painter : QPainter
            Painter object.
        rect : QRectF
            Scene rectangle.
        pen : QPen
            Pen object.
        grid_size : int
            Grid size.
        """
        zoom = self.viewer().get_zoom()
        if zoom < 0:
            grid_size = int(abs(zoom) / 0.3 + 1) * grid_size

        left = int(rect.left())
        right = int(rect.right())
        top = int(rect.top())
        bottom = int(rect.bottom())

        first_left = left - (left % grid_size)
        first_top = top - (top % grid_size)

        pen.setWidth(grid_size / 10)
        painter.setPen(pen)

        [
            painter.drawPoint(int(x), int(y))
            for x in range(first_left, right, grid_size)
            for y in range(first_top, bottom, grid_size)
        ]

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setBrush(self.backgroundBrush())

        if self._grid_mode == "dots":
            pen = QPen(theme_color("canvas_grid_major"), 0.65)
            self._draw_dots(painter, rect, pen, self._grid_size)

        elif self._grid_mode == "lines":
            zoom = self.viewer().get_zoom()
            if zoom > -0.5:
                pen = QPen(theme_color("canvas_grid"), 0.65)
                self._draw_grid(painter, rect, pen, self.grid_size)
            pen = QPen(theme_color("canvas_grid_major"), 0.65)
            self._draw_grid(painter, rect, pen, self.grid_size * 8)

        painter.restore()

    def mousePressEvent(self, event):
        selected_nodes = self.viewer().selected_nodes()
        if self.viewer():
            self.viewer().sceneMousePressEvent(event)
        super().mousePressEvent(event)
        keep_selection = any(
            [
                event.button() == Qt.MouseButton.MiddleButton,
                event.button() == Qt.MouseButton.RightButton,
                event.modifiers() == Qt.KeyboardModifier.AltModifier,
            ]
        )
        if keep_selection:
            for node in selected_nodes:
                node.setSelected(True)

    def mouseMoveEvent(self, event):
        if self.viewer():
            self.viewer().sceneMouseMoveEvent(event)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.viewer():
            self.viewer().sceneMouseReleaseEvent(event)
        super().mouseReleaseEvent(event)

    def viewer(self):
        return self.views()[0] if self.views() else None
