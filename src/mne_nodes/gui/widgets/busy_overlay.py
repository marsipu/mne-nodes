"""Overlay graying out a widget with a spinning wheel while it is busy."""

from contextlib import contextmanager

from qtpy.QtCore import QEvent, QRectF, Qt, QTimer
from qtpy.QtGui import QPainter, QPen
from qtpy.QtWidgets import QWidget

from mne_nodes.gui.gui_theme import theme_color

# Milliseconds until the overlay appears, so that brief work doesn't flicker
_DELAY = 200
_FRAME_INTERVAL = 40
_WHEEL_SIZE = 36


class BusyOverlay(QWidget):
    """Cover a widget while the application waits for work it started.

    The overlay takes the mouse input of the widget. The work has to keep the event
    loop running, like ``BackgroundTask.run``. Use ``start`` and ``stop`` instead of
    ``busy`` for work blocking it, where the wheel stands still.

    Parameters
    ----------
    target : QWidget
        The widget to cover.
    text : str
        Shown below the wheel.
    """

    def __init__(self, target: QWidget, text: str = ""):
        super().__init__(target)
        self.text = text
        self._depth = 0
        self._angle = 0
        self._delay = QTimer(self, singleShot=True, interval=_DELAY)
        self._delay.timeout.connect(self._appear)
        self._frames = QTimer(self, interval=_FRAME_INTERVAL)
        self._frames.timeout.connect(self._turn)
        self.setCursor(Qt.CursorShape.BusyCursor)
        self.hide()
        target.installEventFilter(self)

    @contextmanager
    def busy(self):
        """Show the overlay during the work in this context, if it takes longer."""
        self._depth += 1
        if self._depth == 1:
            self._delay.start()
        try:
            yield
        finally:
            self._depth -= 1
            if self._depth == 0:
                self._delay.stop()
                self.stop()

    def start(self):
        """Show the overlay at once, until ``stop`` is called."""
        self._appear()
        self.repaint()

    def stop(self):
        """Hide the overlay."""
        self._frames.stop()
        self.hide()

    def _appear(self):
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self._frames.start()

    def _turn(self):
        self._angle = (self._angle - 12) % 360
        self.update()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched is self.parent():
            self.setGeometry(watched.rect())
        return False

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        shade = self.palette().window().color()
        shade.setAlpha(190)
        painter.fillRect(self.rect(), shade)
        wheel = QRectF(0, 0, _WHEEL_SIZE, _WHEEL_SIZE)
        wheel.moveCenter(QRectF(self.rect()).center())
        pen = QPen(theme_color("accent"), 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        # Qt counts angles in sixteenths of a degree.
        painter.drawArc(wheel, self._angle * 16, 270 * 16)
        if self.text:
            painter.setPen(self.palette().windowText().color())
            below = QRectF(self.rect())
            below.setTop(wheel.bottom() + 10)
            painter.drawText(
                below,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                self.text,
            )
