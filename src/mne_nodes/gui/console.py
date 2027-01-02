from __future__ import annotations

import atexit
import codecs
import json
import queue
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from functools import wraps
from html import escape
from pathlib import Path
from threading import Event, Lock

from ansi2html import Ansi2HTMLConverter
from qtpy.QtCore import (
    QObject,
    QProcess,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
)
from qtpy.QtGui import QDesktopServices, QTextCursor
from qtpy.QtWidgets import (
    QApplication,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QStackedWidget,
    QTabBar,
    QTabWidget,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)
from rich.ansi import AnsiDecoder

from mne_nodes.backend.execution import Process
from mne_nodes.backend.plot_windows import FOLDER_ENV, RunPlots
from mne_nodes.backend.settings import Settings
from mne_nodes.backend.streams import init_streams
from mne_nodes.gui.dialogs.process_output_dialog import ProcessOutputDialog
from mne_nodes.gui.dialogs.user_interaction import ask_user, raise_user_attention
from mne_nodes.gui.gui_theme import code_font
from mne_nodes.gui.gui_utils import fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.run_overview import RunOverview
from mne_nodes.gui.run_status_bar import RunStatusBar
from mne_nodes.logger import logger

# Maximum initial share of the main window, keeping the node canvas usable.
CONSOLE_DOCK_SHARE = 0.3
# Interval in ms to look for open plot windows of a run
PLOTS_INTERVAL = 500


# ---------------------------------------------------------------------------
# Stream worker (decoding + progress detection)
# ---------------------------------------------------------------------------
_running_workers: set[StreamWorker] = set()


@atexit.register
def _close_running_workers() -> None:
    """Stop emitting before Python finalization deletes the signal objects."""
    for worker in list(_running_workers):
        worker.close(timeout=1.0)


class StreamWorkerSignals(QObject):
    text_ready = Signal(str)
    progress_ready = Signal(str, bool)  # progress line + finished flag
    # Status, error, result or parallel output of a run, see backend.run_status
    message_ready = Signal(object)
    finished = Signal()  # all output was emitted


class StreamWorker(QRunnable):
    """Accumulates incoming bytes/str, decodes to UTF-8, detects progress
    lines.

    Rules:
    - Carriage return ('\r') indicates an in-place progress update. Intermediate
      updates are coalesced at the flush interval.
    - If a segment contains newlines, the first line is progress, remaining
      lines are normal output (emitted AFTER progress update).
    - A newline finishes the current progress line.
    - Lines with messages of a run, e.g. its status, are emitted separately and not
      shown.
    - Queue size is limited to prevent memory issues on massive output bursts.

    ``stop`` finishes after emitting queued output. ``close`` discards it and
    guarantees that no signal is emitted afterwards, so the signal object can
    be deleted while the thread is still finishing.
    """

    _RE_CONTROL = re.compile(
        r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
        r"|\x1b\[(?![\d;:]*m)[0-?]*[ -/]*[@-~]"
    )
    _RE_INCOMPLETE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*\x1b?)?$")
    _RE_STATUS = re.compile(r"\x1e(\{[^\x1e\n]*\})\x1e\r?\n")
    _RE_INCOMPLETE_STATUS = re.compile(r"\x1e[^\x1e\n]*(?:\x1e\r?)?$")

    def __init__(self, flush_interval_ms: int = 50, max_chunk_size: int = 5000):
        super().__init__()
        self.setAutoDelete(False)
        self.flush_s = flush_interval_ms / 1000.0
        self.max_chunk_size = max_chunk_size
        self.signals = StreamWorkerSignals()
        self._render_ready = Event()
        self._render_ready.set()
        # Queue with max size to prevent memory overload and lag
        self.queue = queue.Queue(1000)
        self._dropped_count = 0  # Track dropped items due to queue overflow
        self.chunk: str = ""
        self.chunk_len: int = 0
        self._pending_progress = None
        self._progress_mode = False
        self._progress_html = ""
        self._progress_kind = None
        self.last_emitted: float = time.monotonic()
        self._stopping = False
        self._closed = False
        self._emit_lock = Lock()
        self._done = Event()
        self._decoders = {
            kind: codecs.getincrementaldecoder("utf-8")(errors="replace")
            for kind in ("stdout", "stderr")
        }
        self._ansi_decoders = {kind: AnsiDecoder() for kind in self._decoders}
        self._incomplete = dict.fromkeys(self._decoders, "")
        self._carriage_return = dict.fromkeys(self._decoders, "")
        self._converter = Ansi2HTMLConverter(inline=True)
        _running_workers.add(self)
        # It mostly waits, so it must not take a thread from background tasks.
        QThreadPool.globalInstance().releaseThread()
        QThreadPool.globalInstance().start(self)

    # Public API ---------------------------------------------------------
    def push(self, data, kind: str):
        for start in range(0, len(data), self.max_chunk_size):
            item = (data[start : start + self.max_chunk_size], kind)
            while True:
                try:
                    self.queue.put_nowait(item)
                    break
                except queue.Full:
                    try:
                        self.queue.get_nowait()
                    except queue.Empty:
                        continue
                    self._dropped_count += 1

    def stop(self):
        """Finish after emitting the queued output."""
        self._stopping = True
        self._render_ready.set()

    def close(self, timeout: float = 0.0) -> None:
        """Discard queued output and never emit again.

        Waits up to ``timeout`` seconds for the thread to finish.
        """
        with self._emit_lock:
            self._closed = True
        self.stop()
        self._done.wait(timeout)

    def _emit(self, signal_name: str, *args) -> None:
        # Holding the lock keeps close() from returning during an emit.
        with self._emit_lock:
            if not self._closed:
                getattr(self.signals, signal_name).emit(*args)

    # Internal helpers ---------------------------------------------------
    def _emit_chunk(self, force: bool = False):
        # Emit chunk if too large or flush interval passed
        now = time.monotonic()
        t_enough = now - self.last_emitted >= self.flush_s
        if self.chunk and (force or self.chunk_len >= self.max_chunk_size or t_enough):
            self._wait_for_render()
            # Reset chunk
            chunk = self.chunk
            self.chunk = ""
            self.chunk_len = 0
            self._render_ready.clear()
            self._emit("text_ready", chunk)
            self.last_emitted = now

    def _wait_for_render(self):
        while not self._render_ready.wait(self.flush_s):
            if self._stopping:
                break

    def _emit_progress(self, force: bool = False):
        if self._pending_progress is not None and (
            force or time.monotonic() - self.last_emitted >= self.flush_s
        ):
            self._emit_chunk(force=True)
            self._wait_for_render()
            line, finished = self._pending_progress
            self._render_ready.clear()
            self._emit("progress_ready", line, finished)
            self._pending_progress = None
            self.last_emitted = time.monotonic()

    def _to_html(self, data: str, kind: str) -> str:
        decoder = self._ansi_decoders[kind]
        styled_output = "\x1b" in data or bool(decoder.style)
        if styled_output:
            # ansi2html converts fragments independently; Rich retains SGR state
            # between fragments without keeping the entire output history.
            styled = decoder.style.render(data, color_system="truecolor")
            for _ in decoder.decode(data):
                pass
            text = self._converter.convert(styled, full=False)
        else:
            text = escape(data)
        color = "color:red;" if kind == "stderr" and not styled_output else ""
        return f'<span style="{color}white-space:pre-wrap;">{text}</span>'

    # QRunnable run ------------------------------------------------------
    def run(self):
        try:
            self._process_queue()
        finally:
            self._emit("finished")
            QThreadPool.globalInstance().reserveThread()
            _running_workers.discard(self)
            self._done.set()

    def _process_queue(self):
        while not self._closed:
            self._wait_for_render()
            try:
                data, kind = self.queue.get(block=True, timeout=self.flush_s)
            except queue.Empty:
                # Emit chunk if any
                self._emit_chunk(force=True)
                self._emit_progress(force=True)
                # Stop if necessary
                if self._stopping and self.queue.empty():
                    break
                else:
                    continue
            # Convert bytes data
            if isinstance(data, (bytes, bytearray)):
                data = self._decoders[kind].decode(data)
            data = self._incomplete[kind] + data
            self._incomplete[kind] = ""
            for message in self._RE_STATUS.findall(data):
                # It can be incomplete if output was dropped.
                with suppress(ValueError):
                    self._emit("message_ready", json.loads(message))
            data = self._RE_STATUS.sub("", data)
            incomplete = self._RE_INCOMPLETE_STATUS.search(data)
            if match := incomplete or self._RE_INCOMPLETE.search(data):
                self._incomplete[kind] = match.group()
                data = data[: match.start()]
            data = self._carriage_return[kind] + self._RE_CONTROL.sub("", data)
            self._carriage_return[kind] = "\r" if data.endswith("\r") else ""
            if self._carriage_return[kind]:
                data = data[:-1]
            data = data.replace("\r\n", "\n")
            for index, part in enumerate(data.split("\r")):
                if index:
                    self._progress_mode = True
                    self._progress_html = ""
                    self._progress_kind = kind
                if not part:
                    continue
                if self._progress_mode and kind == self._progress_kind:
                    line, newline, part = part.partition("\n")
                    self._progress_html += self._to_html(line, kind)
                    self._pending_progress = (self._progress_html, bool(newline))
                    self._emit_progress(force=bool(newline))
                    if not newline:
                        continue
                    self._progress_mode = False
                if part:
                    self._emit_progress(force=True)
                    self.chunk += self._to_html(part, kind)
                    self.chunk_len += len(part)
                    self._emit_chunk()


# ---------------------------------------------------------------------------
# Console (plain text + progress pinning)
# ---------------------------------------------------------------------------
def busy_state(func):
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        finally:
            self.stream_worker._render_ready.set()

    return wrapper


class ConsoleWidget(QPlainTextEdit):
    """Plain text console keeping an in-progress status line pinned at
    bottom.

    It follows new output unless the user scrolled up or selected text.
    """

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.set_word_wrap(Settings().get("console_word_wrap"))
        self.setFont(code_font(12))
        self._progress_line: str | None = None
        self.autoscroll = True
        self.verticalScrollBar().actionTriggered.connect(self._user_scrolled)
        # The range can change after the output was added.
        self.verticalScrollBar().rangeChanged.connect(self._follow_output)
        self.copy_button = QToolButton(self)
        self.copy_button.setIcon(icon("copy"))
        self.copy_button.setToolTip(
            "Copy the output, up to the number of last lines chosen in the settings"
        )
        self.copy_button.setCursor(Qt.CursorShape.ArrowCursor)
        self.copy_button.clicked.connect(self.copy_output)
        self.copy_button.hide()
        self.stream_worker = StreamWorker()
        self.stream_worker.signals.text_ready.connect(self._on_text)
        self.stream_worker.signals.progress_ready.connect(self._on_progress)
        self.setMaximumBlockCount(60000)
        # The worker outlives this widget's Python wrapper; it must not emit
        # into a deleted console.
        worker = self.stream_worker
        self.destroyed.connect(lambda *_: worker.close())

    def sizeHint(self) -> QSize:
        """Prefer 80 columns and 24 lines, the classic terminal size."""
        metrics = self.fontMetrics()
        frame = 2 * self.frameWidth()
        return QSize(
            metrics.horizontalAdvance("0" * 80)
            + self.verticalScrollBar().sizeHint().width()
            + frame,
            metrics.lineSpacing() * 24 + frame,
        )

    # Streams ------------------------------------------------------------
    def set_word_wrap(self, enabled: bool) -> None:
        """Wrap long lines at the widget width or scroll horizontally."""
        mode = QPlainTextEdit.LineWrapMode
        self.setLineWrapMode(mode.WidgetWidth if enabled else mode.NoWrap)

    def push_stdout(self, text):
        self.stream_worker.push(text, "stdout")

    def push_stderr(self, text):
        self.stream_worker.push(text, "stderr")

    def stop_streams(self):
        self.stream_worker.stop()
        self._progress_line = None

    def copy_output(self) -> None:
        """Copy the last lines of the output, up to the limit in the settings."""
        lines = self.toPlainText().rstrip("\n").split("\n")
        copied = lines[-Settings().get("console_copy_lines") :]
        QApplication.clipboard().setText("\n".join(copied))
        text = f"Copied {len(copied)} lines"
        if len(copied) < len(lines):
            text = f"Copied the last {len(copied)} of {len(lines)} lines"
        position = self.copy_button.rect().bottomLeft()
        QToolTip.showText(self.copy_button.mapToGlobal(position), text)

    # Internal line operations ------------------------------------------
    def _end_cursor(self) -> QTextCursor:
        """Return a cursor at the end, independent of the user's selection."""
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        return cursor

    def _user_scrolled(self) -> None:
        """Follow new output only while the user is at the end."""
        scroll_bar = self.verticalScrollBar()
        self.autoscroll = scroll_bar.sliderPosition() >= scroll_bar.maximum()

    def _follow_output(self) -> None:
        if self.autoscroll and not self.textCursor().hasSelection():
            scroll_bar = self.verticalScrollBar()
            scroll_bar.setValue(scroll_bar.maximum())

    @contextmanager
    def _keep_selection(self) -> Iterator[None]:
        """Prevent that text inserted at the end extends a selection up to there."""
        cursor = self.textCursor()
        end = self._end_cursor()
        end.setKeepPositionOnInsert(True)
        anchor_at_end = cursor.anchor() == end.position()
        position_at_end = cursor.position() == end.position()
        restore = cursor.hasSelection() and (anchor_at_end or position_at_end)
        yield
        if restore:
            position = end.position() if position_at_end else cursor.position()
            cursor.setPosition(end.position() if anchor_at_end else cursor.anchor())
            cursor.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
            # Setting the cursor scrolls to it.
            scroll_bars = (self.verticalScrollBar(), self.horizontalScrollBar())
            values = [scroll_bar.value() for scroll_bar in scroll_bars]
            self.setTextCursor(cursor)
            for scroll_bar, value in zip(scroll_bars, values, strict=True):
                scroll_bar.setValue(value)

    def add_text(self, text):
        with self._keep_selection():
            self._end_cursor().insertHtml(text)
        self._follow_output()

    def _remove_last_line(self):
        cursor = self._end_cursor()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        cursor.movePosition(
            QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
        selected = cursor.selectedText()
        if selected:
            cursor.removeSelectedText()  # self.setTextCursor(cursor)

    # Slots --------------------------------------------------------------
    @busy_state
    def _on_text(self, text: str):
        # Handle progress line pinning
        if self._progress_line is not None:
            self._remove_last_line()
        self.add_text(text)
        if self._progress_line is not None:
            self.add_text(self._progress_line)

    @busy_state
    def _on_progress(self, line: str, finished: bool):
        self._remove_last_line()
        self.add_text(line)
        if finished:
            with self._keep_selection():
                self._end_cursor().insertBlock()
            self._follow_output()
            self._progress_active = False
            self._progress_line = None
        else:
            self._progress_active = True
            self._progress_line = line

    # Event overrides ----------------------------------------------------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        area = self.viewport().geometry()
        size = self.copy_button.sizeHint()
        self.copy_button.setGeometry(
            area.right() - size.width() - 4, area.top() + 4, size.width(), size.height()
        )
        self._follow_output()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.copy_button.show()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.copy_button.hide()


class MainConsoleWidget(ConsoleWidget):
    def __init__(self):
        super().__init__()
        if not hasattr(sys.stdout, "signal") or not hasattr(sys.stderr, "signal"):
            logger.warning(
                "Streams have not been initialized as Qt-objects yet, initializing them now."
            )
            init_streams()
        sys.stdout.signal.text_written.connect(self.push_stdout)
        sys.stderr.signal.text_written.connect(self.push_stderr)


# ---------------------------------------------------------------------------
# Notification / Error UI
# ---------------------------------------------------------------------------
class NotificationTabs(QTabWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDocumentMode(True)
        self.setMovable(False)
        self.setTabsClosable(False)
        self.bubbles = {}
        self.tabBar().setElideMode(Qt.TextElideMode.ElideRight)

    def add_tab(self, widget, tab_name, count=0):
        bubble = QLabel(str(count))
        bubble.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bubble.setObjectName("countBadge")
        index = self.addTab(widget, tab_name)
        bubble_container = QWidget()
        layout = QHBoxLayout(bubble_container)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(bubble, 0, Qt.AlignmentFlag.AlignRight)
        self.tabBar().setTabButton(
            index, QTabBar.ButtonPosition.RightSide, bubble_container
        )
        self.bubbles[index] = bubble
        bubble.setVisible(count != 0)

    def _resolve(self, tab_index=None, tab_name=None):
        if tab_index is not None:
            return tab_index
        if tab_name is None:
            raise ValueError("Need tab_index or tab_name")
        for i in range(self.count()):
            if self.tabText(i) == tab_name:
                return i
        raise ValueError(f"No tab named {tab_name}")

    def remove_tab(self, tab_index=None, tab_name=None):
        idx = self._resolve(tab_index, tab_name)
        if 0 <= idx < self.count():
            self.removeTab(idx)
            new = {}
            for i, bubble in self.bubbles.items():
                if i == idx:
                    bubble.setVisible(False)
                elif i > idx:
                    new[i - 1] = bubble
                else:
                    new[i] = bubble
            self.bubbles = new

    def set_notification(self, tab_index=None, tab_name=None, count=None):
        idx = self._resolve(tab_index, tab_name)
        bubble = self.bubbles.get(idx)
        if bubble is None:
            raise ValueError(f"No bubble for index {idx}")
        if count is not None:
            bubble.setText(str(count))
        bubble.setVisible(count != 0)


class RunView(QWidget):
    """A run with its console and status, and its overview when it ended.

    The output of each process of a parallel run can be opened in a dialog.
    """

    # With the number of open plot windows
    plots_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process: Process | None = None
        self.items: list[dict] = []
        self._exited = False
        self._stopped_by_user = False
        # Those of parallel processes, by their number
        self._outputs: dict[int, ProcessOutputDialog] = {}
        # The report of the run or an overview of several
        self.report: Path | None = None
        self.plots = RunPlots()
        self.n_plots = 0
        self._n_hidden = (0, 0)
        self._plots_timer = QTimer(self)
        self._plots_timer.setInterval(PLOTS_INTERVAL)
        self._plots_timer.timeout.connect(self._update_plots)
        self.console = ConsoleWidget()
        self.status_bar = RunStatusBar()
        self.status_bar.stop_requested.connect(self.stop)
        self.status_bar.overview_requested.connect(self.show_overview)
        self.status_bar.close_plots_requested.connect(self.plots.close_windows)
        self.status_bar.output_requested.connect(self.show_output)
        self.status_bar.report_requested.connect(self.open_report)
        console_page = QWidget()
        layout = QVBoxLayout(console_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.console, 1)
        layout.addWidget(self.status_bar)
        self.overview = RunOverview()
        self.overview.console_requested.connect(self.show_console)
        self.overview.report_requested.connect(self.open_report)
        self.pages = QStackedWidget()
        self.pages.addWidget(console_page)
        self.pages.addWidget(self.overview)
        QVBoxLayout(self).addWidget(self.pages)
        signals = self.console.stream_worker.signals
        signals.message_ready.connect(self._show_message)
        signals.finished.connect(self._output_finished)

    def set_process(self, process: Process) -> None:
        """Follow the process of the run, which writes to ``console``."""
        self.process = process
        environment = process.processEnvironment()
        environment.insert(FOLDER_ENV, str(self.plots.folder))
        process.setProcessEnvironment(environment)
        process.allFinished.connect(self._process_finished)
        self._plots_timer.start()

    def _update_plots(self) -> None:
        self._set_n_plots(*self.plots.count())

    def _set_n_plots(self, count: int, held: int, saved: int) -> None:
        if (count, held, saved) != (self.n_plots, *self._n_hidden):
            self.n_plots, self._n_hidden = count, (held, saved)
            self.status_bar.set_plots(count, held, saved)
            self.plots_changed.emit(count)

    @property
    def is_running(self) -> bool:
        """Whether the process of the run has not ended."""
        try:
            return self.process.state() != QProcess.ProcessState.NotRunning
        except RuntimeError:
            # Finished processes delete themselves.
            return False

    def stop(self) -> bool:
        """Stop the run if the user confirms. Returns whether it ended."""
        if self.is_running:
            text = f"Do you really want to stop run {self.process.proc_id}?"
            if not ask_user(text, parent=self):
                return False
            # It may have finished and deleted itself while asking.
            if self.is_running:
                self._stopped_by_user = True
                self.process.kill_tree()
        return True

    def open_report(self) -> None:
        """Open the report of the run in the default web browser."""
        if not self.report.is_file():
            raise_user_attention(
                f"The report {self.report} does not exist anymore.", parent=self
            )
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.report))):
            raise_user_attention(
                f"No web browser could be opened. The report is in {self.report}.",
                parent=self,
            )

    def show_overview(self) -> None:
        """Show the results of the run instead of its console."""
        self.pages.setCurrentWidget(self.overview)

    def show_console(self) -> None:
        """Show the output of the run instead of its overview."""
        self.pages.setCurrentIndex(0)

    def _output(self, process: int) -> ProcessOutputDialog:
        """Return the dialog with the output of a process, created if needed."""
        if process not in self._outputs:
            dialog = ProcessOutputDialog(process, ConsoleWidget(), self)
            self._outputs[process] = dialog
        return self._outputs[process]

    def show_output(self, process: int) -> None:
        """Open the output of a parallel process, which stays usable next to others."""
        dialog = self._output(process)
        dialog.show()
        dialog.raise_()

    def _show_message(self, message: dict) -> None:
        if "run_error" in message:
            self.status_bar.add_error(message["run_error"])
        elif "run_item" in message:
            self.items.append(message["run_item"])
        elif "run_report" in message:
            self.report = Path(message["run_report"]["path"])
            self.status_bar.report_button.show()
            self.overview.report_button.show()
            if message["run_report"]["open"]:
                self.open_report()
        elif "run_output" in message:
            output = message["run_output"]
            dialog = self._output(output["process"])
            if output["item"] is not None:
                dialog.set_item(output["item"])
            dialog.console.push_stdout(output["text"])
        else:
            self.status_bar.set_status(message)

    def _process_finished(self) -> None:
        self._exited = True
        self._plots_timer.stop()
        self._set_n_plots(0, 0, 0)
        self.plots.cleanup()
        self.status_bar.stop(by_user=self._stopped_by_user)

    def _output_finished(self) -> None:
        """Show the overview when all messages of the run arrived."""
        for dialog in self._outputs.values():
            dialog.console.stop_streams()
        status, errors = self.status_bar.status, self.status_bar.errors
        # Otherwise, only the console tells why the run did not start.
        if self._exited and (status or errors or self._stopped_by_user):
            self.overview.show_run(
                status, self.items, errors, stopped=self._stopped_by_user
            )
            self.status_bar.overview_button.show()
            self.show_overview()


class ConsoleDock(QDockWidget):
    """A dock with the runs, each in a tab with its console and overview."""

    process_started = Signal()

    @property
    def is_running(self) -> bool:
        """Whether any run has not ended."""
        return any(
            self.tab_widget.widget(index).is_running
            for index in range(self.tab_widget.count())
        )

    def __init__(self, controller, parent=None):
        super().__init__("Console", parent)
        self.ct = controller
        self.processes = []
        self._n_runs = 0
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
        )
        # Without DockWidgetMovable, a detached dock cannot be dragged back.
        feature = QDockWidget.DockWidgetFeature
        self.setFeatures(
            feature.DockWidgetClosable
            | feature.DockWidgetMovable
            | feature.DockWidgetFloatable
        )
        self.tab_widget = QTabWidget(self)
        self.tab_widget.setMovable(False)
        self.tab_widget.setDocumentMode(False)
        self.tab_widget.setTabsClosable(True)
        self.tab_widget.tabCloseRequested.connect(self._close_process)
        self.plots_button = QToolButton()
        self.plots_button.setAutoRaise(True)
        self.plots_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.plots_button.setIcon(icon("close"))
        self.plots_button.setToolTip(
            "Close the plot windows of all runs. If a node is running, those of its "
            "run are closed when it is finished."
        )
        self.plots_button.clicked.connect(self.close_plots)
        self.tab_widget.setCornerWidget(self.plots_button)
        self.plots_button.hide()
        self.setWidget(self.tab_widget)

    def _runs(self) -> list[RunView]:
        return [self.tab_widget.widget(i) for i in range(self.tab_widget.count())]

    def close_plots(self) -> None:
        """Close the plot windows of all runs."""
        for run in self._runs():
            if run.n_plots:
                run.plots.close_windows()

    def _update_plots(self) -> None:
        count = sum(run.n_plots for run in self._runs())
        self.plots_button.setText(f"Close all plots ({count})")
        self.plots_button.setVisible(count > 0)

    def showEvent(self, event) -> None:
        """Open the docked console no wider than its share of the main window."""
        super().showEvent(event)
        main_window = self.parentWidget()
        if self.isFloating() or not isinstance(main_window, QMainWindow):
            return
        bottom = (
            main_window.dockWidgetArea(self) == Qt.DockWidgetArea.BottomDockWidgetArea
        )
        share = (1.0, CONSOLE_DOCK_SHARE) if bottom else (CONSOLE_DOCK_SHARE, 1.0)
        size = fit_to_window(self, share, main_window)
        orientation = Qt.Orientation.Vertical if bottom else Qt.Orientation.Horizontal
        extent = size.height() if bottom else size.width()
        main_window.resizeDocks([self], [extent], orientation)

    def start_process(self, program, arguments, working_directory=None):
        """Start a run in the tab of a finished one, or in a new one if all are busy.

        The output and overview of the finished run are removed. The run works in
        the derivatives folder of the first dataset by default.
        """
        self._n_runs += 1
        view = RunView()
        view.plots_changed.connect(self._update_plots)
        process_idx = next(
            (
                index
                for index in range(self.tab_widget.count())
                if not self.tab_widget.widget(index).is_running
            ),
            len(self.processes),
        )
        if process_idx < len(self.processes):
            self._remove_run(process_idx)
        self.tab_widget.insertTab(process_idx, view, f"Run {self._n_runs}")
        self.tab_widget.setCurrentWidget(view)
        # Show after adding the console, so its size hint sizes the dock.
        if not self.isVisible():
            self.setVisible(True)
        # Create process
        process = Process(
            proc_id=self._n_runs,
            console=view.console,
            working_directory=working_directory or self.ct.deriv_root,
            self_destruct=True,
        )
        self.processes.insert(process_idx, process)
        process.started.connect(self.process_started)
        view.set_process(process)
        # Start process
        process.start(program, arguments)
        return process

    def _close_process(self, process_idx):
        if self.tab_widget.widget(process_idx).stop():
            self._remove_run(process_idx)

    def _remove_run(self, process_idx: int) -> None:
        self.processes.pop(process_idx)
        view = self.tab_widget.widget(process_idx)
        self.tab_widget.removeTab(process_idx)
        self._update_plots()
        view.deleteLater()
