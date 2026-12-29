"""Hold back the plot windows of a run until it is finished.

A run computes in the process that draws its plots, so they would not respond until
the current node is finished. Functions create and show their windows as usual, but Qt
does not put them on the screen before ``show_plots`` is called. If a function waits for
the user, the windows it opened are shown right away.
"""

import sys
from contextlib import contextmanager, suppress

from mne_nodes.backend.pipeline_utils import KEPT_PLOT, open_plot_windows

_SHOW_METHODS = ("show", "showNormal", "showMaximized", "showFullScreen")

# Whether new windows are held back now
_holding = False
# Whether windows are held back until the run is finished
_enabled = False
# Windows held back since before the current node
_earlier: list = []
# The number of plots of parallel recordings that are plotted again at the end
_n_repeated = 0


def _attribute():
    from qtpy.QtCore import Qt

    return Qt.WidgetAttribute.WA_DontShowOnScreen


def hold_plots() -> None:
    """Hold back the plot windows opened from now on."""
    global _holding, _enabled
    from qtpy.QtWidgets import QWidget

    _holding = _enabled = True
    for name in _SHOW_METHODS:
        show = getattr(QWidget, name)
        if not hasattr(show, "holds_back"):
            setattr(QWidget, name, _hold_back(show))


@contextmanager
def hide_plots():
    """Keep plots off the screen that are closed in this context."""
    if _enabled:
        yield
        return
    hold_plots()
    try:
        yield
    finally:
        show_plots()


def _hold_back(show):
    def held(window):
        from qtpy.QtCore import Qt

        if (
            _holding
            and window.isWindow()
            and window.windowType() == Qt.WindowType.Window
            and not window.isVisible()
        ):
            window.setAttribute(_attribute(), True)
        return show(window)

    held.holds_back = True
    return held


def is_holding() -> bool:
    """Whether new windows are held back now."""
    return _holding


def is_held(window) -> bool:
    """Whether a window was held back and is not on the screen."""
    return window.testAttribute(_attribute())


def _held_windows() -> list:
    return [window for window in open_plot_windows() if is_held(window)]


def _plot_manager():
    """Return the window comparing plots, if it exists."""
    module = sys.modules.get("mne_nodes.gui.plot_manager")
    return module and module.PlotManager.existing()


def set_repeated(number: int) -> None:
    """Set how many plots of parallel recordings still have to be plotted again."""
    global _n_repeated
    _n_repeated = number


def count_held() -> int:
    """Return the number of plots that are shown when the run is finished."""
    if not _enabled:
        return 0
    manager = _plot_manager()
    collected = 0
    if manager is not None and not manager.isVisible():
        collected = len(manager.plots)
    return collected + len(_held_windows()) + _n_repeated


def start_node() -> None:
    """Remember the windows held back before a node, see ``show_for_user``."""
    global _earlier
    if _enabled:
        _earlier = _held_windows()


def show_for_user(waiting: bool) -> None:
    """Show the windows of the current node while its function waits for the user."""
    global _holding
    if not _enabled:
        return
    _holding = not waiting
    if waiting:
        _show([window for window in _held_windows() if window not in _earlier])


def show_plots() -> None:
    """Show all plots held back, as the run is finished."""
    global _holding, _enabled
    if not _enabled:
        return
    _show(_held_windows())
    _holding = _enabled = False
    manager = _plot_manager()
    if manager is not None and not manager.isVisible():
        manager.open_window()


def show_kept(window) -> None:
    """Show a plot which was only kept for later nodes, as one of them draws into it."""
    if not window.property(KEPT_PLOT) or not window.isWindow():
        return
    window.setProperty(KEPT_PLOT, None)
    if not window.isVisible():
        window.show()
    elif not _enabled and is_held(window):
        _show([window])


def _show(windows: list) -> None:
    global _holding
    holding, _holding = _holding, False
    for window in windows:
        # Showing a window can close others.
        with suppress(RuntimeError):
            window.hide()
            window.setAttribute(_attribute(), False)
            window.show()
    _holding = holding
