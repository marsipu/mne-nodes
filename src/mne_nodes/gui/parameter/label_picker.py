"""Pick labels by clicking on them in a 3D brain."""

import mne
import numpy as np


class LabelPicker(mne.viz.Brain):
    def __init__(
        self, paramdlg, parcellation, surface, selected, list_changed_slot, title
    ):
        super().__init__(
            paramdlg._fsmri.name,
            surf=surface,
            title=title,
            subjects_dir=paramdlg.ct.subjects_dir,
            background=(0, 0, 0),
        )
        self._renderer.plotter.show()
        self.paramdlg = paramdlg
        self.paramw = paramdlg.paramw

        self.parcellation = parcellation
        self.selected = selected
        self.list_changed_slot = list_changed_slot

        self._shown_labels = []

        self.add_text(0, 0.9, "", color="w", font_size=14, name="title")

        self._set_annotations(parcellation)
        self._init_picking()

        for label_name in selected:
            hemi = label_name[-2:]
            self._add_label_name(label_name, hemi)

    def _set_annotations(self, parcellation):
        fsmri = self.paramdlg._fsmri
        self.parcellation = parcellation
        self.clear_glyphs()
        self.remove_labels()
        self.remove_annotations()
        labels = fsmri.get_labels(parcellation=parcellation)
        if parcellation == "Other":
            for label in labels:
                self.add_label(label, borders=True, color="k", alpha=0.75)
        else:
            self.add_annotation(
                parcellation, borders=True, color="k", alpha=0.75, remove_existing=True
            )

        for hemi in self._hemis:
            hemi_labels = [lb for lb in labels if lb.hemi == hemi]
            self._vertex_to_label_id[hemi] = np.full(self.geo[hemi].coords.shape[0], -1)
            self._annotation_labels[hemi] = hemi_labels
            for idx, hemi_label in enumerate(hemi_labels):
                self._vertex_to_label_id[hemi][hemi_label.vertices] = idx

        self._actors["text"]["title"].SetInput(
            f"Subject={self.paramdlg._fsmri.name}, Parcellation={parcellation}\n"
            f"Select labels by clicking on them"
        )

    def _init_picking(self):
        from vtkmodules.vtkCommonCore import vtkCommand
        from vtkmodules.vtkRenderingCore import vtkCellPicker

        self._mouse_no_mvt = -1
        add_obs = self._renderer.plotter.iren.add_observer
        add_obs(vtkCommand.RenderEvent, self._on_mouse_move)
        add_obs(vtkCommand.LeftButtonPressEvent, self._on_button_press)
        add_obs(vtkCommand.EndInteractionEvent, self._on_button_release)
        self._renderer.plotter.picker = vtkCellPicker()
        self._renderer.plotter.picker.AddObserver(
            vtkCommand.EndPickEvent, self._label_picked
        )

    def _label_picked(self, vtk_picker, _):
        cell_id = vtk_picker.GetCellId()
        mesh = vtk_picker.GetDataSet()
        if mesh is not None:
            hemi = mesh._hemi
            if mesh is None or cell_id == -1 or not self._mouse_no_mvt:
                return
            pos = np.array(vtk_picker.GetPickPosition())
            vtk_cell = mesh.GetCell(cell_id)
            cell = [
                vtk_cell.GetPointId(point_id)
                for point_id in range(vtk_cell.GetNumberOfPoints())
            ]
            vertices = mesh.points[cell]
            idx = np.argmin(abs(vertices - pos), axis=0)
            vertex_id = cell[idx[0]]

            label_id = self._vertex_to_label_id[hemi][vertex_id]
            label = self._annotation_labels[hemi][label_id]

            if label.name in self.selected:
                self._remove_label_name(label.name, hemi)
                self.selected.remove(label.name)
            else:
                self._add_label_name(label.name, hemi, label)
                self.selected.append(label.name)
            self.list_changed_slot()
            self.paramdlg.update_selected_display()

            if "label" in self._actors["text"]:
                self.remove_text("label")
            if label.color is not None:
                color = label.color[:3]
                opacity = label.color[-1]
            else:
                color = "w"
                opacity = 1
            self.add_text(
                0,
                0.05,
                label.name,
                color=color,
                opacity=opacity,
                font_size=12,
                name="label",
            )

    def _add_label_name(self, label_name, hemi, label=None):
        if label is None:
            for lb in self._annotation_labels[hemi]:
                if lb.name == label_name:
                    label = lb
                    break
        if label is not None:
            self.add_label(label, borders=False)
            self._shown_labels.append(label_name)

    def _remove_label_name(self, label_name, hemi):
        self._layered_meshes[hemi].remove_overlay(label_name)
        self._shown_labels.remove(label_name)
        self._renderer._update()

    def isclosed(self):
        if self.plotter is None:
            self._closed = True
        return self._closed

    def close(self):
        if self.plotter is not None:
            super().close()
        self._closed = True
