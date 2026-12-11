"""Convert original recordings into a new or existing BIDS source dataset."""

import csv
import errno
import io
import json
import math
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import mne
from filelock import FileLock
from mne_bids import BIDSPath, make_dataset_description, write_raw_bids
from mne_bids.config import ALLOWED_INPUT_EXTENSIONS

from mne_nodes.backend.bids_mapping import coordinate_acquisitions, validate_bids_label

_LOCK_NAME = ".mne-nodes-import.lock"

# Extensions that mne.io.read_raw reads. Directory recordings are folders.
RAW_DIRECTORY_EXTENSIONS = (".ds", ".mefd", ".mff")
RAW_FILE_EXTENSIONS = (
    ".ahdr",
    ".asc",
    ".bdf",
    ".bin",
    ".cdt",
    ".cdt.cef",
    ".cdt.dpa",
    ".cef",
    ".cnt",
    ".con",
    ".dap",
    ".dat",
    ".data",
    ".edf",
    ".eeg",
    ".fif",
    ".fif.gz",
    ".gdf",
    ".hdr",
    ".lay",
    ".mat",
    ".nedf",
    ".ns3",
    ".nxe",
    ".rs3",
    ".set",
    ".snirf",
    ".sqd",
    ".txt",
    ".vhdr",
)


@dataclass(frozen=True)
class RecordingImport:
    """Source recording and its intended BIDS labels."""

    source: Path
    subject: str
    task: str
    session: str = ""
    run: str = ""
    line_freq: float | None = None


@dataclass(frozen=True)
class RecordingInfo:
    """Metadata read from an original recording."""

    source: Path
    info: mne.Info
    datatype: str


def _datatype(raw: mne.io.BaseRaw) -> str:
    if "meg" in raw:
        return "meg"
    if any(kind in raw for kind in ("seeg", "ecog", "dbs")):
        return "ieeg"
    if "eeg" in raw:
        return "eeg"
    raise ValueError(
        "The recording has no MEG, EEG or intracranial EEG channels. "
        "Set the channel types in the original recording before importing it."
    )


def is_raw_path(path: Path) -> bool:
    """Return whether ``mne.io.read_raw`` supports the extension of ``path``."""
    name = path.name.lower()
    if path.is_dir():
        return name.endswith(RAW_DIRECTORY_EXTENSIONS)
    return name.endswith(RAW_FILE_EXTENSIONS)


def recording_candidates(sources: list[Path]) -> list[Path]:
    """Expand folders to the paths with an extension ``mne.io.read_raw`` reads.

    Directory recordings, such as CTF ``.ds`` folders, are kept whole. Other
    folders are searched, including their subfolders. Files are kept as given.
    """
    result = []
    for source in sources:
        if not source.is_dir() or is_raw_path(source):
            result.append(source)
            continue
        for folder, directories, files in os.walk(source):
            folder = Path(folder)
            names = [name for name in directories if is_raw_path(folder / name)]
            directories[:] = sorted(set(directories) - set(names))
            names += [name for name in files if is_raw_path(folder / name)]
            result.extend(folder / name for name in sorted(names))
    return list(dict.fromkeys(result))


def _inspect(source: Path) -> tuple[RecordingInfo, set[Path]]:
    """Return the metadata of a recording and the files it consists of."""
    source = Path(source).expanduser().resolve(strict=True)
    raw = mne.io.read_raw(source, preload=False)
    try:
        files = {Path(name).resolve() for name in raw.filenames if name}
        return RecordingInfo(source, raw.info.copy(), _datatype(raw)), files
    finally:
        raw.close()


def inspect_recordings(
    sources: list[Path], *, worker_signals=None
) -> list[RecordingInfo]:
    """Read recording metadata without loading the signal data."""
    result = []
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(sources))
    for index, source in enumerate(sources):
        if worker_signals is not None:
            worker_signals.pgbar_text.emit(f"Reading {Path(source).name}")
        result.append(_inspect(source)[0])
        if worker_signals is not None:
            worker_signals.pgbar_n.emit(index + 1)
    return result


def find_recordings(
    sources: list[Path], *, worker_signals=None
) -> tuple[list[RecordingInfo], dict[Path, str]]:
    """Read the metadata of all readable recordings in files and folders.

    Returns the recordings and, for each skipped path, why it could not be read.
    Files that belong to another recording, such as the data file of a
    BrainVision header or a split FIF part, are not listed separately.
    """
    candidates = recording_candidates(sources)
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(candidates))
    found = {}
    failed = {}
    covered = set()
    for index, source in enumerate(candidates):
        if worker_signals is not None:
            if worker_signals.was_canceled:
                break
            worker_signals.pgbar_text.emit(f"Reading {source.name}")
        try:
            info, files = _inspect(source)
        except Exception as error:  # noqa: BLE001 - reported to the user
            failed[source] = str(error) or type(error).__name__
        else:
            found[info.source] = info
            covered.update(files - {info.source})
        if worker_signals is not None:
            worker_signals.pgbar_n.emit(index + 1)
    infos = [info for path, info in found.items() if path not in covered]
    skipped = {
        path: reason for path, reason in failed.items() if path.resolve() not in covered
    }
    return infos, skipped


def existing_subjects(root: Path) -> set[str]:
    """Find existing subject labels without reading any recordings."""
    if not root.is_dir():
        return set()
    return {
        path.name.removeprefix("sub-") for path in root.glob("sub-*") if path.is_dir()
    }


def _validate_destination(root: Path, recordings: list[RecordingImport]) -> bool:
    if not root.is_dir():
        raise ValueError(f"The destination must be an existing directory: {root}")
    description = root / "dataset_description.json"
    if description.is_symlink():
        raise ValueError("The dataset description must not be a symbolic link.")
    if description.exists():
        data = json.loads(description.read_text(encoding="utf-8-sig"))
        if (
            not isinstance(data, dict)
            or not data.get("Name")
            or not data.get("BIDSVersion")
            or data.get("DatasetType", "raw") != "raw"
        ):
            raise ValueError("The destination must be a raw BIDS dataset.")
        is_existing = True
    else:
        if any(path.name != _LOCK_NAME for path in root.iterdir()):
            raise ValueError(
                "Choose an empty directory or an existing raw BIDS dataset."
            )
        is_existing = False
    if not recordings:
        raise ValueError("Choose at least one recording.")
    seen_sources = set()
    seen_labels = set()
    for recording in recordings:
        source = recording.source.expanduser().resolve(strict=True)
        if source in seen_sources:
            raise ValueError(f"The recording was selected more than once: {source}")
        seen_sources.add(source)
        if source.is_relative_to(root) or root.is_relative_to(source):
            raise ValueError(
                f"Choose a destination outside the original recording: {source}"
            )
        for label in ("subject", "task", "session", "run"):
            validate_bids_label(
                getattr(recording, label), label, optional=label in ("session", "run")
            )
        if recording.subject.lower() == "emptyroom":
            raise ValueError('The subject label "emptyroom" is reserved for MEG noise.')
        if recording.run and (
            not recording.run.isascii()
            or not recording.run.isdigit()
            or int(recording.run) < 1
        ):
            raise ValueError("Run must be a positive integer or empty.")
        if recording.line_freq is not None and (
            not math.isfinite(recording.line_freq) or recording.line_freq <= 0
        ):
            raise ValueError("Power-line frequency must be positive or unknown.")
        key = (
            recording.subject,
            recording.session,
            recording.task,
            int(recording.run) if recording.run else None,
        )
        if key in seen_labels:
            raise ValueError(
                "Each recording needs a unique participant, session, task and run."
            )
        seen_labels.add(key)
    return is_existing


def _read_tsv(content: bytes, path: Path) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(
        io.StringIO(content.decode("utf-8-sig"), newline=""), delimiter="\t"
    )
    columns = reader.fieldnames
    if not columns or len(columns) != len(set(columns)) or any(not c for c in columns):
        raise ValueError(f"Invalid TSV columns in {path}")
    rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"Invalid TSV row in {path}")
    return columns, rows


def _merge_tsv(original: bytes, incoming: bytes, path: Path, key: str) -> bytes:
    columns, old_rows = _read_tsv(original, path)
    new_columns, new_rows = _read_tsv(incoming, path)
    if key not in columns or key not in new_columns:
        raise ValueError(f"Missing {key} column in {path}")
    existing = {row[key]: row for row in old_rows}
    if len(existing) != len(old_rows):
        raise ValueError(f"Duplicate {key} values in {path}")
    changed = False
    for column in new_columns:
        if column not in columns:
            columns.append(column)
            changed = True
    for row in new_rows:
        identifier = row[key]
        if identifier in existing:
            if key != "participant_id":
                raise FileExistsError(
                    f"Recording already listed in {path}: {identifier}"
                )
            previous = existing[identifier]
            for fields in (("sex",), ("hand", "handedness")):
                old = {previous.get(column, "n/a") for column in fields} - {"", "n/a"}
                new = {row.get(column, "n/a") for column in fields} - {"", "n/a"}
                if old and new and old != new:
                    raise ValueError(
                        f"Conflicting {fields[-1]} for {identifier} in {path}. "
                        "Use a different participant label or review the source."
                    )
            continue
        old_rows.append(row)
        existing[identifier] = row
        changed = True
    if not changed:
        return original
    return _tsv_bytes(columns, old_rows)


def _tsv_bytes(columns: list[str], rows: list[dict[str, str]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, columns, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: row.get(column, "n/a") for column in columns})
    return output.getvalue().encode("utf-8")


def _merge_participants_json(original: bytes, incoming: bytes) -> bytes:
    old = json.loads(original.decode("utf-8-sig"))
    new = json.loads(incoming.decode("utf-8-sig"))
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise TypeError("participants.json must contain a JSON object.")
    missing = {key: value for key, value in new.items() if key not in old}
    if not missing:
        return original
    old.update(missing)
    return (json.dumps(old, indent=4, ensure_ascii=False) + "\n").encode("utf-8")


def _same_shared_sidecar(original: bytes, incoming: bytes, path: Path) -> bool:
    if path.suffix == ".json":
        old = json.loads(original.decode("utf-8-sig"))
        new = json.loads(incoming.decode("utf-8-sig"))
        return (
            isinstance(old, dict)
            and isinstance(new, dict)
            and all(key in old and old[key] == value for key, value in new.items())
        )
    old_columns, old_rows = _read_tsv(original, path)
    new_columns, new_rows = _read_tsv(incoming, path)
    return (
        set(new_columns) <= set(old_columns)
        and len(old_rows) == len(new_rows)
        and all(
            all(old[column] == new[column] for column in new_columns)
            for old, new in zip(old_rows, new_rows)
        )
    )


def _ensure_safe_path(root: Path, relative: Path) -> Path:
    path = root
    for component in relative.parts:
        path = path / component
        if path.is_symlink():
            raise ValueError(f"Cannot import through a symbolic link: {path}")
    return path


def _publication_plan(stage: Path, root: Path) -> tuple[list[tuple[Path, Path]], list]:
    created = []
    updates = []
    for source in sorted(path for path in stage.rglob("*") if path.is_file()):
        if source.name.endswith((".json.lock", ".tsv.lock")):
            continue
        relative = source.relative_to(stage)
        target = _ensure_safe_path(root, relative)
        if not target.exists():
            created.append((source, target))
            continue
        if not target.is_file():
            raise FileExistsError(f"Destination is not a file: {target}")
        if relative == Path("dataset_description.json"):
            continue
        if relative == Path("participants.tsv") or source.name.endswith("_scans.tsv"):
            previous = target.read_bytes()
            key = "participant_id" if source.name == "participants.tsv" else "filename"
            replacement = _merge_tsv(previous, source.read_bytes(), target, key)
        elif relative == Path("participants.json"):
            previous = target.read_bytes()
            replacement = _merge_participants_json(previous, source.read_bytes())
        elif source.name.endswith(
            ("_coordsystem.json", "_electrodes.tsv", "_electrodes.json")
        ):
            if not _same_shared_sidecar(
                target.read_bytes(), source.read_bytes(), target
            ):
                raise FileExistsError(
                    f"Existing electrode or coordinate information differs: {target}. "
                    "Use a different session label or review the recording."
                )
            continue
        else:
            raise FileExistsError(f"Import would overwrite an existing file: {target}")
        if replacement != previous:
            updates.append((target, previous, replacement))
    return created, updates


def _check_recording_collisions(root: Path, paths: list[BIDSPath]) -> None:
    for path in paths:
        query = path.copy().update(
            root=root, extension=None, run=None, acquisition=None, split=None
        )
        for existing in query.match(ignore_json=True, ignore_nosub=True):
            if existing.datatype != path.datatype or existing.suffix != path.suffix:
                continue
            old_run = (
                int(existing.run)
                if existing.run and existing.run.isdigit()
                else existing.run
            )
            new_run = int(path.run) if path.run and path.run.isdigit() else path.run
            if (
                all(
                    getattr(existing, entity) == getattr(path, entity)
                    for entity in ("subject", "session", "task", "space")
                )
                and old_run == new_run
            ):
                raise FileExistsError(
                    f"A recording with these BIDS labels exists: {existing}"
                )


def _create_file(source: Path, target: Path) -> None:
    """Publish without replacing an existing path, using a same-volume hard link."""
    try:
        os.link(source, target)
    except OSError as error:
        if error.errno not in (errno.EXDEV, errno.EPERM, errno.EACCES, errno.ENOTSUP):
            raise
        with target.open("xb") as destination:
            try:
                with source.open("rb") as original:
                    shutil.copyfileobj(original, destination)
            except BaseException:
                destination.close()
                target.unlink()
                raise


def _create_directories(root: Path, parent: Path, created: list[Path]) -> None:
    missing = []
    while parent != root and not parent.exists():
        missing.append(parent)
        parent = parent.parent
    for path in reversed(missing):
        try:
            path.mkdir()
        except FileExistsError:
            if path.is_symlink() or not path.is_dir():
                raise
        else:
            created.append(path)


def _replace_metadata(source: Path, target: Path) -> None:
    os.replace(source, target)


def _publish(stage: Path, root: Path, created, updates) -> None:
    published = []
    changed = []
    directories = []
    try:
        for source, target in created:
            _ensure_safe_path(root, target.relative_to(root))
            _create_directories(root, target.parent, directories)
            _create_file(source, target)
            stat = target.stat()
            published.append((target, stat.st_size, stat.st_mtime_ns, stat.st_ino))
        for index, (target, previous, replacement) in enumerate(updates):
            _ensure_safe_path(root, target.relative_to(root))
            if target.read_bytes() != previous:
                raise RuntimeError(f"Dataset metadata changed during import: {target}")
            temporary = stage / f".mne-nodes-update-{index}"
            temporary.write_bytes(replacement)
            shutil.copystat(target, temporary)
            os.utime(temporary, None)
            _replace_metadata(temporary, target)
            changed.append((target, previous, replacement))
    except BaseException as error:
        failures = []
        for target, previous, replacement in reversed(changed):
            try:
                if target.is_symlink() or target.read_bytes() != replacement:
                    raise RuntimeError("The file changed after it was written.")
                temporary = stage / f".mne-nodes-rollback-{len(failures)}"
                temporary.write_bytes(previous)
                shutil.copystat(target, temporary)
                os.replace(temporary, target)
            except (OSError, RuntimeError) as rollback_error:
                failures.append(f"{target}: {rollback_error}")
        for target, size, modified, inode in reversed(published):
            try:
                stat = target.stat()
                if target.is_symlink() or (
                    stat.st_size,
                    stat.st_mtime_ns,
                    stat.st_ino,
                ) != (size, modified, inode):
                    raise RuntimeError("The file changed after it was created.")
                target.unlink()
            except (OSError, RuntimeError) as rollback_error:
                failures.append(f"{target}: {rollback_error}")
        for directory in reversed(directories):
            try:
                directory.rmdir()
            except OSError as rollback_error:
                failures.append(f"{directory}: {rollback_error}")
        if failures:
            raise RuntimeError(
                "Import failed and some files could not be rolled back:\n"
                + "\n".join(failures)
            ) from error
        raise


def dataset_lock(root: Path) -> FileLock:
    """Return the lock that keeps two imports or edits of a dataset apart."""
    lock_path = root / _LOCK_NAME
    if lock_path.is_symlink() or (
        lock_path.exists() and (not lock_path.is_file() or lock_path.stat().st_size)
    ):
        raise FileExistsError(f"Cannot use the import lock: {lock_path}")
    return FileLock(str(lock_path), timeout=0)


def convert_recordings(
    recordings: list[RecordingImport], root: Path, *, worker_signals=None
) -> list[BIDSPath]:
    """Copy or convert original recordings into a persistent BIDS source dataset.

    Existing recording files and their sidecars are never overwritten. Shared
    participant and scans tables are merged while preserving existing rows.
    """
    root = Path(root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"The destination must be an existing directory: {root}")
    lock = dataset_lock(root)
    _validate_destination(root, recordings)
    with lock:
        existing = _validate_destination(root, recordings)
        with TemporaryDirectory(prefix=".mne-nodes-bids-", dir=root) as temporary:
            stage = Path(temporary) / "dataset"
            stage.mkdir()
            make_dataset_description(
                path=stage, name=root.name or "Imported recordings"
            )
            paths = []
            infos = inspect_recordings(
                [recording.source for recording in recordings],
                worker_signals=worker_signals,
            )
            if worker_signals is not None:
                worker_signals.pgbar_max.emit(2 * len(recordings) + 1)
            acquisitions = coordinate_acquisitions(
                [
                    (str(info.source), recording.subject, recording.session)
                    for info, recording in zip(infos, recordings)
                ],
                {str(info.source): info.info for info in infos},
            )
            for index, (recording, info) in enumerate(zip(recordings, infos)):
                source = info.source
                if worker_signals is not None:
                    worker_signals.pgbar_text.emit(f"Converting {source.name}")
                supported = any(
                    source.name.lower().endswith(ext.lower())
                    for ext in ALLOWED_INPUT_EXTENSIONS
                )
                raw = mne.io.read_raw(source, preload=not supported)
                try:
                    if recording.line_freq is not None:
                        raw.info["line_freq"] = recording.line_freq
                    bids_path = BIDSPath(
                        root=stage,
                        subject=recording.subject,
                        task=recording.task,
                        session=recording.session or None,
                        run=recording.run or None,
                        datatype=info.datatype,
                        acquisition=acquisitions.get(str(source)),
                    )
                    kwargs = {}
                    if not supported:
                        kwargs = {
                            "allow_preload": True,
                            "format": "FIF"
                            if info.datatype == "meg"
                            else "BrainVision",
                        }
                    written = write_raw_bids(
                        raw, bids_path, overwrite=False, readme=False, **kwargs
                    )
                    if written.extension == ".fif" and not written.fpath.exists():
                        written = written.copy().update(split="01")
                        if not written.fpath.is_file():
                            raise FileNotFoundError(
                                f"Converted recording not found: {written.fpath}"
                            )
                    paths.append(written)
                finally:
                    raw.close()
                if worker_signals is not None:
                    worker_signals.pgbar_n.emit(len(recordings) + index + 1)
            if existing:
                _check_recording_collisions(root, paths)
            created, updates = _publication_plan(stage, root)
            if worker_signals is not None:
                worker_signals.pgbar_text.emit("Adding recordings to the dataset")
            _publish(stage, root, created, updates)
            if worker_signals is not None:
                worker_signals.pgbar_n.emit(2 * len(recordings) + 1)
            return [path.copy().update(root=root) for path in paths]
