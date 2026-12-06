# Installation

You need Python 3.11 or newer and a working
[MNE-Python installation](https://mne.tools/stable/install/index.html).
Run the commands below in a terminal with that environment activated.

## Install

```console
python -m pip install mne-nodes
```

| To get | Run |
| --- | --- |
| The latest pre-release | `python -m pip install --upgrade --pre mne-nodes` |
| The development version | `python -m pip install git+https://github.com/marsipu/mne-nodes.git@main` |
| An update of a release | `python -m pip install --upgrade mne-nodes` |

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
