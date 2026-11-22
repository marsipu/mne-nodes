"""Select recordings by their BIDS entities and file name.

A selection is a rule rather than a list of files, so it also applies to
recordings added to the dataset later. It is stored as a dict, e.g.
``{"entities": {"task": ["auditory"]}, "regex": "run-0[12]"}``.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from mne_bids import BIDSPath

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
    """Recordings matching all selected entity values and a regular expression.

    Parameters
    ----------
    entities : dict
        Accepted values per BIDS entity, e.g. ``{"session": ["01", "02"]}``.
        Entities without values are not restricted.
    regex : str
        A regular expression searched in the file name, ignored if empty.
    """

    entities: dict[str, list[str]] = field(default_factory=dict)
    regex: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "RecordingSelection":
        """Create a selection from its stored form."""
        data = data or {}
        return cls(dict(data.get("entities", {})), data.get("regex", ""))

    def to_dict(self) -> dict[str, Any]:
        """Return the stored form, without unrestricted entities."""
        entities = {name: values for name, values in self.entities.items() if values}
        return {"entities": entities, "regex": self.regex}

    def matches(self, recording: BIDSPath) -> bool:
        """Whether a recording belongs to this selection.

        Raises ``re.error`` if the regular expression is invalid.
        """
        for entity, values in self.entities.items():
            if values and getattr(recording, entity) not in values:
                return False
        return not self.regex or re.search(self.regex, recording.basename) is not None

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
