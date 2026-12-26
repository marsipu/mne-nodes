"""Template brains for participants without a FreeSurfer reconstruction."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import mne

from mne_nodes.backend.example_datasets import mne_data_folder
from mne_nodes.backend.execution import WorkerSignals
from mne_nodes.backend.freesurfer import (
    import_freesurfer_subjects,
    is_freesurfer_subject,
)

if TYPE_CHECKING:
    from mne_nodes.backend.controller import Controller

FSAVERAGE = "fsaverage"


@dataclass
class ParticipantWithoutMRI:
    """A participant without an own reconstruction, and the assigned brains."""

    label: str
    # Recording file name -> saved FreeSurfer subject, None if there is none
    assignments: dict[str, str | None] = field(default_factory=dict)
    # Whether a recording has no usable FreeSurfer subject
    unresolved: bool = False
    # Whether a recording has a head-to-MRI transformation
    has_trans: bool = False


def find_participants_without_mri(
    controller: "Controller", worker_signals: WorkerSignals
) -> list[ParticipantWithoutMRI] | None:
    """List the participants without an own reconstruction, None if canceled."""
    available = controller.get_datatype_items("subject")
    mapping = controller.get("coreg_subjects", {})
    recordings = [
        recording
        for recording in controller.available_recordings()
        if not {f"sub-{recording.subject}", recording.subject} & set(available)
    ]
    worker_signals.pgbar_max.emit(len(recordings))
    participants: dict[str, ParticipantWithoutMRI] = {}
    for number, recording in enumerate(recordings, 1):
        if worker_signals.was_canceled:
            return None
        label = recording.subject
        participant = participants.setdefault(label, ParticipantWithoutMRI(label))
        participant.assignments[recording.basename] = mapping.get(recording.basename)
        try:
            controller.resolve_recording_subject(recording, available=available)
        except FileNotFoundError:
            participant.unresolved = True
        try:
            trans = controller.find_recording_trans(recording) is not None
        except ValueError:
            # There are several transformations.
            trans = True
        participant.has_trans |= trans
        worker_signals.pgbar_n.emit(number)
    return sorted(participants.values(), key=lambda participant: participant.label)


def fsaverage_is_unreadable(subjects_dir: Path) -> bool:
    """Whether fsaverage exists, but is no usable subject.

    ``recon-all`` may link to the fsaverage of FreeSurfer. Windows can't follow
    links created in WSL, for which ``Path.exists`` returns False.
    """
    path = subjects_dir / FSAVERAGE
    return os.path.lexists(path) and not is_freesurfer_subject(path)


def fetch_fsaverage(subjects_dir: Path, worker_signals: WorkerSignals) -> None:
    """Copy fsaverage into a subjects directory, downloading it if necessary.

    It is downloaded to the folder used by MNE-Python, so that an interrupted
    download does not look like a usable subject of the dataset.
    """
    cache = mne_data_folder("MNE_DATA") / "MNE-fsaverage-data"
    worker_signals.pgbar_max.emit(0)
    worker_signals.pgbar_text.emit(f"Preparing fsaverage in {cache}")
    source = Path(mne.datasets.fetch_fsaverage(subjects_dir=cache))
    if source.parent.resolve() != subjects_dir.resolve():
        import_freesurfer_subjects([source], subjects_dir, worker_signals)
