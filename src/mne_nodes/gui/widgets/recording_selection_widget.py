"""Widget selecting recordings, showing how many are selected."""

from qtpy.QtCore import Signal
from qtpy.QtWidgets import QLabel, QVBoxLayout, QWidget

from mne_nodes.gui.gui_theme import set_style_property
from mne_nodes.gui.widgets.tree_widgets import RecordingTreeWidget

# Largest height of the tree, unless it fills the available space
_TREE_HEIGHT = 220


def count_groups(names: list[str]) -> str:
    """Return the number of groups as text."""
    return f"{len(names)} group{'' if len(names) == 1 else 's'}"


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
        self._groups: list[str] = []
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

    def show_groups(self, names: list[str]) -> None:
        """Also mention groups selected in addition to the recordings."""
        self._groups = names
        self._update_count()

    def _changed(self, checked):
        self._update_count()
        self.selectionChanged.emit(checked)

    def _update_count(self):
        count = len(self.selected())
        parts = [f"{count} of {len(self.recordings)} recordings"] if count else []
        if self._groups:
            parts.append(count_groups(self._groups))
        text = " and ".join(parts) or "No recordings"
        self.count_label.setText(f"{text} selected")
        self.count_label.setToolTip(", ".join(self._groups))
        set_style_property(self.count_label, "warning", self.warn_empty and not parts)
