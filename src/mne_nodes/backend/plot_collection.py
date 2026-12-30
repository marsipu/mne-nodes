"""Collect the plots of a run to compare them in one window.

Functions show their plots as usual. While a node runs, windows that Matplotlib
would open are held back and handed over with labels, e.g. the node, recording,
route and condition they belong to. Other windows of Qt, e.g. 3D plots of PyVista and
the data browser of MNE, open first and are handed over when the function returns.

Workers for parallel recordings send copies of their Matplotlib figures to the run,
so figures of all recordings end up in the same process. Other plots can't be copied.
For these, workers send the data the function was called with, and the run plots it
again.
"""

import os
import pickle
import sys
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from mne_nodes.backend import process_log
from mne_nodes.backend.current_call import (
    condition_call,
    current_condition,
    current_recording,
    recording_call,
)
from mne_nodes.backend.figures_3d import figures_in
from mne_nodes.backend.function_calls import call_function
from mne_nodes.backend.held_plots import is_holding, set_repeated
from mne_nodes.backend.pipeline_utils import open_plot_windows
from mne_nodes.backend.plot_images import keep_plot
from mne_nodes.backend.plot_windows import sync_plot_windows
from mne_nodes.backend.report_figures import capture_labels
from mne_nodes.backend.run_errors import describe

if TYPE_CHECKING:
    from mne_bids import BIDSPath

    from mne_nodes.backend.conditions import Condition

# Gets a figure or window with its labels
Receiver = Callable[[object, dict[str, str]], None]
# Calls the function of a node with its arguments
Plotter = Callable[[str, dict], object]

_collection: "PlotCollection | None" = None


@dataclass
class PlotCall:
    """A call of a plot function in a worker, which the run repeats."""

    id: str
    node: str
    arguments: dict
    # What the function can ask for, see ``current_call``
    recording: "BIDSPath | None" = None
    condition: "Condition | None" = None


@dataclass
class DrawnFigure:
    """Stands for the 3D figure a call made, in the arguments of a later call."""

    call: PlotCall
    index: int


class PlotCollection:
    """Hands figures shown by nodes to ``receive`` instead of opening windows.

    Only figures of the Qt backend are collected, others open as usual. Other plot
    windows are handed to ``receive_window``. In a worker, ``sender`` gets the call that
    made them instead. ``plot`` repeats such calls in the run.
    """

    def __init__(
        self,
        receive: Receiver,
        receive_window: Receiver,
        sender: "PlotSender | None" = None,
        plot: Plotter | None = None,
    ):
        from matplotlib.backends.backend_qt import FigureManagerQT

        self._receive = receive
        self._receive_window = receive_window
        self._sender = sender
        self.plot = plot
        # Whether the current node is a plot node, which can be called again
        self.repeatable = False
        self._call: PlotCall | None = None
        # The 3D figures of the current item of a worker with the calls that made them
        self._made: dict[int, tuple[object, DrawnFigure]] = {}
        self._item: dict | None = None
        self._n_calls = 0
        # The 3D figures of repeated calls
        self._repeated: dict[str, list] = {}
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
            item = {k: v for k, v in labels.items() if k != "Node"}
            if item != self._item:
                # Only nodes of the same item use its figures.
                self._item = item
                self._made.clear()
        self._labels.append(labels)
        try:
            yield
        finally:
            merged = {k: v for part in self._labels for k, v in part.items() if v}
            self._labels.pop()
            self._collect(merged)

    def remember_call(self, arguments: dict, result) -> None:
        """Remember how the function of the current labels was called."""
        if self._sender is None or not self.repeatable:
            return
        self._n_calls += 1
        node = next((part["Node"] for part in self._labels if part.get("Node")), "")
        call = PlotCall(
            f"{os.getpid()}-{self._n_calls}",
            node,
            {name: self._without_figures(value) for name, value in arguments.items()},
            current_recording(),
            current_condition(),
        )
        self._call = call
        for index, figure in enumerate(figures_in(result)):
            self._made[id(figure)] = (figure, DrawnFigure(call, index))

    def _without_figures(self, value):
        """Replace 3D figures, which can't be sent, by the calls that made them."""
        figures = [self._made.get(id(figure)) for figure in figures_in(value)]
        if not figures or None in figures:
            return value
        drawn = [made for _, made in figures]
        return drawn if isinstance(value, list | tuple) else drawn[0]

    def repeat(self, call: PlotCall) -> list:
        """Repeat a call of a worker once, returning its 3D figures."""
        if call.id not in self._repeated:

            def restore(value):
                if isinstance(value, DrawnFigure):
                    return self.repeat(value.call)[value.index]
                if type(value) is list and any(
                    isinstance(item, DrawnFigure) for item in value
                ):
                    return [restore(item) for item in value]
                return value

            arguments = {name: restore(value) for name, value in call.arguments.items()}
            with recording_call(call.recording), condition_call(call.condition):
                figures = figures_in(self.plot(call.node, arguments))
            self._repeated[call.id] = figures
        return self._repeated[call.id]

    def _collect(self, labels: dict[str, str]) -> None:
        # A request to close the plots does not include those of this function, which
        # the user has not seen yet.
        sync_plot_windows()
        pending, self._pending = self._pending, []
        opened = self._still_open(pending)
        # Receiving a figure can open the window for comparing them.
        shown = [manager.window for manager in opened]
        windows = [w for w in self._new_windows() if w not in shown]
        call, self._call = self._call, None
        if self._sender is not None:
            self._sender.send([m.canvas.figure for m in opened], windows, labels, call)
            return
        for number, manager in enumerate(opened, 1):
            self.receive(manager.canvas.figure, {**labels, "Figure": str(number)})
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


class PlotSender:
    """Sends the plots of a worker process to its run."""

    def __init__(self, folder: Path):
        self._folder = folder
        self._count = 0

    def send(
        self,
        figures: list,
        windows: list,
        labels: dict[str, str],
        call: PlotCall | None,
    ) -> None:
        """Send copies of the figures, or the call to plot everything again.

        ``windows`` are those of other libraries, which can't be copied. Without
        ``call``, what can't be copied stays in a window of its own.
        """
        if not figures and not windows:
            return
        copies = [None if _has_controls(f) else _pickled(f) for f in figures]
        if (
            call is not None
            and (windows or None in copies)
            and self._write("call", (labels, call), len(figures) + len(windows))
        ):
            for plot in (*figures, *windows):
                # Later nodes of the recording may use it.
                keep_plot(plot)
            for window in windows:
                window.hide()
            return
        for number, (figure, copy) in enumerate(zip(figures, copies, strict=True), 1):
            figure_labels = {**labels, "Figure": str(number)}
            if copy is not None and self._write("figure", (figure_labels, copy)):
                keep_plot(figure)
            else:
                figure.canvas.manager.collected = True
                figure.canvas.manager.window.show()

    def _write(self, kind: str, content: tuple, n_plots: int = 1) -> bool:
        """Write a file for the run, False if this is not possible.

        Its name ends with the number of plots, see ``_count_plots``.
        """
        self._count += 1
        path = self._folder / f"{kind}-{os.getpid()}-{self._count:06}-{n_plots}"
        temporary = path.with_name(f".{path.name}")
        try:
            with temporary.open("wb") as file:
                pickle.dump(content, file, protocol=pickle.HIGHEST_PROTOCOL)
            temporary.replace(path)
        except (pickle.PicklingError, TypeError, AttributeError, OSError):
            # E.g. data with local functions, or the disk is full
            temporary.unlink(missing_ok=True)
            return False
        return True


def _count_plots(paths: list[Path]) -> int:
    """Return the number of plots in files of workers."""
    return sum(int(path.name.rpartition("-")[2]) for path in paths)


def receive_plots(folder: Path, *, finished: bool = False) -> None:
    """Collect the plots that workers sent to this run.

    Those to plot again are left until all workers are ``finished`` if plots are shown
    at the end of the run anyway, as the run does not respond meanwhile.
    """
    if _collection is None:
        return
    for path in sorted(folder.glob("figure-*")):
        labels, data = pickle.loads(path.read_bytes())
        path.unlink()
        _collection.receive(pickle.loads(data), labels)
        sync_plot_windows()
    calls = sorted(folder.glob("call-*"))
    if is_holding() and not finished:
        set_repeated(_count_plots(calls))
        sync_plot_windows()
        return
    if calls and is_holding():
        process_log.note(
            "Opening the interactive plots of recordings processed in parallel."
        )
    for number, path in enumerate(calls, 1):
        set_repeated(_count_plots(calls[number:]))
        labels = {}
        try:
            with path.open("rb") as file:
                labels, call = pickle.load(file)
            with plot_labels(**labels):
                _collection.repeat(call)
        except Exception as error:  # noqa: BLE001 - printed
            # The node itself worked, so only its window is missing.
            process_log.error(f"{labels.get('Node', 'Plot')}: {describe(error)[1]}")
        path.unlink()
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


def start_collection(folder: Path | None = None, plot: Plotter | None = None) -> None:
    """Collect the figures of all following nodes.

    They are shown in the plot manager, or sent to the run if this is a worker, for
    which ``folder`` is shared with the run. ``plot`` calls the function of a node
    again for plots of workers that can't be copied.
    """
    global _collection
    import matplotlib.pyplot as plt

    if sys.platform == "darwin" and "MPLBACKEND" not in os.environ:
        # The default there has no windows of Qt.
        if plt.get_backend().lower() == "macosx":
            plt.switch_backend("qtagg")
    # All figures stay open on purpose.
    plt.rcParams["figure.max_open_warning"] = 0
    sender = None if folder is None else PlotSender(folder)
    _collection = PlotCollection(
        _show_in_manager, _show_window_in_manager, sender, plot
    )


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


def start_plot_node(repeatable: bool) -> None:
    """Tell whether the next node is a plot node, whose function can be called again."""
    if _collection is not None:
        _collection.repeatable = repeatable


def call_plotting(function, arguments: dict, receiver: str | None = None):
    """Call a function, or the method of the argument ``receiver`` with this name.

    The arguments are remembered in case its plots have to be made in the run again.
    """
    kwargs = dict(arguments)
    if receiver is not None:
        function = getattr(kwargs.pop(receiver), function)
    result = call_function(function, kwargs)
    if _collection is not None:
        _collection.remember_call(arguments, result)
    return result


def show_held_back() -> None:
    """Open figures of the current node, e.g. as it waits for the user."""
    if _collection is not None:
        _collection.show_now()
