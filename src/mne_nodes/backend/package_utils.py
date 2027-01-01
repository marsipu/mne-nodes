import importlib
import os
import shutil
import sys
from collections.abc import Iterable
from importlib import metadata
from importlib.util import cache_from_source
from pathlib import Path
from types import ModuleType

from packaging.utils import canonicalize_name
from qtpy.QtWidgets import QWidget

from mne_nodes.gui.dialogs.run_dialogs import ProcessDialog
from mne_nodes.logger import logger


def package_commands(operation: str, *arguments: str) -> list[tuple[str, ...]]:
    """Prefer uv, preserving pip support for existing Python installations."""
    if getattr(sys, "frozen", False):
        raise RuntimeError(
            "The standalone application cannot install Python packages. Load "
            "plugins that only need the bundled packages from their folder, or "
            "install MNE-Nodes into a Python environment for other plugins."
        )
    uv = shutil.which("uv")
    if uv:
        return [(uv, "pip", operation, "--python", sys.executable, *arguments)]
    if operation == "uninstall":
        arguments = ("-y", *arguments)
    return [(sys.executable, "-m", "pip", operation, *arguments)]


def unload_plugin_modules(
    module_name: str, source_paths: Iterable[Path] = ()
) -> dict[str, ModuleType]:
    """Drop a plugin namespace and its bytecode, returning modules for rollback."""
    previous_modules = {
        name: module
        for name, module in sys.modules.copy().items()
        if (name == module_name or name.startswith(f"{module_name}."))
        and module is not None
    }
    paths = set(source_paths)
    for module in previous_modules.values():
        module_file = getattr(module, "__file__", None)
        if module_file is not None and Path(module_file).suffix == ".py":
            paths.add(Path(module_file))
    for path in paths:
        try:
            os.remove(cache_from_source(str(path)))
        except FileNotFoundError:
            pass
        except PermissionError as exc:
            logger.debug("Could not remove plugin bytecode cache: %s", exc)
    for name in previous_modules:
        sys.modules.pop(name)
    importlib.invalidate_caches()
    return previous_modules


def unload_source_modules(source_paths: Iterable[Path]) -> None:
    """Drop the modules loaded from *source_paths* and their bytecode.

    This makes a reload pick up edits of e.g. helper modules a plugin imports
    outside of its namespace.
    """
    paths = {Path(path).resolve() for path in source_paths}
    for name, module in sys.modules.copy().items():
        module_file = getattr(module, "__file__", None)
        if module_file is not None and Path(module_file).resolve() in paths:
            sys.modules.pop(name)
    for path in paths:
        try:
            os.remove(cache_from_source(str(path)))
        except FileNotFoundError:
            pass
        except PermissionError as exc:
            logger.debug("Could not remove module bytecode cache: %s", exc)
    importlib.invalidate_caches()


# Former names of plugins, as in saved pipelines, and of their distributions
RENAMED_PLUGINS = {
    "mne-functions": "mne",
    "mne_functions": "mne",
    "simple-functions": "simple",
    "simple_functions": "simple",
}
RENAMED_DISTRIBUTIONS = {
    "mne-nodes-mne-functions": "mne-nodes-mne",
    "mne-nodes-simple-functions": "mne-nodes-simple",
}


def get_plugin_entry_points() -> list[metadata.EntryPoint]:
    """List installed plugin registrations without importing plugin code.

    Packages installed under their former name are left out if the renamed
    package is installed, too.
    """
    entries = metadata.entry_points(group="mne_nodes.plugins")
    installed = {
        canonicalize_name(entry.dist.name)
        for entry in entries
        if entry.dist is not None
    }
    replaced = {old for old, new in RENAMED_DISTRIBUTIONS.items() if new in installed}
    return sorted(
        (
            entry
            for entry in entries
            if entry.dist is None or canonicalize_name(entry.dist.name) not in replaced
        ),
        key=lambda entry: (
            entry.dist.name if entry.dist is not None else "",
            entry.name,
            entry.value,
        ),
    )


def find_plugin_entry_point(
    distribution_name: str, entry_point_name: str
) -> metadata.EntryPoint:
    """Resolve a saved registration by distribution and entry-point name."""
    matches = [
        entry
        for entry in get_plugin_entry_points()
        if entry.name == entry_point_name
        and entry.dist is not None
        and canonicalize_name(entry.dist.name) == canonicalize_name(distribution_name)
    ]
    if len(matches) != 1:
        raise LookupError(
            f"Expected one installed plugin entry point '{entry_point_name}' "
            f"in '{distribution_name}', found {len(matches)}. "
            "Install the plugin package or select its new registration."
        )
    return matches[0]


def install_pip_packages(
    package_names: list, parent: QWidget | None = None
) -> ProcessDialog:
    if len(package_names) == 0:
        raise ValueError("No package names provided for installation.")
    dlg = ProcessDialog(
        commands=package_commands("install", *package_names),
        parent=parent,
        title=f"Installing Packages {', '.join(package_names)}",
        close_directly=False,
        blocking=True,
    )

    importlib.invalidate_caches()
    _raise_on_package_failure(dlg, package_names, "installation")

    return dlg


def install_local_plugin(
    project_root: Path, *, editable: bool = True, parent: QWidget | None = None
) -> ProcessDialog:
    """Install a local plugin project, optionally linked to its source."""
    project_root = project_root.resolve()
    if not (project_root / "pyproject.toml").is_file():
        raise ValueError(f"No pyproject.toml found in '{project_root}'.")
    arguments = ["--editable", str(project_root)] if editable else [str(project_root)]
    return install_pip_packages(arguments, parent=parent)


def uninstall_pip_packages(
    package_names: list, parent: QWidget | None = None
) -> ProcessDialog:
    """Uninstall distributions and report failed or incomplete processes."""
    if not package_names:
        raise ValueError("No package names provided for uninstallation.")
    dlg = ProcessDialog(
        commands=package_commands("uninstall", *package_names),
        parent=parent,
        title=f"Uninstalling Packages {', '.join(package_names)}",
        close_directly=False,
        blocking=True,
    )

    importlib.invalidate_caches()
    _raise_on_package_failure(dlg, package_names, "uninstallation")

    return dlg


def update_pip_packages(
    package_names: list, parent: QWidget | None = None
) -> ProcessDialog:
    dlg = ProcessDialog(
        commands=package_commands("install", "--upgrade", *package_names),
        parent=parent,
        title=f"Updating Packages {', '.join(package_names)}",
        blocking=True,
    )

    importlib.invalidate_caches()
    _raise_on_package_failure(dlg, package_names, "update")

    return dlg


def _raise_on_package_failure(
    dialog: ProcessDialog, packages: list[str], operation: str
) -> None:
    """Raise an error when a package process did not complete successfully."""
    package_list = ", ".join(packages)
    if dialog.exit_code is None:
        raise RuntimeError(f"Package {operation} did not complete: {package_list}")
    if dialog.exit_code != 0:
        raise RuntimeError(
            f"Package {operation} failed with exit code "
            f"{dialog.exit_code}: {package_list}"
        )
