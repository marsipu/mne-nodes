# mne-nodes

<!-- Absolute links, since PyPI shows this file too. GitHub picks the logo of its theme.
     The logo follows the heading, so that the line below the heading doesn't cross it. -->
<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/marsipu/mne-nodes/main/src/mne_nodes/resources/mne_nodes_logo_light.png">
  <img alt="mne-nodes logo" align="right" width="128" src="https://raw.githubusercontent.com/marsipu/mne-nodes/main/src/mne_nodes/resources/mne_nodes_logo_dark.png">
</picture>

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

<!-- GitHub shows the screenshot of its theme; elsewhere the dark one. -->
<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/pipeline.png">
  <img alt="Generated example workflow in mne-nodes" src="https://marsipu.github.io/mne-nodes/_static/screenshots/linux/pipeline-dark.png">
</picture>

## Documentation

The [documentation](https://marsipu.github.io/mne-nodes/) shows every step
with screenshots:

- [User guide](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html)
  for pipelines, data, plugins, your own nodes, and sharing
- [Developer guide](https://marsipu.github.io/mne-nodes/development/contributing.html)
  for architecture and contributor standards
- [Changelog](CHANGELOG.md) for the changes in each version

The screenshot above is generated from the application whenever the
documentation is deployed.

## A Node-GUI for [mne-python](https://mne.tools/stable/index.html)
This is a GUI to facilitate offline neurophysiological data processing with mne-python by visualizing the data-flow with nodes.
The goal is to make mne-python accessible for users with little to no programming experience, but also to provide a tool for more experienced users to quickly set up and test processing pipelines for their data.
It is designed to be easily extendable and subsequently all processing functionality should be moved out of this app to be developed and curated separately in the end.
This package is supposed to be the successor of [mne_pipeline_hd](https://github.com/marsipu/mne_pipeline_hd) and takes some core ideas from it.

## Installation
### Standalone application
Download and run the installer of the latest release for your platform. No
Python installation is needed.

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
