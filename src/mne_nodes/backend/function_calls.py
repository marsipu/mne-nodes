"""How the values of a node are passed to its function.

Nodes hold a value per argument name. Most functions take all of them as keywords,
except ``*args``, ``**kwargs`` and methods whose first argument is renamed by a
wrapper, e.g. ``transform`` of scikit-learn estimators.
"""

import inspect
from collections.abc import Callable
from typing import Any

_POSITIONAL = (
    inspect.Parameter.POSITIONAL_ONLY,
    inspect.Parameter.POSITIONAL_OR_KEYWORD,
)


def _parameters(function: Callable, follow_wrapped: bool = True) -> list:
    try:
        signature = inspect.signature(function, follow_wrapped=follow_wrapped)
    except (TypeError, ValueError):
        # E.g. of functions written in C
        return []
    return list(signature.parameters.values())


def call_arguments(
    function: Callable, values: dict[str, Any], unbound: bool = False
) -> tuple[list[tuple[str, bool]], dict[str, Any]]:
    """Sort the values of a node by the way its function takes them.

    Parameters
    ----------
    function : callable
        The function or method.
    values : dict
        The values by argument name. The dict for ``**kwargs`` is given under the
        name of this argument, and the list for ``*args`` as well.
    unbound : bool
        Whether ``function`` is a method without its instance.

    Returns
    -------
    positional : list of tuple
        The names of the arguments to pass by position, and whether their value is a
        list to unpack.
    keywords : dict
        The other values, with those for ``**kwargs`` as arguments of their own.
    """
    parameters = _parameters(function)[unbound:]
    keywords = dict(values)
    positional = []
    names = [p.name for p in parameters if p.kind in _POSITIONAL]
    several = next((p.name for p in parameters if p.kind is p.VAR_POSITIONAL), None)
    if several in values:
        positional = [(name, False) for name in names if name in values]
        positional.append((several, True))
    elif names and names[0] in values:
        own = _parameters(function, follow_wrapped=False)[unbound:]
        if own and own[0].kind in _POSITIONAL and own[0].name != names[0]:
            positional = [(names[0], False)]
    for name, _ in positional:
        keywords.pop(name)
    extra = next((p.name for p in parameters if p.kind is p.VAR_KEYWORD), None)
    if isinstance(values.get(extra), dict):
        added = keywords.pop(extra)
        if twice := added.keys() & {p.name for p in parameters if p.name != extra}:
            raise ValueError(
                f"Set {', '.join(sorted(twice))} in the field of this parameter "
                f"instead of in '{extra}'."
            )
        keywords.update(added)
    return positional, keywords


def call_function(function: Callable, values: dict[str, Any]):
    """Call a function or a bound method with the values of a node."""
    positional, keywords = call_arguments(function, values)
    arguments: list[Any] = []
    for name, unpack in positional:
        arguments += values[name] if unpack else [values[name]]
    return function(*arguments, **keywords)
