# Plugins

Plugins provide the functions you add as nodes. mne-nodes itself contains no
analysis functions.

!!! warning
    A plugin is Python code that runs on your computer. Only load plugins you
    trust.

## Load a plugin

Choose **Plugins > Add Plugin...** and select where the plugin comes from.

![The Plugins menu](../_static/screenshots/linux/plugins-menu.png)

| Option | You provide |
| --- | --- |
| **Plugin folder** | The folder containing `<name>.py` and `<name>_config.json`, or the project folder of a plugin package |
| **GitHub repository** | Its URL. The plugin is installed with uv, or pip if uv is unavailable, and added automatically. |

Installed plugin packages, e.g. from PyPI, are also found automatically when the
application starts. When a plugin folder is part of a package project, you can
install it while adding; leave the box unchecked to load it directly from its
folder.

The functions of a loaded plugin appear in the menu that opens with a
right-click on the canvas. If two plugins define a function with the same name,
a dialog asks which one to use.

## Manage plugins

**Plugins > Manage Plugins** lists all plugins of the pipeline.

![The plugin manager with two enabled plugins](../_static/screenshots/linux/plugin-manager.png)

| Button | Effect |
| --- | --- |
| **Disable** / **Enable** | Switches the plugin off or on for this device. Nothing is deleted. |
| **Remove** | Removes the plugin from the pipeline. Its files and package stay. |
| **Edit...** | Opens the source and node definitions of a local plugin. |
| **Copy to edit...** | Creates an editable local copy of an installed plugin. |
| **Make Package...** | Turns a plugin folder into an installable package project; see [share a plugin](sharing.md#share-a-plugin). |
| **Uninstall...** | Uninstalls the plugin package with uv, or pip if uv is unavailable. |
| **Refresh** | Searches the Python environment for newly installed plugins. |

The standalone application cannot install or uninstall packages; see
[installation](../installation.md#standalone-application).

When you open a pipeline whose plugin packages are not installed, one message
lists them. Their nodes are unavailable until you install or load the plugin;
the pipeline keeps their registration. After moving a plugin folder, load it
from its new path.

Next: [create your own nodes](function_importer.md) or
[share a plugin](sharing.md).
