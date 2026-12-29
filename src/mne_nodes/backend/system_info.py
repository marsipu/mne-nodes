"""Information about this system, i.e. the device and the installed packages."""

import re
from io import StringIO

import mne

from mne_nodes.backend.distribution_info import DISTRIBUTION
from mne_nodes.backend.issue_reporting import installation_method, version

SYSTEM = "System"
NOT_INSTALLED = "Not installed"


def parse_sys_info(text: str) -> dict[str, dict[str, str]]:
    """Return the sections of the plain output of ``mne.sys_info``.

    Each section contains versions by package. The lines before the first section,
    e.g. the platform, are in the section "System".
    """
    sections: dict[str, dict[str, str]] = {SYSTEM: {}}
    section = sections[SYSTEM]
    for line in text.splitlines():
        # E.g. " + numpy    2.5.5 (OpenBLAS)" or " - unavailable    cupy, h5io"
        if package := re.match(r" [+X-] (\S+)\s*(.*)", line):
            name, value = package.groups()
            section[NOT_INSTALLED if name == "unavailable" else name] = value
        elif entry := re.match(r"(\S.*?)\s{2,}(.+)", line):
            section[entry[1]] = entry[2]
        elif line.strip():
            section = sections.setdefault(line.strip(), {})
    return sections


def system_info() -> dict[str, dict[str, str]]:
    """Return ``mne.sys_info`` by section, and how mne-nodes is installed.

    This takes some seconds, because it starts a process to find the graphics card.
    """
    output = StringIO()
    mne.sys_info(fid=output, unicode=False, check_version=False)
    sections = parse_sys_info(output.getvalue())
    installed = f"{version(DISTRIBUTION)} ({installation_method()})"
    sections[SYSTEM] = {DISTRIBUTION: installed, **sections[SYSTEM]}
    return sections
