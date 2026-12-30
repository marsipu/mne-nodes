"""Data of analysis routes converging on one input.

Outputs of the same data type connected to one input are routes, e.g. evoked
data computed with different parameters. The input gets them as
``RouteResults``, a dict by route name. A node runs once per route, unless its
input is marked ``all_routes``, and its results keep the routes for the nodes
after it, see ``PipelineItem.call``.
"""

from typing import Any

from mne_nodes.backend.bids_mapping import bids_label
from mne_nodes.backend.conditions import (
    ConditionResults,
    RouteResults,
    _per_condition,
    all_conditions,
)
from mne_nodes.backend.group_data import GroupsData


def route_label(name: str) -> str:
    """Return a route name for the ``desc-`` label of its saved files.

    It is the camel case of the name, capitalized after the node label, e.g.
    ``ComputeEvoked1`` for ``compute_evoked-1``. Routes are named after nodes,
    whose labels are unique already.
    """
    label = bids_label(name, "route")
    return label[:1].upper() + label[1:]


def member_names(outputs: list[tuple[str, str]]) -> list[str]:
    """Return the names of outputs converging on an input by their producer.

    ``outputs`` are pairs of producer and output port. Several outputs of one
    producer are told apart by the port, e.g. ``Input-1/eeg``.
    """
    producers = [producer for producer, _ in outputs]
    return [
        producer if producers.count(producer) == 1 else f"{producer}/{port}"
        for producer, port in outputs
    ]


def route_names(members: list[tuple[str, list[str] | None]]) -> list[tuple[str, str]]:
    """Return the names of the routes of converging outputs and where they start.

    ``members`` are the producers of the outputs with their routes, or None for
    an output without routes, which is a route named after its producer. A name
    used twice is qualified by the producer, e.g. ``filter-1/filter``. The
    result pairs each name with the route of the producer it comes from.
    """
    names = []
    used = set()
    for producer, routes in members:
        for route in routes or [producer]:
            name = route if route not in used else f"{producer}/{route}"
            used.add(name)
            names.append((name, route))
    return names


def routes(members: dict[str, Any]) -> RouteResults:
    """Return the data of outputs converging on an input by route.

    ``members`` maps the names of the outputs, see ``member_names``, to their
    data. Data that already is per route keeps its routes, see ``route_names``.
    """
    names = route_names(
        [
            (producer, list(value) if isinstance(value, RouteResults) else None)
            for producer, value in members.items()
        ]
    )
    data = [
        member
        for value in members.values()
        for member in (value.values() if isinstance(value, RouteResults) else [value])
    ]
    return RouteResults(
        {name: member for (name, _), member in zip(names, data, strict=True)}
    )


def combine_routes(value: RouteResults, conditions: bool = False):
    """Return the data of all routes for an input combining them.

    Data per condition is passed once per condition with the data of all
    routes. With ``conditions``, the input combines all conditions, too, and
    gets one dict of all routes and conditions by condition name, qualified by
    the route, e.g. ``compute_evoked-1/auditory``, if names are used twice.
    """
    if not any(_per_condition(data) for data in value.values()):
        return value
    # Data of group members is regrouped per condition.
    regrouped = {route: all_conditions(data) for route, data in value.items()}
    per_condition = {
        route: data
        for route, data in regrouped.items()
        if isinstance(data, ConditionResults)
    }
    names = [name for data in per_condition.values() for name in data]
    if conditions:
        unique = len(names) == len(set(names)) and not set(names) & set(regrouped)
        combined = ConditionResults()
        for route, data in regrouped.items():
            if route not in per_condition:
                combined[route] = data
                continue
            for name, condition_data in data.items():
                combined[name if unique else f"{route}/{name}"] = condition_data
        return combined
    return ConditionResults(
        {
            name: RouteResults(
                {
                    route: data[name] if route in per_condition else data
                    for route, data in regrouped.items()
                    if route not in per_condition or name in data
                }
            )
            for name in dict.fromkeys(names)
        }
    )


def regroup_members(members: list) -> Any:
    """Return the data of group members per route, if it is per route.

    Results loaded per member, e.g. a list of ``RouteResults``, become one
    ``RouteResults`` with the list of the members' data per route.
    """
    if not any(isinstance(member, RouteResults) for member in members):
        return members
    names = dict.fromkeys(name for member in members for name in member)
    return RouteResults(
        {name: [member.get(name) for member in members] for name in names}
    )


def regroup_routes(groups: GroupsData) -> Any:
    """Return the data of groups per route, if it is per route."""
    if not any(isinstance(data, RouteResults) for data in groups.values()):
        return groups
    names = dict.fromkeys(name for data in groups.values() for name in data)
    return RouteResults(
        {
            route: GroupsData(
                {group: data[route] for group, data in groups.items() if route in data}
            )
            for route in names
        }
    )
