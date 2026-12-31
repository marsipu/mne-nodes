"""Functions of the pipeline in the overview animation, imported as nodes."""

import mne


def filter_data(raw, highpass=1.0, lowpass=40.0):
    """Filter a recording."""
    raw = raw.load_data().filter(highpass, lowpass)
    return raw


def epoch_data(raw, event_id, tmin=-0.1, tmax=0.4):
    """Cut a recording into epochs around its events."""
    events, event_id = mne.events_from_annotations(raw, event_id=event_id)
    epochs = mne.Epochs(
        raw, events, event_id, tmin, tmax, event_repeated="drop", preload=True
    )
    return epochs


def average_epochs(epochs, picks="eeg"):
    """Average epochs to an evoked response."""
    evoked = epochs.average(picks=picks)
    return evoked
