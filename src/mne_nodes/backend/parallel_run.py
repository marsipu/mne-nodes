"""Process the recordings of a pipeline run in parallel and divide its CPU cores.

The run starts worker processes that execute the same script. In each loop over
recordings, they claim one recording after another, while the run itself waits
and shows their output, one recording at a time. Loops over groups only run in
the run itself, after the recordings they need.

The processes communicate through a temporary folder: the run opens a loop by
writing its recordings, workers claim them by creating files, and results that
belong to a subject are computed once and shared.
"""

import atexit
import hashlib
import json
import os
import pickle
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import psutil
from filelock import FileLock

from mne_nodes.backend import performance, process_log, run_status
from mne_nodes.backend.pipeline_utils import (
    delete_closed_windows,
    open_plot_windows,
    sleep_with_plots,
)
from mne_nodes.backend.plot_collection import receive_plots
from mne_nodes.backend.plot_images import close_kept_plots
from mne_nodes.backend.run_errors import RunErrors, SubjectFailedError

WORKER_ENV = "MNENODES_WORKER"
# Read by the numerical libraries when they are loaded
_THREAD_ENV = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_LINE_END = re.compile(rb"\r\n|\n|\r(?=[^\n])")
_MARKER = re.compile(rb"\x1e(start|end|wait|windows) (\d+)\x1e")
# Seconds to wait for the remaining output of a worker that crashed
_OUTPUT_GRACE = 5
# Seconds until memory of a stopped recording is expected to be free again
_MEMORY_GRACE = 10
_FAILED = b"failed"

# Cores this process may use, None if they are not limited
_cores: int | None = None


# CPU cores ############################################################################
def available_cores() -> int:
    """Return the number of physical CPU cores this process may use.

    Hyper-threading adds logical cores, which hardly speed up computations.
    """
    logical = os.cpu_count() or 1
    if hasattr(psutil.Process, "cpu_affinity"):
        # Fewer e.g. in jobs of a computing cluster
        logical = len(psutil.Process().cpu_affinity())
    return min(psutil.cpu_count(logical=False) or logical, logical)


def core_limit() -> int | None:
    """Return the cores this process may use, None if they are not limited."""
    return _cores


def limit_cores(cores: int) -> None:
    """Limit joblib and, if possible, numerical libraries to a number of cores.

    joblib uses all of them unless a function asks for fewer. Functions asking for
    more, also with a hard-coded ``n_jobs``, are limited by its backends.
    """
    import joblib.parallel

    global _cores
    if _cores is None:
        for name in ("loky", "threading"):
            backend = joblib.parallel.BACKENDS[name]
            joblib.register_parallel_backend(name, _limited_backend(backend))
    _cores = cores
    joblib.parallel_config(n_jobs=cores)
    os.environ["LOKY_MAX_CPU_COUNT"] = str(cores)
    with suppress(ImportError):
        # Installed with e.g. scikit-learn
        from threadpoolctl import threadpool_limits

        threadpool_limits(cores)


def _limited_backend(backend: type) -> type:
    def effective_n_jobs(self, n_jobs):
        return min(backend.effective_n_jobs(self, n_jobs), _cores)

    # MNE-Python recognizes the backends by their class names.
    return type(backend.__name__, (backend,), {"effective_n_jobs": effective_n_jobs})


def limit_n_jobs(parameters: dict[str, Any]) -> dict[str, Any]:
    """Return parameters with ``n_jobs`` set to the cores of this process.

    A smaller number is kept. Without a limit, parameters stay unchanged.
    """
    if _cores is None or "n_jobs" not in parameters:
        return parameters
    n_jobs = parameters["n_jobs"]
    fewer = isinstance(n_jobs, int) and 0 < n_jobs < _cores
    return {**parameters, "n_jobs": n_jobs if fewer else _cores}


# Results of subjects ##################################################################
class SharedResults:
    """Results computed by one process of a run and reused by the others."""

    def __init__(self, folder: Path):
        self.folder = folder

    def get(self, key: tuple, compute: Callable, *, keep_result: bool):
        """Return the result for ``key`` and whether another process computed it.

        Processes needing a result that is being computed wait for it.
        """
        name = hashlib.sha256(repr(key).encode()).hexdigest()
        path = self.folder / f"result-{name}"
        with FileLock(path.with_suffix(".lock")):
            if path.exists():
                data = path.read_bytes()
                if data == _FAILED:
                    raise SubjectFailedError(key[1])
                return pickle.loads(data), True
            try:
                result = compute()
            except BaseException:
                path.write_bytes(_FAILED)
                raise
            # Results that can't be shared, e.g. without space on the disk, are computed
            # by each process.
            temporary = path.with_suffix(".tmp")
            with suppress(pickle.PicklingError, TypeError, AttributeError, OSError):
                temporary.write_bytes(pickle.dumps(result if keep_result else None))
                temporary.replace(path)
            return result, False


# Processes ############################################################################
def _script_hash(script: str | Path) -> str:
    return hashlib.sha256(Path(script).read_bytes()).hexdigest()


def _kill_children(process: psutil.Process) -> None:
    with suppress(psutil.NoSuchProcess):
        for child in process.children(recursive=True):
            with suppress(psutil.NoSuchProcess):
                child.kill()


def _release_memory(folder: Path, pid: int) -> None:
    """Remove the memory reserved by a worker, see ``RunWorker._claim``."""
    # On Windows, it can't be removed while another worker reads it.
    with FileLock(folder / "claim.lock"):
        (folder / f"memory-{pid}.json").unlink(missing_ok=True)


class _WorkerProcess:
    """A worker process and the output of its current recording."""

    def __init__(
        self, command: list[str], env: dict[str, str], events: queue.Queue, number: int
    ):
        # Tells apart the consoles of the running processes, from 1
        self.number = number
        self.process = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.events = events
        self.output: list[bytes] = []
        # Errors of nodes of its current recording, see run_errors
        self.errors: list[dict] = []
        self.memory: int | None = None
        self.current: int | None = None
        self.closed = False
        self.crashed_at: float | None = None
        self.started_at = 0.0
        self.short_of_memory = False
        # Plot windows the user may be working with
        self.windows = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        """Pass on markers and status messages one by one, and other output as it
        comes, with updates of progress bars before their line ends."""
        rest = b""
        while data := self.process.stdout.read1(65536):
            rest += data
            start = position = 0
            for match in _LINE_END.finditer(rest):
                line = rest[position : match.end()]
                if b"\x1e" in line:
                    if position > start:
                        self.events.put((self, rest[start:position]))
                    self.events.put((self, line))
                    start = match.end()
                position = match.end()
            if position > start:
                self.events.put((self, rest[start:position]))
            rest = rest[position:]
        if rest:
            self.events.put((self, rest))
        self.process.wait()
        self.events.put((self, None))

    def take_output(self) -> bytes:
        output = b"".join(self.output)
        self.output = []
        return output

    def kill(self) -> None:
        if self.process.poll() is None:
            with suppress(psutil.NoSuchProcess):
                _kill_children(psutil.Process(self.process.pid))
            self.process.kill()


class ParallelRun:
    """Distributes the recordings of a run among worker processes."""

    def __init__(self, script: str, cores: int):
        self.script = script
        # Set by the pipeline, to pass the load of other applications to workers
        self.load = 0.0
        self.guard_memory = False
        self.status: run_status.RunStatus | None = None
        self.errors = RunErrors(enabled=False)
        # Reports of the workers, see Pipeline.add_report
        self.reports: list[dict] = []
        self._memory_checked = 0.0
        self._waiting = False
        self.cores = cores
        self._hash = _script_hash(script)
        self._temporary = TemporaryDirectory(
            prefix="mne-nodes-run-", ignore_cleanup_errors=True
        )
        self.folder = Path(self._temporary.name)
        self.shared_results = SharedResults(self.folder)
        self._workers: list[_WorkerProcess] = []
        self._events: queue.Queue = queue.Queue()
        self._loop = 0
        # Also ends the workers if the script fails, e.g. in a group.
        atexit.register(self.close)

    @property
    def running(self) -> int:
        """The number of worker processes already running."""
        return sum(not worker.closed for worker in self._workers)

    def _start_workers(self, count: int) -> None:
        """Start workers until ``count`` are running."""
        env = dict(os.environ)
        threads = [name for name in _THREAD_ENV if name not in env]
        env.update(dict.fromkeys(threads, str(self.cores // count)))
        env[WORKER_ENV] = json.dumps(
            {
                "folder": str(self.folder),
                "script_hash": self._hash,
                "pid": os.getpid(),
                "started": psutil.Process().create_time(),
                "threads": threads,
                "load": self.load,
            }
        )
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        env["PYTHONIOENCODING"] = f"{encoding}:replace"
        env["PYTHONUNBUFFERED"] = "1"
        env[run_status.CONSOLE_ENV] = "1"
        if process_log.use_color():
            env["FORCE_COLOR"] = "1"
        run_script = ["--run-script"] if getattr(sys, "frozen", False) else []
        command = [sys.executable, *run_script, self.script, *sys.argv[1:]]
        used = {worker.number for worker in self._workers if not worker.closed}
        free = [number for number in range(1, count + 1) if number not in used]
        self._workers += [
            _WorkerProcess(command, env, self._events, number)
            for number in free[: count - self.running]
        ]

    def process(
        self,
        items: list[str],
        workers: int,
        n_done: int,
        total: int,
        reason: str,
        started: Callable[[int, int], None],
        remaining: Callable[[list[int]], None],
    ) -> bool:
        """Let a number of workers process ``items`` and wait for them.

        Returns False if the run should process them itself, with all cores.
        ``n_done`` of the ``total`` recordings and groups of the run were processed
        before. ``reason`` explains the number of workers.
        ``started`` is called with the number of workers and the cores of each,
        ``remaining`` with the indices of the unfinished items after each item.
        """
        parallel = workers > 1
        loop = {
            "items": items if parallel else [],
            "cores": self.cores // workers,
            "workers": workers,
            "n_done": n_done,
            "total": total,
            # Results missing because of them can be used by later loops.
            "errors": self.errors.entries,
        }
        path = self.folder / f"loop-{self._loop}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(loop), encoding="utf-8")
        temporary.replace(path)
        self._loop += 1
        if not parallel:
            return False
        self._start_workers(workers)
        process_log.parallel_start(
            len(items), workers, loop["cores"], reason, live=run_status.in_app()
        )
        started(workers, loop["cores"])
        self._wait(items, workers, n_done, total, remaining)
        return True

    def _wait(
        self,
        items: list[str],
        workers: int,
        n_done: int,
        total: int,
        remaining: Callable,
    ) -> None:
        """Show the output of the workers until all items are processed."""
        unfinished = list(range(len(items)))
        failed = []
        while unfinished and not all(w.closed for w in self._workers):
            receive_plots(self.folder)
            if self.guard_memory and not failed:
                self._check_memory(items)
            try:
                # Windows of recordings the run processed itself stay usable.
                has_windows = bool(open_plot_windows())
                worker, line = self._events.get(timeout=0.02 if has_windows else 1)
            except queue.Empty:
                sleep_with_plots(0)
                self._check_crashed()
                continue
            if worker.closed:
                continue
            if line is None:
                worker.closed = True
                if worker.short_of_memory:
                    done = self.folder / f"done-{self._loop}-{worker.current}"
                    if done.exists():
                        # It finished just before it was stopped.
                        unfinished.remove(worker.current)
                        self._finish(worker, items)
                    elif worker.current is not None:
                        self._repeat_later(worker, items)
                elif worker.process.returncode or worker.current is not None:
                    index = worker.current
                    if self.errors.enabled and index is not None:
                        self._continue_after_crash(worker, items)
                        unfinished.remove(index)
                        if unfinished:
                            self._start_workers(workers)
                        remaining(unfinished)
                        continue
                    self._add_errors(worker, items)
                    failed.append("a worker" if index is None else items[index])
                    self.status.fail(failed[-1])
                    (self.folder / "stop").touch()
                    self._show(worker)
                continue
            if (status := run_status.parse(line)) is not None:
                if "run_error" in status:
                    worker.errors.append(status["run_error"])
                    continue
                if "run_report" in status:
                    self.reports.append(status["run_report"])
                    continue
                if "run_item" in status:
                    worker.memory = status["run_item"]["memory"]
                    continue
                for row in status["rows"]:
                    self.status.update(**row)
                continue
            marker = _MARKER.search(line)
            if marker is None:
                worker.output.append(line)
                item = None if worker.current is None else items[worker.current]
                run_status.send_output(worker.number, item, self._decode(line))
            elif marker[1] == b"start":
                worker.current = int(marker[2])
                worker.started_at = time.monotonic()
                self._waiting = False
                worker.take_output()
                worker.errors = []
                worker.memory = None
                self.status.start(items[worker.current], process=worker.number)
                process_log.parallel_item(
                    items[worker.current], n_done + worker.current + 1, total
                )
            elif marker[1] == b"wait":
                if not self._waiting:
                    process_log.note(
                        "Waiting for memory to start another recording.", in_status=True
                    )
                    self.status.start(items[int(marker[2])], waiting="memory")
                self._waiting = True
            elif marker[1] == b"windows":
                worker.windows = int(marker[2])
            else:
                unfinished.remove(worker.current)
                self._finish(worker, items)
                worker.current = None
                remaining(unfinished)
        receive_plots(self.folder, finished=not unfinished)
        if unfinished:
            n_finished = n_done + len(items) - len(unfinished)
            self.close()
            # Ends the script like an error, without a second traceback.
            sys.exit(
                f"The pipeline stopped after {n_finished} of {total} "
                f"{self.status.unit}, because of an error in: {', '.join(failed)}"
            )

    def _finish(
        self, worker: _WorkerProcess, items: list[str], *, failed: bool = False
    ) -> None:
        """Show the output of a finished recording and collect its errors."""
        for entry in worker.errors:
            self.errors.add(entry)
        failed = failed or bool(worker.errors)
        self.status.finish(items[worker.current], failed=failed, memory=worker.memory)
        self._show(worker)

    def _continue_after_crash(self, worker: _WorkerProcess, items: list[str]) -> None:
        """Leave out a recording whose process ended, e.g. in a compiled library."""
        self._add_errors(worker, items)
        self._finish(worker, items, failed=True)
        _release_memory(self.folder, worker.process.pid)
        # The other workers don't wait for it.
        (self.folder / f"done-{self._loop}-{worker.current}").touch()

    def _add_errors(self, worker: _WorkerProcess, items: list[str]) -> None:
        """Collect the errors of a process that ended, also if it sent none."""
        for entry in worker.errors:
            self.errors.add(entry)
        if not any(entry["node"] is None for entry in worker.errors):
            output = _ANSI.sub("", self._decode(b"".join(worker.output)))
            self.errors.fail(
                "" if worker.current is None else items[worker.current],
                None,
                "The process of the recording",
                f"ended with exit code {worker.process.returncode}",
                "\n".join(output.splitlines()[-50:]),
            )
        worker.errors = []

    def _check_memory(self, items: list[str]) -> None:
        """Stop the recording started last if the memory is almost used up."""
        now = time.monotonic()
        if now - self._memory_checked < 1:
            return
        self._memory_checked = now
        if performance.available_memory() >= performance.critical_memory():
            return
        active = [w for w in self._workers if not w.closed and w.current is not None]
        if len(active) > 1:
            # Rather not one with windows the user may be working with
            worker = max(active, key=lambda w: (not w.windows, w.started_at))
            worker.short_of_memory = True
            worker.kill()
            self._memory_checked = now + _MEMORY_GRACE
        elif active:
            used = performance.used_memory(active[0].process.pid)
            if used > psutil.virtual_memory().total / 4:
                self._show(active[0])
                self.errors.out_of_memory(items[active[0].current])
                self.close()
                sys.exit(
                    f"The pipeline stopped, because {items[active[0].current]} needs "
                    "more memory than available."
                )

    def _repeat_later(self, worker: _WorkerProcess, items: list[str]) -> None:
        """Return the recording of a worker stopped for its memory to the others."""
        worker.take_output()
        self.status.remove(items[worker.current])
        process_log.note(
            f"Stopped {items[worker.current]}, because the memory is almost used up. "
            "It is processed again later, with fewer recordings in parallel."
        )
        _release_memory(self.folder, worker.process.pid)
        (self.folder / f"claim-{self._loop}-{worker.current}").unlink(missing_ok=True)

    def _check_crashed(self) -> None:
        """Close workers whose own child processes keep their output open."""
        for worker in self._workers:
            if worker.closed or worker.process.poll() is None:
                continue
            if worker.crashed_at is None:
                worker.crashed_at = time.monotonic()
            elif time.monotonic() - worker.crashed_at > _OUTPUT_GRACE:
                self._events.put((worker, None))

    @staticmethod
    def _decode(output: bytes) -> str:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        return output.decode(encoding, errors="replace").replace("\r\n", "\n")

    def _show(self, worker: _WorkerProcess) -> None:
        sys.stdout.write(self._decode(worker.take_output()))
        sys.stdout.flush()

    def finish(self) -> None:
        """Wait for the workers, which can keep plots open, and clean up."""
        shown = False
        for worker in self._workers:
            try:
                worker.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if worker.windows and not shown:
                    print("Waiting for plot windows to be closed...", flush=True)
                    shown = True
                worker.process.wait()
        self.close()

    def close(self) -> None:
        """End all workers with the processes they started."""
        for worker in self._workers:
            worker.kill()
        self._workers = []
        self._temporary.cleanup()
        atexit.unregister(self.close)


class RunWorker:
    """The side of a worker process, see ``ParallelRun``."""

    def __init__(self, script: str, info: dict[str, Any]):
        if _script_hash(script) != info["script_hash"]:
            raise RuntimeError(
                "The pipeline code changed while the run started. Start it again."
            )
        self.folder = Path(info["folder"])
        self.shared_results = SharedResults(self.folder)
        self.load = info["load"]
        self.errors = RunErrors(enabled=False)
        self._loop = 0
        # The libraries have read them; joblib sets its own for its processes.
        for name in info["threads"]:
            os.environ.pop(name, None)
        threading.Thread(
            target=self._exit_with_run, args=(info["pid"], info["started"]), daemon=True
        ).start()

    @staticmethod
    def _exit_with_run(pid: int, started: float) -> None:
        """End this process if the run was stopped, which can't tell its workers."""
        with suppress(psutil.NoSuchProcess):
            run = psutil.Process(pid)
            if abs(run.create_time() - started) < 1:
                run.wait()
        _kill_children(psutil.Process())
        os._exit(1)

    def _exit_if_stopped(self) -> None:
        if (self.folder / "stop").exists():
            sys.exit()

    def items(
        self,
        started: Callable[[int, int], None],
        needed_memory: Callable[[str], int] | None,
    ) -> Iterator[tuple[int, str, int]]:
        """Claim recordings of the next loop, with their index and total number.

        ``started`` is called with the number of workers and the cores of each.
        With ``needed_memory``, a recording only starts if the memory this process
        needs for it, besides what it already uses, is available.
        """
        path = self.folder / f"loop-{self._loop}.json"
        self._loop += 1
        while not path.exists():
            self._exit_if_stopped()
            sleep_with_plots(0.1)
        loop = json.loads(path.read_text(encoding="utf-8"))
        limit_cores(loop["cores"])
        started(loop["workers"], loop["cores"])
        items = loop["items"]
        self.errors.entries[:] = loop["errors"]
        reservation = self.folder / f"memory-{os.getpid()}.json"
        # Recordings stopped for their memory become available again.
        while not all(self._done(index).exists() for index in range(len(items))):
            index = self._claim(items, loop["workers"], needed_memory, reservation)
            if index is None:
                sleep_with_plots(0.2)
                continue
            process_log.worker_marker(f"start {index}")
            yield loop["n_done"] + index, items[index], loop["total"]
            # The run shows them, only later nodes of the recording needed them.
            close_kept_plots()
            delete_closed_windows()
            self._done(index).touch()
            _release_memory(self.folder, os.getpid())
            process_log.worker_marker(f"windows {len(open_plot_windows())}")
            process_log.worker_marker(f"end {index}")

    def _done(self, index: int) -> Path:
        return self.folder / f"done-{self._loop}-{index}"

    def _claim(self, items, workers, needed_memory, reservation: Path) -> int | None:
        """Claim the next recording, None if there is none or no memory for it."""
        with FileLock(self.folder / "claim.lock"):
            self._exit_if_stopped()
            claimed = {
                index
                for index in range(len(items))
                if (self.folder / f"claim-{self._loop}-{index}").exists()
            }
            index = next((i for i in range(len(items)) if i not in claimed), None)
            active = sum(not self._done(i).exists() for i in claimed)
            # More processes can be running if another loop needed them.
            if index is None or active >= workers:
                return None
            if needed_memory is not None:
                needed = needed_memory(items[index])
                if not self._memory_fits(needed):
                    process_log.worker_marker(f"wait {index}")
                    return None
                used = performance.used_memory()
                reserved = json.dumps({"needed": needed, "used": used})
                reservation.write_text(reserved, encoding="utf-8")
            (self.folder / f"claim-{self._loop}-{index}").touch()
        return index

    def _memory_fits(self, needed: int) -> bool:
        """Return whether memory is left besides what others will still need."""
        available = performance.available_memory() - performance.reserved_memory()
        others = False
        for path in self.folder.glob("memory-*.json"):
            pid = int(path.stem.removeprefix("memory-"))
            try:
                reserved = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            if not psutil.pid_exists(pid):
                continue
            others = True
            used = performance.used_memory(pid) - reserved["used"]
            available -= max(0, reserved["needed"] - used)
        # One recording is always processed, also if it may not fit.
        return not others or needed <= available


def create_run(script: str | None, settings) -> ParallelRun | RunWorker | None:
    """Return how a run divides its recordings, None to process them itself.

    ``script`` is the file of the script, None if other processes can't run it,
    e.g. in a notebook.
    """
    info = os.environ.pop(WORKER_ENV, None)
    if info is not None and script is not None:
        return RunWorker(script, json.loads(info))
    parallel = bool(settings.get("parallel_runs"))
    cores = int(settings.get("run_cores") or 0)
    if not parallel and cores <= 0:
        return None
    cores = cores if cores > 0 else available_cores()
    limit_cores(cores)
    if script is None or not parallel or cores == 1:
        return None
    return ParallelRun(script, cores)
