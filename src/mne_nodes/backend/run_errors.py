"""Errors of a pipeline run, which continues with everything they do not affect.

A node that fails returns a ``FailedResult``. Nodes getting it as an input are
skipped, while all others run. ``RunErrors`` collects both for the error overview,
which is printed at the end of a run and shown by the app.
"""

import traceback

from mne_nodes.backend.freesurfer import ExternalError


class FailedResult:
    """Takes the place of data that is missing because of an error."""

    def __init__(self, cause: str):
        self.cause = cause


class SubjectFailedError(RuntimeError):
    """A node already failed for another recording of the same subject."""

    def __init__(self, name: str):
        super().__init__(f"{name} failed for another recording of the same subject")


def describe(error: BaseException) -> tuple[str, str]:
    """Return an error as short text and with its traceback."""
    if isinstance(error, ExternalError):
        return error.error, f"{error.traceback}{error.error}"
    short = traceback.format_exception_only(error)[-1].strip()
    return short, "".join(traceback.format_exception(error)).rstrip()


class RunErrors:
    """The failed and skipped nodes of a run.

    Each entry is a dict with the ``item`` (recording or group), the ``node``, None
    if the whole item failed, the ``step`` as shown to the user, whether it was
    ``skipped``, its ``error`` or why it was skipped, and the ``traceback``.

    Parameters
    ----------
    enabled : bool
        Whether the run continues after errors.
    """

    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.entries: list[dict] = []

    def add(self, entry: dict) -> None:
        """Add an entry and send it to the app or the run of a worker."""
        from mne_nodes.backend import run_status

        self.entries.append(entry)
        run_status.send_error(entry)

    def fail(
        self, item: str, node: str | None, step: str, error: str, traceback: str
    ) -> str:
        """Add an error and return it as the cause for skipping other nodes."""
        self.add(
            {
                "item": item,
                "node": node,
                "step": step,
                "skipped": False,
                "error": error,
                "traceback": traceback,
            }
        )
        return f"{step} failed"

    def out_of_memory(self, item: str) -> None:
        """Add a recording or group that stops the run for its memory."""
        self.fail(item, None, "The run", "needs more memory than available", "")

    def skip(self, item: str, node: str, step: str, cause: str) -> None:
        """Add a node skipped because of an earlier error."""
        self.add(
            {
                "item": item,
                "node": node,
                "step": step,
                "skipped": True,
                "error": cause,
                "traceback": "",
            }
        )

    def affects(self, item: str) -> bool:
        """Whether a node of a recording or group failed or was skipped."""
        return any(entry["item"] == item for entry in self.entries)

    def cause(self, item: str, node: str) -> str | None:
        """Return why a node has no current result for an item, None if it has."""
        for entry in self.entries:
            if entry["item"] == item and entry["node"] in (node, None):
                if entry["skipped"]:
                    return entry["error"]
                return f"{entry['step']} failed"
        return None

    def overview(self) -> str:
        """Return all errors as text, with the nodes skipped per item."""
        lines = [count_text(self.entries)]
        for item in dict.fromkeys(entry["item"] for entry in self.entries):
            entries = [entry for entry in self.entries if entry["item"] == item]
            lines.append(f"  {item}")
            lines += [
                f"    {entry['step']}: {entry['error']}"
                for entry in entries
                if not entry["skipped"]
            ]
            causes: dict[str, list[str]] = {}
            for entry in entries:
                if entry["skipped"]:
                    causes.setdefault(entry["error"], []).append(entry["step"])
            lines += [
                f"    Skipped, because {cause}: {', '.join(steps)}"
                for cause, steps in causes.items()
            ]
        return "\n".join(lines)


def count_text(entries: list[dict]) -> str:
    """Return the number of errors and skipped nodes, e.g. ``1 error, 2 skipped``."""
    skipped = sum(entry["skipped"] for entry in entries)
    failed = len(entries) - skipped
    text = f"{failed} error" + "s" * (failed != 1)
    return f"{text}, {skipped} skipped" if skipped else text
