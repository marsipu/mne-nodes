<!-- This page shows the root CONTRIBUTING.md. Edit that file instead. -->
--8<-- "CONTRIBUTING.md"

## Build the standalone application

Build the one-folder application on the operating system where it will run;
PyInstaller does not cross-compile. Install uv and run:

```console
python development/build_standalone.py
```

The script builds in a separate environment, `build/freeze-venv`, with only
mne-nodes and the `freeze` group installed. PyInstaller bundles the installed
versions, so your development environment would otherwise end up in the
build. The script then runs the smoke test (skip it with `--skip-smoke`).

Two dependency groups in `pyproject.toml` define the build:

- `bundle` lists the packages shipped in addition to mne-nodes and its
  dependencies, for example MNE extensions or plugins. Each of them and
  everything they depend on is collected completely, including package metadata,
  so plugins that only need bundled packages work in the standalone application.
  Bundled plugins are discovered like installed plugins.
- `freeze` adds PyInstaller to the `bundle` group.

The output is `dist/mne-nodes` on Windows and Linux and `dist/mne-nodes.app` on
macOS. It contains the executable and runtime files.
The smoke test checks that the executable starts, that process pools work and
that every bundled package can be imported; scientific pipelines still need platform-specific validation.
To update the build toolchain, change the dependency groups and run the
executable-build workflow on all supported platforms before merging.

## Build the installers

Build the installer for your platform from the application in `dist`:

```console
python development/build_installer.py
```

| Platform | Installer | Tool |
| --- | --- | --- |
| Windows | `mne-nodes-windows-setup.exe` | [Inno Setup 6](https://jrsoftware.org/isinfo.php) |
| macOS | `mne-nodes-macos-arm64.dmg` | `hdiutil`, part of macOS |
| Linux | `mne-nodes-linux-amd64.deb`, `mne-nodes-linux-x86_64.rpm` | [nfpm](https://nfpm.goreleaser.com/install/) |

Their configuration is in `development/installers`. The Windows installer
uninstalls an earlier version before it installs, so no files of the old
version remain. Never change its `AppId`, which identifies installed versions.
The Linux packages install to `/opt/mne-nodes`, and the package manager
removes the old version on updates. The disk image on macOS contains the
application and a link to the Applications folder.

`--check` tests the installer: it installs the application, installs it again
as an update, runs it and uninstalls it. On Windows and Linux, this replaces an
installed MNE-Nodes, so it is meant for CI.

The GitHub Actions workflow builds and checks the installers for Windows, Linux
and macOS (Apple silicon) for published releases and when started manually,
and attaches them to the release. The download links in the documentation
point to the latest release, so keep the installer names.

The installers are not signed, so Windows and macOS warn when they are
opened. The [installation instructions](../installation.md#standalone-application)
explain how users open them anyway.
