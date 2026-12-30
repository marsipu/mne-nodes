from __future__ import annotations

import sys
import time

import pytest
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QWidget

from mne_nodes.backend.execution import Process, WorkerSignals
from mne_nodes.backend.threads import map_threads
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.console import ConsoleWidget
from mne_nodes.gui.dialogs.run_dialogs import ProcessDialog


def _wait_for_console_output(qtbot, get_text, expected_substrings, timeout_s=5.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        text = get_text()
        if all(s in text for s in expected_substrings):
            return text
        qtbot.wait(50)
    return get_text()


def test_process(qtbot):
    """Unbuffered stdout/stderr reach the console while the process still runs."""
    console = ConsoleWidget()
    qtbot.addWidget(console)
    console.show()
    process = Process(console=console, self_destruct=False)
    assert process.processEnvironment().value("MNE_NODES_GUI_CONSOLE") == "1"
    process.start(
        sys.executable,
        [
            "-c",
            (
                "import sys, time\n"
                "from mne_nodes.backend import process_log as log\n"
                "log.pipeline_start()\n"
                "with log.function('step'):\n"
                "    print('TEST_OUT')\n"
                "    print('TEST_ERR', file=sys.stderr)\n"
                "    time.sleep(30)\n"
            ),
        ],
    )
    console_text = _wait_for_console_output(
        qtbot, console.toPlainText, ["TEST_OUT", "TEST_ERR"], timeout_s=15
    )
    assert process.state() != Process.ProcessState.NotRunning
    process.kill()
    process.waitForFinished(5000)
    assert "TEST_OUT" in console_text, "Stdout not captured in console"
    assert "TEST_ERR" in console_text, "Stderr not captured in console"
    # Function output is indented inside the function's frame.
    assert "▶ step" in console_text
    assert "│ TEST_OUT" in console_text
    assert "\x1b" not in console_text


def test_process_dialog_waits_for_all_commands(qtbot):
    """Only the final command completes the dialog and sets its exit code."""
    dialog = ProcessDialog(
        commands=[
            (sys.executable, "-c", "pass"),
            (sys.executable, "-c", "import sys; sys.exit(7)"),
        ],
        blocking=False,
        show_console=False,
    )
    qtbot.addWidget(dialog)
    completions = []
    dialog.process.finished.connect(
        lambda code, status: completions.append((code, dialog.is_finished))
    )
    with qtbot.waitSignal(dialog.process.destroyed, timeout=5000):
        assert not dialog.is_finished
    assert completions == [(0, False), (7, True)]
    assert dialog.exit_code == 7


@pytest.mark.timeout(10)
def test_background_task_dialog(qtbot):
    """Dialog tasks guard their owner, cancel cooperatively and stay open."""
    from threading import Event

    from qtpy.QtWidgets import QWidget

    started = Event()

    def work(x, y, worker_signals):
        worker_signals.pgbar_max.emit(1)
        started.set()
        while not worker_signals.was_canceled:
            time.sleep(0.01)
        worker_signals.pgbar_n.emit(1)
        return x + y

    owner = QWidget()
    qtbot.addWidget(owner)
    owner.show()
    task = BackgroundTask(
        owner, work, title="Adding", cancelable=True, keep_open=True, x=2, y=3
    )
    dialog = task.dialog
    qtbot.waitUntil(started.is_set)
    assert not owner.close()
    with qtbot.waitSignal(task.finished) as finished:
        qtbot.mouseClick(dialog.cancel_bt, Qt.MouseButton.LeftButton)
    assert finished.args == [5]
    assert dialog.isVisible()
    # The button now closes the dialog.
    qtbot.mouseClick(dialog.cancel_bt, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible()
    assert owner.close()


def test_map_threads():
    """Keep the order, stop after errors or canceling and restore the log level."""
    from threading import Barrier

    import mne

    signals = WorkerSignals()
    progress = []
    signals.pgbar_n.connect(progress.append, Qt.ConnectionType.DirectConnection)
    barrier = Barrier(4)
    level = mne.utils.logger.level

    def work(item):
        # Passes only if 4 items are processed at the same time.
        barrier.wait(5)
        with mne.use_log_level("ERROR" if item % 2 else "DEBUG"):
            time.sleep(0.01 * (4 - item % 4))
        return item

    assert map_threads(work, range(8), worker_signals=signals, n_threads=4) == [
        *range(8)
    ]
    assert progress == [*range(1, 9)]
    assert mne.utils.logger.level == level

    done = []

    def fail(item):
        done.append(item)
        if item == 1:
            raise ValueError("Unreadable")
        time.sleep(0.01)

    with pytest.raises(ValueError, match="Unreadable"):
        map_threads(fail, range(100), n_threads=2)
    assert len(done) < 100

    def cancel(item):
        signals.was_canceled = item == 2
        return item

    assert map_threads(cancel, range(9), worker_signals=signals, n_threads=1) == [
        0,
        1,
        2,
    ]


def test_worker_signals_deleted_in_main_thread(qtbot):
    """The worker must not delete them while the GUI deletes their receivers."""
    from threading import get_ident

    from mne_nodes.backend.execution import Worker

    threads = []
    worker = Worker(lambda: None)
    worker.signals.destroyed.connect(
        lambda: threads.append(get_ident()), Qt.ConnectionType.DirectConnection
    )
    worker.start()
    del worker
    qtbot.waitUntil(lambda: bool(threads))
    assert threads == [get_ident()]


@pytest.mark.parametrize("dropped_early", [False, True])
def test_background_task_releases_window(qtbot, dropped_early):
    """A task must not delete its window, which would delete the task twice."""
    window = QWidget()
    results, deleted = [], []
    window.destroyed.connect(lambda: deleted.append(True))
    task = BackgroundTask(window, lambda: 1, title="Work")
    task.finished.connect(results.append)
    del task
    if not dropped_early:
        qtbot.waitUntil(lambda: bool(results))
        assert not deleted
    del window
    qtbot.waitUntil(lambda: bool(deleted))
    assert results == [1]


def test_ui_response_workers(qtbot, monkeypatch):
    """UI tasks isolate progress, retain owners, and release guards on failures."""
    from threading import Event

    from qtpy.QtCore import QTimer
    from qtpy.QtWidgets import QLineEdit, QMainWindow, QWidget

    import mne_nodes
    from mne_nodes.backend.exception_handling import ExceptionTuple
    from mne_nodes.gui import background_task
    from mne_nodes.gui.widget_registry import widget_registry

    window = QMainWindow()
    qtbot.addWidget(window)
    selection = QLineEdit("original")
    window.setCentralWidget(selection)
    window.show()
    progress = background_task.UIProgress(window.statusBar())
    window.statusBar().addPermanentWidget(progress)
    window.statusBar().showMessage("Pipeline running")
    monkeypatch.setattr(
        background_task,
        "get_widget",
        lambda name: progress if name == "ui_progress" else None,
    )
    releases = [Event(), Event()]

    def work(index, worker_signals):
        worker_signals.pgbar_max.emit(2)
        worker_signals.pgbar_n.emit(1)
        worker_signals.pgbar_text.emit(f"Checking item {index}")
        if not releases[index].wait(5):
            raise TimeoutError("Test did not release UI worker")
        if index:
            raise ValueError("UI lookup failed")
        return "ready"

    first = background_task.BackgroundTask(window, work, title="Selection", index=0)
    second = background_task.BackgroundTask(window, work, title="History", index=1)
    try:
        qtbot.waitUntil(lambda: first.value == second.value == 1)
        qtbot.keyClicks(selection, "x")
        assert selection.text() == "original"
        assert not window.close()
        second.cancel()
        assert not first.worker.signals.was_canceled
        with qtbot.waitSignal(second.finished) as completed:
            releases[1].set()
        assert isinstance(completed.args[0], ExceptionTuple)
        assert isinstance(completed.args[0][1], ValueError)
        assert progress._tasks == [first]
        qtbot.keyClicks(selection, "x")
        assert selection.text() == "original"
        with qtbot.waitSignal(first.finished) as completed:
            releases[0].set()
        assert completed.args == ["ready"]
        assert not progress._tasks
        qtbot.keyClicks(selection, "x")
        assert selection.text() == "originalx"
        assert window.statusBar().currentMessage() == "Pipeline running"

        monkeypatch.setattr(mne_nodes, "gui_mode", True)

        def fail():
            raise ValueError("Cannot plan selection")

        with pytest.raises(ValueError, match="Cannot plan selection"):
            background_task.BackgroundTask.run(window, fail, title="Planning")
        assert window.isEnabled()
        assert not progress._tasks

        # A parentless task must not be owned by a viewer awaiting deletion.
        retired_viewer = QWidget()
        widget_registry().register("viewer", retired_viewer)
        released = Event()
        task = background_task.BackgroundTask(
            None, lambda: released.wait(5), title="Loading UI data"
        )
        QTimer.singleShot(0, retired_viewer.deleteLater)
        QTimer.singleShot(25, released.set)
        try:
            assert task.wait()
        finally:
            released.set()
    finally:
        for release in releases:
            release.set()
        qtbot.waitUntil(lambda: first.is_finished and second.is_finished)
