# Installation

## Standalone application

Release builds are available as operating-system-specific archives on the
[GitHub Releases page](https://github.com/marsipu/mne-nodes/releases). Download
and extract the archive for your platform, then launch `mne-nodes` (or
`mne-nodes.exe` on Windows, or open `mne-nodes.app` on macOS). No separate
Python or MNE installation is needed. On macOS, the archive is only provided for
Apple silicon, because some scientific packages no longer support Intel Macs.
On an Intel Mac, install MNE-Nodes into a
[Python environment](#python-environment) instead.
Manual CI builds can be downloaded from the workflow's artifacts.
The macOS builds are not signed or notarized, so macOS may require you to
approve the app in Privacy & Security before opening it.

The standalone application cannot install Python packages. Add plugins that
only need the bundled packages from their folder with
**Plugins > Add Plugin...**. If a plugin needs packages that are not included,
the application lists them before adding it. For such plugins, install
MNE-Nodes into a Python environment as described below.

## Python environment

You need Python 3.11 or newer. We recommend a fresh environment. PySide6 is
the preferred Qt binding. It is installed with MNE-Nodes, and MNE-Nodes uses it
even if other bindings such as PyQt5 are present. To use PyQt6 instead, install
it and set the environment variable `QT_API=pyqt6` before starting MNE-Nodes.
Run the commands below in a terminal with that environment activated.

## Install

We recommend [uv](https://docs.astral.sh/uv/getting-started/installation/):

```console
uv pip install --python python mne-nodes
```

| To get | Run |
| --- | --- |
| The latest pre-release | `uv pip install --python python --upgrade --prerelease allow mne-nodes` |
| The development version | `uv pip install --python python git+https://github.com/marsipu/mne-nodes.git@main` |
| An update of a release | `uv pip install --python python --upgrade mne-nodes` |

Alternatively, install with `python -m pip install mne-nodes` and update with
`python -m pip install --upgrade mne-nodes`. In-app package management uses uv
when it is available on `PATH`, and otherwise uses that Python environment's pip.

## Start

```console
mne_nodes
```

`python -m mne_nodes` works as well.


## Welcome Tour
On the first start, a welcome tour walks you through a small pipeline. It can
download the MNE sample data, which are about 1.2 GB. Restart it any time with
**Help > Restart Welcome Tour**. Your open pipeline and dataset are not changed
by the tour and are reopened when it ends.

Next: [Build and run a pipeline](user-guide/pipelines.md).

Processing functions come from [plugins](user-guide/plugins.md).

To contribute to mne-nodes itself, see [Contributing](development/contributing.md).
