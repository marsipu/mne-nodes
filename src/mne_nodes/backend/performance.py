"""Measure the time and memory of pipeline nodes and estimate those of later runs.

Each run adds its measurements to a file next to the settings of the device. They
contain the function and the size of the data, but no names of recordings.

The time and memory of a function are assumed to be proportional to the size of
the data. The more measurements with different sizes there are, the more the
estimate follows them instead.
"""

import ast
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import psutil
from filelock import FileLock
from mne_bids import BIDSPath

from mne_nodes.backend import parallel_run, process_log
from mne_nodes.backend.pipeline_utils import UserTime, label_plot_windows
from mne_nodes.backend.run_levels import ALL, FILE, GROUP, SUBJECT
from mne_nodes.backend.run_status import RunStatus
from mne_nodes.backend.subject_files import expected_up_to_date

FILE_NAME = "performance.jsonl"
# Measurements used per function, and the file size at which older ones are removed
MAX_RECORDS = 200
MAX_FILE_SIZE = 5_000_000
SAMPLE_INTERVAL = 0.5
# Loading, saving and everything else of a recording that is not in a node
OTHER = "(other)"
# What users read for it
_LOADING = "loading and saving"
# Starting a process for parallel recordings, and its seconds if never measured
START = "(start)"
# The pipeline for nodes using several datasets together in a script
TOGETHER = "together"
# The level of the items of each method of a pipeline to loop over them
LEVEL_METHODS = {
    "recordings": FILE,
    "participants": SUBJECT,
    "groups": GROUP,
    "all_groups": ALL,
}
_ASSUMED_START = 5.0
# Parallel recordings tried first, and at most twice the number measured later
_FIRST_WORKERS = 4
# Time to be saved to process recordings in parallel, and to do with fewer
_MIN_GAIN = 0.1
# How time and memory are assumed to grow without measurements: in proportion to
# channels, samples and sources, and independent of cores. Parallel recordings slow
# each other down, because they share the memory and disk. The memory of a process
# does not depend on the others, so a difference would come from other pipelines.
_PRIOR_SLOPES = {
    "seconds": {
        "channels": 1.0,
        "samples": 1.0,
        "sources": 1.0,
        "cores": 0.0,
        "workers": 0.5,
    },
    "memory": {"channels": 1.0, "samples": 1.0, "sources": 1.0},
}
_PRIOR_STRENGTH = 1.0
# Measurements with other parameters tell less about the time.
_OTHER_PARAMETERS_WEIGHT = 0.1
_BYTES_PER_VALUE = 8
# Copies of a recording assumed to be in memory without measurements
_ASSUMED_COPIES = 4
_MEGABYTE = 1024**2
# Memory of a process without data, assumed before a run starts
_ASSUMED_BASELINE = 300 * _MEGABYTE


# Memory ###############################################################################
def available_memory() -> int:
    """Return the memory available without swapping, in bytes."""
    return psutil.virtual_memory().available


def critical_memory() -> int:
    """Return the available memory below which the system may freeze."""
    return max(500 * _MEGABYTE, int(0.04 * psutil.virtual_memory().total))


def reserved_memory() -> int:
    """Return the memory left to other applications when a recording starts."""
    return max(1000 * _MEGABYTE, int(0.1 * psutil.virtual_memory().total))


def used_memory(pid: int | None = None) -> int:
    """Return the memory of a process and the processes it started, in bytes."""
    try:
        process = psutil.Process(pid)
        processes = [process, *process.children(recursive=True)]
    except psutil.Error:
        return 0
    total = 0
    for item in processes:
        try:
            total += item.memory_info().rss
        except psutil.Error:
            continue
    return total


# Size of the data #####################################################################
@dataclass(frozen=True)
class DataSize:
    """The size of a recording, or of all recordings of a group."""

    channels: float = 1
    samples: float = 1

    @property
    def assumed_memory(self) -> int:
        return int(_ASSUMED_COPIES * _BYTES_PER_VALUE * self.channels * self.samples)


# The size of a recording whose files were not found
_NO_FILES = DataSize(64, 1.0)


def _recording_size(path: Path) -> DataSize:
    """Return the size of a recording from its BIDS sidecar, or else its files."""
    try:
        sidecar = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        samples = float(sidecar["RecordingDuration"]) * float(
            sidecar["SamplingFrequency"]
        )
        channels = sum(
            count
            for key, count in sidecar.items()
            if key.endswith("ChannelCount") and isinstance(count, int)
        )
        if channels > 0 and samples > 0:
            return DataSize(channels, samples)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    files = path.rglob("*") if path.is_dir() else path.parent.glob(f"{path.stem}.*")
    n_bytes = sum(file.stat().st_size for file in files if file.is_file())
    # Only the product matters. Most formats use 2 to 4 bytes per value.
    return DataSize(64, max(1.0, n_bytes / 3 / 64))


def data_size(ct, sources: list) -> DataSize:
    """Return the size of the recordings with the given BIDS paths."""
    sizes = []
    for source in sources:
        path = source.copy().update(root=source.root or ct.bids_root).fpath
        sizes.append(_recording_size(Path(path)))
    if not sizes:
        return DataSize()
    return DataSize(
        max(size.channels for size in sizes), sum(size.samples for size in sizes)
    )


def count_sources(value: Any) -> int:
    """Return the number of sources of source-space data, 0 for other data."""
    if isinstance(value, dict):
        if isinstance(value.get("nsource"), int):
            return value["nsource"]
        return max((count_sources(item) for item in value.values()), default=0)
    if isinstance(value, (list, tuple)):
        if value and all(isinstance(item, dict) and "nuse" in item for item in value):
            return sum(int(item["nuse"]) for item in value)
        return max((count_sources(item) for item in value[:20]), default=0)
    vertices = getattr(value, "vertices", None)
    if isinstance(vertices, (list, tuple)):
        return sum(len(item) for item in vertices)
    return len(vertices) if isinstance(vertices, np.ndarray) else 0


# Model ################################################################################
def _regress(
    features: np.ndarray, values: np.ndarray, weights: np.ndarray, prior: np.ndarray
) -> tuple[float, np.ndarray]:
    """Fit the logarithm of a value with a regression around assumed slopes.

    Returns its intercept and slopes.
    """
    weights = weights / weights.max()
    center = np.average(features, axis=0, weights=weights)
    mean = np.average(values, weights=weights)
    x = features - center
    residuals = values - mean - x @ prior
    covariance = (x * weights[:, None]).T @ x + _PRIOR_STRENGTH * np.eye(x.shape[1])
    change = np.linalg.solve(covariance, (x * weights[:, None]).T @ residuals)
    slopes = prior + change
    return float(mean - center @ slopes), slopes


def _features(quantity: str, record: dict) -> list[float]:
    keys = _PRIOR_SLOPES[quantity]
    return [math.log(max(1, record.get(key) or 1)) for key in keys]


def measurements_path(settings) -> Path:
    """Return the file with the measurements, next to the settings of the device."""
    return Path(settings.settings_path).with_name(FILE_NAME)


class Measurements:
    """The measurements of this device, by function."""

    def __init__(self, path: Path):
        self.path = path
        self.records: dict[str, list[dict]] = {}
        self._position = 0
        # Fitted models, until there are new measurements
        self._models: dict[tuple, tuple | None] = {}
        self.load()

    def load(self) -> None:
        """Read measurements added since the last call, also by other processes."""
        if not self.path.is_file():
            return
        with FileLock(self.path.with_suffix(".lock")):
            if self.path.stat().st_size < self._position:
                self._position = 0
                self.records = {}
            with self.path.open("rb") as file:
                file.seek(self._position)
                lines = file.readlines()
                self._position = file.tell()
        if lines:
            self._models = {}
        for line in lines:
            try:
                record = json.loads(line)
                records = self.records.setdefault(record["function"], [])
                size = DataSize(record.get("channels", 1), record.get("samples", 1))
            except (ValueError, KeyError, TypeError):
                # E.g. cut off when the device was switched off
                continue
            if size == _NO_FILES:
                # Version 0.3.0 did not find the recordings it measured.
                continue
            records.append(record)
            del records[:-MAX_RECORDS]

    def add(self, records: list[dict]) -> None:
        """Append measurements to the file."""
        text = "".join(f"{json.dumps(record)}\n" for record in records)
        with FileLock(self.path.with_suffix(".lock")):
            with self.path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(text)
            too_large = self.path.stat().st_size > MAX_FILE_SIZE
        if too_large:
            self._shorten()

    def _shorten(self) -> None:
        self.load()
        kept = [record for records in self.records.values() for record in records]
        with FileLock(self.path.with_suffix(".lock")):
            temporary = self.path.with_suffix(".tmp")
            text = "".join(f"{json.dumps(record)}\n" for record in kept)
            temporary.write_text(text, encoding="utf-8", newline="\n")
            temporary.replace(self.path)
        self._position = 0
        self.records = {}

    def summary(self) -> list[tuple[str, int, float, float]]:
        """Return each function with its measurements used for estimates.

        These are their number, the median seconds and the highest memory in GB, which
        is NaN if it was not measured.
        """
        names = {OTHER: "Loading, saving and other steps", START: "Start of a process"}
        rows = []
        for function, records in self.records.items():
            seconds = [r["seconds"] for r in records if r.get("seconds") is not None]
            memory = [r["memory"] for r in records if r.get("memory") is not None]
            if seconds:
                name = function
                for key, text in names.items():
                    name = name.replace(key, text)
                highest = round(max(memory) / 1024**3, 2) if memory else math.nan
                median = round(float(np.median(seconds)), 2)
                rows.append((name, len(seconds), median, highest))
        return rows

    def predict(self, quantity: str, target: dict) -> float | None:
        """Estimate ``"seconds"`` or ``"memory"`` of a function for a data size.

        Returns None without measurements of the function.
        """
        key = (quantity, target["function"], target["parameters"])
        if key not in self._models:
            self._models[key] = self._fit(*key)
        model = self._models[key]
        if model is None:
            return None
        sources, intercept, slopes = model
        # The number of sources is only known when the function runs.
        features = _features(quantity, {"sources": sources, **target})
        value = intercept + np.array(features) @ slopes
        # Far from all measurements, the regression can't be trusted.
        return math.exp(min(value, 40))

    def _fit(self, quantity: str, function: str, parameters: str) -> tuple | None:
        """Return the usual number of sources and the regression of a function."""
        records = [
            record
            for record in self.records.get(function, [])
            if record.get(quantity) is not None
        ]
        if not records:
            return None
        same = [r for r in records if r.get("parameters") == parameters]
        smallest = 1e-3 if quantity == "seconds" else _MEGABYTE
        weights = [
            (1 if record.get("parameters") == parameters else _OTHER_PARAMETERS_WEIGHT)
            # Other applications make measurements less reliable.
            * max(0.1, 1 - record.get("load", 0))
            for record in records
        ]
        intercept, slopes = _regress(
            np.array([_features(quantity, record) for record in records]),
            np.log([max(smallest, record[quantity]) for record in records]),
            np.array(weights),
            np.array(list(_PRIOR_SLOPES[quantity].values())),
        )
        return (same or records)[-1].get("sources"), intercept, slopes


def best_workers(seconds: Callable[[int], float], most: int) -> int:
    """Return how many recordings to process in parallel, at most ``most``.

    ``seconds`` estimates the time of a run for a number of parallel recordings.
    Returns the smallest number that is almost as fast as the fastest one, and 1 if
    parallel recordings save too little.
    """
    times = {workers: seconds(workers) for workers in range(1, most + 1)}
    fastest = min(times.values())
    if fastest > (1 - _MIN_GAIN) * times[1]:
        return 1
    limit = min((1 + _MIN_GAIN) * fastest, (1 - _MIN_GAIN) * times[1])
    return next(workers for workers, time_ in times.items() if time_ <= limit)


# Runs #################################################################################
@dataclass
class ScriptLoop:
    """A loop of a pipeline script over recordings or groups."""

    kind: str
    nodes: list[str]
    # None for recordings of several datasets
    selection_type: str | None = ""
    # None for those selected in the pipeline
    items: list[str] | None = None
    sources: list | None = None
    # Whether these are participants, not groups by subject
    participants: bool = False
    # The key of the dataset, or "together" for all, None for that of the pipeline
    dataset: str | None = None
    # The nodes by batch of a loop over recordings of several datasets
    batch_nodes: dict[int, list[str]] | None = None
    # The level of the items of a loop for all datasets together
    level: str = GROUP
    # The batch by controller and recording, filled when it is needed
    batches: dict[tuple, int] | None = None


def _called_nodes(statement: ast.stmt) -> list[str]:
    """Return the node functions in a statement, in the order of the script."""
    nodes = [
        (node.lineno, node.col_offset, node.attr)
        for node in ast.walk(statement)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "nodes"
    ]
    return [name for *_, name in sorted(nodes)]


def _datasets_loop(statement: ast.For, call: ast.Call) -> ScriptLoop:
    """Return a loop over recordings of datasets, whose nodes differ by batch.

    See ``Pipeline.recordings_of_datasets``. Its items are pairs of the key of the
    dataset and the recording.
    """
    loop = ScriptLoop("recordings", _called_nodes(statement), None, [])
    try:
        batches = ast.literal_eval(call.args[0])
        loop.items = [
            (key, name, index)
            for index, (key, _, names) in enumerate(batches)
            for name in names
        ]
        conditions = [part for part in statement.body if isinstance(part, ast.If)]
        if conditions:
            loop.batch_nodes = {
                index: _called_nodes(part)
                for part in conditions
                for index in ast.literal_eval(part.test.comparators[0])
            }
    except (AttributeError, IndexError, ValueError, TypeError):
        # In an edited script, all recordings are assumed to have the same nodes.
        loop.batch_nodes = None
    return loop


def script_loops(script: str | Path) -> list[ScriptLoop]:
    """Return the loops of a pipeline script with their node functions."""
    loops = []
    for statement in ast.parse(Path(script).read_text(encoding="utf-8")).body:
        if not isinstance(statement, ast.For):
            continue
        call = statement.iter
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
            continue
        method = call.func.attr
        if method == "recordings_of_datasets":
            loops.append(_datasets_loop(statement, call))
            continue
        if method not in ("recordings", "groups", "participants", "all_groups"):
            continue
        kind = "recordings" if method == "recordings" else "groups"
        loop = ScriptLoop(kind, _called_nodes(statement))
        source = call.func.value
        if isinstance(source, ast.Name) and source.id == TOGETHER:
            loop.dataset, loop.kind = TOGETHER, "groups"
            loop.level = LEVEL_METHODS[method]
        elif isinstance(source, ast.Call) and source.args:
            loop.dataset = getattr(source.args[0], "value", None)
        try:
            arguments = [ast.literal_eval(argument) for argument in call.args]
            if method in ("participants", "all_groups"):
                level = SUBJECT if method == "participants" else ALL
                arguments = [level, *arguments]
            loop.selection_type, *items = arguments
            loop.items = list(items[0]) if items and items[0] is not None else None
        except (ValueError, TypeError):
            # In an edited script, they may only be known when the loop starts.
            loop.items = []
        loop.participants = method == "participants"
        loops.append(loop)
    return loops


def forced_nodes(script: str | Path) -> set[str]:
    """Return the node functions a pipeline script always runs."""
    return {
        node.func.attr
        for node in ast.walk(ast.parse(Path(script).read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "nodes"
        and any(keyword.arg == "force" for keyword in node.keywords)
    }


def _listed(names: list[str]) -> str:
    """Return the first names of a list as text."""
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return ", ".join(names[:5]) + more


def _gigabytes(size: float) -> str:
    return f"{size / 1024**3:.1f} GB"


def _parameter_hash(value: Any) -> str:
    return hashlib.sha256(repr(value).encode()).hexdigest()[:12]


class _RunEstimates:
    """Estimates the time and memory of the loops of a run from measurements."""

    def __init__(self, ct):
        self.ct = ct
        self.measurements = Measurements(measurements_path(ct.settings))
        self.cores = 1
        self.workers = 1
        self._loop = -1
        self._skipped: dict[tuple[str, str], bool] = {}
        self._sizes: dict[tuple, DataSize] = {}
        self._bases: dict[tuple, list] = {}
        # The controllers of several datasets by their BIDS root
        self.controllers: dict[str, Any] = {}

    def _controller(self, source):
        """Return the controller of the dataset of a recording or group."""
        first = source[0] if isinstance(source, list) and source else source
        return self.controllers.get(str(getattr(first, "root", None)), self.ct)

    def _loop_nodes(self, source=None) -> list[str]:
        """Return the names of the nodes in the current loop, or of a recording."""
        raise NotImplementedError

    def _forced_nodes(self) -> set[str]:
        """Return the names of the nodes that always run."""
        raise NotImplementedError

    def set_workers(self, workers: int, cores: int | None = None) -> None:
        """Set how many recordings run in parallel and the cores of each."""
        self.workers = workers
        self.cores = cores or parallel_run.core_limit() or 1

    def _item_size(self, source) -> DataSize:
        sources = source if isinstance(source, list) else [source] if source else []
        key = tuple((str(item.root), item.basename) for item in sources)
        if key not in self._sizes:
            self._sizes[key] = data_size(self.ct, sources)
        return self._sizes[key]

    def _target(self, function, parameters, target, size: DataSize) -> dict:
        return {
            "function": function if target == "file" else f"{function} for groups",
            "parameters": _parameter_hash(parameters),
            "channels": size.channels,
            "samples": size.samples,
            "cores": self.cores,
            "workers": self.workers,
        }

    def _node_target(self, name: str, target: str, size: DataSize, source) -> dict:
        parameters = self._controller(source).func_parameters(name)
        parameters.pop("n_jobs", None)
        plugin = self.ct.get_plugin_from_function(name)
        function = re.sub(r"-\d+$", "", name)
        return self._target(f"{plugin}.{function}", parameters, target, size)

    def _is_skipped(self, name: str, source) -> bool:
        """Whether a node is expected to find the files of its subject up to date."""
        if source is None or isinstance(source, list):
            return False
        key = (name, str(source.root), source.basename)
        if key not in self._skipped:
            # The files last, since reading the settings per recording is slow
            self._skipped[key] = (
                name not in self._forced_nodes()
                and self.ct.writes_subject_files(name)
                and self._has_subject_files(name, source)
            )
        return self._skipped[key]

    def _has_subject_files(self, name: str, source) -> bool:
        """Whether the files a node writes for a subject seem up to date."""
        ct = self._controller(source)
        root = ct.subjects_dir
        if root is None:
            return False
        saved = ct.get("coreg_subjects", {}).get(source.basename)
        subjects = (saved,) if saved else (f"sub-{source.subject}", source.subject)
        return any(
            expected_up_to_date(
                root / subject,
                name,
                ct.func_parameters(name),
                ct.get_function_meta(name).get("subject_files", []),
            )
            for subject in subjects
        )

    def _targets(self, target: str, source) -> list[dict]:
        """Return what to estimate for a recording or group, node by node."""
        size = self._item_size(source)
        nodes = self._loop_nodes(source)
        key = (self._loop, target, id(self._controller(source)), *nodes)
        if key not in self._bases:
            self._bases[key] = [
                *(self._node_target(name, target, size, source) for name in nodes),
                self._target(OTHER, nodes, target, size),
            ]
        data = {
            "channels": size.channels,
            "samples": size.samples,
            "cores": self.cores,
            "workers": self.workers,
        }
        return [{**base, **data} for base in self._bases[key]]

    def _measured_workers(self, source) -> int:
        """Return the most recordings the nodes were measured with in parallel."""
        records = self.measurements.records
        measured = [
            record.get("workers", 1)
            for target in self._targets("file", source)
            for record in records.get(target["function"], [])
        ]
        return max(measured, default=1)

    def _parallel_limits(
        self, sources: list, cores: int, baseline: int
    ) -> tuple[int, int, float, list[int]]:
        """Return what limits the number of recordings processed in parallel.

        These are the most ones to try, those fitting into the memory, the seconds
        their processes take to start, and the memory needed by each recording.
        """
        records = self.measurements.records
        most = max(_FIRST_WORKERS, 2 * self._measured_workers(sources[0]))
        available = available_memory() - reserved_memory()
        needed = [self.needed_memory(source) + baseline for source in sources]
        totals = np.cumsum(sorted(needed, reverse=True))
        fitting = max(1, int(np.sum(totals <= available)))
        starts = [record["seconds"] for record in records.get(START, [])[-20:]]
        start = float(np.median(starts)) if starts else _ASSUMED_START
        return min(len(sources), cores, most), fitting, start, needed

    def needed_memory(self, source) -> int:
        """Return the memory a process is expected to need for a recording, in bytes.

        Like the measurements, this includes data it still has of the one before.
        """
        *nodes, other = self._targets("file", source)
        names = self._loop_nodes(source)
        targets = [
            target
            for name, target in zip(names, nodes, strict=True)
            if not self._is_skipped(name, source)
        ]
        if any(
            record["parameters"] == other["parameters"]
            and record.get("memory") is not None
            for record in self.measurements.records.get(OTHER, [])
        ):
            # Whole recordings with these nodes were measured. The memory of the
            # nodes includes data of the pipelines they were measured in.
            targets = []
        known = [
            memory
            for target in [*targets, other]
            if (memory := self.measurements.predict("memory", target)) is not None
        ]
        return int(max(known, default=self._item_size(source).assumed_memory))

    def remaining_time(
        self,
        target: str,
        sources: list,
        *,
        partial: bool = False,
        shared: set | None = None,
        missing: set | None = None,
    ) -> float | None:
        """Estimate the time for recordings or groups of the loop not finished yet.

        Returns None if one of their nodes was never measured, unless ``partial``.
        ``shared`` collects the nodes that run once per subject and ``missing`` those
        left out with ``partial``, as they were never measured.
        """
        if not partial and not self._loop_nodes():
            return None
        if not partial:
            self.measurements.load()
        times = []
        shared = set() if shared is None else shared
        for source in sources:
            total = 0.0
            members = source if isinstance(source, list) else [source]
            subjects = tuple(sorted({str(member.subject) for member in members}))
            names = [*self._loop_nodes(source), OTHER]
            for name, entry in zip(names, self._targets(target, source), strict=True):
                if name != OTHER and self._is_skipped(name, source):
                    continue
                records = self.measurements.records.get(entry["function"])
                seconds = self.measurements.predict("seconds", entry)
                if seconds is None:
                    if partial:
                        if missing is not None:
                            missing.add(_LOADING if name == OTHER else name)
                        continue
                    return None
                if records and records[-1].get("once"):
                    key = (entry["function"], entry["parameters"], subjects)
                    if key in shared:
                        continue
                    shared.add(key)
                total += seconds
            times.append(total)
        return max(sum(times) / self.workers, max(times, default=0.0))


class _PlannedRun(_RunEstimates):
    """Estimates the time of a run before it starts."""

    def __init__(self, ct, loops, forced: set[str]):
        super().__init__(ct)
        self._loops = loops
        self._forced = forced

    def _loop_nodes(self, source=None) -> list[str]:
        return self._loops[self._loop][1]

    def _forced_nodes(self) -> set[str]:
        return self._forced

    def seconds(self) -> float | None:
        """Return the expected time, None if one of the nodes was never measured."""
        if not self.measurements.records:
            return None
        settings = self.ct.settings
        parallel = bool(settings.get("parallel_runs"))
        cores = int(settings.get("run_cores") or 0)
        if parallel and cores <= 0:
            cores = parallel_run.available_cores()
        cores = max(1, cores)
        total = 0.0
        shared: set = set()
        for index, (target, _, sources) in enumerate(self._loops):
            self._loop = index
            self.set_workers(1, cores)
            start = 0.0
            if self.remaining_time(target, sources) is None:
                return None
            if parallel and target == "file" and min(cores, len(sources)) > 1:
                most, fitting, start, _ = self._parallel_limits(
                    sources, cores, _ASSUMED_BASELINE
                )

                def seconds(workers, sources=sources, start=start):
                    self.set_workers(workers, cores // workers)
                    time_ = self.remaining_time("file", sources) or 0.0
                    return time_ + (start if workers > 1 else 0)

                workers = best_workers(seconds, max(1, min(most, fitting)))
                self.set_workers(workers, cores // workers)
                start = start if workers > 1 else 0.0
            total += start + self.remaining_time(target, sources, shared=shared)
        return total


def estimate_run(
    ct, loops: list[tuple[str, list[str], list]], forced: set[str]
) -> float | None:
    """Estimate the seconds of a run that did not start yet.

    Parameters
    ----------
    ct : Controller
        The controller of the pipeline.
    loops : list of tuple
        The target (``"file"`` or ``"group"``), the names of the nodes and the
        recordings, or the recordings of each group, processed with these nodes.
    forced : set of str
        The nodes that always run, even if their files are up to date.

    Returns
    -------
    seconds : float | None
        None if there is nothing to run or if a node was never measured.
    """
    return _PlannedRun(ct, loops, forced).seconds() if loops else None


class RunPerformance(_RunEstimates):
    """Measures the nodes of a run and estimates its remaining time and memory."""

    def __init__(self, pipeline, script: str, load: float | None = None):
        super().__init__(pipeline.ct)
        self.pipeline = pipeline
        # Share of the CPU used by other applications
        self.load = psutil.cpu_percent(0.2) / 100 if load is None else load
        self.guard = bool(self.ct.settings.get("memory_guard"))
        # Set to stop this process if its own data does not fit into memory
        self.on_critical_memory: Callable[[], None] | None = None
        self.status = RunStatus()
        # Why this number of recordings is processed in parallel, see decide
        self.decision: dict = {}
        self._measured_first = ""
        self._node_times: dict[str, float] = {}
        self._loops = script_loops(script)
        self._forced = forced_nodes(script)
        self._kind = "recordings"
        self._n_items = 0
        # Recordings and groups of the loops before the current one
        self.n_before = 0
        self._baseline = used_memory()
        self._peak = 0
        self._node_peak = 0
        self._records: list[dict] = []
        self._size = DataSize()
        self._start = 0.0
        self._waited = 0.0
        self._item = None
        self.user_time = UserTime(self._on_user_wait)
        # Called when a node waits for the user to close a window
        self.on_window: Callable[[], None] | None = None
        threading.Thread(target=self._sample, daemon=True).start()

    # Measuring ------------------------------------------------------------------------
    def _update_peak(self) -> int:
        used = used_memory()
        self._peak = max(self._peak, used)
        self._node_peak = max(self._node_peak, used)
        return used

    def _sample(self) -> None:
        while True:
            time.sleep(SAMPLE_INTERVAL)
            if self._item is None:
                continue
            used = self._update_peak()
            stop = self.on_critical_memory
            if (
                self.guard
                and stop is not None
                and available_memory() < critical_memory()
                # Otherwise, stopping would hardly help.
                and used > psutil.virtual_memory().total / 4
            ):
                stop()

    def _on_user_wait(self, waiting: bool) -> None:
        if self._item is None:
            return
        self.status.update(self._item.label, waiting="plot" if waiting else None)
        if waiting and self.on_window is not None:
            label_plot_windows(self._item.label)
            self.on_window()

    def add_start(self) -> None:
        """Save how long this process for parallel recordings took to start."""
        seconds = time.time() - psutil.Process().create_time()
        record = {"function": START, "parameters": "", "seconds": seconds}
        self.measurements.add([record])

    def start_item(self, item) -> None:
        """Start measuring a recording or group."""
        self._item = item
        self._source = item.source
        if self.pipeline.datasets and isinstance(item.source, BIDSPath):
            root = item.ct.bids_root
            if root is not None:
                # Recordings of different datasets can have the same name.
                self._source = item.source.copy().update(root=root)
        self._size = self._item_size(self._source)
        self._records = []
        self._waited = 0.0
        self._peak = used_memory()
        self._start = time.monotonic()
        self.status.start(item.label)
        targets = self._targets(item.target, self._source)
        times = [self.measurements.predict("seconds", target) for target in targets]
        known = [seconds for seconds in times if seconds is not None]
        usual = sum(known) / len(known) if known else 1.0
        # The last one is for everything not in a node.
        self._node_times = {
            name: 0
            if self._is_skipped(name, self._source)
            else usual
            if seconds is None
            else seconds
            for name, seconds in zip(
                self._loop_nodes(self._source), times, strict=False
            )
        }

    def show_node(self, name: str) -> None:
        """Show in the status that a node starts, and the progress until then."""
        if self._item is None:
            return
        nodes = list(self._node_times)
        if name not in nodes:
            self.status.update(self._item.label, node=name, count=0)
            return
        index = nodes.index(name)
        times = list(self._node_times.values())
        self.status.update(
            self._item.label,
            node=name,
            index=index + 1,
            count=len(nodes),
            progress=round(sum(times[:index]) / max(sum(times), 1e-9), 3),
        )

    def finish_item(self, *, failed: bool = False) -> str:
        """Save the measurements of the item and return its memory as text.

        If nodes of the item failed, only those of the others are saved.
        """
        self._update_peak()
        item, self._item = self._item, None
        seconds = time.monotonic() - self._start - self._waited
        # A node running once per route is estimated as a whole.
        merged: dict[str, dict] = {}
        for record in self._records:
            first = merged.setdefault(record.pop("node"), record)
            if first is not record:
                first["seconds"] += record["seconds"]
                first["memory"] = max(first["memory"], record["memory"])
        self._records = list(merged.values())
        seconds -= sum(record["seconds"] for record in self._records)
        nodes = self._loop_nodes(self._source)
        other = self._target(OTHER, nodes, item.target, self._size)
        memory = self._peak - self._baseline
        if not failed:
            other = {**other, "seconds": max(0, seconds), "memory": memory}
            self._records.append(other)
        for record in self._records:
            record["load"] = round(self.load, 2)
        self.measurements.add(self._records)
        self.status.finish(item.label, failed=failed, memory=self._peak)
        return f"up to {self._peak / 1024**3:.1f} GB"

    def waited(self, seconds: float) -> None:
        """Leave out time spent waiting for other recordings."""
        self._waited += seconds

    def run_node(self, name: str, run: Callable, inputs: dict, *, once: bool):
        """Run a node function and measure it. ``once`` marks subject-level ones."""
        if self._item is None:
            return run()
        self._node_peak = 0
        start = time.monotonic()
        waited = self.user_time.seconds
        result = run()
        waited = self.user_time.seconds - waited
        seconds = time.monotonic() - start - waited
        self._waited += waited
        self._update_peak()
        if self.on_window is not None:
            label_plot_windows(self._item.label)
        target = self._node_target(name, self._item.target, self._size, self._source)
        self._records.append(
            {
                **target,
                "node": name,
                "sources": max(count_sources(inputs), count_sources(result)),
                "seconds": round(seconds, 4),
                "memory": max(0, self._node_peak - self._baseline),
                "once": once,
            }
        )
        return result

    # Estimating -----------------------------------------------------------------------
    def next_loop(self, kind: str, n_items: int) -> None:
        """Tell that the next loop of the script over recordings or groups starts."""
        self._loop += 1
        self._kind = kind
        self.n_before += self._n_items
        self._n_items = n_items
        # The loop before may have created files of subjects.
        self._skipped.clear()
        if self._loop < len(self._loops) and self._loops[self._loop].kind != kind:
            # The script does not run its loops in order.
            self._loops = []

    def _pipeline_of(self, loop: ScriptLoop):
        """Return the pipeline of the dataset of a loop."""
        if loop.dataset is None:
            return self.pipeline
        if loop.dataset == TOGETHER:
            return self.pipeline.together
        return self.pipeline.dataset(loop.dataset)

    def _later_items(self, loop: ScriptLoop) -> list[str]:
        """Return the recordings or groups of a loop that did not start yet."""
        if loop.items is None and loop.selection_type == ALL:
            loop.items = [ALL]
        elif loop.items is None and loop.dataset == TOGETHER:
            loop.items = list(self.pipeline.together.ct.items(loop.level))
        elif loop.items is None and loop.kind == "groups" and loop.participants:
            loop.items = list(self._pipeline_of(loop).subjects)
        elif loop.items is None:
            ct = self._pipeline_of(loop).ct
            loop.items = ct.execution_inputs().get(loop.selection_type, [])
        return loop.items

    def _later_sources(self, loop: ScriptLoop) -> list:
        """Return the BIDS paths of ``_later_items``, none if they are unknown."""
        if loop.sources is None:
            items = self._later_items(loop)
            loop.sources = []
            pipeline = self._pipeline_of(loop)
            ct = pipeline.ct
            if loop.dataset == TOGETHER:
                found = ct.items(loop.level)
                members = [found[i].values() for i in items if i in found]
                loop.sources = [[p for _, paths in m for p in paths] for m in members]
            elif loop.selection_type == ALL:
                members = ct.selected_groups().values()
                loop.sources = [[path for paths in members for path in paths]]
            elif loop.selection_type is None:
                loop.sources = [
                    self.pipeline.dataset(key).source_of(name) for key, name, _ in items
                ]
            elif loop.kind == "groups":
                groups = ct.get_group_by(loop.selection_type)
                loop.sources = [list(groups.get(item, [])) for item in items]
            elif loop.selection_type in ct.get_datatypes():
                loop.sources = [pipeline.source_of(item) for item in items]
        return loop.sources

    @property
    def n_total(self) -> int:
        """The number of recordings and groups in all loops of the run."""
        later = self._loops[self._loop + 1 :]
        n_later = sum(len(self._later_items(loop)) for loop in later)
        return self.n_before + self._n_items + n_later

    def begin(self, n_done: int = 0, **values) -> None:
        """Show in the status that the current loop starts, or how it goes on.

        ``n_done`` of its recordings are finished. The status counts the whole run.
        """
        kinds = {self._kind, *(loop.kind for loop in self._loops)}
        self.status.begin(
            self._kind,
            self.n_total,
            self.n_before + n_done,
            run_unit=" and ".join(sorted(kinds, reverse=True)),
            **values,
        )

    @property
    def is_first_loop(self) -> bool:
        return self._loop == 0

    def _loop_nodes(self, source=None) -> list[str]:
        if not 0 <= self._loop < len(self._loops):
            return []
        nodes = self.pipeline.nodes
        loop = self._loops[self._loop]
        names = loop.nodes
        if loop.batch_nodes is not None and source is not None:
            names = loop.batch_nodes[self._batch(loop, source)]
        return [getattr(nodes, name).name for name in names]

    def _batch(self, loop: ScriptLoop, source) -> int:
        """Return the batch of a recording in a loop over those of datasets."""
        if loop.batches is None:
            loop.batches = {
                (self.pipeline.dataset(key).ct, name): index
                for key, name, index in loop.items
            }
        return loop.batches[self._controller(source), source.basename]

    def _forced_nodes(self) -> set[str]:
        return {getattr(self.pipeline.nodes, name).name for name in self._forced}

    def decide(self, reason: str, details=(), options=()) -> None:
        """Set why recordings are processed one after another or in parallel.

        ``details`` are further sentences. ``options`` are the compared numbers of
        ``workers``, with the ``cores`` of each and the ``seconds`` expected.
        """
        self.decision = {
            "reason": reason,
            "details": list(details),
            "options": list(options),
        }

    def _unmeasured(self, source) -> list[str]:
        """Return the nodes a recording runs that were never measured."""
        names = [*self._loop_nodes(source), OTHER]
        return [
            _LOADING if name == OTHER else name
            for name, target in zip(names, self._targets("file", source), strict=True)
            if (name == OTHER or not self._is_skipped(name, source))
            and self.measurements.predict("seconds", target) is None
        ]

    def measure_first(self, sources: list) -> bool:
        """Return whether to process one recording alone, to measure its nodes."""
        self.measurements.load()
        missing = self._unmeasured(sources[0]) if len(sources) > 2 else []
        if not missing:
            return False
        names = _listed(missing)
        self._measured_first = (
            "One recording was processed alone first, because this device had no "
            f"measurements yet of: {names}. Later runs with the same nodes start "
            "without it"
        )
        self.decide(
            "Processing one recording first to measure its nodes",
            [
                f"There are no measurements yet on this device of: {names}",
                "They tell whether parallel recordings save time and fit into memory",
                "The others are divided when the first recording is finished",
            ],
        )
        return True

    def choose_workers(self, sources: list, cores: int, running: int) -> int:
        """Return how many recordings to process in parallel, 1 for none.

        This depends on the time it is expected to save and the available memory.
        ``running`` processes do not have to be started.
        """
        self.measurements.load()
        available = available_memory() - reserved_memory()
        most, fitting, start, needed = self._parallel_limits(
            sources, cores, self._baseline
        )

        options = []

        def seconds(workers):
            self.set_workers(workers, cores // workers)
            time_ = self.remaining_time("file", sources, partial=True)
            time_ += start if workers > max(1, running) else 0
            options.append(
                {"workers": workers, "cores": cores // workers, "seconds": time_}
            )
            return time_

        workers = best_workers(seconds, max(1, min(most, fitting)))
        missing = self._unmeasured(sources[0])
        if workers == 1:
            if fitting == 1:
                reason = "there is not enough memory for several at the same time"
            elif missing:
                reason = "it is not known yet how long their nodes take"
            else:
                reason = "this is expected to be about as fast as in parallel"
            reason = f"Processing one recording after another, because {reason}"
            process_log.note(f"{reason}.")
        elif workers == len(sources):
            reason = f"Processing all {workers} recordings at the same time"
        else:
            if workers == cores:
                reason = "there is one CPU core for each"
            elif workers == fitting:
                reason = "more are not expected to fit into the memory together"
            elif workers == most:
                reason = "more were not measured yet. Later runs can try more"
            else:
                reason = "more are not expected to save time"
            reason = f"Processing {workers} recordings at a time, because {reason}"
        details = [self._measured_first] if self._measured_first else []
        details += [
            f"{len(sources)} recordings with the same nodes shared {cores} CPU cores",
            f"The process of the largest one is expected to need {_gigabytes(max(needed))}, "
            f"and {_gigabytes(max(0, available))} of memory were available, enough for "
            + (
                "all of them"
                if fitting == len(sources)
                else f"{fitting} at the same time"
            ),
        ]
        if missing:
            details.append(
                f"Not measured yet, so missing in the expected times: {_listed(missing)}"
            )
        if most < min(len(sources), cores, fitting):
            details.append(
                f"At most {most} are tried for now, because no run with more than "
                f"{self._measured_workers(sources[0])} was measured yet"
            )
        details.append(
            f"Parallel recordings have to save at least {_MIN_GAIN:.0%} of the time. "
            f"Starting their processes takes about {start:.0f} s. The smallest number "
            "that is almost as fast as the fastest one is used"
        )
        # Without any measurement, the times mean nothing.
        known = any(option["seconds"] > start for option in options) or not missing
        self.decide(reason, details, options if known else [])
        return workers

    def additional_memory(self, source) -> int:
        """Return what this process needs for a recording besides what it uses."""
        kept = max(0, used_memory() - self._baseline)
        return max(0, self.needed_memory(source) - kept)

    def _later_time(self, shared: set, missing: set) -> float:
        """Estimate the time for the loops that did not start yet.

        ``missing`` collects the nodes left out, as their time is not known.
        """
        current = self._loop, self.workers, self.cores
        total = 0.0
        try:
            for index in range(self._loop + 1, len(self._loops)):
                loop = self._loops[index]
                self._loop = index
                sources = self._later_sources(loop)
                if len(sources) < len(self._later_items(loop)):
                    missing.update(self._loop_nodes())
                    continue
                if loop.kind == "groups":
                    self.set_workers(1)
                target = "group" if loop.kind == "groups" else "file"
                total += self.remaining_time(
                    target, sources, partial=True, shared=shared, missing=missing
                )
        finally:
            self._loop, self.workers, self.cores = current
        return total

    def show_estimate(self, target: str, sources: list, *, start: bool) -> None:
        """Show the estimated time until the run ends.

        ``sources`` are the remaining recordings or groups of the current loop. Nodes
        that were never measured are left out, so it takes at least this time then.
        """
        if not sources or not self._loop_nodes():
            return
        self.measurements.load()
        shared: set = set()
        missing: set = set()
        seconds = self.remaining_time(
            target, sources, partial=True, shared=shared, missing=missing
        )
        seconds += self._later_time(shared, missing)
        self.status.estimate(seconds, sorted(missing))
        if not missing:
            process_log.estimate(seconds, start=start and self.is_first_loop)
        elif start:
            least = f"at least {process_log.rough_duration(seconds)}"
            process_log.note(
                f"Estimated time: {least if seconds >= 1 else 'not known yet'}. "
                f"Not measured on this device yet: {_listed(sorted(missing))}."
            )


def stop_process(message: str) -> None:
    """Stop this process and the processes it started, from any thread."""
    process_log.note(message)
    sys.stdout.flush()
    for child in psutil.Process().children(recursive=True):
        try:
            child.kill()
        except psutil.Error:
            continue
    os._exit(1)
