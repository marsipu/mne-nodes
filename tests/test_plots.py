import gc
import json
import os
import subprocess
import sys
import time
import weakref
from contextlib import suppress
from queue import Empty, Queue
from threading import Lock, Thread
from types import SimpleNamespace

import mne
import numpy as np
import pytest
from mne_bids import BIDSPath
from qtpy.QtCore import QTimer
from qtpy.QtWidgets import QMainWindow, QWidget

from mne_nodes import current_condition, current_recording
from mne_nodes.backend import held_plots, plot_collection, plot_windows
from mne_nodes.backend.conditions import Condition
from mne_nodes.backend.current_call import condition_call, recording_call
from mne_nodes.backend.function_meta import offers_figures
from mne_nodes.backend.html_report import _parts
from mne_nodes.backend.pipeline_script import copy
from mne_nodes.backend.pipeline_utils import (
    init_plotting,
    open_plot_windows,
    wait_for_plots,
)
from mne_nodes.backend.plot_collection import (
    call_plotting,
    plot_labels,
    receive_plots,
    start_collection,
)
from mne_nodes.backend.plot_images import close_kept_plots
from mne_nodes.backend.plot_windows import FOLDER_ENV, RunPlots
from mne_nodes.backend.report_figures import capture_figures


def test_init_plotting_keeps_show_nonblocking_without_interactive_mode(monkeypatch):
    """Explicit show calls are non-blocking without auto-displaying figures."""
    import matplotlib.pyplot as plt

    calls = []
    monkeypatch.setattr(plt, "show", lambda **kwargs: calls.append(kwargs))
    plt.ioff()
    init_plotting()

    assert not plt.isinteractive()
    plt.show()
    plt.show(block=None)
    plt.show(block=True)
    assert calls == [{"block": False}, {"block": False}, {"block": False}]

    # Waiting at the end still blocks, e.g. with the default backend on macOS.
    monkeypatch.setattr(plt, "get_backend", lambda: "macosx")
    monkeypatch.setattr(plt, "get_fignums", lambda: [1])
    calls.clear()
    wait_for_plots()
    assert calls == [{"block": True}]

    # So the app can close them, it doesn't block, but still opens all figures.
    figures = [1]
    canvas = SimpleNamespace(start_event_loop=lambda _timeout: figures.clear())
    monkeypatch.setattr(plt, "get_fignums", lambda: figures)
    monkeypatch.setattr(plt, "gcf", lambda: SimpleNamespace(canvas=canvas))
    monkeypatch.setattr(
        "mne_nodes.backend.plot_windows.sync_plot_windows", lambda: True
    )
    calls.clear()
    wait_for_plots()
    assert calls == [{"block": False}]


def test_compare_plots(qtbot, tmp_path, monkeypatch):
    """Figures of all recordings are compared, also those of parallel processes."""
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_qt import FigureManagerQT
    from matplotlib.widgets import Slider

    from mne_nodes.gui.plot_manager import PlotManager, _is_closed

    monkeypatch.setattr(FigureManagerQT, "show", FigureManagerQT.show)
    monkeypatch.setattr(plot_collection, "_collection", None)
    monkeypatch.setattr(PlotManager, "_instance", None)
    monkeypatch.setitem(plt.rcParams, "figure.max_open_warning", 20)
    backend = plt.get_backend()
    plt.close("all")
    plt.switch_backend("qtagg")

    def plot_recording(task, slider=False):
        with plot_labels(Node="plot", Task=task):
            for condition, high in (("left", 1), ("right", 5)):
                with plot_labels(Condition=condition):
                    figure, axis = plt.subplots()
                    axis.plot([0, high])
                    axis.set_ylabel("µV")
                    if slider:
                        area = figure.add_axes((0, 0, 1, 0.1))
                        figure.slider = Slider(area, "", 0, 1)
                    # Not shown by the function, so it isn't opened.
                    hidden = plt.figure()
                    figure.show()
                    plt.close(hidden)

    # A worker sends copies, except of figures that only work in its process.
    start_collection(tmp_path)
    plot_recording("rest")
    assert plt.get_fignums() == []
    plot_recording("slider", slider=True)
    assert len(open_plot_windows()) == 2
    plt.close("all")

    # Other windows, e.g. 3D plots, are compared too. The run opens those of workers
    # again, unless their function is not only for plotting or gets unusual data.
    def open_window(data=None):
        window = QMainWindow()
        window.show()
        return window

    def plot_window(condition, data=None):
        with plot_labels(Node="window", Condition=condition):
            return call_plotting(open_window, {"data": data})

    worker_window = plot_window("worker")
    assert worker_window.isVisible()
    worker_window.close()
    plot_collection.start_plot_node(repeatable=True)
    worker_window = plot_window("worker", data=lambda: None)
    assert worker_window.isVisible()
    worker_window.close()
    # Later nodes of the worker can still use it.
    with recording_call(BIDSPath(subject="a")), condition_call(Condition("worker")):
        worker_window = plot_window("worker", data=[1])
    assert not worker_window.isVisible()
    close_kept_plots()
    (call,) = tmp_path.glob("call-*")
    # Until the run plots it again at the end, it counts as held back.
    (tmp_path / "held").mkdir()
    (tmp_path / "held" / call.name).write_bytes(call.read_bytes())
    with monkeypatch.context() as patch:
        patch.setattr(held_plots, "_enabled", True)
        patch.setattr(held_plots, "_holding", True)
        n_held = held_plots.count_held()
        receive_plots(tmp_path / "held")
        assert held_plots.count_held() == n_held + 1

    collection = plot_collection._collection
    monkeypatch.setattr(collection, "_sender", None)
    plotted = []

    def plot_again(name, arguments):
        called_for = current_recording().subject, current_condition().name
        plotted.append((name, arguments, called_for))
        open_window(**arguments)

    monkeypatch.setattr(collection, "plot", plot_again)
    # The first figure opens the manager, which is no plot itself.
    plot_recording("audvis")
    receive_plots(tmp_path)
    assert plotted == [("window", {"data": [1]}, ("a", "worker"))]
    assert not list(tmp_path.glob("*-*"))
    # It deletes itself when it is closed.
    manager = PlotManager.instance()
    assert open_plot_windows() == [manager]

    def shown():
        return [
            (plot.labels["Task"], plot.labels["Condition"])
            for plot in manager.plots
            if plot.pane.isVisible()
        ]

    assert shown() == [("audvis", "left"), ("audvis", "right")]
    limits = [plot.figure.axes[0].get_ylim() for plot in manager.plots]
    manager.scale_box.setChecked(True)
    scaled = [plot.figure.axes[0].get_ylim() for plot in manager.plots]
    assert scaled[0] == scaled[1] == limits[1]
    manager.compare_combo.setCurrentText("Task")
    manager.compare_combo.activated.emit(1)
    assert shown() == [("audvis", "left"), ("rest", "left")]
    assert manager.plots[1].figure.axes[0].get_ylim() == limits[1]
    # Figures are only drawn again if they change, as this is slow for many.
    redrawn = []
    canvas = manager.plots[0].figure.canvas
    monkeypatch.setattr(canvas, "draw_idle", lambda: redrawn.append(True))
    manager.update_view()
    assert not redrawn

    # All recordings can be compared at once, whatever they differ in.
    for subject, run in (("b", "1"), ("a", "10"), ("a", "2")):
        with plot_labels(Node="recordings", Subject=subject, Run=run):
            plt.figure().show()
    manager.node_combo.setCurrentText("recordings")
    manager.node_combo.activated.emit(0)
    assert manager.compare_combo.currentText() == "Recording"
    assert not manager.filter_combos
    grid = manager._grid
    panes = [grid.itemAt(index).widget() for index in range(grid.count())]
    titles = [p.title.text() for pane in panes for p in manager.plots if p.pane is pane]
    assert titles == ["Subject: a, Run: 2", "Subject: a, Run: 10", "Subject: b, Run: 1"]

    windows = [plot_window(condition) for condition in ("left", "right")]
    assert [plot.window for plot in manager.plots[-2:]] == windows
    # Figures opened while a function waited for the user are only added once.
    with plot_labels(Node="waited"):
        # The number of a closed figure is used again.
        closed = plt.figure()
        closed.show()
        plt.close(closed)
        plt.figure().show()
        plot_collection.show_held_back()
    assert [plot.labels["Node"] for plot in manager.plots].count("waited") == 1
    assert open_plot_windows() == [manager]
    n_plots = len(manager.plots)
    windows[0].close()
    qtbot.waitUntil(lambda: len(manager.plots) == n_plots - 1)
    assert windows[1] in [plot.window for plot in manager.plots]

    # The app asks to close the plots while a node runs, whose own plots are kept.
    plots = RunPlots()
    monkeypatch.setenv(FOLDER_ENV, str(plots.folder))
    monkeypatch.setattr(plot_windows, "_process", None)
    plot_windows.sync_plot_windows()
    with plot_labels(Node="running"):
        plots.close_windows()
        plt.figure().show()
    assert _is_closed(windows[1])
    manager = PlotManager.instance()
    assert [plot.labels["Node"] for plot in manager.plots] == ["running"]
    plot_windows._process._timer.stop()
    plots.cleanup()

    manager.close()
    assert plt.get_fignums() == []
    plt.switch_backend(backend)


@pytest.mark.parametrize("backend", ["agg", "qtagg"])
def test_closed_plots_free_memory(qtbot, backend):
    """Closed plots of MNE and data that can't be copied don't affect long runs."""
    import matplotlib.pyplot as plt

    info = mne.create_info(3, 100.0, "misc")
    evoked = mne.EvokedArray(np.random.default_rng(0).random((3, 10)), info)
    previous = plt.get_backend()
    plt.switch_backend(backend)
    try:
        with capture_figures(close=True) as figures, figures.labels():
            figure = weakref.ref(evoked.plot(picks="misc", show=False))
        del figures
        gc.collect()
        assert figure() is None
    finally:
        plt.close("all")
        plt.switch_backend(previous)
    uncopyable = [Lock()]
    assert copy(uncopyable) is uncopyable

    class Large:
        def __deepcopy__(self, memo):
            raise MemoryError

    # Sharing data that can be copied could change the results of other nodes.
    with pytest.raises(MemoryError):
        copy(Large())


@pytest.mark.native_window
def test_brains_share_controls(qtbot, monkeypatch):
    """The sidebar of one brain also controls the others, and those shown later."""
    import mne
    import numpy as np
    import pyvista
    from mne.viz.ui_events import VertexSelect, publish

    from mne_nodes.gui.plot_manager import PlotManager
    from tests.conftest import tiny_derivatives_root

    # Set in CI, where brains would not be interactive then
    monkeypatch.setattr(pyvista, "OFF_SCREEN", False)
    monkeypatch.setattr(plot_collection, "_collection", None)
    monkeypatch.setattr(PlotManager, "_instance", None)
    monkeypatch.setattr(held_plots, "_enabled", False)
    monkeypatch.setattr(held_plots, "_holding", False)
    for name in held_plots._SHOW_METHODS:
        monkeypatch.setattr(QWidget, name, getattr(QWidget, name))
    # VTK needs native windows, but they don't have to appear on screen.
    held_plots.hold_plots()
    start_collection()
    manager = PlotManager.instance()
    manager.show()
    subjects_dir = tiny_derivatives_root / "subjects"
    with mne.viz.use_3d_backend("pyvistaqt"):
        for subject, condition in (("a", "left"), ("b", "left"), ("b", "right")):
            data = np.linspace(1, 10, 500).reshape(100, 5)
            vertices = [np.arange(100), np.array([], int)]
            stc = mne.SourceEstimate(data, vertices, 0, 0.1, "fsaverage")
            with plot_labels(Node="brain", Subject=subject, Condition=condition):
                stc.plot(subjects_dir=subjects_dir, hemi="lh", smoothing_steps=1)
    first, second, later = (plot.brain for plot in manager.plots)
    manager.compare_combo.setCurrentText("Subject")
    manager.compare_combo.activated.emit(0)
    controls = manager.brain_controls
    assert controls.brains == [first, second]
    first._renderer._widgets["time_slider"].set_value(2)
    first.widgets["surf"].set_value("white")
    first.update_lut(fmax=8)
    assert second._current_time == first._current_time == pytest.approx(0.2)
    assert (second._surf, second.data["fmax"]) == ("white", 8)
    # A label selected in one brain is selected in the others.
    first.widgets["annotation"].set_value("aparc")
    select = VertexSelect(hemi="lh", vertex_id=50)
    label = first._annotation_labels["lh"][first._vertex_to_label_id["lh"][50]]
    publish(first, select)
    assert controls._picked_labels(second) == {label.name}
    publish(second, select)
    assert controls._picked_labels(first) == set()
    publish(second, select)
    # Closing the brain whose controls are shown leaves those of another one.
    manager.plots[0].window.close()
    qtbot.waitUntil(lambda: len(manager.plots) == 2)
    assert controls._leader is second and controls._panel.isVisible()
    # The conditions of the other subject are compared now.
    assert controls.brains == [second, later]
    assert later._current_time == pytest.approx(0.2)
    assert controls._picked_labels(later) == {label.name}
    second._renderer.actions["clear"]._action.trigger()
    assert controls._picked_labels(later) == set()
    manager.close()


def test_plots_open_after_run(qtbot, monkeypatch):
    """Plots are held back during a run, unless their function waits for the user."""
    import matplotlib.pyplot as plt

    monkeypatch.setattr(held_plots, "_enabled", False)
    monkeypatch.setattr(held_plots, "_holding", False)
    for name in held_plots._SHOW_METHODS:
        monkeypatch.setattr(QWidget, name, getattr(QWidget, name))

    windows = []

    def open_window():
        window = QMainWindow()
        windows.append(window)
        qtbot.addWidget(window)
        window.show()
        return window

    held_plots.hold_plots()
    first = open_window()
    # It counts as open, so that it is e.g. added to reports.
    assert first in open_plot_windows()
    assert held_plots.is_held(first)
    held_plots.start_node()
    second = open_window()
    assert held_plots.count_held() == 2
    held_plots.show_for_user(waiting=True)
    assert held_plots.is_held(first) and not held_plots.is_held(second)
    assert not held_plots.is_held(open_window())
    held_plots.show_for_user(waiting=False)
    assert held_plots.is_held(open_window())
    held_plots.show_plots()
    assert held_plots.count_held() == 0
    assert len(open_plot_windows()) == 4
    assert not any(held_plots.is_held(window) for window in open_plot_windows())

    # Figures a function created without showing them are shown for the right node.
    with capture_figures(), plot_labels(Node="unshown"):
        plt.figure()
    assert len(open_plot_windows()) == 5
    plt.close()

    # Nodes with Show turned off close their plots, also those that failed.
    figures = plt.get_fignums()
    with (
        held_plots.hide_plots(),
        capture_figures(close=True) as captured,
        suppress(ValueError),
        plot_labels(Node="hidden"),
    ):
        with plot_labels(Condition="left"):
            assert held_plots.is_held(open_window())
            plt.figure()
        assert len(open_plot_windows()) == 4
        open_window()
        raise ValueError
    assert [labels["Condition"] for labels, _ in captured.figures] == ["left"] * 2
    assert len(open_plot_windows()) == 4 and plt.get_fignums() == figures
    assert not held_plots.is_held(open_window())


def test_report_parts_of_group():
    """Lists of a recording are not mistaken for the recordings of the group."""
    members = ["sub-01", "sub-02"]
    data = [["left 1", "right 1"], ["left 2", "right 2"]]
    assert _parts("evokeds", data, members) == [
        ("evokeds: sub-01", data[0]),
        ("evokeds: sub-02", data[1]),
    ]


PLOT_PLUGIN_CODE = '''
import mne


def plot_raw_browser(raw):
    """Plot raw data with the Qt browser."""
    mne.viz.set_browser_backend("qt")
    return raw.plot(block=False)


def use_browser(fig):
    """Use the browser of the previous node."""
    # Closing the browser deletes its plot.
    print(f"Browser open: {hasattr(fig.mne, 'plt')}")


def make_epochs(raw):
    """Create epochs from the annotations of raw."""
    events, event_id = mne.events_from_annotations(raw)
    return mne.Epochs(raw, events, event_id, tmin=-0.1, tmax=0.3, preload=True)


def make_evokeds(epochs):
    """Average epochs."""
    return epochs.average()


def plot_evoked_figure(evokeds):
    """Plot evokeds with Matplotlib."""
    return evokeds.plot(show=False)

'''


def _port(name):
    return {name: {"accepted_ports": [name], "optional": False}}


def _func_config(inputs, outputs=(), parameters=None):
    return {
        "inputs": {k: v for name in inputs for k, v in _port(name).items()},
        "outputs": {k: v for name in outputs for k, v in _port(name).items()},
        "parameters": parameters or {},
        "target": "file",
        "class_name": None,
    }


PLOT_PLUGIN_CONFIG = {
    "plot_raw_browser": _func_config(["raw"], ["fig"]),
    "use_browser": _func_config(["fig"]),
    "make_epochs": _func_config(["raw"], ["epochs"]),
    "make_evokeds": _func_config(["epochs"], ["evokeds"]),
    "plot_evoked_figure": _func_config(["evokeds"], ["fig"]),
}


def test_plot_functions():
    """Plot nodes are recognized, unless the plugin decides it."""
    assert offers_figures("Evoked.plot-1", _func_config([]))
    assert offers_figures("show_source", _func_config([], ["stc", "brain"]))
    assert offers_figures("my_function", {**_func_config([]), "plot": True})
    assert not offers_figures("plot_text", {**_func_config([]), "plot": False})
    assert not offers_figures("export_raw", _func_config([]))
    assert not offers_figures("plot_command", {**_func_config([]), "command": "x"})


def test_wait_for_plots_blocks_until_closed(qtbot, ct):
    """wait_for_plots returns only after all open plot windows were closed."""
    from mne_nodes.gui.node.node_viewer import NodeViewer

    widget = QWidget()
    qtbot.addWidget(widget)
    widget.show()
    assert widget in open_plot_windows()
    # Node widgets are embedded in the graph and no plot windows to wait for.
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    embedded = viewer.input_node.input_widget
    assert embedded.isVisible() and embedded.isWindow()
    assert embedded not in open_plot_windows()
    QTimer.singleShot(500, widget.close)
    start = time.perf_counter()
    wait_for_plots(poll_interval=50)
    assert time.perf_counter() - start >= 0.4
    assert widget not in open_plot_windows()


def test_wait_for_plots_pumps_non_qt_matplotlib_with_qt_windows(qtbot, monkeypatch):
    """Wait for non-Qt Matplotlib figures without blocking Qt windows."""
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.show()
    figures = [1]
    pauses = []
    shows = []
    matplotlib = SimpleNamespace(
        get_backend=lambda: "TkAgg",
        get_fignums=lambda: figures,
        show=lambda block: shows.append(block),
        pause=lambda interval: (
            pauses.append(interval),
            figures.clear(),
            widget.close(),
        ),
    )
    monkeypatch.setitem(sys.modules, "matplotlib.pyplot", matplotlib)
    monkeypatch.setattr(
        "mne_nodes.backend.pipeline_utils.open_plot_windows",
        lambda: [widget] if widget.isVisible() else [],
    )

    wait_for_plots(poll_interval=20)

    assert shows == [False]
    assert pauses
    assert pauses[0] == 0.001
    assert widget not in open_plot_windows()


@pytest.mark.parametrize("keep_plots_open", [True, False])
def test_controller_wait_for_plots_setting(qtbot, ct, monkeypatch, keep_plots_open):
    """The controller only waits for plots if enabled in the settings."""
    calls = []
    # Closed windows that still exist when the process ends can crash it.
    deleted = []
    closed_window = QWidget()
    closed_window.destroyed.connect(lambda: deleted.append(True))
    closed_window.deleteLater()
    monkeypatch.setattr(
        "mne_nodes.backend.controller.wait_for_plots", lambda: calls.append(True)
    )
    ct.settings.set("keep_plots_open", keep_plots_open)
    ct.wait_for_plots()
    assert calls == ([True] if keep_plots_open else [])
    assert deleted == [True]


def test_keep_plots_open_setting(main_window):
    """The settings dialog persists the plot-waiting preference."""
    main_window.show_settings()
    widget = main_window.settings_dialog.widgets["keep_plots_open"]
    assert widget.value == main_window.settings.get("keep_plots_open")
    widget.value = False
    assert main_window.settings.get("keep_plots_open") is False
    widget.value = True
    assert main_window.settings.get("keep_plots_open") is True
    main_window.settings_dialog.close()


def _read_lines(stream, queue):
    for line in iter(stream.readline, ""):
        queue.put(line)
    stream.close()


def _wait_for_line(queue, text, timeout, output, process):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        try:
            line = queue.get(timeout=0.5)
        except Empty:
            if process.poll() is not None:
                break
            continue
        output.append(line)
        if text in line:
            return line
    raise AssertionError(f"'{text}' not found in output:\n{''.join(output)}")


@pytest.mark.timeout(600)
@pytest.mark.parametrize("keep_plots_open", [True, False])
def test_pipeline_plots_stay_open(
    qtbot, tmp_path, monkeypatch, settings, keep_plots_open
):
    """Plots of a raw->epochs->evokeds pipeline stay open if enabled."""
    pytest.importorskip("mne_qt_browser")
    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.gui.node.node_viewer import NodeViewer
    from mne_nodes.gui.widget_registry import widget_registry
    from tests.conftest import create_test_controller

    ct = create_test_controller(
        settings=settings, tmp_path=tmp_path, monkeypatch=monkeypatch
    )
    settings.set("keep_plots_open", keep_plots_open)

    plugin_dir = tmp_path / "plot_pipeline"
    plugin_dir.mkdir()
    (plugin_dir / "plot_pipeline.py").write_text(PLOT_PLUGIN_CODE, encoding="utf-8")
    config_path = plugin_dir / "plot_pipeline_config.json"
    config_path.write_text(json.dumps(PLOT_PLUGIN_CONFIG), encoding="utf-8")
    ct.load_plugin_path(config_path)
    recording = next(ct.bids_root.rglob("*_eeg.vhdr"))
    ct.set("selected_inputs", {"eeg": [recording.name]})
    ct.flush()

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    in_node = viewer.add_input_node()
    nodes = {
        name: viewer.add_function_node(name)
        for name in (
            "plot_raw_browser",
            "use_browser",
            "make_epochs",
            "make_evokeds",
            "plot_evoked_figure",
            "html_report",
        )
    }
    group_report = viewer.add_function_node("html_report")
    group_report.parameter_guis["report_per"].value = "group"
    eeg_out = in_node.output(port_name="eeg")
    eeg_out.connect_to(nodes["plot_raw_browser"].input(port_name="raw"))
    eeg_out.connect_to(nodes["make_epochs"].input(port_name="raw"))
    for source, port, target in (
        ("plot_raw_browser", "fig", "use_browser"),
        ("make_epochs", "epochs", "make_evokeds"),
        ("make_evokeds", "evokeds", "plot_evoked_figure"),
    ):
        nodes[source].output(port_name=port).connect_to(
            nodes[target].input(port_name=port)
        )
    # Outputs easily confused with "figures" are hidden until they are needed.
    contents = nodes["html_report"].input(port_name="contents")
    hidden = nodes["plot_evoked_figure"].output(port_name="fig")
    assert nodes["plot_raw_browser"].output(port_name="fig").isVisible()
    assert not hidden.isVisible()
    viewer.start_live_connection(nodes["use_browser"].input(port_name="fig"))
    assert hidden.isVisible()
    viewer.end_live_connection()
    assert not hidden.isVisible()
    messages = []
    monkeypatch.setattr(
        "mne_nodes.gui.node.node_viewer.raise_user_attention",
        lambda message, **_kwargs: messages.append(message),
    )
    assert not viewer._validate_execution_connection(hidden, contents, hidden)
    assert len(messages) == 1
    # Reports take results of any type and the figures of plot nodes.
    for source, port in (
        ("plot_raw_browser", "figures"),
        ("make_epochs", "epochs"),
        ("make_evokeds", "evokeds"),
        ("plot_evoked_figure", "figures"),
    ):
        output = nodes[source].output(port_name=port)
        assert viewer._validate_execution_connection(output, contents, output)
        output.connect_to(contents)
    eeg_out.connect_to(contents)
    for source, port in (
        ("make_evokeds", "evokeds"),
        ("plot_evoked_figure", "figures"),
    ):
        nodes[source].output(port_name=port).connect_to(
            group_report.input(port_name="contents")
        )
    # Images of plots can be saved, with or without a report.
    for name in ("plot_raw_browser", "plot_evoked_figure"):
        assert not nodes[name].saves_figures
        nodes[name].figures_button.setChecked(True)
        nodes[name].show_button.setChecked(keep_plots_open)
    settings.set("plot_format", "svg")
    viewer.from_dict(viewer.to_dict())
    plot_node = viewer.node(node_name="plot_evoked_figure")
    assert plot_node.saves_figures and plot_node.shows_figures == keep_plots_open
    deriv_root = ct.ensure_deriv_root()
    old_plots = deriv_root / "plots" / recording.parent.relative_to(ct.bids_root)
    old_plots.mkdir(parents=True)
    old_plot = f"{recording.stem.rpartition('_')[0]}_desc-plotRawBrowser_plot"
    for name in (f"{old_plot}.svg", f"{old_plot}2.png", f"{old_plot}ted.png"):
        (old_plots / name).touch()
    ct.set("selected_inputs", {"eeg": [recording.name], "subject": ["01"]})
    ct.flush()
    node_sequence = viewer.get_node_sequence([viewer.input_node])
    for sequence in node_sequence.values():
        for node in sequence:
            node["checked"] = False

    script_path = tmp_path / "plot_pipeline_run.py"
    script_path.write_text(CodeGenerator(ct, node_sequence).code, encoding="utf-8")
    # Avoid leaking the viewer into later tests through the widget registry
    widget_registry().unregister("viewer", viewer)

    env = os.environ.copy()
    env.pop("MPLBACKEND", None)
    env.pop("PYTEST_CURRENT_TEST", None)
    env["PYTHONUNBUFFERED"] = "1"
    plots = RunPlots()
    env[FOLDER_ENV] = str(plots.folder)
    process = subprocess.Popen(
        [sys.executable, str(script_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=tmp_path,
    )
    queue = Queue()
    Thread(target=_read_lines, args=(process.stdout, queue), daemon=True).start()
    output = []
    try:
        _wait_for_line(queue, "Pipeline finished.", 300, output, process)
        # Plots are kept for later nodes, also if they are not shown.
        assert "Browser open: True" in "".join(output)
        folder = ct.deriv_root / "sub-01"
        report = next(folder.rglob("*_desc-htmlReport_report.html"))
        text = report.read_text(encoding="utf-8")
        titles = (
            "Dataset: eeg",
            "plot_raw_browser",
            "make_epochs",
            "plot_evoked_figure",
        )
        assert all(title in text for title in titles)
        assert "This could not be shown" not in text
        assert "Not available" not in text
        # Only the figures of plot nodes are saved, not the evoked data.
        group = next(folder.rglob("*_desc-groupHtmlReport1_report.html"))
        text = group.read_text(encoding="utf-8")
        assert "no results of make_evokeds are saved" in text
        assert "plot_evoked_figure" in text and "x89PNG" not in text
        # The nodes the figures depend on are listed with their parameters.
        assert "make_epochs" in text
        plots_folder = deriv_root / "plots"
        # Those of an earlier run are replaced, but no other files.
        assert sorted(p.name for p in old_plots.glob(f"{old_plot}*")) == [
            f"{old_plot}.json",
            f"{old_plot}.png",
            f"{old_plot}ted.png",
        ]
        assert (old_plots / f"{old_plot}.png").read_bytes().startswith(b"\x89PNG")
        evoked_plot = next(plots_folder.rglob("*_desc-plotEvokedFigure*_plot.svg"))
        assert "<svg" in evoked_plot.read_text(encoding="utf-8")
        sidecar = evoked_plot.with_suffix(".json").read_text(encoding="utf-8")
        assert "make_epochs" in sidecar
        overview = (ct.deriv_root / "reports.html").read_text(encoding="utf-8")
        assert report.name in overview and group.name in overview
        if keep_plots_open:
            line = _wait_for_line(
                queue, "plot window(s) to be closed", 60, output, process
            )
            # The raw browser and the evoked figure are compared in one window.
            assert int(line.split("Waiting for ")[1].split()[0]) == 1
            time.sleep(3)
            assert process.poll() is None, "Plots were closed with the process."
            # The app can close them, after which the run ends normally.
            n_open, n_held, n_saved = plots.count()
            assert (n_open, n_held) == (1, 0) and n_saved > 1
            plots.close_windows()
            assert process.wait(timeout=30) == 0, "".join(output)
            assert plots.count() == (0, 0, n_saved)
        else:
            assert process.wait(timeout=60) == 0, "".join(output)
            while not queue.empty():
                output.append(queue.get())
            assert "to be closed" not in "".join(output)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=30)
        plots.cleanup()
