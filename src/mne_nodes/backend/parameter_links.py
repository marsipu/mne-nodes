"""Parameters of nodes which change together.

The pipeline file lists them in groups of nodes and their parameters::

    "parameter_links": [[["filter", "h_freq"], ["filter-1", "h_freq"]]]

Own parameters a node has for a dataset are only linked to own parameters of other
nodes for the same dataset, and shared parameters to shared ones.
"""

from collections.abc import Callable, Iterable
from copy import deepcopy
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mne_nodes.backend.controller import Controller

LINKS = "parameter_links"

# The name of a node and of its parameter
NodeParameter = tuple[str, str]
# With the key of the dataset for own parameters, None for shared ones
ChangedParameter = tuple[str, str, str | None]

# Options which don't change the values a parameter can have
_IGNORED = {
    "advanced",
    "alias",
    "decimals",
    "default",
    "description",
    "managed",
    "replaced_by",
    "step",
}
# Conditions depend on the inputs of a node, and code defines its ports.
_NOT_LINKED = {"ConditionGui", "CodeGui", "LabelGui"}


def link_type(ct: "Controller", node: str, name: str) -> str | None:
    """Return what linked parameters need to have in common, None without links.

    This is their widget with its options, e.g. the unit, the range and whether
    the value can be None.
    """
    try:
        meta = ct.get_function_meta(node)
    except KeyError:
        return None
    config = meta["parameters"].get(name)
    if config is None or config["gui"] in _NOT_LINKED or meta.get("code_node"):
        return None
    # A limit can be 0
    kept = {
        k: v
        for k, v in config.items()
        if v is not None and v is not False and k not in _IGNORED
    }
    if "types" in kept:
        kept["types"] = sorted(map(str, kept["types"]))
    return repr(sorted(kept.items()))


def _groups(ct: "Controller") -> list[list[NodeParameter]]:
    return [[(node, name) for node, name in group] for group in ct.get(LINKS, [])]


def _store(ct: "Controller", groups: Iterable[Iterable[NodeParameter]]) -> None:
    groups = [[list(entry) for entry in group] for group in groups]
    ct.set(LINKS, [group for group in groups if len(group) > 1])


def linked_parameters(ct: "Controller", node: str, name: str) -> list[NodeParameter]:
    """Return the parameters which change with one of a node.

    Those which have another type now, e.g. after an update of a plugin, are left out.
    """
    group = next((g for g in _groups(ct) if (node, name) in g), [])
    if not group:
        return []
    kind = link_type(ct, node, name)
    return [
        entry
        for entry in group
        if entry != (node, name) and kind is not None and link_type(ct, *entry) == kind
    ]


def set_links(
    ct: "Controller", node: str, name: str, partners: Iterable[NodeParameter]
) -> list[ChangedParameter]:
    """Link a parameter with others, which take over its value.

    Previous partners not in ``partners`` are no longer linked with it. New ones
    bring those they are linked with. Returns the parameters whose value changed.
    """
    this = (node, name)
    partners = list(partners)
    removed = {p for p in linked_parameters(ct, node, name) if p not in partners}
    members = {this: None} | dict.fromkeys(partners)
    others = []
    for group in _groups(ct):
        if members.keys() & set(group):
            members |= dict.fromkeys(entry for entry in group if entry not in removed)
            # Those removed stay linked with each other.
            group = [entry for entry in group if entry in removed]
        others.append(group)
    _store(ct, [*others, members if partners else []])
    return sync_links(ct, node, name, all_datasets=True)


def sync_links(
    ct: "Controller", node: str, name: str, all_datasets: bool = False
) -> list[ChangedParameter]:
    """Give the linked parameters the value of a parameter.

    This is the value for the dataset of the controller, or with ``all_datasets``
    the shared and all own ones. Returns the parameters whose value changed.
    """
    partners = linked_parameters(ct, node, name)
    if not partners:
        return []
    stores = ct.parameter_stores(node)
    if not all_datasets:
        key = ct.own_parameters_key(node)
        stores = {key: stores[key]}
    changed = []
    for key, store in stores.items():
        values = ct._parameter_values(store, node, name)
        value = values.get(name, ct.get_default(name, node))
        for other, other_name in partners:
            other_store = ct.parameter_stores(other).get(key)
            if other_store is None:
                continue
            other_values = ct._parameter_values(other_store, other, other_name)
            previous = other_values.get(other_name, ct.get_default(other_name, other))
            other_values[other_name] = deepcopy(value)
            if repr(previous) != repr(value):
                changed.append((other, other_name, key))
    ct.set("parameters", ct.get("parameters"))
    if any(key is not None for key in stores):
        ct.set("dataset_nodes", ct.get("dataset_nodes"))
    return changed


def forget_links(ct: "Controller", node: str) -> None:
    """Remove the links of a node."""
    groups = _groups(ct)
    if any(name == node for group in groups for name, _ in group):
        _store(ct, [[entry for entry in g if entry[0] != node] for g in groups])


def rename_links(ct: "Controller", renamed: Callable[[str], str]) -> None:
    """Use the new names of nodes."""
    if groups := _groups(ct):
        _store(ct, [[(renamed(node), name) for node, name in g] for g in groups])
