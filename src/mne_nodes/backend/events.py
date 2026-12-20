"""Events and event IDs of BIDS recordings.

A recording's events are documented in its ``_events.tsv``. ``read_raw_bids``
turns them into annotations and returns their event IDs, which
``mne.events_from_annotations`` converts to an events array. Event IDs can
differ between recordings of one dataset.
"""

from collections import Counter
from pathlib import Path

import mne
from mne_bids import BIDSPath
from mne_bids.read import events_file_to_annotation_kwargs
from mne_bids.tsv_handler import _from_tsv


def events_tsv_path(recording: BIDSPath) -> Path:
    """Return the path of the events.tsv of a recording."""
    events = recording.copy().update(suffix="events", extension=".tsv", check=False)
    return events.fpath


def read_event_id(recording: BIDSPath) -> dict[str, int]:
    """Return the event IDs of a recording without loading its data.

    These are the trial types of its events.tsv with their values, as returned
    by ``read_raw_bids``. The result is empty if there are no trial types.
    """
    path = events_tsv_path(recording)
    if not path.is_file():
        return {}
    # The same mapping as read_raw_bids, which uses this function too.
    events = _from_tsv(path)
    trial_types = events.get("trial_type", [])
    if not any(
        value is not None and str(value).strip().lower() not in ("", "n/a")
        for value in trial_types
    ):
        return {}
    annotations_info = events_file_to_annotation_kwargs(path, verbose=False)
    return dict(annotations_info["event_id"])


def changed_event_id(
    dataset_ids: dict[str, int], changes: dict[str, dict]
) -> tuple[dict[str, int], dict[str, str]]:
    """Apply changes of mne-nodes to the event IDs of a recording's events.tsv.

    ``changes`` gives the new ``"name"`` and ``"value"`` by the original name,
    e.g. ``{"Auditory/Left": {"name": "auditory/left", "value": 1}}``. A new
    name of another event of the recording is ignored, so that events aren't
    merged. The dataset stays unchanged.

    Returns
    -------
    event_id : dict
        The changed event IDs.
    renamed : dict
        The renamed events, old to new name, to rename in loaded annotations.
    """
    event_id = {}
    renamed = {}
    for name, value in dataset_ids.items():
        change = changes.get(name, {})
        new_name = str(change.get("name") or name)
        if new_name in dataset_ids or new_name in event_id:
            new_name = name
        if new_name != name:
            renamed[name] = new_name
        event_id[new_name] = int(change.get("value", value))
    return event_id, renamed


def event_id_changes(
    dataset_ids: dict[str, int], event_id: dict[str, int]
) -> dict[str, dict]:
    """Return the changes of event IDs, which are the dataset's in the same order
    with other names or values, see ``changed_event_id``."""
    return {
        name: {"name": new_name, "value": new_value}
        for (name, value), (new_name, new_value) in zip(
            dataset_ids.items(), event_id.items(), strict=True
        )
        if (name, value) != (new_name, new_value)
    }


def read_event_counts(recording: BIDSPath) -> dict[tuple[str, str], int]:
    """Count the events of a recording by value and trial type.

    Values and trial types are strings as in the events.tsv, "n/a" if missing.
    """
    path = events_tsv_path(recording)
    if not path.is_file():
        return {}
    table = _from_tsv(path)
    n_events = len(next(iter(table.values()), []))
    values = table.get("value", ["n/a"] * n_events)
    trial_types = table.get("trial_type", ["n/a"] * n_events)
    return dict(Counter(zip(values, trial_types, strict=True)))


def discover_recording_event_ids(
    controller, worker_signals=None
) -> list[tuple[BIDSPath, dict[str, int], dict[tuple[str, str], int]]]:
    """Return all raw recordings of the dataset with their event IDs and counts.

    Reports progress to ``worker_signals`` when run in a worker.
    """
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(0)
        worker_signals.pgbar_text.emit("Finding recordings...")
    recordings = [
        controller.recording_path(name)
        for datatype in controller.raw_types
        for name in controller.get_datatype_items(datatype)
    ]
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(recordings))
    result = []
    for number, recording in enumerate(recordings, 1):
        if worker_signals is not None:
            if worker_signals.was_canceled:
                break
            worker_signals.pgbar_text.emit(f"Reading events: {recording.basename}")
        result.append(
            (recording, read_event_id(recording), read_event_counts(recording))
        )
        if worker_signals is not None:
            worker_signals.pgbar_n.emit(number)
    return result


def events_from_raw(raw, event_id):
    """Return the events of raw data loaded with ``read_raw_bids``.

    ``raw`` and ``event_id`` are lists for groups, which gives a list of events.
    """
    if isinstance(raw, list):
        return [events_from_raw(r, e) for r, e in zip(raw, event_id, strict=True)]
    events, _ = mne.events_from_annotations(raw, event_id=event_id)
    return events
