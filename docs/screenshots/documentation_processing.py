"""Illustrative functions imported into the documentation screenshot project.

The spherical head model and the covariance are for illustration only and are
not a scientifically validated source analysis.
"""

import mne


def create_epochs(raw, duration=0.4):
    """Create fixed-length epochs for an interface demonstration."""
    epochs = mne.make_fixed_length_epochs(raw, duration=duration, preload=True)
    return epochs


def average_epochs(epochs, picks="eeg"):
    """Average epochs for an interface demonstration."""
    evoked = epochs.average(picks=picks)
    return evoked


def noise_covariance(epochs, method="empirical"):
    """Estimate covariance from the same short example recording."""
    cov = mne.compute_covariance(epochs, method=method)
    return cov


def create_forward(info):
    """Compute an EEG forward solution on a sphere fitted to the electrodes."""
    sphere = mne.make_sphere_model("auto", "auto", info, verbose=False)
    src = mne.setup_volume_source_space(
        subject=None, pos=30.0, sphere=sphere, exclude=20.0, verbose=False
    )
    forward = mne.make_forward_solution(
        info, trans=None, src=src, bem=sphere, eeg=True, meg=False, verbose=False
    )
    return forward


def estimate_sources(evoked, cov, forward, snr=3.0):
    """Compute an illustrative minimum-norm source estimate."""
    # EEG source estimates need an average reference
    evoked = evoked.copy().set_eeg_reference("average", projection=True)
    inverse = mne.minimum_norm.make_inverse_operator(
        evoked.info, forward, cov, loose=1.0, depth=None
    )
    stc = mne.minimum_norm.apply_inverse(
        evoked, inverse, lambda2=1.0 / snr**2, method="MNE"
    )
    return stc


def grand_average(evoked):
    """Average the evoked responses of all recordings of a group."""
    grand_average = mne.grand_average(evoked)
    return grand_average
