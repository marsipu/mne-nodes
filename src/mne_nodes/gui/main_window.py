import subprocess
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path

from qtpy.QtCore import QMimeData, QProcess, QSignalBlocker, Qt, QTimer, QUrl, Signal
from qtpy.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from qtpy.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QWidget,
    QWidgetAction,
)

import mne_nodes
from mne_nodes import ismac, iswin
from mne_nodes.backend.code_generation import CodeGenerator, ExportError, export_project
from mne_nodes.backend.exception_handling import get_exception_tuple
from mne_nodes.backend.package_utils import (
    install_local_plugin,
    install_pip_packages,
    package_commands,
)
from mne_nodes.backend.pipeline_utils import _run_from_script, restart_program
from mne_nodes.backend.plugin_package import (
    find_plugin_config,
    find_plugin_project,
    missing_plugin_requirements,
)
from mne_nodes.backend.public_plugins import find_tested_plugin
from mne_nodes.backend.reproducible_export import (
    export_problems,
    lock_environment,
    plugin_sources,
)
from mne_nodes.backend.standalone_export import StandaloneCodeGenerator
from mne_nodes.gui.background_task import BackgroundTask, UIProgress
from mne_nodes.gui.colors import refresh_datatype_colors
from mne_nodes.gui.console import ConsoleDock, ConsoleWidget
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.about_dialog import AboutDialog
from mne_nodes.gui.dialogs.add_plugin_dialog import AddPluginDialog
from mne_nodes.gui.dialogs.conditions_dialog import ConditionsDialog
from mne_nodes.gui.dialogs.dataset_folders_dialog import FOLDERS, DatasetFoldersDialog
from mne_nodes.gui.dialogs.export_dialog import ExportDialog
from mne_nodes.gui.dialogs.freesurfer_coregistration_dialog import FreeSurferDialog
from mne_nodes.gui.dialogs.pipeline_parameters import PipelineParametersDialog
from mne_nodes.gui.dialogs.plugin_package_dialog import LocalPluginInstallDialog
from mne_nodes.gui.dialogs.recordings_dialog import RecordingsDialog
from mne_nodes.gui.dialogs.run_dialogs import ProcessDialog
from mne_nodes.gui.dialogs.settings_dialog import SettingsDlg
from mne_nodes.gui.dialogs.system_info_dialog import SystemInfoDialog
from mne_nodes.gui.dialogs.user_interaction import (
    ask_user,
    ask_user_custom,
    get_user_input,
    information_message,
    raise_user_attention,
)
from mne_nodes.gui.function_widgets import ApiAnalysisCancelled, FunctionImporter
from mne_nodes.gui.gui_theme import set_app_font_size, set_app_theme, theme_window
from mne_nodes.gui.gui_utils import is_function_import_mime, recording_mime_paths
from mne_nodes.gui.icons import icon
from mne_nodes.gui.node.node_viewer import (
    PIPE_LAYOUTS,
    GraphState,
    MissingInputError,
    NodeViewer,
)
from mne_nodes.gui.screen_placement import ScreenPlacement
from mne_nodes.gui.system_usage import SystemUsage
from mne_nodes.gui.widget_registry import widget_registry

DOCUMENTATION_URL = "https://marsipu.github.io/mne-nodes/"
GRAPH_LOCKED_MESSAGE = (
    "The node graph is locked until setup finishes. Fix the folders with BIDS > "
    "Dataset folders..."
)
NO_RESULTS_FOLDER_MESSAGE = (
    "There is no folder for results yet. You are asked for it when you run the "
    "pipeline, or choose it with BIDS > Dataset folders..."
)
GRAPH_LOAD_FAILED_MESSAGE = (
    "The node graph could not be loaded and is kept unchanged in the pipeline file. "
    "Load or create another pipeline from the File menu."
)


class MainWindow(QMainWindow):
    """The main Windows containing the node-viewer and the console-widget.

    It also provides a menubar, toolbar and a statusbar.
    Parameters
    ----------
    controller : Controller
        The controller managing the pipeline.
    """

    processFinished = Signal(int, int, QProcess.ExitStatus)

    def __init__(self, controller):
        super().__init__()
        theme_window(self)
        widget_registry().register("main_window", self, retain=True)
        self._controller = controller
        self.settings = controller.settings
        self.settings_dialog = None
        self.parameters_dialog = None
        self._accepts_drop = False
        self.setAcceptDrops(True)
        self.ui_progress = UIProgress(self.statusBar())
        self.statusBar().addPermanentWidget(self.ui_progress)
        self.statusBar().addPermanentWidget(SystemUsage())
        widget_registry().register("ui_progress", self.ui_progress)

        # Initialize properties
        # Console/Error management moved into ConsoleDock

        # Init Dock options
        self.setDockOptions(QMainWindow.DockOption.AnimatedDocks)

        # Init Node-Viewer without loading project state yet; the controller may
        # still need to finish first-run setup and welcome-tour prompting.
        self.viewer = NodeViewer(controller, self)
        self.setCentralWidget(self.viewer)
        self.viewer.DataDropped.connect(self.import_mime)
        # Edits before the saved graph loads would be lost on closing or replaced
        # when the setup is retried.
        self.viewer.setEnabled(self.viewer.graph_loaded)
        self.viewer.GraphStateChanged.connect(self._graph_state_changed)
        self.welcome_tour = None

        # Init Console-Widget (manages per-process consoles & errors)
        self.console_dock = ConsoleDock(controller, self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.console_dock)
        self.console_dock.hide()

        # File Actions
        new_config_action = QAction(
            "&New Pipeline",
            parent=self,
            icon=icon("new"),
            statusTip="Create a new pipeline file.",
            shortcut=QKeySequence("Ctrl+N"),
        )
        new_config_action.triggered.connect(self.new_pipeline)
        load_config_action = QAction(
            "&Load Pipeline",
            parent=self,
            icon=icon("open"),
            statusTip="Load another pipeline file.",
            shortcut=QKeySequence("Ctrl+O"),
        )
        load_config_action.triggered.connect(self.load_pipeline)
        save_config_action = QAction(
            "&Save Pipeline",
            parent=self,
            icon=icon("save"),
            statusTip="Save the current pipeline file to disk.",
            shortcut=QKeySequence("Ctrl+S"),
        )
        save_config_action.triggered.connect(self.save_pipeline)
        save_config_as_action = QAction(
            "Save Pipeline &As...",
            parent=self,
            icon=icon("save_as"),
            statusTip="Save the current pipeline to a different pipeline file.",
            shortcut=QKeySequence("Ctrl+Shift+S"),
        )
        save_config_as_action.triggered.connect(self.save_pipeline_as)
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(new_config_action)
        file_menu.addAction(load_config_action)
        file_menu.addSeparator()
        file_menu.addAction(save_config_action)
        file_menu.addAction(save_config_as_action)
        file_menu.addSeparator()
        export_action = QAction(
            "&Export Pipeline...",
            parent=self,
            icon=icon("export"),
            statusTip="Export the pipeline code as a script, notebook or project.",
            shortcut=QKeySequence("Ctrl+E"),
        )
        export_action.triggered.connect(self.export_pipeline)
        file_menu.addAction(export_action)
        # BIDS Menu
        bids_menu = self.menuBar().addMenu("&BIDS")
        # Shown if there are several datasets
        dataset_row = QWidget()
        row_layout = QHBoxLayout(dataset_row)
        row_layout.addWidget(QLabel("Dataset"))
        self.dataset_combo = QComboBox()
        row_layout.addWidget(self.dataset_combo, 1)
        self.dataset_choice = QWidgetAction(self)
        self.dataset_choice.setDefaultWidget(dataset_row)
        bids_menu.addAction(self.dataset_choice)
        bids_menu.aboutToShow.connect(self._update_dataset_choice)
        self._update_dataset_choice()
        folders_action = QAction(
            "Dataset &folders...",
            parent=self,
            icon=icon("bids_root"),
            statusTip="Choose the BIDS dataset and the folders for results, settings "
            "and FreeSurfer subjects.",
        )
        folders_action.triggered.connect(
            self._dataset_action(self.show_dataset_folders)
        )
        bids_menu.addAction(folders_action)
        recordings_action = QAction(
            "&Recordings...",
            parent=self,
            icon=icon("overview"),
            statusTip="View, import, relabel or remove recordings, or add an "
            "example dataset.",
        )
        recordings_action.triggered.connect(self._dataset_action(self.show_recordings))
        bids_menu.addAction(recordings_action)
        freesurfer_action = QAction(
            "Free&Surfer and coregistration...",
            parent=self,
            icon=icon("freesurfer"),
            statusTip="Manage reconstructions, template brains, head-to-MRI "
            "transformations.",
        )
        freesurfer_action.triggered.connect(self._dataset_action(self.show_freesurfer))
        bids_menu.addAction(freesurfer_action)
        conditions_action = QAction(
            "&Events and conditions...",
            parent=self,
            icon=icon("conditions"),
            statusTip="Define event IDs and conditions in condition sets.",
        )
        conditions_action.triggered.connect(self._dataset_action(self.show_conditions))
        bids_menu.addAction(conditions_action)

        # Plugin Menu
        add_plugin_action = QAction(
            "&Add Plugin...",
            parent=self,
            icon=icon("plugin_add"),
            statusTip="Add a plugin from a folder or a GitHub repository.",
        )
        add_plugin_action.triggered.connect(self.add_plugin)
        manage_plugins_action = QAction(
            "&Manage Plugins",
            parent=self,
            icon=icon("plugins"),
            statusTip="View, disable or remove loaded plugins.",
        )
        manage_plugins_action.triggered.connect(self.manage_plugins)
        plugin_menu = self.menuBar().addMenu("&Plugins")
        import_functions_action = QAction(
            "&Import Functions...",
            parent=self,
            icon=icon("plugin_import"),
            statusTip="Create a plugin from Python functions.",
        )
        import_functions_action.triggered.connect(
            lambda _checked=False: self.import_functions()
        )
        plugin_menu.addAction(import_functions_action)
        plugin_menu.addSeparator()
        plugin_menu.addAction(add_plugin_action)
        plugin_menu.addSeparator()
        plugin_menu.addAction(manage_plugins_action)
        # The menu bar of macOS only shows menus, not single actions. Actions with
        # these roles move from any menu into the application menu there.
        single_actions = file_menu if ismac else self.menuBar()
        exit_action = QAction("&Exit", parent=self, menuRole=QAction.MenuRole.QuitRole)
        exit_action.triggered.connect(self.close)
        # Viewer actions
        autolayout_action = QAction(
            "&Auto-Layout Nodes",
            parent=self,
            icon=icon("auto_layout"),
            statusTip="Automatically arrange all nodes in the viewer.",
            shortcut=QKeySequence("Ctrl+L"),
        )
        autolayout_action.triggered.connect(self.viewer.auto_layout_nodes)

        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(autolayout_action)
        pipe_style_menu = view_menu.addMenu("&Pipe Style")
        self.pipe_style_group = QActionGroup(self)
        self.pipe_style_group.setExclusive(True)
        for layout, name in PIPE_LAYOUTS.items():
            action = QAction(name, parent=self, checkable=True)
            action.setData(layout)
            action.setChecked(layout == self.viewer.pipe_layout)
            self.pipe_style_group.addAction(action)
            pipe_style_menu.addAction(action)
        self.pipe_style_group.triggered.connect(self.set_pipe_layout)
        compact_nodes_action = QAction(
            "&Compact Nodes",
            parent=self,
            checkable=True,
            statusTip="Hide parameters in nodes; edit them with the node's "
            "parameter button instead.",
            shortcut=QKeySequence("Ctrl+Shift+P"),
        )
        compact_nodes_action.setChecked(bool(self.settings.get("compact_nodes")))
        compact_nodes_action.toggled.connect(self.set_compact_nodes)
        view_menu.addAction(compact_nodes_action)
        self.compact_nodes_action = compact_nodes_action
        parameters_action = QAction(
            "Pipeline &Parameters...",
            parent=self,
            icon=icon("parameters"),
            statusTip="Show the parameters of all nodes in one window.",
            shortcut=QKeySequence("Ctrl+P"),
        )
        parameters_action.triggered.connect(self.show_pipeline_parameters)
        view_menu.addAction(parameters_action)
        snap_nodes_action = QAction(
            "&Snap Nodes",
            parent=self,
            checkable=True,
            statusTip="Align dropped nodes with the grid or with straight pipes.",
        )
        snap_nodes_action.setChecked(bool(self.settings.get("snap_nodes")))
        snap_nodes_action.toggled.connect(self.set_snap_nodes)
        view_menu.addAction(snap_nodes_action)
        self.snap_nodes_action = snap_nodes_action
        console_action = self.console_dock.toggleViewAction()
        console_action.setStatusTip("Show or hide the console (C).")
        view_menu.addAction(console_action)
        console_wrap_action = QAction(
            "Console &Word Wrap",
            parent=self,
            checkable=True,
            statusTip="Wrap long lines in the console instead of scrolling.",
        )
        console_wrap_action.setChecked(bool(self.settings.get("console_word_wrap")))
        console_wrap_action.toggled.connect(self.set_console_word_wrap)
        view_menu.addAction(console_wrap_action)
        self.console_wrap_action = console_wrap_action
        close_plots_action = QAction(
            "Close All &Plots",
            parent=self,
            icon=icon("close"),
            statusTip="Close the plot windows of all runs and the Python console.",
        )
        close_plots_action.triggered.connect(self.close_plots)
        view_menu.addAction(close_plots_action)

        # Settings Menu
        settings_action = QAction(
            "&Settings", parent=self, menuRole=QAction.MenuRole.PreferencesRole
        )
        settings_action.triggered.connect(self.show_settings)
        single_actions.addAction(settings_action)

        # About Menu
        welcome_tour_action = QAction(
            "&Restart Welcome Tour",
            parent=self,
            icon=icon("tour"),
            statusTip="Start the welcome tour again with an example dataset.",
        )
        welcome_tour_action.triggered.connect(self.restart_welcome_tour)
        about_menu = self.menuBar().addMenu("&About")
        about_menu.addAction(welcome_tour_action)
        documentation_action = QAction(
            "&Documentation",
            parent=self,
            icon=icon("documentation"),
            statusTip="Open the mne-nodes online documentation.",
        )
        documentation_action.triggered.connect(self.open_documentation)
        about_menu.addAction(documentation_action)
        system_action = QAction(
            "About this &system",
            parent=self,
            icon=icon("system"),
            statusTip="Show the device, installed packages and measured nodes.",
            # On macOS, Qt would take it for the action about the application.
            menuRole=QAction.MenuRole.NoRole,
        )
        system_action.triggered.connect(self.show_system_info)
        about_menu.addAction(system_action)
        about_action = QAction(
            "&About mne-nodes",
            parent=self,
            icon=icon("info"),
            statusTip="Show the version, acknowledgments and licenses of mne-nodes.",
            menuRole=QAction.MenuRole.AboutRole,
        )
        about_action.triggered.connect(self.show_about)
        about_menu.addAction(about_action)

        # Pipeline Menu
        single_actions.addAction(exit_action)

        # Show the main window where it was closed
        self._placement = ScreenPlacement(self, self.settings)
        self.show()

    def _choose_input_node(self):
        """Return the input node of the dataset to use, None if canceled.

        It is that of the selected nodes, or the user chooses if there are several.
        """
        nodes = self.viewer.input_nodes
        selected = self.viewer.selected_input_node()
        if selected is not None or len(nodes) < 2:
            return selected or self.viewer.input_node
        labels = self._dataset_labels(nodes)
        answer = ask_user_custom("Which dataset?", buttons=list(labels), parent=self)
        if isinstance(answer, bool):
            # Of two buttons, the answer is whether it is the first one.
            return nodes[0 if answer else 1]
        return labels.get(answer)

    @staticmethod
    def _dataset_labels(nodes: list) -> dict:
        """Return input nodes by the names of their datasets, which are unique."""
        names = [node.name for node in nodes]
        return {
            node.name
            if names.count(node.name) == 1
            else f"{node.name} ({node.ct.settings.get('bids_root')})": node
            for node in nodes
        }

    def _update_dataset_choice(self) -> None:
        """List the datasets in the BIDS menu, from top to bottom of the canvas.

        A selected input node is the default, otherwise the last choice is kept.
        """
        # A locked canvas has no input nodes.
        nodes = self.viewer.input_nodes if self.viewer.graph_loaded else []
        nodes = sorted(nodes, key=lambda node: node.scenePos().y())
        controllers = [node.ct for node in nodes]
        chosen = [node.ct for node in nodes if node.isSelected()]
        if self.dataset_combo.currentData() in controllers:
            chosen.append(self.dataset_combo.currentData())
        self.dataset_combo.clear()
        for label, node in self._dataset_labels(nodes).items():
            self.dataset_combo.addItem(label, node.ct)
        if chosen:
            self.dataset_combo.setCurrentIndex(controllers.index(chosen[0]))
        self.dataset_choice.setVisible(len(nodes) > 1)

    def _dataset_action(self, action: Callable) -> Callable:
        """Return a function calling a menu action for the dataset chosen in it."""

        def run(*_args) -> None:
            action(controller=self.dataset_combo.currentData() or self.controller)

        return run

    def show_dataset_folders(
        self, parent: QWidget | None = None, controller=None
    ) -> QDialog:
        """Open the folders of the dataset, which also unlocks the node graph.

        A dialog linking to the folders has to be the *parent*, so that they open
        above it. On macOS, a second dialog of the main window would wait for the
        first. Without a *controller*, they are those of the first dataset.
        """
        controller = controller or self.controller
        dialog = DatasetFoldersDialog(
            controller,
            partial(self.change_bids_root, controller=controller),
            parent or self,
        )
        dialog.folder_changed.connect(
            partial(self._dataset_folder_changed, controller=controller)
        )
        dialog.open()
        return dialog

    def show_freesurfer(self, tab: str = "reconstructions", controller=None) -> None:
        """Open a tab of the FreeSurfer and coregistration dialog."""
        controller = controller or self.controller
        dialog = FreeSurferDialog(controller, self, tab)
        dialog.folders_requested.connect(
            lambda: self.show_dataset_folders(dialog, controller).finished.connect(
                dialog.reload
            )
        )
        dialog.subjects_changed.connect(
            partial(self._refresh_dataset_inputs, controller)
        )
        dialog.setup_requested.connect(lambda: self.show_freesurfer_setup(dialog))
        dialog.open()

    def show_freesurfer_setup(self, parent: QWidget) -> None:
        """Open the FreeSurfer setup in settings of their own above *parent*."""
        dialog = SettingsDlg(self.settings, parent)
        dialog.setting_changed.connect(self._apply_setting)
        dialog.finished.connect(dialog.deleteLater)
        dialog.tabs.setCurrentWidget(dialog.freesurfer)
        dialog.open()

    def _dataset_folder_changed(self, key: str, controller=None) -> None:
        """Refresh what depends on a changed folder and finish a failed setup."""
        controller = controller or self.controller
        title = FOLDERS[key][0]
        self.statusBar().showMessage(
            f"{title}: {getattr(controller, key) or 'dataset default'}. "
            "Existing files have not been moved."
        )
        if key != "deriv_root":
            self._refresh_dataset_inputs(controller)
        if key != "code_root":
            controller.refresh_input_outputs()
        self.retry_controller_setup()

    def _input_node(self, controller):
        """Return the input node of a dataset."""
        return next(
            (node for node in self.viewer.input_nodes if node.ct is controller),
            self.viewer.input_node,
        )

    def _refresh_dataset_inputs(self, controller, *_args) -> None:
        # Without a loaded graph, the input node would be created on a locked canvas.
        if self.viewer.graph_loaded:
            self._input_node(controller).update_widgets()

    def show_conditions(self, _checked: bool = False, controller=None) -> None:
        """Open the event IDs and conditions of the condition sets."""
        ConditionsDialog(controller or self.controller, self).open()

    def show_recordings(
        self, tab: str | None = None, sources: list[Path] | None = None, controller=None
    ) -> None:
        """Open a tab of the recordings dialog, optionally adding *sources*."""
        dialog = RecordingsDialog(controller or self.controller, self, tab)
        dialog.dataset_changed.connect(self.retry_controller_setup)
        dialog.open(sources)

    def open_documentation(self) -> None:
        """Open the online mne-nodes documentation in the default browser."""
        if not QDesktopServices.openUrl(QUrl(DOCUMENTATION_URL)):
            QMessageBox.warning(
                self,
                "Could not open documentation",
                f"Open {DOCUMENTATION_URL} in a browser to read the documentation.",
            )

    def _graph_state_changed(self, state: GraphState) -> None:
        """Lock the graph until it has loaded and tell the user how to unlock it."""
        self.viewer.setEnabled(state is GraphState.LOADED)
        messages = {
            GraphState.WAITING: GRAPH_LOCKED_MESSAGE,
            GraphState.FAILED: GRAPH_LOAD_FAILED_MESSAGE,
        }
        status_bar = self.statusBar()
        if state in messages:
            status_bar.showMessage(messages[state])
        elif status_bar.currentMessage() in messages.values():
            status_bar.clearMessage()

    def finalize_controller_setup(self, *, reload: bool = False) -> None:
        """Load the active pipeline's graph once setup is complete.

        Parameters
        ----------
        reload : bool
            Load the graph from the pipeline file even if it is already shown.
        """
        if reload or not self.viewer.graph_loaded:
            self.viewer.load_active_graph()
        if self.viewer.graph_loaded:
            message = f"{self.controller.name} is ready."
            if self.controller.deriv_root is None:
                message = NO_RESULTS_FOLDER_MESSAGE
            self.statusBar().showMessage(message)

    def retry_controller_setup(self) -> None:
        """Finish a failed setup once the user has repaired the folders."""
        # A graph that failed to load stays locked until another pipeline loads.
        if self.viewer.graph_state is not GraphState.WAITING:
            return
        try:
            self.controller.ensure_ready(interactive=False)
        except RuntimeError as error:
            message = str(error).replace("\n", " ")
            self.statusBar().showMessage(
                f"Setup is still incomplete. {message} {GRAPH_LOCKED_MESSAGE}"
            )
            return
        self.finalize_controller_setup()

    @property
    def controller(self):
        """Get the controller."""
        return self._controller

    @controller.setter
    def controller(self, controller):
        """Set the controller and update the main window."""
        self._controller = controller
        self.setWindowTitle(f"MNE-Nodes - {self._controller.name}")
        self.viewer.ct = controller
        self.console_dock.ct = controller

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def close_plots(self) -> None:
        """Close the plot windows of all runs and the Python console."""
        self.console_dock.close_plots()
        self.viewer.close_console_plots()

    def restart_welcome_tour(self) -> None:
        """Start the welcome tour again without restarting the application."""
        self.initialize_welcome_tour(force=True)
        # After a failed start, set up the reopened pipeline.
        if self.viewer.graph_state is GraphState.WAITING:
            self.controller.ensure_ready()
            self.finalize_controller_setup()

    def initialize_welcome_tour(self, *, force: bool = False) -> None:
        """Start the tour using a disposable copy of the packaged pipeline.

        If the tour fails to start, the error is shown and the pipeline that
        was open before is reopened; the caller sets it up.
        """
        if not mne_nodes.gui_mode:
            return
        if self.welcome_tour is not None and not self.welcome_tour._finished:
            return
        if not force and not self.settings.get("first_start", True):
            return

        from mne_nodes.gui.welcome_tour import start_welcome_tour

        # A pipeline open with a dataset is reopened after the tour, which also
        # restores the dataset.
        ct = self.controller
        config_before = ct.config_path
        previous_pipeline = config_before if ct.bids_root is not None else None
        try:
            tour = start_welcome_tour(ct, self)
        except Exception:  # noqa: BLE001
            # The tour can be restarted from the About menu.
            ErrorDialog(get_exception_tuple(), self, "Welcome tour failed").exec()
            # The demo pipeline may already be open.
            if ct.config_path != config_before:
                try:
                    self._reopen_pipeline(config_before)
                except Exception:  # noqa: BLE001
                    # Setup asks again for what is missing, or keeps the graph
                    # locked until it is fixed.
                    error = get_exception_tuple()
                    ErrorDialog(error, self, "Could not reopen the pipeline").exec()
            return
        if tour is not None:
            self.welcome_tour = tour
            tour.finished.connect(partial(self._finish_welcome_tour, previous_pipeline))
        self.settings.set("first_start", False)

    def _reopen_pipeline(self, pipeline: Path | None) -> None:
        """Close the active pipeline and open another one, or none if missing."""
        self.viewer.clear()
        self.controller.close_pipeline()
        if pipeline is not None and pipeline.is_file():
            self.controller.config_path = pipeline
        else:
            self.controller.config_path = None

    def _finish_welcome_tour(self, previous_pipeline: Path | None = None) -> None:
        """Discard the demo and reopen the previous pipeline, or prompt for one."""
        self._reopen_pipeline(previous_pipeline)
        self.controller.ensure_ready()
        self.finalize_controller_setup()

    def cancel_welcome_tour(self) -> None:
        """Stop the tour without starting pipeline setup when the window closes."""
        if self.welcome_tour is not None:
            self.welcome_tour.finish(notify=False)

    def set_pipe_layout(self, action):
        """Apply and persist the pipe style chosen in the View menu."""
        layout = action.data()
        self.settings.set("pipe_layout", layout)
        self._apply_setting("pipe_layout", layout)

    def set_compact_nodes(self, compact: bool) -> None:
        """Apply and persist whether nodes hide their parameters."""
        self.settings.set("compact_nodes", compact)
        self._apply_setting("compact_nodes", compact)

    def set_snap_nodes(self, snap: bool) -> None:
        """Apply and persist whether dropped nodes snap into place."""
        self.settings.set("snap_nodes", snap)
        self._apply_setting("snap_nodes", snap)

    def set_console_word_wrap(self, enabled: bool) -> None:
        """Apply and persist console word wrapping for all open consoles."""
        self.settings.set("console_word_wrap", enabled)
        self._apply_setting("console_word_wrap", enabled)

    def show_settings(self) -> None:
        """Open the TOML-configured application settings dialog."""
        if self.settings_dialog is None:
            self.settings_dialog = SettingsDlg(self.settings, self)
            self.settings_dialog.setting_changed.connect(self._apply_setting)
        self.settings_dialog.read_settings()
        self.settings_dialog.open()

    def _apply_setting(self, name: str, value: object) -> None:
        if name == "app_theme":
            set_app_theme()
            self.viewer.apply_theme()
            from mne_nodes.gui.code_editor import resolve_theme

            theme = resolve_theme()
            for widget in QApplication.allWidgets():
                highlighter = getattr(widget, "highlighter", None)
                set_theme = getattr(highlighter, "set_theme", None)
                if callable(set_theme):
                    set_theme(theme)
        elif name == "datatype_colors":
            refresh_datatype_colors()
            self.viewer.apply_theme()
        elif name == "compact_nodes":
            self.viewer.set_compact_nodes(bool(value))
            with QSignalBlocker(self.compact_nodes_action):
                self.compact_nodes_action.setChecked(bool(value))
        elif name == "shown_parameters":
            self.viewer.update_shown_parameters()
        elif name == "snap_nodes":
            self.viewer.snap_nodes = bool(value)
            with QSignalBlocker(self.snap_nodes_action):
                self.snap_nodes_action.setChecked(bool(value))
        elif name == "app_font_size":
            set_app_font_size()
            self.viewer.apply_font()
        elif name == "pipe_layout":
            self.viewer.pipe_layout = value
            for action in self.pipe_style_group.actions():
                action.setChecked(action.data() == value)
        elif name == "console_word_wrap":
            enabled = bool(value)
            with QSignalBlocker(self.console_wrap_action):
                self.console_wrap_action.setChecked(enabled)
            for widget in QApplication.allWidgets():
                if isinstance(widget, ConsoleWidget):
                    widget.set_word_wrap(enabled)

    def new_pipeline(self):
        config_path = self.controller.new_config()
        if config_path is None:
            return
        self.controller.ensure_ready()
        self.finalize_controller_setup(reload=True)

    def load_pipeline(self):
        config_path = self.controller.load_config()
        if config_path is None:
            return
        self.controller.ensure_ready()
        self.finalize_controller_setup(reload=True)

    def save_pipeline(self):
        config_path = self.controller.save_config()
        if config_path is None:
            return
        self.statusBar().showMessage(f"{self.controller.name} saved to {config_path}.")

    def save_pipeline_as(self):
        config_path = self.controller.save_config_as()
        if config_path is None:
            return
        self.controller.ensure_ready()
        self.statusBar().showMessage(f"{self.controller.name} saved as {config_path}.")

    def _export_node_sequence(self, input_node):
        if input_node is None:
            raise_user_attention("There is no pipeline code to export.", parent=self)
            return None
        try:
            node_sequence = self.viewer.get_node_sequence(
                [input_node], input_node=input_node
            )
        except MissingInputError as error:
            raise_user_attention(str(error), message_type="warning", parent=self)
            return None
        self.controller.flush()
        return node_sequence

    def _write_export(self, path: Path, content, description: str) -> None:
        """Write an export, reporting expected problems as a warning."""
        try:
            text = BackgroundTask.run(
                self, content, title=f"Exporting the {description}", dialog=True
            )
            path.write_text(text, encoding="utf-8")
        except (ExportError, OSError) as error:
            raise_user_attention(
                f"Could not export the {description}:\n{error}", parent=self
            )
            return
        except (ValueError, KeyError, TypeError, RuntimeError):
            ErrorDialog(
                get_exception_tuple(), self, f"Could not export the {description}."
            ).open()
            return
        self.statusBar().showMessage(f"{description.capitalize()} exported to {path}.")

    def export_pipeline(self, _checked=False):
        """Ask for the format and options of an export, then export the pipeline."""
        input_node = self._choose_input_node()
        if input_node is None:
            return
        node_sequence = self._export_node_sequence(input_node)
        if node_sequence is None:
            return
        dialog = ExportDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.export_format == "project":
            self._export_project(
                node_sequence,
                input_node,
                reproducible=dialog.reproducible,
                comments=dialog.comments,
            )
        else:
            self._export_code(
                node_sequence, input_node.ct, dialog.export_format, dialog.comments
            )

    def _export_code(
        self, node_sequence, controller, export_format: str, comments: bool
    ):
        """Export the code as a Python script, standalone or not, or a notebook."""
        notebook = export_format == "notebook"
        description = {
            "script": "Python script",
            "notebook": "Jupyter notebook",
            "standalone": "standalone Python script",
        }[export_format]
        suffix = "ipynb" if notebook else "py"
        path = get_user_input(
            f"Select a file for the generated {description}.",
            input_type="file_new",
            file_filter=(
                "Jupyter notebooks (*.ipynb)" if notebook else "Python files (*.py)"
            ),
            default_suffix=suffix,
            parent=self,
        )
        if path is None:
            return
        path = Path(path)
        if path.suffix.lower() != f".{suffix}":
            path = path.with_suffix(f".{suffix}")

        def content():
            if export_format == "standalone":
                generator = StandaloneCodeGenerator
            else:
                generator = CodeGenerator
            code = generator(controller, node_sequence, comments=comments)
            return code.jupyter_notebook if notebook else code.code

        self._write_export(path, content, description)

    def _export_project(
        self, node_sequence, input_node, *, reproducible: bool, comments: bool
    ):
        """Export a project ZIP, with locked dependencies if ``reproducible``."""
        # Report all expected problems at once, before choosing a file.
        problems = BackgroundTask.run(
            self,
            export_problems,
            title="Checking the export",
            controller=self.controller,
            reproducible=reproducible,
        )
        if problems:
            raise_user_attention(
                "Fix these problems to export the project:\n"
                + "\n".join(f"- {problem}" for problem in problems),
                parent=self,
            )
            return
        archive_path = get_user_input(
            "Select a ZIP file for the project.",
            input_type="file_new",
            file_filter="ZIP archives (*.zip)",
            default_suffix="zip",
            parent=self,
        )
        if archive_path is None:
            return
        archive_path = Path(archive_path)
        if archive_path.suffix.lower() != ".zip":
            archive_path = archive_path.with_suffix(".zip")
        try:
            environment_lock = None
            if reproducible:
                environment_lock = BackgroundTask.run(
                    self,
                    lock_environment,
                    title="Locking project dependencies",
                    dialog=True,
                    plugin_meta=plugin_sources(self.controller),
                )
            BackgroundTask.run(
                self,
                export_project,
                title="Exporting the project",
                dialog=True,
                controller=input_node.ct,
                node_sequence=node_sequence,
                archive_path=archive_path,
                node_config=self.viewer.to_dict(
                    # A project has a single dataset.
                    input_node if len(self.viewer.input_nodes) > 1 else None
                ),
                environment_lock=environment_lock,
                comments=comments,
            )
        except (ExportError, OSError) as error:
            raise_user_attention(f"Could not export the project:\n{error}", parent=self)
            return
        except (ValueError, LookupError, TypeError, RuntimeError):
            ErrorDialog(
                get_exception_tuple(), self, "Could not export the project."
            ).open()
            return
        self.statusBar().showMessage(f"Project exported to {archive_path}.")

    def add_plugin(self) -> None:
        """Add a plugin from a folder or a GitHub repository."""
        dialog = AddPluginDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.config_path is not None:
            self.load_plugin_path(dialog.config_path)
        elif dialog.repository_url is not None:
            self.install_plugin(dialog.repository_url)

    def install_plugin(self, repository_url: str) -> None:
        """Install a plugin package from a Git repository and enable it."""
        before = set(self.controller.plugins)
        try:
            source, problem = BackgroundTask.run(
                self,
                find_tested_plugin,
                title="Checking the plugin",
                dialog=True,
                url=repository_url,
            )
            if problem is not None:
                raise_user_attention(problem, parent=self)
                return
            install_pip_packages([source], parent=self)
            # Installed plugins are found through their entry point.
            self.controller.discover_installed_plugins()
        except Exception:  # noqa: BLE001
            ErrorDialog(get_exception_tuple(), self, "Could not add the plugin.").open()
            return
        added = sorted(set(self.controller.plugins) - before)
        if not added:
            raise_user_attention(
                f"{repository_url} was installed, but it contains no new MNE-Nodes "
                "plugin. See Plugins > Manage Plugins for errors, or to add a plugin "
                "again that you removed from this pipeline.",
                parent=self,
            )
            return
        self.statusBar().showMessage(f"Added plugin {', '.join(added)}.")

    def load_plugin_path(self, plugin_path: str | Path | None = None) -> None:
        """Load a plugin from its folder or configuration, asking if not given."""
        if plugin_path is None:
            plugin_path = get_user_input(
                "Select the plugin folder.", input_type="folder", parent=self
            )
        if plugin_path is None:
            return
        try:
            plugin_path = find_plugin_config(Path(plugin_path))
            project = find_plugin_project(Path(plugin_path))
            if getattr(sys, "frozen", False):
                # The standalone application cannot install what is missing.
                missing = missing_plugin_requirements(plugin_path)
                if missing and not ask_user(
                    "This plugin needs packages that are not included in the "
                    "standalone application:\n"
                    + "\n".join(f"- {name}" for name in missing)
                    + "\n\nNodes that use them will fail. To use this plugin "
                    "completely, install MNE-Nodes into a Python environment. "
                    "Add the plugin anyway?",
                    parent=self,
                ):
                    return
            elif project is not None:
                dialog = LocalPluginInstallDialog(project, self)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                if dialog.install_package.isChecked():
                    install_local_plugin(
                        project,
                        editable=dialog.editable_install.isChecked(),
                        parent=self,
                    )
            self.controller.load_plugin_path(plugin_path)
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not load the local plugin."
            ).open()
            return
        self.statusBar().showMessage(f"Plugin loaded from {plugin_path}.")

    def import_functions(
        self, code: str | None = None, file_path: str | Path | None = None
    ) -> None:
        """Open the importer without executing the supplied script."""
        importer = FunctionImporter(parent=self, on_saved=self._load_saved_plugin)
        try:
            if code is not None:
                importer.analyze_code(code)
            elif file_path is not None:
                importer.load_file(file_path)
        except ApiAnalysisCancelled:
            importer.deleteLater()
            return
        except Exception:  # noqa: BLE001
            importer.deleteLater()
            ErrorDialog(
                get_exception_tuple(), self, "Could not import Python functions."
            ).open()
            return
        importer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        importer.open()

    def _load_saved_plugin(self, config_path: Path) -> None:
        self.controller.load_plugin_path(config_path)
        self.statusBar().showMessage(f"Plugin saved and loaded from {config_path}.")

    def import_mime(self, mime: QMimeData) -> None:
        """Import dropped recordings, or Python files and code as functions."""
        if is_function_import_mime(mime):
            self.import_function_mime(mime)
        elif paths := recording_mime_paths(mime):
            # Let the file manager finish the drop before the dialog opens.
            QTimer.singleShot(0, lambda: self.show_recordings("import", paths))

    def import_function_mime(self, mime: QMimeData) -> None:
        """Open an importer for each Python file, or for dropped code text."""
        if not is_function_import_mime(mime):
            return
        if mime.hasUrls():
            for url in mime.urls():
                self.import_functions(file_path=Path(url.toLocalFile()))
        else:
            self.import_functions(code=mime.text())

    def paste_function_code(self) -> None:
        """Import clipboard code without intercepting paste in text editors."""
        code = QApplication.clipboard().text()
        if not code.strip():
            raise_user_attention("The clipboard contains no Python code.", parent=self)
            return
        self.import_functions(code=code)

    def manage_plugins(self):
        from mne_nodes.gui.dialogs.plugin_manager import PluginManagerDlg

        PluginManagerDlg(self, self.controller)

    def change_bids_root(self, controller=None):
        """Choose a dataset using the same cancelable action as the input node."""
        # Without a loaded graph, the input node would be created on a locked canvas.
        if self.viewer.graph_loaded:
            self._input_node(controller).input_widget.set_root()
            return
        root = get_user_input(
            "Select BIDS root directory", "folder", parent=self, cancel_allowed=True
        )
        if root is not None:
            self.controller.bids_root = root
            self.retry_controller_setup()

    def restart(self):
        self.close()
        restart_program()

    def update_app(self, version):
        if getattr(sys, "frozen", False):
            raise RuntimeError(
                "Update MNE-Nodes by downloading and running the new installer."
            )
        if version == "stable":
            command = package_commands("install", "--upgrade", "mne_nodes")
        else:
            command = package_commands(
                "install", "https://github.com/marsipu/mne-nodes/zipball/main"
            )
        if iswin and not _run_from_script():
            information_message(
                "Manual install required! Exit the program and run:\n"
                f"{subprocess.list2cmdline(command[0])}",
                parent=self,
            )

        else:
            # Register with controller for central tracking
            dialog = ProcessDialog(
                command,
                parent=self,
                show_buttons=True,
                show_console=True,
                close_directly=True,
                title="Updating Pipeline...",
                blocking=True,
            )
            if dialog.exit_code != 0:
                raise RuntimeError(
                    "The MNE-Nodes update did not complete successfully."
                )

            ans = ask_user(
                "Do you want to restart? Please restart the Pipeline-Program to apply the changes from the Update!",
                parent=self,
            )
            if ans:
                self.restart()

    def update_mne(self):
        if getattr(sys, "frozen", False):
            raise RuntimeError(
                "MNE is updated together with a new MNE-Nodes application."
            )
        command = package_commands("install", "--upgrade", "mne")
        dialog = ProcessDialog(
            command,
            parent=self,
            show_buttons=True,
            show_console=True,
            close_directly=True,
            title="Updating MNE-Python...",
            blocking=True,
        )
        if dialog.exit_code != 0:
            raise RuntimeError("The MNE-Python update did not complete successfully.")

        ans = ask_user(
            "Do you want to restart? Please restart the Pipeline-Program to apply the changes from the Update!",
            parent=self,
        )
        if ans:
            self.restart()

    def show_about(self) -> None:
        """Open the about dialog of mne-nodes."""
        AboutDialog(self).open()

    def show_pipeline_parameters(self) -> None:
        """Open the window with the parameters of all nodes."""
        if self.parameters_dialog is None:
            dialog = PipelineParametersDialog(self.viewer, self)
            dialog.destroyed.connect(self._parameters_dialog_closed)
            self.parameters_dialog = dialog
            dialog.show()
        else:
            self.parameters_dialog.raise_()
            self.parameters_dialog.activateWindow()

    def _parameters_dialog_closed(self) -> None:
        self.parameters_dialog = None

    def show_system_info(self) -> None:
        """Open the dialog about the device and the installed packages."""
        SystemInfoDialog(self.settings, self).open()

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event):
        mime = event.mimeData()
        # Checked once per drag, since recording paths are checked on disk.
        self._accepts_drop = bool(
            is_function_import_mime(mime) or recording_mime_paths(mime)
        )
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if self._accepts_drop:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.import_mime(event.mimeData())

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste):
            self.paste_function_code()
            event.accept()
        elif event.key() == Qt.Key.Key_C:
            self.console_dock.setVisible(not self.console_dock.isVisible())
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self._placement.save()
        widget_registry().unregister("main_window", self)
        widget_registry().unregister("ui_progress", self.ui_progress)
        widget_registry().unregister("viewer", self.viewer)
        self.viewer.store_graph()
        self.controller.flush()
        self.cancel_welcome_tour()
        # A queued refresh would start background work in the closed window.
        self.viewer.cancel_pending_refresh()
        self.viewer.close_data_console()
        event.accept()
