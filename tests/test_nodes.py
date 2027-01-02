import json
import math
import time
from copy import deepcopy
from pathlib import Path

import pytest
from qtpy.QtCore import QPointF, Qt, QTimer

from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.controller import OWN
from mne_nodes.backend.function_meta import expand_function_meta
from mne_nodes.backend.io import TypedJSONEncoder, type_json_hook
from mne_nodes.backend.parameter_links import (
    link_type,
    linked_parameters,
    set_links,
    sync_links,
)
from mne_nodes.gui.dialogs.pipeline_parameters import PipelineParametersDialog
from mne_nodes.gui.gui_utils import mouseDrag
from mne_nodes.gui.node.ports import Port
from tests.conftest import _add_complex_nodes


def test_input_outputs_require_selection(nodeviewer):
    """Associated outputs follow recording selection; anat has no checklist."""
    from mne_bids import get_bids_path_from_fname

    ct = nodeviewer.ct
    node = nodeviewer.input_node
    eeg = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    meg = eeg.copy().update(datatype="meg", suffix="meg", extension=".fif")
    meg.directory.mkdir(parents=True, exist_ok=True)
    meg.fpath.touch()
    anat = eeg.copy().update(
        datatype="anat", task=None, suffix="T1w", extension=".nii.gz"
    )
    anat.directory.mkdir(parents=True, exist_ok=True)
    anat.fpath.touch()
    node.update_widgets()
    ct.set("selected_inputs", {})
    ct.refresh_input_outputs()
    for datatype in ("eeg", "meg", "anat", "info", "event_id", "trans", "subject"):
        port = node.output(port_name=datatype)
        assert not port.isEnabled()
        assert port.toolTip()

    ct.input_selection_changed([eeg.basename], "eeg")
    assert node.output(port_name="eeg").isEnabled()
    assert not node.output(port_name="meg").isEnabled()
    assert node.output(port_name="anat").isEnabled()
    assert "anat" not in {
        node.input_widget.tab_widget.tabText(index)
        for index in range(node.input_widget.tab_widget.count())
    }
    assert not node.output(port_name="meg").isEnabled()
    ct.input_selection_changed([meg.basename], "meg")
    assert node.output(port_name="meg").isEnabled()
    ct.input_selection_changed([], "eeg")
    assert not node.output(port_name="eeg").isEnabled()
    assert node.output(port_name="meg").isEnabled()
    ct.input_selection_changed([], "meg")
    assert not node.output(port_name="meg").isEnabled()
    assert not node.output(port_name="anat").isEnabled()
    assert not node.output(port_name="info").isEnabled()
    ct.input_selection_changed([eeg.basename], "eeg")
    anat.fpath.unlink()
    ct.refresh_input_outputs()
    assert not node.output(port_name="anat").isEnabled()
    assert "missing" in node.output(port_name="anat").toolTip()
    tabs = {
        node.input_widget.tab_widget.tabText(index)
        for index in range(node.input_widget.tab_widget.count())
    }
    assert {"eeg", "Groups"} <= tabs
    for data_type in ("anat", "event_id", "info", "trans", "subject"):
        assert node.output(port_name=data_type).accepted_ports == [data_type]
        assert data_type not in tabs

    # Nodes Run doesn't include are dimmed, with the reason.
    for name, target in (("idle_file", "file"), ("idle_group", "group")):
        ct.function_meta[name] = {
            "inputs": {"raw": {"accepted_ports": ["raw"]}},
            "outputs": {},
            "parameters": {},
            "class_name": None,
            "plugin": "idle_plugin",
            "target": target,
        }
    file_node = nodeviewer.add_function_node("idle_file")
    group_node = nodeviewer.add_function_node("idle_group")
    nodeviewer.update_idle_nodes()
    assert file_node.idle_reason and group_node.idle_reason
    for function_node in (file_node, group_node):
        node.output(port_name="eeg").connect_to(function_node.input(port_name="raw"))
    ct.input_selection_changed([], "eeg")
    nodeviewer.update_idle_nodes()
    assert file_node.idle_reason and group_node.idle_reason
    ct.input_selection_changed([eeg.basename], "eeg")
    nodeviewer.update_idle_nodes()
    assert file_node.idle_reason is None
    assert group_node.idle_reason
    # Without groups, a report per recording leaves out their results.
    report = nodeviewer.add_function_node("html_report")
    contents = report.input(port_name="contents")
    ct.function_meta["idle_group"]["outputs"] = {"evoked": {"accepted_ports": []}}
    mean_node = nodeviewer.add_function_node("idle_group")
    raw_port, mean_port = (
        node.output(port_name="eeg"),
        mean_node.output(port_name="evoked"),
    )
    raw_port.connect_to(mean_node.input(port_name="raw"))
    mean_port.connect_to(contents)
    nodeviewer.update_idle_nodes()
    assert report.idle_reason
    raw_port.connect_to(contents)
    nodeviewer.update_idle_nodes()
    assert report.idle_reason is None
    assert contents.execution_connected_ports == [raw_port]
    assert mean_port.execution_connected_ports == []
    assert nodeviewer._node_target(report) == "file"
    ct.input_selection_changed([eeg.subject], "subject")
    nodeviewer.update_idle_nodes()
    assert group_node.idle_reason is None and report.idle_reason is None
    assert mean_port in contents.execution_connected_ports
    assert nodeviewer._node_target(report) == "group"


def test_same_root_refresh_preserves_selections_connections_and_output_settings(
    nodeviewer, monkeypatch
):
    """Rescanning the active dataset must not behave like switching datasets."""
    from mne_bids import get_bids_path_from_fname

    ct = nodeviewer.ct
    node = nodeviewer.input_node
    recording = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    ct.input_selection_changed([recording.basename], "eeg")
    ct.set("custom_groups", {"existing": [recording.basename]})
    derivative = ct.ensure_deriv_root()
    port = node.output(port_name="eeg")
    connections = list(port.connected_ports)
    assert connections
    anatomy = recording.copy().update(
        datatype="anat", task=None, suffix="T1w", extension=".nii.gz"
    )
    anatomy.directory.mkdir(parents=True, exist_ok=True)
    anatomy.fpath.touch()

    def unexpected_prompt(*args, **kwargs):
        pytest.fail("Reselecting the active root must not request a state reset.")

    monkeypatch.setattr("mne_nodes.backend.controller.ask_user", unexpected_prompt)
    ct.bids_root = ct.bids_root
    assert ct.get("selected_inputs")["eeg"] == [recording.basename]
    assert ct.get("custom_groups") == {"existing": [recording.basename]}
    assert ct.deriv_root == derivative
    assert node.output(port_name="eeg") is port
    assert port.connected_ports == connections
    assert port.isEnabled()
    assert node.output(port_name="anat") is not None


def test_rebuilding_input_checklists_removes_hidden_stale_selections(
    nodeviewer, caplog
):
    """A previous dataset's invisible checked files cannot block current outputs."""
    ct = nodeviewer.ct
    node = nodeviewer.input_node
    recording = ct.get_datatype_items("eeg")[0]
    ct.set(
        "selected_inputs",
        {
            "eeg": ["sub-absent_task-rest_eeg.vhdr", recording],
            "anat": ["sub-absent_T1w.nii.gz"],
        },
    )
    ct.refresh_input_outputs()
    assert not node.output(port_name="eeg").isEnabled()
    node.update_widgets()
    assert ct.get("selected_inputs")["eeg"] == [recording]
    assert not ct.get("selected_inputs")["anat"]
    assert node.output(port_name="eeg").isEnabled()
    assert node.output(port_name="info").isEnabled()
    assert "sub-absent_task-rest_eeg.vhdr" in caplog.text
    tabs = node.input_widget.tab_widget
    widget = next(
        tabs.widget(index)
        for index in range(tabs.count())
        if tabs.tabText(index) == "eeg"
    )
    widget.recording_list.clear_all()
    assert not node.output(port_name="eeg").isEnabled()
    widget.recording_list.select_all()
    assert ct.get("selected_inputs")["eeg"] == ct.get_datatype_items("eeg")
    assert node.output(port_name="eeg").isEnabled()
    tree = widget.recording_list
    tree.regex_edit.setText("[")
    tree.check_matching()
    assert ct.get("selected_inputs")["eeg"] == ct.get_datatype_items("eeg")
    tree.regex_edit.setText("sub-absent")
    tree.check_matching()
    assert ct.get("selected_inputs")["eeg"] == []
    tree.regex_edit.setText("^sub-.*_eeg")
    tree.check_matching()
    assert ct.get("selected_inputs")["eeg"] == ct.get_datatype_items("eeg")


def test_input_output_availability_tracks_all_selected_recordings(nodeviewer):
    """Mixed selections disable MRI outputs without destroying graph connections."""
    import mne
    from mne_bids import get_bids_path_from_fname

    from mne_nodes.backend.coregistration import trans_path

    ct = nodeviewer.ct
    node = nodeviewer.input_node
    first = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    second = first.copy().update(task="other", run="99")
    second.fpath.touch()
    subject = f"sub-{first.subject}"
    for folder in ("mri", "surf", "label"):
        (ct.ensure_subjects_dir(False) / subject / folder).mkdir(parents=True)
    root = ct.ensure_deriv_root(False)
    destination = trans_path(first, root)
    destination.parent.mkdir(parents=True)
    mne.write_trans(destination, mne.transforms.Transform("head", "mri"))
    eeg = node.output(port_name="eeg")
    connected = list(eeg.connected_ports)
    trans = node.output(port_name="trans")
    mri = node.output(port_name="subject")

    ct.input_selection_changed([first.basename], "eeg")
    assert trans.isEnabled()
    assert mri.isEnabled()
    assert node.output(port_name="info").isEnabled()
    assert node.output(port_name="event_id").isEnabled()

    ct.input_selection_changed([first.basename, second.basename], "eeg")
    assert not trans.isEnabled()
    assert second.basename in trans.toolTip()
    assert mri.isEnabled()
    destination = trans_path(second, root)
    mne.write_trans(destination, mne.transforms.Transform("head", "mri"))
    ct.refresh_input_outputs()
    assert trans.isEnabled()
    ct.set("coreg_subjects", {second.basename: "absent-mri"})
    ct.refresh_input_outputs()
    assert not mri.isEnabled()
    assert "FreeSurfer" in mri.toolTip()
    assert node.output(port_name="eeg") is eeg
    assert eeg.connected_ports == connected
    node.update_widgets()
    assert node.output(port_name="eeg") is eeg
    assert eeg.connected_ports == connected

    ct.input_selection_changed([], "eeg")
    assert not trans.isEnabled()
    assert not mri.isEnabled()
    assert not node.output(port_name="info").isEnabled()


def test_selection_analysis_keeps_gui_responsive(nodeviewer, qtbot, monkeypatch):
    """Selection analysis runs off-thread on isolated state while Qt stays live."""
    from threading import Event, get_ident

    import mne_nodes
    from mne_nodes.backend.controller import Controller

    ct = nodeviewer.ct
    nodeviewer.node(node_name="test_filter").setChecked(True)
    recording = ct.get_datatype_items("eeg")[0]
    main_thread = get_ident()
    entered = {name: Event() for name in ("history", "availability")}
    released = {name: Event() for name in entered}
    calls = set()

    def wrap(name, function):
        def analyze(controller, *args, **kwargs):
            assert get_ident() != main_thread
            assert controller is not ct and controller._config is not ct._config
            controller.set("analysis_test", True)
            entered[name].set()
            assert released[name].wait(5), (
                "GUI stopped processing events during analysis"
            )
            calls.add(name)
            return function(controller, *args, **kwargs)

        return analyze

    monkeypatch.setattr(
        Controller, "processing_context", wrap("history", Controller.processing_context)
    )
    monkeypatch.setattr(
        Controller,
        "input_output_availability",
        wrap("availability", Controller.input_output_availability),
    )
    monkeypatch.setattr(mne_nodes, "gui_mode", True)
    timer = QTimer()
    timer.timeout.connect(
        lambda: [released[name].set() for name in entered if entered[name].is_set()]
    )
    timer.start(5)
    try:
        ct.input_selection_changed([recording], "eeg")
        qtbot.waitUntil(lambda: "history" in calls and not nodeviewer._planning)
    finally:
        timer.stop()
    assert calls == {"history", "availability"}
    assert ct.get("analysis_test") is None
    assert nodeviewer.input_node.output(port_name="eeg").isEnabled()


def test_run_is_planned_once_per_change(nodeviewer, qtbot, monkeypatch):
    """Loading plans the run once, and moving nodes only if routes are reordered."""
    import mne_nodes
    from mne_nodes.backend.selection_analysis import RunPlan

    ct = nodeviewer.ct
    ct.function_meta["idle_file"] = {
        "inputs": {"raw": {"accepted_ports": ["raw"]}},
        "outputs": {},
        "parameters": {},
        "class_name": None,
        "plugin": "idle_plugin",
        "target": "file",
    }
    sink = nodeviewer.add_function_node("idle_file").input(port_name="raw")
    nodeviewer.input_node.output(port_name="eeg").connect_to(sink)
    nodeviewer.node(node_name="test_filter").output(port_name="raw").connect_to(sink)
    ct.set("selected_inputs", {"eeg": ct.get_datatype_items("eeg")[:1]})
    ct.set("node_config", nodeviewer.to_dict())
    running, plans = [], []

    def plan_run(controller, nodes, estimate):
        running.append(1)
        plans.append(len(running))
        time.sleep(0.2)
        running.pop()
        return RunPlan()

    def n_plans():
        """Count the plans since the last call, once nothing is queued anymore."""
        qtbot.waitUntil(
            lambda: (
                not nodeviewer._planning
                and not nodeviewer._execution_refresh_timer.isActive()
            )
        )
        assert set(plans) <= {1}, "Plans ran at the same time."
        n = len(plans)
        plans.clear()
        return n

    def move(node, y):
        nodeviewer._press_node_positions = {node: node.pos()}
        nodeviewer._nodes_moving = True
        node.setPos(node.pos().x(), y)
        nodeviewer._finish_node_move()

    monkeypatch.setattr("mne_nodes.gui.node.node_viewer.plan_run", plan_run)
    monkeypatch.setattr(mne_nodes, "gui_mode", True)
    assert nodeviewer.load_active_graph()
    assert n_plans() == 1
    # A change during the planning is planned afterwards.
    QTimer.singleShot(0, nodeviewer._update_run_controls)
    nodeviewer.run_plan()
    assert n_plans() == 2
    filter_node = nodeviewer.node(node_name="test_filter")
    input_y = nodeviewer.input_node.pos().y()
    move(filter_node, input_y + 500)
    n_plans()
    move(filter_node, input_y + 900)
    assert n_plans() == 0
    move(filter_node, input_y - 900)
    assert n_plans() == 1
    # Nodes without connections don't change what runs.
    added = nodeviewer.add_function_node("idle_file")
    assert n_plans() == 0
    nodeviewer.input_node.output(port_name="eeg").connect_to(added.inputs[0])
    assert n_plans() == 1


def test_subject_output_uses_recordings_without_segmentation_tab(nodeviewer):
    """MRI reconstructions are resolved from files and genuine recording groups."""
    from mne_bids import get_bids_path_from_fname

    ct = nodeviewer.ct
    node = nodeviewer.input_node
    recording = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    subject = f"sub-{recording.subject}"
    for folder in ("mri", "surf", "label"):
        (ct.ensure_subjects_dir(False) / subject / folder).mkdir(parents=True)
    node.update_widgets()
    tabs = node.input_widget.tab_widget
    assert "subject" not in {tabs.tabText(index) for index in range(tabs.count())}
    output = node.output(port_name="subject")
    for grouped, enabled in ((False, False), (False, True), (True, True)):
        ct.set("selected_inputs", {})
        if enabled:
            if grouped:
                ct.input_selection_changed([recording.subject], "subject")
            else:
                ct.input_selection_changed([recording.basename], "eeg")
        else:
            ct.refresh_input_outputs()
        assert output.isEnabled() is enabled
        assert ct.selected_recordings() == ([recording] if enabled else [])


def test_port_connections(nodeviewer, qtbot, capfd):
    """Connect by mouse, validate port types, slice wires and delete nodes."""
    ct = nodeviewer.ct
    ct.input_selection_changed(ct.get_datatype_items("eeg")[:1], "eeg")
    node1 = nodeviewer.input_node
    node2 = nodeviewer.node(node_name="test_filter")
    evokeds = nodeviewer.add_function_node("test_evokeds")
    port1 = node1.output(port_name="eeg")
    port2 = node2.input(port_name="raw")
    assert port1.connected(port2)
    # Alternating drag directions must not leave a hidden, connected live pipe.
    for port in (port1, port2, port1):
        nodeviewer.start_live_connection(port)
        live_pipe = nodeviewer._LIVE_PIPE
        assert (live_pipe.input_port is not None) == (port.port_type == "in")
        assert (live_pipe.output_port is not None) == (port.port_type == "out")
        nodeviewer.redraw_pipes()
        nodeviewer.end_live_connection()
        assert live_pipe.input_port is None
        assert live_pipe.output_port is None
    # The arrow on the pipe points along the data flow, also between nodes that
    # are close and almost level.
    for layout in ("curved", "straight", "angle", "routed"):
        nodeviewer.pipe_layout = layout
        for offset in (QPointF(300, 200), QPointF(150, 20)):
            node2.setPos(node2.pos() + port1.scenePos() - port2.scenePos() + offset)
            nodeviewer.redraw_pipes()
            pointer = port1.connected_pipes[port2.id]._dir_pointer
            assert pointer.isVisible()
            tip = pointer.mapToScene(QPointF(0, -1)) - pointer.scenePos()
            cos = QPointF.dotProduct(tip, offset) / math.hypot(offset.x(), offset.y())
            # Orthogonal layouts may point down a vertical segment.
            assert cos > (0 if layout in ("angle", "routed") else 0.7), (layout, offset)
    moved_nodes = {node2: node2.xy_pos}
    with qtbot.waitSignal(nodeviewer.MovedNodes) as signal:
        nodeviewer.MovedNodes.emit(moved_nodes)
    assert signal.args == [moved_nodes]
    assert "Cannot copy-convert" not in capfd.readouterr().err
    port1.disconnect_from(port2)
    assert not port1.connected(port2)
    assert nodeviewer._ports_can_connect(port1, port2)
    assert not nodeviewer._ports_can_connect(port1, evokeds.input(port_name="epochs"))
    assert not nodeviewer._ports_can_connect(port1, node2.output(port_name="raw"))
    # Create connection by mouse
    out1_pos = nodeviewer.port_position_view(node_id=node1.id, port_id=port1.id)
    in2_pos = nodeviewer.port_position_view(node_id=node2.id, port_id=port2.id)
    mouseDrag(
        widget=nodeviewer.viewport(),
        positions=[out1_pos, in2_pos],
        button=Qt.MouseButton.LeftButton,
    )
    assert port1.connected(port2)
    # Slice the connection
    mouseDrag(
        widget=nodeviewer.viewport(),
        positions=[
            QPointF(out1_pos.x() + 20, out1_pos.y() - 20),
            QPointF(in2_pos.x() - 20, in2_pos.y() + 20),
        ],
        button=Qt.MouseButton.LeftButton,
        modifier=Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    assert not port1.connected(port2)
    # Deleting a node removes its connections
    port1.connect_to(port2)
    nodeviewer.remove_node(node2)
    assert nodeviewer.node(node_name="test_filter") is None
    assert port2 not in port1.connected_ports


def test_port_types(nodeviewer, monkeypatch):
    """Data types decide on connections, also of outputs with an input's type."""
    ct = nodeviewer.ct
    several = ["raw", "epochs", "evoked"]
    cov = {"gui": "PathGui", "default": None, "none_select": True}
    functions = {
        "apply": {
            "inputs": {"inst": {"types": several}},
            "outputs": {"out": {"types": several, "same_as": "inst"}},
        },
        "use_raw": {
            "inputs": {
                "data": {"types": ["raw"]},
                "noise": {"types": ["covariance"], "optional": False},
            },
            "parameters": {"noise": cov},
        },
        "use_evoked": {"inputs": {"response": {"types": ["evoked"]}}},
        "any": {"inputs": {"thing": {"types": ["any"]}}},
    }
    for name, meta in functions.items():
        ct.function_meta[name] = expand_function_meta({**meta, "plugin": "test"})
    monkeypatch.setattr(ct, "get_summary", lambda *_: "")
    monkeypatch.setattr(ct, "get_description", lambda *_: "")
    apply, use_raw, use_evoked, anything = (
        nodeviewer.add_function_node(name) for name in functions
    )
    eeg = nodeviewer.input_node.output(port_name="eeg")
    inst, out = apply.input(port_idx=0), apply.output(port_idx=0)
    raw, response = use_raw.input(port_idx=0), use_evoked.input(port_idx=0)
    # The type isn't known yet
    assert out.compatible(raw) and out.compatible(response)
    assert out.compatible(anything.input(port_idx=0))
    out.connect_to(response)
    assert not eeg.compatible(inst), "raw doesn't fit the node after it"
    out.disconnect_from(response)
    plot, report = (
        nodeviewer.add_function_node(name, connected={"out": {"port_to": out}})
        for name in ("plot", "html_report")
    )
    assert out.connected_ports and plot.view is None
    eeg.connect_to(inst)
    assert out.data_types() == ["raw"]
    assert plot.view == "Raw.plot"
    description, _ = report.get_description()
    source = CodeGenerator.source_ports(description, "contents", "apply", "out")
    assert source["input_types"] == {"contents": ["raw"]}
    assert out.compatible(raw) and not out.compatible(response)
    out.connect_to(raw)
    description, _ = use_raw.get_description()
    assert description["input_types"]["data"] == ["raw"]
    evokeds = nodeviewer.node(node_name="test_filter")
    assert not evokeds.output(port_idx=0).compatible(response)
    matching = ct.get_matching_functions(out.name, out.port_meta(), "out")
    assert "use_raw" in matching and "use_evoked" not in matching
    # A value can be entered for an input which is a parameter as well.
    noise = use_raw.input(port_name="noise")
    assert noise.missing_connection
    ct.set_parameter("noise", "noise-cov.fif", "use_raw")
    assert not noise.missing_connection
    # Saved connections that don't fit anymore are removed with a message.
    saved = nodeviewer.to_dict()
    messages = []
    monkeypatch.setattr(
        "mne_nodes.gui.node.node_viewer.raise_user_attention",
        lambda message, *_, **__: messages.append(message),
    )
    ct.function_meta["use_raw"]["inputs"]["data"]["types"] = ["epochs"]
    nodeviewer.from_dict(saved)
    assert len(messages) == 1 and "apply/out to use_raw/data" in messages[0]


def test_node_serialization(nodeviewer):
    """Round-trip the node graph, including positions and blocked wiring."""
    ct = nodeviewer.ct
    ct.function_meta["test_filter"]["inputs"]["trans"] = {
        "accepted_ports": ["trans"],
        "optional": False,
    }
    function = nodeviewer.node(node_name="test_filter")
    target = function.add_input("trans", accepted_ports=["trans"])
    trans = nodeviewer.input_node.output(port_name="trans")
    # Restore-style connections bypass interactive availability checks.
    trans.connect_to(target)
    assert not nodeviewer._ports_can_connect(trans, target)
    for index, node in enumerate(nodeviewer.nodes.values()):
        node.setPos(800 * (index + 1), 200 * (index + 1))
    positions = {node.name: node.pos() for node in nodeviewer.nodes.values()}
    function.set_saved_outputs(["raw"])
    function.overwrite_buttons["raw"].setChecked(True)
    nodeviewer.input_node.input_widget.set_closed_sections(["options"])
    function.alias = "My filter"
    # As in a saved pipeline
    saved = json.dumps(nodeviewer.to_dict(), cls=TypedJSONEncoder)
    viewer_dict = json.loads(saved, object_hook=type_json_hook)
    nodeviewer.clear()
    nodeviewer.from_dict(viewer_dict)
    second_viewer_dict = nodeviewer.to_dict()

    input_node = nodeviewer.input_node
    function_node = nodeviewer.node(node_name="test_filter")

    assert len(viewer_dict["nodes"]) == len(second_viewer_dict["nodes"])
    assert input_node is not None
    assert input_node.input_widget.closed_sections == ["options"]
    assert function_node is not None
    assert (function_node.title, input_node.alias) == ("My filter", "")
    assert input_node.output(port_name="eeg").connected(
        function_node.input(port_name="raw")
    )
    assert len(
        [item for item in input_node.childItems() if isinstance(item, Port)]
    ) == len(input_node.ports)
    assert {node.name: node.pos() for node in nodeviewer.nodes.values()} == positions
    assert function_node.saved_outputs() == ["raw"]
    assert function_node.overwritten_outputs() == ["raw"]
    trans = input_node.output(port_name="trans")
    assert not trans.isEnabled()
    assert len(trans.connected_ports) == 1

    # Pipelines before per-output saving save and overwrite all outputs.
    old_dict = deepcopy(second_viewer_dict)
    for node_dict in old_dict["nodes"].values():
        if node_dict["name"] == "test_filter":
            del node_dict["save_outputs"], node_dict["overwrite_outputs"]
    nodeviewer.from_dict(old_dict)
    old_node = nodeviewer.node(node_name="test_filter")
    assert old_node.saved_outputs() == old_node.overwritten_outputs() == ["raw"]

    # Saved ports no longer in the configuration are not restored.
    del ct.function_meta["test_filter"]["inputs"]["trans"]
    nodeviewer.from_dict(second_viewer_dict)
    function_node = nodeviewer.node(node_name="test_filter")
    assert function_node.input(port_name="trans") is None
    assert nodeviewer.input_node.output(port_name="eeg").connected(
        function_node.input(port_name="raw")
    )

    # Nodes of a missing plugin are removed with their connections.
    meta = ct.function_meta.pop("test_filter")
    nodeviewer.from_dict(second_viewer_dict)
    ct.function_meta["test_filter"] = meta
    nodeviewer.from_dict(nodeviewer.to_dict())
    assert nodeviewer.node(node_name="test_filter") is None


def test_required_and_optional_inputs(qtbot, ct, monkeypatch):
    """Only disconnected required inputs block execution and export."""
    from mne_nodes.gui.node.node_viewer import MissingInputError, NodeViewer

    meta = deepcopy(ct.get_function_meta("test_filter"))
    meta["inputs"]["extra"] = {"accepted_ports": ["raw"], "optional": True}
    meta["inputs"]["aux"] = {
        "accepted_ports": ["raw", *ct.raw_datatypes],
        "optional": False,
    }
    meta["outputs"]["raw"]["optional"] = True
    ct.function_meta["test_optional"] = meta
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    source = viewer.add_input_node()
    node = viewer.add_function_node("test_optional")
    raw, extra = node.input(port_name="raw"), node.input(port_name="extra")
    aux = node.input(port_name="aux")
    assert raw.missing_connection
    assert not extra.missing_connection
    source.output(port_idx=0).connect_to(raw)
    source.output(port_idx=0).connect_to(aux)
    assert not raw.missing_connection
    viewer.get_selected_node_sequence([node])
    viewer.from_dict(viewer.to_dict())
    node = viewer.node(node_name="test_optional")
    raw, extra = node.input(port_name="raw"), node.input(port_name="extra")
    assert not raw.optional
    assert extra.optional and not extra.missing_connection
    assert node.output(port_name="raw").optional
    aux = node.input(port_name="aux")
    aux.clear_connections()
    with pytest.raises(MissingInputError, match="test_optional: aux"):
        viewer.get_node_sequence(viewer.input_node)
    viewer.input_node.output(port_idx=0).connect_to(aux)
    raw.clear_connections()
    with pytest.raises(MissingInputError, match="test_optional: raw"):
        viewer.get_selected_node_sequence([node])
    called = []
    monkeypatch.setattr(viewer, "run_sequence", called.append)
    assert viewer.start_nodes([node]) is None
    # Also from the input node, which reaches the node through "aux".
    assert viewer.run_pipeline() is None
    # Also if the input is missing in a dependency that is added to the run.
    follower = viewer.add_function_node("test_filter")
    node.output(port_name="raw").connect_to(follower.input(port_name="raw"))
    assert viewer.start_nodes([follower]) is None
    assert not called
    source = viewer.input_node.output(port_idx=0)
    source.connect_to(raw)
    assert viewer.get_selected_node_sequence([node])["file"]
    # Nodes for groups don't block a run without groups, which leaves them out.
    ct.function_meta["test_group"] = {**deepcopy(meta), "target": "group"}
    group = viewer.add_function_node("test_group")
    node.output(port_name="raw").connect_to(group.input(port_name="raw"))
    recordings = {"eeg": ct.get_datatype_items("eeg")[:1]}
    ct.set("selected_inputs", recordings)
    sequence = viewer._runnable_sequence([viewer.input_node])
    assert sequence["file"] and not sequence["group"]
    assert viewer._runnable_sequence([group]) is None
    ct.set("selected_inputs", {**recordings, "subject": ["01"]})
    assert viewer._runnable_sequence([viewer.input_node]) is None


def test_exec_order(qtbot, ct, monkeypatch):
    """Respect upstream chains, run side-effect branches first, reject cycles."""
    from mne_nodes.gui.node.node_viewer import NodeViewer

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    combine_meta = deepcopy(ct.get_function_meta("test_evokeds"))
    combine_meta["inputs"]["raw"] = deepcopy(
        ct.get_function_meta("test_filter")["inputs"]["raw"]
    )
    combine_meta["outputs"] = {}
    ct.function_meta["test_combine"] = combine_meta
    in_node = viewer.add_input_node()
    combine_node = viewer.add_function_node("test_combine")
    filter_node = viewer.add_function_node("test_filter")
    epochs_node = viewer.add_function_node("test_epochs")
    evokeds_node = viewer.add_function_node("test_evokeds")
    # The short path to test_combine is connected (and thus discovered) first
    in_port = in_node.output(port_idx=0)
    in_port.connect_to(combine_node.input(port_name="raw"))
    in_port.connect_to(filter_node.input(port_name="raw"))
    filter_node.output(port_name="raw").connect_to(epochs_node.input(port_name="raw"))
    epochs_out = epochs_node.output(port_name="epochs")
    epochs_out.connect_to(combine_node.input(port_name="epochs"))
    epochs_out.connect_to(evokeds_node.input(port_name="epochs"))
    assert epochs_out.connected(combine_node.input(port_name="epochs"))

    def names(start):
        return [d["name"] for d in viewer.get_node_sequence([start])["file"]]

    order = names(in_node)
    assert sorted(order) == sorted(
        ["test_combine", "test_filter", "test_epochs", "test_evokeds"]
    )
    assert order.index("test_filter") < order.index("test_epochs")
    assert order.index("test_epochs") < order.index("test_combine")
    assert order.index("test_epochs") < order.index("test_evokeds")

    # Starting from an intermediate node includes the missing upstream chains
    # of downstream nodes, but not the upstream nodes of the start node.
    assert names(epochs_node) == ["test_epochs", "test_combine", "test_evokeds"]
    assert names(combine_node) == ["test_combine"]

    # Side-effect-only nodes run before output-producing sibling branches.
    side_effect_meta = deepcopy(ct.get_function_meta("test_filter"))
    side_effect_meta["outputs"] = {}
    ct.function_meta["test_side_effect"] = side_effect_meta
    side_viewer = NodeViewer(ct)
    qtbot.addWidget(side_viewer)
    side_in = side_viewer.add_input_node().output(port_idx=0)
    for name in ("test_filter", "test_side_effect"):
        node = side_viewer.add_function_node(name)
        side_in.connect_to(node.input(port_name="raw"))
    order = [
        description["name"]
        for description in side_viewer.get_node_sequence([side_in.node])["file"]
    ]
    assert order.index("test_side_effect") < order.index("test_filter")

    # Cyclic connections raise an error instead of a wrong order.
    filter_out = filter_node.output(port_name="raw")
    loop_node = viewer.add_function_node("test_filter")
    filter_out.connect_to(loop_node.input(port_name="raw"))
    loop_out, filter_in = (
        loop_node.output(port_name="raw"),
        filter_node.input(port_name="raw"),
    )
    # The connection check rejects the cycle, a direct connect_to doesn't.
    warnings = []
    monkeypatch.setattr(
        "mne_nodes.gui.node.node_viewer.raise_user_attention",
        lambda message, **kwargs: warnings.append(message),
    )
    assert not viewer._validate_execution_connection(loop_out, filter_in, loop_out)
    assert "cycle" in warnings[-1]
    loop_out.connect_to(filter_in)
    assert loop_node.output(port_name="raw").connected(
        filter_node.input(port_name="raw")
    )
    with pytest.raises(RuntimeError, match="cycle"):
        viewer.get_node_sequence([in_node])
    # Auto-layout, which also follows widget resizes, still handles cycles.
    viewer.auto_layout_nodes()
    assert loop_node.x() != filter_node.x()


def test_selected_node_sequence(qtbot, ct):
    from mne_nodes.gui.node.node_viewer import NodeViewer

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    _add_complex_nodes(viewer)

    filter_node = viewer.node(node_name="test_filter")
    epochs_node = viewer.node(node_name="test_epochs")
    downstream_sequence = viewer.get_node_sequence([epochs_node])
    downstream_names = [
        node["name"]
        for target in ("file", "group")
        for node in downstream_sequence[target]
    ]
    sequence = viewer.get_node_sequence([epochs_node, filter_node])
    names = [node["name"] for target in ("file", "group") for node in sequence[target]]

    assert downstream_names == ["test_epochs", "test_evokeds", "test_plot_evokeds"]
    assert names == ["test_filter", "test_epochs", "test_evokeds", "test_plot_evokeds"]

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    join_meta = deepcopy(ct.get_function_meta("test_filter"))
    join_meta["inputs"]["raw_b"] = deepcopy(join_meta["inputs"]["raw"])
    ct.function_meta["test_join"] = join_meta
    upstream_a, selected_a, upstream_b, selected_b = (
        viewer.add_function_node("test_filter") for _ in range(4)
    )
    shared = viewer.add_function_node("test_join")
    upstream_a.output(port_name="raw").connect_to(selected_a.input(port_name="raw"))
    selected_a.output(port_name="raw").connect_to(shared.input(port_name="raw"))
    upstream_b.output(port_name="raw").connect_to(selected_b.input(port_name="raw"))
    selected_b.output(port_name="raw").connect_to(shared.input(port_name="raw_b"))
    sequence = viewer.get_node_sequence([selected_a, selected_b])
    names = [node["name"] for node in sequence["file"]]

    assert names == [
        selected_a.get_description()[0]["name"],
        selected_b.get_description()[0]["name"],
        shared.get_description()[0]["name"],
    ]

    cycle_a, cycle_b = (viewer.add_function_node("test_filter") for _ in range(2))
    cycle_a.output(port_name="raw").connect_to(cycle_b.input(port_name="raw"))
    cycle_b.output(port_name="raw").connect_to(cycle_a.input(port_name="raw"))
    for selected_nodes in ([cycle_a], [cycle_a, cycle_b]):
        with pytest.raises(RuntimeError, match="cycle"):
            viewer.get_node_sequence(selected_nodes)


def test_parameter_change_marks_downstream_nodes_dirty(qtbot, ct, monkeypatch):
    from qtpy.QtCore import QObject, QProcess, Signal

    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.gui.node.node_viewer import NodeViewer

    class Process(QObject):
        allFinished = Signal(int, QProcess.ExitStatus)

    process = Process()
    sequences = []

    def start(sequence, _input_node=None):
        compile(CodeGenerator(ct, sequence).code, "<update>", "exec")
        sequences.append(sequence)
        return process

    ct.set("allow_mixed_parameters", True)
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    monkeypatch.setattr(viewer, "run_sequence", start)
    _add_complex_nodes(viewer)

    filter_node = viewer.node(node_name="test_filter")
    epochs_node = viewer.node(node_name="test_epochs")
    evokeds_node = viewer.node(node_name="test_evokeds")
    plot_node = viewer.node(node_name="test_plot_evokeds")
    unrelated = viewer.add_function_node("test_filter")
    viewer.input_node.output(port_idx=0).connect_to(unrelated.input(port_name="raw"))

    assert not any(viewer.update_changed_nodes().values())
    assert not sequences

    filter_node.parameter_guis["l_freq"].value = 0.5

    assert all(
        node.dirty for node in (filter_node, epochs_node, evokeds_node, plot_node)
    )
    assert filter_node.parameter_frames["l_freq"].property("changed")
    assert not any(
        frame.property("changed") for frame in epochs_node.parameter_frames.values()
    )
    executed_revisions = {
        node: viewer._dirty_revisions[node]
        for node in (filter_node, epochs_node, evokeds_node, plot_node)
    }
    viewer._mark_sequence_clean(executed_revisions)
    assert not viewer.changed_nodes()
    assert not filter_node.parameter_frames["l_freq"].property("changed")

    filter_node.parameter_guis["l_freq"].value = 1.0
    executed_revisions = {
        node: viewer._dirty_revisions[node]
        for node in (filter_node, epochs_node, evokeds_node, plot_node)
    }
    filter_node.parameter_guis["l_freq"].value = 2.0
    viewer._mark_sequence_clean(executed_revisions)
    assert all(
        node.dirty for node in (filter_node, epochs_node, evokeds_node, plot_node)
    )

    # A saved checkpoint lets an update omit the unchanged preprocessing chain.
    epochs_node.setChecked(True)
    recording = ct.get_datatype_items("eeg")[0]
    ct.input_selection_changed([recording], "eeg")
    path = (
        ct.selected_recordings()[0]
        .copy()
        .update(
            root=ct.ensure_deriv_root(False),
            suffix="epo",
            description="testEpochs",
            extension=".fif",
            check=False,
        )
        .fpath
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    viewer._mark_sequence_clean(
        {node: viewer._dirty_revisions[node] for node in viewer.changed_nodes()}
    )
    evokeds_node.parameter_guis["conditions"].value = ["a"]
    sequence = viewer.update_changed_nodes()
    assert [node["name"] for node in sequence["file"]] == [
        "test_evokeds",
        "test_plot_evokeds",
    ]
    process.allFinished.emit(1, QProcess.ExitStatus.NormalExit)
    assert evokeds_node.dirty
    process.allFinished.emit(0, QProcess.ExitStatus.NormalExit)
    assert not viewer.changed_nodes()

    # Missing checkpoints and unchecked Save both require upstream recomputation.
    for saved in (False, True):
        epochs_node.setChecked(saved)
        if saved:
            path.unlink()
        evokeds_node.parameter_guis["conditions"].value = [str(saved)]
        sequence = viewer.update_changed_nodes()
        assert [node["name"] for node in sequence["file"]] == [
            "test_filter",
            "test_epochs",
            "test_evokeds",
            "test_plot_evokeds",
        ]
        assert unrelated.name not in {node["name"] for node in sequence["file"]}
        process.allFinished.emit(0, QProcess.ExitStatus.NormalExit)

    evokeds_node.parameter_guis["conditions"].value = ["full"]
    sequence = viewer.start_nodes([viewer.input_node])
    assert unrelated.name in {node["name"] for node in sequence["file"]}
    evokeds_node.parameter_guis["conditions"].value = ["newer"]
    process.allFinished.emit(0, QProcess.ExitStatus.NormalExit)
    assert evokeds_node.dirty

    # A new node shows the Save button of its output also before Qt shows it.
    new_node = viewer.add_function_node("test_epochs")
    assert new_node.output_bars["epochs"].isVisible()
    # Compact nodes edit their parameters in a window, which updates the node.
    viewer.set_compact_nodes(True)
    input_widget = viewer.input_node.input_widget
    assert input_widget.closed_sections == ["selection", "options"]
    # Without a selection, the input node shows where to select data.
    selected = ct.get("selected_inputs")
    ct.set("selected_inputs", {})
    ct.check_selection_enable()
    assert input_widget.closed_sections == ["options"]
    ct.set("selected_inputs", selected)
    assert not filter_node.param_proxy.isVisible()
    assert not filter_node.parameter_button.isHidden()
    filter_node.open_parameter_dialog()
    dialog = filter_node._parameter_dialog
    qtbot.addWidget(dialog)
    dialog.guis["l_freq"].value = 3.0
    assert ct.parameter("l_freq", filter_node.name) == 3.0
    assert filter_node.parameter_guis["l_freq"].value == 3.0
    assert filter_node.dirty
    assert dialog.frames["l_freq"].property("changed")
    dialog.form.rows["l_freq"].reset()
    default = ct.get_default("l_freq", filter_node.name)
    assert ct.parameter("l_freq", filter_node.name) == default
    assert filter_node.parameter_guis["l_freq"].value == default


def test_multiple_func_nodes(nodeviewer):
    """Test adding multiple function nodes of the same type."""
    node1 = nodeviewer.node(node_name="test_filter")
    nodeviewer.add_function_node("test_filter")
    nodes = nodeviewer.get_node_by_function("test_filter")
    assert len(nodes) == 2
    node2 = nodeviewer.node(node_name="test_filter-1")
    assert node2 is not None
    # Make sure, that parameters are independent
    node1.parameter_guis["l_freq"].value = 0.5
    node2.parameter_guis["l_freq"].value = 1.0
    assert node1.parameter_guis["l_freq"].value != node2.parameter_guis["l_freq"].value
    assert nodeviewer.ct.parameter("l_freq", node1.name) != nodeviewer.ct.parameter(
        "l_freq", node2.name
    )
    # A new node doesn't take over the settings of a deleted one with its name.
    nodeviewer.remove_node(node2)
    node3 = nodeviewer.add_function_node("test_filter")
    assert node3.name == "test_filter-1"
    default = nodeviewer.ct.get_default("l_freq", node3.name)
    assert node3.parameter_guis["l_freq"].value == default != 1.0
    assert node1.parameter_guis["l_freq"].value == 0.5


def test_pipeline_parameters(nodeviewer, qtbot):
    """Edit all parameters in one window and link those of the same type."""
    ct = nodeviewer.ct
    first = nodeviewer.node(node_name="test_filter")
    second = nodeviewer.add_function_node("test_filter")
    names = [first.name, second.name]
    dialog = PipelineParametersDialog(nodeviewer, None)
    qtbot.addWidget(dialog)
    assert list(dialog.source.nodes) == names

    # Only parameters of the same type can be linked, and take over the value.
    first.parameter_guis["l_freq"].value = 2.0
    candidates = nodeviewer.link_candidates(first, "l_freq")
    assert (second.name, "l_freq") in candidates
    kind = link_type(ct, first.name, "l_freq")
    assert all(link_type(ct, *entry) == kind for entry in candidates)
    second.dirty = False
    nodeviewer.link_parameters(first, "l_freq", [(second.name, "l_freq")])
    assert second.parameter_guis["l_freq"].value == 2.0
    assert second.dirty

    # Changes in the window, in a node and by resetting reach both nodes.
    key = f"{second.name}/l_freq"
    dialog.form.show_section((second.title,))
    dialog.form.rows[key].field.value = 3.0
    assert [ct.parameter("l_freq", name) for name in names] == [3.0, 3.0]
    assert first.parameter_guis["l_freq"].value == 3.0
    first.parameter_guis["l_freq"].value = 4.0
    assert dialog.form.rows[key].field.value == 4.0
    dialog.form.rows[key].reset()
    default = ct.get_default("l_freq", first.name)
    assert ct.parameter("l_freq", first.name) == default

    # The selected parameter is marked in its node.
    dialog.select(key)
    assert nodeviewer.selected_nodes() == [second]
    assert second.parameter_frames["l_freq"].property("selected")
    dialog.select(f"{first.name}/l_freq")
    assert not second.parameter_frames["l_freq"].property("selected")

    # Removed nodes leave the window, and a new one of the name is not linked.
    nodeviewer.remove_node(second)
    qtbot.waitUntil(lambda: list(dialog.source.nodes) == names[:1])
    second = nodeviewer.add_function_node("test_filter")
    first.parameter_guis["l_freq"].value = 5.0
    assert second.name == names[1]
    assert ct.parameter("l_freq", second.name) == default


def test_link_groups(ct, monkeypatch):
    """Linked parameters form groups, which keep the datasets apart."""
    # A limit of 0 is part of the type, options which are off are not.
    configs = [{}, {"none_select": False}, {"min_val": 0}]
    parameters = {str(i): {"gui": "IntGui", **c} for i, c in enumerate(configs)}
    with monkeypatch.context() as patch:
        patch.setattr(ct, "get_function_meta", lambda _: {"parameters": parameters})
        plain, off, limited = (link_type(ct, "node", name) for name in parameters)
    assert plain == off != limited

    nodes = ["test_filter", "test_filter-1", "test_filter-2"]
    a, b, c = ((node, "l_freq") for node in nodes)
    set_links(ct, *a, [b])
    set_links(ct, *c, [b])
    assert set(linked_parameters(ct, *a)) == {b, c}
    set_links(ct, *a, [c])
    assert linked_parameters(ct, *a) == [c]
    assert not linked_parameters(ct, *b)

    # Own parameters for a dataset don't change those shared by all datasets.
    ct.set_dataset_mode(c[0], OWN)
    ct.set_parameter("l_freq", 7.0, a[0])
    assert sync_links(ct, *a) == [(*c, None)]
    assert ct.parameter("l_freq", c[0]) != 7.0
    assert ct.get("parameters")[c[0]]["l_freq"] == 7.0
    ct.set_parameter("l_freq", 8.0, c[0])
    assert not sync_links(ct, *c)
    assert ct.parameter("l_freq", a[0]) == 7.0


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({"gui": "LabelGui"}, []),
        ({"gui": "LabelGui", "none_select": True}, None),
        ({"gui": "SliderGui"}, 0),
        ({"gui": "ComboGui", "options": ["mean", "max"]}, "mean"),
        ({"gui": "MultiTypeGui", "types": ["str", "int"]}, ""),
        ({"gui": "PathGui"}, Path()),
        # A widget given with its module, like those of plugins
        ({"gui": "mne_nodes.gui.parameter:IntGui"}, 0),
    ],
)
def test_parameter_without_default(nodeviewer, meta, expected):
    """Nodes can be added if the plugin gives a parameter no default."""
    function_meta = nodeviewer.ct.get_function_meta("test_filter")
    function_meta["parameters"]["extra"] = meta
    node = nodeviewer.add_function_node("test_filter")
    assert node.parameter_guis["extra"].value == expected
