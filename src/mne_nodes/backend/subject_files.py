"""Record which settings the files of a FreeSurfer subject were made with.

Nodes such as ``make_watershed_bem`` or ``recon-all`` have no data mne-nodes could
save, but write files into the folder of the subject. A record in this folder tells
whether these files are up to date, so the node only runs again if something changed.
"""

import json
import uuid
from pathlib import Path
from typing import Any

from mne_nodes.backend.function_meta import is_subjects_dir
from mne_nodes.backend.provenance import fingerprint
from mne_nodes.logger import logger

RECORD_FOLDER = "mne-nodes"


def _file_states(folder: Path) -> dict[Path, tuple[int, int]]:
    """Return the modification time and size of all files of a subject."""
    states = {}
    for path in folder.rglob("*"):
        # Not e.g. links of Linux, which Windows can't read
        if path.is_file() and path.parent != folder / RECORD_FOLDER:
            stat = path.stat()
            states[path] = (stat.st_mtime_ns, stat.st_size)
    return states


def _read_record(folder: Path, node: str) -> dict:
    path = folder / RECORD_FOLDER / f"{node}.json"
    if not path.is_file():
        return {}
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logger.warning(f"The record {path} could not be read: {error}")
        return {}
    return record if isinstance(record, dict) else {}


def file_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Return the parameters that change the files a node writes for a subject."""
    return {
        name: value
        for name, value in parameters.items()
        if name != "overwrite" and not is_subjects_dir(name)
    }


def expected_up_to_date(folder: Path, node: str, parameters: dict[str, Any]) -> bool:
    """Whether a node is probably skipped, without knowing its inputs yet."""
    record = _read_record(folder, node)
    return bool(record.get("Complete")) and record.get("Parameters") == fingerprint(
        node, file_parameters(parameters), []
    )


class SubjectFiles:
    """The files a node writes into the folder of a FreeSurfer subject.

    Parameters
    ----------
    folder : Path
        The folder of the subject.
    node : str
        The name of the node.
    parameters : dict
        The parameters of the node.
    settings : dict
        What else the files depend on, e.g. the inputs of the node.
    upstream : list of str
        The nodes before it. If one of them wrote files of the subject again, the
        files of this node are outdated, too.
    """

    def __init__(
        self,
        folder: Path,
        node: str,
        parameters: dict[str, Any],
        settings: dict[str, Any],
        upstream: list[str],
    ):
        self.folder = folder
        self.node = node
        runs = {name: _read_record(folder, name).get("Run") for name in upstream}
        self._parameters = fingerprint(node, file_parameters(parameters), [])
        self.fingerprint = fingerprint(
            node, {**settings, "Runs": runs}, [self._parameters]
        )
        self._record = _read_record(folder, node)
        self._before: dict[Path, tuple[int, int]] = {}

    @property
    def recorded(self) -> bool:
        """Whether an earlier run of the node wrote files of the subject."""
        return bool(self._record)

    def up_to_date(self) -> bool:
        """Whether all files exist and were made with the current settings."""
        return (
            bool(self._record.get("Complete"))
            and self._record.get("Fingerprint") == self.fingerprint
            and all((self.folder / name).is_file() for name in self._record["Files"])
        )

    def start(self) -> None:
        """Prepare a run, whose files are not up to date until it finishes."""
        if self._record:
            self._write({**self._record, "Complete": False})
        self._before = _file_states(self.folder)

    def finish(self, complete: bool) -> None:
        """Record the files changed since the start.

        Nothing is recorded if there are none, e.g. for a node showing the subject
        or one that refused to replace files of others.
        """
        files = [
            path.relative_to(self.folder).as_posix()
            for path, state in _file_states(self.folder).items()
            if self._before.get(path) != state
        ]
        if files:
            self._write(
                {
                    "Node": self.node,
                    "Fingerprint": self.fingerprint,
                    "Parameters": self._parameters,
                    "Run": uuid.uuid4().hex,
                    "Complete": complete,
                    "Files": sorted(files),
                }
            )

    def _write(self, record: dict) -> None:
        self._record = record
        path = self.folder / RECORD_FOLDER / f"{self.node}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(record, indent=1), encoding="utf-8")
