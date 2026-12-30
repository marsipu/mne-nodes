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
from mne_nodes.backend.plot_images import PLOTS_FOLDER
from mne_nodes.logger import logger

RAW_DATATYPES = ("meg", "eeg", "ieeg")
# Session files of the recordings, which are removed with the last recording.
_SHARED_SIDECARS = ("_coordsystem.json", "_electrodes.tsv", "_electrodes.json")
# MEG system files of a session, which are removed with its last MEG recording.
_CALIBRATION = ("_acq-calibration_meg.", "_acq-crosstalk_meg.")
# Tables of a participant or session, which are removed with its last data.
_TABLES = ("_scans.tsv", "_scans.json", "_sessions.tsv", "_sessions.json")
# Fields of sidecars naming other files of the dataset
_REFERENCES = ("IntendedFor", "AssociatedEmptyRoom")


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


def _drop_rows(path: Path, key: str, values: set[str]) -> None:
    """Drop the rows of removed files from a TSV file and delete it if empty.

    The files are deleted already, so a table that is invalid or can't be written,
    e.g. while it is open in Excel, is kept with a warning.
    """
    if not path.is_file():
        return
    try:
        columns, rows = _read_tsv(path.read_bytes(), path)
        kept = [row for row in rows if row.get(key) not in values]
        if not kept:
            path.unlink()
        elif len(kept) != len(rows):
            path.write_bytes(_tsv_bytes(columns, kept))
    except (OSError, ValueError) as error:
        logger.warning(f"The table {path} was not updated: {error}")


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
        for root in (deriv_root, deriv_root / PLOTS_FOLDER):
            old = change.recording.copy().update(root=root)
            directory = change.target.copy().update(root=root).directory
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


def _carry_file(source: Path, target: Path) -> bool:
    """Copy a file unless it exists; return if the target has its content."""
    if not source.is_file():
        return True
    if not target.exists():
        shutil.copyfile(source, target)
        return True
    return source.read_bytes() == target.read_bytes()


def _carry_session_row(old: BIDSPath, new: BIDSPath) -> bool:
    """Copy the row of a session; return if the new table has all its values."""
    tables = [
        Path(path.root) / f"sub-{path.subject}" / f"sub-{path.subject}_sessions.tsv"
        for path in (old, new)
    ]
    source, target = tables
    if not old.session or not source.is_file():
        return True
    columns, rows = _read_tsv(source.read_bytes(), source)
    session = f"ses-{old.session}"
    row = next((row for row in rows if row.get("session_id") == session), None)
    if row is None:
        return "session_id" in columns
    if not new.session:
        return False
    row = {**row, "session_id": f"ses-{new.session}"}
    target_rows = []
    if target.is_file():
        target_columns, target_rows = _read_tsv(target.read_bytes(), target)
        if "session_id" not in target_columns:
            return False
        columns = target_columns + [c for c in columns if c not in target_columns]
    for existing in target_rows:
        if existing["session_id"] == row["session_id"]:
            return all(
                value in ("", "n/a", existing.get(column))
                for column, value in row.items()
            )
    target.write_bytes(_tsv_bytes(columns, [*target_rows, row]))
    return _carry_file(source.with_suffix(".json"), target.with_suffix(".json"))


def _carry_session_files(change: RecordingLabels) -> bool:
    """Copy what a recording shares with its session to its new session.

    Existing files and rows of the new session are kept. Returns whether nothing
    would be lost with the previous ones.
    """
    old, new = change.recording, change.target
    if (old.subject, old.session) == (new.subject, new.session):
        return True
    labels = {"subject": new.subject, "session": new.session}
    try:
        row_carried = _carry_session_row(old, new)
    except (OSError, ValueError) as error:
        logger.warning(f"The sessions table was not updated: {error}")
        row_carried = False
    carried = [
        row_carried,
        _carry_file(
            _scans_path(old).with_suffix(".json"), _scans_path(new).with_suffix(".json")
        ),
    ]
    if old.datatype == "meg":
        carried += [
            _carry_file(path, new.directory / _renamed(path.name, labels))
            for path in old.directory.iterdir()
            if any(part in path.name for part in _CALIBRATION)
        ]
    return all(carried)


def relabel_recordings(
    root: Path,
    changes: list[RecordingLabels],
    deriv_root: Path | None = None,
    *,
    worker_signals=None,
) -> dict[str, str]:
    """Change the participant, session, task or run of recordings.

    Their pipeline results in ``deriv_root`` are renamed accordingly. The row in
    the sessions table and the MEG system files are copied to a new session, and
    sessions and participants without any data left are removed. Returns the new
    file name of each renamed recording file.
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
            carried = _carry_session_files(change)
            for name in _remove_source(change.recording):
                renamed[name] = _renamed(name, change.labels)
            if carried:
                _remove_calibration(change.recording)
                _remove_participant_rows(change.recording)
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


def _remove_calibration(recording: BIDSPath) -> None:
    """Remove the MEG system files of a session without MEG recordings."""
    directory = recording.directory
    if recording.datatype != "meg" or not directory.is_dir():
        return
    paths = list(directory.iterdir())
    calibration = [p for p in paths if any(part in p.name for part in _CALIBRATION)]
    if any(
        _is_data(path) and path.name.rsplit("_", 1)[-1].startswith("meg")
        for path in paths
        if path not in calibration
    ):
        return
    for path in paths:
        if path in calibration or path.name.endswith(_SHARED_SIDECARS):
            path.unlink()
    _remove_empty_directories(directory, Path(recording.root))


def _remove_without_data(directory: Path) -> bool:
    """Remove a folder containing nothing but tables; return if it is gone."""
    if directory.is_dir():
        files = [path for path in directory.rglob("*") if not path.is_dir()]
        if all(path.name.endswith(_TABLES) for path in files):
            try:
                shutil.rmtree(directory)
            except OSError as error:
                logger.warning(f"The folder {directory} was not removed: {error}")
    return not directory.exists()


def _remove_participant_rows(recording: BIDSPath) -> None:
    """Remove a session and participant from the tables if they have no data left."""
    root = Path(recording.root)
    subject = f"sub-{recording.subject}"
    directory = root / subject
    if recording.session:
        session = f"ses-{recording.session}"
        if _remove_without_data(directory / session):
            _drop_rows(directory / f"{subject}_sessions.tsv", "session_id", {session})
    if _remove_without_data(directory):
        _drop_rows(root / "participants.tsv", "participant_id", {subject})


def _remove_references(root: Path, names: set[str]) -> None:
    """Remove references to deleted files from the sidecars of the dataset."""

    def is_removed(reference) -> bool:
        # A URI like bids:raw:sub-01/... belongs to another dataset.
        return (
            isinstance(reference, str)
            and (reference.startswith("bids::") or not reference.startswith("bids:"))
            and reference.rsplit("/", 1)[-1] in names
        )

    for path in [*root.glob("*.json"), *root.glob("sub-*/**/*.json")]:
        try:
            text = path.read_text(encoding="utf-8-sig")
            if not any(field in text for field in _REFERENCES):
                continue
            data = json.loads(text)
        except (OSError, ValueError) as error:
            logger.warning(f"Could not check the references in {path}: {error}")
            continue
        if not isinstance(data, dict):
            continue
        changed = False
        for field in _REFERENCES:
            value = data.get(field)
            references = value if isinstance(value, list) else [value]
            kept = [item for item in references if not is_removed(item)]
            if len(kept) == len(references):
                continue
            changed = True
            if kept:
                data[field] = kept
            else:
                del data[field]
        if changed:
            text = json.dumps(data, indent=4, ensure_ascii=False)
            try:
                path.write_text(text, encoding="utf-8")
            except OSError as error:
                logger.warning(f"The references in {path} were not removed: {error}")


def remove_recordings(
    root: Path,
    recordings: list[BIDSPath],
    deriv_root: Path | None = None,
    *,
    worker_signals=None,
) -> list[str]:
    """Delete recordings from a dataset and, with ``deriv_root``, their results.

    Sessions and participants without any data left are removed from the tables,
    and references to the recordings from the sidecars of other files.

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
            _remove_calibration(recording)
            _remove_participant_rows(recording)
            if deriv_root is not None:
                for folder in (deriv_root, deriv_root / PLOTS_FOLDER):
                    directory = recording.copy().update(root=folder).directory
                    for path in _own_files(recording, directory, "description"):
                        _delete(path)
                    _remove_empty_directories(directory, deriv_root)
            if worker_signals is not None:
                worker_signals.pgbar_n.emit(index + 1)
        _remove_references(root, set(removed))
    return removed
