"""Tests of pipeline runs processing recordings in parallel."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
from mne_bids import get_bids_path_from_fname

from mne_nodes.backend import run_status
from mne_nodes.backend.parallel_run import SharedResults
from mne_nodes.backend.performance import (
    OTHER,
    Measurements,
    RunPerformance,
    best_workers,
)

# Nodes after others in SCRIPT, see test_continue_after_errors
BRANCHES = {
    "# Branches of the recording": """nodes.compare(result=result)
    nodes.report(info=recording.load_info())
    nodes.html_report(contents=routes({"analyze": result}))""",
    "# Branches of the group": """nodes.compare(
        result=group.load("compare", "result", "analyze:result")
    )""",
}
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
    if os.environ.get("NO_SURFACES"):
        _log("surfaces", subject)
        raise ValueError("no surfaces")
    _log("surfaces", subject)
    time.sleep(1)
    return {"subject": subject}


def analyze(surfaces, info, n_jobs=None):
    _log("begin")
    if os.environ.get("TOGETHER"):
        # Only continues if another process works on a recording at the same time.
        end = time.monotonic() + 40
        while len({path.name.split("-")[1] for path in LOG.glob("begin-*")}) < 2:
            assert time.monotonic() < end, "The recordings do not run in parallel."
            time.sleep(0.1)
    if os.environ.get("WINDOW"):
        from qtpy.QtCore import QEventLoop, QTimer
        from qtpy.QtWidgets import QApplication, QWidget

        app = QApplication.instance() or QApplication([])
        window = QWidget()
        window.show()
        loop = QEventLoop()
        QTimer.singleShot(4000, loop.quit)
        loop.exec()
        print("window of", window.windowTitle())
    # A hard-coded n_jobs is limited as well.
    used = len(set(Parallel(n_jobs=8)(delayed(_worker)(i) for i in range(8))))
    _log("analyze", surfaces["subject"], n_jobs, used)
    print("analyzed", info)
    if info == os.environ.get("FAIL"):
        raise ValueError("broken recording")
    if info == os.environ.get("CRASH"):
        os._exit(3)
    return surfaces


def report(info):
    _log("report", info)


def compare(result):
    _log("compare", result)


def summarize(info):
    _log("summarize", len(list(LOG.glob("analyze-*"))))


def combine(info):
    _log("combine", len(list(LOG.glob("analyze-*"))))
    raise ValueError("no average")


def follow(info):
    _log("follow", len(list(LOG.glob("combine-*"))))
"""
SCRIPT = """
import os

from mne_nodes.backend import performance
from mne_nodes.backend.controller import Controller
from mne_nodes.backend.pipeline_script import Pipeline, routes

Controller.load_recent_plugins = lambda self: self.plugins
Controller.load_info = lambda self, source, raw=None: (
    "group" if isinstance(source, list) else source.basename
)
pipeline = Pipeline({config!r})
pipeline.ct.load_plugin_path({plugin!r})
nodes = pipeline.nodes


def available_memory():
    if os.environ.get("MEMORY") == "full":
        workers = getattr(pipeline._parallel, "_workers", [])
        if sum(w.current is not None and not w.closed for w in workers) > 1:
            return 0
    elif os.environ.get("MEMORY") == "short":
        return performance.reserved_memory() + 1000
    return 10**12


performance.available_memory = available_memory
if not os.environ.get("AUTOMATIC"):
    performance.RunPerformance.choose_workers = lambda *args: 2
for recording in pipeline.recordings("eeg"):
    surfaces = nodes.make_surfaces(subject=recording.load_subject())
    result = nodes.analyze(surfaces=surfaces, info=recording.load_info())
    # Branches of the recording
for group in pipeline.groups("subject", ["01"]):
    nodes.summarize(info=group.load_info())
    # Branches of the group
pipeline.finish()
"""


@pytest.fixture
def pipeline_run(ct, tmp_path):
    """Return the script, recordings and functions to run it and read its log."""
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
    ct.settings.set("parallel_runs", True)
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
        "compare": {"inputs": {"result": {}}},
        "report": {"inputs": {"info": {}}},
        "summarize": {"inputs": {"info": {}}, "target": "group"},
        "combine": {
            "inputs": {"info": {}},
            "outputs": {"result": {}},
            "target": "subject",
        },
        "follow": {"inputs": {"info": {}}},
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

    return SimpleNamespace(script=script, names=names, run=run, logged=logged)


def test_parallel_recordings(ct, pipeline_run):
    """Workers divide the cores, share subject results and precede the groups."""
    script, names = pipeline_run.script, pipeline_run.names
    run, logged = pipeline_run.run, pipeline_run.logged

    def measured():
        path = ct.settings.settings_path.with_name("performance.jsonl")
        assert "sub-" not in path.read_text()
        records = map(json.loads, path.read_text().splitlines())
        return [r for r in records if r["function"] == "parallel_steps.analyze"]

    # The first recording shows that these are too short to start processes.
    completed = run(AUTOMATIC="1")
    output = completed.stdout
    assert completed.returncode == 0, output + completed.stderr
    assert "Processing one recording first" in output
    assert "about as fast" in output
    assert [entry.split()[:2] for entry in logged("analyze")] == [["shared", "5"]] * 4
    assert len(measured()) == 4
    # Only the first recording has data, whose size has to be measured with it.
    assert [r["samples"] for r in measured()].count(499) == 1

    completed = run(TOGETHER="1")
    output = completed.stdout
    assert completed.returncode == 0, output + completed.stderr
    assert "Pipeline finished." in output
    assert "\x1e" not in output
    assert logged("surfaces") == ["shared"]
    analyzed = [entry.split() for entry in logged("analyze")]
    assert [entry[:2] for entry in analyzed] == [["shared", "2"]] * 4
    # joblib may give all jobs to its first process while the second starts.
    assert all(int(used) <= 2 for *_, used in analyzed)
    assert logged("summarize") == ["4"]
    # The output of each recording stays together.
    blocks = output.split("╭")[1:5]
    assert sorted(next(n for n in names if f"analyzed {n}" in b) for b in blocks) == (
        sorted(names)
    )
    assert all(block.count("analyzed") == 1 for block in blocks)

    # Without memory, recordings wait or are stopped and processed again later.
    for memory, message in (("short", "Waiting for memory"), ("full", "again later")):
        # The app reads the status of one of them.
        console = {run_status.CONSOLE_ENV: "1"} if memory == "full" else {}
        window = "1" if memory == "short" else ""
        completed = run(MEMORY=memory, WINDOW=window, **console)
        output = completed.stdout
        assert completed.returncode == 0, output + completed.stderr
        assert message in output
        assert "Estimated time: about" in output
        assert all(output.count(f"╰─ ✔ {name}") == 1 for name in names)
        assert logged("summarize")
        if memory == "short":
            # Time spent by the user at a window is not measured.
            assert all(f"window of {name}" in output for name in names)
            assert all(record["seconds"] < 4 for record in measured()[-4:])
        else:
            lines = map(run_status.parse, output.encode().splitlines())
            messages = [message for message in lines if message is not None]
            statuses = [message for message in messages if "rows" in message]
            assert statuses[-1]["decision"]["reason"]
            # The progress is that of the whole run, also of the group at its end.
            counts = [status["done"] for status in statuses]
            assert counts == sorted(counts)
            assert (counts[0], counts[-1]) == (0, 5)
            assert {status["total"] for status in statuses} == {5}
            # The output of each process is sent before a recording is finished.
            sent = [m["run_output"] for m in messages if "run_output" in m]
            assert {output["process"] for output in sent} == {1, 2}
            finished = [m["run_item"]["name"] for m in messages if "run_item" in m]
            assert sorted(finished[:-1]) == sorted(names)
            position = next(
                i
                for i, m in enumerate(messages)
                if "surfaces" in str(m.get("run_output"))
            )
            assert not any("run_item" in m for m in messages[:position])
            assert max(len(status["rows"]) for status in statuses) == 2
            rows = [row for status in statuses for row in status["rows"]]
            # Updates of a recording keep the number of its process.
            parallel = [row for s in statuses if s["workers"] == 2 for row in s["rows"]]
            assert all(row.get("process") for row in parallel if "node" in row)
            nodes = {row.get("node") for row in rows}
            assert nodes >= {"make_surfaces", "analyze", "summarize"}
            assert statuses[-1]["processed"] == {"recordings": 4, "groups": 1}
            assert statuses[-1]["finished"]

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


@pytest.mark.parametrize("mode", ["serial", "parallel", "crash"])
def test_continue_after_errors(ct, pipeline_run, mode):
    """After an error, only what needs the missing result is skipped."""
    names, run, logged = pipeline_run.names, pipeline_run.run, pipeline_run.logged
    script = pipeline_run.script.read_text()
    for comment, code in BRANCHES.items():
        script = script.replace(comment, code)
    pipeline_run.script.write_text(script)
    ct.settings.set("parallel_runs", mode != "serial")

    if mode == "crash":
        # The process of a recording ends, e.g. in a compiled library.
        completed = run(CRASH=names[1])
        assert completed.returncode == 1
        assert "ended with exit code 3" in completed.stdout
        assert sorted(logged("report")) == sorted({*names} - {names[1]})
        # The group is skipped, as it needs all recordings.
        assert len(logged("compare")) == 3
        assert logged("summarize") == ["4"]
        return

    completed = run(FAIL=names[1])
    output = completed.stdout
    assert completed.returncode == 1, output + completed.stderr
    assert "ValueError: broken recording" in output
    assert "1 error, 2 skipped" in output
    assert sorted(logged("report")) == sorted(names)
    assert len(logged("compare")) == 3
    assert logged("summarize") == ["4"]

    # The overview links the reports of all processes, also of the failed recording.
    overview = (ct.deriv_root / "reports.html").read_text(encoding="utf-8")
    reports = list(ct.deriv_root.rglob("*_report.html"))
    assert len(reports) == 4
    assert all(path.name in overview for path in reports)
    assert "Earlier reports" not in overview
    failed = [p for p in reports if "analyze failed" in p.read_text(encoding="utf-8")]
    assert len(failed) == 1

    # A node of the subject is not run again for its other recordings.
    completed = run(NO_SURFACES="1")
    assert completed.returncode == 1
    assert len(logged("surfaces")) == 1
    assert sorted(logged("report")) == sorted(names)
    assert "1 error, 12 skipped" in completed.stdout

    ct.settings.set("continue_on_error", False)
    completed = run(FAIL=names[1])
    assert completed.returncode == 1
    assert "broken recording" in completed.stdout + completed.stderr
    assert logged("summarize") == []


def test_shared_result_disk_full(tmp_path, monkeypatch):
    """A result that can't be saved is returned and computed again by others."""
    write = Path.write_bytes

    def write_partly(path, data):
        write(path, data[: len(data) // 2])
        raise OSError("No space left on device")

    monkeypatch.setattr(Path, "write_bytes", write_partly)
    key = ("subject", "step")
    results = SharedResults(tmp_path)
    for _ in range(2):
        result = results.get(key, lambda: [1, 2, 3], keep_result=True)
        assert result == ([1, 2, 3], False)
    monkeypatch.undo()
    results.get(key, lambda: [1, 2, 3], keep_result=True)
    assert results.get(key, lambda: None, keep_result=True) == ([1, 2, 3], True)


def test_performance_model(tmp_path):
    """Estimates scale with the data and follow the measurements of this device."""

    def record(channels, samples, seconds=None, load=0, parameters="a"):
        size = {"channels": channels, "samples": samples, "sources": 0}
        kind = {"function": "plugin.step", "parameters": parameters}
        measured = {"cores": 1, "workers": 1, "load": load, "seconds": seconds}
        return {**kind, **size, **measured, "memory": None}

    path = tmp_path / "performance.jsonl"
    measurements = Measurements(path)
    assert measurements.predict("seconds", record(64, 1000)) is None
    # A single measurement is scaled with the size of the data.
    measurements.add([record(64, 1000, 2)])
    measurements.load()
    assert measurements.predict("seconds", record(128, 2000)) == pytest.approx(8)
    # Further ones show that the time grows quadratically with the channels here.
    measurements.add(
        [
            record(c, n, 2 * (c / 64) ** 2 * n / 1000)
            for c in (16, 32, 128, 256)
            for n in (500, 1000, 4000)
        ]
        + [record(64, 1000, 200, load=0.9, parameters="b")]
    )
    # Measurements without the size of the recording would distort the estimate.
    measurements.add([record(64, 1, 200)] * 20)
    with path.open("a") as file:
        file.write('{"function": "plug')
    estimate = Measurements(path).predict("seconds", record(512, 2000))
    assert estimate == pytest.approx(256, rel=0.25)

    # A skipped node is never measured, so runs must not wait for that.
    run = SimpleNamespace(
        measurements=measurements,
        _loop_nodes=lambda *_args: ["watershed", "filter"],
        _targets=lambda *_: [{**record(1, 1), "function": "new"}] * 3,
        _is_skipped=lambda name, _: name == "watershed",
    )
    missing = RunPerformance._unmeasured(run, None)
    assert missing == ["filter", "loading and saving"]
    # The time left is shown without them, also if only a later loop has them.
    status = {"finished": None, "failed": [], "done": 1, "total": 2, "unit": "groups"}
    status["end"] = time.time() + 300
    assert run_status.summary(status, details=False).endswith("about 5 min left")
    status["missing"] = missing
    assert run_status.summary(status, details=False).endswith("at least 5 min left")
    status["end"] = time.time()
    assert run_status.summary(status, details=False).endswith("not known yet")

    # The memory of a whole recording with the same nodes counts more than that of
    # single nodes, which includes data of other pipelines, and skipped nodes don't.
    def used(function, gigabytes, workers=1, parameters="a"):
        size = record(64, 1000, parameters=parameters)
        memory = gigabytes * 1024**3
        return {**size, "function": function, "workers": workers, "memory": memory}

    targets = [used(name, 0, 4) for name in ("watershed", "filter", OTHER)]
    run._targets = lambda *_: targets
    run._item_size = lambda _: SimpleNamespace(assumed_memory=0)
    run._baseline = 0
    run.needed_memory = lambda source: RunPerformance.needed_memory(run, source)
    measurements.add([used("watershed", 12), used("filter", 8)])
    measurements.load()
    assert run.needed_memory(None) / 1024**3 == pytest.approx(8)
    measurements.add([used(OTHER, 6), used(OTHER, 6, 2)])
    measurements.load()
    assert run.needed_memory(None) / 1024**3 == pytest.approx(6)
    # Data a process still has is not needed again.
    additional = RunPerformance.additional_memory(run, None)
    assert additional < run.needed_memory(None)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        # Almost as fast as 8
        (lambda n: 80 / n + 5 * (n > 1), 7),
        # Starting processes takes longer than it saves.
        (lambda n: 4 / n + 5 * (n > 1), 1),
        # The recordings slow each other down.
        (lambda n: 80 * n**-0.05, 1),
        (lambda n: 80 / min(n, 3), 3),
    ],
)
def test_best_workers(seconds, expected):
    """Recordings only run in parallel as far as this saves time."""
    assert best_workers(seconds, 8) == expected


def test_recordings_after_subjects(ct, pipeline_run):
    """Workers wait for the results of subjects and skip what needs failed ones."""
    script, names = pipeline_run.script, pipeline_run.names
    ct.settings.set("continue_on_error", True)
    loops = """
for participant in pipeline.participants():
    result = nodes.combine(info=participant.load_info())
for recording in pipeline.recordings("eeg"):
    nodes.follow(info=recording.load_info())
    nodes.compare(result=recording.load("compare", "result", "combine:result"))
for group in"""
    script.write_text(script.read_text().replace("\nfor group in", loops))
    completed = pipeline_run.run()
    output = completed.stdout
    assert completed.returncode == 1, output + completed.stderr
    # The subject has the four recordings, and its loop is between the others.
    assert pipeline_run.logged("combine") == ["4"]
    assert pipeline_run.logged("follow") == ["1"] * 4
    assert not pipeline_run.logged("compare")
    assert "1 error, 4 skipped" in output
    assert all(name in output for name in names)
