"""Parameter GUI selecting conditions of the pipeline."""

import re
from typing import Any

from qtpy.QtCore import Qt
from qtpy.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from mne_nodes.backend.conditions import condition_entry, condition_names, split_entry
from mne_nodes.backend.controller import Controller
from mne_nodes.backend.run_levels import GROUP_LEVELS
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog
from mne_nodes.gui.widgets.tree_widgets import TreeWidget

from .checklist_gui import CheckListGui
from .param import show_preview
from .utils import convert_list_to_string

# The branch of selected conditions that can't be selected any more
UNAVAILABLE = "Not available"


def _matching(condition_set, recordings) -> int:
    """Return the number of recordings a condition set applies to."""
    try:
        return sum(condition_set.recordings.matches(r) for r in recordings)
    except re.error:
        # The conditions dialog shows the invalid expression.
        return 0


def _describe(condition) -> str:
    """Describe the trials of a condition, e.g. for a tooltip."""
    text = ", ".join(condition.events) or "all trials"
    if condition.query:
        text += f" where {condition.query}"
    return text


class ConditionGui(CheckListGui):
    """Select conditions defined in **BIDS > Events and conditions**.

    The value is a list of conditions, each of one condition set, see
    ``condition_entry``. Plain condition names of earlier versions select a
    condition in every set defining it. Without a selection, all trials are
    used. After nodes selecting conditions, only those can be selected.

    A node of groups selects conditions by name, which pairs those of the
    condition sets of its members.
    """

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("options", [])
        super().__init__(**kwargs)
        # Returns the conditions passed on by the nodes before, see
        # FunctionNode.available_conditions.
        self.available_conditions = None
        # The entries checked in the open dialog, and those it started with
        self._checked = []
        self._initial = []

    def _available(self):
        """Return the conditions of the inputs, None if they aren't per condition."""
        if self.available_conditions is None:
            return None
        return self.available_conditions()

    def _of_groups(self) -> bool:
        """Whether the node runs for groups, whose members pair conditions by name."""
        meta = self.data.get_function_meta(self.function_name)
        return meta.get("target") in GROUP_LEVELS

    def _set_names(self):
        return {condition_set.name for condition_set in self.data.condition_sets()}

    def _display(self, entry, set_names) -> str:
        """Return an entry as shown to the user, e.g. ``target (Auditory)``."""
        set_name, name = split_entry(entry, set_names)
        return name if set_name is None else f"{name} ({set_name})"

    def _set_widget_value(self, value):
        if value is not None:
            self.cached_value = value
        if isinstance(self.data, Controller) and value:
            set_names = self._set_names()
            value = [self._display(entry, set_names) for entry in value]
        show_preview(
            self.value_label,
            convert_list_to_string(value, self.unit, self.value_string_length),
        )

    def _expanded(self, entries):
        """Return the entries with plain names replaced by those of every set."""
        sets = self.data.condition_sets()
        set_names = {condition_set.name for condition_set in sets}
        expanded = []
        for entry in entries:
            set_name, name = split_entry(entry, set_names)
            defining = [s for s in sets if name in s.conditions]
            if set_name is None and defining:
                expanded += [condition_entry(s.name, name) for s in defining]
            else:
                expanded.append(entry)
        return list(dict.fromkeys(expanded))

    def _condition_tree(self):
        """Return the conditions by condition set, with tooltips.

        Sets applying to none of the selected recordings are dimmed. Selected
        conditions that can't be selected any more are listed last, so that
        they can be unchecked.
        """
        available = self._available()
        sets = self.data.condition_sets()
        if self._of_groups():
            tree, tooltips, dimmed = self._group_tree(sets, available)
        else:
            tree, tooltips, dimmed = self._set_tree(sets, available)
        set_names = {condition_set.name for condition_set in sets}
        missing = [entry for entry in self._checked if entry not in tooltips]
        if missing:
            tree[UNAVAILABLE] = {
                self._display(entry, set_names): entry for entry in missing
            }
            for entry in missing:
                tooltips[entry] = (
                    "Not defined in a condition set, or not selected by the nodes "
                    "before this one."
                )
        return tree, tooltips, dimmed

    def _group_tree(self, sets, available):
        """Return the conditions by name with the number of group members having
        them, of the selected groups."""
        members = {
            recording.basename: recording
            for recordings in self.data.selected_groups().values()
            for recording in recordings
        }
        counts = self.data.condition_counts(list(members.values()))
        branch, tooltips, dimmed = {}, {}, set()
        label = "Conditions of the group members"
        for name in condition_names(sets):
            if available is not None and name not in available:
                continue
            shown = name
            if members:
                shown += f" ({counts.get(name, 0)} of {len(members)} group members)"
                if not counts.get(name):
                    dimmed.add((label, shown))
            branch[shown] = name
            tooltips[name] = "\n".join(
                f"{s.name or 'Condition set'}: {_describe(s.conditions[name])}"
                for s in sets
                if name in s.conditions
            )
        return ({label: branch} if branch else {}), tooltips, dimmed

    def _set_tree(self, sets, available):
        """Return the conditions by condition set, see ``_condition_tree``."""
        recordings = self.data.selected_recordings()
        tree, tooltips, dimmed = {}, {}, set()
        labels = [s.name or f"Condition set {n}" for n, s in enumerate(sets, 1)]
        for number, (condition_set, set_label) in enumerate(zip(sets, labels), 1):
            names = [
                name
                for name in condition_set.conditions
                if available is None or name in available
            ]
            if not names:
                continue
            label = set_label
            count = _matching(condition_set, recordings)
            if recordings:
                label += f" ({count} of {len(recordings)} selected recordings)"
            if label in tree:
                label += f" #{number}"
            if recordings and not count:
                dimmed.add((label,))
            tree[label] = {}
            for name in names:
                entry = condition_entry(condition_set.name, name)
                tree[label][name] = entry
                tooltips[entry] = _describe(condition_set.conditions[name])
                others = [
                    other_label
                    for other, other_label in zip(sets, labels)
                    if other is not condition_set and name in other.conditions
                ]
                if others:
                    tooltips[entry] += (
                        f"\nAlso defined in: {', '.join(others)}. A recording uses "
                        "the first checked set that applies to it."
                    )
        return tree, tooltips, dimmed

    def _start_editing(self):
        """Check the selected conditions per set in the open dialog."""
        if self._value is None:
            self._value = []
        if self._of_groups():
            set_names = self._set_names()
            names = (split_entry(entry, set_names)[1] for entry in self._value)
            self._checked = list(dict.fromkeys(names))
        else:
            self._checked = self._expanded(self._value)
        self._initial = list(self._checked)

    def _apply_checked(self):
        """Use the checked conditions, if they changed.

        Unchanged plain names of earlier versions are kept.
        """
        if sorted(self._checked) != sorted(self._initial):
            self._value = list(self._checked)

    def open_dialog(self):
        if self._value is None:
            self._value = []
        widget = QWidget()
        layout = QVBoxLayout(widget)
        if not isinstance(self.data, Controller):
            # The check list edits the value in place.
            options = list(self.options)
            options += [name for name in self._value if name not in options]
            layout.addWidget(CheckList(data=options, checked=self._value))
            finished = self._update_param
        else:
            hints = []
            if self._of_groups():
                hints.append(
                    "Conditions of the same name are paired across condition sets: "
                    "each group member uses the condition of its own set. Members "
                    "without a condition are left out of it, and each member needs "
                    "at least one of the conditions."
                )
            if self._available() is not None:
                hints.append(
                    "Only the conditions selected by the nodes before this one can "
                    "be selected. Without a selection, all of them are used."
                )
            for text in hints:
                hint = QLabel(text)
                hint.setWordWrap(True)
                layout.addWidget(hint)
            self._start_editing()
            data, tooltips, dimmed = self._condition_tree()
            tree = TreeWidget(
                data,
                headers=["Condition"],
                item_counts=False,
                checked=self._checked,
                tooltips=tooltips,
                dimmed=dimmed,
            )
            tree.view.setHeaderHidden(True)
            tree.view.expandAll()
            tree.setToolTip(
                "The conditions by condition set, with the number of selected "
                "recordings each set applies to. A condition checked in a set only "
                "applies to the recordings of that set."
            )
            layout.addWidget(tree)
            define_bt = QPushButton(icon("conditions"), "Define conditions…")
            define_bt.clicked.connect(lambda: self._define_conditions(tree))
            layout.addWidget(define_bt, alignment=Qt.AlignmentFlag.AlignLeft)

            def finished():
                self._apply_checked()
                self._update_param()

        # Without a parent in the node, the dialog is a separate window
        # instead of being drawn into the node graph.
        self._dialog = SimpleDialog(
            widget, title=f"Setting {self.alias}", window_title=self.alias
        )
        self._dialog.finished.connect(finished)
        self._dialog.open()

    def _define_conditions(self, tree):
        from mne_nodes.gui.dialogs.conditions_dialog import ConditionsDialog

        # Store the conditions checked so far, which follow renames and removals.
        self._apply_checked()
        self._save_to_data(self.name, self._value)
        dialog = ConditionsDialog(self.data, self._dialog)

        def update_tree():
            # Removed conditions were dropped from the selection, see
            # Controller.set_conditions.
            self.read_param()
            self._start_editing()
            data, tooltips, dimmed = self._condition_tree()
            model = tree.model
            model._data, model.tooltips, model.dimmed = data, tooltips, dimmed
            model._checked = self._checked
            model.rebuild_tree()
            tree.view.expandAll()

        dialog.accepted.connect(update_tree)
        dialog.open()
