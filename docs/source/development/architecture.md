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
interaction and the manual MNE window. `backend.template_brain` finds participants
without a reconstruction and provides fsaverage. The controller saves which FreeSurfer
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
