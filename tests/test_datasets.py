"""Tests of pipelines with several input nodes, one per dataset."""

import json
import subprocess
import sys

import pytest

from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.controller import OWN, SAME, SKIP
from mne_nodes.backend.run_levels import LEVELS
from mne_nodes.gui.node.input_node import DatasetNode
from tests.conftest import copy_tiny_bids


@pytest.fixture
def second(ct, nodeviewer, tmp_path):
    """The input node of a second dataset feeding the same filter as the first."""
    root = tmp_path / "second"
    copy_tiny_bids(root)
    description = root / "dataset_description.json"
    description.write_text(
        json.dumps({**json.loads(description.read_text()), "Name": "Second"})
    )
    nodeviewer._set_graph_state(type(nodeviewer.graph_state).LOADED)
    node = nodeviewer.add_dataset(root)
    node.output(port_name="eeg").connect_to(_filter(nodeviewer).input(port_name="raw"))
    return node


def _filter(viewer):
    return viewer.function_nodes["test_filter"]


def _names(sequence):
    return [node["name"] for nodes in sequence.values() for node in nodes]


def test_datasets_share_nodes(ct, nodeviewer, second, monkeypatch):
    first = nodeviewer.input_node
    shared = _filter(nodeviewer)
    epochs = nodeviewer.add_function_node("test_epochs")
    shared.output(port_name="raw").connect_to(epochs.input(port_name="raw"))
    assert nodeviewer.input_nodes_of(epochs) == [first, second]
    assert nodeviewer.nodes_of(second) == [first, shared, second, epochs][1:]
    # Data of several datasets isn't combined like routes.
    assert not any(nodeviewer.node_routes()[0].values())

    # Selections are stored with each dataset.
    names = second.input_widget.recordings
    selected = list(ct.get("selected_inputs").get("eeg", []))
    second.ct.set("selected_inputs", {"eeg": names[:1]})
    ct.flush()
    assert ct.get("selected_inputs").get("eeg", []) == selected
    profile = second.ct.bids_root / "code" / "mne-nodes" / "dataset.json"
    assert json.loads(profile.read_text())["selected_inputs"]["eeg"] == names[:1]

    # Each dataset has its own run of the same nodes.
    runs = []
    monkeypatch.setattr(nodeviewer, "run_sequence", lambda *args: runs.append(args))
    nodeviewer.run_pipeline(second)
    ((sequence, input_node),) = runs
    assert input_node is second
    assert _names(sequence) == ["test_filter", "test_epochs"]
    assert sequence["file"][0]["inputs"] == {"raw": ["Second"]}
    code = CodeGenerator(second.ct, sequence).code
    assert f'dataset="{second.ct.dataset_key}"' in code

    # Nodes can have parameters of their own for a dataset.
    ct.set_parameter("highpass", 1, "test_filter")
    second.ct.set_dataset_mode("test_filter", OWN)
    assert second.ct.parameter("highpass", "test_filter") == 1
    second.ct.set_parameter("highpass", 2, "test_filter")
    assert ct.parameter("highpass", "test_filter") == 1
    nodeviewer._mark_sequence_clean({shared: 0, epochs: 0}, first)
    shared.set_dataset(second.ct)
    shared._parameter_changed("highpass")
    assert epochs._dirty == {second.ct.dataset_key}

    # Starting nodes runs them for each dataset with checked recordings.
    ct.set("selected_inputs", {"eeg": names[:1]})
    for node in (first, second):
        node.run_enabled = True
    runs.clear()
    started = nodeviewer.start_nodes([epochs])
    assert [run[1] for run in runs] == [first, second]
    assert started.keys() == set(LEVELS)

    # A skipped filter passes its input on, a skipped epochs node has no data.
    second.ct.set_dataset_mode("test_filter", SKIP)
    sequences = {
        node: nodeviewer.get_node_sequence(nodeviewer.run_starts(node), input_node=node)
        for node in (first, second)
    }
    assert _names(sequences[first]) == ["test_filter", "test_epochs"]
    assert _names(sequences[second]) == ["test_epochs"]
    assert sequences[second]["file"][0]["inputs"] == {"raw": ["Second"]}
    exported = nodeviewer.to_dict(second)
    assert {n["name"] for n in exported["nodes"].values()} == {"Second", "test_epochs"}
    eeg, raw = second.output(port_name="eeg"), epochs.input(port_name="raw")
    assert exported["connections"][second.id][eeg.id] == {epochs.id: raw.id}
    assert exported["connections"][epochs.id][raw.id] == {second.id: eeg.id}
    evokeds = nodeviewer.add_function_node("test_evokeds")
    epochs.output(port_name="epochs").connect_to(evokeds.input(port_name="epochs"))
    second.ct.set_dataset_mode("test_epochs", SKIP)
    sequence = nodeviewer.get_node_sequence(
        nodeviewer.run_starts(second), input_node=second
    )
    assert not _names(sequence)

    # The switch is hidden and nothing is skipped while one dataset reaches a node.
    connected = second.output(port_name="eeg"), shared.input(port_name="raw")
    ct.set_dataset_mode("test_filter", SKIP)
    connected[0].disconnect_from(connected[1])
    assert shared.dataset_switch is None
    sequence = nodeviewer.get_node_sequence(
        nodeviewer.run_starts(first), input_node=first
    )
    assert "test_filter" in _names(sequence)
    connected[0].connect_to(connected[1])
    assert shared.dataset_switch is not None

    # A new node with the name of a removed one processes all datasets.
    ct.set_dataset_mode("test_epochs", SKIP)
    nodeviewer.remove_node(epochs)
    nodeviewer.add_function_node("test_epochs")
    assert {c.dataset_mode("test_epochs") for c in (ct, second.ct)} == {SAME}


def test_bids_menu_dataset(ct, main_window, tmp_path):
    """The BIDS menu applies to the dataset chosen in it."""
    viewer = main_window.viewer
    viewer._set_graph_state(type(viewer.graph_state).LOADED)
    copy_tiny_bids(tmp_path / "second")
    second = viewer.add_dataset(tmp_path / "second")
    chosen = []
    entry = main_window._dataset_action(lambda controller: chosen.append(controller))
    main_window._update_dataset_choice()
    assert main_window.dataset_combo.count() == 2
    main_window.dataset_combo.setCurrentIndex(
        main_window.dataset_combo.findData(second.ct)
    )
    entry()
    # The choice is kept, unless input nodes are selected.
    main_window._update_dataset_choice()
    entry()
    viewer.scene().clearSelection()
    viewer.input_node.setSelected(True)
    main_window._update_dataset_choice()
    entry()
    assert chosen == [second.ct, second.ct, ct]


def test_opened_list_on_top(nodeviewer, second, qtbot):
    """Nothing in the node or the scene is drawn over an opened list."""
    shared = _filter(nodeviewer)
    nodeviewer.show()
    proxy = shared.switch_proxy
    others = [item for item in shared.childItems() if item is not proxy]
    shared.dataset_switch.mode.showPopup()
    qtbot.waitUntil(lambda: proxy.zValue() > max(i.zValue() for i in others))
    assert shared.zValue() > second.zValue()
    shared.dataset_switch.mode.hidePopup()
    qtbot.waitUntil(lambda: shared.zValue() == second.zValue())


def test_save_and_load_datasets(ct, nodeviewer, second, monkeypatch, tmp_path):
    messages = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention",
        lambda message, *_args, **_kwargs: messages.append(message),
    )
    root, key = second.ct.bids_root, second.ct.dataset_key
    # The same dataset can't be added twice.
    assert nodeviewer.add_dataset(root) is None
    assert nodeviewer.add_dataset(ct.bids_root) is None
    assert len(messages) == 2
    second.ct.get("selected_inputs")["eeg"] = names = second.input_widget.recordings[:1]
    second.ct.set("selected_inputs", second.ct.get("selected_inputs"))
    second.ct.set_dataset_mode("test_filter", OWN)
    nodeviewer.store_graph()
    ct.flush()

    assert nodeviewer.load_active_graph()
    (node,) = nodeviewer._dataset_nodes
    assert isinstance(node, DatasetNode) and node.ct.dataset_key == key
    connected = node.output(port_name="eeg").connected_ports[0].node
    assert connected is _filter(nodeviewer)
    assert connected.dataset_switch is not None
    assert node.ct.dataset_mode("test_filter") == OWN
    assert node.ct.get("selected_inputs")["eeg"] == names

    # Without its folder, connections and saved settings of the dataset are kept.
    profile = root / "code" / "mne-nodes" / "dataset.json"
    before = profile.read_text()
    moved = root.rename(tmp_path / "moved")
    ct._datasets.clear()
    assert nodeviewer.load_active_graph()
    (node,) = nodeviewer._dataset_nodes
    assert node.missing_dataset
    assert node.output(port_name="eeg").connected_ports
    node.ct.set("selected_inputs", {"eeg": []})
    ct.flush()
    moved.rename(root)
    ct.flush()
    assert profile.read_text() == before
    node.update_widgets()
    assert node.ct.get("selected_inputs")["eeg"] == names

    # The export of a dataset is a pipeline with only this dataset.
    exported = nodeviewer.to_dict(node)
    assert [n["class"] for n in exported["nodes"].values()].count("InputNode") == 1
    assert len(exported["nodes"]) == 2

    ct.set_dataset_mode("test_filter", SKIP)
    nodeviewer.mark_dirty(_filter(nodeviewer), node.ct)
    nodeviewer.remove_node(node)
    assert not _filter(nodeviewer).dirty
    assert not ct.get("datasets", {}) and not ct.get("dataset_nodes", {}).get(key)
    nodeviewer.store_graph()
    assert nodeviewer.load_active_graph()
    assert _filter(nodeviewer).dataset_switch is None
    assert not _filter(nodeviewer).skips(ct)
    assert nodeviewer.input_nodes == [nodeviewer.input_node]


def test_run_second_dataset(ct, nodeviewer, second, monkeypatch):
    """The generated script reads and writes only the second dataset."""
    names = second.input_widget.recordings[:1]
    second.ct.set("selected_inputs", {"eeg": names})
    function = second.output(port_name="eeg").connected_ports[0].node
    function.save_buttons["raw"].setChecked(True)
    nodeviewer.store_graph()
    arguments = []

    def prepare(sequence, input_node):
        arguments.extend(input_node.ct.prepare_run(sequence))

    monkeypatch.setattr(nodeviewer, "run_sequence", prepare)
    before = {path for path in ct.bids_root.rglob("*") if path.suffix == ".fif"}
    assert nodeviewer.run_pipeline(second)["file"]
    result = subprocess.run(
        [sys.executable, *arguments], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert list(second.ct.deriv_root.rglob("*.fif"))
    assert {p for p in ct.bids_root.rglob("*") if p.suffix == ".fif"} == before
