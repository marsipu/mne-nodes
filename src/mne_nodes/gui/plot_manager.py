"""A window showing the plots of a run next to each other."""

import re
from contextlib import suppress
from dataclasses import dataclass, field

from qtpy.QtCore import QEvent, QSize, Qt, QTimer
from qtpy.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.held_plots import is_holding
from mne_nodes.gui.brain_controls import BrainControls, find_brain
from mne_nodes.gui.gui_utils import fit_to_window

NODE = "Node"
FIGURE = "Figure"
# Compares all recordings, whatever they differ in
RECORDING = "Recording"
# Labels that do not tell recordings apart
_NO_ENTITIES = (NODE, FIGURE, "Route", "Condition", "Group")
# What to compare first, if there are several of them. Others follow.
_ORDER = ("Route", "Condition", RECORDING, "Task", "Session", "Run", "Subject", "Group")
# Panes don't get smaller than this, the window scrolls instead.
_PANE_SIZE = (380, 300)


@dataclass(eq=False)
class _Plot:
    """A plot window with its labels, in the pane showing it."""

    window: QWidget
    # Only for Matplotlib
    figure: object | None
    labels: dict[str, str]
    pane: QWidget
    title: QLabel
    # Only for 3D brains of MNE
    brain: object | None = None
    # The y-limits it was drawn with, while a common scale is used
    limits: dict = field(default_factory=dict)
    # The y-limits of all axes when it was redrawn last
    drawn: list = field(default_factory=list)


def _is_closed(window: QWidget) -> bool:
    try:
        return window.isHidden()
    except RuntimeError:
        # Some windows are deleted when they are closed.
        return True


class PlotManager(QWidget):
    """Compares the plots of a node, e.g. by route, condition, recording or task.

    Each label of the plots with several values can be compared. The others are
    selected above the plots. A pane keeps the window made for the plot, e.g. by
    Matplotlib, PyVista or the data browser of MNE, so its toolbar and interactive
    functions work as usual.
    """

    _instance: "PlotManager | None" = None

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle("Plots")
        # It is not of a single recording, see label_plot_windows.
        self.setProperty("recording", "")
        self.plots: list[_Plot] = []
        self._selected: dict[str, str] = {}
        self._compared: dict[str, str] = {}
        self._closing = False
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.node_combo = QComboBox()
        self.node_combo.activated.connect(self._node_selected)
        controls.addWidget(QLabel(NODE))
        controls.addWidget(self.node_combo)
        self.compare_label = QLabel("Compare")
        self.compare_combo = QComboBox()
        self.compare_combo.activated.connect(self._compare_selected)
        for combo in (self.node_combo, self.compare_combo):
            # They are filled again whenever plots are added.
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        controls.addWidget(self.compare_label)
        controls.addWidget(self.compare_combo)
        self._filters = QHBoxLayout()
        controls.addLayout(self._filters)
        self.filter_combos: dict[str, QComboBox] = {}
        controls.addStretch()
        self.scale_box = QCheckBox("Same scale")
        self.scale_box.setToolTip(
            "Use the same y-axis for lines and the same colors for brains next to "
            "each other"
        )
        self.scale_box.toggled.connect(self._update_scale)
        controls.addWidget(self.scale_box)
        layout.addLayout(controls)
        self._area = QScrollArea()
        self._area.setWidgetResizable(True)
        self._container = QWidget()
        self._grid = QGridLayout(self._container)
        self._area.setWidget(self._container)
        self.brain_controls = BrainControls()
        content = QHBoxLayout()
        content.addWidget(self.brain_controls)
        content.addWidget(self._area, 1)
        layout.addLayout(content, 1)
        self._rows: list[list[_Plot]] = []

    def sizeHint(self) -> QSize:
        """Prefer space for three figures of the usual size in a row."""
        return QSize(1400, 900)

    @classmethod
    def instance(cls) -> "PlotManager":
        """Return the open window, or a new one if the user closed it."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def existing(cls) -> "PlotManager | None":
        """Return the window if there is one, also if it is not shown yet."""
        return cls._instance

    def open_window(self) -> None:
        """Show the window with the plots collected so far."""
        self.resize(fit_to_window(self, 0.8))
        self.show()

    # Figures ##########################################################################
    def add_figure(self, figure, labels: dict[str, str]) -> None:
        """Add a Matplotlib figure, which is closed together with this window."""
        self.add_window(figure.canvas.manager.window, labels, figure)

    def add_window(self, window: QWidget, labels: dict[str, str], figure=None) -> None:
        """Add a plot window, which is closed together with this window."""
        pane = QWidget(self._container)
        pane.setMinimumSize(*_PANE_SIZE)
        pane.hide()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel()
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        # In a single step, otherwise some 3D plots stay black.
        window.setParent(pane, Qt.WindowType.Widget)
        layout.addWidget(window, 1)
        # It may have been held back until now, but this window decides from here on.
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
        window.show()
        window.installEventFilter(self)
        brain = find_brain(window) if figure is None else None
        self.plots.append(_Plot(window, figure, labels, pane, title, brain))
        self.update_view()
        if not self.isVisible() and not is_holding():
            self.open_window()
        # The run keeps the event loop from drawing it until it waits.
        QApplication.processEvents()

    def eventFilter(self, watched, event) -> bool:
        """Notice plots closed by their function or a key, e.g. of Matplotlib."""
        if event.type() == QEvent.Type.Close and not self._closing:
            # The window is still in use while it closes.
            QTimer.singleShot(0, self._remove_closed)
        return super().eventFilter(watched, event)

    def _remove_closed(self) -> None:
        """Remove the plots whose windows were closed."""
        closed = [plot for plot in self.plots if _is_closed(plot.window)]
        if self._closing or not closed:
            return
        self.plots = [plot for plot in self.plots if plot not in closed]
        for plot in closed:
            plot.pane.deleteLater()
        if self.plots:
            self.update_view()
        else:
            self.close()

    def closeEvent(self, event) -> None:
        """Close all plots. Later ones open a new window."""
        if not self._closing:
            self._closing = True
            if PlotManager._instance is self:
                PlotManager._instance = None
            for plot in self.plots:
                with suppress(RuntimeError):
                    plot.window.close()
            self.plots = []
            self._rows = []
            self.brain_controls.show_brains("", [])
            self.deleteLater()
        super().closeEvent(event)

    # Selection ########################################################################
    @staticmethod
    def _values(plots: list[_Plot], label: str) -> list[str]:
        """Return the values of a label in the order of the figures."""
        return list(dict.fromkeys(p.labels.get(label, "") for p in plots))

    def _comparable(self, plots: list[_Plot]) -> list[str]:
        """Return the labels with several values."""
        names = dict.fromkeys(name for plot in plots for name in plot.labels)
        varying = [
            name
            for name in names
            if name not in (NODE, FIGURE) and len(self._values(plots, name)) > 1
        ]
        if len(self._entities(plots)) > 1:
            varying.append(RECORDING)
        return sorted(
            varying,
            key=lambda name: _ORDER.index(name) if name in _ORDER else len(_ORDER),
        )

    def _entities(self, plots: list[_Plot]) -> list[str]:
        """Return the labels in which the recordings of the plots differ."""
        names = dict.fromkeys(name for plot in plots for name in plot.labels)
        return [
            name
            for name in names
            if name not in _NO_ENTITIES and len(self._values(plots, name)) > 1
        ]

    @staticmethod
    def _recording_key(plot: _Plot, entities: list[str]) -> list[list]:
        """Sort recordings by their labels, with run 2 before run 10."""
        values = (plot.labels.get(name, "") for name in entities)
        return [
            [int(part) if part.isdecimal() else part for part in re.split(r"(\d+)", v)]
            for v in values
        ]

    def _node_selected(self) -> None:
        self._selected[NODE] = self.node_combo.currentText()
        self.update_view()

    def _compare_selected(self) -> None:
        self._compared[self.node_combo.currentText()] = self.compare_combo.currentText()
        self.update_view()

    def _filter_selected(self, label: str) -> None:
        self._selected[label] = self.filter_combos[label].currentData()
        self.update_view()

    @staticmethod
    def _fill(combo: QComboBox, values: list[str], current: str) -> str:
        """Set the values of a combo box and return the selected one."""
        combo.clear()
        for value in values:
            combo.addItem(value or "None", value)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        return combo.currentData()

    def update_view(self) -> None:
        """Show the figures matching the selection next to each other."""
        nodes = self._values(self.plots, NODE)
        node = self._fill(self.node_combo, nodes, self._selected.get(NODE, ""))
        plots = [plot for plot in self.plots if plot.labels.get(NODE, "") == node]
        names = self._comparable(plots)
        compared = None
        if names:
            compared = self._fill(
                self.compare_combo, names, self._compared.get(node, "")
            )
        self.compare_label.setVisible(bool(names))
        self.compare_combo.setVisible(bool(names))
        while self._filters.count():
            widget = self._filters.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.filter_combos = {}
        entities = self._entities(plots)
        for name in names:
            if len(entities) > 1 and (
                name == RECORDING or (compared == RECORDING and name in entities)
            ):
                continue
            # Only offer what exists for the values selected before.
            values = self._values(plots, name)
            if name == compared or len(values) < 2:
                continue
            combo = QComboBox()
            value = self._fill(combo, values, self._selected.get(name, ""))
            combo.activated.connect(lambda _index, n=name: self._filter_selected(n))
            self.filter_combos[name] = combo
            self._filters.addWidget(QLabel(name))
            self._filters.addWidget(combo)
            plots = [plot for plot in plots if plot.labels.get(name, "") == value]
        if compared == RECORDING:
            # Parallel recordings arrive in any order.
            plots = sorted(plots, key=lambda plot: self._recording_key(plot, entities))
            values = [
                ", ".join(f"{n}: {p.labels.get(n, 'None')}" for n in entities)
                for p in plots
            ]
        else:
            values = [p.labels.get(compared, "") if compared else "" for p in plots]
        self._show_plots(plots, compared, values)
        shown = [plot.brain for plot in plots if plot.brain is not None]
        self.brain_controls.show_brains(node, shown)
        self.scale_box.setVisible(any(self._rows) or len(shown) > 1)
        self._update_scale()

    def _show_plots(
        self, plots: list[_Plot], compared: str | None, values: list[str]
    ) -> None:
        """Show a column per compared value and a row per figure of a call.

        ``values`` are those of the plots.
        """
        self._restore_scale()
        while self._grid.count():
            self._grid.takeAt(0)
        numbers = self._values(plots, FIGURE)
        columns = list(dict.fromkeys(values))
        self._rows = [
            [p for p in plots if p.figure and p.labels.get(FIGURE) == n]
            for n in numbers
        ]
        # A single row or column is wrapped to use the space of the window.
        n_wrapped = 1
        while n_wrapped**2 < len(plots):
            n_wrapped += 1
        single = len(numbers) == 1 or len(columns) == 1
        for index, (plot, value) in enumerate(zip(plots, values, strict=True)):
            if single:
                row, column = divmod(index, n_wrapped)
            else:
                row = numbers.index(plot.labels.get(FIGURE, ""))
                column = columns.index(value)
            title = f"{compared}: {value or 'None'}"
            plot.title.setText(value if compared == RECORDING else title)
            plot.title.setVisible(compared is not None)
            self._grid.addWidget(plot.pane, row, column)
        for plot in self.plots:
            plot.pane.setVisible(plot in plots)

    # Scale ############################################################################
    def _update_scale(self) -> None:
        """Use a common y-axis for the same axes of the figures in a row."""
        self._restore_scale()
        self.brain_controls.restore_scale()
        if self.scale_box.isChecked():
            self.brain_controls.share_scale()
            for plots in self._rows:
                axes = [plot.figure.axes for plot in plots]
                if len({len(group) for group in axes}) != 1:
                    continue
                for same in zip(*axes, strict=True):
                    # Without a label, e.g. for topographies, it has no scale.
                    label = same[0].get_ylabel()
                    if label and all(
                        axis.lines and not axis.images and axis.get_ylabel() == label
                        for axis in same
                    ):
                        self._share_limits(plots, same)
        for plots in self._rows:
            for plot in plots:
                # Drawing is slow and shrinks some figures of MNE a bit each time.
                limits = [axis.get_ylim() for axis in plot.figure.axes]
                if limits != plot.drawn:
                    plot.drawn = limits
                    plot.figure.canvas.draw_idle()

    @staticmethod
    def _share_limits(plots: list[_Plot], axes: tuple) -> None:
        limits = [axis.get_ylim() for axis in axes]
        # Some axes are inverted, e.g. with negative values at the top.
        inverted = limits[0][0] > limits[0][1]
        low = min(min(pair) for pair in limits)
        high = max(max(pair) for pair in limits)
        for plot, axis, pair in zip(plots, axes, limits, strict=True):
            plot.limits[axis] = pair
            axis.set_ylim((high, low) if inverted else (low, high))

    def _restore_scale(self) -> None:
        for plot in self.plots:
            for axis, limits in plot.limits.items():
                axis.set_ylim(limits)
            plot.limits = {}
