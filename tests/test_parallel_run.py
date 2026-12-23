"""Tests of pipeline runs processing recordings in parallel."""

import json
import os
import subprocess
import sys

import psutil
from mne_bids import get_bids_path_from_fname

PLUGIN = """
import os
import time
from pathlib import Path

from joblib import Parallel, delayed

LOG = Path(__file__).with_name("log")


def _log(name, *values):
    path = LOG / f"{name}-{os.getpid()}-{time.monotonic_ns()}"
    path.write_text(" ".join(map(str, values)))


def _worker(_):
    time.sleep(0.2)
    return os.getpid()


def make_surfaces(subject):
    _log("surfaces", subject)
    time.sleep(1)
    return {"subject": subject}


def analyze(surfaces, info, n_jobs=None):
    # A hard-coded n_jobs is limited as well.
    used = len(set(Parallel(n_jobs=8)(delayed(_worker)(i) for i in range(8))))
    _log("analyze", surfaces["subject"], n_jobs, used)
    print("analyzed", info)
    if info == os.environ.get("FAIL"):
        raise ValueError("broken recording")
    return surfaces


def summarize(info):
    _log("summarize", len(list(LOG.glob("analyze-*"))))
"""
SCRIPT = """
from mne_nodes.backend.controller import Controller
from mne_nodes.backend.pipeline_script import Pipeline

Controller.load_recent_plugins = lambda self: self.plugins
Controller.load_info = lambda self, source, raw=None: (
    "group" if isinstance(source, list) else source.basename
)
pipeline = Pipeline({config!r})
pipeline.ct.load_plugin_path({plugin!r})
nodes = pipeline.nodes
for recording in pipeline.recordings("eeg"):
    surfaces = nodes.make_surfaces(subject=recording.load_subject())
    nodes.analyze(surfaces=surfaces, info=recording.load_info())
for group in pipeline.groups("subject", ["01"]):
    nodes.summarize(info=group.load_info())
pipeline.finish()
"""


def test_parallel_recordings(ct, tmp_path):
    """Workers divide the cores, share subject results and precede the groups."""
    first = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    paths = [first, *(first.copy().update(run=str(run)) for run in (97, 98, 99))]
    for path in paths[1:]:
        path.fpath.touch()
    names = [path.basename for path in paths]
    for folder in ("mri", "surf", "label"):
        (ct.ensure_subjects_dir(False) / "shared" / folder).mkdir(parents=True)
    ct.ensure_deriv_root()
    ct.set("coreg_subjects", dict.fromkeys(names, "shared"))
    ct.set("selected_inputs", {"eeg": names})
    ct.settings.set("run_cores", 5)
    ct.settings.set("parallel_recordings", 2)
    ct.flush()

    plugin = tmp_path / "plugin"
    log = plugin / "log"
    log.mkdir(parents=True)
    (plugin / "parallel_steps.py").write_text(PLUGIN)
    n_jobs = {"gui": "IntGui", "default": None, "none_select": True}
    meta = {
        "make_surfaces": {"inputs": {"subject": {}}, "outputs": {"surfaces": {}}},
        "analyze": {
            "inputs": {"surfaces": {}, "info": {}},
            "parameters": {"n_jobs": n_jobs},
            "outputs": {"result": {}},
        },
        "summarize": {"inputs": {"info": {}}, "target": "group"},
    }
    config = plugin / "parallel_steps_config.json"
    config.write_text(json.dumps(meta))
    script = tmp_path / "run.py"
    script.write_text(SCRIPT.format(config=str(ct.config_path), plugin=str(config)))

    def run(**env):
        for path in log.iterdir():
            path.unlink()
        return subprocess.run(
            [sys.executable, str(script)],
            capture_output=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", **env},
            timeout=80,
            check=False,
        )

    def logged(name):
        return [path.read_text() for path in log.glob(f"{name}-*")]

    completed = run()
    output = completed.stdout
    assert completed.returncode == 0, output + completed.stderr
    assert "Pipeline finished." in output
    assert "\x1e" not in output
    assert logged("surfaces") == ["shared"]
    analyzed = [entry.split() for entry in logged("analyze")]
    assert [entry[:2] for entry in analyzed] == [["shared", "2"]] * 4
    # joblib may give all jobs to its first process while the second starts.
    assert all(int(used) <= 2 for *_, used in analyzed)
    assert len({path.name.split("-")[1] for path in log.glob("analyze-*")}) == 2
    assert logged("summarize") == ["4"]
    # The output of each recording stays together.
    blocks = output.split("╭")[1:5]
    assert sorted(next(n for n in names if f"analyzed {n}" in b) for b in blocks) == (
        sorted(names)
    )
    assert all(block.count("analyzed") == 1 for block in blocks)

    completed = run(FAIL=names[0])
    assert completed.returncode == 1
    assert "broken recording" in completed.stdout
    assert f"because of an error in: {names[0]}" in completed.stderr
    assert logged("summarize") == []

    # Stopping the run ends its workers.
    process = subprocess.Popen(
        [sys.executable, str(script)], stdout=subprocess.PIPE, encoding="utf-8"
    )
    for line in process.stdout:
        if "Started" in line:
            break
    workers = psutil.Process(process.pid).children(recursive=True)
    process.kill()
    process.wait()
    assert workers
    assert psutil.wait_procs(workers, timeout=20)[1] == []
    process.stdout.close()
