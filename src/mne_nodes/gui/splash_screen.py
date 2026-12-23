"""Splash screen that shows the progress while the application starts.

It is shown before MNE-Python and pandas are imported, so this module must not
import them, also not indirectly.
"""

from qtpy.QtCore import QPointF, QRectF, Qt
from qtpy.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
)
from qtpy.QtWidgets import QApplication, QWidget

from mne_nodes.gui.gui_theme import logo_path, theme_color

WIDTH, HEIGHT = 520, 340
RADIUS = 12
GRID_SIZE = 26
LOGO_SIZE = 236
LOGO_TOP = -8
# Ends of the pipes in the logo and their colors, see development/logo
LOGO_PIPES = (
    (8 / 512, 212 / 512, "#ffa11a"),
    (8 / 512, 378 / 512, "#ff6131"),
    (504 / 512, 295 / 512, "#17abff"),
)
# Colors of the progress bar, from the logo of MNE-Python
PROGRESS_COLORS = ("#ffa11a", "#ff6131", "#3162ff", "#00e5ff")


class SplashScreen(QWidget):
    """Show the logo as a node on the canvas and the progress of the start.

    This is no ``QSplashScreen``, because that blocks for a second when shown.

    Parameters
    ----------
    version : str
        The version shown below the name of the application.
    """

    def __init__(self, version: str) -> None:
        super().__init__(
            None, Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(WIDTH, HEIGHT)
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center() - self.rect().center())
        self._pixmap = self._background(version)
        self._message = ""
        self._progress = 0.0
        QApplication.instance().focusWindowChanged.connect(self._make_way)

    def show_step(self, message: str, progress: float) -> None:
        """Show what is done next and the progress so far, from 0 to 1."""
        self._message = message
        self._progress = progress
        # It may have been hidden for a dialog.
        self.show()
        self.repaint()
        QApplication.processEvents()

    def _make_way(self, window) -> None:
        """Hide while a dialog asks the user something, e.g. about a plugin."""
        if window is not None and window is not self.windowHandle():
            self.hide()

    @staticmethod
    def _background(version: str) -> QPixmap:
        """Draw everything that does not change."""
        ratio = QApplication.primaryScreen().devicePixelRatio()
        pixmap = QPixmap(round(WIDTH * ratio), round(HEIGHT * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        # Canvas with its grid
        card = QPainterPath()
        card.addRoundedRect(QRectF(0.5, 0.5, WIDTH - 1, HEIGHT - 1), RADIUS, RADIUS)
        painter.fillPath(card, theme_color("canvas"))
        painter.setClipPath(card)
        painter.setPen(QPen(theme_color("canvas_grid"), 1))
        for x in range(GRID_SIZE, WIDTH, GRID_SIZE):
            painter.drawLine(x, 0, x, HEIGHT)
        for y in range(GRID_SIZE, HEIGHT, GRID_SIZE):
            painter.drawLine(0, y, WIDTH, y)

        # Logo, whose pipes continue to the edges
        logo_rect = QRectF((WIDTH - LOGO_SIZE) / 2, LOGO_TOP, LOGO_SIZE, LOGO_SIZE)
        for x, y, color in LOGO_PIPES:
            start = logo_rect.topLeft() + QPointF(x * LOGO_SIZE, y * LOGO_SIZE)
            edge = QPointF(0 if x < 0.5 else WIDTH, start.y())
            pen = QPen(QColor(color), LOGO_SIZE * 16 / 512)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(start, edge)
        logo = QPixmap(logo_path())
        painter.drawPixmap(logo_rect, logo, QRectF(logo.rect()))

        # Name and version
        font = QFont(QApplication.font())
        font.setPixelSize(28)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(theme_color("text"))
        center = Qt.AlignmentFlag.AlignCenter
        painter.drawText(QRectF(0, 204, WIDTH, 38), center, "MNE-Nodes")
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(theme_color("text_muted"))
        painter.drawText(QRectF(0, 242, WIDTH, 20), center, f"Version {version}")

        painter.setClipping(False)
        painter.setPen(QPen(theme_color("border_strong"), 1))
        painter.drawPath(card)
        painter.end()
        return pixmap

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the current step and the progress bar."""
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(QApplication.font())
        font.setPixelSize(14)
        painter.setFont(font)
        painter.setPen(theme_color("text"))
        painter.drawText(
            QRectF(0, 278, WIDTH, 22), Qt.AlignmentFlag.AlignCenter, self._message
        )
        bar = QRectF(40, 308, WIDTH - 80, 6)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme_color("border"))
        painter.drawRoundedRect(bar, 3, 3)
        gradient = QLinearGradient(bar.topLeft(), bar.topRight())
        for index, color in enumerate(PROGRESS_COLORS):
            gradient.setColorAt(index / (len(PROGRESS_COLORS) - 1), color)
        bar.setWidth(bar.width() * self._progress)
        painter.setBrush(gradient)
        painter.drawRoundedRect(bar, 3, 3)
        painter.end()
