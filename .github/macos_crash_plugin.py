"""Temporary: switch off single suspects of the crash on macOS."""

import gc
import os
import sys

variant = os.environ.get("VARIANT", "base")
repeat = int(os.environ.get("REPEAT", "0"))


def pytest_generate_tests(metafunc):
    if repeat and metafunc.function.__name__ == "test_system_info_dialog":
        metafunc.fixturenames.append("repeat_number")
        metafunc.parametrize("repeat_number", range(repeat))


def pytest_collection_finish(session):
    from qtpy.QtCore import QEvent

    from mne_nodes.backend import execution
    from mne_nodes.gui.background_task import BackgroundTask

    if variant == "gcoff":
        gc.disable()
    elif variant == "keep_signals":
        execution.WorkerSignals.deleteLater = lambda self: None
    elif variant == "keep_task":
        BackgroundTask.deleteLater = lambda self: None
    elif variant == "trace":

        def event(self, event):
            if event.type() == QEvent.Type.DeferredDelete:
                refs = sys.getrefcount(self)
                os.write(2, f"\nDELETE {type(self).__name__} {refs}\n".encode())
            return super(type(self), self).event(event)

        execution.WorkerSignals.event = event
        BackgroundTask.event = event
