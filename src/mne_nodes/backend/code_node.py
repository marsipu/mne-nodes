"""The node running Python code written in it.

The names assigned in the code are the outputs of the node, and the names it uses
without assigning them are the inputs. They are stored with the node when the user
updates them, so that its ports don't change while typing.
"""

import ast
import builtins
import symtable
from functools import cache
from typing import Any

from mne_nodes.backend.data_types import ANY
from mne_nodes.backend.function_meta import FIGURES, expand_plugin_config

CODE_NODE = "python_code"
CODE = "code"
# The stored names of the ports, next to the parameters of the node
INPUTS = "inputs"
OUTPUTS = "outputs"
# Names that can't be inputs: the code itself and options of the pipeline for nodes
RESERVED = frozenset(
    {CODE, "force", "capture_figures", "save_figures", "show_figures", "keep_figures"}
)
DEFAULT_CODE = "import numpy as np\n\ndata = np.zeros((1, 1000))\n"


def code_nodes() -> dict[str, dict]:
    """Return the configuration of the code node with the outputs of new nodes."""
    node = {
        "outputs": _port_metas(code_outputs(DEFAULT_CODE)),
        "parameters": {
            CODE: {
                "gui": "CodeGui",
                "default": DEFAULT_CODE,
                "description": "Python code, which runs for each recording. Names "
                "it uses without assigning them are inputs. Assigned names are "
                "outputs, unless they start with an underscore.",
            }
        },
        "category": "Code",
        "description": "Run Python code, e.g. to create NumPy arrays. After you press "
        "Update ports, each name you assign is an output, and each name you only use "
        "is an input. Connect them to other nodes, e.g. to RawArray.",
        "code_node": True,
        "plot": False,
        "plugin": "mne-nodes",
        "builtin": True,
    }
    return expand_plugin_config({CODE_NODE: node})


def _port_metas(names) -> dict[str, dict]:
    return {name: {"types": [ANY]} for name in names}


@cache
def _code_meta(inputs: tuple[str, ...], outputs: tuple[str, ...]) -> dict[str, Any]:
    ports = {"inputs": _port_metas(inputs), "outputs": _port_metas(outputs)}
    meta = {**code_nodes()[CODE_NODE], **ports}
    return expand_plugin_config({CODE_NODE: meta})[CODE_NODE]


def code_meta(meta: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """Return the metadata of a code node with its stored ports, if any."""
    outputs = values.get(OUTPUTS)
    if outputs is None:
        return meta
    return _code_meta(tuple(values.get(INPUTS, ())), tuple(outputs))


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


class _InputFinder(ast.NodeVisitor):
    """Find the names which code reads before it assigns them, in running order."""

    def __init__(self):
        self.inputs: dict[str, None] = {}
        self.defined = {*dir(builtins), "__file__"}
        # Names in functions, which can be assigned until they are called
        self.later: dict[str, None] = {}

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Store):
            self.defined.add(node.id)
        elif node.id not in self.defined:
            self.inputs[node.id] = None

    def visit_Assign(self, node):
        self._visit(node.value, *node.targets)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self._visit(node.value, node.target)

    def visit_AugAssign(self, node):
        if isinstance(node.target, ast.Name):
            self.visit_Name(ast.Name(node.target.id, ast.Load()))
        self._visit(node.value, node.target)

    def visit_NamedExpr(self, node):
        self._visit(node.value, node.target)

    def visit_For(self, node):
        self._visit(node.iter, node.target, *node.body, *node.orelse)

    def visit_Import(self, node):
        for alias in node.names:
            self.defined.add(alias.asname or alias.name.partition(".")[0])

    visit_ImportFrom = visit_Import

    def visit_ExceptHandler(self, node):
        self.defined.add(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self, node):
        self.defined.add(node.name)
        self.generic_visit(node)

    def visit_MatchStar(self, node):
        self.defined.add(node.name)

    def visit_MatchMapping(self, node):
        self.defined.add(node.rest)
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        self._visit(*node.decorator_list)
        self._visit_function(node)
        self.defined.add(node.name)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self._visit_function(node)

    def visit_ClassDef(self, node):
        self._visit(*node.decorator_list, *node.bases, *node.keywords)
        self._visit_scope(*node.body)
        self.defined.add(node.name)

    def visit_ListComp(self, node):
        parts = [p for g in node.generators for p in (g.iter, g.target, *g.ifs)]
        values = (
            [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
        )
        self._visit_scope(*parts, *values)

    visit_SetComp = visit_GeneratorExp = visit_DictComp = visit_ListComp

    def _visit(self, *nodes):
        for node in nodes:
            self.visit(node)

    def _visit_scope(self, *nodes):
        """Visit code whose assigned names are only known there."""
        defined = set(self.defined)
        self._visit(*nodes)
        self.defined = defined

    def _visit_function(self, node):
        self._visit(*node.args.defaults, *filter(None, node.args.kw_defaults))
        tables = symtable.symtable(ast.unparse(node), "", "exec").get_children()
        while tables:
            table = tables.pop()
            tables += table.get_children()
            for symbol in table.get_symbols():
                if symbol.is_global() and symbol.is_referenced():
                    self.later[symbol.get_name()] = None


def code_inputs(code: str) -> list[str]:
    """Return the names the code uses without assigning them before.

    With ``import *``, it isn't known which names are imported, so there are none.

    Raises
    ------
    SyntaxError
        If the code isn't valid.
    """
    finder = _InputFinder()
    finder.visit(ast.parse(code))
    if "*" in finder.defined:
        return []
    later = [name for name in sorted(finder.later) if name not in finder.defined]
    return list(dict.fromkeys([*finder.inputs, *later]))


def run_code(outputs: list[str], /, **_values):
    """Run the code of a node with its inputs and return the values of its outputs.

    The values are the inputs by name and the code as ``code``.
    """
    # Without the underscore, the name could also be that of an input.
    code = _values.pop(CODE)
    namespace: dict[str, Any] = {"__name__": CODE_NODE, **_values}
    exec(compile(code, "<python_code>", "exec"), namespace)  # noqa: S102
    if missing := [name for name in outputs if name not in namespace]:
        raise NameError(
            f"The code doesn't assign {', '.join(missing)}. Press Update ports in "
            "the node if you changed the code."
        )
    values = tuple(namespace[name] for name in outputs)
    return values[0] if len(values) == 1 else values or None


def code_function(name: str, code: str, inputs: list[str], outputs: list[str]) -> str:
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
    function = f"def {name}({', '.join(inputs)}):\n" + "\n".join(lines) + "\n"
    compile(function, "<python_code>", "exec")
    return function


def _offset(code: str) -> int:
    """Return the number of the first line that isn't empty."""
    return len(code) - len(code.lstrip("\n")) + 1
