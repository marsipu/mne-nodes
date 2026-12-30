"""What a node function is called for, for functions which need more than their data.

Functions of plugins get only data and parameters. This tells them the recording and
condition of their call, e.g. to look up settings of a recording.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mne_bids import BIDSPath

    from mne_nodes.backend.conditions import Condition

_recording: ContextVar[BIDSPath | None] = ContextVar("recording", default=None)
_condition: ContextVar[Condition | None] = ContextVar("condition", default=None)


def current_recording() -> BIDSPath | None:
    """Return the recording for which the current node function is called.

    Returns
    -------
    recording : BIDSPath | None
        A copy of the path of the recording. For nodes which run once per subject, it is
        the recording for which they run first. None for groups and outside of the
        pipelines of mne-nodes, e.g. in standalone scripts.
    """
    recording = _recording.get()
    return None if recording is None else recording.copy()


def current_condition() -> Condition | None:
    """Return the condition for which the current node function is called.

    Returns
    -------
    condition : Condition | None
        None if the function is not called per condition. Only functions with a parameter
        for conditions get its events and query, others only its name.
    """
    return _condition.get()


@contextmanager
def _during_call(variable: ContextVar, value: Any) -> Iterator[None]:
    token = variable.set(value)
    try:
        yield
    finally:
        variable.reset(token)


def recording_call(recording: BIDSPath | None):
    """Set the recording returned by ``current_recording``."""
    return _during_call(_recording, recording)


def condition_call(condition: Condition | None):
    """Set the condition returned by ``current_condition``."""
    return _during_call(_condition, condition)
