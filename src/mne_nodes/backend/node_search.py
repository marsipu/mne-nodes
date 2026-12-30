"""Find the nodes to offer when a node is added, the most useful ones first."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

from mne_nodes.backend.code_node import CODE_NODE
from mne_nodes.backend.data_types import ANY, ports_match
from mne_nodes.backend.plot_views import PLOT_NODE, is_view, type_labels
from mne_nodes.backend.settings import Settings

REPORT_NODE = "html_report"
# The built-in nodes offered above the others, with their shown names
BUILTIN_NODES = {CODE_NODE: "Code", PLOT_NODE: "Plot", REPORT_NODE: "Report"}
# From this number of uses in the documentation, a node is suggested.
COMMON_USAGE = 3
# The setting counting how often the user added each node
NODE_USAGE = "node_usage"


@dataclass(frozen=True)
class NodeEntry:
    """A node to offer, or a view of the plot node."""

    function: str
    title: str
    category: str
    view: str | None = None
    # Whether it is made for the data of the port instead of accepting anything
    specific: bool = True
    # Uses in the documentation of its package, None if they are not known
    usage: int | None = None
    # How often the user added it
    used: int = 0

    @property
    def suggested(self) -> bool:
        """Whether it is offered without searching for it."""
        if self.view is not None or not self.specific:
            return False
        return self.used > 0 or self.usage is None or self.usage >= COMMON_USAGE

    @property
    def rank(self) -> tuple:
        """Sort key placing the most useful entries first."""
        return not self.specific, -self.used, -(self.usage or 0), self.title.lower()


def node_entries(ct, functions: Iterable[str] | None = None) -> list[NodeEntry]:
    """Return the entries of nodes, by default of all that can be added.

    ``functions`` are those fitting a port, see ``Controller.get_matching_functions``.
    """
    offered = {
        name: (category, sub_category)
        for category, sub_categories in ct.get_functions_categorized().items()
        for sub_category, names in sub_categories.items()
        for name in names
    }
    used = Settings().get(NODE_USAGE) or {}
    entries = []
    for name in offered if functions is None else functions:
        meta = ct.function_meta[name]
        if is_view(name, meta) or name in BUILTIN_NODES:
            continue
        category = offered.get(name, (meta.get("category") or "", "__main__"))
        entries.append(
            NodeEntry(
                name,
                name,
                " / ".join(
                    part.replace("_", " ") for part in category if part != "__main__"
                ),
                usage=meta.get("usage"),
                used=used.get(name, 0),
            )
        )
    return sorted(entries, key=lambda entry: entry.rank)


def mark_general(
    entries: list[NodeEntry], ct, port: str, port_meta: dict[str, Any], port_type: str
) -> list[NodeEntry]:
    """Place nodes last which fit a port only since they accept data of any type.

    See ``Controller.get_matching_functions`` for the parameters.
    """

    def is_specific(entry: NodeEntry) -> bool:
        section = "inputs" if port_type == "out" else "outputs"
        for name, meta in ct.function_meta[entry.function].get(section, {}).items():
            if ANY in meta.get("types", ()) or meta.get("accepts_any"):
                continue
            meta = {**meta, "accepted_ports": [name, *meta.get("accepted_ports", [])]}
            ports = (port, port_meta), (name, meta)
            output, input_ = ports if port_type == "out" else ports[::-1]
            if ports_match(*output, *input_):
                return True
        return False

    marked = [replace(entry, specific=is_specific(entry)) for entry in entries]
    return sorted(marked, key=lambda entry: entry.rank)


def view_entries(ct, kind: str | None = None) -> list[NodeEntry]:
    """Return the views of the plot node for a type of data, by default for all."""
    labels = type_labels()
    entries: dict[str, NodeEntry] = {}
    for key in labels if kind is None else [kind]:
        category = f"{BUILTIN_NODES[PLOT_NODE]} / {labels.get(key, key)}"
        for view, name in ct.type_views(key).items():
            detail = f"{category} / {ct.view_title(view)}"
            entries.setdefault(view, NodeEntry(PLOT_NODE, name, detail, view=view))
    return list(entries.values())


def _match(token: str, entry: NodeEntry) -> int | None:
    """Return how well a part of the search fits, 0 is best, None if it doesn't."""
    title = entry.title.lower()
    if title == token:
        return 0
    if title.startswith(token) or title.rpartition(".")[2].startswith(token):
        return 1
    if token in re.split(r"[\W_]+", title):
        return 2
    if re.search(rf"(?:^|[\W_]){re.escape(token)}", title):
        return 3
    if token in title:
        return 4
    if token in f"{entry.category} {entry.view or ''}".lower():
        return 5
    return None


def search_nodes(entries: list[NodeEntry], text: str) -> list[NodeEntry]:
    """Return the entries containing all words of ``text``, the best ones first."""
    tokens = text.lower().split()
    found = []
    for entry in entries:
        matches = [_match(token, entry) for token in tokens]
        if None not in matches:
            found.append((max(matches, default=0), entry.rank, entry))
    return [entry for *_, entry in sorted(found, key=lambda item: item[:2])]


def by_category(entries: list[NodeEntry]) -> dict[str, list[NodeEntry]]:
    """Group entries by their category in alphabetical order."""
    groups: dict[str, list[NodeEntry]] = {}
    for entry in entries:
        groups.setdefault(entry.category, []).append(entry)
    return dict(sorted(groups.items(), key=lambda item: item[0].lower()))


def count_use(function: str) -> None:
    """Remember that the user added a node, to offer it earlier next time."""
    settings = Settings()
    used: dict[str, Any] = dict(settings.get(NODE_USAGE) or {})
    used[function] = used.get(function, 0) + 1
    settings.set(NODE_USAGE, used)
