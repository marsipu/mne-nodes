"""Tests of the pipeline export that runs without mne-nodes."""

import json
import runpy
import subprocess
import sys
from pathlib import Path

import mne
import numpy as np

PLUGIN = '''
import mne


def filter_raw(raw, l_freq=None, h_freq=None):
    """Filter raw data."""
    return raw.filter(l_freq, h_freq, verbose=False)


def make_epochs(raw, events, event_id, tmin=-0.2, tmax=0.5):
    """Create epochs."""
    return mne.Epochs(
        raw, events, event_id, tmin=tmin, tmax=tmax, preload=True, verbose=False
    )


def get_array(evoked, scale=None):
    """Return the data of evoked responses."""
    return evoked.data if scale is None else scale(evoked.data)


def compute_evoked(epochs, condition=None):
    """Average the trials of a condition."""
    evoked = condition.select(epochs).average()
    evoked.comment = condition.name
    return evoked


def grand_average_evoked(evoked):
    """Average evoked responses."""
    return mne.grand_average(evoked)


def combine(responses, weights="equal", epochs=1):
    """Combine the evoked responses of all conditions and filters."""
    assert isinstance(responses, list) and len(responses) == 4
    assert not isinstance(epochs, int)
    return mne.combine_evoked(responses, weights)
'''

CONFIG = {
    "filter_raw": {
        "inputs": {"raw": {}},
        "parameters": {
            "l_freq": {"default": None, "gui": "FloatGui", "none_select": True},
            "h_freq": {"default": None, "gui": "FloatGui", "none_select": True},
        },
        "outputs": {"raw": {"write": "Raw.save"}},
    },
    "make_epochs": {
        "inputs": {"raw": {}, "events": {"read": "read_events"}, "event_id": {}},
        "parameters": {
            "tmin": {"default": -0.2, "gui": "FloatGui"},
            "tmax": {"default": 0.5, "gui": "FloatGui"},
        },
        "outputs": {"epochs": {"write": "Epochs.save"}},
    },
    "compute_evoked": {
        "inputs": {"epochs": {"read": "read_epochs"}},
        "parameters": {
            "condition": {"default": None, "gui": "ConditionGui", "none_select": True}
        },
        "outputs": {"evoked": {"write": "write_evokeds"}},
    },
    "get_array": {
        "inputs": {"evoked": {"read": "read_evokeds"}},
        "parameters": {
            "scale": {"default": None, "gui": "CallableGui", "none_select": True}
        },
        "outputs": {"array": {}},
    },
    "grand_average_evoked": {
        "inputs": {"evoked": {"read": "read_evokeds", "read_kwargs": {"condition": 0}}},
        "outputs": {"evoked": {"write": "write_evokeds"}},
        "target": "group",
    },
    "combine": {
        "inputs": {
            "responses": {
                "types": ["raw", "evoked"],
                "list": True,
                "all_routes": True,
                "all_conditions": True,
            },
            # Connected data replaces the value of the parameter.
            "epochs": {"types": ["epochs"], "optional": True, "all_routes": True},
        },
        "parameters": {
            "weights": {"default": "equal", "gui": "StringGui"},
            "epochs": {"default": 1, "gui": "IntGui"},
        },
        "outputs": {"result": {"types": ["raw", "evoked"], "same_as": "responses"}},
    },
}


def test_standalone_export(ct, tmp_path, monkeypatch, agg_backend):
    """The standalone script gives the results of mne-nodes, without it."""
    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.standalone_export import StandaloneCodeGenerator
    from tests._test_utils import run_generated

    monkeypatch.setattr(ct, "wait_for_plots", lambda: None)
    plugin = tmp_path / "standalone_steps"
    plugin.mkdir()
    (plugin / "standalone_steps.py").write_text(PLUGIN, encoding="utf-8")
    config = plugin / "standalone_steps_config.json"
    config.write_text(json.dumps(CONFIG), encoding="utf-8")
    ct.load_plugin_path(config)
    recording = next(ct.bids_root.rglob("*task-audvis_meg.fif")).name
    groups = {"all": [ct.recording_path(recording)]}
    monkeypatch.setattr(ct, "get_group_by", lambda scope: groups)
    ct.set("selected_inputs", {"meg": [recording], "custom": ["all"]})
    ct.set(
        "conditions",
        [
            {
                "conditions": {
                    "auditory": {"events": ["Auditory"]},
                    "visual": {"events": ["Visual"]},
                }
            }
        ],
    )
    ct.set_parameter("h_freq", 30.0, "filter_raw")
    ct.set_parameter("h_freq", 20.0, "filter_raw-1")
    ct.set_parameter("tmax", 0.4, "make_epochs")
    ct.set_parameter("condition", ["auditory", "visual"], "compute_evoked")
    # Functions are stored as code.
    scale = "def scale(data):\n    import numpy as np\n\n    return np.abs(data)\n"
    ct.set_parameter("scale", scale, "get_array")

    ct.set_parameter("open_report", False, "html_report")
    ct.set_parameter("open_report", False, "html_report-1")
    ct.set_view("plot", "Evoked.plot_joint")
    ct.set_parameter("title", "Joint plot", "plot")
    ct.set_view("plot-1", "plot_compare_evokeds")
    ct.set_view("plot-2", "plot_array")
    ct.set_parameter("title", "Array", "plot-2")
    ct.set_parameter("tstep", 0.1, "plot-2")

    def node(name, inputs, outputs, checked=False, dataset=()):
        return {
            "name": name,
            "function_meta": ct.get_function_meta(name),
            "inputs": {key: sources for key, (sources, _) in inputs.items()},
            "input_ports": {key: ports for key, (_, ports) in inputs.items()},
            "dataset_inputs": list(dataset),
            "outputs": outputs,
            "checked": checked,
        }

    filters = [
        node(name, {"raw": (["tiny_bids"], ["meg"])}, {"raw": ["make_epochs"]}, False)
        for name in ("filter_raw", "filter_raw-1")
    ]
    for description in filters:
        description["dataset_inputs"] = ["raw"]
    sequence = {
        "file": [
            *filters,
            node(
                "make_epochs",
                {
                    "raw": (["filter_raw", "filter_raw-1"], ["raw", "raw"]),
                    "events": (["tiny_bids"], ["events"]),
                    "event_id": (["tiny_bids"], ["event_id"]),
                },
                {"epochs": ["compute_evoked"]},
                dataset=("events", "event_id"),
            ),
            node(
                "compute_evoked",
                {"epochs": (["make_epochs"], ["epochs"])},
                {"evoked": ["grand_average_evoked", "combine"]},
                checked=True,
            ),
            node(
                "combine",
                {
                    "responses": (["compute_evoked"], ["evoked"]),
                    "epochs": (["make_epochs"], ["epochs"]),
                },
                {"result": []},
                checked=True,
            ),
            node(
                "get_array",
                {"evoked": (["compute_evoked"], ["evoked"])},
                {"array": ["plot-2"]},
            )
            | {"condition_inputs": ["evoked"]},
            node("plot-2", {"data": (["get_array"], ["array"])}, {})
            | {"condition_inputs": ["data"], "output_ports": {}},
            # Views calling a method of the data and a function
            *(
                node(
                    name,
                    {"data": (["compute_evoked"], ["evoked"])},
                    {"figures": ["html_report"]},
                )
                | {"condition_inputs": ["data"]}
                for name in ("plot", "plot-1")
            ),
            node(
                "html_report",
                {
                    "contents": (
                        ["tiny_bids", "make_epochs", "plot", "plot-1"],
                        ["events", "epochs", "figures", "figures"],
                    )
                },
                {},
            ),
        ],
        "group": [
            node(
                "grand_average_evoked",
                {"evoked": (["compute_evoked"], ["evoked"])},
                {"evoked": []},
                checked=True,
            ),
            node(
                "html_report-1",
                {"contents": (["compute_evoked", "plot"], ["evoked", "figures"])},
                {},
            ),
        ],
    }
    sequence["group"][0]["condition_inputs"] = ["evoked"]
    combine = sequence["file"][-1]
    combine["condition_inputs"] = ["responses"]
    combine["input_types"] = {"responses": ["evoked"], "epochs": ["epochs"]}

    monkeypatch.chdir(tmp_path)
    deriv_root = ct.ensure_deriv_root(False)
    run_generated(ct, CodeGenerator(ct, sequence))
    results = tmp_path / "standalone"
    code = StandaloneCodeGenerator(ct, sequence, results_root=results).code
    assert "mne_nodes" not in code
    assert ".plot_joint," in code and 'title="Joint plot"' in code
    assert "mne.viz.plot_compare_evokeds," in code
    # The plot of arrays is written into the script.
    assert 'def draw_plot_2(y, title="Array", tstep=0.1):' in code
    assert "scale=make_get_array_scale()" in code
    script = tmp_path / "standalone_pipeline.py"
    script.write_text(code, encoding="utf-8")
    # The script runs with mne-nodes not importable.
    blocked = (
        "import runpy, sys; sys.modules['mne_nodes'] = None; "
        f"runpy.run_path({str(script)!r}, run_name='__main__')"
    )
    process = subprocess.run(
        [sys.executable, "-c", blocked],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=300,
        check=False,
    )
    assert process.returncode == 0, process.stderr + "\n\n" + code
    # Reports show the results per route and condition, and of each recording.
    title = Path(recording).stem
    for label, contents in {
        "htmlReport": ("Dataset: events", "make_epochs: ", "plot-1"),
        "groupHtmlReport1": (
            f"compute_evoked: filter_raw: auditory: {title}",
            f"plot: {title}: filter_raw: auditory",
        ),
    }.items():
        report = next(results.rglob(f"*_desc-{label}_report.html"))
        text = report.read_text(encoding="utf-8")
        assert all(content in text for content in contents)
    assert "is missing in the report" not in process.stdout
    # Its results match those of mne-nodes, saved under the same names.
    expected = sorted(deriv_root.rglob("*ave.fif"))
    assert {path.name for path in expected} == {
        path.name for path in results.rglob("*ave.fif")
    }
    for name in ("grandAverageEvoked", "combine"):
        assert any(name in path.name for path in expected), name
    for path in expected:
        relative = path.relative_to(deriv_root)
        evoked = mne.read_evokeds(path, condition=0, verbose=False)
        other = mne.read_evokeds(results / relative, condition=0, verbose=False)
        assert evoked.nave == other.nave
        np.testing.assert_allclose(evoked.data, other.data)


BRANCHES = '''import mne


def pick_epochs(raw, events, event_id, name="Auditory"):
    """Create the epochs of one event."""
    ids = {key: value for key, value in event_id.items() if name in key}
    return mne.Epochs(raw, events, ids, 0, 0.3, baseline=None, preload=True)


def get_scale(epochs):
    """Return a value that differs between the branches."""
    return len(epochs.events) + 0.5


def average(epochs, condition):
    """Average the trials of a condition."""
    evoked = condition.select(epochs).average()
    evoked.comment = condition.name
    return evoked


def rescale(evoked, scale):
    """Scale evoked data with the value of the same branch."""
    evoked.data *= scale
    return evoked
'''


def test_branches_of_epochs(ct, qtbot, tmp_path, monkeypatch):
    """Branches starting at two epochs nodes share the nodes after them."""
    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.standalone_export import StandaloneCodeGenerator
    from mne_nodes.gui.node.node_viewer import NodeViewer
    from tests._test_utils import run_generated

    config = {
        "pick_epochs": {
            "inputs": {"raw": {}, "events": {}, "event_id": {}},
            "parameters": {"name": {"default": "Auditory", "gui": "StringGui"}},
            "outputs": {"epochs": {}},
        },
        "get_scale": {"inputs": {"epochs": {}}, "outputs": {"scale": {}}},
        "average": {
            "inputs": {"epochs": {}},
            "parameters": {"condition": {"default": [], "gui": "ConditionGui"}},
            "outputs": {"evoked": {}},
        },
        "rescale": {
            "inputs": {"evoked": {}, "scale": {}},
            "outputs": {"evoked": {"write": "write_evokeds"}},
        },
    }
    plugin = tmp_path / "branches"
    plugin.mkdir()
    (plugin / "branches.py").write_text(BRANCHES, encoding="utf-8")
    config_path = plugin / "branches_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    ct.load_plugin_path(config_path)
    recording = next(ct.bids_root.rglob("*task-audvis_meg.fif")).name
    ct.set("selected_inputs", {"meg": [recording]})
    names = ("auditory", "visual")
    conditions = {name: {"events": [name.capitalize()]} for name in names}
    ct.set("conditions", [{"conditions": conditions}])

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    average = viewer.add_function_node("average")
    rescale = viewer.add_function_node("rescale")
    ct.set_parameter("condition", list(names), average.name)
    average.output(port_name="evoked").connect_to(rescale.input(port_name="evoked"))
    for index, name in enumerate(names):
        epochs = viewer.add_function_node("pick_epochs")
        scale = viewer.add_function_node("get_scale")
        epochs.xy_pos = [0, 500 * index]
        # The routes of the inputs are named after other nodes, in another order.
        scale.xy_pos = [300, -500 * index]
        ct.set_parameter("name", name.capitalize(), epochs.name)
        for source, target in (("meg", "raw"), ("events",) * 2, ("event_id",) * 2):
            viewer.input_node.output(port_name=source).connect_to(
                epochs.input(port_name=target)
            )
        output = epochs.output(port_name="epochs")
        output.connect_to(average.input(port_name="epochs"))
        output.connect_to(scale.input(port_name="epochs"))
        scale.output(port_name="scale").connect_to(rescale.input(port_name="scale"))
    rescale.set_saved_outputs(["evoked"])
    routes, conflicts, _, matched = viewer.node_routes()
    assert not conflicts
    assert routes[rescale] == ["pick_epochs", "pick_epochs-1"]
    assert matched[rescale]["scale"] == {
        "get_scale": "pick_epochs",
        "get_scale-1": "pick_epochs-1",
    }

    deriv_root = ct.ensure_deriv_root(False)
    sequence = viewer.get_node_sequence([viewer.input_node])
    run_generated(ct, CodeGenerator(ct, sequence))
    results = tmp_path / "standalone"
    code = StandaloneCodeGenerator(ct, sequence, results_root=results).code
    script = tmp_path / "standalone_branches.py"
    script.write_text(code, encoding="utf-8")
    runpy.run_path(str(script), run_name="__main__")
    for root in (deriv_root, results):
        saved = [mne.read_evokeds(p, 0) for p in root.rglob("*_ave.fif")]
        # Each route has its own condition, scaled with the value of its epochs.
        assert len(saved) == 2
        assert {evoked.comment for evoked in saved} == set(names)
    for path in deriv_root.rglob("*_ave.fif"):
        evoked = mne.read_evokeds(path, 0)
        other = mne.read_evokeds(results / path.relative_to(deriv_root), 0)
        np.testing.assert_allclose(evoked.data, other.data)
