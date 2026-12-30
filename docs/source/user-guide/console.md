# Work with data in the console

Open the data of any output in an IPython console to look at it, plot it or try
out code before you turn it into a [function](function_importer.md).

## Open an output

Right-click an output port and choose **Console**. The code loading its data into a
variable named like the output is inserted, e.g. `evoked = load_data("evoked")`. Press
`Enter` to run it. Until then nothing is loaded, and the text next to **Interrupt** tells
how many recordings it would load. You can check others in the sidebar before. You can
also run the line again later or use another name for the variable.

![The node picker of an output port with Console](../_static/screenshots/linux/console-menu.png#only-light)
![The node picker of an output port with Console](../_static/screenshots/linux/console-menu-dark.png#only-dark)

For an input port, this loads the data of the outputs connected to it.

Loading can take a while. The console prints what it loads, and the text next to
**Interrupt** tells if it is still starting or waiting for other code.

Then type Python code as in any IPython terminal, with completion (`Tab`), help
(`evoked?`) and history (`Up`).

![The console with the loaded data and the sidebar](../_static/screenshots/linux/console.png#only-light)
![The console with the loaded data and the sidebar](../_static/screenshots/linux/console-dark.png#only-dark)

* `mne`, `np` (NumPy) and `plt` (Matplotlib) are already imported. Everything else
  installed next to MNE-Nodes can be imported.
* Plots, e.g. of `evoked.plot()`, open in windows of their own. The console stays
  usable next to them.
* Further outputs you open are added to the same console. If a name is taken, the
  name of the node is used, e.g. `filter_raw`. Data of the dataset is called `raw`.
* **Interrupt** stops the running code.
* The console runs in its own process, so its errors don't affect MNE-Nodes.
  Closing its window or entering `quit()` ends it and discards its variables.

**Open Python console** in the menu of the canvas opens the console without
loading data, or shows it again.

## Choose recordings or groups

At first, the first selected recording is checked, or the first group for outputs
computed for groups. To load others, check them in the sidebar and click **Load data**,
which loads them right away. This doesn't change the selection of the input node. The
button at the top left hides the sidebar.

| Checked | The variable, e.g. `evoked`, holds |
|---|---|
| One recording | The data itself |
| Several recordings | A dict with the data by recording |
| Groups | The results of the groups or, for outputs computed for recordings, the data of their recordings |

If a result has several [conditions](conditions.md) or
[routes](pipelines.md#compare-analysis-routes), it is a dict by their names.

**Variables** lists the outputs you opened and, unchecked at first, the raw data and
all outputs saved for every checked recording or group. Check those you want to
load as well. The list changes with the checked recordings.

All data is kept in memory, so check only a few recordings if they are large.

## Where the data comes from

If an output is [saved](derivatives.md), its file is loaded. If the file is
outdated, e.g. because you changed a parameter, the console tells you so.

Outputs that were never saved are computed with the current parameters, starting
from the nearest saved results. The console lists the nodes it runs. To open such
an output faster, turn on **Save** in its node and run it once.

The console never saves results by itself. Save data with the functions of
MNE-Python, e.g. `evoked.save("my-ave.fif")`.
