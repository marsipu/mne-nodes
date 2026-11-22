"""Widget editing a selection of recordings by BIDS entities and file name."""

import re

from qtpy.QtCore import Signal
from qtpy.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.recording_selection import RecordingSelection, entity_values
from mne_nodes.gui.widgets.list_widgets import CheckList, SimpleList


class RecordingSelectionWidget(QWidget):
    """Select recordings by BIDS entities and a regular expression.

    Choose an entity, e.g. ``task``, and check the values of recordings to
    select. Entities without checked values do not restrict the selection.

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
        self.selection.setdefault("entities", {})
        self.selection.setdefault("regex", "")
        # An entity with one value does not distinguish recordings.
        self.values = {
            entity: values
            for entity, values in entity_values(recordings).items()
            if len(values) > 1
        }
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        layout.addLayout(form)

        self.entity_cmbx = QComboBox()
        self.entity_cmbx.setToolTip("Choose an entity to select recordings by.")
        for entity in self.values:
            self.entity_cmbx.addItem(entity, entity)
        self.entity_cmbx.currentIndexChanged.connect(self._show_entity)
        self.value_list = CheckList(ui_buttons=False)
        self.value_list.setToolTip(
            "Only recordings with the checked values are selected."
        )
        self.value_list.setMaximumHeight(140)
        self.value_list.checkedChanged.connect(self._update)
        if self.values:
            form.addRow("Entity", self.entity_cmbx)
            form.addRow("Values", self.value_list)
        else:
            self.entity_cmbx.hide()
            self.value_list.hide()

        self.regex_edit = QLineEdit(self.selection["regex"])
        self.regex_edit.setPlaceholderText("e.g. run-0[12]")
        self.regex_edit.setToolTip(
            "A regular expression, which is searched in the file names."
        )
        self.regex_edit.textChanged.connect(self._regex_changed)
        form.addRow("File name", self.regex_edit)

        self.count_label = QLabel()
        layout.addWidget(self.count_label)
        self.matches = []
        self.match_list = SimpleList(self.matches)
        self.match_list.setMaximumHeight(140)
        layout.addWidget(self.match_list)
        self._show_entity()

    def _show_entity(self, *_args):
        """Show the values of the chosen entity."""
        entity = self.entity_cmbx.currentData()
        if entity is None:
            self._update()
            return
        checked = self.selection["entities"].setdefault(entity, [])
        self.value_list.replace_data(self.values[entity])
        self.value_list.replace_checked(checked)
        self._update()

    def _regex_changed(self, text):
        self.selection["regex"] = text
        self._update()

    def _update(self, *_args):
        """Show the matching recordings and announce the changed selection."""
        # The entity names show how many values restrict the selection.
        for index in range(self.entity_cmbx.count()):
            entity = self.entity_cmbx.itemData(index)
            count = len(self.selection["entities"].get(entity) or [])
            text = f"{entity} ({count} selected)" if count else entity
            self.entity_cmbx.setItemText(index, text)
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
            f"{len(matching)} of {len(self.recordings)} recordings selected:"
        )
        self.selectionChanged.emit(self.selection)
