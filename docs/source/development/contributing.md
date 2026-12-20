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

## Sign the installers

Operating systems warn about applications that are not signed by a known
publisher. Signing needs a certificate, which costs money or needs an
application:

- **macOS:** A membership in the
  [Apple Developer Program](https://developer.apple.com/programs/) (99 USD a
  year) provides a "Developer ID Application" certificate. Signed and
  notarized applications open without a warning. The workflow does this when
  these repository secrets are set:

  | Secret | Value |
  | --- | --- |
  | `MACOS_CERTIFICATE` | The certificate with its private key, exported as `.p12` and Base64-encoded |
  | `MACOS_CERTIFICATE_PASSWORD` | The password of the `.p12` file |
  | `MACOS_CODESIGN_IDENTITY` | The name of the certificate, e.g. `Developer ID Application: Name (TEAMID)` |
  | `APPLE_ID` | The Apple account of the membership |
  | `APPLE_TEAM_ID` | The team ID of the membership |
  | `APPLE_APP_PASSWORD` | An [app-specific password](https://support.apple.com/102654) of that account |

  PyInstaller signs the application with the hardened runtime and the
  exceptions in `development/installers/entitlements.plist`. The build script
  signs the disk image, has Apple notarize it and staples the ticket to it.
- **Windows:** SmartScreen warns about installers that are unsigned or whose
  certificate has no reputation yet. A signature lets the reputation build up
  with downloads. [SignPath Foundation](https://signpath.org/) signs open
  source projects for free, from builds of the public repository in GitHub
  Actions. [Azure Artifact Signing](https://azure.microsoft.com/products/artifact-signing)
  costs about 10 USD a month and is only available to individual developers
  in the USA and Canada, and to organizations in some more countries. Sign the
  application and the installer; this is not set up yet.
- **Linux:** Package managers do not check the signature of packages that are
  installed from a file, so the packages are not signed.
