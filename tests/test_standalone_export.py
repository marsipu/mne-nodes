"""Tests of the pipeline export that runs without mne-nodes."""

import json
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


def get_array(evoked):
    """Return the data of evoked responses."""
    return evoked.data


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
