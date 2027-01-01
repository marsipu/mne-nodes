import ast
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from copy import deepcopy
from pathlib import Path

import mne
import numpy as np
import pytest
from mne_bids import BIDSPath

import mne_nodes
from mne_nodes import average_subjects, by_subject
from mne_nodes.backend.controller import Controller
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.performance import FILE_NAME, OTHER, Measurements


def test_condition_group_with_missing_members():
    from mne_nodes.backend.conditions import (
        ConditionResults,
        all_conditions,
        call_per_condition,
        condition_label,
    )
    from mne_nodes.backend.group_data import GroupData, GroupsData

    # Members without a condition are left out of it.
    grouped = [ConditionResults({"a": 1}), ConditionResults({"a": 3, "b": 2})]
    assert all_conditions(grouped) == {"a": [1, 3], "b": [2]}
    assert call_per_condition(lambda data: data, {"data": grouped}, {}) == {
        "a": [1, 3],
        "b": [2],
    }
    # The data of each condition still tells the subjects of its members.
    paths = [BIDSPath(subject=subject) for subject in ("01", "01", "02")]
    members = [*grouped, ConditionResults({"a": 6})]
    data = all_conditions(GroupData(members, paths))
    assert by_subject(data["a"]) == {"01": [1, 3], "02": [6]}
    assert average_subjects(data["a"], np.mean) == [2, 6]
    assert by_subject(data["b"]) == {"01": [2]}
    # Several groups are regrouped per condition, without those lacking it.
    data = all_conditions(GroupsData(x=GroupData(members, paths), y=[grouped[0]]))
    assert data == {"a": {"x": [1, 3, 6], "y": [1]}, "b": {"x": [2]}}
    with pytest.raises(TypeError, match="unchanged list"):
        by_subject([1, 2])
    # Plain names stay readable; others never share a file, even ignoring case.
    assert condition_label("auditory") == "Auditory"
    names = ["left", "Left", "left-right", "left_right", "leftRight", "", "Ö"]
    labels = [condition_label(name).casefold() for name in names]
    assert len(set(labels)) == len(names) and all(labels)


def test_condition_sets_follow_renamed_recordings(ct):
    """Condition sets with file names follow relabelled and removed recordings."""
    rule = {"mode": "regex", "regex": "task-rest"}
    names = {"mode": "recordings", "recordings": ["old", "removed", "kept"]}
    ct.set("conditions", [{"recordings": names}, {"recordings": rule}])
    ct.rename_recordings({"old": "new", "removed": None})
    names = {"mode": "recordings", "recordings": ["new", "kept"]}
    assert ct.get("conditions") == [{"recordings": names}, {"recordings": rule}]


def test_datatype_items(ct, monkeypatch):
    eeg_items = ct.get_datatype_items("eeg")
    assert len(eeg_items) == 1
    assert eeg_items[0].endswith("_eeg.vhdr")

    class FakeBIDSPath:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def match(self, ignore_json):
            if self.kwargs.get("suffix") == "eeg":
                return [recording]
            if self.kwargs.get("suffix") == "meg":
                return [empty_room]
            return []

    class FakeCandidate:
        def __init__(self, basename, empty_room=None):
            self.basename = basename
            self.acquisition = None
            self.empty_room = empty_room
            self.datatype = "meg" if "meg" in basename else "eeg"
            self.extension = Path(basename).suffix
            self.subject = "emptyroom" if "emptyroom" in basename else "01"
            self.task = "noise" if "emptyroom" in basename else "test"

        def find_empty_room(self):
            return self.empty_room

    empty_room = FakeCandidate("sub-emptyroom_task-noise_meg.fif")
    recording = FakeCandidate("sub-01_task-test_eeg.vhdr", empty_room)
    bids_path_calls = []

    def fake_bids_path(**kwargs):
        bids_path_calls.append(kwargs)
        return FakeBIDSPath(**kwargs)

    monkeypatch.setattr("mne_nodes.backend.controller.BIDSPath", fake_bids_path)

    assert ct.get_datatype_items("event_id") == []
    assert ct.get_datatype_items("info") == []
    assert ct.get_datatype_items("trans") == []
    assert ct.get_datatype_items("eeg") == ["sub-01_task-test_eeg.vhdr"]
    assert bids_path_calls == [{"root": ct.bids_root, "check": False, "suffix": "eeg"}]

    assert ct.get_datatype_items("emptyroom") == ["sub-emptyroom_task-noise_meg.fif"]
    assert [call["suffix"] for call in bids_path_calls[1:]] == ["meg"]

    # Additional metadata types use the same output-only handling.
    ct.non_selectable_datatypes.append("metadata")
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_datatypes", lambda root: ["eeg"]
    )
    assert ct.get_datatypes() == [
        "eeg",
        "event_id",
        "events",
        "info",
        "trans",
        "raw_er",
        "anat",
        "metadata",
        "subject",
    ]
    assert ct.get_datatype_items("metadata") == []
    assert ct.get_datatype_items("anat") == []
    assert not set(ct.non_selectable_datatypes) & ct.get_all_datatype_items().keys()


def test_conditions_per_recording(ct):
    """Condition sets give event IDs and conditions to matching recordings."""
    import numpy as np

    from mne_nodes.backend.events import events_tsv_path

    recording = next(ct.bids_root.rglob("*_eeg.vhdr")).name
    ct.set(
        "conditions",
        [
            {
                "name": "Other",
                "recordings": {"entities": {"task": ["other"]}},
                "event_id": {"a": 1},
                "conditions": {"stim": {"events": ["a"]}},
            },
            {
                "name": "Rest",
                "recordings": {"mode": "regex", "regex": "task-rest"},
                "event_id": {"stim/left": 2},
                "conditions": {
                    "stim": {"events": ["show_stimulus"]},
                    "left": {"events": ["left"]},
                },
            },
        ],
    )
    assert ct.condition_names() == ["stim", "left"]
    # The event IDs of the dataset come first.
    assert ct.event_id(recording) == {"start_experiment": 1, "show_stimulus": 2}
    conditions = ct.conditions(recording)
    assert conditions["stim"].events == ["show_stimulus"]
    # Nodes select a condition in every set defining it, or in one set only.
    ct.function_meta["select"] = {
        "parameters": {"condition": {"gui": "ConditionGui", "default": []}}
    }
    for selection, events in [
        (["stim"], [["show_stimulus"]]),
        (["Other::stim", "left"], [["left"]]),
        (["Rest::stim"], [["show_stimulus"]]),
    ]:
        ct.set_parameter("condition", selection, "select")
        selected = ct.selected_conditions(
            "select", "condition", ct.recording_path(recording)
        )
        assert [condition.events for condition in selected] == events
    # Group members pair the conditions of their sets by name.
    sets = ct.get("conditions")
    sets.append(
        {
            "name": "Audvis",
            "recordings": {"entities": {"task": ["audvis"]}},
            "conditions": {"stim": {"events": ["auditory"]}},
        }
    )
    ct.set("conditions", sets)
    audvis = ct.recording_path(next(ct.bids_root.rglob("*task-audvis_meg.fif")).name)
    group = [audvis, ct.recording_path(recording)]
    assert ct.condition_counts(group) == {"stim": 2, "left": 1}
    assert ct.without_conditions(["left"], group) == [audvis]
    ct.set_parameter("condition", ["left"], "select")
    selected = ct.selected_conditions("select", "condition", group)
    assert [condition.events for condition in selected] == [["left"]]
    ct.set_parameter("condition", ["Rest::stim"], "select")
    # Selections of a set follow its new name.
    renamed_sets = deepcopy(ct.get("conditions"))
    renamed_sets[1]["name"] = "Resting"
    ct.set_conditions(renamed_sets, {"Rest::stim": "Resting::stim"})
    assert ct.parameter("condition", "select") == ["Resting::stim"]
    # Changes of the dataset's event IDs apply to the loaded data only.
    sets = ct.get("conditions")
    sets[1]["event_id_changes"] = {"show_stimulus": {"name": "stim/show", "value": 5}}
    ct.set("conditions", sets)
    events_path = events_tsv_path(ct.recording_path(recording))
    original = events_path.read_bytes()
    raw, event_id = ct.load_raw(ct.recording_path(recording))
    assert event_id == {"start_experiment": 1, "stim/show": 5}
    assert "stim/show" in raw.annotations.description
    assert 5 in ct.load_events(raw, event_id)[:, 2]
    assert events_path.read_bytes() == original
    events_path.write_text("onset\tduration\tvalue\n0\t0\t1\n", encoding="utf-8")
    assert ct.event_id(recording) == {"stim/left": 2}
    # Recordings without events.tsv, e.g. empty-room recordings, load too.
    assert ct.load_raw(ct.recording_path(recording))[1] == {"stim/left": 2}
    events_path.unlink()
    # Conditions select trials by event tags.
    epochs = mne.EpochsArray(
        np.zeros((3, 1, 10)),
        mne.create_info(1, 100.0),
        events=np.array([[0, 0, 1], [20, 0, 2], [40, 0, 2]]),
        event_id={"start_experiment": 1, "stim/left": 2},
    )
    assert len(conditions["left"].select(epochs)) == 2


def test_codegen_conditions(ct, monkeypatch):
    """Nodes after a node selecting conditions run and save per condition.

    Later nodes selecting conditions narrow those of the nodes before.
    """
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.dataset_profile import profile_path
    from tests._test_utils import run_generated

    source = next(ct.bids_root.rglob("*_eeg.vhdr"))
    ct.set("selected_inputs", {"eeg": [source.name]})
    ct.set(
        "conditions",
        [
            {
                "conditions": {
                    "a": {"events": ["show_stimulus"]},
                    "b": {"events": ["start_experiment"]},
                }
            }
        ],
    )
    deriv_root = ct.ensure_deriv_root(False)

    def meta(inputs=None, parameters=None, outputs=None):
        return {
            "inputs": inputs or {},
            "parameters": parameters or {},
            "outputs": outputs or {},
            "class_name": None,
            "plugin": "cond_plugin",
        }

    ct.function_meta.update(
        {
            "make_evokeds": meta(
                parameters={"condition": {"gui": "ConditionGui", "default": []}},
                outputs={"evoked": {"accepted_ports": ["evoked"], "write": "save"}},
            ),
            "process": meta(
                inputs={"evoked": {"accepted_ports": ["evoked"], "read": "load"}},
                parameters={"condition": {"gui": "ConditionGui", "default": []}},
                outputs={"stc": {"accepted_ports": ["stc"]}},
            ),
            "compare": meta(
                inputs={"stc": {"accepted_ports": ["stc"], "all_conditions": True}}
            ),
            "save": meta(),
            "load": meta(),
        }
    )
    # Widgets checking conditions in place must not change the default.
    ct.parameter("condition", "make_evokeds").append("a")
    assert ct.parameter("condition", "make_evokeds") == []
    ct.set_parameter("condition", ["a", "b"], "make_evokeds")
    # Conditions and the choices of nodes are stored with the dataset.
    ct.flush()
    profile = json.loads(profile_path(ct.bids_root).read_text(encoding="utf-8"))
    choices = profile["condition_choices"]
    assert choices["make_evokeds"] == {"condition": ["a", "b"]}
    assert profile["conditions"] == ct.get("conditions")
    pipeline_file = json.loads(ct.config_path.read_text(encoding="utf-8"))
    assert "conditions" not in pipeline_file
    assert "condition" not in pipeline_file["parameters"].get("make_evokeds", {})
    # A new node doesn't take over those of a deleted one with its name.
    ct.set_parameter("condition", ["a"], "process")
    ct.forget_node("process")
    assert ct.parameter("condition", "process") == []
    calls = []

    def called(node):
        condition = mne_nodes.current_condition()
        name = None if condition is None else condition.name
        calls.append((node, mne_nodes.current_recording().subject, name))

    def process(evoked, condition):
        called("process")
        return f"{evoked}!"

    compare = Mock(side_effect=lambda **_kwargs: called("compare"))
    monkeypatch.setitem(
        ct.plugins,
        "cond_plugin",
        SimpleNamespace(
            make_evokeds=lambda condition: f"{condition.name}: {condition.events}",
            process=process,
            compare=compare,
            save=lambda path, data: Path(path).write_text(data),
            load=lambda path: Path(path).read_text(),
        ),
    )
    nodes = [
        {
            "name": "make_evokeds",
            "inputs": {},
            "outputs": {"evoked": ["process"]},
            "checked": True,
        },
        {
            "name": "process",
            "inputs": {"evoked": ["make_evokeds"]},
            "input_ports": {"evoked": ["evoked"]},
            "condition_inputs": ["evoked"],
            "outputs": {"stc": ["compare"]},
            "checked": False,
        },
        {
            "name": "compare",
            "inputs": {"stc": ["process"]},
            "input_ports": {"stc": ["stc"]},
            "condition_inputs": ["stc"],
            "outputs": {},
            "checked": False,
        },
    ]
    for node in nodes:
        node["function_meta"] = ct.function_meta[node["name"]]

    def run(sequence):
        run_generated(ct, CodeGenerator(ct, {"file": sequence}))
        return compare.call_args.kwargs["stc"]

    expected = {"a": "a: ['show_stimulus']!", "b": "b: ['start_experiment']!"}
    assert run(nodes) == expected
    # Functions can ask what they are called for, but only during the call.
    subject = calls[0][1]
    assert subject and calls == [
        ("process", subject, "a"),
        ("process", subject, "b"),
        ("compare", subject, None),
    ]
    assert mne_nodes.current_recording() is mne_nodes.current_condition() is None
    saved = sorted(deriv_root.rglob("*_desc-makeEvokeds[AB]_*"))
    assert [path.name.split("_desc-makeEvokeds")[1][0] for path in saved] == [
        "A",
        "A",
        "B",
        "B",
    ]
    sidecars = [path for path in saved if path.suffix == ".json"]
    assert {
        json.loads(path.read_text())["MNENodes"]["Condition"] for path in sidecars
    } == {"a", "b"}
    # Started from a later node, the data per condition is read again.
    assert run(nodes[1:]) == expected
    ct.set_parameter("condition", ["b"], "process")
    assert run(nodes) == {"b": expected["b"]}
    ct.set_parameter("condition", ["a"], "make_evokeds")
    run(nodes)
    assert run(nodes[1:]) == {}
    ct.set_parameter("condition", [], "process")
    assert run(nodes[1:]) == {"a": expected["a"]}

    # Converging routes run once per route and are saved per route and
    # condition. An input combining routes and conditions gets all of them.
    ct.set_parameter("condition", ["a"], "make_evokeds")
    ct.set_parameter("condition", ["b"], "make_evokeds-1")
    ct.function_meta["process"]["outputs"]["stc"]["write"] = "save"
    ct.function_meta["compare"]["inputs"]["stc"].update(read="load", all_routes=True)
    routes = [
        nodes[0],
        {**nodes[0], "name": "make_evokeds-1"},
        {
            **nodes[1],
            "inputs": {"evoked": ["make_evokeds", "make_evokeds-1"]},
            "input_ports": {"evoked": ["evoked", "evoked"]},
            "checked": True,
        },
        nodes[2],
    ]
    assert run(routes) == expected
    saved = [path.name for path in deriv_root.rglob("*_desc-process*.json")]
    assert {name.split("desc-")[1].split("_")[0] for name in saved} == {
        "process",
        "processMakeEvokeds1B",
        "processMakeEvokedsA",
    }
    # Started from a later node, the data per route is read again.
    assert run(routes[-1:]) == expected
    ct.set_parameter("condition", ["a", "b"], "make_evokeds-1")
    assert run(routes) == {
        "make_evokeds/a": expected["a"],
        "make_evokeds-1/a": expected["a"],
        "make_evokeds-1/b": expected["b"],
    }

    # Selections follow renamed conditions and drop removed ones.
    ct.set_parameter("condition", ["b"], "process")
    ct.set_conditions([{"conditions": {"c": {"events": ["x"]}}}], {"a": "c"})
    assert ct.parameter("condition", "make_evokeds") == ["c"]
    assert ct.parameter("condition", "process") == []


def test_provenance_io_configuration_and_source_estimate_artifacts(tmp_path):
    import numpy as np

    from mne_nodes.backend.provenance import (
        Provenance,
        inspect_parameter_history,
        parameter_conflicts,
        sidecar_path,
    )

    provenance = Provenance("sub-01", [], None, None)
    provenance.compute(
        ["result"], "process", {"window": np.array([1, 2]), "folder": tmp_path}, []
    )

    json_path = tmp_path / "result.json"
    json_path.write_text('{"result": true}', encoding="utf-8")
    configuration = ("plugin.write", {"scale": np.array([1, 2])})
    provenance.write_sidecar(
        "result", json_path, "write", {}, configuration=configuration
    )
    report = inspect_parameter_history(
        json_path,
        [
            {
                "Item": "sub-01",
                "Node": "process",
                "Context": {
                    "Parameters": {
                        "window": np.array([2, 3]),
                        "folder": tmp_path / "new",
                    }
                },
            }
        ],
        item="sub-01",
        node="process",
    )
    assert {
        conflict.setting: (conflict.saved, conflict.current)
        for conflict in parameter_conflicts([report])
    } == {
        "Parameter: folder": (str(tmp_path), str(tmp_path / "new")),
        "Parameter: window": ("[1 2]", "[2 3]"),
    }
    assert json_path.read_text(encoding="utf-8") == '{"result": true}'
    assert sidecar_path(json_path) != json_path
    assert not provenance.needs_saving(
        "result", json_path, False, configuration=configuration
    )
    assert provenance.needs_saving(
        "result",
        json_path,
        False,
        configuration=("plugin.write", {"scale": np.array([2, 3])}),
    )
    saved_path = tmp_path / "saved.txt"
    writes = []

    def write():
        writes.append(True)
        saved_path.write_text("data", encoding="utf-8")

    def save(force=False):
        provenance.save(
            "result",
            saved_path,
            "data",
            "plugin.write",
            {},
            write,
            "process",
            dict,
            force=force,
        )

    save()
    save()
    assert len(writes) == 1
    save(force=True)
    assert len(writes) == 2
    provenance.load("loaded", json_path, "plugin.read", {"proj": False})
    first_read_fingerprint = provenance["loaded"][0]
    provenance.load("loaded", json_path, "plugin.read", {"proj": True})
    assert provenance["loaded"][0] != first_read_fingerprint

    source_estimate = mne.SourceEstimate(
        np.ones((5, 2)),
        vertices=[np.array([0, 1]), np.array([0, 1, 2])],
        tmin=0,
        tstep=0.1,
        subject="sample",
    )
    source_path = tmp_path / "source.stc"
    artifacts = provenance.artifact_paths(
        source_estimate, source_path, "SourceEstimate.save", {}
    )
    source_estimate.save(source_path, overwrite=True)
    assert all(path.is_file() for path in artifacts)
    provenance.compute(["source"], "process", {}, [])
    provenance.write_sidecar("source", source_path, "write", {}, artifacts=artifacts)
    assert not provenance.needs_saving(
        "source", source_path, False, artifacts=artifacts
    )
    assert (
        inspect_parameter_history(
            source_path, provenance.histories["source"], item="sub-01", node="process"
        ).state
        == "current"
    )
    artifacts[0].unlink()
    assert (
        inspect_parameter_history(
            source_path, provenance.histories["source"], item="sub-01", node="process"
        ).state
        == "missing"
    )

    sidecar = json.loads(sidecar_path(json_path).read_text(encoding="utf-8"))
    sidecar["MNENodes"]["Artifacts"] = []
    sidecar_path(json_path).write_text(json.dumps(sidecar), encoding="utf-8")
    assert provenance.needs_saving("result", json_path, True, artifacts=[json_path])

    condition_base = tmp_path / "conditional-ave.fif"
    first_condition = tmp_path / "legacy-ave.fif"
    first_condition.touch()
    sidecar_path(first_condition).write_text(
        json.dumps({"MNENodes": {}}), encoding="utf-8"
    )
    sidecar_path(condition_base).write_text(
        json.dumps(
            {
                "MNENodes": {
                    "Conditions": {
                        "legacy": first_condition.name,
                        "missing": "missing-ave.fif",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    report = inspect_parameter_history(
        condition_base, [], item="sub-01", node="process", per_condition=True
    )
    assert report.state == "missing"
    assert report.exists


@pytest.mark.parametrize("same_name", [False, True])
def test_group_run_plan_preserves_scope_and_rejects_path_collisions(
    tmp_path, monkeypatch, same_name
):
    from types import SimpleNamespace

    from mne_bids import BIDSPath

    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.selection_analysis import HistoryNode, plan_run

    recording = BIDSPath(
        root=tmp_path,
        subject="01",
        session="01",
        task="rest",
        datatype="eeg",
        suffix="eeg",
        extension=".vhdr",
    )
    selected = {"subject": ["same"], "session": ["same" if same_name else "other"]}
    groups = {
        "subject": {"same": [recording]},
        "session": {
            "same": [recording],
            "other": [recording.copy().update(session="02")],
        },
    }
    config = {"selected_inputs": selected, "allow_mixed_parameters": False}
    controller = SimpleNamespace(
        get=config.__getitem__,
        scopes={"subject", "session"},
        raw_types={"eeg"},
        selected_recordings=lambda: [recording],
        deriv_root=tmp_path / "derivatives",
        bids_root=tmp_path,
        get_group_by=lambda scope: groups[scope],
        processing_context=lambda *args: {},
        execution_inputs=lambda: selected,
    )
    monkeypatch.setattr(
        CodeGenerator,
        "resolve_write",
        staticmethod(lambda *args: (object(), {"suffix": "ave", "extension": ".fif"})),
    )
    node = HistoryNode(
        name="writer",
        description={"input_ports": {}, "inputs": {}, "outputs": {}},
        target="group",
        ancestors=[],
        outputs=["result"],
        per_condition=False,
        inspect_output=True,
    )

    if same_name:
        with pytest.raises(ValueError, match="same output path"):
            plan_run(controller, [node])
        return

    plan = plan_run(controller, [node])
    assert set(plan.runs["writer"]) == {("subject", "same"), ("session", "other")}
    assert set(plan.writes["writer"]) == {("subject", "same"), ("session", "other")}

    generator = object.__new__(CodeGenerator)
    generator.ct = controller
    generator.node_sequence = {
        "group": [
            {
                "name": "writer",
                "run_items": plan.runs["writer"],
                "save_outputs_by_item": plan.writes["writer"],
            }
        ]
    }
    batches = [batch for _, *batch in generator._execution_batches()]
    assert {
        (
            tuple((scope, tuple(items)) for scope, items in planned_inputs.items()),
            tuple(nodes[0]["save_outputs"]),
        )
        for _, nodes, planned_inputs in batches
    } == {
        ((("subject", ("same",)),), ("result",)),
        ((("session", ("other",)),), ("result",)),
    }


def test_recording_parameter_policy_and_saved_history(ct, qtbot, monkeypatch):
    """Mixed histories stay truthful; enforcement reconciles selected inputs only."""
    from types import SimpleNamespace

    from qtpy.QtCore import QObject, QProcess, Signal

    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.provenance import sidecar_path
    from mne_nodes.gui.node.node_viewer import NodeViewer
    from tests._test_utils import run_generated

    class Process(QObject):
        allFinished = Signal(int, QProcess.ExitStatus)

    ct.settings.set("keep_plots_open", False)
    ct.ensure_deriv_root(False)
    assert not ct.get("allow_mixed_parameters")
    first = ct.recording_path(ct.get_datatype_items("eeg")[0])
    recordings = [first]
    # tiny_bids has a MEG recording of sub-02
    for subject in ("03", "04"):
        recording = first.copy().update(subject=subject)
        recording.directory.mkdir(parents=True, exist_ok=True)
        recording.fpath.touch()
        recordings.append(recording)

    def meta(inputs=None, parameters=None, outputs=None):
        return {
            "inputs": inputs or {},
            "parameters": parameters or {},
            "outputs": outputs or {},
            "class_name": None,
            "plugin": "history_plugin",
            "target": "file",
        }

    port = {
        "accepted_ports": ["epochs"],
        "suffix": "epo",
        "extension": ".txt",
        "read": "history_read",
        "write": "history_write",
    }
    ct.function_meta.update(
        {
            "history_source": meta(
                inputs={"raw": {"accepted_ports": ["raw"]}},
                parameters={"scale": {"gui": "IntGui", "default": 1}},
                outputs={"epochs": port},
            ),
            "history_step": meta(
                inputs={"epochs": port},
                parameters={"gain": {"gui": "IntGui", "default": 0}},
                outputs={
                    "evoked": {**port, "accepted_ports": ["evoked"], "suffix": "ave"}
                },
            ),
            "history_group": {
                **meta(
                    inputs={
                        "evoked": {
                            **port,
                            "accepted_ports": ["evoked"],
                            "suffix": "ave",
                        }
                    },
                    outputs={
                        "summary": {
                            **port,
                            "accepted_ports": ["summary"],
                            "suffix": "summary",
                        }
                    },
                ),
                "target": "group",
            },
            "history_read": meta(),
            "history_write": meta(),
        }
    )
    source_calls = []

    def history_source(raw, scale):
        source_calls.append(raw)
        return scale

    ct.plugins["history_plugin"] = SimpleNamespace(
        history_source=history_source,
        history_step=lambda epochs, gain: epochs + gain,
        history_group=lambda evoked: sum(evoked),
        history_read=lambda path: int(Path(path).read_text()),
        history_write=lambda path, value: Path(path).write_text(str(value)),
    )
    monkeypatch.setattr(ct, "load_raw", lambda path: (path.basename, {}))
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    input_node = viewer.add_input_node()
    source = viewer.add_function_node("history_source")
    step = viewer.add_function_node("history_step")
    input_node.output(port_name="eeg").connect_to(source.input(port_name="raw"))
    source.output(port_name="epochs").connect_to(step.input(port_name="epochs"))
    source.setChecked(True)
    step.setChecked(True)
    processes = []
    notebook_mode = False

    def execute(sequence, _input_node=None):
        run_generated(ct, CodeGenerator(ct, sequence), notebook=notebook_mode)
        process = Process()
        processes.append(process)
        return process

    def finish():
        processes[-1].allFinished.emit(0, QProcess.ExitStatus.NormalExit)

    def output(recording, suffix, node=None):
        node = node or {"epo": "historySource", "ave": "historyStep"}[suffix]
        return (
            recording.copy()
            .update(
                root=ct.deriv_root,
                suffix=suffix,
                description=node,
                extension=".txt",
                check=False,
            )
            .fpath
        )

    monkeypatch.setattr(viewer, "run_sequence", execute)
    for recording, scale in zip(recordings, (1, 2, 7)):
        ct.set("selected_inputs", {"eeg": [recording.basename]})
        source.parameter_guis["scale"].value = scale
        viewer.start_nodes([input_node])
        finish()
    untouched = output(recordings[2], "ave")
    untouched_bytes = (untouched.read_bytes(), sidecar_path(untouched).read_bytes())

    ct.set_parameter("scale", 1, source.name)
    ct.set(
        "selected_inputs", {"eeg": [recording.basename for recording in recordings[:2]]}
    )
    assert any(report.state == "different" for report in viewer.parameter_history())
    assert source in viewer.changed_nodes()
    ct.set("allow_mixed_parameters", True)
    ct.flush()
    ct.load()
    assert ct.get("allow_mixed_parameters")
    assert not viewer.changed_nodes()

    step.parameter_guis["gain"].value = 1
    plan = viewer.run_plan()
    assert (plan.updated, plan.created, plan.skipped) == (2, 0, 2)
    # The time of a run is only known if all of its nodes were measured.
    assert plan.n_recordings == 2 and plan.seconds is None
    plugin = ct.get_plugin_from_function("history_step")
    measured = {"parameters": "", "seconds": 10}
    measurements = Measurements(Path(ct.settings.settings_path).with_name(FILE_NAME))
    measurements.add([{**measured, "function": f"{plugin}.history_step"}])
    assert viewer.run_plan().seconds is None
    measurements.add([{**measured, "function": OTHER}])
    assert viewer.run_plan().seconds > 0
    sequence = viewer.run_pipeline()
    assert [node["name"] for node in sequence["file"]] == ["history_step"]
    finish()
    assert [output(recording, "ave").read_text() for recording in recordings[:2]] == [
        "2",
        "3",
    ]
    second_history = json.loads(sidecar_path(output(recordings[1], "ave")).read_text())
    entries = second_history["MNENodes"]["ProcessingHistory"]
    assert (
        next(entry for entry in entries if entry["Node"] == source.name)["Context"][
            "Parameters"
        ]["scale"]
        == 2
    )
    assert any(report.state == "different" for report in viewer.parameter_history())

    conflicts = viewer.parameter_conflicts()
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert (conflict.item, conflict.node, conflict.setting) == (
        recordings[1].basename,
        source.name,
        "Parameter: scale",
    )
    assert (conflict.saved, conflict.current) == ("2", "1")
    assert conflict.affected_nodes == [source.name, step.name]

    started = len(processes)
    viewer.set_parameter_policy(False)
    assert len(processes) == started
    selected = [recording.basename for recording in ct.selected_recordings()]
    # Other recordings of tiny_bids lack the history and are selected too
    assert recordings[0].basename not in selected
    assert all(recording.basename in selected for recording in recordings[1:])
    # Apply may narrow the automatic dataset-wide selection without touching others.
    ct.set("custom_groups", {"all": [recording.basename for recording in recordings]})
    ct.set("selected_inputs", {"custom": ["all"]})
    sequence = viewer.apply_parameters(recordings[:2])
    assert not ct.get("selected_inputs").get("custom")
    assert [node["name"] for node in sequence["file"]] == [
        "history_source",
        "history_step",
    ]
    finish()
    assert [output(recording, "ave").read_text() for recording in recordings[:2]] == [
        "2",
        "2",
    ]
    assert all(report.state == "current" for report in viewer.parameter_history())
    assert not viewer.changed_nodes()
    assert (
        untouched.read_bytes(),
        sidecar_path(untouched).read_bytes(),
    ) == untouched_bytes

    # Legacy checkpoints cannot bypass enforcement when starting a later node.
    legacy = sidecar_path(output(recordings[1], "epo"))
    fields = json.loads(legacy.read_text())
    del fields["MNENodes"]["ProcessingHistory"]
    legacy.write_text(json.dumps(fields))
    assert any(report.state == "unknown" for report in viewer.parameter_history())
    assert any(conflict.saved == "Unknown" for conflict in viewer.parameter_conflicts())
    sequence = viewer.start_nodes([step])
    assert [node["name"] for node in sequence["file"]] == [
        "history_source",
        "history_step",
    ]
    finish()
    assert all(report.state == "current" for report in viewer.parameter_history())

    # A selected group enforces its member recordings, not the rest of the dataset.
    group = viewer.add_function_node("history_group")
    step.output(port_name="evoked").connect_to(group.input(port_name="evoked"))
    group.setChecked(True)
    ct.set(
        "custom_groups",
        {"cohort": [recording.basename for recording in recordings[:2]]},
    )
    ct.set("selected_inputs", {"custom": ["cohort"]})
    ct.set_parameter("scale", 3, source.name)
    sequence = viewer.start_nodes([group])
    assert [node["name"] for node in sequence["file"]] == [
        "history_source",
        "history_step",
    ]
    assert [node["name"] for node in sequence["group"]] == ["history_group"]
    finish()
    summary = (
        recordings[0]
        .copy()
        .update(
            root=ct.deriv_root,
            subject="cohort",
            suffix="summary",
            description="historyGroup",
            extension=".txt",
            check=False,
        )
        .fpath
    )
    assert summary.read_text() == "8"
    assert all(report.state == "current" for report in viewer.parameter_history())
    assert (
        untouched.read_bytes(),
        sidecar_path(untouched).read_bytes(),
    ) == untouched_bytes

    # One smart run updates stale recordings, creates missing outputs and leaves
    # current outputs byte-for-byte unchanged, rather than rerunning the union.
    ct.set("selected_inputs", {"eeg": [recordings[0].basename]})
    ct.set_parameter("scale", 4, source.name)
    viewer.start_nodes([input_node])
    finish()
    ct.set_parameter("scale", 3, source.name)
    ct.set(
        "selected_inputs", {"eeg": [recording.basename for recording in recordings[:2]]}
    )
    missing = output(recordings[1], "ave")
    missing.unlink()
    sidecar_path(missing).unlink()
    unchanged = output(recordings[1], "epo")
    unchanged_bytes = (unchanged.read_bytes(), sidecar_path(unchanged).read_bytes())
    plan = viewer.run_plan()
    assert (plan.updated, plan.created, plan.skipped) == (2, 1, 1)
    assert plan.runs[source.name] == [recordings[0].basename]
    source_calls.clear()
    sequence = viewer.run_pipeline()
    assert sequence["file"][0]["run_items"] == [recordings[0].basename]
    finish()
    assert source_calls == [recordings[0].basename]
    assert [output(recording, "ave").read_text() for recording in recordings[:2]] == [
        "4",
        "4",
    ]
    assert (
        unchanged.read_bytes(),
        sidecar_path(unchanged).read_bytes(),
    ) == unchanged_bytes
    # A result saved before outputs were named by their node is reused, and
    # renamed by the run.
    legacy = unchanged.with_name(unchanged.name.replace("_desc-historySource", ""))
    unchanged.rename(legacy)
    fields = json.loads(sidecar_path(unchanged).read_text())
    fields["MNENodes"]["Artifacts"] = [legacy.name]
    sidecar_path(legacy).write_text(json.dumps(fields))
    sidecar_path(unchanged).unlink()
    plan = viewer.run_plan()
    assert (plan.updated, plan.created, plan.skipped) == (0, 0, 4)
    started = len(processes)
    assert not any(viewer.run_pipeline().values())
    assert len(processes) == started
    assert not legacy.exists()
    assert (
        unchanged.read_bytes(),
        sidecar_path(unchanged).read_bytes(),
    ) == unchanged_bytes
    assert source_calls == [recordings[0].basename]

    # Forced writes also invalidate dependent group results. Notebook execution
    # observes the same per-item plan as generated scripts.
    ct.set("selected_inputs", {"custom": ["cohort"]})
    for button in source.overwrite_buttons.values():
        button.setChecked(True)
    plan = viewer.run_plan()
    assert (plan.updated, plan.created, plan.skipped) == (5, 0, 0)
    notebook_mode = True
    viewer.run_pipeline()
    finish()
    for button in source.overwrite_buttons.values():
        button.setChecked(False)
    assert summary.read_text() == "8"
    plan = viewer.run_plan()
    assert (plan.updated, plan.created, plan.skipped) == (0, 0, 5)

    # Unsaved dependencies must still execute, without writing their old outputs.
    ct.set(
        "selected_inputs", {"eeg": [recording.basename for recording in recordings[:2]]}
    )
    saved_sources = {
        path: (path.read_bytes(), sidecar_path(path).read_bytes())
        for recording in recordings[:2]
        for path in [output(recording, "epo")]
    }
    source.setChecked(False)
    step.parameter_guis["gain"].value = 2
    plan = viewer.run_plan()
    assert (plan.updated, plan.created, plan.skipped) == (2, 0, 0)
    assert set(plan.runs[source.name]) == {
        recording.basename for recording in recordings[:2]
    }
    viewer.run_pipeline()
    finish()
    assert [output(recording, "ave").read_text() for recording in recordings[:2]] == [
        "5",
        "5",
    ]
    assert all(
        (path.read_bytes(), sidecar_path(path).read_bytes()) == contents
        for path, contents in saved_sources.items()
    )
    assert (
        untouched.read_bytes(),
        sidecar_path(untouched).read_bytes(),
    ) == untouched_bytes

    # Nodes saving the same suffix keep separate derivatives, so a later node
    # does not overwrite the result an earlier one reuses.
    ct.set("selected_inputs", {"eeg": [recording.basename for recording in recordings]})
    source.setChecked(True)
    ct.function_meta["history_step"]["outputs"]["evoked"]["suffix"] = "epo"
    step.parameter_guis["gain"].value = 3
    viewer.run_pipeline()
    finish()
    assert not viewer.parameter_conflicts()
    plan = viewer.run_plan()
    assert (plan.updated, plan.created, plan.skipped) == (0, 0, 6)
    source_calls.clear()
    step.parameter_guis["gain"].value = 4
    viewer.run_pipeline()
    finish()
    assert source_calls == []
    assert [
        output(recording, "epo", "historyStep").read_text() for recording in recordings
    ] == ["7", "7", "7"]
    assert not viewer.parameter_conflicts()
    started = len(processes)
    assert not any(viewer.run_pipeline().values())
    assert len(processes) == started
    # A report of several nodes loads each of their saved results.
    ct.function_meta["html_report"]["inputs"]["contents"].update(
        {key: port[key] for key in ("read", "suffix", "extension")}
    )
    report = viewer.add_function_node("html_report")
    for node, name in ((source, "epochs"), (step, "evoked")):
        node.output(port_name=name).connect_to(report.input(port_name="contents"))
    assert set(viewer.run_plan().runs) == {"html_report"}
    code = CodeGenerator(ct, viewer.run_pipeline()).code
    assert "'contents', 'history_source:epochs')" in code
    assert "'contents', 'history_step:evoked')" in code
    selected = {report}
    assert viewer._include_required_dependencies(selected) == []
    viewer.remove_node(report)

    ct.set("allow_mixed_parameters", True)
    ct.flush()
    source_calls.clear()
    step.parameter_guis["gain"].value = 5
    sequence = viewer.update_changed_nodes()
    assert [node["name"] for node in sequence["file"]] == ["history_step"]
    finish()
    assert source_calls == []
    assert [
        output(recording, "epo", "historyStep").read_text() for recording in recordings
    ] == ["8", "8", "8"]


def test_changed_anatomy_updates_results(ct, qtbot, monkeypatch):
    """Saved results are updated for another brain or if theirs is unknown."""
    from types import SimpleNamespace

    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.provenance import sidecar_path
    from mne_nodes.gui.node.node_viewer import NodeViewer
    from tests._test_utils import run_generated

    def meta(inputs=None, outputs=None):
        return {
            "inputs": inputs or {},
            "parameters": {},
            "outputs": outputs or {},
            "class_name": None,
            "plugin": "anatomy_plugin",
            "target": "file",
        }

    port = {
        "accepted_ports": ["model"],
        "suffix": "model",
        "extension": ".txt",
        "read": "anatomy_read",
        "write": "anatomy_write",
    }
    ct.function_meta.update(
        {
            "anatomy_model": meta(
                {"subject": {"accepted_ports": ["subject"]}}, {"model": port}
            ),
            "anatomy_read": meta(),
            "anatomy_write": meta(),
        }
    )
    ct.plugins["anatomy_plugin"] = SimpleNamespace(
        anatomy_model=lambda subject: subject,
        anatomy_read=lambda path: Path(path).read_text(),
        anatomy_write=lambda path, value: Path(path).write_text(value),
    )
    for name in ("fsaverage", "other"):
        for part in ("mri", "surf", "label"):
            (ct.ensure_subjects_dir(False) / name / part).mkdir(parents=True)
    ct.settings.set("keep_plots_open", False)
    root = ct.ensure_deriv_root(False)
    recording = ct.get_datatype_items("eeg")[0]
    ct.set("selected_inputs", {"eeg": [recording]})
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    node = viewer.add_function_node("anatomy_model")
    viewer.add_input_node().output(port_name="subject").connect_to(
        node.input(port_name="subject")
    )
    node.setChecked(True)
    monkeypatch.setattr(
        viewer,
        "run_sequence",
        lambda sequence, _input_node: run_generated(ct, CodeGenerator(ct, sequence)),
    )

    def run_and_check(brain):
        plan = viewer.run_plan()
        assert plan.updated + plan.created == 1
        viewer.run_pipeline()
        (result,) = root.rglob("*_model.txt")
        assert result.read_text() == brain
        assert viewer.run_plan().skipped == 1
        return sidecar_path(result)

    ct.assign_subject([recording], "fsaverage")
    run_and_check("fsaverage")
    # The input node shows that the result is outdated.
    label = viewer.input_node.input_widget.status_labels["updated"]
    viewer.cancel_pending_refresh()
    viewer.input_node.update_run_controls()
    assert label.text() == "0"
    ct.assign_subject([recording], "other")
    qtbot.waitUntil(lambda: label.text() == "1")
    sidecar = run_and_check("other")
    # Results of earlier versions do not tell which brain they used.
    fields = json.loads(sidecar.read_text())
    del fields["MNENodes"]["ProcessingHistory"][0]["Context"]["Subjects"]
    sidecar.write_text(json.dumps(fields))
    run_and_check("other")


@pytest.mark.parametrize("converged", [False, True])
def test_codegen_branch_data_flow(ct, qtbot, monkeypatch, converged):
    """Branches stay isolated; converging outputs are routes run one by one."""
    from types import SimpleNamespace

    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.pipeline_utils import open_plot_windows
    from mne_nodes.gui.node.node_viewer import NodeViewer
    from tests._test_utils import run_generated

    ct.settings.set("keep_plots_open", False)

    def meta(outputs):
        return {
            "inputs": {"raw": {"accepted_ports": ["raw"]}},
            "outputs": outputs,
            "parameters": {},
            "class_name": None,
            "plugin": "branch_plugin",
            "target": "file",
        }

    for name in ("branch_first", "branch_second"):
        ct.function_meta[name] = meta({"raw": {"accepted_ports": ["raw"]}})
    ct.function_meta["branch_first"]["inputs"] = {
        "inst": {"accepted_ports": ["raw", "epochs", "eeg"]}
    }
    ct.function_meta["branch_sink"] = meta({"epochs": {"accepted_ports": ["epochs"]}})
    results = []
    originals = []

    def first(inst):
        inst.append("first")
        return inst

    def second(raw):
        return [*raw, "second"]

    def sink(raw):
        results.append(dict(raw) if isinstance(raw, dict) else list(raw))
        return raw

    def load(_path):
        raw = ["dataset"]
        originals.append(raw)
        return raw, {}

    ct.plugins["branch_plugin"] = SimpleNamespace(
        branch_first=first, branch_second=second, branch_sink=sink
    )
    monkeypatch.setattr(ct, "load_raw", load)
    ct.set("selected_inputs", {"eeg": [ct.get_datatype_items("eeg")[0]]})
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    source = viewer.input_node.output(port_name="eeg")
    first_node = viewer.add_function_node("branch_first")
    second_node = viewer.add_function_node("branch_second")
    first_sink = viewer.add_function_node("branch_sink")
    second_sink = first_sink if converged else viewer.add_function_node("branch_sink")
    first_node.xy_pos = [300, -500]
    second_node.xy_pos = [300, 500]
    # Connect in the opposite order to the requested canvas order.
    for node, target in ((second_node, second_sink), (first_node, first_sink)):
        source.connect_to(node.inputs[0])
        node.output(port_name="raw").connect_to(target.input(port_name="raw"))

    def execute(*, notebook=False):
        results.clear()
        generator = CodeGenerator(ct, viewer.get_node_sequence([viewer.input_node]))
        namespace = run_generated(ct, generator, notebook=notebook)
        return namespace["recording"].provenance

    provenance = execute()
    assert originals == [["dataset"]]
    if converged:
        # The sink runs once per route, from top to bottom on the canvas.
        routes = [first_node.name, second_node.name]
        assert viewer.node_routes()[0][first_sink] == routes
        assert results == [["dataset", "first"], ["dataset", "second"]]
        for route in routes:
            history = provenance.histories[f"{first_sink.name}:epochs@{route}"]
            assert {entry["Node"] for entry in history} == {route, first_sink.name}
        execute(notebook=True)
        assert results == [["dataset", "first"], ["dataset", "second"]]
        viewer._mark_sequence_clean(
            {
                node: viewer._dirty_revisions.get(node, 0)
                for node in (first_node, second_node, first_sink)
            }
        )
        ct.set("allow_mixed_parameters", True)
        second_node.xy_pos = [300, -1000]
        execute()
        assert results == [["dataset", "second"], ["dataset", "first"]]
        assert not viewer.changed_nodes()
        # An input combining routes gets them at once.
        ct.function_meta["branch_sink"]["inputs"]["raw"]["all_routes"] = True
        assert viewer.node_routes()[2][first_sink] == routes[::-1]
        provenance = execute()
        assert results == [
            {
                second_node.name: ["dataset", "second"],
                first_node.name: ["dataset", "first"],
            }
        ]
        history = provenance.histories[f"{first_sink.name}:epochs"]
        assert {entry["Node"] for entry in history} == {*routes, first_sink.name}
        ct.function_meta["branch_sink"]["inputs"]["raw"].pop("all_routes")

        # Converging outputs need the same data type and the inputs of a node
        # the same routes.
        warnings = []
        monkeypatch.setattr(
            "mne_nodes.gui.node.node_viewer.raise_user_attention",
            lambda message, **kwargs: warnings.append(message),
        )
        ct.function_meta["branch_convert"] = {
            **ct.function_meta["branch_first"],
            "outputs": {"epochs": {"accepted_ports": ["epochs"]}},
        }
        converter = viewer.add_function_node("branch_convert")
        source.connect_to(converter.input(port_name="inst"))
        epochs = converter.output(port_name="epochs")
        collector = viewer.add_function_node("branch_first")
        inst = collector.input(port_name="inst")
        assert viewer._validate_execution_connection(epochs, inst, epochs)
        epochs.connect_to(inst)
        raw = second_node.output(port_name="raw")
        assert not viewer._validate_execution_connection(raw, inst, raw)
        added = viewer.add_function_node(
            "branch_second", connected={"inst": {"type": "out", "port_to": inst}}
        )
        assert inst.connected_ports == [epochs]
        viewer.remove_node(added, force=True)
        ct.function_meta["branch_pair"] = {
            **ct.function_meta["branch_second"],
            "inputs": {
                "raw": {"accepted_ports": ["raw"]},
                "other": {"accepted_ports": ["raw", "epochs"]},
            },
        }
        pair = viewer.add_function_node("branch_pair")
        for output in (raw, first_node.output(port_name="raw")):
            output.connect_to(pair.input(port_name="raw"))
        sink_output = first_sink.output(port_name="epochs")
        other = pair.input(port_name="other")
        assert viewer._validate_execution_connection(sink_output, other, sink_output)
        # Data without routes is used by each route.
        epochs.connect_to(other)
        assert not viewer._validate_execution_connection(
            sink_output, other, sink_output
        )
        assert len(warnings) == 3
        assert "same data type" in warnings[0]
        assert "different routes" in warnings[2]

        # Older pipelines ran converging transforms one after another.
        for node in (converter, collector, pair):
            viewer.remove_node(node, force=True)
        graph = viewer.to_dict()
        graph.pop("converging")
        viewer.from_dict(graph)
        # Widgets of removed nodes are no windows, which runs would wait for.
        assert not open_plot_windows()
        execute()
        assert results == [["dataset", "second", "first"]]
    else:
        assert sorted(results) == [["dataset", "first"], ["dataset", "second"]]
        # Data before and after a node can be routes, too.
        source.disconnect_from(second_node.input(port_name="raw"))
        first_node.output(port_name="raw").connect_to(
            second_node.input(port_name="raw")
        )
        second_node.output(port_name="raw").connect_to(
            first_sink.input(port_name="raw")
        )
        execute()
        assert sorted(results) == [
            ["dataset", "first"],
            ["dataset", "first", "second"],
            ["dataset", "first", "second"],
        ]
        # Two outputs of one node converging are two routes.
        ct.function_meta["branch_split"] = meta(
            {"raw": {"accepted_ports": ["raw"]}, "eeg": {"accepted_ports": ["eeg"]}}
        )
        ct.plugins["branch_plugin"].branch_split = lambda raw: (
            [*raw, "raw"],
            [*raw, "eeg"],
        )
        split = viewer.add_function_node("branch_split")
        split_sink = viewer.add_function_node("branch_sink")
        source.connect_to(split.input(port_name="raw"))
        for port in ("raw", "eeg"):
            split.output(port_name=port).connect_to(split_sink.input(port_name="raw"))
        routes = viewer.node_routes()[0][split_sink]
        assert sorted(routes) == [f"{split.name}/eeg", f"{split.name}/raw"]
        execute()
        assert ["dataset", "raw"] in results
        assert ["dataset", "eeg"] in results
    assert all(raw == ["dataset"] for raw in originals)


@pytest.mark.parametrize("grouped", [False, True])
def test_load_recording_metadata(ct, grouped):
    """Load info, shared transformations and MRI associations for selected data."""
    import mne
    from mne_bids import get_bids_path_from_fname

    from mne_nodes.backend.coregistration import trans_path

    path = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    items = [path] if grouped else path
    raw, _ = ct.load_raw(items)
    info = ct.load_info(items)
    if grouped:
        raw, info = raw[0], info[0]
    assert info["ch_names"] == raw.info["ch_names"]
    assert info["sfreq"] == raw.info["sfreq"]
    assert info["dig"] == raw.info["dig"]

    root = ct.ensure_deriv_root(False)
    with pytest.raises(FileNotFoundError, match="No transformation"):
        ct.load_trans(items)
    with pytest.raises(FileNotFoundError, match="No matching FreeSurfer"):
        ct.load_recording_subject(items)
    subject, other_subject = "individual-mri", "other-mri"
    for name in (subject, other_subject):
        for folder in ("mri", "surf", "label"):
            (ct.ensure_subjects_dir(False) / name / folder).mkdir(parents=True)
    ct.set("coreg_subjects", {path.basename: subject})
    assert ct.load_recording_subject(items) == ([subject] if grouped else subject)
    if grouped:
        # Recordings of a group keep their individual anatomies.
        other = get_bids_path_from_fname(next(ct.bids_root.rglob("*audvis_meg.fif")))
        ct.set("coreg_subjects", {path.basename: subject, other.basename: "other-mri"})
        assert ct.load_recording_subject([path, other]) == [subject, other_subject]
        ct.set("selected_inputs", {"custom": ["mixed"]})
        ct.set("custom_groups", {"mixed": [path.basename, other.basename]})
        assert "subject" not in ct.input_output_availability()
    destination = trans_path(path.copy().update(task=None, run=None), root)
    destination.parent.mkdir(parents=True)
    mne.write_trans(destination, mne.transforms.Transform("head", "mri"))
    trans = ct.load_trans(items)
    if grouped:
        trans = trans[0]
    assert isinstance(trans, mne.transforms.Transform)
    assert trans["from"] == mne.io.constants.FIFF.FIFFV_COORD_HEAD
    assert trans["to"] == mne.io.constants.FIFF.FIFFV_COORD_MRI


def test_recording_anat_resolution_and_codegen_cache(ct, monkeypatch):
    """Use one matched T1w per recording and reuse anat-only work per subject."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mne_bids import get_bids_path_from_fname

    from mne_nodes.backend.code_generation import CodeGenerator
    from tests._test_utils import run_generated

    recording = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    second = recording.copy().update(task="other", run="99")
    second.fpath.touch()
    subject_anat = recording.copy().update(
        datatype="anat",
        session=None,
        task=None,
        run=None,
        suffix="T1w",
        extension=".nii.gz",
    )
    subject_anat.directory.mkdir(parents=True, exist_ok=True)
    subject_anat.fpath.touch()
    if recording.session is not None:
        recording_anat = subject_anat.copy().update(session=recording.session)
        recording_anat.directory.mkdir(parents=True, exist_ok=True)
        recording_anat.fpath.touch()
        assert ct.find_recording_anat(recording) == recording_anat
    else:
        recording_anat = subject_anat
    assert ct.load_anat(recording) == recording_anat.fpath

    ambiguous = recording_anat.copy().update(acquisition="highres")
    ambiguous.directory.mkdir(parents=True, exist_ok=True)
    ambiguous.fpath.touch()
    with pytest.raises(ValueError, match="Ambiguous T1w anatomy"):
        ct.find_recording_anat(recording)
    ambiguous.fpath.unlink()

    metadata = {
        "inputs": {"mri": {"accepted_ports": ["anat"], "optional": False}},
        "parameters": {},
        "outputs": {"model": {"accepted_ports": ["model"]}},
        "class_name": None,
        "plugin": "anatomy_plugin",
    }
    ct.function_meta["build_anat_model"] = metadata
    ct.set(
        "selected_inputs",
        {"eeg": [recording.basename, second.basename], "anat": ["ignored.nii.gz"]},
    )
    build_model = Mock(return_value="model")
    monkeypatch.setitem(
        ct.plugins, "anatomy_plugin", SimpleNamespace(build_anat_model=build_model)
    )
    generator = CodeGenerator(
        ct,
        {
            "file": [
                {
                    "name": "build_anat_model",
                    "function_meta": metadata,
                    "inputs": {"mri": ["Input-0"]},
                    "input_ports": {"mri": ["anat"]},
                    "outputs": {"model": ["model"]},
                    "checked": False,
                }
            ]
        },
    )
    assert "recordings('anat'" not in generator.code
    run_generated(ct, generator)
    build_model.assert_called_once_with(mri=recording_anat.fpath)


def test_trans_lookup_availability(ct):
    """Availability and loading use the same lookup, incl. legacy and ambiguity."""
    import mne
    from mne_bids import get_bids_path_from_fname

    from mne_nodes.backend.coregistration import trans_path

    path = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    ct.set("selected_inputs", {"eeg": [path.basename]})
    assert "trans" in ct.input_output_availability()
    name = path.copy().update(suffix=None, extension=None, check=False).basename
    legacy = (
        ct.bids_root
        / "derivatives"
        / "mne-pipeline-hd"
        / f"sub-{path.subject}"
        / f"{name}-trans.fif"
    )
    if path.session is not None:
        legacy = legacy.parent / f"ses-{path.session}" / legacy.name
    legacy.parent.mkdir(parents=True)
    mne.write_trans(legacy, mne.transforms.Transform("head", "mri"))
    assert ct.find_recording_trans(path) == legacy
    assert "trans" not in ct.input_output_availability()
    assert isinstance(ct.load_trans(path), mne.transforms.Transform)

    # Results of nodes using them notice another brain or transformation.
    def context(*ports):
        node = {
            "inputs": {port: ["input"] for port in ports},
            "input_ports": {port: [port] for port in ports},
            "dataset_inputs": list(ports),
        }
        return ct.processing_context("test_filter", node, path)

    assert "Subjects" not in context("eeg") and "Transformations" not in context("eeg")
    for name_ in ("fsaverage", "other"):
        for part in ("mri", "surf", "label"):
            (ct.ensure_subjects_dir(False) / name_ / part).mkdir(parents=True)
    ct.assign_subject([path.basename], "fsaverage")
    before = context("subject", "trans")
    assert before["Subjects"] == ["fsaverage"] and before["Transformations"] != [None]
    # Only the content of the transformation counts, not when it was written.
    mne.write_trans(legacy, ct.load_trans(path), overwrite=True)
    assert context("subject", "trans") == before
    moved = mne.transforms.Transform("head", "mri", mne.transforms.translation(z=0.01))
    mne.write_trans(legacy, moved, overwrite=True)
    ct.assign_subject([path.basename], "other")
    after = context("subject", "trans")
    assert after["Subjects"] == ["other"]
    assert after["Transformations"] != before["Transformations"]
    # An empty file, e.g. of an interrupted run, only fails when it is loaded.
    legacy.write_bytes(b"")
    assert context("trans")["Transformations"] == [None]
    mne.write_trans(legacy, moved, overwrite=True)
    ct.assign_subject([path.basename], None)

    path = path.copy().update(run="99")
    path.fpath.touch()
    root = ct.ensure_deriv_root(False)
    for task in (None, path.task):
        candidate = trans_path(path.copy().update(task=task, run=None), root)
        candidate.parent.mkdir(parents=True, exist_ok=True)
        mne.write_trans(candidate, mne.transforms.Transform("head", "mri"))
    ct.set("selected_inputs", {"eeg": [path.basename]})
    assert "Ambiguous" in ct.input_output_availability()["trans"]
    with pytest.raises(ValueError, match="Ambiguous"):
        ct.load_trans(path)


@pytest.mark.parametrize("scope", ["subject", "custom"])
def test_selected_group_recordings_and_output_availability(ct, scope):
    """Recording groups use real raw members, excluding BrainVision companions."""
    import mne
    from mne_bids import get_bids_path_from_fname

    from mne_nodes.backend.coregistration import trans_path

    source = next(ct.bids_root.rglob("*_eeg.vhdr"))
    path = get_bids_path_from_fname(source)
    name = path.subject if scope == "subject" else "my-group"
    if scope == "custom":
        ct.set("custom_groups", {name: [str(source)]})
    ct.set("selected_inputs", {scope: [name]})
    assert ct.selected_recordings() == [path]
    assert "trans" in ct.input_output_availability()
    assert "subject" in ct.input_output_availability()
    for folder in ("mri", "surf", "label"):
        (ct.ensure_subjects_dir(False) / f"sub-{path.subject}" / folder).mkdir(
            parents=True
        )
    destination = trans_path(path, ct.ensure_deriv_root(False))
    destination.parent.mkdir(parents=True)
    mne.write_trans(destination, mne.transforms.Transform("head", "mri"))
    available = ct.input_output_availability()
    assert "trans" not in available
    assert "subject" not in available
    assert "info" not in available


def test_discard_segmentation_checks_preserves_subject_groups(ct):
    """Old segmentation checks are removed without losing recording groups."""
    from mne_bids import get_bids_path_from_fname

    recording = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    subject = f"sub-{recording.subject}"
    for folder in ("mri", "surf", "label"):
        (ct.ensure_subjects_dir(False) / subject / folder).mkdir(parents=True)
    ct.set("selected_inputs", {"subject": [recording.subject, subject]})
    ct.discard_legacy_segmentation_checks()
    assert ct.get("selected_inputs") == {"subject": [recording.subject]}
    assert ct.selected_recordings() == [recording]
    assert "subject" not in ct.input_output_availability()
    ct.discard_legacy_segmentation_checks()
    assert ct.get("selected_inputs") == {"subject": [recording.subject]}


@pytest.mark.parametrize("target", ["file", "group"])
@pytest.mark.parametrize("mutate_before_solve", [False, True])
def test_codegen_reuses_subject_derivatives_within_run(
    ct, monkeypatch, target, mutate_before_solve
):
    """Share MRI-only chains, but keep recording results and node parameters apart."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mne_bids import get_bids_path_from_fname

    from mne_nodes.backend.code_generation import CodeGenerator
    from tests._test_utils import run_generated

    first = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    second = first.copy().update(subject="02", run="98")
    third = first.copy().update(subject="99", run="99")
    for path in (second, third):
        path.directory.mkdir(parents=True, exist_ok=True)
        path.fpath.touch()
    paths = [first, second, third]
    mri_subjects = ["shared-mri", "shared-mri", "other-mri"]
    for subject in set(mri_subjects):
        for folder in ("mri", "surf", "label"):
            (ct.ensure_subjects_dir(False) / subject / folder).mkdir(parents=True)
    ct.set(
        "coreg_subjects",
        dict(zip([path.basename for path in paths], mri_subjects, strict=True)),
    )
    if target == "file":
        ct.set("selected_inputs", {"eeg": [path.basename for path in paths]})
    else:
        groups = {f"group{index}": [path] for index, path in enumerate(paths)}
        ct.set("selected_inputs", {"custom": list(groups)})
        monkeypatch.setattr(ct, "get_group_by", lambda scope: groups)

    def node(name, inputs, outputs):
        metadata = {
            "inputs": {
                key: {"accepted_ports": aliases} for key, aliases in inputs.items()
            },
            "parameters": {},
            "outputs": {key: {} for key in outputs},
            "class_name": None,
            "plugin": "subject_plugin",
        }
        ct.function_meta[name] = metadata
        return {
            "name": name,
            "function_meta": metadata,
            "inputs": {
                key: [
                    {
                        "surfs": "make_model",
                        "surfaces": "make_model",
                        "surface_alias": "make_model",
                        "bem": "solve_model",
                    }.get(key, "input")
                ]
                for key in inputs
            },
            "input_ports": {key: [aliases[0]] for key, aliases in inputs.items()},
            "dataset_inputs": [key for key in inputs if key in {"subject", "info"}],
            "outputs": {key: [] for key in outputs},
            "checked": False,
        }

    nodes = [
        node("make_model", {"subject": ["subject"]}, ["surfaces", "surface_alias"]),
        node("solve_model", {"surfs": ["surfaces"]}, ["bem"]),
        node("observe_alias", {"surface_alias": ["surface_alias"]}, []),
        node("make_forward", {"bem": ["bem"], "info": ["info"]}, ["forward"]),
        node("make_model-1", {"subject": ["subject"]}, ["surfaces", "surface_alias"]),
    ]
    external = None
    if target == "file" and not mutate_before_solve:

        class Uncopyable:
            def __deepcopy__(self, memo):
                raise AssertionError("An ignored return value must not be cached.")

        external = Mock(return_value=Uncopyable())
        monkeypatch.setattr(ct, "execute_external", external)
        external_node = node("external_step", {"subject": ["subject"]}, [])
        external_node["function_meta"]["uses_freesurfer"] = True
        nodes.append(external_node)
    if mutate_before_solve:
        nodes.insert(
            1, node("modify_surfaces", {"surfaces": ["surfaces"], "info": ["info"]}, [])
        )
    monkeypatch.setattr(
        ct,
        "func_parameters",
        lambda name, connected=(): (
            {"ico": 5 if name.endswith("-1") else 4}
            if name.startswith("make_model")
            else {}
        ),
    )
    monkeypatch.setattr(ct, "load_info", lambda items, raw=None: items)

    def model(subject, ico):
        surfaces = [subject, ico]
        return surfaces, surfaces

    def solve(surfs):
        surfs.append("solved")
        return {"surfaces": list(surfs)}

    make_model = Mock(side_effect=model)
    solve_model = Mock(side_effect=solve)
    aliases = []
    seen = []

    def make_forward(bem, info):
        seen.append((bem["surfaces"].copy(), info))
        bem["surfaces"].append("recording-specific mutation")
        return "forward"

    forward = Mock(side_effect=make_forward)
    plugin = SimpleNamespace(
        make_model=make_model,
        solve_model=solve_model,
        make_forward=forward,
        modify_surfaces=lambda surfaces, info: surfaces.append("recording-dependent"),
        observe_alias=lambda surface_alias: aliases.append(surface_alias.copy()),
    )
    monkeypatch.setitem(ct.plugins, "subject_plugin", plugin)
    generator = CodeGenerator(ct, {target: nodes})

    def run():
        run_generated(ct, generator)

    run()
    assert make_model.call_count == 4  # Two subjects, two independent nodes.
    assert solve_model.call_count == 2
    assert forward.call_count == 3
    if external is not None:
        assert external.call_count == 2
    # Groups get one subject per recording, like their other data.
    shared, other = (
        ("shared-mri", "other-mri")
        if target == "file"
        else (["shared-mri"], ["other-mri"])
    )
    assert [item[0] for item in seen] == [
        [shared, 4, "solved"],
        [shared, 4, "solved"],
        [other, 4, "solved"],
    ]
    assert [
        item[1].basename if target == "file" else item[1][0].basename for item in seen
    ] == [path.basename for path in paths]
    assert aliases == [[shared, 4], [shared, 4], [other, 4]]
    assert sorted(call.kwargs["ico"] for call in make_model.call_args_list) == [
        4,
        4,
        5,
        5,
    ]
    run()
    assert make_model.call_count == 8
    assert solve_model.call_count == 4
    assert forward.call_count == 6


@pytest.mark.parametrize("target", ["file", "group"])
@pytest.mark.parametrize(
    "inputs",
    [
        ["event_id"],
        ["info"],
        ["raw", "event_id", "info"],
        ["event_id", "raw", "info"],
        ["events", "event_id"],
        ["trans", "subject"],
    ],
)
def test_codegen_bids_metadata_inputs(ct, monkeypatch, target, inputs):
    """Load metadata ports independently and reuse raw within the same node."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mne_bids import get_bids_path_from_fname

    from mne_nodes.backend.code_generation import CodeGenerator
    from tests._test_utils import run_generated

    source = next(ct.bids_root.rglob("*_eeg.vhdr"))
    path = get_bids_path_from_fname(source)
    if "trans" in inputs:
        import mne

        from mne_nodes.backend.coregistration import trans_path

        destination = trans_path(path, ct.ensure_deriv_root(False))
        destination.parent.mkdir(parents=True)
        mne.write_trans(destination, mne.transforms.Transform("head", "mri"))
        for folder in ("mri", "surf", "label"):
            (ct.ensure_subjects_dir(False) / f"sub-{path.subject}" / folder).mkdir(
                parents=True
            )
    if target == "file":
        ct.set("selected_inputs", {"eeg": [source.name]})
    else:
        ct.set("selected_inputs", {"subject": [path.subject]})
        monkeypatch.setattr(ct, "get_group_by", lambda scope: {path.subject: [path]})
    metadata = {
        "inputs": {name: {"accepted_ports": [name]} for name in inputs},
        "parameters": {},
        "outputs": {},
        "class_name": None,
        "plugin": "metadata_plugin",
    }
    ct.function_meta["consume_metadata"] = metadata
    groups = []
    consumer = Mock(side_effect=lambda **_: groups.append(mne_nodes.current_group()))
    load_raw = Mock(wraps=ct.load_raw)
    monkeypatch.setattr(ct, "load_raw", load_raw)
    monkeypatch.setitem(
        ct.plugins, "metadata_plugin", SimpleNamespace(consume_metadata=consumer)
    )
    nodes = {
        target: [
            {
                "name": "consume_metadata",
                "function_meta": metadata,
                # The input node is named after the dataset.
                "inputs": {name: ["tiny_bids"] for name in inputs},
                "input_ports": {name: [name] for name in inputs},
                "dataset_inputs": list(inputs),
                "outputs": {},
                "checked": False,
            }
        ]
    }
    run_generated(ct, CodeGenerator(ct, nodes))
    consumer.assert_called_once()
    values = consumer.call_args.kwargs
    assert set(values) == set(inputs)
    if target == "group":
        for value in values.values():
            assert list(by_subject(value)) == [path.subject]
        assert groups == [(path.subject, [path])]
        assert mne_nodes.current_group() is None
    assert load_raw.call_count == int(bool({"raw", "event_id", "events"} & {*inputs}))
    if "trans" in inputs:
        trans = values["trans"][0] if target == "group" else values["trans"]
        assert isinstance(trans, mne.transforms.Transform)
        subject = values["subject"][0] if target == "group" else values["subject"]
        assert subject == f"sub-{path.subject}"
    if "event_id" in inputs:
        event_id = values["event_id"]
        if target == "group":
            event_id = event_id[0]
        assert isinstance(event_id, dict)
        assert event_id
    if "events" in inputs:
        # The events of the recording match its event IDs.
        events = values["events"][0] if target == "group" else values["events"]
        assert len(events) > 0
        assert set(events[:, 2]) <= set(event_id.values())
    if "info" in inputs:
        info = values["info"]
        if target == "group":
            info = info[0]
        assert info["ch_names"]
        if "raw" in inputs:
            raw = values["raw"][0] if target == "group" else values["raw"]
            assert info is raw.info


@pytest.mark.parametrize("port", ["eeg", "raw_er"])
@pytest.mark.parametrize("from_dataset", [True, False])
def test_codegen_raw_method_uses_connected_receiver(
    ct, monkeypatch, port, from_dataset
):
    """Raw method receivers use live upstream values or direct dataset loaders."""
    from types import SimpleNamespace

    from mne_nodes.backend.code_generation import CodeGenerator
    from tests._test_utils import run_generated

    recording_path = next(ct.bids_root.rglob("*_eeg.vhdr"))
    ct.set("selected_inputs", {"eeg": [recording_path.name]})
    method_meta = {
        "inputs": {"raw": {"accepted_ports": [port]}},
        "outputs": {},
        "parameters": {},
        "class_name": "Raw",
    }
    ct.function_meta["Raw.filter"] = method_meta
    nodes = []
    source = "Input-0"
    if not from_dataset:
        plugin_name = "receiver_plugin"
        function_name = "make_recording"
        output_meta = {
            "inputs": {},
            "outputs": {port: {}},
            "parameters": {},
            "class_name": None,
            "plugin": plugin_name,
        }
        ct.function_meta[function_name] = output_meta
        nodes.append(
            {
                "name": function_name,
                "function_meta": output_meta,
                "inputs": {},
                "outputs": {port: []},
                "checked": False,
            }
        )
        source = function_name
    nodes.append(
        {
            "name": "Raw.filter",
            "function_meta": method_meta,
            "inputs": {"raw": [source]},
            "input_ports": {"raw": [port]},
            "outputs": {},
            "checked": False,
        }
    )
    monkeypatch.setattr(ct, "func_parameters", lambda *_: {})
    calls = []

    class Recording:
        def __init__(self):
            self.filter_calls = 0

        def filter(self, **_kwargs):
            self.filter_calls += 1
            calls.append(self)

    generator = CodeGenerator(ct, {"file": nodes})
    code = generator.code
    recording = Recording()

    if from_dataset:
        loader = "load_raw()" if port == "eeg" else "load_raw_er()"
        assert f"recording.{loader}" in code
        if port == "eeg":
            monkeypatch.setattr(ct, "load_raw", lambda _bp: (recording, {}))
        else:
            monkeypatch.setattr(ct, "load_raw_er", lambda _bp: recording)
    else:
        assert "load_raw" not in code
        monkeypatch.setitem(
            ct.plugins,
            "receiver_plugin",
            SimpleNamespace(make_recording=lambda **_kwargs: recording),
        )
    run_generated(ct, generator)
    assert len(calls) == 1
    assert (calls[0] is recording) == (not from_dataset)
    assert calls[0].filter_calls == 1
    assert recording.filter_calls == int(not from_dataset)


def test_plugin_import_reload_and_remove(
    ct, qtbot, test_plugin_config, test_script, test_code
):
    from mne_nodes.backend.plugin_package import get_plugin_source
    from mne_nodes.gui.function_widgets import FunctionImporter

    assert "validation_functions" in ct.plugins

    ct.load_plugin_path(test_plugin_config)
    assert "test_module" in ct.plugins, "Custom plugin should be imported"
    assert ct.get_plugin_from_function("test_func1") == "test_module"
    assert ct.get("plugin_meta")["test_module"] == {"plugin_type": "path"}
    assert ct.plugin_paths("test_module") == {
        "config_path": test_plugin_config,
        "script_path": test_script,
    }
    assert ct.plugins["test_module"].test_func1(2) == 4

    # The function is found in the local plugin source, which can be edited.
    source = ct.get_function_source("test_func2")
    assert (source.name, source.path, source.editable) == (
        "test_func2",
        test_script.resolve(),
        True,
    )
    assert source.start == test_code.splitlines().index("def test_func2(b):")
    # Editing a function changes only its lines of the module and reloads it,
    # keeping the encoding and mixed line endings of the other lines.
    func1, func2 = test_code.split("\n\n", 1)
    original = (
        "# -*- coding: latin-1 -*-\n# café\n"
        + func1
        + "\n\n"
        + func2.replace("\n", "\r\n")
    ).encode("latin-1")
    test_script.write_bytes(original)
    ct.reload_plugins("test_module")
    source = ct.get_function_source("test_func1")
    importer = FunctionImporter(
        source=get_plugin_source(ct.plugin_paths("test_module")),
        function=source,
        on_saved=lambda _path: ct.reload_plugins(),
    )
    qtbot.addWidget(importer)
    editor = importer.package_editors[source.path]
    assert editor.toPlainText() == test_code.split("\n\n")[0]
    cmbx = importer.function_cmbx
    assert [cmbx.itemText(i) for i in range(cmbx.count())] == ["test_func1"]
    editor.setPlainText(editor.toPlainText().replace("a ** 2", "a ** 3"))
    importer.reanalyze()
    assert editor.toPlainText() == test_code.split("\n\n")[0].replace(
        "a ** 2", "a ** 3"
    )
    assert importer.save()
    assert test_script.read_bytes() == original.replace(b"a ** 2", b"a ** 3")
    assert ct.plugins["test_module"].test_func1(2) == 8
    ct.settings.set("disabled_plugins", ["test_module"])
    ct.remove_plugin("test_module")
    assert test_plugin_config.is_file()
    assert test_script.is_file()
    assert "test_module" not in ct.plugins
    assert "test_module" not in ct.get("plugin_meta")
    # Other pipelines on this device still find the plugin.
    assert "test_module" in ct.settings.get("plugin_config", {})
    assert "test_module" not in ct.settings.get("disabled_plugins", [])


def test_export_project_bundles_path_plugins(
    tmp_path, ct, test_plugin_config, make_plugin, monkeypatch
):
    from types import SimpleNamespace

    from mne_nodes.backend.code_generation import export_project

    ct.load_plugin_path(test_plugin_config)
    # The package of a plugin is imported under the name of its folder.
    package_config, _ = make_plugin(tmp_path / "mne_nodes_named", "named_functions")
    (package_config.parent / "__init__.py").write_text(
        f'PLUGIN_NAME = "named"\nCONFIG_PATH = {str(package_config)!r}\n',
        encoding="utf-8",
    )
    ct.load_plugin_path(package_config)
    ct._config["plugin_meta"]["package_plugin"] = {
        "plugin_type": "entry_point",
        "distribution_name": "packaging",
        "entry_point_name": "package_plugin",
    }
    # Registrations of older versions only name the module.
    ct._config["plugin_meta"]["module_plugin"] = {"plugin_type": "module"}
    ct._config["plugin_meta"]["github_plugin"] = {
        "plugin_type": "github",
        "plugin_github": "https://github.com/org/github_plugin",
    }
    ct._config["plugin_meta"]["vcs_plugin"] = {
        "plugin_type": "entry_point",
        "distribution_name": "vcs-plugin",
        "entry_point_name": "vcs_plugin",
    }
    monkeypatch.setattr(
        "mne_nodes.backend.code_generation.importlib.metadata.packages_distributions",
        lambda: {"module_plugin": ["module-plugin"], "github_plugin": ["gh-plugin"]},
    )
    direct_url = '{"url": "https://github.com/org/vcs", "vcs_info": '
    direct_url += '{"vcs": "git", "commit_id": "abc123"}}'
    vcs_dist = SimpleNamespace(version="1.0", read_text=lambda name: direct_url)
    distribution = importlib.metadata.distribution
    monkeypatch.setattr(
        "mne_nodes.backend.code_generation.importlib.metadata.distribution",
        lambda name: vcs_dist if name == "vcs-plugin" else distribution(name),
    )
    archive_path = tmp_path / "pipeline_project.zip"
    export_project(ct, {"file": [], "group": []}, archive_path, {})

    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        assert "plugins/test_module/test_module.py" in names
        assert "plugins/test_module/test_module_config.json" in names
        assert "plugins/mne_nodes_named/__init__.py" in names
        project = tomllib.loads(archive.read("pyproject.toml").decode())["project"]
        requirements = project["dependencies"]
        assert project["name"] == "pipeline_project"
        assert "mne-nodes" in requirements
        # Installed packages are pinned to the version the pipeline used.
        assert f"packaging=={importlib.metadata.version('packaging')}" in requirements
        assert "module-plugin" in requirements
        # Packages from Git repositories need not be on a package index.
        assert "gh-plugin @ git+https://github.com/org/github_plugin" in requirements
        assert "vcs-plugin @ git+https://github.com/org/vcs@abc123" in requirements
        script = archive.read("pipeline.py").decode()
        ast.parse(script)
        # Paths and settings are set up relative to the project when it runs.
        assert (
            "pipeline = Pipeline(project_root / 'pipeline.json', "
            "project_root=project_root)"
        ) in script
        config = json.loads(archive.read("pipeline.json"))
        plugin = config["plugin_meta"]["test_module"]
        assert plugin["config_path"] == "plugins/test_module/test_module_config.json"
        assert plugin["script_path"] == "plugins/test_module/test_module.py"

    locked_path = tmp_path / "locked_project.zip"
    export_project(
        ct,
        {"file": [], "group": []},
        locked_path,
        {},
        environment_lock=("example==1 --hash=sha256:abc\n", '{"packages": {}}\n'),
    )
    with zipfile.ZipFile(locked_path) as archive:
        assert archive.read("requirements.txt") == b"example==1 --hash=sha256:abc\n"
        assert json.loads(archive.read("environment.json")) == {"packages": {}}
        script = archive.read("pipeline.py").decode()
        assert script.index("verify_environment(") < script.index("pipeline = ")
        compile(script, "<locked-project>", "exec")


def test_reproducible_export_lock(tmp_path, monkeypatch):
    """Lock the installed dependency closure and reject unreproducible sources."""
    from types import SimpleNamespace

    import mne_nodes
    from mne_nodes.backend import reproducible_export
    from mne_nodes.backend.verify_environment import verify_environment

    class Distribution:
        def __init__(self, name, version, requires=(), direct=None):
            self.metadata = {"Name": name}
            self.version = version
            self.requires = requires
            self.direct = direct
            self.root = Path(mne_nodes.__file__).parents[1]

        def read_text(self, name):
            return self.direct if name == "direct_url.json" else None

        def locate_file(self, name):
            return self.root / name

    packages = {
        "mne-nodes": Distribution(
            "mne-nodes",
            "1.2",
            ["PySide6", "dep[feature]>=1", "ignored; extra == 'optional'"],
        ),
        "pyside6": Distribution("PySide6", "6.0"),
        "dep": Distribution("dep", "1.5", ["extra-dep; extra == 'feature'"]),
        "extra-dep": Distribution("extra-dep", "3.0"),
        "plugin-dep": Distribution("plugin-dep", "2.0"),
    }
    monkeypatch.setattr(
        reproducible_export.importlib.metadata,
        "distribution",
        lambda name: packages[name.lower()],
    )
    monkeypatch.setattr(reproducible_export.shutil, "which", lambda name: "uv")
    commands = []

    def compile_lock(command, **kwargs):
        source = Path(command[-1]).read_text(encoding="utf-8")
        commands.append((command, source))
        return SimpleNamespace(returncode=0, stdout="locked\n", stderr="")

    monkeypatch.setattr(reproducible_export.subprocess, "run", compile_lock)
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "pyproject.toml").write_text(
        '[project]\nname = "plugin"\ndependencies = ["plugin-dep>=2"]\n',
        encoding="utf-8",
    )
    locked, manifest = reproducible_export.lock_environment(
        {
            "plugin": {
                "plugin_type": "path",
                "config_path": plugin / "plugin_config.json",
            }
        }
    )
    assert locked == "locked\n"
    assert json.loads(manifest)["packages"] == {
        "PySide6": "6.0",
        "dep": "1.5",
        "extra-dep": "3.0",
        "mne-nodes": "1.2",
        "plugin-dep": "2.0",
    }
    assert "--generate-hashes" in commands[0][0]
    assert "dep==1.5" in commands[0][1]
    assert "extra-dep==3.0" in commands[0][1]
    assert "ignored" not in commands[0][1]
    manifest_path = tmp_path / "environment.json"
    manifest_path.write_text(manifest, encoding="utf-8")
    monkeypatch.setattr(
        reproducible_export.importlib.metadata,
        "version",
        lambda name: packages[name.lower()].version,
    )
    verify_environment(manifest_path)
    packages["dep"].version = "1.6"
    with pytest.raises(RuntimeError, match="Expected dep==1.5"):
        verify_environment(manifest_path)
    packages["mne-nodes"].direct = '{"dir_info": {"editable": true}}'
    # Expected problems are reported to the user, not raised as bugs.
    with pytest.raises(reproducible_export.ExportError, match="from a local"):
        reproducible_export.lock_environment({})
    packages["mne-nodes"].direct = None
    # The standalone application lacks snirf, which plugins may need through mne
    packages["dep"].requires.append("snirf")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert "snirf" not in reproducible_export.lock_environment({})[1]
    monkeypatch.delattr(sys, "frozen")
    packages["dep"].requires.remove("snirf")
    packages["mne-nodes"].root = tmp_path
    with pytest.raises(reproducible_export.ExportError, match="shadowed"):
        reproducible_export.lock_environment({})
    packages["mne-nodes"].root = Path(mne_nodes.__file__).parents[1]
    monkeypatch.setattr(
        reproducible_export.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1, stdout="", stderr="No matching wheel"
        ),
    )
    with pytest.raises(reproducible_export.ExportError, match="No matching wheel"):
        reproducible_export.lock_environment({})


def test_config_persistence_and_switch(tmp_path, ct, monkeypatch):
    ct.name = "renamed"
    ct.set_parameter("param1", 42, "test_func1")
    ct.flush()
    reloaded = Controller(config_path=ct.config_path)
    assert reloaded.name == "renamed"
    assert reloaded.parameter("param1", "test_func1") == 42
    ct.name = "test"
    ct.flush()

    old_config_path = ct.config_path
    # Check controller change with other options
    new_config_path = tmp_path / "new_config.json"
    test_dict = {
        "name": "test2",
        "parameters": {"test_func1": {"param_a": 1, "param_b": 2}},
    }
    with open(new_config_path, "w") as f:
        json.dump(test_dict, f, indent=4, cls=TypedJSONEncoder)
    # Simulate input to new config-path
    # Create a new config-file? Use existing!
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user_custom", lambda *a, **k: False
    )
    # Path to existing config-file
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input", lambda *a, **k: new_config_path
    )
    ct.config_path = None
    assert ct.name == "test2", "Controller name should be updated to 'test2'"
    assert ct.parameter("param_a", "test_func1") == 1, (
        "New parameter should be loaded from config"
    )
    # Add parameters for test
    ct.set_parameter("new_param", 42, "test_func1")
    assert ct.parameter("new_param", "test_func1") == 42, "New parameter should be set"
    ct.flush()
    # Change back to other controller
    ct.config_path = old_config_path
    assert ct.name == "test", "Controller name should be reverted to 'test'"
    assert "new_param" not in ct.get("parameters"), (
        "Parameters should be reverted on config change"
    )
    # Change again to new config
    ct.config_path = new_config_path
    assert ct.name == "test2", "Controller name should be updated to 'test2'"
    assert ct.parameter("param_b", "test_func1") == 2, "New parameter should be set"
    assert ct.parameter("new_param", "test_func1") == 42, (
        "New parameter should persist after config reload"
    )

    # Pipeline files are saved with their format version. An unreadable file is
    # never saved over, and a file of a newer version keeps its version.
    assert json.loads(new_config_path.read_text())["format_version"] == 2
    warnings = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention",
        lambda message, *args, **kwargs: warnings.append(message),
    )
    broken = tmp_path / "broken.json"
    broken.write_text('{"name": "broken",', encoding="utf-8")
    ct.config_path = broken
    ct.set_parameter("param1", 1, "test_func1")
    assert ct.save_config() is None
    assert broken.read_text(encoding="utf-8") == '{"name": "broken",'
    assert len(warnings) == 2
    newer = tmp_path / "newer.json"
    newer.write_text('{"name": "newer", "format_version": 3}', encoding="utf-8")
    ct.config_path = newer
    ct.load()
    assert len(warnings) == 3 and "newer version" in warnings[-1]
    assert ct.save_config() == newer
    assert json.loads(newer.read_text())["format_version"] == 3


def test_fresh_controller_prompts(settings, tmp_path, monkeypatch):
    """Without a config nothing is resolved silently; prompts create folders."""
    controller = Controller(settings=settings)
    assert controller.config_path is None
    assert controller.bids_root is None
    assert controller.deriv_root is None
    assert controller.name is None
    with pytest.raises(RuntimeError):
        controller.ensure_ready(required=("config_path",), interactive=False)

    bids_root = tmp_path / "bids"
    bids_root.mkdir()
    inputs = iter([bids_root, tmp_path / "demo_pipeline.json"])
    input_requests = []

    def user_input(prompt, input_type="string", **kwargs):
        input_requests.append({"input_type": input_type, **kwargs})
        return next(inputs)

    monkeypatch.setattr("mne_nodes.backend.controller.get_user_input", user_input)
    monkeypatch.setattr("mne_nodes.backend.controller.ask_user", lambda *a, **k: True)
    controller.set("name", "test")
    controller.bids_root = None
    controller.deriv_root = None
    subjects_dir = controller.ensure_subjects_dir()
    assert controller.bids_root == bids_root
    assert controller.deriv_root == bids_root / "derivatives" / "mne-nodes"
    assert subjects_dir == bids_root / "derivatives" / "freesurfer"

    saved_path = Controller(settings=settings).new_config()
    assert saved_path == tmp_path / "demo_pipeline.json"
    assert saved_path.exists()
    assert json.loads(saved_path.read_text(encoding="utf-8"))["name"] == "demo_pipeline"
    assert [request["input_type"] for request in input_requests] == [
        "folder",
        "file_new",
    ]
    assert input_requests[-1]["file_filter"] == "JSON files (*.json)"
    assert input_requests[-1]["default_suffix"] == "json"


@pytest.mark.parametrize("action", ["load", "new", "save_as"])
def test_config_switch_confirms_bids_and_resets_outputs(
    ct, tmp_path, monkeypatch, action
):
    dataset_name = ct.get_dataset_name()
    root = ct.bids_root
    ct.ensure_deriv_root()
    new_config = tmp_path / "other_pipeline.json"
    new_config.write_text(
        json.dumps(
            {
                "name": "other",
                "bids_dataset_name": dataset_name,
                "selected_inputs": {"subject": ["01"]},
                "custom_groups": {"group": ["01"]},
            }
        ),
        encoding="utf-8",
    )
    confirmations = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user",
        lambda message, **kwargs: confirmations.append(message) or True,
    )
    actions = {
        "load": ct.load_config,
        "new": ct.new_config,
        "save_as": ct.save_config_as,
    }
    actions[action](new_config)

    assert len(confirmations) == 1
    assert str(root) in confirmations[0]
    assert ct.bids_root == root
    assert ct.deriv_root == root / "derivatives" / "mne-nodes"
    if action == "load":
        assert ct.get("selected_inputs") == {"subject": ["01"]}
        assert ct.get("custom_groups") == {"group": ["01"]}
    ct.load()
    ct.config_path = new_config
    assert len(confirmations) == 1


def test_startup_config_switch_defers_confirmation(ct, tmp_path, monkeypatch):
    ct.ensure_deriv_root()
    config_path = tmp_path / "startup_pipeline.json"
    config_path.write_text(json.dumps({"name": "startup"}), encoding="utf-8")
    confirmations = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user",
        lambda message, **kwargs: confirmations.append(message) or True,
    )
    controller = Controller(config_path=config_path, settings=ct.settings)

    assert confirmations == []
    assert controller.deriv_root == ct.bids_root / "derivatives" / "mne-nodes"
    with pytest.raises(RuntimeError, match="must be confirmed"):
        controller.ensure_bids_root(interactive=False)
    assert controller.ensure_bids_root() == ct.bids_root
    controller.ensure_bids_root()
    assert len(confirmations) == 1


@pytest.mark.parametrize("trigger", ["reselect", "config", "root"])
def test_dataset_settings_stay_with_their_dataset(ct, tmp_path, monkeypatch, trigger):
    """Selections and groups are stored with each dataset and come back with it.

    They are shared by all pipelines using the dataset. Those of older pipeline
    files move to the profile of their own dataset only, without overwriting it.
    """
    from mne_nodes.backend.dataset_profile import profile_path

    old_name = ct.get_dataset_name()
    old_root = ct.bids_root
    ct.set("selected_inputs", {"eeg": ["old_file.vhdr"]})
    ct.set("custom_groups", {"old-group": ["old_file.vhdr"]})
    ct.flush()
    assert profile_path(old_root).is_file()
    new_root = tmp_path / "new_bids"
    new_root.mkdir()
    (new_root / "dataset_description.json").write_text(
        json.dumps({"Name": "New dataset"}), encoding="utf-8"
    )
    new_config = tmp_path / "other_pipeline.json"
    new_config.write_text(
        json.dumps(
            {
                "name": "other",
                "bids_dataset_name": (
                    old_name if trigger == "reselect" else "different dataset"
                ),
                "selected_inputs": {"subject": ["01"]},
                "custom_groups": {"group": ["01"]},
            }
        ),
        encoding="utf-8",
    )
    confirmations = []
    warnings = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user",
        lambda message, **kwargs: (
            confirmations.append(message) or trigger != "reselect"
        ),
    )
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input", lambda *args, **kwargs: new_root
    )
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention",
        lambda message: warnings.append(message),
    )

    if trigger == "root":
        ct.settings.set("bids_root", new_root)
        ct.load()
    else:
        ct.load_config(new_config)

    assert len(confirmations if trigger == "reselect" else warnings) == 1
    if trigger == "config":
        assert "different dataset" in warnings[0]
        assert ct.bids_root == old_root
        assert ct.get("bids_dataset_name") == old_name
        # The settings of the current dataset are used, those of the file stay.
        assert ct.get("selected_inputs") == {"eeg": ["old_file.vhdr"]}
        assert ct.get("custom_groups") == {"old-group": ["old_file.vhdr"]}
        ct.flush()
        saved = json.loads(new_config.read_text(encoding="utf-8"))
        assert saved["selected_inputs"] == {"subject": ["01"]}
        assert saved["legacy_dataset_name"] == "different dataset"
        return
    assert ct.bids_root == new_root
    assert ct.get("bids_dataset_name") == "New dataset"
    assert ct.get("selected_inputs") == {}
    assert ct.get("custom_groups") == {}
    if trigger == "root":
        assert old_name in warnings[0]
        assert "New dataset" in warnings[0]
        assert ct.subjects_dir is None
        assert ct.get_datatype_items("subject") == []
    # Back with the old dataset, its settings are used again.
    ct.settings.set("bids_root", old_root)
    ct.load()
    assert ct.get("custom_groups") == {"old-group": ["old_file.vhdr"]}
    assert ct.get("selected_inputs") == {"eeg": ["old_file.vhdr"]}
    if trigger != "root":
        # The older file's settings were moved without overwriting the profile.
        ct.flush()
        saved = json.loads(new_config.read_text(encoding="utf-8"))
        assert "selected_inputs" not in saved
        assert "legacy_dataset_name" not in saved


def test_unwritable_dataset_asks_for_other_folders(ct, tmp_path, monkeypatch):
    """Settings of an older pipeline file stay in it while the dataset can't be
    written. A run asks for writable folders and saves the settings there."""
    from types import SimpleNamespace

    from mne_nodes.backend import dataset_profile
    from mne_nodes.backend.dataset_profile import profile_path

    read_only = [profile_path(ct.bids_root).parent, ct.ensure_deriv_root(False)]

    def write_profile(folder, profile):
        if Path(folder) in read_only:
            raise OSError("Read-only dataset")
        dataset_profile.write_profile(folder, profile)

    monkeypatch.setattr("mne_nodes.backend.controller.write_profile", write_profile)
    monkeypatch.setattr(
        Controller, "_writable", staticmethod(lambda folder: folder not in read_only)
    )
    warnings = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention", warnings.append
    )
    old_config = tmp_path / "old_pipeline.json"
    old_config.write_text(
        json.dumps(
            {
                "name": "old",
                "bids_dataset_name": ct.get_dataset_name(),
                "selected_inputs": {"eeg": ["old_file.vhdr"]},
            }
        ),
        encoding="utf-8",
    )
    ct.load_config(old_config)
    assert ct.get("selected_inputs") == {"eeg": ["old_file.vhdr"]}
    ct.flush()
    saved = json.loads(old_config.read_text(encoding="utf-8"))
    assert saved["selected_inputs"] == {"eeg": ["old_file.vhdr"]}
    assert warnings

    code_root, deriv_root = tmp_path / "code", tmp_path / "derivatives"
    code_root.mkdir()
    deriv_root.mkdir()
    chosen = [None, code_root, deriv_root]
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input",
        lambda *args, **kwargs: chosen.pop(0),
    )
    monkeypatch.setattr(
        "mne_nodes.backend.controller.CodeGenerator",
        lambda *args: SimpleNamespace(code="# pipeline"),
    )
    # Canceled, the pipeline doesn't run.
    assert ct.prepare_run({}) is None
    arguments = ct.prepare_run({})
    assert Path(arguments[0]).parent == code_root
    assert ct.deriv_root == deriv_root
    # The run reads the settings from the new folder.
    profile, _ = dataset_profile.read_profile(code_root)
    assert profile["selected_inputs"] == {"eeg": ["old_file.vhdr"]}


def test_output_roots(ct, tmp_path, monkeypatch):
    """Derivatives default to the dataset without prompts."""
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input",
        lambda *args, **kwargs: pytest.fail("Unexpected folder prompt."),
    )
    ct.set("name", "first")
    ct.ensure_ready()
    default_root = ct.bids_root / "derivatives" / "mne-nodes"
    assert ct.deriv_root == default_root
    assert ct.deriv_root.is_dir()

    ct.flush()
    reloaded = Controller(config_path=ct.config_path, settings=ct.settings)
    assert reloaded.deriv_root == default_root

    new_config = tmp_path / "second_pipeline.json"
    new_config.write_text(json.dumps({"name": "second"}), encoding="utf-8")
    ct.load_config(new_config)
    ct.ensure_ready()
    assert ct.deriv_root == default_root

    # Explicit roots keep the legacy layout
    derivative = default_root / "custom"
    derivative.mkdir()
    ct.deriv_root = derivative
    assert ct.ensure_deriv_root(interactive=False) == derivative

    # On another device, the dataset is elsewhere and its derivatives follow it.
    moved = tmp_path / "moved_bids"
    ct.bids_root.rename(moved)
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input", lambda *args, **kwargs: moved
    )
    ct.ensure_ready()
    assert ct.bids_root == moved
    assert ct.deriv_root == moved / "derivatives" / "mne-nodes" / "custom"
    separate = tmp_path / "separate"
    separate.mkdir()
    ct.deriv_root = separate
    separate.rmdir()
    with pytest.raises(RuntimeError, match="derivatives root"):
        ct.ensure_ready(interactive=False)
    # Canceled, the setup goes on, but nothing runs until a folder is chosen.
    answers = [None, None, True]
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user_custom",
        lambda *args, **kwargs: answers.pop(0),
    )
    warnings = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention", warnings.append
    )
    ct.ensure_ready()
    assert ct.deriv_root is None
    assert ct.prepare_process() is None
    assert len(warnings) == 1
    assert ct.prepare_process() is not None
    default_root = moved / "derivatives" / "mne-nodes"
    assert ct.deriv_root == default_root
    # The default folder is created again without a question.
    shutil.rmtree(default_root)
    ct.ensure_ready()
    assert ct.deriv_root == default_root

    # Choosing the moved dataset from the menu keeps the selections and folders.
    ct.set("selected_inputs", {"subject": ["01"]})
    custom = moved / "derivatives" / "custom"
    custom.mkdir()
    ct.deriv_root = custom
    separate.mkdir()
    ct.subjects_dir = separate
    moved_again = tmp_path / "moved_again"
    moved.rename(moved_again)
    questions = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user",
        lambda *args, **kwargs: questions.append(args) and False,
    )
    ct.bids_root = moved_again
    assert not questions
    assert ct.get("selected_inputs") == {"subject": ["01"]}
    assert ct.ensure_deriv_root() == moved_again / "derivatives" / "custom"
    assert ct.subjects_dir == separate.resolve()

    # Another dataset is no move: the reset is asked and declining keeps the root.
    gone = tmp_path / "gone"
    moved_again.rename(gone)
    other = tmp_path / "other"
    other.mkdir()
    ct.bids_root = other
    assert len(questions) == 1
    assert ct.get("selected_inputs") == {"subject": ["01"]}
    assert Path(ct.settings.get("bids_root")) == moved_again


@pytest.mark.parametrize("action", ["accept", "reject", "unchanged"])
@pytest.mark.parametrize("prompt_for_path", [False, True])
def test_input_directory_change(ct, tmp_path, monkeypatch, action, prompt_for_path):
    old_subjects_dir = ct.ensure_subjects_dir()
    old_bids_root = ct.bids_root
    old_directory = ct.bids_root
    new_directory = tmp_path / "new_input"
    new_directory.mkdir()
    if action == "unchanged":
        new_directory = old_directory
    old_derivatives = ct.ensure_deriv_root()
    selections = {
        "subject": ["old-subject"],
        "eeg": ["old_file.vhdr"],
        "session": ["01"],
    }
    groups = {"old-group": ["old_file.vhdr"]}
    ct.set("selected_inputs", selections.copy())
    ct.set("custom_groups", groups.copy())
    ct.set("coreg_subjects", {"old_file.vhdr": "old-subject"})
    confirmations = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user",
        lambda message: confirmations.append(message) or action == "accept",
    )
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input",
        lambda *args, **kwargs: new_directory,
    )

    ct.bids_root = None if prompt_for_path else new_directory

    assert len(confirmations) == (0 if action == "unchanged" else 1)
    expected_subjects_dir = (
        new_directory / "derivatives" / "freesurfer"
        if action == "accept"
        else old_subjects_dir
    )
    assert os.environ["SUBJECTS_DIR"] == str(expected_subjects_dir)
    if action == "accept":
        expected_selections = {}
        assert ct.bids_root == new_directory
        assert ct.get("selected_inputs") == expected_selections
        assert ct.get("custom_groups") == {}
        assert ct.get("coreg_subjects") == {}
        assert ct.deriv_root is None
        assert "subject" in confirmations[0]
        ct.flush()
        ct.load()
        assert ct.get("selected_inputs") == expected_selections
    else:
        assert ct.bids_root == old_directory
        assert ct.get("selected_inputs") == selections
        assert ct.get("custom_groups") == groups
        assert ct.get("coreg_subjects") == {"old_file.vhdr": "old-subject"}
        assert ct.deriv_root == old_derivatives
    if action == "accept":
        assert ct.subjects_dir is None
        assert ct.ensure_subjects_dir(False) == (
            new_directory / "derivatives" / "freesurfer"
        )
    else:
        assert ct.bids_root == old_bids_root
        assert ct.subjects_dir == old_subjects_dir


def test_explicit_derivatives_root_protects_outputs(ct, tmp_path, monkeypatch):
    """Explicit roots are used directly; failures never redirect or move outputs."""
    external = tmp_path / "old-derivatives"
    external.mkdir()
    marker = external / "existing.txt"
    marker.write_text("unchanged", encoding="utf-8")
    ct.deriv_root = external
    assert ct.deriv_root == external
    assert ct.ensure_deriv_root(False) == external
    assert ct.settings.get("deriv_root") == ct.deriv_root
    ct.flush()
    reloaded = Controller(config_path=ct.config_path, settings=ct.settings)
    assert reloaded.ensure_deriv_root(False) == external
    assert marker.read_text(encoding="utf-8") == "unchanged"
    ct.deriv_root = None
    assert ct.deriv_root == ct.bids_root / "derivatives" / "mne-nodes"
    assert not (ct.deriv_root / marker.name).exists()
    assert marker.read_text(encoding="utf-8") == "unchanged"

    missing = tmp_path / "missing-derivatives"
    with pytest.raises(ValueError, match="deriv_root"):
        ct.deriv_root = missing
    ct.ensure_deriv_root(False)
    ct.settings.set("deriv_root", missing)
    assert ct.deriv_root is None
    with pytest.raises(RuntimeError, match="derivatives root"):
        ct.ensure_deriv_root(False)
    assert ct.settings.get("deriv_root") == missing
    assert not missing.exists()

    ct.deriv_root = external

    def fail(*args, **kwargs):
        raise OSError("Read-only dataset")

    monkeypatch.setattr(ct, "ensure_deriv_root", fail)
    with pytest.raises(OSError, match="Read-only"):
        ct.deriv_root = None
    assert ct.deriv_root == external


@pytest.mark.parametrize("nested", [False, True])
def test_freesurfer_directory_is_dataset_local(ct, tmp_path, monkeypatch, nested):
    """Ignore device/global subjects settings and derive the folder from the dataset."""
    external = tmp_path / "global-subjects"
    external.mkdir()
    ct.settings.set("subjects_dir", external)
    mne.set_config("SUBJECTS_DIR", str(external), home_dir=tmp_path, set_env=False)
    mne_config = Path(mne.get_config_path(home_dir=tmp_path))
    original_config = mne_config.read_bytes()
    monkeypatch.setenv("SUBJECTS_DIR", str(external))
    monkeypatch.setattr(
        "mne_nodes.backend.controller.mne.set_config",
        lambda *args, **kwargs: pytest.fail("Do not modify global MNE settings."),
    )
    assert ct.subjects_dir is None
    assert ct.get_datatype_items("subject") == []
    expected = ct.bids_root / "derivatives" / "freesurfer"
    if nested:
        expected /= "subjects"
        expected.mkdir(parents=True)
    reloaded = Controller(config_path=ct.config_path, settings=ct.settings)
    assert os.environ["SUBJECTS_DIR"] == str(expected)
    assert reloaded.bids_root == ct.bids_root
    assert ct.ensure_subjects_dir(False) == expected
    assert ct.subjects_dir == expected
    assert os.environ["SUBJECTS_DIR"] == str(expected)
    assert mne.get_config("SUBJECTS_DIR", home_dir=tmp_path) == str(expected)
    assert mne.utils.get_subjects_dir() == expected
    assert mne.utils.get_subjects_dir(external) == external
    assert mne_config.read_bytes() == original_config
    assert mne.get_config("SUBJECTS_DIR", home_dir=tmp_path, use_env=False) == str(
        external
    )
    assert ct.settings.get("subjects_dir") == external
    custom = ct.deriv_root / "custom"
    custom.mkdir()
    ct.deriv_root = custom
    assert ct.subjects_dir == expected
    ct.deriv_root = external
    assert ct.ensure_subjects_dir(False) == expected
    assert not (external / "freesurfer").exists()
    for folder in ("mri", "surf", "label"):
        (expected / "sub-01" / folder).mkdir(parents=True)
    assert ct.get_datatype_items("subject") == ["sub-01"]
    ct.subjects_dir = expected
    ct.subjects_dir = external
    assert ct.ensure_subjects_dir(False) == external
    assert os.environ["SUBJECTS_DIR"] == str(external)
    assert ct.parameter("subjects_dir", "unused") == external
    assert ct.get_datatype_items("subject") == []
    reloaded = Controller(config_path=ct.config_path, settings=ct.settings)
    assert reloaded.subjects_dir == external
    missing = tmp_path / "missing-subjects"
    with pytest.raises(ValueError, match="subjects_dir"):
        ct.subjects_dir = missing
    assert ct.subjects_dir == external
    assert os.environ["SUBJECTS_DIR"] == str(external)
    assert not missing.exists()

    original_root = ct.bids_root
    other_dataset = tmp_path / "other-dataset"
    other_dataset.mkdir()
    ct.bids_root = other_dataset
    assert ct.subjects_dir is None
    assert os.environ["SUBJECTS_DIR"] == str(
        other_dataset / "derivatives" / "freesurfer"
    )
    ct.subjects_dir = expected
    ct.bids_root = original_root
    assert ct.subjects_dir == external
    assert os.environ["SUBJECTS_DIR"] == str(external)
    external.rmdir()
    with pytest.raises(RuntimeError, match="FreeSurfer subjects directory"):
        ct.ensure_subjects_dir(False)
    assert not external.exists()
    assert os.environ["SUBJECTS_DIR"] == str(external)
    assert ct.get_datatype_items("subject") == []
    # Interactively, the dataset-local directory can replace a missing one.
    assert ct.ensure_subjects_dir() == expected
    assert os.environ["SUBJECTS_DIR"] == str(expected)
    assert ct.get_datatype_items("subject") == ["sub-01"]
    assert mne_config.read_bytes() == original_config


def test_load_missing_plugin_metadata(ct, tmp_path, monkeypatch):
    broken_dir = tmp_path / "broken_plugin"
    broken_dir.mkdir()
    (broken_dir / "broken_plugin.py").write_text("raise AttributeError('x')\n")
    (broken_dir / "broken_plugin_config.json").write_text("{}")
    imported_nodes = {"nodes": {"input": {"name": "Input-0"}}, "connections": {}}
    import_payload = {
        "node_config": imported_nodes,
        "plugin_meta": {
            "missing_plugin": {
                "plugin_github": "https://github.com/org/missing_plugin",
                "plugin_type": "github",
            },
            "broken_plugin": {
                "config_path": str(broken_dir / "broken_plugin_config.json"),
                "plugin_type": "path",
            },
        },
        "parameters": {"test_func1": {"a": 12}},
    }
    import_path = tmp_path / "pipeline_import_missing_module.json"
    with open(import_path, "w") as file:
        json.dump(import_payload, file, indent=4, cls=TypedJSONEncoder)

    messages = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention",
        lambda message, *args, **kwargs: messages.append(message),
    )

    ct.config_path = import_path

    # Missing packages are reported once and nothing is installed. A plugin that
    # fails to load is reported separately and doesn't stop the loading.
    assert len(messages) == 2
    assert "missing_plugin" in messages[0]
    assert "broken_plugin" in messages[1]
    assert set(ct.missing_plugins) == {"missing_plugin", "broken_plugin"}
    assert ct.get("plugin_meta")["missing_plugin"]["plugin_type"] == "github"
    assert ct.get("node_config") == imported_nodes


@pytest.mark.parametrize("with_script", [False, True])
def test_expose_plugin_functions(tmp_path, monkeypatch, with_script):
    """Metadata exposes submodule functions; plugin/script overrides take precedence."""
    from types import ModuleType

    import mne

    plugin = ModuleType("submodule_plugin")
    script_path = None
    if with_script:
        script_path = tmp_path / "submodule_plugin.py"
        script_path.write_text("from mne import *\n", encoding="utf-8")
        plugin.__file__ = str(script_path)
        exec(  # noqa: S102
            compile(script_path.read_text(), str(script_path), "exec"), plugin.__dict__
        )
    assert not hasattr(plugin, "make_watershed_bem")
    functions = {
        "make_watershed_bem": {"module_name": "mne.bem", "class_name": None},
        "read_bem_surfaces": {"module_name": "mne", "class_name": None},
        "Raw.filter": {"module_name": "mne.io", "class_name": "Raw"},
        # E.g. a function from a newer MNE version than the installed one.
        "not_in_mne": {"module_name": "mne", "class_name": None},
    }

    unavailable = Controller._expose_plugin_functions(plugin, functions, script_path)

    assert unavailable == ["not_in_mne"]

    assert plugin.make_watershed_bem is mne.bem.make_watershed_bem
    assert plugin.read_bem_surfaces is mne.read_bem_surfaces
    assert not hasattr(plugin, "Raw.filter")

    def wrapper():
        return "plugin override"

    override = ModuleType("override_plugin")
    override_script = tmp_path / "override_plugin.py"
    override_script.write_text("", encoding="utf-8")
    override.__file__ = str(override_script)
    if with_script:
        override.__path__ = [str(tmp_path)]
        script_module = ModuleType("override_plugin.override_plugin")
        script_module.make_watershed_bem = wrapper
        monkeypatch.setitem(sys.modules, script_module.__name__, script_module)
    else:
        override.make_watershed_bem = wrapper
    Controller._expose_plugin_functions(
        override,
        {"make_watershed_bem": functions["make_watershed_bem"]},
        override_script,
    )
    assert override.make_watershed_bem is wrapper


def test_defer_library_functions(tmp_path, monkeypatch):
    """Library modules are imported when a function is used, not on loading."""
    from types import ModuleType

    (tmp_path / "slow_library.py").write_text(
        "def available():\n    return 1\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(tmp_path)
    plugin = ModuleType("library_plugin")
    functions = {
        name: {"module_name": "slow_library", "api_reference": f"slow_library:{name}"}
        for name in ("available", "removed")
    }
    only_available = {"available": functions["available"]}

    # Loading a plugin again must not import its functions either.
    for _ in range(2):
        assert not Controller._expose_plugin_functions(plugin, only_available, None)
        assert "slow_library" not in sys.modules
    assert plugin.available() == 1
    monkeypatch.delitem(sys.modules, "slow_library")

    plugin = ModuleType("library_plugin")
    assert Controller._expose_plugin_functions(plugin, functions, None) == ["removed"]

    # A missing dependency of the library is found on loading, not on first use.
    (tmp_path / "broken_library.py").write_text(
        "import not_installed_dependency\n\n\ndef func():\n    return 1\n",
        encoding="utf-8",
    )
    broken = {
        "func": {
            "module_name": "broken_library",
            "api_reference": "broken_library:func",
        }
    }
    plugin = ModuleType("library_plugin")
    assert Controller._expose_plugin_functions(plugin, broken, None) == ["func"]
    assert not hasattr(plugin, "func")


def test_codegen_submodule_function_executes(ct, monkeypatch):
    """Generated plugin calls resolve to the configured submodule function."""
    import json
    from types import ModuleType
    from unittest.mock import Mock

    from mne.bem import make_watershed_bem

    import mne_nodes
    from mne_nodes.backend.code_generation import CodeGenerator

    plugin = ModuleType("bem_plugin")
    func_meta = {
        "inputs": {"subject": {"accepted_ports": ["subject"], "optional": False}},
        "outputs": {},
        "parameters": {},
        "target": "file",
        "module_name": "mne.bem",
        "class_name": None,
    }
    ct.load_plugin(
        plugin, "bem_plugin", {"config_path": {"make_watershed_bem": func_meta}}
    )
    assert plugin.make_watershed_bem is make_watershed_bem
    selected_items = ct.get_datatype_items("eeg")
    selected_items = (
        selected_items[:2] if len(selected_items) > 1 else selected_items * 2
    )
    ct.set("selected_inputs", {"eeg": selected_items})
    node_sequence = {
        "file": [
            {
                "name": "make_watershed_bem",
                "class": "FunctionNode",
                "inputs": {"subject": ["Input-0"]},
                "outputs": {},
                "checked": False,
                "function_meta": ct.get_function_meta("make_watershed_bem"),
            }
        ],
        "group": [],
    }
    generator = CodeGenerator(ct, node_sequence)
    notebook = json.loads(generator.jupyter_notebook)
    notebook_code = "\n".join(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    )
    # One cell per item and node, with a heading each
    function_cells = [
        cell
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
        and "make_watershed_bem(" in "".join(cell["source"])
    ]
    assert len(function_cells) == len(selected_items)
    headings = [
        "".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "markdown"
    ]
    # With the summary of the function's docstring
    node_heading = "#### `make_watershed_bem`\n\nCreate BEM surfaces using the"
    assert sum(h.startswith(node_heading) for h in headings) == len(selected_items)
    assert sum(heading.startswith("### Item ") for heading in headings) == len(
        selected_items
    )
    compile(notebook_code, "<generated-notebook>", "exec")

    watershed = Mock()
    monkeypatch.setattr(plugin, "make_watershed_bem", watershed)
    monkeypatch.setattr(ct, "load_recording_subject", lambda bp: "fsaverage")
    monkeypatch.setattr("mne_nodes.backend.controller.Controller", lambda **kwargs: ct)
    monkeypatch.setattr(mne_nodes, "gui_mode", False)
    # The notebook loads the pipeline from its file.
    monkeypatch.setattr(ct, "ensure_config_path", lambda interactive: ct.config_path)

    notebook_namespace = {}
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            exec(  # noqa: S102
                compile("".join(cell["source"]), "<generated-notebook-cell>", "exec"),
                notebook_namespace,
            )

    assert watershed.call_count == len(selected_items)
    assert all(
        call.kwargs == {"subject": "fsaverage"} for call in watershed.call_args_list
    )


@pytest.mark.parametrize("save_as_method", ["save_config_as", "export_pipeline"])
def test_config_file_actions_roundtrip(ct, tmp_path, monkeypatch, save_as_method):
    """New, save, save-as/export and load preserve the complete pipeline state."""
    new_config_path = tmp_path / "new_config.json"
    export_path = tmp_path / "pipeline_roundtrip.json"
    ct.new_config(new_config_path)
    ct.set("name", "draft")
    roundtrip_nodes = {
        "nodes": {"input": {"name": "Input-0"}, "filter": {"name": "test_filter"}},
        "connections": {"conn_0": {"source": "Input-0", "target": "filter"}},
    }
    roundtrip_parameters = {
        "test_filter": {"l_freq": 1.0, "h_freq": 40.0},
        "test_epochs": {"tmin": -0.2, "tmax": 0.5},
    }
    ct.set("parameters", roundtrip_parameters)
    ct.set("node_config", roundtrip_nodes)

    ct.save_config()
    assert json.loads(new_config_path.read_text(encoding="utf-8"))["name"] == "draft"
    requests = []

    def save_path(*args, **kwargs):
        requests.append(kwargs)
        return export_path

    monkeypatch.setattr("mne_nodes.backend.controller.get_user_input", save_path)
    getattr(ct, save_as_method)()
    assert len(requests) == 1
    assert requests[0]["input_type"] == "file_new"
    assert ct.config_path == export_path
    assert json.loads(export_path.read_text(encoding="utf-8"))["name"] == "draft"

    ct.set("parameters", {})
    ct.set("node_config", {})
    ct.load_config(export_path)

    assert ct.get("name") == "draft"
    assert ct.get("parameters") == roundtrip_parameters
    assert ct.get("node_config") == roundtrip_nodes

    saved_config = export_path.read_bytes()
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input", lambda *args, **kwargs: None
    )
    assert ct.new_config() is None
    assert getattr(ct, save_as_method)() is None
    assert ct.config_path == export_path
    assert export_path.read_bytes() == saved_config
    assert ct.get("parameters") == roundtrip_parameters
    assert ct.get("node_config") == roundtrip_nodes


@pytest.mark.timeout(180)
@pytest.mark.parametrize("storage", ["memory", "local", "external"])
def test_codegen_pipeline(qtbot, tmp_path, monkeypatch, settings, storage):
    from mne_nodes.backend.code_generation import CodeGenerator, export_project
    from mne_nodes.gui.node.node_viewer import NodeViewer
    from tests.conftest import _add_complex_nodes, create_test_controller

    monkeypatch.setattr(Controller, "load_recent_plugins", lambda self: self.plugins)
    ct = create_test_controller(
        settings=settings, tmp_path=tmp_path, monkeypatch=monkeypatch
    )
    default_plugin = next(iter(ct.plugins))
    for function_meta in ct.function_meta.values():
        function_meta.setdefault("class_name", None)
        function_meta.setdefault("plugin_name", default_plugin)

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    _add_complex_nodes(viewer)
    if storage != "memory":
        # A second node of the same function saves its own result.
        second = viewer.add_function_node("test_filter")
        viewer.node(node_name="test_filter").output(port_name="raw").connect_to(
            second.input(port_name="raw")
        )
        epochs = viewer.node(node_name="test_epochs").input(port_name="raw")
        first = viewer.node(node_name="test_filter").output(port_name="raw")
        epochs.disconnect_from(first)
        second.output(port_name="raw").connect_to(epochs)

    eeg_files = []
    for extension in (".vhdr", ".edf", ".bdf", ".set"):
        eeg_files = sorted(ct.bids_root.rglob(f"*_eeg{extension}"))
        if len(eeg_files) > 0:
            break
    assert len(eeg_files) > 0, "tiny_bids fixture should provide at least one EEG file"

    if storage == "external":
        external = tmp_path / "separate-derivatives"
        external.mkdir()
        ct.deriv_root = external
    derivative_root = ct.ensure_deriv_root()
    ct.set("selected_inputs", {"eeg": [eeg_files[0].name]})
    ct.flush()

    node_sequence = viewer.get_node_sequence([viewer.input_node])
    for sequence in node_sequence.values():
        for node in sequence:
            node["checked"] = storage != "memory"
            node["save_outputs"] = list(node["outputs"]) * node["checked"]

    validation_config_path = Path(__file__).parent / "validation_functions_config.json"
    script_path = tmp_path / "generated_pipeline.py"

    env = os.environ.copy()
    env["MPLBACKEND"] = "Agg"

    def run_pipeline(sequence=node_sequence, _input_node=None):
        generated_code = CodeGenerator(ct, sequence).code
        # Load the test plugin instead of the plugins of this device.
        generated_code = (
            "from mne_nodes.backend.controller import Controller\n"
            "Controller.load_recent_plugins = lambda self: self.plugins\n"
            + re.sub(
                r"(?m)^(pipeline = Pipeline\(.*\))$",
                rf"\1\npipeline.ct.load_plugin_path({validation_config_path.as_posix()!r})",
                generated_code,
            )
        )
        script_path.write_text(generated_code, encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True,
            text=True,
            env=env,
            timeout=180,
            check=False,
        )
        assert completed.returncode == 0, (
            "Generated script failed.\n"
            f"STDOUT:\n{completed.stdout}\n"
            f"STDERR:\n{completed.stderr}"
        )

    # A run needn't be of the pipeline opened last, e.g. in the welcome tour,
    # and keeps the device settings.
    other_pipeline = tmp_path / "other_pipeline.json"
    ct.settings.set("config_path", other_pipeline)
    run_pipeline()
    assert ct.settings.get("config_path") == other_pipeline
    assert ct.settings.get("deriv_root") == derivative_root
    ct.settings.set("config_path", ct.config_path)
    if storage == "memory":
        # The script shows the analysis, not its bookkeeping.
        script = script_path.read_text(encoding="utf-8")
        assert "test_epochs(" in script
        assert "_prov" not in script
        ct.settings.set("free_memory_early", True)
        run_pipeline()
        ct.settings.set("free_memory_early", False)
        assert "\n    del " in script_path.read_text(encoding="utf-8")
        import importlib.metadata
        import platform
        import shutil

        plugin_dir = tmp_path / "validation_plugin"
        plugin_dir.mkdir()
        for path in (
            validation_config_path,
            validation_config_path.with_name("validation_functions.py"),
        ):
            shutil.copy2(path, plugin_dir / path.name)
        metadata = ct._config["plugin_meta"]["validation_functions"]
        metadata["config_path"] = plugin_dir / validation_config_path.name
        metadata["script_path"] = plugin_dir / "validation_functions.py"
        for sequence in node_sequence.values():
            for node in sequence:
                node["checked"] = True
                node["save_outputs"] = list(node["outputs"])
        environment = {
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
            "packages": {"mne-nodes": importlib.metadata.version("mne-nodes")},
        }
        archive_path = export_project(
            ct,
            node_sequence,
            tmp_path / "project.zip",
            {},
            environment_lock=("mne-nodes==1\n", json.dumps(environment)),
        )
        project_dir = tmp_path / "project"
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(project_dir)
        project_env = {**env, "MNENODES_BIDS_ROOT": str(ct.bids_root)}
        completed = subprocess.run(
            [sys.executable, str(project_dir / "pipeline.py")],
            capture_output=True,
            text=True,
            env=project_env,
            timeout=180,
            check=False,
        )
        assert completed.returncode == 0, (
            f"Exported project failed.\n{completed.stdout}\n{completed.stderr}"
        )
        assert list((project_dir / "derivatives").rglob("*_epo.fif"))

        missing_path = tmp_path / "missing 'pipeline'.json"
        script = script_path.read_text(encoding="utf-8")
        script = script.replace(str(ct.config_path), str(missing_path))
        script_path.write_text(script, encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True,
            text=True,
            env=env,
            timeout=180,
            check=False,
        )
        assert completed.returncode != 0
        assert f"Pipeline file not found: {missing_path}" in completed.stderr
    if storage != "memory":
        import mne
        from mne_bids import get_bids_path_from_fname

        # Derivatives are saved in the format of their write function.
        source = get_bids_path_from_fname(eeg_files[0]).update(
            root=derivative_root, extension=".fif", check=False
        )
        epochs_path = source.copy().update(suffix="epo", description="testEpochs")
        epochs_path = epochs_path.fpath
        evoked_path = source.copy().update(suffix="ave", description="testEvokeds")
        evoked_path = evoked_path.fpath
        for label in ("testFilter", "testFilter1"):
            assert source.copy().update(suffix="raw", description=label).fpath.is_file()
        assert epochs_path.is_file()
        assert evoked_path.is_file()
        assert len(mne.read_epochs(epochs_path)) > 0
        assert len(mne.read_evokeds(evoked_path)) > 0
        # The derivatives are described following BIDS.
        description = json.loads(
            (derivative_root / "dataset_description.json").read_text()
        )
        assert description["DatasetType"] == "derivative"
        sidecar = json.loads(epochs_path.with_suffix(".json").read_text())
        recording = eeg_files[0].relative_to(ct.bids_root).as_posix()
        assert sidecar["Sources"] == [f"bids:raw:{recording}"]

    if storage == "local":
        # Saved results are kept on a rerun, but overwritten if a parameter of
        # their node or a previous node changed.
        saved = epochs_path.stat().st_mtime_ns
        run_pipeline()
        assert epochs_path.stat().st_mtime_ns == saved
        ct.set_parameter("l_freq", 1.0, "test_filter")
        ct.flush()
        run_pipeline()
        assert epochs_path.stat().st_mtime_ns != saved
        saved = epochs_path.stat().st_mtime_ns
        viewer.node(node_name="test_epochs").setChecked(True)
        evokeds = viewer.node(node_name="test_evokeds")
        evokeds.parameter_guis["conditions"].value = [
            next(iter(mne.read_epochs(epochs_path).event_id))
        ]
        monkeypatch.setattr(viewer, "run_sequence", run_pipeline)
        sequence = viewer.update_changed_nodes()
        assert [node["name"] for node in sequence["file"]] == [
            "test_evokeds",
            "test_plot_evokeds",
        ]
        assert epochs_path.stat().st_mtime_ns == saved


# ToDo: add a test about accessing config-variables with .get from Base-Widgets with permanent reference

# ToDo: add a test about accessing and modifying config from multiple processes without data loss or race conditions


def test_plugin_paths_stay_on_device(ct, tmp_path, make_plugin, monkeypatch):
    """Plugin folders are device settings; the pipeline stores plugin versions."""
    plugin_name = "relocate_plugin"
    config_path, script_path = make_plugin(tmp_path / "new_location", plugin_name)
    with script_path.open("a", encoding="utf-8") as file:
        file.write('__version__ = "1.0"\n')
    missing_path = tmp_path / "old_location" / f"{plugin_name}_config.json"
    messages = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention",
        lambda message, *args, **kwargs: messages.append(message),
    )
    prompts = []

    def relocate(*args, **kwargs):
        prompts.append(True)
        return config_path.parent

    monkeypatch.setattr("mne_nodes.backend.controller.get_user_input", relocate)

    ct.load_plugin_path(missing_path)
    assert prompts == [True]
    assert ct.get("plugin_meta")[plugin_name] == {
        "plugin_type": "path",
        "version": "1.0",
    }
    device_paths = ct.settings.get("plugin_config")[plugin_name]
    assert Path(device_paths["config_path"]) == config_path
    assert Path(device_paths["script_path"]) == script_path

    # Another device saved a newer version, and older versions saved a path.
    ct.set_dict_value(
        "plugin_meta",
        plugin_name,
        {"plugin_type": "path", "version": "2.0", "config_path": str(missing_path)},
    )
    messages.clear()
    ct.load_recent_plugins()
    assert prompts == [True]
    assert ct.get("plugin_meta")[plugin_name] == {
        "plugin_type": "path",
        "version": "1.0",
    }
    assert any("2.0 in the pipeline, 1.0 on this device" in m for m in messages)


@pytest.mark.parametrize("already_relocated", [False, True])
def test_relocated_plugin_identity_survives_restart(
    ct, tmp_path, make_plugin, monkeypatch, already_relocated
):
    """A declared display name replaces its legacy path registration only once."""
    config_path, script_path = make_plugin(tmp_path / "relocated", "legacy_plugin")
    (config_path.parent / "__init__.py").write_text(
        f'PLUGIN_NAME = "display-plugin"\nCONFIG_PATH = {str(config_path)!r}\n',
        encoding="utf-8",
    )
    stale = tmp_path / "missing" / config_path.name
    meta = {
        "plugin_type": "path",
        "config_path": stale,
        "script_path": stale.with_name(script_path.name),
    }
    ct.set("plugin_meta", {"legacy_plugin": meta})
    if already_relocated:
        ct.set_dict_value(
            "plugin_meta", "display-plugin", {**meta, "config_path": config_path}
        )
        ct.settings.set(
            "plugin_config",
            {
                "display-plugin": {
                    "config_path": config_path,
                    "script_path": script_path,
                }
            },
        )
    prompts = []

    def relocate(*args, **kwargs):
        prompts.append(True)
        return config_path

    monkeypatch.setattr("mne_nodes.backend.controller.get_user_input", relocate)
    ct.load_recent_plugins()
    assert prompts == ([] if already_relocated else [True])
    assert set(ct.get("plugin_meta")) == {"display-plugin"}
    assert set(ct.plugins) >= {"display-plugin"}
    assert "legacy_plugin" not in ct.plugins

    from mne_nodes.backend.controller import Controller
    from mne_nodes.backend.settings import Settings

    ct.flush()  # MainWindow flushes the project when closing.
    restarted = Controller(config_path=ct.config_path, settings=Settings())
    assert set(restarted.get("plugin_meta")) == {"display-plugin"}
    assert set(restarted.plugins) == {"display-plugin"}
    assert prompts == ([] if already_relocated else [True])


def test_codegen_multi_type_read_write(ct, caplog, tmp_path, monkeypatch):
    import json
    import logging

    from mne_nodes.backend.code_generation import CodeGenerator

    plugin_name = next(iter(ct.plugins), "mne")

    # Read/write functions come from the built-in I/O registry by port name,
    # even though the test plugin defines functions with the same names.
    ct.function_meta["grand_average"] = {
        "inputs": {
            "all_inst": {
                "accepted_ports": ["all_inst", "evoked", "evokeds", "tfr"],
                "optional": False,
                "read_kwargs": {"proj": False},
            }
        },
        "parameters": {},
        "outputs": {
            "grand_average": {
                "accepted_ports": ["grand_average", "evoked", "evokeds", "tfr"],
                "write_kwargs": {"overwrite": True},
            }
        },
        "target": "group",
        "category": "sensor_space",
        "sub_category": None,
        "class_name": None,
        "module_name": "mne",
        "plugin": plugin_name,
    }

    ct.set("selected_inputs", {"subject": ["sub-01", "sub-02"]})

    node_sequence = {
        "file": [],
        "group": [
            {
                "name": "grand_average",
                "class": "FunctionNode",
                "inputs": {"all_inst": ["test_evokeds"]},
                "input_ports": {"all_inst": ["evoked"]},
                "outputs": {"grand_average": ["evoked"]},
                "output_ports": {"grand_average": ["evoked"]},
                "checked": True,
                "function_meta": ct.function_meta["grand_average"],
            }
        ],
    }

    def resolved(func_inputs=None):
        node = node_sequence["group"][0]
        read, fields, _ = CodeGenerator.resolve_read(
            ct, "grand_average", "all_inst", node
        )
        write, out_fields = CodeGenerator.resolve_write(
            ct, "grand_average", "grand_average", node, func_inputs or {}
        )
        return read.function, fields, write.function, out_fields

    gen = CodeGenerator(ct, node_sequence)
    code = gen.code
    # Loading and saving resolve the I/O functions when the script runs.
    assert (
        "    evoked = group.load('grand_average', 'all_inst', 'test_evokeds:evoked')\n"
        "    grand_average = nodes.grand_average(all_inst=evoked)\n"
        "    group.save(grand_average)\n"
    ) in code
    assert "import mne" not in code and "read_kwargs" not in code
    read, fields, write, out_fields = resolved()
    assert (read, write) == ("read_evokeds", "write_evokeds")
    assert fields["suffix"] == out_fields["suffix"] == "ave"
    notebook = json.loads(gen.jupyter_notebook)
    code_cells = [
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    ]
    assert len([c for c in code_cells if "grand_average(all_inst=" in c]) == 2
    compile("\n".join(code_cells), "<generated-group-notebook>", "exec")

    # The connected data type decides how a multi-type input is loaded and saved.
    node = node_sequence["group"][0]
    node["input_ports"] = {"all_inst": ["tfr"]}
    node["output_ports"] = {"grand_average": ["tfr"]}
    code = CodeGenerator(ct, node_sequence).code
    assert "tfr = group.load('grand_average', 'all_inst', 'test_evokeds:tfr')" in code
    read, fields, write, out_fields = resolved({"all_inst": "tfr"})
    assert (read, write) == ("read_tfrs", "write_tfrs")
    assert (fields["suffix"], out_fields["extension"]) == ("tfr", ".h5")

    # A port can set the file format, e.g. for source estimates of any kind.
    # Suffixes are alphanumeric following BIDS.
    output_meta = ct.function_meta["grand_average"]["outputs"]["grand_average"]
    output_meta.update(write="SourceEstimate.save", extension=".h5")
    _, _, write, out_fields = resolved({"all_inst": "tfr"})
    assert write == "SourceEstimate.save"
    assert (out_fields["suffix"], out_fields["extension"]) == ("grandaverage", ".h5")

    node["inputs"] = {"all_inst": ["unknown_node"]}
    node["input_ports"] = {"all_inst": ["unknown_port"]}
    with caplog.at_level(logging.WARNING, logger="mne_nodes"):
        CodeGenerator(ct, node_sequence)
    assert any("not valid" in record.message for record in caplog.records)

    ct.function_meta["grand_average"]["inputs"]["extra"] = {
        "accepted_ports": ["evoked"],
        "optional": True,
    }
    # Unconnected optional inputs are omitted from the call, connected ones passed.
    node["inputs"] = {"all_inst": ["test_evokeds"], "extra": []}
    node["input_ports"] = {"all_inst": ["evoked"], "extra": []}
    code = CodeGenerator(ct, node_sequence).code
    assert "grand_average(all_inst=evoked)\n" in code
    node["inputs"]["extra"] = ["test_evokeds"]
    node["input_ports"]["extra"] = ["evoked"]
    code = CodeGenerator(ct, node_sequence).code
    assert "grand_average(all_inst=evoked, extra=evoked)\n" in code
    quoted_path = tmp_path / "pipeline's config.json"
    monkeypatch.setattr(ct, "ensure_config_path", lambda interactive: quoted_path)
    code = CodeGenerator(ct, node_sequence).code
    assert f'pipeline = Pipeline(r"{quoted_path}")' in code
    compile(code, "<quoted-pipeline-path>", "exec")
