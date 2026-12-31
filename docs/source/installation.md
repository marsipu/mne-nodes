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
  Uninstall it in **Settings > Apps**. If Windows warns about the installer,
  see [Install MNE-Nodes on Windows](#install-mne-nodes-on-windows).
- **macOS:** Open the disk image and drag `mne-nodes.app` onto the
  `Applications` folder next to it. The first time you open it, allow it as
  described in [Open MNE-Nodes on macOS](#open-mne-nodes-on-macos).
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

The installers are not signed, so Windows and macOS warn about them, as
described below.

On macOS, the installer is only provided for Apple silicon, because some
scientific packages no longer support Intel Macs. On an Intel Mac, install
MNE-Nodes into a [Python environment](#python-environment) instead.

### Install MNE-Nodes on Windows

MNE-Nodes is not signed with a code signing certificate, so Windows does not
know it yet and may warn you while you download and install it:

1. **Browser:** The browser may report that `mne-nodes-windows-setup.exe` is
   not commonly downloaded or may be unsafe. In Edge, choose **...** next to
   the download, then **Keep**, **Show more** and **Keep anyway**. In Chrome,
   open the downloads and choose **Keep** or **Download anyway**.
2. **SmartScreen:** When you run the installer, Windows may show "Windows
   protected your PC". Choose **More info**, check that the app is
   `mne-nodes-windows-setup.exe`, and choose **Run anyway**.

If **Run anyway** is missing, your organization may have disabled it, e.g. on
computers managed by a university. Ask your IT department, or install MNE-Nodes
into a [Python environment](#python-environment) instead.

If Windows reports that **Smart App Control** blocked the installer or
MNE-Nodes, it cannot be allowed for single applications. Install MNE-Nodes
into a [Python environment](#python-environment), or turn Smart App Control
off in **Windows Security > App & browser control > Smart App Control
settings**. This removes its protection for all applications, and on some
versions of Windows, it can only be turned on again by reinstalling Windows.

Only allow installers you downloaded from the
[MNE-Nodes releases](https://github.com/marsipu/mne-nodes/releases).

### Open MNE-Nodes on macOS

MNE-Nodes is not signed by Apple, which would need a paid membership, so
macOS blocks it the first time you open it. Allow it once for each version you
install:

1. Open `mne-nodes.app` in your Applications folder. macOS reports that it
   could not verify that the application is free of malware. Choose **Done**,
   not **Move to Trash**.
2. Open **System Settings > Privacy & Security** and scroll down to
   **Security**. Next to the message that "mne-nodes" was blocked, choose
   **Open Anyway**. The button is shown for about an hour after you tried to
   open the application.
3. Confirm with your password or Touch ID and choose **Open Anyway** in the
   dialog that follows.

From then on, MNE-Nodes opens like any other application. Since macOS 15
Sequoia, opening it with **Control-click > Open** no longer skips the check.

If macOS reports that the application "is damaged and can't be opened", or
**Open Anyway** is not shown, remove the mark that macOS sets on downloaded
files. Run this in the **Terminal** application:

```console
xattr -dr com.apple.quarantine /Applications/mne-nodes.app
```

Do this only for an application you downloaded from the
[MNE-Nodes releases](https://github.com/marsipu/mne-nodes/releases).

### Plugins in the standalone application

The standalone application cannot install Python packages. Add plugins that
only need the bundled packages from their folder with
**Plugins > Add Plugin...**. If a plugin needs packages that are not included,
the application lists them before adding it. For such plugins, install
MNE-Nodes into a Python environment as described below.

Besides MNE-Python with its optional dependencies, the application includes
these packages for plugins and
[code nodes](user-guide/pipelines.md#write-code-in-a-node):

| Package | Purpose |
| --- | --- |
| [MNE-BIDS](https://mne.tools/mne-bids/) | Read and write BIDS datasets |
| [autoreject](https://autoreject.github.io/) | Reject and repair bad epochs |
| [MNE-ICALabel](https://mne.tools/mne-icalabel/) | Label ICA components automatically |
| [MNE-NIRS](https://mne.tools/mne-nirs/) | Analyze fNIRS data |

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

This installs only what MNE-Nodes itself needs. Add other packages you want to use
in plugins and [code nodes](user-guide/pipelines.md#write-code-in-a-node), e.g. the
optional dependencies of MNE-Python for further file formats:

```console
uv pip install --python python "mne[full-pyside6]" autoreject
```

## Start

```console
mne_nodes
```

`python -m mne_nodes` works as well.


## Welcome Tour
On the first start, a welcome tour walks you through a small pipeline. Choose
one of the [example datasets](user-guide/data.md#example-datasets) for it. The
dialog shows which are already on your computer. With a slow internet
connection, use the tiny BIDS data, which need no download. Restart the tour any
time with
**About > Restart Welcome Tour**. Your open pipeline and dataset are not changed
by the tour and are reopened when it ends.

Next: [Build and run a pipeline](user-guide/pipelines.md).

Processing functions come from [plugins](user-guide/plugins.md).

To contribute to mne-nodes itself, see [Contributing](development/contributing.md).
