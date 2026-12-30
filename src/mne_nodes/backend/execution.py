import sys
from contextlib import suppress
from inspect import signature
from os.path import isdir
from pathlib import Path

import psutil
from qtpy.QtCore import (
    QCoreApplication,
    QObject,
    QProcess,
    QProcessEnvironment,
    QRunnable,
    QThreadPool,
    Signal,
    Slot,
)

from mne_nodes.backend.exception_handling import get_exception_tuple
from mne_nodes.backend.process_log import BOLD, GRAY, GREEN, RED, style
from mne_nodes.logger import logger


def build_command(metadata: dict, values: dict) -> list[str]:
    """Build argv from configured flags, omitting None and false switches.

    A null flag denotes positional/extra arguments. Lists repeat a named flag
    for each value; boolean values enable/disable a standalone flag.
    """
    command = metadata["command"]
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) and part for part in command)
    ):
        raise ValueError("command must be a nonempty list of strings.")
    arguments = metadata.get("command_args", {})
    unknown = values.keys() - arguments.keys()
    if unknown:
        raise ValueError(f"No command argument mapping for: {sorted(unknown)}")
    argv = list(command)
    for name, flag in arguments.items():
        if flag is not None and (not isinstance(flag, str) or not flag):
            raise ValueError(f"Invalid command flag for {name}: {flag!r}")
        value = values.get(name)
        if value is None or value is False:
            continue
        if value is True:
            if flag is None:
                raise ValueError(f"Boolean argument {name} requires a named flag.")
            argv.append(flag)
            continue
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if not isinstance(item, (str, int, float, Path)):
                raise TypeError(f"Unsupported command argument {name}: {type(item)}")
            if flag is not None:
                argv.append(flag)
            argv.append(str(item))
    return argv


class WorkerSignals(QObject):
    """Class for standard Worker-Signals."""

    # Emitted when the function finished and returns the return-value
    finished = Signal(object)

    # Emitted when the function throws an error and returns
    # a tuple with information about the error
    # (see get_exception_tuple)
    error = Signal(object)

    # Can be passed to function to be emitted when a part
    # of the function progresses to update a Progress-Bar
    pgbar_max = Signal(int)
    pgbar_n = Signal(int)
    pgbar_text = Signal(str)

    # Only an attribute which is stored here to maintain
    # reference when passing it to the function
    was_canceled = False


class Worker(QRunnable):
    """A class to execute a function in a seperate Thread.

    GUI code should use ``BackgroundTask`` instead, which runs a ``Worker``, shows
    its progress and guards the window meanwhile.

    Parameters
    ----------
    function
        A reference to the function which is to be executed in the thread
    include_signals
        If to include the signals into the function-call
    args
        Any Arguments passed to the executed function
    kwargs
        Any Keyword-Arguments passed to the executed function
    """

    def __init__(self, function, *args, **kwargs):
        super().__init__()

        # Store constructor arguments (re-used for processing)
        self.function = function
        self.args = args
        self.kwargs = kwargs
        # Owned by the application, so that the worker thread never deletes them
        # while the GUI thread deletes objects connected to them.
        self.signals = WorkerSignals(QCoreApplication.instance())

    @Slot()
    def run(self):
        """Initialise the runner function with passed args, kwargs."""
        # Add signals to kwargs if in parameters of function
        if "worker_signals" in signature(self.function).parameters:
            self.kwargs["worker_signals"] = self.signals

        # Retrieve args/kwargs here; and fire processing using them
        try:
            return_value = self.function(*self.args, **self.kwargs)
        except Exception:  # noqa: BLE001
            exc_tuple = get_exception_tuple()
            self.signals.error.emit(exc_tuple)
        else:
            self.signals.finished.emit(return_value)  # Done
        finally:
            # Deletes them in their own thread, after it received the result.
            self.signals.deleteLater()

    def start(self):
        QThreadPool.globalInstance().start(self)

    def cancel(self):
        self.signals.was_canceled = True


class Process(QProcess):
    """A wrapper for QProcess.

    QProcess.start() can also multiple program/argument combinations in
    sequence.
    """

    allFinished = Signal(int, QProcess.ExitStatus)

    def __init__(
        self,
        commands=None,
        proc_id=None,
        console=None,
        working_directory=None,
        self_destruct=True,
    ):
        """
        Parameters
        ----------
        commands : list[tuple[str, list]] or None
            List of program/argument combinations to execute in sequence.
            The first element of each tuple is the program to execute,
            the second element is a list of arguments. If None, no commands
            are pre-registered. Then the process has to be started with
            explicit program/arguments.
        proc_id : int | None
            Optional ID for the process.
        console : ConsoleWidget | None
            Console to forward stdout/stderr to (if None, forwarding goes to stdout/stderr).
        working_directory : str | Path | None
            Working directory to set for each process.
        self_destruct : bool
            If True, the Process object will delete itself after finishing.
        """
        super().__init__()
        self.commands = commands or []
        self.proc_id = proc_id
        self.console = console
        if working_directory is not None and isdir(working_directory):
            self.setWorkingDirectory(str(working_directory))
        self.self_destruct = self_destruct
        environment = QProcessEnvironment.systemEnvironment()
        # Unbuffered output makes print() reach the console immediately.
        environment.insert("PYTHONUNBUFFERED", "1")
        environment.insert("PYTHONIOENCODING", "utf-8")
        environment.insert("FORCE_COLOR", "1")
        environment.insert(
            "MNE_NODES_GUI_CONSOLE", "1" if self.console is not None else "0"
        )
        self.setProcessEnvironment(environment)
        self.readyReadStandardOutput.connect(self.handle_stdout)
        self.readyReadStandardError.connect(self.handle_stderr)
        self.stateChanged.connect(
            lambda state: self._write_stdout(
                style(f"Process {self.proc_id}: {state.name}\n", GRAY)
            )
        )
        self.finished.connect(self.handle_finished)

    def handle_finished(self, code, status):
        ok = code == 0 and status == QProcess.ExitStatus.NormalExit
        self._write_stdout(
            style(
                f"Process {self.proc_id} finished with exit code {code} "
                f"({status.name}).\n",
                BOLD,
                GREEN if ok else RED,
            )
        )
        # Start next process if necessary
        if len(self.commands) > 0:
            self.start()
        else:
            self.allFinished.emit(self.exitCode(), self.exitStatus())
            if self.console is not None:
                self.console.stop_streams()
            if self.self_destruct:
                self.deleteLater()

    def _write_stdout(self, text):
        if self.console is not None:
            self.console.push_stdout(text)
        elif isinstance(text, str):
            sys.stdout.write(text)

    def _write_stderr(self, text):
        if self.console is not None:
            self.console.push_stderr(text)
        elif isinstance(text, str):
            sys.stderr.write(text)

    def kill_tree(self) -> None:
        """Kill the process and all processes it started."""
        try:
            children = psutil.Process(self.processId()).children(recursive=True)
        except psutil.Error:
            children = []
        # First, so that it does not react to the end of the others.
        self.kill()
        for child in children:
            with suppress(psutil.Error):
                child.kill()

    def handle_error(self, error):
        logger.warning(f"Process {self.proc_id} encountered an error {error.value}.")

    def handle_stdout(self):
        text = self.readAllStandardOutput().data()
        self._write_stdout(text)

    def handle_stderr(self):
        text = self.readAllStandardError().data()
        self._write_stderr(text)

    def start(self, *args, **kwargs):
        # If commands are given to start(), execute them first
        if any(len(a) > 0 for a in (args, kwargs)):
            logger.debug("Starting external command")
            super().start(*args, **kwargs)
            return
        # Otherwise, start the next command in the list
        if len(self.commands) > 0:
            cmds = self.commands.pop(0)
            # Start
            program, *args = cmds
            self.setProgram(program)
            self.setArguments(args)
            super().start()
        else:
            logger.warning("Process.start() called but no commands left to execute.")
