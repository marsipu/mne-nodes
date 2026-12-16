"""Resolve function names shared by plugins and rename plugin sources safely."""

import ast
import io
import json
import keyword
import sys
import tokenize
from pathlib import Path

from filelock import FileLock, Timeout

import mne_nodes
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.plugin_package import (
    normalize_source_encoding,
    plugin_source_is_installed,
)
from mne_nodes.gui.dialogs.user_interaction import ask_user_custom, raise_user_attention
from mne_nodes.logger import logger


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
    occupied: set[str],
    *,
    source_renamable: set[str] | None = None,
) -> dict[str, tuple[str, str]] | None:
    """Ask how to resolve each conflict, in a dialog or the terminal.

    Return the resolution mode and new name by function, or None if the user
    cancelled.
    """
    source_renamable = source_renamable or set()
    if mne_nodes.gui_mode:
        from mne_nodes.gui.dialogs.function_conflicts_dialog import (
            ask_function_conflicts,
        )

        return ask_function_conflicts(
            conflicts, occupied, source_renamable=source_renamable
        )
    choices = {}
    occupied = set(occupied)
    for name, origins in conflicts.items():
        existing, incoming = (origin.replace("\n", ", ") for origin in origins)
        modes = ["existing", "incoming", "alias"]
        both = "a node alias"
        if name in source_renamable:
            modes.append("source")
            both += " or a renamed Python source"
        prompt = (
            f"Two plugins provide the function {name!r}.\n"
            f"  existing: {existing}\n  incoming: {incoming}\n"
            f"Keep the existing one, use the incoming one, or keep both with {both}"
        )
        mode = ask_user_custom(prompt, buttons=modes)
        if mode is None:
            return None
        new_name = ""
        if mode in ("alias", "source"):
            while True:
                new_name = input(f"New name for the incoming {name!r} (c/cancel): ")
                new_name = new_name.strip()
                if new_name.lower() in ("c", "cancel"):
                    return None
                error = new_name_error(name, new_name, occupied)
                if error is None:
                    break
                logger.warning(error)
            occupied.add(new_name)
        choices[name] = (mode, new_name)
    return choices


def can_rename_plugin_source(plugin_meta: dict) -> bool:
    """Allow source renaming only for existing local or editable plugin files."""
    paths = [plugin_meta.get(key) for key in ("script_path", "config_path")]
    return all(
        isinstance(path, (str, Path))
        and Path(path).is_file()
        and not plugin_source_is_installed(Path(path))
        for path in paths
    )


def rename_plugin_function(plugin_meta: dict, old_name: str, new_name: str) -> bool:
    """Rename a local definition or imported binding and its JSON configuration.

    The old Python name remains an alias, preserving imports and calls from
    other modules. Imported implementations and installed files are untouched.
    """
    return rename_plugin_functions(plugin_meta, {old_name: new_name})


def rename_plugin_functions(plugin_meta: dict, renames: dict[str, str]) -> bool:
    """Rename source/configuration together, notifying the user on failure."""
    try:
        _rename_plugin_functions(plugin_meta, renames)
    except (OSError, ValueError, SyntaxError, tokenize.TokenError, Timeout) as error:
        raise_user_attention(f"Could not rename plugin functions: {error}", "error")
        return False
    return True


def _rename_plugin_functions(plugin_meta: dict, renames: dict[str, str]) -> None:
    for new_name in renames.values():
        if not new_name.isidentifier() or keyword.iskeyword(new_name):
            raise ValueError(f"Invalid function name: {new_name!r}.")
    if len(set(renames.values())) != len(renames):
        raise ValueError("Each renamed function needs a unique name.")
    script_value = plugin_meta.get("script_path")
    config_value = plugin_meta.get("config_path")
    if script_value is None or not isinstance(config_value, (str, Path)):
        raise ValueError("Source renaming requires a local Python/JSON plugin pair.")
    script = Path(script_value)
    config_path = Path(config_value)
    if plugin_source_is_installed(script) or plugin_source_is_installed(config_path):
        raise ValueError(
            "Installed package files cannot be renamed. Use a node alias, or "
            "copy the plugin to a local source project with Manage Plugins > Edit."
        )
    with FileLock(str(config_path) + ".lock"):
        original_script = script.read_bytes()
        original_config = config_path.read_bytes()
        with tokenize.open(script) as stream:
            code = stream.read()
        config = json.loads(original_config)
        for old_name, new_name in renames.items():
            code = _rename_definition(code, old_name, new_name, script)
            if old_name not in config or new_name in config:
                raise ValueError(
                    "The function configuration changed; reload the plugin."
                )
            config[new_name] = config.pop(old_name)
        updated = normalize_source_encoding(code)
        ast.parse(updated)
        # Restore both originals if either write fails; never leave a half rename.
        try:
            script.write_text(updated, encoding="utf-8")
            config_path.write_text(
                json.dumps(config, indent=4, cls=TypedJSONEncoder), encoding="utf-8"
            )
        except OSError:
            script.write_bytes(original_script)
            config_path.write_bytes(original_config)
            raise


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


def _rename_definition(code: str, old_name: str, new_name: str, script: Path) -> str:
    tree = ast.parse(code)
    bindings = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == old_name:
                bindings.append((node, None))
        elif isinstance(node, ast.ImportFrom):
            bindings.extend(
                (node, alias)
                for alias in node.names
                if (alias.asname or alias.name) == old_name
            )
    if len(bindings) != 1:
        raise ValueError(
            f"{old_name!r} is not a unique top-level definition or import "
            f"in {script}. Use a node alias for class methods."
        )
    tokens = list(tokenize.generate_tokens(io.StringIO(code).readline))
    if any(t.type == tokenize.NAME and t.string == new_name for t in tokens):
        raise ValueError(f"{new_name!r} is already used in {script}.")

    # Work in UTF-8 bytes to match AST columns; apply edits backwards so offsets
    # stay valid and the rest of the file keeps its comments and formatting.
    lines = code.encode("utf-8").splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    binding, alias = bindings[0]
    if alias is not None:
        start = offsets[alias.lineno - 1] + alias.col_offset
        end = offsets[(alias.end_lineno or alias.lineno) - 1]
        end += alias.end_col_offset or 0
        replacement = f"{alias.name} as {new_name}"
    else:
        token = next(
            t
            for t in tokens
            if t.type == tokenize.NAME
            and t.string == old_name
            and t.start[0] == binding.lineno
        )
        start = offsets[token.start[0] - 1]
        start += len(token.line[: token.start[1]].encode("utf-8"))
        end = start + len(old_name.encode("utf-8"))
        replacement = new_name
    position = offsets[binding.end_lineno or binding.lineno]
    edits = [
        (start, end, replacement),
        (position, position, f"\n{old_name} = {new_name}\n"),
    ]
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
            and isinstance(node.value, (ast.List, ast.Tuple))
            and any(
                isinstance(item, ast.Constant) and item.value == old_name
                for item in node.value.elts
            )
        ):
            position = offsets[node.end_lineno or node.lineno]
            edits.append((position, position, f"\n__all__ += [{new_name!r}]\n"))
            break
    source = code.encode("utf-8")
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement.encode("utf-8") + source[end:]
    return source.decode("utf-8")
