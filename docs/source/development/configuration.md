# Pipeline configuration versus Settings

## Choose the owner

| Store | Examples | Scope |
| --- | --- | --- |
| Controller configuration | Node graph, function parameters, input selections, custom groups, plugin type, identity and version (`plugin_meta`), coregistration subject mappings | The pipeline JSON; intended to travel with the workflow |
| Settings | Local BIDS/output paths, plugin folder paths (`plugin_config`), disabled plugins, theme, fonts, console preferences | This device's settings JSON; not a portable pipeline definition |

Ask whether a value describes the workflow or the machine running it.
Pipeline metadata may identify a dataset or plugin, but that does not make
the recording files or a device's absolute paths portable.
Register plugins with `controller.register_plugin()`, which splits paths from
the registration, and read their paths with `controller.plugin_paths()`.

## Persist through the owner

Use `controller.get()`, `set()`, `set_dict_value()`, and the parameter
helpers instead of modifying `_config` directly. Controller writes can be
delayed; `flush()` persists current state, and the Save actions use it.
A mutable object returned by `get()` can be shared with a model: changing it
in place is not, by itself, a persistence notification. Wire the appropriate
change signal to the controller's update/flush path.

The pipeline file is replaced as a whole on writing and records its
`format_version` (`PIPELINE_FORMAT_VERSION`). When a change to the format
breaks older files, raise the version and migrate older files on loading. A
file that cannot be read is never saved over: the controller warns and keeps
the defaults in memory until the file is fixed or saved under a new name.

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

Dataset switching and pipeline switching have explicit reset rules.
Do not clear selections or local folders incidentally during a widget refresh.
See [settings](../user-guide/settings.md) for the user-visible rules and
[widgets](widgets.md) for model reference ownership.
