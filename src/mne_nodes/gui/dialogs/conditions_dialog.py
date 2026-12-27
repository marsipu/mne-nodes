"""Dialog editing the event IDs and conditions of condition sets."""

import re
from copy import deepcopy

import pandas as pd
from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.conditions import SET_SEPARATOR, condition_entry, event_tags
from mne_nodes.backend.events import (
    changed_event_id,
    discover_recording_event_ids,
    event_id_changes,
)
from mne_nodes.backend.exception_handling import ExceptionTuple
from mne_nodes.backend.recording_selection import RecordingSelection
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import get_user_input
from mne_nodes.gui.gui_utils import add_close_button
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.dict_widgets import EditDict
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.pandas_widgets import SimplePandasTable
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
        self.add_bt = QPushButton(icon("add"), "Add")
        self.rename_bt = QPushButton(icon("rename"), "Rename...")
        self.remove_bt = QPushButton(icon("delete"), "Remove")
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


class EventsDialog(QDialog):
    """Show the events of recordings by value, with their names and numbers.

    Parameters
    ----------
    counts : dict
        The event counts by value and trial type per recording file name, see
        ``read_event_counts``.
    event_id : dict
        The event IDs of the condition set, to which unnamed values can be
        added.
    parent : QWidget | None
        The parent widget.
    """

    def __init__(self, counts, event_id, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Events")
        self.resize(600, 450)
        self.event_id = event_id
        self.rows = {}
        for name, recording_counts in counts.items():
            for (value, trial_type), n_events in recording_counts.items():
                row = self.rows.setdefault(
                    value, {"names": set(), "events": 0, "recordings": set()}
                )
                if trial_type != "n/a":
                    row["names"].add(trial_type)
                row["events"] += n_events
                row["recordings"].add(name)
        layout = QVBoxLayout(self)
        without = sum(not recording_counts for recording_counts in counts.values())
        text = f"Events in the events.tsv of {len(counts)} selected recordings."
        if without:
            text += (
                f" {without} of them have no events.tsv: find their events "
                "with a node, e.g. find_events, and name their values in the event "
                "IDs of the condition set."
            )
        label = QLabel(text)
        label.setWordWrap(True)
        layout.addWidget(label)

        events = pd.DataFrame(
            [
                [
                    # Numbers sort numerically.
                    int(value) if value.lstrip("-").isdigit() else value,
                    ", ".join(sorted(row["names"])) or "(no name)",
                    row["events"],
                    len(row["recordings"]),
                ]
                for value, row in self.rows.items()
            ],
            columns=["Value", "Names", "Events", "Recordings"],
        )
        table = SimplePandasTable(events, parent=self)
        table.view.verticalHeader().hide()
        table.view.setSortingEnabled(True)
        table.view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        table.view.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)

        buttons = QHBoxLayout()
        name_bt = QPushButton(icon("add"), "Add unnamed values to the event IDs")
        name_bt.setToolTip(
            'Add values without a name as "event/<value>" to the event IDs of '
            "the condition set, which you can rename there."
        )
        name_bt.setEnabled(bool(self._unnamed_values()))
        name_bt.clicked.connect(self._add_unnamed)
        name_bt.clicked.connect(lambda: name_bt.setEnabled(False))
        buttons.addWidget(name_bt)
        buttons.addStretch()
        add_close_button(self, buttons)
        layout.addLayout(buttons)

    def _unnamed_values(self):
        named = {str(value) for value in self.event_id.values()}
        return [
            value
            for value, row in self.rows.items()
            if not row["names"] and value.lstrip("-").isdigit() and value not in named
        ]

    def _add_unnamed(self):
        for value in self._unnamed_values():
            self.event_id[f"event/{value}"] = int(value)


class EventConditionsDialog(BaseDialog):
    """Choose events or tags that become a condition each.

    Parameters
    ----------
    tags : list of str
        The events and tags to choose from.
    parent : QWidget | None
        The parent widget.
    """

    close_button = False

    def __init__(self, tags, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add conditions from events")
        self.checked = []
        layout = QVBoxLayout(self)
        label = QLabel("Each checked event or tag becomes a condition of that name.")
        label.setWordWrap(True)
        layout.addWidget(label)
        self.tag_list = CheckList(tags, self.checked, ui_button_pos="bottom")
        layout.addWidget(self.tag_list)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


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
        # The new names of renamed conditions by old name
        self.renamed = {}
        # The sets with their names and conditions when the dialog opened, and
        # the current names of their renamed conditions by original name, to
        # update what nodes select. The sets are kept, so that ids stay unique.
        self._original = [
            (s, s.get("name", ""), list(s.get("conditions", {}))) for s in self.sets
        ]
        self._renamed_in_set = {}
        self.recordings = []
        self.dataset_event_ids = {}
        self.event_counts = {}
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
            self._worker = BackgroundTask(
                self,
                discover_recording_event_ids,
                controller=self.ct,
                title="Events and conditions",
                dialog=True,
            )
            self._worker.finished.connect(self._discovered)

    def _discovered(self, result):
        self._worker = None
        if isinstance(result, ExceptionTuple):
            self.status.setText("Reading the events failed.")
            ErrorDialog(result, parent=self).exec()
            return
        self._loaded = True
        self.recordings = [recording for recording, _, _ in result]
        self.dataset_event_ids = {
            recording.basename: event_id for recording, event_id, _ in result
        }
        self.event_counts = {
            recording.basename: counts for recording, _, counts in result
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
        names = {condition_set.get("name") for condition_set in self.sets}
        number = len(self.sets) + 1
        while f"Condition set {number}" in names:
            number += 1
        self.sets.append(
            {
                "name": f"Condition set {number}",
                "recordings": {"mode": "entities"},
                "event_id": {},
                "conditions": {},
            }
        )
        self._fill_sets(len(self.sets) - 1)

    def _rename_set(self):
        index = self.set_bar.combo.currentIndex()
        name = get_user_input("Name of the condition set:", parent=self)
        if not name or name == self.sets[index].get("name"):
            return
        # Nodes select conditions of a set by its name, see condition_entry.
        if SET_SEPARATOR in name:
            self.status.setText(f"Set names can't contain {SET_SEPARATOR!r}.")
        elif any(condition_set.get("name") == name for condition_set in self.sets):
            self.status.setText(f"A condition set named {name!r} exists already.")
        else:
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
        summary_layout = QHBoxLayout()
        self.events_label = QLabel()
        self.events_label.setWordWrap(True)
        summary_layout.addWidget(self.events_label, stretch=1)
        show_events_bt = QPushButton(icon("events"), "Show events...")
        show_events_bt.setToolTip(
            "Show the events of the selected recordings with their values, names "
            "and numbers."
        )
        show_events_bt.clicked.connect(self._show_events)
        summary_layout.addWidget(show_events_bt)
        events_layout.addLayout(summary_layout)
        self.dataset_ids = {}
        self.event_ids = {}
        self.hidden_event_ids = {}
        self.event_id_widget = EditDict(self.event_ids)
        self.event_id_widget.setToolTip(
            "The event IDs (name, value) of the trial types in the events.tsv of "
            "the selected recordings come first, with the changes of this "
            "condition set. Add event IDs below them for recordings without "
            'trial types, e.g. for events found with mne.find_events. Use "/" '
            'for nested names like "auditory/left".'
        )
        self.event_id_widget.setMaximumHeight(240)
        self.event_id_widget.dataChanged.connect(self._event_ids_edited)
        events_layout.addWidget(self.event_id_widget)
        change_layout = QHBoxLayout()
        self.change_dataset_check = QCheckBox(
            "Change event IDs of the dataset (not recommended)"
        )
        self.change_dataset_check.setToolTip(
            "Rename events of the dataset or change their values. The changes "
            "only apply when mne-nodes loads the recordings. The dataset stays "
            "unchanged, so other tools and pipelines still see the original "
            "event IDs."
        )
        self.change_dataset_check.toggled.connect(self._lock_dataset_ids)
        change_layout.addWidget(self.change_dataset_check, stretch=1)
        self.restore_bt = QPushButton(icon("reset"), "Restore")
        self.restore_bt.setToolTip("Restore the event IDs of the dataset.")
        self.restore_bt.clicked.connect(self._restore_dataset_ids)
        change_layout.addWidget(self.restore_bt)
        events_layout.addLayout(change_layout)
        layout.addWidget(events_box)

        conditions_box = QGroupBox("Conditions")
        conditions_layout = QVBoxLayout(conditions_box)
        self.condition_bar = _ChoiceBar("Condition")
        self.condition_bar.combo.currentTextChanged.connect(self._show_condition)
        self.condition_bar.add_bt.clicked.connect(self._add_condition)
        self.condition_bar.rename_bt.clicked.connect(self._rename_condition)
        self.condition_bar.remove_bt.clicked.connect(self._remove_condition)
        conditions_layout.addWidget(self.condition_bar)
        self.from_events_bt = QPushButton(icon("events"), "Add from events...")
        self.from_events_bt.setToolTip(
            "Use events as conditions with the same name, without further settings"
        )
        self.from_events_bt.clicked.connect(self._choose_event_conditions)
        conditions_layout.addWidget(
            self.from_events_bt, alignment=Qt.AlignmentFlag.AlignLeft
        )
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

        selection_widget.selectionChanged.connect(self._update_dataset_ids)
        # Unlocked if changed, to see and restore the changes.
        self.change_dataset_check.setChecked(
            bool(self.current_set.get("event_id_changes"))
        )
        self._update_dataset_ids()
        self._fill_conditions(0)

    def _matching_recordings(self):
        selection = RecordingSelection.from_dict(self.current_set["recordings"])
        try:
            return selection.filter(self.recordings)
        except re.error:
            # The selection widget shows the invalid expression.
            return []

    def _update_dataset_ids(self, *_args):
        """Show the event IDs of the selected recordings with their changes."""
        if self.current_set is None:
            return
        matching = self._matching_recordings()
        self.dataset_ids = {}
        without = 0
        for recording in matching:
            dataset_ids = self.dataset_event_ids.get(recording.basename, {})
            self.dataset_ids.update(dataset_ids)
            without += not dataset_ids
        text = f"{len(self.dataset_ids)} event names in the dataset."
        if without:
            text += (
                f" {without} of {len(matching)} recordings have no trial types, "
                "add event IDs for them. Without them, the event markers "
                "stored in the raw files are used when loading them, if any."
            )
        self.events_label.setText(text)
        self._fill_event_ids()

    def _fill_event_ids(self):
        """Show the dataset's changed event IDs first, then those of the set."""
        changes = self.current_set.get("event_id_changes", {})
        shown, _ = changed_event_id(self.dataset_ids, changes)
        self.event_ids.clear()
        self.event_ids.update(shown)
        # Those named like an event of the dataset are kept, but not shown.
        self.hidden_event_ids = {
            name: value
            for name, value in self.current_set["event_id"].items()
            if name in shown
        }
        for name, value in self.current_set["event_id"].items():
            self.event_ids.setdefault(name, value)
        self.event_id_widget.content_changed()
        self._lock_dataset_ids(self.change_dataset_check.isChecked())
        self._update_tags()

    def _lock_dataset_ids(self, unlocked):
        self.event_id_widget.set_fixed_rows(len(self.dataset_ids), editable=unlocked)
        self.restore_bt.setEnabled(unlocked)

    def _event_ids_edited(self, *_args):
        """Store the changes of the dataset's event IDs and those of the set."""
        items = list(self.event_ids.items())
        n_dataset = len(self.dataset_ids)
        # Incomplete entries of the dataset keep their original name or value.
        edited = []
        for (name, value), (new_name, new_value) in zip(
            self.dataset_ids.items(), items[:n_dataset], strict=True
        ):
            new_name = str(new_name) if new_name not in (None, "") else name
            try:
                edited.append((new_name, int(new_value)))
            except (TypeError, ValueError):
                edited.append((new_name, value))
        # The original name of a cleared one can be taken by another event.
        if len(dict(edited)) == len(edited):
            if edited != items[:n_dataset]:
                self.event_ids.clear()
                self.event_ids.update(edited)
                self.event_ids.update(items[n_dataset:])
                self.event_id_widget.content_changed()
            # Changes of events of recordings not selected now are kept.
            changes = {
                name: change
                for name, change in self.current_set.get("event_id_changes", {}).items()
                if name not in self.dataset_ids
            }
            changes |= event_id_changes(self.dataset_ids, dict(edited))
            if changes:
                self.current_set["event_id_changes"] = changes
            else:
                self.current_set.pop("event_id_changes", None)
        self.current_set["event_id"] = self.hidden_event_ids | dict(items[n_dataset:])
        self._update_tags()

    def _restore_dataset_ids(self):
        self.current_set.pop("event_id_changes", None)
        self._update_dataset_ids()

    def _update_tags(self, *_args):
        self.tags[:] = event_tags(_valid_event_id(self.event_ids))
        self.events_list.content_changed()
        self._update_from_events()

    def _show_events(self):
        matching = self._matching_recordings()
        counts = {r.basename: self.event_counts.get(r.basename, {}) for r in matching}
        dialog = EventsDialog(counts, self.current_set["event_id"], self)
        dialog.finished.connect(self._fill_event_ids)
        dialog.open()

    # Conditions of the current set
    def _fill_conditions(self, index):
        self.condition_bar.set_items([*self.current_set["conditions"]], index)
        self._update_from_events()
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

    def _unused_tags(self):
        """Return the events and tags that no condition is named after."""
        return [t for t in self.tags if t not in self.current_set["conditions"]]

    def _update_from_events(self):
        self.from_events_bt.setEnabled(bool(self._unused_tags()))

    def _choose_event_conditions(self):
        dialog = EventConditionsDialog(self._unused_tags(), self)
        dialog.accepted.connect(lambda: self.add_event_conditions(dialog.checked))
        dialog.open()

    def add_event_conditions(self, tags):
        """Add a condition selecting only this event or tag for each of ``tags``."""
        conditions = self.current_set["conditions"]
        new = [tag for tag in self._unused_tags() if tag in tags]
        if not new:
            return
        conditions.update({tag: {"events": [tag], "query": ""} for tag in new})
        self._fill_conditions(len(conditions) - len(new))

    def _rename_condition(self):
        old = self.condition_bar.combo.currentText()
        new = self._condition_name()
        if not new:
            return
        self.renamed = {
            key: new if value == old else value for key, value in self.renamed.items()
        }
        self.renamed[old] = new
        renamed = self._renamed_in_set.setdefault(id(self.current_set), {})
        original = next((key for key, value in renamed.items() if value == old), old)
        renamed[original] = new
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

    def _renamed_entries(self):
        """Return the new entries of renamed sets and conditions by old entry."""
        renamed = dict(self.renamed)
        for condition_set, old_set, old_conditions in self._original:
            if not any(condition_set is current for current in self.sets):
                continue
            new_names = self._renamed_in_set.get(id(condition_set), {})
            for old in old_conditions:
                new = new_names.get(old, old)
                if new in condition_set["conditions"]:
                    old_entry = condition_entry(old_set, old)
                    new_entry = condition_entry(condition_set.get("name", ""), new)
                    renamed[old_entry] = new_entry
        return renamed

    def accept(self):
        try:
            for condition_set in self.sets:
                RecordingSelection.from_dict(condition_set.get("recordings")).validate()
        except re.error as error:
            QMessageBox.warning(self, "Invalid recording selection", str(error))
            return
        for condition_set in self.sets:
            condition_set["event_id"] = _valid_event_id(condition_set["event_id"])
        self.ct.set_conditions(self.sets, self._renamed_entries())
        super().accept()
