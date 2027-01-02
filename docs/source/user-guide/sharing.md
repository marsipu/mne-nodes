# Share pipelines and plugins

## Share a pipeline

Save the pipeline with **File > Save Pipeline** or **Save Pipeline As...**
as a `.json` file to reopen it in mne-nodes. To run it elsewhere, choose
**File > Export Pipeline...** (`Ctrl+E`) and the kind of export.

![The export dialog](../_static/screenshots/linux/export-dialog.png#only-light)
![The export dialog](../_static/screenshots/linux/export-dialog-dark.png#only-dark)

| Export as | Creates | Use it to |
| --- | --- | --- |
| **Python script** | `.py` | Run the pipeline without the application, with provenance |
| **Jupyter notebook** | `.ipynb` | Run it step by step in a notebook |
| **Standalone Python script** | `.py` | Run it with MNE-Python and the plugins only, without mne-nodes (see [Standalone scripts](#standalone-scripts)) |
| **Project** | `.zip` | Pass on code, `pipeline.json`, `pyproject.toml` with the dependencies, and local plugins |

For a project, **Lock all package versions (reproducible)** also locks the
current Python package versions and the hashes of their published wheels (see
[Reproducible projects](#reproducible-projects)).

The exported code contains only the analysis steps: one loop over the selected
recordings that loads data, calls the pipeline's nodes and saves their results.
With **Comment the code of each node**, a comment with the node's name and the
summary of its function starts the code of each node.

```python
from mne_nodes.backend.pipeline_script import Pipeline

pipeline = Pipeline(r"C:\pipelines\my_pipeline.json")
nodes = pipeline.nodes

# Process each selected recording of 'meg'.
for recording in pipeline.recordings("meg"):
    # filter_raw: Filter the raw data.
    raw = recording.load_raw()
    raw = nodes.filter_raw(raw=raw)
    recording.save(raw)

    # make_epochs: Make epochs from the raw data.
    events = recording.load_events()
    epochs = nodes.make_epochs(raw=raw, events=events)
    recording.save(epochs)

pipeline.finish()
```

`nodes` holds a function for each node of the pipeline, named like the node.
Names that are not valid in Python are written with underscores, e.g.
`nodes.filter_raw_1` for the node `filter_raw-1`. These functions take care of
parameters, conditions, progress output and provenance, so you can edit the loop
like any other script.
Where one result feeds several functions, `copy()` keeps them from changing each
other's data. Intermediate results stay in memory until the loop moves to the
next recording. If long pipelines run out of memory, turn on
**Free memory early** in the [settings](settings.md); exported code then deletes
each result after its last use, and recordings are loaded again when needed
instead of being kept.

The Python script and notebook require mne-nodes and the plugins in a compatible
Python environment. They refer to the current pipeline JSON by its absolute
path and read its parameters when run, so later changes to that file can change
the results. The script also reads the current selection for each selection type
included at export time. The notebook instead fixes the selected items in its
cells at export time; changing the selection in the JSON does not change those
items. Group membership is still read when the notebook runs. Both use local
mne-nodes settings for data and output paths. Keep the pipeline file and settings
available, or use the ZIP to share a snapshot of the pipeline configuration.

For the ZIP, extract the files and run `uv run pipeline.py`, which installs the
dependencies listed in `pyproject.toml`. Put the BIDS dataset in the extracted `data` folder, or
set `MNENODES_BIDS_ROOT` to its location before running. The project writes
derivatives inside the extracted folder. Recordings, a Python
environment, external software and dependencies of local plugins are not
included; install those separately. Review the requirements and plugin versions
before sharing or rerunning the project.

### Standalone scripts

A standalone script needs only the packages the pipeline uses, e.g. MNE-Python,
MNE-BIDS and the plugins; it doesn't import mne-nodes. Everything mne-nodes
looks up when a pipeline runs is written into the script at export: the
parameters that differ from the functions' defaults, the selected recordings and
groups, event IDs, the conditions each node runs for and the paths of the
dataset. Reading and saving results is written out with MNE's functions, and
the nodes are imported from their plugins.
[Reports](pipelines.md#create-reports) are written with `mne.Report`. They contain the
script instead of a list of parameters, open in the browser if there is only one, and get
no overview page. Reports per group need **Save** turned on for the results they show. The
buttons to [save or hide plots](derivatives.md#save-plots) are left out, as they need
mne-nodes:

```python
from my_plugin import compute_evoked, filter_raw, make_epochs

BIDS_ROOT = Path(r"C:\data\my_study")
# The results of this script, apart from those of mne-nodes
RESULTS_ROOT = Path(r"C:\data\my_study\derivatives\my_pipeline-standalone")

# The recordings, by data type
RECORDINGS = {"meg": ["sub-01_task-audvis_meg.fif"]}

# The conditions compute_evoked runs for
COMPUTE_EVOKED_CONDITIONS = [
    Condition("auditory", events=["Auditory"]),
    Condition("visual", events=["Visual"]),
]

...

for recording in RECORDINGS["meg"]:
    # filter_raw: Filter raw data.
    raw = read_raw(recording)
    raw = filter_raw(raw=raw, h_freq=40.0)

    # make_epochs: Create epochs.
    events = read_events(recording)
    epochs = make_epochs(raw=raw, events=events, event_id=EVENT_ID)

    # compute_evoked: Average the trials of a condition.
    evoked = {
        condition.name: compute_evoked(epochs=epochs, condition=condition)
        for condition in COMPUTE_EVOKED_CONDITIONS
    }
    save_each(
        evoked,
        lambda data, path: mne.write_evokeds(path, data, overwrite=True),
        recording,
        suffix="ave",
        extension=".fif",
        description="computeEvoked",
    )
```

Results per condition or route are dictionaries, keyed by condition or route.
Nodes receive a small `Condition` class defined in the script, which selects the
trials of a condition like the one mne-nodes passes. Converging routes are
written out one after the other. Local plugins are imported from their folders,
which the script adds to `sys.path`; installed plugins must be installed where
the script runs.

The script saves its results to `RESULTS_ROOT`, which you can change at its top.
They use the file names of mne-nodes, but have no provenance, so mne-nodes
doesn't treat them as up to date. The script doesn't skip results that exist
and doesn't check the environment. Nodes that run FreeSurfer or other commands
can't be exported this way yet; the export lists such problems.

### Reproducible projects

The reproducible export records the current versions of mne-nodes, the Qt
binding, plugins and their declared Python dependencies. It resolves hashes for
the published wheels of these versions from the package index in your uv
configuration, and requires network access and uv during export. Editable,
direct-URL and GitHub plugin installations cannot be locked this way. Install
published wheels instead; local plugins must have a `pyproject.toml` with static
dependencies. Before asking for a file name, the project export checks for such
problems, e.g. a missing plugin file or an editable installation, and list all of
them. Export also stops with a message if a required version or wheel is
unavailable, or if the running mne-nodes or plugin code is not loaded from its
installed distribution.

On a machine with the same operating system, CPU architecture and Python patch
version, create a fresh virtual environment and install the locked packages:

```console
python -m venv .venv
python -m pip install --require-hashes -r requirements.txt
python pipeline.py
```

Use the virtual environment's Python for the last two commands. The script checks
the platform and installed versions before running. The ZIP does not contain the
packages and installation requires network access. Neither the dataset nor
external software is checked or bundled: provide the same data, FreeSurfer
installation, and other external resources yourself. Randomness, numerical
libraries, hardware, and undeclared plugin dependencies can still change results.
The installed environment might use different builds of the same package versions
than the downloadable wheels. This is not a guarantee of identical output across
machines.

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

![The plugin package dialog](../_static/screenshots/linux/plugin-package.png#only-light)
![The plugin package dialog](../_static/screenshots/linux/plugin-package-dark.png#only-dark)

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
| A [GitHub release](#release-on-github) | Downloads the wheel and runs `uv pip install --python python <wheel-file>` |
| PyPI | Runs `uv pip install --python python <package-name>` |

### Test the plugin

The standard test shows that the nodes of a plugin work. Plugins you publish have to pass
it, for others it is optional. mne-nodes only adds plugins from public GitHub repositories
if the workflow below passed on the main branch. The test starts mne-nodes with the installed plugin, loads
a public dataset, runs the nodes of the plugin and saves their plots.

Choose **Test...** in **Plugins > Manage Plugins** to run it. If the package is not
installed yet, mne-nodes offers to install it, linked to your project folder. Afterwards,
the **Summary** shows whether the plugin passed and why nodes failed, and **Open Folder**
opens the folder with the plots. You can also install the plugin and run the same test in
a terminal in the project folder:

```console
uv pip install --python python .
python -m mne_nodes.plugin_check --all-nodes
```

Many plugins need nothing else. The nodes are added to one pipeline with a recording of the
small **Tiny BIDS data**. Each input is connected to the dataset or to a node that is already
in the pipeline and has a fitting output. If there is none, the test provides epochs, evoked
responses, noise covariances, ICAs and forward solutions.

The test fails if the plugin can't be loaded, a node fails, an input has no data or a plot
node makes no plot. It goes on after errors. The folder `plugin-check` then contains the
plots and a summary with all failed nodes. Your settings and datasets are not changed.

On GitHub, the workflow `.github/workflows/test.yml` runs the same test for each pull
request and each change of the branch `main`. The plots can be downloaded from the page of
the run.

#### Nodes that need other settings or data

If nodes don't work with their default parameters or should be tested with meaningful data,
save a pipeline with them:

1. Select one of the [example datasets](data.md#example-datasets), preferably the MNE
   sample data.
2. Build a pipeline with the nodes of your plugin. Results that can be plotted are easier
   to check with a [**plot** node](pipelines.md#plot-data).
3. Save the pipeline in the folder `tests/pipelines` of the project. You can add several.
4. If a pipeline uses [conditions](conditions.md), groups or only some recordings, copy
   `code/mne-nodes/dataset.json` of the dataset to the same folder. Otherwise, all
   recordings are used.

These pipelines run on their own, and only the other nodes are added to the common one.
Without `--all-nodes`, only your pipelines are tested.

If an input needs data of another kind, provide it in the file `tests/node_data.py`, which
can also set parameters and skip nodes. Each part of it is optional:

```python
import numpy as np

# Nodes that can't be tested, with the reason
SKIPPED = {"run_freesurfer": "Needs FreeSurfer"}


def inputs(node):
    """Return functions that create the data of inputs, by the name of the input."""
    if node == "apply_weights":
        return {"weights": lambda: np.ones(8)}
    return {}


def parameters(node):
    """Return values for parameters."""
    return {"n_components": 2} if node == "reduce_dimensions" else {}
```

#### Add your own test files

The Tiny BIDS data contain only MEG and EEG. For nodes that need something else, e.g. a
NIRS recording, add a file to the project:

1. Save it in the folder `tests/data`. Keep it small, e.g. a few channels and seconds. In
   a public repository everyone can download it, so it must be anonymized and you need
   the right to share it.
2. Read it in `tests/node_data.py` and return it for each node that needs it. Nodes you
   don't list get the MEG and EEG data if their inputs fit:

    ```python
    from pathlib import Path

    import mne

    DATA = Path(__file__).parent / "data"


    def nirs():
        return mne.io.read_raw_snirf(DATA / "nirs.snirf", preload=True)


    def inputs(node):
        if node in ("optical_density", "scalp_coupling_index"):
            return {"raw": nirs}
        return {}
    ```

3. Commit the file with the project, so that the test on GitHub finds it. It does not
   become part of the package users install.

### Name of the package

If you publish a plugin on GitHub or PyPI, the names of its package and repository must
start with `mne-nodes_`, e.g. `mne-nodes_example`, so that users recognize and find it.
mne-nodes doesn't add public plugins with other names.
**Make Package...** suggests such a name. PyPI treats `mne-nodes-example` as the same
name, so both are accepted. In mne-nodes, only the short name of the plugin is shown.

Plugins you don't publish can have any name.

### Release on GitHub

The project contains a workflow, `.github/workflows/release.yml`, that builds the plugin
for each release on GitHub:

1. Set the new version in `pyproject.toml` and push the project to GitHub.
2. [Create a release](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
   with the version as its tag, e.g. `v0.1.0`.

After the workflow has finished, the wheel is attached to the release. It fails and
attaches nothing if the tag doesn't match the version. Plugins in public repositories or
on PyPI also have to pass the [test](#test-the-plugin), and their
[names](#name-of-the-package) have to start with `mne-nodes_`.

### Release on PyPI

The same workflow can also upload each release to [PyPI](https://pypi.org), so that
users can install the plugin by its name. PyPI recognizes the workflow as a
[trusted publisher](https://docs.pypi.org/trusted-publishers/), so you need no password
or token on GitHub. Set this up once:

1. [Create an account](https://pypi.org/account/register/) on PyPI, confirm your email
   address and enable two-factor authentication.
2. Open [**Publishing**](https://pypi.org/manage/account/publishing/) in your account
   and add a pending publisher for GitHub:

    | Field | Value |
    | --- | --- |
    | PyPI Project Name | The `name` in `pyproject.toml`, e.g. `mne-nodes_example` |
    | Owner | Your user or organization name on GitHub |
    | Repository name | The name of the repository, e.g. `mne-nodes_example` |
    | Workflow name | `release.yml` |
    | Environment name | `pypi` |

3. In the repository on GitHub, open **Settings > Secrets and variables > Actions >
   Variables** and add the repository variable `PUBLISH_TO_PYPI` with the value `true`.

From then on, each [release on GitHub](#release-on-github) is also uploaded to PyPI.
The first upload creates the project there; the name is not reserved before.

!!! warning "Uploads are permanent"
    Everyone can download the package, also if the repository is private. A version
    can't be replaced on PyPI, so fix mistakes in a new version.

### Build a wheel yourself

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

mne-nodes never uploads anything. Only your own releases on GitHub publish the
plugin.
