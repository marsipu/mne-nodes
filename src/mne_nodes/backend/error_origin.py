"""Find out whether an error comes from the code of a plugin."""

import re
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from traceback import walk_tb
from typing import TYPE_CHECKING

from mne_nodes.backend.plugin_package import find_plugin_project
from mne_nodes.logger import logger

if TYPE_CHECKING:
    from mne_nodes.backend.controller import Controller

# Labels of project URLs that can name the repository, the best ones first
URL_LABELS = ("repository", "source", "source code", "github", "issues", "homepage")


@dataclass(frozen=True)
class ErrorOrigin:
    """Code outside of mne-nodes that caused an error.

    ``plugin`` is None for code the user entered in the function importer.
    ``repository`` is the URL of the plugin on GitHub, if it names one.
    """

    plugin: str | None = None
    repository: str | None = None


def github_repository(url: str | None) -> str | None:
    """Return the URL of the GitHub repository a URL belongs to, or None."""
    match = re.match(
        r"(?:git\+)?https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)", url or ""
    )
    if match is None:
        return None
    owner, name = match.groups()
    return f"https://github.com/{owner}/{name.removesuffix('.git')}"


def _repository_from_urls(urls: dict[str, str]) -> str | None:
    urls = {label.strip().lower(): url for label, url in urls.items()}
    found = (github_repository(urls.get(label)) for label in URL_LABELS)
    return next((url for url in found if url), None)


def _plugin_repository(plugin, plugin_meta: dict, folder: Path) -> str | None:
    """Return the repository a plugin names in its module, package or project."""
    for url in (
        getattr(plugin, "PLUGIN_GITHUB", None),
        plugin_meta.get("plugin_github"),
    ):
        if repository := github_repository(url):
            return repository
    distribution = plugin_meta.get("distribution_name")
    if distribution is None:
        # Plugins failing to load may not be registered yet.
        names = metadata.packages_distributions().get(folder.name, [])
        distribution = names[0] if names else None
    if distribution is not None:
        try:
            entries = metadata.metadata(distribution).get_all("Project-URL") or []
        except metadata.PackageNotFoundError:
            entries = []
        urls = dict(entry.split(",", 1) for entry in entries if "," in entry)
        urls = {label: url.strip() for label, url in urls.items()}
        if repository := _repository_from_urls(urls):
            return repository
    project = find_plugin_project(folder / "__init__.py")
    if project is None:
        return None
    pyproject = tomllib.loads((project / "pyproject.toml").read_text("utf-8"))
    return _repository_from_urls(pyproject.get("project", {}).get("urls", {}))


def _frames(error: BaseException) -> Iterator[tuple[str, dict]]:
    """Yield the file and globals of each frame of an error, innermost first."""
    # Errors raised from another one only describe it.
    while error.__cause__ is not None:
        error = error.__cause__
    if isinstance(error, SyntaxError) and error.filename:
        yield error.filename, {"__name__": ""}
    for frame, _ in reversed(list(walk_tb(error.__traceback__))):
        yield frame.f_code.co_filename, frame.f_globals


def _find_error_origin(
    error: BaseException, controller: "Controller | None"
) -> ErrorOrigin | None:
    plugins = getattr(controller, "plugins", None) or {}
    config = getattr(controller, "_config", None) or {}
    folders = {
        Path(plugin.__file__).resolve().parent: name
        for name, plugin in plugins.items()
        if getattr(plugin, "__file__", None)
    }
    for filename, namespace in _frames(error):
        if filename == "<string>" and "__name__" not in namespace:
            return ErrorOrigin()
        if namespace.get("__name__", "").split(".")[0] == "mne_nodes":
            return None
        if filename.startswith("<"):
            continue
        file = Path(filename).resolve()
        for folder in file.parents:
            if folder.name == "site-packages":
                break
            if name := folders.get(folder):
                plugin_meta = config.get("plugin_meta", {}).get(name, {})
                return ErrorOrigin(
                    name, _plugin_repository(plugins[name], plugin_meta, folder)
                )
        # Plugins that could not be loaded are recognized by their configuration.
        for path in file.parent.glob("*_config.json"):
            name = path.name.removesuffix("_config.json")
            if path.with_name(f"{name}.py").is_file():
                return ErrorOrigin(name, _plugin_repository(None, {}, file.parent))
    return None


def find_error_origin(
    error: object, controller: "Controller | None" = None
) -> ErrorOrigin | None:
    """Return the plugin whose code caused an error, or None for mne-nodes.

    The innermost code of a plugin or mne-nodes counts, so an error in
    MNE-Python belongs to the plugin calling it.
    """
    if not isinstance(error, BaseException):
        return None
    try:
        return _find_error_origin(error, controller)
    except Exception:  # noqa: BLE001
        # A broken plugin project must not prevent showing the original error.
        logger.exception("Could not find the origin of an error.")
        return None
