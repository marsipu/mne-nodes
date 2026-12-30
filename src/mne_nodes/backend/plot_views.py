"""Views of the plot node, which shows data of any known type.

The node ``plot`` has one input for the data. Its type decides which views the node
offers, e.g. topomaps for evoked data. A view is a plot function with its inputs and
parameters. The registry of the views of MNE-Python is generated, see
``plot_config``. Plugins add views with ``"plot_for"`` in the configuration of a
function.
"""

import inspect
import json
import re
from copy import deepcopy
from functools import cache
from pathlib import Path
from typing import Any

from mne_nodes.backend.array_plot import ARRAY, ARRAY_META, ARRAY_VIEW
from mne_nodes.backend.figures_3d import figures_in, is_open, scene
from mne_nodes.backend.function_calls import call_function
from mne_nodes.backend.function_meta import expand_function_meta, expand_plugin_config
from mne_nodes.backend.io import type_json_hook
from mne_nodes.backend.io_registry import resolve_function_object

REGISTRY_PATH = Path(__file__).parents[1] / "resources" / "mne_plots.json"
PLOT_NODE = "plot"
# The input for the data of all views
DATA = "data"
# The parameter with the view of a node. The other parameters are stored per view.
VIEW = "view"

# Names and types of outputs which are no arrays of numbers. All other outputs of an
# unknown type may be, as functions of plugins often don't declare it.
_NO_ARRAYS = {
    *("fig", "figs", "figure", "figures", "figure3d", "axes", "report"),
    *("dict", "dataframe", "metadata", "str", "string", "bool", "none", "path"),
    *("path-like", "event_id", "anat", "annot", "annotations", "bads", "ch_names"),
    *("label", "labels"),
}

_FIGURE = {"accepted_ports": ["fig", "figs", "figure", "figure3d", "brain", "list"]}


@cache
def _registry() -> dict[str, Any]:
    text = REGISTRY_PATH.read_text(encoding="utf-8")
    registry = json.loads(text, object_hook=type_json_hook)
    registry["types"][ARRAY] = {
        "label": "arrays",
        "ports": [ARRAY, "ndarray"],
        "views": [ARRAY_VIEW],
    }
    registry["views"][ARRAY_VIEW] = deepcopy(ARRAY_META)
    expand_plugin_config(registry["views"])
    return registry


@cache
def _port_types() -> dict[str, str]:
    """Map the names of ports to the type of their data."""
    return {
        port: kind
        for kind, meta in _registry()["types"].items()
        for port in meta["ports"]
        # Also a further name of ports with a type of their own
        if kind != ARRAY
    }


def plot_nodes() -> dict[str, dict]:
    """Return the configuration of the plot node without a view."""
    node = {
        "inputs": {DATA: {}},
        "outputs": {"fig": deepcopy(_FIGURE)},
        "category": "Plot",
        "description": "Plot the connected data. Connect results of any type, like "
        "raw data, epochs, evoked data or source estimates, and choose one of the "
        "views for this type. The inputs and parameters of the node are those of the "
        "view. Use another plot node to show the same data in a second view.",
        "module_name": __name__,
        "plot": True,
        "plot_node": True,
        "plugin": "mne-nodes",
        "builtin": True,
    }
    return expand_plugin_config({PLOT_NODE: node})


def _plugin_types(meta: dict[str, Any]) -> list[str]:
    """Return the types of data a plugin function is a view for."""
    names = meta.get("plot_for") or []
    names = [names] if isinstance(names, str) else names
    # Other names are types of the plugin.
    return [_port_types().get(name, name) for name in names]


def is_view(name: str, meta: dict[str, Any]) -> bool:
    """Whether the plot node replaces the node of a function."""
    if meta.get("plot_for"):
        return True
    return f"{meta.get('module_name')}:{name}" in _covered()


@cache
def _covered() -> frozenset[str]:
    return frozenset(_registry()["covered"])


def data_type(names: list[str], functions: dict[str, dict]) -> str | None:
    """Return the type of data of an output by its name and accepted ports.

    ``functions`` are the configured functions, whose plugins can add types.
    """
    ports = _port_types()
    added = {
        kind
        for meta in functions.values()
        if meta.get("plot_for")
        for kind in _plugin_types(meta)
    }
    for name in names:
        if name in added:
            return name
        if name.lower() in ports:
            return ports[name.lower()]
        if name.lower() in _other_classes():
            # The following names are arguments also taking this class.
            return None
    is_unknown = _NO_ARRAYS.isdisjoint(name.lower() for name in names)
    is_instance = bool(names) and names[0].startswith("inst")
    return ARRAY if is_unknown and not is_instance else None


@cache
def _other_classes() -> frozenset[str]:
    return frozenset(_registry()["other"])


def is_figure(names: list[str]) -> bool:
    """Whether an output is a figure by its name and accepted ports."""
    return not {"fig", "figure", "figure3d", "brain"}.isdisjoint(
        name.lower() for name in names
    )


def figure_input(meta: dict[str, Any]) -> str | None:
    """Return the input of a view for a 3D figure to draw into, if it has one.

    Figures are connected to the same input as the data.
    """
    inputs = meta["inputs"].items()
    return next((name for name, port in inputs if port.get("shared_with")), None)


def type_label(kind: str) -> str:
    """Return the name of a type of data to show to the user."""
    return _registry()["types"].get(kind, {}).get("label", kind)


def type_labels() -> dict[str, str]:
    """Return the names of the types of data with built-in views."""
    return {kind: meta["label"] for kind, meta in _registry()["types"].items()}


def type_views(kind: str | None, functions: dict[str, dict]) -> dict[str, str]:
    """Return the names of the views for a type of data, the default view first.

    These are the names of their functions, for methods with the class only if several
    classes have the method.
    """
    views = list(_registry()["types"].get(kind, {}).get("views", []))
    views += [
        name
        for name, meta in functions.items()
        if meta.get("plot_for") and kind in _plugin_types(meta)
    ]
    functions_shown = {view: view.partition(":")[0] for view in views}
    methods = [name.rsplit(".", 1)[-1] for name in functions_shown.values()]
    return {
        view: method if methods.count(method) == 1 else name
        for (view, name), method in zip(functions_shown.items(), methods, strict=True)
    }


def view_title(view: str, functions: dict[str, dict]) -> str:
    """Return a short description of what a view shows."""
    if view in _registry()["views"]:
        return _registry()["views"][view]["title"]
    return functions.get(view, {}).get("view") or view


def view_types(view: str, functions: dict[str, dict]) -> list[str]:
    """Return the types of data a view shows, none if it is not available."""
    kinds = [k for k, meta in _registry()["types"].items() if view in meta["views"]]
    return kinds or _plugin_types(functions.get(view, {}))


def view_meta(view: str, functions: dict[str, dict]) -> dict[str, Any] | None:
    """Return the metadata of a plot node showing a view, None without this view."""
    kinds = view_types(view, functions)
    if not kinds:
        return None
    registry = _registry()
    if view in registry["views"]:
        meta = deepcopy(registry["views"][view])
        meta |= {"plugin": "mne-nodes", "builtin": True}
    else:
        meta = _plugin_view(view, functions[view])
    ports = [
        port
        for kind in kinds
        for port in registry["types"].get(kind, {}).get("ports", [kind])
    ]
    meta["inputs"][DATA]["accepted_ports"] = ports
    selection = {"gui": "ComboGui", "options": [view], "default": view}
    meta["parameters"] = {VIEW: selection, **meta["parameters"]}
    meta |= {
        "outputs": {"fig": deepcopy(_FIGURE)},
        "category": "Plot",
        "plot": True,
        "plot_node": True,
    }
    return expand_function_meta(meta)


def _plugin_view(name: str, meta: dict[str, Any]) -> dict[str, Any]:
    """Return a plugin function as view, with the input for its data renamed."""
    meta = deepcopy(meta)
    meta.setdefault("callable_name", name)
    meta["title"] = meta.pop("view", None) or name
    class_name = meta["class_name"]
    names = [meta["plot_for"], *_plugin_types(meta)]
    names = [n for name in names for n in ([name] if isinstance(name, str) else name)]
    inputs = meta["inputs"]
    if class_name:
        argument = class_name.lower()
    else:
        argument = next(
            (
                port
                for port, port_meta in inputs.items()
                if not {port, *port_meta["accepted_ports"]}.isdisjoint(names)
            ),
            next(iter(inputs), DATA),
        )
        meta["argument"] = argument
    data = {**inputs.get(argument, {}), "optional": False}
    others = {port: value for port, value in inputs.items() if port != argument}
    meta["inputs"] = {DATA: data, **others}
    # Methods are called on the data by the plot node itself.
    meta["class_name"] = None
    return meta


def draw(meta: dict[str, Any], function, data, view=None, **arguments):
    """Show data with the view of a plot node.

    ``meta`` is the metadata of the node, and ``function`` the function or method of
    the view. Methods are called for each item of a list.
    """
    if "callable_name" not in meta:
        view = meta.get("missing_view")
        reason = f"The view '{view}' is not available" if view else "No view is chosen"
        raise ValueError(f"{reason}. Choose a view for the connected data in the node.")
    title = meta["callable_name"]
    if (name := figure_input(meta)) in arguments:
        arguments[name] = _figure_to_draw_into(arguments[name], meta, arguments)
        arguments.update(meta.get("figure_arguments", {}))
    if (argument := meta.get("argument")) is not None:
        if function is None:
            raise ValueError(f"The installed version of MNE has no view '{title}'.")
        values = {argument: data, **_known(function, arguments, meta)}
        return call_function(function, values)
    method = getattr(data, meta["callable_name"].rsplit(".", 1)[-1], None)
    # Source spaces are lists with the method.
    if method is None and isinstance(data, list | tuple):
        return [draw(meta, function, item, **arguments) for item in data]
    # The method of the same name of other data can have other parameters.
    known = _known(method, arguments, meta) if method is not None else {}
    signature = inspect.signature(method).parameters if method is not None else {}
    missing = [
        name
        for name, parameter in signature.items()
        if parameter.default is parameter.empty
        and parameter.kind is parameter.POSITIONAL_OR_KEYWORD
        and name not in known
    ]
    if method is None or missing:
        message = f"The view '{title}' can't show data of type {type(data).__name__}"
        if missing:
            message += f" without {', '.join(missing)}"
        raise ValueError(f"{message}. Choose another view in the node.")
    return call_function(method, known)


def _figure_to_draw_into(value, meta: dict[str, Any], arguments: dict[str, Any]):
    """Return the 3D figure connected to a view, checking that it can be used."""
    title = meta["callable_name"]
    figures = list({id(scene(figure)): figure for figure in figures_in(value)}.values())
    if len(figures) != 1:
        raise ValueError(
            f"The view '{title}' needs one 3D figure to draw into, but the connected "
            f"plot has {len(figures)}. Choose a 3D view there, or disconnect it."
        )
    figure = figures[0]
    if not is_open(figure):
        raise ValueError(f"The figure for the view '{title}' was closed already.")
    for name, options in meta.get("figure_parameters", {}).items():
        if arguments.get(name) not in options:
            raise ValueError(
                f"The view '{title}' only draws into another figure if '{name}' is "
                f"{' or '.join(map(str, options))}."
            )
    if meta["callable_name"] == "Evoked.plot_field":
        # It converts the units of brains.
        return figure if type(figure).__name__ == "Brain" else scene(figure)
    if getattr(figure, "_units", "m") != "m":
        raise ValueError(
            f"The view '{title}' can't draw into a source estimate, which has other "
            "units. Connect its figure to the plot of the source estimate instead."
        )
    return scene(figure)


def _known(function, arguments: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """Leave out unchanged parameters which the function doesn't have.

    These are of another version of MNE or of the same method of another class.
    """
    parameters = inspect.signature(function).parameters
    if any(p.kind is p.VAR_KEYWORD for p in parameters.values()):
        return arguments
    known, unknown = {}, []
    for name, value in arguments.items():
        if name in parameters:
            known[name] = value
        elif repr(value) != repr(meta["parameters"].get(name, {}).get("default")):
            unknown.append(name)
    if unknown:
        raise ValueError(
            f"The view '{meta.get('callable_name')}' doesn't have the parameters "
            f"{', '.join(unknown)} for this data. Reset them or choose another view."
        )
    return known


def receiver_input(meta: dict[str, Any]) -> str | None:
    """Return the input whose data has the method a node calls, if it is one."""
    if meta.get("plot_node"):
        is_method = "callable_name" in meta and meta.get("argument") is None
        return DATA if is_method else None
    return meta["class_name"].lower() if meta.get("class_name") else None


def view_function(meta: dict[str, Any], plugin: Any = None):
    """Return the function or method of the view of a plot node, if available."""
    name = meta.get("callable_name")
    return resolve_function_object(meta, name, plugin) if name else None


def is_plot_node_name(name: str) -> bool:
    """Whether a node can be a plot node by its name, e.g. ``plot-1``."""
    return re.fullmatch(rf"{PLOT_NODE}(-\d+)?", name) is not None
