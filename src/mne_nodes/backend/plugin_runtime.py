import importlib
import os
import site
import sys
import sysconfig
from pathlib import Path


def plugin_package_dir() -> Path:
    """Return the user-owned package target for the frozen application."""
    from mne_nodes.backend.settings import _platform_settings_path

    if os.getenv("MNENODES_SETTINGS_DIR"):
        data_dir = _platform_settings_path().parent
    elif sys.platform == "win32":
        data_dir = (
            Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
            / "mne-nodes"
        )
    elif sys.platform == "darwin":
        data_dir = Path.home() / "Library" / "Application Support" / "mne-nodes"
    else:
        data_dir = (
            Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "mne-nodes"
        )

    python_version = f"cp{sys.version_info.major}{sys.version_info.minor}"
    return data_dir / "plugin-packages" / f"{python_version}-{sysconfig.get_platform()}"


def activate_plugin_packages() -> None:
    """Make the isolated frozen-app plugin target importable and discoverable."""
    if not getattr(sys, "frozen", False):
        return
    target = plugin_package_dir()
    if target.is_dir():
        site.addsitedir(str(target))
        importlib.invalidate_caches()
