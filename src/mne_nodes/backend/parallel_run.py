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

from mne_nodes.backend import process_log

WORKER_ENV = "MNENODES_WORKER"
# Read by the numerical libraries when they are loaded
_THREAD_ENV = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)
_MARKER = re.compile(rb"\x1e(start|end) (\d+)\x1e")
# Seconds to wait for the remaining output of a worker that crashed
_OUTPUT_GRACE = 5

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
                if not data:
                    raise RuntimeError(
                        f"{key[1]} failed for another recording of the same subject."
                    )
                return pickle.loads(data), True
            # The file stays empty if computing fails, also if the process crashes.
            path.touch()
            result = compute()
            try:
                data = pickle.dumps(result if keep_result else None)
            except (pickle.PicklingError, TypeError, AttributeError):
                # Not shareable, so each process has to compute it.
                path.unlink()
            else:
                path.write_bytes(data)
            return result, False


# Processes ############################################################################
def _script_hash(script: str | Path) -> str:
    return hashlib.sha256(Path(script).read_bytes()).hexdigest()


def _kill_children(process: psutil.Process) -> None:
    with suppress(psutil.NoSuchProcess):
        for child in process.children(recursive=True):
            with suppress(psutil.NoSuchProcess):
                child.kill()


class _WorkerProcess:
    """A worker process and the output of its current recording."""

    def __init__(self, command: list[str], env: dict[str, str], events: queue.Queue):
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
        self.current: int | None = None
        self.closed = False
        self.crashed_at: float | None = None
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stdout:
            self.events.put((self, line))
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

    def __init__(self, script: str, max_workers: int, cores: int):
        self.script = script
        self.max_workers = max_workers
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

    def _start_workers(self, count: int) -> None:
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
            }
        )
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        env["PYTHONIOENCODING"] = f"{encoding}:replace"
        env["PYTHONUNBUFFERED"] = "1"
        if process_log.use_color():
            env["FORCE_COLOR"] = "1"
        run_script = ["--run-script"] if getattr(sys, "frozen", False) else []
        command = [sys.executable, *run_script, self.script, *sys.argv[1:]]
        self._workers = [
            _WorkerProcess(command, env, self._events) for _ in range(count)
        ]

    def process(self, items: list[str], n_recordings: int) -> bool:
        """Let the workers process ``items`` and wait for them.

        Returns False if the run should process them itself, with all cores.
        ``n_recordings`` are those of all loops, which limit the workers started.
        """
        parallel = len(items) > 1
        workers = min(self.max_workers, self.cores, max(n_recordings, len(items)))
        loop = {
            "items": items if parallel else [],
            "cores": self.cores // min(workers, len(items)) if parallel else 1,
        }
        path = self.folder / f"loop-{self._loop}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(loop), encoding="utf-8")
        temporary.replace(path)
        self._loop += 1
        if not parallel:
            return False
        if not self._workers:
            self._start_workers(workers)
        process_log.parallel_start(
            len(items), min(len(self._workers), len(items)), loop["cores"]
        )
        self._wait(items)
        return True

    def _wait(self, items: list[str]) -> None:
        """Show the output of the workers until all items are processed."""
        n_finished = 0
        failed = []
        while n_finished < len(items) and not all(w.closed for w in self._workers):
            try:
                worker, line = self._events.get(timeout=1)
            except queue.Empty:
                self._check_crashed()
                continue
            if worker.closed:
                continue
            if line is None:
                worker.closed = True
                if worker.process.returncode or worker.current is not None:
                    index = worker.current
                    failed.append("a worker" if index is None else items[index])
                    (self.folder / "stop").touch()
                    self._show(worker)
                continue
            marker = _MARKER.search(line)
            if marker is None:
                worker.output.append(line)
            elif marker[1] == b"start":
                worker.current = int(marker[2])
                worker.take_output()
                process_log.parallel_item(
                    items[worker.current], worker.current + 1, len(items)
                )
            else:
                worker.current = None
                self._show(worker)
                n_finished += 1
        if n_finished < len(items):
            self.close()
            # Ends the script like an error, without a second traceback.
            sys.exit(
                f"The pipeline stopped after {n_finished} of {len(items)} "
                f"recordings, because of an error in: {', '.join(failed)}"
            )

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
    def _show(worker: _WorkerProcess) -> None:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        text = worker.take_output().decode(encoding, errors="replace")
        sys.stdout.write(text.replace("\r\n", "\n"))
        sys.stdout.flush()

    def finish(self) -> None:
        """Wait for the workers, which can keep plots open, and clean up."""
        for worker in self._workers:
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

    def items(self) -> Iterator[tuple[int, str, int]]:
        """Claim recordings of the next loop, with their index and total number."""
        path = self.folder / f"loop-{self._loop}.json"
        self._loop += 1
        while not path.exists():
            self._exit_if_stopped()
            time.sleep(0.1)
        loop = json.loads(path.read_text(encoding="utf-8"))
        limit_cores(loop["cores"])
        for index, item in enumerate(loop["items"]):
            self._exit_if_stopped()
            try:
                (self.folder / f"claim-{self._loop}-{index}").touch(exist_ok=False)
            except FileExistsError:
                continue
            process_log.worker_marker(f"start {index}")
            yield index, item, len(loop["items"])
            process_log.close_item()
            process_log.worker_marker(f"end {index}")


def create_run(script: str | None, settings) -> ParallelRun | RunWorker | None:
    """Return how a run divides its recordings, None to process them itself.

    ``script`` is the file of the script, None if other processes can't run it,
    e.g. in a notebook.
    """
    info = os.environ.pop(WORKER_ENV, None)
    if info is not None and script is not None:
        return RunWorker(script, json.loads(info))
    workers = int(settings.get("parallel_recordings") or 1)
    cores = int(settings.get("run_cores") or 0)
    if workers <= 1 and cores <= 0:
        return None
    cores = cores if cores > 0 else available_cores()
    limit_cores(cores)
    if script is None or min(workers, cores) <= 1:
        return None
    return ParallelRun(script, workers, cores)
