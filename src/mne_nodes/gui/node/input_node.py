from collections import Counter
from copy import deepcopy
from functools import partial

from mne_bids import get_bids_path_from_fname
from qtpy.QtCore import QEvent, Qt, Signal
from qtpy.QtGui import QColor, QIcon, QPainter, QPixmap
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.exception_handling import gui_error
from mne_nodes.backend.process_log import rough_duration
from mne_nodes.backend.selection_analysis import RunPlan, inspect_input_availability
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.colors import datatype_color, datatype_order
from mne_nodes.gui.dialogs.parameter_history_dialog import (
    ApplyParametersDialog,
    ParameterHistoryDialog,
)
from mne_nodes.gui.dialogs.run_plan_dialog import (
    OUTPUT_STATUS,
    RunPlanDialog,
    output_status_icon,
)
from mne_nodes.gui.dialogs.user_interaction import get_user_input
from mne_nodes.gui.gui_theme import set_style_property, theme_color
from mne_nodes.gui.icons import icon, icon_size
from mne_nodes.gui.node.base_node import BaseNode, invalidate_layouts
from mne_nodes.gui.widget_registry import get_widget
from mne_nodes.gui.widgets.busy_overlay import BusyOverlay
from mne_nodes.gui.widgets.misc_widgets import ChipList, CollapsibleSection
from mne_nodes.gui.widgets.recording_selection_widget import (
    RecordingSelectionWidget,
    count_groups,
)
from mne_nodes.gui.widgets.tree_widgets import CustomGroupTreeWidget, ShallowTreeWidget
from mne_nodes.logger import logger

# Method of the main window opening a dialog -> icon, text and tooltip of its button
DATASET_BUTTONS = {
    "show_dataset_folders": (
        "bids_root",
        "Folders",
        "Choose the folders of the dataset, results, settings and FreeSurfer.",
    ),
    "show_recordings": (
        "overview",
        "Recordings",
        "View, import, relabel or remove recordings.",
    ),
    "show_freesurfer": (
        "freesurfer",
        "FreeSurfer",
        "Manage reconstructions, template brains and head-to-MRI transformations.",
    ),
    "show_conditions": (
        "conditions",
        "Conditions",
        "Define event IDs and conditions in condition sets.",
    ),
}


def color_dot(color: str | QColor, size: int = 10) -> QIcon:
    """Return an icon of a filled circle, e.g. for the color of a datatype."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return QIcon(pixmap)


class InputWidget(QWidget):
    """Dataset selection and pipeline run controls, exclusive to the input node."""

    runRequested = Signal()
    runAllRequested = Signal()

    def __init__(self, ct, **kwargs):
        super().__init__(**kwargs)
        self.ct = ct
        # Its input node, None if it is shown on its own
        self.node: InputNode | None = None
        self.recordings: list[str] = []
        self.selected_inputs = self.ct.get("selected_inputs")
        layout = QVBoxLayout()
        self.setLayout(layout)
        self.setMinimumWidth(400)

        # The entries of the BIDS menu for this dataset
        hbox = QHBoxLayout()
        hbox.setSpacing(2)
        layout.addLayout(hbox)
        self.dataset_buttons = {}
        for method, (icon_name, text, tooltip) in DATASET_BUTTONS.items():
            button = QToolButton()
            button.setIcon(icon(icon_name))
            button.setText(text)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setToolTip(tooltip)
            button.clicked.connect(partial(self._open_dialog, method))
            hbox.addWidget(button)
            self.dataset_buttons[method] = button
        hbox.addStretch()

        self.missing_label = QLabel(
            "The dataset was not found on this device. Choose it with Folders above."
        )
        self.missing_label.setWordWrap(True)
        self.missing_label.hide()
        layout.addWidget(self.missing_label)

        # Datatype Tab Widget
        self.tab_widget = QTabWidget()
        selection = CollapsibleSection("Selection", self.tab_widget)
        layout.addWidget(selection)
        self.busy_overlay = BusyOverlay(self.tab_widget, "Checking the selection...")
        # Group Widget
        self.group_widget = QWidget()
        self.group_tree = None
        # The conditions of the group nodes, see mark_without_conditions
        self._group_conditions = []
        self.group_layout = QVBoxLayout(self.group_widget)
        self.group_cmbx = QComboBox()
        self.group_cmbx.addItems(self.ct.scopes)
        self.group_cmbx.currentTextChanged.connect(self.cmbx_changed)
        self.group_layout.addWidget(self.group_cmbx)
        self.group_label = QLabel()
        self.clear_groups_button = QToolButton()
        self.clear_groups_button.setIcon(icon("clear"))
        self.clear_groups_button.setText("Clear all")
        self.clear_groups_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.clear_groups_button.setToolTip("Uncheck the groups of all kinds")
        self.clear_groups_button.clicked.connect(self._clear_groups)
        group_row = QHBoxLayout()
        group_row.addWidget(self.group_label)
        group_row.addWidget(self.clear_groups_button)
        group_row.addStretch()
        self.group_layout.addLayout(group_row)
        # The selected groups of all scopes, as the tree shows only one
        self.group_chips = ChipList()
        self.group_chips.removeRequested.connect(self._remove_group)
        self.group_layout.addWidget(self.group_chips)
        # The number of recordings by the value of each entity
        self._group_sizes: dict[str, Counter] = {}

        run_box = QGroupBox("Run pipeline")
        run_layout = QVBoxLayout(run_box)
        options_widget = QWidget()
        options_layout = QVBoxLayout(options_widget)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options = CollapsibleSection("Options", options_widget)
        run_layout.addWidget(options)
        # The parts that can be hidden, by the names saved with the pipeline
        self.sections = {"selection": selection, "options": options}
        self.set_closed_sections([])
        self.allow_mixed_checkbox = QCheckBox("Allow mixed parameters")
        self.allow_mixed_checkbox.setChecked(self.ct.get("allow_mixed_parameters"))
        self.allow_mixed_checkbox.setToolTip(
            "Off by default: enforce current parameters. Switching enforcement on "
            "selects all recordings needing a rerun, without starting processing. "
            "Enable explicitly to reuse saved results with different parameters. "
            "Apply lets you choose which recordings to update."
        )
        self.allow_mixed_checkbox.toggled.connect(self._parameter_policy_changed)
        options_layout.addWidget(self.allow_mixed_checkbox)
        self.policy_label = QLabel()
        self.policy_label.setWordWrap(True)
        options_layout.addWidget(self.policy_label)
        actions = QHBoxLayout()
        options_layout.addLayout(actions)
        self.history_button = QPushButton("Conflicts")
        self.history_button.setIcon(icon("conflicts"))
        self.history_button.setToolTip(
            "Show conflicting saved parameters and affected nodes for selected inputs."
        )
        self.history_button.clicked.connect(self.show_parameter_history)
        actions.addWidget(self.history_button)
        self.apply_button = QPushButton("Apply...")
        self.apply_button.setIcon(icon("apply"))
        self.apply_button.setToolTip(
            "Choose recordings and apply current parameters by rerunning affected steps."
        )
        self.apply_button.clicked.connect(self.show_apply_parameters)
        actions.addWidget(self.apply_button)
        actions.addStretch()
        self.run_summary = QWidget()
        self.run_summary.setToolTip(
            "Planned saved outputs based on parameter and upstream history, "
            "per recording or group. "
            "Each condition or hemisphere collection counts as one output."
        )
        summary_layout = QHBoxLayout(self.run_summary)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        # Keep each symbol close to its count, so the line fits narrow nodes.
        summary_layout.setSpacing(2)
        self.status_labels = {}
        self.status_symbols = {}
        for index, status in enumerate(OUTPUT_STATUS):
            if index:
                summary_layout.addSpacing(6)
            # The symbol and count of a status share their tooltip.
            for label in (symbol := QLabel(), count := QLabel()):
                label.setToolTip(f"Saved outputs {OUTPUT_STATUS[status][1]}")
                summary_layout.addWidget(label)
            self.status_symbols[status] = symbol
            self.status_labels[status] = count
        summary_layout.addStretch()
        summary_layout.addSpacing(6)
        self.details_button = QToolButton()
        self.details_button.setText("Details")
        self.details_button.setIcon(icon("details"))
        self.details_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.details_button.setToolTip(
            "List the saved outputs of each recording that are new, updated or skipped."
        )
        self.details_button.clicked.connect(self.show_run_details)
        summary_layout.addWidget(self.details_button)
        self._plan = RunPlan()
        run_layout.addWidget(self.run_summary)
        self.run_button = QPushButton("Run")
        self.run_button.setProperty("primary", True)
        self.run_button.setIcon(icon("run", color=theme_color("accent_text")))
        self.run_button.setToolTip(
            "Create missing derivatives and update changed results for selected "
            "inputs. Reuse unchanged saved results."
        )
        self.run_button.clicked.connect(self.runRequested.emit)
        run_row = QHBoxLayout()
        self.selected_label = QLabel()
        self.selected_label.setToolTip(
            "The recordings of all tabs and groups, and the time the run is expected "
            "to take, if all of its nodes were measured on this device before."
        )
        run_row.addWidget(self.selected_label)
        run_row.addStretch()
        run_row.addWidget(self.run_button)
        self.run_all_button = QPushButton("Run all")
        self.run_all_button.setIcon(icon("run_all"))
        self.run_all_button.setToolTip(
            "Run the pipeline for all datasets at once. Recordings of all datasets are "
            "processed in parallel, then the nodes using the datasets together."
        )
        self.run_all_button.clicked.connect(self.runAllRequested.emit)
        self.run_all_button.hide()
        run_row.addWidget(self.run_all_button)
        run_layout.addLayout(run_row)
        layout.addWidget(run_box)

        self.apply_font()
        self.update_widgets()

    def apply_font(self) -> None:
        """Size the icons to a changed application font."""
        for button in self.dataset_buttons.values():
            button.setIconSize(icon_size(1.3))
        self.group_chips.arrange()
        for status, symbol in self.status_symbols.items():
            symbol.setPixmap(output_status_icon(status).pixmap(icon_size()))

    def event(self, event: QEvent) -> bool:
        """Keep the height the contents need, e.g. for selected groups."""
        result = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:
            self._fit_height()
        return result

    def _fit_height(self) -> None:
        if self.graphicsProxyWidget() is None:
            # Its node takes over the preferred size.
            return
        height = self.sizeHint().height()
        if height != self.height():
            self.resize(self.width(), height)

    @property
    def closed_sections(self) -> list[str]:
        """The names of the sections whose contents are hidden."""
        return [n for n, section in self.sections.items() if section.content.isHidden()]

    def set_closed_sections(self, names: list[str]) -> None:
        """Hide the contents of these sections and show those of the others."""
        for name, section in self.sections.items():
            section.set_expanded(name not in names)
        # The size is needed right away to arrange the nodes.
        invalidate_layouts(self)
        self._fit_height()

    def set_compact(self, compact: bool) -> None:
        """Close all sections or open them, that to select data if none is."""
        names = list(self.sections) if compact else []
        if compact and not any(self.ct.get("selected_inputs").values()):
            names.remove("selection")
        self.set_closed_sections(names)

    def _open_dialog(self, method: str, _checked: bool = False) -> None:
        """Open a dialog of the main window for this dataset."""
        main_window = get_widget("main_window")
        if main_window is not None:
            getattr(main_window, method)(controller=self.ct)

    def _show_groups(self) -> list[str]:
        """Show the selected groups below the recordings and return their names."""
        groups = [
            name
            for scope, names in self.ct.get("selected_inputs").items()
            if scope in self.ct.scopes
            for name in names
        ]
        for index in range(self.tab_widget.count()):
            page = self.tab_widget.widget(index)
            if isinstance(page, RecordingSelectionWidget):
                page.show_groups(groups)
        self.group_label.setText(
            f"{count_groups(groups) if groups else 'No groups'} selected"
        )
        self.group_label.setToolTip(", ".join(groups))
        self._show_group_chips()
        parts = [
            f"{len(names)} {datatype}"
            for datatype, names in self.ct.get("selected_inputs").items()
            if names and datatype not in self.ct.scopes
        ]
        if groups:
            parts.append(count_groups(groups))
        self.sections["selection"].set_summary(", ".join(parts) or "nothing selected")
        self.sections["selection"].button.setToolTip(", ".join(groups))
        return groups

    def _show_group_chips(self, *_args) -> None:
        """Show the selected groups of all scopes with their number of recordings."""
        custom = self.ct.get("custom_groups")
        sizes = self._group_sizes | {
            "custom": {name: len(items) for name, items in custom.items()}
        }
        chips = []
        for scope, names in self.ct.get("selected_inputs").items():
            if scope not in self.ct.scopes:
                continue
            for name in names:
                n = sizes.get(scope, {}).get(name, 0)
                tooltip = f"{n} recording{'' if n == 1 else 's'}, grouped by {scope}"
                chips.append(((scope, name), f"{scope}: {name} ({n})", tooltip))
        self.group_chips.set_items(chips)
        self.clear_groups_button.setVisible(bool(chips))

    def _clear_groups(self) -> None:
        """Uncheck the groups of all scopes, checking the selection only once."""
        selected = self.ct.get("selected_inputs")
        for scope in self.ct.scopes:
            if scope != self.group_cmbx.currentText():
                selected[scope] = []
        self.ct.set("selected_inputs", selected)
        self.group_tree.clear_all()

    def _remove_group(self, group: tuple[str, str]) -> None:
        """Uncheck a group, also if the tree shows groups of another scope."""
        scope, name = group
        if scope == self.group_cmbx.currentText():
            self.group_tree.uncheck(name)
            return
        names = self.ct.get("selected_inputs")[scope]
        self._selection_changed([n for n in names if n != name], scope)

    def update_run_controls(self, enabled: bool, plan: RunPlan) -> None:
        """Preview derivative changes and respect input selection."""
        self.run_button.setEnabled(enabled)
        self.history_button.setEnabled(enabled)
        allow_mixed = self.ct.get("allow_mixed_parameters")
        self.apply_button.setVisible(not allow_mixed)
        self.policy_label.setText(
            "Reuse different saved parameters."
            if allow_mixed
            else "Enforce current parameters. Apply chooses recordings."
        )
        self.sections["options"].set_summary(
            "mixed parameters allowed" if allow_mixed else "current parameters enforced"
        )
        self._plan = plan
        groups = self._show_groups()
        counts = {
            "updated": plan.updated,
            "created": plan.created,
            "skipped": plan.skipped,
        }
        for status, label in self.status_labels.items():
            label.setText(str(counts[status]))
        self.details_button.setEnabled(bool(plan.outputs))
        plural = "" if plan.n_recordings == 1 else "s"
        text = f"{plan.n_recordings} recording{plural} selected"
        if groups:
            text += f", with those of {count_groups(groups)}"
        if plan.seconds is not None:
            text += f", about {rough_duration(plan.seconds)}"
        if not plan.n_recordings:
            text = "" if enabled else "No recordings selected"
        self.selected_label.setText(text)
        set_style_property(self.selected_label, "warning", not enabled)
        pending = plan.updated + plan.created
        set_style_property(self.run_button, "attention", bool(pending))

    def show_run_details(self) -> None:
        """List the planned saved outputs per recording with their status."""
        with gui_error():
            RunPlanDialog(self._plan, parent=self).open()

    def _parameter_policy_changed(self, allow_mixed: bool) -> None:
        with gui_error():
            viewer = get_widget("viewer")
            if viewer is not None:
                viewer.set_parameter_policy(allow_mixed)
            else:
                self.ct.set("allow_mixed_parameters", allow_mixed)
                self.ct.flush()
                self.ct.check_selection_enable()

    def show_parameter_history(self) -> None:
        """Show differing settings and their affected processing steps."""
        viewer = get_widget("viewer")
        if viewer is not None:
            with gui_error():
                dialog = ParameterHistoryDialog(
                    viewer.parameter_conflicts(self.node),
                    allow_mixed=self.ct.get("allow_mixed_parameters"),
                    parent=viewer,
                )
                dialog.open()

    def show_apply_parameters(self) -> None:
        """Choose the recording scope before explicitly applying and running."""
        viewer = get_widget("viewer")
        if viewer is not None:
            with gui_error():
                dialog = ApplyParametersDialog(viewer, self.node)
                dialog.open()

    def show_parameter_policy(self) -> None:
        """Show whether mixed parameters are allowed, which all datasets share."""
        self.allow_mixed_checkbox.blockSignals(True)
        self.allow_mixed_checkbox.setChecked(self.ct.get("allow_mixed_parameters"))
        self.allow_mixed_checkbox.blockSignals(False)

    def _show_missing(self, missing: bool) -> None:
        """Show that the dataset is missing instead of its recordings."""
        self.missing_label.setVisible(missing)
        self.sections["selection"].setVisible(not missing)
        for method, button in self.dataset_buttons.items():
            button.setEnabled(not missing or method == "show_dataset_folders")

    def update_widgets(self):
        self.show_parameter_policy()
        missing = self.ct.dataset_key is not None and self.ct.bids_root is None
        self._show_missing(missing)
        if missing:
            self.recordings = []
            self.ct.check_selection_enable()
            return
        self.ct.discard_legacy_segmentation_checks()
        self.selected_inputs = self.ct.get("selected_inputs")
        inventory = self.ct.get_all_datatype_items()
        # Also shown by the Python console
        self.recordings = [
            name
            for datatype in self.ct.raw_types
            for name in inventory.get(datatype, [])
        ]
        for datatype, checked in self.selected_inputs.items():
            if datatype in self.ct.scopes:
                continue
            available = set(inventory.get(datatype, []))
            missing = [name for name in checked if name not in available]
            if missing:
                logger.warning(
                    "Removed unavailable %s input selections from the current "
                    "dataset: %s",
                    datatype,
                    ", ".join(missing),
                )
                checked[:] = [name for name in checked if name in available]
        self.ct.set("selected_inputs", self.selected_inputs)
        # Remove the old tabs, deleting their lists but keeping the group page
        while self.tab_widget.count():
            page = self.tab_widget.widget(0)
            self.tab_widget.removeTab(0)
            if page is not self.group_widget:
                page.deleteLater()
        entities = [scope for scope in self.ct.scopes if scope != "custom"]
        self._group_sizes = {entity: Counter() for entity in entities}
        # Populate lists
        for dt, data in inventory.items():
            checked = self.selected_inputs.setdefault(dt, [])
            recordings = [get_bids_path_from_fname(name) for name in data]
            if dt in self.ct.raw_types:
                for entity, sizes in self._group_sizes.items():
                    sizes.update(getattr(path, entity) for path in recordings)
            # The warning is next to Run, since other tabs can have a selection.
            selector = RecordingSelectionWidget(
                recordings, checked, expand=True, warn_empty=False
            )
            selector.selectionChanged.connect(
                lambda slct, dt=dt: self._selection_changed(slct, dt)
            )
            selector.layout().setContentsMargins(6, 6, 6, 6)
            index = self.tab_widget.addTab(selector, dt)
            color = datatype_color(dt)
            if color is not None:
                self.tab_widget.setTabIcon(index, color_dot(color))
        # Initialize group widget via combobox
        index = self.tab_widget.addTab(self.group_widget, "Groups")
        self.tab_widget.setTabIcon(index, color_dot(datatype_color("groups")))
        gb = self.ct.get("group_by")
        if self.group_cmbx.currentText() != gb:
            self.group_cmbx.setCurrentText(gb)
        else:
            self.cmbx_changed(gb)
        # Update enable/disable of start button
        self.ct.check_selection_enable()

    def _selection_changed(self, selected: list[str], data_type: str) -> None:
        """Take over a selection, which plans the run and checks its inputs."""
        with self.busy_overlay.busy():
            self.ct.input_selection_changed(selected, data_type)
        self._show_groups()

    def set_root(self):
        new_root = get_user_input(
            "Select BIDS root directory", "folder", cancel_allowed=True
        )
        if new_root is None:
            return
        self.ct.bids_root = new_root
        # The controller refreshes only the viewer's input nodes.
        viewer = get_widget("viewer")
        if viewer is None or self.node not in viewer.input_nodes:
            self.update_widgets()

    def cmbx_changed(self, group_by):
        # Remove old widget
        if self.group_tree is not None:
            self.group_layout.removeWidget(self.group_tree)
            self.group_tree.deleteLater()
        if group_by == "custom":
            data = self.ct.get("custom_groups")
        else:
            data = self.ct.get_group_by_strings(group_by)
        selected_inputs = self.ct.get("selected_inputs")
        if group_by not in selected_inputs:
            selected_inputs[group_by] = []
            self.ct.set("selected_inputs", selected_inputs)
        if group_by == "custom":
            self.group_tree = CustomGroupTreeWidget(
                self.ct.get_all_datatype_items(),
                data=data,
                checked=selected_inputs[group_by],
                headers=["Group Name", "Subjects"],
                ui_buttons=True,
                ui_button_pos="right",
            )
        else:
            self.group_tree = ShallowTreeWidget(
                data,
                checked=selected_inputs[group_by],
                headers=["Group Name", "Subjects"],
                ui_buttons=False,
                ui_button_pos="right",
            )
        # Always save to the config the latest input selection
        self.group_tree.dataChanged.connect(self.ct.flush)
        self.group_tree.dataChanged.connect(self.ct.refresh_input_outputs)
        self.group_tree.dataChanged.connect(self._show_group_chips)
        self.group_tree.checkedChanged.connect(
            lambda checked, group_by=group_by: self._selection_changed(
                checked, group_by
            )
        )
        if group_by == "custom":
            self.group_tree.dataChanged.connect(self._mark_members)
            self._mark_members()
        # The node grows for the selected groups instead of shrinking the tree.
        self.group_tree.setMinimumHeight(320)
        self.group_layout.insertWidget(1, self.group_tree)
        self._show_groups()
        self.group_widget.update()

    def mark_without_conditions(self, names: list[str]) -> None:
        """Mark recordings of custom groups defining none of the conditions."""
        if names != self._group_conditions:
            self._group_conditions = names
            self._mark_members()

    def _mark_members(self, *_args) -> None:
        if not isinstance(self.group_tree, CustomGroupTreeWidget):
            return
        names = self._group_conditions
        items = {
            item: get_bids_path_from_fname(item)
            for members in self.group_tree.model._data.values()
            for item in members
        }
        lacking = {
            id(path) for path in self.ct.without_conditions(names, [*items.values()])
        }
        note = (
            "Defines none of the conditions of the group nodes "
            f"({', '.join(names)}), so these leave it out. Define them in "
            "BIDS > Events and conditions."
        )
        self.group_tree.set_item_notes(
            {item: note for item, path in items.items() if id(path) in lacking}
            if names
            else {}
        )


class InputNode(BaseNode):
    # Function nodes take the data of inputs connected to it from the dataset.
    provides_dataset = True
    # It has one dataset, also while the viewer looks at another one.
    _dataset_view = None

    def __init__(self, ct, *, deletable=False, **kwargs):
        super().__init__(ct, startable=False, deletable=deletable, **kwargs)
        self.input_widget = None
        # Whether any recording is selected
        self.run_enabled = False
        self._empty_rooms: list[str] | None = None
        self.update_widgets()

    def update_widgets(self):
        existing_outputs = deepcopy(
            {
                port.name: {
                    "multi_connection": port.multi_connection,
                    "accepted_ports": port.accepted_ports,
                    "old_id": port.old_id,
                }
                for port in self.outputs
            }
        )

        # Set name to dataset name if available
        dataset_name = self.ct.get_dataset_name()
        if dataset_name is not None:
            self.name = dataset_name

        # Add input widget
        if self.input_widget is None:
            self.input_widget = InputWidget(self.ct)
            self.input_widget.node = self
            self.start_button = self.input_widget.run_button
            self.input_widget.runRequested.connect(self.start_clicked)
            self.input_widget.runAllRequested.connect(self.start_all_clicked)
            self.add_widget(self.input_widget)
            self.set_compact(bool(self.ct.settings.get("compact_nodes")))
        else:
            self.input_widget.update_widgets()

        # Add data-types as outputs, or keep the saved ones without the dataset
        if self.missing_dataset:
            data_types = [port.name for port in self.outputs]
        else:
            data_types = self.ct.get_datatypes()
        for port in list(self.outputs):
            if port.name not in data_types:
                self.remove_port(port)
        for dt in data_types:
            port_kwargs = existing_outputs.get(dt, {})
            accepted = port_kwargs.get("accepted_ports") or [dt]
            if dt in self.ct.raw_types + ["raw_er"] and "raw" not in accepted:
                accepted.append("raw")
            if dt not in accepted:
                accepted.append(dt)
            existing = next((p for p in self.outputs if p.name == dt), None)
            if existing is not None:
                existing.accepted_ports = accepted
                existing.update_datatype_color()
                continue
            self.add_output(
                dt,
                multi_connection=port_kwargs.get("multi_connection", True),
                accepted_ports=accepted,
                old_id=port_kwargs.get("old_id"),
                warn_existing=False,
            )
        # Order outputs like the datatype groups; keep unknown types last.
        ordered = sorted(
            self.outputs, key=lambda port: (datatype_order(port.name), port.name)
        )
        for port in ordered:
            self._outputs.move_to_end(port.id)
        self.update_output_availability()
        if self.scene() is not None:
            self.draw_node()

    @property
    def missing_dataset(self) -> bool:
        """Whether the folder of a further dataset is unknown on this device.

        That of the first dataset is asked for before the graph is loaded.
        """
        return self.ct.dataset_key is not None and self.ct.bids_root is None

    def apply_font(self):
        """Take over a changed application font."""
        self.input_widget.apply_font()
        super().apply_font()

    def set_compact(self, compact: bool) -> None:
        """Hide the selection and the options of the run, or show them."""
        self.input_widget.set_compact(compact)

    def accent_color(self) -> QColor:
        """The dataset is the start of every pipeline, marked in the accent."""
        return theme_color("accent")

    def enable_start(self, enable: bool = True) -> None:
        """Enable the dedicated run controls when inputs are selected."""
        self.run_enabled = enable
        if not enable:
            # Show why nothing can be run.
            self.input_widget.sections["selection"].set_expanded(True)
        if self.viewer is None:
            self.update_run_controls()
            return
        for input_node in {self, *self.viewer.input_nodes}:
            input_node.update_run_buttons()
        self.input_widget.history_button.setEnabled(enable)
        self.viewer._queue_run_controls_refresh()

    def update_run_controls(self) -> None:
        """Refresh the pending-update indicator without rebuilding the node."""
        if self.input_widget is not None:
            viewer = self.viewer
            if viewer is not None:
                viewer.update_idle_nodes()
            plan = viewer.run_plan(self) if viewer is not None else RunPlan()
            self.input_widget.update_run_controls(self.run_enabled, plan)
            self.update_run_buttons()

    def update_run_buttons(self) -> None:
        """Enable the buttons that can start a run now.

        With several datasets, all of them are disabled during a run.
        """
        widget, viewer = self.input_widget, self.viewer
        if widget is None or viewer is None:
            return
        idle = not viewer.run_active
        widget.run_button.setEnabled(self.run_enabled and idle)
        widget.apply_button.setEnabled(idle)
        widget.run_all_button.setVisible(viewer.uses_datasets)
        widget.run_all_button.setEnabled(
            idle and any(node.run_enabled for node in viewer.input_nodes)
        )

    def start_clicked(self) -> None:
        """Run the current incremental plan for the selected inputs."""
        if self.viewer is not None:
            self.viewer.run_pipeline(self)

    def start_all_clicked(self) -> None:
        """Run the current incremental plan for all datasets at once."""
        if self.viewer is not None:
            self.viewer.run_all()

    def update_output_availability(self, *, selection_only: bool = False) -> None:
        """Dim and disable unavailable outputs, which keep their connections."""
        if self.missing_dataset:
            for port in self.outputs:
                self._show_availability(port, "The dataset was not found.")
            return
        unavailable, subjects, empty_rooms = BackgroundTask.run(
            self.viewer,
            inspect_input_availability,
            title="Checking selected recordings",
            controller=self.ct.analysis_copy(),
            outputs=[port.name for port in self.outputs],
            empty_rooms=self._empty_rooms if selection_only else None,
        )
        self._empty_rooms = empty_rooms
        associated = {"subject": bool(subjects), "raw_er": bool(empty_rooms)}
        for port in self.outputs:
            reason = unavailable.get(port.name, "")
            if not associated.get(port.name, True):
                reason = f"No {port.name} data in this dataset."
            self._show_availability(port, reason)

    @staticmethod
    def _show_availability(port, reason: str) -> None:
        """Disable an output if there is a reason it is unavailable."""
        port.setEnabled(not reason)
        port.setOpacity(0.35 if reason else 1.0)
        port.setToolTip(reason)


class DatasetNode(InputNode):
    """The input node of a further dataset of the pipeline.

    Its ``ct`` is the controller of that dataset, see ``Controller.dataset``.
    The class is saved by name, so that versions of mne-nodes with a single
    dataset leave these nodes out and keep the first dataset.
    """

    def __init__(self, ct, **kwargs):
        super().__init__(ct, deletable=True, **kwargs)

    def to_dict(self):
        """Save the key of the dataset with the node."""
        return {**super().to_dict(), "dataset": self.ct.dataset_key}

    @classmethod
    def from_dict(cls, ct, node_dict):
        """Restore the node with the controller of its dataset."""
        node_dict = dict(node_dict)
        dataset = node_dict.pop("dataset")
        return super().from_dict(ct.dataset_main.dataset(dataset), node_dict)
