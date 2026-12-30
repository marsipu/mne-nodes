"""The status of a pipeline run below its output in the console."""

from functools import partial

from qtpy.QtCore import Qt, QTimer, Signal
from qtpy.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.run_errors import count_text
from mne_nodes.backend.run_status import (
    parallel_text,
    row_texts,
    short_name,
    summary,
    time_left_details,
)
from mne_nodes.gui.dialogs.run_decision_dialog import RunDecisionDialog
from mne_nodes.gui.dialogs.run_errors_dialog import RunErrorsDialog
from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.gui.icons import icon
from mne_nodes.gui.run_overview import end_text


def _progress_bar() -> QProgressBar:
    bar = QProgressBar()
    bar.setTextVisible(False)
    return bar


class RunStatusBar(QWidget):
    """Shows the progress of a run and of each recording it is processing.

    The run sends its status, see ``mne_nodes.backend.run_status``. The recordings
    are shown for parallel runs, unless the user collapses them.
    """

    stop_requested = Signal()
    overview_requested = Signal()
    close_plots_requested = Signal()
    report_requested = Signal()
    # With the number of a parallel process
    output_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status: dict | None = None
        self.errors: list[dict] = []
        self._errors_dialog: RunErrorsDialog | None = None
        self._stopped = False
        self._stopped_by_user = False
        self._user_expanded: bool | None = None
        # The parallel processes of the shown recordings
        self._processes: list[int | None] = []
        self._rows: list[tuple[QLabel, QProgressBar, QLabel, QLabel, QToolButton]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        summary_layout = QHBoxLayout()
        self.progress_bar = _progress_bar()
        self.progress_bar.setMaximumWidth(150)
        self.label = QLabel("Starting...")
        self.label.setWordWrap(True)
        self.expand_button = QToolButton()
        self.expand_button.setAutoRaise(True)
        self.expand_button.setToolTip("Show the recordings being processed")
        self.expand_button.clicked.connect(self._toggle)
        summary_layout.addWidget(self.progress_bar, 1)
        summary_layout.addWidget(self.label, 3)
        self.decision_button = QToolButton()
        self.decision_button.setAutoRaise(True)
        self.decision_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.decision_button.setIcon(icon("info"))
        self.decision_button.clicked.connect(self.show_decision)
        self.decision_button.hide()
        summary_layout.addWidget(self.decision_button)
        self.errors_button = QToolButton()
        self.errors_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.errors_button.setToolTip("Show the errors of this run")
        self.errors_button.clicked.connect(self.show_errors)
        self.errors_button.hide()
        summary_layout.addWidget(self.errors_button)
        self.generated_label = QLabel()
        self.generated_label.hide()
        summary_layout.addWidget(self.generated_label)
        self.plots_button = QPushButton(icon("close"), "Close plots")
        self.plots_button.setToolTip(
            "Close the plot windows of this run. If a node is running, they are "
            "closed when it is finished."
        )
        self.plots_button.clicked.connect(self.close_plots_requested)
        self.plots_button.hide()
        summary_layout.addWidget(self.plots_button)
        self.report_button = QPushButton(icon("browser"), "Open report")
        self.report_button.setToolTip("Open the reports of this run in the browser")
        self.report_button.clicked.connect(self.report_requested)
        self.report_button.hide()
        summary_layout.addWidget(self.report_button)
        summary_layout.addWidget(self.expand_button)
        self.expand_button.hide()
        self.stop_button = QPushButton(icon("stop"), "Stop")
        self.stop_button.setToolTip("Stop this run. Results already saved are kept.")
        self.stop_button.clicked.connect(self.stop_requested)
        summary_layout.addWidget(self.stop_button)
        self.overview_button = QPushButton(icon("overview"), "Show overview")
        self.overview_button.clicked.connect(self.overview_requested)
        self.overview_button.hide()
        summary_layout.addWidget(self.overview_button)
        layout.addLayout(summary_layout)
        self.rows_widget = QWidget()
        self._grid = QGridLayout(self.rows_widget)
        self._grid.setContentsMargins(0, 0, 0, 0)
        for column, stretch in enumerate((3, 2, 3, 0, 0)):
            self._grid.setColumnStretch(column, stretch)
        layout.addWidget(self.rows_widget)
        # Updates the times between the messages of the run
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh)

    @property
    def expanded(self) -> bool:
        """Whether the recordings being processed are shown."""
        if self._user_expanded is not None:
            return self._user_expanded
        return self.status is not None and self.status["workers"] > 1

    def _toggle(self) -> None:
        self._user_expanded = not self.expanded
        self._refresh()

    def set_status(self, status: dict) -> None:
        """Show a status sent by the run."""
        self.status = status
        if not self._stopped and not status["finished"]:
            self._timer.start()
        self._refresh()

    def add_error(self, entry: dict) -> None:
        """Add an error or skipped node sent by the run to the error overview."""
        self.errors.append(entry)
        self.errors_button.setIcon(icon("error", color=theme_color("danger")))
        self.errors_button.setText(count_text(self.errors))
        self.errors_button.show()
        if self._errors_dialog is not None:
            self._errors_dialog.errors.set_entries(self.errors)

    def set_plots(self, count: int, held: int, saved: int) -> None:
        """Offer to close the open plot windows of the run, if there are any.

        ``held`` is the number of plots that open when the run is finished and
        ``saved`` the number of images saved.
        """
        texts, tips = [], []
        for number, text, tip in (
            (
                held,
                "generated",
                (
                    "Generated plots open when the run is finished, as they do not "
                    "respond before. Change this with Show plots when the run is "
                    "finished in the settings."
                ),
            ),
            (
                saved,
                "saved",
                "Saved plots are images in the folder 'plots' of the results.",
            ),
        ):
            if number:
                texts.append(f"{number} plot{'s' if number != 1 else ''} {text}")
                tips.append(tip)
        self.generated_label.setText(" · ".join(texts))
        self.generated_label.setToolTip("\n".join(tips))
        self.generated_label.setVisible(bool(texts))
        self.plots_button.setText(f"Close plots ({count})")
        self.plots_button.setVisible(count > 0)

    def show_errors(self) -> None:
        """Open the error overview, which follows the run while it is open."""
        if self._errors_dialog is None:
            self._errors_dialog = RunErrorsDialog(self.errors, self)
            self._errors_dialog.finished.connect(self._errors_closed)
        self._errors_dialog.show()
        self._errors_dialog.raise_()

    def _errors_closed(self) -> None:
        self._errors_dialog = None

    def show_decision(self) -> None:
        """Explain why recordings are processed in parallel or not."""
        RunDecisionDialog(self.status["decision"], self).show()

    def stop(self, *, by_user: bool = False) -> None:
        """Show that the process of the run ended."""
        self._stopped = True
        self._stopped_by_user = by_user
        self._timer.stop()
        self.stop_button.hide()
        if self.status is None:
            self.label.setText("Ended")
        self._refresh()

    def _refresh(self) -> None:
        status = self.status
        if status is None:
            return
        text = summary(status, details=False)
        ended = self._stopped or bool(status["finished"])
        if ended:
            self._timer.stop()
        if ended and not status["finished"]:
            text = end_text(status, stopped=self._stopped_by_user)
            names = status["failed"] or [row["name"] for row in status["rows"]]
            if names:
                text += f", while processing {', '.join(map(short_name, names))}"
        self.label.setText(text)
        self.label.setToolTip("" if ended else time_left_details(status))
        parallel = parallel_text(status)
        self.decision_button.setText(parallel[0].upper() + parallel[1:])
        self.decision_button.setToolTip(
            f"{status.get('reason', '')}.\nClick to see how this was decided."
        )
        self.decision_button.setVisible(not ended and status["decision"] is not None)
        self.progress_bar.setMaximum(max(1, status["total"]))
        self.progress_bar.setValue(status["done"])
        rows = status["rows"]
        if ended:
            # The output of recordings that were not finished is only shown there.
            rows = [row for row in rows if row.get("process")]
        self.expand_button.setVisible(not ended or bool(rows))
        arrow = Qt.ArrowType.DownArrow if self.expanded else Qt.ArrowType.RightArrow
        self.expand_button.setArrowType(arrow)
        self.rows_widget.setVisible(self.expanded and bool(rows))
        self._show_rows(rows)

    def _request_output(self, index: int, _checked: bool = False) -> None:
        self.output_requested.emit(self._processes[index])

    def _show_rows(self, rows: list[dict]) -> None:
        while len(self._rows) < len(rows):
            button = QToolButton()
            button.setAutoRaise(True)
            button.setIcon(icon("console"))
            button.setToolTip("Show the output of this recording in a window")
            button.clicked.connect(partial(self._request_output, len(self._rows)))
            widgets = (QLabel(), _progress_bar(), QLabel(), QLabel(), button)
            for column, widget in enumerate(widgets):
                self._grid.addWidget(widget, len(self._rows), column)
            for label in (widgets[0], widgets[2]):
                # Long names must not widen the console.
                label.setSizePolicy(
                    QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
                )
            self._rows.append(widgets)
        for index, widgets in enumerate(self._rows):
            for widget in widgets:
                widget.setVisible(index < len(rows))
        self._processes = [row.get("process") for row in rows]
        for (name, bar, step, elapsed, button), row in zip(
            self._rows, rows, strict=False
        ):
            button.setVisible(row.get("process") is not None)
            step_text, elapsed_text = row_texts(row)
            name.setText(short_name(row["name"]))
            name.setToolTip(row["name"])
            step.setText(step_text)
            step.setToolTip(step_text)
            elapsed.setText(elapsed_text)
            bar.setMaximum(100)
            bar.setValue(round(100 * row.get("progress", 0)))
