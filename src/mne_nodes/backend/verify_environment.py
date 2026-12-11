"""Verify the Python environment of an exported reproducible project."""

import importlib.metadata
import json
import platform
from pathlib import Path

from packaging.version import Version


def verify_environment(path: Path) -> None:
    """Reject an environment that does not match the exported versions."""
    environment = json.loads(path.read_text(encoding="utf-8"))
    actual = {
        "python": platform.python_version(),
        "system": platform.system(),
        "machine": platform.machine(),
    }
    for key, value in actual.items():
        if environment[key] != value:
            raise RuntimeError(
                f"Expected {key} {environment[key]!r}, but found {value!r}."
            )
    for name, expected in environment["packages"].items():
        try:
            actual_version = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError as error:
            raise RuntimeError(
                f"Required package '{name}' is not installed."
            ) from error
        if Version(actual_version) != Version(expected):
            raise RuntimeError(
                f"Expected {name}=={expected}, but found {actual_version}."
            )
