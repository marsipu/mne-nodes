"""Tests of pipelines with several input nodes, one per dataset."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from mne_bids import get_bids_path_from_fname
from mne_bids.copyfiles import copyfile_brainvision

from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.controller import JOINT, OWN, SAME, SKIP
from mne_nodes.backend.execution import Process
from mne_nodes.backend.joint_datasets import members_of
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
    ((sequence, input_node, others, joint),) = runs
    assert input_node is first and [*others] == [second] and joint is None
    assert _names(sequence) == _names(others[second]) != []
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


PLUGIN = """
import json
import os
import time
from pathlib import Path

from mne_nodes import average_subjects

LOG = Path(__file__).parent / "log"


def log(name, value):
    with open(LOG / f"{name}-{os.getpid()}", "a") as file:
        file.write(json.dumps(value) + "\\n")
    return value


def measure(raw, scale=1):
    log("begin", scale)
    # Only continues if another process works on a recording at the same time.
    end = time.monotonic() + 40
    while len([*LOG.glob("begin-*")]) < 2:
        assert time.monotonic() < end, "The recordings do not run in parallel."
        time.sleep(0.1)
    return log("measure", scale)


def only_second(raw):
    return log("only_second", 1)


def collect(noise):
    # The recordings of a participant in both datasets are averaged.
    return log("collect", average_subjects(noise, sum))


def lengths(raw):
    return log("lengths", [int(data.n_times) for data in raw])


def participant(noise):
    return log("participant", list(noise))


def pair(noise):
    return log("pair", dict(noise))


def contrast(noise):
    return log("contrast", {name: list(data) for name, data in noise.items()})


def compare(summary):
    return log("compare", dict(summary))


def read_value(path):
    return json.loads(Path(path).read_text())


def write_value(path, value):
    Path(path).write_text(json.dumps(value))
"""


# These recordings are too short to process them in parallel otherwise.
PARALLEL = """
from mne_nodes.backend.performance import RunPerformance
RunPerformance.measure_first = lambda *args: False
RunPerformance.choose_workers = lambda *args: 2
"""


@pytest.fixture
def joint_nodes(ct, nodeviewer, second, tmp_path):
    """Nodes measuring each recording of two datasets and joining the results."""
    plugin = tmp_path / "plugin"
    (plugin / "log").mkdir(parents=True)
    (plugin / "joint_steps.py").write_text(PLUGIN)

    def port(name, **kwargs):
        suffix = {"accepted_ports": [name], "suffix": name, "extension": ".txt"}
        return {
            name: {**suffix, "read": "read_value", "write": "write_value", **kwargs}
        }

    raw = {"raw": {"accepted_ports": ["raw"]}}
    noise = port("noise")
    config = {
        "measure": {
            "inputs": raw,
            "outputs": noise,
            "parameters": {"scale": {"gui": "IntGui", "default": 1}},
        },
        "only_second": {"inputs": raw, "outputs": port("own")},
        "collect": {"inputs": noise, "outputs": port("summary"), "target": "group"},
        "lengths": {"inputs": raw, "outputs": port("length"), "target": "group"},
        "participant": {"inputs": noise, "outputs": port("mean"), "target": "subject"},
        "pair": {"inputs": port("noise", all_routes=True), "outputs": port("both")},
        "contrast": {"inputs": noise, "outputs": port("contrast"), "target": "all"},
        "compare": {
            "inputs": port("summary"),
            "outputs": port("test"),
            "target": "all",
        },
        "read_value": {},
        "write_value": {},
    }
    path = plugin / "joint_steps_config.json"
    path.write_text(json.dumps(config))
    ct.load_plugin_path(path)
    nodeviewer.remove_node(_filter(nodeviewer))
    nodes = {
        name: nodeviewer.add_function_node(name)
        for name in config
        if not name.endswith("_value")
    }
    for input_node in (nodeviewer.input_node, second):
        source = input_node.output(port_name="eeg")
        source.connect_to(nodes["measure"].input(port_name="raw"))
        source.connect_to(nodes["lengths"].input(port_name="raw"))
        source.connect_to(nodes["only_second"].input(port_name="raw"))
    for name in ("collect", "contrast", "participant", "pair"):
        output = nodes["measure"].output(port_name="noise")
        output.connect_to(nodes[name].input(port_name="noise"))
    output = nodes["collect"].output(port_name="summary")
    output.connect_to(nodes["compare"].input(port_name="summary"))
    for node in nodes.values():
        node.setChecked(True)
    return nodes


def test_datasets_together(ct, nodeviewer, second, joint_nodes, monkeypatch, tmp_path):
    """One run processes all datasets, then the nodes using them together."""
    # The first dataset doesn't have the recording of the second one.
    name, *_ = second.input_widget.recordings
    path = get_bids_path_from_fname(name).update(root=second.ct.bids_root)
    other_path = path.copy().update(task="other")
    copyfile_brainvision(path.fpath, other_path.fpath)
    for suffix in ("channels.tsv", "eeg.json"):
        file = path.fpath.with_name(path.fpath.name.replace("eeg.vhdr", suffix))
        shutil.copy(file, file.with_name(file.name.replace("task-rest", "task-other")))
    second.input_widget.update_widgets()
    for dataset, names in ((ct, [name]), (second.ct, [other_path.basename])):
        dataset.set("selected_inputs", {"eeg": names, "custom": ["all"]})
        dataset.set("custom_groups", {"all": names})
    ct.set_dataset_mode("only_second", SKIP)
    second.ct.set_dataset_mode("measure", OWN)
    second.ct.set_parameter("scale", 5, "measure")
    for name in ("collect", "contrast", "lengths", "participant", "pair"):
        ct.set_dataset_mode(name, JOINT)
    nodeviewer._update_datasets()
    joint = nodeviewer.joint_view.ct
    nodeviewer.update_idle_nodes()
    assert "folder" in joint_nodes["collect"].idle_reason
    results = tmp_path / "together"
    results.mkdir()
    assert joint.root_problem(ct.bids_root)
    joint.deriv_root = results
    ct.set_same_participants(True)
    for node in nodeviewer.input_nodes:
        node.run_enabled = True
    nodeviewer.store_graph()
    ct.settings.set("run_cores", 4)
    ct.settings.set("parallel_runs", True)
    process = []

    def start(sequence, input_node, others, joint):
        arguments = input_node.ct.prepare_run(
            sequence,
            [(node.ct, found) for node, found in others.items()],
            joint and (nodeviewer.joint_view.ct, joint),
        )
        script = Path(arguments[-1])
        code = script.read_text().replace("pipeline = ", PARALLEL + "pipeline = ", 1)
        script.write_text(code)
        process.append(
            subprocess.run(
                [sys.executable, *arguments],
                capture_output=True,
                encoding="utf-8",
                check=False,
            )
        )
        return running

    running = Process()
    monkeypatch.setattr(nodeviewer, "run_sequence", start)
    assert nodeviewer.run_all()
    result = process.pop()
    # No other run can be started meanwhile.
    widgets = [node.input_widget for node in nodeviewer.input_nodes]
    buttons = [b for w in widgets for b in (w.run_button, w.run_all_button)]
    buttons += [n.start_button for n in joint_nodes.values() if n.start_button]
    assert not any(button.isEnabled() for button in buttons)
    running.allFinished.emit(0, Process.ExitStatus.NormalExit)
    assert all(button.isEnabled() for button in buttons)
    assert result.returncode == 0, result.stdout + result.stderr

    def logged(name):
        files = (tmp_path / "plugin" / "log").glob(f"{name}-*")
        return [json.loads(x) for f in files for x in f.read_text().splitlines()]

    assert sorted(logged("measure")) == [1, 5]
    assert logged("only_second") == [1]
    assert logged("participant") == [[1, 5]]
    labels = list(joint.labels.values())
    assert logged("pair") == [dict(zip(labels, (1, 5), strict=True))]
    assert len(logged("lengths")[0]) == 2
    # Groups with the same name are compared, not mixed.
    first, other = (f"all ({label})" for label in labels)
    assert logged("contrast") == [{first: [1], other: [5]}]
    assert logged("compare") == [{"all": [6]}]
    # Nothing has to run again.
    assert not any(any(s.values()) for s in nodeviewer.run_all().values())
    assert not process

    # Only what depends on a changed parameter of a dataset runs again.
    second.ct.set_parameter("scale", 7, "measure")
    planned = nodeviewer._planned_sequence(nodeviewer.joint_view)
    assert {*_names(planned)} == joint_nodes.keys() - {
        "measure",
        "lengths",
        "only_second",
    }
    assert not _names(nodeviewer._planned_sequence(nodeviewer.input_node))
    assert _names(nodeviewer._planned_sequence(second)) == ["measure"]

    # Participants with the same label are different people by default.
    ct.set_same_participants(False)
    assert len(joint.participants()) == 2 and not joint.pairs()
    (paths,) = (members_of(members) for members in joint.groups().values())
    assert len({joint.subject_of(path) for path in paths}) == 2
    joint.labels = dict(zip(joint.labels, ("Study", "Study 2"), strict=True))
    paths = [
        p.copy().update(subject=s) for p, s in zip(paths, ("21", "1"), strict=True)
    ]
    assert len({joint.subject_of(path) for path in paths}) == 2
