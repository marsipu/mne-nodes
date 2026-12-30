import inspect
import multiprocessing
import os
import sys
import time
import warnings
from collections.abc import Callable
from pathlib import Path

from mne_nodes import islin, ismac, iswin
from mne_nodes.logger import logger


def get_n_jobs(n_jobs):
    """Get the number of jobs to use for parallel processing."""
    if n_jobs == -1 or n_jobs in ["auto", "max"]:
        n_cores = multiprocessing.cpu_count()
    else:
        n_cores = int(n_jobs)

    return n_cores


def compare_filep(obj, path, target_parameters=None, verbose=True):
    """Compare the parameters of the previous run to the current parameters for
    the given path.

    Parameters
    ----------
    obj : MEEG | FSMRI | Group
        A Data-Object to get the information needed
    path : str
        The path for the file to compare the parameters
    target_parameters : list | None
        The parameters to compare (set None for all)
    verbose : bool
        Set to True to print the outcome for each parameter to the console

    Returns
    -------
    result_dict : dict
        A dictionary with every parameter from target_parameters
        with a value as result:
            None, if nothing changed |
            tuple (previous_value, current_value, critical) |
            'missing', if path hasn't been saved yet
    """

    result_dict = {}
    file_name = Path(path).name
    # Try to get the parameters relevant for the last function,
    # which altered the data at path
    # The last entry in FUNCTION should be the most recent
    if not target_parameters:
        target_parameters = obj.params.keys()
    function_dict = obj.file_parameters.get(file_name, None)
    if function_dict is None:
        return {param: "missing" for param in target_parameters}
    function = function_dict["FUNCTION"]
    try:
        func_meta = obj.ct.get_function_meta(function)
    except KeyError:
        return {param: "missing" for param in target_parameters}
    critical_params = func_meta["parameters"]
    for param in target_parameters:
        try:
            previous_value = obj.file_parameters[file_name][param]
            current_value = obj.params[param]

            if str(previous_value) == str(current_value):
                result_dict[param] = "equal"
                if verbose:
                    logger.debug(f"{param} equal for {file_name}")
            else:
                if param in critical_params:
                    result_dict[param] = (previous_value, current_value, True)
                    if verbose:
                        logger.debug(
                            f"{param} changed from {previous_value} to "
                            f"{current_value} for {file_name} "
                            f"and is probably crucial for {function}"
                        )
                else:
                    result_dict[param] = (previous_value, current_value, False)
                    if verbose:
                        logger.debug(
                            f"{param} changed from {previous_value} to "
                            f"{current_value} for {file_name}"
                        )
        except KeyError:
            result_dict[param] = "missing"
            if verbose:
                logger.warning(f"{param} is missing in records for {file_name}")

    if obj.ct.settings.get("overwrite"):
        result_dict[param] = "overwrite"
        if verbose:
            logger.info(
                f"{file_name} will be overwritten anyway"
                f" because Overwrite=True (Settings)"
            )

    return result_dict


def check_kwargs(kwargs, function):
    kwargs = kwargs.copy()

    existing_kwargs = inspect.signature(function).parameters

    for kwarg in [k for k in kwargs if k not in existing_kwargs]:
        kwargs.pop(kwarg)

    return kwargs


def count_dict_keys(d, max_level=None):
    """Count the number of keys of a nested dictionary."""
    keys = 0
    for value in d.values():
        if isinstance(value, dict):
            if max_level is None:
                keys += count_dict_keys(value)
            elif max_level > 1:
                keys += count_dict_keys(value, max_level - 1)
            else:
                keys += 1
        else:
            keys += 1

    return keys


def shutdown():
    if iswin:
        os.system("shutdown /s")
    if islin:
        os.system("sudo shutdown now")
    if ismac:
        os.system("sudo shutdown -h now")


def restart_program():
    """Restarts the current program, with file objects and descriptors
    cleanup."""
    logger.info("Restarting")
    import psutil

    try:
        p = psutil.Process(os.getpid())
        for handler in p.open_files() + p.connections():
            os.close(handler.fd)
    except (OSError, psutil.Error):
        logger.exception("Failed to close all open file descriptors during restart.")

    python = sys.executable
    os.execl(python, python, *sys.argv)


def _get_func_param_kwargs(func, params):
    kwargs = {
        kwarg: params.get(kwarg, None) for kwarg in inspect.signature(func).parameters
    }

    return kwargs


def init_plotting() -> None:
    """Show Matplotlib figures without blocking the pipeline execution."""
    import matplotlib.pyplot as plt

    # mne-qt-browser up to 0.7.5 shows this harmless warning several times for each
    # closed data browser.
    warnings.filterwarnings(
        "ignore", "libpyside: Failed to disconnect", category=RuntimeWarning
    )
    # MNE shows it when the surface of a brain with selected labels changes. They do move
    # with the surface, only foci don't.
    warnings.filterwarnings(
        "ignore", "Foci and label/annotation outlines", category=RuntimeWarning
    )
    show = plt.show

    def show_nonblocking(*args, **kwargs):
        kwargs["block"] = False
        return show(*args, **kwargs)

    # wait_for_plots() needs the original to block at the end of the pipeline.
    show_nonblocking.original = show
    plt.show = show_nonblocking


# Qt property of plots which are not shown, but kept for later nodes
KEPT_PLOT = "mne_nodes_kept_plot"


def open_plot_windows() -> list:
    """Return the visible top-level Qt windows of the current process.

    This includes MNE's Qt raw browser, PyVista/MNE 3D figures and Matplotlib
    figures using a Qt backend. Widgets embedded in a graphics scene, such as
    nodes of a node graph, count as top-level for Qt but are no plot windows.
    """
    if "qtpy" not in sys.modules:
        return []
    from qtpy.QtCore import Qt
    from qtpy.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return []
    window_types = (Qt.WindowType.Window, Qt.WindowType.Dialog)
    return [
        widget
        for widget in app.topLevelWidgets()
        if widget.isVisible()
        and not widget.property(KEPT_PLOT)
        and widget.windowType() in window_types
        and widget.graphicsProxyWidget() is None
    ]


def non_qt_figures() -> list[int]:
    """Return the numbers of Matplotlib figures in windows of another GUI toolkit."""
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is None or not plt.get_fignums():
        return []
    toolkits = ("gtk", "macosx", "tk", "wx")
    return plt.get_fignums() if plt.get_backend().lower().startswith(toolkits) else []


def label_plot_windows(name: str) -> None:
    """Add the name of a recording to the titles of its new plot windows."""
    for window in open_plot_windows():
        if window.property("recording") is None:
            window.setProperty("recording", name)
            title = window.windowTitle()
            if name not in title:
                window.setWindowTitle(f"{title} - {name}" if title else name)


def theme_plot_windows() -> None:
    """Show the plot windows of a run in the theme of mne-nodes.

    The packages that plot create the application of Qt when they need it, which must
    not happen earlier, as runs without plots work without a display.
    """
    from qtpy.QtWidgets import QApplication

    def set_theme() -> None:
        from mne_nodes.gui.gui_theme import set_plot_theme

        set_plot_theme()

    if QApplication.instance() is not None:
        set_theme()
        return
    create = QApplication.__init__

    def themed(app, *args, **kwargs):
        create(app, *args, **kwargs)
        set_theme()

    QApplication.__init__ = themed


def sleep_with_plots(seconds: float) -> None:
    """Wait, but let the user work with open plot windows meanwhile."""
    end = time.monotonic() + seconds
    while open_plot_windows() and time.monotonic() < end:
        from qtpy.QtWidgets import QApplication

        QApplication.processEvents()
        time.sleep(0.02)
    time.sleep(max(0.0, end - time.monotonic()))


class UserTime:
    """Measures how long functions wait for the user to close a window.

    Functions wait in an event loop of Qt, e.g. ``raw.plot(block=True)``.
    ``on_wait`` is called with True when they start to wait and with False after.
    """

    def __init__(self, on_wait: Callable[[bool], None]):
        from qtpy.QtCore import QEventLoop
        from qtpy.QtWidgets import QApplication, QDialog

        self.seconds = 0.0
        self._on_wait = on_wait
        self._waiting = False
        for owner in (QEventLoop, QDialog):
            owner.exec = self._measured(owner.exec)
        QApplication.exec = staticmethod(self._measured(QApplication.exec))

    def _measured(self, execute: Callable) -> Callable:
        from mne_nodes.backend.held_plots import show_for_user
        from mne_nodes.backend.plot_collection import show_held_back
        from mne_nodes.backend.plot_windows import sync_plot_windows

        def measured(*args, **kwargs):
            if self._waiting:
                return execute(*args, **kwargs)
            self._waiting = True
            start = time.monotonic()
            show_for_user(waiting=True)
            show_held_back()
            # The app can close the window this waits for.
            sync_plot_windows()
            try:
                self._on_wait(True)
                return execute(*args, **kwargs)
            finally:
                self.seconds += time.monotonic() - start
                self._waiting = False
                show_for_user(waiting=False)
                self._on_wait(False)

        return measured


def wait_for_plots(poll_interval: int = 200) -> None:
    """Block until the user closed all plot windows opened by this process.

    Parameters
    ----------
    poll_interval : int
        Interval in milliseconds to check for remaining open windows.
    """
    from mne_nodes.backend.plot_windows import sync_plot_windows

    plt = sys.modules.get("matplotlib.pyplot")
    non_qt_matplotlib = bool(non_qt_figures())
    windows = open_plot_windows()
    if non_qt_matplotlib:
        if windows:
            plt.show(block=False)
        else:
            print("Waiting for Matplotlib figures to be closed...", flush=True)
            if sync_plot_windows():
                # Also opens figures the functions did not show, like the call below.
                plt.show(block=False)
            # Requests of the app are handled first, as they can close all figures.
            while sync_plot_windows() and plt.get_fignums():
                # Unlike plt.pause(), this doesn't raise the windows each time.
                plt.gcf().canvas.start_event_loop(0.2)
            if plt.get_fignums():
                getattr(plt.show, "original", plt.show)(block=True)
    windows = open_plot_windows()
    if len(windows) == 0:
        return
    from qtpy.QtCore import QEventLoop, QTimer

    print(f"Waiting for {len(windows)} plot window(s) to be closed...", flush=True)
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(poll_interval)
    timer.timeout.connect(
        lambda: (
            None
            if open_plot_windows() or (non_qt_matplotlib and plt.get_fignums())
            else loop.quit()
        )
    )
    timer.start()
    matplotlib_timer = None
    if non_qt_matplotlib:
        matplotlib_timer = QTimer()
        matplotlib_timer.setInterval(10)
        matplotlib_timer.timeout.connect(
            lambda: plt.pause(0.001) if plt.get_fignums() else None
        )
        matplotlib_timer.start()
    sync_plot_windows()
    loop.exec()
    timer.stop()
    if matplotlib_timer is not None:
        matplotlib_timer.stop()
    print("All plot windows closed.", flush=True)


def delete_closed_windows() -> None:
    """Delete windows that are closed, but not deleted yet.

    Otherwise, Python may delete them after the application of Qt when the process
    ends, which can crash it, e.g. after using 3D plots and the data browser of MNE.
    """
    if "qtpy" not in sys.modules:
        return
    from qtpy.QtCore import QCoreApplication, QEvent

    if QCoreApplication.instance() is not None:
        # PyQt needs the event type as a number.
        event_type = QEvent.Type.DeferredDelete
        QCoreApplication.sendPostedEvents(
            None, getattr(event_type, "value", event_type)
        )


def is_test():
    return "PYTEST_CURRENT_TEST" in os.environ


def _run_from_script():
    return "__main__.py" in sys.argv[0]
