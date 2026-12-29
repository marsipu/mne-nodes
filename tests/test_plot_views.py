"""Tests of the plot node and its views."""

import json

import mne
import pytest

from mne_nodes.backend.plot_views import DATA, data_type, draw, type_views, view_meta

PLUGIN = '''
def make_spikes(raw):
    """Find spikes."""
    return [1, 2, 3]


def plot_spikes(spikes, raw=None, color="red"):
    """Plot spikes."""
    drawn.append((spikes, color))


drawn = []
'''
CONFIG = {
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


def test_plot_node_in_pipeline(ct, nodeviewer, monkeypatch):
    """Pipelines plot the data with the view and its parameters."""
    import matplotlib.pyplot as plt

    from mne_nodes.backend.code_generation import CodeGenerator
    from tests._test_utils import run_generated

    monkeypatch.setattr(ct, "wait_for_plots", lambda: None)
    plt.switch_backend("agg")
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
