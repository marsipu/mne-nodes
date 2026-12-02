"""Print the latest stable mne release, if it is newer than the given version.

Used by the workflows updating the mne configurations, e.g.
``python development/latest_mne_release.py 1.13.2`` prints ``1.14.0`` once that
is released and nothing before. Pre-releases, development and yanked releases
are ignored.
"""

import argparse
import json
from urllib.request import urlopen

from packaging.version import InvalidVersion, Version

PYPI_URL = "https://pypi.org/pypi/mne/json"


def latest_stable_release() -> Version:
    """Return the latest stable mne release on PyPI."""
    with urlopen(PYPI_URL, timeout=30) as response:
        releases = json.load(response)["releases"]
    versions = []
    for name, files in releases.items():
        try:
            version = Version(name)
        except InvalidVersion:
            continue
        if version.is_prerelease or not any(not f["yanked"] for f in files):
            continue
        versions.append(version)
    return max(versions)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("current", help="The mne version of the current configs.")
    current = Version(parser.parse_args().current)
    latest = latest_stable_release()
    if latest > current:
        print(latest)


if __name__ == "__main__":
    main()
