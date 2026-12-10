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

MNE-Nodes needs Python 3.11 or newer. PySide6 is the only supported Qt
binding and is installed with MNE-Nodes. MNE-Nodes selects it by default, even
if PyQt5 is also installed, unless you set the `QT_API` environment variable
yourself. Use a fresh environment to avoid conflicts with other Qt bindings.

Pick the case that fits your situation. All commands run in a terminal (on
Windows, PowerShell).

| Your situation | Use |
| --- | --- |
| Python is not installed | [uv](#no-python-installed) |
| You already have Python | [pip](#with-pip) or [uv](#with-uv) |
| You have an MNE-Python environment | [Existing MNE environment](#existing-mne-environment) |

### No Python installed

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which
can also download Python itself:

```console
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Restart the terminal, then create an environment and install MNE-Nodes:

```console
uv venv --python 3.12 mne-nodes-env
uv pip install --python mne-nodes-env mne-nodes
```

Activate the environment (`source mne-nodes-env/bin/activate` on macOS/Linux,
`mne-nodes-env\Scripts\activate` on Windows) before [starting](#start).
Alternatively, install Python from [python.org](https://www.python.org/downloads/)
and follow [With pip](#with-pip).

### Existing MNE environment

If you freshly installed MNE-Python following the
[MNE installation guide](https://mne.tools/stable/install/index.html), activate
that environment (e.g. `conda activate mne`) and install with pip:

```console
python -m pip install mne-nodes
```

If that environment contains PyQt5, MNE-Nodes still uses PySide6. If you run
into Qt problems, remove PyQt5 (`python -m pip uninstall PyQt5`) or create a
new environment.

### With pip

Create and activate a virtual environment, then install:

```console
python -m venv mne-nodes-env
source mne-nodes-env/bin/activate  # Windows: mne-nodes-env\Scripts\activate
python -m pip install mne-nodes
```

Update with `python -m pip install --upgrade mne-nodes`.

### With uv

Inside an activated environment, or any Python environment passed with
`--python`:

```console
uv pip install --python python mne-nodes
```

| To get | Run |
| --- | --- |
| The latest pre-release | `uv pip install --python python --upgrade --prerelease allow mne-nodes` |
| The development version | `uv pip install --python python git+https://github.com/marsipu/mne-nodes.git@main` |
| An update of a release | `uv pip install --python python --upgrade mne-nodes` |

In-app package management uses uv when it is available on `PATH`, and
otherwise uses that Python environment's pip.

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
