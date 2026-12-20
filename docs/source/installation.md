# Installation

## Standalone application

The standalone application runs without a separate Python or MNE installation.
Download the installer of the latest release for your platform:

| Platform | Download |
| --- | --- |
| Windows | [mne-nodes-windows-setup.exe](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-windows-setup.exe) |
| macOS (Apple silicon) | [mne-nodes-macos-arm64.dmg](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-macos-arm64.dmg) |
| Ubuntu, Debian | [mne-nodes-linux-amd64.deb](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-linux-amd64.deb) |
| Fedora, openSUSE | [mne-nodes-linux-x86_64.rpm](https://github.com/marsipu/mne-nodes/releases/latest/download/mne-nodes-linux-x86_64.rpm) |

- **Windows:** Run the installer. It installs MNE-Nodes for your user account,
  which needs no administrator rights, and adds it to the Start menu. Choose
  **Install for all users** in the first dialog to install it for everyone.
  Uninstall it in **Settings > Apps**.
- **macOS:** Open the disk image and drag `mne-nodes.app` onto the
  `Applications` folder next to it.
- **Linux:** Install the package with your package manager, which also
  installs the graphics libraries it needs, e.g.
  `sudo apt install ./mne-nodes-linux-amd64.deb` or
  `sudo dnf install ./mne-nodes-linux-x86_64.rpm`. Start MNE-Nodes from the
  application menu or with `mne-nodes`. The packages need a recent
  distribution, e.g. Ubuntu 24.04 or newer.

To update, install the new version the same way. On Windows and Linux, the
installer removes the previous version first; on macOS, confirm to replace
the application. Your settings and data are kept.

Installers of older releases and pre-releases are on the
[GitHub Releases page](https://github.com/marsipu/mne-nodes/releases).
Builds of the development version can be downloaded as artifacts of the
[build workflow runs](https://github.com/marsipu/mne-nodes/actions/workflows/build_executable.yml)
when you are signed in to GitHub.

The installers are not signed yet, so your system may warn you:

- **Windows:** SmartScreen may show "Windows protected your PC". Choose
  **More info > Run anyway**.
- **macOS:** If macOS reports that it cannot verify the application, open
  **System Settings > Privacy & Security** and choose **Open Anyway** next to
  the message about MNE-Nodes.

On macOS, the installer is only provided for Apple silicon, because some
scientific packages no longer support Intel Macs. On an Intel Mac, install
MNE-Nodes into a [Python environment](#python-environment) instead.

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
