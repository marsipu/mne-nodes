"""Nodes running for recordings, subjects, groups and all groups in one pipeline."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mne_nodes import average_subjects, by_subject
from mne_nodes.backend.code_generation import CodeGenerator, ExportError
from mne_nodes.backend.group_data import GroupData, GroupsData
from mne_nodes.backend.standalone_export import StandaloneCodeGenerator
from mne_nodes.gui.node.node_viewer import NodeViewer
from tests._test_utils import run_generated


@pytest.mark.parametrize("notebook", [False, True])
def test_run_levels(ct, qtbot, monkeypatch, notebook):
    """Recordings use the result of their subject, whichever of them is selected."""
    ct.ensure_deriv_root(False)
    first = ct.recording_path(ct.get_datatype_items("eeg")[0])
    # Subject 01 has two sessions, subject 03 one.
    recordings = [
        first,
        first.copy().update(session="b"),
        first.copy().update(subject="03"),
    ]
    for path in recordings[1:]:
        path.directory.mkdir(parents=True, exist_ok=True)
        path.fpath.touch()
    names = [path.basename for path in recordings]
    values = dict(zip(names, (2, 4, 10), strict=True))
    ct.set("custom_groups", {"one_a": names[:2], "two": names[2:]})

    def port(name):
        suffix = {"accepted_ports": [name], "suffix": name, "extension": ".txt"}
        return {name: {**suffix, "read": "read_value", "write": "write_value"}}

    def meta(inputs, outputs, target="file", parameters=None):
        return {
            "inputs": inputs,
            "outputs": outputs,
            "parameters": parameters or {},
            "class_name": None,
            "plugin": "levels",
            "target": target,
        }

    raw = {"raw": {"accepted_ports": ["raw"]}}
    scale = {"scale": {"gui": "IntGui", "default": 1}}
    ct.function_meta.update(
        measure=meta(raw, port("noise"), parameters=scale),
        average=meta(port("noise"), port("mean"), "subject"),
        apply=meta(raw | port("mean"), port("result")),
        collect=meta(port("result"), port("summary"), "group"),
        compare=meta(port("summary") | port("mean"), port("test"), "all"),
        pool=meta({"noise": port("noise")["noise"] | {"all_routes": True}}, {}, "all"),
        read_value=meta({}, {}),
        write_value=meta({}, {}),
    )
    calls = []

    def compare(summary, mean):
        assert isinstance(summary, GroupsData)
        assert all(isinstance(data, GroupData) for data in mean.values())
        calls.append("compare")
        return [summary, mean]

    def log(name, value):
        calls.append(name)
        return value

    ct.plugins["levels"] = SimpleNamespace(
        measure=lambda raw, scale: log("measure", values[raw] * scale),
        average=lambda noise: log("average", float(np.mean(noise))),
        apply=lambda raw, mean: log("apply", values[raw] + mean),
        collect=lambda result: sum(average_subjects(result, np.mean)),
        compare=compare,
        pool=lambda noise: calls.append(
            {
                route: {name: by_subject(data) for name, data in groups.items()}
                for route, groups in noise.items()
            }
        ),
        read_value=lambda path: json.loads(Path(path).read_text()),
        write_value=lambda path, value: Path(path).write_text(json.dumps(value)),
    )
    monkeypatch.setattr(
        ct,
        "load_raw",
        lambda path: (
            (path.basename, {})
            if not isinstance(path, list)
            else pytest.fail("Recordings are loaded one by one.")
        ),
    )

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    dataset = viewer.add_input_node().output(port_name="eeg")
    nodes = {
        name: viewer.add_function_node(name)
        for name in ("measure", "average", "apply", "collect", "compare")
    }
    for name in ("measure", "apply"):
        dataset.connect_to(nodes[name].input(port_name="raw"))
    for source, name, target in (
        ("measure", "noise", "average"),
        ("average", "mean", "apply"),
        ("apply", "result", "collect"),
        ("collect", "summary", "compare"),
        ("average", "mean", "compare"),
    ):
        output = nodes[source].output(port_name=name)
        output.connect_to(nodes[target].input(port_name=name))
    for node in nodes.values():
        node.setChecked(True)

    def execute(sequence, _input_node=None):
        run_generated(ct, CodeGenerator(ct, sequence), notebook=notebook)

    monkeypatch.setattr(viewer, "run_sequence", execute)

    def saved(name):
        files = Path(ct.deriv_root).rglob(f"*_{name}.txt")
        return {
            path.name.split("_desc")[0]: json.loads(path.read_text()) for path in files
        }

    # One recording of a participant is enough to process all of them.
    ct.set("selected_inputs", {"eeg": names[:1]})
    plan = viewer.run_plan()
    assert plan.n_recordings == 2
    viewer.run_pipeline()
    assert calls == ["measure"] * 2 + ["average"] + ["apply"] * 2
    assert saved("mean") == {"sub-01_task-rest": 3}
    assert sorted(saved("result").values()) == [5, 7]
    calls.clear()
    # The other recording finds the same result.
    ct.set("selected_inputs", {"eeg": names[1:2]})
    assert not any(viewer.run_pipeline().values())
    assert not calls

    # All groups are compared at once, using what is saved for them.
    ct.set("selected_inputs", {"custom": ["one_a", "two"]})
    viewer.run_pipeline()
    assert calls == ["measure", "average", "apply", "compare"]
    summary = {"one_a": 6, "two": 20}
    assert list(saved("test").values()) == [[summary, {"one_a": [3], "two": [10]}]]
    assert all(name.startswith("sub-all") for name in saved("test"))
    # Names which are no BIDS labels get a hash in the file names.
    assert any(name.startswith("sub-onea") for name in saved("summary"))
    assert not any(viewer.run_pipeline().values())

    # A change is passed on from the recordings through all levels.
    calls.clear()
    ct.set_parameter("scale", 2, "measure")
    viewer.start_nodes([nodes["measure"]])
    assert sorted(saved("summary").values()) == [9, 30]
    assert calls == ["measure"] * 3 + ["average"] * 2 + ["apply"] * 3 + ["compare"]
    assert not any(viewer.run_pipeline().values())

    with pytest.raises(ExportError, match="average, compare"):
        sequence = viewer.get_node_sequence([viewer.input_node])
        _ = StandaloneCodeGenerator(ct, sequence).code

    # A node getting all routes at once still knows the subjects of the data.
    nodes = [viewer.add_function_node(name) for name in ("measure", "pool")]
    dataset.connect_to(nodes[0].input(port_name="raw"))
    for name in ("measure", "measure-1"):
        output = viewer.node(node_name=name).output(port_name="noise")
        output.connect_to(nodes[1].input(port_name="noise"))
    for node in nodes:
        node.setChecked(True)
    viewer.run_pipeline()
    assert calls[-1] == {
        "measure": {"one_a": {"01": [4, 8]}, "two": {"03": [20]}},
        "measure-1": {"one_a": {"01": [2, 4]}, "two": {"03": [10]}},
    }
