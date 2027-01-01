import importlib.metadata
import json
import keyword
import re
import textwrap
import zipfile
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from mne_nodes.backend.bids_mapping import bids_label
from mne_nodes.backend.data_types import output_types
from mne_nodes.backend.dataset_profile import profile_path, profile_text
from mne_nodes.backend.function_meta import FIGURES, offers_figures
from mne_nodes.backend.function_parser import suffix_for_ports
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.io_registry import match_port
from mne_nodes.backend.pipeline_script import DATASET, node_identifier
from mne_nodes.backend.routes import member_names
from mne_nodes.backend.run_levels import (
    ALL,
    FILE,
    GROUP,
    GROUP_LEVELS,
    SUBJECT,
    run_stages,
    with_all_recordings,
)
from mne_nodes.logger import logger


@dataclass
class _Statement:
    """A line of a generated item loop and the variables it reads and assigns."""

    code: str
    node: str
    uses: tuple[str, ...] = ()
    assigns: tuple[str, ...] = ()


@dataclass
class _Loop:
    """The code of a loop over items, and the number of the stage it belongs to."""

    stage: int
    target: str
    selection_type: str
    items: list[str]
    header: str
    body: str


# The variable of an item of each level and the method of the pipeline to loop over them
ITEM_LOOPS = {
    FILE: ("recording", "recordings"),
    SUBJECT: ("participant", "participants"),
    GROUP: ("group", "groups"),
    ALL: ("all_groups", "all_groups"),
}


class CodeGenerator:
    """Generate a pipeline script that only shows the analysis.

    The script loops over the selected recordings or groups, loads their data,
    calls the nodes and saves their results. The functions of
    ``pipeline_script`` do the rest, e.g. parameters, progress output,
    provenance and data per condition. With ``comments``, a comment with the
    node's name and the summary of its function starts the code of each node.
    """

    # Whether a variable of data of the dataset may hold another value while the
    # data is still needed; it is loaded again then.
    reload_dataset = True

    def __init__(self, controller, node_sequence, portable=False, comments=True):
        self.ct = controller
        self.node_sequence = node_sequence
        self.portable = portable
        self.comments = comments
        # Delete data after its last use, which keeps less of it in memory.
        self.free_memory = bool(controller.settings.get("free_memory_early"))

        self.code = self.generate_code()

    @property
    def jupyter_notebook(self):
        """Return the generated code as a structured Jupyter notebook."""
        notebook = {
            "cells": self._notebook_cells,
            "metadata": {
                "kernelspec": {
                    "display_name": "Python 3",
                    "language": "python",
                    "name": "python3",
                },
                "language_info": {"name": "python"},
            },
            "nbformat": 4,
            "nbformat_minor": 5,
        }
        return json.dumps(notebook, indent=2)

    @staticmethod
    def base_func_name(name):
        """Strip the disambiguating '-<N>' node-name suffix, e.g. for duplicate
        function nodes, to get the actual importable/callable function name."""
        return re.sub(r"-\d+$", "", name)

    _match_port = staticmethod(match_port)

    @staticmethod
    def connected_types(controller, node_info) -> dict[str, list[str]]:
        """Return the names of the data connected to each input of a node.

        These are its data types, if known, and the name of the output.
        """
        types = node_info.get("input_types", {})
        return {
            name: [
                *types.get(name, []),
                "raw" if ports[0] in controller.raw_types else ports[0],
            ]
            for name, ports in node_info.get("input_ports", {}).items()
            if ports
        }

    @staticmethod
    def source_ports(node_info, parameter, producer, output) -> dict[str, dict]:
        """Return the port and data types of a single source of an input."""
        sources = zip(
            node_info.get("inputs", {}).get(parameter, []),
            node_info.get("input_ports", {}).get(parameter, []),
            node_info.get("source_types", {}).get(parameter, []),
            strict=False,
        )
        types = next((t for *key, t in sources if key == [producer, output]), [])
        return {"input_ports": {parameter: [output]}, "input_types": {parameter: types}}

    @staticmethod
    def result_types(controller, func_name, output_name, input_types) -> list[str]:
        """Return the data types of an output, see ``data_types.output_types``."""
        outputs = controller.get_function_meta(func_name).get("outputs", {})
        return output_types(outputs.get(output_name, {}), input_types)

    @staticmethod
    def resolve_read(controller, func_name, input_name, node_info, warn=True):
        """Resolve read function, BIDSPath fields and variable name."""
        input_meta = controller.get_input_meta(func_name, input_name)
        suffix_meta = input_meta.get("suffix")
        accepted_ports = input_meta.get("accepted_ports") or []
        connected_ports = node_info.get("input_ports", {}).get(input_name) or [
            cp
            for cp in node_info.get("inputs", {}).get(input_name, [])
            if isinstance(cp, str) and not cp.startswith("Input-")
        ]
        known_types = node_info.get("input_types", {}).get(input_name, [])
        connected_ports = [*known_types, *connected_ports]
        accepted_types = input_meta.get("types") or []

        # Prioritize input port name and connected upstream port(s)
        if connected_ports:
            candidates = [input_name] + connected_ports
            if len(accepted_types) > 1:
                # The name tells less than the type, e.g. epochs for "evoked".
                known = [port for port in connected_ports if port in accepted_types]
                candidates = known + candidates
        else:
            candidates = [input_name] + accepted_ports

        match = controller.find_io("read", candidates, input_meta.get("read"))
        if match is None:
            if warn:
                logger.warning(
                    f"No read function found for input '{input_name}' in "
                    f"function '{func_name}' (connected: {connected_ports}). "
                    "Connection is not valid."
                )
            return None, None, None
        load_name = match.port or (
            connected_ports[0] if connected_ports else input_name
        )

        suffix, _ = match_port(suffix_meta, [load_name, input_name] + connected_ports)
        suffix = (
            suffix
            or match.suffix
            or suffix_for_ports([load_name, input_name] + connected_ports)
            or load_name
        )
        extension, _ = match_port(
            input_meta.get("extension"), [load_name, input_name] + connected_ports
        )
        fields = {"suffix": re.sub(r"[^a-zA-Z0-9]", "", suffix)}
        if extension or match.extension:
            fields["extension"] = extension or match.extension
        return match, fields, load_name

    @staticmethod
    def resolve_write(
        controller, func_name, output_name, node_info, func_inputs, warn=True
    ):
        """Resolve write function and BIDSPath fields for an output.

        ``func_inputs`` holds the name of the data of each input, or a list of its
        names starting with its data types, see ``connected_types``.
        """
        output_meta = controller.get_output_meta(func_name, output_name)
        write_meta = output_meta.get("write")
        suffix_meta = output_meta.get("suffix")
        accepted_ports = output_meta.get("accepted_ports") or []
        connected_ports = node_info.get("output_ports", {}).get(output_name) or []
        names = {
            key: [value] if isinstance(value, str) else value
            for key, value in func_inputs.items()
            if isinstance(value, (str, list))
        }
        input_types = [
            "raw" if name in ("_recording_raw", "raw_er") else name
            for value in names.values()
            for name in value
        ]
        same_as = names.get(output_meta.get("same_as"), [])
        own_types = output_meta.get("types") or []

        candidates = (
            [output_name] + input_types + connected_ports
            if input_types or connected_ports
            else [output_name] + accepted_ports
        )
        if write_meta is None:
            # The registry is only searched for the ports this output accepts.
            own_ports = {output_name, *accepted_ports, *own_types}
            candidates = [
                c
                for c in dict.fromkeys(
                    [*same_as, *candidates, *accepted_ports, *own_types]
                )
                if isinstance(c, str) and own_ports & {c, c.rstrip("s"), c + "s"}
            ]
        match = controller.find_io("write", candidates, write_meta)
        if match is None:
            if warn and write_meta is not None:
                logger.warning(
                    f"No write function found for output '{output_name}' in "
                    f"function '{func_name}'. Connection is not valid."
                )
            return None, None

        write_port = match.port or output_name
        suffix, _ = match_port(suffix_meta, [write_port, output_name])
        suffix = (
            suffix
            or match.suffix
            or suffix_for_ports([write_port, output_name])
            or output_name
        )
        extension, _ = match_port(
            output_meta.get("extension"), [write_port, output_name]
        )
        fields = {"suffix": re.sub(r"[^a-zA-Z0-9]", "", suffix)}
        if extension or match.extension:
            fields["extension"] = extension or match.extension
        fields["description"] = CodeGenerator.output_label(
            controller, func_name, output_name, fields["suffix"]
        )
        return match, fields

    @staticmethod
    def is_figures(controller, producer, output):
        """Whether an output is the images of the figures a node shows."""
        if output != FIGURES or producer == DATASET:
            return False
        return offers_figures(producer, controller.get_function_meta(producer))

    @staticmethod
    def saved_fields(controller, fields, producer, output):
        """Return the read ``fields`` of an input for the saved output of a node."""
        label = CodeGenerator.output_label(
            controller, producer, output, fields["suffix"]
        )
        return {**fields, "description": label}

    @staticmethod
    def output_label(controller, func_name, output_name, suffix):
        """Return the ``desc-`` label of the saved files of a node output.

        It is the node name in camel case, e.g. ``testFilter1`` for the node
        ``test_filter-1``, so outputs of different nodes never share a file.
        Of a node with several outputs, it adds the output name, unless the
        suffix is the output name, which tells the outputs apart already.
        """
        label = bids_label(func_name, "node")
        outputs = controller.get_function_meta(func_name).get("outputs", {})
        output = bids_label(output_name)
        if len(outputs) > 1 and output.lower() != suffix.lower():
            label += output[:1].upper() + output[1:]
        return label

    def _build_header(self, *_args) -> str:
        """Return the code loading the pipeline."""
        if self.portable:
            return (
                "from pathlib import Path\n\n"
                "project_root = Path(__file__).resolve().parent\n"
                "pipeline = Pipeline(project_root / 'pipeline.json', "
                "project_root=project_root)\n"
            )
        path = str(self.ct.ensure_config_path(interactive=False))
        literal = (
            f'r"{path}"' if '"' not in path and not path.endswith("\\") else repr(path)
        )
        key = self.ct.dataset_key
        dataset = "" if key is None else f", dataset={json.dumps(key)}"
        return f"pipeline = Pipeline({literal}{dataset})\n"

    def _level_inputs(self, level: str) -> dict[str, list[str]]:
        """Return the items the nodes of a level run for, by selection type.

        With nodes for subjects, recordings include all of the selected participants.
        """
        inputs = self.ct.execution_inputs()
        groups = {scope: inputs[scope] for scope in inputs if scope in self.ct.scopes}
        if level == GROUP:
            return groups
        if level == ALL:
            return {ALL: [ALL]} if any(groups.values()) else {}
        recordings = {scope: inputs[scope] for scope in inputs if scope not in groups}
        if not self.node_sequence.get(SUBJECT):
            return recordings
        subjects = with_all_recordings(
            self.ct.selected_recordings(), self.ct.get_group_by
        )
        if level == SUBJECT:
            return {SUBJECT: list(subjects)}
        for recording in (path for paths in subjects.values() for path in paths):
            names = recordings.setdefault(recording.datatype, [])
            if recording.basename not in names:
                names.append(recording.basename)
        return recordings

    def _execution_batches(self):
        """Group items sharing one smart plan, so skipped values are loaded safely."""
        for stage, (target, nodes) in enumerate(run_stages(self.node_sequence)):
            if not any("run_items" in node for node in nodes):
                yield stage, target, nodes, None
                continue
            run_items = [set(node.get("run_items", [])) for node in nodes]
            for scope, items in self._level_inputs(target).items():
                batches = {}
                for item in dict.fromkeys(items):
                    plan_item = item if target == FILE else (scope, item)
                    signature = tuple(
                        (
                            index,
                            tuple(
                                node.get("save_outputs_by_item", {}).get(plan_item, [])
                            ),
                        )
                        for index, node in enumerate(nodes)
                        if plan_item in run_items[index]
                    )
                    if signature:
                        batches.setdefault(signature, []).append(item)
                for signature, selected in batches.items():
                    planned_nodes = [
                        {
                            **nodes[index],
                            "save_outputs": list(outputs),
                            "overwrite_outputs": list(outputs),
                            "force_overwrite": bool(outputs),
                        }
                        for index, outputs in signature
                    ]
                    yield stage, target, planned_nodes, {scope: selected}

    @staticmethod
    def dataset_kind(controller, name: str, parameter: str, port: str) -> str | None:
        """Return what an input gets from a port of an input node, e.g. ``"events"``.

        An item loads it with the method of this name, e.g. ``load_events``.
        """
        if controller.get_input_meta(name, parameter).get("accepts_any"):
            parameter = port
        if "raw_er" in (parameter, port):
            return "raw_er"
        if port == "events":
            return "events"
        if parameter == "event_id":
            return "event_id"
        if parameter == "raw" or port in controller.raw_types:
            return "raw"
        if "anat" in (parameter, port):
            return "anat"
        return parameter if parameter in ("info", "subject", "trans") else None

    def _input_sources(self, node, parameter, descriptions):
        """Return the producer, port and whether it is dataset of each source.

        Several sources of an input are converging routes, see ``routes``.
        """
        ports = node.get("input_ports", {}).get(parameter, [])
        candidates = [
            parameter,
            *(
                self.ct.get_input_meta(node["name"], parameter).get("accepted_ports")
                or []
            ),
        ]
        sources = []
        for index, producer in enumerate(node["inputs"][parameter]):
            dataset = parameter in node.get(
                "dataset_inputs", []
            ) or producer.startswith("Input-")
            upstream = descriptions.get(producer)
            if upstream is None:
                base = self.base_func_name(producer)
                if base in self.ct.function_meta:
                    outputs = self.ct.get_function_meta(producer).get("outputs", {})
                else:
                    outputs = {}
                    dataset = True
            else:
                outputs = upstream["outputs"]
            port = (
                ports[index]
                if index < len(ports)
                else next(
                    (candidate for candidate in candidates if candidate in outputs),
                    parameter,
                )
            )
            sources.append(((producer, port), dataset))
        return sources

    def generate_code(self):
        """Convert the node sequence to the code of a pipeline script."""
        self.ct.discard_legacy_segmentation_checks()
        descriptions = {
            node["name"]: node
            for nodes in self.node_sequence.values()
            for node in nodes
        }
        self._functions = {
            name: node_identifier(name)
            for name in descriptions
            if descriptions[name].get("function_meta") is not None
        }
        self._uses_copy = False
        self._uses_routes = False
        self._matches_routes = False
        self._summaries: dict[str, str] = {}
        self._notebook_items = []
        # The code of each loop with the nodes of its stage, see joint_code.py
        self.loops: list[_Loop] = []
        for stage, target, nodes, planned_inputs in self._execution_batches():
            if not nodes:
                continue
            execution_inputs = (
                self._level_inputs(target) if planned_inputs is None else planned_inputs
            )
            for selection_type, items in execution_inputs.items():
                if not items or selection_type in self.ct.non_selectable_datatypes:
                    continue
                item_var, _ = ITEM_LOOPS[target]
                self._begin_loop(target, selection_type, list(items))
                statements = self._item_statements(
                    target, nodes, descriptions, selection_type, item_var
                )
                if self.free_memory:
                    statements = self._free_memory(statements)
                body = self._loop_body(statements)
                heading = {
                    SUBJECT: "# Process each participant with all recordings.\n",
                    ALL: "# Process all selected groups together.\n",
                }.get(
                    target,
                    f"# Process each selected {item_var} of {selection_type!r}.\n",
                )
                if not self.comments:
                    heading = ""
                header = self._loop_header(
                    target, selection_type, items, planned_inputs is not None
                )
                self.loops.append(
                    _Loop(
                        stage,
                        target,
                        selection_type,
                        list(items),
                        heading + header,
                        textwrap.indent(body or "pass\n", "    "),
                    )
                )
                self._notebook_items.append(
                    (target, selection_type, list(items), item_var, statements)
                )
        setup = self._setup()
        footer = self._footer()
        self._notebook_cells = self._build_notebook(setup, footer)
        code = "".join(f"\n{loop.header}{loop.body}" for loop in self.loops)
        return setup + code + "\n" + footer

    def _begin_loop(self, target: str, selection_type: str, items: list) -> None:
        """Prepare the code of a loop over ``items``, see the standalone export."""

    def _loop_header(self, target, selection_type, items, planned: bool) -> str:
        """Return the line starting the loop over the items of a selection type."""
        item_var, iterate = ITEM_LOOPS[target]
        if target == ALL:
            return f"for {item_var} in pipeline.{iterate}():\n"
        if target == SUBJECT:
            selection = repr(list(items)) if planned else ""
            return f"for {item_var} in pipeline.{iterate}({selection}):\n"
        selection = repr(selection_type)
        if planned:
            selection += f", {list(items)!r}"
        return f"for {item_var} in pipeline.{iterate}({selection}):\n"

    def _footer(self) -> str:
        """Return the code after the loops."""
        return "pipeline.finish()\n"

    def _setup(self) -> str:
        """Return the code before the loops, which loads the pipeline."""
        imports = ", ".join(
            name
            for name, used in (
                ("Pipeline", True),
                ("copy", self._uses_copy),
                ("match_routes", self._matches_routes),
                ("routes", self._uses_routes),
            )
            if used
        )
        intro = (
            f"# This code was generated by mne-nodes from the pipeline {self.ct.name!r}.\n"
            "# Node parameters are read from the pipeline file when the script runs.\n"
        )
        if self.comments and self._functions:
            intro += (
                "# The functions of the pipeline's nodes, in 'nodes', add their\n"
                "# parameters, progress output and provenance.\n"
            )
        intro += f"from mne_nodes.backend.pipeline_script import {imports}\n\n"
        header = self._build_header()
        nodes = "nodes = pipeline.nodes\n" if self._functions else ""
        return intro + header + nodes

    def _build_notebook(self, setup: str, footer: str) -> list[dict]:
        """Return notebook cells, one per node and item, and their headings."""
        cells = [
            (
                "markdown",
                (
                    "# MNE-Nodes pipeline\n\nRun the code cells from top to bottom. "
                    "Each function has its own cell and runs over the selected inputs.\n"
                ),
            ),
            ("code", setup),
        ]
        for target, selection_type, items, item_var, statements in self._notebook_items:
            title = {SUBJECT: "Participants", ALL: "All groups"}.get(
                target, f"{target.title()}s: {selection_type}"
            )
            cells.append(("markdown", f"## {title}\n"))
            for index, item in enumerate(items, 1):
                start = f"pipeline.{item_var}({selection_type!r}, "
                start += f"{item!r}, {index}, {len(items)})"
                if target == SUBJECT:
                    start = f"pipeline.{item_var}({item!r}, {index}, {len(items)})"
                elif target == ALL:
                    start = "next(pipeline.all_groups())"
                cells.append(("markdown", f"### Item {index}: `{item}`\n"))
                cells.append(("code", f"{item_var} = {start}\n"))
                nodes = dict.fromkeys(statement.node for statement in statements)
                for node in nodes:
                    code = "".join(s.code for s in statements if s.node == node)
                    summary = self._summary(node) if self.comments else ""
                    heading = f"#### `{node}`\n" + (f"\n{summary}\n" if summary else "")
                    cells.append(("markdown", heading))
                    cells.append(("code", code))
        cells.append(("code", footer))
        return [
            {
                "cell_type": kind,
                "id": f"cell-{index}",
                "metadata": {},
                "source": source.splitlines(keepends=True),
                **({"execution_count": None, "outputs": []} if kind == "code" else {}),
            }
            for index, (kind, source) in enumerate(cells)
        ]

    def _summary(self, node: str) -> str:
        """Return the summary of a node's function, if it has one."""
        if node not in self._summaries:
            try:
                self._summaries[node] = self.ct.get_summary(node)
            except KeyError:
                self._summaries[node] = ""
        return self._summaries[node]

    def _loop_body(self, statements: list[_Statement]) -> str:
        """Return the code of an item loop, with a comment starting each node."""
        if not self.comments:
            return "".join(statement.code for statement in statements)
        sections = []
        for statement in statements:
            if not sections or sections[-1][0] != statement.node:
                summary = self._summary(statement.node)
                comment = f"{statement.node}: {summary}" if summary else statement.node
                lines = textwrap.wrap(comment, 80, break_on_hyphens=False)
                sections.append((statement.node, [f"# {line}\n" for line in lines]))
            sections[-1][1].append(statement.code)
        return "\n".join("".join(lines) for _, lines in sections)

    def _item_statements(self, target, nodes, descriptions, selection_type, item):
        """Return the statements processing one item with the given nodes."""
        sources = {
            node["name"]: {
                parameter: self._input_sources(node, parameter, descriptions)
                for parameter, connected in node["inputs"].items()
                if connected
            }
            for node in nodes
        }

        def producers(keys):
            """Return the nodes with these results, without images of figures."""
            return {key[0] for key in keys if not self.is_figures(self.ct, *key)}

        # How many of the following nodes use a node's results, which are kept
        # unchanged for them by passing copies.
        remaining = Counter(
            producer
            for node_sources in sources.values()
            for producer in producers(
                key for members in node_sources.values() for key, _ in members
            )
        )
        # Later uses of each result or dataset value, which keep its variable
        pending = Counter(
            key
            for node_sources in sources.values()
            for members in node_sources.values()
            for key, _ in members
        )
        variables: dict[str, tuple] = {}  # variable name -> key of its value
        holders: dict[tuple, str] = {}  # key -> variable name holding its value
        # Data of the dataset -> the sources of the inputs it was loaded for
        dataset_sources: dict[tuple, set] = {}
        reserved = self._reserved_names(item)
        statements: list[_Statement] = []

        def needed(held):
            """Whether a later node uses a value."""
            if held[0] != DATASET:
                return pending[held] > 0
            sources = dataset_sources.get(held, ())
            return not self.reload_dataset and any(pending[s] > 0 for s in sources)

        def assign(key, preferred):
            """Return a variable for a value that keeps values still needed."""
            preferred = re.sub(r"\W", "_", preferred)
            if keyword.iskeyword(preferred) or preferred[:1].isdigit():
                preferred = f"{preferred}_"
            if preferred in reserved:
                preferred = f"{preferred}_result"
            candidates = [preferred, f"{preferred}_{node_identifier(key[0])}"]
            candidates += [f"{preferred}_{index}" for index in range(2, 100)]
            for name in candidates:
                held = variables.get(name)
                if name in reserved or held not in (None, key) and needed(held):
                    continue
                if held is not None:
                    holders.pop(held, None)
                variables[name] = key
                holders[key] = name
                return name
            raise ValueError(f"No variable name is free for {preferred}.")

        def load(node, kind, key, port=None):
            """Return the variable of data of the dataset, loading it if needed."""
            name = holders.get(key)
            if name is None:
                name = assign(key, kind)
                code = f"{name} = {self._dataset_code(kind, port, target, item)}\n"
                statements.append(_Statement(code, node, assigns=(name,)))
            return name

        def argument(n, parameter, key, dataset):
            """Return the variable of a source of node ``n``, loading it if needed."""
            name = n["name"]
            live = holders.get(key)
            if live is not None and not dataset:
                return live
            if not dataset:
                return self._derivative_load(
                    n, parameter, key, item, assign, statements
                )
            # The port of the input node, e.g. "eeg"
            port = key[1]
            kind = self.dataset_kind(self.ct, name, parameter, port)
            if kind == "raw":
                default = target == FILE and port == selection_type
                return load(
                    name, "raw", (DATASET, f"raw:{port}"), None if default else port
                )
            if kind is not None:
                return load(name, kind, (DATASET, kind))
            return self._derivative_load(n, parameter, key, item, assign, statements)

        for n in nodes:
            name = n["name"]
            node_sources = sources[name]

            arguments: dict[str, list[str]] = {}
            input_types: dict[str, list[str]] = {}
            types = self.connected_types(self.ct, n)
            for parameter, members in list(node_sources.items()):
                kept = []
                for key, dataset in members:
                    variable = argument(n, parameter, key, dataset)
                    if variable is not None:
                        kept.append((key, dataset, variable))
                        if dataset:
                            dataset_sources.setdefault(variables[variable], set()).add(
                                key
                            )
                if not kept:
                    node_sources.pop(parameter)
                    continue
                node_sources[parameter] = [(key, dataset) for key, dataset, _ in kept]
                port = kept[0][0][1]
                input_types[parameter] = types.get(parameter) or [
                    "raw" if port in self.ct.raw_types else port
                ]
                arguments[parameter] = [variable for *_, variable in kept]
            used = [key for members in node_sources.values() for key, _ in members]
            for key in used:
                pending[key] -= 1
            for producer in producers(used):
                remaining[producer] -= 1
            outputs = [assign((name, output), output) for output in n["outputs"]]
            code = self._call_code(
                n, node_sources, arguments, outputs, remaining, pending, target
            )
            uses = tuple(v for names in arguments.values() for v in names)
            statements.append(_Statement(code, name, uses, tuple(outputs)))
            if n["checked"]:
                for output in n.get("save_outputs", n["outputs"]):
                    save = self._save_statement(n, output, outputs, input_types, item)
                    if save is not None:
                        variable = outputs[list(n["outputs"]).index(output)]
                        statements.append(_Statement(save, name, (variable,)))
        return statements

    def _reserved_names(self, item: str) -> set[str]:
        """Return the names in the script that variables of data must not use."""
        names = ("pipeline", "Pipeline", "copy", "routes", "match_routes", "Path")
        return {*names, "project_root", "nodes", item}

    @staticmethod
    def _dataset_code(kind: str, port: str | None, target: str, item: str) -> str:
        """Return the expression loading data of the dataset, e.g. ``raw``.

        ``port`` is the data type of a recording other than the item's own.
        """
        return f"{item}.load_{kind}({'' if port is None else repr(port)})"

    def _call_code(
        self, n, node_sources, arguments, outputs, remaining, pending, target
    ):
        """Return the code calling a node with the variables of its inputs.

        ``remaining`` counts the later nodes using the results of a node,
        ``pending`` the later uses of each value.
        """
        # Results used by later nodes are passed as copies. The pipeline
        # function copies data of the dataset, and all inputs with it.
        copied = any(
            all(dataset for _, dataset in members) for members in node_sources.values()
        )
        calls = []
        for parameter, names in arguments.items():
            members = node_sources[parameter]
            values = []
            for (key, dataset), variable in zip(members, names, strict=True):
                if not dataset and not copied and remaining[key[0]] > 0:
                    self._uses_copy = True
                    variable = f"copy({variable})"
                values.append(variable)
            # Reports name even a single source.
            accepts_any = self.ct.get_input_meta(n["name"], parameter).get(
                "accepts_any"
            )
            value = values[0]
            if len(values) > 1 or accepts_any:
                self._uses_routes = True
                labels = member_names([key for key, _ in members])
                entries = ", ".join(
                    f"{label!r}: {value}"
                    for label, value in zip(labels, values, strict=True)
                )
                value = f"routes({{{entries}}})"
            matched = n.get("matched_routes", {}).get(parameter)
            if matched:
                self._matches_routes = True
                value = f"match_routes({value}, {matched!r})"
            calls.append(f"{parameter}={value}")
        if n.get("overwrite_files"):
            calls.append("force=True")
        # Of plot nodes, it is only part of the outputs while it is connected.
        if any(self.is_figures(self.ct, n["name"], output) for output in n["outputs"]):
            calls.append("capture_figures=True")
        if n.get("save_figures"):
            calls.append("save_figures=True")
        if not n.get("show_figures", True):
            calls.append("show_figures=False")
            connected = [o for o, nodes in n["outputs"].items() if nodes]
            if set(connected) - {FIGURES}:
                # Later nodes may use the figures.
                calls.append("keep_figures=True")
        call = f"nodes.{self._functions[n['name']]}({', '.join(calls)})"
        return f"{', '.join(outputs)} = {call}\n" if outputs else f"{call}\n"

    def _derivative_load(self, node, parameter, key, item, assign, statements):
        """Return the variable of a saved result loaded for an input, if any."""
        name = node["name"]
        source = self._source(key)
        if self.is_figures(self.ct, *key):
            variable = assign(key, FIGURES)
            level = "".join(f", {a}" for a in self._level_argument(node, key[0]))
            code = (
                f"{variable} = {item}.load({name!r}, {parameter!r}, {source}{level})\n"
            )
            statements.append(_Statement(code, name, assigns=(variable,)))
            return variable
        if self.ct.get_input_meta(name, parameter).get("accepts_any"):
            # Each source is read by its own type.
            node = {**node, **self.source_ports(node, parameter, *key)}
        match, fields, load_name = self.resolve_read(self.ct, name, parameter, node)
        if match is None:
            return None
        arguments = [repr(name), repr(parameter), source]
        default = self.resolve_read(
            self.ct, name, parameter, {"input_ports": {parameter: [key[1]]}}, False
        )
        if (default[0].function if default[0] else None, default[1:]) != (
            match.function,
            (fields, load_name),
        ):
            connected = node.get("input_ports", {}).get(parameter) or [
                producer
                for producer in node.get("inputs", {}).get(parameter, [])
                if isinstance(producer, str) and not producer.startswith("Input-")
            ]
            types = node.get("input_types", {}).get(parameter, [])
            arguments.append(f"ports={list(dict.fromkeys([*types, *connected]))!r}")
        # Sources of a report can differ, so its data is checked when loading.
        if parameter in node.get("condition_inputs", []) and not self.ct.get_input_meta(
            name, parameter
        ).get("accepts_any"):
            arguments.append("conditions=True")
        arguments += self._level_argument(node, key[0])
        variable = assign(key, load_name)
        statements.append(
            _Statement(
                f"{variable} = {item}.load({', '.join(arguments)})\n",
                name,
                assigns=(variable,),
            )
        )
        return variable

    def _source(self, key: tuple[str, str]) -> str:
        """Return the argument naming a saved result, e.g. ``'filter:raw'``."""
        return repr(":".join(key))

    def _level_argument(self, node, producer: str) -> list[str]:
        """Return the argument with the level of a producer, if it differs from its own.

        Nodes after a node for groups run for groups, whatever their function is for.
        """
        level = node.get("upstream_levels", {}).get(producer)
        if level not in GROUP_LEVELS or level == self.ct.function_target(producer):
            return []
        return [f"level={level!r}"]

    def _save_statement(self, node, output, outputs, input_types, item):
        """Return the statement saving a node result, if it has a writer."""
        name = node["name"]
        match, fields = self.resolve_write(self.ct, name, output, node, input_types)
        if match is None:
            return None
        variable = outputs[list(node["outputs"]).index(output)]
        arguments = [variable]
        if len(node["outputs"]) > 1:
            arguments.append(repr(output))
        default = self.resolve_write(
            self.ct, name, output, {"output_ports": {output: []}}, input_types, False
        )
        if (default[0].function if default[0] else None, default[1]) != (
            match.function,
            fields,
        ):
            ports = node.get("output_ports", {}).get(output) or []
            arguments.append(f"ports={ports!r}")
        # Pipelines before per-output saving overwrite all outputs or none.
        overwrite = node.get("overwrite_outputs", node["outputs"])
        if node.get("force_overwrite") and output in overwrite:
            arguments.append("force=True")
        return f"{item}.save({', '.join(arguments)})\n"

    @staticmethod
    def _free_memory(statements: list[_Statement]) -> list[_Statement]:
        """Delete variables after their last use, so their data can be freed."""
        result = []
        for index, statement in enumerate(statements):
            result.append(statement)
            later = statements[index + 1 :]
            unused = []
            for variable in dict.fromkeys((*statement.uses, *statement.assigns)):
                following = next(
                    (s for s in later if variable in (*s.uses, *s.assigns)), None
                )
                # A variable assigned again right away frees its data anyway.
                if following is None or (
                    variable not in following.uses and following is not later[0]
                ):
                    unused.append(variable)
            if unused:
                result.append(_Statement(f"del {', '.join(unused)}\n", statement.node))
        return result


def pinned_requirement(distribution: str, fallback_url: str | None = None) -> str:
    """Return a requirement for the installed version of a distribution.

    Packages installed from a Git repository are pinned to their commit, because
    they need not be published on a package index.
    """
    try:
        dist = importlib.metadata.distribution(distribution)
    except importlib.metadata.PackageNotFoundError:
        return f"{distribution} @ git+{fallback_url}" if fallback_url else distribution
    direct_url = json.loads(dist.read_text("direct_url.json") or "{}")
    vcs_info = direct_url.get("vcs_info", {})
    if vcs_info.get("vcs") == "git" and vcs_info.get("commit_id"):
        return f"{distribution} @ git+{direct_url['url']}@{vcs_info['commit_id']}"
    return f"{distribution}=={dist.version}"


class ExportError(Exception):
    """An expected problem that prevents an export, e.g. a missing plugin file.

    It is shown to the user as a warning, not as an application error.
    """


def _plugin_distribution(plugin_name: str, metadata: dict) -> str:
    """Return the distribution providing an installed plugin."""
    distribution = metadata.get("distribution_name")
    if distribution is None:
        # Registrations of older versions name the module only.
        module_name = metadata.get("module_name", plugin_name).split(".")[0]
        distributions = importlib.metadata.packages_distributions().get(module_name, [])
        distribution = distributions[0] if distributions else module_name
    return distribution


def project_problems(controller) -> list[str]:
    """Return the problems preventing a project export, e.g. missing plugins."""
    problems = []
    for plugin_name, metadata in controller.get("plugin_meta", {}).items():
        if metadata.get("plugin_type") == "path":
            if not plugin_name.isidentifier():
                problems.append(
                    f"The local plugin '{plugin_name}' needs a valid Python name."
                )
                continue
            paths = controller.plugin_paths(plugin_name)
            if "config_path" not in paths or "script_path" not in paths:
                problems.append(f"The location of plugin '{plugin_name}' is unknown.")
            elif not all(
                Path(paths[key]).expanduser().is_file()
                for key in ("config_path", "script_path")
            ):
                problems.append(
                    f"The files of plugin '{plugin_name}' could not be found."
                )
        else:
            distribution = _plugin_distribution(plugin_name, metadata)
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", distribution):
                problems.append(
                    f"The package of plugin '{plugin_name}' is unknown "
                    f"('{distribution}')."
                )
    return problems


def export_project(
    controller,
    node_sequence,
    archive_path,
    node_config,
    *,
    environment_lock=None,
    comments=True,
):
    """Write a portable project with its pipeline, script and local plugins.

    With ``environment_lock``, the locked requirements and the environment the
    script checks before running replace the ``pyproject.toml``. ``comments``
    starts the code of each node in the script with a comment.
    """
    archive_path = Path(archive_path)
    project_config = deepcopy(controller._config)
    project_config["node_config"] = node_config
    # A project has the dataset of the exported run only.
    project_config.pop("datasets", None)
    nodes = project_config.pop("dataset_nodes", {}).get(controller.dataset_key or "")
    if nodes:
        project_config["dataset_nodes"] = {"": nodes}
    project_config["bids_dataset_name"] = controller.get("bids_dataset_name")
    requirements = {"mne-nodes"}
    plugin_files = []

    problems = project_problems(controller)
    if problems:
        raise ExportError("\n".join(problems))
    for plugin_name, metadata in project_config.get("plugin_meta", {}).items():
        if metadata.get("plugin_type") == "path":
            paths = controller.plugin_paths(plugin_name)
            config_path = Path(paths["config_path"]).expanduser().resolve()
            script_path = Path(paths["script_path"]).expanduser().resolve()
            plugin_root = config_path.parent
            # A package is imported under the name of its folder, which can differ
            # from the plugin's name, e.g. mne_nodes_mne and mne.
            is_package = (plugin_root / "__init__.py").is_file()
            folder = Path("plugins", plugin_root.name if is_package else plugin_name)
            for plugin_file in plugin_root.rglob("*"):
                relative_path = plugin_file.relative_to(plugin_root)
                if (
                    plugin_file.is_file()
                    and not plugin_file.is_symlink()
                    and "__pycache__" not in plugin_file.parts
                    and plugin_file.suffix != ".pyc"
                    and not any(part.startswith(".") for part in relative_path.parts)
                    and plugin_file.resolve() != archive_path.resolve()
                ):
                    archive_name = folder / relative_path
                    plugin_files.append((plugin_file, archive_name))
            # The exported project brings its plugins, so it stores their paths.
            metadata["config_path"] = (
                folder / config_path.relative_to(plugin_root)
            ).as_posix()
            metadata["script_path"] = (
                folder / script_path.relative_to(plugin_root)
            ).as_posix()
        else:
            distribution = _plugin_distribution(plugin_name, metadata)
            requirements.add(
                pinned_requirement(distribution, metadata.get("plugin_github"))
            )

    script = CodeGenerator(
        controller, node_sequence, portable=True, comments=comments
    ).code
    if environment_lock is not None:
        script = (
            "from pathlib import Path\n"
            "from mne_nodes.backend.verify_environment import verify_environment\n\n"
            "verify_environment(\n"
            "    Path(__file__).resolve().parent / 'environment.json'\n"
            ")\n\n" + script
        )
    config_json = json.dumps(project_config, indent=4, cls=TypedJSONEncoder)
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", archive_path.stem).strip("-._")
    dependencies = "".join(f"    {json.dumps(req)},\n" for req in sorted(requirements))
    pyproject = f"""# Run the pipeline with "uv run pipeline.py", which installs the dependencies.
[project]
name = {json.dumps(name or "mne-nodes-pipeline")}
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
{dependencies}]

[tool.uv]
# The pipeline is a project, not a package to build.
package = false
"""
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("pipeline.py", script)
        archive.writestr("pipeline.json", config_json)
        # The settings of the dataset, for a copy of it in the data folder
        archive.writestr(
            profile_path("data").as_posix(), profile_text(controller.dataset_profile())
        )
        if environment_lock is None:
            archive.writestr("pyproject.toml", pyproject)
        else:
            locked_requirements, environment = environment_lock
            archive.writestr("requirements.txt", locked_requirements)
            archive.writestr("environment.json", environment)
        for plugin_file, archive_name in plugin_files:
            archive.write(plugin_file, archive_name.as_posix())
    return archive_path
