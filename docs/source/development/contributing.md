<!-- This page shows the root CONTRIBUTING.md. Edit that file instead. -->
--8<-- "CONTRIBUTING.md"

## Build the standalone application

Build the one-folder application on the operating system where it will run;
PyInstaller does not cross-compile. Install uv and run:

```console
uv pip install --python python ".[freeze]"
python -m PyInstaller --noconfirm --clean mne-nodes.spec
```

The build dependencies and their tested versions are declared in the `freeze`
optional dependencies in `pyproject.toml`. The output is `dist/mne-nodes` on
Windows and Linux and `dist/mne-nodes.app` on macOS. It contains the executable,
runtime files, and bundled uv. GitHub Actions builds Windows, macOS, and Linux
archives for published releases and manual testing. Frozen runtime and
plugin-lifecycle smoke tests run during each build; scientific pipelines and
full third-party plugin compatibility still need platform-specific validation.
To update the build toolchain, change the `freeze` dependencies and run the
executable-build workflow on all supported platforms before merging.
