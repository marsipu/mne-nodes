"""Data of the recordings of a group, as node functions of groups get it."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mne_bids import BIDSPath


class GroupData(list):
    """A list with the data of the recordings of a group.

    Recordings can be missing, e.g. those without a condition, so functions must not
    rely on the position in the list to know a recording.

    Attributes
    ----------
    recordings : list of BIDSPath
        The recording of each item.
    """

    def __init__(self, data: Iterable, recordings: Iterable[BIDSPath]):
        super().__init__(data)
        self.recordings = list(recordings)
        if len(self) != len(self.recordings):
            raise ValueError("Each item of the data of a group needs a recording.")


class GroupsData(dict):
    """The data of several groups by the name of the group.

    Nodes running once for all groups get it. The data of each group is a list, see
    ``GroupData``, or the single result of a node running for groups.
    """


def by_subject(data: GroupData) -> dict[str, list]:
    """Return the data of a group as a list per subject.

    Parameters
    ----------
    data : GroupData
        The list a function of groups got from mne-nodes.

    Returns
    -------
    subjects : dict
        The data of the recordings of each subject by the name of the subject.
    """
    if not isinstance(data, GroupData):
        raise TypeError(
            "The recordings are only known for the unchanged list of data which "
            "mne-nodes passes to a function of groups."
        )
    subjects: dict[str, list] = {}
    for item, recording in zip(data, data.recordings, strict=True):
        subjects.setdefault(recording.subject, []).append(item)
    return subjects


def average_subjects(data: GroupData, average: Callable[[list], Any]) -> list:
    """Average the recordings of each subject, so that all subjects count equally.

    Parameters
    ----------
    data : GroupData
        The list a function of groups got from mne-nodes.
    average : callable
        Averages a list of data, e.g. ``mne.grand_average``. It is not called for
        subjects with a single recording.

    Returns
    -------
    averages : list
        One item per subject.
    """
    return [
        average(items) if len(items) > 1 else items[0]
        for items in by_subject(data).values()
    ]
