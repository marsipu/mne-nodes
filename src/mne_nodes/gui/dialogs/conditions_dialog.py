"""Dialog editing the event IDs and conditions of recording selections."""

import re
from copy import deepcopy

from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.conditions import event_tags
from mne_nodes.backend.events import read_event_id
from mne_nodes.backend.recording_selection import RecordingSelection
from mne_nodes.gui.widgets.dict_widgets import EditDict
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.recording_selection_widget import RecordingSelectionWidget


def _new_set(number):
    return {
        "name": f"Recordings {number}",
        "recordings": {"entities": {}, "regex": ""},
        "event_id": {},
        "conditions": {},
    }


def _valid_event_id(event_id):
    """Keep the entries with a name and an integer value."""
    valid = {}
    for name, value in event_id.items():
        try:
            valid[str(name)] = int(value)
        except (TypeError, ValueError):
            continue
    return {name: value for name, value in valid.items() if name}


class _ListEditor(QWidget):
    """A list of renamable items with Add and Remove buttons."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(title))
        self.list = QListWidget()
        layout.addWidget(self.list)
        buttons = QHBoxLayout()
        self.add_bt = QPushButton("Add")
        self.remove_bt = QPushButton("Remove")
        buttons.addWidget(self.add_bt)
        buttons.addWidget(self.remove_bt)
        layout.addLayout(buttons)

    def add_item(self, text):
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self.list.addItem(item)
        return item


class ConditionsDialog(QDialog):
    """Edit the event IDs and conditions of recording selections.

    The changes are stored in the pipeline config when the dialog is accepted.
    """

    def __init__(self, ct, parent=None):
        super().__init__(parent)
        self.ct = ct
        self.setWindowTitle("Events and conditions")
        self.sets = deepcopy(ct.get("conditions"))
        self.recordings = [
            ct.recording_path(name)
            for datatype in ct.raw_types
            for name in ct.get_datatype_items(datatype)
        ]
        self.dataset_event_ids = {
            recording.basename: read_event_id(recording)
            for recording in self.recordings
        }
        self.current_set = None
        self.current_condition = None
        self.tags = []

        layout = QVBoxLayout(self)
        main_layout = QHBoxLayout()
        layout.addLayout(main_layout)
        self.set_editor = _ListEditor("Recording selections")
        self.set_editor.setToolTip(
            "Define event IDs and conditions for each selection of recordings."
        )
        self.set_editor.add_bt.clicked.connect(self._add_set)
        self.set_editor.remove_bt.clicked.connect(self._remove_set)
        self.set_editor.list.currentRowChanged.connect(self._show_set)
        self.set_editor.list.itemChanged.connect(self._rename_set)
        main_layout.addWidget(self.set_editor)
        self.editor_layout = QVBoxLayout()
        main_layout.addLayout(self.editor_layout, stretch=1)
        self.editor = None

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for condition_set in self.sets:
            self.set_editor.add_item(condition_set["name"])
        # Shows the first set's editor
        self.set_editor.list.setCurrentRow(0)

    def _add_set(self):
        self.sets.append(_new_set(len(self.sets) + 1))
        self.set_editor.add_item(self.sets[-1]["name"])
        self.set_editor.list.setCurrentRow(len(self.sets) - 1)

    def _remove_set(self):
        row = self.set_editor.list.currentRow()
        if row < 0:
            return
        del self.sets[row]
        self.set_editor.list.takeItem(row)

    def _rename_set(self, item):
        row = self.set_editor.list.row(item)
        self.sets[row]["name"] = item.text()

    def _show_set(self, row):
        """Show the editor of a condition set."""
        if self.editor is not None:
            self.editor_layout.removeWidget(self.editor)
            self.editor.deleteLater()
            self.editor = None
        self.current_set = self.sets[row] if 0 <= row < len(self.sets) else None
        if self.current_set is None:
            return
        self.editor = QWidget()
        layout = QVBoxLayout(self.editor)
        layout.setContentsMargins(0, 0, 0, 0)

        selection_box = QGroupBox("Recordings")
        selection_layout = QVBoxLayout(selection_box)
        selection_widget = RecordingSelectionWidget(
            self.recordings, self.current_set["recordings"]
        )
        selection_layout.addWidget(selection_widget)
        layout.addWidget(selection_box)
        # The conditions get the remaining space.
        for box in (selection_box, events_box := QGroupBox("Event IDs")):
            box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

        events_layout = QVBoxLayout(events_box)
        self.events_label = QLabel()
        self.events_label.setWordWrap(True)
        events_layout.addWidget(self.events_label)
        events_layout.addWidget(
            QLabel("Event IDs (name, value) for recordings without trial types:")
        )
        event_id_widget = EditDict(self.current_set["event_id"])
        event_id_widget.setToolTip(
            "Event IDs for recordings without trial types in their events.tsv, "
            'e.g. for events found with mne.find_events. Use "/" for nested '
            'names like "auditory/left".'
        )
        event_id_widget.dataChanged.connect(self._update_tags)
        event_id_widget.setMaximumHeight(160)
        events_layout.addWidget(event_id_widget)
        layout.addWidget(events_box)

        conditions_box = QGroupBox("Conditions")
        conditions_layout = QHBoxLayout(conditions_box)
        self.condition_editor = _ListEditor("Names")
        self.condition_editor.add_bt.clicked.connect(self._add_condition)
        self.condition_editor.remove_bt.clicked.connect(self._remove_condition)
        self.condition_editor.list.currentTextChanged.connect(self._show_condition)
        self.condition_editor.list.itemChanged.connect(self._rename_condition)
        conditions_layout.addWidget(self.condition_editor)
        condition_layout = QVBoxLayout()
        condition_layout.addWidget(QLabel("Events or tags"))
        self.events_list = CheckList(self.tags, [], ui_buttons=False)
        self.events_list.setToolTip(
            "Trials of all checked events or tags belong to the condition."
        )
        condition_layout.addWidget(self.events_list)
        for widget in (self.condition_editor.list, self.events_list):
            widget.setMinimumHeight(180)
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Metadata query, e.g. response == 'left'")
        self.query_edit.textChanged.connect(self._query_changed)
        condition_layout.addWidget(self.query_edit)
        conditions_layout.addLayout(condition_layout, stretch=1)
        layout.addWidget(conditions_box, stretch=2)
        self.editor_layout.addWidget(self.editor)

        self.condition_names = list(self.current_set["conditions"])
        for name in self.condition_names:
            self.condition_editor.add_item(name)
        selection_widget.selectionChanged.connect(self._update_tags)
        self._update_tags()
        self.condition_editor.list.setCurrentRow(0)
        self._show_condition(self.condition_editor.list.currentItem())

    def _matching_recordings(self):
        selection = RecordingSelection.from_dict(self.current_set["recordings"])
        try:
            return selection.filter(self.recordings)
        except re.error:
            # The selection widget shows the invalid expression.
            return []

    def _update_tags(self, *_args):
        """Show the event IDs of the selected recordings and their tags."""
        if self.current_set is None:
            return
        matching = self._matching_recordings()
        event_id = {}
        without = []
        for recording in matching:
            dataset_ids = self.dataset_event_ids.get(recording.basename, {})
            event_id.update(dataset_ids)
            if not dataset_ids:
                without.append(recording.basename)
        event_id.update(_valid_event_id(self.current_set["event_id"]))
        text = f"In the dataset: {', '.join(sorted(event_id)) or 'none'}."
        if without:
            text += (
                f" {len(without)} of {len(matching)} recordings have no trial "
                "types, add event IDs for them below."
            )
        self.events_label.setText(text)
        self.tags[:] = event_tags(event_id)
        self.events_list.content_changed()

    def _add_condition(self):
        conditions = self.current_set["conditions"]
        name = f"condition {len(conditions) + 1}"
        while name in conditions:
            name += "+"
        conditions[name] = {"events": [], "query": ""}
        self.condition_names.append(name)
        item = self.condition_editor.add_item(name)
        self.condition_editor.list.setCurrentItem(item)

    def _remove_condition(self):
        row = self.condition_editor.list.currentRow()
        if row < 0:
            return
        name = self.condition_names.pop(row)
        del self.current_set["conditions"][name]
        self.condition_editor.list.takeItem(row)

    def _rename_condition(self, item):
        row = self.condition_editor.list.row(item)
        old, new = self.condition_names[row], item.text()
        conditions = self.current_set["conditions"]
        if new == old:
            return
        if not new or new in conditions:
            # Names identify conditions, so they have to be unique.
            item.setText(old)
            return
        self.current_set["conditions"] = {
            new if name == old else name: condition
            for name, condition in conditions.items()
        }
        self.condition_names[row] = new
        self._show_condition(new)

    def _show_condition(self, item):
        if isinstance(item, QListWidgetItem):
            item = item.text()
        condition = self.current_set["conditions"].get(item) if item else None
        self.current_condition = condition
        self.events_list.setEnabled(condition is not None)
        self.query_edit.setEnabled(condition is not None)
        if condition is None:
            self.events_list.replace_checked([])
            self.query_edit.clear()
            return
        self.events_list.replace_checked(condition.setdefault("events", []))
        self.query_edit.setText(condition.get("query", ""))

    def _query_changed(self, text):
        if self.current_condition is not None:
            self.current_condition["query"] = text

    def accept(self):
        for condition_set in self.sets:
            condition_set["event_id"] = _valid_event_id(condition_set["event_id"])
        self.ct.set("conditions", self.sets)
        self.ct.refresh_input_outputs()
        super().accept()
