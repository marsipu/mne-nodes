"""Requirements for plugins that are added from GitHub or PyPI.

Public plugins need a name starting with ``mne-nodes_`` and, on GitHub, a passed
standard test (see ``plugin_check``). Private repositories and local folders are not
checked. The rules encourage tested plugins, they are no protection against harmful code.
"""

import base64
import json
import re
import tomllib
from importlib.metadata import Distribution
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from mne_nodes.backend.plugin_package import (
    DISTRIBUTION_PREFIX,
    has_distribution_prefix,
)

TEST_PATH = ".github/workflows/test.yml"
DOCUMENTATION = "https://marsipu.github.io/mne-nodes/user-guide/sharing.html"
# Programs that install from PyPI, unlike e.g. conda
PYPI_INSTALLERS = ("pip", "uv")


def _fetch(path: str) -> dict | None:
    """Return the answer of the GitHub API, None if nothing public is found."""
    request = Request(
        f"https://api.github.com/repos/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "mne-nodes"},
    )
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise


def _fetch_file(repository: str, path: str, commit: str) -> str:
    """Return the text of a file in a repository, empty if it doesn't exist."""
    answer = _fetch(f"{repository}/contents/{path}?ref={commit}")
    return base64.b64decode(answer["content"]).decode("utf-8") if answer else ""


def _name_problem(kind: str, name: str) -> str | None:
    if has_distribution_prefix(name):
        return None
    return (
        f"The name of the {kind} '{name}' doesn't start with '{DISTRIBUTION_PREFIX}', "
        f"which is required for public plugins. See {DOCUMENTATION}#name-of-the-package"
    )


def find_tested_plugin(url: str) -> tuple[str, str | None]:
    """Return what to install from a repository and why it can't be added, if so.

    Of public repositories on GitHub, this is the newest commit of the default branch
    that passed the standard test.
    """
    url = url.removeprefix("git+")
    source = f"git+{url}"
    if not re.match(r"https?://(www\.)?github\.com/", url, re.IGNORECASE):
        return source, None
    match = re.fullmatch(
        r"https?://[^/]+/([\w.-]+/[\w.-]+?)(?:\.git)?/?", url, re.IGNORECASE
    )
    if match is None:
        return source, (
            "Enter the URL of the repository only, e.g. "
            "https://github.com/owner/mne-nodes_example."
        )
    repository = match[1]
    try:
        info = _fetch(repository)
        if info is None:
            # A private repository, or none, which Git reports
            return source, None
        if problem := _name_problem("repository", info["name"]):
            return source, problem
        branch = quote(info["default_branch"], safe="")
        # Without pull requests, as those of forks can have a branch of the same name
        runs = _fetch(
            f"{repository}/actions/workflows/test.yml/runs"
            f"?branch={branch}&event=push&status=success&per_page=1"
        )
        commit = next(
            (r["head_sha"] for r in (runs or {}).get("workflow_runs", [])), ""
        )
        if not commit or "mne_nodes.plugin_check" not in _fetch_file(
            repository, TEST_PATH, commit
        ):
            return source, (
                f"{info['name']} has not passed the standard test for plugins on "
                f"GitHub, which is required for public plugins. See "
                f"{DOCUMENTATION}#test-the-plugin"
            )
        project = tomllib.loads(_fetch_file(repository, "pyproject.toml", commit))
    except OSError as error:
        return source, (
            f"GitHub could not be asked whether the plugin passed its test ({error}). "
            "Try again later."
        )
    name = project.get("project", {}).get("name", "")
    return f"git+{info['html_url']}@{commit}", _name_problem("package", name)


def pypi_name_problem(distribution: Distribution) -> str | None:
    """Return why an installed plugin from PyPI can't be added, None if it can."""
    installer = (distribution.read_text("INSTALLER") or "").strip()
    # Packages from folders, files and repositories name their source.
    if installer not in PYPI_INSTALLERS or distribution.read_text("direct_url.json"):
        return None
    return _name_problem("package", distribution.name)
