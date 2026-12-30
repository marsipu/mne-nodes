"""The node running Python code written in it.

The names assigned in the code are the outputs of the node. They are stored with the
node when the user updates them, so that its ports don't change while typing.
"""

import ast
from functools import cache
from typing import Any

from mne_nodes.backend.data_types import ANY
from mne_nodes.backend.function_meta import FIGURES, expand_plugin_config

CODE_NODE = "python_code"
CODE = "code"
# The stored names of the outputs, next to the parameters of the node
OUTPUTS = "outputs"
DEFAULT_CODE = "import numpy as np\n\ndata = np.zeros((1, 1000))\n"


def code_nodes() -> dict[str, dict]:
    """Return the configuration of the code node with the outputs of new nodes."""
    node = {
        "outputs": _output_metas(code_outputs(DEFAULT_CODE)),
        "parameters": {
            CODE: {
                "gui": "CodeGui",
                "default": DEFAULT_CODE,
                "description": "Python code, which runs for each recording. Names "
                "starting with an underscore are no outputs.",
            }
        },
        "category": "Code",
        "description": "Run Python code, e.g. to create NumPy arrays. Each name you "
        "assign is an output after you press Update outputs. Connect them to inputs of "
        "other nodes, e.g. to RawArray.",
        "code_node": True,
        "plot": False,
        "plugin": "mne-nodes",
        "builtin": True,
    }
    return expand_plugin_config({CODE_NODE: node})


def _output_metas(names) -> dict[str, dict]:
    return {name: {"types": [ANY]} for name in names}


@cache
def _code_meta(outputs: tuple[str, ...]) -> dict[str, Any]:
    meta = {**code_nodes()[CODE_NODE], "outputs": _output_metas(outputs)}
    return expand_plugin_config({CODE_NODE: meta})[CODE_NODE]


def code_meta(meta: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """Return the metadata of a code node with its stored outputs, if any."""
    outputs = values.get(OUTPUTS)
    return meta if outputs is None else _code_meta(tuple(outputs))


def code_outputs(code: str) -> list[str]:
    """Return the names assigned in the code, without running it.

    These are the names assigned outside of functions and classes, also in loops and
    conditions. Loop variables, imports and names with an underscore are left out.

    Raises
    ------
    SyntaxError
        If the code isn't valid.
    """
    names: dict[str, None] = {}

    def visit(statements):
        for node in statements:
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets = [node.target]
            else:
                targets = []
            for target in targets:
                add(target)
            if isinstance(node, ast.Delete):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        names.pop(target.id, None)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                continue
            for block in ("body", "handlers", "cases", "orelse", "finalbody"):
                visit(getattr(node, block, []))

    def add(target):
        if isinstance(target, ast.Name):
            # The output for reports is reserved for plot nodes.
            if not target.id.startswith("_") and target.id != FIGURES:
                names[target.id] = None
        elif isinstance(target, ast.Starred):
            add(target.value)
        elif isinstance(target, ast.Tuple | ast.List):
            for element in target.elts:
                add(element)

    visit(ast.parse(code).body)
    return list(names)


def run_code(code: str, outputs: list[str]):
    """Run the code of a node and return the values of its outputs."""
    namespace: dict[str, Any] = {"__name__": CODE_NODE}
    exec(compile(code, "<python_code>", "exec"), namespace)  # noqa: S102
    if missing := [name for name in outputs if name not in namespace]:
        raise NameError(
            f"The code doesn't assign {', '.join(missing)}. Press Update outputs in "
            "the node if you changed the code."
        )
    values = tuple(namespace[name] for name in outputs)
    return values[0] if len(values) == 1 else values or None


def code_function(name: str, code: str, outputs: list[str]) -> str:
    """Return the code of a node as a function for scripts.

    Raises
    ------
    SyntaxError
        If the code only works outside of functions, e.g. with ``import *``.
    """
    # Lines within a string or expression aren't indented, as this could change it.
    inner = {
        line
        for node in ast.walk(ast.parse(code))
        if isinstance(node, ast.Constant | ast.JoinedStr)
        for line in range(node.lineno + 1, node.end_lineno + 1)
    }
    lines = [
        line if number in inner or not line.strip() else f"    {line}"
        for number, line in enumerate(code.strip("\n").split("\n"), _offset(code))
    ]
    if outputs:
        lines.append(f"    return {', '.join(outputs)}")
    elif not code.strip():
        lines = ["    pass"]
    function = f"def {name}():\n" + "\n".join(lines) + "\n"
    compile(function, "<python_code>", "exec")
    return function


def _offset(code: str) -> int:
    """Return the number of the first line that isn't empty."""
    return len(code) - len(code.lstrip("\n")) + 1
