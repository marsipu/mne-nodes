"""Size and place the main window on displays of different sizes and scaling."""

from qtpy.QtCore import QEvent, QObject, QPoint, QRect, QSize, QTimer
from qtpy.QtWidgets import QApplication, QWidget

# Displays with different scaling round sizes differently.
_TOLERANCE = 20


class ScreenPlacement(QObject):
    """Keeps the size of a window suitable for the screen it is on.

    The window uses a share of the screen until the user resizes it. Their size is
    kept on all screens, but reduced while the window is on a screen that is too
    small for it.

    Parameters
    ----------
    window : QWidget
        The window, which is not shown yet.
    share : float
        Share of the available width and height of the screen used by the window.
    """

    def __init__(self, window: QWidget, share: float) -> None:
        super().__init__(window)
        self.window = window
        self.share = share
        # The size set last by this class and the one chosen by the user
        self._set_size = QSize()
        self._user_size: QSize | None = None
        # Wait until the window is not dragged anymore, which would undo resizing it.
        self._timer = QTimer(self, singleShot=True, interval=300)
        self._timer.timeout.connect(self.adjust)
        window.installEventFilter(self)

    def open(self, name: str | None = None, serial: str | None = None) -> None:
        """Place the window in the center of a screen before it is shown.

        Parameters
        ----------
        name : str | None
            Name of the preferred screen. The primary screen is used if it is not
            connected.
        serial : str | None
            Serial number of the screen, to distinguish displays of the same model.
        """
        screens = [s for s in QApplication.screens() if s.name() == name]
        screens.sort(key=lambda s: s.serialNumber() != serial)
        screen = screens[0] if screens else QApplication.primaryScreen()
        self.window.setScreen(screen)
        self.window.setGeometry(screen.availableGeometry())
        # The title bar is only known for native windows.
        self.window.winId()
        available = self._available()
        geometry = QRect(QPoint(), available.size() * self.share)
        geometry.moveCenter(available.center())
        self.window.setGeometry(geometry)
        self._set_size = geometry.size()
        self.window.windowHandle().screenChanged.connect(lambda _: self._timer.start())

    def _available(self) -> QRect:
        """Return the space for the contents of the window on its screen."""
        margins = self.window.windowHandle().frameMargins()
        return self.window.screen().availableGeometry().marginsRemoved(margins)

    def adjust(self) -> None:
        """Adapt the size after the window was moved to another screen."""
        window = self.window
        if window.isMaximized() or window.isFullScreen() or window.isMinimized():
            return
        available = self._available()
        change = window.size() - self._set_size
        if max(abs(change.width()), abs(change.height())) > _TOLERANCE:
            self._user_size = window.size()
        size = self._user_size or available.size() * self.share
        size = size.boundedTo(available.size())
        if size == window.size():
            return
        geometry = QRect(window.geometry().topLeft(), size)
        # Move it inside the screen
        geometry.moveRight(min(geometry.right(), available.right()))
        geometry.moveBottom(min(geometry.bottom(), available.bottom()))
        geometry.moveLeft(max(geometry.left(), available.left()))
        geometry.moveTop(max(geometry.top(), available.top()))
        window.setGeometry(geometry)
        self._set_size = size

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Wait while the window is moved and stop when it closes."""
        if event.type() == QEvent.Type.Move and self._timer.isActive():
            self._timer.start()
        elif event.type() == QEvent.Type.Close:
            self._timer.stop()
        return False
