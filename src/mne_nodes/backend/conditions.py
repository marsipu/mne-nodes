"""Conditions, the selections of trials shared by the whole pipeline.

Recordings of one dataset can have different events, so conditions are defined
in condition sets, each for a selection of recordings. A set can also give
event IDs to recordings without trial types in their events.tsv, e.g. for
events found with ``mne.find_events``. The pipeline config stores them as::

    "conditions": [
        {
            "name": "Auditory task",
            "recordings": {"entities": {"task": ["auditory"]}, "regex": ""},
            "event_id": {},
            "conditions": {
                "left": {"events": ["auditory/left"], "query": ""},
            },
        }
    ]

A condition selects the trials of all its events, using the tags of
hierarchical event names like ``"auditory/left"``, and those matching its
metadata query. For a recording, the first matching set defining a condition
name or event IDs counts, so one condition name can stand for different events
in different recordings.
"""

from dataclasses import dataclass, field
from typing import Any

from mne_bids import BIDSPath

from mne_nodes.backend.recording_selection import RecordingSelection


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


def event_tags(event_id: dict[str, int]) -> list[str]:
    """Return the event names and their tags, e.g. ``"auditory"`` of
    ``"auditory/left"``, by which trials can be selected."""
    tags = [*event_id]
    tags += [tag for name in event_id if "/" in name for tag in name.split("/")]
    return sorted(dict.fromkeys(tags))
