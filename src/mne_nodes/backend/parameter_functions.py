"""Parameters whose value is a function, which is stored as code."""

import ast
from typing import Any


def check_function_code(code: str) -> tuple[str | None, int | None]:
    """Statically check *code* for exactly one top-level function/class definition.

    This does not execute *code*, it only parses it. Returns a tuple of
    ``(error_message, lineno)``, both ``None`` if *code* looks valid.
    """
    if not code or not code.strip():
        return "No code entered.", None
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"Syntax error: {exc.msg} (line {exc.lineno})", exc.lineno
    definitions = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    if not definitions:
        return "No top-level function or class definition found.", None
    if len(definitions) > 1:
        extra = definitions[1]
        return (
            f"Only one function/class definition is allowed, found another '{extra.name}' (line {extra.lineno}).",
            extra.lineno,
        )
    return None, None


def evaluate_function_code(code: str) -> tuple[Any | None, str | None]:
    """Execute *code* and return ``(callable_or_None, error_message_or_None)``.

    *code* must define exactly one top-level function or class, which becomes
    the resulting callable.

    .. warning::
        This executes *code* with the full Python interpreter. Never call this
        with untrusted input.
    """
    error, _ = check_function_code(code)
    if error:
        return None, error

    tree = ast.parse(code)
    definition_name = next(
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    )
    # With this name, joblib sends the function to its processes by value.
    namespace = {"__name__": "__main__"}
    try:
        exec(compile(tree, "<parameter_code>", "exec"), namespace)  # noqa: S102
    except Exception as exc:  # noqa: BLE001 - user code can raise anything
        return None, f"Error while executing code: {exc}"

    func = namespace[definition_name]
    if not callable(func):
        return None, f"'{definition_name}' is not callable."
    return func, None


def _function_code(meta: dict, value: Any) -> bool:
    """Whether the value of a parameter is the code of a function."""
    if meta.get("gui") != "CallableGui" and "callable" not in meta.get("types", []):
        return False
    # Other strings are values of their own, e.g. "mean".
    return isinstance(value, str) and check_function_code(value)[0] is None


def function_parameters(meta: dict, parameters: dict) -> dict[str, str]:
    """Return the code of those parameters of a node which are functions."""
    return {
        name: value
        for name, value in parameters.items()
        if _function_code(meta["parameters"].get(name, {}), value)
    }


def with_functions(meta: dict, parameters: dict) -> dict:
    """Return the parameters of a node with the functions made from their code.

    Raises
    ------
    ValueError
        If the code of a function can't be executed.
    """
    functions = {}
    for name, code in function_parameters(meta, parameters).items():
        functions[name], error = evaluate_function_code(code)
        if error:
            raise ValueError(f"The function of '{name}' can't be used. {error}")
    return {**parameters, **functions}
