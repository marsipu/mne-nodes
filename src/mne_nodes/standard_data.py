"""Data for common inputs of nodes in the standard test of plugins.

The pipeline of all nodes (see ``growing_pipeline``) uses them for inputs to which
neither the dataset nor another node fits, so that plugins don't have to provide them.
They are made from the MEG and EEG recording of the Tiny BIDS data in the run.
"""

from collections.abc import Callable
from functools import cache
from typing import Any

import mne

from mne_nodes.backend.example_datasets import tiny_bids_source


@cache
def _raw() -> mne.io.BaseRaw:
    """Return the recording with a part of the MEG channels, so that nodes are fast."""
    path = next(tiny_bids_source().glob("sub-02/**/*_task-audvis_meg.fif"))
    raw = mne.io.read_raw_fif(path)
    meg = [name for name in raw.ch_names if name.startswith("MEG")]
    # Each position has three sensors with consecutive names.
    meg = [name for index, name in enumerate(meg) if index // 3 % 5 == 0]
    eeg = [raw.ch_names[pick] for pick in mne.pick_types(raw.info, eeg=True)]
    return raw.pick([*meg, *eeg]).load_data()


def epochs() -> mne.Epochs:
    """Return 13 epochs of 1 s, enough for a cross-validation with 10 folds."""
    raw = _raw()
    events = mne.make_fixed_length_events(raw, start=0.2, stop=5.2, duration=0.4)
    events[1::2, 2] = 2
    event_id = {"condition1": 1, "condition2": 2}
    return mne.Epochs(raw, events, event_id, tmin=-0.2, tmax=0.8, preload=True)


def evoked() -> mne.Evoked:
    """Return the average of the epochs."""
    return epochs().average()


def covariance() -> mne.Covariance:
    """Return the noise covariance of the time before the events."""
    return mne.compute_covariance(epochs(), tmax=0)


def ica() -> mne.preprocessing.ICA:
    """Return an ICA of the EEG with 5 components, of the kind ICLabel needs."""
    fitted = mne.preprocessing.ICA(
        5, method="infomax", fit_params={"extended": True}, random_state=0
    )
    return fitted.fit(_raw().copy().filter(1, None), picks="eeg")


def forward() -> mne.Forward:
    """Return a forward solution of a coarse volume in a spherical head model."""
    info = _raw().info
    sphere = mne.make_sphere_model("auto", "auto", info)
    src = mne.setup_volume_source_space(sphere=sphere, pos=30)
    return mne.make_forward_solution(info, None, src, sphere)


# The functions by the type of data they return, see ``data_types``
STANDARD_DATA: dict[str, Callable[[], Any]] = {
    "epochs": epochs,
    "evoked": evoked,
    "covariance": covariance,
    "ica": ica,
    "forward": forward,
}
