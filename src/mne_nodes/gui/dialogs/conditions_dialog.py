"""Dialog editing the event IDs and conditions of condition sets."""

import re
from copy import deepcopy

from qtpy.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.conditions import event_tags
from mne_nodes.backend.events import discover_recording_event_ids
from mne_nodes.backend.exception_handling import ExceptionTuple
from mne_nodes.backend.recording_selection import RecordingSelection
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.run_dialogs import WorkerDialog
from mne_nodes.gui.dialogs.user_interaction import get_user_input
from mne_nodes.gui.widgets.dict_widgets import EditDict
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.recording_selection_widget import RecordingSelectionWidget


def _valid_event_id(event_id):
    """Keep the entries with a name and an integer value."""
    valid = {}
    for name, value in event_id.items():
        try:
            valid[str(name)] = int(value)
        except (TypeError, ValueError):
            continue
    return {name: value for name, value in valid.items() if name}


class _ChoiceBar(QWidget):
    """A combo box choosing an item, with buttons to add, rename and remove."""

    def __init__(self, label, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(label))
        self.combo = QComboBox()
        layout.addWidget(self.combo, stretch=1)
        self.add_bt = QPushButton("Add")
        self.rename_bt = QPushButton("Rename...")
        self.remove_bt = QPushButton("Remove")
        for button in (self.add_bt, self.rename_bt, self.remove_bt):
            layout.addWidget(button)

    def set_items(self, names, index):
        """Show the item names and choose the one at ``index``."""
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems(names)
        self.combo.setCurrentIndex(index if names else -1)
        self.combo.blockSignals(False)
        self.rename_bt.setEnabled(bool(names))
        self.remove_bt.setEnabled(bool(names))


class ConditionsDialog(QDialog):
    """Edit the event IDs and conditions of condition sets.

    A condition set defines event IDs and conditions for a selection of
    recordings. The recordings' event IDs are read in a worker when the dialog
    is shown. Changes are stored in the pipeline config when it is accepted.
    """

    def __init__(self, ct, parent=None):
        super().__init__(parent)
        self.ct = ct
        self.setWindowTitle("Events and conditions")
        self.resize(700, 800)
        self.sets = deepcopy(ct.get("conditions"))
        self.recordings = []
        self.dataset_event_ids = {}
        self.current_set = None
        self.current_condition = None
        self.tags = []
        self._worker = None
        self._loaded = False

        layout = QVBoxLayout(self)
        self.status = QLabel("Reading the events of the recordings...")
        layout.addWidget(self.status)
        self.set_bar = _ChoiceBar("Condition set")
        self.set_bar.setToolTip(
            "A condition set defines event IDs and conditions for a selection "
            "of recordings."
        )
        self.set_bar.combo.currentIndexChanged.connect(self._show_set)
        self.set_bar.add_bt.clicked.connect(self._add_set)
        self.set_bar.rename_bt.clicked.connect(self._rename_set)
        self.set_bar.remove_bt.clicked.connect(self._remove_set)
        self.set_bar.setEnabled(False)
        layout.addWidget(self.set_bar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll, stretch=1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        layout.addWidget(self.buttons)

    def showEvent(self, event):
        super().showEvent(event)
        if self._worker is None and not self._loaded:
            # Reading many events.tsv files takes a while.
            self._worker = WorkerDialog(
                self,
                discover_recording_event_ids,
                controller=self.ct,
                return_exception=True,
                title="Events and conditions",
            )
            self._worker.thread_finished.connect(self._discovered)

    def _discovered(self, result):
        self._worker = None
        if isinstance(result, ExceptionTuple):
            self.status.setText("Reading the events failed.")
            ErrorDialog(result, parent=self).exec()
            return
        self._loaded = True
        self.recordings = [recording for recording, _ in result]
        self.dataset_event_ids = {
            recording.basename: event_id for recording, event_id in result
        }
        self.status.setText(
            "Define event IDs and conditions for selections of recordings. If a "
            "recording belongs to several condition sets, the first one defining "
            "a condition counts."
        )
        self.status.setWordWrap(True)
        self.set_bar.setEnabled(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)
        self._fill_sets(0)

    # Condition sets
    def _fill_sets(self, index):
        self.set_bar.set_items([s["name"] for s in self.sets], index)
        self._show_set(self.set_bar.combo.currentIndex())

    def _add_set(self):
        self.sets.append(
            {
                "name": f"Condition set {len(self.sets) + 1}",
                "recordings": {"entities": {}, "regex": ""},
                "event_id": {},
                "conditions": {},
            }
        )
        self._fill_sets(len(self.sets) - 1)

    def _rename_set(self):
        index = self.set_bar.combo.currentIndex()
        name = get_user_input("Name of the condition set:", parent=self)
        if name:
            self.sets[index]["name"] = name
            self.set_bar.combo.setItemText(index, name)

    def _remove_set(self):
        index = self.set_bar.combo.currentIndex()
        del self.sets[index]
        self._fill_sets(max(index - 1, 0))

    def _show_set(self, index):
        """Show the recordings, event IDs and conditions of a condition set."""
        self.current_set = self.sets[index] if 0 <= index < len(self.sets) else None
        if self.current_set is None:
            label = QLabel("Add a condition set to define conditions.")
            self.scroll.setWidget(label)
            return
        editor = QWidget()
        layout = QVBoxLayout(editor)

        recordings_box = QGroupBox("Recordings")
        recordings_layout = QVBoxLayout(recordings_box)
        selection_widget = RecordingSelectionWidget(
            self.recordings, self.current_set["recordings"]
        )
        recordings_layout.addWidget(selection_widget)
        layout.addWidget(recordings_box)

        events_box = QGroupBox("Event IDs")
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
        event_id_widget.setMaximumHeight(160)
        event_id_widget.dataChanged.connect(self._update_tags)
        events_layout.addWidget(event_id_widget)
        layout.addWidget(events_box)

        conditions_box = QGroupBox("Conditions")
        conditions_layout = QVBoxLayout(conditions_box)
        self.condition_bar = _ChoiceBar("Condition")
        self.condition_bar.combo.currentTextChanged.connect(self._show_condition)
        self.condition_bar.add_bt.clicked.connect(self._add_condition)
        self.condition_bar.rename_bt.clicked.connect(self._rename_condition)
        self.condition_bar.remove_bt.clicked.connect(self._remove_condition)
        conditions_layout.addWidget(self.condition_bar)
        form = QFormLayout()
        self.events_list = CheckList(self.tags, [], ui_buttons=False)
        self.events_list.setToolTip(
            "Trials of all checked events or tags belong to the condition. The "
            'tag "auditory" selects "auditory/left" and "auditory/right".'
        )
        self.events_list.setMinimumHeight(140)
        form.addRow("Events", self.events_list)
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("e.g. response == 'left'")
        self.query_edit.setToolTip("Only trials of epochs matching this query.")
        self.query_edit.textChanged.connect(self._query_changed)
        form.addRow("Metadata query", self.query_edit)
        conditions_layout.addLayout(form)
        layout.addWidget(conditions_box)
        layout.addStretch()
        self.scroll.setWidget(editor)

        selection_widget.selectionChanged.connect(self._update_tags)
        self._update_tags()
        self._fill_conditions(0)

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
        without = 0
        for recording in matching:
            dataset_ids = self.dataset_event_ids.get(recording.basename, {})
            event_id.update(dataset_ids)
            without += not dataset_ids
        text = f"In the dataset: {', '.join(sorted(event_id)) or 'none'}."
        if without:
            text += (
                f" {without} of {len(matching)} recordings have no trial types, "
                "add event IDs for them below."
            )
        self.events_label.setText(text)
        event_id.update(_valid_event_id(self.current_set["event_id"]))
        self.tags[:] = event_tags(event_id)
        self.events_list.content_changed()

    # Conditions of the current set
    def _fill_conditions(self, index):
        self.condition_bar.set_items([*self.current_set["conditions"]], index)
        self._show_condition(self.condition_bar.combo.currentText())

    def _condition_name(self):
        """Ask for a new, unique condition name."""
        name = get_user_input("Name of the condition:", parent=self) or ""
        if name in self.current_set["conditions"]:
            self.status.setText(f"A condition named {name!r} exists already.")
            return ""
        return name

    def _add_condition(self):
        conditions = self.current_set["conditions"]
        name = self._condition_name()
        if not name:
            return
        conditions[name] = {"events": [], "query": ""}
        self._fill_conditions(len(conditions) - 1)

    def _rename_condition(self):
        old = self.condition_bar.combo.currentText()
        new = self._condition_name()
        if not new:
            return
        # Keep the order of the conditions.
        self.current_set["conditions"] = {
            new if name == old else name: condition
            for name, condition in self.current_set["conditions"].items()
        }
        self._fill_conditions(self.condition_bar.combo.currentIndex())

    def _remove_condition(self):
        index = self.condition_bar.combo.currentIndex()
        del self.current_set["conditions"][self.condition_bar.combo.currentText()]
        self._fill_conditions(max(index - 1, 0))

    def _show_condition(self, name):
        condition = self.current_set["conditions"].get(name) if name else None
        self.current_condition = condition
        self.events_list.setEnabled(condition is not None)
        self.query_edit.setEnabled(condition is not None)
        self.query_edit.blockSignals(True)
        if condition is None:
            self.events_list.replace_checked([])
            self.query_edit.clear()
        else:
            self.events_list.replace_checked(condition.setdefault("events", []))
            self.query_edit.setText(condition.get("query", ""))
        self.query_edit.blockSignals(False)

    def _query_changed(self, text):
        if self.current_condition is not None:
            self.current_condition["query"] = text

    def accept(self):
        for condition_set in self.sets:
            condition_set["event_id"] = _valid_event_id(condition_set["event_id"])
        self.ct.set("conditions", self.sets)
        self.ct.refresh_input_outputs()
        super().accept()
