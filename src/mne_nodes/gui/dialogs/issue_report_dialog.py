"""Editable report preview before sharing an error with GitHub."""

from urllib.parse import urlencode

from qtpy.QtCore import QSize, QUrl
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

from mne_nodes.gui.gui_theme import app_font, code_font
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon, icon_size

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
        self.setWindowTitle("Report an error")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(icon("github").pixmap(icon_size(2)))
        header.addWidget(logo)
        heading = QLabel("Report an error")
        heading.setFont(app_font(self.font().pointSizeF() + 4, bold=True))
        header.addWidget(heading)
        header.addStretch()
        header.addWidget(self._muted_label(name, wrap=False))
        layout.addLayout(header)

        self._add_section("What did you do before the error appeared? (required)")
        self.description_edit = QTextEdit()
        self.description_edit.setAcceptRichText(False)
        self.description_edit.setTabChangesFocus(True)
        self.description_edit.setPlaceholderText(
            "e.g. I connected a filter node to my EEG recordings and clicked Run."
        )
        self.description_edit.setFixedHeight(self.fontMetrics().lineSpacing() * 5)
        self.description_edit.textChanged.connect(self._update_open_button)
        layout.addWidget(self.description_edit)

        self._add_section("Title")
        self.title_edit = QLineEdit(title)
        self.title_edit.setCursorPosition(0)
        layout.addWidget(self.title_edit)

        self._add_section("Report")
        layout.addWidget(
            self._muted_label(
                "Remove private information, such as file names. The automatic "
                "redaction can miss some."
            )
        )
        self.report_edit = QTextEdit()
        self.report_edit.setAcceptRichText(False)
        self.report_edit.setFont(code_font(10))
        self.report_edit.setPlainText(report)
        self.report_edit.setMinimumHeight(self.fontMetrics().lineSpacing() * 6)
        layout.addWidget(self.report_edit, stretch=1)

        self._add_section("Data sample (optional)")
        layout.addWidget(
            self._muted_label(
                "If the error depends on your data, you can attach a small, cropped "
                "and anonymized sample on GitHub. It will be public, so only share "
                "what you are allowed to publish. "
                f'<a href="{SAMPLE_URL}">How to create a sample</a>'
            )
        )

        self.open_bt = QPushButton(icon("github"), "Copy report and open GitHub")
        self.open_bt.setProperty("primary", True)
        self.open_bt.clicked.connect(self.open_issue)
        cancel_bt = QPushButton("Cancel")
        cancel_bt.setAutoDefault(False)
        cancel_bt.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(
            self._muted_label(
                "Opens a draft. Nothing is published until you submit it."
            ),
            stretch=1,
        )
        buttons.addWidget(cancel_bt)
        buttons.addWidget(self.open_bt)
        layout.addSpacing(12)
        layout.addLayout(buttons)
        self._update_open_button()
        self.description_edit.setFocus()

    def _add_section(self, title: str) -> None:
        """Start a section with some space above its title."""
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        label.setIndent(0)
        self.layout().addSpacing(8)
        self.layout().addWidget(label)

    @staticmethod
    def _muted_label(text: str, wrap: bool = True) -> QLabel:
        label = QLabel(text)
        label.setObjectName("mutedLabel")
        label.setWordWrap(wrap)
        label.setOpenExternalLinks(True)
        return label

    def sizeHint(self) -> QSize:
        """Prefer room for lines of about 95 characters."""
        width = self.fontMetrics().averageCharWidth() * 95
        return QSize(width, self.layout().totalHeightForWidth(width))

    def showEvent(self, event) -> None:
        """Open no larger than the screen allows."""
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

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
