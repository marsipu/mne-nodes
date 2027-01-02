# Pipeline configuration versus Settings

## Choose the owner

| Store | Examples | Scope |
| --- | --- | --- |
| Controller configuration | Node graph, function parameters, plugin type, identity and version (`plugin_meta`), plugins removed from the pipeline (`removed_plugins`), names of further datasets (`datasets`) and how nodes process them (`dataset_nodes`), parameters that change together (`parameter_links`) | The pipeline JSON; intended to travel with the workflow |
| Dataset profile | Input selections, conditions, the conditions nodes select (by node name), custom groups, coregistration subject mappings; shared by all pipelines | `code/mne-nodes/dataset.json` in the dataset, or in the code folder chosen if the dataset is read-only (device setting `code_root`); travels with the data, see `backend/dataset_profile.py` |
| Settings | Local BIDS/output paths, also of further datasets (`datasets`), plugin folder paths (`plugin_config`), disabled plugins, theme, font size, console preferences | This device's settings JSON; not a portable pipeline definition |

Ask whether a value describes the workflow, the dataset or the machine running
it. A value depending on the recordings, e.g. their names or events, belongs to
the dataset profile, since a pipeline can be used with several datasets.
Pipeline metadata may identify a dataset or plugin, but that does not make
the recording files or a device's absolute paths portable.
Register plugins with `controller.register_plugin()`, which splits paths from
the registration, and read their paths with `controller.plugin_paths()`.

## Persist through the owner

Use `controller.get()`, `set()`, `set_dict_value()`, and the parameter
helpers instead of modifying `_config` directly. `get()` and `set()` route the
keys of `profile_defaults` and the parameters selecting conditions to the
dataset profile of the current BIDS root. Controller writes can be
delayed; `flush()` persists current state, and the Save actions use it.
A mutable object returned by `get()` can be shared with a model: changing it
in place is not, by itself, a persistence notification. Wire the appropriate
change signal to the controller's update/flush path.

The pipeline file is replaced as a whole on writing and records its
`format_version` (`PIPELINE_FORMAT_VERSION`). When a change to the format
breaks older files, raise the version and migrate older files on loading. A
file that cannot be read is never saved over: the controller warns and keeps
the defaults in memory until the file is fixed or saved under a new name.
The dataset profile is written the same way, and never over a profile that
could not be read. Settings of older pipeline files move to the profile of the
dataset they were last used with, when the pipeline is opened with it.

Use `settings.get()` and `settings.set()` for device values.
Settings uses typed JSON, file locking, and atomic file replacement.
`MNENODES_SETTINGS_DIR` selects an isolated directory or a JSON file for
tests and development.

## Defaults and editable preferences

Pipeline defaults live in `backend.controller.default_config`.
The packaged `resources/settings.toml` defines editable preferences:
defaults, widgets, descriptions, tabs, and restart behavior.
Add editable settings there instead of hard-coding another settings-dialog row.
Internal device defaults remain in `backend.settings`.

Dataset switching and pipeline switching have explicit reset rules. Switching
the dataset switches the dataset profile; it doesn't reset its settings.
Do not clear selections or local folders incidentally during a widget refresh.
See [settings](../user-guide/settings.md) for the user-visible rules and
[widgets](widgets.md) for model reference ownership.
