"""Record how saved derivatives were produced, following BIDS derivatives.

Generated pipeline scripts compute a fingerprint for every node result from the
node's function, its parameters and the fingerprints of its inputs. A saved file
gets a BIDS JSON sidecar with its sources and that fingerprint, so a later run
only overwrites the file if anything that produced it changed. The derivatives
folder is described as a BIDS derivative dataset.
"""

import hashlib
import json
import os
from dataclasses import asdict, is_dataclass
from importlib.metadata import PackageNotFoundError, version
from os import PathLike
from pathlib import Path
from typing import Any

from mne_bids.config import BIDS_VERSION

from mne_nodes.backend.io import TypedJSONEncoder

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
    return json.loads(sidecar.read_text(encoding="utf-8"))


def _sidecar_fingerprint(path: str | PathLike) -> str | None:
    return _read_sidecar(path).get(SIDECAR_KEY, {}).get("Fingerprint")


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


def condition_paths(path: str | PathLike) -> dict[str, Path]:
    """Return the files saved per condition instead of ``path`` by name.

    They have the entity ``desc-<condition>`` before the suffix, and their
    sidecars record the condition name.
    """
    path = _file_path(path)
    conditions = _read_sidecar(path).get(SIDECAR_KEY, {}).get("Conditions")
    if conditions is not None:
        if not isinstance(conditions, dict):
            raise TypeError(f"Invalid condition manifest in {sidecar_path(path)}.")
        paths = {}
        for name, value in conditions.items():
            condition_path = Path(value)
            if not condition_path.is_absolute():
                condition_path = path.parent / condition_path
            paths[name] = condition_path
        return paths

    stem, _, suffix = path.name.rpartition("_")
    paths = {}
    for variant in sorted(path.parent.glob(f"{stem}_desc-*_{suffix}")):
        label = variant.name[len(stem) + len("_desc-") :].split("_")[0]
        name = _read_sidecar(variant).get(SIDECAR_KEY, {}).get("Condition", label)
        paths[name] = variant
    return paths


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

    def _get(self, name):
        return self.get(name, (self.item, self.sources))

    def add(self, name, sources=()):
        """Record data, which is identified by the item, e.g. a subject."""
        self[name] = (self.item, [_file_path(source) for source in sources])

    def load(self, name, paths, function_name=None, parameters=None):
        """Record data loaded from one derivative file or a list of them."""
        paths = paths if isinstance(paths, list) else [paths]
        files = []
        for path in paths:
            # Data saved per condition
            files += [*condition_paths(path).values()] or [_file_path(path)]
        prints = [read_fingerprint(path) for path in files]
        data_fingerprint = prints[0] if len(prints) == 1 else prints
        if function_name is not None:
            data_fingerprint = fingerprint(
                function_name, parameters or {}, [data_fingerprint]
            )
        self[name] = (data_fingerprint, files)

    def compute(self, outputs, function_name, parameters, inputs):
        """Record the outputs of a function called with the named inputs."""
        known = [self._get(name) for name in inputs]
        data_fingerprint = fingerprint(function_name, parameters, [k[0] for k in known])
        sources = list(dict.fromkeys(path for _, paths in known for path in paths))
        self.update(dict.fromkeys(outputs, (data_fingerprint, sources)))

    @staticmethod
    def artifact_paths(data, path, function_name, parameters):
        """Return the files written by an I/O function for this data."""
        path = _file_path(path)
        if (
            function_name.endswith("SourceEstimate.save")
            and parameters.get("ftype", "stc") in ("stc", "w")
            and hasattr(data, "lh_data")
            and hasattr(data, "rh_data")
        ):
            extension = parameters.get("ftype", "stc")
            return [
                path.with_name(f"{path.name}-lh.{extension}"),
                path.with_name(f"{path.name}-rh.{extension}"),
            ]
        return [path]

    def needs_saving(self, name, path, force, configuration=None, artifacts=None):
        """Whether the data of ``name`` has to be (over)written to ``path``."""
        data_fingerprint = self._get(name)[0]
        if configuration is not None:
            data_fingerprint = fingerprint(
                "write", _plain(configuration), [data_fingerprint]
            )
        return needs_saving(path, data_fingerprint, force, artifacts=artifacts)

    def write_condition_manifest(self, path, condition_paths):
        """Record the condition files that belong to the current saved result."""
        path = _file_path(path)
        sidecar = _read_sidecar(path)
        fields = sidecar.setdefault(SIDECAR_KEY, {})
        if not isinstance(fields, dict):
            raise TypeError(f"Invalid {SIDECAR_KEY} fields in {sidecar_path(path)}.")
        conditions = {}
        for name, condition_path in condition_paths.items():
            condition_path = _file_path(condition_path)
            try:
                conditions[name] = condition_path.relative_to(path.parent).as_posix()
            except ValueError:
                conditions[name] = condition_path.as_posix()
        fields["Conditions"] = conditions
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
        self, name, path, function_name, parameters, condition=None, configuration=None
    ):
        """Write the BIDS sidecar of the data of ``name`` saved to ``path``.

        Fields of an existing sidecar, e.g. added by other tools, are kept.
        Data saved per condition records the condition name.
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
        }
        if configuration is not None:
            fields["IO"] = _plain(configuration)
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
