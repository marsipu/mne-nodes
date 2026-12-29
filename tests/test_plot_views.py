"""Tests of the plot node and its views."""

import json

import mne
import numpy as np
import pytest

from mne_nodes.backend.array_plot import array_plot_module, plot_array
from mne_nodes.backend.plot_views import DATA, data_type, draw, type_views, view_meta

PLUGIN = '''
import numpy as np


def make_array(raw):
    """Return two time courses and their times."""
    return raw.get_data()[:2, :50], raw.times[:50]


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
    assert not node.input(port_name="events").isVisible()
    node.parameter_guis["title"].value = "Joint"
    node.set_view("Evoked.plot_topomap")
    data.disconnect_from(evoked)
    data.connect_to(evoked)
    assert node.view == "Evoked.plot_topomap"
    assert ct.parameter("ch_type", node.name) is None

    # Inputs of other views keep their connection, but are not used.
    node.set_view("Evoked.plot_topo")
    layout = node.input(port_name="layout")
    nodeviewer.add_function_node("plot")
    events = epochs.output(port_name="epochs")
    layout.accepted_ports.append(events.name)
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
