"""Associated empty-room inputs and the recording data overview."""

import shutil
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mne_bids import BIDSPath

from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.data_overview import DataAvailability, discover_data_overview
from mne_nodes.backend.empty_room import _read_date, find_empty_room
from tests._test_utils import run_generated
from tests.conftest import copy_tiny_bids


@pytest.fixture
def meg_associations(ct):
    """MEG recordings with a real AssociatedEmptyRoom sidecar, without signal data."""
    first = BIDSPath(
        root=ct.bids_root,
        subject="01",
        task="test",
        run="01",
        datatype="meg",
        suffix="meg",
        extension=".fif",
    )
    second = first.copy().update(run="02")
    # The empty-room recording of tiny_bids
    empty_room = first.copy().update(
        subject="emptyroom", session="20021203", task="noise", run=None
    )
    import json

    for path in (first, second, empty_room):
        path.directory.mkdir(parents=True, exist_ok=True)
        path.fpath.touch()
    for path in (first, second):
        path.copy().update(extension=".json").fpath.write_text(
            json.dumps(
                {
                    "AssociatedEmptyRoom": empty_room.fpath.relative_to(
                        ct.bids_root
                    ).as_posix()
                }
            ),
            encoding="utf-8",
        )
    return first, second, empty_room


def test_empty_room_by_date(tmp_path):
    """Without an association, the dates decide as in MNE-BIDS, read only once."""
    root = tmp_path / "bids"
    copy_tiny_bids(root)
    session = root / "sub-emptyroom" / "ses-20021203"
    recording = BIDSPath(root=root, subject="02", session="meg", task="audvis")
    recording.update(datatype="meg", suffix="meg", extension=".fif")
    # Their sessions are no dates, so those in the scans files are used.
    for name, day in (("a", "2002-11-01"), ("b", "2002-12-04"), ("c", "2003-02-01")):
        copy = root / "sub-emptyroom" / f"ses-{name}"
        shutil.copytree(session, copy)
        for path in list(copy.rglob("*_ses-*")):
            path = path.rename(path.with_name(path.name.replace("20021203", name)))
            if path.name.endswith("_scans.tsv"):
                file = f"meg/sub-emptyroom_ses-{name}_task-noise_meg.fif"
                path.write_text(f"filename\tacq_time\n{file}\t{day}T12:00:00Z\n")
    shutil.rmtree(session)
    expected = recording.find_empty_room()
    assert expected.session == "b"
    assert find_empty_room(recording) == expected
    misses = _read_date.cache_info().misses
    assert find_empty_room(recording) == expected
    assert _read_date.cache_info().misses == misses


def test_empty_room_association(ct, meg_associations, monkeypatch):
    """Empty-room data is associated with recordings, never selected directly."""
    first, second, empty_room = meg_associations
    assert ct.resolve_empty_room(first) == empty_room
    assert ct.get_datatype_items("emptyroom") == [empty_room.basename]
    assert empty_room.basename not in ct.get_datatype_items("meg")
    assert "emptyroom" not in ct.get_all_datatype_items()
    assert "raw_er" not in ct.get_all_datatype_items()
    ct.input_selection_changed([first.basename, second.basename], "meg")
    assert "raw_er" not in ct.input_output_availability()
    assert ct.selected_recordings() == [first, second]
    groups = ct.get_group_by("subject")
    assert "emptyroom" not in groups
    # The crosstalk file is no recording.
    assert [path.task for path in groups["02"]] == ["audvis"]
    ct.set("selected_inputs", {"emptyroom": [empty_room.basename]})
    ct.discard_legacy_segmentation_checks()
    assert not ct.selected_recordings()
    # Missing, non-MEG and mixed associations are reported as unavailable.
    ct.set("selected_inputs", {})
    assert "raw_er" in ct.input_output_availability()
    ct.input_selection_changed([first.basename], "meg")
    assert "raw_er" not in ct.input_output_availability()
    eeg = ct.get_datatype_items("eeg")[0]
    ct.input_selection_changed([eeg], "eeg")
    assert "participant MEG" in ct.input_output_availability()["raw_er"]
    ct.input_selection_changed([], "eeg")
    empty_room.fpath.unlink()
    assert "raw_er" in ct.input_output_availability()
    with pytest.raises(FileNotFoundError):
        ct.load_raw_er(first)
    empty_room.fpath.touch()
    # Single and grouped loads always read the associated empty-room file.
    read = Mock(side_effect=lambda path: ({"path": path}, {}))
    monkeypatch.setattr(ct, "load_raw", read)
    expected = {"path": empty_room}
    assert ct.load_raw_er(first) == expected
    assert ct.load_raw_er([first, second]) == [expected, expected]
    assert all(call.args == (empty_room,) for call in read.call_args_list)
    second.copy().update(extension=".json").fpath.write_text(
        '{"AssociatedEmptyRoom": "sub-emptyroom/meg/sub-emptyroom_task-noise_meg.fif"}',
        encoding="utf-8",
    )
    ct.input_selection_changed([first.basename, second.basename], "meg")
    assert "raw_er" in ct.input_output_availability()


@pytest.mark.parametrize("target", ["file", "group"])
@pytest.mark.parametrize("empty_first", [False, True])
def test_codegen_routes_empty_room_to_raw_parameters(
    ct, meg_associations, monkeypatch, target, empty_first
):
    """Raw and empty-room streams cannot replace each other through alias matching."""
    first, second, empty_room = meg_associations
    if target == "file":
        ct.set("selected_inputs", {"meg": [first.basename, second.basename]})
    else:
        ct.set("custom_groups", {"recordings": [str(first.fpath), str(second.fpath)]})
        ct.set("selected_inputs", {"custom": ["recordings"]})
    nodes = []
    consumers = {}
    for name, port in (("consume_raw", "meg"), ("consume_noise", "raw_er")):
        meta = {
            "inputs": {"raw": {"accepted_ports": ["raw"]}},
            "outputs": {},
            "parameters": {},
            "class_name": None,
            "plugin": "empty_plugin",
        }
        ct.function_meta[name] = meta
        consumers[name] = Mock()
        nodes.append(
            {
                "name": name,
                "function_meta": meta,
                "inputs": {"raw": ["Input-0"]},
                "input_ports": {"raw": [port]},
                "outputs": {},
                "checked": False,
            }
        )
    if empty_first:
        nodes.reverse()
        meta = {
            "inputs": {"raw": {"accepted_ports": ["raw"]}},
            "outputs": {"raw": {}},
            "parameters": {},
            "class_name": None,
            "plugin": "empty_plugin",
        }
        ct.function_meta["process_noise"] = meta
        consumers["process_noise"] = lambda raw: "processed empty-room"
        nodes.insert(
            1,
            {
                "name": "process_noise",
                "function_meta": meta,
                "inputs": {"raw": ["Input-0"]},
                "input_ports": {"raw": ["raw_er"]},
                "outputs": {"raw": []},
                "checked": False,
            },
        )
    monkeypatch.setattr(
        ct,
        "load_raw",
        lambda items: (
            [path.basename for path in items]
            if isinstance(items, list)
            else items.basename,
            {},
        ),
    )
    monkeypatch.setitem(ct.plugins, "empty_plugin", SimpleNamespace(**consumers))
    ct.settings.set("keep_plots_open", False)
    run_generated(ct, CodeGenerator(ct, {target: nodes}))
    assert [call.kwargs["raw"] for call in consumers["consume_raw"].call_args_list] == (
        [first.basename, second.basename]
        if target == "file"
        else [[first.basename, second.basename]]
    )
    assert [
        call.kwargs["raw"] for call in consumers["consume_noise"].call_args_list
    ] == (
        [empty_room.basename, empty_room.basename]
        if target == "file"
        else [[empty_room.basename, empty_room.basename]]
    )


def test_conditional_associated_ports_preserve_connections(nodeviewer, monkeypatch):
    node = nodeviewer.input_node
    ct = nodeviewer.ct
    original = ct.get_datatype_items
    available = False

    def items(datatype):
        if datatype in ("subject", "emptyroom"):
            return ["auxiliary-data"] if available else []
        return original(datatype)

    monkeypatch.setattr(ct, "get_datatype_items", items)
    ct.refresh_input_outputs()
    subject = node.output(port_name="subject")
    empty_room = node.output(port_name="raw_er")
    assert subject.isVisible() and not subject.isEnabled()
    assert empty_room.isVisible() and not empty_room.isEnabled()
    assert "raw" in empty_room.accepted_ports
    function = nodeviewer.node(node_name="test_filter")
    target = function.input(port_name="raw")
    empty_room.connect_to(target)
    available = True
    ct.refresh_input_outputs()
    assert not subject.isEnabled()
    assert not empty_room.isEnabled()  # Dataset presence is not a recording selection.
    available = False
    ct.refresh_input_outputs()
    assert empty_room.connected(target)
    assert all(pipe.isVisible() for pipe in empty_room.connected_pipes.values())
    assert node.output(port_name="raw_er") is empty_room
    config = nodeviewer.to_dict()
    nodeviewer.load_nodes(config)
    restored = nodeviewer.input_node.output(port_name="raw_er")
    assert restored.isVisible() and not restored.isEnabled()
    assert len(restored.connected_ports) == 1
    available = True
    ct.refresh_input_outputs()
    assert len(restored.connected_ports) == 1


def test_empty_room_output_connects_as_raw(nodeviewer, meg_associations, monkeypatch):
    first, second, _empty_room = meg_associations
    ct = nodeviewer.ct
    node = nodeviewer.input_node
    node.update_widgets()
    ct.input_selection_changed([first.basename], "meg")
    output = node.output(port_name="raw_er")
    assert output.isVisible()
    assert output.isEnabled()
    raw_input = nodeviewer.node(node_name="test_filter").input(port_name="raw")
    assert nodeviewer._ports_can_connect(output, raw_input)
    # A run needs the data for at least one of the selected recordings.
    raw_input.clear_connections()
    output.connect_to(raw_input)
    started = []
    monkeypatch.setattr(
        nodeviewer, "run_sequence", lambda sequence, _node: started.append(sequence)
    )
    first.copy().update(extension=".json").fpath.unlink()
    ct.input_selection_changed([first.basename, second.basename], "meg")
    assert not output.isEnabled()
    assert nodeviewer.start_nodes([raw_input.node])
    assert len(started) == 1
    ct.input_selection_changed([first.basename], "meg")
    assert nodeviewer.start_nodes([raw_input.node]) is None
    assert len(started) == 1


def test_data_overview_inventory_and_association_errors(
    ct, meg_associations, monkeypatch
):
    first, _second, empty_room = meg_associations
    for subject in ("sub-01", "unassociated"):
        for folder in ("mri", "surf", "label"):
            (ct.ensure_subjects_dir(False) / subject / folder).mkdir(parents=True)
    anatomy = first.copy().update(
        datatype="anat", task=None, run=None, suffix="T1w", extension=".nii.gz"
    )
    anatomy.directory.mkdir(parents=True, exist_ok=True)
    anatomy.fpath.touch()
    before = ct.get("selected_inputs").copy()
    overview = discover_data_overview(ct)
    assert len(overview.inventory["FreeSurfer"]) == 2
    assert overview.inventory["Empty-room"] == [str(empty_room.fpath)]
    assert overview.inventory["Anatomy"] == [str(anatomy.fpath)]
    meg_rows = [
        row for row in overview.recordings if row["Recording"] == first.basename
    ]
    assert len(meg_rows) == 1
    assert meg_rows[0]["FreeSurfer subject"] == DataAvailability(
        "present", "FreeSurfer subject: sub-01"
    )
    for column, state in (
        ("Anatomy candidates", "present"),
        ("Empty-room", "present"),
        ("Transform", "missing"),
    ):
        availability = meg_rows[0][column]
        assert isinstance(availability, DataAvailability)
        assert availability.state == state
    assert all(row["Recording"] != empty_room.basename for row in overview.recordings)
    assert all(
        isinstance(row["Empty-room"], DataAvailability)
        and row["Empty-room"].state == "not_applicable"
        for row in overview.recordings
        if isinstance(row["Recording"], str) and row["Recording"].endswith("_eeg.vhdr")
    )
    assert ct.get("selected_inputs") == before
    monkeypatch.setattr(
        ct, "resolve_empty_room", Mock(side_effect=ValueError("ambiguous association"))
    )
    overview = discover_data_overview(ct)
    assert any(
        isinstance(row["Empty-room"], DataAvailability)
        and row["Empty-room"].state == "error"
        and "ambiguous association" in row["Empty-room"].description
        for row in overview.recordings
    )
