from pathlib import Path

from qtpy.QtCore import QEvent, QMargins, QMimeData, QPoint, QPointF, QRect, QSize, Qt
from qtpy.QtGui import QMouseEvent
from qtpy.QtTest import QTest
from qtpy.QtWidgets import (
    QApplication,
    QBoxLayout,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QPushButton,
    QWidget,
)

import mne_nodes
from mne_nodes.backend.bids_conversion import is_raw_path


def is_function_import_mime(mime: QMimeData) -> bool:
    """Recognize external Python-file or code-text import payloads."""
    if mime.hasUrls():
        return bool(mime.urls()) and all(
            url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() == ".py"
            for url in mime.urls()
        )
    return bool(mime.text().strip())


def recording_mime_paths(mime: QMimeData) -> list[Path]:
    """Return dropped folders and files that ``mne.io.read_raw`` may read."""
    paths = [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]
    return [path for path in paths if path.is_dir() or is_raw_path(path)]


def center(widget):
    qr = widget.frameGeometry()
    cp = QApplication.primaryScreen().availableGeometry().center()
    qr.moveCenter(cp)
    widget.move(qr.topLeft())


def open_on_screen(
    window: QWidget, share: float, name: str | None = None, serial: str | None = None
) -> None:
    """Place a window in the center of a screen before it is shown.

    Its size and position are those of the screen it opens on, as displays can
    differ in size and scaling.

    Parameters
    ----------
    window : QWidget
        The window, which is not shown yet.
    share : float
        Share of the available width and height of the screen used by the window.
    name : str | None
        Name of the preferred screen. The primary screen is used if it is not
        connected.
    serial : str | None
        Serial number of the screen, to distinguish displays of the same model.
    """
    screens = [s for s in QApplication.screens() if s.name() == name]
    screens.sort(key=lambda s: s.serialNumber() != serial)
    screen = screens[0] if screens else QApplication.primaryScreen()
    window.setScreen(screen)
    available = screen.availableGeometry()
    window.setGeometry(available)
    # The title bar is only known for native windows.
    window.winId()
    available = available.marginsRemoved(window.windowHandle().frameMargins())
    geometry = QRect(QPoint(), available.size() * share)
    geometry.moveCenter(available.center())
    window.setGeometry(geometry)


def center_on_parent(dialog: QDialog) -> None:
    """Center a dialog on the window of its parent, but inside the screen.

    Qt would place it while it is shown, when wide dialogs can get the scaling of
    another display and the wrong size.
    """
    if dialog.parentWidget() is None:
        return
    geometry = QRect(QPoint(), dialog.size())
    geometry.moveCenter(dialog.parentWidget().window().geometry().center())
    available = (
        dialog.screen()
        .availableGeometry()
        .marginsRemoved(QMargins(0, SCREEN_MARGIN.height() // 2, 0, 0))
    )
    dialog.setGeometry(
        QRect(
            max(
                min(geometry.x(), available.right() + 1 - geometry.width()),
                available.x(),
            ),
            max(
                min(geometry.y(), available.bottom() + 1 - geometry.height()),
                available.y(),
            ),
            geometry.width(),
            geometry.height(),
        )
    )


def shrink_to_screen(window: QWidget) -> None:
    """Shrink a window larger than its screen and move it inside."""
    if window.isMaximized() or window.isFullScreen() or window.isMinimized():
        return
    frame = window.frameGeometry()
    available = window.screen().availableGeometry()
    size = frame.size().boundedTo(available.size())
    if size == frame.size():
        return
    window.resize(window.size() - (frame.size() - size))
    window.move(
        min(max(frame.x(), available.x()), available.right() + 1 - size.width()),
        min(max(frame.y(), available.y()), available.bottom() + 1 - size.height()),
    )


# Dialogs open at the size of their contents, but not larger than these numbers of
# average characters and lines, no matter how large the screen is.
DIALOG_MAX_CHARACTERS = 145
DIALOG_MAX_LINES = 36
# Space left on small screens for the title bar and around the dialog
SCREEN_MARGIN = QSize(40, 80)
# Leaves space for the title of dialogs with little contents
DIALOG_MIN_WIDTH = 200


def fit_to_window(
    widget: QWidget,
    share: float | tuple[float, float] = 1.0,
    reference: QWidget | None = None,
    preferred: QSize | None = None,
) -> QSize:
    """Size a dialog or dock to its contents.

    The widget's ``sizeHint`` and ``minimumSizeHint`` decide its size, so
    declare preferred sizes there, e.g. a console's 80 columns. Dialogs are
    limited by ``DIALOG_MAX_CHARACTERS`` and ``DIALOG_MAX_LINES``, so they have the
    same size on all screens they fit on. Docks are limited by a share of their
    window, leaving room for e.g. the node canvas. Users can still enlarge them.

    Parameters
    ----------
    widget : QWidget
        Widget whose ``minimumSizeHint`` and ``sizeHint`` are bounded. Its
        minimum size is reduced if it does not fit.
    share : float or tuple of float
        Maximum share of the reference's width and height. A single float is
        used for both. Not used without a reference.
    reference : QWidget | None
        Widget providing the available space, e.g. the main window for a dock.
        None for dialogs, which only have to fit on their screen.
    preferred : QSize | None
        Size of a dialog with contents that can use any space, e.g. lists or
        plots. It can exceed the limits of dialogs, but not the screen.

    Returns
    -------
    QSize
        The bounded preferred size, e.g. for ``resize`` or
        ``QMainWindow.resizeDocks``.
    """
    hint = widget.sizeHint()
    if reference is None:
        metrics = widget.fontMetrics()
        hint = hint.boundedTo(
            QSize(
                metrics.averageCharWidth() * DIALOG_MAX_CHARACTERS,
                metrics.lineSpacing() * DIALOG_MAX_LINES,
            )
        )
        hint = hint.expandedTo(QSize(DIALOG_MIN_WIDTH, 0))
        screen = widget.screen() or QApplication.primaryScreen()
        limit = screen.availableGeometry().size() - SCREEN_MARGIN
    else:
        if not isinstance(share, tuple):
            share = (share, share)
        size = reference.size()
        limit = QSize(int(size.width() * share[0]), int(size.height() * share[1]))
    if preferred is not None:
        hint = hint.expandedTo(preferred)
    minimum = widget.minimumSizeHint().expandedTo(widget.minimumSize())
    if minimum != minimum.boundedTo(limit):
        minimum = minimum.boundedTo(limit)
        # Otherwise, the minimum still follows the contents.
        widget.setMinimumSize(minimum)
    return hint.expandedTo(minimum).boundedTo(limit)


def add_close_button(
    dialog: QDialog, target: QBoxLayout | QGridLayout | QDialogButtonBox
) -> QPushButton | None:
    """Add a Close button to *target* on macOS, where dialogs may lack a title bar.

    macOS shows dialogs opened with ``open()`` as sheets without a title bar.
    Elsewhere, the title bar closes the dialog and None is returned.
    """
    if not mne_nodes.ismac:
        return None
    button = QPushButton("Close")
    # Enter in an input field should not close the dialog.
    button.setAutoDefault(False)
    button.clicked.connect(dialog.close)
    if isinstance(target, QDialogButtonBox):
        target.addButton(button, QDialogButtonBox.ButtonRole.RejectRole)
    elif isinstance(target, QGridLayout):
        right = Qt.AlignmentFlag.AlignRight
        target.addWidget(button, target.rowCount(), 0, 1, -1, right)
    elif target.direction() == QBoxLayout.Direction.TopToBottom:
        target.addWidget(button, alignment=Qt.AlignmentFlag.AlignRight)
    else:
        target.addWidget(button)
    return button


def mouse_interaction(func):
    def wrapper(**kwargs):
        QTest.qWaitForWindowExposed(kwargs["widget"])
        QTest.qWait(10)
        func(**kwargs)
        QTest.qWait(10)

    return wrapper


def _event_positions(widget, pos):
    """Return local and global positions as QPointF for Qt6 mouse events."""
    if widget is None:
        raise ValueError("widget must not be None")
    if pos is None:
        raise ValueError("pos must not be None")
    local_pos = QPointF(pos)
    global_point = widget.mapToGlobal(local_pos.toPoint())
    global_pos = QPointF(global_point)
    return local_pos, global_pos


@mouse_interaction
def mousePress(widget=None, pos=None, button=None, modifier=None):
    if widget is None:
        raise ValueError("widget must not be None")
    if modifier is None:
        modifier = Qt.KeyboardModifier.NoModifier
    if button is None:
        button = Qt.MouseButton.LeftButton
    local_pos, global_pos = _event_positions(widget, pos)
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress, local_pos, global_pos, button, button, modifier
    )
    QApplication.sendEvent(widget, event)


@mouse_interaction
def mouseRelease(widget=None, pos=None, button=None, modifier=None):
    if widget is None:
        raise ValueError("widget must not be None")
    if modifier is None:
        modifier = Qt.KeyboardModifier.NoModifier
    if button is None:
        button = Qt.MouseButton.LeftButton
    local_pos, global_pos = _event_positions(widget, pos)
    event = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        local_pos,
        global_pos,
        button,
        Qt.MouseButton.NoButton,
        modifier,
    )
    QApplication.sendEvent(widget, event)


@mouse_interaction
def mouseMove(widget=None, pos=None, button=None, modifier=None):
    if widget is None:
        raise ValueError("widget must not be None")
    if button is None:
        button = Qt.MouseButton.NoButton
    if modifier is None:
        modifier = Qt.KeyboardModifier.NoModifier
    local_pos, global_pos = _event_positions(widget, pos)
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        local_pos,
        global_pos,
        Qt.MouseButton.NoButton,
        button,
        modifier,
    )
    QApplication.sendEvent(widget, event)


def mouseClick(widget, pos, button, modifier=None):
    mouseMove(widget=widget, pos=pos)
    mousePress(widget=widget, pos=pos, button=button, modifier=modifier)
    mouseRelease(widget=widget, pos=pos, button=button, modifier=modifier)


def mouseDrag(widget, positions, button, modifier=None):
    mouseMove(widget=widget, pos=positions[0])
    mousePress(widget=widget, pos=positions[0], button=button, modifier=modifier)
    for pos in positions[1:]:
        mouseMove(widget=widget, pos=pos, button=button, modifier=modifier)
    # For some reason moeve again to last position
    mouseMove(widget=widget, pos=positions[-1], button=button, modifier=modifier)
    mouseRelease(widget=widget, pos=positions[-1], button=button, modifier=modifier)


def mouseDragBetween(
    widget_from,
    pos_from,
    widget_to,
    pos_to,
    button=Qt.MouseButton.LeftButton,
    modifier=None,
):
    """Drag from one widget to another using low-level mouse events.

    Sends MousePress on source, several MouseMove events with button
    held to trigger startDrag, then moves into target and releases.
    """
    if modifier is None:
        modifier = Qt.KeyboardModifier.NoModifier
    QTest.qWaitForWindowExposed(widget_from.window())
    QTest.qWaitForWindowExposed(widget_to.window())
    # Press on source
    mousePress(widget=widget_from, pos=pos_from, button=button, modifier=modifier)
    # Move within source to exceed drag threshold
    mouseMove(
        widget=widget_from,
        pos=QPoint(pos_from.x() + 30, pos_from.y()),
        button=button,
        modifier=modifier,
    )
    QTest.qWait(10)
    # Move into target widget while holding button
    mouseMove(widget=widget_to, pos=pos_to, button=button, modifier=modifier)
    QTest.qWait(10)
    mouseRelease(widget=widget_to, pos=pos_to, button=button, modifier=modifier)
