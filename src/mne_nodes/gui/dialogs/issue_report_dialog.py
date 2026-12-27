"""Editable report preview before sharing an error with GitHub."""

from urllib.parse import urlencode

from qtpy.QtCore import QUrl
from qtpy.QtGui import QDesktopServices
from qtpy.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from mne_nodes.gui.gui_utils import set_ratio_geometry
from mne_nodes.gui.icons import icon

ISSUE_URL = "https://github.com/marsipu/mne-nodes/issues/new"


class IssueReportDialog(QDialog):
    """Let the user review and edit a report before opening an issue draft."""

    def __init__(self, report: str, parent=None, title: str = "Error report"):
        super().__init__(parent)
        self.setWindowTitle("Review GitHub issue report")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Title"))
        self.title_edit = QLineEdit(title)
        layout.addWidget(self.title_edit)
        warning = QLabel(
            "Review and remove any private information before sharing. "
            "Automatic redaction cannot identify everything in error messages; "
            "relative filenames and other identifiers may remain. "
            "Opening GitHub creates a draft, not a submitted issue. "
            "The reviewed report is also copied to the clipboard; paste it into "
            "the issue if the report is too long to prefill."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.report_edit = QTextEdit()
        self.report_edit.setAcceptRichText(False)
        self.report_edit.setPlainText(report)
        layout.addWidget(self.report_edit)
        self.open_bt = QPushButton(icon("github"), "Copy report and open GitHub")
        self.open_bt.clicked.connect(self.open_issue)
        cancel_bt = QPushButton("Cancel")
        cancel_bt.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.open_bt)
        buttons.addWidget(cancel_bt)
        layout.addLayout(buttons)
        set_ratio_geometry(0.6, self)

    def open_issue(self) -> None:
        """Copy the reviewed report and open a browser, with a length fallback."""
        report = self.report_edit.toPlainText()
        QApplication.clipboard().setText(report)
        title = self.title_edit.text().strip() or "Error report"
        url = ISSUE_URL + "?" + urlencode({"title": title, "body": report})
        if len(url) > 8000:
            url = ISSUE_URL + "?" + urlencode({"title": title})
        if QDesktopServices.openUrl(QUrl(url)):
            self.accept()
        else:
            QMessageBox.warning(
                self,
                "Could not open browser",
                f"The report was copied. Open {ISSUE_URL} and paste it manually.",
            )
