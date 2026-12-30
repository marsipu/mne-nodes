"""Widget selecting recordings, showing how many are selected."""

from qtpy.QtCore import Signal
from qtpy.QtWidgets import QLabel, QVBoxLayout, QWidget

from mne_nodes.gui.gui_theme import set_style_property
from mne_nodes.gui.widgets.tree_widgets import RecordingTreeWidget

# Largest height of the tree, unless it fills the available space
_TREE_HEIGHT = 220


class RecordingSelectionWidget(QWidget):
    """Check recordings in a tree, with their number below it.

    Parameters
    ----------
    recordings : list of BIDSPath
        The recordings to select from.
    checked : list of str
        The file names of the selected recordings, which is edited in place.
    parent : QWidget | None
        The parent widget.
    expand : bool
        Let the tree fill available space instead of limiting its height.
    warn_empty : bool
        Highlight the number if no recordings are selected.
    """

    selectionChanged = Signal(list)

    def __init__(
        self,
        recordings,
        checked,
        parent=None,
        *,
        expand: bool = False,
        warn_empty: bool = True,
    ):
        super().__init__(parent)
        self.recordings = recordings
        self.checked = checked
        self.warn_empty = warn_empty
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.recording_list = RecordingTreeWidget(recordings, checked)
        if not expand:
            self.recording_list.setMaximumHeight(_TREE_HEIGHT)
        layout.addWidget(self.recording_list, stretch=1)
        self.count_label = QLabel()
        layout.addWidget(self.count_label)
        self._update_count()
        self.recording_list.checkedChanged.connect(self._changed)

    def selected(self) -> list:
        """Return the selected recordings."""
        checked = set(self.checked)
        return [path for path in self.recordings if path.basename in checked]

    def _changed(self, checked):
        self._update_count()
        self.selectionChanged.emit(checked)

    def _update_count(self):
        count = len(self.selected())
        text = f"{count} of {len(self.recordings)} recordings selected"
        self.count_label.setText(text if count else "No recordings selected")
        set_style_property(self.count_label, "warning", self.warn_empty and count == 0)
