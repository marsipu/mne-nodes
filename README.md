# mne-nodes

<!-- Absolute links, since PyPI shows this file too. GitHub picks the logo of its theme. -->
<!-- The logo follows the heading, so that the line below the heading doesn't cross it. -->
<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/marsipu/mne-nodes/main/src/mne_nodes/resources/mne_nodes_logo_light.png">
  <img alt="mne-nodes logo" align="right" width="128" src="https://raw.githubusercontent.com/marsipu/mne-nodes/main/src/mne_nodes/resources/mne_nodes_logo_dark.png">
</picture>

**Build, run and reproduce MEG and EEG analyses with
[MNE-Python](https://mne.tools/stable/) by connecting nodes, with or without
programming.**

<!-- The documentation workflow updates the version, see development/bundled_mne.py. -->
[![MNE-Python version included in the standalone application](https://img.shields.io/endpoint?style=for-the-badge&url=https%3A%2F%2Fmarsipu.github.io%2Fmne-nodes%2F_static%2Fbundled-mne.json)](#standalone-application)

<!-- The start page of the documentation includes this section. Use absolute links. -->
<!-- --8<-- [start:status] -->
[![PyPI](https://img.shields.io/pypi/v/mne-nodes)](https://pypi.org/project/mne-nodes/)
[![License](https://img.shields.io/github/license/marsipu/mne-nodes)](https://github.com/marsipu/mne-nodes/blob/main/LICENSE)
[![Tests](https://github.com/marsipu/mne-nodes/actions/workflows/run_tests.yml/badge.svg)](https://github.com/marsipu/mne-nodes/actions/workflows/run_tests.yml)
[![Documentation](https://github.com/marsipu/mne-nodes/actions/workflows/docs.yml/badge.svg)](https://marsipu.github.io/mne-nodes/)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/marsipu/mne-nodes/main.svg)](https://results.pre-commit.ci/latest/github/marsipu/mne-nodes/main)

> **Note:** mne-nodes is still in active development. Analyses should
> generally work, but some features may still change, so please look over your
> results before relying on them. Your
> [bug reports](https://github.com/marsipu/mne-nodes/issues/new?template=bug_report.yml)
> and [feature requests](https://github.com/marsipu/mne-nodes/issues/new?template=feature_request.yml)
> are very welcome and help make mne-nodes better.
<!-- --8<-- [end:status] -->

<!-- GitHub shows the animation of its theme; elsewhere the dark one. -->
<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/overview.gif">
  <img alt="A pipeline in mne-nodes comparing evoked responses with two filter settings" src="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/overview-dark.gif">
</picture>

## Features

New to MNE-Python? Install the [standalone application](#standalone-application),
load an example dataset and follow the welcome tour. Already have your own scripts?
Turn your functions [into nodes](#your-python-functions-become-nodes) and let mne-nodes
take care of recordings, parameters and results.

### MNE-Python without writing code

Drag a connection to the canvas and choose from the nodes that fit the data. Parameters
are fields in the node, and the documentation of MNE-Python is one double-click away.
Plot any result with the plot functions of MNE-Python, or open it in the built-in Python
console. Datasets follow the [BIDS](https://bids.neuroimaging.io) standard.
[Build a pipeline](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/build-pipeline.gif">
  <img alt="Adding nodes by dragging connections to the canvas" src="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/build-pipeline-dark.gif">
</picture>

### Results that always match your parameters

mne-nodes saves the parameters and processing history with each result. If you change a
parameter, it marks everything that depends on it, and the next run computes only these
results again, for each recording. Outdated results are never mixed in silently: using
results with different parameters together is possible only if you allow it.
[How results are kept up to date](https://marsipu.github.io/mne-nodes/user-guide/derivatives.html#when-results-are-overwritten)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/change-parameter.gif">
  <img alt="Changing a parameter marks the dependent results, and Run updates only these" src="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/change-parameter-dark.gif">
</picture>

### Your Python functions become nodes

Write a plain Python function. It needs no base class, decorator or import of mne-nodes:

```python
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
```

Import it, and `raw` becomes an input and an output, and `threshold` a field in the node.
How a parameter is shown, e.g. its widget and default value, is configured in the application and
saved next to the code, so your function stays usable in any other script. Share your
nodes as a plugin or Python package.
[Create your own nodes](https://marsipu.github.io/mne-nodes/user-guide/function_importer.html)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/function-to-node.gif">
  <img alt="A Python function is imported and added as a node" src="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/function-to-node-dark.gif">
</picture>

### Compare analysis paths

Is a different filter better? Connect both to the same next node. Everything after them
runs once per path, and the results can be compared in one plot.
[Compare analysis routes](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#compare-analysis-routes)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/compare-routes.png">
  <img alt="Two filter settings run through the same nodes into one comparison plot" src="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/compare-routes-dark.png">
</picture>

### From one recording to several studies

Run the same pipeline for all recordings, average within groups such as patients and
controls, and add further datasets, each with its own parameters if needed. Recordings
can be processed in parallel, limited to the memory of your computer. If one fails, the
others continue, and you get an overview of all errors at the end.
[Several datasets](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#several-datasets)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/datasets-groups.png">
  <img alt="Two studies with groups of participants share one pipeline" src="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/datasets-groups-dark.png">
</picture>

### Reproducible without mne-nodes

Export the pipeline as a readable Python script that needs only MNE-Python and the
packages of your nodes, as a Jupyter notebook, or as a project with locked package
versions. This shortened example shows the main loop of a standalone script:

```python
for recording in RECORDINGS["meg"]:
    # filter_raw: Filter raw data.
    raw = read_raw(recording)
    raw = filter_raw(raw=raw, h_freq=40.0)

    # make_epochs: Create epochs.
    events = read_events(recording)
    epochs = make_epochs(raw=raw, events=events, event_id=EVENT_ID)
```

[Share and export pipelines](https://marsipu.github.io/mne-nodes/user-guide/sharing.html)

## Installation
### Standalone application
Download and run the installer of the latest release for your platform. No
Python installation is needed. The badge at the top shows the stable version of MNE-Python
that the current installers include.

| Platform | Download |
| --- | --- |
| Windows | [mne-nodes-windows-setup.exe](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-windows-setup.exe) |
| macOS (Apple silicon) | [mne-nodes-macos-arm64.dmg](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-macos-arm64.dmg) |
| Ubuntu, Debian | [mne-nodes-linux-amd64.deb](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-linux-amd64.deb) |
| Fedora, openSUSE | [mne-nodes-linux-x86_64.rpm](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-linux-x86_64.rpm) |

The installers are not signed, so your system warns about them:

- **Windows:** If the browser warns about the download, choose to keep it. If
  Windows shows "Windows protected your PC", choose **More info > Run anyway**.
  See [Install MNE-Nodes on Windows](https://marsipu.github.io/mne-nodes/installation.html#install-mne-nodes-on-windows)
  for details and Smart App Control.
- **macOS:** Drag `mne-nodes.app` into your Applications folder. macOS blocks
  it the first time: open it, choose **Done**, then allow it in
  **System Settings > Privacy & Security > Open Anyway**. See
  [Open MNE-Nodes on macOS](https://marsipu.github.io/mne-nodes/installation.html#open-mne-nodes-on-macos)
  for the steps and what to do if macOS reports the application as damaged.

The standalone application cannot install plugins that need additional Python
packages. See the [installation instructions](https://marsipu.github.io/mne-nodes/installation.html#standalone-application)
for how to install and update, older releases and development builds.

### Python environment
Install with [uv](https://docs.astral.sh/uv/) (recommended) or pip in an
existing Python environment, as described in the
[installation instructions](https://marsipu.github.io/mne-nodes/installation.html#python-environment).

## Start
Start the installed standalone application from the Start menu, the
Applications folder or the application menu, **or**

run `mne_nodes` in the terminal of the Python environment where you installed mne-nodes

**or**

run `python -m mne_nodes` from the terminal or configure your IDE to launch
the `mne_nodes` module. Install the package first, including for a source checkout.


## Documentation

The [documentation](https://marsipu.github.io/mne-nodes/) shows every step
with screenshots:

- [User guide](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html)
  for pipelines, data, plugins, your own nodes, and sharing
- [Developer guide](https://marsipu.github.io/mne-nodes/development/contributing.html)
  for architecture and contributor standards
- [Changelog](CHANGELOG.md) for the changes in each version

All screenshots and animations are generated from the application whenever the
documentation is deployed.

## Questions and Discussions
Ask questions and get help with your pipelines in the
[GitHub Discussions](https://github.com/marsipu/mne-nodes/discussions).

## Bug-Report/Feature-Request
Please report bugs on GitHub as an [issue](https://github.com/marsipu/mne-nodes/issues/new?template=bug_report.yml).
And if you got ideas on how to improve the pipeline or some feature-requests,
you are welcome to open an [issue](https://github.com/marsipu/mne-nodes/issues/new?template=feature_request.yml) as well.

## Contribute
Contributions on bug fixes and implementation of new features are very welcome.
Have a look at the [contributing guidelines](CONTRIBUTING.md) for more information on how to contribute.

## Acknowledgments
- mne-nodes is the successor of [mne_pipeline_hd](https://github.com/marsipu/mne_pipeline_hd) and takes some core ideas from it.
- This application serves as a GUI for [mne-python](https://mne.tools/stable/index.html).
- [mne-bids](https://mne.tools/mne-bids/) is used to read and write data in BIDS format and the tiny-bids-dataset is used for testing.
- [mne-bids-pipeline](https://mne.tools/mne-bids-pipeline/) served as inspiration for the processing steps and their implementation of bids-derivatives.
- Code from [NodeGraphQt](https://github.com/jchanvfx/NodeGraphQt) was used to implement the node-gui, under the [MIT License](src/mne_nodes/gui/node/nodegraphqt_license.md).
- The colorpalettes for light and dark theme are inspired from [PyQtDarkTheme](https://github.com/5yutan5/PyQtDarkTheme).
- The fonts are [Source Sans 3](https://github.com/adobe-fonts/source-sans) and [Source Code Pro](https://github.com/adobe-fonts/source-code-pro) by Adobe, under the SIL Open Font License 1.1.

## Usage of AI
For the development of the predecessor [mne_pipeline_hd](https://github.com/marsipu/mne_pipeline_hd) and during early development of mne-nodes, AI coding assistants where not available.
So most basic concepts where developed without AI assistance.
During the later stage in this repository, AI coding assistants were more and more extensively used to help develop features, fix bugs, write documentation, and review or create pull requests.
All code written with the assistance of AI is reviewed by the developers.

## License
The `mne-nodes` project is licensed under the [BSD\-3\-Clause license](LICENSE). It uses PySide6, which is licensed under the LGPL. When using [`qtpy`](https://github.com/spyder-ide/qtpy) with alternative Qt backends (e.g. PyQt6), the applicable licensing obligations are determined by the chosen backend.
