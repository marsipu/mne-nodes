"""Dialog running the standard test of a plugin."""

import sys
from pathlib import Path

from qtpy.QtCore import QProcess, QUrl
from qtpy.QtGui import QDesktopServices
from qtpy.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QTextBrowser,
)

from mne_nodes.gui.dialogs.run_dialogs import ProcessDialog
from mne_nodes.gui.dialogs.user_interaction import raise_user_attention
from mne_nodes.gui.icons import icon
from mne_nodes.plugin_check import OUTPUT_FOLDER, SUMMARY_NAME, UNFINISHED


def plugin_check_command(project: Path, output: Path) -> tuple[str, ...]:
    """Return the command of the standard test, which also runs on GitHub."""
    return (
        *(sys.executable, "-m", "mne_nodes.plugin_check", str(project)),
        *("--all-nodes", "--output", str(output)),
    )


class PluginTestDialog(ProcessDialog):
    """Test the installed plugin of a project and show the summary.

    Parameters
    ----------
    project : Path
        The project folder of the plugin. The results are written to its folder
        ``plugin-check``.
    name : str
        The name of the plugin's package.
    parent : QWidget
        Parent widget.
    """

    def __init__(self, project: Path, name: str, parent):
        self.output = project / OUTPUT_FOLDER
        self.canceled = False
        # A summary of an earlier test is only replaced after the start.
        self._old_time = self._summary_time()
        super().__init__(
            [plugin_check_command(project, self.output)],
            parent=parent,
            title=f"Test {name}",
            blocking=False,
        )
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.folder_bt)
        buttons.addWidget(self.cancel_bt)
        self.layout().addLayout(buttons)

    def init_content(self, layout):
        self.status_label = QLabel(
            "The nodes of the plugin run with public data. This can take some minutes."
        )
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        layout.addWidget(self.progress_bar)
        super().init_content(layout)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.console, "Output")
        layout.addWidget(self.tabs)
        self.folder_bt = QPushButton(icon("open"), "Open Folder", self)
        self.folder_bt.setToolTip(f"Open {self.output} with the plots.")
        self.folder_bt.clicked.connect(self.open_folder)
        self.folder_bt.setAutoDefault(False)
        self.folder_bt.hide()

    def _summary_time(self) -> int | None:
        path = self.output / SUMMARY_NAME
        return path.stat().st_mtime_ns if path.is_file() else None

    def _read_summary(self) -> str | None:
        """Return the summary if this test finished and wrote one."""
        if self._summary_time() in (None, self._old_time):
            return None
        summary = (self.output / SUMMARY_NAME).read_text(encoding="utf-8")
        return None if summary == UNFINISHED else summary

    def cancel(self):
        """Stop the test and the pipeline it runs."""
        self.canceled = True
        self.cancel_bt.setEnabled(False)
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill_tree()

    def process_finished(self, exit_code: int):
        """Show the result of the test."""
        self.progress_bar.hide()
        if self.canceled:
            text = "The test was canceled."
        elif (summary := self._read_summary()) is None:
            text = "❌ The test could not be completed. See the output for the reason."
        else:
            text = "✅ The plugin passed the test."
            if exit_code != 0:
                text = "❌ The plugin did not pass the test. See the summary."
            browser = QTextBrowser()
            browser.setMarkdown(summary)
            self.tabs.setCurrentIndex(self.tabs.addTab(browser, "Summary"))
        self.status_label.setText(text)
        self.folder_bt.setVisible(not self.canceled and self.output.is_dir())
        super().process_finished(exit_code)

    def open_folder(self) -> None:
        """Open the folder with the plots and the summary."""
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output))):
            raise_user_attention(
                f"The folder could not be opened: {self.output}", parent=self
            )

    def on_closed(self):
        self.deleteLater()
