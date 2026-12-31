"""Record how saved derivatives were produced, following BIDS derivatives.

Generated pipeline scripts compute a fingerprint for every node result from the
node's function, its parameters and the fingerprints of its inputs. A saved file
gets a BIDS JSON sidecar with its sources and that fingerprint, so a later run
only overwrites the file if anything that produced it changed. The derivatives
folder is described as a BIDS derivative dataset.
"""

import hashlib
import inspect
import json
import os
from dataclasses import asdict, dataclass, is_dataclass
from importlib.metadata import PackageNotFoundError, version
from os import PathLike
from pathlib import Path
from typing import Any, Literal

from mne_bids.config import BIDS_VERSION

from mne_nodes.backend.conditions import condition_label
from mne_nodes.backend.io import TypedJSONEncoder, type_json_hook
from mne_nodes.logger import logger

# Name of the raw dataset in BIDS URIs of the derivatives, e.g. "bids:raw:sub-01/..."
RAW_DATASET = "raw"
# Key of the mne-nodes specific fields in sidecars
SIDECAR_KEY = "MNENodes"


def _plain(value):
    """Convert dataclasses, e.g. selected conditions, to dicts for JSON."""
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def fingerprint(function_name: str, parameters: dict[str, Any], inputs: list) -> str:
    """Return a fingerprint of a function call and the data passed to it."""
    call = {
        "function": function_name,
        "parameters": _plain(parameters),
        "inputs": inputs,
    }
    text = json.dumps(call, sort_keys=True, cls=TypedJSONEncoder)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _file_path(path: str | PathLike) -> Path:
    # BIDSPath objects are converted to their file path.
    return Path(getattr(path, "fpath", path))


def sidecar_path(path: str | PathLike) -> Path:
    """Return the path of the JSON sidecar of a saved file."""
    path = _file_path(path)
    if path.suffix.lower() == ".json":
        return path.with_name(f"{path.name}.provenance.json")
    return path.with_name(path.name.split(".")[0] + ".json")


def _read_sidecar(path: str | PathLike) -> dict:
    sidecar = sidecar_path(path)
    if not sidecar.is_file():
        return {}
    fields = json.loads(sidecar.read_text(encoding="utf-8"))
    if not isinstance(fields, dict) or not isinstance(
        fields.get(SIDECAR_KEY, {}), dict
    ):
        raise TypeError(f"Invalid provenance object in {sidecar}.")
    return fields


def _sidecar_fingerprint(path: str | PathLike) -> str | None:
    return _read_sidecar(path).get(SIDECAR_KEY, {}).get("Fingerprint")


def _unique_history(entries: list[dict]) -> list[dict]:
    return list(
        {fingerprint("history", entry, []): entry for entry in entries}.values()
    )


def _processing_history(fields: dict) -> list[dict]:
    history = fields.get("ProcessingHistory", [])
    if not isinstance(history, list) or not all(
        isinstance(entry, dict)
        and isinstance(entry.get("Item"), str)
        and isinstance(entry.get("Node"), str)
        and isinstance(entry.get("Context"), dict)
        for entry in history
    ):
        raise ValueError("Invalid processing history in provenance sidecar.")
    unverified = fields.get("UnverifiedSources", [])
    if not isinstance(unverified, list) or not all(
        isinstance(path, str) for path in unverified
    ):
        raise ValueError("Invalid unverified sources in provenance sidecar.")
    return history


def _saved_artifacts(path: Path, fields: dict) -> list[Path]:
    artifacts = fields.get("Artifacts")
    if artifacts is None:
        return [path]
    if (
        not isinstance(artifacts, list)
        or not artifacts
        or not all(isinstance(artifact, str) for artifact in artifacts)
    ):
        raise ValueError(f"Invalid saved artifacts in {sidecar_path(path)}.")
    return [path.parent / artifact for artifact in artifacts]


def saved_result_exists(path: str | PathLike) -> bool:
    """Check all saved artifacts, including paired source-estimate files."""
    path = _file_path(path)
    fields = _read_sidecar(path).get(SIDECAR_KEY, {})
    return all(artifact.is_file() for artifact in _saved_artifacts(path, fields))


@dataclass
class SavedParameterHistory:
    """The actual processing history of one saved output and its current match."""

    item: str
    node: str
    path: Path
    state: Literal["current", "different", "unknown", "missing"]
    explanation: str
    recorded: list[dict]
    expected: list[dict]
    output: str = ""
    exists: bool = False
    history_readable: bool = True
    scope: str | None = None
    # The result saved under its name before desc-<node>, if it is renamed
    legacy: Path | None = None


@dataclass
class ParameterConflict:
    """A readable setting difference and the processing nodes it affects."""

    item: str
    node: str
    setting: str
    saved: str
    current: str
    affected_nodes: list[str]


def _setting_value(value) -> str:
    if isinstance(value, dict):
        value = type_json_hook(value)
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return (
            "; ".join(f"{key}: {_setting_value(item)}" for key, item in value.items())
            or "(empty)"
        )
    if isinstance(value, list):
        return ", ".join(_setting_value(item) for item in value) or "(empty)"
    return str(value)


def _setting_changes(saved: dict, current: dict, prefix: str = ""):
    for key in sorted(saved.keys() | current.keys()):
        setting = f"{prefix}.{key}" if prefix else key
        if key not in saved:
            yield setting, "Not recorded", _setting_value(current[key])
        elif key not in current:
            yield setting, _setting_value(saved[key]), "Not used"
        elif (
            isinstance(saved[key], dict)
            and isinstance(current[key], dict)
            and isinstance(type_json_hook(saved[key]), dict)
            and isinstance(type_json_hook(current[key]), dict)
        ):
            yield from _setting_changes(saved[key], current[key], setting)
        elif json.dumps(saved[key], sort_keys=True) != json.dumps(
            current[key], sort_keys=True
        ):
            yield setting, _setting_value(saved[key]), _setting_value(current[key])


def parameter_conflicts(
    reports: list[SavedParameterHistory],
) -> list[ParameterConflict]:
    """Summarize only differing settings, deduplicating repeated upstream history."""
    conflicts: dict[tuple[str, ...], ParameterConflict] = {}

    def add(item, node, setting, saved, current, affected):
        key = (item, node, setting, saved, current)
        conflict = conflicts.setdefault(
            key, ParameterConflict(item, node, setting, saved, current, [])
        )
        if affected not in conflict.affected_nodes:
            conflict.affected_nodes.append(affected)

    labels = {
        "Parameters": "Parameter",
        "Function": "Function",
        "Inputs": "Connection",
        "InputPorts": "Input type",
        "IO": "Storage",
        "Recordings": "Recordings",
        "EventIDs": "Event IDs",
        "EventIDChanges": "Event ID changes",
        "Subjects": "FreeSurfer subject",
        "Transformations": "Transformation",
    }
    for report in reports:
        if report.state == "current":
            continue
        if report.state in ("missing", "unknown"):
            add(
                report.item,
                report.node,
                "Saved result" if report.state == "missing" else "Upstream history",
                "Missing" if report.state == "missing" else "Unknown",
                "Recompute with current parameters",
                report.node,
            )
        expected = {(entry["Item"], entry["Node"]): entry for entry in report.expected}
        recorded_keys = set()
        for entry in report.recorded:
            key = (entry["Item"], entry["Node"])
            recorded_keys.add(key)
            if key not in expected:
                add(*key, "Pipeline step", "Previously used", "Removed", report.node)
                continue
            # Match the JSON representation stored in sidecars, including typed values.
            current = json.loads(
                json.dumps(_plain(expected[key]["Context"]), cls=TypedJSONEncoder)
            )
            for setting, saved, value in _setting_changes(entry["Context"], current):
                category, _, name = setting.partition(".")
                label = labels.get(category, category)
                setting = f"{label}: {name}" if name else label
                add(*key, setting, saved, value, report.node)
        if report.state == "different":
            for item, node in expected.keys() - recorded_keys:
                add(
                    item, node, "Pipeline step", "Not recorded", "Required", report.node
                )
    return list(conflicts.values())


def _inspect_parameter_history(
    path: str | PathLike,
    expected: list[dict],
    *,
    item: str,
    node: str,
    per_condition: bool = False,
) -> SavedParameterHistory:
    """Compare a recording's saved ancestry with its own current configuration."""
    path = _file_path(path)
    paths = list(condition_paths(path).values()) if per_condition else [path]
    saved_fields = [(file, _read_sidecar(file).get(SIDECAR_KEY, {})) for file in paths]
    recorded = []
    state = "current"
    explanation = "Saved parameters and upstream history match the current pipeline."
    expected_keys = {(entry["Item"], entry["Node"]) for entry in expected}
    artifact_sets = [
        (file, fields, _saved_artifacts(file, fields)) for file, fields in saved_fields
    ]
    exists = any(
        artifact.is_file()
        for _, _, artifacts in artifact_sets
        for artifact in artifacts
    )
    missing_file = next(
        (
            file
            for file, _, artifacts in artifact_sets
            if not all(artifact.is_file() for artifact in artifacts)
        ),
        None,
    )
    if missing_file is not None:
        state = "missing"
        explanation = f"Saved result is missing: {missing_file}"
    for file, fields, artifacts in artifact_sets:
        if state == "missing":
            break
        history = _processing_history(fields)
        if not history or fields.get("UnverifiedSources"):
            state = "unknown"
            explanation = (
                "Saved upstream parameter history is incomplete or unavailable."
            )
            if history:
                recorded.extend(history)
            break
        recorded.extend(history)
        # Results per route only have the history of their route, so each file
        # has a part of the expected history and together they have all of it.
        expected_fingerprints = {
            (entry["Item"], entry["Node"]): fingerprint("history", entry, [])
            for entry in expected
        }
        if any(
            fingerprint("history", entry, [])
            != expected_fingerprints.get((entry["Item"], entry["Node"]))
            for entry in history
        ):
            state = "different"
            explanation = "Saved parameters or upstream configuration differ."
    actual_keys = {(entry["Item"], entry["Node"]) for entry in recorded}
    if state == "current" and actual_keys != expected_keys:
        state = "different"
        explanation = "Saved parameters or upstream configuration differ."
    if not paths:
        state = "missing"
        explanation = "No saved condition results were found."
    return SavedParameterHistory(
        item,
        node,
        path,
        state,
        explanation,
        _unique_history(recorded),
        expected,
        exists=exists,
    )


def inspect_parameter_history(
    path: str | PathLike,
    expected: list[dict],
    *,
    item: str,
    node: str,
    per_condition: bool = False,
) -> SavedParameterHistory:
    """Report unverifiable histories explicitly instead of assuming they match."""
    try:
        return _inspect_parameter_history(
            path, expected, item=item, node=node, per_condition=per_condition
        )
    except (OSError, ValueError, TypeError) as error:
        logger.warning("Cannot verify parameter history for %s: %s", path, error)
        return SavedParameterHistory(
            item,
            node,
            _file_path(path),
            "unknown",
            str(error),
            [],
            expected,
            exists=_file_path(path).is_file(),
            history_readable=False,
        )


def read_fingerprint(path: str | PathLike) -> str:
    """Return the fingerprint of a loaded file.

    Files without a sidecar are identified by their path and modification time.
    """
    recorded = _sidecar_fingerprint(path)
    if recorded is not None:
        return recorded
    path = _file_path(path)
    mtime = path.stat().st_mtime if path.exists() else None
    return f"{path.as_posix()}@{mtime}"


def _manifest_path(path: Path, value) -> Path:
    if not isinstance(value, str):
        raise TypeError(f"Invalid manifest in {sidecar_path(path)}.")
    variant = Path(value)
    return variant if variant.is_absolute() else path.parent / variant


def route_paths(path: str | PathLike) -> dict[str, Path | dict[str, Path]] | None:
    """Return the files of a result saved per route, None if it is not.

    Routes with data per condition map to the files of their conditions.
    """
    path = _file_path(path)
    routes = _read_sidecar(path).get(SIDECAR_KEY, {}).get("Routes")
    if routes is None:
        return None
    if not isinstance(routes, dict):
        raise TypeError(f"Invalid route manifest in {sidecar_path(path)}.")
    return {
        route: {cond: _manifest_path(path, v) for cond, v in value.items()}
        if isinstance(value, dict)
        else _manifest_path(path, value)
        for route, value in routes.items()
    }


def condition_paths(path: str | PathLike) -> dict[str, Path]:
    """Return the files saved per condition or route instead of ``path`` by name.

    They have the entity ``desc-<condition>`` before the suffix, and their
    sidecars record the condition name. Files per route are named
    ``<route>/<condition>`` or by their route.
    """
    path = _file_path(path)
    routes = route_paths(path)
    if routes is not None:
        return {
            f"{route}/{cond}" if isinstance(value, dict) else route: file
            for route, value in routes.items()
            for cond, file in (
                value.items() if isinstance(value, dict) else [(None, value)]
            )
        }
    conditions = _read_sidecar(path).get(SIDECAR_KEY, {}).get("Conditions")
    if conditions is not None:
        if not isinstance(conditions, dict):
            raise TypeError(f"Invalid condition manifest in {sidecar_path(path)}.")
        return {name: _manifest_path(path, value) for name, value in conditions.items()}

    stem, _, suffix = path.name.rpartition("_")
    paths = {}
    for variant in sorted(path.parent.glob(f"{stem}_desc-*_{suffix}")):
        label = variant.name[len(stem) + len("_desc-") :].split("_")[0]
        name = _read_sidecar(variant).get(SIDECAR_KEY, {}).get("Condition", label)
        paths[name] = variant
    return paths


def condition_variant(path: str | PathLike, condition: str) -> Path:
    """Return the file of a condition for ``path``, which ends with ``desc-``."""
    path = _file_path(path)
    stem, _, tail = path.name.rpartition("_")
    return path.with_name(f"{stem}{condition_label(condition)}_{tail}")


def _result_files(path: Path, target: Path) -> dict[Path, Path] | None:
    """Map the files of the result saved at ``path`` to their names at ``target``.

    These are its artifacts and the further files of split FIF data, e.g.
    ``<name>_raw-1.fif``. Returns None if a file is missing or named otherwise.
    """
    fields = _read_sidecar(path).get(SIDECAR_KEY, {})
    files = _saved_artifacts(path, fields)
    if not all(file.is_file() for file in files):
        return None
    stem, extension = path.name.split(".")[0], "".join(path.suffixes)
    files += [
        file
        for file in path.parent.glob(f"{stem}-*{extension}")
        if file.name[len(stem) + 1 : len(file.name) - len(extension)].isdigit()
    ]
    prefix, new_prefix = path.name.rpartition("_")[0], target.name.rpartition("_")[0]
    if not all(file.name.startswith(f"{prefix}_") for file in files):
        return None
    return {
        file: target.with_name(new_prefix + file.name[len(prefix) :]) for file in files
    }


def legacy_moves(
    legacy: str | PathLike, path: str | PathLike, node: str, per_condition=False
) -> list[tuple[Path, Path]] | None:
    """Plan renaming a result of ``node`` saved under its name before ``desc-``.

    Before node outputs were told apart by ``desc-<node>``, they were saved
    without it, e.g. as ``sub-01_task-rest_raw.fif``. Such a result is renamed
    only if its sidecars name ``node`` as the function, all its files exist and
    the new names are free. Results per condition need their manifest.
    Returns the old and new path of each saved file, or None.
    """
    legacy, path = _file_path(legacy), _file_path(path)
    if legacy == path or path.exists() or sidecar_path(path).exists():
        return None
    try:
        if per_condition:
            manifest = _read_sidecar(legacy).get(SIDECAR_KEY, {}).get("Conditions")
            if not isinstance(manifest, dict) or not manifest:
                return None
            results = [
                (file, condition_variant(path, name))
                for name, file in condition_paths(legacy).items()
            ]
        else:
            results = [(legacy, path)]
        targets = []
        for file, target in results:
            files = _result_files(file, target)
            function = _read_sidecar(file).get(SIDECAR_KEY, {}).get("Function")
            if function != node or files is None:
                return None
            targets += [*files.values(), sidecar_path(target)]
    except (OSError, ValueError, TypeError):
        return None
    if any(target.exists() for target in targets):
        return None
    return results


def adopt_legacy_result(
    legacy: str | PathLike, path: str | PathLike, node: str, per_condition=False
) -> bool:
    """Rename a result of ``node`` saved before ``desc-<node>`` to ``path``.

    See :func:`legacy_moves`. Returns whether the result was renamed.
    """
    results = legacy_moves(legacy, path, node, per_condition)
    if results is None:
        return False
    legacy, path = _file_path(legacy), _file_path(path)
    for file, target in results:
        sidecar = _read_sidecar(file)
        prefix = file.name.rpartition("_")[0]
        new_prefix = target.name.rpartition("_")[0]
        artifacts = sidecar.get(SIDECAR_KEY, {}).get("Artifacts")
        if artifacts is not None:
            sidecar[SIDECAR_KEY]["Artifacts"] = [
                new_prefix + name[len(prefix) :] for name in artifacts
            ]
        for old, new in _result_files(file, target).items():
            old.rename(new)
        _write_json(sidecar_path(target), sidecar)
        sidecar_path(file).unlink()
    if per_condition:
        manifest = _read_sidecar(legacy)
        manifest[SIDECAR_KEY]["Conditions"] = {
            name: target.name
            for name, (_, target) in zip(
                manifest[SIDECAR_KEY]["Conditions"], results, strict=True
            )
        }
        _write_json(sidecar_path(path), manifest)
        sidecar_path(legacy).unlink()
    logger.info(
        "Renamed the saved result %s of %s to %s.", legacy.name, node, path.name
    )
    return True


def _write_json(path: Path, fields: dict) -> None:
    path.write_text(
        json.dumps(fields, indent=1, cls=TypedJSONEncoder), encoding="utf-8"
    )


def needs_saving(
    path: str | PathLike,
    data_fingerprint: str,
    force: bool,
    artifacts: list[str | PathLike] | None = None,
) -> bool:
    """Whether data has to be (over)written to a file.

    This is the case if ``force`` is set, the file does not exist yet, or it was
    produced with other parameters or inputs.
    """
    paths = artifacts or [_file_path(path)]
    if force or not all(_file_path(artifact).exists() for artifact in paths):
        return True
    return _sidecar_fingerprint(path) != data_fingerprint


def _dataset_link(deriv_root: Path, bids_root: Path) -> str:
    """Return the location of the raw dataset as seen from the derivatives."""
    try:
        return Path(os.path.relpath(bids_root, deriv_root)).as_posix()
    except ValueError:
        # Different drives on Windows
        return Path(bids_root).resolve().as_uri()


def write_dataset_description(
    deriv_root: str | PathLike, bids_root: str | PathLike
) -> None:
    """Describe a derivatives folder as BIDS derivative dataset, if not done yet."""
    path = Path(deriv_root) / "dataset_description.json"
    if path.exists():
        return
    raw_description = Path(bids_root) / "dataset_description.json"
    dataset_name = None
    if raw_description.is_file():
        dataset_name = json.loads(raw_description.read_text("utf-8")).get("Name")
    try:
        mne_nodes_version = version("mne-nodes")
    except PackageNotFoundError:
        mne_nodes_version = "unknown"
    raw_link = _dataset_link(Path(deriv_root), Path(bids_root))
    description = {
        "Name": f"{dataset_name or 'BIDS'} derivatives (mne-nodes)",
        "BIDSVersion": BIDS_VERSION,
        "DatasetType": "derivative",
        "GeneratedBy": [
            {
                "Name": "mne-nodes",
                "Version": mne_nodes_version,
                "CodeURL": "https://github.com/marsipu/mne-nodes",
            }
        ],
        "SourceDatasets": [{"URL": raw_link}],
        "DatasetLinks": {RAW_DATASET: raw_link},
    }
    path.write_text(json.dumps(description, indent=1), encoding="utf-8")


class Provenance(dict):
    """Fingerprints and source files of the data of one pipeline item.

    Maps variable names of a generated script to ``(fingerprint, sources)``.
    Data that was neither loaded nor computed, e.g. the recording, is identified
    by the item and comes from the item's own files.
    """

    def __init__(self, item, sources, bids_root, deriv_root):
        super().__init__()
        self.item = item
        # Recordings without a root are located in the raw dataset.
        self.sources = [Path(bids_root or "") / _file_path(src) for src in sources]
        roots = {"": deriv_root, RAW_DATASET: bids_root}
        self.roots = {name: Path(root) for name, root in roots.items() if root}
        self.histories: dict[str, list[dict]] = {}
        self.unverified_sources: dict[str, list[str]] = {}

    def _get(self, name):
        return self.get(name, (self.item, self.sources))

    def add(self, name, sources=()):
        """Record data, which is identified by the item, e.g. a subject."""
        self[name] = (self.item, [_file_path(source) for source in sources])

    def alias(self, name, source):
        """Retain a producer's provenance independently of reused script variables."""
        self[name] = self._get(source)
        self.histories[name] = self.histories.get(source, [])
        self.unverified_sources[name] = self.unverified_sources.get(source, [])

    def load(self, name, paths, function_name=None, parameters=None):
        """Record data loaded from one derivative file or a list of them."""
        paths = paths if isinstance(paths, list) else [paths]
        files = []
        for path in paths:
            # Data saved per condition
            files += [*condition_paths(path).values()] or [_file_path(path)]
        prints = [read_fingerprint(path) for path in files]
        history = []
        unverified = []
        for path in files:
            fields = _read_sidecar(path).get(SIDECAR_KEY, {})
            saved = _processing_history(fields)
            if saved:
                history.extend(saved)
            else:
                unverified.append(str(path))
            unverified.extend(fields.get("UnverifiedSources", []))
        self.histories[name] = _unique_history(history)
        self.unverified_sources[name] = list(dict.fromkeys(unverified))
        data_fingerprint = prints[0] if len(prints) == 1 else prints
        if function_name is not None:
            data_fingerprint = fingerprint(
                function_name, parameters or {}, [data_fingerprint]
            )
        self[name] = (data_fingerprint, files)

    def combine(self, name, members: list["Provenance"]):
        """Record data that each of several items loaded under the same name."""
        known = [member._get(name) for member in members]
        sources = list(dict.fromkeys(path for _, paths in known for path in paths))
        self[name] = ([data_fingerprint for data_fingerprint, _ in known], sources)
        self.histories[name] = _unique_history(
            [entry for member in members for entry in member.histories.get(name, [])]
        )
        self.unverified_sources[name] = list(
            dict.fromkeys(
                path
                for member in members
                for path in member.unverified_sources.get(name, [])
            )
        )

    def combine_datasets(self, name, members: list[tuple["Provenance", str, str]]):
        """Record data that items of several datasets have.

        ``members`` are their provenance, the name of the data there and the key of
        the dataset, which tells apart recordings with the same name.
        """
        parts = [Provenance(member.item, [], None, None) for member, *_ in members]
        for part, (member, source, key) in zip(parts, members, strict=True):
            prefix = f"{key}/" if key else ""
            part[name] = member._get(source)
            part.histories[name] = [
                {**entry, "Item": prefix + entry["Item"]}
                for entry in member.histories.get(source, [])
            ]
            part.unverified_sources[name] = member.unverified_sources.get(source, [])
        self.combine(name, parts)

    def compute(self, outputs, function_name, parameters, inputs, *, context=None):
        """Record the outputs of a function called with the named inputs."""
        known = [self._get(name) for name in inputs]
        data_fingerprint = fingerprint(function_name, parameters, [k[0] for k in known])
        sources = list(dict.fromkeys(path for _, paths in known for path in paths))
        self.update(dict.fromkeys(outputs, (data_fingerprint, sources)))
        history = [entry for name in inputs for entry in self.histories.get(name, [])]
        history.append(
            {
                "Item": self.item,
                "Node": function_name,
                "Context": _plain(context)
                if context is not None
                else {"Parameters": _plain(parameters)},
            }
        )
        history = _unique_history(history)
        unverified = list(
            dict.fromkeys(
                path
                for name in inputs
                for path in self.unverified_sources.get(name, [])
            )
        )
        for output in outputs:
            self.histories[output] = history
            self.unverified_sources[output] = unverified

    @staticmethod
    def artifact_paths(data, path, function_name, parameters):
        """Return the files written by an I/O function for this data."""
        path = _file_path(path)
        if not (
            function_name.endswith("SourceEstimate.save")
            and hasattr(data, "lh_data")
            and hasattr(data, "rh_data")
        ):
            return [path]
        # Since mne 1.14, "auto" infers the format and strips its extension
        default = inspect.signature(data.save).parameters["ftype"].default
        ftype = parameters.get("ftype", default)
        if ftype == "auto":
            ftype = {".h5": "h5", ".w": "w"}.get(path.suffix, "stc")
        if ftype not in ("stc", "w"):
            return [path]
        stem = path.name
        if default == "auto":
            for tag in (f"-lh.{ftype}", f"-rh.{ftype}", f".{ftype}"):
                if stem.endswith(tag):
                    stem = stem[: -len(tag)]
                    break
        return [
            path.with_name(f"{stem}-lh.{ftype}"),
            path.with_name(f"{stem}-rh.{ftype}"),
        ]

    def needs_saving(self, name, path, force, configuration=None, artifacts=None):
        """Whether the data of ``name`` has to be (over)written to ``path``."""
        if force:
            return True
        data_fingerprint = self._get(name)[0]
        if configuration is not None:
            data_fingerprint = fingerprint(
                "write", _plain(configuration), [data_fingerprint]
            )
        fields = _read_sidecar(path).get(SIDECAR_KEY, {})
        if artifacts is not None and _saved_artifacts(_file_path(path), fields) != [
            _file_path(artifact) for artifact in artifacts
        ]:
            return True
        saved_history = {
            "ProcessingHistory": fields.get("ProcessingHistory", []),
            "UnverifiedSources": fields.get("UnverifiedSources", []),
        }
        return needs_saving(
            path, data_fingerprint, force, artifacts=artifacts
        ) or fingerprint("history", saved_history, []) != self._history_fingerprint(
            name
        )

    def save(
        self,
        name,
        path,
        data,
        writer_name,
        write_kwargs,
        write,
        node,
        parameters,
        *,
        force=False,
        condition=None,
        route=None,
    ):
        """Save a result and its provenance only when its output needs updating."""
        from mne_nodes.backend import process_log

        configuration = (writer_name, write_kwargs)
        artifacts = self.artifact_paths(data, path, writer_name, write_kwargs)
        if self.needs_saving(name, path, force, configuration, artifacts):
            process_log.save(name.rpartition(":")[2], path)
            write()
            self.write_sidecar(
                name,
                path,
                node,
                parameters(),
                condition=condition,
                route=route,
                configuration=configuration,
                artifacts=artifacts,
            )
        else:
            process_log.save_skipped(name.rpartition(":")[2], path)

    def _history_fingerprint(self, name: str) -> str:
        return fingerprint(
            "history",
            {
                "ProcessingHistory": self.histories.get(name, []),
                "UnverifiedSources": self.unverified_sources.get(name, []),
            },
            [],
        )

    def write_condition_manifest(self, path, condition_paths):
        """Record the condition files that belong to the current saved result."""
        self._write_manifest(path, "Conditions", condition_paths)

    def write_route_manifest(self, path, route_paths):
        """Record the files per route, and condition, of the current saved result.

        ``route_paths`` maps each route to its file, or to a dict of the files
        of its conditions.
        """
        self._write_manifest(path, "Routes", route_paths)

    @staticmethod
    def _write_manifest(path, key, variants):
        path = _file_path(path)
        sidecar = _read_sidecar(path)
        fields = sidecar.setdefault(SIDECAR_KEY, {})
        if not isinstance(fields, dict):
            raise TypeError(f"Invalid {SIDECAR_KEY} fields in {sidecar_path(path)}.")

        def relative(variant):
            if isinstance(variant, dict):
                return {name: relative(value) for name, value in variant.items()}
            variant = _file_path(variant)
            try:
                return variant.relative_to(path.parent).as_posix()
            except ValueError:
                return variant.as_posix()

        # A result is saved either per route or per condition.
        for other in ("Conditions", "Routes"):
            fields.pop(other, None)
        fields[key] = relative(variants)
        manifest_path = sidecar_path(path)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(sidecar, indent=1, cls=TypedJSONEncoder), encoding="utf-8"
        )

    def bids_uri(self, path) -> str | None:
        """Return the BIDS URI of a file, if it is in the raw or derivative data."""
        path = _file_path(path).resolve()
        # The derivatives are usually inside the raw dataset, so check them first.
        for dataset, root in self.roots.items():
            root = root.resolve()
            if path.is_relative_to(root):
                return f"bids:{dataset}:{path.relative_to(root).as_posix()}"
        return None

    def write_sidecar(
        self,
        name,
        path,
        function_name,
        parameters,
        condition=None,
        configuration=None,
        artifacts=None,
        route=None,
    ):
        """Write the BIDS sidecar of the data of ``name`` saved to ``path``.

        Fields of an existing sidecar, e.g. added by other tools, are kept.
        Data saved per route or condition records the route and condition name.
        """
        data_fingerprint, sources = self._get(name)
        if configuration is not None:
            data_fingerprint = fingerprint(
                "write", _plain(configuration), [data_fingerprint]
            )
        uris = [self.bids_uri(source) for source in sources]
        description = f"{name} computed with {function_name} by mne-nodes"
        fields = {
            "Function": function_name,
            "Parameters": _plain(parameters),
            "Fingerprint": data_fingerprint,
            "ProcessingHistory": self.histories.get(name, []),
            "UnverifiedSources": self.unverified_sources.get(name, []),
        }
        if configuration is not None:
            fields["IO"] = _plain(configuration)
        if artifacts is not None:
            fields["Artifacts"] = [
                Path(
                    os.path.relpath(_file_path(artifact), _file_path(path).parent)
                ).as_posix()
                for artifact in artifacts
            ]
        if route is not None:
            description += f" along the route {route}"
            fields["Route"] = route
        if condition is not None:
            description += f" for the condition {condition}"
            fields["Condition"] = condition
        sidecar = _read_sidecar(path)
        sidecar.update(
            {
                "Description": description,
                "Sources": [uri for uri in uris if uri is not None],
                SIDECAR_KEY: fields,
            }
        )
        sidecar_path(path).write_text(
            json.dumps(sidecar, indent=1, cls=TypedJSONEncoder), encoding="utf-8"
        )
        if len(self.roots) == 2:
            write_dataset_description(self.roots[""], self.roots[RAW_DATASET])
