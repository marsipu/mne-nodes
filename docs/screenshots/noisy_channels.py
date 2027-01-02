"""The function added as a node in the README and the documentation."""

import numpy as np


def mark_noisy_channels(raw, threshold=3.0):
    """Mark EEG channels with unusually high amplitudes as bad."""
    eeg = raw.copy().pick("eeg")
    amplitude = np.log(eeg.get_data().std(axis=1))
    z_scores = (amplitude - amplitude.mean()) / amplitude.std()
    raw.info["bads"] = [
        name for name, z in zip(eeg.ch_names, z_scores) if z > threshold
    ]
    return raw
