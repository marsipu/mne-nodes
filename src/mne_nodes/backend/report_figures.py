"""Images of the figures a node shows, for the reports it is connected to.

They are taken when the function returns, so they don't depend on whether its plots
are compared in one window, and they are saved to be used by later runs and groups.
"""

import json
import sys
import zipfile
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from weakref import WeakSet

from mne_nodes.backend import process_log
from mne_nodes.backend.pipeline_utils import open_plot_windows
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
    """Takes images of all figures opened since it was created."""

    def __init__(self) -> None:
        self.figures = ReportFigures()
        self._labels: list[dict[str, str | None]] = []
        self._seen: WeakSet = WeakSet()
        self._seen.update(self._open())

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
        try:
            yield
            self._take()
        finally:
            self._labels.pop()

    def _take(self) -> None:
        labels = {k: v for part in self._labels for k, v in part.items() if v}
        for figure in self._open():
            if figure in self._seen:
                continue
            self._seen.add(figure)
            try:
                self.figures.append((labels, _image(figure)))
            except Exception as error:  # noqa: BLE001 - printed
                # The node itself worked, so only its report lacks the figure.
                process_log.error(describe(error)[1])


def _window_type():
    from qtpy.QtCore import Qt

    return Qt.WindowType.Window


def _image(figure) -> bytes:
    """Return a PNG image of a Matplotlib figure or a plot window."""
    buffer = BytesIO()
    if hasattr(figure, "savefig"):
        dpi = min(DPI, MAX_SIZE / max(figure.get_size_inches()))
        figure.savefig(buffer, format="png", dpi=dpi)
        return buffer.getvalue()
    from qtpy.QtCore import QBuffer
    from qtpy.QtWidgets import QApplication, QGraphicsView, QWidget

    # The data browser of MNE loads its data in a thread.
    thread = getattr(figure, "load_thread", None)
    if thread is not None and thread.isRunning():
        thread.wait(30000)
    # Windows are drawn when Qt processes their events.
    QApplication.processEvents()
    for view in figure.findChildren(QGraphicsView):
        # Without a display, the browser can't draw with OpenGL.
        context = getattr(view.viewport(), "context", None)
        if context is not None and context() is None and hasattr(view, "useOpenGL"):
            view.useOpenGL(False)
    for widget in figure.findChildren(QWidget):
        # The view of a 3D plot without the controls around it
        if hasattr(widget, "render_window") and hasattr(widget, "screenshot"):
            from PIL import Image

            pixels = widget.screenshot(None, return_img=True)
            Image.fromarray(pixels).save(buffer, format="png")
            return buffer.getvalue()
    data = QBuffer()
    data.open(QBuffer.OpenModeFlag.WriteOnly)
    figure.grab().save(data, "PNG")
    return bytes(data.data())


@contextmanager
def capture_figures():
    """Take images of the figures opened in this context, see ``plot_labels``."""
    global _capture
    _capture = FigureCapture()
    try:
        yield _capture.figures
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
