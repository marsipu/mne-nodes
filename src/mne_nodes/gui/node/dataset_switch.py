"""Switch of a node for how it processes each of several datasets."""

from qtpy.QtCore import QSignalBlocker, Qt, Signal
from qtpy.QtWidgets import QHBoxLayout, QSizePolicy, QTabBar, QToolButton, QWidget

from mne_nodes.backend.controller import JOINT, OWN, SAME, SKIP
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.misc_widgets import IconComboBox

MODES = {
    SAME: ("Same parameters", "Use the parameters shared by the datasets."),
    OWN: ("Own parameters", "Use parameters only for this dataset."),
    SKIP: (
        "Skip",
        (
            "Don't run the node for this dataset. The next nodes get its input, if it "
            "is the same kind of data, and don't run otherwise."
        ),
    ),
    JOINT: (
        "Together",
        (
            "Run the node once with the data of all datasets, e.g. to average over or "
            "compare them. The results are saved in a folder of their own."
        ),
    ),
}

# Longer names of datasets are shortened, as they would widen the node.
_MAX_NAME = 16


class DatasetSwitch(QWidget):
    """Choose the shown dataset with a tab, and how the node processes it.

    Parameters
    ----------
    own : bool
        Whether the node can have its own parameters for a dataset.
    parent : QWidget | None
        Parent widget.
    """

    # Emits the controller of the dataset to show.
    dataset_chosen = Signal(object)
    # Emits the mode for the shown dataset, a key of ``MODES``.
    mode_chosen = Signal(str)
    # Emits to show the settings of nodes using the datasets together.
    settings_requested = Signal()

    def __init__(self, own: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controllers = []
        self._node_name = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.setUsesScrollButtons(False)
        self.tabs.currentChanged.connect(self._dataset_changed)
        layout.addWidget(self.tabs)
        self.mode = IconComboBox()
        for mode, (title, tooltip) in MODES.items():
            if mode != OWN or own:
                self.mode.addItem(icon(f"dataset_{mode}"), title, mode)
                index = self.mode.count() - 1
                self.mode.setItemData(index, tooltip, Qt.ItemDataRole.ToolTipRole)
        self.mode.activated.connect(self._mode_changed)
        # It doesn't fill the space of the hidden tabs.
        self.mode.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.mode)
        self.settings_button = QToolButton()
        self.settings_button.setIcon(icon("parameters"))
        self.settings_button.setToolTip(
            "Choose the folder for the results of all datasets and whether they have "
            "the same participants."
        )
        self.settings_button.clicked.connect(self.settings_requested.emit)
        layout.addWidget(self.settings_button)

    def show_datasets(
        self, datasets: list[tuple], shown, node_name: str, joint: bool = False
    ) -> None:
        """Show datasets, given by their names and controllers, as tabs.

        If the node uses them together (``joint``), there is one tab for all. The mode
        is only offered at the first of such nodes, as those after it follow.
        """
        self.settings_button.setVisible(joint)
        self._node_name = node_name
        self._controllers = [ct for _, ct in datasets]
        with QSignalBlocker(self.tabs):
            while self.tabs.count():
                self.tabs.removeTab(0)
            for name, _ in datasets:
                short = name if len(name) <= _MAX_NAME else f"{name[: _MAX_NAME - 1]}…"
                self.tabs.setTabToolTip(self.tabs.addTab(short), name)
            if shown in self._controllers:
                self.tabs.setCurrentIndex(self._controllers.index(shown))
        self._show_mode()

    def _show_mode(self) -> None:
        ct = self._controllers[self.tabs.currentIndex()]
        mode = ct.dataset_mode(self._node_name)
        self.mode.setVisible(self.settings_button.isHidden() or mode == JOINT)
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self._describe(mode)

    def _dataset_changed(self, index: int) -> None:
        self._show_mode()
        self.dataset_chosen.emit(self._controllers[index])

    def _mode_changed(self) -> None:
        mode = self.mode.currentData()
        self._describe(mode)
        self.mode_chosen.emit(mode)

    def _describe(self, mode: str) -> None:
        """Name the mode in the tooltip, as only its icon is shown."""
        self.mode.setToolTip(": ".join(MODES[mode]))
