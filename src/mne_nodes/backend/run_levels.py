"""What a node runs for: recordings, subjects, groups or all groups together.

The level of a node is the ``target`` of its function. Nodes run in stages: those for
recordings and subjects alternate as needed, so that recordings can use results of
their subject. Groups follow, and nodes for all groups come last.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mne_bids import BIDSPath

FILE = "file"
SUBJECT = "subject"
GROUP = "group"
ALL = "all"
LEVELS = (FILE, SUBJECT, GROUP, ALL)
# Levels which need groups selected in the input node
GROUP_LEVELS = (GROUP, ALL)
_ENTITIES = (
    "session",
    "task",
    "acquisition",
    "run",
    "processing",
    "recording",
    "space",
    "split",
)


def inherited_level(level: str | None, upstream: Iterable[str | None]) -> str | None:
    """Return the level of a node after nodes with the levels ``upstream``.

    Nodes after a node for groups run for groups, too. After nodes for subjects, they
    can run per recording again.
    """
    if level is None:
        return None
    return max(
        [level, *(up for up in upstream if up in GROUP_LEVELS)], key=LEVELS.index
    )


def empty_sequence() -> dict[str, list]:
    """Return a node sequence without nodes, see ``NodeViewer.get_node_sequence``."""
    return {level: [] for level in LEVELS}


def run_stages(sequence: dict[str, list[dict]]) -> Iterator[tuple[str, list[dict]]]:
    """Return the nodes of a sequence that run together, in the order they run."""
    left = {level: list(sequence.get(level, ())) for level in LEVELS}
    waiting = {node["name"] for nodes in left.values() for node in nodes}
    while waiting:
        n_waiting = len(waiting)
        for level, nodes in left.items():
            if level in GROUP_LEVELS and len(waiting) < n_waiting:
                # Recordings may continue now.
                break
            ready = []
            for node in nodes:
                sources = {
                    s for names in node.get("inputs", {}).values() for s in names
                }
                if sources.isdisjoint(waiting):
                    ready.append(node)
                    waiting.remove(node["name"])
            if ready:
                left[level] = [node for node in nodes if node not in ready]
                yield level, ready
        if len(waiting) == n_waiting:
            raise RuntimeError(f"Pipeline contains a cycle at {min(waiting)}.")


def by_participant(recordings: Iterable[BIDSPath]) -> dict[str, list[BIDSPath]]:
    """Return the recordings of each participant."""
    subjects: dict[str, list[BIDSPath]] = {}
    for recording in recordings:
        subjects.setdefault(recording.subject, []).append(recording)
    return subjects


def with_all_recordings(
    recordings: list[BIDSPath], get_group_by: Callable[[str], dict]
) -> dict[str, list[BIDSPath]]:
    """Return all recordings of the participants of ``recordings``.

    Results of a subject must not depend on the recordings selected at the moment.
    """
    subjects = by_participant(recordings)
    if not subjects:
        return {}
    available = get_group_by("subject")
    return {name: available.get(name) or found for name, found in subjects.items()}


def subject_label(name: str) -> str:
    """Return the name of a group or participant for the ``sub-`` label of its files.

    Names with characters which BIDS labels can't contain, e.g. ``A_loud``, lose them
    and get a short hash, so that they never share files with another group.
    """
    label = re.sub(r"[-_/]", "", name)
    if label == name:
        return name
    return label + hashlib.sha256(name.encode("utf-8")).hexdigest()[:6]


def saved_as(level: str, name: str, recordings: list[BIDSPath]) -> BIDSPath:
    """Return the path whose entities the saved results of an item have.

    Results of subjects and of all groups keep the entities their recordings share.
    """
    path = recordings[0].copy()
    if level == FILE:
        return path
    updates = {"subject": subject_label(name)}
    if level != GROUP:
        updates |= {
            entity: None
            for entity in _ENTITIES
            if len({getattr(recording, entity) for recording in recordings}) > 1
        }
    return path.update(**updates, check=False)
