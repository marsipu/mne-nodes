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

Names must resolve to callables exposed by the plugin. Widget names refer to
classes exported by `mne_nodes.gui.parameter`. What can be connected is set per
port, see [Data types of ports](#data-types-of-ports). An input is required unless `"optional": true` is
specified; use it for an input argument with a default value. Do not confuse
these definitions with a pipeline's saved parameter values.

The script may also contain explicit package API placeholders. The importer
resolves them and saves the resulting metadata in the JSON configuration;
the comments themselves do not execute Python code. See
[package API placeholders](../user-guide/function_importer.md#use-an-existing-package-api)
for syntax, metadata inference and limitations.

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
* An input with an empty list as `accepted_ports` and no `types` accepts anything.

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
`pyproject.toml`. `PLUGIN_GITHUB` can identify the source repository.

For installed discovery, advertise the importable module:

```toml
[project.entry-points."mne_nodes.plugins"]
my_processing = "my_processing"
```

The entry point must load a module, not a function or class.
Test both the installed package and path loading; an editable checkout can
hide missing resources. Refer to [plugins](../user-guide/plugins.md) for user actions
and [freesurfer](../user-guide/freesurfer.md) for command/FreeSurfer metadata.
