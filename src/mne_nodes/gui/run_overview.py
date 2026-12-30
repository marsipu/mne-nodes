"""Overview of a finished or stopped run, shown instead of its console."""

import time

import pandas as pd
from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.process_log import duration
from mne_nodes.backend.run_errors import count_text
from mne_nodes.backend.run_status import summary
from mne_nodes.gui.dialogs.run_decision_dialog import RunDecisionDialog
from mne_nodes.gui.dialogs.run_errors_dialog import RunErrorsView
from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.gui.icons import icon, icon_size
from mne_nodes.gui.widgets.pandas_widgets import SimplePandasTable

COLUMNS = ("Recording or group", "Result", "Time", "Memory")


def end_text(status: dict | None, *, stopped: bool) -> str:
    """Return how a run ended, ``stopped`` by the user or by itself."""
    if status is not None and status["finished"]:
        return summary(status)
    verb = "Stopped" if stopped else "Failed"
    if status is None:
        return f"{verb} before the first recording"
    return f"{verb} after {summary(status).split(' · ')[0]}"


class RunOverview(QWidget):
    """Shows what a run did, with its errors, and leads to its console."""

    console_requested = Signal()
    report_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._decision: dict | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.symbol = QLabel()
        self.title = QLabel()
        self.title.setWordWrap(True)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        console_button = QPushButton(icon("console"), "Show console")
        console_button.setToolTip("Show the output of the run")
        console_button.clicked.connect(self.console_requested)
        header.addWidget(self.symbol)
        header.addWidget(self.title, 1)
        self.report_button = QPushButton(icon("browser"), "Open report")
        self.report_button.setToolTip("Open the reports of this run in the browser")
        self.report_button.clicked.connect(self.report_requested)
        self.report_button.hide()
        header.addWidget(self.report_button)
        header.addWidget(console_button)
        layout.addLayout(header)
        decision = QHBoxLayout()
        self.reason = QLabel()
        self.reason.setWordWrap(True)
        self.decision_button = QPushButton(icon("info"), "Why?")
        self.decision_button.setToolTip(
            "Explain why recordings were processed in parallel or not"
        )
        self.decision_button.clicked.connect(self.show_decision)
        decision.addWidget(self.reason, 1)
        decision.addWidget(self.decision_button)
        layout.addLayout(decision)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.table = SimplePandasTable(pd.DataFrame(columns=COLUMNS))
        header = self.table.view.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.view.setColumnWidth(1, 130)
        self.errors = RunErrorsView([])
        splitter.addWidget(self.table)
        splitter.addWidget(self.errors)
        layout.addWidget(splitter, 1)

    def show_run(
        self, status: dict | None, items: list[dict], errors: list[dict], *, stopped
    ) -> None:
        """Show the results of a run that ended.

        ``items`` are the finished recordings and groups, ``status`` the last one of
        the run, see ``mne_nodes.backend.run_status``.
        """
        finished = status is not None and bool(status["finished"])
        name, color = ("yes", "success") if finished else ("stop", "text_muted")
        if errors or not (finished or stopped):
            name, color = "error", "danger"
        self.symbol.setPixmap(icon(name, color=theme_color(color)).pixmap(icon_size()))
        self.title.setText(end_text(status, stopped=stopped))
        self._decision = status["decision"] if status is not None else None
        self.reason.setText(f"{self._decision['reason']}." if self._decision else "")
        self.decision_button.setVisible(self._decision is not None)
        rows = [
            (
                item["name"],
                self._result(item["name"], errors, failed=item["failed"]),
                "" if item["seconds"] is None else duration(item["seconds"]),
                f"{item['memory'] / 1024**3:.1f} GB" if item["memory"] else "",
            )
            for item in items
        ]
        # What was processed when the run ended
        unfinished = [] if status is None or finished else status["rows"]
        rows += [
            (
                row["name"],
                "Stopped"
                if stopped
                else self._result(row["name"], errors, failed=True),
                duration(time.time() - row["start"]) if row["start"] else "",
                "",
            )
            for row in unfinished
        ]
        shown = {name for name, *_ in rows}
        rows += [
            (name, self._result(name, errors, failed=True), "", "")
            for name in (status["failed"] if status is not None else [])
            if name not in shown
        ]
        self.table.dataframe = pd.DataFrame(
            rows, columns=COLUMNS, index=range(1, len(rows) + 1)
        )
        self.errors.setVisible(bool(errors))
        self.errors.set_entries(errors)

    @staticmethod
    def _result(name: str, errors: list[dict], *, failed: bool) -> str:
        entries = [entry for entry in errors if entry["item"] == name]
        if entries:
            return count_text(entries)
        return "Failed" if failed else "Done"

    def show_decision(self) -> None:
        """Explain why recordings were processed in parallel or not."""
        RunDecisionDialog(self._decision, self).show()
