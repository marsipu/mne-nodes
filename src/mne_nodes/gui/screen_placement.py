"""Remember the size and position of the main window, also with several displays."""

from qtpy.QtCore import QByteArray, QEvent, QObject, QRect, QSize, QTimer
from qtpy.QtWidgets import QApplication, QWidget

from mne_nodes.backend.settings import Settings

# The window opens at this share of the screen, but not smaller than this size, until
# the user has closed it once.
_DEFAULT_SHARE = 0.8
_DEFAULT_MINIMUM = QSize(1200, 800)
# Displays with different scaling round sizes differently.
_TOLERANCE = 20


class ScreenPlacement(QObject):
    """Restores the geometry of a window and fits it to the screen it is moved to.

    The window keeps the size chosen by the user on all screens. It is only smaller
    while it is on a screen that is too small for it.

    Parameters
    ----------
    window : QWidget
        The window, which is not shown yet.
    settings : Settings
        The settings with the geometry from the last time.
    """

    def __init__(self, window: QWidget, settings: Settings) -> None:
        super().__init__(window)
        self.window = window
        self.settings = settings
        # Wait until the window is not dragged anymore, which would undo resizing it.
        self._timer = QTimer(self, singleShot=True, interval=300)
        self._timer.timeout.connect(self.adjust)
        geometry = settings.get("window_geometry")
        if not geometry or not window.restoreGeometry(
            QByteArray.fromBase64(geometry.encode())
        ):
            self._set_default()
        # The size set last by this class and the one chosen by the user
        self._set_size = self._normal_size()
        self._user_size = QSize(
            *(settings.get("window_size") or self._set_size.toTuple())
        )
        window.winId()
        window.windowHandle().screenChanged.connect(lambda _: self._timer.start())
        window.installEventFilter(self)

    def _set_default(self) -> None:
        """Center the window on the primary screen."""
        self.window.setGeometry(QApplication.primaryScreen().availableGeometry())
        # The title bar is only known for native windows.
        self.window.winId()
        available = self._available()
        size = (available.size() * _DEFAULT_SHARE).expandedTo(_DEFAULT_MINIMUM)
        geometry = QRect(available.topLeft(), size.boundedTo(available.size()))
        geometry.moveCenter(available.center())
        self.window.setGeometry(geometry)

    def _available(self) -> QRect:
        """Return the space for the contents of the window on its screen."""
        margins = self.window.windowHandle().frameMargins()
        return self.window.screen().availableGeometry().marginsRemoved(margins)

    def _normal_size(self) -> QSize:
        """Return the size of the window while it is not maximized."""
        if self._is_normal():
            return self.window.size()
        return self.window.normalGeometry().size()

    def _is_normal(self) -> bool:
        window = self.window
        return not (
            window.isMaximized() or window.isFullScreen() or window.isMinimized()
        )

    def _update_user_size(self) -> None:
        """Notice if the user has resized the window."""
        size = self._normal_size()
        change = size - self._set_size
        if max(abs(change.width()), abs(change.height())) > _TOLERANCE:
            self._user_size = self._set_size = size

    def adjust(self) -> None:
        """Fit the window to the screen it was moved to, or restore its size."""
        if not self._is_normal():
            return
        self._update_user_size()
        available = self._available()
        size = self._user_size.boundedTo(available.size())
        if size == self.window.size():
            return
        geometry = QRect(self.window.geometry().topLeft(), size)
        # Move it inside the screen
        geometry.moveRight(min(geometry.right(), available.right()))
        geometry.moveBottom(min(geometry.bottom(), available.bottom()))
        geometry.moveLeft(max(geometry.left(), available.left()))
        geometry.moveTop(max(geometry.top(), available.top()))
        self.window.setGeometry(geometry)
        self._set_size = size

    def save(self) -> None:
        """Remember the geometry for the next time."""
        self._timer.stop()
        self._update_user_size()
        geometry = self.window.saveGeometry().toBase64().data().decode()
        self.settings.set("window_geometry", geometry)
        self.settings.set("window_size", list(self._user_size.toTuple()))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Wait while the window is moved."""
        if event.type() == QEvent.Type.Move and self._timer.isActive():
            self._timer.start()
        return False
