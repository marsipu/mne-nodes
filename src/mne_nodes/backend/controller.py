import ast
import builtins
import html
import json
import keyword
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable
from contextlib import suppress
from copy import copy, deepcopy
from importlib import import_module
from importlib.util import find_spec, module_from_spec, spec_from_file_location
from inspect import getsourcefile, getsourcelines, unwrap
from os.path import isfile
from pathlib import Path, PureWindowsPath
from time import perf_counter
from types import ModuleType
from typing import Any
from uuid import uuid4

import mne
from filelock import FileLock, Timeout
from ijson import JSONError
from mne_bids import (
    BIDSPath,
    get_bids_path_from_fname,
    get_datatypes,
    get_entity_vals,
    read_raw_bids,
)
from mne_bids.config import ALLOWED_DATATYPE_EXTENSIONS
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

import mne_nodes
from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.code_node import code_meta, code_nodes
from mne_nodes.backend.conditions import (
    ALL_TRIALS,
    Condition,
    ConditionResults,
    ConditionSet,
    all_conditions,
    call_per_condition,
    condition_label,
    condition_names,
    condition_parameter,
    condition_sets,
    recording_conditions,
    recording_event_id,
    recording_event_id_changes,
    select_conditions,
    selection_entries,
    split_entry,
)
from mne_nodes.backend.controller_signals import ControllerSignals
from mne_nodes.backend.coregistration import find_trans
from mne_nodes.backend.data_types import ports_match
from mne_nodes.backend.dataset_profile import (
    PROFILE_NAME,
    merge_legacy_config,
    profile_path,
    read_profile,
    write_profile,
)
from mne_nodes.backend.empty_room import find_empty_room
from mne_nodes.backend.events import changed_event_id, events_from_raw, read_event_id
from mne_nodes.backend.exception_handling import SetupCanceled
from mne_nodes.backend.execution import build_command
from mne_nodes.backend.fif_header import read_recording_info
from mne_nodes.backend.freesurfer import (
    ExternalError,
    discover_freesurfer,
    find_freesurfer_subjects,
    freesurfer_nodes,
    run_freesurfer_function,
    run_freesurfer_subprocess,
    stream_subprocess,
)
from mne_nodes.backend.function_conflicts import (
    can_ask_user,
    resolve_function_conflicts,
)
from mne_nodes.backend.function_meta import (
    api_url,
    docstring_descriptions,
    docstring_overview,
    docstring_summary,
    expand_function_meta,
    is_subjects_dir,
    pop_plugin_format,
)
from mne_nodes.backend.function_parser import fallback_default
from mne_nodes.backend.held_plots import show_plots
from mne_nodes.backend.html_report import report_nodes
from mne_nodes.backend.io import TypedJSONEncoder, load_json
from mne_nodes.backend.io_registry import (
    IO_KINDS,
    IOMatch,
    find_io_function,
    io_functions,
    resolve_function_object,
)
from mne_nodes.backend.package_utils import (
    RENAMED_PLUGINS,
    find_plugin_entry_point,
    get_plugin_entry_points,
    unload_plugin_modules,
    update_pip_packages,
)
from mne_nodes.backend.pipeline_utils import delete_closed_windows, wait_for_plots
from mne_nodes.backend.plot_images import close_kept_plots
from mne_nodes.backend.plot_views import (
    DATA,
    PLOT_NODE,
    VIEW,
    data_type,
    is_plot_node_name,
    is_view,
    plot_nodes,
    type_views,
    view_function,
    view_meta,
    view_title,
    view_types,
)
from mne_nodes.backend.plugin_package import (
    FunctionSource,
    check_plugin_import_name,
    find_plugin_config,
    get_plugin_source,
    is_editable_distribution,
    plugin_source_is_installed,
    plugin_version,
)
from mne_nodes.backend.provenance import Provenance, condition_paths, fingerprint
from mne_nodes.backend.settings import Settings
from mne_nodes.gui.dialogs.user_interaction import (
    ask_user,
    ask_user_custom,
    get_user_input,
    raise_user_attention,
)
from mne_nodes.logger import logger

# Raise it, with a migration on loading, when older pipeline files need one.
# Version 2 stores the settings of the dataset with it, see dataset_profile.py.
PIPELINE_FORMAT_VERSION = 2


# How a node processes a dataset, if the pipeline has several: with the same
# parameters as for others, with its own ones, or not at all
SAME, OWN, SKIP = "same", "own", "skip"
# The node uses the data of all datasets together, see joint_datasets.py
JOINT = "joint"

# Classes of nodes named after their function in pipeline files
NODE_CLASSES = ("FunctionNode", "CommandNode", "PlotNode", "CodeNode")


def builtin_nodes() -> dict[str, dict[str, Any]]:
    """Return the configuration of the nodes which are part of mne-nodes."""
    return {**freesurfer_nodes(), **report_nodes(), **plot_nodes(), **code_nodes()}


# Settings stored in the dataset profile instead of the pipeline file
profile_defaults = {
    "selected_inputs": {},  # BIDS entity values as keys for lists
    "custom_groups": {},
    # Event IDs and conditions per recording selection, see conditions.py
    "conditions": [],
    "coreg_subjects": {},
}
default_config = {
    # BIDS
    "group_by": "subject",
    "bids_dataset_name": None,  # Cached BIDS dataset name from dataset_description.json
    # Parameters
    "parameters": {},
    "allow_mixed_parameters": False,
    # Pipelined Configuration
    "overwrite": False,
    "shutdown": False,
    # Plugins: type, identity and version. Their paths are device settings.
    "plugin_meta": {},
    "removed_plugins": [],  # Not added again when they are found installed
    "function_aliases": {},
    # Nodes
    "node_config": {"nodes": {}, "connections": {}},
}


PLUGIN_SOURCE_KEYS = ("config_path", "script_path")
BIDS_ROOT_RESET_MESSAGE = (
    "When you change the BIDS-root, the output-folder settings will be reset. "
    "Input selections, custom groups, FreeSurfer subject mappings and conditions "
    "are stored with each dataset and are used again with it. Existing files "
    "will not be moved. Do you want to proceed?"
)


def _comparable_version(version: str) -> Version | str:
    """Parse a version without its local part, which e.g. marks dirty builds."""
    try:
        return Version(Version(version).public)
    except InvalidVersion:
        return version


def _source_names(module_name: str) -> set[str]:
    """Return names that the source of a module defines, without importing it.

    The set is empty for modules that are already imported or without source, and
    for those that need a package which is not installed.
    """
    if module_name in sys.modules:
        return set()
    try:
        spec = find_spec(module_name)
    except ImportError:
        return set()
    if spec is None or not spec.has_location:
        return set()
    path = Path(spec.origin)
    if path.suffix != ".py" or not path.is_file():
        return set()
    names = set()
    packages = set()
    for node in ast.parse(path.read_bytes()).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.ImportFrom) and node.level:
            names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            packages.add(node.module.split(".")[0])
        elif isinstance(node, ast.Import):
            packages.update(alias.name.split(".")[0] for alias in node.names)
    if any(name not in sys.modules and find_spec(name) is None for name in packages):
        return set()
    return names


def _defer_functions(plugin: ModuleType, modules: dict[str, str]) -> None:
    """Import functions into *plugin* from their modules when first accessed.

    Large packages load their modules lazily, too. Importing all of them just to
    register their functions would slow down the start of the application.
    """

    def __getattr__(name: str) -> Any:
        if name not in modules:
            raise AttributeError(
                f"module {plugin.__name__!r} has no attribute {name!r}"
            )
        function = getattr(import_module(modules[name]), name)
        setattr(plugin, name, function)
        return function

    __getattr__.deferred = True
    plugin.__getattr__ = __getattr__


class MissingPluginError(LookupError):
    """A registered plugin is not available in this Python environment."""


class Controller:
    """This is the central organizing structure of a mne-nodes project.
    It stores all (device-independent) information, to change project set another config_path.

    Parameters
    ----------
    config_path : str or Path, optional
        Path to the config-file.
    settings : Settings, optional
        Settings object to use for device-dependent settings.
    """

    raw_datatypes: tuple[str, ...] = ("eeg", "meg", "ieeg")
    # The key of a further dataset of the pipeline, see dataset_controller.py
    dataset_key: str | None = None

    def __init__(
        self, config_path: str | Path | None = None, settings: Settings | None = None
    ):
        self.settings = settings or Settings()
        # The GUI subscribes to these; the controller never calls widgets.
        self.signals = ControllerSignals()
        # The controllers of further datasets by key, see dataset_controller.py
        self._datasets: dict[str, Controller] = {}
        # These hidden attributes should not be set directly
        self._config = deepcopy(default_config)
        self._config_path: Path | None = None
        # A pipeline file that could not be read is never written over.
        self._unreadable_config: Path | None = None
        # The last pipeline file found to be saved by a newer version
        self._newer_config: Path | None = None
        # The settings stored with the dataset, see dataset_profile.py
        self._profile: dict[str, Any] | None = None
        self._profile_root: Path | None = None
        self._profile_dirty = False
        # Profiles that could not be read are never written over.
        self._unreadable_profile: Path | None = None
        self._unwritable_profile: Path | None = None
        # Changes are kept in memory only, e.g. during the welcome tour.
        self._profile_in_memory = False
        self._paths_config_path = self._as_path(self.settings.get("config_path"))
        self._bids_root_confirmation_pending = False
        self._config_lock = None
        self._last_load = 0
        self._local_set = False
        self.plugins = {}
        # Source files of installed plugins, found again in each session
        self.package_plugin_paths: dict[str, dict[str, Any]] = {}
        # Functions of plugins, which replace built-in nodes of the same name
        self.function_meta = builtin_nodes()
        # Metadata of plot nodes by view, with the plugin function it was made from
        self._plot_metas: dict[str, tuple] = {}
        # Built-in read/write functions, which are not shown as nodes
        self.io_meta = io_functions()
        self.installed_plugins: dict[str, dict[str, Any]] = {}
        # Registered plugins whose package is not installed, with the reason
        self.missing_plugins: dict[str, str] = {}
        self.lock_timeout = 5  # seconds
        self.disk_interval = 10  # seconds
        # raw datatypes
        self.raw_types = list(self.raw_datatypes)
        self.non_selectable_datatypes = [
            "event_id",
            "events",
            "info",
            "trans",
            "raw_er",
            "anat",
        ]
        # possible scopes for grouping and selection
        self.scopes = ["subject", "session", "run", "task", "custom"]
        self._process_count = 0
        # Initialize config_path here without prompting. Interactive setup is
        # handled explicitly via ensure_* methods after QApplication startup.
        self._initialize_startup_config_path(config_path)
        self._update_subjects_dir_env()
        # Also discovers installed plugins, which need no pipeline.
        self.load_recent_plugins()

    ####################################################################################
    # Initialization and Properties
    ####################################################################################
    @property
    def config_path(self) -> Path | None:
        """Path to the config-file."""
        if self._config_path is not None:
            return self._config_path
        return self._setting_file("config_path")

    def _resolve_startup_config_path(self, config_path: Any) -> Path | None:
        startup_path = config_path
        if startup_path is None:
            startup_path = self.settings.get("config_path", default=None)
        startup_path = self._as_path(startup_path)
        if startup_path is None:
            return None
        if startup_path.is_file():
            return startup_path
        logger.warning(f"Config file {startup_path} does not exist!")
        return None

    def _initialize_startup_config_path(self, config_path: Any) -> None:
        startup_path = self._resolve_startup_config_path(config_path)
        if startup_path is not None:
            self._set_config_path(
                startup_path,
                reprompt_on_none=False,
                interactive=False,
                load_plugins=False,
            )

    def _prompt_config_path(self) -> Path:
        ans = ask_user_custom(
            "Do you want to create a new pipeline-file or use an existing one?",
            buttons=("Create new", "Use existing"),
            close_on_cancel=True,
        )
        if ans is None:  # user cancelled
            logger.info("User canceled, closing app.")
            sys.exit(0)
        if ans:
            logger.info("Creating new pipeline file.")
            name, config_path = self._prompt_pipeline_path("Save the new pipeline file")
            if config_path is None:
                raise RuntimeError("Pipeline path initialization failed.")
            config = {"name": name, **deepcopy(default_config)}
            with open(config_path, "w", encoding="utf-8") as file:
                json.dump(config, file, indent=4, cls=TypedJSONEncoder)
                logger.info(f"New pipeline file created at:\n{config_path}")
            return config_path

        logger.info("Using existing pipeline file.")
        config_path = self._as_path(
            get_user_input(
                "Please enter the path to an existing pipeline file",
                input_type="file",
                file_filter="JSON files (*.json)",
                exit_on_cancel=True,
            )
        )
        if config_path is None:
            raise RuntimeError("Pipeline path initialization failed.")
        logger.info(f"Pipeline file successfully loaded from:\n{config_path}")
        return config_path

    def _pipeline_name_to_path(
        self, pipeline_name: str, folder: Path | None = None
    ) -> Path:
        name = str(pipeline_name).strip()
        if name == "":
            raise RuntimeError("Pipeline name cannot be empty.")
        folder = folder or (
            self._config_path.parent if self._config_path is not None else Path.cwd()
        )
        return folder / f"{name}_pipeline.json"

    def _prompt_pipeline_path(self, message: str) -> tuple[str | None, Path | None]:
        config_path = self._as_path(
            get_user_input(
                message,
                input_type="file_new",
                file_filter="JSON files (*.json)",
                default_suffix="json",
                cancel_allowed=True,
            )
        )
        if config_path is None:
            return None, None
        return config_path.stem, config_path

    def _normalize_config_path(self, config_path: Any) -> Path:
        config_path = self._as_path(config_path)
        if config_path is None:
            raise RuntimeError("Failed to resolve pipeline file path.")
        if config_path.is_dir():
            name = self.get("name", None)
            if not isinstance(name, str) or name.strip() == "":
                raise RuntimeError("Pipeline name is required when selecting a folder.")
            return self._pipeline_name_to_path(name, config_path)
        return config_path

    def _activate_config_path(self, config_path: Any, keep_graph: bool = False) -> Path:
        config_path = self._normalize_config_path(config_path)
        config_path.parent.mkdir(parents=True, exist_ok=True)
        if self._paths_config_path != config_path:
            # The shown graph belongs to the previous pipeline.
            if not keep_graph:
                self.signals.pipeline_switched.emit()
                for dataset in self._datasets.values():
                    dataset._save_profile()
                self._datasets = {}
            self.settings.set("deriv_root", None)
            self._bids_root_confirmation_pending = (
                self._paths_config_path is not None and self.bids_root is not None
            )
        self._paths_config_path = config_path
        self._config_path = config_path
        self._config_lock = FileLock(config_path.with_suffix(".lock"))
        self.settings.set("config_path", config_path)
        return config_path

    def _apply_config_path(
        self,
        config_path: Path,
        *,
        interactive: bool = True,
        load_plugins: bool = True,
        prepare_bids_root: Callable[[], None] | None = None,
    ) -> None:
        config_path = self._activate_config_path(config_path)
        if config_path.is_file():
            self.load(plugins=load_plugins)
        else:
            self.flush()
        self._confirm_config_bids_root(interactive=interactive)
        if prepare_bids_root is not None:
            prepare_bids_root()

    def _set_config_path(
        self,
        value: Any,
        *,
        reprompt_on_none: bool = False,
        interactive: bool = True,
        load_plugins: bool = True,
    ) -> Path:
        config_path = self._set_setting_file(
            key="config_path",
            value=value,
            prompt=self._prompt_config_path,
            missing_message=(
                "Config file {path} does not exist! If you moved from another "
                "device, please select/create the correct config-file."
            ),
            reprompt_on_none=reprompt_on_none,
        )
        self._apply_config_path(
            config_path, interactive=interactive, load_plugins=load_plugins
        )
        return config_path

    @config_path.setter
    def config_path(self, value):
        """Set the path to the config-file (respects interactive mode)."""
        self._set_config_path(value, reprompt_on_none=True)

    @property
    def config_lock(self):
        if self._config_lock is None:
            raise RuntimeError(
                "Config path is not initialized. Call ensure_config_path() first."
            )
        return self._config_lock

    def close_pipeline(self) -> None:
        """Forget the active pipeline file without saving it."""
        self._config_path = None
        self._config_lock = None
        self._datasets = {}
        self._config = deepcopy(default_config)
        self._last_load = 0
        self._local_set = False
        self.settings.set("config_path", None)

    @staticmethod
    def _as_path(value: Any) -> Path | None:
        if value is None:
            return None
        if isinstance(value, (str, os.PathLike, Path)):
            return Path(value)
        return None

    def _setting_folder(self, key: str) -> Path | None:
        path_value = self._as_path(self.settings.get(key, None))
        if path_value is not None and path_value.is_dir():
            return path_value
        return None

    def _setting_file(self, key: str) -> Path | None:
        path_value = self._as_path(self.settings.get(key, None))
        if path_value is not None and path_value.is_file():
            return path_value
        return None

    @staticmethod
    def _validate_existing_dir(value: Any, *, key: str) -> Path:
        path_value = Controller._as_path(value)
        if path_value is None or not path_value.is_dir():
            raise ValueError(f"Path {value} does not exist for '{key}'!")
        return path_value

    def _prompt_path(self, prompt: str) -> Path:
        selected_path = self._as_path(
            get_user_input(prompt, "folder", cancel_allowed=False)
        )
        if selected_path is None:
            raise RuntimeError("Failed to initialize required path.")
        return selected_path

    @staticmethod
    def _writable(folder: Path) -> bool:
        """Return whether files can be created in ``folder``, created if needed."""
        try:
            folder.mkdir(parents=True, exist_ok=True)
            # os.access doesn't tell it for folders on Windows.
            with tempfile.TemporaryFile(dir=folder):
                pass
        except OSError:
            return False
        return True

    def _choose_writable_folder(self, message: str) -> Path:
        """Ask for a folder replacing one that can't be written.

        Raises ``SetupCanceled`` if the user cancels.
        """
        logger.warning(message)
        while True:
            folder = self._as_path(
                get_user_input(f"{message} Select/create another folder.", "folder")
            )
            if folder is None:
                raise SetupCanceled(message)
            if self._writable(folder):
                return folder
            message = f"mne-nodes can't write to {folder} either."

    def _ensure_setting_path(
        self, *, key: str, prompt: str, missing_message: str, interactive: bool
    ) -> Path:
        configured_path = self._as_path(self.settings.get(key, None))
        if configured_path is not None and configured_path.is_dir():
            return configured_path
        if configured_path is not None:
            logger.warning(missing_message.format(path=configured_path))
            if interactive:
                raise_user_attention(missing_message.format(path=configured_path))
        if not interactive:
            raise RuntimeError(
                f"Required path '{key}' is not configured. Call ensure_{key}() first."
            )
        selected_path = self._as_path(
            get_user_input(prompt, "folder", cancel_allowed=False)
        )
        if selected_path is None:
            raise RuntimeError(f"Failed to initialize required path '{key}'.")
        self.settings.set(key, selected_path)
        return selected_path

    def _ensure_setting_file(
        self,
        *,
        key: str,
        prompt: Callable[[], Path],
        missing_message: str,
        interactive: bool,
    ) -> Path:
        configured_path = self._as_path(self.settings.get(key, None))
        if configured_path is not None and configured_path.is_file():
            return configured_path
        if configured_path is not None:
            logger.warning(missing_message.format(path=configured_path))
            if interactive:
                raise_user_attention(missing_message.format(path=configured_path))
        if not interactive:
            raise RuntimeError(
                f"Required file '{key}' is not configured. Call ensure_{key}() first."
            )
        selected_path = self._as_path(prompt())
        if selected_path is None:
            raise RuntimeError(f"Failed to initialize required file '{key}'.")
        if selected_path.is_dir():
            raise ValueError(
                f"Path {selected_path} is a directory, expected a file path."
            )
        self.settings.set(key, selected_path)
        return selected_path

    def _set_setting_path(
        self,
        *,
        key: str,
        value: Any,
        prompt: str,
        missing_message: str,
        reprompt_on_none: bool = False,
    ) -> Path:
        if value is None:
            if reprompt_on_none:
                selected_path = self._prompt_path(prompt)
                self.settings.set(key, selected_path)
                return selected_path
            return self._ensure_setting_path(
                key=key,
                prompt=prompt,
                missing_message=missing_message,
                interactive=True,
            )
        path_value = self._validate_existing_dir(value, key=key)
        self.settings.set(key, path_value)
        return path_value

    def _set_setting_file(
        self,
        *,
        key: str,
        value: Any,
        prompt: Callable[[], Path],
        missing_message: str,
        reprompt_on_none: bool = False,
    ) -> Path:
        if value is None:
            if reprompt_on_none:
                selected_path = self._as_path(prompt())
                if selected_path is None:
                    raise RuntimeError(f"Failed to initialize required file '{key}'.")
                if selected_path.is_dir():
                    raise ValueError(
                        f"Path {selected_path} is a directory, expected a file path."
                    )
                self.settings.set(key, selected_path)
                return selected_path
            return self._ensure_setting_file(
                key=key,
                prompt=prompt,
                missing_message=missing_message,
                interactive=True,
            )

        path_value = self._as_path(value)
        if path_value is None:
            raise RuntimeError(f"Failed to initialize required file '{key}'.")
        if path_value.is_dir():
            raise ValueError(f"Path {path_value} is a directory, expected a file path.")
        self.settings.set(key, path_value)
        return path_value

    def _prompt_name(self) -> str:
        name = get_user_input(
            "Please enter a name for this pipeline", "string", cancel_allowed=False
        )
        if name is None:
            raise RuntimeError("Pipeline name initialization failed.")
        return str(name)

    @property
    def name(self) -> str | None:
        return self.get("name", None)

    @name.setter
    def name(self, new_name):
        if new_name is None:
            new_name = self._prompt_name()
        else:
            new_name = str(new_name)
        old_name = self.get("name")
        if old_name != new_name and self._config_path is not None:
            old_path = self._config_path
            new_path = self._config_path.parent / f"{new_name}_pipeline.json"
            if old_path.exists() and old_path != new_path:
                os.rename(old_path, new_path)
            self._config_path = new_path
        self.set("name", new_name)

    @property
    def bids_root(self) -> Path | None:
        """Configured BIDS root directory, if available."""
        return self._setting_folder("bids_root")

    @bids_root.setter
    def bids_root(self, value: Any) -> None:
        stored_root = self._as_path(self.settings.get("bids_root"))
        previous_root = self.bids_root
        new_root = self._set_setting_path(
            key="bids_root",
            value=value,
            prompt="Please select/create a folder for the bids-root.",
            missing_message=(
                "Path {path} does not exist! If you moved from another device, "
                "please select the bids-root folder."
            ),
            reprompt_on_none=True,
        )
        if not self._check_unused_root(new_root):
            self.settings.set("bids_root", stored_root)
            return
        # A missing stored root, e.g. after a device switch, may have moved here.
        moved = (
            previous_root is None
            and stored_root is not None
            and self._follow_moved_dataset(stored_root, new_root)
        )
        if moved or previous_root == new_root:
            self._update_subjects_dir_env()
            self._bids_root_confirmation_pending = False
            dataset_name = self._read_bids_dataset_name(new_root)
            self.set("bids_dataset_name", dataset_name)
            self.signals.dataset_changed.emit()
            return
        if not ask_user(BIDS_ROOT_RESET_MESSAGE):
            self.settings.set("bids_root", stored_root)
            return
        self._activate_bids_root(new_root)

    def dataset(self, key: str | None) -> "Controller":
        """Return the controller of a dataset, this one for None.

        See dataset_controller.py.
        """
        if key is None:
            return self
        if key not in self._datasets:
            from mne_nodes.backend.dataset_controller import DatasetController

            self._datasets[key] = DatasetController(self, key)
        return self._datasets[key]

    def add_dataset(self, bids_root: str | Path) -> "Controller | None":
        """Add a further dataset to the pipeline and return its controller.

        Returns None if the pipeline has the dataset already.
        """
        root = self._validate_existing_dir(bids_root, key="bids_root")
        name = self._read_bids_dataset_name(root) or root.name
        label = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        # Folders are stored by key for all pipelines, so keys are never reused.
        key = f"{label or 'dataset'}-{uuid4().hex[:8]}"
        dataset = self.dataset(key)
        if not dataset._check_unused_root(root):
            del self._datasets[key]
            return None
        dataset.bids_root = root
        return dataset

    def joint_settings(self) -> dict[str, Any]:
        """Return the settings of nodes using several datasets, to change in place.

        See joint_datasets.py.
        """
        main = self.dataset_main
        if not main.get("joint", {}):
            main.set("joint", {"key": f"joint-{uuid4().hex[:8]}"})
        return main.get("joint")

    def joint_nodes(self) -> list[str]:
        """Return the names of the nodes chosen to use several datasets together."""
        return self.get("joint", {}).get("nodes", [])

    def set_same_participants(self, same: bool) -> None:
        """Set whether a participant has the same label in all datasets."""
        self.joint_settings()["same_participants"] = same
        self.dataset_main._delayed_flush()

    def keep_datasets(self, keys: builtins.set[str]) -> None:
        """Forget the further datasets of the pipeline that aren't in ``keys``.

        Their folders stay known on this device.
        """
        datasets = self.get("datasets", {})
        if datasets.keys() - keys:
            self.set("datasets", {k: v for k, v in datasets.items() if k in keys})
        nodes = self.get("dataset_nodes", {})
        if nodes.keys() - keys - {""}:
            kept = {k: v for k, v in nodes.items() if k in keys or not k}
            self.set("dataset_nodes", kept)

    def _dataset_node(self, function_name: str) -> dict[str, Any]:
        """Return how a node processes this dataset, empty if like all others."""
        nodes = self.get("dataset_nodes", {})
        return nodes.get(self.dataset_key or "", {}).get(function_name, {})

    def dataset_mode(self, function_name: str) -> str:
        """Return whether a node processes this dataset, and with own parameters.

        ``JOINT`` applies to all datasets.
        """
        if function_name in self.joint_nodes():
            return JOINT
        return self._dataset_node(function_name).get("mode", SAME)

    def set_dataset_mode(self, function_name: str, mode: str) -> None:
        """Choose how a node processes this dataset, see ``dataset_mode``.

        Own parameters start with the shared ones and are kept for later while
        the node doesn't use them.
        """
        if JOINT in (mode, self.dataset_mode(function_name)):
            joint = self.joint_settings()
            names = [name for name in self.joint_nodes() if name != function_name]
            joint["nodes"] = [*names, function_name] if mode == JOINT else names
            self.dataset_main._delayed_flush()
            if mode == JOINT:
                return
        nodes = self.get("dataset_nodes", {})
        settings = nodes.setdefault(self.dataset_key or "", {}).setdefault(
            function_name, {}
        )
        settings["mode"] = mode
        if mode == OWN and "parameters" not in settings:
            values = self.get("parameters").get(function_name, {})
            settings["parameters"] = {function_name: deepcopy(values)}
        self.set("dataset_nodes", nodes)

    def forget_node(self, function_name: str) -> None:
        """Let a new node start with the defaults, unlike an earlier one of its name.

        Conditions selected for a node of this name are kept if this pipeline had
        none, as other pipelines using the dataset share them.
        """
        if function_name in self.joint_nodes():
            self.set_dataset_mode(function_name, SAME)
        nodes = self.get("dataset_nodes", {})
        removed = [settings.pop(function_name, None) for settings in nodes.values()]
        if any(removed):
            self.set("dataset_nodes", nodes)
        parameters = self.get("parameters")
        if parameters.pop(function_name, None) is None:
            return
        self.get("joint", {}).get("condition_choices", {}).pop(function_name, None)
        for dataset in (self, *self._datasets.values()):
            if dataset._condition_choices().pop(function_name, None) is not None:
                dataset._profile_dirty = True
                dataset._delayed_flush()
        self.set("parameters", parameters)

    def _check_unused_root(self, root: Path) -> bool:
        """Tell the user if another dataset of the pipeline has this BIDS root."""
        main = self.dataset_main
        for key in (None, *main.get("datasets", {})):
            other = main.dataset(key)
            used = other._setting_folder("bids_root")
            if (
                other is not self
                and used is not None
                and used.resolve() == root.resolve()
            ):
                raise_user_attention(
                    f"The pipeline already uses the dataset in {root}. Choose "
                    "another one, or connect the nodes to its input node."
                )
                return False
        return True

    @property
    def dataset_main(self) -> "Controller":
        """The controller of the first dataset, which holds the pipeline."""
        return self

    def _follow_moved_dataset(self, old_root: Path, new_root: Path) -> bool:
        """Let paths of a dataset moved to ``new_root`` follow it.

        Returns whether ``new_root`` is the same dataset as the missing
        ``old_root``, judged by its BIDS name or else by its folder name.
        """
        old_name = self.get("bids_dataset_name")
        new_name = self._read_bids_dataset_name(new_root)
        if old_name and new_name:
            same = old_name == new_name
        else:
            # Parses Windows and POSIX paths from another device alike.
            same = PureWindowsPath(old_root).name == new_root.name
        if not same:
            return False
        profile_root = self._profile_root
        if profile_root is not None and profile_root.is_relative_to(old_root):
            # Unsaved settings of the dataset follow it.
            self._profile_root = new_root / profile_root.relative_to(old_root)
        for key in ("deriv_root", "code_root"):
            folder = self._as_path(self.settings.get(key))
            if folder is not None and folder.is_relative_to(old_root):
                moved = new_root / folder.relative_to(old_root)
                self.settings.set(key, moved if moved.is_dir() else None)
        subjects_dirs = self.settings.get("subjects_dirs", {})
        subjects_dir = subjects_dirs.pop(str(old_root.resolve()), None)
        if subjects_dir is not None:
            subjects_dirs.setdefault(str(new_root.resolve()), subjects_dir)
            self.settings.set("subjects_dirs", subjects_dirs)
        return True

    def _activate_bids_root(self, new_root: Path) -> None:
        """Select one dataset and discard state associated with the previous root."""
        self._bids_root_confirmation_pending = False
        self.settings.set("bids_root", new_root)
        self._update_subjects_dir_env()
        dataset_name = self._read_bids_dataset_name(new_root)
        self.set("bids_dataset_name", dataset_name)
        self._reset_input_directory_state()

    def _reset_input_directory_state(self) -> None:
        # Selections and groups come from the profile of the new dataset.
        self.settings.set("deriv_root", None)
        self.settings.set("code_root", None)
        self.signals.dataset_changed.emit()

    @property
    def deriv_root(self) -> Path | None:
        """Configured or default derivatives root, if it already exists."""
        bids_root = self.bids_root
        if bids_root is None:
            return None
        if self.settings.get("deriv_root") is not None:
            return self._setting_folder("deriv_root")
        default = bids_root / "derivatives" / "mne-nodes"
        return default if default.is_dir() else None

    @deriv_root.setter
    def deriv_root(self, value: Any) -> None:
        if value is None:
            previous = self.settings.get("deriv_root")
            self.settings.set("deriv_root", None)
            try:
                self.ensure_deriv_root()
            except (OSError, ValueError, RuntimeError):
                self.settings.set("deriv_root", previous)
                raise
            return
        root = self._validate_existing_dir(value, key="deriv_root")
        self.ensure_bids_root(interactive=False)
        self.settings.set("deriv_root", root)

    @property
    def subjects_dir(self) -> Path | None:
        """Configured FreeSurfer directory or the existing dataset-local default."""
        bids_root = self.bids_root
        if bids_root is None:
            return None
        configured = self.settings.get("subjects_dirs", {}).get(
            str(bids_root.resolve())
        )
        if configured is not None:
            return Path(configured)
        subjects_dir = bids_root / "derivatives" / "freesurfer"
        nested = subjects_dir / "subjects"
        if nested.is_dir():
            return nested
        return subjects_dir if subjects_dir.is_dir() else None

    @subjects_dir.setter
    def subjects_dir(self, value: str | Path | None) -> None:
        """Remember a dataset's chosen directory, or restore its default with None."""
        root = None
        if value is not None:
            root = self._validate_existing_dir(value, key="subjects_dir").resolve()
        bids_root = self.ensure_bids_root(interactive=False)
        overrides = self.settings.get("subjects_dirs", {})
        key = str(bids_root.resolve())
        if root is None:
            overrides.pop(key, None)
        else:
            overrides[key] = root
        self.settings.set("subjects_dirs", overrides)
        self._update_subjects_dir_env()

    def _update_subjects_dir_env(self) -> None:
        bids_root = self.bids_root
        if bids_root is not None:
            subjects_dir = self.subjects_dir or bids_root / "derivatives" / "freesurfer"
            os.environ["SUBJECTS_DIR"] = str(subjects_dir)

    def other_derivative_roots(self) -> list[Path]:
        """Return derivative pipeline folders besides the configured root.

        FreeSurfer folders and the configured derivatives root are excluded.
        """
        bids_root = self.bids_root
        derivatives = None if bids_root is None else bids_root / "derivatives"
        if derivatives is None or not derivatives.is_dir():
            return []
        excluded = {
            path.resolve()
            for path in (self.deriv_root, self.subjects_dir)
            if path is not None
        }
        excluded.add((derivatives / "freesurfer").resolve())
        return sorted(
            path
            for path in derivatives.iterdir()
            if path.is_dir() and path.resolve() not in excluded
        )

    def find_recording_trans(self, recording: BIDSPath) -> Path | None:
        """Find a recording's transformation across all derivative pipelines."""
        return find_trans(recording, self.deriv_root, self.other_derivative_roots())

    def ensure_config_path(self, interactive: bool = True) -> Path:
        if self._config_path is not None:
            return self._config_path
        config_path = self._ensure_setting_file(
            key="config_path",
            prompt=self._prompt_config_path,
            missing_message=(
                "Config file {path} does not exist! If you moved from another "
                "device, please select/create the correct config-file."
            ),
            interactive=interactive,
        )
        self._apply_config_path(config_path, interactive=interactive)
        return config_path

    def ensure_name(self, interactive: bool = True) -> str:
        name = self.get("name", None)
        if isinstance(name, str):
            return name
        if name is not None:
            coerced_name = str(name)
            self.set("name", coerced_name)
            return coerced_name
        if not interactive:
            raise RuntimeError(
                "Project name is not initialized. Call ensure_name() first."
            )
        coerced_name = self._prompt_name()
        self.name = coerced_name
        return coerced_name

    def ensure_bids_root(self, interactive: bool = True) -> Path:
        if self._bids_root_confirmation_pending:
            if not interactive:
                raise RuntimeError(
                    "The BIDS root must be confirmed for the current configuration."
                )
            bids_root = self.bids_root
            if bids_root is not None:
                keep_root = ask_user(
                    f"Keep the BIDS-root '{bids_root}' for the configuration "
                    f"'{self.name or self.ensure_config_path(False).stem}'?",
                    cancel_allowed=False,
                )
                if not keep_root:
                    new_root = self._validate_existing_dir(
                        self._prompt_path(
                            "Please select/create a folder for the bids-root."
                        ),
                        key="bids_root",
                    )
                    if new_root != bids_root:
                        self._activate_bids_root(new_root)
                self._migrate_legacy_config(self._config)
                self._check_bids_root_mismatch(self._config)
                active_root = self._validate_existing_dir(
                    self.settings.get("bids_root"), key="bids_root"
                )
                self.set("bids_dataset_name", self._read_bids_dataset_name(active_root))
            self._bids_root_confirmation_pending = False
        previous_root = self._as_path(self.settings.get("bids_root"))
        bids_root = self._ensure_setting_path(
            key="bids_root",
            prompt="Please select/create a folder for the bids-root.",
            missing_message=(
                "Path {path} does not exist! If you moved from another device, "
                "please select the bids-root folder."
            ),
            interactive=interactive,
        )
        changed = previous_root not in (None, bids_root)
        # Selections of another dataset do not apply here.
        if (
            changed
            and not self._follow_moved_dataset(previous_root, bids_root)
            and ask_user(BIDS_ROOT_RESET_MESSAGE)
        ):
            self._activate_bids_root(bids_root)
        self._update_subjects_dir_env()
        return bids_root

    def _confirm_config_bids_root(self, *, interactive: bool) -> None:
        if interactive and self._bids_root_confirmation_pending:
            self.ensure_bids_root()

    def ensure_deriv_root(self, interactive: bool = True) -> Path:
        """Use an explicit root or create the dataset-local default.

        If ``interactive``, the user chooses another folder if it can't be written.
        """
        bids_root = self.ensure_bids_root(interactive=interactive)
        configured = self._as_path(self.settings.get("deriv_root"))
        default = bids_root / "derivatives" / "mne-nodes"
        if configured == default:
            # It is created again, e.g. after the dataset was emptied.
            configured = None
        if configured is not None and not configured.is_dir():
            message = f"The derivatives root {configured} does not exist."
            if not interactive:
                raise RuntimeError(message)
            configured = self._replace_missing_folder(message)
            self.settings.set("deriv_root", configured)
        if configured is not None:
            deriv_root = configured
        else:
            deriv_root = default
            if not deriv_root.resolve().is_relative_to(bids_root.resolve()):
                raise ValueError(
                    f"Derivatives directory points outside the dataset: {deriv_root}"
                )
            deriv_root.mkdir(parents=True, exist_ok=True)
            self.settings.set("deriv_root", deriv_root)
        if interactive and not self._writable(deriv_root):
            deriv_root = self._choose_writable_folder(
                f"mne-nodes can't save derivatives in {deriv_root}."
            )
            self.settings.set("deriv_root", deriv_root)
        return deriv_root

    def _replace_missing_folder(self, message: str) -> Path | None:
        """Ask for a folder replacing a missing one, None for the dataset default."""
        logger.warning(message)
        inside = ask_user_custom(
            f"{message} If you moved from another device, use the folder inside "
            "the BIDS dataset or select another folder.",
            buttons=("Inside BIDS dataset", "Select folder"),
        )
        if inside is None:
            raise SetupCanceled(message)
        if inside:
            return None
        folder = self._as_path(
            get_user_input("Please select/create a folder.", "folder")
        )
        if folder is None:
            raise SetupCanceled(message)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def provenance(self, item: str, sources: list) -> Provenance:
        """Return the provenance record of a pipeline item from ``sources``."""
        return Provenance(item, sources, self.bids_root, self.deriv_root)

    def _recording_anatomy(self, port: str, recording: BIDSPath, cache: dict):
        """Identify the FreeSurfer subject or transformation of a recording.

        The transformation is identified by its content, so that copying or saving
        it again changes nothing. Returns None if there is none.
        """
        key = (port, recording.basename)
        if key not in cache:
            value = None
            if port == "subject":
                if port not in cache:
                    cache[port] = self.get_datatype_items(port)
                with suppress(FileNotFoundError):
                    value = self.resolve_recording_subject(
                        recording, available=cache[port]
                    )
            else:
                if port not in cache:
                    cache[port] = (self.deriv_root, self.other_derivative_roots())
                # Several or unreadable transformations fail when they are loaded.
                # MNE-Python raises an AttributeError for empty files.
                with suppress(OSError, ValueError, AttributeError):
                    path = find_trans(recording, *cache[port])
                    if path is not None:
                        matrix = mne.read_trans(path)["trans"].tolist()
                        value = fingerprint(port, {}, [matrix])[:8]
            cache[key] = value
        return cache[key]

    def processing_context(
        self, name: str, node_info: dict, recordings, anatomy: dict | None = None
    ) -> dict:
        """Describe the parameters and graph that actually produce a node result.

        Pass the same ``anatomy`` dictionary to repeated calls to look up the
        FreeSurfer subjects and transformations only once.
        """
        recordings = recordings if isinstance(recordings, list) else [recordings]
        meta = self.get_function_meta(name)
        inputs = node_info.get("inputs", {})
        dataset_inputs = node_info.get("dataset_inputs", [])
        connected = [*(name for name in inputs if inputs[name]), *dataset_inputs]
        parameters = self.func_parameters(name, connected)
        condition = condition_parameter(meta)
        if condition is not None:
            parameters[condition] = self.selected_conditions(
                name, condition, recordings
            )
        io_keys = (
            "accepted_ports",
            "read",
            "write",
            "suffix",
            "extension",
            "read_kwargs",
            "write_kwargs",
            "all_conditions",
            "all_routes",
            "list",
        )
        context = {
            "Function": {
                key: meta.get(key)
                for key in (
                    "module_name",
                    "class_name",
                    "callable_name",
                    "plugin",
                    "command",
                    "uses_freesurfer",
                )
            },
            "Parameters": parameters,
            # Sorted, as moving converging routes on the canvas changes nothing.
            "Inputs": {
                port: ["dataset"] if port in dataset_inputs else sorted(sources)
                for port, sources in node_info.get("inputs", {}).items()
            },
            "InputPorts": {
                port: sorted(ports)
                for port, ports in node_info.get("input_ports", {}).items()
            },
            "IO": {
                direction: {
                    port: {key: value for key, value in info.items() if key in io_keys}
                    for port, info in meta.get(direction, {}).items()
                }
                for direction in ("inputs", "outputs")
            },
            "Recordings": [self.recording_name(recording) for recording in recordings],
            "EventIDs": [
                recording_event_id(self.condition_sets_of(recording), recording)
                for recording in recordings
            ],
        }
        changes = [
            recording_event_id_changes(self.condition_sets_of(r), r) for r in recordings
        ]
        # Only if used, so that results of earlier versions stay current.
        if any(changes):
            context["EventIDChanges"] = changes
        anatomy = {} if anatomy is None else anatomy
        used = {
            source
            for port in dataset_inputs
            for source in node_info.get("input_ports", {}).get(port) or [port]
        }
        for port, key in (("subject", "Subjects"), ("trans", "Transformations")):
            if port in used:
                context[key] = [
                    self._recording_anatomy(port, recording, anatomy)
                    for recording in recordings
                ]
        return context

    def analysis_copy(self) -> "Controller":
        """Snapshot backend state for workers without config reloads or writes."""
        snapshot = copy(self)
        snapshot._config = deepcopy(self._config)
        snapshot._profile = deepcopy(self.dataset_profile())
        snapshot._profile_dirty = False
        snapshot._datasets = {}
        snapshot.function_meta = deepcopy(self.function_meta)
        snapshot._plot_metas = {}
        snapshot._config_path = None
        # Workers must not notify the GUI.
        snapshot.signals = ControllerSignals()
        return snapshot

    def ensure_subjects_dir(self, interactive: bool = True) -> Path:
        """Validate a chosen FreeSurfer directory or create the dataset-local default."""
        bids_root = self.ensure_bids_root(interactive=interactive)
        configured = self.settings.get("subjects_dirs", {}).get(
            str(bids_root.resolve())
        )
        if configured is not None and not Path(configured).is_dir():
            message = f"The FreeSurfer subjects directory {configured} does not exist."
            if not interactive:
                raise RuntimeError(message)
            configured = self._replace_missing_folder(message)
            self.subjects_dir = configured
        if configured is not None:
            return Path(configured)
        self.ensure_deriv_root(interactive=interactive)
        subjects_dir = self.subjects_dir or bids_root / "derivatives" / "freesurfer"
        if not subjects_dir.resolve().is_relative_to(bids_root.resolve()):
            raise ValueError(
                f"FreeSurfer directory points outside the dataset: {subjects_dir}"
            )
        subjects_dir.mkdir(parents=True, exist_ok=True)
        return subjects_dir

    def ensure_ready(
        self,
        *,
        required: tuple[str, ...] = (
            "config_path",
            "bids_root",
            "deriv_root",
            "code_root",
        ),
        interactive: bool = True,
    ) -> None:
        """Set up what is required, or raise ``RuntimeError`` with what is missing.

        Folders the user does not want to choose yet are not missing. They are asked
        for again when they are needed, e.g. to run the pipeline.
        """
        missing = []
        ensure_map = {
            "config_path": self.ensure_config_path,
            "name": self.ensure_name,
            "bids_root": self.ensure_bids_root,
            "deriv_root": self.ensure_deriv_root,
            "code_root": self.ensure_code_root,
            "subjects_dir": self.ensure_subjects_dir,
        }
        for item in required:
            ensure_func = ensure_map.get(item)
            if ensure_func is None:
                raise ValueError(f"Unknown required controller state: {item}")
            try:
                ensure_func(interactive=interactive)
            except SetupCanceled as canceled:
                logger.info(f"Setup of {item} postponed by the user. {canceled}")
            except (RuntimeError, ValueError, OSError) as error:
                missing.append(f"{item} ({error})")
        if missing:
            missing_str = "\n".join(missing)
            raise RuntimeError(f"Missing required controller state:\n{missing_str}")

    @staticmethod
    def default(key):
        """Get the default value for a specific key."""
        return deepcopy(default_config.get(key, None))

    def _check_bids_root_mismatch(self, config: dict) -> None:
        """Tell the user if the BIDS root holds another dataset than last used.

        ``bids_root`` is a device-wide setting. The input selections, groups and
        conditions of each dataset are stored with it, so the pipeline uses
        those of the current dataset, see dataset_profile.py.
        """
        cached_name = config.get("bids_dataset_name")
        if not cached_name:
            return
        bids_root = self._setting_folder("bids_root")
        if bids_root is None:
            return
        actual_name = self._read_bids_dataset_name(bids_root)
        if actual_name is None or actual_name == cached_name:
            return
        raise_user_attention(
            f"The configured BIDS-root '{bids_root}' belongs to dataset "
            f"'{actual_name}', but this pipeline was last used with dataset "
            f"'{cached_name}'. The input selections, groups and conditions of "
            f"'{actual_name}' are used, which are stored with each dataset. Check "
            "the conditions the nodes select."
        )
        self._keep_legacy_dataset(config, actual_name)
        config["bids_dataset_name"] = actual_name

    @staticmethod
    def _keep_legacy_dataset(config: dict, new_name: str | None) -> None:
        """Remember the dataset of not yet moved settings of an older pipeline
        file, before the pipeline is used with another one."""
        old_name = config.get("bids_dataset_name")
        if (
            old_name
            and new_name != old_name
            and any(key in config for key in profile_defaults)
        ):
            config.setdefault("legacy_dataset_name", old_name)

    def _migrate_legacy_config(self, config: dict) -> None:
        """Move dataset settings of an older pipeline file to the dataset profile.

        They are moved only if the pipeline was last used with this dataset,
        otherwise they stay in the file until it is opened with its dataset.
        They also stay until the dataset settings could be saved.
        """
        conditions = {}
        for node, values in config.get("parameters", {}).items():
            if self.is_plot_node(node):
                # Their metadata depends on the pipeline, which is not loaded yet.
                continue
            try:
                parameter = condition_parameter(self.get_function_meta(node))
            except KeyError:
                # Plugins of the node aren't loaded yet, moved on a later load.
                continue
            if parameter is not None and parameter in values:
                conditions[node] = parameter
        if not conditions and not any(key in config for key in profile_defaults):
            return
        bids_root = self._setting_folder("bids_root")
        if bids_root is None:
            return
        dataset = config.get("legacy_dataset_name", config.get("bids_dataset_name"))
        actual = self._read_bids_dataset_name(bids_root)
        if dataset and actual and dataset != actual:
            config.setdefault("legacy_dataset_name", dataset)
            return
        profile = self.dataset_profile()
        if self._profile_root == self._unreadable_profile:
            return
        moved = deepcopy(config)
        if merge_legacy_config(profile, moved, conditions):
            moved.pop("legacy_dataset_name", None)
            self._profile_dirty = True
            self._save_profile()
            # Kept in the pipeline file until the dataset settings are saved
            if not self._profile_dirty:
                config.clear()
                config.update(moved)

    def _load_config(self):
        """Load the config from disk.

        A new pipeline file starts with the defaults. So does a file that cannot
        be read, which is then protected from being saved over.
        """
        config_path = self.ensure_config_path(interactive=False)
        error = None
        try:
            config = load_json(config_path, no_gui=True)
        except FileNotFoundError:
            config = deepcopy(default_config)
        except (OSError, JSONError, json.JSONDecodeError, UnicodeDecodeError) as err:
            error = err
        else:
            if not isinstance(config, dict):
                error = "The file does not contain a pipeline configuration."
        if error is not None:
            if self._unreadable_config != config_path:
                self._unreadable_config = config_path
                raise_user_attention(
                    f"The pipeline file {config_path} could not be read:\n{error}"
                    "\n\nmne-nodes will not save over it. Fix the file and open it "
                    "again, or save the pipeline under a new name with Save As."
                )
            return deepcopy(default_config)
        self._unreadable_config = None
        version = config.get("format_version", 1)
        newer = isinstance(version, int) and version > PIPELINE_FORMAT_VERSION
        if newer and self._newer_config != config_path:
            raise_user_attention(
                f"The pipeline file {config_path} was saved by a newer version of "
                "mne-nodes. Update mne-nodes to use all of its settings."
            )
        self._newer_config = config_path if newer else None
        # Without effect in earlier versions, plot nodes have buttons instead.
        config.pop("save_plots", None)
        config.pop("show_plots", None)

        if not self._bids_root_confirmation_pending:
            self._migrate_legacy_config(config)
            self._check_bids_root_mismatch(config)

        return config

    def load(self, *, nodes: bool = False, plugins: bool = False):
        """Force loading the config from disk.

        Parameters
        ----------
        nodes : bool
            If True, load node-configuration into the node-viewer
        plugins : bool
            If True, resolve plugin dependencies declared in the loaded config
            (including pip plugin installs for missing plugins).
        """
        if self._config_path is None:
            logger.debug("Config path is not set. Keeping in-memory configuration.")
            return
        try:
            with self.config_lock:
                if not self._profile_dirty:
                    # Read the profile again, too.
                    self._profile = None
                for dataset in self._datasets.values():
                    if not dataset._profile_dirty:
                        dataset._profile = None
                self._config = self._load_config()
                self._last_load = perf_counter()
                self._local_set = False
                if plugins:
                    self.load_recent_plugins()

        except Timeout:
            logger.warning(
                f"Could not acquire lock for settings after {self.lock_timeout} seconds."
            )

    def flush(self) -> bool:
        """Force writing the current config to disk and return whether it was."""
        self._save_profile()
        for dataset in self._datasets.values():
            dataset._save_profile()
        if self._config_path is None:
            logger.debug("Config path is not set. Skipping config flush.")
            return False
        if self._config_path == self._unreadable_config:
            logger.warning(f"{self._config_path} could not be read and is not saved.")
            return False
        try:
            with self.config_lock:
                config_path = self.ensure_config_path(interactive=False)
                # A file of a newer version keeps its format version.
                config_to_save = {
                    "format_version": PIPELINE_FORMAT_VERSION,
                    **deepcopy(self._config),
                }
                # Replace the file at once, so that it is never left half written.
                tmp_path = config_path.with_name(f"{config_path.name}.tmp")
                with open(tmp_path, "w", encoding="utf-8") as file:
                    json.dump(config_to_save, file, indent=4, cls=TypedJSONEncoder)
                os.replace(tmp_path, config_path)
        except Timeout:
            logger.error(
                f"Could not acquire lock for settings file after {self.lock_timeout} seconds. Changes not saved."
            )
            return False
        return True

    def get(self, key, default=None) -> Any:
        """Load a specific key from the config-file."""
        now = perf_counter()
        if self._config_path is not None and (
            self._config is None
            or (not self._local_set and now - self._last_load > self.disk_interval)
        ):
            self._last_load = now
            self.load()
        if key in profile_defaults:
            store = self.dataset_profile()
            if key not in store:
                store[key] = deepcopy(profile_defaults[key])
            return store[key]
        value = self._config.get(key, self.default(key) if default is None else default)
        return value

    def _delayed_flush(self):
        if self._config_path is None:
            self._local_set = True
            return
        now = perf_counter()
        if now - self._last_load > self.disk_interval:
            self._last_load = now
            self.flush()
            self._local_set = False
        else:
            # Make sure when setting a variable to config without writing to disk, that it is not overwritten by a load from disk.
            self._local_set = True

    def set(self, key, value) -> None:
        """Set a specific key in the config-file, or in the dataset profile."""
        if key == "bids_dataset_name":
            self._keep_legacy_dataset(self._config, value)
        if key in profile_defaults:
            self.dataset_profile()[key] = value
            self._profile_dirty = True
        else:
            self._config[key] = value
        self._delayed_flush()

    def dataset_profile(self) -> dict[str, Any]:
        """Return the settings stored with the active dataset.

        See dataset_profile.py. Without a dataset, they are kept in memory.
        """
        root = self.code_root
        if self._profile is None or root != self._profile_root:
            # Keep the changes made for the previous dataset.
            self._save_profile()
            self._profile, error = ({}, None) if root is None else read_profile(root)
            self._profile_root = root
            self._profile_dirty = False
            if error is None:
                self._unreadable_profile = None
            elif self._unreadable_profile != root:
                self._unreadable_profile = root
                raise_user_attention(
                    f"The settings of the dataset in {root / PROFILE_NAME} could not "
                    f"be read:\n{error}\n\nmne-nodes will not save over them. Fix "
                    "the file and open the pipeline again."
                )
        return self._profile

    def keep_dataset_settings_in_memory(self, keep: bool) -> None:
        """Keep changes to the dataset settings in memory only, e.g. for a demo.

        Ending it discards these changes, so the saved settings are read again.
        """
        self._profile_in_memory = keep
        if not keep:
            self._profile = None
            self._profile_dirty = False

    def _save_profile(self) -> None:
        """Write the changed dataset profile, if it can be written."""
        root = self._profile_root
        if (
            not self._profile_dirty
            or self._profile_in_memory
            or self._config_path is None
            or root is None
            or root == self._unreadable_profile
            or self.bids_root is None
        ):
            return
        try:
            write_profile(root, self._profile)
        except OSError as error:
            if self._unwritable_profile != root:
                self._unwritable_profile = root
                raise_user_attention(
                    f"The settings of the dataset could not be saved in "
                    f"{root / PROFILE_NAME}:\n{error}\n\nThey are kept until "
                    "mne-nodes is closed, but pipelines don't run with them. "
                    "Choose another folder with BIDS > Dataset folders..."
                )
            return
        self._unwritable_profile = None
        self._profile_dirty = False

    def set_dict_value(self, config_name, key, value):
        """Set a specific key in a dictionary within the config-file."""
        if config_name not in self._config:
            self._config[config_name] = {}
        self._config[config_name][key] = value
        self._delayed_flush()

    def reset_value(self, key) -> None:
        """Reset a specific key in the config-file."""
        if key in self._config:
            del self._config[key]
            self._delayed_flush()

    @property
    def code_root(self) -> Path | None:
        """The folder of the dataset settings and the generated pipeline code.

        It is ``code/mne-nodes`` in the dataset, so that both are kept with it,
        or another folder chosen if the dataset can't be written.
        """
        # Read often, so without checking the folders on disk.
        bids_root = self._as_path(self.settings.get("bids_root"))
        if bids_root is None:
            return None
        configured = self._as_path(self.settings.get("code_root"))
        return configured or profile_path(bids_root).parent

    @code_root.setter
    def code_root(self, value: Any) -> None:
        folder = None
        if value is not None:
            folder = self._validate_existing_dir(value, key="code_root")
        self.dataset_profile()
        self.settings.set("code_root", folder)
        root = self.code_root
        if root is not None and not (root / PROFILE_NAME).is_file():
            # The settings of the dataset move to the new folder.
            self._profile_root = root
            self._profile_dirty = True
            self._save_profile()

    def ensure_code_root(self, interactive: bool = True) -> Path:
        """Return the code folder of the dataset.

        If ``interactive``, the user chooses another folder if it can't be written.
        """
        self.ensure_bids_root(interactive=interactive)
        folder = self.code_root
        if interactive and not self._writable(folder):
            self.code_root = self._choose_writable_folder(
                "mne-nodes can't save the settings of the dataset and the "
                f"pipeline code in {folder}."
            )
            folder = self.code_root
        return folder

    ####################################################################################
    # BIDS
    ####################################################################################
    @staticmethod
    def _read_bids_dataset_name(bids_root: Path) -> str | None:
        """Read the dataset name from a bids-root's dataset_description.json."""
        dataset_file = bids_root / "dataset_description.json"
        if not dataset_file.is_file():
            logger.warning(f"Dataset description file not found at {dataset_file}.")
            return None
        return load_json(dataset_file, no_gui=True).get("Name")

    def get_dataset_name(self) -> str | None:
        bids_root = self.bids_root
        if bids_root is not None:
            name = self._read_bids_dataset_name(bids_root)
            if name is not None:
                self.set("bids_dataset_name", name)
                return name
        cached_name = self.get("bids_dataset_name", None)
        if cached_name is not None:
            return cached_name
        try:
            bids_root = self.ensure_bids_root(interactive=False)
        except RuntimeError:
            return None
        name = self._read_bids_dataset_name(bids_root)
        if name is not None:
            self.set("bids_dataset_name", name)
            return name
        return None

    def get_group_by(self, group_by):
        if group_by == "custom":
            root = self.bids_root
            data = {
                k: [
                    path.update(root=root)
                    for i in v
                    if not self.is_empty_room(path := get_bids_path_from_fname(i))
                ]
                for k, v in self.get("custom_groups").items()
            }
        else:
            root = self.bids_root
            data = {value: [] for value in get_entity_vals(root, group_by)}
            for path in BIDSPath(root=root).match(ignore_json=True, ignore_nosub=True):
                if (
                    path.datatype in self.raw_types
                    and path.suffix == path.datatype
                    and path.extension in ALLOWED_DATATYPE_EXTENSIONS[path.datatype]
                    and not self.is_empty_room(path)
                    and (value := getattr(path, group_by)) in data
                ):
                    data[value].append(path)

        return data

    def get_group_by_strings(self, group_by):
        data = {
            v: [bp.basename for bp in items]
            for v, items in self.get_group_by(group_by).items()
        }

        return data

    def check_trans_exists(self):
        fsmri_subjects = self.get_datatype_items("subject")
        subjects_dir = self.subjects_dir
        if subjects_dir is None:
            return {}
        trans_exists = {}
        for subj in fsmri_subjects:
            trans_exists[subj] = (subjects_dir / subj / "mri" / "transforms").exists()
        return trans_exists

    def get_datatypes(self):
        bids_root = self.ensure_bids_root(interactive=False)
        excluded_datatypes = ["func"]
        bids_dt = [
            dt for dt in get_datatypes(bids_root) if dt not in excluded_datatypes
        ]
        bids_dt += [dt for dt in self.non_selectable_datatypes if dt not in bids_dt]
        # Optional associated outputs retain their identity and saved connections.
        bids_dt += ["subject"]
        return bids_dt

    def _get_datatype_candidates(self, data_type: str) -> list[BIDSPath]:
        bp_kwargs = {"root": self.bids_root, "check": False}
        if data_type in self.raw_types:
            bp_kwargs.update({"suffix": data_type})
        else:
            bp_kwargs.update({"datatype": data_type})
        return [
            f
            for f in BIDSPath(**bp_kwargs).match(ignore_json=True)
            if f.acquisition not in ["calibration", "crosstalk"]
            and (
                data_type not in self.raw_types
                or (
                    f.datatype == data_type
                    and f.extension in ALLOWED_DATATYPE_EXTENSIONS[data_type]
                )
            )
        ]

    def get_datatype_items(self, data_type: str) -> list[str]:
        """Get the available input items for one data type."""
        if data_type in self.non_selectable_datatypes:
            return []
        if data_type == "subject":
            subjects_dir = self.subjects_dir
            if subjects_dir is None or not subjects_dir.is_dir():
                return []
            return [path.name for path in find_freesurfer_subjects(subjects_dir)]
        if data_type == "emptyroom":
            return [
                path.basename
                for path in self._get_datatype_candidates("meg")
                if self.is_empty_room(path)
            ]
        return [
            path.basename
            for path in self._get_datatype_candidates(data_type)
            if not self.is_empty_room(path)
        ]

    @staticmethod
    def is_empty_room(path: BIDSPath) -> bool:
        """Identify BIDS MEG noise recordings, including same-subject noise tasks."""
        return path.datatype == "meg" and (
            path.subject == "emptyroom" or path.task == "noise"
        )

    def resolve_empty_room(self, recording: BIDSPath) -> BIDSPath:
        """Find a recording's empty-room data using the MNE-BIDS association lookup."""
        recording = recording.copy().update(root=self.bids_root)
        if recording.datatype != "meg" or self.is_empty_room(recording):
            raise FileNotFoundError(
                f"No empty-room association for {recording.basename}: "
                "select a participant MEG recording."
            )
        empty_room = find_empty_room(recording)
        if empty_room is None:
            raise FileNotFoundError(
                f"No associated empty-room recording for {recording.basename}."
            )
        if not empty_room.fpath.exists():
            raise FileNotFoundError(
                f"Associated empty-room recording is missing: {empty_room.fpath}."
            )
        if empty_room.fpath == recording.fpath:
            raise ValueError(
                f"Empty-room association points to the recording itself: "
                f"{recording.basename}."
            )
        return empty_room

    def get_all_datatype_items(self) -> dict[str, list[str]]:
        items = {}
        data_types = self.get_datatypes()
        # Raw should be first
        data_types = [dt for dt in data_types if dt in self.raw_types] + [
            dt for dt in data_types if dt not in self.raw_types
        ]
        for dt in data_types:
            if dt == "subject":
                continue
            if dt not in self.non_selectable_datatypes:
                items[dt] = self.get_datatype_items(dt)
        return items

    def input_selection_changed(self, selected, data_type):
        selected_inputs = self.get("selected_inputs")
        selected_inputs[data_type] = selected
        self.set("selected_inputs", selected_inputs)
        self.check_selection_enable()
        self.refresh_input_outputs(selection_only=True)

    def discard_legacy_segmentation_checks(self) -> None:
        """Discard legacy auxiliary selections without removing recording groups."""
        inputs = self.get("selected_inputs")
        if "emptyroom" in inputs:
            inputs.pop("emptyroom")
            self.set("selected_inputs", inputs)
        legacy = inputs.get("subject", [])
        if legacy:
            subjects = set(self.get_datatype_items("subject"))
            groups = self.get_group_by("subject")
            migrated = [
                name for name in legacy if name in subjects and name not in groups
            ]
            if migrated:
                inputs["subject"] = [name for name in legacy if name not in migrated]
                self.set("selected_inputs", inputs)

    def refresh_input_outputs(self, *, selection_only: bool = False) -> None:
        """Refresh availability without rebuilding ports or removing connections."""
        self.signals.outputs_changed.emit(selection_only)

    def selected_recordings(self) -> list[BIDSPath]:
        """Return the raw recordings selected directly or through groups."""
        recordings: dict[str, BIDSPath] = {}
        root = self.bids_root
        for datatype, selected in self.get("selected_inputs").items():
            if not selected:
                continue
            if datatype in self.raw_types:
                paths = [get_bids_path_from_fname(name) for name in selected]
            elif datatype in self.scopes:
                groups = self.get_group_by(datatype)
                paths = [path for name in selected for path in groups.get(name, [])]
            else:
                continue
            for path in paths:
                if (
                    path.datatype in self.raw_types
                    and path.suffix == path.datatype
                    and not self.is_empty_room(path)
                ):
                    path = path.copy().update(root=root)
                    recordings[str(path.fpath)] = path
        return list(recordings.values())

    def selected_groups(self) -> dict[str, list[BIDSPath]]:
        """Return the recordings of the selected groups by group name."""
        groups = {}
        for scope, names in self.get("selected_inputs").items():
            if names and scope in self.scopes:
                available = self.get_group_by(scope)
                groups.update(
                    {name: available[name] for name in names if name in available}
                )
        return groups

    def condition_counts(self, recordings: list[BIDSPath]) -> dict[str, int]:
        """Return the number of recordings defining each condition, by name.

        Group nodes pair the conditions of their members by name.
        """
        counts = defaultdict(int)
        for recording in recordings:
            sets = self.condition_sets_of(recording)
            for name in recording_conditions(sets, recording):
                counts[name] += 1
        return dict(counts)

    def without_conditions(
        self, names: list[str], recordings: list[BIDSPath]
    ) -> list[BIDSPath]:
        """Return the recordings defining none of the conditions ``names``.

        A group node leaves them out of all its conditions.
        """
        if ALL_TRIALS in names:
            return []
        return [
            recording
            for recording in recordings
            if not set(names)
            & set(recording_conditions(self.condition_sets_of(recording), recording))
        ]

    def available_recordings(self) -> list[BIDSPath]:
        """Return selectable raw recordings, excluding auxiliary and noise data."""
        return [
            self.recording_path(name)
            for datatype in self.raw_types
            for name in self.get_datatype_items(datatype)
        ]

    def set_selected_recordings(self, recordings: list[BIDSPath]) -> None:
        """Replace the run selection with exactly these recordings, not groups."""
        selected: dict[str, list[str]] = {}
        for recording in recordings:
            names = selected.setdefault(recording.datatype, [])
            if recording.basename not in names:
                names.append(recording.basename)
        self.set("selected_inputs", selected)
        self.flush()
        self.signals.selection_replaced.emit()
        self.check_selection_enable()
        self.refresh_input_outputs(selection_only=True)

    def rename_recordings(self, renamed: dict[str, str | None]) -> None:
        """Follow relabelled recordings, or forget removed ones (``None``).

        Selections, custom groups, condition sets and FreeSurfer-subject mappings
        refer to recordings by file name.
        """

        def rename(names: list[str]) -> list[str]:
            result = (renamed.get(name, name) for name in names)
            return list(dict.fromkeys(name for name in result if name is not None))

        selected = self.get("selected_inputs")
        self.set(
            "selected_inputs",
            {
                key: rename(names) if key in self.raw_types else names
                for key, names in selected.items()
            },
        )
        conditions = deepcopy(self.get("conditions"))
        for condition_set in conditions:
            selection = condition_set.get("recordings") or {}
            if selection.get("mode") == "recordings":
                selection["recordings"] = rename(selection.get("recordings", []))
        self.set("conditions", conditions)
        groups = self.get("custom_groups")
        self.set("custom_groups", {key: rename(names) for key, names in groups.items()})
        subjects = self.get("coreg_subjects", {})
        self.set(
            "coreg_subjects",
            {
                renamed.get(name, name): subject
                for name, subject in subjects.items()
                if renamed.get(name, name) is not None
            },
        )
        self.flush()
        self.signals.selection_replaced.emit()
        self.check_selection_enable()
        self.refresh_input_outputs()

    def execution_inputs(self) -> dict[str, list[str]]:
        """Include selected group members in file-level dependency execution."""
        selected = deepcopy(self.get("selected_inputs"))
        for recording in self.selected_recordings():
            names = selected.setdefault(recording.datatype, [])
            if recording.basename not in names:
                names.append(recording.basename)
        return selected

    def resolve_recording_subject(
        self, recording: BIDSPath, *, available: list[str] | None = None
    ) -> str:
        """Resolve the saved or conventional FreeSurfer subject for a recording."""
        if available is None:
            available = self.get_datatype_items("subject")
        saved = self.get("coreg_subjects", {}).get(recording.basename)
        candidates = (
            (saved,) if saved else (f"sub-{recording.subject}", recording.subject)
        )
        for subject in candidates:
            if subject in available:
                return subject
        raise FileNotFoundError(
            f"No matching FreeSurfer subject for {recording.basename}."
        )

    def assign_subject(self, recordings: list[str], subject: str | None) -> None:
        """Save the FreeSurfer subject of recordings, given by their file names.

        ``None`` removes the assignment, so that the subject is found by the
        participant's label again.
        """
        mapping = self.get("coreg_subjects", {}).copy()
        for name in recordings:
            if subject is None:
                mapping.pop(name, None)
            else:
                mapping[name] = subject
        self.set("coreg_subjects", mapping)
        self.refresh_input_outputs()

    def input_output_availability(
        self, *, inventory: dict[str, list[str]] | None = None, worker_signals=None
    ) -> dict[str, str]:
        """Map unavailable input-node outputs to explanatory messages."""
        recordings = self.selected_recordings()
        unavailable = {}
        selected_types = {recording.datatype for recording in recordings}
        for datatype in self.raw_types:
            if datatype not in selected_types:
                unavailable[datatype] = f"No selected {datatype.upper()} recordings."
        selections = self.get("selected_inputs")
        data_types = self.get_datatypes() if inventory is None else inventory
        for datatype in data_types:
            if datatype in self.raw_types + self.non_selectable_datatypes + ["subject"]:
                continue
            selected = selections.get(datatype, [])
            if not selected:
                unavailable[datatype] = f"No selected {datatype} files."
                continue
            for name in selected:
                path = get_bids_path_from_fname(name).update(
                    root=self.bids_root, datatype=datatype
                )
                if not path.fpath.exists():
                    unavailable[datatype] = f"Selected file is missing: {path.fpath}."
        for datatype in self.non_selectable_datatypes + ["subject"]:
            if not recordings:
                unavailable[datatype] = "Select raw recordings or a recording group."
        if not recordings:
            return unavailable
        subjects = (
            self.get_datatype_items("subject")
            if inventory is None
            else inventory["subject"]
        )
        has_empty_room = bool(
            self.get_datatype_items("emptyroom")
            if inventory is None
            else inventory["raw_er"]
        )
        resolved_subjects: dict[str, str] = {}
        deriv_root = self.deriv_root
        other_roots = self.other_derivative_roots()
        configured_conditions = self.condition_sets()

        def resolve_subject(recording: BIDSPath) -> str:
            name = recording.basename
            if name not in resolved_subjects:
                resolved_subjects[name] = self.resolve_recording_subject(
                    recording, available=subjects
                )
            return resolved_subjects[name]

        if worker_signals is not None:
            worker_signals.pgbar_max.emit(len(recordings))
        for index, recording in enumerate(recordings, 1):
            if worker_signals is not None:
                worker_signals.pgbar_text.emit(f"Checking inputs: {recording.basename}")
            if not recording.fpath.exists():
                affected = self.non_selectable_datatypes + ["subject"]
                if recording.datatype is not None:
                    affected.append(recording.datatype)
                for datatype in affected:
                    unavailable[datatype] = (
                        f"Selected recording is missing: {recording.fpath}."
                    )
            if "subject" not in unavailable:
                try:
                    resolve_subject(recording)
                except FileNotFoundError as error:
                    unavailable["subject"] = str(error)
            # Events can also be found later, e.g. with mne.find_events.
            events = (
                read_event_id(recording)
                if "events" not in unavailable or "event_id" not in unavailable
                else {}
            )
            if "events" not in unavailable and not events:
                unavailable["events"] = (
                    f"No events with trial types in {recording.basename}."
                )
            if "event_id" not in unavailable and not (
                events or recording_event_id(configured_conditions, recording)
            ):
                unavailable["event_id"] = (
                    f"No event IDs for {recording.basename}: add them in "
                    "BIDS > Events and conditions."
                )
            if not has_empty_room:
                unavailable["raw_er"] = "No empty-room data in this dataset."
            elif recording.datatype != "meg":
                unavailable["raw_er"] = (
                    f"No empty-room association for {recording.basename}: "
                    "select a participant MEG recording."
                )
            elif "raw_er" not in unavailable:
                try:
                    self.resolve_empty_room(recording)
                except (OSError, ValueError, RuntimeError) as error:
                    unavailable["raw_er"] = str(error)
            if "trans" not in unavailable:
                try:
                    if find_trans(recording, deriv_root, other_roots) is None:
                        unavailable["trans"] = (
                            f"No transformation for {recording.basename}."
                        )
                except (OSError, ValueError, RuntimeError) as error:
                    unavailable["trans"] = str(error)
            if worker_signals is not None:
                worker_signals.pgbar_n.emit(index)
        anatomy_candidates = self._get_datatype_candidates("anat")
        if "anat" not in unavailable:
            for recording in recordings:
                try:
                    self._match_recording_anat(recording, anatomy_candidates)
                except (FileNotFoundError, ValueError) as error:
                    unavailable["anat"] = str(error)
                    break
        return unavailable

    def check_selection_enable(self):
        # Enable/Disable start buttons based on whether any inputs are selected
        any_selected = any(
            values
            for datatype, values in self.get("selected_inputs").items()
            if datatype not in self.non_selectable_datatypes
        )
        self.signals.selection_changed.emit(any_selected)

    def load_raw(self, items):
        """Load raw data and event-id for one or multiple bids-paths.

        Parameters
        ----------
        items : BIDSPath | list[BIDSPath]
            A single bids-path (file-target) or a list of bids-paths
            (group-target).

        Returns
        -------
        raw, event_id
            If `items` is a single bids-path, a ``(raw, event_id)`` tuple.
            If `items` is a list, a tuple of two lists ``(raw_list,
            event_id_list)`` with one raw/event_id per member.
        """

        def _load(bp, preload=True):
            bp = bp.copy().update(root=self.bids_root)
            # The event IDs are not taken from read_raw_bids, which fails for
            # recordings without events.tsv, e.g. empty-room recordings.
            raw = read_raw_bids(bp, extra_params={"preload": preload})
            return raw, self.raw_event_id(bp, raw)

        if isinstance(items, list):
            loaded = [_load(bp, preload=True) for bp in items]
            return [r for r, _ in loaded], [e for _, e in loaded]
        return _load(items, preload=True)

    def raw_event_id(self, recording: BIDSPath, raw) -> dict[str, int]:
        """Return the event IDs of a loaded recording.

        These come from its events.tsv, as read_raw_bids would return them, with
        the changes of the condition sets, else from the condition sets, else
        from the annotations of the raw file. They are empty for recordings
        without events, e.g. empty-room recordings. Renamed events are renamed
        in the loaded annotations only.
        """
        event_id, renamed = self._changed_event_id(recording)
        descriptions = set(raw.annotations.description)
        renamed = {old: new for old, new in renamed.items() if old in descriptions}
        if renamed:
            raw.annotations.rename(renamed)
        if not event_id and len(raw.annotations):
            _, event_id = mne.events_from_annotations(raw, verbose=False)
        return event_id

    @staticmethod
    def load_events(raw, event_id):
        """Return the events of raw data from ``load_raw`` and its event IDs."""
        return events_from_raw(raw, event_id)

    def condition_sets(self) -> list[ConditionSet]:
        """Return the condition sets of the pipeline."""
        return condition_sets(self.get("conditions"))

    def condition_sets_of(self, recording: BIDSPath) -> list[ConditionSet]:
        """Return the condition sets of the dataset of a recording."""
        return self.condition_sets()

    def recording_name(self, recording: BIDSPath) -> str:
        """Return the name identifying a recording in the history of results."""
        return recording.basename

    def event_id(self, recording: BIDSPath | str) -> dict[str, int]:
        """Return the event IDs of a recording.

        These come from its events.tsv with the changes of the condition sets,
        see ``changed_event_id``, else from the condition sets.
        """
        return self._changed_event_id(recording)[0]

    def _changed_event_id(
        self, recording: BIDSPath | str
    ) -> tuple[dict[str, int], dict[str, str]]:
        """Return the event IDs of a recording and its renamed events."""
        recording = self.recording_path(recording)
        sets = self.condition_sets()
        dataset_ids = read_event_id(recording)
        if not dataset_ids:
            return recording_event_id(sets, recording), {}
        return changed_event_id(
            dataset_ids, recording_event_id_changes(sets, recording)
        )

    def conditions(self, recording: BIDSPath | str) -> dict[str, Condition]:
        """Return the conditions defined for a recording by name.

        ``conditions(recording)["left"].select(epochs)`` selects the trials of a
        condition, for example.
        """
        recording = self.recording_path(recording)
        return recording_conditions(self.condition_sets(), recording)

    def condition_names(self) -> list[str]:
        """Return the names of all conditions of the pipeline."""
        return condition_names(self.condition_sets())

    def set_conditions(
        self, sets: list[dict[str, Any]], renamed: dict[str, str] | None = None
    ) -> None:
        """Store the condition sets and update the conditions nodes select.

        Selected conditions follow ``renamed``, the new entries by old entry,
        see ``condition_entry``, and are dropped if they were removed.
        """
        renamed = renamed or {}
        old_entries = selection_entries(self.condition_sets())
        self.set("conditions", sets)
        entries = selection_entries(self.condition_sets())
        for choices in self._condition_choices().values():
            for parameter, selected in choices.items():
                if not isinstance(selected, list):
                    continue
                updated = [
                    entry if entry in entries else renamed.get(entry, entry)
                    for entry in selected
                ]
                # Conditions that were missing before stay selected.
                choices[parameter] = [
                    entry
                    for entry in dict.fromkeys(updated)
                    if entry in entries or entry not in old_entries
                ]
        self._profile_dirty = True
        self._delayed_flush()
        self.signals.conditions_changed.emit()
        self.refresh_input_outputs()

    def selected_conditions(
        self, function_name: str, parameter: str, recordings, available=None
    ) -> list[Condition]:
        """Return the conditions a node's ``ConditionGui`` parameter selects.

        ``recordings`` is the recording of the item, or the recordings of a
        group, whose conditions are paired by name. Without a selection, all
        trials form the condition ``"all"``. A condition selected in one
        condition set only applies to the recordings of that set, see
        ``select_conditions``.

        ``available`` are the conditions of the node's inputs, if these are per
        condition, e.g. after a node selecting conditions. Then the node runs
        for the selected ones of them, without a selection for all of them.
        """
        entries = self.func_parameters(function_name).get(parameter) or []
        members = recordings if isinstance(recordings, list) else [recordings]
        sets = self.condition_sets()
        if available is not None and not entries:
            defined = {ALL_TRIALS: Condition(ALL_TRIALS)}
            for member in members:
                for name, condition in self.conditions(member).items():
                    defined.setdefault(name, condition)
            return [defined[name] for name in available if name in defined]
        if not entries:
            return [Condition(ALL_TRIALS)]
        selected, missing, differing = {}, list(entries), set()
        for member in members:
            conditions, member_missing = select_conditions(
                self.condition_sets_of(member), member, entries
            )
            missing = [entry for entry in missing if entry in member_missing]
            for condition in conditions:
                if selected.setdefault(condition.name, condition) != condition:
                    differing.add(condition.name)
        conditions = list(selected.values())
        if missing:
            where = members[0].basename if len(members) == 1 else "the group"
            logger.warning(
                f"The conditions {missing} of {function_name} are not defined for "
                f"{where}, see BIDS > Events and conditions."
            )
        if differing:
            logger.warning(
                f"The conditions {sorted(differing)} are defined with other events "
                f"for some members of the group, {function_name} gets those of the "
                "first. Select them in a node before it, which runs per recording."
            )
        if available is not None:
            set_names = {condition_set.name for condition_set in sets}
            unavailable = [
                entry
                for entry in entries
                if split_entry(entry, set_names)[1] not in available
            ]
            if unavailable:
                logger.warning(
                    f"The conditions {unavailable} of {function_name} are not "
                    "selected by the nodes before it."
                )
            conditions = [c for c in conditions if c.name in available]
        return conditions

    # Used by generated pipelines to run nodes per condition, see conditions.py
    all_conditions = staticmethod(all_conditions)
    call_per_condition = staticmethod(call_per_condition)
    condition_label = staticmethod(condition_label)

    @staticmethod
    def read_conditions(read_function, path, **kwargs) -> ConditionResults:
        """Read the data saved per condition instead of ``path``."""
        paths = condition_paths(path)
        if not paths:
            raise FileNotFoundError(f"No data saved per condition for {path}.")
        return ConditionResults(
            {name: read_function(file, **kwargs) for name, file in paths.items()}
        )

    def recording_path(self, recording: BIDSPath | str) -> BIDSPath:
        """Return the path of a recording, given by its file name, in the dataset."""
        if isinstance(recording, str):
            recording = get_bids_path_from_fname(recording)
        return recording.copy().update(root=self.bids_root)

    def load_raw_er(self, items: BIDSPath | list[BIDSPath]):
        """Load associated empty-room raw data, preserving file/group input shape."""
        if isinstance(items, list):
            return [self.load_raw(self.resolve_empty_room(path))[0] for path in items]
        return self.load_raw(self.resolve_empty_room(items))[0]

    def load_info(self, items, raw=None):
        """Load measurement info for one or multiple bids-paths.

        Parameters
        ----------
        items : BIDSPath | list[BIDSPath]
            A single bids-path (file-target) or a list of bids-paths
            (group-target).
        raw : mne.io.Raw | Iterable[mne.io.Raw] | None
            Already loaded raw data(s) to take the info from, matching the
            shape of `items`. If None, info is read from disk directly.

        Returns
        -------
        info
            If `items` is a single bids-path, an `mne.Info` instance.
            If `items` is a list, a list of `mne.Info` instances, one per
            member.
        """

        def _load(bp):
            return read_recording_info(bp.copy().update(root=self.bids_root))

        if isinstance(items, list):
            if raw is not None:
                return [r.info for r in raw]
            return [_load(bp) for bp in items]
        if raw is not None:
            return raw.info
        return _load(items)

    def load_anat(self, items: BIDSPath | list[BIDSPath]) -> Path | list[Path]:
        """Return matching T1w paths for recordings without loading image data."""

        def _load(bp: BIDSPath) -> Path:
            if bp.datatype == "anat":
                path = bp.copy().update(root=self.bids_root).fpath
            else:
                path = self.find_recording_anat(bp).fpath
            if not path.is_file():
                raise FileNotFoundError(f"Anatomy image is missing: {path}.")
            return path

        if isinstance(items, list):
            return [_load(bp) for bp in items]
        return _load(items)

    def find_recording_anat(self, recording: BIDSPath) -> BIDSPath:
        """Find the matching session-specific or subject-level T1w anatomy."""
        return self._match_recording_anat(
            recording, self._get_datatype_candidates("anat")
        )

    @staticmethod
    def _match_recording_anat(
        recording: BIDSPath, candidates: list[BIDSPath]
    ) -> BIDSPath:
        """Choose the most specific unambiguous T1w candidate for a recording."""
        matching = [
            path
            for path in candidates
            if path.subject == recording.subject
            and path.suffix == "T1w"
            and path.session in (None, recording.session)
        ]
        if recording.session is not None:
            session_specific = [
                path for path in matching if path.session == recording.session
            ]
            if session_specific:
                matching = session_specific
        if not matching:
            raise FileNotFoundError(
                f"No matching T1w anatomy (missing) for {recording.basename}."
            )
        if len(matching) > 1:
            paths = ", ".join(sorted(str(path.fpath) for path in matching))
            raise ValueError(
                f"Ambiguous T1w anatomy for {recording.basename}: {paths}."
            )
        return matching[0]

    def load_subject(self, subject):
        result = subject in self.get_datatype_items("subject")
        if not result:
            logger.warning(
                f"Subject {subject} not found in FreeSurfer subjects directory!"
            )
            return False
        return subject

    def load_recording_subject(
        self, items: BIDSPath | list[BIDSPath]
    ) -> str | list[str]:
        """Load the MRI subject of a recording, or one per recording of a group."""
        if isinstance(items, list):
            return [self.resolve_recording_subject(path) for path in items]
        return self.resolve_recording_subject(items)

    def load_trans(self, items: BIDSPath | list[BIDSPath]):
        """Load head-to-MRI transformations using the coregistration lookup rules."""
        root = self.ensure_deriv_root(interactive=False)
        other_roots = self.other_derivative_roots()

        def load(recording: BIDSPath):
            path = find_trans(recording, root, other_roots)
            if path is None:
                raise FileNotFoundError(
                    f"No transformation for {recording.basename} in the "
                    "derivatives folders."
                )
            return mne.read_trans(path)

        if isinstance(items, list):
            return [load(path) for path in items]
        return load(items)

    ####################################################################################
    # Parameters
    ####################################################################################
    def get_default(self, parameter_name: str, function_name: str) -> Any:
        """Get the default value for a given parameter name."""
        parameter_meta = self.get_parameter_meta(parameter_name, function_name)
        if "default" not in parameter_meta:
            # E.g. an argument without a default, imported as a parameter
            return fallback_default(parameter_meta)
        # A copy, since widgets change lists in place, e.g. checked conditions.
        return deepcopy(parameter_meta["default"])

    def parameter(self, parameter_name: str, function_name: str) -> Any:
        """Get a specific parameter from the project parameters."""
        if is_subjects_dir(parameter_name):
            # Set for the dataset, not for single nodes
            return self.subjects_dir
        if parameter_name == self._condition_parameter(function_name):
            # Conditions are stored with the dataset defining them.
            choices = self._condition_choices().get(function_name, {})
            if parameter_name in choices:
                return choices[parameter_name]
            # Not yet moved from a pipeline file of an earlier version
            legacy = self.get("parameters").get(function_name, {})
            if parameter_name in legacy:
                return legacy[parameter_name]
            return self.get_default(parameter_name, function_name)

        parameters = self._stored_parameters(function_name, parameter_name)
        values = self._parameter_values(parameters, function_name, parameter_name)
        if parameter_name not in values:
            # logger.debug(
            #     f"Parameter '{parameter_name}' not found in project for function '{function_name}'. Setting default value."
            # )
            value = self.get_default(parameter_name, function_name)
            self.set_parameter(parameter_name, value, function_name)
            return value

        return values[parameter_name]

    def has_parameter(self, parameter_name: str, function_name: str) -> bool:
        """Whether a value of a parameter is stored."""
        parameters = self._stored_parameters(function_name, parameter_name)
        values = self._parameter_values(parameters, function_name, parameter_name)
        return parameter_name in values

    def _stored_parameters(self, function_name: str, parameter_name: str) -> dict:
        """Return the parameters by node which have those of a node for this dataset.

        The view of a plot node is the same for all datasets.
        """
        settings = self._dataset_node(function_name)
        if settings.get("mode") == OWN and parameter_name != VIEW:
            return settings["parameters"]
        return self.get("parameters")

    def _parameter_values(
        self, parameters: dict, function_name: str, parameter_name: str
    ) -> dict:
        """Return the stored parameters of a node, which can be changed in place.

        A plot node keeps those of each view, so that they are back after trying
        another view.
        """
        values = parameters.setdefault(function_name, {})
        if parameter_name == VIEW or not self.is_plot_node(function_name):
            return values
        view = self.get("parameters").get(function_name, {}).get(VIEW)
        return values.setdefault(view or DATA, {})

    def set_parameter(
        self, parameter_name: str, value: Any, function_name: str
    ) -> None:
        """Set a specific parameter in the project parameters."""
        if parameter_name == self._condition_parameter(function_name):
            choices = self._condition_choices()
            choices.setdefault(function_name, {})[parameter_name] = value
            # The entry tells that this pipeline has the node, see forget_node.
            parameters = self.get("parameters")
            parameters.setdefault(function_name, {}).pop(parameter_name, None)
            self._profile_dirty = True
            self._delayed_flush()
            return
        parameters = self._stored_parameters(function_name, parameter_name)
        values = self._parameter_values(parameters, function_name, parameter_name)
        values[parameter_name] = value
        if parameters is self.get("parameters"):
            self.set("parameters", parameters)
        else:
            self.set("dataset_nodes", self.get("dataset_nodes"))

    def _condition_parameter(self, function_name: str) -> str | None:
        """Return the parameter of a node selecting conditions, if any."""
        try:
            return condition_parameter(self.get_function_meta(function_name))
        except KeyError:
            return None

    def _condition_choices(self) -> dict[str, dict[str, Any]]:
        """Return the conditions selected by the nodes, by node name."""
        return self.dataset_profile().setdefault("condition_choices", {})

    def find_io(
        self, kind: str, candidates: list[str], override: Any = None
    ) -> IOMatch | None:
        """Find the function reading or writing the data of candidate ports.

        A port's own ``read``/``write`` value (``override``) takes precedence
        over the built-in registry. It refers to a plugin function, or to a
        registered mne function if no plugin provides one with that name.
        """
        match = find_io_function(kind, candidates, override)
        if match is not None and not match.builtin:
            match.builtin = (
                match.function not in self.function_meta
                and match.function in self.io_meta
            )
        return match

    def io_meta_for(self, match: IOMatch) -> dict[str, Any]:
        """Get the metadata of the function of an I/O match."""
        if match.builtin:
            return self.io_meta[match.function]
        return self.get_function_meta(match.function)

    def func_parameters(self, function_name, connected=()):
        """Get the parameters for a specific function from the project.

        Those also available as input are left out if they are ``connected``.
        """
        func_meta = self.get_function_meta(function_name)
        params = {
            pn: self.parameter(pn, function_name)
            for pn in func_meta["parameters"]
            if pn not in connected
        }
        return params

    def function_target(self, function_name: str) -> str | None:
        """Return what a node runs for, one of ``run_levels.LEVELS``."""
        meta = self.get_function_meta(function_name)
        if meta.get("report"):
            per_group = self.parameter("report_per", function_name) == "group"
            return "group" if per_group else "file"
        return meta.get("target")

    def writes_subject_files(self, function_name: str) -> bool:
        """Whether a node only writes files of the FreeSurfer subject.

        Its outputs only pass on inputs or the subject, e.g. of recon-all, so there
        is no data to save, see ``SubjectFiles``.
        """
        meta = self.get_function_meta(function_name)
        outputs = meta["outputs"]
        return (
            ("command" in meta or bool(meta.get("uses_freesurfer")))
            and meta.get("target", "file") == "file"
            and "subject" in {*meta["inputs"], *outputs}
            and outputs.keys() <= {*meta["inputs"], "subject"}
            and not any(
                self.find_io(
                    "write",
                    [name, *output.get("accepted_ports", [])],
                    output.get("write"),
                )
                for name, output in outputs.items()
            )
        )

    def written_subject(self, function_name: str, inputs: dict[str, Any]) -> str | None:
        """Return the FreeSurfer subject a node writes files of, if it is known."""
        source = self.get_function_meta(function_name).get("bids_subject_from")
        if source:
            image = inputs.get(source)
            label = get_bids_path_from_fname(image).subject if image else None
            return f"sub-{label}" if label else None
        subject = inputs.get("subject")
        return subject if isinstance(subject, str) else None

    def freesurfer_runtime(self):
        """Discover the execution environment in the selected WSL distribution."""
        return discover_freesurfer(distribution=self.settings.get("wsl_distribution"))

    def execute_external(self, function_name: str, **kwargs: Any) -> Any:
        """Execute a command node or FreeSurfer-dependent Python function."""
        try:
            return self._execute_external(function_name, **kwargs)
        except subprocess.CalledProcessError as error:
            # Without the long command that sets up the environment
            raise ExternalError(
                f"{function_name} ended with exit code {error.returncode}. "
                "Its output above usually shows the reason."
            ) from None

    def _execute_external(self, function_name: str, **kwargs: Any) -> Any:
        metadata = self.get_function_meta(function_name)
        uses_freesurfer = metadata.get("uses_freesurfer", False)
        if "command" in metadata:
            subject_source = metadata.get("bids_subject_from")
            if subject_source:
                image = kwargs.get(subject_source)
                if image is None:
                    raise ValueError(f"{function_name} requires '{subject_source}'.")
                if "subject" in kwargs:
                    raise ValueError(
                        f"{function_name} derives 'subject' from '{subject_source}'; "
                        "do not supply it explicitly."
                    )
                subject = get_bids_path_from_fname(image).subject
                if subject is None:
                    raise ValueError(f"No BIDS subject found in {image}.")
                kwargs["subject"] = f"sub-{subject}"
            output_names = list(metadata.get("outputs", {}))
            missing = [name for name in output_names if name not in kwargs]
            if missing:
                raise ValueError(
                    f"Command outputs must name supplied arguments: {missing}."
                )
            argv = build_command(metadata, kwargs)
            if uses_freesurfer:
                run_freesurfer_subprocess(
                    argv,
                    self.ensure_subjects_dir(interactive=False),
                    runtime=self.freesurfer_runtime(),
                )
            else:
                stream_subprocess(argv)
            outputs = tuple(kwargs[name] for name in output_names)
            if len(outputs) == 1:
                return outputs[0]
            return outputs if outputs else None
        if not uses_freesurfer:
            raise ValueError(f"{function_name} is not an external-execution node.")
        if metadata.get("class_name"):
            raise ValueError("FreeSurfer subprocess calls cannot be instance methods.")
        plugin = self.plugins[self.get_plugin_from_function(function_name)]
        function = getattr(
            plugin,
            metadata.get("callable_name", CodeGenerator.base_func_name(function_name)),
        )
        subjects_dir = self.ensure_subjects_dir(interactive=False)
        names = [*metadata.get("parameters", {}), *metadata.get("inputs", {})]
        kwargs.update(dict.fromkeys(filter(is_subjects_dir, names), subjects_dir))
        result = run_freesurfer_function(
            function, kwargs, subjects_dir, runtime=self.freesurfer_runtime()
        )
        output_names = list(metadata.get("outputs", {}))
        if result is not None or not output_names:
            return result
        # Functions like make_watershed_bem only modify files, so forward inputs.
        missing = [name for name in output_names if name not in kwargs]
        if missing:
            raise ValueError(
                f"{function_name} returned None and cannot provide outputs {missing}."
            )
        outputs = tuple(kwargs[name] for name in output_names)
        return outputs[0] if len(outputs) == 1 else outputs

    def get_func_from_param(self, parameter_name: str) -> list:
        """Get the function name(s) associated with a specific parameter
        name."""
        associated_functions = [
            func_name
            for func_name, func_meta in self.function_meta.items()
            if parameter_name in func_meta.get("parameters", {})
        ]
        return associated_functions

    def get_matching_functions(self, name: str, meta: dict, port_type: str) -> list:
        """Return the sorted names of functions that a port can be connected to.

        ``meta`` holds the ``types`` and ``accepted_ports`` of the port, which is
        an input ("in") or output ("out").
        """

        def named(port, port_meta):
            # An empty list only accepts the name of the port.
            accepted = [port, *port_meta.get("accepted_ports", [])]
            return {**port_meta, "accepted_ports": accepted}

        if port_type == "out":
            return sorted(
                func
                for func, func_meta in self.function_meta.items()
                if any(
                    ports_match(name, meta, port, named(port, port_meta))
                    for port, port_meta in func_meta.get("inputs", {}).items()
                )
            )
        return sorted(
            func
            for func, func_meta in self.function_meta.items()
            if any(
                ports_match(port, named(port, port_meta), name, meta)
                for port, port_meta in func_meta.get("outputs", {}).items()
            )
        )

    ####################################################################################
    # Plugins
    ####################################################################################
    @staticmethod
    def _expose_plugin_functions(plugin, functions, script_path) -> list[str]:
        """Expose configured functions from the script or their declared modules.

        Returns the functions whose declared module does not provide them, for
        example because the installed version of that package is older.
        """
        if hasattr(vars(plugin).get("__getattr__"), "deferred"):
            # Reloading defers the functions again, without importing them now.
            del plugin.__getattr__
        can_defer = isinstance(plugin, ModuleType) and "__getattr__" not in vars(plugin)
        deferred = {}
        source_names = {}
        missing_functions = [
            function_name
            for function_name in functions
            if not hasattr(plugin, function_name)
            and "command" not in functions[function_name]
        ]
        script_module = None
        if missing_functions and script_path is not None:
            script_path = Path(script_path)
            if script_path.is_file():
                if hasattr(plugin, "__path__"):
                    module_name = f"{plugin.__name__}.{script_path.stem}"
                    script_module = import_module(module_name)
                elif (
                    Path(getattr(plugin, "__file__", "")).resolve()
                    == script_path.resolve()
                ):
                    script_module = plugin
                else:
                    raise ValueError(
                        f"Cannot expose functions from '{script_path}' for plugin "
                        f"'{plugin.__name__}'."
                    )
        # Selections sharing a plugin attribute, e.g. a:Data and b:Data.normalize,
        # must refer to one object. Modules are only imported where this or the
        # plugin's own attributes could conflict.
        api_modules = defaultdict(dict)
        for function_name, func_meta in functions.items():
            if not func_meta.get("api_reference"):
                continue
            module_name = func_meta.get("module_name")
            if not module_name:
                raise ValueError(f"Missing API module for '{function_name}'.")
            api_modules[function_name.split(".", 1)[0]][function_name] = module_name
        unavailable = []
        for attribute, selections in api_modules.items():
            defined = [
                actual
                for source in (plugin, script_module)
                if (actual := getattr(source, attribute, None)) is not None
            ]
            if not defined and len(set(selections.values())) == 1:
                continue
            expected = {}
            for function_name, module_name in selections.items():
                try:
                    obj = getattr(import_module(module_name), attribute, None)
                except ImportError as error:
                    logger.warning(f"Cannot import '{module_name}': {error}")
                    unavailable.append(function_name)
                    continue
                if obj is not None:
                    expected[function_name] = obj
            if len({id(obj) for obj in expected.values()}) > 1:
                raise ValueError(
                    f"API placeholders {sorted(expected)} refer to different "
                    f"objects named '{attribute}'."
                )
            for actual in defined:
                if expected and actual is not next(iter(expected.values())):
                    raise ValueError(
                        f"The plugin's '{attribute}' conflicts with API "
                        f"placeholders {sorted(expected)}."
                    )
        for function_name in missing_functions:
            if function_name in unavailable:
                continue
            function = getattr(script_module, function_name, None)
            func_meta = functions[function_name]
            module_name = func_meta.get("module_name")
            if function is None and module_name and not func_meta.get("class_name"):
                # Only library functions, so that modules of the plugin that cannot
                # be imported are still found when it is loaded.
                deferrable = can_defer and bool(func_meta.get("api_reference"))
                if deferrable and module_name not in source_names:
                    source_names[module_name] = _source_names(module_name)
                if deferrable and function_name in source_names[module_name]:
                    deferred[function_name] = module_name
                    continue
                try:
                    module = import_module(module_name)
                except ImportError as error:
                    logger.warning(f"Cannot import '{module_name}': {error}")
                    module = None
                if (
                    deferrable
                    and module is not None
                    and function_name not in vars(module)
                    and function_name in dir(module)
                ):
                    deferred[function_name] = module_name
                    continue
                function = getattr(module, function_name, None)
                if function is None:
                    unavailable.append(function_name)
            if function is not None:
                setattr(plugin, function_name, function)
        if deferred:
            _defer_functions(plugin, deferred)
        return unavailable

    def load_plugin(self, plugin, plugin_name, plugin_meta):
        """Load the configuration file for a plugin."""
        config_path = plugin_meta.get("config_path")
        # config-path can already be the config-dict if suplied by load_plugin_code
        if isinstance(config_path, dict):
            functions = config_path
        elif isfile(config_path):
            functions = load_json(config_path, no_gui=False)
        else:
            raise ValueError(
                f"Invalid config_path for plugin '{plugin_name}': {config_path}. Must be a dict or a valid path to a JSON config file."
            )
        functions = deepcopy(functions)
        if pop_plugin_format(functions):
            raise_user_attention(
                f"The plugin '{plugin_name}' was saved by a newer version of "
                "mne-nodes. Update mne-nodes to use all of its settings."
            )
        # add plugin-name to function metadata for later retrival
        for func, func_meta in functions.items():
            if not isinstance(func_meta, dict):
                raise TypeError(
                    f"Invalid metadata for function '{func}' in plugin '{plugin_name}'. Expected a dict, got {type(func_meta).__name__}."
                )
            expand_function_meta(func_meta)
            if not isinstance(func_meta.get("uses_freesurfer", False), bool):
                raise TypeError(f"uses_freesurfer must be boolean for '{func}'.")
            if not isinstance(func_meta.get("plot"), bool | None):
                raise TypeError(f"plot must be boolean for '{func}'.")
            subject_files = func_meta.get("subject_files", [])
            if not isinstance(subject_files, list) or not all(
                isinstance(name, str) for name in subject_files
            ):
                raise TypeError(f"subject_files must be a list of paths for '{func}'.")
            if "command" in func_meta:
                build_command(func_meta, {})
                if func_meta.get("class_name"):
                    raise ValueError(f"Command '{func}' cannot have a class_name.")
                missing_outputs = (
                    func_meta.get("outputs", {}).keys()
                    - func_meta.get("command_args", {}).keys()
                )
                if missing_outputs:
                    raise ValueError(
                        f"Command '{func}' outputs need command argument mappings: "
                        f"{sorted(missing_outputs)}."
                    )
            func_meta["plugin"] = plugin_name
        unavailable = self._expose_plugin_functions(
            plugin, functions, plugin_meta.get("script_path")
        )
        if unavailable:
            logger.warning(
                "Plugin %r: skipped functions missing from the installed packages: %s",
                plugin_name,
                ", ".join(unavailable),
            )
            for function_name in unavailable:
                del functions[function_name]
        self._follow_renamed_plugin(plugin_name)
        aliases = deepcopy(self.get("function_aliases", {}))
        plugin_aliases = aliases.setdefault(plugin_name, {})
        resolved_functions = {}
        for name, meta in functions.items():
            alias = plugin_aliases.get(name, name)
            if alias is None:
                continue
            if alias != name:
                if (
                    not isinstance(alias, str)
                    or not alias.isidentifier()
                    or keyword.iskeyword(alias)
                ):
                    raise ValueError(f"Invalid saved function alias: {alias!r}.")
                meta["callable_name"] = name
            if alias in resolved_functions:
                raise ValueError(f"Duplicate saved function alias: {alias!r}.")
            resolved_functions[alias] = meta
        functions = resolved_functions
        duplicate_functions = [
            fn
            for fn in functions
            if fn in self.function_meta
            and self.function_meta[fn].get("plugin") != plugin_name
            and not self.function_meta[fn].get("builtin")
        ]
        old_functions = {
            fn: deepcopy(meta)
            for fn, meta in self.function_meta.items()
            if meta.get("plugin") == plugin_name
            or (meta.get("builtin") and fn in functions)
        }
        if duplicate_functions:
            if not can_ask_user():
                raise ValueError(
                    f"Unresolved function conflicts in {plugin_name!r}: "
                    f"{duplicate_functions}. Resolve them in the GUI or an "
                    "interactive terminal first."
                )

            choices = resolve_function_conflicts(
                {
                    name: (self.function_meta[name]["plugin"], plugin_name)
                    for name in duplicate_functions
                }
            )
            if choices is None:
                raise RuntimeError(f"Loading plugin {plugin_name!r} was cancelled.")
            # The version that is not used is saved with the alias None.
            for name in duplicate_functions:
                if choices[name] == plugin_name:
                    existing = self.function_meta[name]
                    aliases.setdefault(existing["plugin"], {})[
                        existing.get("callable_name", name)
                    ] = None
                    old_functions[name] = deepcopy(existing)
                else:
                    unused = functions.pop(name)
                    plugin_aliases[unused.get("callable_name", name)] = None
            self.set("function_aliases", aliases)
            logger.info("Resolved function conflicts for plugin %s", plugin_name)
        self._unload_plugin_session(plugin_name, remove_nodes=False)
        version = plugin_version(plugin, plugin_meta)
        self.register_plugin(
            plugin_name, {**plugin_meta, "version": version} if version else plugin_meta
        )
        self.plugins[plugin_name] = plugin
        self.function_meta.update(functions)
        self.signals.functions_changed.emit(old_functions)

    def _follow_renamed_plugin(self, plugin_name: str) -> None:
        """Move what was saved under former names of a plugin to its current name.

        Its registration is replaced in :meth:`register_plugin`, so that it is kept
        if the renamed plugin cannot be loaded.
        """
        for old, new in RENAMED_PLUGINS.items():
            if new != plugin_name:
                continue
            aliases = self.get("function_aliases", {})
            if old in aliases:
                old_aliases = aliases.pop(old)
                aliases.setdefault(new, old_aliases)
                self.set("function_aliases", aliases)
            if old in self.get("removed_plugins", []):
                self._mark_plugin_removed(old, False)
                self._mark_plugin_removed(new, True)
            disabled = set(self.settings.get("disabled_plugins", []))
            if old in disabled:
                self.settings.set("disabled_plugins", list(disabled - {old} | {new}))
            # It may still be loaded, e.g. from its folder.
            if old in self.plugins:
                self.plugins[new] = self.plugins.pop(old)
            for meta in self.function_meta.values():
                if meta.get("plugin") == old:
                    meta["plugin"] = new

    def register_plugin(self, plugin_name: str, plugin_meta: dict) -> None:
        """Register a plugin in the project and its source paths on this device.

        The project keeps only the plugin's type, identity and version, so it
        can be shared between devices. Paths of local plugins are device
        settings, those of installed plugins are found again in each session.
        """
        registration = {
            key: value
            for key, value in plugin_meta.items()
            if key not in PLUGIN_SOURCE_KEYS or isinstance(value, dict)
        }
        # Exported projects bring their plugins at paths relative to the project.
        previous = self.get("plugin_meta", {}).get(plugin_name, {})
        registration |= {
            key: previous[key]
            for key in PLUGIN_SOURCE_KEYS
            if isinstance(previous.get(key), str)
            and not Path(previous[key]).is_absolute()
        }
        paths = {
            key: Path(plugin_meta[key])
            for key in PLUGIN_SOURCE_KEYS
            if isinstance(plugin_meta.get(key), (str, Path))
        }
        if plugin_meta.get("plugin_type") == "path":
            plugin_config = self.settings.get("plugin_config", {})
            if paths and plugin_config.get(plugin_name) != paths:
                plugin_config[plugin_name] = paths
                self.settings.set("plugin_config", plugin_config)
        else:
            self.package_plugin_paths[plugin_name] = paths
        registrations = self.get("plugin_meta", {})
        for old, new in RENAMED_PLUGINS.items():
            if new == plugin_name:
                registrations.pop(old, None)
        self.set_dict_value("plugin_meta", plugin_name, registration)
        self._mark_plugin_removed(plugin_name, False)

    def _mark_plugin_removed(self, plugin_name: str, removed: bool) -> None:
        """Save whether discovery must not add a plugin to this pipeline again."""
        names = set(self.get("removed_plugins", []))
        if (plugin_name in names) is not removed:
            self.set("removed_plugins", sorted(names ^ {plugin_name}))

    def plugin_paths(self, plugin_name: str) -> dict[str, Any]:
        """Return the source paths of a registered plugin on this device.

        Exported projects and pipelines of older versions store the paths in
        the project. Existing paths known on this device take precedence.
        """
        meta = self.get("plugin_meta", {}).get(plugin_name, {})
        paths = {
            key: meta[key]
            for key in PLUGIN_SOURCE_KEYS
            if isinstance(meta.get(key), (str, Path))
        }
        if meta.get("plugin_type") == "path":
            device = self.settings.get("plugin_config", {}).get(plugin_name, {})
        else:
            device = self.package_plugin_paths.get(plugin_name, {})
        config_path = device.get("config_path")
        if not paths or (config_path is not None and Path(config_path).is_file()):
            paths |= device
        return paths

    def load_plugin_module(self, plugin, *, source: dict | None = None):
        """Load a package, preserving its actual activation source."""
        plugin_name = getattr(plugin, "PLUGIN_NAME", None) or plugin.__name__
        config_path = getattr(plugin, "CONFIG_PATH", None)
        if config_path is None:
            raise ValueError(
                "CONFIG_PATH must be defined in __init__.py of the plugin!"
            )
        plugin_meta = {
            "config_path": config_path,
            "plugin_type": "module",
            "module_name": plugin.__name__,
        }
        script_path = getattr(plugin, "SCRIPT_PATH", None)
        if script_path is not None:
            plugin_meta["script_path"] = script_path
        plugin_github = getattr(plugin, "PLUGIN_GITHUB", None)
        if plugin_github is not None:
            plugin_meta["plugin_github"] = plugin_github
        if source is not None:
            plugin_meta.update(source)
        self.load_plugin(plugin, plugin_name, plugin_meta)

    def load_plugin_entry_point(
        self, distribution_name: str, entry_point_name: str
    ) -> None:
        """Activate one explicitly selected installed plugin in this project."""
        entry = find_plugin_entry_point(distribution_name, entry_point_name)
        plugin = entry.load()
        if not isinstance(plugin, ModuleType):
            raise TypeError(
                f"Plugin entry point '{entry_point_name}' must reference a module."
            )
        self.load_plugin_module(
            plugin,
            source={
                "plugin_type": "entry_point",
                "distribution_name": distribution_name,
                "entry_point_name": entry_point_name,
            },
        )

    def _load_package_plugin(self, plugin_name: str, plugin_meta: dict) -> None:
        """Load a registered plugin from an installed package.

        Raises
        ------
        MissingPluginError
            If the package is not installed.
        """
        if plugin_meta.get("plugin_type") == "entry_point":
            try:
                find_plugin_entry_point(
                    plugin_meta["distribution_name"], plugin_meta["entry_point_name"]
                )
            except LookupError as error:
                raise MissingPluginError(str(error)) from error
            self.load_plugin_entry_point(
                plugin_meta["distribution_name"], plugin_meta["entry_point_name"]
            )
            return
        # Registrations of older versions only name the plugin module.
        module_name = plugin_meta.get("module_name") or plugin_name
        try:
            plugin = import_module(module_name)
        except ModuleNotFoundError as error:
            # A missing dependency of the plugin is an error of the plugin.
            if error.name not in (module_name, module_name.split(".")[0]):
                raise
            raise MissingPluginError(
                f"The package providing module '{module_name}' is not installed."
            ) from error
        self.load_plugin_module(plugin)

    def load_plugin_path(
        self, config_path: str | Path | None, *, previous_name: str | None = None
    ):
        """Load a local plugin, migrating legacy registrations after success.

        If ``config_path`` is None or missing, the user selects the plugin's
        folder. Its location is saved in the settings of this device.
        """
        if config_path is None or not Path(config_path).is_file():
            name = previous_name or Path(config_path or "").stem
            raise_user_attention(
                f"The plugin '{name}' was not found on this device. Please select "
                "its folder. The location is remembered for all pipelines.",
                message_type="info",
            )
            folder = get_user_input(
                f"Select the current folder of the plugin {name}.", input_type="folder"
            )
            if folder is None:
                return
            config_path = find_plugin_config(Path(folder))
        config_path = Path(config_path).resolve()
        pattern = r"([\w_]+)_config\.json$"
        match = re.search(pattern, str(config_path))
        if match:
            plugin_name = match.group(1)
        else:
            raise RuntimeError(
                "Plugin config file name must be in the format '<plugin_name>_config.json'"
            )
        folder_path = Path(config_path).parent
        script_path = Path(config_path).parent / f"{plugin_name}.py"
        if not isfile(script_path):
            raise RuntimeError(
                f"Expected script file '{script_path.name}' not found in {script_path.parent}. For just loading a plugin from a config-file, the script file is required to be in the same folder as the config-file and named like '<plugin_name>.py'."
            )
        if not plugin_name.isidentifier() or keyword.iskeyword(plugin_name):
            raise ValueError(
                f"Plugin name '{plugin_name}' is not a valid Python module name."
            )
        plugin_meta = {
            "config_path": config_path,
            "script_path": script_path,
            "plugin_type": "path",
        }
        init_path = folder_path / "__init__.py"
        # A standalone script may live in a non-plugin Python package.
        is_package = init_path.is_file() and any(
            isinstance(node, ast.Name)
            and node.id == "CONFIG_PATH"
            and isinstance(node.ctx, ast.Store)
            for node in ast.walk(ast.parse(init_path.read_text(encoding="utf-8")))
        )
        module_name = folder_path.name if is_package else plugin_name
        if not module_name.isidentifier() or keyword.iskeyword(module_name):
            raise ValueError(f"Invalid plugin package name '{module_name}'.")
        check_plugin_import_name(module_name)
        import_root = folder_path.parent if is_package else folder_path
        added_import_root = str(import_root) not in sys.path
        if added_import_root:
            sys.path.append(str(import_root))
        source_paths = {script_path}
        if is_package:
            source_paths.add(init_path)
        previous_modules = unload_plugin_modules(module_name, source_paths)
        try:
            spec = spec_from_file_location(
                module_name, init_path if is_package else script_path
            )
            if spec is None or spec.loader is None:
                raise ImportError(f"Could not load plugin module from '{script_path}'.")
            plugin = module_from_spec(spec)
            sys.modules[module_name] = plugin
            spec.loader.exec_module(plugin)
            registered_name = getattr(plugin, "PLUGIN_NAME", None) or plugin_name
            self.load_plugin(plugin, registered_name, plugin_meta)
        except BaseException:
            for name in list(sys.modules):
                if name == module_name or name.startswith(f"{module_name}."):
                    sys.modules.pop(name)
            sys.modules.update(previous_modules)
            if added_import_root:
                sys.path.remove(str(import_root))
            raise
        # Remove registrations of this plugin under its file name or old name.
        aliases = {plugin_name, previous_name} - {None, registered_name}
        registrations = self.get("plugin_meta", {})
        plugin_config = self.settings.get("plugin_config", {})
        for alias in aliases:
            if registrations.get(alias, {}).get("plugin_type") != "path":
                continue
            alias_path = self.plugin_paths(alias).get(
                "config_path", f"{alias}_config.json"
            )
            if Path(alias_path).name != config_path.name:
                continue
            old_functions = {
                fn: deepcopy(meta)
                for fn, meta in self.function_meta.items()
                if meta.get("plugin") == alias
            }
            self._unload_plugin_session(alias, remove_nodes=False)
            self.signals.functions_changed.emit(old_functions)
            registrations.pop(alias)
            if plugin_config.pop(alias, None) is not None:
                self.settings.set("plugin_config", plugin_config)
        self.set("plugin_meta", registrations)

    def load_recent_plugins(self, plugin_name: str | None = None) -> None:
        """Load plugins registered in the project config.

        Parameters
        ----------
        plugin_name : str | None
            If given, only this specific plugin is loaded.  If ``None`` (the
            default), all non-disabled plugins in ``plugin_meta`` are loaded.
        """
        disabled_plugins = set(self.settings.get("disabled_plugins", []))
        plugin_meta_all = self.get("plugin_meta", {})
        if plugin_name is None:
            plugin_names = list(plugin_meta_all)
            # They may still be loaded from the previous pipeline.
            for name in set(self.get("removed_plugins", [])) - set(plugin_names):
                if name in self.plugins:
                    self._unload_plugin_session(name)
        elif plugin_name in plugin_meta_all:
            plugin_names = [plugin_name]
        else:
            return
        saved_versions = {
            name: plugin_meta_all[name].get("version") for name in plugin_names
        }

        missing = {}
        failed = {}
        # Local plugins without a known location on this device
        unlocated = []
        for pname in plugin_names:
            if pname not in self.get("plugin_meta", {}):
                continue
            plugin_meta = plugin_meta_all[pname]
            if pname in disabled_plugins:
                logger.debug(f"Skipping disabled plugin '{pname}'.")
                continue
            plugin_type = plugin_meta.get("plugin_type")
            try:
                match plugin_type:
                    case "path":
                        config_path = self.plugin_paths(pname).get("config_path")
                        located = (
                            config_path is not None and Path(config_path).is_file()
                        )
                        if not located and plugin_name is None:
                            # An installed package may provide it, see discovery.
                            unlocated.append(pname)
                            continue
                        self.load_plugin_path(config_path, previous_name=pname)
                    case "entry_point" | "module" | "github":
                        try:
                            self._load_package_plugin(pname, plugin_meta)
                        except MissingPluginError:
                            # Another device may have used an installed package of
                            # a plugin that is a local folder on this device.
                            local = self.settings.get("plugin_config", {}).get(pname)
                            if (
                                local is None
                                or not Path(local["config_path"]).is_file()
                            ):
                                raise
                            self.load_plugin_path(
                                local["config_path"], previous_name=pname
                            )
                    case _:
                        logger.warning(
                            f"Unknown plugin type '{plugin_type}' for plugin "
                            f"'{pname}'. Skipping."
                        )
            except MissingPluginError as error:
                if plugin_name is not None:
                    raise
                missing[pname] = str(error)
            except Exception as error:
                # One broken plugin must not keep the app from starting.
                if plugin_name is not None:
                    raise
                logger.exception("Could not load plugin %s", pname)
                failed[pname] = f"{type(error).__name__}: {error}"
                if "distribution_name" in plugin_meta:
                    distribution = plugin_meta["distribution_name"]
                    entry_name = plugin_meta["entry_point_name"]
                    identity = f"{canonicalize_name(distribution)}:{entry_name}"
                    self.installed_plugins[identity] = {
                        "distribution_name": distribution,
                        "entry_point_name": entry_name,
                        "version": "",
                        "plugin_name": pname,
                        "error": failed[pname],
                    }
        if plugin_name is None:
            self.discover_installed_plugins()
            for pname in unlocated:
                if pname in self.plugins or pname not in self.get("plugin_meta", {}):
                    continue
                try:
                    self.load_plugin_path(None, previous_name=pname)
                except Exception as error:  # noqa: BLE001
                    # Reported to the user with the other failed plugins below.
                    logger.exception("Could not load plugin %s", pname)
                    failed[pname] = f"{type(error).__name__}: {error}"
                    continue
                if pname not in self.plugins and pname in self.get("plugin_meta", {}):
                    missing[pname] = "Its folder was not selected."
            # Discovery also finds packages of registrations from older versions.
            # Plugins that were renamed are registered under their new name.
            absent = self.get("plugin_meta", {}).keys() - self.plugins.keys()
            missing = {n: r for n, r in missing.items() if n in absent}
            failed = {n: r for n, r in failed.items() if n in absent}
            self.missing_plugins = missing | failed
            # Its nodes are now part of mne-nodes and the mne plugin.
            missing.pop("freesurfer", None)
            if missing:
                self._report_missing_plugins(missing)
            if failed:
                raise_user_attention(
                    "These plugins could not be loaded, so their nodes are "
                    "unavailable:\n"
                    + "\n".join(
                        f"- {name}: {reason}" for name, reason in failed.items()
                    )
                    + "\n\nSee the log for details. After fixing a plugin, restart "
                    "MNE-Nodes."
                )
            self._report_plugin_versions(saved_versions)

    def _report_plugin_versions(self, saved_versions: dict[str, str | None]) -> None:
        """Tell the user about plugins whose version differs from the pipeline's.

        Offers to update outdated plugins installed from a package index.
        """
        registrations = self.get("plugin_meta", {})
        changed = {}
        for name, saved in saved_versions.items():
            current = registrations.get(name, {}).get("version")
            if (
                saved
                and current
                and name in self.plugins
                and _comparable_version(saved) != _comparable_version(current)
            ):
                changed[name] = (saved, current)
        if not changed:
            return
        message = (
            "This pipeline was saved with other plugin versions than those on "
            "this device:\n"
            + "\n".join(
                f"- {name}: {saved} in the pipeline, {current} on this device"
                for name, (saved, current) in changed.items()
            )
            + "\n\nResults can differ between plugin versions."
        )
        updates = {}
        for name, (saved, current) in changed.items():
            distribution = registrations[name].get("distribution_name")
            saved_version = _comparable_version(saved)
            current_version = _comparable_version(current)
            if (
                distribution
                and isinstance(saved_version, Version)
                and isinstance(current_version, Version)
                and current_version < saved_version
                and not is_editable_distribution(distribution)
            ):
                updates[name] = f"{distribution}>={saved_version}"
        if not updates or not mne_nodes.gui_mode or getattr(sys, "frozen", False):
            raise_user_attention(
                message + "\n\nUpdate outdated plugins, e.g. with pip or by pulling "
                "their repository.",
                message_type="info",
            )
            return
        if not ask_user(message + f"\n\nUpdate {', '.join(updates)} now?"):
            return
        try:
            update_pip_packages(list(updates.values()))
            for name in updates:
                self.reload_plugins(name)
        except Exception as error:  # noqa: BLE001
            # The user is shown why the update failed.
            logger.exception("Could not update plugins")
            raise_user_attention(f"Updating plugins failed: {error}", "error")

    @staticmethod
    def _report_missing_plugins(missing: dict[str, str]) -> None:
        """Tell the user once about all plugins that are not installed."""
        lines = [f"- {name}: {reason}" for name, reason in missing.items()]
        if getattr(sys, "frozen", False):
            advice = (
                "The standalone application cannot install packages. Add these "
                "plugins from their folder with Plugins > Add Plugin..., or use "
                "MNE-Nodes in a Python environment."
            )
        else:
            advice = (
                "Add them with Plugins > Add Plugin..., from their folder or GitHub "
                "repository."
            )
        raise_user_attention(
            "Nodes of these plugins are unavailable until the plugin is installed "
            "or loaded:\n" + "\n".join(lines) + "\n\n" + advice
        )

    def discover_installed_plugins(self) -> None:
        """Enable new installed plugins without overriding saved registrations.

        Run at startup and when refreshing the manager, including packages
        installed externally since startup. Explicitly disabled plugins stay
        disabled, removed ones stay removed. Failed registrations remain visible in
        the manager with errors.
        """
        installed = {
            identity: record
            for identity, record in self.installed_plugins.items()
            if "error" in record
            and record.get("plugin_name") in self.get("plugin_meta", {})
        }
        for entry in get_plugin_entry_points():
            if entry.dist is None:
                continue
            distribution = entry.dist.name
            identity = f"{canonicalize_name(distribution)}:{entry.name}"
            record = {
                "distribution_name": distribution,
                "entry_point_name": entry.name,
                "version": entry.dist.version,
                "module_name": entry.module,
            }
            installed[identity] = record
            try:
                registered = self.get("plugin_meta", {})
                name = next(
                    (
                        name
                        for name, meta in registered.items()
                        if (
                            meta.get("entry_point_name") == entry.name
                            and canonicalize_name(meta.get("distribution_name", ""))
                            == canonicalize_name(distribution)
                        )
                        or (
                            meta.get("plugin_type") in ("module", "github")
                            and meta.get("module_name") == entry.module
                            and entry.attr is None
                        )
                    ),
                    None,
                )
                source = {
                    "plugin_type": "entry_point",
                    "distribution_name": distribution,
                    "entry_point_name": entry.name,
                }
                if name is not None and registered[name].get("plugin_type") in (
                    "module",
                    "github",
                ):
                    # Registrations of older versions name the module only.
                    meta = {**registered[name], **source}
                    meta.pop("plugin_github", None)
                    self.set_dict_value("plugin_meta", name, meta)
                if name is not None and name not in self.package_plugin_paths:
                    # The manager shows nodes and source of disabled plugins too.
                    plugin = entry.load()
                    self.package_plugin_paths[name] = {
                        key: Path(getattr(plugin, attribute))
                        for key, attribute in (
                            ("config_path", "CONFIG_PATH"),
                            ("script_path", "SCRIPT_PATH"),
                        )
                        if getattr(plugin, attribute, None) is not None
                    }
                if name is None:
                    plugin = entry.load()
                    if not isinstance(plugin, ModuleType):
                        raise TypeError("Plugin entry points must reference modules.")
                    name = getattr(plugin, "PLUGIN_NAME", None) or plugin.__name__
                    self._follow_renamed_plugin(name)
                    if name not in registered and name in self.get(
                        "removed_plugins", []
                    ):
                        # The manager offers to add it again.
                        record["plugin_name"] = name
                        continue
                    disabled = name in self.settings.get("disabled_plugins", [])
                    if name in registered:
                        meta = registered[name]
                        if meta.get("plugin_type") != "path":
                            raise ValueError(
                                f"Plugin name '{name}' is already registered from "
                                "another source. Resolve the name conflict first."
                            )
                        config = self.plugin_paths(name).get("config_path")
                        located = config is not None and Path(config).is_file()
                        if name not in self.plugins and not disabled and not located:
                            # Use the installed package of a local plugin, whose
                            # folder is unknown on this device.
                            self.load_plugin_module(plugin, source=source)
                    else:
                        if disabled:
                            config = getattr(plugin, "CONFIG_PATH", None)
                            if config is None:
                                raise ValueError("Plugin must define CONFIG_PATH.")
                            self.register_plugin(
                                name,
                                {
                                    **source,
                                    "module_name": plugin.__name__,
                                    "config_path": config,
                                    "script_path": getattr(plugin, "SCRIPT_PATH", None),
                                },
                            )
                        else:
                            self.load_plugin_module(plugin, source=source)
                record["plugin_name"] = name
                if name not in self.plugins and name not in self.settings.get(
                    "disabled_plugins", []
                ):
                    self.load_recent_plugins(name)
            except Exception as error:  # noqa: BLE001
                # The manager displays this error alongside the failed registration.
                record["error"] = f"{type(error).__name__}: {error}"
                logger.exception("Could not discover plugin %s", identity)
        self.installed_plugins = installed

    def plugin_node_count(self, plugin_name: str) -> int:
        """Read a plugin's node count even while it is disabled."""
        config = self.get("plugin_meta")[plugin_name].get("config_path")
        if isinstance(config, dict):
            return len(config)
        config = self.plugin_paths(plugin_name)["config_path"]
        with Path(config).open(encoding="utf-8") as stream:
            nodes = json.load(stream)
        if not isinstance(nodes, dict):
            raise TypeError("Plugin configuration must map node names to objects.")
        return len(nodes)

    def get_plugin_from_function(self, function_name: str) -> str:
        """Return the plugin path configured for a function."""
        function_meta = self.get_function_meta(function_name)
        plugin_name = function_meta.get("plugin")
        if not isinstance(plugin_name, str) or plugin_name.strip() == "":
            raise KeyError(
                f"Function '{function_name}' has no valid plugin configured."
            )
        return plugin_name

    def _unload_plugin_session(
        self, plugin_name: str, remove_nodes: bool = True
    ) -> list[str]:
        """Remove a plugin and its functions from the current in-memory session.

        Removes the plugin from ``self.plugins``, clears the associated entries
        from ``self.function_meta``, and removes every matching
        :class:`~mne_nodes.gui.node.function_node.FunctionNode` from the node-viewer.

        Parameters
        ----------
        plugin_name : str
            Name of the plugin to unload.
        remove_nodes : bool
            Whether to remove the plugin's nodes from the node-viewer. Reloads
            keep the nodes and refresh them afterwards.

        Returns
        -------
        list[str]
            Function names that were removed from ``function_meta``.
        """
        self.plugins.pop(plugin_name, None)
        removed = {
            fn: self.function_meta.pop(fn)
            for fn, pm in list(self.function_meta.items())
            if pm.get("plugin") == plugin_name and not pm.get("builtin")
        }
        # Built-in nodes are available again without the plugin replacing them.
        builtin = {fn: pm for fn, pm in builtin_nodes().items() if fn in removed}
        self.function_meta.update(builtin)
        functions_to_remove = [fn for fn in removed if fn not in builtin]

        if remove_nodes:
            if builtin:
                self.signals.functions_changed.emit({fn: removed[fn] for fn in builtin})
            self.signals.functions_removed.emit(functions_to_remove)

        return functions_to_remove

    def disable_plugin(self, plugin_name: str) -> None:
        """Unload a plugin from the current session and mark it as disabled.

        The plugin remains registered in the project config (``plugin_meta``) so
        that it can be re-enabled later.  The in-session unload removes its
        functions from ``function_meta`` and removes its nodes from the viewer.

        Parameters
        ----------
        plugin_name : str
            Name of the plugin to disable.
        """
        self._unload_plugin_session(plugin_name)
        disabled = set(self.settings.get("disabled_plugins", []))
        disabled.add(plugin_name)
        self.settings.set("disabled_plugins", list(disabled))

    def enable_plugin(self, plugin_name: str) -> None:
        """Re-enable a previously disabled plugin in device settings and reload it.

        Removes the plugin from the disabled list, loads it immediately in the
        current session via :meth:`load_recent_plugins`.

        Parameters
        ----------
        plugin_name : str
            Name of the plugin to re-enable.
        """
        disabled = set(self.settings.get("disabled_plugins", []))
        disabled.discard(plugin_name)
        self.settings.set("disabled_plugins", list(disabled))
        # Reload the plugin immediately in the current session
        try:
            self.load_recent_plugins(plugin_name)
        except BaseException:
            disabled.add(plugin_name)
            self.settings.set("disabled_plugins", list(disabled))
            raise

    def remove_plugin(self, plugin_name: str, *, remember: bool = True) -> None:
        """Unload a plugin and remove its registration from the project.

        Plugin files, installed distributions and the plugin's location in the
        device settings are left in place so the plugin can be registered again.

        Parameters
        ----------
        plugin_name : str
            Name of the plugin to remove.
        remember : bool
            Whether the plugin stays removed if it is found installed, until it is
            loaded again or :meth:`restore_plugin` is called.
        """
        # Unload from current session (also removes viewer nodes)
        removed = self._unload_plugin_session(plugin_name)

        # Remove from config
        plugin_meta_config = self.get("plugin_meta", {})
        plugin_meta_config.pop(plugin_name, None)
        self.set("plugin_meta", plugin_meta_config)
        if remember:
            self._mark_plugin_removed(plugin_name, True)
        # The device path stays known for other pipelines using the plugin.
        self.package_plugin_paths.pop(plugin_name, None)
        disabled_plugins = set(self.settings.get("disabled_plugins", []))
        disabled_plugins.discard(plugin_name)
        self.settings.set("disabled_plugins", list(disabled_plugins))
        # Other plugins provide the functions again that this one was chosen for.
        aliases = deepcopy(self.get("function_aliases", {}))
        aliases.pop(plugin_name, None)
        restored = []
        for name, functions in aliases.items():
            hidden = [fn for fn in removed if functions.get(fn, fn) is None]
            for fn in hidden:
                functions.pop(fn)
            if hidden and name in self.plugins:
                restored.append(name)
        self.set("function_aliases", aliases)
        for name in restored:
            self.load_recent_plugins(name)

    def restore_plugin(self, plugin_name: str) -> None:
        """Add an installed plugin again that was removed from this pipeline."""
        self._mark_plugin_removed(plugin_name, False)
        disabled = set(self.settings.get("disabled_plugins", []))
        disabled.discard(plugin_name)
        self.settings.set("disabled_plugins", list(disabled))
        self.discover_installed_plugins()

    def reload_plugins(self, plugin_name: str | None = None) -> None:
        """Reload all plugins in the controller.

        This refreshes selected or all plugins by removing them from sys.modules
        and importing them again so source changes take effect.

        Parameters
        ----------
        plugin_name : str | None
            Provide a plugin_name (must be unique) to be reloaded. If None,
            all plugins are reloaded.

        Notes
        -----
        This updates the controller's plugins, but it does not update
        existing references to objects (e.g. functions) obtained before reload.
        Acquire fresh references after calling this.

        Examples
        --------
        >>> controller = Controller()
        >>> func = controller.plugins["plugin_name"].some_func
        >>> controller.reload_plugins()
        >>> new_func = controller.plugins["plugin_name"].some_func
        """

        names = list(self.plugins) if plugin_name is None else [plugin_name]
        for name in names:
            plugin = self.plugins[name]
            if self.get("plugin_meta")[name]["plugin_type"] == "path":
                self.load_recent_plugins(name)
                continue
            previous_modules = unload_plugin_modules(plugin.__name__)
            try:
                self.load_recent_plugins(name)
            except BaseException:
                for module_name in list(sys.modules):
                    if module_name == plugin.__name__ or module_name.startswith(
                        f"{plugin.__name__}."
                    ):
                        sys.modules.pop(module_name)
                sys.modules.update(previous_modules)
                raise

    def follow_renamed_functions(self, plugin_name: str, renames: dict[str, str]):
        """Let the project follow functions renamed in a plugin's code.

        Call this before reloading the plugin. *renames* maps old to new Python
        names. Nodes and their parameters get the new names, unless a node alias
        keeps the name of a function, which then follows the new Python name.
        """
        aliases = deepcopy(self.get("function_aliases", {}))
        plugin_aliases = aliases.get(plugin_name, {})
        nodes = {}
        for old, new in renames.items():
            if old in plugin_aliases:
                plugin_aliases[new] = plugin_aliases.pop(old)
            else:
                nodes[old] = new
        self.set("function_aliases", aliases)

        def renamed(name: str) -> str:
            # Further nodes of a function have numbered names, e.g. "filter-1".
            match = re.fullmatch(r"(.+?)(-\d+)?", name)
            base, index = match.group(1), match.group(2) or ""
            return nodes[base] + index if base in nodes else name

        def rename_parameters(parameters: dict) -> dict:
            for name, values in parameters.items():
                if self.is_plot_node(name) and (view := values.get(VIEW)) in nodes:
                    values[VIEW] = nodes[view]
                if self.is_plot_node(name):
                    for old in nodes.keys() & values.keys():
                        values[nodes[old]] = values.pop(old)
            return {renamed(name): v for name, v in parameters.items()}

        self.set("parameters", rename_parameters(self.get("parameters")))
        dataset_nodes = self.get("dataset_nodes", {})
        for key, settings in dataset_nodes.items():
            for node in settings.values():
                if "parameters" in node:
                    node["parameters"] = rename_parameters(node["parameters"])
            dataset_nodes[key] = {renamed(name): v for name, v in settings.items()}
        if dataset_nodes:
            self.set("dataset_nodes", dataset_nodes)
        profiles = [
            (d, d._condition_choices()) for d in (self, *self._datasets.values())
        ]
        if self.get("joint", {}):
            joint = self.joint_settings()
            joint["nodes"] = [renamed(name) for name in self.joint_nodes()]
            profiles.append((self, joint.setdefault("condition_choices", {})))
        for dataset, choices in profiles:
            if any(renamed(name) != name for name in choices):
                renamed_choices = {renamed(name): v for name, v in choices.items()}
                choices.clear()
                choices.update(renamed_choices)
                dataset._profile_dirty = True
        node_config = deepcopy(self.get("node_config"))
        for node in node_config.get("nodes", {}).values():
            if node.get("class") in NODE_CLASSES:
                node["name"] = renamed(node["name"])
        self.set("node_config", node_config)
        if nodes:
            self.signals.functions_renamed.emit(nodes)

    def get_function_meta(self, function_name: str) -> dict[str, Any]:
        """Get the metadata for a specific function."""
        match = re.fullmatch(r"(.+)-\d+", function_name)
        for name in (function_name, match and match.group(1)):
            for metadata in (self.function_meta, self.io_meta):
                if name in metadata:
                    meta = metadata[name]
                    if meta.get("plot_node"):
                        return self._plot_meta(function_name, meta)
                    if meta.get("code_node"):
                        values = self.get("parameters").get(function_name, {})
                        return code_meta(meta, values)
                    return meta
        raise KeyError(f"Function '{function_name}' not found in function meta.")

    def is_plot_node(self, function_name: str) -> bool:
        """Whether a node is a plot node, whose view defines its metadata."""
        if not is_plot_node_name(function_name):
            return False
        # A plugin function with this name replaces the plot node.
        return bool(self.function_meta.get(PLOT_NODE, {}).get("plot_node"))

    def _plot_meta(self, function_name: str, meta: dict[str, Any]) -> dict[str, Any]:
        """Return the metadata of a plot node with its view."""
        view = self.get("parameters").get(function_name, {}).get(VIEW)
        if view is None:
            return meta
        # The function of a plugin's view, which changes when it is reloaded
        source = self.function_meta.get(view)
        cached = self._plot_metas.get(view)
        if cached is None or cached[0] is not source:
            cached = source, view_meta(view, self.function_meta)
            self._plot_metas[view] = cached
        # E.g. of a plugin which is not installed. The node keeps its settings.
        return cached[1] or {**meta, "missing_view": view}

    def set_view(self, function_name: str, view: str | None) -> None:
        """Choose the view of a plot node."""
        self.set_parameter(VIEW, view, function_name)

    def data_type(
        self, output: str, accepted_ports: list[str], types: list[str] | None = None
    ) -> str | None:
        """Return the type of data of an output for plot nodes, if it has one.

        The names of the port are only used if its data ``types`` tell nothing.
        """
        if output in self.raw_types:
            return "raw"
        names = [*(types or []), output, *accepted_ports]
        return data_type(names, self.function_meta)

    def view_type(self, view: str | None) -> str | None:
        """Return a type of data that a view of plot nodes shows, if it is known."""
        kinds = view_types(view, self.function_meta) if view else []
        return next(iter(kinds), None)

    def type_views(self, kind: str | None) -> dict[str, str]:
        """Return the names of the views of a plot node for a type of data."""
        return type_views(kind, self.function_meta)

    def view_title(self, view: str) -> str:
        """Return a short description of what a view of plot nodes shows."""
        return view_title(view, self.function_meta)

    def view_tooltip(self, view: str) -> str:
        """Return the title of a view and the documentation of its function."""
        meta = view_meta(view, self.function_meta)
        title = f"<b>{html.escape(self.view_title(view))}</b>"
        if meta is None:
            return title
        function = view_function(meta, self.plugins.get(meta.get("plugin")))
        name = html.escape(f"{meta.get('module_name') or ''}.{meta['callable_name']}")
        overview = docstring_overview(function) if function is not None else ""
        # Qt only limits the width of tooltips by the screen.
        return (
            f'<table width="560"><tr><td>{title}<br/><code>{name.lstrip(".")}</code>'
            f"{overview}</td></tr></table>"
        )

    def api_url(self, function_name: str) -> str | None:
        """Return the online documentation of a node made from a package API."""
        name = CodeGenerator.base_func_name(function_name)
        return api_url(name, self.get_function_meta(function_name))

    def get_description(
        self, function_name: str, parameter_name: str | None = None
    ) -> str:
        """Get the description of a function or one of its parameters.

        A description stored in the plugin configuration takes precedence,
        otherwise it is read from the docstring of the function.
        """
        func_meta = self.get_function_meta(function_name)
        if parameter_name is not None:
            func_meta = func_meta["parameters"].get(parameter_name, {})
        if func_meta.get("description"):
            return func_meta["description"]
        function = self._get_function_object(function_name)
        if function is None:
            return ""
        descriptions = docstring_descriptions(function)
        if parameter_name is None:
            return descriptions["description"]
        return descriptions["parameters"].get(parameter_name, "")

    def get_summary(self, function_name: str) -> str:
        """Get the first sentence of a function's description as plain text."""
        description = self.get_function_meta(function_name).get("description")
        if description:
            # Descriptions in plugin configurations can be rich text.
            text = html.unescape(re.sub(r"<[^>]+>", " ", description))
            text = " ".join(text.split("\n\n")[0].split())
        else:
            function = self._get_function_object(function_name)
            text = docstring_summary(function) if function is not None else ""
        sentence, period, _ = text.partition(". ")
        return sentence + period.strip()

    def _get_function_object(self, function_name: str) -> Any:
        """Get the Python object of a function, class or method, if available."""
        func_meta = self.get_function_meta(function_name)
        if "command" in func_meta:
            return None
        plugin = self.plugins.get(func_meta.get("plugin"))
        name = func_meta.get(
            "callable_name", CodeGenerator.base_func_name(function_name)
        )
        return resolve_function_object(func_meta, name, plugin)

    def io_override_functions(self) -> builtins.set[str]:
        """Return the names of functions configured to load or save a port."""
        names = set()
        for func_meta in self.function_meta.values():
            ports = [*func_meta["inputs"].values(), *func_meta["outputs"].values()]
            for port_meta in ports:
                for kind in IO_KINDS:
                    function = port_meta.get(kind)
                    # A dict maps accepted ports to functions.
                    if isinstance(function, dict):
                        names.update(function.values())
                    elif isinstance(function, str):
                        names.add(function)
        return names

    def get_functions_categorized(self) -> dict[str, list[str]]:
        """Get the functions categorized by their category and subcategory.

        Functions loading or saving the data of ports and those which are views of
        the plot node are not offered as nodes.
        """
        categorized = {}
        io_functions = self.io_override_functions()
        for func_name, func_meta in self.function_meta.items():
            if func_name in io_functions or is_view(func_name, func_meta):
                continue
            category = func_meta.get("category", "Uncategorized")
            subcategory = func_meta.get("sub_category", None)
            if category not in categorized:
                categorized[category] = {}

            if subcategory is not None:
                # Add to subcategory dictionary
                if subcategory not in categorized[category]:
                    categorized[category][subcategory] = []
                categorized[category][subcategory].append(func_name)
            else:
                # Add to category's main list if it doesn't exist yet
                if "__main__" not in categorized[category]:
                    categorized[category]["__main__"] = []
                categorized[category]["__main__"].append(func_name)
        return categorized

    def get_parameter_meta(
        self, parameter_name: str, function_name: str
    ) -> dict[str, Any]:
        """Get the metadata for a specific parameter."""
        function_meta = self.get_function_meta(function_name)
        parameter_meta = function_meta["parameters"].get(parameter_name, None)
        if parameter_meta is None:
            raise KeyError(
                f"Parameter '{parameter_name}' not found in function '{function_name}' meta."
            )

        return parameter_meta

    def get_input_meta(self, function_name: str, input_name: str) -> dict[str, Any]:
        """Get the metadata for a specific data input/output."""
        function_meta = self.get_function_meta(function_name)
        input_meta = function_meta["inputs"].get(input_name, None)
        if input_meta is None:
            raise KeyError(
                f"Data '{input_name}' not found in function '{function_name}' meta."
            )

        return input_meta

    def get_output_meta(self, function_name: str, output_name: str) -> dict[str, Any]:
        """Get the metadata for a specific data output."""
        function_meta = self.get_function_meta(function_name)
        output_meta = function_meta["outputs"].get(output_name, None)
        if output_meta is None:
            raise KeyError(
                f"Data '{output_name}' not found in function '{function_name}' meta."
            )
        return output_meta

    def get_function_source(self, function_name: str) -> FunctionSource:
        """Find where the source code of a node's function is.

        It is editable if it is defined in the files of a local plugin or an
        editable installed plugin package, not e.g. in a library it uses.

        Raises
        ------
        OSError
            If the source code is not available.
        TypeError
            If the node's function is not Python code, e.g. a builtin.
        """
        metadata = self.get_function_meta(function_name)
        if "command" in metadata:
            raise TypeError("This node runs a command, not a Python function.")
        own_nodes = ("report", "plot_node", "code_node")
        if any(metadata.get(key) for key in own_nodes) and metadata.get("builtin"):
            raise TypeError("This node is part of mne-nodes.")
        plugin_name = self.get_plugin_from_function(function_name)
        name = metadata.get(
            "callable_name", CodeGenerator.base_func_name(function_name)
        )
        function = resolve_function_object(
            metadata, name, self.plugins.get(plugin_name)
        )
        if function is None:
            raise OSError(f"'{function_name}' is not available in '{plugin_name}'.")
        function = unwrap(function)
        source_file = getsourcefile(function)
        if source_file is None:
            raise OSError(f"The source file of '{function_name}' was not found.")
        path = Path(source_file).resolve()
        lines, line_number = getsourcelines(function)
        start = max(line_number - 1, 0)
        try:
            plugin_source = get_plugin_source(self.plugin_paths(plugin_name))
        except (OSError, TypeError):
            editable = False
        else:
            root = plugin_source.project_root or plugin_source.script_path.parent
            editable = (
                not plugin_source.installed
                and path.is_relative_to(root.resolve())
                and not plugin_source_is_installed(path)
            )
        return FunctionSource(name, path, start, start + len(lines), editable)

    ####################################################################################
    # config file management
    ####################################################################################

    def new_config(self, config_path: str | Path | None = None) -> Path | None:
        """Create a new pipeline file and make it the active project pipeline."""
        if config_path is None:
            pipeline_name, config_path = self._prompt_pipeline_path(
                "Save the new pipeline file"
            )
            if config_path is None:
                logger.warning("New pipeline cancelled by user.")
                return None
        else:
            pipeline_name = self.get("name", Path(config_path).stem)

        self._config = {"name": str(pipeline_name), **deepcopy(default_config)}
        self._activate_config_path(config_path)
        self.flush()
        self._confirm_config_bids_root(interactive=True)
        return self._config_path

    def load_config(self, config_path: str | Path | None = None) -> Path | None:
        """Load an existing pipeline file into the active controller instance."""
        if config_path is None:
            config_path = self._as_path(
                get_user_input(
                    "Please enter the path to an existing pipeline file",
                    input_type="file",
                    file_filter="JSON files (*.json)",
                    cancel_allowed=True,
                )
            )
            if config_path is None:
                logger.warning("Load pipeline cancelled by user.")
                return None

        self.config_path = config_path
        return self._config_path

    def save_config(self) -> Path | None:
        """Write the current pipeline state to the active pipeline file."""
        if self._config_path is None:
            return self.save_config_as()
        self.signals.saving.emit()
        if not self.flush():
            raise_user_attention(
                f"The pipeline was not saved to {self._config_path}. Save it under "
                "a new name with Save As."
            )
            return None
        return self._config_path

    def save_config_as(self, export_path=None) -> Path | None:
        """Write the current pipeline to a new pipeline file and switch active file."""
        if export_path is None:
            _, export_path = self._prompt_pipeline_path("Save the pipeline file as")
            if export_path is None:
                logger.warning("Save pipeline cancelled by user.")
                return None

        # The shown graph stays loaded, now saved in the new file.
        self.signals.saving.emit()
        self._activate_config_path(export_path, keep_graph=True)
        self.flush()
        self._confirm_config_bids_root(interactive=True)
        return self._config_path

    def export_pipeline(self, export_path=None):
        """Backward-compatible alias for configuration save-as behavior."""
        return self.save_config_as(export_path)

    def wait_for_plots(self) -> None:
        """Keep plot windows open until closed, if enabled in the settings."""
        close_kept_plots()
        if self.settings.get("keep_plots_open"):
            show_plots()
            wait_for_plots()
        delete_closed_windows()

    def prepare_process(self) -> Path | None:
        """Save what another process running this pipeline reads from its files.

        Returns the folder for its code, or None if the process would not use the
        current dataset settings.
        """
        try:
            # The user chooses other folders if these can't be written.
            code_root = self.ensure_code_root()
            self.ensure_deriv_root()
        except RuntimeError as error:
            raise_user_attention(f"The pipeline doesn't run. {error}")
            return None
        self.ensure_ready(interactive=False)
        self.flush()
        # The run reads the dataset settings from their file.
        if self._profile_dirty and not self._profile_in_memory:
            raise_user_attention(
                "The pipeline doesn't run, because the settings of the dataset "
                f"could not be saved in {code_root}."
            )
            return None
        return code_root

    def prepare_run(
        self, node_sequence, others: list[tuple] = (), joint: tuple | None = None
    ) -> list[str] | None:
        """Write the pipeline code and return the arguments to run it with.

        ``others`` are the controllers of further datasets of the run with their node
        sequences, ``joint`` those of the nodes using the datasets together. Returns
        None if the run would not use the current dataset settings.
        """
        code_root = self.prepare_process()
        if code_root is None:
            return None
        # Generate code file
        if others:
            from mne_nodes.backend.joint_code import DatasetsCodeGenerator

            if any(ct.prepare_process() is None for ct, _ in others):
                return None
            code = DatasetsCodeGenerator([(self, node_sequence), *others], joint).code
        else:
            code = CodeGenerator(self, node_sequence).code
        run_file_path = code_root / f"{self.name}_code.py"
        # Python reads scripts as UTF-8, also on Windows.
        run_file_path.write_text(code, encoding="utf-8")
        logger.info(f"Pipeline code generated at {run_file_path}.\nStarting execution.")
        if getattr(sys, "frozen", False):
            return ["--run-script", str(run_file_path)]
        return [str(run_file_path)]
