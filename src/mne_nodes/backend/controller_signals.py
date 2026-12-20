"""Notifications from the controller, which the GUI subscribes to.

The controller holds the pipeline's state and never calls widgets itself. It
emits these signals instead, so the backend stays usable without a GUI.
"""

from qtpy.QtCore import QObject, Signal


class ControllerSignals(QObject):
    """Signals the controller emits when its state changes."""

    # The active pipeline file changed, so the shown graph no longer belongs to it.
    pipeline_switched = Signal()
    # The pipeline is about to be saved; the current graph should be stored first.
    saving = Signal()
    # The dataset changed, so the input node rebuilds its outputs and lists.
    dataset_changed = Signal()
    # The selected recordings were replaced, so the input lists are rebuilt.
    selection_replaced = Signal()
    # Whether any recording is selected, which enables the start buttons.
    selection_changed = Signal(bool)
    # The condition sets changed, so nodes reload the conditions they select.
    conditions_changed = Signal()
    # The availability of input outputs changed (True: only the selection).
    outputs_changed = Signal(bool)
    # Functions were reloaded; carries their previous metadata by name.
    functions_changed = Signal(object)
    # Functions will be reloaded under new names; carries new names by old name.
    functions_renamed = Signal(object)
    # Functions were removed with their plugin; carries their names.
    functions_removed = Signal(object)
