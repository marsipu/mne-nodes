"""Images of the figures a node shows, for reports and to save them.

They are taken when the function returns, so they don't depend on whether its plots
are compared in one window. Those for reports are saved for later runs and groups.
"""

import json
import sys
import zipfile
from collections.abc import Sequence
from contextlib import contextmanager
from pathlib import Path
from weakref import WeakSet

from mne_nodes.backend import process_log
from mne_nodes.backend.held_plots import show_kept
from mne_nodes.backend.pipeline_utils import delete_closed_windows, open_plot_windows
from mne_nodes.backend.plot_images import SCREEN_DPI, close_plot, keep_plot, plot_image
from mne_nodes.backend.run_errors import describe

DPI = 120
# The larger side of an image in pixels
MAX_SIZE = 2400

_capture: "FigureCapture | None" = None


class ReportFigures(list):
    """The figures of a node as pairs of their labels and a PNG image."""

    # The processing history of the figures, see ``Provenance.histories``
    history: list[dict]

    def __init__(self, figures=(), history=()):
        super().__init__(figures)
        self.history = list(history)

    def save(self, path: Path) -> None:
        """Save the images with their labels and history to a zip file."""
        info = {"figures": [labels for labels, _ in self], "history": self.history}
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("info.json", json.dumps(info, indent=1, default=str))
            for number, (_, image) in enumerate(self, 1):
                archive.writestr(f"figure-{number:02}.png", image)

    @classmethod
    def load(cls, path: Path) -> "ReportFigures":
        """Load the images saved by ``save``."""
        with zipfile.ZipFile(path) as archive:
            info = json.loads(archive.read("info.json"))
            labels = info["figures"]
            images = [
                archive.read(f"figure-{number:02}.png")
                for number in range(1, len(labels) + 1)
            ]
        return cls(zip(labels, images, strict=True), info["history"])


class FigureCapture:
    """Takes images of all figures opened since it was created.

    With ``report``, ``figures`` are those for reports. With ``save_as``, a format and
    resolution, ``images`` are those to save as labels, image and format. With
    ``close``, the figures are closed afterwards instead of being shown to the user,
    or only hidden with ``keep``, as later nodes use them. Otherwise, figures the function
    created without showing them are shown, so that a later node doesn't show them.

    ``drawn_into`` are the windows of figures of earlier nodes which the function draws
    into. Images of them are taken too, but they stay open.
    """

    def __init__(
        self,
        report: bool = True,
        save_as: tuple[str, int] | None = None,
        close: bool = False,
        keep: bool = False,
        drawn_into: Sequence = (),
    ) -> None:
        self.close = close
        self._drawn_into = list(drawn_into)
        self._changed: list = []
        self.keep = keep
        self.report = report
        self.save_as = save_as
        self.figures = ReportFigures()
        self.images: list[tuple[dict[str, str], bytes, str]] = []
        self._labels: list[dict[str, str | None]] = []
        self._seen: WeakSet = WeakSet()
        self._seen.update([*self._open(), *self._drawn_into])

    @staticmethod
    def _open() -> list:
        """Return the open figures and the plot windows of other libraries."""
        figures: list = []
        shown: list = []
        # Without it, the function did not plot with Matplotlib.
        if (helpers := sys.modules.get("matplotlib._pylab_helpers")) is not None:
            managers = list(helpers.Gcf.figs.values())
            figures = [manager.canvas.figure for manager in managers]
            shown = [getattr(manager, "window", None) for manager in managers]
        # The window comparing plots can open while a node runs.
        manager = sys.modules.get("mne_nodes.gui.plot_manager")
        for window in open_plot_windows():
            if (
                window.windowType() == _window_type()
                and window.parentWidget() is None
                and not any(window is known for known in shown)
                and not (manager and isinstance(window, manager.PlotManager))
            ):
                figures.append(window)
        return figures

    @contextmanager
    def labels(self, **labels: str | None):
        """Label the figures opened in this context."""
        self._labels.append(labels)
        self._changed = list(self._drawn_into)
        if not self.close:
            for window in self._drawn_into:
                show_kept(window)
        try:
            yield
            self._take()
        finally:
            # Including those of a function that failed
            if self.close:
                for figure in self._new():
                    keep_plot(figure) if self.keep else close_plot(figure)
                # Closed 3D plots and data browsers can crash Python later.
                delete_closed_windows()
            self._labels.pop()

    def _new(self) -> list:
        return [figure for figure in self._open() if figure not in self._seen]

    def _take(self) -> None:
        labels = {k: v for part in self._labels for k, v in part.items() if v}
        changed, self._changed = self._changed, []
        for figure in [*changed, *self._new()]:
            # Figures to close are closed right after this.
            if not self.close:
                self._seen.add(figure)
                _show(figure)
            try:
                self._add(labels, figure)
            except Exception as error:  # noqa: BLE001 - printed
                # The node itself worked, so only the image is missing.
                process_log.error(describe(error)[1])

    def _add(self, labels: dict[str, str], figure) -> None:
        if self.report:
            dpi = DPI
            if hasattr(figure, "savefig"):
                dpi = min(DPI, MAX_SIZE / max(figure.get_size_inches()))
            self.figures.append((labels, plot_image(figure, dpi=dpi)[0]))
        if self.save_as is not None:
            file_format, dpi = self.save_as
            image = plot_image(figure, file_format, dpi, scale=dpi / SCREEN_DPI)
            self.images.append((labels, *image))


def _show(figure) -> None:
    """Show a Matplotlib figure of the Qt backend, if it is not shown yet."""
    manager = getattr(getattr(figure, "canvas", None), "manager", None)
    window = getattr(manager, "window", None)
    if hasattr(window, "isVisible") and not window.isVisible():
        manager.show()


def _window_type():
    from qtpy.QtCore import Qt

    return Qt.WindowType.Window


@contextmanager
def capture_figures(
    report: bool = True,
    save_as: tuple[str, int] | None = None,
    close: bool = False,
    keep: bool = False,
    drawn_into: Sequence = (),
):
    """Take images of the figures opened in this context, see ``FigureCapture``."""
    global _capture
    _capture = FigureCapture(report, save_as, close, keep, drawn_into)
    try:
        yield _capture
    finally:
        _capture = None


@contextmanager
def capture_labels(**labels: str | None):
    """Label the figures opened in this context, if images of them are taken."""
    if _capture is None:
        yield
        return
    with _capture.labels(**labels):
        yield
