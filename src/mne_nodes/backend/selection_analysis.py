"""Backend-only snapshots and analysis for responsive recording selections."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from mne_bids import BIDSPath

from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.coregistration import find_trans
from mne_nodes.backend.performance import estimate_run
from mne_nodes.backend.provenance import (
    SavedParameterHistory,
    inspect_parameter_history,
    legacy_moves,
)

# Data of the input node that nodes can't run without, unlike events, which are
# also read from the annotations of a recording
ASSOCIATED_DATA = ("raw_er", "subject", "anat", "trans")


@dataclass
class HistoryNode:
    """Graph information captured on the GUI thread before inspecting recordings."""

    name: str
    description: dict
    target: str
    ancestors: list[str]
    outputs: list[str]
    # Whether results are saved per condition or route, to several files
    per_condition: bool
    inspect_output: bool
    connected: bool = True


def inspect_selection_history(
    controller,
    nodes: list[HistoryNode],
    recordings: list[BIDSPath] | None = None,
    worker_signals=None,
) -> list[SavedParameterHistory]:
    """Inspect saved checkpoints without accessing any Qt objects.

    Nodes must follow execution order: later saves own shared derivative paths.
    """
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(0)
        worker_signals.pgbar_text.emit("Finding selected recordings...")
    include_groups = recordings is None
    recordings = controller.selected_recordings() if recordings is None else recordings
    if not recordings:
        return []
    root = controller.deriv_root
    if root is None:
        root = controller.bids_root / "derivatives" / "mne-nodes"
    groups = []
    if include_groups:
        for scope, names in controller.get("selected_inputs").items():
            if names and scope in controller.scopes:
                available = controller.get_group_by(scope)
                groups.extend(((scope, name), name, available[name]) for name in names)
    by_name = {node.name: node for node in nodes}
    contexts = {}
    # FreeSurfer subjects and transformations, looked up once per recording
    anatomy = {}
    reports = {}
    report_owners = {}
    total = sum(
        len(groups if node.target == "group" else recordings) * len(node.outputs)
        for node in nodes
        if node.inspect_output
    )
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(total)
    completed = 0
    for node in nodes:
        if not node.inspect_output:
            continue
        items = (
            groups
            if node.target == "group"
            else [
                (recording.basename, recording.basename, [recording])
                for recording in recordings
            ]
        )
        # Connected data types decide the output file, as in code generation.
        inputs = {
            param: "raw" if ports[0] in controller.raw_types else ports[0]
            for param, ports in node.description["input_ports"].items()
            if ports
        }
        writes = [
            CodeGenerator.resolve_write(
                controller, node.name, output, node.description, inputs
            )
            for output in node.outputs
        ]
        for item_key, item, sources in items:
            if not sources:
                continue
            if worker_signals is not None:
                worker_signals.pgbar_text.emit(
                    f"Checking saved parameters: {item} / {node.name}"
                )
            expected = []
            for name in node.ancestors:
                ancestor = by_name[name]
                entries = (
                    [(item_key, item, sources)]
                    if ancestor.target == "group"
                    else [
                        (recording.basename, recording.basename, [recording])
                        for recording in sources
                    ]
                )
                for entry_key, entry_item, recordings_for_entry in entries:
                    key = (entry_key, name)
                    if key not in contexts:
                        contexts[key] = {
                            "Item": entry_item,
                            "Node": name,
                            "Context": controller.processing_context(
                                name,
                                ancestor.description,
                                recordings_for_entry,
                                anatomy,
                            ),
                        }
                    expected.append(contexts[key])
            for output, (match, fields) in zip(node.outputs, writes, strict=True):
                if match is not None and fields is not None:
                    if node.target == "group":
                        fields = {**fields, "subject": item}
                    path = (
                        sources[0].copy().update(**fields, root=root, check=False).fpath
                    )
                    # Results saved before desc-<node> are renamed by the run.
                    legacy_fields = {**fields, "description": None}
                    legacy = (
                        sources[0]
                        .copy()
                        .update(**legacy_fields, root=root, check=False)
                        .fpath
                    )
                    adopt = legacy_moves(legacy, path, node.name, node.per_condition)
                    if isinstance(item_key, tuple):
                        owner = report_owners.get(path)
                        if owner is not None and owner != item_key:
                            raise ValueError(
                                f"Selected groups {owner!r} and {item_key!r} write "
                                f"to the same output path: {path}"
                            )
                        report_owners[path] = item_key
                    report = inspect_parameter_history(
                        legacy if adopt else path,
                        expected,
                        item=item,
                        node=node.name,
                        per_condition=node.per_condition,
                    )
                    report.path = path
                    report.legacy = legacy if adopt else None
                    report.output = output
                    report.scope = item_key[0] if isinstance(item_key, tuple) else None
                    # A later save replaces this checkpoint, not a second file.
                    reports[path] = report
                completed += 1
                if worker_signals is not None:
                    worker_signals.pgbar_n.emit(completed)
    return list(reports.values())


@dataclass
class PlannedOutput:
    """A saved output of a node for an item and what the run does with it."""

    item: str
    scope: str | None
    node: str
    output: str
    status: Literal["created", "updated", "skipped"]
    path: Path
    # Where it was saved before outputs were named by their node, if there
    legacy: Path | None = None
    per_condition: bool = False


@dataclass
class RunPlan:
    """Per-item execution and derivative writes shared by preview and Run."""

    runs: dict[str, list[str | tuple[str, str]]] = field(default_factory=dict)
    writes: dict[str, dict[str | tuple[str, str], list[str]]] = field(
        default_factory=dict
    )
    outputs: list[PlannedOutput] = field(default_factory=list)
    updated: int = 0
    created: int = 0
    skipped: int = 0
    # The selected recordings, also through groups
    n_recordings: int = 0
    # The expected time, None if not estimated or a node was never measured
    seconds: float | None = None


def _overwrites(description: dict, output: str | None = None) -> bool:
    """Whether a node saves *output*, or any output, on every run."""
    if description.get("overwrite_files"):
        return True
    if not (description["checked"] and description.get("force_overwrite")):
        return False
    # Pipelines before per-output saving overwrite all outputs.
    overwrite = description.get("overwrite_outputs")
    if overwrite is None:
        return True
    return output in overwrite if output is not None else bool(overwrite)


def plan_run(
    controller,
    nodes: list[HistoryNode],
    worker_signals=None,
    targets: list[str] | None = None,
    estimate: bool = False,
) -> RunPlan:
    """Plan only needed work, preserving unchanged saved outputs per recording.

    With ``targets``, only these nodes and what they depend on are planned. With
    ``estimate``, the plan has the expected time of the run, if it is known.
    """
    reports = inspect_selection_history(
        controller, nodes, worker_signals=worker_signals
    )
    recordings = controller.selected_recordings()
    files = {recording.basename: [recording] for recording in recordings}
    groups = {}
    for scope, names in controller.get("selected_inputs").items():
        if names and scope in controller.scopes:
            available = controller.get_group_by(scope)
            groups.update(((scope, name), available[name]) for name in names)
    by_name = {node.name: node for node in nodes}
    by_item_node = {}
    for report in reports:
        by_item_node.setdefault((report.scope, report.item, report.node), []).append(
            report
        )
    allow_mixed = controller.get("allow_mixed_parameters")
    plan = RunPlan()
    statuses = {}
    for report in reports:
        node = by_name[report.node]
        reusable = report.state == "current" or (
            allow_mixed
            and not node.description.get("dirty")
            and report.exists
            and report.history_readable
            and report.state in ("different", "unknown")
        )
        key = (report.scope, report.item, report.node, report.output)
        statuses[key] = (
            "skipped"
            if reusable
            and not any(
                _overwrites(
                    by_name[name].description,
                    report.output if name == node.name else None,
                )
                for name in node.ancestors
            )
            else "updated"
            if report.exists
            else "created"
        )
    scheduled = set()
    visiting = set()
    reads = {}
    root = controller.deriv_root

    def can_load(node, port, upstream, item, source):
        meta = controller.get_input_meta(node.name, port)
        outputs = node.description["input_ports"].get(port) or [port]
        if not meta.get("accepts_any"):
            return _can_load(node, port, upstream, item, source, outputs[0])
        # Each source of a report is loaded on its own.
        names = node.description["inputs"][port]
        return all(
            _can_load(node, port, upstream, item, source, output, single=True)
            for name, output in zip(names, outputs, strict=True)
            if name == upstream.name
        )

    def _can_load(node, port, upstream, item, source, output, single=False):
        if CodeGenerator.is_figures(controller, upstream.name, output):
            return False
        if (
            port in {"raw", "raw_er", "event_id", "info", "anat", "subject", "trans"}
            or upstream.target == "group"
            or not upstream.inspect_output
            or (not single and len(node.description["inputs"][port]) != 1)
        ):
            return False
        key = (node.name, port, output if single else None)
        if key not in reads:
            description = node.description
            if single:
                description = {"input_ports": {port: [output]}}
            reads[key] = CodeGenerator.resolve_read(
                controller, node.name, port, description, warn=not single
            )
        match, fields, _ = reads[key]
        if match is None or fields is None:
            return False
        if root is None:
            return False
        fields = CodeGenerator.saved_fields(controller, fields, upstream.name, output)
        path = source[0].copy().update(**fields, root=root, check=False).fpath
        scope, name = item if isinstance(item, tuple) else (None, item)
        return any(
            report.node == upstream.name
            and report.scope == scope
            and report.item == name
            and report.path == path
            and statuses[(report.scope, report.item, report.node, report.output)]
            == "skipped"
            for report in by_item_node.get((scope, name, upstream.name), [])
        )

    def require(name, item, source):
        key = (name, item)
        if key in scheduled:
            return
        if key in visiting:
            raise RuntimeError(f"Pipeline contains a cycle at {name}.")
        visiting.add(key)
        node = by_name[name]
        for port, upstream_names in node.description["inputs"].items():
            for upstream_name in upstream_names:
                upstream = by_name.get(upstream_name)
                if upstream is None:
                    continue
                entries = (
                    [(item, source)]
                    if upstream.target == "group"
                    else [(recording.basename, [recording]) for recording in source]
                )
                for upstream_item, upstream_source in entries:
                    if not can_load(
                        node, port, upstream, upstream_item, upstream_source
                    ):
                        require(upstream_name, upstream_item, upstream_source)
        visiting.remove(key)
        scheduled.add(key)
        plan.runs.setdefault(name, []).append(item)

    for node in nodes:
        if targets is not None and node.name not in targets:
            continue
        items = groups if node.target == "group" else files
        terminal = node.connected and not any(node.description["outputs"].values())
        # Plots are saved on every run, also if other results are up to date.
        saves_plots = node.connected and node.description.get("save_figures")
        for item, source in items.items():
            if not source:
                continue
            needs_write = any(
                statuses.get(
                    (
                        item[0] if isinstance(item, tuple) else None,
                        item[1] if isinstance(item, tuple) else item,
                        node.name,
                        output,
                    ),
                    "skipped",
                )
                != "skipped"
                for output in node.outputs
            )
            scope, name = item if isinstance(item, tuple) else (None, item)
            if (
                needs_write
                or saves_plots
                or (terminal and (scope, name, node.name) not in by_item_node)
            ):
                require(node.name, item, source)
    for (scope, item, name, output), status in statuses.items():
        if status != "skipped":
            plan.writes.setdefault(name, {}).setdefault(
                (scope, item) if scope is not None else item, []
            ).append(output)
    plan.outputs = [
        PlannedOutput(
            report.item,
            report.scope,
            report.node,
            report.output,
            statuses[(report.scope, report.item, report.node, report.output)],
            report.path,
            report.legacy,
            by_name[report.node].per_condition,
        )
        for report in reports
    ]
    plan.updated = sum(status == "updated" for status in statuses.values())
    plan.created = sum(status == "created" for status in statuses.values())
    plan.skipped = sum(status == "skipped" for status in statuses.values())
    plan.n_recordings = len(recordings)
    if estimate:
        # Items with the same nodes run in the same loop.
        item_nodes = {}
        for name, items in plan.runs.items():
            for item in items:
                item_nodes.setdefault((by_name[name].target, item), []).append(name)
        loops = {}
        for (target, item), names in item_nodes.items():
            source = groups[item] if target == "group" else files[item][0]
            loops.setdefault((target, *names), []).append(source)
        forced = {node.name for node in nodes if _overwrites(node.description)}
        plan.seconds = estimate_run(
            controller,
            [(target, names, sources) for (target, *names), sources in loops.items()],
            forced,
        )
    return plan


def stale_recordings(controller, nodes, dirty, worker_signals=None) -> list[BIDSPath]:
    """Find dataset-wide stale recordings without accessing the node graph."""
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(0)
        worker_signals.pgbar_text.emit("Finding dataset recordings...")
    recordings = controller.available_recordings()
    reports = inspect_selection_history(
        controller, nodes, recordings, worker_signals=worker_signals
    )
    covered = {entry["Node"] for report in reports for entry in report.expected}
    if dirty - covered:
        return recordings
    stale = {report.item for report in reports if report.state != "current"}
    return [recording for recording in recordings if recording.basename in stale]


def missing_associated_data(
    controller, datatypes: list[str], worker_signals=None
) -> dict[str, str]:
    """Map associated data that no selected recording has to the reason.

    Data missing for some recordings only is left out, as a run continues with
    the others.
    """
    recordings = controller.selected_recordings()
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(0)
        worker_signals.pgbar_text.emit("Checking the data of connected inputs...")
    deriv_root = controller.deriv_root
    other_roots = controller.other_derivative_roots()

    def find_transformation(recording):
        if find_trans(recording, deriv_root, other_roots) is None:
            raise FileNotFoundError(f"No transformation for {recording.basename}.")

    finders = {
        "raw_er": controller.resolve_empty_room,
        "subject": controller.resolve_recording_subject,
        "anat": controller.find_recording_anat,
        "trans": find_transformation,
    }
    missing = {}
    for datatype in datatypes:
        reason = None
        for recording in recordings:
            try:
                finders[datatype](recording)
            except (OSError, ValueError, RuntimeError) as error:
                # MNE-BIDS appends its search patterns in further lines
                reason = reason or str(error).partition("\n")[0]
            else:
                break
        else:
            if reason is not None:
                missing[datatype] = reason
    return missing


def inspect_input_availability(
    controller, outputs: list[str], empty_rooms=None, worker_signals=None
):
    """Discover available inputs and associations off the GUI thread."""
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(0)
        worker_signals.pgbar_text.emit("Finding available input data...")
    if empty_rooms is None:
        empty_rooms = controller.get_datatype_items("emptyroom")
    subjects = controller.get_datatype_items("subject")
    inventory = {name: [] for name in outputs}
    inventory.update(subject=subjects, raw_er=empty_rooms)
    unavailable = controller.input_output_availability(
        inventory=inventory, worker_signals=worker_signals
    )
    return unavailable, subjects, empty_rooms
