# Plugins

Plugins provide the functions you add as nodes. mne-nodes itself contains no
analysis functions.

!!! warning
    A plugin is Python code that runs on your computer. Only load plugins you
    trust.

## Load a plugin

Choose **Plugins > Add Plugin...** and select where the plugin comes from.

![The Plugins menu](../_static/screenshots/linux/plugins-menu.png#only-light)
![The Plugins menu](../_static/screenshots/linux/plugins-menu-dark.png#only-dark)

| Option | You provide |
| --- | --- |
| **Plugin folder** | The folder containing `<name>.py` and `<name>_config.json`, or the project folder of a plugin package |
| **GitHub repository** | Its URL. The plugin is installed with uv, or pip if uv is unavailable, and added automatically. |

Public plugins have to meet two requirements, so that you can rely on them to work:

- The names of the repository and the package start with `mne-nodes_`. This also applies
  to plugins from PyPI.
- The plugin passed the [standard test](sharing.md#test-the-plugin) on GitHub. mne-nodes
  installs the newest version of the main branch that passed it.

Otherwise, mne-nodes doesn't add the plugin and tells you why. Private repositories and
plugin folders are not checked, and pipelines keep the plugins they already use. The test
doesn't show whether a plugin is harmless or its results are correct.

Installed plugin packages, e.g. from PyPI, are also found and enabled
automatically when the application starts or a pipeline is opened, unless you
[disabled or removed](#manage-plugins) them. When a plugin folder is part of a
package project, you can install it while adding; leave the box unchecked to
load it directly from its folder.

The functions of a loaded plugin are offered when you
[add a node](pipelines.md#2-add-nodes). If two plugins define a function with the same name,
a dialog asks which plugin's version to use. The choice is saved in the pipeline.
To use both, rename one of them in the [editor](#edit-a-plugin). Without the GUI (`--nogui`), the terminal asks
instead. A pipeline running in the background stops with an error, so resolve
such conflicts before you start it.

## Manage plugins

**Plugins > Manage Plugins** lists all plugins of the pipeline.

![The plugin manager with two enabled plugins](../_static/screenshots/linux/plugin-manager.png#only-light)
![The plugin manager with two enabled plugins](../_static/screenshots/linux/plugin-manager-dark.png#only-dark)

| Button | Effect |
| --- | --- |
| **Disable** / **Enable** | Switches the plugin off or on for this device. Nothing is deleted. |
| **Remove** | Removes the plugin from this pipeline. Its files and package stay. An installed plugin stays listed as removed. Other pipelines are not affected. |
| **Add** | Adds a removed plugin to the pipeline again. Shown only if its package is installed; load a plugin folder with **Add Plugin...** instead. |
| **Edit...** | Opens the functions and node definitions of a local plugin, see [below](#edit-a-plugin). |
| **Copy to edit...** | Creates an editable local copy of an installed plugin. |
| **Make Package...** | Turns a plugin folder into an installable package project; see [share a plugin](sharing.md#share-a-plugin). |
| **Test...** | Runs all nodes of a local plugin with public data and shows which failed; see [test the plugin](sharing.md#test-the-plugin). Needs a package project. |
| **Uninstall...** | Uninstalls the plugin package with uv, or pip if uv is unavailable. |
| **Refresh** | Searches the Python environment for newly installed plugins. |

The standalone application cannot install, uninstall or test packages; see
[installation](../installation.md#standalone-application).

## Edit a plugin

**Edit...** shows the code and node definition of one function at a time. Choose the
function above the code, or type a part of its name to search for it. For a function
of a [package API](function_importer.md#use-an-existing-package-api), the line
selecting it is shown. Commands and functions imported from elsewhere have no code.

Everything outside of the functions is kept, but not shown. Import packages within
the function that needs them:

```python
def compute_noise(raw):
    from mne import compute_raw_covariance

    noise_cov = compute_raw_covariance(raw)
    return noise_cov
```

This way, each function works on its own, and the plugin loads faster. To change code
shared by functions or files of the package, e.g. `pyproject.toml`, use another
editor.

## View and edit the code of a node

Double-click a node to open its function. Functions taken directly from a package, e.g.
from MNE-Python, open in the online documentation of the package in your browser, if
[its address is known](function_importer.md#online-documentation). Other functions open
in the
[function importer](function_importer.md). It shows only the code of this
function, numbered with its lines in the file, and its node definition. To
work on the whole plugin, use **Edit...** in **Plugins > Manage Plugins**.
If the plugin is a plugin folder or an editable installed package, you can
edit and save the function; saving checks the code for syntax errors, leaves
the rest of the file unchanged and reloads the plugin. These changes stay on
this device until you release a new version of the plugin. Installed plugins
and code from other packages can only be viewed;
to change such a plugin, use **Copy to edit...**.

## Open a pipeline on another device

A pipeline file stores which plugins it uses and their versions, not where
they are. Each device remembers the plugin folders, so you select a plugin
folder only once per device, not again for every pipeline.

If a plugin is available both as a folder and as an installed package, the
pipeline uses the kind it was saved with. If that one is not available on this
device, it uses the other.

When you open a pipeline whose plugin packages are not installed, one message
lists them. Their nodes are unavailable until you install or load the plugin;
the pipeline keeps their registration. After moving a plugin folder, load it
from its new path.

If the pipeline was saved with other plugin versions than those on this
device, a message lists them, since results can differ between versions. For
outdated plugins installed from a package index, it offers to update them.
Update plugin folders and editable installs yourself, e.g. by pulling their
repository.

Next: [create your own nodes](function_importer.md) or
[share a plugin](sharing.md).
