"""Status-bar progress for UI-response workers, separate from pipeline processes."""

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

from mne_nodes.backend.execution import Worker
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
        self._tasks: list[UIWorker] = []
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

    def add_task(self, task: "UIWorker") -> None:
        """Track a UI task until completion or destruction."""
        self._tasks.append(task)
        task.progress_changed.connect(self._schedule_refresh)
        task.thread_finished.connect(partial(self._remove_task, task))
        task.destroyed.connect(partial(self._remove_task, task))
        self._refresh()

    def _remove_task(self, task: "UIWorker", _result=None) -> None:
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


class UIWorker(QObject):
    """Run UI-response work with status progress and guarded result application.

    Completion returns either the function result or its ExceptionTuple. Callers
    must handle failures. No pipeline execution or console routing is involved.
    Set guard_input=False only when the caller guards its own changing controls,
    for example to leave a cooperative cancellation button available.
    """

    thread_finished = Signal(object)
    progress_changed = Signal()

    def __init__(
        self, parent, function, *, title: str, guard_input: bool = True, **kwargs
    ) -> None:
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            raise TypeError("UI workers require a QApplication.")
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
        self._guard_input = guard_input
        self._app.installEventFilter(self)
        progress = get_widget("ui_progress")
        if isinstance(progress, UIProgress):
            progress.add_task(self)
        QTimer.singleShot(0, self.worker.start)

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
        """Update completed UI work on the GUI thread."""
        self.value = value
        self.progress_changed.emit()

    @Slot(str)
    def set_text(self, text: str) -> None:
        """Expose detailed progress without resizing the status area."""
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
            self.thread_finished.connect(loop.quit)
            self.destroyed.connect(loop.quit)
            loop.exec()
        if not self.is_finished:
            raise RuntimeError("The UI task owner was destroyed before work completed.")
        return self.return_value

    @Slot(object)
    def _finished(self, result) -> None:
        self.return_value = result
        self.is_finished = True
        self._app.removeEventFilter(self)
        self.thread_finished.emit(result)
        self.deleteLater()
