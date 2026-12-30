"""Tests of the node running Python code."""

import json

import numpy as np
import pytest

from mne_nodes.backend.code_node import (
    code_function,
    code_inputs,
    code_outputs,
    run_code,
)

PLUGIN = '''
results = []


def stack(*arrays, **options):
    """Collect arrays and options."""
    results.append(([a.tolist() for a in arrays], options))
    return arrays[0]
'''
CONFIG = {
    "stack": {
        "inputs": {
            "arrays": {
                "types": ["array"],
                "list": True,
                "all_routes": True,
                "all_conditions": True,
            }
        },
        "parameters": {"options": {"gui": "DictGui", "default": {}}},
        "outputs": {"stacked": {"types": ["array"]}},
    }
}
CODE = '''import numpy as np

_n = 2
text = """a
  b"""
for i in range(_n):
    first = np.arange(i + 1)
second, *rest = [np.ones(2), 3, 4]


def helper():
    inner = 1
'''


def test_code_outputs():
    """Names assigned at the top level are outputs, also in exported functions."""
    outputs = code_outputs(CODE)
    assert outputs == ["text", "first", "second", "rest"]
    values = run_code(outputs, code=CODE)
    namespace = {}
    exec(code_function("run", CODE, [], outputs), namespace)  # noqa: S102
    exported = namespace["run"]()
    assert values[0] == exported[0] == "a\n  b"
    np.testing.assert_array_equal(values[1], exported[1])
    assert values[3] == exported[3] == [3, 4]
    with pytest.raises(NameError, match="missing"):
        run_code(["missing"], code=CODE)


@pytest.mark.parametrize(
    ("code", "inputs"),
    (
        (CODE, []),
        ("raw = raw.copy().filter(low, 40)", ["raw", "low"]),
        ("total += 1\nb = total", ["total"]),
        ("x = [i * f for i in x if i]\ny = {k: v for k, v in x}", ["x", "f"]),
        ("import a.b as c, d.e\nz = c.f(d) + len(g)", ["g"]),
        ("def f(p=q):\n    s = p\n    return s + r + t\nt = 1\nu = f()", ["q", "r"]),
        ("f = lambda e: e + h", ["h"]),
        ("class A:\n    n = m\n    def f(self):\n        return A", ["m"]),
        ("with o as p:\n    pass\ntry:\n    p\nexcept E as e:\n    e", ["o", "E"]),
        ("for i in j:\n    k = i\nif (w := k):\n    w", ["j"]),
        ("from math import *\ny = sin(1)", []),
    ),
)
def test_code_inputs(code, inputs):
    """Names used before they are assigned are inputs."""
    assert code_inputs(code) == inputs


def test_code_node(ct, nodeviewer, tmp_path, monkeypatch):
    """The outputs follow the code and are passed on in a run without other inputs."""
    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.standalone_export import StandaloneCodeGenerator
    from tests._test_utils import run_generated

    messages = []
    monkeypatch.setattr(
        "mne_nodes.gui.node.code_node_widget.raise_user_attention",
        lambda message, *_, **__: messages.append(message),
    )
    folder = tmp_path / "stacking"
    folder.mkdir()
    (folder / "stacking.py").write_text(PLUGIN, encoding="utf-8")
    config = folder / "stacking_config.json"
    config.write_text(json.dumps(CONFIG), encoding="utf-8")
    ct.load_plugin_path(config)
    recording = next(ct.bids_root.rglob("*_eeg.vhdr")).name
    ct.set("selected_inputs", {"eeg": [recording]})

    node = nodeviewer.add_function_node("python_code")
    stack = nodeviewer.add_function_node("stack")
    editor = node.parameter_guis["code"].editor
    editor.setPlainText("import numpy as np\na = np.arange(2)\nb = a + 1\nc = 0")
    node.update_ports()
    assert [port.name for port in node.outputs] == ["a", "b", "c"]
    arrays = stack.input(port_name="arrays")
    for name in ("a", "b"):
        port = node.output(port_name=name)
        assert nodeviewer._ports_can_connect(port, arrays)
        port.connect_to(arrays)
    editor.setPlainText("a = (")
    node.update_ports()
    assert len(messages) == 1 and len(node.outputs) == 3
    editor.setPlainText(
        "import numpy as np\nfrom mne_nodes import current_recording\n"
        "b = np.arange(2)\na = b + 1\n_subject = current_recording().subject"
    )
    node.update_ports()
    assert [port.name for port in node.outputs] == ["b", "a"]
    assert len(arrays.connected_ports) == 2 and len(messages) == 1

    saved = nodeviewer.to_dict()
    nodeviewer.from_dict(saved)
    node = nodeviewer.function_nodes["python_code"]
    stack = nodeviewer.function_nodes["stack"]
    assert [port.name for port in node.outputs] == ["b", "a"]
    assert len(stack.input(port_name="arrays").connected_ports) == 2
    nodeviewer.update_idle_nodes()
    assert stack.idle_reason is None

    ct.set_parameter("options", {"axis": 1}, "stack")
    sequence = nodeviewer.get_node_sequence(nodeviewer.run_starts())
    sequence["file"] = [n for n in sequence["file"] if n["name"] != "test_filter"]
    assert [n["name"] for n in sequence["file"]] == ["python_code", "stack"]
    run_generated(ct, CodeGenerator(ct, sequence))
    (values, options) = ct.plugins["stacking"].results[-1]
    assert sorted(values) == [[0, 1], [1, 2]] and options == {"axis": 1}
    script = StandaloneCodeGenerator(ct, sequence, results_root=tmp_path).code
    assert "def run_python_code():" in script and "axis=1" in script
    compile(script, "<script>", "exec")

    # Names which are only used are inputs, here also of data of the dataset.
    change = nodeviewer.add_function_node("python_code")
    editor = change.parameter_guis["code"].editor
    editor.setPlainText("values = values * 3 + len(data.ch_names) * 0")
    change.update_ports()
    assert [port.name for port in change.inputs] == ["values", "data"]
    # Without connections, it doesn't prevent a run of the other nodes.
    nodeviewer.get_node_sequence(nodeviewer.run_starts())
    node.output(port_name="a").connect_to(change.input(port_name="values"))
    eeg = nodeviewer.input_node.output(port_name="eeg")
    eeg.connect_to(change.input(port_name="data"))
    arrays = stack.input(port_name="arrays")
    for port in list(arrays.connected_ports):
        port.disconnect_from(arrays)
    change.output(port_name="values").connect_to(arrays)
    sequence = nodeviewer.get_node_sequence(nodeviewer.run_starts())
    sequence["file"] = [n for n in sequence["file"] if n["name"] != "test_filter"]
    run_generated(ct, CodeGenerator(ct, sequence))
    assert ct.plugins["stacking"].results[-1][0] == [[3, 6]]
    script = StandaloneCodeGenerator(ct, sequence, results_root=tmp_path).code
    assert "def run_python_code_1(values, data):" in script
    compile(script, "<script>", "exec")
    editor.setPlainText("values = force")
    change.update_ports()
    assert len(messages) == 2 and len(change.inputs) == 2
    editor.setPlainText("values = values * 3")
    change.update_ports()
    assert len(messages) == 3 and [p.name for p in change.inputs] == ["values"]
    assert change not in [port.node for port in eeg.connected_ports]

    # Data for a plot node, which shows it as an array.
    plot = nodeviewer.add_function_node("plot")
    node.output(port_name="a").connect_to(plot.input(port_name="data"))
    assert plot.view == "plot_array"
    # Another node starts with the default code, also with the name of an earlier one.
    nodeviewer.remove_node(node, force=True)
    node = nodeviewer.add_function_node("python_code")
    assert [port.name for port in node.outputs] == ["data"]
