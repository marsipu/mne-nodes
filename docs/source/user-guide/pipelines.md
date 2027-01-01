# Build and run a pipeline

A pipeline is a graph. Recordings enter at the input node on the left and flow
through the function nodes you connect to it.

## 1. Select recordings

Create a pipeline file with **File > New Pipeline**. On the input node, click
**Folders**, choose your BIDS dataset, and check the recordings to process.

![The input node with the dataset button and the list of recordings](../_static/screenshots/linux/select-recordings.png#only-light)
![The input node with the dataset button and the list of recordings](../_static/screenshots/linux/select-recordings-dark.png#only-dark)

No data at hand? The **Example datasets** tab of **BIDS > Recordings...** offers
[example datasets](data.md#example-datasets).
See [Datasets and recordings](data.md) for details.

## 2. Add nodes

Double-click the empty canvas or press `Tab`, type a part of the name and press
`Enter`. The arrow keys choose another match, and several words narrow the search,
e.g. `raw filt`. The nodes come from [plugins](plugins.md).

![The node picker with the suggested nodes](../_static/screenshots/linux/add-node.png#only-light)
![The node picker with the suggested nodes](../_static/screenshots/linux/add-node-dark.png#only-dark)

* **Code**, **Plot** and **Report** at the top are built in: write Python code,
  [plot data](#plot-data) or collect results in an HTML report. **Console** opens the
  [Python console](console.md).
* Below, the nodes you add often come first, then those used often in the
  documentation of their package. **Show all** also lists the rarely used ones by
  category. The search always finds all of them.
* The color at the left is that of the data the node returns, like the color of its
  port.

A right-click on the canvas offers the same with **Add node...**, next to other actions
for the canvas.

### Rename a node

Select a node and press `F2`, or right-click it and choose **Rename node...**, e.g. to
tell several nodes of the same function apart. An empty name brings back the original
one.

Only the title of the node changes. The original name, e.g. `filter_raw-1`, still
identifies the node in the names of its results, in the console output of a run and in
the pipeline file. Hover over the title to see it.

## 3. Connect nodes

Drag from an output port to an input port. Compatible ports are highlighted
while you drag.

Unconnected required inputs and their nodes are highlighted in red and must
be connected before their nodes can run or be exported. Optional inputs may
be left unconnected, in which case the function's default is used.

Some inputs accept several kinds of data, e.g. raw data, epochs or evoked
responses. Hover over a port to see its data types. If such a node returns the
same kind of data as it gets, its output only connects to inputs accepting the
data you connected. For inputs that also have a field in the node, either
connect data or enter a value; the field is disabled while data is connected.

![A connection being dragged between two ports](../_static/screenshots/linux/connect-ports.png#only-light)
![A connection being dragged between two ports](../_static/screenshots/linux/connect-ports-dark.png#only-dark)

To put a node between two connected nodes, connect it to both and delete the direct
connection. If you keep the direct connection, both ways are run, so that you can
[compare them](#compare-analysis-routes).

Nodes can't be dragged onto other nodes. When you drop a node, it snaps to the grid of
the canvas. Near the height of a connected node, it snaps so that the connection
between them is straight. Turn this off with **View > Snap Nodes**.

Faster: right-click a port, or drag a connection from it to the empty canvas, to add a
compatible node that is connected right away.

![The node picker of an output port with the compatible nodes](../_static/screenshots/linux/port-menu.png#only-light)
![The node picker of an output port with the compatible nodes](../_static/screenshots/linux/port-menu-dark.png#only-dark)

**Console** at the top opens the data of the port in a Python console, see
[Work with data in the console](console.md).

Branches keep independent data: a node changes its own copy of the data it
gets. To process the same data in several steps, connect the nodes one after
another.

### Plot data

To plot any result, right-click its output and choose **Plot**, or type the name of a
view, e.g. `topomap`. You can also add the node **Plot** and connect the data. The node recognizes the type of the data and offers
the views for it, named like the functions of MNE-Python, e.g. `plot_joint` or
`plot_topomap` for evoked data. Point at a view in the list to see what it shows and the
documentation of its function. The title of the node shows the type of the data, e.g.
`plot_evoked`. Double-click the node to open the online documentation of the view.

The node has the inputs and parameters of the chosen view. It shows the first of them and
those you changed. **Show more** below them shows the others, and **Show fewer** hides
them again. This applies to all nodes. Choose in **Settings > Node Editor** whether nodes
show 3, 6 or all parameters at first.

Choose another view at the top of the node at any time. The parameters are kept for each
view. If you connect data of another type, the node changes to the first view for it.
Inputs which only another view uses stay connected, but are faded and ignored. To show the
same data in two views, add a second **plot** node.

The views cover the plot functions of MNE-Python, and
[plugins can add their own](../development/plugin_format.md#views-of-the-plot-node).
Functions the **plot** node covers completely are no longer listed when you add nodes.
Others are still nodes of their own, e.g. to plot several evoked data with
`plot_evoked_topo`.

#### Combine 3D plots

To draw several plots into one 3D figure, e.g. dipoles, a field map and a source estimate
into the plot of an alignment, connect the output **fig** of the first plot to the input
**data** of the next one, next to its data. The node then only offers views which can draw
into a 3D figure. Several plots can be drawn into the same figure.

Some parameters are changed for this when you connect the figure:

- Dipoles are shown as arrows or spheres.
- Source estimates need an anatomical surface, e.g. `white` instead of `inflated`, and are
  shown without the time viewer.

A field map can also be drawn into the figure of a source estimate. For other plots, start
with one of them and connect its figure to the plot of the source estimate.

#### Plot arrays

Connect a NumPy array, e.g. label time courses, to plot it with Matplotlib. An array with
two dimensions becomes one line per row. Turn on `transpose` below the button for more
parameters if the lines are the columns.

There are two ways to set the x-axis:

- Connect another array to the input **x**, e.g. times or frequencies.
- Set it with `tmin`, `tmax` and `tstep`. `tmin` and `tstep` or `tmin` and `tmax` are
  enough. If you set all three, the node checks that they match the number of values, and
  the error tells you how many each side has. Without `tmax` and `tstep`, the x-axis
  counts the values.

`title`, `xlabel`, `ylabel` and `labels`, the names of the lines in the legend, describe the
plot. Colors, line styles, markers, limits, a grid and logarithmic scales are among the
further parameters.

The button next to the view saves the configured plot as a custom node. It writes a
function using Matplotlib with your settings as default values, and opens it in the
[function importer](function_importer.md), where you can change it before you save it as a
plugin.

The node offers this view for outputs it knows no other type for. An array named like a
result of MNE-Python, e.g. `power` or `evoked`, gets the views of this type, so give outputs
of your own functions other names.

### Write code in a node

To create data or to try something without writing a plugin, add the node **Code**
and write Python code in it, e.g.:

```python
import mne
import numpy as np

sfreq = 100
_times = np.arange(10 * sfreq) / sfreq
data = np.sin(2 * np.pi * 10 * _times)[np.newaxis]
info = mne.create_info(["sine"], sfreq, "eeg")
```

Press **Update ports** below the code. Each name you assign becomes an output, here
`sfreq`, `data` and `info`. Imports, functions, loop variables and names starting with an
underscore are left out.

Names your code uses without assigning them before become inputs. This code gets an input
`epochs` and an output `data`:

```python
data = epochs.get_data() * 1e6
```

A name can be both, e.g. `raw` in `raw = raw.filter(1, 40)`. Connect all inputs before you
run the node. If an input appears that you don't expect, check the name for a typo. With
`from ... import *`, the node has no inputs, as it can't tell which names are imported.

The button only reads the code, which runs with the pipeline. Press it again when you use
other names. Connections of remaining names stay.

Inputs and outputs can be connected to any port, as their type is only known when the code
runs.
To use arrays in nodes for MNE-Python data, connect them to `RawArray`, `EpochsArray` or
`EvokedArray` of the mne plugin, with the `info` from your code, from the node
`create_info` or from your recordings. A 2D array of shape (channels, times) becomes raw or
evoked data, a 3D array of shape (epochs, channels, times) becomes epochs.

The code runs once for each selected recording, so select at least one, also if the code
doesn't use it. After nodes running for groups, it runs for groups, too. Double-click the node to edit the code in a larger window.
To use the name of the recording in your code, see
[Current recording](../development/plugin_format.md#current-recording).
An output can be saved if mne-nodes knows how to save data with its name, e.g. `info`
or `evoked`.

!!! warning
    The code of a pipeline runs with all your permissions. Read it before you run a
    pipeline you got from others.

### Compare analysis routes

Connect several outputs of the same data type to one input to compare
analysis routes, e.g. evoked data of different conditions or epochs filtered
with different settings. Each output starts a route, named after its node.
The node runs once per route, from top to bottom on the canvas, and so do the
nodes after it. Their headers show the number of routes, e.g. **×2**, and
hovering over it lists them. Connections with data of several routes are drawn as
parallel lines, one per route. Results per route are saved to one file per
route, with the route in the `desc-` label, e.g. `desc-plotEvokedComputeEvoked1`.

For example, to analyze both the stimuli and the responses of an experiment, connect the
filtered data to two nodes creating epochs, and both epochs to the same following nodes:

* Everything computed from the epochs is computed per route, e.g. each route gets the
  inverse solution with its own noise covariance. Data that doesn't depend on the
  epochs, e.g. the forward solution, is computed once and used by both.
* Select the conditions of both in the node averaging the trials. Each route leaves
  out those which only the other one has trials of.
* For steps that need other parameters per route, add a node per route and connect both
  to the next shared node.

A function made to compare data gets all routes at once instead, e.g. a plot
comparing them in one figure (see `all_routes` in the
[plugin format](../development/plugin_format.md#conditions)). Its header shows
the number of routes it gets, e.g. **Σ2**. If such a
function also compares conditions, it gets the data of all routes and
conditions in one dict by condition name. Condition names used by several
routes get the route in front, e.g. `compute_evoked-1/auditory`.

The outputs converging on an input must have the same data type, and the
inputs of a node must come from the same routes, unless an input gets all
routes at once. Inputs with different route names belong together if their routes
split at the same nodes, e.g. evoked data and noise covariances computed by separate
nodes from the same two epochs. The results are named after the routes of the first
input. Connections must not form a cycle, since a node can't
run before its own results exist. Other connections are rejected with a
warning.

## 4. Set parameters

Edit parameters directly in the node. A changed parameter gets an orange bar,
and the node and everything after it are outlined until they have run again.

![A changed parameter with an orange bar](../_static/screenshots/linux/parameters.png#only-light)
![A changed parameter with an orange bar](../_static/screenshots/linux/parameters-dark.png#only-dark)

Many functions accept `None` for a parameter, like `l_freq=None` to skip the
high-pass filter. Such a parameter shows a gray "None" while it is empty:

- To set `None`, click the clear button (a circled ✕) in or next to the field,
  or delete the number.
- To set a value again, type one. The arrows of a number field bring back the
  last value, and the edit button of a list or table starts from it.
- In a pair of numbers, like `baseline`, each number can be `None` on its own.
  `(None, 0)`, for example, reaches from the start of the epochs to 0 s.

Some parameters keep a checkbox before their name, which sets the whole
parameter to `None`. A pair of numbers has one, because `baseline=None` (no
baseline correction) differs from `(None, None)` (the whole epoch). Text fields
and on/off switches have one too, because an empty text or an unchecked box is a
value of its own.

For a clearer overview of large pipelines, choose **View > Compact Nodes**
(`Ctrl+Shift+P`). Nodes then show a gear button in their upper-right
corner instead of their parameters, which opens the parameters with their
descriptions in a window.
Input nodes hide the selection of recordings and the options for running. To hide or
show one of them, click **Selection** or **Options** in the node. The titles of
hidden sections tell what is selected. This is saved with the pipeline.

![Compact nodes with their gear buttons](../_static/screenshots/linux/compact-nodes.png#only-light)
![Compact nodes with their gear buttons](../_static/screenshots/linux/compact-nodes-dark.png#only-dark)

To see the parameters of all nodes in one window, choose **View > Pipeline Parameters...**
(`Ctrl+P`). The nodes are listed at the left, in the order of the pipeline, with the number
of parameters that differ from their default. **Changed** lists all of these together. Click
a parameter to select its node and mark the parameter in it. If a node processes
[several datasets](#several-datasets), the window shows the parameters of the dataset chosen
in the node.

![All parameters of a pipeline](../_static/screenshots/linux/pipeline-parameters.png#only-light)
![All parameters of a pipeline](../_static/screenshots/linux/pipeline-parameters-dark.png#only-dark)

To let parameters of several nodes change together, click the link button next to one of
them, in this window or in that of a node, and choose the others. They take over its value,
and from then on, changing one of them changes all. Their names can differ, but they need the
same type, including the unit, the range and whether `None` is allowed. Conditions and code
can't be linked. [Own parameters](#several-datasets) of a dataset are only linked to own
parameters of other nodes for the same dataset.

Ports and connections are colored by the kind of data, e.g. raw data, epochs or
source estimates, and the arrow on a connection points in the direction the data
flows. You can change these colors in the [settings](settings.md). Inside a
node, the inputs are on the left and the outputs on the right, with the
parameters below. A line leads from an input to the output it changes, like raw
data to filtered raw data. A spark marks an output of a new kind, like epochs
made from raw data, with dotted lines from the inputs it is made from.

Optional inputs have a label in italics and a dashed ring until you connect them. All
other inputs are required and marked in red as long as nothing is connected.

### Several datasets

To process several datasets, e.g. two studies, with the same pipeline, right-click the
canvas and choose **Add dataset...**. Select the folder of a BIDS dataset and connect the
new input node to the nodes that should process it, next to the first input node.

Each dataset runs by itself with the **Run** button of its input node. With several
datasets, **Run all** next to it processes all of them in one run, which also includes the
nodes using them [together](#use-several-datasets-in-one-node). Recordings of all datasets
are then [processed in parallel](#run-recordings-in-parallel). Only one run is possible at a time, so all run
buttons are disabled meanwhile.

The selection of a dataset, its
groups, [conditions](conditions.md) and FreeSurfer subjects are its own, and its results
are saved in its own [derivatives](derivatives.md).

With several datasets, choose at the top of the **BIDS** menu which one its entries apply
to. If you select an input node before, its dataset is already chosen.

Nodes connected to several datasets show a tab for each of them. Choose the tab of a
dataset, and with the icon next to the tabs how the node processes the dataset:

| Choice | Effect |
| --- | --- |
| **Same parameters** | The dataset uses the parameters shared by the datasets. This is the default. |
| **Own parameters** | The parameters below only apply to this dataset. They start with the shared values. |
| **Skip** | The node doesn't run for this dataset. The next nodes get its input, if it is the same kind of data, e.g. raw data around a filter. Otherwise, they don't run for this dataset either. |
| **Together** | The node runs once with the data of all its datasets, see below. |

Conditions chosen in a node always belong to the dataset of the tab. Nodes with code and
the view of a plot node are the same for all datasets.

Remove a dataset by deleting its input node. Its files stay where they are.

#### Use several datasets in one node

Choose **Together** next to the tabs of a node, e.g. to average or compare the participants
of two studies. Nodes after it use the datasets together, too. The settings open the
first time, and later with the button next to the choice:

- **Results folder**: These results belong to no single dataset, so they are saved in a
  folder of their own. It can't be in one of the datasets or their derivatives.
- **The datasets have the same participants**: Turn this on if a participant has the same
  label in all datasets. Otherwise, e.g. `sub-01` of two datasets are different people.

What the node gets depends on what it runs for:

| Runs for | Data of the node |
| --- | --- |
| Groups | The groups with the same name in the datasets become one group. |
| All groups | The data by group. Groups with the same name are told apart by the dataset, e.g. to compare the controls of two studies. After a node that already used the datasets together, there is one result per joined group. |
| Participants | The recordings of a participant in all datasets, if they have the same participants. |
| Recordings | The recordings of a participant that belong together by task, session, run etc. Each is a [route](#compare-analysis-routes) named after its dataset. Recordings without a match are left out. The datasets must have the same participants, too. |

Turn on **Save** for the results a node uses together, since they are loaded from the
derivatives of each dataset. These nodes run with **Run all** or their own start button.

## 5. Run

Use the **Run pipeline** area at the bottom of the input node:

**Run** creates missing derivatives, updates changed results and skips unchanged
saved outputs, reusing readable upstream results rather than computing them again.
Dependencies that cannot be loaded are rerun as needed. Each recording has its
own plan: a stale result for one recording does not rerun other current recordings.

Nodes that **Run** doesn't include have a dashed border and a dimmed title. Point at one to see why: it
isn't connected to the input node, no recordings are selected, or it runs for
groups and no group is checked in the **Groups** tab. Nodes after a node of
groups run for groups, too. Nodes for subjects get all recordings of a participant,
which are processed even if only one of them is selected.

The line above **Run** counts the saved outputs **to update** (orange arrows),
**new** (green plus) and **skipped** (gray check). Next to **Run**, you see the
number of selected recordings and, if all nodes to run were measured on your device
in earlier runs, how long the run is expected to take. Counts
are per recording and saved output. **Details** lists them per recording, with
the node, output and file of each, nested like the
[recordings of the input node](data.md#select-recordings). Group
outputs are counted per selected group; a condition or hemisphere collection
counts as one output. The button is outlined in orange when derivatives need
creating or updating. Use a node's [overwrite box](derivatives.md#when-results-are-overwritten)
to force its results and affected downstream outputs to update.

The preview compares saved processing histories and checks output files; it does
not hash raw recordings or external resources. If you change those outside
mne-nodes, use the overwrite box on the first affected node.

When selections or parameters change, the plan and input-data availability are
checked in background workers, keeping the interface responsive. Their progress
appears in the dedicated **UI** area on the right of the status bar, without
opening progress dialogs. This is separate from generated pipeline execution:
the console continues to show progress and errors from processing subprocesses.
Run checks the plan again before starting.

Run requires selected inputs. The console shows progress and errors;
press `C` or use **View > Console** to show or hide it. Drag its title bar to
detach it from the main window or to dock it at the left, right or bottom edge.
Each run has a tab, e.g. **Run 1**, which replaces the one of the previous run; a
second tab opens only while another run is still in progress. **Stop** below the
output ends the run with all its processes. Results already saved are kept. Indicators clear only after a successful
run; changes made during a run remain pending.

To copy output of the console, select it with the mouse and press `Ctrl+C`. While
text is selected or you scrolled up, the console doesn't move to new output. Click
into it or scroll to the end to follow the output again. The copy button, shown in
the upper-right corner while the mouse is over the console, copies the last 1000
lines. Change this number in the [settings](settings.md).

### See the results of a run

When a run ends or you stop it, its tab shows an overview instead of the output:

* what was processed in which time, or how far the run got,
* why recordings were processed in parallel or one after another,
* the result, time and memory of each recording and group,
* all [errors](errors.md#when-a-node-fails) and skipped nodes with their traceback.

**Show console** opens the whole output again and **Show overview** leads back. If a
run ends before it starts to process anything, its output stays open, as it tells the
reason.

### Run recordings in parallel

By default, a run processes one recording after another. To process several at
the same time, enable **Process recordings in parallel** in the **Pipeline** tab of
the [settings](settings.md). Each recording then runs through all its nodes in a
process of its own.

mne-nodes chooses the number of recordings for each run. It estimates from
[earlier runs](#time-and-memory-of-a-run) how long different numbers would take and
uses the smallest that is almost as fast as the fastest, as far as the recordings
fit into the available memory. If this saves less than 10 % of the time, e.g. with
short recordings, they are processed one after another. If a node was never measured,
the first recording is processed alone to measure it, and the others are divided
afterwards. So a run with new nodes never starts in parallel. The first runs use up to 4
recordings in parallel, later ones at most twice the number measured before.

To see how a run was decided, click **One at a time** or e.g. **4 in parallel** in
the status bar, or **Why?** in the overview of the run. A dialog explains the choice and
lists the expected time for each number of recordings that was compared.

**CPU cores** limits the cores of the whole run, which are
divided among these processes: with 16 cores and 4 recordings in parallel, each
gets 4. A single recording gets all of them. **Automatic** uses the physical
cores detected on your device, shown in parentheses.

* Nodes for groups wait for all recordings and then run one after another with
  all cores.
* Steps that only depend on the FreeSurfer subject, e.g. the watershed BEM
  surfaces, run once per run and subject. Other recordings of the subject wait for
  the result and reuse it.
* The console shows the output of each recording when it is finished. To follow one
  while it is processed, click the console button next to its progress bar below. This
  opens the output of its process in a window, which you can leave open.
* If a node fails, only what needs its result is skipped, see
  [When a node fails](errors.md#when-a-node-fails). If **Continue after errors** is
  disabled, recordings already started are finished, but no others and no groups run.

Interactive plots work as well. Each recording opens its windows when it gets there,
so several can be open at once; their titles contain the name of the recording. If a
node waits until you close its window, e.g. to mark bad channels, only this recording
waits, and your time is not counted in the estimates. Disable parallel recordings if
you prefer to look at one after another.

### Compare plots

The plots of a run open next to each other in one window: Matplotlib figures, 3D plots,
e.g. of source estimates on the brain, and the Qt data browser of MNE. Choose the
node at the top and what to **Compare**, e.g. routes, conditions, tasks, sessions or
subjects. Everything else that differs between the plots gets a selection of its
own. For example, compare the tasks and select the subject and the condition for
which to compare them. Choose **Recording** to see all recordings at once, whatever
they differ in.

If a node opens several plots, e.g. one per channel type, they are shown in rows.
The toolbar and interactive functions of each plot work as usual. **Same scale** gives
the lines in Matplotlib figures next to each other the same y-axis, and brains the same
color limits.

Brains next to each other share one sidebar. The time, playback, color limits,
orientation, surface and all other settings there apply to all of them, also to those
you select later, e.g. of another condition. If you choose an atlas under **Annotation**
and click on a label, it is selected in all of them. You can still turn each brain on its
own with the mouse.

Plot windows use the theme of mne-nodes from the [settings](settings.md) when the run
starts. The figures of Matplotlib and the background of 3D plots keep their own colors.

Matplotlib figures of
[recordings processed in parallel](#run-recordings-in-parallel) are copies.
You can zoom in them, but not e.g. click on channels. Plots that can't be copied, e.g.
3D plots, the data browser and figures with sliders or buttons, are plotted again when
the recordings are finished, which takes a moment. This needs a plot node, i.e. a
function with "plot" in its name or with a figure as output, see
[Save plots](derivatives.md#save-plots). Such plots of other nodes open in windows of
their own.

To open each plot in a window of its own, disable **Compare plots in one window** in
the [settings](settings.md).

### When plots open

Plots open when the run is finished, because they do not respond while nodes are
running. Until then, the number of plots generated, and of those saved, is shown below the output. Some
functions wait until you close their plot, e.g. to mark bad channels with
`raw.plot(block=True)`. These plots open right away.

To keep plots as image files, turn on [Save](derivatives.md#save-plots) in the plot node.
Turn off **Show** there if you don't need to see them.

Plot windows are lost if you stop the run, or if it stops at the first error because
**Continue after errors** is disabled.

To see each plot as soon as its node is finished, disable **Show plots when the run is
finished** in the [settings](settings.md). Also do this for a function that waits for its
plot in a loop of its own, since the plot would not open.

### Create reports

A report shows the results of a recording in one HTML file, which you can open in any
browser and share. Add the node **Report** and connect
everything you want to see to its input: outputs of any type, e.g. raw data, epochs,
evoked data or an ICA, data of the input node, and the **figures** output of plot nodes.
Each one becomes a section, in the order of the nodes on the canvas. The last section
lists the parameters of all nodes the results depend on. If a node failed, the report
shows the reason in its place.

Set `report_per` to `group` to create one report per selected group instead, with the
results of all its recordings, e.g. to compare the plots of all subjects. Add a second
report node to get both. A report per group loads what the recordings saved, so turn on
[Save](derivatives.md) for the outputs connected to it. Figures are saved automatically
if a plot node is connected to a report.

Results of nodes that run for groups, e.g. a grand average, need a selected group. If none
is selected, a report per recording leaves them out and shows its other contents. If a
group is selected, a report with such results is created per group.

When the run is finished, its report opens in the default browser of your system. If it
created several, an overview with links to all of them opens instead. **Open report**
below the output and in the overview of the run opens it again. The parameters of the
node turn this off (`open_report`), set a `title` and leave out the power spectrum of raw
data (`raw_psd`), which takes long for large files.

Reports are saved next to the other [derivatives](derivatives.md), e.g. as
`sub-01_task-rest_desc-htmlReport_report.html`, and the overview as `reports.html` in the
derivatives folder. Each run writes them again, using saved results where possible. Plots
are images in the report, also 3D plots and the data browser.

### Close plot windows

If **Keep Plots open** is enabled in the [settings](settings.md), a run ends when all its plot
windows are closed. **Close plots** below the output closes those of one run. With
**Close all plots** next to the tabs, you close them for all runs.
**View > Close All Plots** also closes those of the
[Python console](console.md).

The run then ends as usual, unlike with **Stop**. While a node is running, the windows
stay open until it is finished. Windows it opened in the meantime are kept.

Leave the parameter `n_jobs` of nodes empty. Functions then use the cores available
to their recording. A smaller number is kept, e.g. `1` for a function that is
faster on a single core, and a larger one is limited. Without **CPU cores** and
parallel recordings, `n_jobs` is passed to the function unchanged.

### Follow the progress

The status bar below the output shows how many recordings and groups of the whole run
are finished, the estimated time left and how many are processed in parallel. Click on the number in parallel to see why it was chosen. The arrow
next to it shows or hides the recordings being processed, with their current node.
There you also see if one waits for you to close a plot or for memory. The bar of a
recording moves on with each finished node, so it stands still during long ones.
The CPU and memory in use on your device are at the right end of the status bar of the
main window.

Recordings that need different nodes, e.g. because some already have results, are
processed in sets, one after another. The progress and the estimated time include all
of them, but whether to process recordings in parallel is decided for each set.

If you run the pipeline script in a terminal, the same status stays below the output
there. In log files, e.g. of a computing cluster, and in notebooks there is no status
bar; scripts write lines with their progress to the output instead.

### Time and memory of a run

mne-nodes measures the time and memory of each node on your device and uses them
to estimate how long the next runs take. The [status bar](#follow-the-progress) shows
the time left, and the output the memory used by each recording. The estimate needs
one earlier run of each node. Until then, it shows the time the other nodes take, e.g.
"at least 5 min left". Point at it to see which nodes are missing.

A first estimate assumes that twice the data takes twice the time. With recordings
of different length and number of channels, or source spaces of different size,
mne-nodes learns how each node really behaves. Measurements with the current
parameters count most. Those taken while other applications kept the processor busy
count less, so for a good start run your pipeline for one or two recordings while
nothing else is running.

The memory a recording is expected to need comes from earlier recordings with the same
nodes. If there are none, it comes from the single nodes, which can be too high if they
were part of larger pipelines before. It is that of the whole process, including data
kept from the recording before. The overview shows the memory a recording really used,
which is less if nodes failed or were skipped.

Runs also watch the memory, unless you disable **Watch memory** in the settings:

* A recording only starts next to others if the memory it is expected to need is
  available. Otherwise it waits.
* If the memory is still almost used up, the recording started last is stopped and
  processed again later in the run. Recordings with open plot windows are stopped
  only if there is no other.
* If a single recording doesn't fit into the memory, the run stops with a message
  before the system freezes.

**About > About this system** lists the median time and highest memory measured for
each function.

The measurements are in `performance.jsonl` next to the
[settings file](settings.md). They contain names of functions and the size of the
data, but not of recordings, and never leave your device. Delete the file to start
over, e.g. after changing the hardware.

### Parameter policy

By default, current parameters are enforced for **all selected recordings**.
Run checks each recording's saved upstream history, including after
changing the selection or reopening a pipeline. Different, missing or unverifiable
saved histories require recomputation. Unselected recordings are never changed.
Selected groups include their member recordings when dependencies need rerunning.

To intentionally use results produced with different parameters, explicitly check
**Allow mixed parameters**. Run can then reuse those saved
upstream results. For example, recordings filtered with different cutoffs can
share a later averaging step. This does not invent per-recording parameter
overrides: every step actually executed uses its current parameters.
The policy is saved with the pipeline.

Switching from mixed parameters back to enforcement automatically replaces the
run selection with **all recordings needing an update**, across the dataset.
It does not start processing. Use **Apply...** to review or narrow this selection
with the recording selector (individual recordings, BIDS entities or a regular
expression). **Apply and run** recomputes affected recording-level steps for
exactly that selection; it does not include group processing. Recordings outside
the confirmed selection are unchanged. Cancel closes the dialog without starting
a run or changing the selection shown before opening it.

![Choose recordings before applying current parameters](../_static/screenshots/linux/apply-parameters.png#only-light)
![Choose recordings before applying current parameters](../_static/screenshots/linux/apply-parameters-dark.png#only-dark)

Use **Conflicts** to see only the settings that differ, grouped by recording,
with saved and current values and all affected downstream nodes. Matching settings
and internal provenance details are omitted. Different histories are allowed in
mixed mode, not errors. Older results without complete histories are shown as
unknown; enforcement recomputes them rather than assuming that they match.
Only recordings with affected results are updated; unchanged saved outputs and
their provenance sidecars are left untouched, even when needed as dependencies.

![Conflicting parameters and affected nodes](../_static/screenshots/linux/parameter-history.png#only-light)
![Conflicting parameters and affected nodes](../_static/screenshots/linux/parameter-history-dark.png#only-dark)

![The input node's run controls, a pending update and the console](../_static/screenshots/linux/run-pipeline.png#only-light)
![The input node's run controls, a pending update and the console](../_static/screenshots/linux/run-pipeline-dark.png#only-dark)

To run only a part, select nodes, right-click the canvas, and choose
**Start selected nodes**. These nodes and everything after them run. With parameter
enforcement, earlier dependencies also run if their saved histories do not match.
In mixed mode, skipped upstream results must have been [saved](derivatives.md).

![The canvas menu with Start selected nodes](../_static/screenshots/linux/start-selected.png#only-light)
![The canvas menu with Start selected nodes](../_static/screenshots/linux/start-selected-dark.png#only-dark)

## 6. Save

**File > Save Pipeline** (`Ctrl+S`) stores the graph and its parameters. It
does not store data: results are written only for nodes with **Save** turned on,
see [Save results](derivatives.md).

!!! tip
    **View > Auto-Layout Nodes** (`Ctrl+L`) arranges the graph for you.

Next: [create your own nodes](function_importer.md) or
[share the pipeline](sharing.md).
