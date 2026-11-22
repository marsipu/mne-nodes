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


def fingerprint(function_name: str, parameters: dict[str, Any], inputs: list) -> str:
    """Return a fingerprint of a function call and the data passed to it."""
    call = {"function": function_name, "parameters": parameters, "inputs": inputs}
    text = json.dumps(call, sort_keys=True, cls=TypedJSONEncoder)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _file_path(path: str | PathLike) -> Path:
    # BIDSPath objects are converted to their file path.
    return Path(getattr(path, "fpath", path))


def sidecar_path(path: str | PathLike) -> Path:
    """Return the path of the JSON sidecar of a saved file."""
    path = _file_path(path)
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


def needs_saving(path: str | PathLike, data_fingerprint: str, force: bool) -> bool:
    """Whether data has to be (over)written to a file.

    This is the case if ``force`` is set, the file does not exist yet, or it was
    produced with other parameters or inputs.
    """
    if force or not _file_path(path).exists():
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

    def load(self, name, paths):
        """Record data loaded from one derivative file or a list of them."""
        if isinstance(paths, list):
            prints = [read_fingerprint(path) for path in paths]
            self[name] = (prints, [_file_path(path) for path in paths])
        else:
            self[name] = (read_fingerprint(paths), [_file_path(paths)])

    def compute(self, outputs, function_name, parameters, inputs):
        """Record the outputs of a function called with the named inputs."""
        known = [self._get(name) for name in inputs]
        data_fingerprint = fingerprint(function_name, parameters, [k[0] for k in known])
        sources = list(dict.fromkeys(path for _, paths in known for path in paths))
        self.update(dict.fromkeys(outputs, (data_fingerprint, sources)))

    def needs_saving(self, name, path, force):
        """Whether the data of ``name`` has to be (over)written to ``path``."""
        return needs_saving(path, self._get(name)[0], force)

    def bids_uri(self, path) -> str | None:
        """Return the BIDS URI of a file, if it is in the raw or derivative data."""
        path = _file_path(path).resolve()
        # The derivatives are usually inside the raw dataset, so check them first.
        for dataset, root in self.roots.items():
            root = root.resolve()
            if path.is_relative_to(root):
                return f"bids:{dataset}:{path.relative_to(root).as_posix()}"
        return None

    def write_sidecar(self, name, path, function_name, parameters):
        """Write the BIDS sidecar of the data of ``name`` saved to ``path``.

        Fields of an existing sidecar, e.g. added by other tools, are kept.
        """
        data_fingerprint, sources = self._get(name)
        uris = [self.bids_uri(source) for source in sources]
        sidecar = _read_sidecar(path)
        sidecar.update(
            {
                "Description": f"{name} computed with {function_name} by mne-nodes",
                "Sources": [uri for uri in uris if uri is not None],
                SIDECAR_KEY: {
                    "Function": function_name,
                    "Parameters": parameters,
                    "Fingerprint": data_fingerprint,
                },
            }
        )
        sidecar_path(path).write_text(
            json.dumps(sidecar, indent=1, cls=TypedJSONEncoder), encoding="utf-8"
        )
        if len(self.roots) == 2:
            write_dataset_description(self.roots[""], self.roots[RAW_DATASET])
