"""Lock the installed Python environment for a reproducible project export."""

import importlib.metadata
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

from mne_nodes.backend.package_utils import find_plugin_entry_point
from mne_nodes.backend.plugin_package import find_plugin_project


def _check_source(distribution, module_name: str) -> None:
    """Raise if an imported module is not loaded from its distribution."""
    root = Path(distribution.locate_file("")).resolve()
    module = sys.modules.get(module_name)
    if module is None:
        return
    locations = [getattr(module, "__file__", None)]
    locations += getattr(module, "__path__", [])
    if any(loc and not Path(loc).resolve().is_relative_to(root) for loc in locations):
        raise ValueError(
            f"Module '{module_name}' is not imported from the installed "
            f"distribution '{distribution.metadata['Name']}'; it may be shadowed "
            "by another copy. Install and run a published wheel."
        )


def lock_environment(
    plugin_meta: dict[str, dict], *, worker_signals=None
) -> tuple[str, str]:
    """Lock installed versions and the hashes of their published wheels.

    ``plugin_meta`` must hold the plugin paths of this device, see
    ``Controller.plugin_paths``. Editable and direct-URL installations cannot be
    reproduced from version numbers alone, so they are rejected rather than
    silently replaced. The hashes cover the wheels published for each version on
    the configured package index; the locally installed build is not compared
    against them.
    """
    if worker_signals is not None:
        worker_signals.pgbar_text.emit("Checking installed package versions...")
    roots = [Requirement("mne-nodes")]
    from qtpy import API_NAME

    roots.append(Requirement(API_NAME))
    # The modules that run must come from these installed distributions.
    checked = {"mne-nodes": "mne_nodes"}
    for name, metadata in plugin_meta.items():
        kind = metadata.get("plugin_type")
        if kind == "path":
            if "config_path" not in metadata:
                raise FileNotFoundError(f"The location of plugin '{name}' is unknown.")
            config = Path(metadata["config_path"]).expanduser().resolve()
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
            checked[canonicalize_name(distributions[0])] = module
        elif kind == "entry_point":
            distribution = metadata["distribution_name"]
            entry = find_plugin_entry_point(distribution, metadata["entry_point_name"])
            roots.append(Requirement(distribution))
            checked[canonicalize_name(distribution)] = entry.module.split(".", 1)[0]
        else:
            raise ValueError(
                f"Plugin '{name}' has unsupported source '{kind}'; "
                "install it as a distribution or use a local plugin."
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
            _check_source(distribution, checked[key])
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

    uv = shutil.which("uv")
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
