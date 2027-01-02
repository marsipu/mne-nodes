"""Error display, traceback copying and opt-in issue reporting."""

from functools import partial

from qtpy.QtCore import QSize, Qt, QTimer
from qtpy.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QStyle,
    QTextEdit,
    QVBoxLayout,
)

from mne_nodes.backend.error_origin import find_error_origin
from mne_nodes.backend.issue_reporting import anonymize_report, collect_diagnostics
from mne_nodes.gui.code_editor import TracebackHighlighter
from mne_nodes.gui.dialogs.issue_report_dialog import REPOSITORY, IssueReportDialog
from mne_nodes.gui.gui_theme import code_font, theme_window
from mne_nodes.gui.gui_utils import add_close_button, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_registry import get_widget
from mne_nodes.logger import logger


class ErrorDialog(QDialog):
    """Show an error locally and offer a user-reviewed GitHub report."""

    def __init__(self, exception_tuple, parent=None, title=None):
        super().__init__(parent)
        if parent is None:
            theme_window(self)
        self.err = exception_tuple
        self.title = title
        self.setWindowTitle(title or "An Error occurred!")

        error_type = self.err[0]
        error_name = getattr(error_type, "__name__", str(error_type))
        error_line = f"{error_name}: {self.err[1]}"
        self.traceback_text = str(self.err[2])
        if not self.traceback_text.rstrip().endswith(error_line):
            self.traceback_text = f"{self.traceback_text.rstrip()}\n{error_line}\n"

        self.error_name = error_name
        controller = getattr(get_widget("main_window"), "controller", None)
        # Errors of plugins are reported to their repository, if they name one.
        self.origin = find_error_origin(self.err[1], controller)
        self.repository = self.origin.repository if self.origin else REPOSITORY
        self.init_ui()

    def init_ui(self) -> None:
        """Create the error display and reporting controls."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        icon_label = QLabel()
        error_icon = self.style().standardIcon(
            QStyle.StandardPixmap.SP_MessageBoxCritical
        )
        icon_label.setPixmap(error_icon.pixmap(32, 32))
        header.addWidget(icon_label, alignment=Qt.AlignmentFlag.AlignTop)
        summary = QVBoxLayout()
        heading = QLabel(self.error_name)
        heading.setTextFormat(Qt.TextFormat.PlainText)
        font = heading.font()
        font.setPointSize(font.pointSize() + 3)
        font.setBold(True)
        heading.setFont(font)
        summary.addWidget(heading)
        self.error_summary = QLabel(str(self.err[1]))
        self.error_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.error_summary.setWordWrap(True)
        self.error_summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        summary.addWidget(self.error_summary)
        header.addLayout(summary, stretch=1)
        layout.addLayout(header)

        layout.addWidget(QLabel("Traceback"))
        self.display = QTextEdit()
        self.display.setAccessibleName("Error traceback")
        self.display.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.display.setFont(code_font(10))
        self.display.setReadOnly(True)
        self.display.highlighter = TracebackHighlighter(self.display.document())
        self.display.setPlainText(self.traceback_text)
        layout.addWidget(self.display, stretch=1)

        report_group = QGroupBox("Report this error")
        report_layout = QVBoxLayout(report_group)
        report_help = QLabel(self._report_help())
        report_help.setTextFormat(Qt.TextFormat.PlainText)
        report_help.setWordWrap(True)
        report_layout.addWidget(report_help)
        self.include_diagnostics = QCheckBox(
            "Include anonymized system info, installation method, loaded plugins "
            "and dataset summary"
        )
        self.include_diagnostics.setVisible(self.repository is not None)
        report_layout.addWidget(self.include_diagnostics)
        layout.addWidget(report_group)

        actions = QHBoxLayout()
        self.copy_bt = QPushButton(icon("copy"), "Copy traceback")
        self.copy_bt.clicked.connect(self.copy_traceback)
        actions.addWidget(self.copy_bt)
        actions.addStretch()
        self.issue_bt = QPushButton(icon("github"), "Open GitHub issue…")
        self.issue_bt.clicked.connect(self.open_issue)
        self.issue_bt.setVisible(self.repository is not None)
        actions.addWidget(self.issue_bt)
        add_close_button(self, actions)
        layout.addLayout(actions)
        self.resize(fit_to_window(self))

    def sizeHint(self) -> QSize:
        """Prefer room for lines of about 95 characters."""
        width = self.fontMetrics().averageCharWidth() * 95
        return super().sizeHint().expandedTo(QSize(width, 0))

    def _report_help(self) -> str:
        """Explain where the error can be reported."""
        review = (
            "Review and edit a redacted report before opening a GitHub issue draft. "
            "Nothing is submitted automatically."
        )
        if self.origin is None:
            return review
        if self.origin.plugin is None:
            return "This error comes from the code you entered, not from mne-nodes."
        origin = (
            f"This error comes from the plugin '{self.origin.plugin}', not from "
            "mne-nodes."
        )
        if self.repository is None:
            return (
                f"{origin} The plugin names no GitHub repository. Copy the traceback "
                "to report the error to its authors."
            )
        return f"{origin} The report goes to {self.repository}. {review}"

    def _review_report(self, report: str) -> None:
        IssueReportDialog(report, self, self.issue_title(), self.repository).exec()

    def copy_traceback(self) -> None:
        """Copy the original plain-text traceback, without redaction."""
        QApplication.clipboard().setText(self.traceback_text)

    def issue_title(self) -> str:
        """Summarize the error in one redacted line for the issue title."""
        lines = str(self.err[1]).strip().splitlines()
        title = anonymize_report(
            f"{self.error_name}: {lines[0]}" if lines else self.error_name
        )
        return title if len(title) <= 100 else f"{title[:99]}…"

    def _ask_diagnostics(self) -> bool | None:
        """Ask whether to include diagnostics after all; None cancels the report."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Report without diagnostics?")
        box.setText(
            "Diagnostics help to reproduce the error. They contain anonymized "
            "system information, the installation method, loaded plugins and a "
            "dataset summary, and you can review them before sharing. Do you "
            "really want to report the error without them?"
        )
        include = box.addButton("Include diagnostics", QMessageBox.ButtonRole.YesRole)
        without = box.addButton("Report without", QMessageBox.ButtonRole.NoRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(include)
        box.exec()
        clicked = box.clickedButton()
        if clicked == include:
            return True
        if clicked == without:
            return False
        return None

    def open_issue(self) -> None:
        """Preview a redacted report before opening GitHub."""
        if not self.include_diagnostics.isChecked():
            include = self._ask_diagnostics()
            if include is None:
                return
            self.include_diagnostics.setChecked(include)
        text = self.traceback_text
        if self.title:
            text = f"{self.title}\n\n{text}"
        report = "### Error\n\n" + anonymize_report(text)
        if self.include_diagnostics.isChecked():
            # Execution imports the error dialogs, so defer this import.
            from mne_nodes.gui.background_task import BackgroundTask

            main_window = get_widget("main_window")
            controller = getattr(main_window, "controller", None)
            self.issue_bt.setEnabled(False)
            self._diagnostics_worker = BackgroundTask(
                self,
                partial(collect_diagnostics, controller),
                title="Collecting diagnostics",
                dialog=True,
            )
            self._diagnostics_worker.finished.connect(
                partial(self._schedule_diagnostics_collected, report)
            )
            return
        self._review_report(report)

    def _schedule_diagnostics_collected(self, report: str, diagnostics: object) -> None:
        QTimer.singleShot(0, partial(self._diagnostics_collected, report, diagnostics))

    def _diagnostics_collected(self, report: str, diagnostics: object) -> None:
        from mne_nodes.backend.exception_handling import ExceptionTuple

        self.issue_bt.setEnabled(True)
        if isinstance(diagnostics, ExceptionTuple):
            QMessageBox.warning(
                self,
                "Could not collect diagnostics",
                f"{diagnostics[0].__name__}: {diagnostics[1]}\n\n"
                "Try again or uncheck diagnostics to report the original error.",
            )
            return
        if not isinstance(diagnostics, str):
            raise TypeError("Diagnostics collection must return report text.")
        self._review_report(report + "\n\n### Diagnostics\n\n" + diagnostics)


def show_error_dialog(exc_str):
    """Show an error if a QApplication is available; otherwise log a notice."""
    if QApplication.instance() is not None:
        ErrorDialog(exc_str, title="An unexpected error occurred").exec()
    else:
        logger.debug("No QApplication instance available.")
