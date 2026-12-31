# Implementation notes

For core services, state ownership, and widgets, see [architecture](architecture.md),
[configuration](configuration.md), and [widgets](widgets.md). These notes cover specialized
invariants used by configuration generation, execution, and styling.

## MNE port aliases

`mne_nodes.backend.mne_config` derives accepted port names from MNE
class names and documented parameter names. Add naming mismatches that cannot
be inferred from classes to `hard_aliases`, listing both directions (for
example, `surfs` and `surfaces`). These aliases are included for inputs,
outputs and I/O matching. A matching container parameter is treated as a node
input, but primitive parameters such as booleans remain editable parameters.
The nodes of the mne-functions plugin are selected by the
[API placeholders](../user-guide/function_importer.md#use-an-existing-package-api)
in its script `mne_functions.py`, grouped by category directives. The
generator derives their metadata with the shared
`mne_nodes.backend.api_metadata` helpers plus the MNE aliases and rules above.
The registry of read/write functions is taken from the public `read_*` and
`write_*` functions of the placeholders' modules (and of `io_modules`); these
functions and `Class.save` methods are left out of the nodes, since mne-nodes
loads and saves data with them. Both are generated from the latest stable mne
release, not the development version, which can change at any time.
Regenerate the registry to apply alias changes or a new mne version:

```shell
python development/_generate_mne_config.py
```

By default, the script is taken from the mne-functions repository checked out
next to mne-nodes; `--script` chooses another one. The registry is written to
`src/mne_nodes/resources/mne_io.json`; `--io-registry` chooses another path.
The script also writes the views of the [**plot** node](../user-guide/pipelines.md#plot-data)
to `src/mne_nodes/resources/mne_plots.json`; `--plot-registry` chooses another path.
`mne_nodes.backend.plot_config` makes them from all plot functions among the nodes. Its
tables define the types of data, the descriptions and the order of the views, functions which
show the same as another one, and corrections of inputs. The script prints plot functions
without a view, e.g. new ones of an MNE release, to be added to these tables.

The configuration of mne-functions is written by its audit,
`tests/run_function_node_audit.py`: it generates the configuration with
`mne_nodes.backend.mne_config.generate`, renders and executes every node with
the `tests/tiny_bids` dataset of mne-nodes, and keeps only the nodes that pass.
Its report `AUDIT.md` lists the other nodes with the reason, the selected
objects that cannot be nodes, the parameter types without a widget and the port
aliases of classes. The configs omit default values and descriptions, see
[plugin structure](plugin_format.md). New mne functions become nodes once they
are added to the script; `Class.*` placeholders pick up new methods.

The workflows `update_mne_registry.yml` of mne-nodes and
`update_mne_functions.yml` of mne-functions run every month. If a stable mne
release is newer than the `mne_version` of the registry, or of
`mne_version.txt` in mne-functions, they regenerate the registry, or run the
audit, with that release. Only if the registry or the function config changed
apart from the mne version, they open a pull request. The registry workflow uses
the action `.github/actions/generate-mne-configs`. To use a specific release,
start a workflow manually with its version. Pull requests opened by GitHub
Actions do not start the tests; close and reopen them to run the tests. The
repositories must allow GitHub Actions to create pull requests (**Settings >
Actions > General**).

The registry maps every port name of the scraped functions and every alias of a
read/write function to its reader, writer, BIDS suffix and file extension. The
extension is `.fif` or `.h5` if the `fname` parameter of the writer (or else the
reader) documents it, otherwise the recording's extension is kept.

`backend/data_types.py` decides which ports match by their data types, see
[data types of ports](plugin_format.md#data-types-of-ports). The generator
derives `types` from the documented classes, `same_as` from outputs documented
like an input or named like it. Data such as a BEM solution is only an input,
also if the function accepts the path of its file. An argument is input and
parameter if a setting can be entered instead of the data, e.g. `"auto"`;
`data_names` and `value_names` of `mne_config.py` list exceptions. Correct documentation that is wrong or can't be
parsed in `documented_types` of `mne_config.py`.
`Port.data_types` follows `same_as` through the graph, so connecting an input
also checks the nodes after it. The node's `input_types` pass the connected
types on to code generation.

Names standing for several data types, such as `inst` or `all_inst`, get no
entry. Code generation then takes the reader or writer from the connected port,
e.g. `tfr` for `grand_average(all_inst=...)`. A `.save` method is only used if
no `write_*` function covers its class. If several functions read or write the
same kind of object, the one using the FIF or HDF5 format is preferred, e.g.
`read_evokeds` over `read_evokeds_mff`.

Generated scripts keep a `Provenance` record per item (`backend/provenance.py`).
It computes a fingerprint for each result from its function, the parameters and
the fingerprints of its inputs, and collects the files it was computed from.
Derivative reader functions and arguments contribute to loaded-data
fingerprints; writer functions and arguments contribute to saved-artifact
fingerprints. Raw dataset contents are treated as immutable and are not
fingerprinted. Saved files get a BIDS sidecar and are only overwritten if the
fingerprint changes, unless **Overwrite** is turned on for the node:

```json
{
 "Description": "epochs computed with epoch_raw by mne-nodes",
 "Sources": ["bids:raw:sub-01/eeg/sub-01_task-rest_eeg.vhdr"],
 "MNENodes": {"Function": "epoch_raw", "Parameters": {}, "Fingerprint": "..."}
}
```

`Sources` are BIDS URIs: `bids:raw:` for the recordings, `bids::` for other
derivatives. FreeSurfer data is not part of either dataset and is left out.
Other fields of an existing sidecar are kept. On the first save, the
derivatives folder gets a `dataset_description.json` with `DatasetType`
`derivative`, `GeneratedBy` and the link of `raw` to the BIDS root.
JSON outputs use a separate `.provenance.json` sidecar, and bilateral source
estimates record both hemisphere files in `MNENodes.Artifacts` when saving.
History inspection and checkpoint reuse require every recorded artifact to exist.

`CodeGenerator.resolve_write` names each saved output with `desc-<label>`, where
`CodeGenerator.output_label` makes the label from the node name in camel case,
plus the output name for nodes whose outputs share a suffix. Readers derive the
same file from the producer and output with `CodeGenerator.saved_fields`, so no
two node outputs share a file. Results saved without the label by earlier
versions are adopted by `provenance.adopt_legacy_result` when their sidecar
names the node: the planner inspects them in place and records them in
`PlannedOutput.legacy`; Run, and `PipelineItem.save` and `load` in scripts,
rename them with their sidecars, artifacts, split files and condition manifest.

Sidecars also carry `MNENodes.ProcessingHistory`: per-item, per-node snapshots of
parameters, function identity, connections, I/O configuration and condition
definitions. For nodes with the dataset inputs `subject` or `trans`, they also contain the
FreeSurfer subject and a fingerprint of the transformation matrix of each recording.
Computation appends its own context to the actual histories of its
inputs. Loading derivatives propagates their stored histories, not snapshots of
the current graph; missing histories propagate through `UnverifiedSources`.
History changes also invalidate a saved output's metadata.

Outputs converging on one input are routes (`backend/routes.py`).
`Port.execution_connected_ports` orders them from top to bottom on the canvas,
which is the order of the routes. `NodeViewer.node_routes` derives the routes of each
node's results from the graph, for connection checks, the route badges, the parallel
lines of the pipes and the planner. If the inputs of a node have routes of different
names, `routes.pair_routes` pairs those sharing an output no other route uses. Scripts
rename them with `match_routes`, so names of saved files don't change. Graphs saved before routes lack `"converging": "routes"` and are
migrated on load: transforms that earlier versions chained implicitly, which
ran in canvas order, are connected one after another.
Generated scripts retain values and provenance by producer and output port,
rather than treating a reused variable name as a dependency. Dataset inputs stay
pristine; shared producer arguments are copied before branching, while the last
consumer can reuse its input. Consumed intermediate values are released.

The pipeline option `allow_mixed_parameters` defaults to false. The viewer checks
each selected recording's saved ancestry against that recording's current
context, not against other recordings' fingerprints. Enforced partial runs add
dependencies with mismatching or unknown histories. Mixed mode permits historical
checkpoints, while executed nodes still use current parameters. The input node's
single Run action uses a per-item plan shared with its derivative-count preview.
The planner distinguishes missing outputs from existing outputs requiring
updates, preserves current checkpoints and includes unreadable or unsaved
dependencies. Selected groups include member recordings in file-level execution.
Code generation batches items with identical node sequences and output-write
masks, with independent loaded-variable tracking for each batch. This avoids
referencing variables from skipped nodes. Only planned outputs are written;
recomputing a dependency never rewrites an output counted as skipped. Scripts and
notebooks use the same batches. Forced overwrites include affected downstream
outputs. Counts treat a condition or hemisphere collection as one logical output.

Enabling enforcement explicitly selects stale or unverifiable recordings across
the dataset without executing them. The Apply dialog reuses
`RecordingSelectionWidget`; confirmation replaces the run selection with exactly
those recordings and updates recording-level steps, excluding group selections.
The conflict summary deduplicates changed upstream settings across saved outputs
and includes affected downstream nodes, without displaying raw provenance.

Selection analysis captures plain graph descriptions on the GUI thread and
inspects recordings in workers with progress reporting. Each worker uses a
controller copy with independent configuration and metadata, without automatic
pipeline reloads or writes. Only the GUI thread updates widgets from the results.
Group discovery scans the dataset once per scope; history analysis reuses each
node/recording context across saved outputs rather than rebuilding the graph
for every recording.

`BackgroundTask` (`gui/background_task.py`) is the single entry point for GUI
work in worker threads. By default it reports progress in the main window's
permanent right-hand `UIProgress` status-bar area; this suits brief, frequent
work such as selection checks, run planning and JSON loading. The `dialog`,
`console`, `cancelable` and `keep_open` options show a modal `TaskDialog`
instead, for work the user starts and waits for, such as dataset discovery,
diagnostics collection, imports and sample downloads. Both modes forward worker
progress on the GUI thread, refuse closing the owner window until completion,
and return failures explicitly; the status-bar mode also ignores input to the
owner window. Concurrent status-bar tasks keep independent state; the most
recent task is displayed, then earlier work resumes its display.
`BackgroundTask.run` waits using a Qt event loop so timers and progress continue
to update, and raises failures.
JSON loading emits progress only when its integer percentage changes, avoiding
a queued GUI event for every parsed token. Callers that guard their own controls
can keep cooperative cancellation available without enabling conflicting edits.
This mechanism does not generate code, launch pipeline processes or intercept
their output. Pipeline execution keeps its separate process consoles and progress,
and `ProcessDialog` runs external commands such as package installation.

These helpers run work outside the GUI thread. All take the function or commands
first, and functions report progress and check for cancellation through an argument
named `worker_signals`:

| Helper | Use it for |
| --- | --- |
| `BackgroundTask` | One function in a thread, started by the GUI |
| `map_threads` (`backend/threads.py`) | Reading many files within such a function |
| `Process` and `ProcessDialog` | External commands started by the GUI |

Choose between Qt and Python by who needs the result. If the GUI does, use the Qt
helpers `BackgroundTask` and `Process`, whose signals bring results and output to the
GUI thread. Within such a task and in code that also runs without the GUI, e.g.
pipeline scripts, use Python: `map_threads`, `subprocess` or `threading`. Python threads
must not access widgets. Neither kind of thread speeds up computing in Python, which
needs separate processes.

`map_threads(function, items, worker_signals=worker_signals)` calls the function with
each item in 8 threads, reports the progress and returns the results in order. It
saves time waiting for drives, but not computing in Python. Pass complete
paths instead of the controller, since reading its settings locks a file, and do not
write files in the function.

## Subject-only execution

The code generator tracks subject-only values separately from loaded values.
Loading `subject` from a recording starts that dependency chain. A non-method
node with outputs joins the chain only when all its supplied inputs are
subject-only; its outputs then propagate that property. Disk-loaded derivatives
are not assumed to be subject-only. Recording inputs such as `info` or
`trans` break the chain.
Passing an object to a non-shared node also ends its subject-only provenance:
that node may modify it in place. Other live objects may alias the mutated
inputs, so their provenance is conservatively cleared too. The immutable
resolved subject name is exempt.

Generated scripts keep a run-local cache keyed by execution target, node name
and resolved FreeSurfer subject. Distinct nodes therefore keep their own
parameters, while different recordings or groups using the same reconstruction
reuse a node's result. Outputs and live subject-only values are deep-copied
together so cache hits restore in-place changes and aliases made by the shared
node, while downstream changes cannot mutate the cache.
Saving stays outside the computation cache,
preserving the current derivative I/O behavior. No persistent cache is added.

## Execution per condition

Function nodes report their `condition_inputs`: the inputs fed, directly or
through other nodes, by a node with a `ConditionGui` parameter. The node graph
knows this even for nodes that do not run, so code generation also reads
derivatives saved per condition. A node with such a parameter or such inputs
is called through `Controller.call_per_condition` (`backend/conditions.py`),
which returns a `ConditionResults` dict by condition name. Lists of group
members' results are regrouped per condition, leaving out members without the
condition, and group members pair their conditions by name in
`Controller.selected_conditions`. Inputs marked `all_conditions`
get all conditions through `Controller.all_conditions`. Other nodes keep their
plain calls. Results per condition append `conditions.condition_label` to the
node's `desc-` label: the capitalized name if it has only lowercase letters and
digits, else its camel case and a short hash of the name, so labels never
collide, also on file systems that ignore case. The sidecar records the name. A manifest
tracks the conditions from the latest save, so stale condition files are not
loaded by `Controller.read_conditions`. The definitions of the selected
conditions are part of the fingerprint, so changing a condition rewrites its
results.

## Execution per route

Generated scripts pass converging outputs to an input as `routes({...})`, a
`RouteResults` dict by producer. Producers whose data is per route already
contribute their routes, qualified by the producer if a name is used twice.
`PipelineItem.call` runs a node once per route and returns `RouteResults`, so
the nodes after it run per route, too. Inputs marked `all_routes` get the dict
through `combine_routes`, which passes data per condition once per condition,
or with `all_conditions` flattens routes and conditions into one dict. Data
shared by all routes is copied for each route but the last. Nodes selecting
conditions leave out those only the data of other routes has events of, see
`conditions.route_conditions`. Provenance names
results per route `node:output@route`. Each route's history follows its own
inputs, while the processing context, which the planner compares, lists all
producers in sorted order, so moving nodes changes nothing. Results per route
append `routes.route_label` to the node's `desc-` label, before a condition's
label, and a `Routes` manifest at the result's path lists their files.
`PipelineItem.load` reads such results back as `RouteResults`. The planner
inspects the files per route like those per condition: together, their
histories must match the expected history.

## Semantic colors

`mne_nodes.gui.colors` is the application-wide registry for semantic colors.
`CATEGORY_COLORS` stores the MNE-logo-derived HEX palette, and
`CATEGORY_DATATYPES` assigns known datatype names and aliases to categories.
`DATATYPE_CATEGORIES` is derived from those assignments. Add new type names to
the category membership rather than duplicating colors in individual widgets.

Use `datatype_color(name, accepted_datatypes)` to resolve a color. An explicit
known name wins; otherwise accepted aliases must agree on one category.
Unknown or mixed-category outputs retain the consumer's default styling.
Output ports and input-node datatype tabs use this API; future node and parameter
coloring should reuse it. Larger widgets should use restrained accents rather
than saturated backgrounds. `ACCENT_OPACITY` and `ACTIVE_ACCENT_OPACITY` in
the same registry control the translucent tab underlines. The active page frame
uses `ACCENT_OPACITY` for a matching border; native labels and backgrounds are
preserved. Normal, connected and hovered outputs retain their
semantic color.
Disabled outputs are dimmed, while temporary connection-compatibility highlights
keep their existing meaning.
