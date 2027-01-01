"""Images of plots, with a helper for each kind of plot.

Matplotlib figures, 3D plots of PyVista and other Qt windows, e.g. the data browser of
MNE, are saved the same way for reports and as image files in the results folder.
"""

import re
import sys
from io import BytesIO
from pathlib import Path

from mne_nodes.backend.pipeline_utils import KEPT_PLOT

# The folder with the saved plots in the results folder
PLOTS_FOLDER = "plots"
PLOT_SUFFIX = "plot"
# Formats of Matplotlib figures. Plots of other libraries are always PNG images.
PLOT_FORMATS = ("png", "pdf", "svg")
SCREEN_DPI = 96


def plot_image(
    figure, file_format: str = "png", dpi: float = SCREEN_DPI, scale: float = 1
) -> tuple[bytes, str]:
    """Return an image of a plot and its format.

    ``dpi`` is the resolution of Matplotlib figures, ``scale`` enlarges images of
    windows. Only Matplotlib figures support other formats than PNG.
    """
    if hasattr(figure, "savefig"):
        return _matplotlib_image(figure, file_format, dpi), file_format
    from qtpy.QtWidgets import QApplication, QWidget

    _wait_until_loaded(figure)
    # Windows are drawn when Qt processes their events.
    QApplication.processEvents()
    for widget in figure.findChildren(QWidget):
        # The view of a 3D plot without the controls around it
        if hasattr(widget, "render_window") and hasattr(widget, "screenshot"):
            return _pyvista_image(widget, scale), "png"
    return _window_image(figure, scale), "png"


def close_plot(figure) -> None:
    """Close a Matplotlib figure or a plot window."""
    if hasattr(figure, "savefig"):
        import matplotlib.pyplot as plt
        from matplotlib.backend_bases import CloseEvent, FigureCanvasBase

        canvas = figure.canvas
        window = getattr(canvas.manager, "window", None)
        plt.close(figure)
        if hasattr(window, "deleteLater"):
            # Matplotlib doesn't delete its window, which keeps the figure in memory.
            FigureCanvasBase(figure)
            window.deleteLater()
        else:
            # Only windows send it, but MNE keeps the figure in memory without it.
            canvas.callbacks.process("close_event", CloseEvent("close_event", canvas))
        return
    _wait_until_loaded(figure)
    figure.close()


def keep_plot(figure) -> None:
    """Keep a plot that is not shown for later nodes, until the run is finished."""
    if hasattr(figure, "savefig"):
        # Closed Matplotlib figures can still be used.
        close_plot(figure)
    else:
        figure.setProperty(KEPT_PLOT, True)


def close_kept_plots() -> None:
    """Close the plots kept by ``keep_plot``."""
    if "qtpy" not in sys.modules:
        return
    from qtpy.QtWidgets import QApplication

    if QApplication.instance() is not None:
        for window in QApplication.topLevelWidgets():
            if window.property(KEPT_PLOT):
                close_plot(window)


def _wait_until_loaded(window) -> None:
    """Wait for the data browser of MNE, which loads its data in a thread."""
    thread = getattr(window, "load_thread", None)
    if thread is not None and thread.isRunning():
        thread.wait(30000)


def _matplotlib_image(figure, file_format: str, dpi: float) -> bytes:
    buffer = BytesIO()
    figure.savefig(buffer, format=file_format, dpi=dpi)
    return buffer.getvalue()


def _pyvista_image(plotter, scale: float) -> bytes:
    from PIL import Image

    pixels = plotter.screenshot(None, return_img=True, scale=max(1, round(scale)))
    buffer = BytesIO()
    Image.fromarray(pixels).save(buffer, format="png")
    return buffer.getvalue()


def _window_image(window, scale: float) -> bytes:
    from qtpy.QtCore import QBuffer
    from qtpy.QtGui import QPixmap
    from qtpy.QtWidgets import QGraphicsView

    for view in window.findChildren(QGraphicsView):
        # The image would lack what the data browser draws with OpenGL.
        if hasattr(view.viewport(), "context") and hasattr(view, "useOpenGL"):
            view.useOpenGL(False)
    if scale <= window.devicePixelRatioF():
        pixmap = window.grab()
    else:
        # Drawn larger instead of enlarging what is on the screen
        pixmap = QPixmap(window.size() * scale)
        pixmap.setDevicePixelRatio(scale)
        window.render(pixmap)
    data = QBuffer()
    data.open(QBuffer.OpenModeFlag.WriteOnly)
    pixmap.save(data, "PNG")
    return bytes(data.data())


def remove_plots(path: Path) -> None:
    """Remove the plots a previous run saved for the plot at ``path``.

    These are images in all formats, further plots of the same call, e.g.
    ``..._plot2.png``, and their JSON files.
    """
    extensions = "|".join((*PLOT_FORMATS, "json"))
    pattern = re.compile(rf"{re.escape(path.stem)}\d*\.({extensions})")
    for file in list(path.parent.iterdir()):
        if pattern.fullmatch(file.name):
            file.unlink()
