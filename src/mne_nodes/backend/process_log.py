"""ANSI-formatted progress output for generated pipeline scripts.

While a pipeline runs, ``sys.stdout`` and ``sys.stderr`` are wrapped so that
all output, including prints from node functions, is indented inside frames
for the current recording and function.
"""

from __future__ import annotations

import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from mne_nodes.backend.traceback_parts import traceback_parts

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
GRAY = "\x1b[90m"
RED = "\x1b[31m"
GREEN = "\x1b[32m"
YELLOW = "\x1b[33m"
BLUE = "\x1b[94m"
MAGENTA = "\x1b[35m"
CYAN = "\x1b[36m"
_TRACEBACK_STYLES = {
    "file": (CYAN,),
    "line": (MAGENTA,),
    "function": (GREEN,),
    "marks": (RED,),
    "header": (GRAY,),
    "error": (BOLD, RED),
}

RULE_WIDTH = 70
_UNICODE = {
    "start": "▶",
    "done": "✔",
    "fail": "✘",
    "cached": "↺",
    "load": "⇣",
    "save": "⇡",
    "from": "←",
    "to": "→",
    "v": "│",
    "h": "─",
    "top": "╭",
    "bottom": "╰",
    "ftop": "┌",
    "fbottom": "└",
}
_ASCII = dict(
    _UNICODE,
    start=">",
    done="+",
    fail="x",
    cached="~",
    load="<",
    save=">",
    **{"from": "<-", "to": "->"},
    v="|",
    h="-",
    top="+",
    bottom="+",
    ftop="+",
    fbottom="+",
)
_LINE_BREAK = re.compile(r"(\r\n|\n|\r)")


class _State:
    frames: ClassVar[list[str]] = []
    item: tuple[str, float] | None = None
    last: str | None = None
    quiet: bool = False
    # Whether the app or terminal shows the status of the run, see run_status
    status_shown: bool = False
    # Whether the run continues after errors, see run_errors
    continues: bool = False


def use_color() -> bool:
    """Return whether ANSI styling should be written to stdout.

    Follows the ``NO_COLOR``/``FORCE_COLOR`` conventions and otherwise only
    styles interactive terminals.
    """
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return sys.stdout.isatty()


def style(text: str, *codes: str) -> str:
    """Wrap text in ANSI codes if styling is enabled."""
    if not codes or not use_color():
        return text
    return f"{''.join(codes)}{text}{RESET}"


def _glyphs() -> dict[str, str]:
    """Return box/symbol characters supported by the stdout encoding."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        "".join(_UNICODE.values()).encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return _ASCII
    return _UNICODE


class FramedStream:
    """Text stream proxy prefixing each output line with the active frames."""

    def __init__(self, stream):
        self._stream = stream
        self.at_line_start = True

    def write(self, text: str) -> int:
        prefix = "".join(_State.frames)
        parts = []
        for part in _LINE_BREAK.split(text):
            if not part:
                continue
            if part in ("\n", "\r\n"):
                # Continue the frame bars through empty lines.
                if self.at_line_start and prefix:
                    parts.append(prefix.rstrip())
                self.at_line_start = True
            elif part == "\r":
                self.at_line_start = True
            else:
                if self.at_line_start:
                    parts.append(prefix)
                self.at_line_start = False
            parts.append(part)
        self._stream.write("".join(parts))
        return len(text)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _install() -> None:
    if _State.quiet:
        return
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if not isinstance(stream, FramedStream):
            setattr(sys, name, FramedStream(stream))


def _uninstall() -> None:
    _State.frames.clear()
    _State.item = None
    _State.last = None
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if isinstance(stream, FramedStream):
            setattr(sys, name, stream._stream)


def _emit(text: str = "") -> None:
    if _State.quiet:
        return
    if getattr(sys.stdout, "at_line_start", True) is False:
        text = "\n" + text
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        print(text.encode(encoding, "replace").decode(encoding), flush=True)


def _separate() -> None:
    """Insert an empty (framed) line between consecutive blocks."""
    if _State.last not in (None, "item", "load"):
        _emit()


def _describe(path) -> str:
    """Return a short display name for a path, BIDSPath, or list of them."""
    if isinstance(path, (list, tuple)):
        return f"{len(path)} files"
    basename = getattr(path, "basename", None)
    return basename or Path(str(path)).name


def duration(seconds: float) -> str:
    """Return a measured duration as text."""
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes} min {seconds} s"


def _since(start: float) -> str:
    return duration(time.monotonic() - start)


def pipeline_start(name: str | None = None) -> float:
    """Start framing the output and return the pipeline start time."""
    _install()
    title = f"Starting pipeline {name}" if name else "Starting pipeline"
    _emit(style(f"{_glyphs()['start']} {title}", BOLD, CYAN))
    return time.monotonic()


def pipeline_finished(start: float, errors: str = "") -> None:
    """Close open frames, announce the finished pipeline and stop framing.

    ``errors`` is the overview of the errors of the run, if there are any.
    """
    close_item()
    _emit()
    if errors:
        finished = f"{_glyphs()['fail']} Pipeline finished in {_since(start)} with "
        _emit(style(finished + errors, BOLD, RED))
    else:
        finished = f"{_glyphs()['done']} Pipeline finished in {_since(start)}"
        _emit(style(finished, BOLD, GREEN))
    _uninstall()


def is_quiet() -> bool:
    """Whether messages of the pipeline are not shown, see ``quiet``."""
    return _State.quiet


@contextmanager
def quiet():
    """Show no messages of the pipeline, e.g. in the Python console."""
    _State.quiet = True
    try:
        yield
    finally:
        _State.quiet = False
        _uninstall()


def set_continues(continues: bool) -> None:
    """Keep the frames after errors, because the run continues."""
    _State.continues = continues


def _end_after(error: BaseException) -> None:
    """Stop framing after an error, unless the run continues."""
    if _State.continues and isinstance(error, Exception):
        _State.last = "function"
    else:
        _uninstall()


def close_item(detail: str = "", *, failed: bool = False) -> None:
    """Close the frame of the current recording or group, if there is one."""
    if _State.item is None:
        return
    name, start = _State.item
    g = _glyphs()
    symbol, color = (g["fail"], RED) if failed else (g["done"], MAGENTA)
    _emit()
    _State.frames.pop()
    _State.item = None
    _emit(
        style(f"{g['bottom']}{g['h']} ", MAGENTA)
        + style(f"{symbol} {name} ", color)
        + style(f"({_since(start)}{detail and ', '}{detail})", GRAY)
    )


def item_start(selection_type: str, item, index: int, total: int) -> None:
    """Close the previous recording/group frame and open a new one."""
    close_item()
    g = _glyphs()
    name = _describe(item)
    counter = f"[{index}/{total}] {selection_type}"
    rule = g["h"] * max(3, RULE_WIDTH - len(name) - len(counter) - 6)
    _emit()
    _emit(
        style(f"{g['top']}{g['h']} ", MAGENTA)
        + style(name, BOLD, MAGENTA)
        + " "
        + style(counter, GRAY)
        + style(f" {rule}", MAGENTA)
    )
    _State.frames.append(style(g["v"], MAGENTA) + " ")
    _State.item = (name, time.monotonic())
    _State.last = "item"


def set_status_shown(shown: bool) -> None:
    """Leave out messages that are part of the status shown elsewhere."""
    _State.status_shown = shown


def is_status_shown() -> bool:
    """Whether the status of the run is shown, see ``run_status``."""
    return _State.status_shown


def note(text: str, *, in_status: bool = False) -> None:
    """Show a message about the run, outside the frames of recordings.

    With ``in_status``, it is left out if the status of the run is shown.
    """
    if not (in_status and _State.status_shown):
        _emit(style(text, GRAY))


def rough_duration(seconds: float) -> str:
    """Return an estimated duration as text."""
    if seconds < 90:
        return f"{max(1, round(seconds))} s"
    if seconds < 90 * 60:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def estimate(seconds: float, *, start: bool) -> None:
    """Show the estimated time of a run, or what is left of it."""
    text = rough_duration(seconds)
    text = f"Estimated time: about {text}" if start else f"About {text} left"
    note(text, in_status=not start)


def parallel_start(
    n_items: int, workers: int, cores: int, reason: str, *, live: bool = False
) -> None:
    """Announce recordings processed by several processes.

    With ``live``, the app shows the output of each process while it runs.
    """
    close_item()
    _emit()
    each = "1 core" if cores == 1 else f"{cores} cores"
    text = f"Processing {n_items} recordings in {workers} processes with {each} each"
    _emit(style(f"{_glyphs()['start']} {text}", CYAN))
    _emit(style(f"{reason}.", GRAY))
    text = "Their output is shown here when they are finished"
    if live:
        text += ". Use the button next to a recording below to follow it"
    _emit(style(f"{text}.", GRAY))


def parallel_item(item, index: int, total: int) -> None:
    """Announce a recording started by another process."""
    text = f"{_glyphs()['start']} Started {_describe(item)} [{index}/{total}]"
    note(text, in_status=True)


def worker_marker(text: str) -> None:
    """Send a line to the run or the app, which does not show it as output."""
    if getattr(sys.stdout, "at_line_start", True) is False:
        sys.stdout.write("\n")
    sys.stderr.flush()
    stream = getattr(sys.stdout, "_stream", sys.stdout)
    stream.write(f"\x1e{text}\x1e\n")
    stream.flush()


@contextmanager
def loading(name: str, source=None):
    """Announce loading of input data and indent the loader's output."""
    g = _glyphs()
    _separate()
    text = style(f"{g['load']} Loading ", CYAN) + style(name, BOLD, CYAN)
    if source is not None:
        text += style(f" {g['from']} {_describe(source)}", GRAY)
    _emit(text)
    _State.frames.append("  ")
    try:
        yield
    except BaseException as error:
        _State.frames.pop()
        _end_after(error)
        raise
    _State.frames.pop()
    _State.last = "load"


@contextmanager
def function(name: str):
    """Frame the execution of a node function, including all its output."""
    g = _glyphs()
    _separate()
    _emit(
        style(f"{g['ftop']}{g['h']} {g['start']} ", YELLOW) + style(name, BOLD, YELLOW)
    )
    _State.frames.append(style(g["v"], YELLOW) + " ")
    start = time.monotonic()
    try:
        yield
    except BaseException as error:
        _State.frames.pop()
        _emit(
            style(f"{g['fbottom']}{g['h']} ", YELLOW)
            + style(f"{g['fail']} {name} failed ", BOLD, RED)
            + style(f"({_since(start)})", GRAY)
        )
        _end_after(error)
        raise
    _State.frames.pop()
    _emit(
        style(f"{g['fbottom']}{g['h']} ", YELLOW)
        + style(f"{g['done']} {name} ", GREEN)
        + style(f"({_since(start)})", GRAY)
    )
    _State.last = "function"


def function_cached(name: str) -> None:
    """Announce reuse of a cached subject-level function result."""
    _separate()
    g = _glyphs()
    _emit(style(f"{g['cached']} {name} (reused for the same subject)", GRAY))
    _State.last = "function"


def function_skipped(name: str, cause: str) -> None:
    """Announce skipping a node that needs a result missing after an error."""
    _separate()
    _emit(style(f"{_glyphs()['fail']} {name} skipped, because {cause}", YELLOW))
    _State.last = "function"


def style_traceback(text: str) -> str:
    """Color the files, lines and messages of a traceback if styling is enabled."""
    if not use_color():
        return text
    lines = []
    for line in text.split("\n"):
        for start, end, kind in reversed(traceback_parts(line)):
            colored = style(line[start:end], *_TRACEBACK_STYLES[kind])
            line = line[:start] + colored + line[end:]
        lines.append(line)
    return "\n".join(lines)


def error(text: str) -> None:
    """Show the traceback of an error after which the run continues."""
    # In stdout, so that it stays in order with the other output in the app
    _emit(style_traceback(text))


def save_skipped(name: str, target) -> None:
    """Announce keeping a derivative file whose parameters did not change."""
    g = _glyphs()
    text = style(f"{g['cached']} Keeping ", GRAY) + style(name, BOLD, GRAY)
    _emit(text + style(f" (unchanged) {g['to']} {_describe(target)}", GRAY))
    _State.last = "save"


def files_kept(name: str, subject: str, *, recorded: bool = True) -> None:
    """Announce skipping a node whose files of a subject exist.

    Without a record of a run, their parameters are unknown.
    """
    _separate()
    state = "are up to date" if recorded else "exist, made with unknown parameters"
    _emit(style(f"{_glyphs()['cached']} {name} (files of {subject} {state})", GRAY))
    _State.last = "function"


def save(name: str, target) -> None:
    """Announce saving of output data to a derivative file."""
    g = _glyphs()
    text = style(f"{g['save']} Saving ", BLUE) + style(name, BOLD, BLUE)
    _emit(text + style(f" {g['to']} {_describe(target)}", GRAY))
    _State.last = "save"
