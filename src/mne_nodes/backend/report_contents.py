"""Adds data of any type to a report of MNE-Python.

Standalone scripts contain the code of these functions, see ``contents_code``. They
only use MNE-Python and what it requires, and import it themselves.
"""

import inspect


def add_data(
    report, title, data, *, info=None, subject=None, subjects_dir=None, raw_psd=True
):
    """Add data to a report by its type.

    ``info`` and ``subject`` are functions loading them, which only some types need.
    """
    import html

    import matplotlib.pyplot as plt
    import mne
    import numpy as np
    from matplotlib.figure import Figure

    # These keep reports small.
    n_time_points, max_rows, max_text = 5, 200, 5000

    def add_plot(figure):
        report.add_figure(figure, title)
        plt.close(figure)

    if isinstance(data, mne.io.BaseRaw):
        report.add_raw(data, title, psd=raw_psd)
    elif isinstance(data, mne.BaseEpochs):
        report.add_epochs(data, title)
    elif isinstance(data, mne.Evoked) or is_list_of(data, mne.Evoked):
        evokeds = [data] if isinstance(data, mne.Evoked) else list(data)
        titles = [title]
        if len(evokeds) > 1:
            titles = [
                f"{title}: {evoked.comment or number}"
                for number, evoked in enumerate(evokeds, 1)
            ]
        points = min(n_time_points, *(len(evoked.times) for evoked in evokeds))
        report.add_evokeds(evokeds, titles=titles, n_time_points=points)
    elif isinstance(data, mne.preprocessing.ICA):
        report.add_ica(data, title, inst=None)
    elif isinstance(data, mne.Covariance):
        report.add_covariance(data, info=info(), title=title)
    elif isinstance(data, mne.Forward):
        report.add_forward(data, title, subjects_dir=subjects_dir)
    elif isinstance(data, mne.minimum_norm.InverseOperator):
        report.add_inverse_operator(data, title, subjects_dir=subjects_dir)
    elif isinstance(data, mne.Transform):
        report.add_trans(
            data, info=info(), title=title, subject=subject(), subjects_dir=subjects_dir
        )
    elif isinstance(data, mne.SourceEstimate):
        report.add_stc(
            data,
            title,
            subject=data.subject or subject(),
            subjects_dir=subjects_dir,
            n_time_points=n_time_points,
        )
    elif (
        # Events
        isinstance(data, np.ndarray)
        and data.ndim == 2
        and data.shape[1] == 3
        and np.issubdtype(data.dtype, np.integer)
    ):
        report.add_events(data, title, sfreq=info()["sfreq"])
    elif isinstance(data, Figure) or is_list_of(data, Figure):
        report.add_figure(data, title)
    elif isinstance(data, mne.time_frequency.AverageTFR):
        add_plot(data.plot_joint(show=False))
    elif isinstance(data, mne.time_frequency.EpochsTFR):
        add_plot(data.average().plot_joint(show=False))
    elif isinstance(data, mne.time_frequency.spectrum.BaseSpectrum):
        add_plot(data.plot(show=False))
    elif type(data).__name__ in ("DataFrame", "Series"):
        table = data if hasattr(data, "to_html") else data.to_frame()
        report.add_html(table.head(max_rows).to_html(), title)
        if len(table) > max_rows:
            note = f"<p>The first {max_rows} of {len(table)} rows.</p>"
            report.add_html(note, title)
    elif hasattr(data, "_repr_html_") and not isinstance(data, np.ndarray):
        report.add_html(data._repr_html_(), title)
    else:
        text = str(data)
        if len(text) > max_text:
            text = f"{text[:max_text]} ..."
        if isinstance(data, np.ndarray):
            text = f"Array of {' x '.join(map(str, data.shape))}\n{text}"
        report.add_html(f"<pre>{html.escape(text)}</pre>", title)


def is_list_of(data, data_type):
    """Whether data is a list with items of a type only."""
    return (
        isinstance(data, list | tuple)
        and bool(data)
        and all(isinstance(item, data_type) for item in data)
    )


def contents_code() -> str:
    """Return the code of the functions for standalone scripts."""
    return "\n\n".join(inspect.getsource(part) for part in (add_data, is_list_of))
