"""One sidebar with the controls of all 3D brains shown next to each other."""

import sys
from contextlib import suppress
from functools import partial

from qtpy.QtCore import QEvent, Qt, QTimer
from qtpy.QtWidgets import QVBoxLayout, QWidget

# The controls of a brain whose value is set for the others, too. Time and color limits
# are not among them, as they can also be changed in the brain itself.
_WIDGETS = (
    "data_key",
    "smoothing",
    "renderer",
    "orientation",
    "surf",
    "cortex",
    "cortex_alpha",
    "silhouette",
    "annotation",
    "extract_mode",
)
_LIMITS = ("fmin", "fmid", "fmax")
# The share of the height the time courses below a brain get at most
_TRACES = 0.4


def find_brain(window: QWidget):
    """Return the brain of MNE in a plot window, None if it shows something else."""
    if "mne.viz._brain" not in sys.modules:
        return None
    from mne.viz import Brain, ui_events

    # MNE has no public way to get from a window to its brain.
    for figure in list(getattr(ui_events, "_event_channels", ())):
        renderer = getattr(figure, "_renderer", None)
        if (
            isinstance(figure, Brain)
            and getattr(renderer, "_window", None) is window
            and getattr(renderer, "_dock", None) is not None
            and getattr(figure, "time_viewer", False)
        ):
            return figure
    return None


def _is_open(brain) -> bool:
    return not getattr(brain, "_cleaned", False)


class BrainControls(QWidget):
    """Shows the controls of the first brain and applies changes to all of them.

    Changes are also applied to brains that are shown later, e.g. of another condition.
    Each brain keeps its controls, which are hidden while they are shared.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.brains: list = []
        self._leader = None
        self._panel: QWidget | None = None
        self._connected: list = []
        self._applying = False
        # What the user changed per node
        self._changes: dict[str, dict] = {}
        self._node = ""
        # The limits of brains before they got the same scale
        self._own_limits: list[tuple] = []
        self.hide()

    def show_brains(self, node: str, brains: list) -> None:
        """Share the controls of these brains, all of the same node."""
        self.restore_scale()
        self._node = node
        self.brains = brains
        self._connected = [b for b in self._connected if _is_open(b)]
        for brain in brains:
            if not any(brain is known for known in self._connected):
                self._connect(brain)
            for name, value in self._changes.get(node, {}).items():
                self._apply(brain, name, value)
        if not any(brain is self._leader for brain in brains):
            self._set_leader(brains[0] if brains else None)
        traces = getattr(getattr(self._leader, "mpl_canvas", None), "_trace_list", None)
        if traces is not None:
            # The section with the time courses of one brain says nothing of others.
            traces.parentWidget().parentWidget().setVisible(len(brains) == 1)
        self.setVisible(bool(brains))

    def _set_leader(self, brain) -> None:
        """Show the controls of this brain and give back those shown before."""
        if self._panel is not None:
            if _is_open(self._leader) and self._leader._renderer._dock is not None:
                self._leader._renderer._dock.setWidget(self._panel)
            else:
                self._panel.hide()
                self._panel.deleteLater()
        self._leader, self._panel = brain, None
        if brain is not None:
            self._panel = brain._renderer._dock.widget()
            self.layout().addWidget(self._panel)
            self._panel.show()
            self.setFixedWidth(brain._renderer._dock.minimumWidth())

    # Changes ##########################################################################
    def _connect(self, brain) -> None:
        """Notice changes of a brain and hide its own controls."""
        from mne.viz.ui_events import subscribe

        self._connected.append(brain)
        brain.toggle_interface(False)
        with suppress(KeyError, AttributeError):
            brain._renderer.actions["visibility"]._action.setVisible(False)
        brain._renderer._window.installEventFilter(self)
        subscribe(brain, "time_change", self._time_changed)
        subscribe(brain, "playback_speed", self._speed_changed)
        subscribe(brain, "colormap_range", self._limits_changed)
        subscribe(brain, "vertex_select", self._labels_changed)
        with suppress(KeyError, AttributeError):
            # It sends no event.
            clear = brain._renderer.actions["clear"]._action
            clear.triggered.connect(lambda: self._changed(brain, "labels", set()))
        for name in _WIDGETS:
            widget = getattr(brain.widgets.get(name), "_widget", None)
            for signal in ("floatValueChanged", "valueChanged", "currentTextChanged"):
                if hasattr(widget, signal):
                    changed = partial(self._changed, brain, name)
                    getattr(widget, signal).connect(changed)
                    break

    def eventFilter(self, watched, event) -> bool:
        """Keep space for a brain above its time courses in small windows."""
        if event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self._limit_traces)
        return super().eventFilter(watched, event)

    def _limit_traces(self) -> None:
        for brain in filter(_is_open, self.brains):
            dock = getattr(brain._renderer, "_mpl_dock", None)
            window = brain._renderer._window
            if dock is not None and dock.height() > (_TRACES + 0.05) * window.height():
                height = round(_TRACES * window.height())
                window.resizeDocks([dock], [height], Qt.Orientation.Vertical)

    def _time_changed(self, event) -> None:
        self._changed(event.source, "time", event.time)

    def _speed_changed(self, event) -> None:
        self._changed(event.source, "speed", event.speed)

    def _limits_changed(self, event) -> None:
        # All limits, as the brains can have different ones before.
        data = event.source.data
        limits = {
            key: data[key] if getattr(event, key) is None else getattr(event, key)
            for key in _LIMITS
        }
        self._changed(event.source, "limits", limits)

    @staticmethod
    def _picked_labels(brain) -> set[str]:
        """Return the names of the labels selected in a brain."""
        # MNE 1.14 keeps them in the time viewer of the brain.
        picked = getattr(brain, "_time_viewer_ui", brain)._picked_patches
        return {
            labels[index].name
            for hemi, labels in brain._annotation_labels.items()
            for index in picked[hemi]
        }

    def _labels_changed(self, event) -> None:
        # Selected vertices are not shared, as they differ between subjects.
        if event.source.traces_mode == "label":
            self._changed(event.source, "labels", self._picked_labels(event.source))

    def _select_labels(self, brain, names: set[str]) -> None:
        """Select these labels of the atlas of a brain and no others."""
        from mne.viz.ui_events import VertexSelect, publish

        if getattr(brain, "traces_mode", None) != "label":
            return
        # Selecting a selected label again deselects it.
        different = self._picked_labels(brain) ^ names
        for hemi, labels in brain._annotation_labels.items():
            for label in labels:
                if label.name in different and len(label.vertices):
                    vertex = label.vertices[0]
                    # Small labels can have no sources in some of the brains.
                    with suppress(ValueError):
                        publish(brain, VertexSelect(hemi=hemi, vertex_id=vertex))

    def _changed(self, source, name: str, value) -> None:
        """Apply a change made in one brain to the others."""
        if self._applying or not any(source is brain for brain in self.brains):
            return
        changes = self._changes.setdefault(self._node, {})
        if name == "annotation":
            # Another atlas has other labels.
            changes.pop("labels", None)
        # The last change comes last, so labels follow their atlas.
        changes.pop(name, None)
        changes[name] = value
        for brain in self.brains:
            if brain is not source:
                self._apply(brain, name, value)

    def _apply(self, brain, name: str, value) -> None:
        from mne.viz.ui_events import PlaybackSpeed, publish

        if not _is_open(brain):
            return
        applying, self._applying = self._applying, True
        try:
            if name == "time":
                times = brain._times
                # Brains of a single time have no controls for it.
                if times is not None and len(times) > 1:
                    brain.set_time(min(max(value, times[0]), times[-1]))
            elif name == "speed":
                publish(brain, PlaybackSpeed(speed=value))
            elif name == "limits":
                self._set_limits(brain, value)
            elif name == "labels":
                self._select_labels(brain, value)
            elif brain.widgets.get(name) is not None:
                brain.widgets[name].set_value(value)
        finally:
            self._applying = applying

    # Scale ############################################################################
    @staticmethod
    def _set_limits(brain, limits: dict[str, float]) -> None:
        from mne.viz.ui_events import disable_ui_events

        # The controls only reach the largest value of their own brain.
        highest = limits["fmax"] * brain.data["fscale"]
        with disable_ui_events(brain):
            for key in _LIMITS:
                for name in (key, f"entry_{key}"):
                    widget = brain.widgets.get(name)
                    if widget is not None and widget._widget.maximum() < highest:
                        widget.set_range([0, highest])
        brain.update_lut(**limits)

    def share_scale(self) -> None:
        """Give all brains the largest color limits of them."""
        self.restore_scale()
        own = [{key: brain.data[key] for key in _LIMITS} for brain in self.brains]
        if len(own) < 2:
            return
        self._own_limits = list(zip(self.brains, own, strict=True))
        largest = {key: max(limits[key] for limits in own) for key in _LIMITS}
        for brain in self.brains:
            self._apply(brain, "limits", largest)

    def restore_scale(self) -> None:
        """Undo ``share_scale``."""
        own, self._own_limits = self._own_limits, []
        for brain, limits in own:
            changed = self._changes.get(self._node, {}).get("limits")
            self._apply(brain, "limits", changed or limits)
