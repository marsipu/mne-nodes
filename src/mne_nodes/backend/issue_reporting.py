"""Privacy-conscious diagnostics for user-reviewed error reports."""

import getpass
import json
import re
import socket
import sys
from importlib.metadata import PackageNotFoundError, distribution, version
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING

import mne

if TYPE_CHECKING:
    from mne_nodes.backend.controller import Controller


def _is_public_plugin(plugin_meta: dict) -> bool:
    """Return whether a plugin is a package installed from a package index.

    Plugin folders and packages installed from a local folder or a repository
    may be private, so their names are left out of reports. Conda packages
    come from a channel; their ``direct_url.json`` names the build folder.
    """
    if plugin_meta.get("plugin_type") != "entry_point":
        return False
    try:
        dist = distribution(plugin_meta.get("distribution_name", ""))
    except (PackageNotFoundError, ValueError):
        return False
    if (dist.read_text("INSTALLER") or "").strip() == "conda":
        return True
    return dist.read_text("direct_url.json") is None


def anonymize_report(text: str) -> str:
    """Remove local identities, paths, addresses and URLs from report text.

    Free-form exception messages can still contain private information and must
    be reviewed by the user before sharing.
    """
    try:
        return _anonymize_report(text)
    except Exception as error:  # noqa: BLE001
        return (
            f"Report redaction failed ({type(error).__name__}). "
            "Original text omitted to protect private information."
        )


def _anonymize_report(text: str) -> str:
    text = re.sub(r"https?://[^\s\"'<>]+", "[url]", text)
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[email]", text)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[address]", text)
    identities = {str(Path.home()), socket.gethostname()}
    identities.add(getpass.getuser())
    for identity in sorted(identities, key=len, reverse=True):
        if identity:
            text = re.sub(
                rf"(?<!\w){re.escape(identity)}(?!\w)",
                "[redacted]",
                text,
                flags=re.IGNORECASE,
            )
    # Include spaces in quoted paths (e.g. traceback filenames).
    text = re.sub(r"""(["'])(?:[A-Za-z]:[\\/]|\\\\|/|~/).*?\1""", '"[path]"', text)
    text = re.sub(
        r"""(?<![\w:])(?:[A-Za-z]:[\\/]|\\\\|/|~/)[^\n"'<>]*""", "[path]", text
    )
    return text


def installation_method() -> str:
    """Describe how mne-nodes was installed, without naming paths or URLs."""
    if getattr(sys, "frozen", False):
        return "standalone executable"
    try:
        dist = distribution("mne-nodes")
    except PackageNotFoundError:
        return "not installed (source checkout)"
    direct_url = json.loads(dist.read_text("direct_url.json") or "{}")
    if direct_url.get("dir_info", {}).get("editable"):
        method = "editable install"
    elif "vcs_info" in direct_url:
        method = "installed from a repository"
    elif direct_url:
        method = "installed from a local folder or file"
    else:
        installer = (dist.read_text("INSTALLER") or "").strip() or "unknown installer"
        method = f"package installed with {installer}"
    if (Path(sys.prefix) / "conda-meta").is_dir():
        method += " in a conda environment"
    return method


def collect_diagnostics(controller: "Controller | None" = None) -> str:
    """Collect system info and a minimal in-memory plugin/dataset summary."""
    sections = []
    try:
        sections.append(f"Installation: {installation_method()}")
    except Exception as error:  # noqa: BLE001
        sections.append(f"Installation: unknown ({type(error).__name__})")
    try:
        output = StringIO()
        mne.sys_info(fid=output, check_version=False)
        sections.append(f"mne-nodes: {version('mne-nodes')}\n{output.getvalue()}")
    except Exception as error:  # noqa: BLE001
        # Diagnostics must not obscure the original error.
        sections.append(f"System information unavailable ({type(error).__name__}).")

    if controller is None:
        sections.append("Plugins and dataset: unavailable (no active pipeline).")
    else:
        try:
            config = controller._config
            metadata = config.get("plugin_meta", {})
            plugins = []
            for index, (name, module) in enumerate(controller.plugins.items(), 1):
                public = _is_public_plugin(metadata.get(name, {}))
                label = name if public else f"custom plugin {index}"
                plugin_version = metadata.get(name, {}).get(
                    "version", getattr(module, "__version__", "unknown version")
                )
                plugins.append(f"- {label}: {plugin_version}")
            sections.append("Loaded plugins:\n" + ("\n".join(plugins) or "None"))
            # The in-memory dataset profile, without reading files
            profile = getattr(controller, "_profile", None) or {}
            selected = profile.get("selected_inputs", {})
            counts = [
                f"- {datatype}: {len(selected[datatype])}"
                for datatype in controller.raw_datatypes
                if datatype in selected
            ]
            sections.append(
                "Dataset selection counts (names and identifiers omitted):\n"
                + ("\n".join(counts) or "No selected inputs")
            )
        except Exception as error:  # noqa: BLE001
            sections.append(
                f"Pipeline information unavailable ({type(error).__name__})."
            )
    return anonymize_report("\n\n".join(sections))
