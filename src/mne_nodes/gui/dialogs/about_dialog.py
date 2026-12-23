"""Dialogs about mne-nodes and the licenses of the packages it uses.

Their text comes from the metadata of the installed packages, including the
README of mne-nodes, so it stays up to date without editing these dialogs.
"""

import importlib.metadata as import_metadata
import platform
from importlib.metadata import Distribution

import pandas as pd
from packaging.utils import canonicalize_name
from qtpy import API_NAME, PYQT_VERSION, PYSIDE_VERSION, QT_VERSION
from qtpy.QtCore import QSize, Qt, QUrl
from qtpy.QtGui import QDesktopServices
from qtpy.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
)

from mne_nodes.backend.distribution_info import (
    DISTRIBUTION,
    author_names,
    copyright_notice,
    license_name,
    license_texts,
    project_urls,
    readme_sections,
    used_distributions,
)
from mne_nodes.backend.exception_handling import ExceptionTuple
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.dialogs.error_dialog import ErrorDialog
from mne_nodes.gui.gui_theme import FONT_LICENSES, font_license_text
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon, icon_size
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.pandas_widgets import SimplePandasTable

# README sections shown in the about dialog, "" for the text before them
ABOUT_SECTIONS = ("", "A Node-GUI for mne-python", "Acknowledgments", "Usage of AI")
LICENSE_COLUMNS = ("Package", "Version", "License")


def about_markdown(dist: Distribution) -> str:
    """Describe a distribution with its metadata and README sections."""
    metadata = dist.metadata
    lines = []
    if authors := author_names(dist):
        lines.append(f"**Authors:** {', '.join(authors)}  ")
    if notice := copyright_notice(dist):
        lines.append(f"{notice}  ")
    links = [f"[{label}]({url})" for label, url in project_urls(dist).items()]
    lines.append(" · ".join(links))
    binding_version = PYSIDE_VERSION or PYQT_VERSION
    runtime = [
        f"Python {platform.python_version()}",
        f"{API_NAME} {binding_version} (Qt {QT_VERSION})",
    ]
    try:
        runtime.append(f"MNE-Python {import_metadata.version('mne')}")
    except import_metadata.PackageNotFoundError:
        pass
    lines.append(f"\n**Running with** {' · '.join(runtime)}")
    sections = readme_sections(metadata.get("Description") or "")
    for heading in ABOUT_SECTIONS:
        if text := sections.get(heading):
            lines.append(f"\n## {heading}\n\n{text}" if heading else f"\n{text}")
    return "\n".join(lines)


class AboutDialog(QDialog):
    """Show the version, links and acknowledgments of mne-nodes."""

    def __init__(self, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.dist = import_metadata.distribution(DISTRIBUTION)
        name = self.dist.metadata["Name"]
        self.setWindowTitle(f"About {name}")
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QApplication.windowIcon().pixmap(icon_size(4)))
        header.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        title = QLabel(
            f"<h1>{name}</h1><b>Version {self.dist.version}</b>"
            f"<p>{self.dist.metadata.get('Summary') or ''}</p>"
        )
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        header.addWidget(title, 1)
        layout.addLayout(header)

        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._open_link)
        self.browser.setMarkdown(about_markdown(self.dist))
        layout.addWidget(self.browser, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        licenses_button = buttons.addButton(
            "Licenses", QDialogButtonBox.ButtonRole.ActionRole
        )
        licenses_button.setIcon(icon("license"))
        licenses_button.setToolTip(
            "Show the licenses of mne-nodes and the packages it uses."
        )
        licenses_button.clicked.connect(self.show_licenses)
        qt_button = buttons.addButton(
            "About Qt", QDialogButtonBox.ButtonRole.ActionRole
        )
        qt_button.setIcon(icon("info"))
        qt_button.clicked.connect(lambda: QApplication.aboutQt())
        layout.addWidget(buttons)

    def sizeHint(self) -> QSize:
        """Prefer room for lines of about 90 characters."""
        metrics = self.fontMetrics()
        return QSize(metrics.averageCharWidth() * 90, metrics.height() * 40)

    def showEvent(self, event) -> None:
        """Open no larger than the screen allows."""
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def show_licenses(self) -> None:
        """Open the licenses of mne-nodes and the packages it uses."""
        LicensesDialog(self).open()

    def _open_link(self, url: QUrl) -> None:
        if url.isRelative():
            # Relative README links point to files of the repository.
            urls = project_urls(self.dist)
            repository = urls.get("Repository") or urls.get("Homepage", "")
            base = QUrl(f"{repository.removesuffix('.git')}/blob/HEAD/")
            url = base.resolved(url)
        QDesktopServices.openUrl(url)


class LicensesDialog(QDialog):
    """List mne-nodes, its fonts and the packages it uses with their licenses."""

    def __init__(self, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Licenses")
        self.distributions: dict[str, Distribution] = {}
        layout = QVBoxLayout(self)
        self.status = QLabel("Reading the metadata of the installed packages...")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter packages")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda text: self.table.filter_rows(text))
        layout.addWidget(self.filter)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.table = SimplePandasTable(
            pd.DataFrame(columns=LICENSE_COLUMNS),
            # Sort package names regardless of case
            formatters={Qt.ItemDataRole.UserRole: lambda value: str(value).lower()},
        )
        view = self.table.view
        view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.horizontalHeader().setStretchLastSection(True)
        view.verticalHeader().hide()
        view.setSortingEnabled(True)
        view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        view.selectionModel().currentRowChanged.connect(self._show_license)
        splitter.addWidget(self.table)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        self.text.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
        splitter.addWidget(self.text)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

        self._task = BackgroundTask(
            self, used_distributions, title="Reading package licenses"
        )
        self._task.finished.connect(self._show_distributions)

    def sizeHint(self) -> QSize:
        """Prefer room for license texts of 80 characters per line."""
        metrics = self.fontMetrics()
        return QSize(metrics.averageCharWidth() * 100, metrics.height() * 45)

    def showEvent(self, event) -> None:
        """Open no larger than the screen allows."""
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def _show_distributions(self, result: list[Distribution] | ExceptionTuple) -> None:
        self._task = None
        if isinstance(result, ExceptionTuple):
            self.status.setText("The installed packages could not be read.")
            ErrorDialog(result, parent=self).exec()
            return
        self.distributions = {
            canonicalize_name(dist.metadata["Name"]): dist for dist in result
        }
        self.table.dataframe = pd.DataFrame(
            [
                (dist.metadata["Name"], dist.version, license_name(dist))
                for dist in result
            ]
            + [(f"{family} (font)", "", "OFL-1.1") for family in FONT_LICENSES],
            columns=LICENSE_COLUMNS,
        )
        self.table.view.resizeColumnsToContents()
        self.status.setText(
            f"{DISTRIBUTION}, its fonts and the {len(result) - 1} packages it uses, "
            "as their installed metadata states. Select an entry to read its "
            "license. Use About Qt in the about dialog for the license of Qt."
        )
        names = [canonicalize_name(name) for name in self.table.dataframe["Package"]]
        if DISTRIBUTION in names:
            row = names.index(DISTRIBUTION)
            self.table.view.selectRow(row)
            self.table.view.scrollTo(self.table.model.index(row, 0))

    def _show_license(self, current, _previous=None) -> None:
        if not current.isValid():
            return
        name = self.table.dataframe["Package"].iloc[current.row()]
        family = name.removesuffix(" (font)")
        if family in FONT_LICENSES:
            self.text.setPlainText(font_license_text(family))
            return
        dist = self.distributions[canonicalize_name(name)]
        texts = license_texts(dist)
        if texts:
            self.text.setPlainText(
                "\n\n".join(
                    f"{path}\n{'=' * len(path)}\n\n{text.strip()}"
                    for path, text in texts.items()
                )
            )
            return
        links = " · ".join(
            f"[{label}]({url})" for label, url in project_urls(dist).items()
        )
        self.text.setMarkdown(
            f"The installed metadata of {name} {dist.version} contains no license "
            f"file. It states the license: **{license_name(dist)}**.\n\n{links}"
        )
