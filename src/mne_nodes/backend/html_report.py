"""HTML reports of the results and plots connected to a report node.

The built-in report node takes data of any type. Each connected output becomes a
section of an ``mne.Report``, which shows the data by its type, and each plot node one
with images of its figures. A report is one HTML file per recording or group, next to
their other results. An overview page links all reports of the dataset.
"""

import html
import os
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from typing import Any

from mne_nodes.backend import process_log
from mne_nodes.backend.conditions import ConditionResults
from mne_nodes.backend.function_meta import expand_plugin_config
from mne_nodes.backend.report_figures import ReportFigures
from mne_nodes.backend.routes import RouteResults
from mne_nodes.backend.run_errors import FailedResult, describe

REPORT_SUFFIX = "report"
OVERVIEW_NAME = "reports.html"
# Points in time shown as topographies per evoked, to keep reports small
_N_TIME_POINTS = 5
_MAX_ROWS = 200
_MAX_TEXT = 5000


def report_nodes() -> dict[str, dict]:
    """Return the metadata of the built-in report node."""
    node = {
        "inputs": {
            "contents": {
                "accepts_any": True,
                "all_routes": True,
                "all_conditions": True,
            }
        },
        "parameters": {
            "report_per": {
                "gui": "ComboGui",
                "options": ["recording", "group"],
                "default": "recording",
                "description": "Create one report per recording, or one per selected "
                "group with the saved results of all its recordings.",
            },
            "title": {
                "gui": "StringGui",
                "default": "",
                "description": "Title of the report. If empty, the recording or group.",
            },
            "raw_psd": {
                "gui": "BoolGui",
                "default": True,
                "description": "Show the power spectrum of raw data.",
            },
            "open_report": {
                "gui": "BoolGui",
                "default": True,
                "description": "Open the report in the web browser when the run "
                "is finished, or an overview if there are several.",
            },
        },
        "target": "file",
        "category": "Report",
        "description": "Create an HTML report per recording or group from everything "
        "connected to it. Connect results of any type, like raw data, epochs, evoked "
        "or an ICA, and the figures of plot nodes. Each one becomes a section. The "
        "report also lists the parameters of all nodes it depends on.",
        "report": True,
        "plugin": "mne-nodes",
        "builtin": True,
    }
    return expand_plugin_config({"html_report": node})


@dataclass
class ReportSection:
    """The data of an output connected to a report."""

    title: str
    data: Any
    # Whether data of a group comes in a list with the data of each recording
    per_recording: bool = True


@dataclass
class ReportContext:
    """What a report needs besides its contents."""

    raw_psd: bool
    # Names of the recordings of a group, whose data comes in lists
    members: list[str]
    subjects_dir: Path | None
    # Load what only some types of data need
    load_info: Callable[[], Any]
    load_subject: Callable[[], str | None]
    # Node name -> parameters
    parameters: dict[str, dict] = field(default_factory=dict)


def write_report(
    path: Path, title: str, sections: list[ReportSection], context: ReportContext
) -> None:
    """Write a report with a section per connected output to an HTML file.

    Data that can't be shown is replaced by the reason, so that the others are kept.
    """
    import mne

    with _light_theme():
        report = mne.Report(title=title, verbose="warning")
        _add_sections(report, sections, context)
    _add_parameters(report, context.parameters)
    report.save(path, open_browser=False, overwrite=True, verbose="warning")


@contextmanager
def _light_theme():
    """Draw browser figures of MNE light like the report, also on a dark desktop.

    The theme of 3D plots only applies to their controls, which are not in the report.
    MNE would also change it for plots which are already open.
    """
    name = "MNE_BROWSER_THEME"
    previous = os.environ.get(name)
    os.environ[name] = "light"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


def _add_sections(report, sections: list[ReportSection], context) -> None:
    for section in sections:
        members = context.members if section.per_recording else []
        for name, data in _parts(section.title, section.data, members):
            if isinstance(data, FailedResult):
                _add_text(report, f"Not available, because {data.cause}.", name)
                continue
            try:
                _add(report, name, data, context)
            except Exception as error:  # noqa: BLE001 - shown in the report
                message, text = describe(error)
                process_log.error(text)
                _add_text(report, f"This could not be shown: {message}", name)


def _parts(title: str, data, members: list[str]) -> list[tuple[str, Any]]:
    """Split data per condition, route or recording into parts with a title."""
    if isinstance(data, ReportFigures):
        return [(title, data)]
    if isinstance(data, ConditionResults | RouteResults):
        parts = data.items()
    elif isinstance(data, list) and members and len(data) == len(members):
        parts = zip(members, data, strict=True)
        # Lists inside belong to a single recording, e.g. its evoked data.
        members = []
    else:
        return [(title, data)]
    # Recordings of a group come first, conditions of each inside.
    return [
        part
        for name, value in parts
        for part in _parts(f"{title}: {name}", value, members)
    ]


def _add(report, title: str, data, context: ReportContext) -> None:
    """Add data by its type."""
    import mne
    import numpy as np
    import pandas as pd
    from matplotlib.figure import Figure

    if isinstance(data, ReportFigures):
        _add_figures(report, title, data)
    elif isinstance(data, mne.io.BaseRaw):
        report.add_raw(data, title, psd=context.raw_psd)
    elif isinstance(data, mne.BaseEpochs):
        report.add_epochs(data, title)
    elif isinstance(data, mne.Evoked) or _all(data, mne.Evoked):
        evokeds = [data] if isinstance(data, mne.Evoked) else list(data)
        titles = [title]
        if len(evokeds) > 1:
            titles = [
                f"{title}: {evoked.comment or number}"
                for number, evoked in enumerate(evokeds, 1)
            ]
        points = min(_N_TIME_POINTS, *(len(evoked.times) for evoked in evokeds))
        report.add_evokeds(evokeds, titles=titles, n_time_points=points)
    elif isinstance(data, mne.preprocessing.ICA):
        report.add_ica(data, title, inst=None)
    elif isinstance(data, mne.Covariance):
        report.add_covariance(data, info=context.load_info(), title=title)
    elif isinstance(data, mne.Forward):
        report.add_forward(data, title, subjects_dir=context.subjects_dir)
    elif isinstance(data, mne.minimum_norm.InverseOperator):
        report.add_inverse_operator(data, title, subjects_dir=context.subjects_dir)
    elif isinstance(data, mne.Transform):
        report.add_trans(
            data,
            info=context.load_info(),
            title=title,
            subject=context.load_subject(),
            subjects_dir=context.subjects_dir,
        )
    elif isinstance(data, mne.SourceEstimate):
        report.add_stc(
            data,
            title,
            subject=data.subject or context.load_subject(),
            subjects_dir=context.subjects_dir,
            n_time_points=_N_TIME_POINTS,
        )
    elif _is_events(data):
        sfreq = context.load_info()["sfreq"]
        report.add_events(data, title, sfreq=sfreq)
    elif isinstance(data, Figure) or _all(data, Figure):
        report.add_figure(data, title)
    elif isinstance(data, mne.time_frequency.AverageTFR):
        _add_plot(report, title, data.plot_joint(show=False))
    elif isinstance(data, mne.time_frequency.EpochsTFR):
        _add_plot(report, title, data.average().plot_joint(show=False))
    elif isinstance(data, mne.time_frequency.spectrum.BaseSpectrum):
        _add_plot(report, title, data.plot(show=False))
    elif isinstance(data, pd.DataFrame | pd.Series):
        table = pd.DataFrame(data)
        report.add_html(table.head(_MAX_ROWS).to_html(), title)
        if len(table) > _MAX_ROWS:
            _add_text(report, f"The first {_MAX_ROWS} of {len(table)} rows.", title)
    elif hasattr(data, "_repr_html_") and not isinstance(data, np.ndarray):
        report.add_html(data._repr_html_(), title)
    else:
        text = str(data)
        if len(text) > _MAX_TEXT:
            text = f"{text[:_MAX_TEXT]} ..."
        if isinstance(data, np.ndarray):
            text = f"Array of {' x '.join(map(str, data.shape))}\n{text}"
        report.add_html(f"<pre>{html.escape(text)}</pre>", title)


def _all(data, data_type) -> bool:
    return (
        isinstance(data, list | tuple)
        and bool(data)
        and all(isinstance(item, data_type) for item in data)
    )


def _is_events(data) -> bool:
    import numpy as np

    return (
        isinstance(data, np.ndarray)
        and data.ndim == 2
        and data.shape[1] == 3
        and np.issubdtype(data.dtype, np.integer)
    )


def _add_text(report, text: str, title: str) -> None:
    report.add_html(f"<p>{html.escape(text)}</p>", title)


def _add_plot(report, title: str, figure) -> None:
    import matplotlib.pyplot as plt

    report.add_figure(figure, title)
    plt.close(figure)


def _add_figures(report, title: str, figures: ReportFigures) -> None:
    """Add images of figures, titled by the labels that tell them apart."""
    import numpy as np
    from PIL import Image

    if not figures:
        _add_text(report, "The node showed no figures.", title)
        return
    names = dict.fromkeys(name for labels, _ in figures for name in labels)
    varying = [
        name for name in names if len({labels.get(name) for labels, _ in figures}) > 1
    ]
    titles = [
        ", ".join([title, *(labels[name] for name in varying if name in labels)])
        for labels, _ in figures
    ]
    for number, (name, (_, data)) in enumerate(zip(titles, figures, strict=True)):
        if titles.count(name) > 1:
            name = f"{name} ({titles[: number + 1].count(name)})"
        image = np.asarray(Image.open(BytesIO(data)).convert("RGB"))
        report.add_figure(image, name)


def _add_parameters(report, parameters: dict[str, dict]) -> None:
    """Add the parameters of all nodes the contents depend on."""
    import mne

    rows = []
    for node, values in parameters.items():
        for index, (name, value) in enumerate(values.items()):
            head = f"<th rowspan='{len(values)}'>{html.escape(node)}</th>"
            text = html.escape(str(value)[:_MAX_TEXT])
            rows.append(
                f"<tr>{head if not index else ''}<td>{html.escape(name)}</td>"
                f"<td>{text}</td></tr>"
            )
        if not values:
            rows.append(f"<tr><th>{html.escape(node)}</th><td></td><td></td></tr>")
    table = (
        "<table class='table table-sm'><thead><tr><th>Node</th><th>Parameter</th>"
        f"<th>Value</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )
    created = datetime.now().strftime("%Y-%m-%d %H:%M")
    versions = (
        f"<p>Created on {created} with mne-nodes {version('mne-nodes')} and "
        f"MNE-Python {mne.__version__}.</p>"
    )
    report.add_html((table if rows else "") + versions, "Processing")


def write_overview(root: Path, created: list[Path]) -> Path:
    """Write a page linking all reports in a derivatives folder.

    ``created`` are the reports of the current run, which are listed first.
    """
    created = sorted(set(created))
    others = sorted(set(root.glob(f"sub-*/**/*_{REPORT_SUFFIX}.html")) - set(created))

    def links(paths: list[Path]) -> str:
        items = "".join(
            f'<li><a href="{html.escape(_relative_url(path, root))}">'
            f"{html.escape(path.stem.removesuffix(f'_{REPORT_SUFFIX}'))}</a></li>"
            for path in paths
        )
        return f"<ul>{items}</ul>"

    time = datetime.now().strftime("%Y-%m-%d %H:%M")
    text = f"<h2>Created on {time}</h2>{links(created)}"
    if others:
        text += f"<h2>Earlier reports</h2>{links(others)}"
    path = root / OVERVIEW_NAME
    path.write_text(
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width'><title>Reports</title>"
        "<style>:root{color-scheme:light dark}body{font-family:system-ui,sans-serif;"
        "max-width:50rem;margin:2rem auto;padding:0 1rem;line-height:1.7}</style>"
        f"</head><body><h1>Reports</h1>{text}</body></html>",
        encoding="utf-8",
    )
    return path


def _relative_url(path: Path, root: Path) -> str:
    from urllib.parse import quote

    return quote(path.relative_to(root.absolute()).as_posix())
