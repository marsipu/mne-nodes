"""Widget editing a selection of recordings by BIDS entities and file name."""

import re

from qtpy.QtCore import Signal
from qtpy.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from mne_nodes.backend.recording_selection import RecordingSelection, entity_values
from mne_nodes.gui.widgets.list_widgets import CheckList, SimpleList


class RecordingSelectionWidget(QWidget):
    """Select recordings by BIDS entities and a regular expression.

    Parameters
    ----------
    recordings : list of BIDSPath
        The recordings to select from.
    selection : dict
        The stored form of a ``RecordingSelection``, which is edited in place.
    parent : QWidget | None
        The parent widget.
    """

    selectionChanged = Signal(dict)

    def __init__(self, recordings, selection, parent=None):
        super().__init__(parent)
        self.recordings = recordings
        self.selection = selection
        entities = self.selection.setdefault("entities", {})
        self.selection.setdefault("regex", "")
        layout = QVBoxLayout(self)

        entity_layout = QHBoxLayout()
        for entity, values in entity_values(recordings).items():
            # An entity with one value does not distinguish recordings.
            if len(values) < 2:
                continue
            checked = entities.setdefault(entity, [])
            check_list = CheckList(values, checked, ui_buttons=False, title=entity)
            check_list.setToolTip(f"Only recordings with these {entity} values.")
            check_list.checkedChanged.connect(self._update)
            entity_layout.addWidget(check_list)
        layout.addLayout(entity_layout)

        self.regex_edit = QLineEdit(self.selection["regex"])
        self.regex_edit.setPlaceholderText("Regular expression for the file name")
        self.regex_edit.textChanged.connect(self._regex_changed)
        layout.addWidget(self.regex_edit)

        self.count_label = QLabel()
        layout.addWidget(self.count_label)
        self.matches = []
        self.match_list = SimpleList(self.matches)
        self.match_list.setMaximumHeight(160)
        layout.addWidget(self.match_list)
        self._update()

    def _regex_changed(self, text):
        self.selection["regex"] = text
        self._update()

    def _update(self, *_args):
        """Show the matching recordings and announce the changed selection."""
        try:
            matching = RecordingSelection.from_dict(self.selection).filter(
                self.recordings
            )
        except re.error as error:
            self.regex_edit.setStyleSheet("QLineEdit { border: 1px solid red; }")
            self.count_label.setText(f"Invalid regular expression: {error}")
            return
        self.regex_edit.setStyleSheet("")
        self.matches[:] = [recording.basename for recording in matching]
        self.match_list.content_changed()
        self.count_label.setText(
            f"{len(matching)} of {len(self.recordings)} recordings selected"
        )
        self.selectionChanged.emit(self.selection)
