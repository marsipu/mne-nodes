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


def entity_values(recordings: Iterable[BIDSPath]) -> dict[str, list[str]]:
    """Return the values of the selectable entities found in the recordings."""
    values = {entity: set() for entity in SELECTION_ENTITIES}
    for recording in recordings:
        for entity in SELECTION_ENTITIES:
            value = getattr(recording, entity)
            if value is not None:
                values[entity].add(value)
    return {entity: sorted(found) for entity, found in values.items() if found}
