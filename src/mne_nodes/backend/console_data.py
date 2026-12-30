"""Load data of the pipeline into the Python console.

The GUI plans how to get each output with ``plan_console_data``: a saved result is
loaded from its file, other outputs are computed. Nothing is saved. The console
then loads the data in its own process with ``load_data``.
"""

from dataclasses import asdict, dataclass, replace
from pathlib import Path

from mne_nodes.backend import process_log
from mne_nodes.backend.code_generation import ITEM_LOOPS, CodeGenerator
from mne_nodes.backend.run_levels import (
    ALL,
    FILE,
    GROUP,
    GROUP_LEVELS,
    SUBJECT,
    empty_sequence,
    saved_as,
    with_all_recordings,
)
from mne_nodes.backend.selection_analysis import (
    HistoryNode,
    inspect_selection_history,
    plan_run,
)

# Stands for the console in generated scripts, like a node getting the data
CONSOLE = "_console"
READ_RAW = "read_raw_fif"
# In the process of the console, the plans by the variables they are for
_plans: dict[str, dict] = {}


class _NotLoadable(ValueError):
    """The data cannot be loaded, for a reason to show to the user."""


@dataclass
class ConsoleOutput:
    """An output of a node to load into the console."""

    # The variable in the console
    variable: str
    node: str
    port: str
    # Whether it is data of the dataset, from the input node
    dataset: bool = False
    per_condition: bool = False

    @property
    def key(self) -> str:
        """The name of the output in generated scripts."""
        return self.port if self.dataset else f"{self.node}:{self.port}"


def _function_meta(controller, outputs: list[ConsoleOutput]) -> dict:
    """Describe the console like a function reading the outputs."""
    ports = {}
    for source in outputs:
        meta = {"accepted_ports": [source.port]}
        if not source.dataset:
            output = controller.get_output_meta(source.node, source.port)
            # Functions using this data know how to read it, if MNE-Python doesn't.
            readers = (
                function["inputs"][source.port]
                for function in controller.function_meta.values()
                if function.get("inputs", {}).get(source.port, {}).get("read")
            )
            reader = next(readers, {})
            for field in ("suffix", "extension"):
                meta[field] = output.get(field)
            for field in ("read", "read_kwargs"):
                meta[field] = reader.get(field)
            if source.port == "raw" and meta["read"] is None:
                # Reading it completely keeps its file free for the next run.
                meta["read"] = READ_RAW
                meta["read_kwargs"] = {"preload": True}
            if isinstance(meta["read"], str):
                # Named for its port, a function keeps the file format of the port.
                meta["read"] = {source.port: meta["read"]}
        ports[source.key] = meta
    return {"inputs": ports, "outputs": {}, "parameters": {}, "target": "file"}


def _register(controller, function_meta: dict) -> None:
    """Add the console and the reader of saved raw data."""
    controller.function_meta[CONSOLE] = function_meta
    # Nodes take raw data from the dataset, so it has no reader in the registry.
    reader = {"class_name": None, "module_name": "mne.io"}
    controller.io_meta = {**controller.io_meta, READ_RAW: reader}


class _ConsoleCodeGenerator(CodeGenerator):
    """Generate a script that computes outputs and collects them in ``loaded``."""

    def __init__(self, controller, node_sequence, outputs):
        self.outputs = outputs
        super().__init__(controller, node_sequence, comments=False)

    def _reserved_names(self, item: str) -> set[str]:
        return {*super()._reserved_names(item), "loaded"}

    def _build_header(self, *_args) -> str:
        return ""

    def _footer(self) -> str:
        return ""

    def _call_code(self, n, node_sources, arguments, *args) -> str:
        if n["name"] != CONSOLE:
            return super()._call_code(n, node_sources, arguments, *args)
        item, _ = ITEM_LOOPS[args[-1]]
        values = ", ".join(
            f"{source.variable!r}: {arguments[source.key][0]}"
            for source in self.outputs
            if source.key in arguments
        )
        return f"loaded[{item}.name] = {{{values}}}\n"


def _computation(controller, nodes, outputs, items, target, worker_signals) -> dict:
    """Return the script computing ``outputs`` for ``items`` and its nodes."""
    selection: dict[str, list[str]] = {}
    for selection_type, name in items:
        selection.setdefault(selection_type, []).append(name)
    controller.set("selected_inputs", selection)
    names = {source.node for source in outputs}
    needed = {a for node in nodes if node.name in names for a in node.ancestors}
    # Results marked to be overwritten on every run are still up to date.
    nodes = [
        replace(
            node,
            description={
                **node.description,
                "force_overwrite": False,
                "overwrite_files": False,
            },
        )
        for node in nodes
        if node.name in needed
    ]
    description = {
        "name": CONSOLE,
        "inputs": {source.key: [source.node] for source in outputs},
        "input_ports": {source.key: [source.port] for source in outputs},
        "input_types": _source_types(controller, nodes, outputs),
        "dataset_inputs": [source.key for source in outputs if source.dataset],
        "condition_inputs": [source.key for source in outputs if source.per_condition],
        "outputs": {},
        "output_ports": {},
        "checked": False,
        "function_meta": None,
    }
    console = HistoryNode(
        CONSOLE, description, target, [node.name for node in nodes], [], False, False
    )
    plan = plan_run(
        controller, [*nodes, console], worker_signals=worker_signals, targets=[CONSOLE]
    )
    if target == FILE:
        # Not the other recordings of the participants
        wanted = {name for _, name in items}
        plan.runs[CONSOLE] = [i for i in plan.runs.get(CONSOLE, []) if i in wanted]
    unsaved = [n.name for n in nodes if n.target == FILE and n.name in plan.runs]
    subject_level = any(n.target == SUBJECT and n.name in plan.runs for n in nodes)
    if (target == GROUP or subject_level) and unsaved:
        raise _NotLoadable(
            f"{', '.join(sorted(names))} needs up-to-date saved results of "
            f"{unsaved[-1]}, which are missing for "
            f"{', '.join(map(str, plan.runs[unsaved[-1]]))}. Turn on Save in "
            f"{unsaved[-1]} and run it for these recordings, or choose other groups."
        )
    sequence = empty_sequence()
    for node in [*nodes, console]:
        if node.name in plan.runs:
            sequence[node.target].append(
                {
                    **node.description,
                    "checked": False,
                    "save_figures": False,
                    "show_figures": True,
                    "run_items": plan.runs[node.name],
                    "save_outputs_by_item": {},
                }
            )
    return {
        "variables": [source.variable for source in outputs],
        "nodes": [node.name for node in nodes if node.name in plan.runs],
        "code": _ConsoleCodeGenerator(controller, sequence, outputs).code,
    }


def _source_types(controller, nodes, outputs) -> dict[str, list[str]]:
    """Return the data types of ``outputs`` by key, see ``data_types``."""
    descriptions = {node.name: node.description for node in nodes}
    return {
        source.key: CodeGenerator.result_types(
            controller,
            source.node,
            source.port,
            CodeGenerator.connected_types(controller, descriptions[source.node]),
        )
        for source in outputs
        if source.node in descriptions
    }


def _with_all_outputs(controller, node: HistoryNode) -> HistoryNode:
    """Return ``node`` with every output that can be saved, also without Save."""
    inputs = CodeGenerator.connected_types(controller, node.description)
    outputs = [
        output
        for output in controller.get_function_meta(node.name).get("outputs", {})
        if CodeGenerator.resolve_write(
            controller, node.name, output, node.description, inputs, warn=False
        )[0]
        is not None
    ]
    return replace(node, outputs=outputs, inspect_output=node.connected)


def _find_saved(controller, nodes, outputs, selection, worker_signals):
    """Return the items to load each output for and the reports of its saved files.

    Both are by variable. The items are pairs of selection type and name, and the
    reports by item leave out those without a file that can be loaded.
    """
    controller.set("selected_inputs", selection)
    # By selection type and name, the path that saved results are named after
    recordings = {(r.datatype, r.basename): r for r in controller.selected_recordings()}
    # Groups can be empty, e.g. subjects with anatomical data only.
    groups = {
        (scope, name): saved_as(GROUP, name, members)
        for scope, names in selection.items()
        if scope in controller.scopes
        for name, members in controller.get_group_by(scope).items()
        if name in names and members
    }
    reports = {
        (report.scope, report.item, report.node, report.output): report
        for report in inspect_selection_history(
            controller,
            [_with_all_outputs(controller, node) for node in nodes],
            worker_signals=worker_signals,
        )
    }
    targets = {node.name: node.target for node in nodes}
    types = _source_types(controller, nodes, outputs)
    items = {}
    saved: dict[str, dict] = {}
    for source in outputs:
        level = FILE if source.dataset else targets[source.node]
        for_groups = level in GROUP_LEVELS
        paths = groups if for_groups else recordings
        items[source.variable] = list(paths)
        found = saved[source.variable] = {}
        if source.dataset or controller.deriv_root is None:
            continue
        ports = {"input_ports": {source.key: [source.port]}, "input_types": types}
        match, fields, _ = CodeGenerator.resolve_read(
            controller, CONSOLE, source.key, ports, warn=False
        )
        if match is None:
            continue
        fields = CodeGenerator.saved_fields(
            controller, fields, source.node, source.port
        )
        fields = {**fields, "root": controller.deriv_root, "check": False}
        subjects = {}
        if level == SUBJECT:
            subjects = with_all_recordings(
                list(recordings.values()), controller.get_group_by
            )
        for item, path in paths.items():
            scope, name = item[0] if for_groups else None, item[1]
            if level == SUBJECT:
                scope, name = SUBJECT, path.subject
                path = saved_as(SUBJECT, name, subjects[name])
            report = reports.get((scope, name, source.node, source.port))
            if (
                report is not None
                and report.state != "missing"
                and report.history_readable
                and report.path == path.copy().update(**fields).fpath
            ):
                found[item] = report
    return items, saved


def saved_outputs(
    controller,
    nodes: list[HistoryNode],
    selection: dict[str, list[str]],
    worker_signals=None,
) -> list[tuple[str, str]]:
    """Return the outputs saved for all selected recordings or groups.

    They are pairs of node and output, see ``plan_console_data`` for the parameters.
    """
    outputs = [
        ConsoleOutput(f"{node.name}:{port}", node.name, port)
        for node in nodes
        for port in controller.get_function_meta(node.name).get("outputs", {})
    ]
    _register(controller, _function_meta(controller, outputs))
    items, saved = _find_saved(controller, nodes, outputs, selection, worker_signals)
    return [
        (source.node, source.port)
        for source in outputs
        if items[source.variable]
        and len(saved[source.variable]) == len(items[source.variable])
    ]


def plan_console_data(
    controller,
    nodes: list[HistoryNode],
    outputs: list[ConsoleOutput],
    selection: dict[str, list[str]],
    config_path: str | Path,
    worker_signals=None,
) -> dict:
    """Plan how to get ``outputs`` for the selected recordings or groups.

    Saved results are loaded even if they are outdated, which ``load_data`` tells.
    Only outputs without a saved result are computed, from up-to-date results.

    Parameters
    ----------
    controller : Controller
        A copy of the controller, see ``Controller.analysis_copy``. It is changed.
    nodes : list of HistoryNode
        The function nodes the outputs depend on, in execution order.
    outputs : list of ConsoleOutput
        The outputs to load.
    selection : dict
        The names of the recordings by data type, or of the groups by scope. Outputs
        for recordings are loaded for the recordings of the groups.
    config_path : str | Path
        The pipeline file.
    worker_signals : WorkerSignals | None
        Reports the progress.

    Returns
    -------
    dict
        The plan for ``load_data``, of plain types only.
    """
    meta = _function_meta(controller, outputs)
    _register(controller, meta)
    by_name = {node.name: node for node in nodes}
    items, saved = _find_saved(controller, nodes, outputs, selection, worker_signals)
    dirty = {node.name for node in nodes if node.description.get("dirty")}
    plan = {
        "config_path": str(config_path),
        "dataset": controller.dataset_key,
        "function_meta": meta,
        "outputs": [asdict(source) for source in outputs],
        "selection": {kind: list(names) for kind, names in selection.items()},
        "for_groups": not selection.keys().isdisjoint(controller.scopes),
        "saved": [],
        "computed": [],
        # The reasons why outputs can't be loaded, by variable
        "problems": {},
    }
    computed: dict[tuple, list[ConsoleOutput]] = {}
    for source in outputs:
        node = None if source.dataset else by_name[source.node]
        for_groups = node is not None and node.target in GROUP_LEVELS
        if node is not None and node.target == ALL:
            plan["problems"][source.variable] = (
                f"{source.node} runs once for all groups, whose results the console "
                "can't show yet."
            )
            continue
        if not items[source.variable]:
            plan["problems"][source.variable] = (
                "The checked groups contain no recordings."
                if selection.keys() & controller.scopes
                else f"{source.node} computes its results for groups. Choose groups "
                "instead of recordings."
            )
            continue
        found = saved[source.variable]
        for (selection_type, name), report in found.items():
            plan["saved"].append(
                {
                    "variable": source.variable,
                    "type": selection_type,
                    "item": name,
                    "group": for_groups,
                    "outdated": report.state != "current"
                    or not dirty.isdisjoint(node.ancestors),
                }
            )
        missing = [item for item in items[source.variable] if item not in found]
        if missing:
            key = (GROUP if for_groups else FILE, tuple(missing))
            computed.setdefault(key, []).append(source)
    for (target, missing), sources in computed.items():
        try:
            step = _computation(
                controller, nodes, sources, missing, target, worker_signals
            )
        except _NotLoadable as reason:
            plan["problems"].update({s.variable: str(reason) for s in sources})
        else:
            plan["computed"].append(step)
    return plan


def start_qt(shell) -> None:
    """Show plot windows next to the console, which stays usable meanwhile."""
    from qtpy.QtCore import QTimer

    shell.run_line_magic("matplotlib", "qt")
    app = shell.kernel.app
    # The Qt loop of ipykernel misses messages arriving right after another one.
    # Leaving it regularly lets the kernel look for them.
    app.message_timer = QTimer(app)
    app.message_timer.timeout.connect(app.qt_event_loop.quit)
    app.message_timer.start(200)


def _load_saved(pipeline, entry: dict, output: dict):
    """Load the saved result of an output for a recording or group."""
    from mne_nodes.backend.pipeline_script import Recording

    name = entry["item"]
    if entry["group"]:
        # Its file is named like one of the first recording, with the group's name.
        item = Recording(pipeline, entry["type"], name, is_datatype=False)
        members = pipeline.ct.get_group_by(entry["type"])[name]
        item.source = saved_as(GROUP, name, members)
    else:
        item = Recording(pipeline, entry["type"], name)
    key = f"{output['node']}:{output['port']}"
    return item.load(CONSOLE, key, key, conditions=output["per_condition"])


def _single(value):
    """Return the only value of a dict by item, condition or route."""
    from mne_nodes.backend.conditions import ConditionResults
    from mne_nodes.backend.routes import RouteResults

    while isinstance(value, ConditionResults | RouteResults) and len(value) == 1:
        (value,) = value.values()
    return value


def loading_code(plan: dict) -> str:
    """Return the code to run in the console for a plan of ``plan_console_data``.

    It names the variables, e.g. ``evoked = load_data("evoked")``, so that it loads
    the same data when it is run again from the history.
    """
    used = {entry["variable"] for entry in plan["saved"]}
    used.update(name for step in plan["computed"] for name in step["variables"])
    names = [o["variable"] for o in plan["outputs"] if o["variable"] in used]
    arguments = ", ".join(f'"{name}"' for name in names)
    return f"{', '.join(names)} = load_data({arguments})"


def set_plan(plan: dict) -> None:
    """Let ``load_data`` get the outputs of a plan of ``plan_console_data``."""
    _plans.update({output["variable"]: plan for output in plan["outputs"]})


def load_data(*names: str):
    """Return the data of outputs opened in the console, several as a tuple.

    For one recording or group it is the data itself, for several a dict by their
    names. The same applies to the conditions of a result.
    """
    if unknown := [name for name in names if name not in _plans]:
        raise ValueError(f"Not opened in the console: {', '.join(unknown)}")
    data: dict = {}
    for name in names:
        if name not in data:
            plan = _plans[name]
            data.update(_load(plan, [n for n in names if _plans[n] is plan]))
    return data[names[0]] if len(names) == 1 else tuple(data[name] for name in names)


def _load(plan: dict, names: list[str]) -> dict:
    """Return the data of the outputs of one plan by name."""
    # Importing and opening the pipeline already take a while.
    print(f"Loading {', '.join(names)}...", flush=True)
    import mne

    from mne_nodes.backend.pipeline_script import Pipeline

    outputs = {output["variable"]: output for output in plan["outputs"]}
    data: dict[str, dict] = {name: {} for name in names}
    outdated = set()
    # Only show what is of interest here, not the messages of a run.
    with process_log.quiet(), mne.use_log_level("warning"):
        pipeline = Pipeline(plan["config_path"], dataset=plan["dataset"])
        _register(pipeline.ct, plan["function_meta"])
        saved = [entry for entry in plan["saved"] if entry["variable"] in data]
        for index, entry in enumerate(saved, 1):
            name = entry["variable"]
            print(f"  {index}/{len(saved)} {name} of {entry['item']}", flush=True)
            data[name][entry["item"]] = _load_saved(pipeline, entry, outputs[name])
            if entry["outdated"]:
                outdated.add(name)
        for step in plan["computed"]:
            if data.keys().isdisjoint(step["variables"]):
                continue
            if step["nodes"]:
                print(
                    f"Computing {', '.join(step['variables'])} with "
                    f"{', '.join(step['nodes'])}, as there is no saved file...",
                    flush=True,
                )
            else:
                print(
                    f"  Reading {', '.join(step['variables'])} from the dataset...",
                    flush=True,
                )
            result = {"pipeline": pipeline, "loaded": {}}
            exec(compile(step["code"], "<pipeline>", "exec"), result)  # noqa: S102
            for item, values in result["loaded"].items():
                for name in data.keys() & values.keys():
                    data[name][item] = values[name]
    for name in names:
        if name in outdated:
            node = outputs[name]["node"]
            print(f"{name} is outdated. Run {node} to update its saved file.")
    for name, reason in plan["problems"].items():
        print(f"{name} was not loaded. {reason}")
    result = {}
    for name, items in data.items():
        values = {item: _single(value) for item, value in items.items()}
        result[name] = next(iter(values.values())) if len(values) == 1 else values
        if isinstance(result[name], dict):
            print(f"{name} is a dict of {', '.join(map(str, result[name]))}")
    return result
