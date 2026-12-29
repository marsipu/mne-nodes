import os
import subprocess
import sys
from functools import partial
from pathlib import Path

from qtpy.QtCore import QMimeData, QProcess, QSignalBlocker, Qt, QTimer, QUrl, Signal
from qtpy.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from qtpy.QtWidgets import QApplication, QDialog, QMainWindow, QMessageBox

import mne_nodes
from mne_nodes import ismac, iswin
from mne_nodes.backend.code_generation import CodeGenerator, ExportError, export_project
from mne_nodes.backend.example_datasets import EXAMPLE_DATASETS, example_dataset_root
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
from mne_nodes.gui.dialogs.coreg_dialog import CoregDialog
from mne_nodes.gui.dialogs.data_overview_dialog import DataOverviewDialog
from mne_nodes.gui.dialogs.example_dataset_dialog import (
    choose_example_dataset,
    prepare_example_dataset,
)
from mne_nodes.gui.dialogs.export_dialog import ExportDialog
from mne_nodes.gui.dialogs.freesurfer_dialogs import (
    FreeSurferImportDialog,
    FreeSurferSetupDialog,
    FreeViewDialog,
)
from mne_nodes.gui.dialogs.plugin_package_dialog import LocalPluginInstallDialog
from mne_nodes.gui.dialogs.recording_editor_dialog import RecordingEditorDialog
from mne_nodes.gui.dialogs.recording_import_dialog import RecordingImportDialog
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
from mne_nodes.gui.gui_utils import (
    center,
    is_function_import_mime,
    recording_mime_paths,
    set_ratio_geometry,
)
from mne_nodes.gui.icons import icon
from mne_nodes.gui.node.node_viewer import (
    PIPE_LAYOUTS,
    GraphState,
    MissingInputError,
    NodeViewer,
)
from mne_nodes.gui.system_usage import SystemUsage
from mne_nodes.gui.widget_registry import widget_registry

DOCUMENTATION_URL = "https://marsipu.github.io/mne-nodes/"
GRAPH_LOCKED_MESSAGE = (
    "The node graph is locked until setup finishes. Fix the folders from the BIDS menu."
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
        self._accepts_drop = False
        self.setAcceptDrops(True)
        self.ui_progress = UIProgress(self.statusBar())
        self.statusBar().addPermanentWidget(self.ui_progress)
        self.statusBar().addPermanentWidget(SystemUsage())
        widget_registry().register("ui_progress", self.ui_progress)

        # Initialize properties
        # Console/Error management moved into ConsoleDock

        # Set geometry to ratio of screen-geometry
        set_ratio_geometry(self.settings.get("screen_ratio"), self)
        center(self)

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
        sample_action = QAction(
            "&Add Example Dataset...",
            parent=self,
            icon=icon("sample"),
            statusTip="Choose a public dataset to try mne-nodes with.",
        )
        sample_action.triggered.connect(self.add_example_dataset)
        bids_menu = self.menuBar().addMenu("&BIDS")
        root_action = QAction(
            "&Set BIDS root...",
            parent=self,
            icon=icon("bids_root"),
            statusTip="Select the BIDS dataset used by the input node.",
        )
        root_action.triggered.connect(self.change_bids_root)
        bids_menu.addAction(root_action)
        import_recordings_action = QAction(
            "&Import recordings...", parent=self, icon=icon("import")
        )
        import_recordings_action.triggered.connect(self.import_recordings)
        bids_menu.addAction(import_recordings_action)
        manage_recordings_action = QAction(
            "&Manage recordings...", parent=self, icon=icon("manage")
        )
        manage_recordings_action.triggered.connect(self.manage_recordings)
        bids_menu.addAction(manage_recordings_action)
        bids_menu.addAction(sample_action)
        overview_action = QAction(
            "&Data overview...", parent=self, icon=icon("overview")
        )
        overview_action.triggered.connect(self.show_data_overview)
        bids_menu.addAction(overview_action)
        subjects_directory_action = QAction(
            "FreeSurfer subjects &directory...", parent=self, icon=icon("subjects")
        )
        subjects_directory_action.triggered.connect(self.change_subjects_dir)
        bids_menu.addAction(subjects_directory_action)
        import_subjects_action = QAction(
            "&Import FreeSurfer subjects...", parent=self, icon=icon("brain")
        )
        import_subjects_action.triggered.connect(self.import_freesurfer_subjects)
        bids_menu.addAction(import_subjects_action)
        freeview_action = QAction(
            "Open subject in Free&View...", parent=self, icon=icon("overview")
        )
        freeview_action.triggered.connect(self.show_freeview)
        bids_menu.addAction(freeview_action)
        setup_action = QAction(
            "FreeSurfer &setup...", parent=self, icon=icon("freesurfer")
        )
        setup_action.triggered.connect(self.show_freesurfer_setup)
        bids_menu.addAction(setup_action)
        coreg_action = QAction(
            "&Coregistration...",
            parent=self,
            icon=icon("coregistration"),
            statusTip="Manage head-to-MRI transformations for raw recordings.",
        )
        coreg_action.triggered.connect(self.show_coregistration)
        bids_menu.addAction(coreg_action)
        conditions_action = QAction(
            "&Events and conditions...",
            parent=self,
            icon=icon("conditions"),
            statusTip="Define event IDs and conditions in condition sets.",
        )
        conditions_action.triggered.connect(self.show_conditions)
        bids_menu.addAction(conditions_action)
        derivatives_action = QAction(
            "&Derivative storage...",
            parent=self,
            icon=icon("derivatives"),
            statusTip="Choose dataset-local or separate derivative storage.",
        )
        derivatives_action.triggered.connect(self.change_deriv_root)
        bids_menu.addAction(derivatives_action)
        code_action = QAction(
            "C&ode storage...",
            parent=self,
            icon=icon("derivatives"),
            statusTip="Choose where the dataset settings and pipeline code are saved.",
        )
        code_action.triggered.connect(self.change_code_root)
        bids_menu.addAction(code_action)
        bids_menu.addSeparator()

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
        about_action = QAction(
            "&About mne-nodes",
            parent=self,
            icon=icon("info"),
            statusTip="Show the version, acknowledgments and licenses of mne-nodes.",
            menuRole=QAction.MenuRole.AboutRole,
        )
        about_action.triggered.connect(self.show_about)
        about_menu.addAction(about_action)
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

        # Pipeline Menu
        single_actions.addAction(exit_action)

        # Show the main window
        self.show()

        # Initialize on last opened screen
        screen_name = self.settings.get("screen_name")
        if screen_name is not None:
            for screen in QApplication.screens():
                if screen.name() == screen_name:
                    self.windowHandle().setScreen(screen)
                    break

    def import_freesurfer_subjects(self):
        """Open the FreeSurfer subject importer for the active directory."""
        dialog = FreeSurferImportDialog(self.controller, self)
        dialog.subjects_imported.connect(self._refresh_dataset_inputs)
        dialog.open()

    def show_freeview(self) -> None:
        """Choose a FreeSurfer subject of the dataset to open in FreeView."""
        subjects = self.controller.get_datatype_items("subject")
        if not subjects:
            raise_user_attention(
                "The dataset has no FreeSurfer subjects yet. Import them with BIDS > "
                "Import FreeSurfer subjects... or create them with the recon-all node.",
                message_type="info",
                parent=self,
            )
            return
        FreeViewDialog(self.controller, subjects, self).show()

    def show_freesurfer_setup(self) -> None:
        """Open read-only installation discovery."""
        FreeSurferSetupDialog(self.controller, self).open()

    def _refresh_dataset_inputs(self):
        if self.viewer.input_node is not None:
            self.viewer.input_node.update_widgets()

    def show_coregistration(self):
        """Open the recording coregistration manager."""
        dialog = CoregDialog(self.controller, self)
        dialog.open()
        dialog.update_widgets()

    def show_conditions(self) -> None:
        """Open the event IDs and conditions of the condition sets."""
        ConditionsDialog(self.controller, self).open()

    def show_data_overview(self) -> None:
        """Open the dataset-wide recording and auxiliary-data overview."""
        dialog = DataOverviewDialog(self.controller, self)
        dialog.open()
        dialog.update_widgets()

    def open_documentation(self) -> None:
        """Open the online mne-nodes documentation in the default browser."""
        if not QDesktopServices.openUrl(QUrl(DOCUMENTATION_URL)):
            QMessageBox.warning(
                self,
                "Could not open documentation",
                f"Open {DOCUMENTATION_URL} in a browser to read the documentation.",
            )

    def change_deriv_root(self) -> None:
        """Choose dataset-local or separate storage for processing derivatives."""
        local = ask_user_custom(
            "Where should processing derivatives be stored? "
            "Existing files will not be moved. The FreeSurfer subjects "
            "directory will not change.",
            buttons=["Inside BIDS dataset", "Separate derivatives root"],
            parent=self,
        )
        if local is None:
            return
        root = None
        if not local:
            root = get_user_input(
                "Select/create a separate derivatives root.",
                "folder",
                parent=self,
                cancel_allowed=True,
            )
            if root is None:
                return
        try:
            self.controller.deriv_root = root
        except (OSError, ValueError, RuntimeError):
            ErrorDialog(
                get_exception_tuple(), self, "Could not set derivative storage."
            ).open()
            return
        self.statusBar().showMessage(
            f"Derivatives: {self.controller.deriv_root}. "
            "Existing files have not been moved."
        )
        self.controller.refresh_input_outputs()
        self.retry_controller_setup()

    def change_code_root(self) -> None:
        """Choose where the dataset settings and the pipeline code are saved."""
        local = ask_user_custom(
            "Where should the settings of the dataset and the pipeline code be "
            "saved? Settings already saved in the chosen folder are used, "
            "otherwise the current settings are saved there.",
            buttons=["Inside BIDS dataset", "Separate folder"],
            parent=self,
        )
        if local is None:
            return
        root = None
        if not local:
            root = get_user_input(
                "Select/create a folder for the settings and code.",
                "folder",
                parent=self,
                cancel_allowed=True,
            )
            if root is None:
                return
        try:
            self.controller.code_root = root
        except (OSError, ValueError):
            ErrorDialog(
                get_exception_tuple(), self, "Could not set the code storage."
            ).open()
            return
        self.statusBar().showMessage(f"Settings and code: {self.controller.code_root}")
        self._refresh_dataset_inputs()

    def change_subjects_dir(self) -> None:
        """Choose a FreeSurfer subjects directory for the active BIDS dataset."""
        local = ask_user_custom(
            "Where should FreeSurfer subjects be stored for this dataset? "
            f"Current directory: {self.controller.subjects_dir or 'dataset default'}. "
            "Existing files will not be moved.",
            buttons=["Dataset default", "Choose directory"],
            parent=self,
        )
        if local is None:
            return
        root = None
        if not local:
            root = get_user_input(
                "Select a FreeSurfer subjects directory (containing subject folders).",
                "folder",
                parent=self,
                cancel_allowed=True,
            )
            if root is None:
                return
        try:
            self.controller.subjects_dir = root
        except (OSError, ValueError, RuntimeError):
            ErrorDialog(
                get_exception_tuple(),
                self,
                "Could not set FreeSurfer subjects directory.",
            ).open()
            return
        self.statusBar().showMessage(
            f"FreeSurfer subjects: {os.environ['SUBJECTS_DIR']}. "
            "Existing files have not been moved."
        )
        self._refresh_dataset_inputs()
        self.controller.refresh_input_outputs()
        self.retry_controller_setup()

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
            self.statusBar().showMessage(f"{self.controller.name} is ready.")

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

    def _export_node_sequence(self):
        if self.viewer.input_node is None:
            raise_user_attention("There is no pipeline code to export.", parent=self)
            return None
        try:
            node_sequence = self.viewer.get_node_sequence([self.viewer.input_node])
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
        node_sequence = self._export_node_sequence()
        if node_sequence is None:
            return
        dialog = ExportDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.export_format == "project":
            self._export_project(
                node_sequence,
                reproducible=dialog.reproducible,
                comments=dialog.comments,
            )
        else:
            self._export_code(node_sequence, dialog.export_format, dialog.comments)

    def _export_code(self, node_sequence, export_format: str, comments: bool):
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
            code = generator(self.controller, node_sequence, comments=comments)
            return code.jupyter_notebook if notebook else code.code

        self._write_export(path, content, description)

    def _export_project(self, node_sequence, *, reproducible: bool, comments: bool):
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
                controller=self.controller,
                node_sequence=node_sequence,
                archive_path=archive_path,
                node_config=self.viewer.to_dict(),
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
            install_pip_packages([f"git+{repository_url}"], parent=self)
            # Installed plugins are found through their entry point.
            self.controller.discover_installed_plugins()
        except Exception:  # noqa: BLE001
            ErrorDialog(get_exception_tuple(), self, "Could not add the plugin.").open()
            return
        added = sorted(set(self.controller.plugins) - before)
        if not added:
            raise_user_attention(
                f"{repository_url} was installed, but it contains no new MNE-Nodes "
                "plugin. See Plugins > Manage Plugins for errors.",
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
            QTimer.singleShot(0, lambda: self.import_recordings(paths))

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

    def import_recordings(self, sources: list[Path] | None = None) -> None:
        """Create or extend a source dataset from original recordings."""
        dialog = RecordingImportDialog(self.controller, self)
        if sources:
            QTimer.singleShot(0, dialog, lambda: dialog.add_sources(sources))
        dialog.exec()

    def manage_recordings(self) -> None:
        """Relabel or remove recordings of the current dataset."""
        RecordingEditorDialog(self.controller, self).exec()

    def add_example_dataset(self) -> None:
        """Choose an example dataset, write it to a folder and select it."""
        key = choose_example_dataset(self.settings, self)
        if key is None:
            return
        dataset = EXAMPLE_DATASETS[key]
        root = example_dataset_root(self.settings, key)
        if not dataset.is_complete(root):
            folder = get_user_input(
                f"Select an empty folder for the {dataset.title}", "folder", parent=self
            )
            if folder is None:
                return
            root = Path(folder)
            if not dataset.can_write_to(root):
                raise_user_attention(
                    f"{root} contains other files. Please choose an empty folder.",
                    parent=self,
                )
                return
        try:
            prepare_example_dataset(self.settings, self, key, root)
        except Exception:  # noqa: BLE001
            title = f"Could not load the {dataset.title}"
            ErrorDialog(get_exception_tuple(), self, title).exec()
            return
        self.controller.bids_root = root
        self.retry_controller_setup()

    def change_bids_root(self):
        """Choose a dataset using the same cancelable action as the input node."""
        # Without a loaded graph, the input node would be created on a locked canvas.
        if self.viewer.graph_loaded:
            self.viewer.input_node.input_widget.set_root()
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
        # Persist screen info
        self.settings.set("screen_name", self.screen().name())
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
