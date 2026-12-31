"""Check project exports beforehand and lock the environment of reproducible ones."""

import importlib.metadata
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import tomllib
from copy import deepcopy
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from mne_nodes.backend.code_generation import ExportError, project_problems
from mne_nodes.backend.package_utils import find_plugin_entry_point
from mne_nodes.backend.plugin_package import find_plugin_project


def _source_problem(distribution, module_name: str) -> str | None:
    """Describe an imported module that is not loaded from its distribution."""
    root = Path(distribution.locate_file("")).resolve()
    module = sys.modules.get(module_name)
    if module is None:
        return None
    locations = [getattr(module, "__file__", None)]
    locations += getattr(module, "__path__", [])
    if any(loc and not Path(loc).resolve().is_relative_to(root) for loc in locations):
        return (
            f"Module '{module_name}' is not imported from the installed "
            f"distribution '{distribution.metadata['Name']}'; it may be shadowed "
            "by another copy. Install and run a published wheel."
        )
    return None


def plugin_sources(controller) -> dict[str, dict]:
    """Return the plugin registrations with their paths on this device."""
    return {
        name: deepcopy(meta) | controller.plugin_paths(name)
        for name, meta in controller.get("plugin_meta", {}).items()
    }


def _requirements(plugin_meta: dict[str, dict], problems: list[str]):
    """Return the root requirements and the modules that must come from them."""
    roots = [Requirement("mne-nodes")]
    # The modules that run must come from these installed distributions.
    checked = {"mne-nodes": "mne_nodes"}
    for name, metadata in plugin_meta.items():
        kind = metadata.get("plugin_type")
        if kind == "path":
            if "config_path" not in metadata:
                problems.append(f"The location of plugin '{name}' is unknown.")
                continue
            config = Path(metadata["config_path"]).expanduser().resolve()
            project_root = find_plugin_project(config)
            if project_root is None:
                problems.append(
                    f"The local plugin '{name}' needs a pyproject.toml declaring "
                    "its dependencies."
                )
                continue
            project = tomllib.loads(
                (project_root / "pyproject.toml").read_text(encoding="utf-8")
            )
            details = project.get("project", {})
            if not isinstance(details, dict) or not details.get("name"):
                problems.append(f"The plugin '{name}' has no static project metadata.")
            elif "dependencies" in details.get("dynamic", []):
                problems.append(f"The plugin '{name}' has dynamic dependencies.")
            else:
                roots += [Requirement(dep) for dep in details.get("dependencies", [])]
        elif kind == "module":
            module = metadata.get("module_name", name).split(".", 1)[0]
            distributions = importlib.metadata.packages_distributions().get(module, [])
            if len(distributions) != 1:
                problems.append(f"The package of plugin '{name}' is unknown.")
                continue
            roots.append(Requirement(distributions[0]))
            checked[canonicalize_name(distributions[0])] = module
        elif kind == "entry_point":
            distribution = metadata["distribution_name"]
            try:
                entry = find_plugin_entry_point(
                    distribution, metadata["entry_point_name"]
                )
            except LookupError as error:
                problems.append(str(error))
                continue
            roots.append(Requirement(distribution))
            checked[canonicalize_name(distribution)] = entry.module.split(".", 1)[0]
        else:
            problems.append(
                f"The plugin '{name}' was installed from '{kind}'. Install it as a "
                "published package or use it as a local plugin."
            )
    return roots, checked


def _pin(roots, checked, problems: list[str]) -> dict[str, tuple[str, str]]:
    """Return the installed versions of the requirements and their dependencies."""
    pinned = {}
    seen_extras = {}
    reported = set()
    pending = list(roots)
    while pending:
        requirement = pending.pop()
        if requirement.marker and not requirement.marker.evaluate({"extra": ""}):
            continue
        key = canonicalize_name(requirement.name)
        if key == "snirf" and getattr(sys, "frozen", False):
            # Left out of the standalone application, see mne-nodes.spec
            continue
        if requirement.url:
            problems.append(f"Direct dependency URLs cannot be locked: {requirement}")
            continue
        try:
            distribution = importlib.metadata.distribution(requirement.name)
        except importlib.metadata.PackageNotFoundError:
            problems.append(
                f"The required package '{requirement.name}' is not installed."
            )
            continue
        if requirement.specifier and not requirement.specifier.contains(
            distribution.version, prereleases=True
        ):
            problems.append(
                f"The installed {requirement.name} does not satisfy {requirement}."
            )
        if key not in reported:
            reported.add(key)
            if distribution.read_text("direct_url.json"):
                problems.append(
                    f"The package '{requirement.name}' is installed from a local "
                    "folder or URL (e.g. in editable mode), so its version does not "
                    "identify its code. Install a published version."
                )
            elif key in checked and not getattr(sys, "frozen", False):
                problem = _source_problem(distribution, checked[key])
                if problem is not None:
                    problems.append(problem)
        pinned[key] = (requirement.name, str(Version(distribution.version)))
        extras = set(requirement.extras)
        previous = seen_extras.get(key)
        if previous is not None and extras <= previous:
            continue
        seen_extras[key] = (previous or set()) | extras
        for value in distribution.requires or []:
            dependency = Requirement(value)
            if dependency.marker and not any(
                dependency.marker.evaluate({"extra": extra})
                for extra in ("", *seen_extras[key])
            ):
                continue
            dependency.marker = None
            pending.append(dependency)
    return pinned


def export_problems(controller, *, reproducible: bool = False) -> list[str]:
    """Return the problems preventing a project export, to show them beforehand.

    A reproducible export also needs installed packages that their versions
    identify, and uv to lock them.
    """
    problems = project_problems(controller)
    if reproducible:
        roots, checked = _requirements(plugin_sources(controller), problems)
        _pin(roots, checked, problems)
        if not shutil.which("uv"):
            problems.append("A reproducible export needs uv to lock the packages.")
    return list(dict.fromkeys(problems))


def lock_environment(
    plugin_meta: dict[str, dict], *, worker_signals=None
) -> tuple[str, str]:
    """Lock installed versions and the hashes of their published wheels.

    ``plugin_meta`` must hold the plugin paths of this device, see
    ``plugin_sources``. Editable and direct-URL installations cannot be
    reproduced from version numbers alone, so they are rejected rather than
    silently replaced. The hashes cover the wheels published for each version on
    the configured package index; the locally installed build is not compared
    against them.
    """
    if worker_signals is not None:
        worker_signals.pgbar_text.emit("Checking installed package versions...")
    problems = []
    roots, checked = _requirements(plugin_meta, problems)
    pinned = _pin(roots, checked, problems)
    if problems:
        raise ExportError("\n".join(dict.fromkeys(problems)))

    uv = shutil.which("uv")
    if not uv:
        raise ExportError("A reproducible export needs uv to lock the packages.")
    if worker_signals is not None:
        worker_signals.pgbar_text.emit("Resolving hashes for installed packages...")
    with tempfile.TemporaryDirectory(prefix="mne-nodes-lock-") as directory:
        source = Path(directory) / "requirements.in"
        source.write_text(
            "".join(
                f"{name}=={version}\n" for name, version in sorted(pinned.values())
            ),
            encoding="utf-8",
        )
        try:
            result = subprocess.run(
                [
                    uv,
                    "pip",
                    "compile",
                    "--no-deps",
                    "--only-binary",
                    ":all:",
                    "--generate-hashes",
                    "--no-header",
                    "--no-annotate",
                    "--python-version",
                    platform.python_version(),
                    str(source),
                ],
                # Use the user's index configuration, but no project in the CWD.
                cwd=directory,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=300,
            )
        except subprocess.TimeoutExpired as error:
            raise ExportError("Timed out while locking the packages.") from error
        if result.returncode:
            # E.g. without network access or a version missing on the index
            raise ExportError(f"Could not lock the packages:\n{result.stderr}")
    environment = {
        "python": platform.python_version(),
        "system": platform.system(),
        "machine": platform.machine(),
        "packages": dict(sorted(pinned.values())),
    }
    return result.stdout, json.dumps(environment, indent=2) + "\n"
