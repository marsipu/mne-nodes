"""Run GUI background work with status-bar or dialog progress."""

from functools import partial

from qtpy.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer, Signal, Slot
from qtpy.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QWidget,
)

import mne_nodes
from mne_nodes.backend.exception_handling import ExceptionTuple
from mne_nodes.backend.execution import Worker
from mne_nodes.gui.dialogs.run_dialogs import TaskDialog
from mne_nodes.gui.widget_registry import dialog_parent, get_widget

_INPUT_EVENTS = frozenset(
    (
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease,
        QEvent.Type.MouseButtonDblClick,
        QEvent.Type.KeyPress,
        QEvent.Type.KeyRelease,
        QEvent.Type.Shortcut,
        QEvent.Type.ShortcutOverride,
        QEvent.Type.Wheel,
        QEvent.Type.ContextMenu,
        QEvent.Type.InputMethod,
        QEvent.Type.TouchBegin,
        QEvent.Type.TouchUpdate,
        QEvent.Type.TouchEnd,
        QEvent.Type.TabletPress,
        QEvent.Type.TabletMove,
        QEvent.Type.TabletRelease,
        QEvent.Type.DragEnter,
        QEvent.Type.DragMove,
        QEvent.Type.Drop,
    )
)


class UIProgress(QWidget):
    """Keep a permanent status area showing the most recent active UI task."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tasks: list[BackgroundTask] = []
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 0, 0)
        self.label = QLabel()
        self.label.setMaximumWidth(320)
        self.label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        layout.addWidget(self.label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(120)
        layout.addWidget(self.progress_bar)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(50)
        self._refresh_timer.timeout.connect(self._refresh)
        self._refresh()

    def add_task(self, task: "BackgroundTask") -> None:
        """Track a UI task until completion or destruction."""
        self._tasks.append(task)
        task.progress_changed.connect(self._schedule_refresh)
        task.finished.connect(partial(self._remove_task, task))
        task.destroyed.connect(partial(self._remove_task, task))
        self._refresh()

    def _remove_task(self, task: "BackgroundTask", _result=None) -> None:
        if task in self._tasks:
            self._tasks.remove(task)
            self._refresh()

    @Slot()
    def _schedule_refresh(self) -> None:
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    @Slot()
    def _refresh(self) -> None:
        self.setVisible(bool(self._tasks))
        if not self._tasks:
            return
        task = self._tasks[-1]
        text = f"UI: {task.title}"
        if len(self._tasks) > 1:
            text = f"UI ({len(self._tasks)}): {task.title}"
        self.label.setText(
            self.label.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, self.label.maximumWidth()
            )
        )
        self.setToolTip("\n".join(f"{job.title}: {job.text}" for job in self._tasks))
        self.progress_bar.setRange(0, task.maximum)
        self.progress_bar.setValue(task.value)
        self.progress_bar.setTextVisible(task.maximum > 0)


class BackgroundTask(QObject):
    """Run a function in a worker thread and show its progress to the user.

    By default, progress appears in the status bar's UI area and input to the
    owner window is ignored until the work is done. Any dialog option shows a
    modal progress dialog instead. The owner window cannot be closed while the
    work runs. ``finished`` emits the function result or its ExceptionTuple, so
    callers must handle failures. Use :meth:`run` to wait for the result and
    raise failures.

    Parameters
    ----------
    parent : QWidget | None
        Widget the work belongs to. None uses the main window.
    function : callable
        Function to run. It receives ``worker_signals`` if it accepts them.
    title : str
        Short description shown with the progress.
    dialog : bool
        Show the progress in a modal dialog instead of the status bar.
    console : bool
        Show a console with the application output in the dialog.
    cancelable : bool
        Show a Cancel button in the dialog for cooperative cancellation.
    keep_open : bool
        Keep the dialog open after completion until the user closes it.
    guard_input : bool
        Ignore input to the owner window during status-bar work. Disable only
        when the caller guards its own controls, e.g. to keep a cancel button.
    **kwargs
        Keyword arguments for ``function``.
    """

    finished = Signal(object)
    progress_changed = Signal()

    def __init__(
        self,
        parent,
        function,
        *,
        title: str,
        dialog: bool = False,
        console: bool = False,
        cancelable: bool = False,
        keep_open: bool = False,
        guard_input: bool = True,
        **kwargs,
    ) -> None:
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            raise TypeError("Background tasks require a QApplication.")
        owner = (
            dialog_parent(parent) if parent is not None else get_widget("main_window")
        )
        super().__init__(owner)
        self._app = app
        self.title = title
        self.maximum = 0
        self.value = 0
        self.text = ""
        self.is_finished = False
        self.return_value = None
        self.worker = Worker(function, **kwargs)
        self.worker.signals.finished.connect(self._finished)
        self.worker.signals.error.connect(self._finished)
        self.worker.signals.pgbar_max.connect(self.set_maximum)
        self.worker.signals.pgbar_n.connect(self.set_value)
        self.worker.signals.pgbar_text.connect(self.set_text)
        self._owner = owner.window() if owner is not None else None
        self.dialog = None
        if dialog or console or cancelable or keep_open:
            # The modal dialog guards input itself.
            self._guard_input = False
            self.dialog = TaskDialog(
                self, owner, console=console, cancelable=cancelable, keep_open=keep_open
            )
        else:
            self._guard_input = guard_input
            progress = get_widget("ui_progress")
            if isinstance(progress, UIProgress):
                progress.add_task(self)
        self._app.installEventFilter(self)
        QTimer.singleShot(0, self.worker.start)

    @classmethod
    def run(
        cls,
        parent,
        function,
        *,
        title: str,
        dialog: bool = False,
        console: bool = False,
        cancelable: bool = False,
        **kwargs,
    ):
        """Wait for ``function`` and return its result or raise its exception.

        Outside GUI mode, the function runs directly in the calling thread.
        """
        if not mne_nodes.gui_mode:
            return function(**kwargs)
        task = cls(
            parent,
            function,
            title=title,
            dialog=dialog,
            console=console,
            cancelable=cancelable,
            **kwargs,
        )
        result = task.wait()
        if isinstance(result, ExceptionTuple):
            raise result[1]
        return result

    def eventFilter(self, watched, event) -> bool:
        """Guard edits without flashing disabled window styles during brief work."""
        if self.is_finished or self._owner is None:
            return False
        if event.type() == QEvent.Type.Close and watched is self._owner:
            event.ignore()
            return True
        dragging = (
            event.type() == QEvent.Type.MouseMove
            and event.buttons() != Qt.MouseButton.NoButton
        )
        if self._guard_input and (event.type() in _INPUT_EVENTS or dragging):
            target = watched
            while target is not None:
                if target is self._owner:
                    event.accept()
                    return True
                target = target.parent()
        return False

    @Slot(int)
    def set_maximum(self, maximum: int) -> None:
        """Set a determinate maximum, or zero for an indeterminate task."""
        self.maximum = maximum
        self.progress_changed.emit()

    @Slot(int)
    def set_value(self, value: int) -> None:
        """Update completed work on the GUI thread."""
        self.value = value
        self.progress_changed.emit()

    @Slot(str)
    def set_text(self, text: str) -> None:
        """Show detailed progress text."""
        self.text = text
        self.progress_changed.emit()

    def cancel(self) -> None:
        """Request cooperative cancellation without releasing result guards."""
        self.worker.cancel()
        self.progress_changed.emit()

    def wait(self):
        """Wait for a result while continuing to process Qt progress and timers."""
        if not self.is_finished:
            loop = QEventLoop()
            self.finished.connect(loop.quit)
            self.destroyed.connect(loop.quit)
            loop.exec()
        if not self.is_finished:
            raise RuntimeError("The task owner was destroyed before work completed.")
        return self.return_value

    @Slot(object)
    def _finished(self, result) -> None:
        self.return_value = result
        self.is_finished = True
        self._app.removeEventFilter(self)
        if self.dialog is not None:
            self.dialog.mark_finished()
        self.finished.emit(result)
        self.deleteLater()
        # As the last reference to the window, it would delete the window, and with
        # it this task again, while this task is deleted.
        self._owner = None
