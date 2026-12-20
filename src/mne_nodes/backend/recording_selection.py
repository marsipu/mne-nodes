"""Select recordings by hand, by their BIDS entities or by their file name.

Selections by entities or file name are rules rather than lists of files, so
they also apply to recordings added to the dataset later. A selection is stored
as a dict, e.g. ``{"mode": "entities", "entities": {"task": ["auditory"]}}``.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from mne_bids import BIDSPath

# Ways to select recordings with their display names
SELECTION_MODES = {
    "recordings": "Recordings",
    "entities": "BIDS entities",
    "regex": "Regular expression",
}

# Entities offered for selection, in the order of BIDS file names.
SELECTION_ENTITIES = (
    "subject",
    "session",
    "task",
    "acquisition",
    "run",
    "processing",
    "recording",
    "datatype",
)


@dataclass
class RecordingSelection:
    """Recordings selected by hand, by BIDS entities or by a regular expression.

    Parameters
    ----------
    mode : "recordings" | "entities" | "regex"
        How recordings are selected, see ``SELECTION_MODES``.
    recordings : list of str
        The file names of the recordings selected by hand.
    entities : dict
        Accepted values per BIDS entity, e.g. ``{"session": ["01", "02"]}``.
        Entities without values are not restricted.
    regex : str
        A regular expression searched in the file names. If empty, all
        recordings match.
    """

    mode: str = "entities"
    recordings: list[str] = field(default_factory=list)
    entities: dict[str, list[str]] = field(default_factory=dict)
    regex: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "RecordingSelection":
        """Create a selection from its stored form."""
        data = data or {}
        return cls(
            data.get("mode", "entities"),
            list(data.get("recordings", [])),
            dict(data.get("entities", {})),
            data.get("regex", ""),
        )

    def matches(self, recording: BIDSPath) -> bool:
        """Whether a recording belongs to this selection.

        Raises ``re.error`` if the regular expression is invalid.
        """
        if self.mode == "recordings":
            return recording.basename in self.recordings
        if self.mode == "regex":
            return re.search(self.regex, recording.basename) is not None
        return all(
            not values or getattr(recording, entity) in values
            for entity, values in self.entities.items()
        )

    def validate(self) -> None:
        """Validate the active selection rule."""
        if self.mode == "regex":
            re.compile(self.regex)

    def filter(self, recordings: Iterable[BIDSPath]) -> list[BIDSPath]:
        """Return the recordings belonging to this selection."""
        return [recording for recording in recordings if self.matches(recording)]


# Short names of the entities in labels, as in BIDS file names
ENTITY_KEYS = {
    "subject": "sub",
    "session": "ses",
    "task": "task",
    "acquisition": "acq",
    "run": "run",
    "processing": "proc",
    "recording": "recording",
    "datatype": "",
}

# Entities of the levels of recording trees, unless chosen otherwise
DEFAULT_LEVELS = ["subject", "session", "task", "run"]


def entity_labels(recording: BIDSPath, entities: Iterable[str]) -> list[str]:
    """Return the entity values a recording has, as in file names, e.g. ``sub-01``."""
    labels = []
    for entity in entities:
        value = getattr(recording, entity)
        if value is not None:
            key = ENTITY_KEYS.get(entity)
            labels.append(f"{key}-{value}" if key else value)
    return labels


def recording_tree(
    recordings: Iterable[BIDSPath],
    levels: Iterable[str],
    leaf=None,
    file_names: bool = False,
) -> dict:
    """Nest recordings by the entities telling them apart, e.g. subject › session.

    ``levels`` are the entities of the branches, in their order. Entities with
    one value for all recordings get no level, and a recording without the
    entity of a level skips it. A recording is labeled by the other entities
    telling it apart, or else by its last level, so its label is short, e.g.
    ``run-1``.

    Parameters
    ----------
    recordings : iterable of BIDSPath
        The recordings to nest.
    levels : iterable of str
        The entities of the branches, e.g. ``["subject", "session"]``.
    leaf : callable | None
        Returns the value of a recording in the tree, by default its file name.
    file_names : bool
        Label the recordings by their full file names instead.

    Returns
    -------
    tree : dict
        Branches by entity label, e.g. ``{"sub-01": {"run-1": "sub-01_...fif"}}``.
    """
    recordings = sorted(recordings, key=lambda recording: recording.basename)
    distinct = [
        entity
        for entity in SELECTION_ENTITIES
        if len({getattr(recording, entity) for recording in recordings}) > 1
    ]
    branches = [entity for entity in levels if entity in distinct]
    rest = [entity for entity in distinct if entity not in branches]
    # Without other entities, the last level labels the recordings.
    if not rest and branches:
        rest = [branches.pop()]
    # A lone recording is labeled by its first level, e.g. sub-01.
    if len(recordings) == 1:
        rest = [
            entity
            for entity in [*levels, *SELECTION_ENTITIES]
            if getattr(recordings[0], entity) is not None
        ][:1]
    # A recording without an entity of a level skips that level.
    entries = []
    for recording in recordings:
        path = entity_labels(recording, branches)
        label = " ".join(entity_labels(recording, rest))
        # Without its own entities, a recording is labeled by its last level.
        if not label and path:
            label = path.pop()
        entries.append((recording, path, label))
    branch_paths = {
        tuple(path[:i]) for _, path, _ in entries for i in range(1, len(path) + 1)
    }
    tree = {}
    for recording, path, label in entries:
        node = tree
        for part in path:
            node = node.setdefault(part, {})
        # Recordings differing in other ways, e.g. their format, keep their names,
        # as do recordings whose label is already a branch.
        if file_names or not label or label in node or (*path, label) in branch_paths:
            label = recording.basename
        node[label] = recording.basename if leaf is None else leaf(recording)
    return tree


def entity_values(recordings: Iterable[BIDSPath]) -> dict[str, list[str]]:
    """Return the values of the selectable entities found in the recordings."""
    values = {entity: set() for entity in SELECTION_ENTITIES}
    for recording in recordings:
        for entity in SELECTION_ENTITIES:
            value = getattr(recording, entity)
            if value is not None:
                values[entity].add(value)
    return {entity: sorted(found) for entity, found in values.items() if found}
