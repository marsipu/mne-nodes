"""Widget selecting recordings by hand, by BIDS entities or by file name."""

import re

from qtpy.QtCore import Signal
from qtpy.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.recording_selection import (
    SELECTION_MODES,
    RecordingSelection,
    entity_values,
)
from mne_nodes.gui.gui_theme import set_style_property
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.tree_widgets import RecordingTreeWidget


class RecordingSelectionWidget(QWidget):
    """Select recordings by hand, by BIDS entities or by a regular expression.

    Parameters
    ----------
    recordings : list of BIDSPath
        The recordings to select from.
    selection : dict
        The stored form of a ``RecordingSelection``, which is edited in place.
    parent : QWidget | None
        The parent widget.
    expand : bool
        Let recording lists fill available space instead of limiting their height.
    """

    selectionChanged = Signal(dict)

    def __init__(self, recordings, selection, parent=None, *, expand: bool = False):
        super().__init__(parent)
        self.expand = expand
        self.recordings = recordings
        self.selection = selection
        self.selection.setdefault("mode", "entities")
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        layout.addLayout(form)
        self.mode_cmbx = QComboBox()
        for mode, text in SELECTION_MODES.items():
            self.mode_cmbx.addItem(text, mode)
        self.mode_cmbx.setToolTip(
            "Check recordings by hand, or select them by BIDS entities or a "
            "regular expression, which also apply to recordings added later."
        )
        form.addRow("Select by", self.mode_cmbx)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages)
        self.pages.addWidget(self._recordings_page())
        self.pages.addWidget(self._entities_page())
        self.pages.addWidget(self._regex_page())

        self.count_label = QLabel()
        layout.addWidget(self.count_label)
        # The recordings matching a rule, grouped like the checked ones
        self.match_list = RecordingTreeWidget(self.recordings)
        if not self.expand:
            self.match_list.setMaximumHeight(180)
        layout.addWidget(self.match_list)

        self.mode_cmbx.setCurrentIndex([*SELECTION_MODES].index(selection["mode"]))
        self.mode_cmbx.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()

    def _recordings_page(self):
        checked = self.selection.setdefault("recordings", [])
        self.recording_list = RecordingTreeWidget(self.recordings, checked)
        if not self.expand:
            self.recording_list.setMaximumHeight(220)
        self.recording_list.checkedChanged.connect(self._update)
        return self.recording_list

    def _entities_page(self):
        entities = self.selection.setdefault("entities", {})
        # Also entities with one value, which keep out recordings added later.
        self.values = entity_values(self.recordings)
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        if not self.values:
            form.addRow(QLabel("The recordings have no BIDS entities."))
        self.entity_cmbx = QComboBox()
        for entity in self.values:
            self.entity_cmbx.addItem(entity, entity)
        self.entity_cmbx.currentIndexChanged.connect(self._show_entity)
        self.value_list = CheckList(ui_buttons=False)
        self.value_list.setToolTip(
            "Only recordings with the checked values are selected. Entities "
            "without checked values do not restrict the selection."
        )
        self.value_list.setMaximumHeight(140)
        self.value_list.checkedChanged.connect(self._update)
        if self.values:
            form.addRow("Entity", self.entity_cmbx)
            form.addRow("Values", self.value_list)
            entity = self.entity_cmbx.currentData()
            self.value_list.replace_data(self.values[entity])
            self.value_list.replace_checked(entities.setdefault(entity, []))
        return page

    def _regex_page(self):
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        self.regex_edit = QLineEdit(self.selection.setdefault("regex", ""))
        self.regex_edit.setPlaceholderText("e.g. task-auditory_run-0[12]")
        self.regex_edit.setToolTip(
            "A regular expression, which is searched in the file names."
        )
        self.regex_edit.textChanged.connect(self._regex_changed)
        form.addRow("File name", self.regex_edit)
        return page

    def _mode_changed(self, *_args):
        mode = self.mode_cmbx.currentData()
        self.selection["mode"] = mode
        index = self.mode_cmbx.currentIndex()
        self.pages.setCurrentIndex(index)
        # Only the shown page takes space.
        for page_index in range(self.pages.count()):
            policy = (
                QSizePolicy.Policy.Preferred
                if page_index == index
                else QSizePolicy.Policy.Ignored
            )
            self.pages.widget(page_index).setSizePolicy(policy, policy)
        self.pages.adjustSize()
        # Recordings checked by hand are shown in their own list.
        self.match_list.setVisible(mode != "recordings")
        if self.expand:
            self._layout.setStretchFactor(self.pages, int(mode == "recordings"))
            self._layout.setStretchFactor(self.match_list, int(mode != "recordings"))
        self._update()

    def _show_entity(self, *_args):
        """Show the values of the chosen entity."""
        entity = self.entity_cmbx.currentData()
        checked = self.selection["entities"].setdefault(entity, [])
        self.value_list.replace_data(self.values[entity])
        self.value_list.replace_checked(checked)
        self._update()

    def _regex_changed(self, text):
        self.selection["regex"] = text
        self._update()

    def _update(self, *_args):
        """Show the matching recordings and announce the changed selection."""
        # The entity names show how many values restrict the selection.
        for index in range(self.entity_cmbx.count()):
            entity = self.entity_cmbx.itemData(index)
            count = len(self.selection["entities"].get(entity) or [])
            text = f"{entity} ({count} selected)" if count else entity
            self.entity_cmbx.setItemText(index, text)
        try:
            matching = RecordingSelection.from_dict(self.selection).filter(
                self.recordings
            )
        except re.error as error:
            set_style_property(self.regex_edit, "invalid", True)
            self.count_label.setText(f"Invalid regular expression: {error}")
            return
        set_style_property(self.regex_edit, "invalid", False)
        # Recordings checked by hand are not listed again.
        if self.selection["mode"] != "recordings":
            self.match_list.replace_data(matching)
        text = f"{len(matching)} of {len(self.recordings)} recordings selected"
        if self.selection["mode"] == "entities" and not any(
            self.selection["entities"].values()
        ):
            text += ", all since no values are checked"
        self.count_label.setText(text)
        self.selectionChanged.emit(self.selection)
