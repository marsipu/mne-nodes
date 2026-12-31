from collections import Counter
from functools import partial
from typing import Any

from qtpy.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.controller import Controller
from mne_nodes.backend.exception_handling import ExceptionTuple
from mne_nodes.backend.freesurfer import read_freesurfer_labels
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import raise_user_attention
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.busy_overlay import BusyOverlay
from mne_nodes.gui.widgets.list_widgets import CheckList, EditList
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog

from .param import Param, icon_button, show_preview, value_preview
from .utils import convert_list_to_string


def _import_label_picker():
    """Import the 3D visualization of MNE-Python, which takes seconds at first."""
    from . import label_picker  # noqa: F401


class LabelDialog(SimpleDialog):
    """Select labels of a parcellation or of single label files.

    ``selected`` holds the selected labels of all parcellations. The lists and
    the brain window only show it, see ``_show_selected``.
    """

    def __init__(self, paramw):
        self.main_widget = QWidget()
        super().__init__(
            self.main_widget, parent=paramw, window_title="Label Picker", modal=False
        )
        self.paramw = paramw
        self.ct = paramw.data
        self.picker = None
        self._opening = False
        self.subject = None
        # Labels of the subject by parcellation, see read_freesurfer_labels
        self.labels = {}
        self.selected = list(dict.fromkeys(paramw.value or []))
        # Labels of the current parcellation matching the filter
        self.available = []
        self._init_layout()
        self.busy_overlay = BusyOverlay(self.main_widget, "Opening the 3D brain...")
        self._subject_changed()

    def _init_layout(self):
        self.subject_cmbx = QComboBox()
        self.subject_cmbx.addItems(self.ct.get_datatype_items("subject"))
        self.subject_cmbx.activated.connect(self._subject_changed)
        self.parcellation_cmbx = QComboBox()
        self.parcellation_cmbx.setToolTip(
            "Labels selected in other parcellations stay selected."
        )
        self.parcellation_cmbx.currentIndexChanged.connect(self._parcellation_changed)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter labels")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._update_available)
        self.surface_cmbx = QComboBox()
        self.surface_cmbx.addItems(["inflated", "pial", "white"])
        self.surface_cmbx.setToolTip("The brain surface shown in the 3D window.")
        self.surface_cmbx.activated.connect(self._surface_changed)
        self.pick_bt = QPushButton(icon("brain"), "Pick in 3D brain")
        self.pick_bt.setEnabled(False)
        self.pick_bt.clicked.connect(self._open_picker)

        self.available_list = CheckList(
            self.available,
            self.selected,
            ui_button_pos="bottom",
            title="Labels",
            keep_hidden=True,
        )
        self.available_list.checkedChanged.connect(self._show_selected)
        self.selected_list = EditList(
            self.selected,
            ui_button_pos="bottom",
            extended_selection=True,
            title="Selected",
            clear_button=True,
        )
        self.selected_list.dataChanged.connect(self._show_selected)

        layout = QVBoxLayout(self.main_widget)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        form.addRow("Subject", self.subject_cmbx)
        form.addRow("Parcellation", self.parcellation_cmbx)
        layout.addLayout(form)
        lists = QGridLayout()
        lists.addWidget(self.filter, 0, 0)
        brain_layout = QHBoxLayout()
        brain_layout.addWidget(QLabel("Surface"))
        brain_layout.addWidget(self.surface_cmbx)
        brain_layout.addWidget(self.pick_bt)
        brain_layout.addStretch()
        lists.addLayout(brain_layout, 0, 1)
        lists.addWidget(self.available_list, 1, 0)
        lists.addWidget(self.selected_list, 1, 1)
        lists.setColumnStretch(0, 1)
        lists.setColumnStretch(1, 1)
        layout.addLayout(lists)

    def _subject_changed(self):
        """Read the labels of the chosen subject in a worker."""
        subject = self.subject_cmbx.currentText()
        self._task = BackgroundTask(
            self,
            read_freesurfer_labels,
            title="Reading labels",
            subject=subject,
            subjects_dir=self.ct.subjects_dir,
        )
        self._task.finished.connect(partial(self._labels_loaded, subject))

    def _labels_loaded(self, subject, labels):
        if subject != self.subject_cmbx.currentText():
            # Another subject was chosen while reading.
            return
        if isinstance(labels, ExceptionTuple):
            ErrorDialog(labels, self, "Could not read the labels").open()
            return
        previous = self.parcellation_cmbx.currentData()
        self.subject = subject
        self.labels = {name: lbs for name, lbs in labels.items() if lbs}
        if previous not in self.labels:
            # Start where most of the selected labels are.
            selected = set(self.selected)
            counts = Counter(
                {
                    name: len(selected.intersection(label.name for label in lbs))
                    for name, lbs in self.labels.items()
                }
            )
            default = "aparc" if "aparc" in self.labels else None
            previous = max(counts, key=lambda n: (counts[n], n == default), default="")
        self.parcellation_cmbx.blockSignals(True)
        self.parcellation_cmbx.clear()
        for name in sorted(self.labels, key=lambda name: name == "Other"):
            text = "Single label files" if name == "Other" else name
            self.parcellation_cmbx.addItem(text, name)
        self.parcellation_cmbx.setCurrentIndex(
            self.parcellation_cmbx.findData(previous)
        )
        self.parcellation_cmbx.blockSignals(False)
        self.pick_bt.setEnabled(bool(self.labels))
        self._update_available()
        if self._picker_open():
            # The brain of another subject
            self.picker.close()
            self._open_picker()

    def _current_labels(self):
        return self.labels.get(self.parcellation_cmbx.currentData(), [])

    def _picker_open(self):
        return self.picker is not None and not self.picker.isclosed()

    def _parcellation_changed(self):
        self._update_available()
        if self._picker_open():
            self._show_labels()

    def _show_labels(self):
        """Show the parcellation and its selected labels in the brain."""
        self.picker.set_labels(
            self.parcellation_cmbx.currentText(), self._current_labels()
        )
        self.picker.show_selected(self.selected)

    def _update_available(self):
        """List the labels of the parcellation which match the filter."""
        text = self.filter.text().strip().lower()
        names = dict.fromkeys(label.name for label in self._current_labels())
        self.available[:] = [name for name in names if text in name.lower()]
        self.available_list.content_changed()

    def _show_selected(self, *_args):
        """Show the selected labels in both lists and the brain."""
        self.available_list.content_changed()
        self.selected_list.content_changed()
        if self._picker_open():
            self.picker.show_selected(self.selected)

    def _toggle_label(self, name):
        """Select or deselect a label clicked in the brain."""
        if name in self.selected:
            self.selected.remove(name)
        else:
            self.selected.append(name)
        self._show_selected()

    def _surface_changed(self):
        if self._picker_open() and self._surface_exists():
            self.picker.show_surface(self.surface_cmbx.currentText())
            self._show_labels()

    def _surface_exists(self):
        """Whether the subject has the chosen surface, else tell the user."""
        surface = self.surface_cmbx.currentText()
        surf_dir = self.ct.subjects_dir / self.subject / "surf"
        files = [f"{hemi}.{surface}" for hemi in ("lh", "rh")]
        missing = [name for name in files if not (surf_dir / name).is_file()]
        if missing:
            raise_user_attention(
                f"The surface files {', '.join(missing)} are missing in {surf_dir}.",
                parent=self,
            )
        return not missing

    def _open_picker(self):
        """Open the brain window, or show it if it is already open."""
        if self._picker_open():
            self.picker.show_window()
            return
        if self._opening or not self._surface_exists():
            return
        self._opening = True
        self.busy_overlay.start()
        self._picker_task = BackgroundTask(
            self, _import_label_picker, title="Opening the 3D brain"
        )
        self._picker_task.finished.connect(self._create_picker)

    def _create_picker(self, result):
        """Create the brain window, which is only possible in the GUI thread."""
        try:
            if isinstance(result, ExceptionTuple):
                ErrorDialog(result, self, "Could not open the 3D brain").open()
                return
            from .label_picker import LabelPicker

            self.picker = LabelPicker(
                self.subject,
                self.ct.subjects_dir,
                self.surface_cmbx.currentText(),
                self._toggle_label,
            )
            self._show_labels()
        finally:
            self._opening = False
            self.busy_overlay.stop()

    def done(self, result):
        """Apply the selected labels, however the dialog is closed."""
        if self._picker_open():
            self.picker.close()
        labels = list(dict.fromkeys(name for name in self.selected if name))
        if labels != self.paramw.value:
            self.paramw.set_param(labels)
        super().done(result)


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
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        if not self.data.get_datatype_items("subject"):
            raise_user_attention(
                "There are no FreeSurfer subjects to choose labels from. Add them "
                "with BIDS > FreeSurfer and coregistration.",
                parent=self,
            )
            return
        self.restore_value()
        self._dialog = LabelDialog(self)
        self._dialog.finished.connect(self._dialog_closed)
        # Not modal, so that labels can be picked in the brain windows.
        self._dialog.show()

    def _dialog_closed(self):
        self._dialog = None

    def hideEvent(self, event):
        """Close the dialog with the node or window containing this widget."""
        if self._dialog is not None and not event.spontaneous():
            self._dialog.close()
        super().hideEvent(event)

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
