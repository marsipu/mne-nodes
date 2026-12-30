"""Count and close the plot windows of pipeline runs from the app.

Plot windows belong to the process that opened them: the run or one of its workers
for parallel recordings. They share a folder with the app, whose path they get in
``FOLDER_ENV``. Each process writes the number of its windows there and looks for a
request of the app to close them.
"""

import os
import sys
import uuid
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil

from mne_nodes.backend.held_plots import count_held, is_held
from mne_nodes.backend.pipeline_utils import non_qt_figures, open_plot_windows

FOLDER_ENV = "MNE_NODES_PLOT_FOLDER"
_REQUEST = "close"
# Interval in ms to look for requests while the process runs an event loop
_INTERVAL = 300


class RunPlots:
    """The plot windows of a run, as seen from the app."""

    def __init__(self) -> None:
        self._temporary = TemporaryDirectory(
            prefix="mne-nodes-plots-", ignore_cleanup_errors=True
        )
        self.folder = Path(self._temporary.name)

    def count(self) -> tuple[int, int, int]:
        """Return the number of open plot windows of all processes of the run.

        The second number are the plots that are shown when it is finished, the third
        those saved as images.
        """
        opened = held = saved = 0
        for path in self.folder.glob("windows-*"):
            with suppress(OSError, ValueError):
                numbers = [int(n) for n in path.read_text(encoding="utf-8").split()]
                n_opened, n_held, n_saved = numbers
                saved += n_saved
                # Processes may be stopped with open windows.
                if psutil.pid_exists(int(path.name.removeprefix("windows-"))):
                    opened += n_opened
                    held += n_held
        return opened, held, saved

    def close_windows(self) -> None:
        """Ask the processes to close the windows that are open now.

        A process that is computing does it after its current node.
        """
        _write(self.folder / _REQUEST, uuid.uuid4().hex)

    def cleanup(self) -> None:
        """Remove the folder after the run ended."""
        self._temporary.cleanup()


class _ProcessPlots:
    """The plot windows of this process, which the app can close."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._known: list = []
        self._count = (0, 0, 0)
        self._request = self._read_request()
        self._timer = None

    def _read_request(self) -> str:
        try:
            return (self.folder / _REQUEST).read_text(encoding="utf-8")
        except OSError:
            return ""

    def sync(self) -> None:
        """Close windows on request and tell the app how many are open."""
        request = self._read_request()
        if request and request != self._request:
            self._request = request
            # The user has not seen newer ones when asking to close them.
            _close([plot for plot in _open_plots() if plot in self._known])
        self._known = _open_plots()
        count = (len(self._known), count_held(), _n_saved)
        if count != self._count:
            with suppress(OSError):
                path = self.folder / f"windows-{os.getpid()}"
                _write(path, " ".join(map(str, count)))
                self._count = count
        self._start_timer()

    def _start_timer(self) -> None:
        """Keep looking for requests whenever the event loop of Qt runs."""
        if self._timer is not None or "qtpy" not in sys.modules:
            return
        from qtpy.QtCore import QTimer
        from qtpy.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            self._timer = QTimer(app)
            self._timer.timeout.connect(self.sync)
            self._timer.start(_INTERVAL)


_process: _ProcessPlots | None = None
# The number of plots this process saved as images
_n_saved = 0


def count_saved_plots(number: int = 1) -> None:
    """Count plots saved as images, which the app shows with the next sync."""
    global _n_saved
    _n_saved += number


def sync_plot_windows() -> bool:
    """Close windows on request of the app and tell it how many are open.

    Returns False if this process was not started by the app.
    """
    global _process
    if _process is None:
        folder = os.environ.get(FOLDER_ENV)
        if not folder:
            return False
        _process = _ProcessPlots(Path(folder))
    _process.sync()
    return True


def close_plot_windows() -> None:
    """Close all plot windows of this process."""
    _close(_open_plots())


def _open_plots() -> list:
    """Return the windows of Qt and the numbers of figures shown without it."""
    windows = [window for window in open_plot_windows() if not is_held(window)]
    return [*windows, *non_qt_figures()]


def _close(plots: list) -> None:
    for plot in plots:
        if isinstance(plot, int):
            sys.modules["matplotlib.pyplot"].close(plot)
        else:
            # Closing a window can delete others that belong to it.
            with suppress(RuntimeError):
                plot.close()


def _write(path: Path, text: str) -> None:
    """Write a file that other processes never read incompletely."""
    temporary = path.with_name(f".{path.name}-{os.getpid()}")
    temporary.write_text(text, encoding="utf-8")
    try:
        temporary.replace(path)
    except PermissionError:
        # On Windows, a file can't be replaced while another process reads it.
        path.write_text(text, encoding="utf-8")
