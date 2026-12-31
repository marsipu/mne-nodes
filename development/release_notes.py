"""Print the changelog section of a release tag for its GitHub release notes.

Final versions such as v0.3.0 need a section of their own in CHANGELOG.md.
Pre-releases such as v0.3.0b1 use "Unreleased". With "--downloads <file>", print the
release notes in this file with links to the installers of the release at the top.
"""

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).parents[1] / "CHANGELOG.md"
README = CHANGELOG.with_name("README.md")


def release_notes(tag: str, changelog: str) -> str:
    """Return the section for a tag, or an empty string if there is none."""
    is_final = re.fullmatch(r"v[0-9.]+", tag)
    name = tag.removeprefix("v") if is_final else "Unreleased"
    for section in re.split(r"^## ", changelog, flags=re.MULTILINE)[1:]:
        title, _, body = section.partition("\n")
        if title.split()[0] == name:
            # GitHub shows line breaks in release notes, so join wrapped bullets.
            return re.sub(r"\n +(?=\S)", " ", body).strip()
    return ""


def add_downloads(tag: str, notes: str, readme: str) -> str:
    """Put the download table of the README, linked to a tag, above release notes."""
    heading = "### 📦 Standalone installers"
    if notes.startswith(heading):
        return notes
    table = re.search(r"^\| Platform \| Download \|\n(?:\|.*\n)+", readme, re.MULTILINE)
    links = table[0].replace("/releases/latest/download/", f"/releases/download/{tag}/")
    return f"{heading}\n\n{links}\n{notes}"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[2:3] == ["--downloads"]:
        notes = Path(sys.argv[3]).read_text(encoding="utf-8").strip()
        print(add_downloads(sys.argv[1], notes, README.read_text(encoding="utf-8")))
        sys.exit()
    notes = release_notes(sys.argv[1], CHANGELOG.read_text(encoding="utf-8"))
    if not notes:
        sys.exit(f"CHANGELOG.md has no entries for {sys.argv[1]}.")
    print(notes)
