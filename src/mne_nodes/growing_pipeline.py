"""Builds a pipeline from single nodes, which grows by their matching inputs.

The standard test of plugins (see ``plugin_check``) runs nodes that are in no example
pipeline this way. Each input is connected to the dataset or another node with fitting
data. If there is none, common types of data come from ``standard_data``. The optional
file ``tests/node_data.py`` of a plugin provides everything else:

``inputs(node)``
    Returns functions creating the data of inputs by their name, called in each run.
    Inputs with the same function share its result. It can read files the plugin keeps
    next to ``node_data.py``, e.g. a recording of another kind.
``parameters(node)``
    Returns values for parameters, as they are saved in a pipeline.
``SKIPPED``
    Nodes that can't be tested with the reason, e.g. as they need other software.
"""

import importlib.util
import json
from collections.abc import Callable, Iterable
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

from mne_nodes.backend.data_types import ANY, named_types, ports_match
from mne_nodes.standard_data import STANDARD_DATA

NODE_DATA_FILE = Path("tests", "node_data.py")
DATA_PLUGIN = "node_data"
# The distance of nodes and their number per row, so that they don't overlap
SPACING = (500, 1200)
ROW_LENGTH = 40

_DATA_FUNCTION = """
def {name}():
    return load_node_data({path!r}).inputs({node!r})[{port!r}]()
"""
_STANDARD_FUNCTION = """
def standard_{kind}():
    return STANDARD_DATA[{kind!r}]()
"""


def _types(name: str, meta: dict) -> set[str]:
    """Return the data types of a port, by its name if it has none."""
    return set(meta.get("types") or named_types(name)) - {ANY, "array"}


@cache
def load_node_data(path: str) -> ModuleType:
    """Load the data a plugin provides for the test of its nodes."""
    spec = importlib.util.spec_from_file_location("_plugin_node_data", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fits(output: str, output_meta: dict, name: str, meta: dict) -> bool:
    """Whether an output is meant for an input, not only allowed for it."""
    if not ports_match(output, output_meta, name, meta):
        return False
    return (
        output == name
        or not _types(output, output_meta).isdisjoint(_types(name, meta))
        or output in (meta.get("accepted_ports") or [])
        or name in (output_meta.get("accepted_ports") or [])
    )


class GrowingPipeline:
    """Adds nodes to a pipeline as soon as all of their inputs have a source.

    Parameters
    ----------
    viewer : NodeViewer
        The node viewer of the pipeline.
    folder : Path
        A folder for the functions providing data of ``node_data``.
    node_data : Path | None
        The file with data for the nodes, see the module.
    """

    def __init__(self, viewer, folder: Path, node_data: Path | None):
        self.viewer = viewer
        self.ct = viewer.ct
        self._folder = folder
        self._node_data = node_data
        module = load_node_data(str(node_data)) if node_data else None
        self._inputs: Callable[[str], dict] = getattr(module, "inputs", lambda _: {})
        self._parameters = getattr(module, "parameters", lambda _: {})
        self.skipped: dict[str, str] = dict(getattr(module, "SKIPPED", {}))
        # The nodes that were added and the inputs without a source of the others
        self.added: list[str] = []
        self.missing: dict[str, str] = {}
        # The function providing an input, by node and input
        self._given: dict[tuple[str, str], str] = {}
        # Only raw data of the types that are selected for the run
        selected = self.ct.get("selected_inputs")
        unused = {name for name in self.ct.raw_types if not selected.get(name)}
        self._outputs = [
            output for output in viewer.input_node.outputs if output.name not in unused
        ]
        self._n_nodes = 0

    def grow(self, names: Iterable[str]) -> list:
        """Add nodes of these functions and return the nodes a run starts from."""
        waiting = [name for name in names if name not in self.skipped]
        self._provide_data(waiting)
        n_waiting = None
        while len(waiting) != n_waiting or self._add_standard_data(waiting):
            n_waiting = len(waiting)
            waiting = [name for name in waiting if not self._add(name)]
        return [
            *self.viewer.run_starts(),
            *(
                node
                for node in self.viewer.function_nodes.values()
                if not any(port.connected_ports for port in node.inputs)
            ),
        ]

    def _provide_data(self, names: list[str]) -> None:
        """Load a plugin with functions returning the standard and ``node_data``."""
        # Providing a figure is no plot of the plugin.
        config: dict[str, Any] = {
            f"standard_{kind}": {
                "inputs": {},
                "outputs": {kind: {"types": [kind]}},
                "plot": False,
            }
            for kind in STANDARD_DATA
        }
        code = [
            "from mne_nodes.growing_pipeline import load_node_data",
            "from mne_nodes.standard_data import STANDARD_DATA\n",
            *(_STANDARD_FUNCTION.format(kind=kind) for kind in STANDARD_DATA),
        ]
        shared: dict[tuple, str] = {}
        for node in names:
            inputs = self.ct.get_function_meta(node)["inputs"]
            for port, create in self._inputs(node).items():
                if port not in inputs:
                    raise ValueError(f"{node} has no input {port}.")
                meta = {
                    key: inputs[port][key]
                    for key in ("types", "accepted_ports")
                    if inputs[port].get(key)
                }
                key = (create, port, json.dumps(meta))
                if key not in shared:
                    name = shared[key] = f"data_{len(shared)}"
                    outputs = {port: meta}
                    config[name] = {"inputs": {}, "outputs": outputs, "plot": False}
                    code.append(
                        _DATA_FUNCTION.format(
                            name=name, path=str(self._node_data), node=node, port=port
                        )
                    )
                self._given[node, port] = shared[key]
        self._folder.mkdir()
        (self._folder / f"{DATA_PLUGIN}.py").write_text("\n".join(code), "utf-8")
        path = self._folder / f"{DATA_PLUGIN}_config.json"
        path.write_text(json.dumps(config), "utf-8")
        self.ct.load_plugin_path(path)

    def _add_standard_data(self, waiting: list[str]) -> bool:
        """Add a node with data for the first missing input of a common type."""
        for name in waiting:
            port = self.missing[name]
            meta = self.ct.get_function_meta(name)["inputs"][port]
            for kind in STANDARD_DATA:
                function = f"standard_{kind}"
                if (
                    kind in _types(port, meta)
                    and function not in self.viewer.function_nodes
                ):
                    self._outputs += self._add_node(function).outputs
                    return True
        return False

    def _add(self, name: str) -> bool:
        """Add a node if all of its inputs have a source."""
        meta = self.ct.get_function_meta(name)
        grouped = meta.get("target", "file") != "file"
        parameters = self._parameters(name)
        sources = {}
        for port, port_meta in meta["inputs"].items():
            if (name, port) in self._given:
                sources[port] = self._data_output(self._given[name, port])
            elif port_meta.get("optional") or port in parameters:
                continue
            elif (source := self._source(port, port_meta, grouped)) is not None:
                sources[port] = source
            else:
                self.missing[name] = port
                return False
        node = self._add_node(name)
        functions = self.viewer.function_nodes.values()
        for parameter, value in parameters.items():
            self.ct.set_parameter(parameter, value, name)
        for port, source in sources.items():
            node.input(port_name=port).connect_to(source)
            if grouped and source.node in functions:
                # Nodes for groups load the results of the recordings.
                saved = source.node.save_settings()
                source.node.set_saved_outputs({*saved, source.name})
        self.missing.pop(name, None)
        self.added.append(name)
        self._outputs += node.outputs
        return True

    def _add_node(self, name: str):
        from qtpy.QtCore import QPointF

        row, column = divmod(self._n_nodes, ROW_LENGTH)
        self._n_nodes += 1
        # Without a position, each node would be compared to all others.
        position = QPointF(column * SPACING[0], (row + 1) * SPACING[1])
        return self.viewer.add_function_node(name, pos=position)

    def _data_output(self, name: str):
        """Return the output of the node providing data of ``node_data``."""
        node = self.viewer.function_nodes.get(name) or self._add_node(name)
        return node.outputs[0]

    def _source(self, name: str, meta: dict, grouped: bool):
        """Return the output fitting to an input, one with its name if possible.

        Groups use the dataset if possible, as not all results can be saved for them.
        """
        fitting = [
            output
            for output in self._outputs
            if _fits(output.name, output.port_meta(), name, meta)
        ]
        dataset = self.viewer.input_node
        return min(
            fitting,
            key=lambda o: (grouped and o.node is not dataset, o.name != name),
            default=None,
        )
