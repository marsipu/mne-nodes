import importlib.metadata
import json
import pprint
import re
import textwrap
import zipfile
from collections import Counter
from copy import deepcopy
from pathlib import Path

from mne_nodes.backend.conditions import condition_parameter
from mne_nodes.backend.function_parser import suffix_for_ports
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.io_registry import match_port
from mne_nodes.logger import logger


class CodeGenerator:
    """Generate pipeline code with optional framed progress output.

    Formatting defaults to enabled for application runs. Exports pass the
    user's choice explicitly.
    """

    def __init__(
        self,
        controller,
        node_sequence,
        portable=False,
        *,
        rich_output: bool = True,
        readable: bool = False,
    ):
        self.ct = controller
        self.node_sequence = node_sequence
        self.portable = portable
        self.rich_output = rich_output
        self.readable = readable

        self.code = self.generate_code()

    @property
    def jupyter_script(self):
        """Return the generated code with Jupyter cell markers."""
        code = re.sub(r"(?m)^(# (?:Target|Selection-Type):)", r"# %%\n\1", self.code)
        return f"# %%\n{code}"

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
    def tab(num_tabs=1, tab_size=4):
        """Return a string of tabs for indentation."""
        return " " * (num_tabs * tab_size)

    @staticmethod
    def base_func_name(name):
        """Strip the disambiguating '-<N>' node-name suffix, e.g. for duplicate
        function nodes, to get the actual importable/callable function name."""
        return re.sub(r"-\d+$", "", name)

    _match_port = staticmethod(match_port)

    @staticmethod
    def resolve_read(controller, func_name, input_name, node_info):
        """Resolve read function, BIDSPath fields and variable name."""
        input_meta = controller.get_input_meta(func_name, input_name)
        suffix_meta = input_meta.get("suffix")
        accepted_ports = input_meta.get("accepted_ports") or []
        connected_ports = node_info.get("input_ports", {}).get(input_name) or [
            cp
            for cp in node_info.get("inputs", {}).get(input_name, [])
            if isinstance(cp, str) and not cp.startswith("Input-")
        ]

        # Prioritize input port name and connected upstream port(s)
        if connected_ports:
            candidates = [input_name] + connected_ports
        else:
            candidates = [input_name] + accepted_ports

        match = controller.find_io("read", candidates, input_meta.get("read"))
        if match is None:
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
    def resolve_write(controller, func_name, output_name, node_info, func_inputs):
        """Resolve write function and BIDSPath fields for an output."""
        output_meta = controller.get_output_meta(func_name, output_name)
        write_meta = output_meta.get("write")
        suffix_meta = output_meta.get("suffix")
        accepted_ports = output_meta.get("accepted_ports") or []
        connected_ports = node_info.get("output_ports", {}).get(output_name) or []
        input_types = [
            "raw" if value in ("_recording_raw", "raw_er") else value
            for value in func_inputs.values()
            if isinstance(value, str)
        ]

        candidates = (
            [output_name] + input_types + connected_ports
            if input_types or connected_ports
            else [output_name] + accepted_ports
        )
        if write_meta is None:
            # The registry is only searched for the ports this output accepts.
            own_ports = {output_name, *accepted_ports}
            candidates = [
                c
                for c in dict.fromkeys(candidates + accepted_ports)
                if isinstance(c, str) and own_ports & {c, c.rstrip("s"), c + "s"}
            ]
        match = controller.find_io("write", candidates, write_meta)
        if match is None:
            if write_meta is not None:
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
        return match, fields

    @staticmethod
    def _bids_fields(suffix, extension):
        """Return the BIDSPath update arguments of a derivative file."""
        # BIDS suffixes are alphanumeric, e.g. "noisecov" for "noise_cov".
        suffix = re.sub(r"[^a-zA-Z0-9]", "", suffix)
        fields = f"suffix={suffix!r}"
        if extension:
            fields += f", extension={extension!r}"
        return fields

    def _logged_call(self, kind, name, code, source=None):
        """Optionally wrap code in a framed progress block."""
        if not self.rich_output:
            return code.rstrip("\n") + "\n"
        args = repr(name)
        if source is not None:
            args += f", {source}"
        return f"with _log.{kind}({args}):\n{self._indent(code)}"

    def _timed_call(self, name, func_line):
        """Optionally frame a node function call."""
        if self.readable and self.rich_output and "\n" not in func_line:
            assignment, separator, call = func_line.partition(" = ")
            prefix = f"{assignment} = " if separator else ""
            call = call if separator else assignment
            return f"{prefix}_state.call({name!r}, lambda: {call})\n"
        return self._logged_call("function", name, func_line)

    def _indent(self, code, num_tabs=1):
        """Indent a code string by a given number of tabs."""
        indent_str = self.tab(num_tabs)
        # If line empty, don't indent
        indented_code = "\n".join(
            indent_str + line for line in code.splitlines() if line != ""
        )
        indented_code += "\n"
        return indented_code

    def _build_header(self, function_names):
        if self.portable:
            config_setup = (
                "import os\n"
                "project_root = Path(__file__).resolve().parent\n"
                "os.chdir(project_root)\n"
                "os.environ['MNENODES_SETTINGS_DIR'] = str(\n"
                "    project_root / '.mne-nodes'\n"
                ")\n"
                "settings = Settings()\n"
            )
            config_path = "project_root / 'pipeline.json'"
            settings_import = "from mne_nodes.backend.settings import Settings\n"
            controller_setup = ", settings=settings"
            project_paths = (
                "\n"
                "# Configure project-local data and output paths\n"
                "# Set MNENODES_BIDS_ROOT to use a dataset outside this project\n"
                "bids_root = Path(os.environ.get(\n"
                "    'MNENODES_BIDS_ROOT', project_root / 'data'\n"
                ")).expanduser().resolve()\n"
                "bids_root.mkdir(parents=True, exist_ok=True)\n"
                "settings.set('bids_root', bids_root)\n"
                "for key, folder in (\n"
                "    ('deriv_root', project_root / 'derivatives'),\n"
                "    ('plot_root', project_root / 'plots'),\n"
                "):\n"
                "    folder.mkdir(parents=True, exist_ok=True)\n"
                "    settings.set(key, folder)\n"
                "settings.set('plot_root_is_config_specific', True)\n"
            )
        else:
            config_setup = ""
            config_path = repr(str(self.ct.ensure_config_path(interactive=False)))
            settings_import = ""
            controller_setup = ""
            project_paths = ""
        code = (
            "# This code was generated by mne-nodes\n\n"
            "import mne_nodes\n"
            "from pathlib import Path\n"
            "from mne_bids import get_bids_path_from_fname\n"
            "from mne_nodes.backend.controller import Controller\n"
            "from mne_nodes.backend.pipeline_utils import init_plotting\n\n"
            f"{settings_import}"
            f"{config_setup}"
            "# Disable gui-mode\n"
            "mne_nodes.gui_mode = False\n\n"
            "# Show plots without blocking the pipeline\n"
            "init_plotting()\n\n"
            "# Load controller\n"
            f"config_path = Path({config_path})\n"
            "if not config_path.is_file():\n"
            "    raise FileNotFoundError(f'Pipeline file not found: {config_path}')\n"
            f"ct = Controller(config_path=config_path{controller_setup})\n"
            f"{project_paths}\n"
            "# Inject plugins into global namespace\n"
            "# Load plugin namespaces\n"
        )
        # Built-in read/write functions are called from their mne module.
        for module_name in sorted(self._io_modules):
            code += f"import {module_name}\n"
        plugin_names = sorted(
            {
                self.ct.get_plugin_from_function(function_name)
                for function_name in function_names
            }
        )
        for plugin_name in plugin_names:
            code += (
                f"{self._plugin_namespace(plugin_name)} = ct.plugins[{plugin_name!r}]\n"
            )

        code += "\n"

        return code

    @staticmethod
    def _plugin_namespace(plugin_name):
        """Return the generated-script namespace for a plugin."""
        namespace = re.sub(r"\W", "_", plugin_name)
        if namespace and namespace[0].isdigit():
            namespace = f"plugin_{namespace}"
        return namespace

    def _qualified_call(self, func_name, function_names, builtin=False):
        """Return a plugin-namespace reference for a registered function.

        Records non-method functions so their plugin namespace (or the module of
        a built-in read/write function) is available in the generated header.
        """
        if builtin:
            func_meta = self.ct.io_meta[func_name]
            if func_meta["class_name"] is None:
                self._io_modules.add(func_meta["module_name"])
                return f"{func_meta['module_name']}.{func_name}"
            return func_name
        func_meta = self.ct.get_function_meta(func_name)
        callable_name = func_meta.get("callable_name", func_name)
        if func_meta.get("class_name") is None:
            function_names.add(func_name)
            plugin_name = self.ct.get_plugin_from_function(func_name)
            return f"{self._plugin_namespace(plugin_name)}.{callable_name}"
        return callable_name

    @staticmethod
    def _condition_call(
        name,
        func_name,
        func_line,
        func_meta,
        func_inputs,
        outputs,
        receiver,
        condition_vars,
        source,
    ):
        """Return the call of a node, running it per condition if needed.

        A node runs once per condition if it selects conditions with a
        ``ConditionGui`` parameter or gets data per condition, see conditions.py.
        Inputs marked ``all_conditions`` get the data of all conditions.

        Returns whether the node runs per condition, its call and the
        parameters for its fingerprint.
        """
        parameters = f"ct.func_parameters({name!r})"
        port_meta = func_meta["inputs"]
        combined = [
            param
            for param, var in func_inputs.items()
            if var in condition_vars and port_meta.get(param, {}).get("all_conditions")
        ]
        per_condition_inputs = [
            param
            for param, var in func_inputs.items()
            if var in condition_vars and param not in combined
        ]
        cond_param = condition_parameter(func_meta)
        receiver_per_condition = receiver is not None and receiver[1] in condition_vars
        if (
            cond_param is None
            and not per_condition_inputs
            and not receiver_per_condition
        ):
            for param in combined:
                var = func_inputs[param]
                func_line = func_line.replace(
                    f"{param}={var}", f"{param}=ct.all_conditions({var})"
                )
            return False, func_line, parameters
        inputs = dict(func_inputs)
        function = func_name
        if receiver is not None:
            inputs[receiver[0]] = receiver[1]
            function = repr(func_name)
        input_dict = ", ".join(f"{param!r}: {var}" for param, var in inputs.items())
        args = [function, f"{{{input_dict}}}", parameters]
        prefix = ""
        if cond_param is not None:
            prefix = (
                f"_conditions = ct.selected_conditions({name!r}, {cond_param!r}, "
                f"{source})\n"
            )
            args += ["conditions=_conditions", f"condition_parameter={cond_param!r}"]
            # The definitions of the conditions are part of the fingerprint.
            parameters = f"{{**{parameters}, {cond_param!r}: _conditions}}"
        if combined:
            args.append(f"combined={combined!r}")
        if receiver is not None:
            args.append(f"receiver={receiver[0]!r}")
        if len(outputs) > 1:
            args.append(f"n_outputs={len(outputs)}")
        assign = f"{', '.join(outputs)} = " if outputs else ""
        call = f"{prefix}{assign}ct.call_per_condition({', '.join(args)})"
        return True, call, parameters

    def _save_code(
        self,
        name,
        op,
        node_info,
        func_inputs,
        target,
        function_names,
        per_condition=False,
    ):
        """Return the code saving an output, unless its file is up to date.

        Data per condition is saved to one file per condition, which has the
        entity ``desc-<condition>``.
        """
        write_match, fields = self.resolve_write(
            self.ct, name, op, node_info, func_inputs
        )
        if write_match is None:
            return ""
        if self.readable:
            write_meta = self.ct.io_meta_for(write_match)
            method = (
                write_match.function.split(".")[-1]
                if write_meta["class_name"] is not None
                else None
            )
            writer = (
                "None"
                if method
                else self._qualified_call(
                    write_match.function, function_names, builtin=write_match.builtin
                )
            )
            self._readable_plan[name].setdefault("save", {})[op] = {
                "fields": fields,
                "writer_name": write_match.function,
                "method": method,
                "overwrite": "overwrite" in write_meta.get("parameters", {}),
                "force": bool(node_info.get("force_overwrite")),
                "per_condition": per_condition,
                "rich_output": self.rich_output,
            }
            return self._indent(f"_state.save({name!r}, {op!r}, {op}, {writer})\n")
        bids_fields = self._bids_fields(fields["suffix"], fields.get("extension"))
        data = op
        condition = ""
        base_bids_fields = bids_fields
        if per_condition:
            data = "_data"
            bids_fields += ", description=ct.condition_label(_condition)"
            condition = ", condition=_condition"
        base_path_code = ""
        if target == "file":
            if per_condition:
                base_path_code = (
                    f"condition_base_path = bp.copy().update({base_bids_fields}, "
                    "root=ct.deriv_root, check=False).fpath\n"
                )
            code = (
                f"data_path = bp.copy().update({bids_fields}, root=ct.deriv_root, "
                "check=False).fpath\n"
                "data_path.parent.mkdir(parents=True, exist_ok=True)\n"
            )
        else:
            if per_condition:
                base_path_code = (
                    f"condition_base_path = members[0].copy().update(subject=item, "
                    f"{base_bids_fields}, root=ct.deriv_root, check=False)\n"
                )
            code = (
                f"data_path = members[0].copy().update(subject=item, {bids_fields}, "
                "root=ct.deriv_root, check=False)\n"
                "data_path.mkdir(exist_ok=True)\n"
            )
        write_meta = self.ct.io_meta_for(write_match)
        code += (
            f"write_kwargs = ct.get_output_meta({name!r}, {op!r}).get("
            "'write_kwargs') or {}\n"
        )
        # Files are only written if their data changed, see provenance.py.
        if "overwrite" in write_meta.get("parameters", {}):
            code += 'write_kwargs = {"overwrite": True, **write_kwargs}\n'
        options = ""
        if node_info.get("force_overwrite"):
            options += ", force=True"
        options += condition
        if self.rich_output:
            options += ", rich_output=True"
        if write_meta["class_name"] is not None:
            # Called on the produced instance directly.
            method_name = write_match.function.split(".")[-1]
            write = f"{data}.{method_name}(data_path, **write_kwargs)"
        else:
            write_call = self._qualified_call(
                write_match.function, function_names, builtin=write_match.builtin
            )
            # The file path is the first argument of a save function.
            write = f"{write_call}(data_path, {data}, **write_kwargs)"
        code += (
            "_prov.save(\n"
            f"    {op!r}, data_path, {data}, {write_match.function!r}, write_kwargs,\n"
            f"    lambda: {write},\n"
            f"    {name!r}, lambda: ct.func_parameters({name!r}){options},\n"
            ")\n"
        )
        if per_condition:
            code += "_condition_paths[_condition] = data_path\n"
            code = (
                base_path_code
                + "_condition_paths = {}\n"
                + f"for _condition, _data in {op}.items():\n"
                + self._indent(code)
                + "_prov.write_condition_manifest(condition_base_path, "
                "_condition_paths)\n"
            )
        return self._indent(f"# Save {op}\n" + code, 1)

    def _execution_batches(self):
        """Group items sharing one smart plan, so skipped values are loaded safely."""
        for target, nodes in self.node_sequence.items():
            if not any("run_items" in node for node in nodes):
                yield target, nodes, None
                continue
            run_items = [set(node.get("run_items", [])) for node in nodes]
            for scope, items in self.ct.execution_inputs().items():
                if (scope in self.ct.scopes) != (target == "group"):
                    continue
                batches = {}
                for item in dict.fromkeys(items):
                    plan_item = (scope, item) if target == "group" else item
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
                            "force_overwrite": bool(outputs),
                        }
                        for index, outputs in signature
                    ]
                    yield target, planned_nodes, {scope: selected}

    def _input_source(self, node, parameter, descriptions):
        sources = node["inputs"][parameter]
        if len(sources) != 1:
            raise ValueError(
                f"Input {node['name']}/{parameter} has multiple producers. "
                "Connect a same-type shared-source chain or an explicit merge step."
            )
        producer = sources[0]
        dataset = parameter in node.get("dataset_inputs", []) or producer.startswith(
            "Input-"
        )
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
        ports = node.get("input_ports", {}).get(parameter, [])
        candidates = [
            parameter,
            *(
                self.ct.get_input_meta(node["name"], parameter).get("accepted_ports")
                or []
            ),
        ]
        port = (
            ports[0]
            if ports
            else next(
                (candidate for candidate in candidates if candidate in outputs),
                parameter,
            )
        )
        return (producer, port), dataset

    def generate_code(self):
        """Convert a list of instructions to a Python code string."""
        self.ct.discard_legacy_segmentation_checks()
        descriptions = {
            node["name"]: node
            for nodes in self.node_sequence.values()
            for node in nodes
        }
        notebook_cells = [
            {
                "cell_type": "markdown",
                "id": "cell-0",
                "metadata": {},
                "source": [
                    "# MNE-Nodes pipeline\n",
                    "\n",
                    (
                        "Run the code cells from top to bottom. Each function has "
                        "its own cell and runs over the selected inputs.\n"
                    ),
                ],
            }
        ]

        def add_notebook_cell(cell_type, source):
            notebook_cells.append(
                {
                    "cell_type": cell_type,
                    "id": f"cell-{len(notebook_cells)}",
                    "metadata": {},
                    "source": source.splitlines(keepends=True),
                    **(
                        {"execution_count": None, "outputs": []}
                        if cell_type == "code"
                        else {}
                    ),
                }
            )

        # Get available datatypes
        data_types = self.ct.get_datatypes()
        import_function_names = set()
        self._io_modules = set()
        body = "from copy import deepcopy\n\n"
        if self.readable:
            body += "from mne_nodes.backend.pipeline_runtime import PipelineRuntime\n\n"
        if self.rich_output:
            body += "from mne_nodes.backend import process_log as _log\n\n"
        body += "_subject_cache = {}\n"
        if self.rich_output:
            body += f"_pipeline_start = _log.pipeline_start({self.ct.name!r})\n"
        body += "\n"
        notebook_prelude = body
        readable_plans = []
        # Iterate nodes
        for target, nodes, planned_inputs in self._execution_batches():
            if len(nodes) == 0:
                continue
            body += f"# Target: {target}\n"
            add_notebook_cell("markdown", f"## Target: {target}\n")
            execution_inputs = (
                self.ct.execution_inputs() if planned_inputs is None else planned_inputs
            )
            for selection_type in [
                key
                for key, items in execution_inputs.items()
                if len(items) > 0 and key not in self.ct.non_selectable_datatypes
            ]:
                if (selection_type in self.ct.scopes and target == "file") or (
                    selection_type in data_types
                    and selection_type not in self.ct.scopes
                    and target == "group"
                ):
                    continue
                loaded_data = set()
                subject_data = set()
                stored_data = {}
                remaining = Counter(
                    producer
                    for node in nodes
                    for producer in {
                        source
                        for sources in node["inputs"].values()
                        for source in sources
                    }
                )
                # Variables holding data per condition, see conditions.py
                condition_vars = set()
                body += f"# Selection-Type: {selection_type}\n"
                if target == "group":
                    body += f"group = ct.get_group_by('{selection_type}')\n"
                if planned_inputs is None:
                    body += f"_items = ct.execution_inputs()['{selection_type}']\n"
                else:
                    body += f"_items = {execution_inputs[selection_type]!r}\n"
                add_notebook_cell("markdown", f"### Selection: {selection_type}\n")
                if target == "group":
                    add_notebook_cell(
                        "code", f"group = ct.get_group_by({selection_type!r})\n"
                    )
                notebook_node_codes = []
                if self.rich_output:
                    body += "for _index, item in enumerate(_items, 1):\n"
                    body += self._indent(
                        f"_log.item_start({selection_type!r}, item, _index, len(_items))\n"
                    )
                else:
                    body += "for item in _items:\n"
                # Prepare bids-paths
                if target == "file" and selection_type in data_types:
                    body += self._indent("bp = get_bids_path_from_fname(item)\n", 1)
                    item_sources = "[bp]"
                    source = "bp"
                elif target == "group":
                    # For group-data, load member bids-paths as a list
                    body += self._indent("members = group[item]\n", 1)
                    item_sources = "members"
                    source = "members"
                else:
                    # No bids-path is defined, e.g. for a stale selection type.
                    item_sources = "[]"
                    source = "None"
                # Fingerprints and source files of the item's data, see provenance.py
                prov_setup = (
                    f"_prov = ct.provenance(item, {item_sources})\n_node_data = {{}}\n"
                )
                if self.readable:
                    plan_index = len(readable_plans)
                    readable_plans.append({})
                    self._readable_plan = readable_plans[plan_index]
                    prov_setup = (
                        f"_prov = ct.provenance(item, {item_sources})\n"
                        f"_state = PipelineRuntime(ct, _prov, {source}, item, "
                        f"{target!r}, _pipeline_plans[{plan_index}], _subject_cache)\n"
                    )
                body += self._indent(prov_setup, 1)
                for n in nodes:
                    node_start = len(body)
                    name = n["name"]
                    func_meta = n["function_meta"]
                    base_name = self.base_func_name(name)
                    # Only add functions that are not methods of a class
                    external = "command" in func_meta or func_meta.get(
                        "uses_freesurfer"
                    )
                    if func_meta["class_name"] is None and not external:
                        import_function_names.add(base_name)
                    # Inputs are taken from the connected producer's stored data or
                    # loaded from disk. Matching earlier results by name would mix up
                    # branches, e.g. processed raw data and empty-room recordings.
                    func_inputs: dict[str, str] = {}
                    loading_needed = list(func_meta["inputs"])
                    input_sources = {
                        parameter: self._input_source(n, parameter, descriptions)
                        for parameter, sources in n["inputs"].items()
                        if sources
                    }
                    for parameter, (key, _) in input_sources.items():
                        if key in stored_data:
                            func_inputs[parameter] = f"_node_data[{key!r}]"
                            if parameter in loading_needed:
                                loading_needed.remove(parameter)
                    # Inputs fed with results per condition in the node graph
                    condition_inputs = set(n.get("condition_inputs", []))
                    # Inputs connected to the input node, which provides the data
                    # of the dataset. Its name is that of the dataset.
                    dataset_inputs = {
                        parameter
                        for parameter, (_, dataset) in input_sources.items()
                        if dataset
                    }
                    empty_room_inputs = {
                        param
                        for param, ports in n.get("input_ports", {}).items()
                        if "raw_er" in ports
                    } & dataset_inputs
                    anatomy_inputs = {
                        param
                        for param, ports in n.get("input_ports", {}).items()
                        if "anat" in ports
                    } & dataset_inputs
                    # Events of the recording, unlike events found by a node
                    event_inputs = {
                        param
                        for param, ports in n.get("input_ports", {}).items()
                        if "events" in ports
                    } & dataset_inputs
                    recording_inputs = {
                        param
                        for param, ports in n.get("input_ports", {}).items()
                        if any(port in self.ct.raw_types for port in ports)
                    } & dataset_inputs
                    # Only load inputs that are actually connected to something.
                    # Unconnected (optional) inputs are simply omitted from the call.
                    # A connected-but-unloaded input means the pipeline is being
                    # started from a subsequent node, so it must be read from disk.
                    inputs = [ip for ip in loading_needed if n["inputs"].get(ip)]
                    # Bids-path(s) to pass to the controller loading-methods
                    for ip in inputs:
                        if (
                            ip == "raw_er" and ip in dataset_inputs
                        ) or ip in empty_room_inputs:
                            if "raw_er" not in loaded_data:
                                body += self._indent(
                                    self._logged_call(
                                        "loading",
                                        "empty-room raw",
                                        f"raw_er = ct.load_raw_er({source})",
                                    ),
                                    1,
                                )
                                loaded_data.add("raw_er")
                            func_inputs[ip] = "raw_er"
                            continue
                        if ip in recording_inputs or ip in event_inputs:
                            if "_recording_raw" not in loaded_data:
                                body += self._indent(
                                    self._logged_call(
                                        "loading",
                                        "raw",
                                        f"_recording_raw, event_id = ct.load_raw({source})",
                                    ),
                                    1,
                                )
                                loaded_data.update({"_recording_raw", "event_id"})
                            if ip in event_inputs:
                                if "_recording_events" not in loaded_data:
                                    body += self._indent(
                                        "_recording_events = ct.load_events("
                                        "_recording_raw, event_id)\n",
                                        1,
                                    )
                                    loaded_data.add("_recording_events")
                                func_inputs[ip] = "_recording_events"
                                continue
                            func_inputs[ip] = "_recording_raw"
                            continue
                        # Load selected data-types (if not already loaded)
                        if ip in ("raw", "event_id") and ip in dataset_inputs:
                            if "_recording_raw" not in loaded_data:
                                body += self._indent(
                                    self._logged_call(
                                        "loading",
                                        "raw",
                                        f"_recording_raw, event_id = ct.load_raw({source})",
                                    ),
                                    1,
                                )
                                loaded_data.update({"_recording_raw", "event_id"})
                            func_inputs[ip] = (
                                "_recording_raw" if ip == "raw" else "event_id"
                            )
                        elif (
                            ip == "anat" and ip in dataset_inputs
                        ) or ip in anatomy_inputs:
                            body += self._indent(
                                self._logged_call(
                                    "loading", "anat", f"anat = ct.load_anat({source})"
                                )
                                # FreeSurfer data is not part of the BIDS datasets.
                                + "_prov.add('anat')\n",
                                1,
                            )
                            loaded_data.add("anat")
                            subject_data.add("anat")
                            func_inputs[ip] = "anat"
                        elif ip == "info" and ip in dataset_inputs:
                            raw_arg = (
                                "_recording_raw"
                                if "_recording_raw" in loaded_data
                                else "None"
                            )
                            body += self._indent(
                                self._logged_call(
                                    "loading",
                                    "info",
                                    f"info = ct.load_info({source}, raw={raw_arg})",
                                ),
                                1,
                            )
                            loaded_data.add("info")
                        elif ip == "subject" and ip in dataset_inputs:
                            body += self._indent(
                                self._logged_call(
                                    "loading",
                                    "subject",
                                    f"subject = ct.load_recording_subject({source})",
                                )
                                + "_prov.add('subject')\n",
                                1,
                            )
                            loaded_data.add("subject")
                            subject_data.add("subject")
                        elif ip == "trans" and ip in dataset_inputs:
                            body += self._indent(
                                self._logged_call(
                                    "loading",
                                    "trans",
                                    f"trans = ct.load_trans({source})",
                                ),
                                1,
                            )
                            loaded_data.add("trans")
                        else:
                            # Load data from derivatives
                            read_match, fields, load_name = self.resolve_read(
                                self.ct, name, ip, n
                            )
                            if read_match is None:
                                input_sources.pop(ip)
                                continue
                            bids_fields = self._bids_fields(
                                fields["suffix"], fields.get("extension")
                            )

                            read_call = self._qualified_call(
                                read_match.function,
                                import_function_names,
                                builtin=read_match.builtin,
                            )
                            # Load data from storage
                            body += self._indent(f"# Load {load_name}", 1)
                            # Extra arguments configured for this input port
                            body += self._indent(
                                f"read_kwargs = ct.get_input_meta({name!r}, "
                                f"{ip!r}).get('read_kwargs') or {{}}\n",
                                1,
                            )
                            if (
                                read_match.function.endswith("read_evokeds")
                                and load_name == "evoked"
                            ):
                                body += self._indent(
                                    "read_kwargs.setdefault('condition', 0)\n", 1
                                )
                            # This assumes, that the file-path is always the first
                            # argument in a load-function.
                            if ip in condition_inputs:
                                # Saved per condition, see conditions.py
                                read = f"ct.read_conditions({read_call}, {{}}, **read_kwargs)"
                                condition_vars.add(load_name)
                            else:
                                read = f"{read_call}({{}}, **read_kwargs)"
                            if target == "file":
                                body += self._indent(
                                    f"data_path = bp.copy().update({bids_fields}, root=ct.deriv_root, check=False).fpath\n",
                                    1,
                                )
                                body += self._indent(
                                    self._logged_call(
                                        "loading",
                                        load_name,
                                        f"{load_name} = {read.format('data_path')}",
                                        source="data_path",
                                    ),
                                    1,
                                )
                            else:
                                body += self._indent(
                                    f"data_path = [bp.copy().update({bids_fields}, root=ct.deriv_root, check=False).fpath for bp in members]\n"
                                    + self._logged_call(
                                        "loading",
                                        load_name,
                                        f"{load_name} = [{read.format('dp')} for dp in data_path]",
                                        source="data_path",
                                    ),
                                    1,
                                )
                            body += self._indent(
                                f"_prov.load({load_name!r}, data_path, "
                                f"{read_match.function!r}, read_kwargs)\n",
                                1,
                            )
                            loaded_data.add(load_name)
                            func_inputs[ip] = load_name
                        if ip not in func_inputs and ip in loaded_data:
                            func_inputs[ip] = ip
                    provenance_inputs = []
                    condition_parameters = set()
                    subject_parameters = set()
                    io_inputs = {}
                    newly_loaded = {}
                    for parameter, (key, dataset) in input_sources.items():
                        variable = func_inputs[parameter]
                        provenance_name = ":".join(key)
                        if key not in stored_data:
                            if self.readable:
                                newly_loaded[parameter] = variable
                            else:
                                body += self._indent(
                                    f"_node_data[{key!r}] = {variable}\n", 1
                                )
                            if dataset and not self.readable:
                                sources = (
                                    "()"
                                    if key[1] in {"subject", "anat"}
                                    else "_prov.sources"
                                )
                                body += self._indent(
                                    f"_prov.add({provenance_name!r}, {sources})\n", 1
                                )
                            elif not dataset and not self.readable:
                                body += self._indent(
                                    f"_prov.alias({provenance_name!r}, {variable!r})\n",
                                    1,
                                )
                            stored_data[key] = (
                                variable in subject_data,
                                variable in condition_vars
                                or parameter in condition_inputs,
                            )
                        subject_only_input, condition_input = stored_data[key]
                        if subject_only_input:
                            subject_parameters.add(parameter)
                        if condition_input:
                            condition_parameters.add(parameter)
                        func_inputs[parameter] = (
                            f"_state.data[{key!r}]"
                            if self.readable
                            else f"_node_data[{key!r}]"
                        )
                        provenance_inputs.append(provenance_name)
                        io_inputs[parameter] = (
                            "raw" if key[1] in self.ct.raw_types else key[1]
                        )
                    arguments = ", ".join(
                        f"{parameter!r}: {variable}"
                        for parameter, variable in func_inputs.items()
                    )
                    clone = False
                    if func_inputs:
                        clone = bool(dataset_inputs) or any(
                            remaining[key[0]] > 1 for key, _ in input_sources.values()
                        )
                        arguments = f"{{{arguments}}}"
                        if clone:
                            arguments = f"deepcopy({arguments})"
                        if not self.readable:
                            body += self._indent(f"_inputs = {arguments}\n", 1)
                        func_inputs = {
                            parameter: f"_inputs[{parameter!r}]"
                            for parameter in func_inputs
                        }
                    for tracked in (subject_data, condition_vars):
                        tracked.difference_update(
                            value
                            for value in list(tracked)
                            if value.startswith("_inputs[")
                        )
                    subject_data.update(func_inputs[p] for p in subject_parameters)
                    condition_vars.update(func_inputs[p] for p in condition_parameters)
                    released = []
                    for producer in {key[0] for key, _ in input_sources.values()}:
                        remaining[producer] -= 1
                        for key in list(stored_data):
                            if (
                                key[0] == producer
                                and remaining[producer] == 0
                                and not any(
                                    dataset and source_key == key
                                    for source_key, dataset in input_sources.values()
                                )
                            ):
                                if self.readable:
                                    released.append(key)
                                else:
                                    body += self._indent(
                                        f"del _node_data[{key!r}]\n", 1
                                    )
                                del stored_data[key]
                    if self.readable:
                        readable_plans[plan_index][name] = {
                            "sources": input_sources,
                            "loaded_names": newly_loaded,
                            "clone": clone,
                            "release": released,
                            "context": {
                                key: n.get(key, {})
                                for key in ("inputs", "input_ports", "dataset_inputs")
                            },
                            "provenance_inputs": sorted(provenance_inputs),
                            "retained": list(n["outputs"]) if remaining[name] else [],
                        }
                        if func_inputs:
                            loaded = ", ".join(
                                f"{key!r}: {value}"
                                for key, value in newly_loaded.items()
                            )
                            body += self._indent(
                                f"_inputs = _state.inputs({name!r}, {{{loaded}}})\n", 1
                            )
                    body += self._indent(f"# Execute function {name}\n", 1)
                    outputs = ", ".join([*n["outputs"]])
                    func_line = ""
                    supplied_values = set(func_inputs.values())
                    if len(outputs) > 0:
                        func_line += f"{outputs} = "
                    # Inject (lowercase) class-name if the function is a method of a class
                    # This assumes, that instance references of a class always have the same name as the class but lowercase
                    receiver = None
                    if external:
                        func_name = "ct.execute_external"
                    elif func_meta["class_name"] is not None:
                        lower_class = func_meta["class_name"].lower()
                        method_receiver = func_inputs.get(lower_class, lower_class)
                        receiver = (lower_class, method_receiver)
                        supplied_values.add(method_receiver)
                        func_line += f"{method_receiver}."
                        func_name = func_meta.get("callable_name", base_name).split(
                            "."
                        )[-1]
                        func_inputs.pop(lower_class, None)
                    else:
                        func_name = func_meta.get("callable_name", base_name)
                        plugin_name = self.ct.get_plugin_from_function(name)
                        import_function_names.add(name)
                        func_name = f"{self._plugin_namespace(plugin_name)}.{func_name}"
                    func_line += f"{func_name}("
                    if external:
                        func_line += f"{name!r}, "
                    if len(func_inputs) > 0:
                        inputs = ", ".join(
                            f"{param}={var}" for param, var in func_inputs.items()
                        )
                        func_line += f"{inputs}, **ct.func_parameters('{name}'))"
                    else:
                        func_line += f"**ct.func_parameters('{name}'))"
                    per_condition, func_line, fingerprint_parameters = (
                        self._condition_call(
                            name,
                            func_name,
                            func_line,
                            func_meta,
                            func_inputs,
                            [*n["outputs"]],
                            receiver,
                            condition_vars,
                            source,
                        )
                        if not external
                        else (False, func_line, f"ct.func_parameters({name!r})")
                    )
                    if per_condition:
                        condition_vars.update(n["outputs"])
                    else:
                        condition_vars.difference_update(n["outputs"])
                    subject_only = (
                        not per_condition
                        and (bool(n["outputs"]) or external)
                        and func_meta["class_name"] is None
                        and bool(func_inputs)
                        and all(value in subject_data for value in func_inputs.values())
                    )
                    if subject_only:
                        cached_values = ", ".join(
                            dict.fromkeys([*n["outputs"], *sorted(subject_data)])
                        )
                        if self.readable:
                            keys = [repr(target), repr(name)]
                            if "subject" in subject_data:
                                keys.append("subject")
                            if "anat" in subject_data:
                                keys.append(
                                    "tuple(anat) if isinstance(anat, list) else anat"
                                )
                            output_names = list(n["outputs"])
                            call = (
                                func_line.split(" = ", 1)[1]
                                if output_names
                                else func_line
                            )
                            result = f"*{call}" if len(output_names) > 1 else call
                            tracked = [
                                value
                                for value in sorted(subject_data)
                                if value not in output_names
                            ]
                            returned = ", ".join([result, *tracked]) + ","
                            assignment = cached_values
                            call_result = (
                                f"({returned})" if output_names else f"({returned})[1:]"
                            )
                            body += self._indent(
                                f"{assignment}, = _state.cached(\n"
                                f"    {name!r}, ({', '.join(keys)}),\n"
                                f"    lambda: {call_result},\n"
                                f"    rich_output={self.rich_output},\n"
                                ")\n",
                                1,
                            )
                            subject_data.update(n["outputs"])
                        else:
                            subject_key = f"_subject_key = ({target!r}, {name!r})\n"
                            if "subject" in subject_data:
                                subject_key += "_subject_key += (subject,)\n"
                            if "anat" in subject_data:
                                subject_key += (
                                    "_subject_key += "
                                    "(tuple(anat) if isinstance(anat, list) else anat,)\n"
                                )
                            subject_key += "if _subject_key not in _subject_cache:\n"
                            body += self._indent(subject_key, 1)
                            body += self._indent(self._timed_call(name, func_line), 2)
                            body += self._indent(
                                f"_subject_cache[_subject_key] = "
                                f"deepcopy(({cached_values},))\n",
                                2,
                            )
                            cached_log = (
                                f"    _log.function_cached({name!r})\n"
                                if self.rich_output
                                else ""
                            )
                            body += self._indent(
                                "else:\n"
                                f"{cached_log}"
                                f"    {cached_values}, = "
                                "deepcopy(_subject_cache[_subject_key])\n",
                                1,
                            )
                            subject_data.update(n["outputs"])
                    else:
                        body += self._indent(self._timed_call(name, func_line), 1)
                        # Other live values may alias inputs mutated by this call.
                        immutable_subjects = {
                            func_inputs[p]
                            for p, (key, _) in input_sources.items()
                            if key[1] == "subject" and p in func_inputs
                        }
                        if supplied_values & (
                            subject_data - {"subject", *immutable_subjects}
                        ):
                            subject_data.intersection_update({"subject"})
                        subject_data.difference_update(n["outputs"])
                    if n["outputs"]:
                        # Results are identified by the call that produced them.
                        context_info = {
                            key: n.get(key, {})
                            for key in ("inputs", "input_ports", "dataset_inputs")
                        }
                        if self.readable:
                            values = ", ".join(
                                f"{output!r}: {output}" for output in n["outputs"]
                            )
                            body += self._indent(
                                f"_state.outputs({name!r}, {{{values}}}, "
                                f"{fingerprint_parameters})\n",
                                1,
                            )
                        else:
                            body += self._indent(
                                f"_prov.compute({[*n['outputs']]!r}, {name!r}, "
                                f"{fingerprint_parameters}, "
                                f"{sorted(provenance_inputs)!r}, "
                                f"context=ct.processing_context({name!r}, "
                                f"{context_info!r}, {source}))\n",
                                1,
                            )
                        if remaining[name]:
                            for output in n["outputs"]:
                                key = (name, output)
                                stored_data[key] = (
                                    output in subject_data,
                                    output in condition_vars,
                                )
                                if not self.readable:
                                    body += self._indent(
                                        f"_node_data[{key!r}] = {output}\n"
                                        f"_prov.alias({':'.join(key)!r}, {output!r})\n",
                                        1,
                                    )
                    # Save outputs (if enabled)
                    if n["checked"]:
                        for op in n.get("save_outputs", n["outputs"]):
                            body += self._save_code(
                                name,
                                op,
                                n,
                                io_inputs,
                                target,
                                import_function_names,
                                per_condition=op in condition_vars,
                            )
                    loaded_data.update(n["outputs"])
                    node_code = body[node_start:]
                    if node_code:
                        notebook_node_codes.append((name, node_code))

                selected_items = execution_inputs[selection_type]
                for item_index, item in enumerate(selected_items, 1):
                    add_notebook_cell("markdown", f"#### Item {item_index}: `{item}`\n")
                    item_setup = f"item = {item!r}\n"
                    if self.rich_output:
                        item_setup += (
                            f"_log.item_start({selection_type!r}, item, "
                            f"{item_index}, {len(selected_items)})\n"
                        )
                    if target == "file" and selection_type in data_types:
                        item_setup += "bp = get_bids_path_from_fname(item)\n"
                    elif target == "group":
                        item_setup += "members = group[item]\n"
                    add_notebook_cell("code", item_setup + prov_setup)

                    for name, node_code in notebook_node_codes:
                        add_notebook_cell("markdown", f"##### `{name}`\n")
                        add_notebook_cell("code", textwrap.dedent(node_code))

        if self.rich_output:
            body += "\n_log.pipeline_finished(_pipeline_start)\n"
        # Create header with function bindings resolved from loaded plugins.
        header = self._build_header(import_function_names)
        footer = (
            "\nprint('Pipeline finished.', flush=True)\n"
            "# Keep plot windows open until closed (if enabled in settings)\n"
            "ct.wait_for_plots()\n"
        )

        setup = header + notebook_prelude
        plans = pprint.pformat(readable_plans, sort_dicts=False, width=88)
        if self.readable:
            setup += f"_pipeline_plans = {plans}\n"
        notebook_cells.insert(
            1,
            {
                "cell_type": "code",
                "id": "cell-1",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": setup.splitlines(keepends=True),
            },
        )
        if self.rich_output:
            add_notebook_cell("code", "_log.pipeline_finished(_pipeline_start)\n")
        add_notebook_cell("code", footer)
        for index, cell in enumerate(notebook_cells):
            cell["id"] = f"cell-{index}"
        self._notebook_cells = notebook_cells

        code = header + body + footer
        if self.readable:
            code = (
                "def run_pipeline():\n"
                + textwrap.indent(code, "    ")
                + "\n\n# Execution metadata (used for data flow and provenance)\n"
                + f"_pipeline_plans = {plans}\n\n"
                + "if __name__ == '__main__':\n    run_pipeline()\n"
            )
        return code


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


def export_project(
    controller,
    node_sequence,
    archive_path,
    node_config,
    *,
    rich_output: bool = False,
    environment_lock=None,
):
    """Write a portable project, optionally including framed progress output."""
    archive_path = Path(archive_path)
    project_config = deepcopy(controller._config)
    project_config["node_config"] = node_config
    requirements = {"mne-nodes"}
    plugin_files = []

    for plugin_name, metadata in project_config.get("plugin_meta", {}).items():
        plugin_type = metadata.get("plugin_type")
        if plugin_type == "path":
            if not plugin_name.isidentifier():
                raise ValueError(f"Invalid plugin name '{plugin_name}'.")
            paths = controller.plugin_paths(plugin_name)
            if "config_path" not in paths or "script_path" not in paths:
                raise FileNotFoundError(
                    f"The location of plugin '{plugin_name}' is unknown."
                )
            config_path = Path(paths["config_path"]).expanduser().resolve()
            script_path = Path(paths["script_path"]).expanduser().resolve()
            plugin_root = config_path.parent
            if not config_path.is_file() or not script_path.is_file():
                raise FileNotFoundError(
                    f"Plugin files for '{plugin_name}' could not be found."
                )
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
                    archive_name = Path("plugins", plugin_name, relative_path)
                    plugin_files.append((plugin_file, archive_name))
            # The exported project brings its plugins, so it stores their paths.
            metadata["config_path"] = Path(
                "plugins", plugin_name, config_path.relative_to(plugin_root)
            ).as_posix()
            metadata["script_path"] = Path(
                "plugins", plugin_name, script_path.relative_to(plugin_root)
            ).as_posix()
        else:
            distribution = metadata.get("distribution_name")
            if distribution is None:
                # Registrations of older versions name the module only.
                module_name = metadata.get("module_name", plugin_name).split(".")[0]
                distributions = importlib.metadata.packages_distributions().get(
                    module_name, []
                )
                distribution = distributions[0] if distributions else module_name
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", distribution):
                raise ValueError(f"Invalid plugin requirement '{distribution}'.")
            requirements.add(
                pinned_requirement(distribution, metadata.get("plugin_github"))
            )

    script = CodeGenerator(
        controller, node_sequence, portable=True, rich_output=rich_output, readable=True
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
        if environment_lock is None:
            archive.writestr("pyproject.toml", pyproject)
        else:
            locked_requirements, environment = environment_lock
            archive.writestr("requirements.txt", locked_requirements)
            archive.writestr("environment.json", environment)
        for plugin_file, archive_name in plugin_files:
            archive.write(plugin_file, archive_name.as_posix())
    return archive_path
