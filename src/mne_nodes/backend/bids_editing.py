"""Relabel and remove recordings of a BIDS source dataset with their results.

Relabelling rewrites the recording with MNE-BIDS, which keeps the references
between its files intact, e.g. of BrainVision or split FIF files. The sidecars
and table rows of the recording are kept unchanged. Pipeline results in the
derivatives folder are renamed or removed together with their recording.
"""

import json
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from mne_bids import (
    BIDSPath,
    get_entities_from_fname,
    make_dataset_description,
    read_raw_bids,
    write_raw_bids,
)
from mne_bids.config import ALLOWED_DATATYPE_EXTENSIONS

from mne_nodes.backend.bids_conversion import (
    _publication_plan,
    _publish,
    _read_tsv,
    _tsv_bytes,
    dataset_lock,
)
from mne_nodes.backend.bids_mapping import validate_bids_label

RAW_DATATYPES = ("meg", "eeg", "ieeg")
# Session files of the recordings, which are removed with the last recording.
_SHARED_SIDECARS = ("_coordsystem.json", "_electrodes.tsv", "_electrodes.json")


def _entities(name: str, *ignored: str) -> dict[str, str | None]:
    """Return the entities of a file name, without the ``ignored`` ones."""
    prefix = name.rsplit("_", 1)[0] if "_" in name else ""
    entities = get_entities_from_fname(prefix, on_error="ignore")
    for key in ignored:
        entities.pop(key, None)
    return entities


def _renamed(name: str, labels: dict[str, str | None]) -> str:
    """Return a file name with new entity labels and the same suffix."""
    prefix, tail = name.rsplit("_", 1)
    entities = get_entities_from_fname(prefix, on_error="ignore")
    entities.update(labels)
    entities = {key: value for key, value in entities.items() if value}
    path = BIDSPath(**entities, check=False)
    return f"{path.basename}_{tail}"


def _own_files(recording: BIDSPath, directory: Path, *ignored: str) -> list[Path]:
    """Return the files in ``directory`` with the entities of ``recording``."""
    if not directory.is_dir():
        return []
    key = _entities(recording.fpath.name, "split", *ignored)
    return sorted(
        path
        for path in directory.iterdir()
        if _entities(path.name, "split", *ignored) == key
    )


def _is_data(path: Path) -> bool:
    return path.is_dir() or path.suffix not in (".json", ".tsv")


def _remove_empty_directories(directory: Path, stop: Path) -> None:
    while directory != stop and directory.is_dir() and not any(directory.iterdir()):
        directory.rmdir()
        directory = directory.parent


def _delete(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _scans_path(recording: BIDSPath) -> Path:
    return BIDSPath(
        root=recording.root,
        subject=recording.subject,
        session=recording.session,
        suffix="scans",
        extension=".tsv",
        check=False,
    ).fpath


def _drop_rows(path: Path, key: str, values: set[str]) -> bool:
    """Drop rows from a TSV file and delete it if empty; return if it is empty."""
    if not path.is_file():
        return True
    columns, rows = _read_tsv(path.read_bytes(), path)
    kept = [row for row in rows if row[key] not in values]
    if not kept:
        path.unlink()
    elif len(kept) != len(rows):
        path.write_bytes(_tsv_bytes(columns, kept))
    return not kept


def _copy_row(source: Path, source_id: str, target: Path, target_id: str, key: str):
    """Give a row of ``target`` the values of a row of ``source``."""
    if not source.is_file() or not target.is_file():
        return
    _, rows = _read_tsv(source.read_bytes(), source)
    values = next((row for row in rows if row[key] == source_id), None)
    if values is None:
        return
    columns, target_rows = _read_tsv(target.read_bytes(), target)
    for row in target_rows:
        if row[key] == target_id:
            row.update({**values})
            row[key] = target_id
    columns += [column for column in values if column not in columns]
    target.write_bytes(_tsv_bytes(columns, target_rows))


def dataset_recordings(root: Path) -> list[BIDSPath]:
    """Return each MEG, EEG and iEEG recording of a dataset once, also if split."""
    found = {}
    for path in BIDSPath(root=root).match(ignore_json=True, ignore_nosub=True):
        if (
            path.datatype in RAW_DATATYPES
            and path.suffix == path.datatype
            and path.acquisition not in ("calibration", "crosstalk")
            and path.extension in ALLOWED_DATATYPE_EXTENSIONS[path.datatype]
        ):
            key = (path.datatype, *_entities(path.fpath.name, "split").values())
            found.setdefault(key, path)
    return sorted(found.values(), key=lambda path: path.fpath.name)


@dataclass(frozen=True)
class RecordingLabels:
    """New labels of a recording. An empty session or run removes the entity."""

    recording: BIDSPath
    subject: str
    task: str
    session: str = ""
    run: str = ""

    @property
    def labels(self) -> dict[str, str | None]:
        """Return the new labels as BIDS entities."""
        return {
            "subject": self.subject,
            "session": self.session or None,
            "task": self.task,
            "run": self.run or None,
        }

    @property
    def target(self) -> BIDSPath:
        """Return the path of the relabelled recording."""
        return self.recording.copy().update(**self.labels, split=None)


def _identity(path: BIDSPath) -> tuple:
    entities = _entities(path.fpath.name, "split")
    run = entities["run"]
    entities["run"] = int(run) if run and run.isdigit() else run
    return (path.datatype, *entities.values())


def _relative_directory(path: BIDSPath) -> tuple[str, ...]:
    return path.directory.relative_to(path.root).parts


def _renamed_reference(text: str, renames: list[tuple[BIDSPath, BIDSPath]]) -> str:
    """Rename a file name or path in a sidecar, e.g. a BIDS URI of a source."""
    separator = "\\" if "\\" in text else "/"
    name = text.rsplit(separator, 1)[-1]
    if "_" not in name or "sub-" not in name:
        return text
    entities = _entities(name, "split", "description")
    for old, new in renames:
        if entities != _entities(old.fpath.name, "split", "description"):
            continue
        new_name = _renamed(name, _entities(new.fpath.name, "split", "description"))
        old_path = separator.join((*_relative_directory(old), name))
        if text.endswith(old_path):
            new_path = separator.join((*_relative_directory(new), new_name))
            return text[: -len(old_path)] + new_path
        return text[: -len(name)] + new_name
    return text


def _renamed_value(value, renames):
    if isinstance(value, dict):
        return {key: _renamed_value(item, renames) for key, item in value.items()}
    if isinstance(value, list):
        return [_renamed_value(item, renames) for item in value]
    if isinstance(value, str):
        return _renamed_reference(value, renames)
    return value


def _rewrite_references(
    paths: Iterable[Path], renames: list[tuple[BIDSPath, BIDSPath]]
) -> None:
    """Update references to relabelled recordings in JSON files."""
    markers = {f"sub-{old.subject}" for old, _ in renames}
    for path in paths:
        text = path.read_text(encoding="utf-8-sig")
        if not any(marker in text for marker in markers):
            continue
        data = json.loads(text)
        renamed = _renamed_value(data, renames)
        if renamed != data:
            path.write_text(json.dumps(renamed, indent=1), encoding="utf-8")


def _derivative_moves(
    changes: list[RecordingLabels], deriv_root: Path | None
) -> list[tuple[Path, Path]]:
    if deriv_root is None:
        return []
    moves = []
    for change in changes:
        old = change.recording.copy().update(root=deriv_root)
        directory = change.target.copy().update(root=deriv_root).directory
        for path in _own_files(old, old.directory, "description"):
            moves.append((path, directory / _renamed(path.name, change.labels)))
    targets = [target for _, target in moves]
    for target in targets:
        if target.exists() or targets.count(target) > 1:
            raise FileExistsError(f"A pipeline result already exists: {target}")
    return moves


def _remove_source(recording: BIDSPath) -> list[str]:
    """Delete a recording, its sidecars and its rows; return its file names."""
    root = Path(recording.root)
    directory = recording.directory
    files = _own_files(recording, directory)
    names = [path.name for path in files if _is_data(path)]
    for path in files:
        _delete(path)
    _drop_rows(
        _scans_path(recording),
        "filename",
        {f"{recording.datatype}/{name}" for name in names},
    )
    if directory.is_dir() and not any(
        _is_data(path) and path.name.rsplit("_", 1)[-1].startswith(recording.datatype)
        for path in directory.iterdir()
    ):
        for path in directory.iterdir():
            if path.name.endswith(_SHARED_SIDECARS):
                path.unlink()
    subject_directory = root / f"sub-{recording.subject}"
    _remove_empty_directories(directory, root)
    if not subject_directory.exists():
        _drop_rows(
            root / "participants.tsv", "participant_id", {f"sub-{recording.subject}"}
        )
    return names


def _stage(change: RecordingLabels, stage: Path) -> None:
    """Write a recording with its new labels, keeping its sidecars and rows."""
    old = change.recording
    raw = read_raw_bids(old)
    try:
        written = write_raw_bids(
            raw,
            change.target.copy().update(root=stage, suffix=None, extension=None),
            overwrite=False,
            readme=False,
        )
    finally:
        raw.close()
    for path in _own_files(old, old.directory):
        if not _is_data(path):
            shutil.copyfile(
                path, written.directory / _renamed(path.name, change.labels)
            )
    new_scans = _scans_path(written)
    for path in _own_files(old, old.directory):
        if _is_data(path):
            _copy_row(
                _scans_path(old),
                f"{old.datatype}/{path.name}",
                new_scans,
                f"{old.datatype}/{_renamed(path.name, change.labels)}",
                "filename",
            )
    if old.subject != change.subject:
        _copy_row(
            Path(old.root) / "participants.tsv",
            f"sub-{old.subject}",
            stage / "participants.tsv",
            f"sub-{change.subject}",
            "participant_id",
        )


def relabel_recordings(
    root: Path,
    changes: list[RecordingLabels],
    deriv_root: Path | None = None,
    *,
    worker_signals=None,
) -> dict[str, str]:
    """Change the participant, session, task or run of recordings.

    Their pipeline results in ``deriv_root`` are renamed accordingly. Returns
    the new file name of each renamed recording file.
    """
    root = Path(root).expanduser().resolve(strict=True)
    for change in changes:
        for label in ("subject", "task", "session", "run"):
            validate_bids_label(
                getattr(change, label), label, optional=label in ("session", "run")
            )
        if change.run and (not change.run.isdigit() or int(change.run) < 1):
            raise ValueError("Run must be a positive integer or empty.")
    changes = [
        change
        for change in changes
        if change.target.fpath.name
        != change.recording.copy().update(split=None).fpath.name
    ]
    if not changes:
        return {}
    existing = {_identity(path) for path in dataset_recordings(root)}
    targets = [_identity(change.target) for change in changes]
    for change, target in zip(changes, targets):
        if targets.count(target) > 1 or (
            target in existing and target != _identity(change.recording)
        ):
            raise FileExistsError(
                f"A recording with the labels of {change.target.fpath.name} exists. "
                "Relabel or remove that recording first."
            )
    moves = _derivative_moves(changes, deriv_root)
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(changes) + 2)
    renamed = {}
    with dataset_lock(root):
        with TemporaryDirectory(prefix=".mne-nodes-bids-", dir=root) as temporary:
            stage = Path(temporary) / "dataset"
            stage.mkdir()
            make_dataset_description(path=stage, name=root.name or "Recordings")
            for index, change in enumerate(changes):
                if worker_signals is not None:
                    worker_signals.pgbar_text.emit(
                        f"Relabelling {change.recording.fpath.name}"
                    )
                    worker_signals.pgbar_n.emit(index)
                _stage(change, stage)
            created, updates = _publication_plan(stage, root)
            _publish(stage, root, created, updates)
        if worker_signals is not None:
            worker_signals.pgbar_text.emit("Removing the previous files")
            worker_signals.pgbar_n.emit(len(changes))
        for change in changes:
            for name in _remove_source(change.recording):
                renamed[name] = _renamed(name, change.labels)
        renames = [(change.recording, change.target) for change in changes]
        if any(old.subject == "emptyroom" or old.task == "noise" for old, _ in renames):
            _rewrite_references(root.glob("sub-*/**/*_meg.json"), renames)
    if worker_signals is not None:
        worker_signals.pgbar_text.emit("Renaming pipeline results")
        worker_signals.pgbar_n.emit(len(changes) + 1)
    for source, target in moves:
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
    if moves:
        for source, _ in moves:
            _remove_empty_directories(source.parent, deriv_root)
        _rewrite_references(deriv_root.rglob("*.json"), renames)
    return renamed


def remove_recordings(
    root: Path,
    recordings: list[BIDSPath],
    deriv_root: Path | None = None,
    *,
    worker_signals=None,
) -> list[str]:
    """Delete recordings from a dataset and, with ``deriv_root``, their results.

    Returns the names of the deleted recording files.
    """
    root = Path(root).expanduser().resolve(strict=True)
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(recordings))
    removed = []
    with dataset_lock(root):
        for index, recording in enumerate(recordings):
            recording = recording.copy().update(root=root)
            if worker_signals is not None:
                worker_signals.pgbar_text.emit(f"Removing {recording.fpath.name}")
            removed += _remove_source(recording)
            if deriv_root is not None:
                derivative = recording.copy().update(root=deriv_root)
                for path in _own_files(derivative, derivative.directory, "description"):
                    _delete(path)
                _remove_empty_directories(derivative.directory, deriv_root)
            if worker_signals is not None:
                worker_signals.pgbar_n.emit(index + 1)
    return removed
