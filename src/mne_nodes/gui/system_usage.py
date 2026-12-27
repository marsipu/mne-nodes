"""CPU and memory in use on this device, shown in the status bar."""

import psutil
from qtpy.QtCore import QEvent, Qt, QTimer
from qtpy.QtWidgets import QApplication, QHBoxLayout, QProgressBar, QSizePolicy, QWidget

from mne_nodes.backend.run_status import memory_text


class SystemUsage(QWidget):
    """Shows the CPU and memory used by all applications as bars with text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setToolTip("CPU and memory used by all applications on this device")
        # Otherwise the status bar stretches it and spreads the bars.
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(6)
        self.cpu_bar = QProgressBar()
        self.memory_bar = QProgressBar()
        for bar in (self.cpu_bar, self.memory_bar):
            bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(bar)
        self._fit_bars()
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()

    def changeEvent(self, event):
        """Adapt the bars to a changed application font."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "memory_bar"):
            self._fit_bars()

    def _fit_bars(self) -> None:
        """Use a smaller font and make the bars just large enough for their text."""
        font = QApplication.font()
        font.setPointSizeF(max(font.pointSizeF() * 0.75, 6))
        for bar, text in (
            (self.cpu_bar, "CPU 100 %"),
            (self.memory_bar, memory_text()),
        ):
            bar.setFont(font)
            metrics = bar.fontMetrics()
            bar.setFixedSize(metrics.horizontalAdvance(text) + 16, metrics.height() + 2)

    def _refresh(self) -> None:
        # Measured since the call before, so the first one returns 0
        cpu = round(psutil.cpu_percent())
        self.cpu_bar.setValue(cpu)
        self.cpu_bar.setFormat(f"CPU {cpu} %")
        self.memory_bar.setValue(round(psutil.virtual_memory().percent))
        self.memory_bar.setFormat(memory_text())
