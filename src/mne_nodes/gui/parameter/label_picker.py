"""Pick labels by clicking on them in a 3D brain."""

import mne
import numpy as np
from mne.viz.ui_events import subscribe


class LabelPicker(mne.viz.Brain):
    """Show the labels of a subject on the brain and report clicks on them.

    The labels are an annotation of the brain, which shows their names under the
    mouse. Clicks are the same ``vertex_select`` events as in brains with data.

    Parameters
    ----------
    subject : str
        The FreeSurfer subject.
    subjects_dir : Path
        The FreeSurfer subjects directory.
    surface : str
        The surface to show, e.g. "inflated".
    clicked : callable
        Called with the name of a clicked label.
    """

    def __init__(self, subject, subjects_dir, surface, clicked):
        super().__init__(
            subject,
            surf=surface,
            title="Pick labels",
            subjects_dir=subjects_dir,
            background=(0, 0, 0),
        )
        self._renderer.plotter.show()
        self.subject = subject
        self.clicked = clicked
        # Labels which can be picked and those shown as selected, by name
        self._pickable = {}
        self._shown = set()
        self.add_text(0, 0.9, "", name="title")
        self._init_picking()

    def _init_picking(self):
        """Publish clicks as events. MNE only does this for brains with data."""
        self.show_traces = True
        self._picked_points = {}
        self.act_data_smooth = {hemi: (True, None) for hemi in self._hemis}
        self._mouse_no_mvt = -1
        self._renderer._update_picking_callback(
            self._on_mouse_move,
            self._on_button_press,
            self._on_button_release,
            self._on_pick,
        )
        subscribe(self, "vertex_select", self._vertex_selected)

    def _vertex_selected(self, event):
        """Report the label at a vertex, the smallest of overlapping ones."""
        labels = [
            label
            for label in self._pickable.values()
            if label.hemi == event.hemi and event.vertex_id in label.vertices
        ]
        if labels:
            self.clicked(min(labels, key=lambda label: len(label.vertices)).name)

    def set_labels(self, title, labels):
        """Show the borders of *labels*, none of them selected."""
        self.show_selected(())
        self._pickable = {label.name: label for label in labels}
        # The last of overlapping labels is on top.
        shown = sorted(labels, key=lambda label: len(label.vertices), reverse=True)
        shown = [self._annotation_label(label) for label in shown]
        shown += [self._remaining_vertices(hemi, labels) for hemi in self._hemis]
        self.add_annotation(
            [label for label in shown if len(label.vertices)], color="k", alpha=0.75
        )
        self.remove_text("title")
        text = f"Subject={self.subject}, {title}\nClick on labels to select them"
        self.add_text(0, 0.9, text, color="w", font_size=14, name="title")

    def _annotation_label(self, label):
        """Return a copy with a color, as annotations need one and change labels."""
        return mne.Label(
            label.vertices,
            hemi=label.hemi,
            name=label.name,
            subject=self.subject,
            color=label.color or "crimson",
        )

    def _remaining_vertices(self, hemi, labels):
        """Return a label of all other vertices, which can't be picked.

        The annotation would show the name of another label there.
        """
        used = [label.vertices for label in labels if label.hemi == hemi]
        vertices = np.arange(len(self.geo[hemi].coords))
        if used:
            vertices = np.setdiff1d(vertices, np.concatenate(used))
        return mne.Label(
            vertices, hemi=hemi, name="No label", subject=self.subject, color="black"
        )

    def show_selected(self, names):
        """Fill the labels in *names* and no others."""
        names = self._pickable.keys() & set(names)
        if self._shown - names:
            self.remove_labels()
            self._shown = set()
        for name in names - self._shown:
            self.add_label(self._pickable[name], borders=False)
        self._shown = names

    def show_surface(self, surface):
        """Show another surface. The labels need to be set again."""
        # MNE warns that labels could be misplaced afterwards.
        self.show_selected(())
        self.set_surf(surface)

    def isclosed(self):
        """Whether the window was closed, also by the user."""
        if self.plotter is None:
            self._closed = True
        return self._closed

    def close(self):
        """Close the window, if it is still open."""
        if self.plotter is not None:
            super().close()
        self._closed = True
