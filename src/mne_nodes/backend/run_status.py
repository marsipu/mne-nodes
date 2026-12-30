"""The status of a pipeline run, shown by the app or in a terminal.

The run describes its progress with ``RunStatus``. Each change is sent as a line of
JSON to the console of the app, which shows it in a status bar, or shown with
progress bars at the bottom of a terminal. Processes for parallel recordings send
theirs to the run in the same way. Other outputs, e.g. log files, get no status.
"""

import atexit
import json
import os
import re
import sys
import time
from collections.abc import Callable

import psutil

from mne_nodes.backend import process_log

# Set for processes whose output is read by the app, or by a parallel run
CONSOLE_ENV = "MNE_NODES_GUI_CONSOLE"
_LINE = re.compile(rb"\x1e(\{.*\})\x1e")
# Characters of output sent in one message
_OUTPUT_SIZE = 4000
_WAITING = {"plot": "Waiting for your plot", "memory": "Waiting for memory"}


class RunStatus:
    """Collects the status of a run and shows it, if there is a display for it."""

    def __init__(self) -> None:
        self._start = time.time()
        self._loop = {"unit": "recordings", "total": 0, "done": 0, "workers": 1}
        self._kind = "recordings"
        self._rows: dict[str, dict] = {}
        self._failed: list[str] = []
        self._processed: dict[str, int] = {}
        self._finished: float | None = None
        # How recordings are divided, see RunPerformance.decide
        self._decision: dict | None = None
        self._display: Callable[[dict], None] | None = None
        if in_app():
            self._display = _send
        elif sys.stdout.isatty() and os.environ.get("TERM") != "dumb":
            self._display = _TerminalBars()
        process_log.set_status_shown(self._display is not None)
        atexit.register(self.close)

    def _show(self) -> None:
        if self._display is not None:
            self._display(
                {
                    **self._loop,
                    "rows": list(self._rows.values()),
                    "failed": self._failed,
                    "decision": self._decision,
                    "processed": self._processed,
                    "start": self._start,
                    "finished": self._finished,
                }
            )

    @property
    def unit(self) -> str:
        """What the run counts: recordings, groups or both."""
        return self._loop["unit"]

    def begin(
        self,
        unit: str,
        total: int,
        done=0,
        workers=1,
        reason="",
        decision=None,
        run_unit: str | None = None,
    ) -> None:
        """Start a loop over recordings or groups.

        ``total`` and ``done`` count the whole run, which can have several loops.
        ``run_unit`` is what they count, if this is not ``unit``. ``reason`` explains the number of ``workers``, processed in parallel, or
        ``decision`` in detail, which is kept for later loops over groups.
        """
        if decision is not None:
            self._decision = decision
            reason = decision["reason"]
        self._kind = unit
        # Estimates are of the whole run, so the last one is kept until the next.
        estimate = {k: v for k, v in self._loop.items() if k in ("end", "missing")}
        self._loop = {
            **estimate,
            "unit": run_unit or unit,
            "total": total,
            "done": done,
            "workers": workers,
            "reason": reason,
        }
        self._rows = {}
        self._show()

    def estimate(self, seconds: float, missing: list[str]) -> None:
        """Set the expected time until the run ends.

        It does not include the nodes in ``missing``, whose time is not known yet.
        """
        self._loop["end"] = time.time() + seconds
        self._loop["missing"] = missing
        self._show()

    def start(
        self, name: str, waiting: str | None = None, process: int | None = None
    ) -> None:
        """Add a recording or group. It can wait for ``"memory"`` to start.

        ``process`` is the number of the parallel process, see ``send_output``.
        """
        self._rows[name] = {
            "name": name,
            "start": None if waiting else time.time(),
            "waiting": waiting,
        }
        if process is not None:
            # Updates from the process itself must not remove it.
            self._rows[name]["process"] = process
        self._show()

    def update(self, name: str, **values) -> None:
        """Update the current node or what a recording is waiting for."""
        if name in self._rows:
            self._rows[name].update(values)
            self._show()

    def remove(self, name: str) -> None:
        """Remove a recording that is processed again later."""
        self._rows.pop(name, None)
        self._show()

    def finish(
        self, name: str, *, failed: bool = False, memory: int | None = None
    ) -> None:
        """Remove a finished recording or group, count it and send its result."""
        if self._display is _send:
            start = self._rows.get(name, {}).get("start")
            _send(
                {
                    "run_item": {
                        "name": name,
                        "failed": failed,
                        "seconds": None if start is None else time.time() - start,
                        "memory": memory,
                    }
                }
            )
        if failed:
            self._failed.append(name)
        self._processed[self._kind] = self._processed.get(self._kind, 0) + 1
        self._loop["done"] += 1
        self.remove(name)

    def fail(self, name: str) -> None:
        """Remove a failed recording."""
        self._failed.append(name)
        self.remove(name)

    def end(self) -> None:
        """Show that the run is finished."""
        self._finished = time.time()
        self._show()
        self.close()

    def close(self) -> None:
        """Remove the progress bars from the terminal."""
        if isinstance(self._display, _TerminalBars):
            self._display.close()
        self._display = None
        process_log.set_status_shown(False)
        atexit.unregister(self.close)


def in_app() -> bool:
    """Whether the output is read by the app, or by a parallel run."""
    return os.environ.get(CONSOLE_ENV) == "1"


def _send(status: dict) -> None:
    process_log.worker_marker(json.dumps(status))


def send_error(entry: dict) -> None:
    """Send an entry of the error overview to the app or the run of a worker."""
    if in_app():
        _send({"run_error": entry})


def send_report(report: dict) -> None:
    """Send the report to show for a run, or one created by a worker."""
    if in_app():
        _send({"run_report": report})


def send_output(process: int, item: str | None, text: str) -> None:
    """Send new output of a parallel process, shown in a window of its own."""
    if in_app():
        for start in range(0, len(text), _OUTPUT_SIZE):
            part = text[start : start + _OUTPUT_SIZE]
            _send({"run_output": {"process": process, "item": item, "text": part}})


def parse(line: bytes) -> dict | None:
    """Return the status or another message in a line, None for other output."""
    match = _LINE.search(line)
    return json.loads(match[1]) if match else None


# Text #################################################################################
def _clock(seconds: float) -> str:
    minutes, seconds = divmod(int(max(0, seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def _count(number: int, unit: str) -> str:
    return f"{number} {unit.removesuffix('s') if number == 1 else unit}"


def parallel_text(status: dict) -> str:
    """Return how many recordings or groups are processed at the same time."""
    workers = status["workers"]
    return f"{workers} in parallel" if workers > 1 else "one at a time"


def memory_text() -> str:
    """Return the memory in use on this device."""
    memory = psutil.virtual_memory()
    used = (memory.total - memory.available) / 1024**3
    return f"RAM {used:.0f} of {memory.total / 1024**3:.0f} GB"


def summary(status: dict, *, details: bool = True) -> str:
    """Return the progress of a run as one line.

    ``details`` are the number in parallel and the memory, which the app shows
    elsewhere.
    """
    if status["finished"]:
        processed = [_count(n, unit) for unit, n in status["processed"].items()]
        duration = process_log.duration(status["finished"] - status["start"])
        text = f"Finished {', '.join(processed) or 'the run'} in {duration}"
        return " · ".join([text, *_failed_text(status)])
    parts = [f"{status['done']} of {_count(status['total'], status['unit'])}"]
    parts += _failed_text(status)
    parts.append(_time_left(status))
    if details:
        parts += [parallel_text(status), memory_text()]
    return " · ".join(parts)


def _time_left(status: dict) -> str:
    """Return the expected time until the run ends."""
    left = status.get("end", 0) - time.time()
    missing = status.get("missing")
    if "end" not in status or (missing and left < 1):
        return "time left not known yet"
    about = "at least" if missing else "about"
    return f"{about} {process_log.rough_duration(max(1.0, left))} left"


def time_left_details(status: dict) -> str:
    """Return why the time left is not known exactly, empty if it is estimated."""
    if status["finished"] or not (missing := status.get("missing")):
        return ""
    return (
        "The time left does not include nodes that were never measured on this "
        f"device: {', '.join(missing)}"
    )


def _failed_text(status: dict) -> list[str]:
    names = [short_name(name) for name in status["failed"]]
    if not names:
        return []
    return [f"failed: {', '.join(names) if len(names) <= 3 else len(names)}"]


def short_name(name: str) -> str:
    """Return the name of a recording without its suffix and extension."""
    return name.rpartition("_")[0] or name


def row_texts(row: dict) -> tuple[str, str]:
    """Return what a recording is doing and for how long it was processed."""
    step = row.get("node", "Loading data")
    if row.get("count"):
        step += f" ({row['index']} of {row['count']})"
    step = _WAITING.get(row["waiting"], step)
    return step, _clock(time.time() - row["start"]) if row["start"] else ""


# Terminal #############################################################################
class _TerminalStream:
    """Text stream showing finished lines above the progress bars.

    An unfinished line, e.g. a progress bar of ``tqdm``, is kept in ``partial``,
    which is shown with the bars. Unlike this, the redirection of ``rich`` prints
    each update of such a line and interprets brackets in it as markup.
    """

    def __init__(self, stream, console):
        from rich.ansi import AnsiDecoder

        self._stream = stream
        self._console = console
        self._decoder = AnsiDecoder()
        self.partial = ""

    @staticmethod
    def _visible(line: str) -> str:
        """Return what is left of a line after its carriage returns."""
        return next((part for part in reversed(line.split("\r")) if part), "")

    def write(self, text: str) -> int:
        if self._console is None:
            return self._stream.write(text)
        *lines, partial = (self.partial + text).split("\n")
        # A return at the end takes effect with the next text.
        end = "\r" if partial.endswith("\r") else ""
        self.partial = self._visible(partial) + end
        for line in lines:
            decoded = self._decoder.decode_line(self._visible(line))
            self._console.print(decoded, soft_wrap=True, highlight=False)
        return len(text)

    def close(self) -> None:
        """Write to the terminal directly from now on."""
        self._console = None
        self._stream.write(self.partial)

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _TerminalBars:
    """Progress bars that stay below the output in a terminal."""

    def __init__(self) -> None:
        from rich.console import Console
        from rich.live import Live

        self._status: dict | None = None
        console = Console(file=sys.stdout)
        self._streams = [
            _TerminalStream(stream, console) for stream in (sys.stdout, sys.stderr)
        ]
        self._live = Live(
            get_renderable=self._render,
            console=console,
            refresh_per_second=4,
            transient=True,
            redirect_stdout=False,
            redirect_stderr=False,
        )
        sys.stdout, sys.stderr = self._streams
        self._live.start()

    def __call__(self, status: dict) -> None:
        self._status = status
        self._live.refresh()

    def _render(self):
        from rich.console import Group
        from rich.progress_bar import ProgressBar
        from rich.table import Table
        from rich.text import Text

        status = self._status
        lines = [
            Text.from_ansi(stream.partial.rstrip("\r"), no_wrap=True, overflow="crop")
            for stream in self._streams
            if stream.partial
        ]
        if status is None:
            return Group(*lines)
        total = Table.grid(padding=(0, 1))
        bar = ProgressBar(max(1, status["total"]), status["done"], width=20)
        total.add_row(bar, Text(summary(status)))
        rows = Table.grid(padding=(0, 1))
        # In other runs, the output shows what is processed.
        for row in status["rows"] if status["workers"] > 1 else []:
            step, elapsed = row_texts(row)
            bar = ProgressBar(1, row.get("progress", 0), width=12)
            name = Text(short_name(row["name"]), no_wrap=True, overflow="ellipsis")
            rows.add_row(" ", name, bar, Text(step), Text(elapsed))
        return Group(*lines, total, rows)

    def close(self) -> None:
        self._live.stop()
        for stream in self._streams:
            stream.close()
