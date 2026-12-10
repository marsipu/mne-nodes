# Installation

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
**Help > Restart Welcome Tour**.

Next: [Build and run a pipeline](user-guide/pipelines.md).

Processing functions come from [plugins](user-guide/plugins.md).

To contribute to mne-nodes itself, see [Contributing](development/contributing.md).
