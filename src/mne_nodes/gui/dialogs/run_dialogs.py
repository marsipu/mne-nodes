"""Dialogs showing the progress of background tasks and processes."""

from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QDialog,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.execution import Process
from mne_nodes.gui.console import ConsoleWidget, MainConsoleWidget
from mne_nodes.gui.dialogs.user_interaction import warning_message
from mne_nodes.gui.gui_theme import app_font, theme_window
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window


class _RunDialog(QDialog):
    """Show running work and refuse closing until it has finished."""

    def __init__(self, parent, title, *, show_cancel, show_close, close_directly):
        super().__init__(parent)
        if parent is None:
            theme_window(self)
        self.close_directly = close_directly
        self.is_finished = False

        layout = QVBoxLayout(self)
        if title:
            self.setWindowTitle(title)
            title_label = QLabel(title)
            title_label.setFont(app_font(18, bold=True))
            layout.addWidget(title_label)

        self.init_content(layout)

        # Cancels the work and closes the dialog once it has finished
        self.show_close = show_close
        self.cancel_bt = QPushButton("Cancel")
        self.cancel_bt.clicked.connect(self._button_clicked)
        self.cancel_bt.setVisible(show_cancel)
        layout.addWidget(self.cancel_bt, alignment=Qt.AlignmentFlag.AlignRight)

    def init_content(self, layout):
        raise NotImplementedError

    def showEvent(self, event):
        """Open no larger than the screen allows, e.g. with a console."""
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def _button_clicked(self):
        if self.is_finished:
            self.close()
        else:
            self.cancel()

    def cancel(self):
        raise NotImplementedError

    def mark_finished(self):
        """Enable closing once the work has finished."""
        self.is_finished = True
        self.cancel_bt.setText("Close")
        self.cancel_bt.setEnabled(True)
        if self.show_close:
            self.cancel_bt.show()
        if self.close_directly:
            self.close()

    def closeEvent(self, event):
        if self.is_finished:
            self.on_closed()
            event.accept()
        else:
            warning_message(
                "Closing not possible! You can't close this Dialog before this "
                "operation finished!",
                parent=self,
            )
            event.ignore()

    def reject(self):
        """Apply the same running-work close guard to Escape."""
        self.close()

    def on_closed(self):
        pass


class TaskDialog(_RunDialog):
    """Show the progress of a dialog-mode ``BackgroundTask``.

    Create it through ``BackgroundTask``, which owns the worker and its result.
    """

    def __init__(self, task, parent, *, console, cancelable, keep_open):
        self.task = task
        self.show_console = console
        super().__init__(
            parent,
            task.title,
            show_cancel=cancelable,
            show_close=keep_open,
            close_directly=not keep_open,
        )
        task.progress_changed.connect(self._refresh)
        self._refresh()
        self.open()

    def init_content(self, layout):
        self.progress_label = QLabel()
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.progress_label.setWordWrap(True)
        self.progress_label.hide()
        layout.addWidget(self.progress_label)
        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)
        if self.show_console:
            self.console_output = MainConsoleWidget()
            layout.addWidget(self.console_output)

    def _refresh(self):
        task = self.task
        self.progress_label.setText(task.text)
        self.progress_label.setVisible(bool(task.text))
        self.progress_bar.setRange(0, task.maximum)
        self.progress_bar.setValue(task.value)

    def cancel(self):
        self.task.cancel()
        self.cancel_bt.setEnabled(False)

    def on_closed(self):
        self.deleteLater()


class ProcessDialog(_RunDialog):
    """Run commands and retain their final exit code after process cleanup.

    ``exit_code`` is None until all commands have finished.
    """

    def __init__(
        self,
        commands: list[tuple[str, ...]],
        parent: QWidget | None = None,
        show_buttons: bool = True,
        show_console: bool = True,
        close_directly: bool = False,
        title: str | None = None,
        blocking: bool = True,
    ):
        self.commands = commands
        self.show_console = show_console
        self.console = None
        self.exit_code: int | None = None

        super().__init__(
            parent,
            title,
            show_cancel=show_buttons,
            show_close=show_buttons,
            close_directly=close_directly,
        )
        self.process.start()
        if blocking:
            self.exec()
        else:
            self.open()

    def init_content(self, layout):
        if self.show_console:
            self.console = ConsoleWidget()
            layout.addWidget(self.console)

        self.process = Process(self.commands, console=self.console, self_destruct=True)
        self.process.allFinished.connect(self.process_finished)

    def cancel(self):
        self.process.kill()

    def process_finished(self, exit_code: int):
        self.exit_code = exit_code
        self.mark_finished()
