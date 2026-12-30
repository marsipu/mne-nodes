"""Tests of opening pipeline data in the Python console."""

import pytest

from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.console_data import (
    load_data,
    loading_code,
    plan_console_data,
    saved_outputs,
    set_plan,
)
from mne_nodes.backend.pipeline_script import Pipeline
from mne_nodes.gui.data_console import DataConsole, DataSidebar
from mne_nodes.gui.gui_theme import AppStyle

from ._test_utils import run_generated


@pytest.fixture
def viewer(nodeviewer, ct):
    """The input node, a filter and epochs, with both recordings selected."""
    epochs_node = nodeviewer.add_function_node("test_epochs")
    filter_node = nodeviewer.function_nodes["test_filter"]
    filter_node.output(port_name="raw").connect_to(epochs_node.input(port_name="raw"))
    ct.set_selected_recordings(ct.available_recordings())
    return nodeviewer


class _Console:
    """A console loading its data in the test's process, without a kernel."""

    def __init__(self, ct):
        self.sidebar = DataSidebar(ct)
        self.namespace = {}
        self.waiting = []

    def load_data(self, plan, *, run=True):
        self.plan = plan
        # Opened data waits for Enter.
        self.waiting = [] if run else [o["variable"] for o in plan["outputs"]]
        if run:
            self.press_enter()

    def waiting_variables(self):
        return self.waiting

    def press_enter(self):
        plan, self.waiting = self.plan, []
        set_plan(plan)
        self.namespace["load_data"] = load_data
        exec(loading_code(plan), self.namespace)  # noqa: S102

    def show(self):
        pass

    raise_ = activateWindow = close = show


@pytest.fixture
def console(viewer, ct, qtbot, monkeypatch):
    monkeypatch.setattr(
        "mne_nodes.backend.pipeline_script.Pipeline",
        lambda _path, dataset=None: Pipeline(ct),
    )
    viewer.data_console = _Console(ct)
    qtbot.addWidget(viewer.data_console.sidebar)
    viewer._update_data_console()
    return viewer.data_console


def test_console_data(viewer, ct, console, qtbot, capsys):
    """Outputs become variables: saved ones from their file, others computed."""
    filter_node = viewer.function_nodes["test_filter"]
    epochs_node = viewer.function_nodes["test_epochs"]
    data = console.namespace

    def open_output(port):
        viewer.open_data_console(port)
        assert console.waiting
        console.press_enter()

    names = [recording.basename for recording in ct.available_recordings()]
    files = set(ct.bids_root.rglob("*"))

    # Without saved results, only what is needed is computed. Nothing is saved.
    epochs = epochs_node.output(port_name="epochs")
    open_output(epochs)
    assert len(data["epochs"].events) > 0
    assert console.plan["computed"][0]["nodes"] == ["test_filter", "test_epochs"]
    # An input opens the data it is connected to.
    open_output(filter_node.input(port_name="raw"))
    # The code waiting for Enter follows the choice of recordings.
    viewer.open_data_console(filter_node.output(port_name="raw"))
    assert "test_filter_raw" not in data
    console.sidebar.select(None, names)
    viewer._console_selection_changed(viewer.input_node)
    assert console.waiting == ["test_filter_raw"]
    assert [n for group in console.plan["selection"].values() for n in group] == names
    console.sidebar.select(None, names[:1])
    viewer._console_selection_changed(viewer.input_node)
    console.press_enter()
    assert {"epochs", "raw", "test_filter_raw"} <= data.keys()
    assert data["test_filter_raw"].preload
    new = {path for path in set(ct.bids_root.rglob("*")) - files if path.is_file()}
    assert not [path for path in new if path.suffix == ".fif"]

    # Saved results are loaded, without the messages of a run.
    filter_node.setChecked(True)
    epochs_node.setChecked(True)
    sequence = viewer.get_node_sequence([viewer.input_node])
    run_generated(ct, CodeGenerator(ct, sequence))
    capsys.readouterr()
    open_output(epochs)
    assert not console.plan["computed"]
    # Tells what is loaded, so that nobody takes it for a failure.
    printed = capsys.readouterr().out
    assert "Loading epochs" in printed and names[0] in printed
    assert "Computing" not in printed
    # Code from the history still loads its own data.
    assert load_data("test_filter_raw").info["nchan"] == data["raw"].info["nchan"]

    # Saved outputs are offered for the checked recordings, also without Save.
    epochs_node.setChecked(False)
    console.sidebar.remove_outputs(["test_filter_raw", "epochs"])
    viewer.find_saved_outputs()
    qtbot.waitUntil(lambda: len(console.sidebar.outputs) == 3)
    assert set(console.sidebar.outputs) == {"raw", "test_filter_raw", "epochs"}
    assert console.sidebar.variables == ["raw"]
    console.sidebar.variables[:] = ["test_filter_raw", "epochs"]
    viewer.load_console_data()
    assert not console.plan["computed"]
    epochs_node.setChecked(True)

    # Also outdated ones, which is told. Of several recordings, they are dicts.
    ct.set_parameter("l_freq", 2.0, "test_filter")
    console.sidebar.select(None, names)
    viewer.load_console_data()
    assert [entry["item"] for entry in console.plan["saved"]] == names * 2
    assert all(entry["outdated"] for entry in console.plan["saved"])
    assert "outdated" in capsys.readouterr().out
    assert list(data["epochs"]) == names

    # Groups load their recordings. Outputs of removed nodes are dropped.
    viewer.remove_node(epochs_node)
    console.sidebar.select("subject", ["01"])
    viewer.load_console_data()
    assert "epochs" not in console.sidebar.outputs
    assert not isinstance(data["test_filter_raw"], dict)

    # Groups without recordings are listed, too, but there is nothing to load.
    ct.set("custom_groups", {"empty": []})
    selection = {"custom": ["empty"]}
    nodes = viewer._history_nodes()
    assert not saved_outputs(ct.analysis_copy(), nodes, selection)
    plan = plan_console_data(
        ct.analysis_copy(),
        nodes,
        list(console.sidebar.outputs.values()),
        selection,
        ct.config_path,
    )
    assert not plan["saved"] and not plan["computed"]
    assert plan["problems"].keys() == console.sidebar.outputs.keys()


def test_data_console(viewer, qtbot):
    """The console runs in its own process with the data as variables."""
    viewer.open_data_console(viewer.input_node.output(port_name="eeg"))
    console = viewer.data_console
    assert isinstance(console, DataConsole)
    # Its widget has a "font" that is no method, which crashed the app style.
    metric = AppStyle.PixelMetric.PM_SmallIconSize
    assert AppStyle().pixelMetric(metric, None, console.console) > 0
    text = console.console._control.toPlainText
    try:
        # The code waits for Enter.
        code = 'raw = load_data("raw")'
        qtbot.waitUntil(lambda: console.waiting_variables() == ["raw"], timeout=60000)
        assert console.console.input_buffer == code and "Loading raw" not in text()
        console.console.execute()
        qtbot.waitUntil(lambda: "Loading raw" in text(), timeout=60000)
        assert not console.waiting_variables()
        qtbot.waitUntil(lambda: not console.console._executing, timeout=60000)
        console.console.execute("print('channels:', raw.info['nchan'])")
        qtbot.waitUntil(lambda: "\nchannels: " in text(), timeout=60000)
        qtbot.waitUntil(lambda: not console.console._executing, timeout=60000)
        # Closing by code must not delete widgets the console still uses.
        console.console.execute("quit()")
        qtbot.waitUntil(lambda: viewer.data_console is None, timeout=60000)
    finally:
        viewer.close_data_console()
    assert not console.kernel_manager.has_kernel
    qtbot.waitUntil(lambda: viewer.data_console is None)
