"""Process many items in threads, within the function of a worker."""

import warnings
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import takewhile
from typing import TYPE_CHECKING, Any

import mne

if TYPE_CHECKING:
    from mne_nodes.backend.execution import WorkerSignals


def map_threads(
    function: Callable[[Any], Any],
    items: Iterable[Any],
    *,
    worker_signals: "WorkerSignals | None" = None,
    text: Callable[[Any], str] | None = None,
    n_threads: int = 8,
) -> list[Any]:
    """Call ``function`` with each item in several threads and wait for the results.

    Use it within the function of a ``Worker`` or ``BackgroundTask`` to read many
    files. Threads shorten the time spent waiting for slow drives, not the time
    spent computing in Python.

    Parameters
    ----------
    function : callable
        Called with one item. It must not write files, use Qt widgets or access
        the controller, whose settings are locked while they are read.
    items : iterable
        The items to process.
    worker_signals : WorkerSignals | None
        Reports the progress and cancels the remaining items.
    text : callable | None
        Returns the progress text of an item, shown when its processing starts.
    n_threads : int
        Maximum number of items processed at the same time.

    Returns
    -------
    results : list
        The results in the order of the items. If canceled, only those of the
        first items. The first error is raised and cancels the remaining items.
    """
    items = list(items)
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(items))
    canceled = object()

    def call(item):
        if worker_signals is not None:
            if worker_signals.was_canceled:
                return canceled
            if text is not None:
                worker_signals.pgbar_text.emit(text(item))
        return function(item)

    # MNE-Python changes the log level and warning filters of all threads for the
    # time of a call. Overlapping calls may restore them wrongly.
    with (
        mne.use_log_level(mne.utils.logger.level),
        warnings.catch_warnings(),
        ThreadPoolExecutor(n_threads) as executor,
    ):
        futures = [executor.submit(call, item) for item in items]
        try:
            for number, future in enumerate(as_completed(futures), 1):
                if future.result() is not canceled and worker_signals is not None:
                    worker_signals.pgbar_n.emit(number)
        except BaseException:
            executor.shutdown(wait=False, cancel_futures=True)
            raise
    results = (future.result() for future in futures)
    return list(takewhile(lambda result: result is not canceled, results))
