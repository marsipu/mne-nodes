from copy import copy
from functools import partial
from typing import Any

from qtpy.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.controller import Controller
from mne_nodes.gui.gui_utils import center
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList, SimpleList
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog

from .param import Param, icon_button, show_preview, value_preview
from .utils import convert_list_to_string


class LabelDialog(SimpleDialog):
    def __init__(self, paramw):
        self.main_widget = QWidget()
        super().__init__(
            self.main_widget,
            parent=paramw,
            title="Choose a label!",
            window_title="Label Picker",
            modal=False,
        )
        self.paramw = paramw
        self.ct = paramw.data

        self._parc_picker = None
        self._extra_picker = None
        self._fsmri = None
        self._parcellation = None
        self._surface = None
        self._parc_labels = []
        self._selected_parc_labels = copy(paramw.value) or []
        self._extra_labels = []
        self._selected_extra_labels = copy(paramw.value) or []

        self.resize(400, 800)
        center(self)

        self._init_layout()

        self._subject_changed()
        self._surface_changed()

    def _init_layout(self):
        layout = QVBoxLayout(self.main_widget)

        layout.addWidget(QLabel("Choose a subject:"))
        self.fsmri_cmbx = QComboBox()
        self.fsmri_cmbx.addItems(self.ct.pr.all_fsmri)
        self.fsmri_cmbx.activated.connect(self._subject_changed)
        layout.addWidget(self.fsmri_cmbx)

        layout.addWidget(QLabel("Choose a parcellation:"))
        self.parcellation_cmbx = QComboBox()
        self.parcellation_cmbx.activated.connect(self._parc_changed)
        layout.addWidget(self.parcellation_cmbx)

        layout.addWidget(QLabel("Choose a surface:"))
        self.surface_cmbx = QComboBox()
        self.surface_cmbx.addItems(["inflated", "pial", "white"])
        self.surface_cmbx.activated.connect(self._surface_changed)
        layout.addWidget(self.surface_cmbx)

        self.selected_display = SimpleList(
            data=self._selected_parc_labels + self._selected_extra_labels,
            title="Selected Labels",
        )
        layout.addWidget(self.selected_display)

        self.parc_label_list = CheckList(
            data=self._parc_labels,
            checked=self._selected_parc_labels,
            ui_buttons=True,
            ui_button_pos="bottom",
            title="Parcellation Labels",
        )
        self.parc_label_list.checkedChanged.connect(
            partial(self._labels_changed, picker_name="parcellation")
        )
        layout.addWidget(self.parc_label_list)

        self.extra_label_list = CheckList(
            data=self._extra_labels,
            checked=self._selected_extra_labels,
            ui_buttons=True,
            ui_button_pos="bottom",
            title="Extra Labels",
        )
        self.extra_label_list.checkedChanged.connect(
            partial(self._labels_changed, picker_name="extra")
        )
        layout.addWidget(self.extra_label_list)

        self.choose_parc_bt = QPushButton(icon("brain"), "Choose Parcellation Labels")
        self.choose_parc_bt.clicked.connect(self._open_parc_picker)
        layout.addWidget(self.choose_parc_bt)

        self.choose_extra_bt = QPushButton(icon("checklist"), "Choose Extra Labels")
        self.choose_extra_bt.clicked.connect(self._open_extra_picker)
        layout.addWidget(self.choose_extra_bt)

    def _subject_changed(self):
        self._fsmri = None

        self.parcellation_cmbx.clear()
        self.parcellation_cmbx.addItems(self._fsmri.parcellations)

        self._extra_labels.clear()
        self._extra_labels += [lb.name for lb in self._fsmri.labels["Other"]]
        self.extra_label_list.content_changed()

        old_selected_extra = self._selected_extra_labels.copy()
        self._selected_extra_labels.clear()
        self._selected_extra_labels += [
            lb for lb in old_selected_extra if lb in self._extra_labels
        ]
        self.extra_label_list.content_changed()

        all_labels_exept_other = []
        for parc_name, labels in self._fsmri.labels.items():
            if parc_name != "Other":
                all_labels_exept_other += [lb.name for lb in labels]
        old_selected_parc = self._selected_parc_labels.copy()
        self._selected_parc_labels.clear()
        self._selected_parc_labels += [
            lb for lb in old_selected_parc if lb in all_labels_exept_other
        ]

        if self._parc_picker is not None and not self._parc_picker.isclosed():
            self._parc_picker.close()
            self._open_parc_picker()
        if self._extra_picker is not None and not self._extra_picker.isclosed():
            self._extra_picker.close()
            self._open_extra_picker()

        self._parc_changed()

    def _parc_changed(self):
        self._parc_labels.clear()

        self._parcellation = self.parcellation_cmbx.currentText()
        if self._parcellation in self._fsmri.labels:
            self._parc_labels += [
                lb.name for lb in self._fsmri.labels[self._parcellation]
            ]

        self.parc_label_list.content_changed()

        if self._parc_picker is not None and not self._parc_picker.isclosed():
            self._parc_picker._set_annotations(self._parcellation)
            for label_name in [
                lb for lb in self._selected_parc_labels if lb in self._parc_labels
            ]:
                hemi = label_name[-2:]
                self._parc_picker._add_label_name(label_name, hemi)

    def _surface_changed(self):
        self._surface = self.surface_cmbx.currentText()
        if self._parc_picker is not None and not self._parc_picker.isclosed():
            self._parc_picker.close()
            self._open_parc_picker()

    def update_selected_display(self):
        self.selected_display.replace_data(
            self._selected_parc_labels + self._selected_extra_labels
        )

    def _labels_changed(self, labels, picker_name):
        picker = (
            self._parc_picker if picker_name == "parcellation" else self._extra_picker
        )
        if picker is not None:
            shown_labels = picker._shown_labels
            for add_name in [lb for lb in labels if lb not in shown_labels]:
                hemi = add_name[-2:]
                picker._add_label_name(add_name, hemi)
            for remove_name in [lb for lb in shown_labels if lb not in labels]:
                hemi = remove_name[-2:]
                picker._remove_label_name(remove_name, hemi)
        self.update_selected_display()

    def _open_parc_picker(self):
        # Imports the 3D visualization of MNE-Python, which is slow.
        from .label_picker import LabelPicker

        self._parc_picker = LabelPicker(
            self,
            self._parcellation,
            self._surface,
            self._selected_parc_labels,
            self.parc_label_list.content_changed,
            title="Pick parcellation labels",
        )

    def _open_extra_picker(self):
        # Imports the 3D visualization of MNE-Python, which is slow.
        from .label_picker import LabelPicker

        self._extra_picker = LabelPicker(
            self,
            "Other",
            self._surface,
            self._selected_extra_labels,
            self.extra_label_list.content_changed,
            title="Pick extra labels",
        )

    def closeEvent(self, event):
        self.paramw.set_param(self._selected_parc_labels + self._selected_extra_labels)
        for picker in [self._parc_picker, self._extra_picker]:
            if picker is not None and not picker.isclosed():
                picker.close()
        self.hide()


class LabelGui(Param):
    data_type = list
    inline_none = True

    def __init__(self, value_string_length: int | None = 30, **kwargs: Any):
        super().__init__(**kwargs)
        self.value_string_length = value_string_length
        if not isinstance(self.data, Controller):
            raise TypeError(
                "LabelGui can only used with an instance of Controller passed as data."
            )
        self._dialog = None
        self.cached_value = None
        check_list_layout = QHBoxLayout()
        self.value_label = value_preview()
        check_list_layout.addWidget(self.value_label)
        self.param_widget = icon_button("brain", "Choose labels", self.show_dialog)
        check_list_layout.addWidget(self.param_widget)
        check_list_layout.addWidget(self.clear_button())
        self.init_ui(check_list_layout)

    def show_dialog(self):
        self.restore_value()
        if self._dialog is None:
            self._dialog = LabelDialog(self)
            self._dialog.open()
        else:
            self._dialog.show()

    def _set_widget_value(self, value):
        if value is not None:
            self.cached_value = value
        show_preview(
            self.value_label,
            convert_list_to_string(value, self.unit, self.value_string_length),
        )

    def _set_widget_none(self):
        show_preview(self.value_label, None)

    def _get_widget_value(self):
        if self.value is None:
            if self.cached_value:
                value = self.cached_value
            else:
                value = []
        else:
            value = self.value

        return value
