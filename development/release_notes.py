"""Print the GitHub release notes of a tag: installer links and changelog section.

Final versions such as v0.3.0 need a section of their own in CHANGELOG.md.
Pre-releases such as v0.3.0b1 use "Unreleased".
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


def download_table(tag: str, readme: str) -> str:
    """Return the download table of the README, linked to the installers of a tag."""
    table = re.search(r"^\| Platform \| Download \|\n(?:\|.*\n)+", readme, re.MULTILINE)
    links = table[0].replace("/releases/latest/download/", f"/releases/download/{tag}/")
    return f"### 📦 Standalone installers\n\n{links}"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    notes = release_notes(sys.argv[1], CHANGELOG.read_text(encoding="utf-8"))
    if not notes:
        sys.exit(f"CHANGELOG.md has no entries for {sys.argv[1]}.")
    print(download_table(sys.argv[1], README.read_text(encoding="utf-8")))
    print(notes)
