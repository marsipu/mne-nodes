"""Find the saved results of pipeline nodes and move them to the recycle bin.

Only files described by a sidecar of mne-nodes count as results, so e.g. head-to-MRI
transformations and files of other tools are never listed or removed.
"""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from qtpy.QtCore import QFile

from mne_nodes.backend.provenance import SIDECAR_KEY
from mne_nodes.logger import logger

# Entities telling the recordings of results apart
_RECORDING_ENTITIES = ("sub", "ses", "task", "acq", "run")
# Label of results which don't belong to a single recording
OTHER_RESULTS = "Group and other results"


@dataclass
class SavedResult:
    """A result of a node with all its files, including its sidecars."""

    recording: str
    kind: str
    files: list[Path]
    sidecars: list[Path]
    size: int


def find_results(deriv_root: Path) -> list[SavedResult]:
    """Return the saved results below a derivatives folder, sorted by recording.

    Results saved per condition or route belong to one result with their manifest.
    """
    root = Path(deriv_root).resolve()
    found = []  # (recording, kind, data files, sidecar)
    for folder, folders, names in os.walk(root):
        folder = Path(folder)
        # Data, e.g. further files of split FIF data, by the start of their name
        by_stem = {}
        for name in [*names, *folders]:
            if "." in name:
                stem = re.sub(r"-\d+$", "", name.split(".")[0])
                by_stem.setdefault(stem, []).append(folder / name)
        for name in names:
            if not name.endswith(".json"):
                continue
            sidecar = folder / name
            try:
                fields = json.loads(sidecar.read_text(encoding="utf-8"))
                fields = fields.get(SIDECAR_KEY)
                if not isinstance(fields, dict):
                    continue
                result = _result(sidecar, fields, by_stem, root)
            except (OSError, ValueError, TypeError, AttributeError) as error:
                # Files which can't be understood are kept.
                logger.warning("Could not read %s: %s", sidecar, error)
                continue
            found.append(result)
    return _merge(found)


def _result(sidecar: Path, fields: dict, by_stem: dict, root: Path):
    if sidecar.name.endswith(".json.provenance.json"):
        files = [sidecar.with_name(sidecar.name.removesuffix(".provenance.json"))]
        stem = files[0].stem
    else:
        stem = sidecar.stem
        files = [
            file
            for file in by_stem.get(re.sub(r"-\d+$", "", stem), [])
            if file != sidecar and _is_part(file, stem)
        ]
    references = [fields.get("Artifacts"), fields.get("Conditions")]
    references.append(fields.get("Routes"))
    files += [sidecar.parent / name for name in _names(references)]
    files = [file for file in dict.fromkeys(files) if _inside(file, root)]
    entities = dict(part.split("-", 1) for part in stem.split("_") if "-" in part)
    recording = "_".join(
        f"{key}-{entities[key]}" for key in _RECORDING_ENTITIES if key in entities
    )
    kind = f"{fields.get('Function', 'unknown')} ({stem.rsplit('_', 1)[-1]})"
    return recording or OTHER_RESULTS, kind, files, sidecar


def _is_part(file: Path, stem: str) -> bool:
    name = file.name.split(".")[0]
    return name == stem or re.fullmatch(rf"{re.escape(stem)}-\d+", name) is not None


def _names(value) -> list[str]:
    """Return all file names in the nested lists and dicts of a sidecar field."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = value.values()
    return [name for item in value or [] for name in _names(item)]


def _inside(file: Path, root: Path) -> bool:
    return file.resolve().is_relative_to(root) and file.exists()


def _merge(found: list) -> list[SavedResult]:
    """Join results sharing files, e.g. a manifest and the files it names."""
    # The result owning a file is found through the chain of joined results.
    joined = list(range(len(found)))

    def first(index: int) -> int:
        while joined[index] != index:
            index = joined[index]
        return index

    owners = {}
    for index, (_, _, files, sidecar) in enumerate(found):
        for file in [*files, sidecar]:
            if file in owners:
                old, new = first(owners[file]), first(index)
                joined[max(old, new)] = min(old, new)
            owners[file] = index
    groups = {}
    for index in range(len(found)):
        groups.setdefault(first(index), []).append(found[index])
    results = []
    for members in groups.values():
        # A manifest names the most files and describes the whole result.
        recording, kind, _, _ = max(members, key=lambda item: len(item[2]))
        sidecars = list(dict.fromkeys(item[3] for item in members))
        files = dict.fromkeys(file for item in members for file in item[2])
        files = [file for file in files if file not in sidecars]
        size = sum(
            file.stat().st_size for file in [*files, *sidecars] if file.is_file()
        )
        results.append(SavedResult(recording, kind, files, sidecars, size))
    return sorted(results, key=lambda result: (result.recording, result.kind))


def trash_results(results: list[SavedResult], deriv_root: Path) -> list[Path]:
    """Move the files of results to the recycle bin and return those that failed.

    Nothing is deleted permanently, e.g. on drives without a recycle bin. The
    sidecars of a result stay if not all of its data could be moved, so that it is
    still listed. Folders left empty are removed.
    """
    root = Path(deriv_root).resolve()
    failed = []
    folders = set()
    for result in results:
        kept = [file for file in result.files if not _trash(file)]
        failed += kept
        if not kept:
            failed += [file for file in result.sidecars if not _trash(file)]
        folders.update(file.parent for file in [*result.files, *result.sidecars])
    for folder in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        while folder != root and folder.is_relative_to(root):
            if not folder.is_dir() or any(folder.iterdir()):
                break
            folder.rmdir()
            folder = folder.parent
    return failed


def _trash(file: Path) -> bool:
    return not file.exists() or QFile(str(file)).moveToTrash()
