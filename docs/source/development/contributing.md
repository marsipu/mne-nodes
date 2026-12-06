<!-- This page shows the root CONTRIBUTING.md. Edit that file instead. -->
--8<-- "CONTRIBUTING.md"

## Build the standalone application

Build the one-folder application on the operating system where it will run;
PyInstaller does not cross-compile. Install uv and run:

```console
uv pip install --python python ".[freeze]"
python -m PyInstaller --noconfirm --clean mne-nodes.spec
```

The build requires the pinned MNE-Python 1.13.2 full PySide6 extra and
PyInstaller 6.22.3. The output is `dist/mne-nodes` on Windows and Linux and
`dist/mne-nodes.app` on macOS. It contains the executable, runtime files, and
bundled uv. GitHub Actions builds Windows, macOS, and Linux archives for
published releases and manual testing. Frozen runtime and plugin-lifecycle smoke
tests run during each build; scientific pipelines and full third-party plugin
compatibility still need platform-specific validation.
