# Share pipelines and plugins

## Share a pipeline

Save or export the pipeline from the **File** menu.

![The File menu with the export entries](../_static/screenshots/linux/file-menu.png)

| Menu entry | Creates | Use it to |
| --- | --- | --- |
| **Save Pipeline** / **Save Pipeline As...** | `.json` | Reopen the pipeline in mne-nodes |
| **Export Python Script...** | `.py` | Run the pipeline without the application |
| **Export Jupyter Notebook...** | `.ipynb` | Run it step by step in a notebook |
| **Export Complete Project...** | `.zip` | Pass on code, `pipeline.json`, `pyproject.toml` with the dependencies, and local plugins |

Every export asks whether the script prints plain or rich-formatted progress.
None of these files contain recordings or a Python environment: the recipient
selects the BIDS dataset and installs the plugins. In the unpacked project,
`uv run pipeline.py` installs the dependencies listed in `pyproject.toml` and
runs the pipeline.

!!! warning "Check before you share"
    Exports can contain local paths and participant identifiers. The ZIP copies
    local plugin folders completely, so keep private files out of them.

## Share a plugin

The simplest way is to pass on the plugin folder. The recipient adds the
folder with **Plugins > Add Plugin...**. This also works in the standalone
application.

To share it as a Python package, e.g. on PyPI, choose
**Plugins > Manage Plugins > Make Package...** for the plugin and fill in the
package details.

![The plugin package dialog](../_static/screenshots/linux/plugin-package.png)

This copies the plugin into a new project folder with a `pyproject.toml` and
uses the copy from then on. Other files of the plugin folder, such as helper
modules, are not copied; add them to the package yourself. Initializing Git
and installing the package are optional. Nothing is committed or uploaded.
A package can be shared in these ways:

| Share | The recipient |
| --- | --- |
| The project folder | Runs `uv pip install --python python .` in it, or adds the folder with **Add Plugin...** |
| A wheel from `dist/` | Runs `uv pip install --python python <wheel-file>` |
| A GitHub repository | Enters its URL in **Add Plugin...** |
| PyPI | Runs `uv pip install --python python <package-name>` |

Build the wheel in the project folder:

```console
uv pip install --python python build twine
python -m build
python -m twine check dist/*
```

Before a release, check the name, version, license, and dependencies in
`pyproject.toml`, and test an installation of the built wheel. pip can be used
instead of uv; see [installation](../installation.md). Tools such as FreeSurfer
are not installed by either package manager and need their own instructions.

mne-nodes never uploads anything. Publishing to GitHub or PyPI is your own
step with your own tools.
