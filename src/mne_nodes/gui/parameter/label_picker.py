"""Pick labels by clicking on them in a 3D brain."""

import mne
import numpy as np


class LabelPicker(mne.viz.Brain):
    """Show the labels of a subject on the brain and report clicks on them.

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
        self.add_text(0, 0.9, "", color="w", font_size=14, name="title")
        self._init_picking()

    def set_labels(self, title, labels):
        """Show the borders of *labels*, none of them selected."""
        self.remove_labels()
        self._shown.clear()
        self._pickable = {label.name: label for label in labels}
        for hemi in self._hemis:
            # A click picks the smallest of overlapping labels.
            hemi_labels = sorted(
                (label for label in labels if label.hemi == hemi),
                key=lambda label: len(label.vertices),
                reverse=True,
            )
            self._vertex_to_label_id[hemi] = np.full(len(self.geo[hemi].coords), -1)
            self._annotation_labels[hemi] = hemi_labels
            for idx, label in enumerate(hemi_labels):
                self._vertex_to_label_id[hemi][label.vertices] = idx
            self._add_borders(hemi, hemi_labels)
        self._actors["text"]["title"].SetInput(
            f"Subject={self.subject}, {title}\nClick on labels to select them"
        )
        self._renderer._update()

    def _add_borders(self, hemi, labels):
        """Draw all borders as one overlay, since each overlay slows down others."""
        faces = self.geo[hemi].faces
        is_border = np.zeros(len(self.geo[hemi].coords), dtype=bool)
        for label in labels:
            inside = np.zeros(len(is_border), dtype=bool)
            inside[label.vertices] = True
            corners = inside[faces].sum(axis=1)
            is_border[faces[(corners > 0) & (corners < 3)]] = True
        vertices = np.flatnonzero(is_border)
        if len(vertices):
            borders = mne.Label(vertices, hemi=hemi, name=f"borders-{hemi}")
            self.add_label(borders, color="k", alpha=0.75)

    def show_selected(self, names):
        """Fill the labels in *names* and no others."""
        names = self._pickable.keys() & set(names)
        # Private before MNE 1.13
        meshes = getattr(self, "layered_meshes", None) or self._layered_meshes
        for name in self._shown - names:
            meshes[self._pickable[name].hemi].remove_overlay(name)
        for name in names - self._shown:
            self.add_label(self._pickable[name], borders=False)
        self._shown = names
        self._renderer._update()

    def _init_picking(self):
        from vtkmodules.vtkCommonCore import vtkCommand
        from vtkmodules.vtkRenderingCore import vtkCellPicker

        self._label_picker = vtkCellPicker()
        self._press_position = None
        add_obs = self._renderer.plotter.iren.add_observer
        add_obs(vtkCommand.LeftButtonPressEvent, self._mouse_pressed)
        add_obs(vtkCommand.EndInteractionEvent, self._mouse_released)

    def _mouse_pressed(self, interactor, _event):
        self._press_position = interactor.GetEventPosition()

    def _mouse_released(self, interactor, _event):
        """Pick a label by a click, but not by rotating the brain."""
        position = interactor.GetEventPosition()
        if position != self._press_position:
            return
        renderer = self.plotter.iren.interactor.FindPokedRenderer(*position)
        if self._label_picker.Pick(*position, 0, renderer):
            self._pick_label(np.array(self._label_picker.GetPickPosition()))

    def _pick_label(self, position):
        """Report the label at a position on the surface and show its name."""
        distances = {
            hemi: np.linalg.norm(self.geo[hemi].coords - position, axis=1)
            for hemi in self._hemis
        }
        hemi = min(distances, key=lambda name: distances[name].min())
        label_id = self._vertex_to_label_id[hemi][distances[hemi].argmin()]
        if label_id == -1:
            return
        label = self._annotation_labels[hemi][label_id]
        self.clicked(label.name)

        if "label" in self._actors["text"]:
            self.remove_text("label")
        self.add_text(0, 0.05, label.name, color="w", font_size=12, name="label")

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
