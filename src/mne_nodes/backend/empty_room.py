"""Find the empty-room recording of MEG recordings without reading their data."""

from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from mne_bids import BIDSPath, get_bids_path_from_fname

from mne_nodes.backend.fif_header import read_recording_info
from mne_nodes.logger import logger


def find_empty_room(recording: BIDSPath) -> BIDSPath | None:
    """Return the empty-room recording that MNE-BIDS associates with a recording.

    ``BIDSPath.find_empty_room`` opens the recording and all empty-room recordings to
    compare their dates, again for each recording. This gives the same result from
    their headers, which are read only once. The method is used as a fallback, since
    the fast way needs private functions of MNE-BIDS.
    """
    associated = recording.find_empty_room(use_sidecar_only=True, verbose=False)
    if associated is not None:
        return associated
    try:
        from mne_bids.path import _find_empty_room_candidates
        from mne_bids.read import _handle_scans_reading  # noqa: F401
    except ImportError as exc:
        logger.debug(f"Opening all empty-room recordings: {exc}")
        return recording.find_empty_room(verbose=False)
    candidates = _find_empty_room_candidates(recording)
    if not isinstance(candidates, list):
        # A noise recording of the same session
        return candidates
    reference = _measurement_date(recording)
    if reference is None:
        raise ValueError(
            f"{recording.basename} has no measurement date to find its empty-room "
            "recording."
        )
    best, smallest = None, np.inf
    for candidate in candidates:
        date = _session_date(candidate) or _measurement_date(candidate)
        if date is None:
            continue
        difference = abs(
            (date.replace(tzinfo=reference.tzinfo) - reference).total_seconds()
        )
        if difference < smallest:
            best, smallest = candidate, difference
    return best


def _session_date(recording: BIDSPath) -> datetime | None:
    """Return the date that empty-room recordings usually have as their session."""
    try:
        return datetime.strptime(recording.session or "", "%Y%m%d")
    except ValueError:
        return None


def _measurement_date(recording: BIDSPath) -> datetime | None:
    """Return the measurement date, read again only after its files changed."""
    scans = BIDSPath(
        subject=recording.subject,
        session=recording.session,
        suffix="scans",
        extension=".tsv",
        root=recording.root,
    ).fpath
    changed = [
        path.stat().st_mtime_ns if path.exists() else None
        for path in (recording.fpath, scans)
    ]
    return _read_date(recording.fpath, recording.root, scans, *changed)


@lru_cache(maxsize=4096)
def _read_date(
    path: Path, root: Path, scans: Path, _changed: int, scans_changed: int | None
) -> datetime | None:
    recording = get_bids_path_from_fname(path, check=False).update(root=root)
    header = _Header(read_recording_info(recording)["meas_date"])
    if scans_changed is not None and recording.extension in (".fif", ".fif.gz"):
        from mne_bids.read import _handle_scans_reading

        # Its date has priority, e.g. in anonymized datasets. For other formats,
        # MNE-BIDS already used it.
        _handle_scans_reading(scans, header, recording)
    return header.info["meas_date"]


class _Header:
    """The part of a raw object that MNE-BIDS needs to set the date of a scan."""

    def __init__(self, date: datetime | None) -> None:
        self.info = {"meas_date": date}

    def set_meas_date(self, date: datetime | None) -> None:
        self.info["meas_date"] = date

    def anonymize(self, **_kwargs) -> None:
        """Do nothing, since there is only the date."""
