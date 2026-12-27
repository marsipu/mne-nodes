"""CPU and memory in use on this device, shown in the status bar."""

import psutil
from qtpy.QtCore import Qt, QTimer
from qtpy.QtWidgets import QHBoxLayout, QProgressBar, QWidget

from mne_nodes.backend.run_status import memory_text


class SystemUsage(QWidget):
    """Shows the CPU and memory used by all applications as bars with text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setToolTip("CPU and memory used by all applications on this device")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 0, 0)
        self.cpu_bar = self._bar("CPU 100 %")
        self.memory_bar = self._bar(memory_text())
        layout.addWidget(self.cpu_bar)
        layout.addWidget(self.memory_bar)
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()

    @staticmethod
    def _bar(text: str) -> QProgressBar:
        """Return a bar that is wide enough for a text."""
        bar = QProgressBar()
        bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.setFixedWidth(bar.fontMetrics().horizontalAdvance(text) + 40)
        return bar

    def _refresh(self) -> None:
        # Measured since the call before, so the first one returns 0
        cpu = round(psutil.cpu_percent())
        self.cpu_bar.setValue(cpu)
        self.cpu_bar.setFormat(f"CPU {cpu} %")
        self.memory_bar.setValue(round(psutil.virtual_memory().percent))
        self.memory_bar.setFormat(memory_text())
