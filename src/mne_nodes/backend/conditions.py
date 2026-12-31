"""Conditions, the selections of trials shared by the whole pipeline.

Recordings of one dataset can have different events, so conditions are defined
in condition sets, each for a selection of recordings. A set can also give
event IDs to recordings without trial types in their events.tsv, e.g. for
events found with ``mne.find_events``, and change the names or values of the
event IDs in the events.tsv of the others, only for mne-nodes. The pipeline
config stores them as::

    "conditions": [
        {
            "name": "Auditory task",
            "recordings": {"entities": {"task": ["auditory"]}, "regex": ""},
            "event_id": {},
            "event_id_changes": {
                "Auditory/Left": {"name": "auditory/left", "value": 1},
            },
            "conditions": {
                "left": {"events": ["auditory/left"], "query": ""},
            },
        }
    ]

A condition selects the trials of all its events, using the tags of
hierarchical event names like ``"auditory/left"``, and those matching its
metadata query. For a recording, the first matching set defining a condition
name, event IDs or event-ID changes counts, so one condition name can stand for
different events in different recordings.
"""

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from mne_bids import BIDSPath

from mne_nodes.backend.bids_mapping import bids_label
from mne_nodes.backend.current_call import condition_call
from mne_nodes.backend.group_data import GroupData, GroupsData
from mne_nodes.backend.plot_collection import call_plotting, plot_labels
from mne_nodes.backend.recording_selection import RecordingSelection
from mne_nodes.logger import logger

# The condition of all trials, if a node selects no conditions
ALL_TRIALS = "all"


@dataclass
class Condition:
    """A selection of trials by event names or tags and a metadata query."""

    name: str
    events: list[str] = field(default_factory=list)
    query: str = ""

    def select(self, data):
        """Return the trials of epochs-like data belonging to this condition."""
        if self.events:
            data = data[self.events]
        if self.query:
            data = data[self.query]
        return data


@dataclass
class ConditionSet:
    """Event IDs and conditions of a selection of recordings."""

    name: str = ""
    recordings: RecordingSelection = field(default_factory=RecordingSelection)
    event_id: dict[str, int] = field(default_factory=dict)
    conditions: dict[str, Condition] = field(default_factory=dict)
    event_id_changes: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ConditionSet":
        """Create a condition set from its stored form."""
        conditions = {
            name: Condition(name, list(c.get("events", [])), c.get("query", ""))
            for name, c in data.get("conditions", {}).items()
        }
        return cls(
            data.get("name", ""),
            RecordingSelection.from_dict(data.get("recordings")),
            dict(data.get("event_id", {})),
            conditions,
            dict(data.get("event_id_changes", {})),
        )


def condition_sets(config: list[dict[str, Any]] | None) -> list[ConditionSet]:
    """Return the condition sets of a pipeline config."""
    return [ConditionSet.from_dict(data) for data in config or []]


def recording_event_id(sets: list[ConditionSet], recording: BIDSPath) -> dict[str, int]:
    """Return the event IDs a condition set gives to a recording, if any."""
    for condition_set in sets:
        if condition_set.event_id and condition_set.recordings.matches(recording):
            return dict(condition_set.event_id)
    return {}


def recording_event_id_changes(
    sets: list[ConditionSet], recording: BIDSPath
) -> dict[str, dict]:
    """Return the changes a condition set makes to the event IDs of a recording's
    events.tsv, see ``changed_event_id``."""
    for condition_set in sets:
        if condition_set.event_id_changes and condition_set.recordings.matches(
            recording
        ):
            return dict(condition_set.event_id_changes)
    return {}


def recording_conditions(
    sets: list[ConditionSet], recording: BIDSPath
) -> dict[str, Condition]:
    """Return the conditions of a recording by name."""
    conditions = {}
    for condition_set in sets:
        if condition_set.recordings.matches(recording):
            for name, condition in condition_set.conditions.items():
                conditions.setdefault(name, condition)
    return conditions


def condition_names(sets: list[ConditionSet]) -> list[str]:
    """Return the names of all conditions of the pipeline."""
    names = (name for condition_set in sets for name in condition_set.conditions)
    return list(dict.fromkeys(names))


# Separates the condition set from the condition in a node's selection
SET_SEPARATOR = "::"


def condition_entry(set_name: str, condition: str) -> str:
    """Return the entry selecting a condition of one condition set in a node.

    E.g. ``"Auditory task::target"``. A plain condition name, as stored by
    earlier versions, selects the condition in every set defining it.
    """
    return f"{set_name}{SET_SEPARATOR}{condition}"


def split_entry(entry: str, set_names) -> tuple[str | None, str]:
    """Return the condition set and condition of a node's selection entry.

    The set is None for a plain condition name, also if the named set doesn't
    exist.
    """
    set_name, separator, condition = entry.partition(SET_SEPARATOR)
    if separator and set_name in set_names:
        return set_name, condition
    return None, entry


def selection_entries(sets: list[ConditionSet]) -> set[str]:
    """Return the entries nodes can select: conditions per set and by name."""
    entries = set(condition_names(sets))
    for condition_set in sets:
        for name in condition_set.conditions:
            entries.add(condition_entry(condition_set.name, name))
    return entries


def select_conditions(
    sets: list[ConditionSet], recording: BIDSPath, entries: list[str]
) -> tuple[list[Condition], list[str]]:
    """Return the conditions that a node's selection gives a recording.

    An entry of a condition set applies if the set applies to the recording. A
    plain condition name takes the first set defining it for the recording. Of
    several selected sets defining a name, the first applying one counts.

    Returns
    -------
    conditions : list of Condition
        The selected conditions of the recording, one per name.
    missing : list of str
        The entries not defined in any condition set, or plain names not
        defined for the recording.
    """
    set_names = {condition_set.name for condition_set in sets}
    applying = [s.recordings.matches(recording) for s in sets]
    selected = {}
    missing = []
    for entry in entries:
        set_name, name = split_entry(entry, set_names)
        indexes = [
            index
            for index, condition_set in enumerate(sets)
            if name in condition_set.conditions
            and (set_name is None and applying[index] or condition_set.name == set_name)
        ]
        if not indexes:
            missing.append(entry)
            continue
        # A selected set may not apply to this recording.
        indexes = [index for index in indexes if applying[index]]
        # The first set counts, as in recording_conditions.
        if indexes and min(indexes) < selected.get(name, (len(sets),))[0]:
            selected[name] = (min(indexes), sets[min(indexes)].conditions[name])
    return [condition for _, condition in selected.values()], missing


def event_tags(event_id: dict[str, int]) -> list[str]:
    """Return the event names and their tags, e.g. ``"auditory"`` of
    ``"auditory/left"``, by which trials can be selected."""
    tags = [*event_id]
    tags += [tag for name in event_id if "/" in name for tag in name.split("/")]
    return sorted(dict.fromkeys(tags))


def condition_parameter(func_meta: dict[str, Any]) -> str | None:
    """Return the parameter selecting conditions of a function, if any."""
    for name, meta in func_meta.get("parameters", {}).items():
        if meta.get("gui") == "ConditionGui":
            return name
    return None


def condition_label(name: str) -> str:
    """Return a condition name for the ``desc-`` label of its saved files.

    A name of lowercase letters and digits keeps them, capitalized after the
    node label, e.g. ``Auditory`` for ``auditory``. Other names would lose
    characters or, on file systems ignoring case, collide with such a name, so
    they get a short hash of the full name, e.g. ``LeftVisual3fa2c1`` for
    ``left/visual``.
    """
    label = bids_label(name, "condition")[:48]
    label = label[:1].upper() + label[1:]
    if re.fullmatch(r"[a-z0-9]{1,48}", name):
        return label
    return label + hashlib.sha256(name.encode("utf-8")).hexdigest()[:6]


class RouteResults(dict):
    """The data of converging routes by route name, see ``routes``."""


class ConditionResults(dict):
    """The results of a node per condition name.

    Nodes after a node selecting conditions run once per condition, see
    ``call_per_condition``.
    """


def route_conditions(conditions: list, data: list, others: list) -> list:
    """Return the conditions a node runs for with the data of one route.

    Conditions without events in ``data`` are left out if ``others``, the data of the
    other routes, has them, e.g. those of the stimuli for epochs around the responses.
    """

    def has_events(condition, values):
        names = [n for v in values for n in getattr(v, "event_id", None) or ()]
        return any(
            set(event.split("/")) <= set(name.split("/"))
            for event in condition.events
            for name in names
        )

    kept = [c for c in conditions if has_events(c, data) or not has_events(c, others)]
    return kept or conditions


def _per_condition(value) -> bool:
    """Whether a value holds data per condition, also per group member."""
    if isinstance(value, GroupsData):
        return any(_per_condition(data) for data in value.values())
    if isinstance(value, list):
        return any(isinstance(item, ConditionResults) for item in value)
    return isinstance(value, ConditionResults)


def _of_condition(value, name):
    """Return the data of one condition, for group members as a list.

    Group members without the condition, e.g. of a condition set not defining
    it, are left out, and so are groups without any such member.
    """
    if isinstance(value, GroupsData):
        groups = {group: _of_condition(data, name) for group, data in value.items()}
        return GroupsData(
            {
                group: data
                for group, data in groups.items()
                if data is not None and not (isinstance(data, list) and not data)
            }
        )
    if isinstance(value, list):
        members = [_of_condition(item, name) for item in value]
        found = [data for data in members if data is not None]
        if not isinstance(value, GroupData):
            return found
        recordings = (
            recording
            for data, recording in zip(members, value.recordings, strict=True)
            if data is not None
        )
        return GroupData(found, recordings)
    return value.get(name)


def input_conditions(value) -> list[str]:
    """Return the condition names of data per condition, also of group members."""
    if isinstance(value, GroupsData):
        names = (name for data in value.values() for name in input_conditions(data))
        return list(dict.fromkeys(names))
    if isinstance(value, list):
        return list(dict.fromkeys(name for member in value for name in member))
    return list(value)


def all_conditions(value):
    """Return the data of all conditions for an input combining them.

    The data of group members is regrouped to lists per condition.
    """
    if not isinstance(value, list | GroupsData):
        return value
    names = input_conditions(value)
    return ConditionResults({name: _of_condition(value, name) for name in names})


def as_list(value) -> list:
    """Return data as a list, e.g. for an argument taking several evoked.

    The data of routes and conditions, a dict each, is put in one list.
    """
    if isinstance(value, ConditionResults | RouteResults | GroupsData):
        return [item for data in value.values() for item in as_list(data)]
    # Not lists with more information, e.g. SourceSpaces
    return list(value) if type(value) in (list, tuple, GroupData) else [value]


def call_per_condition(
    function,
    inputs: dict[str, Any],
    parameters: dict[str, Any],
    conditions: list[Condition] | None = None,
    condition_parameter: str | None = None,
    combined: tuple[str, ...] | list[str] = (),
    receiver: str | None = None,
    listed: list[str] | tuple[str, ...] = (),
    n_outputs: int = 1,
):
    """Call a function once per condition.

    Parameters
    ----------
    function : callable | str
        The function, or the name of a method of the ``receiver`` input.
    inputs : dict
        The data passed to the function. ``ConditionResults``, also in lists
        of group members, are passed per condition.
    parameters : dict
        The parameters of the function.
    conditions : list of Condition | None
        The conditions selected by the function's ``condition_parameter``,
        which gets the ``Condition`` of each call instead of the selected names.
        Otherwise, the conditions of the inputs are used.
    combined : list of str
        Inputs getting the data of all conditions at once as
        ``ConditionResults``, e.g. for a comparison plot.
    receiver : str | None
        The input whose method ``function`` names.
    listed : list of str
        Inputs getting their data as a list, see ``as_list``.
    n_outputs : int
        The number of values the function returns.

    Returns
    -------
    results : ConditionResults | tuple of ConditionResults
        The results per condition name, a tuple of them for several outputs.
    """
    combined_inputs = {name: all_conditions(inputs[name]) for name in combined}
    per_condition = {
        name: value
        for name, value in inputs.items()
        if name not in combined_inputs and _per_condition(value)
    }
    if conditions is None:
        first = next(iter(per_condition.values()), ConditionResults())
        conditions = [Condition(name) for name in input_conditions(first)]
    results = [ConditionResults() for _ in range(n_outputs)]
    for condition in conditions:
        kwargs = {**inputs, **combined_inputs, **parameters}
        kwargs.update(
            {
                name: _of_condition(v, condition.name)
                for name, v in per_condition.items()
            }
        )
        for name, value in per_condition.items():
            if isinstance(value, list) and len(kwargs[name]) < len(value):
                logger.warning(
                    f"{len(kwargs[name])} of {len(value)} group members have the "
                    f"condition {condition.name}, the others are left out."
                )
        kwargs.update({name: as_list(kwargs[name]) for name in listed})
        if condition_parameter is not None:
            kwargs[condition_parameter] = condition
        with condition_call(condition), plot_labels(Condition=condition.name):
            result = call_plotting(function, kwargs, receiver)
        values = result if n_outputs > 1 else (result,)
        for output, value in zip(results, values, strict=True):
            output[condition.name] = value
    return tuple(results) if n_outputs > 1 else results[0]
