from pathlib import Path

from qtpy.QtCore import QEvent, QMimeData, QPoint, QPointF, QSize, Qt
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


def set_ratio_geometry(size_ratio, widget):
    """Set the geometry of a widget based on the screen size and a ratio.

    Parameters
    ----------
    size_ratio : float or tuple of float
        Enter the ratio of the current screen size to set the widget size, e.g. (0.5, 0.5) for half the width
        and height of the screen. If a single float is provided, it will be used for both width and height.
    widget : QWidget
        The widget to resize.
    """
    if not isinstance(size_ratio, tuple):
        size_ratio = (size_ratio, size_ratio)
    wratio, hratio = size_ratio
    if widget.screen() is None:
        geometry = QApplication.primaryScreen().availableGeometry()
    else:
        geometry = widget.screen().availableGeometry()
    width = int(geometry.width() * wratio)
    height = int(geometry.height() * hratio)
    widget.resize(width, height)

    return width, height


# Dialogs open at their contents' size hint; this only caps contents that
# would not fit on the screen.
DIALOG_MAX_SCREEN_SHARE = 0.8


def fit_to_window(
    widget: QWidget,
    share: float | tuple[float, float],
    reference: QWidget | None = None,
) -> QSize:
    """Size a widget to its contents, capped at a share of the space.

    The widget's ``sizeHint`` and ``minimumSizeHint`` decide its size, so
    declare preferred sizes there, e.g. a console's 80 columns. The share only
    caps them, so that on small displays docks and dialogs neither open nor
    have a minimum larger than their share, leaving room for the rest of the
    application, such as the node canvas. Users can still enlarge them.

    Parameters
    ----------
    widget : QWidget
        Widget whose ``minimumSizeHint`` and ``sizeHint`` are bounded. Its
        minimum size is set to the bounded minimum.
    share : float or tuple of float
        Maximum share of the reference's width and height. A single float is
        used for both.
    reference : QWidget | None
        Widget providing the available space, e.g. the main window for a dock.
        None uses the available geometry of the widget's screen.

    Returns
    -------
    QSize
        The bounded preferred size, e.g. for ``resize`` or
        ``QMainWindow.resizeDocks``.
    """
    if not isinstance(share, tuple):
        share = (share, share)
    if reference is None:
        screen = widget.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry().size()
    else:
        available = reference.size()
    limit = QSize(int(available.width() * share[0]), int(available.height() * share[1]))
    minimum = widget.minimumSizeHint().expandedTo(widget.minimumSize()).boundedTo(limit)
    widget.setMinimumSize(minimum)
    return widget.sizeHint().expandedTo(minimum).boundedTo(limit)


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
