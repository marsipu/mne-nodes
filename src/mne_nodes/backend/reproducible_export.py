"""Lock the installed Python environment for a reproducible project export."""

import importlib.metadata
import importlib.util
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from mne_nodes.backend.package_utils import _bundled_uv
from mne_nodes.backend.plugin_package import find_plugin_project


def _check_source(distribution) -> None:
    """Raise if an imported top-level module is not from the distribution."""
    root = Path(distribution.locate_file("")).resolve()
    names = {
        Path(str(file)).parts[0].removesuffix(".py")
        for file in distribution.files or []
        if str(file).endswith(".py") and not str(file).startswith("..")
    }
    for name in sorted(names):
        spec = importlib.util.find_spec(name)
        found = list(spec.submodule_search_locations or []) if spec else []
        locations = [spec.origin, *found] if spec else []
        if any(
            loc and loc != "namespace" and not Path(loc).resolve().is_relative_to(root)
            for loc in locations
        ):
            raise ValueError(
                f"Module '{name}' is not imported from the installed distribution "
                f"'{distribution.metadata['Name']}'; it may be shadowed by another "
                "copy. Install and run a published wheel."
            )


def lock_environment(
    plugin_meta: dict[str, dict], *, worker_signals=None
) -> tuple[str, str]:
    """Lock installed versions and downloadable wheel hashes for this platform.

    Editable and direct-URL installations cannot be reproduced from version
    numbers alone, so they are rejected rather than silently replaced.
    """
    if worker_signals is not None:
        worker_signals.pgbar_text.emit("Checking installed package versions...")
    roots = [Requirement("mne-nodes")]
    from qtpy import API_NAME

    roots.append(Requirement(API_NAME))
    for name, metadata in plugin_meta.items():
        kind = metadata.get("plugin_type")
        if kind == "path":
            config = Path(metadata["config_path"]).resolve()
            project_root = find_plugin_project(config)
            if project_root is None:
                raise ValueError(
                    f"Local plugin '{name}' needs a pyproject.toml declaring "
                    "its dependencies for a reproducible export."
                )
            project = tomllib.loads(
                (project_root / "pyproject.toml").read_text(encoding="utf-8")
            )
            details = project.get("project", {})
            if not isinstance(details, dict) or not details.get("name"):
                raise ValueError(f"Plugin '{name}' has no static project metadata.")
            if "dependencies" in details.get("dynamic", []):
                raise ValueError(f"Plugin '{name}' has dynamic dependencies.")
            roots.extend(Requirement(dep) for dep in details.get("dependencies", []))
        elif kind == "module":
            module = metadata.get("module_name", name).split(".", 1)[0]
            distributions = importlib.metadata.packages_distributions().get(module, [])
            if len(distributions) != 1:
                raise ValueError(
                    f"Cannot identify the distribution for plugin '{name}'."
                )
            roots.append(Requirement(distributions[0]))
        elif kind == "entry_point":
            roots.append(Requirement(metadata["distribution_name"]))
        else:
            raise ValueError(
                f"Plugin '{name}' has unsupported source '{kind}'; "
                "install it as a distribution or use a local plugin."
            )

    # The code that runs must come from these installed distributions.
    checked = {canonicalize_name(roots[0].name)}
    for name, metadata in plugin_meta.items():
        if metadata.get("plugin_type") == "entry_point":
            checked.add(canonicalize_name(metadata["distribution_name"]))
        elif metadata.get("plugin_type") == "module":
            module = metadata.get("module_name", name).split(".", 1)[0]
            checked.update(
                canonicalize_name(dist)
                for dist in importlib.metadata.packages_distributions().get(module, [])
            )
    pinned = {}
    seen_extras = {}
    pending = roots
    while pending:
        requirement = pending.pop()
        if requirement.marker and not requirement.marker.evaluate({"extra": ""}):
            continue
        if requirement.url:
            raise ValueError(f"Direct dependency URLs cannot be locked: {requirement}")
        key = canonicalize_name(requirement.name)
        try:
            distribution = importlib.metadata.distribution(requirement.name)
        except importlib.metadata.PackageNotFoundError as error:
            raise ValueError(
                f"Required package '{requirement.name}' is not installed."
            ) from error
        if requirement.specifier and not requirement.specifier.contains(
            distribution.version, prereleases=True
        ):
            raise ValueError(
                f"Installed {requirement.name} does not satisfy {requirement}."
            )
        direct = distribution.read_text("direct_url.json")
        if direct:
            raise ValueError(
                f"Package '{requirement.name}' was installed from a local or direct "
                "source and cannot be locked by version. Install a published wheel."
            )
        if key in checked and not getattr(sys, "frozen", False):
            _check_source(distribution)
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

    uv = str(_bundled_uv()) if getattr(sys, "frozen", False) else shutil.which("uv")
    if not uv:
        raise RuntimeError("Reproducible export requires uv to lock wheel hashes.")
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
                    "--no-config",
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
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=300,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("Timed out while locking installed packages.") from error
        if result.returncode:
            raise RuntimeError(f"Could not lock installed packages:\n{result.stderr}")
    environment = {
        "python": platform.python_version(),
        "system": platform.system(),
        "machine": platform.machine(),
        "packages": dict(sorted(pinned.values())),
    }
    return result.stdout, json.dumps(environment, indent=2) + "\n"
