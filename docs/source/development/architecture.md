# Core modules

## Application and state

`mne_nodes.__main__` starts the installed application and initializes Qt.
`backend.controller.Controller` coordinates the active pipeline, dataset
paths, plugin loading, metadata, and execution. It is not a widget.
`backend.settings.Settings` persists device preferences independently of
the pipeline; see [configuration](configuration.md).
Older plugins importing `mne_nodes.pipeline` must use `mne_nodes.backend`.
The application entry point and `mne_nodes.gui` namespace are unchanged.

`gui.main_window.MainWindow` wires menus, the node viewer, and the console.
`gui.node.node_viewer.NodeViewer` owns the scene's nodes and connections,
serializes the graph, and determines the selected execution sequence.
`gui.node.function_node.FunctionNode` constructs ports and parameter widgets
from plugin metadata.

## Controller and GUI

The GUI depends on the controller, never the other way around. The controller
does not call widgets. When its state changes, it emits a signal of
`ct.signals` (`backend.controller_signals.ControllerSignals`), and the GUI
subscribes to it. For example, the viewer marks its graph as not loaded when the
active pipeline changes. This keeps the backend usable without a GUI.
Questions to the user still go through the helpers in
`gui.dialogs.user_interaction`, which ask in a dialog or in the terminal.
`backend.function_conflicts.resolve_function_conflicts` does the same for
function names shared by plugins. Without the GUI, the controller needs no
`QApplication` or event loop, as in generated pipeline scripts.

## Startup

`mne_nodes.__main__` shows the splash screen (`gui/splash_screen.py`) before it
imports MNE-Python, pandas and the main window, which take most of the startup
time. Modules imported before it, such as `gui/gui_theme.py` and
`backend/settings.py`, must not import these packages.

Loading a plugin does not import the library functions it lists with an
`api_reference`. The controller only checks that they exist and imports them when
they are first used. Keep slow imports that only some users need, such as the 3D
visualization, inside the functions that need them. To find slow imports, run
`python -X importtime -m mne_nodes`.

## State

Each kind of state has one owner:

| Owner | Responsible for |
|---|---|
| `Controller` | Pipeline configuration, dataset paths, plugins, and data |
| `NodeViewer` | The graph, its conversion to and from `node_config`, and its `GraphState` |
| `MainWindow` | User-facing flows: menus, startup order, welcome tour, and status bar |

The graph is loaded only through `NodeViewer.load_nodes` (or
`load_active_graph`), which shows load errors and never marks a partial graph as
loaded. It is written into the configuration only through
`NodeViewer.store_graph`, which the controller requests through
`signals.saving` before Save and Save As. Until a graph is loaded, the main
window keeps the canvas disabled, so an empty or partial graph is never saved
over the pipeline file.

## Several datasets

Each input node stands for one dataset. The first one uses the main `Controller`. Each
further one has a `backend.dataset_controller.DatasetController`, which shares the
pipeline, parameters and plugins with it, but has its own folders, dataset profile and
signals. Code that gets a controller therefore works with any dataset.

All input nodes can feed the same function nodes. The viewer plans each dataset by
itself. `NodeViewer.view_dataset(input_node)` is a context in which nodes return the
controller of this dataset and `Port.execution_connected_ports` only the connections used
for it, without skipped nodes. Plan, order and describe nodes inside it, but don't open
dialogs or start a `BackgroundTask` there, since events would be processed with this view.
Outside, `node.ct` is the controller of the dataset the node shows.

The pipeline file stores the names of the further datasets in `datasets` and how nodes
process them in `dataset_nodes`, both by the key of the dataset. Their folders are device
settings.

Nodes using several datasets together are listed in `joint`. `NodeViewer.joint_view` stands
in for an input node when planning them. Its `backend.joint_datasets.JointController` has
its own derivatives and joins the groups, participants and recordings of the datasets.

**Run all** makes one script for everything. `backend.joint_code.DatasetsCodeGenerator`
merges the loops over recordings of the datasets into one, so that parallel processes take
recordings of any of them, and `JointCodeGenerator` adds the loops of joint nodes. In the
script, `Pipeline.dataset` returns the pipeline of one dataset and `Pipeline.join` the one
of several (`backend.joint_items`).

## From graph to execution

```mermaid
flowchart LR
    viewer["NodeViewer<br>orders the nodes"] --> generator["CodeGenerator<br>writes a Python script"]
    generator --> process["Subprocess<br>runs the script"]
    process --> console["Console<br>shows the output"]
```

1. The viewer builds an ordered node sequence for the selected start nodes
   and their downstream dependencies.
2. `backend.code_generation.CodeGenerator` converts that sequence into a short
   script of loads, function calls and saves per recording or group. It
   decides statically which results to load, copy and save.
   `backend.pipeline_script` runs that script: it resolves functions and I/O,
   applies parameters and conditions, and records progress and provenance.
   The app runs and the exports use the same script.
3. The controller writes the generated script, and the viewer starts it in a
   separate process. `gui.console` displays streamed output and progress.
4. `backend.execution` also provides workers for background GUI operations;
   their signals report results, errors, progress, and cooperative cancellation.

### Levels

`backend.run_levels` defines what nodes run for: recordings, subjects, groups or all
groups (`Controller.function_target`). `run_stages` orders the nodes in loops, since
recordings can need results of their subject and the other way round. Between loops, data
is passed on through saved files. `selection_analysis.RunItems` finds the items of each
level and those whose results they need, and `saved_as` decides where results are saved.

### Parallel recordings

With parallel recordings enabled, `backend.parallel_run` starts worker
processes that execute the same generated script. `Pipeline.recordings` lets each
worker claim recordings one by one, while the run itself waits and shows their
output. `Pipeline.participants`, `Pipeline.groups` and `Pipeline.all_groups` yield only in
the run itself, and workers wait for them before the next loop over recordings. The processes
communicate through a temporary folder, which also holds the results of
subject-level nodes, computed once and shared. Workers end with the run, also if it
is killed.

### Run status

`backend.run_status.RunStatus` describes the progress of a run. It sends each change
as a line of JSON between `\x1e` characters if the output is read by the app, which
`gui.console` takes out of the output and shows in a `RunStatusBar`. Workers send
theirs to the run in the same way. In a terminal, `rich` shows progress bars instead.

Further messages of this kind have a single key: `run_item` is the result of a finished
recording or group, `run_error` an [error](#errors) and `run_output` new output of a
worker, which the app shows in a `ProcessOutputDialog`. A `RunView` collects them for each
run and shows them in a `RunOverview` when its process ended.

### Errors

If a node fails, `backend.pipeline_script` returns a `FailedResult` in place of its
data. Calls that get one as an input are skipped and return one, too, so the generated
script needs no code for errors. `backend.run_errors.RunErrors` collects the failed and
skipped nodes. They are sent like the status, from workers to the run and from there to
the app, where `RunStatusBar` opens the `RunErrorsDialog`. Groups look up there whether
a result of their recordings is missing, since an older file may still exist.

### Measurements

`backend.performance` measures each node call of a run and appends it to
`performance.jsonl` in the settings folder. Estimates are a regression of the
logarithm of time or memory on those of channels, samples, sources, cores and
parallel recordings. It is pulled towards proportional growth, so that it works
with a single measurement. `RunPerformance.choose_workers` compares the estimates for
different numbers of parallel recordings and limits them by their memory. It passes the
compared numbers and its reasons to `decide`, which the status sends to the
`RunDecisionDialog`. Time spent
in event loops of Qt, i.e. by the user at a window, is not measured. Workers use the memory estimate before claiming a
recording, and the run stops workers if the memory is almost used up.

### Plots of a run

While a node runs, `backend.plot_collection` holds back the windows of its Matplotlib
figures and labels the figures with the node, route, condition and the BIDS entities
of the recording. Other plot windows, e.g. of PyVista or the data browser of MNE, are
taken over with the same labels after the function returned.
`gui.plot_manager.PlotManager` shows all of them in the process of the run, embedding
the original windows. Workers for parallel recordings send pickled copies of their
Matplotlib figures to it. Other windows can't be copied, so workers send the arguments
of the plot function and the run calls it again. `gui.brain_controls` moves the controls
of one brain next to the plots and applies its changes, also of the selected labels, to all brains shown. With
`backend.plot_windows`, the app counts and closes the windows of all processes of a
run through a temporary folder.

`backend.held_plots` keeps all plot windows off the screen until the run is finished, as
they do not respond while a node computes. Windows count as visible for Qt, so functions
and images for reports work as usual. When a function waits in an event loop of Qt, the
windows it opened are shown.

### Images of plots

`backend.report_figures.FigureCapture` takes images of the figures a plot node opened when
its function returns, before they are handed to the comparison window.
`backend.plot_images` has a helper for each kind of plot: Matplotlib, PyVista and other Qt
windows. If **Save** is on, the generated script calls the node with `save_figures=True`,
and `PipelineItem` saves the images in the folder `plots` of the derivatives. In pipeline
files, this is `"figures"` in the `save_outputs` of the node. If **Show** is off, this has
`"hidden_figures"` and the node is called with `show_figures=False`: `FigureCapture` then
closes the figures before they are handed over. If another output of the node is connected,
`keep_figures=True` keeps them hidden for later nodes until the run is finished.

### Reports

`backend.html_report` defines the built-in report node, which the controller adds to the
functions of plugins, and writes `mne.Report` files. Its parameter `report_per` decides
whether it runs per recording or group, see `Controller.function_target`. Its input has
`"accepts_any": true` in its metadata: it accepts outputs of all types and reads each source by the type of its
output. Plot nodes (see `function_meta.offers_figures`) offer an additional output `figures`, which is only part of the pipeline while it
is connected. The generated script then calls them with `capture_figures=True` and
`backend.report_figures` takes images of their figures, saved in a zip file for later runs
and groups. Paths of reports are sent like the status, from workers to the run and from
there to the app, which opens them. `backend.report_contents` adds data by its type with
MNE-Python only, so standalone scripts contain its code and create the same sections.

### Plot node

`backend.plot_views` defines the built-in node `plot`. Its parameter `view` is the name of a
function, and `Controller.get_function_meta` returns the inputs and parameters of this
view for the node, so runs, exports and the GUI need no special handling. The other
parameters are stored per view, in `parameters[node][view]`. The views and types of data
are in `resources/mne_plots.json`, see
[implementation notes](internals.md#mne-port-aliases), and those of plugins in their
configuration. The view for arrays is `backend.array_plot`, which also writes its code
for custom nodes and standalone scripts. The pipeline calls `plot_views.draw`, which calls the function, or the method
of the data. `gui.node.plot_node.PlotNode` updates its ports and parameters when the
view or the type of the connected data changes.

A 3D figure to draw into is connected to the same input as the data.
`PlotNode.split_sources` tells them apart and passes the figure to the argument marked with
`"shared_with"` in the view. `backend.figures_3d` recognizes these figures at runtime.
They are never copied, and workers send the calls that made them.

### Python console

`gui.data_console.DataConsole` shows the data of outputs in a console
(`qtconsole`) and starts its IPython kernel (`ipykernel`) in a separate process.
`backend.console_data.plan_console_data` decides for each output and recording
whether its saved file is loaded or it is computed, for which it plans a run that
saves nothing. The kernel follows this plan with `backend.console_data.load_data`,
which the console calls visibly, e.g. `evoked = load_data("evoked")`.

Keep long-running work out of the GUI thread. GUI workers and pipeline
subprocesses are distinct mechanisms; do not treat a worker as a Qt widget or
assume an in-process object is available in a child process.

## Data and extension boundaries

`backend.io` handles typed JSON and data I/O. `backend.data_import` prepares
sample BIDS data and `backend.example_datasets` lists all example datasets. `backend.coregistration` discovers digitization groups,
fits transformations, and saves them; `gui.dialogs.coreg_dialog` manages
interaction and the manual MNE window. `backend.template_brain` lists the
participants with their brains and provides fsaverage. The controller saves which FreeSurfer
subject each recording uses (`Controller.assign_subject`).
`gui.dialogs.recordings_dialog` combines the overview, import and editor of recordings
and the example datasets. `gui.dialogs.freesurfer_coregistration_dialog` contains
reconstructions and coregistration as tabs. It stays open while a coregistration is
running. The FreeSurfer setup is part of the settings.

`backend.function_parser` and `gui.function_widgets` interpret Python
functions and configure their node definitions. `backend.package_utils`
handles package discovery and installation. Plugin source and metadata belong
to the plugin, not to the node widgets.

Shared UI mechanisms live in `gui.parameter`, `gui.widgets`,
`gui.widget_models`, `gui.widget_registry`, and `gui.colors`.
Reuse these rather than introducing parallel state or styling systems.
See [widgets](widgets.md), [plugin format](plugin_format.md), and [internals](internals.md).
