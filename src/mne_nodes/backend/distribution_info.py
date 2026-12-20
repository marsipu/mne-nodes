"""Read the installed metadata of mne-nodes and of the packages it uses.

The about dialog shows this metadata, so that its version, links, README
sections and licenses never need to be updated by hand.
"""

import importlib.metadata as import_metadata
import re
import sys
from email.utils import getaddresses
from importlib.metadata import Distribution

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

DISTRIBUTION = "mne-nodes"
# Names of license files in metadata that does not list them
_LICENSE_PREFIXES = ("LICEN", "COPYING", "NOTICE")
_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def readme_sections(markdown: str) -> dict[str, str]:
    """Split a README into its second-level sections, by their plain heading.

    Links in headings are reduced to their text. The text before the first
    section is stored under ``""``, without the title, badges, images and HTML.
    """
    sections: dict[str, list[str]] = {"": []}
    current = ""
    for line in markdown.splitlines():
        if line.startswith("## "):
            current = _MARKDOWN_LINK.sub(r"\1", line[3:]).strip()
            sections[current] = []
        elif current or not line.lstrip().startswith(("# ", "![", "[![", "<")):
            sections[current].append(line)
    return {heading: "\n".join(lines).strip() for heading, lines in sections.items()}


def project_urls(dist: Distribution) -> dict[str, str]:
    """Return the project URLs of a distribution by their label."""
    urls = {}
    if home_page := dist.metadata.get("Home-page"):
        urls["Homepage"] = home_page
    for entry in dist.metadata.get_all("Project-URL") or ():
        label, _, url = entry.partition(",")
        urls[label.strip()] = url.strip()
    return urls


def author_names(dist: Distribution) -> list[str]:
    """Return the names, or else the addresses, of a distribution's authors."""
    fields = [dist.metadata.get(key) or "" for key in ("Author", "Author-email")]
    names = [name or address for name, address in getaddresses(fields)]
    return list(dict.fromkeys(name for name in names if name))


def license_name(dist: Distribution) -> str:
    """Return the license of a distribution as its metadata states it."""
    metadata = dist.metadata
    if expression := metadata.get("License-Expression"):
        return expression
    text = (metadata.get("License") or "").strip()
    # Some packages put the whole license text into this field.
    if text and "\n" not in text and text.upper() != "UNKNOWN":
        return text
    classifiers = [
        classifier.rsplit(" :: ", 1)[-1]
        for classifier in metadata.get_all("Classifier") or ()
        if classifier.startswith("License :: ") and classifier.count("::") > 1
    ]
    return ", ".join(classifiers) or "Unknown"


def license_texts(dist: Distribution) -> dict[str, str]:
    """Return the texts of a distribution's license files by their path."""
    paths = dist.metadata.get_all("License-File") or [
        # Older metadata does not list its license files.
        "/".join(path.parts[1:])
        for path in dist.files or ()
        if path.parts[0].endswith((".dist-info", ".egg-info"))
        and path.name.upper().startswith(_LICENSE_PREFIXES)
    ]
    texts = {}
    for path in paths:
        # Metadata 2.4 stores license files in a "licenses" folder.
        for location in (f"licenses/{path}", path):
            try:
                text = dist.read_text(location)
            except UnicodeDecodeError:
                text = None
            if text is not None:
                texts[path] = text
                break
    return texts


def copyright_notice(dist: Distribution) -> str | None:
    """Return the first copyright line of a distribution's license files."""
    for text in license_texts(dist).values():
        for line in text.splitlines():
            if line.strip().lower().startswith("copyright"):
                return line.strip()
    return None


def used_distributions() -> list[Distribution]:
    """Return mne-nodes and the installed packages it uses, sorted by name.

    These are its requirements and theirs. The standalone application only
    contains the packages it uses, also those bundled for plugins, so there
    these are all installed packages.
    """
    if getattr(sys, "frozen", False):
        found = {
            canonicalize_name(dist.metadata["Name"]): dist
            for dist in import_metadata.distributions()
            if dist.metadata["Name"]
        }
    else:
        found = {}
        visited = set()
        pending = [Requirement(DISTRIBUTION)]
        while pending:
            requirement = pending.pop()
            name = canonicalize_name(requirement.name)
            extras = {""} | {canonicalize_name(extra) for extra in requirement.extras}
            if {(name, extra) for extra in extras} <= visited:
                continue
            visited |= {(name, extra) for extra in extras}
            try:
                dist = found.get(name) or import_metadata.distribution(name)
            except import_metadata.PackageNotFoundError:
                continue
            found[name] = dist
            for dependency in map(Requirement, dist.requires or ()):
                if dependency.marker is None or any(
                    dependency.marker.evaluate({"extra": extra}) for extra in extras
                ):
                    pending.append(dependency)
    return sorted(found.values(), key=lambda dist: dist.metadata["Name"].lower())
