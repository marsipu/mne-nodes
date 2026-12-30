"""Further datasets of a pipeline, each read through a controller of its own.

A pipeline has a first dataset, which its :class:`Controller` holds, and any
number of further ones. A :class:`DatasetController` is the controller seen from
such a dataset: it has its own folders, selection, groups and conditions, while
the pipeline file, parameters and plugins are those of the main controller. All
datasets run through the same nodes, each by itself. A node can have its own
parameters for a dataset or skip it, stored in ``"dataset_nodes"`` of the pipeline
file by dataset (``""`` for the first one) and node::

    {"mode": "own", "parameters": {"<node>": {...}}}

The folders of further datasets are device settings, stored by the key of the
dataset in ``"datasets"``. The pipeline file only lists the keys and names.
"""

from collections.abc import Callable
from copy import copy, deepcopy
from functools import wraps
from typing import Any

from mne_nodes.backend.controller import Controller, profile_defaults
from mne_nodes.backend.controller_signals import ControllerSignals
from mne_nodes.backend.settings import Settings

# Device settings each dataset has of its own
DATASET_FOLDERS = ("bids_root", "deriv_root", "code_root")
# Methods on the pipeline file and plugins, which all datasets share
SHARED_METHODS = (
    "close_pipeline",
    "disable_plugin",
    "discover_installed_plugins",
    "enable_plugin",
    "export_pipeline",
    "follow_renamed_functions",
    "load",
    "load_config",
    "load_plugin_path",
    "load_recent_plugins",
    "new_config",
    "register_plugin",
    "reload_plugins",
    "remove_plugin",
    "restore_plugin",
    "save_config",
    "save_config_as",
    "_delayed_flush",
)


class DatasetSettings:
    """The device settings, with the folders of one further dataset."""

    def __init__(self, settings: Settings, key: str) -> None:
        self._settings = settings
        self._key = key

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name == "_settings":
            raise AttributeError(name)
        return getattr(self._settings, name)

    def __contains__(self, key: str) -> bool:
        if key in DATASET_FOLDERS:
            return key in self._folders()
        return key in self._settings

    def _folders(self) -> dict[str, Any]:
        return self._settings.get("datasets", {}).get(self._key, {})

    def get(self, key: str, default: Any = None) -> Any:
        """Return a setting, folders from those of the dataset."""
        if key in DATASET_FOLDERS:
            return self._folders().get(key, default)
        return self._settings.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Change a setting, folders only for the dataset."""
        if key not in DATASET_FOLDERS:
            self._settings.set(key, value)
            return
        datasets = self._settings.get("datasets", {})
        datasets[self._key] = {**datasets.get(self._key, {}), key: value}
        self._settings.set("datasets", datasets)


class DatasetController(Controller):
    """The controller of a pipeline for one of its further datasets.

    Parameters
    ----------
    main : Controller
        The controller of the pipeline.
    key : str
        The key of the dataset in the pipeline file.
    """

    def __init__(self, main: Controller, key: str) -> None:
        # Everything not set here is that of the main controller.
        self.main = main
        self.dataset_key = key
        self.settings = DatasetSettings(main.settings, key)
        self.signals = ControllerSignals()
        self._profile = None
        self._profile_root = None
        self._profile_dirty = False
        self._unreadable_profile = None
        self._unwritable_profile = None
        self._profile_in_memory = False
        self._bids_root_confirmation_pending = False

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name == "main":
            raise AttributeError(name)
        return getattr(self.main, name)

    @property
    def dataset_main(self) -> Controller:
        """The controller of the first dataset, which holds the pipeline."""
        return self.main

    @property
    def bids_root(self):
        """The BIDS root of this dataset, None if it is missing on this device.

        It is also None if the first dataset has it, e.g. after its folder was
        changed for another pipeline, so that both don't write the same files.
        """
        root = self._setting_folder("bids_root")
        first = None if root is None else self.main.bids_root
        if first is not None and first.resolve() == root.resolve():
            return None
        return root

    @bids_root.setter
    def bids_root(self, value: Any) -> None:
        if value is not None and self.settings.get("bids_root") is None:
            # Nothing to reset, e.g. when opening the pipeline on another device
            root = self._validate_existing_dir(value, key="bids_root")
            if self._check_unused_root(root):
                self._activate_bids_root(root)
            return
        Controller.bids_root.fset(self, value)

    def _update_subjects_dir_env(self) -> None:
        # The app uses the first dataset, runs set it for theirs, see Pipeline.
        pass

    def get(self, key: str, default: Any = None) -> Any:
        """Return a setting of the pipeline, or of this dataset if it has its own."""
        if key == "bids_dataset_name":
            datasets = self.main.get("datasets", {})
            return datasets.get(self.dataset_key, {}).get("name", default)
        if key in profile_defaults:
            store = self.dataset_profile()
            if key not in store:
                store[key] = deepcopy(profile_defaults[key])
            return store[key]
        return self.main.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Change a setting of the pipeline, or of this dataset if it has its own."""
        if key == "bids_dataset_name":
            datasets = {**self.main.get("datasets", {})}
            datasets[self.dataset_key] = {
                **datasets.get(self.dataset_key, {}),
                "name": value,
            }
            self.main.set("datasets", datasets)
        elif key in profile_defaults:
            super().set(key, value)
        else:
            self.main.set(key, value)

    def flush(self) -> bool:
        """Write the settings of this dataset and of the pipeline."""
        self._save_profile()
        return self.main.flush()

    def dataset_profile(self) -> dict[str, Any]:
        """Return the settings stored with this dataset.

        Without its folder they are empty and not kept, since the folder can
        reappear, e.g. on an external drive, with the saved ones.
        """
        return {} if self.bids_root is None else super().dataset_profile()

    def _save_profile(self) -> None:
        """Save the settings, unless they were never read, e.g. without the folder."""
        if self._profile is None:
            self._profile_dirty = False
            return
        super()._save_profile()

    def analysis_copy(self) -> "DatasetController":
        """Snapshot backend state for workers without config reloads or writes."""
        snapshot = copy(self)
        snapshot.main = self.main.analysis_copy()
        snapshot._profile = deepcopy(self.dataset_profile())
        snapshot._profile_dirty = False
        snapshot.signals = ControllerSignals()
        return snapshot


def _shared(name: str) -> Callable:
    """Return a method calling that of the main controller."""
    method = getattr(Controller, name)

    @wraps(method)
    def call(self, *args, **kwargs):
        return getattr(self.main, name)(*args, **kwargs)

    return call


for _name in SHARED_METHODS:
    setattr(DatasetController, _name, _shared(_name))
