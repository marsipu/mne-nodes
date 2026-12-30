"""Tests of the plot node and its views."""

import json

import mne
import numpy as np
import pytest
from qtpy.QtWidgets import QApplication

from mne_nodes.backend.array_plot import array_plot_module, plot_array
from mne_nodes.backend.function_meta import api_url
from mne_nodes.backend.plot_views import (
    DATA,
    VIEW,
    data_type,
    draw,
    type_views,
    view_meta,
)

PLUGIN = '''
import mne
import numpy as np


def make_array(raw):
    """Return two time courses and their times."""
    return raw.get_data()[:2, :50], raw.times[:50]


def make_dipoles(raw):
    """Return a dipole in the head."""
    dipoles = mne.Dipole([0.0], [[0, 0, 0.05]], [1e-8], [[0, 1, 0]], [90.0])
    return dipoles, mne.transforms.Transform("head", "mri"), "fsaverage"


def make_spikes(raw):
    """Find spikes."""
    return [1, 2, 3]


def plot_spikes(spikes, raw=None, color="red"):
    """Plot spikes."""
    drawn.append((spikes, color))


drawn = []
'''
CONFIG = {
    "make_array": {"inputs": {"raw": {}}, "outputs": {"envelope": {}, "times": {}}},
    "make_dipoles": {
        "inputs": {"raw": {}},
        "outputs": {"dipoles": {}, "trans": {}, "subject": {}},
    },
    "make_spikes": {"inputs": {"raw": {}}, "outputs": {"spikes": {}}},
    "plot_spikes": {
        "inputs": {"spikes": {}, "raw": {"optional": True}},
        "parameters": {"color": {"default": "red", "gui": "StringGui"}},
        "plot_for": "spikes",
        "view": "Spikes over time",
    },
}


@pytest.fixture
def spikes_plugin(ct, tmp_path):
    """Load a plugin with a new type of data and a view for it."""
    folder = tmp_path / "spikes"
    folder.mkdir()
    (folder / "spikes.py").write_text(PLUGIN, encoding="utf-8")
    config = folder / "spikes_config.json"
    config.write_text(json.dumps(CONFIG), encoding="utf-8")
    ct.load_plugin_path(config)
    return config


def test_view_types():
    """Data gets the views of its type, also with unusual names of outputs."""
    for names, expected in (
        (["residual", "evoked", "inst"], "evoked"),
        (["power", "averagetfr", "epochstfr"], "tfr"),
        (["stc", "sourceestimate", "src"], "stc"),
        (["inv", "inverseoperator", "src"], None),
        (["df", "dataframe"], None),
        (["inst"], None),
        (["time_courses"], "array"),
    ):
        assert data_type(names, {}) == expected
    views = type_views("evoked", {})
    assert next(iter(views)) == "Evoked.plot_joint"
    assert {"Evoked.plot_topomap", "plot_compare_evokeds"} <= views.keys()
    # They are named like their functions.
    assert views["Evoked.plot_topomap"] == "plot_topomap"
    page = "https://mne.tools/stable/generated/mne.Evoked.html#mne.Evoked.plot_topomap"
    assert api_url("plot", view_meta("Evoked.plot_topomap", {})) == page
    # The data is an input of all views, others keep their name.
    meta = view_meta("Evoked.plot_white", {})
    assert list(meta["inputs"]) == [DATA, "noise_cov"]
    assert not meta["inputs"]["noise_cov"]["optional"]

    # Data of a class without the method, or missing other data, is explained.
    with pytest.raises(ValueError, match="another view"):
        draw(view_meta("Evoked.plot_joint", {}), None, mne.create_info(1, 1.0))


def test_plot_node(ct, nodeviewer, spikes_plugin):
    """The node adapts to its data and view, and keeps the settings of each view."""
    source = nodeviewer.input_node
    raw = source.output(port_name="eeg")
    epochs = nodeviewer.add_function_node("test_epochs")
    evokeds = nodeviewer.add_function_node("test_evokeds")
    node = nodeviewer.add_function_node("plot", connected={"raw": {"port_to": raw}})
    assert node.view == "Raw.plot"
    assert "duration" in node.parameter_guis and node.input(port_name="events")

    # Data of another type changes the view, one of the same type doesn't.
    data = node.input(port_name=DATA)
    data.disconnect_from(raw)
    evoked = evokeds.output(port_name="evokeds")
    data.connect_to(evoked)
    assert node.view == "Evoked.plot_joint"
    assert node._title_item.toPlainText() == "plot_evoked" and node.name == "plot"
    assert not node.input(port_name="events").isVisible()
    # The row of the view fits the views of the data.
    nodeviewer.show()
    new = nodeviewer.add_function_node("plot")
    QApplication.processEvents()
    new.input(port_name=DATA).connect_to(evoked)
    assert new.view_proxy.size().width() > new.view_combo.sizeHint().width()
    nodeviewer.remove_node(new)
    node.parameter_guis["title"].value = "Joint"
    node.set_view("Evoked.plot_topomap")
    data.disconnect_from(evoked)
    data.connect_to(evoked)
    assert node.view == "Evoked.plot_topomap"
    assert ct.parameter("ch_type", node.name) is None

    # The first and changed parameters are shown, the others with a button.
    def shown():
        frames = node.parameter_frames.items()
        return [name for name, frame in frames if name != VIEW and not frame.isHidden()]

    assert len(shown()) == 6
    node.parameter_guis["cmap"].value = "Reds"
    ct.settings.set("shown_parameters", "3")
    nodeviewer.update_shown_parameters()
    assert len(shown()) == 4 and "cmap" in shown()
    size = node.width, node.height
    node._more_button().click()
    assert len(shown()) == len(node.parameter_guis)
    assert node.height > size[1]
    node._more_button().click()
    assert len(shown()) == 4 and (node.width, node.height) == size

    # Inputs of other views keep their connection, but are not used.
    node.set_view("Evoked.plot_topo")
    layout = node.input(port_name="layout")
    nodeviewer.add_function_node("plot")
    events = epochs.output(port_name="epochs")
    layout.types.append("epochs")
    layout.connect_to(events)
    node.set_view("Evoked.plot_joint")
    assert layout.connected_ports and layout.isVisible()
    assert node.get_description()[0]["inputs"] == {DATA: [evokeds.name]}
    assert epochs.connected_outputs()["epochs"] == []
    assert node.parameter_guis["title"].value == "Joint"

    # Pipeline files keep all of it.
    nodeviewer.from_dict(nodeviewer.to_dict())
    node = nodeviewer.function_nodes["plot"]
    assert node.view == "Evoked.plot_joint"
    assert node.input(port_name="layout").connected_ports
    assert ct.func_parameters("plot")["title"] == "Joint"
    assert nodeviewer.function_nodes["plot-1"].view is None

    # Plugins add types and views, which stay chosen without the plugin.
    spikes = nodeviewer.add_function_node("make_spikes")
    output = spikes.output(port_name="spikes")
    node = nodeviewer.add_function_node("plot", connected={"in": {"port_to": output}})
    assert node.view == "plot_spikes" and "color" in node.parameter_guis
    menu = ct.get_functions_categorized()
    assert "plot_spikes" not in {
        name
        for category in menu.values()
        for names in category.values()
        for name in names
    }
    ct.disable_plugin("spikes")
    assert node.view == "plot_spikes" and not node.parameter_guis


def test_connect_figure(ct, nodeviewer, spikes_plugin):
    """A 3D figure shares the input with the data, and limits the views."""
    raw = nodeviewer.input_node.output(port_name="eeg")
    dipoles = nodeviewer.add_function_node("make_dipoles").output(port_name="dipoles")
    evokeds = nodeviewer.add_function_node("test_evokeds").output(port_name="evokeds")
    figure = nodeviewer.add_function_node("plot").output(port_name="fig")
    node = nodeviewer.add_function_node("plot", connected={"d": {"port_to": dipoles}})
    data = node.input(port_name=DATA)
    ct.set_parameter("mode", "outlines", node.name)
    data.connect_to(figure)
    assert node.view == "Dipole.plot_locations"
    assert node.parameter_guis["mode"].value == "arrow"
    description = node.get_description()[0]
    assert description["inputs"][DATA] == ["make_dipoles"]
    assert description["inputs"]["fig"] == ["plot"]
    assert nodeviewer.node_routes()[0][node] is None
    # Only one figure, and only data with a view that can draw into it
    other = nodeviewer.add_function_node("plot").output(port_name="fig")
    assert not data.compatible(other) and not data.compatible(raw)
    data.disconnect_from(dipoles)
    assert data.missing_connection
    data.connect_to(evokeds)
    assert node.view == "Evoked.plot_field" and not data.missing_connection
    nodeviewer.from_dict(nodeviewer.to_dict())
    node = nodeviewer.function_nodes["plot-1"]
    assert node.view == "Evoked.plot_field"
    assert node.get_description()[0]["inputs"]["fig"] == ["plot"]
    # Without the figure, all views are offered again.
    data = node.input(port_name=DATA)
    data.disconnect_from(nodeviewer.function_nodes["plot"].output(port_name="fig"))
    assert node.view_combo.count() > 1


@pytest.mark.native_window
def test_draw_into_figure(ct, nodeviewer, spikes_plugin, monkeypatch, tmp_path):
    """Plots are drawn into the 3D figure of another node, also a hidden one."""
    import pyvista
    from qtpy.QtWidgets import QApplication, QWidget

    from mne_nodes.backend import held_plots, plot_collection
    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.pipeline_utils import open_plot_windows
    from mne_nodes.backend.plot_images import close_kept_plots
    from mne_nodes.backend.standalone_export import StandaloneCodeGenerator
    from tests._test_utils import run_generated

    monkeypatch.setattr(pyvista, "OFF_SCREEN", False)
    monkeypatch.setattr(ct, "wait_for_plots", lambda: None)
    monkeypatch.setattr(plot_collection, "_collection", None)
    monkeypatch.setattr(held_plots, "_enabled", False)
    monkeypatch.setattr(held_plots, "_holding", False)
    for name in held_plots._SHOW_METHODS:
        monkeypatch.setattr(QWidget, name, getattr(QWidget, name))
    held_plots.hold_plots()
    recording = next(ct.bids_root.rglob("*_eeg.vhdr")).name
    ct.set("selected_inputs", {"eeg": [recording]})
    folder = ct.ensure_deriv_root(False) / "plots"
    dipoles = nodeviewer.add_function_node("make_dipoles")
    nodeviewer.input_node.output(port_name="eeg").connect_to(
        dipoles.input(port_name="raw")
    )
    nodes = []
    for color, scale in (("#ff0000", 0.02), ("#00ff00", 0.03), ("#0000ff", 0.01)):
        connected = {"d": {"port_to": dipoles.output(port_name="dipoles")}}
        node = nodeviewer.add_function_node("plot", connected=connected)
        for name in ("trans", "subject"):
            dipoles.output(port_name=name).connect_to(node.input(port_name=name))
        if nodes:
            # Two plots are drawn into the same figure.
            node.input(port_name=DATA).connect_to(nodes[0].output(port_name="fig"))
        for name, value in (("mode", "sphere"), ("color", color), ("scale", scale)):
            ct.set_parameter(name, value, node.name)
        node.figures_button.setChecked(True)
        node.show_button.setChecked(bool(nodes))
        nodes.append(node)
    sequence = nodeviewer.get_node_sequence([nodeviewer.input_node])
    for description in (node for group in sequence.values() for node in group):
        description["checked"] = False
    earlier = open_plot_windows()

    def shown():
        return [window for window in open_plot_windows() if window not in earlier]

    code = StandaloneCodeGenerator(ct, sequence, results_root=tmp_path).code
    assert code.count("fig=figure_3d(") == 2
    compile(code, "standalone", "exec")
    with mne.viz.use_3d_backend("pyvistaqt"):
        run_generated(ct, CodeGenerator(ct, sequence))
        assert len(shown()) == 1
        images = {
            p.stem.split("desc-")[1]: p.read_bytes() for p in folder.rglob("*.png")
        }
        assert len(images) == 3 and len(set(images.values())) >= 2
        shown()[0].close()

        # The run repeats plots of workers with the figures they are drawn into.
        plot_collection.start_collection(tmp_path)
        collection = plot_collection._collection
        plot_collection.start_plot_node(repeatable=True)
        dipole = ct.plugins["spikes"].make_dipoles(None)[0]

        def plot(dipoles, fig=None):
            return dipoles.plot_locations(None, None, mode="sphere", fig=fig)

        def call(node, **arguments):
            with plot_collection.plot_labels(Node=node, Task="rest"):
                return plot_collection.call_plotting(plot, arguments)

        figure = call("first", dipoles=dipole)
        with plot_collection.plot_labels(Node="second", Task="rest"):
            held_plots.show_kept(figure.plotter.app_window)
            plot_collection.call_plotting(plot, {"dipoles": dipole, "fig": figure})
        assert len(list(tmp_path.glob("call-*"))) == 2
        close_kept_plots()
        monkeypatch.setattr(collection, "_sender", None)
        monkeypatch.setattr(collection, "_receive_window", lambda *_args: None)
        drawn = []

        def plot_again(name, arguments):
            result = plot(**arguments)
            drawn.append((name, arguments.get("fig"), result))
            return result

        monkeypatch.setattr(collection, "plot", plot_again)
        monkeypatch.setattr(held_plots, "_holding", False)
        plot_collection.receive_plots(tmp_path, finished=True)
        (_, _, first), (name, target, _) = drawn
        assert name == "second" and target is first
        first.plotter.app_window.close()
    QApplication.processEvents()


def test_plugin_view_runs(ct, spikes_plugin):
    """Views of plugins get the data as the input they name."""
    from mne_nodes.backend.pipeline_script import Pipeline

    ct.set_view("plot", "plot_spikes")
    ct.set_parameter("color", "blue", "plot")
    function = Pipeline(ct).resolve("plot")
    function(data=[1, 2], **ct.func_parameters("plot"))
    assert ct.plugins["spikes"].drawn == [([1, 2], "blue")]


def test_plot_node_in_pipeline(ct, nodeviewer, monkeypatch, agg_backend):
    """Pipelines plot the data with the view and its parameters."""
    from mne_nodes.backend.code_generation import CodeGenerator
    from tests._test_utils import run_generated

    monkeypatch.setattr(ct, "wait_for_plots", lambda: None)
    recording = next(ct.bids_root.rglob("*_eeg.vhdr")).name
    ct.set("selected_inputs", {"eeg": [recording]})
    plots = ct.ensure_deriv_root(False) / "plots"
    raw = nodeviewer.input_node.output(port_name="eeg")
    nodes = []
    for view in ("Raw.plot_psd", "Raw.plot_sensors"):
        node = nodeviewer.add_function_node("plot", connected={"r": {"port_to": raw}})
        node.set_view(view)
        node.figures_button.setChecked(True)
        node.show_button.setChecked(False)
        nodes.append(node)
    ct.set_parameter("fmax", 20.0, "plot")
    nodes[1].parameter_guis["kind"].value = "topomap"
    sequence = nodeviewer.get_node_sequence(nodes)
    for description in (node for group in sequence.values() for node in group):
        description["checked"] = False
    run_generated(ct, CodeGenerator(ct, sequence))
    assert len(list(plots.rglob("*.png"))) == 2
    parameters = [json.loads(p.read_text("utf-8")) for p in plots.rglob("*.json")]
    assert "20.0" in json.dumps(parameters)


@pytest.mark.parametrize(
    ("axis", "expected"),
    (
        ({}, [0, 1, 2, 3, 4]),
        ({"tmin": -1.0, "tstep": 0.5}, [-1, -0.5, 0, 0.5, 1]),
        ({"tmin": 1.0, "tmax": 2.0}, [1, 1.25, 1.5, 1.75, 2]),
        # The end can be the last value or behind it.
        ({"tmax": 0.4, "tstep": 0.1}, [0, 0.1, 0.2, 0.3, 0.4]),
        ({"tmin": 1.0, "tmax": 1.5, "tstep": 0.1}, [1, 1.1, 1.2, 1.3, 1.4]),
        ({"tmax": 1.0, "tstep": 0.1}, None),
        ({"x": [1, 2, 4, 8, 16]}, [1, 2, 4, 8, 16]),
        ({"x": [1, 2]}, None),
    ),
)
@pytest.mark.parametrize("transpose", (False, True))
def test_plot_array(agg_backend, axis, expected, transpose):
    """The generated function draws the same lines as the view, with the same checks."""
    y = np.arange(15.0).reshape(3, 5)
    parameters = {
        **{key: value for key, value in axis.items() if key != "x"},
        "title": "Title",
        "labels": ["a", "b", "c"],
        "transpose": transpose,
        "ylim": (0.0, 20.0),
        "color": "#ff0000",
        "grid": True,
        "marker": None,
    }
    namespace = {}
    x = {"x": axis["x"]} if "x" in axis else {}
    code = array_plot_module("plot_lines", parameters, "values", "x" if x else None)
    exec(code, namespace)  # noqa: S102
    data = y.T if transpose else y
    if expected is None:
        with pytest.raises(ValueError):
            plot_array(data, **x, **parameters)
        with pytest.raises(ValueError):
            namespace["plot_lines"](data, **x)
        return
    figures = (plot_array(data, **x, **parameters), namespace["plot_lines"](data, **x))
    for figure in figures:
        ax = figure.axes[0]
        assert len(ax.lines) == 3
        for line, row in zip(ax.lines, y, strict=True):
            np.testing.assert_allclose(line.get_xdata(), expected)
            np.testing.assert_allclose(line.get_ydata(), row)
            assert line.get_color() == "#ff0000"
        assert ax.get_title() == "Title" and ax.get_ylim() == (0, 20)
        assert [text.get_text() for text in ax.get_legend().texts] == ["a", "b", "c"]
    # A single line, and data which has to be reduced first
    assert len(plot_array(y[0], **x).axes[0].lines) == 1
    with pytest.raises(ValueError, match="dimensions"):
        plot_array(y[None])


def test_export_array_plot(ct, nodeviewer, spikes_plugin, tmp_path, agg_backend):
    """The configured plot of an array becomes a node of its own."""
    from mne_nodes.gui.function_widgets import FunctionImporter

    arrays = nodeviewer.add_function_node("make_array")
    envelope, times = (arrays.output(port_name=name) for name in ("envelope", "times"))
    node = nodeviewer.add_function_node("plot", connected={"p": {"port_to": envelope}})
    assert node.view == "plot_array"
    ct.set_parameter("tstep", 0.1, "plot")
    ct.set_parameter("ylabel", "Power", "plot")
    ct.set_parameter("linestyle", "--", "plot")
    ct.set_parameter("labels", ["a", "b"], "plot")
    assert node.parameter_frames["tstep"].isEnabled()
    node.input(port_name="x").connect_to(times)
    assert not node.parameter_frames["tstep"].isEnabled()

    code, config = node.custom_node("plot_power")
    importer = FunctionImporter(
        plugin_name="power_plots",
        destination_dir=tmp_path,
        on_saved=ct.load_plugin_path,
    )
    nodeviewer.window().destroyed.connect(importer.deleteLater)
    importer.func_config = {"plot_power": config}
    importer.analyze_code(code)
    assert importer.save()
    meta = ct.get_function_meta("plot_power")
    assert list(meta["inputs"]) == ["envelope", "times"]
    parameters = ct.func_parameters("plot_power")
    labels = {"labels": ("a", "b")}
    assert parameters == {"ylabel": "Power", **labels, "linestyle": "--"}
    assert nodeviewer.add_function_node("plot_power").parameter_guis["labels"].value
    figure = ct.plugins["power_plots"].plot_power(np.ones((2, 5)), np.arange(5))
    assert len(figure.axes[0].lines) == 2
    importer.close()
