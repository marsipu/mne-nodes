"""Tests of the node running Python code."""

import json

import numpy as np
import pytest

from mne_nodes.backend.code_node import code_function, code_outputs, run_code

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
    values = run_code(CODE, outputs)
    namespace = {}
    exec(code_function("run", CODE, outputs), namespace)  # noqa: S102
    exported = namespace["run"]()
    assert values[0] == exported[0] == "a\n  b"
    np.testing.assert_array_equal(values[1], exported[1])
    assert values[3] == exported[3] == [3, 4]
    with pytest.raises(NameError, match="missing"):
        run_code(CODE, ["missing"])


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
    node.update_outputs()
    assert [port.name for port in node.outputs] == ["a", "b", "c"]
    arrays = stack.input(port_name="arrays")
    for name in ("a", "b"):
        port = node.output(port_name=name)
        assert nodeviewer._ports_can_connect(port, arrays)
        port.connect_to(arrays)
    editor.setPlainText("a = (")
    node.update_outputs()
    assert len(messages) == 1 and len(node.outputs) == 3
    editor.setPlainText("import numpy as np\nb = np.arange(2)\na = b + 1")
    node.update_outputs()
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

    # Data for a plot node, which shows it as an array.
    plot = nodeviewer.add_function_node("plot")
    node.output(port_name="a").connect_to(plot.input(port_name="data"))
    assert plot.view == "plot_array"
    # Another node starts with the default code, also with the name of an earlier one.
    nodeviewer.remove_node(node, force=True)
    node = nodeviewer.add_function_node("python_code")
    assert [port.name for port in node.outputs] == ["data"]
