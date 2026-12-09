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
macOS. It contains the executable and runtime files. The GitHub Actions
workflow builds the Windows, Linux and macOS (Apple silicon) archives for
published releases and when started manually.
The smoke test checks that the executable starts, that process pools work and
that every bundled package can be imported; scientific pipelines still need platform-specific validation.
To update the build toolchain, change the dependency groups and run the
executable-build workflow on all supported platforms before merging.
