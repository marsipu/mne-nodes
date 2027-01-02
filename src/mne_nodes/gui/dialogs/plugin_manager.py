import sys
from functools import partial
from importlib.metadata import PackageNotFoundError
from pathlib import Path

from packaging.utils import canonicalize_name
from qtpy.QtCore import QSize, Qt
from qtpy.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.exception_handling import get_exception_tuple
from mne_nodes.backend.package_utils import install_local_plugin, uninstall_pip_packages
from mne_nodes.backend.plugin_package import (
    copy_plugin_source,
    get_plugin_source,
    initialize_plugin_repository,
    is_editable_distribution,
    plugin_source_is_installed,
    project_distribution,
)
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.plugin_package_dialog import request_package_metadata
from mne_nodes.gui.dialogs.plugin_test_dialog import PluginTestDialog
from mne_nodes.gui.dialogs.user_interaction import (
    ask_user,
    get_user_input,
    raise_user_attention,
)
from mne_nodes.gui.function_widgets import FunctionImporter
from mne_nodes.gui.gui_theme import font_points
from mne_nodes.gui.gui_utils import add_close_button, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.logger import logger

_STATUS_COLORS = {
    "enabled": "#16a34a",
    "disabled": "#64748b",
    "removed": "#64748b",
    "not loaded": "#d97706",
    "error": "#dc2626",
}


def _rgb(color: str) -> str:
    """Convert ``#rrggbb`` to a comma-separated RGB string for stylesheets."""
    return ", ".join(str(int(color[i : i + 2], 16)) for i in (1, 3, 5))


class PluginManagerDlg(QDialog):
    """Manage registered and discoverable installed plugins in one dialog.

    Each plugin entry shows its name, type and status (enabled/disabled)
    alongside action buttons:

    * **Disable / Enable** – toggles loading of the plugin on future
      sessions of this device without removing it from the project config.
    * **Remove** – unregisters the plugin from the project without deleting
        its files or uninstalling its distribution.
    * **Add** – registers a removed plugin again whose distribution is installed.
    * **Edit** opens local source and configuration; installed distributions
      without editable source offer **Copy to edit** instead.
    * **Make Package** turns a plugin folder into an installable project.
    * **Test** runs the standard test of plugins for a local package project.
    * **Uninstall** removes an installed distribution using pip.

    Parameters
    ----------
    parent_widget : QWidget
        Parent widget.
    controller : Controller
        The application controller.
    """

    def __init__(self, parent_widget, controller):
        super().__init__(parent_widget)
        self.ct = controller
        self.setWindowTitle("Manage Plugins")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(fit_to_window(self, preferred=QSize(760, 560)))
        self._build_ui()
        self.open()

    def _build_ui(self):
        outer_layout = QVBoxLayout(self)
        outer_layout.setSpacing(10)
        header = QHBoxLayout()
        description = QLabel(
            "Installed plugins are discovered and enabled automatically, except "
            "those you disabled or removed."
        )
        description.setWordWrap(True)
        header.addWidget(description, stretch=1)
        refresh_bt = QPushButton(icon("refresh"), "Refresh")
        refresh_bt.setToolTip("Search the Python environment for new plugins.")
        refresh_bt.clicked.connect(self._discover_plugins)
        header.addWidget(refresh_bt)
        outer_layout.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        self._rows_layout = QVBoxLayout(container)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(8)
        self._rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(container)
        outer_layout.addWidget(scroll)

        self._discover_plugins()

        add_close_button(self, outer_layout)

    def _refresh_rows(self):
        """Clear and rebuild the plugin rows from the current controller state."""
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()

        plugin_meta = self.ct.get("plugin_meta", {})
        disabled_plugins = set(self.ct.settings.get("disabled_plugins", []))

        if not plugin_meta and not self.ct.installed_plugins:
            self._rows_layout.addWidget(QLabel("No plugins found."))

        for plugin_name, meta in plugin_meta.items():
            self._rows_layout.addWidget(
                self._make_row(plugin_name, meta, plugin_name in disabled_plugins)
            )
        removed_plugins = self.ct.get("removed_plugins", [])
        for record in self.ct.installed_plugins.values():
            name = record.get("plugin_name")
            if name in plugin_meta:
                continue
            if name in removed_plugins:
                card, actions = self._card(
                    name,
                    "removed",
                    "",
                    f"{record['distribution_name']} {record.get('version', '')}".strip(),
                    [],
                )
                add_bt = QPushButton(icon("enable"), "Add", card)
                add_bt.setToolTip("Add this plugin to the pipeline again.")
                add_bt.clicked.connect(
                    lambda _checked, pn=name: self._restore_plugin(pn)
                )
                actions.addWidget(add_bt)
                self._add_uninstall_button(card, actions, record["distribution_name"])
                self._rows_layout.addWidget(card)
            elif "error" in record:
                card, actions = self._card(
                    record["entry_point_name"],
                    "error",
                    "Nodes unavailable",
                    f"Installed package: {record['distribution_name']} "
                    f"{record.get('version', '')}".strip(),
                    [record["error"]],
                )
                self._add_uninstall_button(card, actions, record["distribution_name"])
                self._rows_layout.addWidget(card)

    def _discover_plugins(self) -> None:
        try:
            self.ct.discover_installed_plugins()
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not discover installed plugins."
            ).open()
        self._refresh_rows()

    @staticmethod
    def _pill(text: str, color: str, name: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        # A translucent tint keeps the pill readable on light and dark themes.
        label.setStyleSheet(
            f"QLabel#{name} {{ color: {color}; "
            f"background-color: rgba({_rgb(color)}, 38); "
            f"border: 1px solid rgba({_rgb(color)}, 110); border-radius: 9px; "
            "padding: 1px 9px; font-weight: 600; }"
        )
        return label

    def _card(
        self, title: str, status: str, node_text: str, details: str, errors: list[str]
    ) -> tuple[QFrame, QHBoxLayout]:
        color = _STATUS_COLORS[status]
        card = QFrame()
        card.setObjectName("plugin_card")
        card.setProperty("plugin_name", title)
        card.setStyleSheet(
            "QFrame#plugin_card { border: 1px solid palette(mid); "
            f"border-left: 4px solid {color}; border-radius: 6px; }}"
        )
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        name = QLabel(title)
        name.setObjectName("plugin_title")
        name.setStyleSheet(f"font-size: {font_points(11):g}pt; font-weight: 600;")
        header.addWidget(name)
        header.addWidget(self._pill(status, color, "plugin_status"))
        header.addStretch()
        count = QLabel(node_text)
        count.setObjectName("plugin_node_count")
        count.setStyleSheet("color: palette(placeholder-text);")
        header.addWidget(count)
        layout.addLayout(header)

        info = QLabel(details)
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(info)
        for error in errors:
            error_label = QLabel(error)
            error_label.setWordWrap(True)
            error_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            error_label.setStyleSheet(f"color: {color};")
            layout.addWidget(error_label)

        actions = QHBoxLayout()
        actions.addStretch()
        layout.addLayout(actions)
        return card, actions

    def _make_row(self, plugin_name: str, meta: dict, is_disabled: bool) -> QFrame:
        plugin_type = meta.get("plugin_type", "unknown")
        loaded = plugin_name in self.ct.plugins
        status = "disabled" if is_disabled else "enabled" if loaded else "not loaded"

        registrations = [
            record
            for record in self.ct.installed_plugins.values()
            if record.get("plugin_name") == plugin_name
        ]
        errors = [record["error"] for record in registrations if "error" in record]
        if plugin_name in self.ct.missing_plugins and not loaded:
            errors.append(self.ct.missing_plugins[plugin_name])
        if errors and not is_disabled and not loaded:
            status = "error"
        installed = bool(registrations)
        paths = self.ct.plugin_paths(plugin_name)
        if installed:
            details = " · ".join(
                f"{record['distribution_name']} {record['version']}"
                for record in registrations
            )
        else:
            config_path = paths.get("config_path")
            source = Path(config_path).name if config_path else meta.get("module_name")
            details = f"{plugin_type.capitalize()} plugin"
            if meta.get("version"):
                details += f" {meta['version']}"
            if source:
                details += f" · {source}"
        tooltip = None
        try:
            node_count = self.ct.plugin_node_count(plugin_name)
            node_text = f"Nodes: {node_count}"
        except (OSError, ValueError, TypeError, KeyError) as error:
            logger.warning("Cannot count nodes for %s: %s", plugin_name, error)
            node_text = "Nodes: unavailable"
            tooltip = str(error)
        card, actions = self._card(
            plugin_name, status, node_text, details, errors if not loaded else []
        )
        if tooltip:
            card.findChild(QLabel, "plugin_node_count").setToolTip(tooltip)
        if paths.get("config_path"):
            card.setToolTip(str(paths["config_path"]))

        edit_bt = QPushButton(icon("edit"), "Edit...", card)
        try:
            source = get_plugin_source(paths)
        except (OSError, ValueError, TypeError) as error:
            edit_bt.setEnabled(False)
            edit_bt.setToolTip(str(error))
        else:
            if source.project_root is None and not source.installed:
                package_bt = QPushButton(icon("package"), "Make Package...", card)
                package_bt.setToolTip(
                    "Create an installable Python project from this plugin folder, "
                    "e.g. to publish it on PyPI."
                )
                package_bt.clicked.connect(
                    lambda _checked, pn=plugin_name: self._make_package(pn)
                )
                actions.addWidget(package_bt)
            if not source.installed:
                test_bt = QPushButton(icon("test"), "Test...", card)
                test_bt.setToolTip(
                    "Run all nodes of this plugin with public data. Plugins have to "
                    "pass this test to be published."
                )
                if getattr(sys, "frozen", False):
                    test_bt.setEnabled(False)
                    test_bt.setToolTip(
                        "The standalone application cannot test plugins. Install "
                        "MNE-Nodes into a Python environment to test them."
                    )
                test_bt.clicked.connect(
                    lambda _checked, pn=plugin_name: self._test_plugin(pn)
                )
                actions.addWidget(test_bt)
            if source.installed:
                edit_bt.setEnabled(False)
                edit_bt.setToolTip(
                    "Only local or editable plugin sources can be edited directly."
                )
                copy_bt = QPushButton(icon("copy"), "Copy to edit...", card)
                copy_bt.clicked.connect(
                    lambda _checked, pn=plugin_name: self._edit_plugin(pn)
                )
                actions.addWidget(copy_bt)
        edit_bt.clicked.connect(lambda _checked, pn=plugin_name: self._edit_plugin(pn))
        actions.addWidget(edit_bt)

        enable = is_disabled or not loaded
        toggle_bt = QPushButton(
            icon("enable" if enable else "disable"),
            "Enable" if enable else "Disable",
            card,
        )
        toggle_bt.clicked.connect(
            lambda _checked, pn=plugin_name, dis=is_disabled or not loaded: (
                self._toggle_plugin(pn, dis)
            )
        )
        actions.addWidget(toggle_bt)

        remove_bt = QPushButton(icon("delete"), "Remove", card)
        remove_bt.clicked.connect(
            lambda _checked, pn=plugin_name: self._remove_plugin(pn)
        )
        actions.addWidget(remove_bt)
        for distribution in dict.fromkeys(
            record["distribution_name"] for record in registrations
        ):
            self._add_uninstall_button(card, actions, distribution)

        return card

    def _add_uninstall_button(
        self, card: QFrame, actions: QHBoxLayout, distribution_name: str
    ) -> None:
        button = QPushButton(icon("uninstall"), "Uninstall...", card)
        button.setToolTip(
            f"Uninstall {distribution_name} from this Python environment."
        )
        button.clicked.connect(
            lambda _checked, name=distribution_name: self._uninstall_distribution(name)
        )
        actions.addWidget(button)

    def _uninstall_distribution(self, distribution_name: str) -> None:
        question = (
            f"Uninstall package '{distribution_name}' from this Python environment "
            "using uv or pip?\nAll plugins supplied by this package will be unavailable, "
            "and their active nodes will be removed. Other software using this "
            "environment may also be affected. Local editable source files "
            "will not be deleted."
        )
        if not ask_user(question, parent=self):
            return
        try:
            registrations = {
                identity: record
                for identity, record in self.ct.installed_plugins.items()
                if canonicalize_name(record["distribution_name"])
                == canonicalize_name(distribution_name)
            }
            plugin_meta = self.ct.get("plugin_meta", {})
            plugins_to_remove = set()
            for record in registrations.values():
                name = record.get("plugin_name")
                if name not in plugin_meta:
                    continue
                if plugin_meta[name].get("plugin_type") == "path":
                    paths = self.ct.plugin_paths(name)
                    if not any(
                        plugin_source_is_installed(Path(paths[key]))
                        for key in ("config_path", "script_path")
                        if paths.get(key)
                    ):
                        continue
                plugins_to_remove.add(name)
            uninstall_pip_packages([distribution_name], parent=self)
            for name in plugins_to_remove:
                # Installing the package again adds the plugin again.
                self.ct.remove_plugin(name, remember=False)
            for identity in registrations:
                self.ct.installed_plugins.pop(identity, None)
            self.ct.discover_installed_plugins()
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not uninstall the plugin package."
            ).open()
        self._refresh_rows()

    def _make_package(self, plugin_name: str) -> None:
        """Copy a plugin folder into a new project and register the copy."""
        try:
            source = get_plugin_source(self.ct.plugin_paths(plugin_name))
            metadata = request_package_metadata(source.script_path.stem, self)
            if metadata is None:
                return
            destination = get_user_input(
                "Choose an empty folder for the new package project. The plugin "
                "folder stays unchanged.",
                input_type="folder",
                parent=self,
            )
            if destination is None:
                return
            project_root = Path(destination).resolve()
            package = copy_plugin_source(source, project_root, metadata)
            if metadata.initialize_git:
                initialize_plugin_repository(project_root, metadata.initial_branch)
            if metadata.install_package:
                install_local_plugin(
                    project_root, editable=metadata.editable_install, parent=self
                )
            # Use the package from now on instead of the old folder.
            if plugin_name in self.ct.settings.get("disabled_plugins", []):
                self.ct.register_plugin(
                    plugin_name,
                    {
                        "plugin_type": "path",
                        "config_path": package.config_path,
                        "script_path": package.script_path,
                    },
                )
            else:
                self.ct.load_plugin_path(package.config_path)
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not create the plugin package."
            ).open()
        self._refresh_rows()

    def _test_plugin(self, plugin_name: str) -> None:
        """Run the standard test for the package project of a plugin."""
        try:
            project = get_plugin_source(self.ct.plugin_paths(plugin_name)).project_root
            name = project_distribution(project) if project is not None else None
            if name is None:
                raise_user_attention(
                    "Only package projects can be tested, whose pyproject.toml "
                    f"contains a name. Create one for '{plugin_name}' with "
                    "Make Package... first.",
                    "info",
                    parent=self,
                )
                return
            try:
                editable = is_editable_distribution(name)
                reason = "is installed as a copy, which can differ from your files"
            except PackageNotFoundError:
                editable = False
                reason = "is not installed in this Python environment"
            if not editable:
                if not ask_user(
                    f"The test needs the installed package, but '{name}' {reason}. "
                    f"Install it from {project} now? It is linked to this folder "
                    "(editable), so that your changes are used.",
                    parent=self,
                ):
                    return
                install_local_plugin(project, parent=self)
            PluginTestDialog(project, name, self)
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not test the plugin."
            ).open()

    def _edit_plugin(self, plugin_name: str) -> None:
        editor = None
        try:
            source = get_plugin_source(self.ct.plugin_paths(plugin_name))
            copied = False
            metadata = None
            git_pending = False
            install_pending = False
            if source.installed:
                if not ask_user(
                    "This plugin is installed in the Python environment. "
                    "Create a local package copy to edit instead? "
                    "The installed files will not be modified.",
                    parent=self,
                ):
                    return
                metadata = request_package_metadata(source.script_path.stem, self)
                if metadata is None:
                    return
                destination = get_user_input(
                    "Choose a project root for the local plugin copy.",
                    input_type="folder",
                    parent=self,
                )
                if destination is None:
                    return
                project_root = Path(destination).resolve()
                source = copy_plugin_source(source, project_root, metadata)
                copied = True
                git_pending = metadata.initialize_git
                install_pending = metadata.install_package

            def saved(_config_path: Path) -> None:
                nonlocal git_pending, install_pending
                if metadata is not None and source.project_root is not None:
                    if git_pending:
                        initialize_plugin_repository(
                            source.project_root, metadata.initial_branch
                        )
                        git_pending = False
                    if install_pending:
                        install_local_plugin(
                            source.project_root,
                            editable=metadata.editable_install,
                            parent=self,
                        )
                        install_pending = False
                disabled = plugin_name in self.ct.settings.get("disabled_plugins", [])
                if copied:
                    if disabled:
                        self.ct.register_plugin(
                            plugin_name,
                            {
                                "plugin_type": "path",
                                "config_path": source.config_path,
                                "script_path": source.script_path,
                            },
                        )
                    else:
                        self.ct.load_plugin_path(source.config_path)
                elif not disabled:
                    self.ct.reload_plugins(plugin_name)
                self._refresh_rows()

            editor = FunctionImporter(
                parent=self,
                source=source,
                on_saved=saved,
                register_on_save=copied,
                on_renamed=partial(self.ct.follow_renamed_functions, plugin_name),
            )
            editor.open()
        except Exception:  # noqa: BLE001
            if editor is not None:
                editor.deleteLater()
            ErrorDialog(
                get_exception_tuple(), self, "Could not edit the plugin."
            ).open()

    def _toggle_plugin(self, plugin_name: str, currently_disabled: bool):
        try:
            if currently_disabled:
                self.ct.enable_plugin(plugin_name)
                logger.info(f"Plugin '{plugin_name}' enabled.")
            else:
                self.ct.disable_plugin(plugin_name)
                logger.info(f"Plugin '{plugin_name}' disabled.")
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not change plugin status."
            ).open()
        self._refresh_rows()

    def _remove_plugin(self, plugin_name: str):
        question = (
            f"Remove plugin '{plugin_name}' from this project?\n"
            "The plugin files and installed package will not be changed. The "
            "plugin stays removed until you add it again."
        )
        if not ask_user(question):
            return
        self.ct.remove_plugin(plugin_name)
        self._refresh_rows()

    def _restore_plugin(self, plugin_name: str) -> None:
        try:
            self.ct.restore_plugin(plugin_name)
        except Exception:  # noqa: BLE001
            ErrorDialog(get_exception_tuple(), self, "Could not add the plugin.").open()
        self._refresh_rows()
