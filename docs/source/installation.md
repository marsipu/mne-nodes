# Installation

## Standalone application

Release builds are available as operating-system-specific archives on the
[GitHub Releases page](https://github.com/marsipu/mne-nodes/releases). Download
and extract the archive for your platform, then launch `mne-nodes` (or
`mne-nodes.exe` on Windows, or open `mne-nodes.app` on macOS); macOS archives
are provided for Apple silicon and Intel. No separate Python or MNE installation
is needed.
Manual CI builds can be downloaded from the workflow's artifacts.
The macOS builds are not signed or notarized, so macOS may require you to
approve the app in Privacy & Security before opening it.

The bundled application works offline for normal use. Installing a plugin that
needs Python packages requires an internet connection; bundled uv downloads a
private, compatible Python runtime and installs packages in a separate
user-owned location. The application bundle and its MNE version are not changed.
Plugin requirements that conflict with the bundled core or another installed
plugin are rejected rather than changing those package versions.

## Python environment

You need Python 3.11 or newer and a working
[MNE-Python installation](https://mne.tools/stable/install/index.html).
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
