<!-- This page shows the root CONTRIBUTING.md. Edit that file instead. -->
--8<-- "CONTRIBUTING.md"

## Build the standalone application

Build the one-folder application on the operating system where it will run;
PyInstaller does not cross-compile. Install uv and run:

```console
uv pip install --python python . --group freeze
python -m PyInstaller --noconfirm --clean mne-nodes.spec
python development/run_frozen_smoke.py dist
```

Two dependency groups in `pyproject.toml` define the build:

- `bundle` lists the packages shipped in addition to mne-nodes and its
  dependencies, for example MNE extensions or plugins. Each of them and
  everything they depend on is collected completely, including package metadata,
  so plugins that only need bundled packages work in the standalone application.
  Bundled plugins are discovered like installed plugins.
- `freeze` adds PyInstaller to the `bundle` group.

The output is `dist/mne-nodes` on Windows and Linux and `dist/mne-nodes.app` on
macOS. It contains the executable and runtime files. GitHub Actions builds
Windows, macOS, and Linux archives for published releases and manual testing.
The smoke test checks that the executable starts and that every bundled package
can be imported; scientific pipelines still need platform-specific validation.
To update the build toolchain, change the dependency groups and run the
executable-build workflow on all supported platforms before merging.
