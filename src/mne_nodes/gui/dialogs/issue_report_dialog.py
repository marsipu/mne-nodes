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

REPOSITORY = "https://github.com/marsipu/mne-nodes"
SAMPLE_URL = (
    "https://marsipu.github.io/mne-nodes/user-guide/errors.html#attach-a-data-sample"
)
MAX_URL_LENGTH = 8000
PASTE_HINT = (
    "The report was too long to fill in. "
    "Replace this text with the report from your clipboard."
)


class IssueReportDialog(QDialog):
    """Let the user review and edit a report before opening an issue draft."""

    def __init__(
        self,
        report: str,
        parent=None,
        title: str = "Error report",
        repository: str = REPOSITORY,
    ):
        super().__init__(parent)
        self.issue_url = f"{repository}/issues/new"
        name = repository.removeprefix("https://github.com/")
        self.setWindowTitle(f"Review GitHub issue report for {name}")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Title"))
        self.title_edit = QLineEdit(title)
        layout.addWidget(self.title_edit)
        layout.addWidget(
            QLabel("What did you do in mne-nodes before the error appeared? (required)")
        )
        self.description_edit = QTextEdit()
        self.description_edit.setAcceptRichText(False)
        self.description_edit.setTabChangesFocus(True)
        self.description_edit.setPlaceholderText(
            "e.g. I added a filter node, connected it to my EEG recordings and "
            "clicked Run. It worked with another dataset."
        )
        self.description_edit.textChanged.connect(self._update_open_button)
        layout.addWidget(self.description_edit, stretch=1)
        sample = QLabel(
            "Optional: if the error depends on your data, attach a small, cropped and "
            "anonymized sample to the issue on GitHub. It will be public, so only "
            "share data you are allowed to publish. "
            f'<a href="{SAMPLE_URL}">How to create a sample</a>'
        )
        sample.setWordWrap(True)
        sample.setOpenExternalLinks(True)
        layout.addWidget(sample)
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
        layout.addWidget(self.report_edit, stretch=2)
        self.open_bt = QPushButton(icon("github"), "Copy report and open GitHub")
        self.open_bt.clicked.connect(self.open_issue)
        cancel_bt = QPushButton("Cancel")
        cancel_bt.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.open_bt)
        buttons.addWidget(cancel_bt)
        layout.addLayout(buttons)
        self._update_open_button()
        self.description_edit.setFocus()
        set_ratio_geometry(0.6, self)

    def _update_open_button(self) -> None:
        """Require a description before the report can be opened on GitHub."""
        description = self.description_edit.toPlainText().strip()
        self.open_bt.setEnabled(bool(description))

    def open_issue(self) -> None:
        """Copy the reviewed report and open a browser, with a length fallback."""
        description = (
            f"### What I did\n\n{self.description_edit.toPlainText().strip()}\n\n"
        )
        report = description + self.report_edit.toPlainText()
        QApplication.clipboard().setText(report)
        title = self.title_edit.text().strip() or "Error report"
        # Keep at least the description if the whole report is too long.
        for body in (report, description + PASTE_HINT, PASTE_HINT):
            url = self.issue_url + "?" + urlencode({"title": title, "body": body})
            if len(url) <= MAX_URL_LENGTH:
                break
        if QDesktopServices.openUrl(QUrl(url)):
            self.accept()
        else:
            QMessageBox.warning(
                self,
                "Could not open browser",
                f"The report was copied. Open {self.issue_url} and paste it manually.",
            )
