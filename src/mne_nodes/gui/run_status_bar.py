"""The status of a pipeline run below its output in the console."""

from qtpy.QtCore import Qt, QTimer
from qtpy.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.run_errors import count_text
from mne_nodes.backend.run_status import row_texts, short_name, summary
from mne_nodes.gui.dialogs.run_errors_dialog import RunErrorsDialog
from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.gui.icons import icon


def _progress_bar() -> QProgressBar:
    bar = QProgressBar()
    bar.setTextVisible(False)
    return bar


class RunStatusBar(QWidget):
    """Shows the progress of a run and of each recording it is processing.

    It stays hidden until the run sends a status, see
    ``mne_nodes.backend.run_status``. The recordings are shown for parallel runs,
    unless the user collapses them.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status: dict | None = None
        self.errors: list[dict] = []
        self._errors_dialog: RunErrorsDialog | None = None
        self._stopped = False
        self._user_expanded: bool | None = None
        self._rows: list[tuple[QLabel, QProgressBar, QLabel, QLabel]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        summary_layout = QHBoxLayout()
        self.progress_bar = _progress_bar()
        self.progress_bar.setMaximumWidth(150)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.expand_button = QToolButton()
        self.expand_button.setAutoRaise(True)
        self.expand_button.setToolTip("Show the recordings being processed")
        self.expand_button.clicked.connect(self._toggle)
        summary_layout.addWidget(self.progress_bar, 1)
        summary_layout.addWidget(self.label, 3)
        self.errors_button = QToolButton()
        self.errors_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.errors_button.setToolTip("Show the errors of this run")
        self.errors_button.clicked.connect(self.show_errors)
        self.errors_button.hide()
        summary_layout.addWidget(self.errors_button)
        summary_layout.addWidget(self.expand_button)
        layout.addLayout(summary_layout)
        self.rows_widget = QWidget()
        self._grid = QGridLayout(self.rows_widget)
        self._grid.setContentsMargins(0, 0, 0, 0)
        for column, stretch in enumerate((3, 2, 3, 0)):
            self._grid.setColumnStretch(column, stretch)
        layout.addWidget(self.rows_widget)
        # Updates the times between the messages of the run
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh)
        self.hide()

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
        self.show()
        self._refresh()

    def add_error(self, entry: dict) -> None:
        """Add an error or skipped node sent by the run to the error overview."""
        self.errors.append(entry)
        self.errors_button.setIcon(icon("error", color=theme_color("danger")))
        self.errors_button.setText(count_text(self.errors))
        self.errors_button.show()
        self.show()
        if self._errors_dialog is not None:
            self._errors_dialog.set_entries(self.errors)

    def show_errors(self) -> None:
        """Open the error overview, which follows the run while it is open."""
        if self._errors_dialog is None:
            self._errors_dialog = RunErrorsDialog(self.errors, self)
            self._errors_dialog.finished.connect(self._errors_closed)
        self._errors_dialog.show()
        self._errors_dialog.raise_()

    def _errors_closed(self) -> None:
        self._errors_dialog = None

    def stop(self) -> None:
        """Show that the process of the run ended."""
        self._stopped = True
        self._timer.stop()
        self._refresh()

    def _refresh(self) -> None:
        status = self.status
        if status is None:
            return
        text = summary(status)
        ended = self._stopped or bool(status["finished"])
        if ended:
            self._timer.stop()
        if ended and not status["finished"]:
            text = f"Stopped after {text.split(' · ')[0]}"
            names = status["failed"] or [row["name"] for row in status["rows"]]
            if names:
                text += f", while processing {', '.join(map(short_name, names))}"
        self.label.setText(text)
        self.label.setToolTip(status.get("reason", ""))
        self.progress_bar.setMaximum(max(1, status["total"]))
        self.progress_bar.setValue(status["done"])
        rows = [] if ended else status["rows"]
        self.expand_button.setVisible(not ended)
        arrow = Qt.ArrowType.DownArrow if self.expanded else Qt.ArrowType.RightArrow
        self.expand_button.setArrowType(arrow)
        self.rows_widget.setVisible(self.expanded and bool(rows))
        self._show_rows(rows)

    def _show_rows(self, rows: list[dict]) -> None:
        while len(self._rows) < len(rows):
            widgets = (QLabel(), _progress_bar(), QLabel(), QLabel())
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
        for (name, bar, step, elapsed), row in zip(self._rows, rows, strict=False):
            step_text, elapsed_text = row_texts(row)
            name.setText(short_name(row["name"]))
            name.setToolTip(row["name"])
            step.setText(step_text)
            step.setToolTip(step_text)
            elapsed.setText(elapsed_text)
            bar.setMaximum(100)
            bar.setValue(round(100 * row.get("progress", 0)))
