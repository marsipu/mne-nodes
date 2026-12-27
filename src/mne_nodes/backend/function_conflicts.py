"""Resolve function names shared by plugins and rename functions in code."""

import ast
import io
import keyword
import sys
import tokenize

import mne_nodes
from mne_nodes.gui.dialogs.user_interaction import ask_user_custom


def _stdin_is_terminal() -> bool:
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    if not mne_nodes.iswin:
        return True
    # On Windows, the NUL device counts as a tty, but only a console has a mode.
    import ctypes
    import msvcrt

    try:
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    except (OSError, ValueError):
        return False
    mode = ctypes.c_ulong()
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def can_ask_user() -> bool:
    """Return whether conflicts can be resolved in a dialog or the terminal."""
    return mne_nodes.gui_mode or _stdin_is_terminal()


def new_name_error(name: str, new_name: str, occupied: set[str]) -> str | None:
    """Return why ``new_name`` can't replace the function ``name``, or None."""
    if not new_name.isidentifier() or keyword.iskeyword(new_name):
        return f"Enter a valid Python identifier for {name}."
    if new_name in occupied:
        return f"The name {new_name!r} is already in use."
    return None


def resolve_function_conflicts(
    conflicts: dict[str, tuple[str, str]],
) -> dict[str, str] | None:
    """Ask which plugin's version of each function to use.

    ``conflicts`` maps the functions to the plugin that already provides it and the
    plugin that is loaded. Return the chosen plugin by function, or None if the user
    cancelled.
    """
    if mne_nodes.gui_mode:
        from mne_nodes.gui.dialogs.function_conflicts_dialog import (
            ask_function_conflicts,
        )

        return ask_function_conflicts(conflicts)
    choices = {}
    for name, plugins in conflicts.items():
        use_first = ask_user_custom(
            f"Two plugins provide the function {name!r}. Which version should be used?",
            buttons=plugins,
        )
        if use_first is None:
            return None
        choices[name] = plugins[0] if use_first else plugins[1]
    return choices


def _binds(node: ast.AST, name: str) -> bool:
    """Return whether *node* binds *name*, other than by a definition."""
    if isinstance(node, ast.Name):
        return node.id == name and not isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.arg):
        return node.arg == name
    if isinstance(node, ast.alias):
        return (node.asname or node.name.split(".")[0]) == name
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return name in node.names
    if isinstance(node, ast.MatchMapping):
        return node.rest == name
    return (
        isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar))
        and node.name == name
    )


def rename_function_in_code(code: str, old_name: str, new_name: str) -> str:
    """Rename a top-level function and the names referring to it in *code*.

    Attributes and imported names, e.g. a library function of the same name,
    are kept, as are comments and strings except entries of ``__all__``.
    """
    tree = ast.parse(code)
    definitions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and node.name == old_name
    ]
    if len(definitions) != 1 or definitions[0] not in tree.body:
        raise ValueError(f"{old_name!r} is not a unique top-level function.")
    if any(_binds(node, old_name) for node in ast.walk(tree)):
        raise ValueError(
            f"{old_name!r} is also the name of an argument, variable or import "
            "in the code. Rename it there first."
        )
    tokens = list(tokenize.generate_tokens(io.StringIO(code).readline))
    if any(t.type == tokenize.NAME and t.string == new_name for t in tokens):
        raise ValueError(f"{new_name!r} is already used in the code.")
    # Work in UTF-8 bytes to match AST columns.
    lines = code.encode("utf-8").splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    definition = definitions[0]
    token = next(
        t
        for t in tokens
        if t.type == tokenize.NAME
        and t.string == old_name
        and t.start[0] == definition.lineno
    )
    start = offsets[token.start[0] - 1] + len(token.line[: token.start[1]].encode())
    spans = [(start, start + len(old_name.encode()))]
    spans.extend(
        (
            offsets[node.lineno - 1] + node.col_offset,
            offsets[node.end_lineno - 1] + node.end_col_offset,
        )
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == old_name
    )
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__"
            for target in node.targets
        ):
            spans.extend(
                (
                    offsets[item.lineno - 1] + item.col_offset,
                    offsets[item.end_lineno - 1] + item.end_col_offset,
                )
                for item in ast.walk(node.value)
                if isinstance(item, ast.Constant) and item.value == old_name
            )
    source = code.encode("utf-8")
    old, new = old_name.encode(), new_name.encode()
    # Apply edits backwards, so the offsets of earlier ones stay valid.
    for start, end in sorted(spans, reverse=True):
        source = source[:start] + source[start:end].replace(old, new) + source[end:]
    return source.decode("utf-8")
