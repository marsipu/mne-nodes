"""Collect the plots of a run to compare them in one window.

Functions show their plots as usual. While a node runs, windows that Matplotlib
would open are held back and handed over with labels, e.g. the node, recording,
route and condition they belong to. Other windows of Qt, e.g. 3D plots of PyVista and
the data browser of MNE, open first and are handed over when the function returns.

Workers for parallel recordings send copies of their Matplotlib figures to the run,
so figures of all recordings end up in the same process. Other plots can't be copied
and stay in windows of their own.
"""

import os
import pickle
import sys
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from pathlib import Path

from mne_nodes.backend.pipeline_utils import open_plot_windows
from mne_nodes.backend.plot_windows import sync_plot_windows
from mne_nodes.backend.report_figures import capture_labels

# Gets a figure or window with its labels
Receiver = Callable[[object, dict[str, str]], None]

_collection: "PlotCollection | None" = None


class PlotCollection:
    """Hands figures shown by nodes to ``receive`` instead of opening windows.

    Only figures of the Qt backend are collected, others open as usual. Other plot
    windows are handed to ``receive_window``, or left alone without it.
    """

    def __init__(self, receive: Receiver, receive_window: Receiver | None = None):
        from matplotlib.backends.backend_qt import FigureManagerQT

        self._receive = receive
        self._receive_window = receive_window
        self._known_windows: list = []
        self._labels: list[dict[str, str | None]] = []
        self._pending: list = []
        self._show = FigureManagerQT.show
        collection = self

        def show(manager):
            collection._show_later(manager)

        FigureManagerQT.show = show

    def _show_later(self, manager) -> None:
        # Showing all figures, e.g. with plt.show(), must not open them again.
        if getattr(manager, "collected", False):
            return
        if not self._labels:
            self._show(manager)
        elif manager not in self._pending:
            self._pending.append(manager)

    def show_now(self) -> None:
        """Open figures held back, as the function waits for the user."""
        for manager in self._still_open(self._pending):
            self._show(manager)

    @staticmethod
    def _still_open(managers: list) -> list:
        """Leave out figures closed by the function or the user."""
        from matplotlib._pylab_helpers import Gcf

        # The number of a closed figure can be used again by another one.
        return [m for m in managers if Gcf.figs.get(m.num) is m]

    @contextmanager
    def labels(self, **labels: str | None):
        """Collect the figures shown in this context with these labels."""
        if not self._labels:
            self._known_windows = open_plot_windows()
        self._labels.append(labels)
        try:
            yield
        finally:
            merged = {k: v for part in self._labels for k, v in part.items() if v}
            self._labels.pop()
            self._collect(merged)

    def _collect(self, labels: dict[str, str]) -> None:
        # A request to close the plots does not include those of this function, which
        # the user has not seen yet.
        sync_plot_windows()
        pending, self._pending = self._pending, []
        opened = self._still_open(pending)
        # Receiving a figure can open the window for comparing them.
        shown = [manager.window for manager in opened]
        windows = [w for w in self._new_windows() if w not in shown]
        for number, manager in enumerate(opened, 1):
            self.receive(manager.canvas.figure, {**labels, "Figure": str(number)})
        if self._receive_window is None:
            return
        for number, window in enumerate(windows, len(opened) + 1):
            self._receive_window(window, {**labels, "Figure": str(number)})
        self._known_windows = open_plot_windows()

    def _new_windows(self) -> list:
        """Return the windows the function opened, without dialogs of others."""
        from qtpy.QtCore import Qt

        return [
            window
            for window in open_plot_windows()
            if window not in self._known_windows
            and window.windowType() == Qt.WindowType.Window
            and window.parentWidget() is None
        ]

    def receive(self, figure, labels: dict[str, str]) -> None:
        """Hand over a figure, which is not opened anymore."""
        figure.canvas.manager.collected = True
        self._receive(figure, labels)


class FigureSender:
    """Sends copies of the figures of a worker process to its run."""

    def __init__(self, folder: Path):
        self._folder = folder
        self._count = 0

    def __call__(self, figure, labels: dict[str, str]) -> None:
        import matplotlib.pyplot as plt

        data = None if _has_controls(figure) else _pickled(figure)
        if data is None:
            # It only works in this process, so it stays in a window of its own.
            figure.canvas.manager.window.show()
            return
        self._count += 1
        path = self._folder / f"figure-{os.getpid()}-{self._count:06}"
        temporary = path.with_name(f".{path.name}")
        temporary.write_bytes(pickle.dumps((labels, data)))
        temporary.replace(path)
        plt.close(figure)


def receive_figures(folder: Path) -> None:
    """Collect the figures that workers sent to this run."""
    if _collection is None:
        return
    for path in sorted(folder.glob("figure-*")):
        labels, data = pickle.loads(path.read_bytes())
        path.unlink()
        _collection.receive(pickle.loads(data), labels)
        sync_plot_windows()


def _pickled(figure) -> bytes | None:
    try:
        return pickle.dumps(figure)
    except (pickle.PicklingError, TypeError, AttributeError):
        # E.g. figures of the MNE browser or with callbacks in local functions
        return None


def _has_controls(figure) -> bool:
    """Whether a figure has controls, e.g. a slider, which copies would lose."""
    from matplotlib import widgets

    controls = (
        widgets.SliderBase,
        widgets.Button,
        widgets.CheckButtons,
        widgets.RadioButtons,
        widgets.TextBox,
    )
    references = [
        reference
        for callbacks in figure.canvas.callbacks.callbacks.values()
        for reference in callbacks.values()
    ]
    return any(
        isinstance(getattr(reference(), "__self__", None), controls)
        for reference in references
    )


def start_collection(folder: Path | None = None) -> None:
    """Collect the figures of all following nodes.

    They are shown in the plot manager, or sent to the run if this is a worker, for
    which ``folder`` is shared with the run.
    """
    global _collection
    import matplotlib.pyplot as plt

    if sys.platform == "darwin" and "MPLBACKEND" not in os.environ:
        # The default there has no windows of Qt.
        if plt.get_backend().lower() == "macosx":
            plt.switch_backend("qtagg")
    # All figures stay open on purpose.
    plt.rcParams["figure.max_open_warning"] = 0
    if folder is not None:
        _collection = PlotCollection(FigureSender(folder))
    else:
        _collection = PlotCollection(_show_in_manager, _show_window_in_manager)


def _show_in_manager(figure, labels: dict[str, str]) -> None:
    # Only runs with plots need the window.
    from mne_nodes.gui.plot_manager import PlotManager

    PlotManager.instance().add_figure(figure, labels)


def _show_window_in_manager(window, labels: dict[str, str]) -> None:
    from mne_nodes.gui.plot_manager import PlotManager

    PlotManager.instance().add_window(window, labels)


@contextmanager
def plot_labels(**labels: str | None):
    """Label the figures shown in this context, if figures are collected.

    Images for reports are taken before the figures are handed over.
    """
    collected = nullcontext() if _collection is None else _collection.labels(**labels)
    with collected, capture_labels(**labels):
        yield


def show_held_back() -> None:
    """Open figures of the current node, e.g. as it waits for the user."""
    if _collection is not None:
        _collection.show_now()
