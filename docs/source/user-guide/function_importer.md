# Create your own nodes

The function importer turns Python functions into nodes. You write the
function; the importer creates the node definition and saves both as a plugin.

![A Python function is imported and added as a node](../_static/screenshots/linux/function-to-node.gif#only-light)
![A Python function is imported and added as a node](../_static/screenshots/linux/function-to-node-dark.gif#only-dark)

## 1. Write a function

```python
def example_filter(raw, highpass=1, lowpass=30):
    """Filter a recording."""
    raw = raw.filter(highpass, lowpass)
    return raw
```

| In the function | Becomes |
| --- | --- |
| Arguments without a default (`raw`) | Input ports |
| Arguments with a default (`highpass=1`) | Parameters |
| Returned variables (`return raw`) | Output ports |
| The docstring | The description of the node |

Return plain variable names, such as `return raw` or `return epochs, evoked`.
If a function with "plot" in its name returns only a figure (`fig`, `figs`, `figure` or
`brain`), it gets no output for it, because plot nodes have the output **figures**. See
[Plot functions](../development/plugin_format.md#plot-functions).
Keep imports and helper functions in the same file.

### Use an existing package API

Instead of writing a wrapper, select functions, classes or instance methods
from an installed Python package with standalone placeholders:

```python
# mne-nodes: my_package.processing:filter_data -> filtered
# mne-nodes: my_package:Data
# mne-nodes: my_package:Data.normalize -> data
# mne-nodes: my_package.io:*
# mne-nodes: my_package:Data.*
```

Use **Add Package API...** in the importer to enter an object, or put these
lines in the script. Only the listed objects are selected; mne-nodes does not
search the whole package. `module:Class.method` selects an instance method,
not the class constructor; list the constructor separately if needed. The
optional `->` lists output names in return-value order. Use it when the
docstring has no suitable return names. Output names must be Python identifiers;
names reserved by the generated pipeline are rejected.

`module:*` selects all public functions of a module: those in its `__all__`,
or otherwise those not starting with `_` and defined in the module's package.
Classes are not included; list them separately. `module:Class.*` selects all
public instance methods of a class, including those inherited from base
classes of the same package. A wildcard can't set output names. A function or
method listed explicitly takes precedence over a wildcard, so list it
separately to set its outputs. Names that the script itself defines take
precedence too. The importer shows a wildcard's functions in one tab and skips
those that can't be represented directly, listing them with the reason.

Nodes appear in the plugin's category. To group them, put a category
directive before the placeholders: `# mne-nodes-category: preprocessing` sets
the category of all placeholders below it, up to the next directive. Nodes of
a submodule, such as `my_package.io`, are grouped in a sub-category named after
it, methods in one named after their class.

#### Online documentation

A double-click on a node made from a placeholder opens the online documentation of its
function. This works for MNE-Python. For other packages, put the address of the folder
with the pages of the API before the placeholders:

```python
# mne-nodes-api-url: https://autoreject.github.io/stable/generated/
# mne-nodes: autoreject:AutoReject.fit
```

The pages must be named as by Sphinx with autosummary, e.g. `autoreject.AutoReject.html`,
with methods on the page of their class. The module in the placeholder is part of this
name, so use the one in the documentation. The address applies to all placeholders below
it, up to the next address. Without an address, a double-click opens the code.

The importer asks before importing the selected modules, because importing
executes package code. Only inspect packages you trust. Install the package
in the mne-nodes environment first and add its distribution name to the
plugin's dependencies when saving. The plugin also needs the package at
execution time.

Metadata is inferred from signatures and numpydoc-style docstrings:
documented object types become input ports, supported primitive types become
parameters with widgets and signature defaults, and documented return names
become output ports. An argument accepting data or a setting, such as a
transformation or `"auto"`, becomes both. The path of a file with the data is not
offered. Return values documented as returned only on request, such
as "Only returned if `return_residual` is True", are left out unless the
requesting parameter defaults to `True`, so that the outputs match a call with
the default parameters. Class names and documented argument types help derive
compatible port aliases. Arguments missing from the docstring are inferred
from their annotations or defaults. Untyped arguments defaulting to `None`
become inputs only if their name is a registered data type, such as `raw` or
`epochs`, and parameters otherwise; required untyped arguments become inputs.
Placeholders must start at the beginning of a line, outside functions and
classes. Review and
adjust the generated configuration before saving. Use a normal wrapper for
positional-only arguments, static/class methods, unsupported defaults, or
other APIs that cannot be represented directly. Variadic arguments are not
exposed.

## 2. Import it

Choose **Plugins > Import Functions...** and click **Load File**. You can also
drop a `.py` file onto the main window or paste code with `Ctrl+V`.

![The function importer with code on the left and the node definition on the right](../_static/screenshots/linux/function-importer.png#only-light)
![The function importer with code on the left and the node definition on the right](../_static/screenshots/linux/function-importer-dark.png#only-dark)

| Control | Purpose |
| --- | --- |
| Arrows button | Switch an argument between input and parameter |
| Gear button | Configure an input, output, or parameter |
| **target** | `file` runs once per recording, `subject` once per participant, `group` once per group and `all` once for all groups, see [Recordings, subjects and groups](../development/plugin_format.md#recordings-subjects-and-groups) |
| **Run in FreeSurfer environment** | Only for functions that need [FreeSurfer](freesurfer.md) |
| **Change Function Description** | Edit the text shown to users |
| Pencil button | Rename the function in the code and keep its definition |
| **Re-analyze Code** | Update the definition after editing the code |

The code is checked while you type. Lines with errors, e.g. a syntax error or
an undefined name, are marked red, lines with likely mistakes, e.g. an unused
import, yellow. Hover over a line for the problem. Code with syntax errors
cannot be saved, and other errors need a confirmation.

Rename functions with the pencil button next to the function name. It also
renames calls of the function in the code, and after saving, its nodes and
their parameters in the open pipeline. If you rename a function directly in the code instead, its
definition is lost; you are asked to confirm this when re-analyzing or saving.

The gear button of a parameter selects its widget and default value.

![The parameter configuration dialog](../_static/screenshots/linux/configure-parameter.png#only-light)
![The parameter configuration dialog](../_static/screenshots/linux/configure-parameter-dark.png#only-dark)

The gear button of an input or output sets the accepted connections, the
[data types](../development/plugin_format.md#data-types-of-ports) and the
BIDS suffix and file extension of [saved results](derivatives.md). MNE data is
loaded and saved with the matching mne-python function. Select another **Load
Function** or **Save Function** to override it, e.g. a function of your plugin.
That function is then no longer offered as a node. **Parameters…** adds
arguments for that function, such as `preload` for loading epochs.

## 3. Save as a plugin

Click **Save**, name the plugin, and choose a folder. This creates the plugin
folder `<name>` with your code, `<name>.py`, and the node definitions,
`<name>_config.json`, and loads it. The new nodes are in the right-click menu
of the canvas.

Existing files are never overwritten, and your original file stays untouched.
To publish the plugin later, turn it into a package; see
[share a plugin](sharing.md#share-a-plugin).

To change the plugin later, use **Plugins > Manage Plugins > Edit...**. Saving
there overwrites the local plugin files.

!!! warning
    Ordinary source analysis does not execute the script. API placeholders
    import the selected packages after confirmation. Saving loads the plugin,
    which runs its code. Only import code and packages you trust.

Next: [share the plugin](sharing.md).
