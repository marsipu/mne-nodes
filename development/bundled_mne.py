"""Write a badge with the MNE version bundled with the installers of a release.

The documentation workflow runs ``python development/bundled_mne.py v0.3.0
badge.json`` for the latest release, to which the download links point. The README
shows the published file with https://shields.io/badges/endpoint-badge.
"""

import argparse
import json
import subprocess
import tomllib
from pathlib import Path

from packaging.requirements import Requirement


def bundled_mne(pyproject: str) -> str:
    """Return the MNE version pinned in the "bundle" dependency group."""
    for item in tomllib.loads(pyproject)["dependency-groups"]["bundle"]:
        requirement = Requirement(item)
        if requirement.name == "mne":
            (specifier,) = requirement.specifier
            return specifier.version
    raise ValueError("The bundle has no mne requirement.")


def main() -> None:
    """Write the badge for the release of a tag."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tag", help="The tag of the release, e.g. v0.3.0")
    parser.add_argument("output", type=Path, help="The JSON file to write")
    args = parser.parse_args()
    pyproject = subprocess.run(
        ["git", "show", f"{args.tag}:pyproject.toml"],
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout
    badge = {
        "schemaVersion": 1,
        "label": f"Standalone app {args.tag} includes",
        "message": f"MNE-Python {bundled_mne(pyproject)}",
        "color": "blue",
    }
    args.output.write_text(json.dumps(badge), encoding="utf-8")


if __name__ == "__main__":
    main()
