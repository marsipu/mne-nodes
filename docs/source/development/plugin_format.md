# Plugin structure

## Local files

A path-loaded plugin consists of `my_processing.py` and
`my_processing_config.json` in the same folder. Configuration maps function
names to node metadata. [function importer](../user-guide/function_importer.md) generates it.

```json
{
    "format_version": 1,
    "example_filter": {
        "inputs": {"raw": {}},
        "parameters": {
            "highpass": {"gui": "IntGui", "default": 1},
            "lowpass": {"gui": "IntGui", "default": 30}
        },
        "outputs": {"raw": {}},
        "category": "my_processing"
    }
}
```

`format_version` is the version of this format (`PLUGIN_FORMAT_VERSION`),
which mne-nodes writes when it saves a configuration. Without it, version 1 is
assumed. Keys with default values can be omitted and are filled in on loading:
`inputs`, `parameters` and `outputs` default to `{}`, `target` to `"file"`,
`class_name` and `sub_category` to `null`, a port's `optional` to `false` and
its `accepted_ports` to its own name, and a parameter's `none_select` to
`false`. Saving from the function importer omits them as well. A parameter
without a `default` starts with `null` if `none_select` is `true`, and otherwise
with a value matching its widget, e.g. an empty list for a `LabelGui`. Descriptions of
functions and parameters are read from the docstring, unless a `description`
is given.

If a plugin has many functions, set `usage` to tell which ones are used often, e.g. to the
number of examples using the function. When [adding a node](../user-guide/pipelines.md#2-add-nodes),
functions with a higher number come first, and those below 3 are only offered by searching
or with **Show all**. Functions without `usage` are always offered.

## Plot functions

Plot nodes have an additional output **figures** and buttons to
[save and show their plots](../user-guide/derivatives.md#save-plots). mne-nodes adds them
if the name of the function contains "plot", or if the name or an accepted port of one of
its outputs is `fig`, `figs`, `figure` or `brain`. If this is wrong for a function, set
`"plot"` to `true` or `false` in its configuration. The function needs no parameters for
saving and showing its plots. Commands, functions with `uses_freesurfer` and functions
with an own output `figures` are never plot nodes.

A plot function can return its figure, but should not list it in `outputs`. The output
**figures** works for reports of recordings and groups and for all kinds of plots, while a
figure as an output of its own can't be saved for later runs. Only add one if later nodes
change the plot, e.g. add labels to a `brain`. If "plot" is in the name of the function,
its node [hides such outputs](../user-guide/derivatives.md#figure-outputs) until they are
needed. If you remove it from an existing plugin,
pipelines lose the connections to it.

### Views of the plot node

Instead of adding a plot node of its own, a plot function should become a view of the
[**plot** node](../user-guide/pipelines.md#plot-data), so users find it with their data:

```json
"plot_spikes": {
    "inputs": {"evoked": {}, "spikes": {"optional": true}},
    "parameters": {"color": {"gui": "StringGui", "default": "red"}},
    "plot_for": "evoked",
    "view": "Spikes"
}
```

`plot_for` is the name of a port, or a list of names, whose data the view shows. This can
be data of MNE-Python, e.g. `evoked` or `stc`, or the name of an output of the plugin,
which the **plot** node then accepts as a new type of data. The data is passed to the
input with this name, or to the first input if none has it. The view is listed by the name
of the function. `view` describes in a few words what it shows. Its tooltip contains this
and the docstring of the function.

Nodes show the first parameters in the order of the configuration, as many as chosen in
the [settings](../user-guide/settings.md), and those that are changed. The others are
behind a button. Parameters with `"advanced": true` are left out of the first ones. This
works for all nodes.

A function with `plot_for` is not listed as a node of its own. Existing pipelines with its
node keep working. Leave out `plot_for` if you need a separate node.

## Names and ports

Each function name must be the name of a callable exposed by the plugin.
mne-nodes doesn't check this when it loads the plugin, so a misspelled name still
gives a node, which fails when it runs. Widget names refer to
classes exported by `mne_nodes.gui.parameter`, or to a widget of the plugin as
`"module:class"`, e.g. `"my_plugin.widgets:FilterGui"`. See
[Widgets for developers](developer_widgets.md#a-widget-for-your-plugin). What can be connected is set per
port, see [Data types of ports](#data-types-of-ports). An input is required unless `"optional": true` is
specified; use it for an input argument with a default value. Do not confuse
these definitions with a pipeline's saved parameter values.

The script may also contain explicit package API placeholders. The importer
resolves them and saves the resulting metadata in the JSON configuration;
the comments themselves do not execute Python code. See
[package API placeholders](../user-guide/function_importer.md#use-an-existing-package-api)
for syntax, metadata inference and limitations. Functions selected by them can have an
`api_url`, the address of the folder with the pages of the package API. A double-click on
the node opens the [page of the function](../user-guide/function_importer.md#online-documentation).

### Data types of ports

By default, an output connects to an input if one of them lists the name of the
other in its `accepted_ports`. This isn't enough for arguments accepting several
kinds of data, like `inst` of many MNE functions. Ports can therefore name their
data types in `types`:

```json
"apply_cleaning": {
    "inputs": {"inst": {"types": ["raw", "epochs", "evoked"]}},
    "outputs": {"cleaned": {"types": ["raw", "epochs", "evoked"], "same_as": "inst"}}
}
```

* Two ports with `types` connect if they have one in common, whatever their
  names are. The types are class names in lower case, e.g. `raw`, `epochs`,
  `evoked`, `covariance` or `forward`, and `array` for NumPy arrays. A port
  without `types` is matched by its name and `accepted_ports`.
* `same_as` names the input an output takes its type from. With epochs connected
  to `inst`, `cleaned` is colored, connected, saved and loaded as epochs.
* Set `"list": true` on an input to always get a list of the data, also of a
  single one. Add `all_conditions` and `all_routes` to get the data of all
  [conditions and routes](#conditions) in it, e.g. for `mne.combine_evoked`.
* The type `any` fits to everything. Use `"types": ["any"]` for an input accepting any
  data, or an output whose type isn't known. An empty list as `accepted_ports` only
  accepts the name of the port.
* An input named like an argument `*args` of the function gets a list, whose elements are
  passed one by one. Set `list` and `all_routes` to connect several outputs to it.
* A parameter named like an argument `**kwargs` with a `DictGui` holds further keyword
  arguments, e.g. `{"n_jobs": 2}`.

An argument in both `inputs` and `parameters` takes connected data or a value
entered in the node, e.g. `trans` a transformation or `"fsaverage"`. The
connected data takes precedence and disables the widget. If the input is
required, either of them is enough to run the node.

### Loading and saving data

mne-nodes loads and saves [derivatives](../user-guide/derivatives.md) with the
mne-python function registered for a port name or one of its accepted ports,
e.g. `read_epochs` and `Epochs.save` for `epochs`. The registry
`src/mne_nodes/resources/mne_io.json` also sets the BIDS suffix and file
extension. A port can override this:

```json
"stc": {
    "write": "SourceEstimate.save",
    "write_kwargs": {"ftype": "h5"},
    "suffix": "stc",
    "extension": ".h5"
}
```

`read`/`write` name a function of the plugin, or a registered mne function if
the plugin has none with that name. A dict maps accepted port names to
functions. `read_kwargs`/`write_kwargs` are passed to the function in addition
to the file path (and the data for writing). Plugin functions used this way are
not offered as nodes. `suffix` and `extension` set the BIDS suffix and file
extension of the saved file. Suffixes are alphanumeric following BIDS, so
`noise_cov` becomes `noisecov`.

### Files and folders

`PathGui` lets the user choose a folder if the name of the parameter ends with
`dir`, `directory` or `folder`, e.g. `output_dir`, and a file otherwise. Set
`"pick_mode"` to `"directory"` or `"file"` to change this.

A parameter for the FreeSurfer directory, `subjects_dir` or e.g.
`fs_subjects_dir`, is not shown in the node. mne-nodes passes the
[directory of the dataset](../user-guide/freesurfer.md#use-existing-reconstructions).

### Use several CPU cores

If a function can use several cores, give it the parameter `n_jobs` with the
default `None` and pass it on, instead of setting a number in the code:

```python
def filter_raw(raw, highpass=1, lowpass=30, n_jobs=None):
    """Filter the recording."""
    return raw.filter(highpass, lowpass, n_jobs=n_jobs)
```

```json
"n_jobs": {"gui": "IntGui", "default": null, "none_select": true}
```

mne-nodes replaces `None` with the cores available to the recording if
[recordings run in parallel](../user-guide/pipelines.md#run-recordings-in-parallel)
or the CPU cores are limited. That number is not recorded with the results, so
they stay up to date when it changes. An `n_jobs` set in the code is limited to
the same cores if the function uses joblib, like those of MNE-Python and
scikit-learn, but it can't use more cores when they are free. Other ways to
start processes or threads are only limited through the parameter.

### Conditions

A parameter with the `ConditionGui` widget selects
[conditions](../user-guide/conditions.md) of the pipeline. The function then
runs once per selected condition and gets a `Condition` instead of the names:

```python
def compute_evoked(epochs, condition):
    """Average the trials of a condition."""
    evoked = condition.select(epochs).average()
    evoked.comment = condition.name
    return evoked
```

```json
"compute_evoked": {
    "inputs": {"epochs": {}},
    "parameters": {"condition": {"gui": "ConditionGui", "default": []}},
    "outputs": {"evoked": {}}
}
```

`condition.select(data)` returns the trials of epochs-like data. Functions
after it need nothing special: they run once per condition with the data of
that condition. To get all conditions at once, e.g. for a comparison plot, set
`"all_conditions": true` on the input. It then gets a dict of the data by
condition name, for groups with a list of the members' data per condition:

```json
"plot_comparison": {
    "inputs": {"evoked": {"all_conditions": true}}
}
```

Outputs of the same data type converging on one input are routes, see
[Compare analysis routes](../user-guide/pipelines.md#compare-analysis-routes).
Functions need nothing special for them either: they run once per route. To
get all routes at once, set `"all_routes": true` on the input. It then gets a
dict of the data by route name, the name of the node starting the route. With
`all_conditions` as well, it gets one dict by condition name, with the route in
front of names used by several routes, e.g. `compute_evoked-1/auditory`:

```json
"plot_comparison": {
    "inputs": {"evoked": {"all_conditions": true, "all_routes": true}}
}
```

### Current recording

Functions get only their data and parameters. If one needs to know the recording,
e.g. to look up its settings in a table, ask for it inside the function:

```python
from mne_nodes import current_recording


def mark_bads(raw):
    """Mark the bad channels listed for the recording."""
    recording = current_recording()
    raw.info["bads"] = BAD_CHANNELS.get(recording.subject, [])
    return raw
```

`current_recording()` returns the `BIDSPath` of the recording. It is `None` for
groups and outside of a pipeline run by mne-nodes, e.g. in
[standalone scripts](../user-guide/sharing.md#standalone-scripts), which need
mne-nodes installed to import it. Nodes that run once per subject
get the first recording they run for. `current_condition()` returns the
`Condition` of functions running per condition, otherwise `None`. mne-nodes
doesn't notice changes of files you look up this way, so the results stay up to
date until you run the node again.

### Recordings, subjects and groups

The `target` of a function decides what its node runs for:

| `target` | Runs | Data of an input |
|---|---|---|
| `"file"` | once per recording | the data of the recording |
| `"subject"` | once per participant | a list with one item per recording |
| `"group"` | once per group selected in the input node | a list with one item per recording |
| `"all"` | once for all selected groups | a dict of the data by name of the group |

Nodes after a node for subjects run per recording again and get the result of their
participant. This way, e.g. an average noise covariance is used for all sessions:

```python
def average_noise_cov(noise_cov):
    """Average the noise covariances of all recordings of a participant."""
    average = sum(noise_cov[1:], noise_cov[0])
    # These are only those of the first recording.
    average["projs"] = []
    return average
```

Results of a participant should not keep properties of a single recording. If the average
kept the projections of the first one, MNE-Python would apply them to the other
recordings in addition to their own.

A participant always has all recordings in the dataset, also if only some of them are
selected, so that the result doesn't depend on the selection. Selecting one of them
therefore processes all of them. A node for groups gets one item per participant from a
node for subjects.

A function for all groups, e.g. a statistical test between them, gets the lists of the
groups, or their single results if they come from a node for groups:

```python
import mne
from mne_nodes import average_subjects


def compare_groups(evoked):
    """Compare the groups, with one evoked response per participant."""
    subjects = {
        group: average_subjects(data, mne.grand_average)
        for group, data in evoked.items()
    }
```

Nodes after nodes for groups run for groups, and those after nodes for all groups once
for all of them, whatever their `target` is. Results used by a node of another level are
loaded from their files, so turn on **Save** for them. Older versions of mne-nodes can't
run pipelines with `"subject"` and `"all"`, and the standalone export doesn't support them
yet.

### Subjects of a group

Functions of groups get a list with the data of each recording. If a subject has
several recordings, e.g. repeated sessions, average these first, so that all subjects
count equally in a grand average or statistical test:

```python
import mne
from mne_nodes import average_subjects


def grand_average(evoked):
    """Average evoked responses, with the same weight for each subject."""
    return mne.grand_average(average_subjects(evoked, mne.grand_average))
```

`average_subjects(data, average)` returns a list with one item per subject.
`by_subject(data)` returns a dict with the list of data of each subject, e.g. to compare
its sessions. Both need the unchanged list from mne-nodes, whose attribute
`recordings` holds the `BIDSPath` of each item. They also work for the lists per
condition of inputs with `all_conditions`, in which recordings without the condition are
missing. Plain lists raise a `TypeError`, e.g. in standalone scripts. `current_group()` returns the `name` and all `recordings` of
the group, e.g. for the title of a plot.

## Installed packages

Expose configuration from the plugin's importable module, typically
`__init__.py`:

```python
from importlib.resources import files

PLUGIN_NAME = "my_processing"
CONFIG_PATH = files(__package__) / "my_processing_config.json"
SCRIPT_PATH = files(__package__) / "my_processing.py"
```

`CONFIG_PATH` is required. `PLUGIN_NAME` customizes the displayed name;
`SCRIPT_PATH` identifies source containing the configured functions.
Package the JSON and source as resources, and declare dependencies in
`pyproject.toml`. `PLUGIN_GITHUB` can identify the source repository. Users can then
[report errors](../user-guide/errors.md#report-a-problem) of your plugin there. A
`Repository` in the `[project.urls]` of `pyproject.toml` has the same effect.

The package and repository of a published plugin are
[named](../user-guide/sharing.md#name-of-the-package) `mne-nodes_<name>`.

For installed discovery, advertise the importable module:

```toml
[project.entry-points."mne_nodes.plugins"]
my_processing = "my_processing"
```

The entry point must load a module, not a function or class.
Test both the installed package and path loading; an editable checkout can
hide missing resources. The [standard test](../user-guide/sharing.md#test-the-plugin) runs
the nodes of an installed plugin with public data. Refer to [plugins](../user-guide/plugins.md) for user actions
and [freesurfer](../user-guide/freesurfer.md) for command/FreeSurfer metadata.
