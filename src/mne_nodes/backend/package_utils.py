import base64
import hashlib
import importlib
import os
import shutil
import sys
import tempfile
import tomllib
import zipfile
from collections.abc import Iterable
from importlib import import_module, metadata
from importlib.util import cache_from_source, find_spec
from pathlib import Path
from types import ModuleType
from urllib.parse import urlsplit

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from qtpy.QtWidgets import QWidget

from mne_nodes.backend.plugin_runtime import (
    activate_plugin_packages,
    plugin_package_dir,
)
from mne_nodes.gui.dialogs.run_dialogs import ProcessDialog
from mne_nodes.logger import logger


def _bundled_uv() -> Path:
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if not bundle_dir:
        raise RuntimeError("The frozen application has no bundled runtime directory.")
    executable = "uv.exe" if sys.platform == "win32" else "uv"
    uv = Path(bundle_dir) / "tools" / executable
    if not uv.is_file():
        raise RuntimeError(f"The bundled uv executable is missing: {uv}")
    return uv


def _requested_distribution_names(arguments: tuple[str, ...]) -> set[str]:
    from packaging.utils import parse_wheel_filename

    names = set()
    for argument in arguments:
        if argument.startswith("-"):
            continue
        try:
            candidate = Path(argument)
            if candidate.suffix.lower() == ".whl" and candidate.is_file():
                name = parse_wheel_filename(candidate.name)[0]
            else:
                name = Requirement(argument).name
            names.add(canonicalize_name(name))
        except InvalidRequirement:
            candidate = Path(argument)
            project_file = candidate / "pyproject.toml"
            if project_file.is_file():
                project = tomllib.loads(project_file.read_text(encoding="utf-8"))
                name = project.get("project", {}).get("name")
                if name:
                    names.add(canonicalize_name(name))
            elif "github.com" in argument.lower():
                repo = urlsplit(argument.removeprefix("git+")).path.rsplit(
                    "/", maxsplit=1
                )[-1]
                names.add(canonicalize_name(repo.removesuffix(".git")))
    return names


def _write_frozen_resolver_files(arguments: tuple[str, ...]) -> Path:
    """Constrain plugins to bundled versions, including the application version."""
    bundle_dir = Path(sys._MEIPASS)
    versions = {}
    for distribution in metadata.distributions(path=[str(bundle_dir)]):
        name = distribution.metadata.get("Name")
        version = distribution.version
        if name and version and canonicalize_name(name) != "mne-nodes":
            versions[canonicalize_name(name)] = (name, version)
    if not versions:
        raise RuntimeError(
            "Could not read bundled package metadata needed to constrain plugins."
        )

    requested = _requested_distribution_names(arguments)
    target = plugin_package_dir()
    if target.is_dir():
        for distribution in metadata.distributions(path=[str(target)]):
            name = distribution.metadata.get("Name")
            version = distribution.version
            normalized = canonicalize_name(name) if name else ""
            if (
                name
                and version
                and normalized not in versions
                and normalized != "mne-nodes"
                and normalized not in requested
            ):
                versions[normalized] = (name, version)

    app_distribution = next(
        (
            distribution
            for distribution in metadata.distributions(path=[str(bundle_dir)])
            if canonicalize_name(distribution.metadata.get("Name", "")) == "mne-nodes"
        ),
        None,
    )
    if app_distribution is None:
        raise RuntimeError(
            "Could not read bundled mne-nodes metadata needed to constrain plugins."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    resolver_dir = Path(tempfile.mkdtemp(prefix=".resolver-", dir=target.parent))
    constraints = resolver_dir / "constraints.txt"
    app_version = app_distribution.version
    app_wheel = resolver_dir / f"mne_nodes-{app_version}-py3-none-any.whl"
    dist_info = f"mne_nodes-{app_version}.dist-info"
    # Give uv app metadata to validate against without packaging the app's code.
    metadata_lines = [
        "Metadata-Version: 2.1",
        "Name: mne-nodes",
        f"Version: {app_version}",
    ]
    metadata_lines.extend(
        f"Provides-Extra: {extra}"
        for extra in app_distribution.metadata.get_all("Provides-Extra", [])
    )
    wheel_files = {
        f"{dist_info}/METADATA": ("\n".join(metadata_lines) + "\n").encode(),
        f"{dist_info}/WHEEL": (
            b"Wheel-Version: 1.0\n"
            b"Generator: mne-nodes\n"
            b"Root-Is-Purelib: true\n"
            b"Tag: py3-none-any\n"
        ),
    }
    record_path = f"{dist_info}/RECORD"
    records = []
    with zipfile.ZipFile(app_wheel, "w") as wheel:
        for path, content in wheel_files.items():
            wheel.writestr(path, content)
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest())
            records.append(
                f"{path},sha256={digest.rstrip(b'=').decode()},{len(content)}"
            )
        wheel.writestr(record_path, "\n".join([*records, f"{record_path},,"]) + "\n")
    constraints.write_text(
        "".join(
            f"{name}=={version}\n"
            for name, version in sorted(versions.values(), key=lambda item: item[0])
        )
        + f"mne-nodes @ {app_wheel.as_uri()}\n",
        encoding="utf-8",
    )
    return constraints


def _cleanup_frozen_resolver_files(commands: list[tuple[str, ...]]) -> None:
    """Remove per-install resolver files after uv has finished using them."""
    for command in commands:
        if "--constraint" in command:
            resolver_dir = Path(command[command.index("--constraint") + 1]).parent
            if resolver_dir.name.startswith(".resolver-"):
                try:
                    shutil.rmtree(resolver_dir)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    logger.debug("Could not remove resolver files: %s", exc)


def package_commands(operation: str, *arguments: str) -> list[tuple[str, ...]]:
    """Prefer uv, preserving pip support for existing Python installations."""
    if getattr(sys, "frozen", False):
        uv = str(_bundled_uv())
        package_dir = plugin_package_dir()
        python_version = ".".join(map(str, sys.version_info[:3]))
        prefix = (uv, "--no-config", "--no-progress")
        if operation == "install":
            constraints = _write_frozen_resolver_files(tuple(arguments))
            return [
                (
                    *prefix,
                    "python",
                    "install",
                    python_version,
                    "--no-bin",
                    "--no-registry",
                ),
                (
                    *prefix,
                    "pip",
                    "install",
                    "--python",
                    python_version,
                    "--managed-python",
                    "--target",
                    str(package_dir),
                    "--constraint",
                    str(constraints),
                    *arguments,
                ),
            ]
        if operation == "uninstall":
            return [
                (
                    *prefix,
                    "pip",
                    "uninstall",
                    "--system",
                    "--target",
                    str(package_dir),
                    *arguments,
                )
            ]
        raise ValueError(f"Unsupported package operation: {operation}")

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


def get_plugin_entry_points() -> list[metadata.EntryPoint]:
    """List installed plugin registrations without importing plugin code."""
    return sorted(
        metadata.entry_points(group="mne_nodes.plugins"),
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
    commands = package_commands("install", *package_names)
    try:
        dlg = ProcessDialog(
            commands=commands,
            parent=parent,
            title=f"Installing Packages {', '.join(package_names)}",
            close_directly=False,
            blocking=True,
        )
    finally:
        _cleanup_frozen_resolver_files(commands)

    importlib.invalidate_caches()
    _raise_on_package_failure(dlg, package_names, "installation")
    activate_plugin_packages()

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
    activate_plugin_packages()

    return dlg


def update_pip_packages(
    package_names: list, parent: QWidget | None = None
) -> ProcessDialog:
    commands = package_commands("install", "--upgrade", *package_names)
    try:
        dlg = ProcessDialog(
            commands=commands,
            parent=parent,
            title=f"Updating Packages {', '.join(package_names)}",
            blocking=True,
        )
    finally:
        _cleanup_frozen_resolver_files(commands)

    importlib.invalidate_caches()
    _raise_on_package_failure(dlg, package_names, "update")

    return dlg


def install_github_package(
    repo_url: str, parent: QWidget | None = None
) -> ProcessDialog:
    repo_url = normalize_github_url(repo_url)
    commands = package_commands("install", f"git+{repo_url}")
    try:
        dlg = ProcessDialog(
            commands=commands,
            parent=parent,
            title=f"Installing GitHub Package {repo_url}",
            close_directly=False,
            blocking=True,
        )
    finally:
        _cleanup_frozen_resolver_files(commands)

    importlib.invalidate_caches()
    _raise_on_package_failure(dlg, [repo_url], "installation")
    activate_plugin_packages()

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


def get_import_name(distribution_name: str) -> str:
    """Return the importable top-level module for an installed distribution."""
    registered_modules = {
        entry.module
        for entry in get_plugin_entry_points()
        if entry.dist is not None
        and canonicalize_name(entry.dist.name) == canonicalize_name(distribution_name)
    }
    if len(registered_modules) == 1:
        return registered_modules.pop()
    if registered_modules:
        raise ImportError(
            f"Distribution '{distribution_name}' registers multiple plugins. "
            "Manage them using Plugins > Manage Plugins."
        )
    normalized_name = distribution_name.replace("-", "_").lower()
    distribution_map = metadata.packages_distributions()
    candidates = [
        module_name
        for module_name, distributions in distribution_map.items()
        if any(
            distribution.replace("-", "_").lower() == normalized_name
            for distribution in distributions
        )
    ]
    importlib.invalidate_caches()
    importable_candidates = [
        candidate for candidate in candidates if find_spec(candidate)
    ]
    if len(importable_candidates) == 1:
        return importable_candidates[0]
    if len(importable_candidates) > 1:
        raise ImportError(
            f"Distribution '{distribution_name}' exposes multiple import modules: "
            f"{', '.join(sorted(importable_candidates))}."
        )

    if find_spec(normalized_name) is not None:
        return normalized_name
    raise ModuleNotFoundError(
        f"Could not find an importable module for distribution '{distribution_name}'."
    )


def import_distribution(distribution_name: str) -> ModuleType:
    """Import the module of an installed distribution, by distribution name."""
    return import_module(get_import_name(distribution_name))


def normalize_github_url(url: str) -> str:
    """Normalize and validate a GitHub repository URL."""
    if not isinstance(url, str):
        raise TypeError("GitHub URL must be a string.")

    normalized_url = url.strip().replace("\\", "/")
    parts = urlsplit(normalized_url)
    hostname = (parts.hostname or "").lower()
    path_parts = [part for part in parts.path.split("/") if part]

    if parts.scheme not in {"http", "https"} or hostname not in {
        "github.com",
        "www.github.com",
    }:
        raise ValueError("URL must point to a GitHub repository.")
    if len(path_parts) != 2:
        raise ValueError(
            "Expected a GitHub repository URL such as "
            "'https://github.com/owner/repository'."
        )

    owner, repository = path_parts
    repository = repository.removesuffix(".git")
    if not owner or not repository:
        raise ValueError("GitHub URL must include an owner and repository name.")

    return f"https://github.com/{owner}/{repository}"


def get_name_from_github(url: str) -> str:
    """Return the repository name from a GitHub repository URL."""
    normalized_url = normalize_github_url(url)
    return urlsplit(normalized_url).path.rsplit("/", maxsplit=1)[-1]
