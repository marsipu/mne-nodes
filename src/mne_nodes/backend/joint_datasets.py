"""The data of several datasets together, for nodes using it at once.

A :class:`JointController` is the controller seen from such nodes. Their items are
made of those of the datasets:

* Selected groups with the same name in several datasets are one group. The groups
  of a participant are only one if the datasets have the same participants.
* Recordings and participants need datasets with the same participants. Recordings
  are paired if they fit to each other only, see ``JointController.pairs``.

Their results are saved in a folder of their own. The pipeline file stores in
``"joint"`` which nodes these are, with the conditions selected for them::

    {
        "key": "joint-1a2b3c4d",
        "nodes": ["grand_average"],
        "same_participants": False,
        "condition_choices": {"<node>": {"<parameter>": ["left"]}},
    }

The folder is a device setting, stored by the key like those of further datasets.
"""

import re
from pathlib import Path
from typing import Any

from mne_bids import BIDSPath

from mne_nodes.backend.controller import Controller
from mne_nodes.backend.dataset_controller import DatasetController
from mne_nodes.backend.provenance import Provenance
from mne_nodes.backend.run_levels import ALL, FILE, GROUP, SUBJECT, by_participant

# The selection type of the items of all datasets
ALL_DATASETS = "all datasets"
# Entities that have to fit best to pair recordings of a participant
_PAIR_ENTITIES = ("task", "session", "run", "acquisition", "processing", "recording")

# The recordings of an item by the key of the dataset, "" for the first one, with the
# name of the item in the dataset
Members = dict[str, tuple[str, list[BIDSPath]]]


def dataset_labels(controllers: list[Controller]) -> dict[str, str]:
    """Return a unique name of each dataset by its key, ``""`` for the first one."""
    labels: dict[str, str] = {}
    for number, ct in enumerate(controllers, 1):
        name = ct.get("bids_dataset_name") or ct.dataset_key or "Dataset"
        if name in labels.values():
            name = f"{name} {number}"
        labels[ct.dataset_key or ""] = name
    return labels


class JointController(DatasetController):
    """The controller of a pipeline for nodes using several datasets together.

    Parameters
    ----------
    main : Controller
        The controller of the pipeline.
    datasets : list of Controller
        The controllers of the datasets.
    """

    def __init__(self, main: Controller, datasets: list[Controller]) -> None:
        super().__init__(main, main.joint_settings()["key"])
        self.datasets = {ct.dataset_key or "": ct for ct in datasets}
        self.labels = dataset_labels(datasets)

    def analysis_copy(self) -> "JointController":
        """Snapshot backend state for workers without config reloads or writes."""
        copies = [ct.analysis_copy() for ct in self.datasets.values()]
        return JointController(self.main.analysis_copy(), copies)

    @property
    def same_participants(self) -> bool:
        """Whether a participant has the same label in all datasets."""
        return bool(self.main.joint_settings().get("same_participants"))

    # Folders ##########################################################################
    @property
    def bids_root(self) -> None:
        """There is none, as each recording has that of its dataset."""
        return

    @property
    def deriv_root(self) -> Path | None:
        """The folder of the results, None if it wasn't chosen on this device."""
        return self._setting_folder("deriv_root")

    @deriv_root.setter
    def deriv_root(self, value: str | Path) -> None:
        root = self._validate_existing_dir(value, key="deriv_root")
        self.settings.set("deriv_root", root)

    def root_problem(self, folder: Path) -> str | None:
        """Return why results can't be saved in a folder, None if they can."""
        folder = folder.resolve()
        for key, ct in self.datasets.items():
            used = (
                ct.bids_root,
                ct.deriv_root or ct.bids_root / "derivatives" / "mne-nodes",
            )
            if any(folder == root.resolve() for root in used):
                return f"{folder} is already used for the dataset {self.labels[key]}."
        return None if self._writable(folder) else f"mne-nodes can't write to {folder}."

    # Settings #########################################################################
    def dataset_profile(self) -> dict[str, Any]:
        """Return the settings of the nodes, which are stored in the pipeline file."""
        return self.main.joint_settings()

    def _save_profile(self) -> None:
        self._profile_dirty = False

    def get(self, key: str, default: Any = None) -> Any:
        """Return a setting of the pipeline."""
        if key == "bids_dataset_name":
            return "All datasets"
        if key == "selected_inputs":
            return {}
        if key == "conditions":
            # Sets of the same name in several datasets are listed once.
            sets = [s for ct in self.datasets.values() for s in ct.get("conditions")]
            return list({s.get("name"): s for s in reversed(sets)}.values())[::-1]
        return self.main.get(key, default)

    # Recordings #######################################################################
    def dataset_of(self, recording: BIDSPath) -> str:
        """Return the key of the dataset with a recording."""
        root = Path(recording.root).resolve()
        for key, ct in self.datasets.items():
            if ct.bids_root.resolve() == root:
                return key
        raise ValueError(f"{recording.fpath} is in none of the datasets.")

    def recording_path(self, recording: BIDSPath) -> BIDSPath:
        return recording.copy()

    def recording_name(self, recording: BIDSPath) -> str:
        key = self.dataset_of(recording)
        return f"{key}/{recording.basename}" if key else recording.basename

    def processing_context(self, name, node_info, recordings, anatomy=None) -> dict:
        """Describe how a node processes the data, naming equal sources only once."""
        inputs, ports = {}, {}
        for port, sources in node_info["inputs"].items():
            pairs = dict.fromkeys(
                zip(sources, node_info["input_ports"][port], strict=True)
            )
            inputs[port] = [source for source, _ in pairs]
            ports[port] = [source_port for _, source_port in pairs]
        node_info = {**node_info, "inputs": inputs, "input_ports": ports}
        return super().processing_context(name, node_info, recordings, anatomy)

    def condition_sets_of(self, recording: BIDSPath):
        return self.datasets[self.dataset_of(recording)].condition_sets()

    def conditions(self, recording: BIDSPath):
        return self.datasets[self.dataset_of(recording)].conditions(recording)

    def _recording_anatomy(self, port: str, recording: BIDSPath, cache: dict):
        key = self.dataset_of(recording)
        ct = self.datasets[key]
        return ct._recording_anatomy(port, recording, cache.setdefault(key, {}))

    def provenance(self, item: str, sources: list) -> Provenance:
        return Provenance(item, sources, None, self.deriv_root)

    # Items ############################################################################
    @property
    def _prefixes(self) -> dict[str, str]:
        """Return the start of the labels of participants by dataset.

        None starts with another one, or ``Study`` + ``21`` and ``Study2`` + ``1``
        would be the same person.
        """
        prefixes = {
            key: re.sub(r"[^A-Za-z0-9]", "", label)
            for key, label in self.labels.items()
        }
        if any(
            other.startswith(prefix)
            for key, prefix in prefixes.items()
            for other_key, other in prefixes.items()
            if key != other_key
        ):
            return {
                key: f"{number:02}{prefix}"
                for number, (key, prefix) in enumerate(prefixes.items(), 1)
            }
        return prefixes

    def _participant(self, key: str, name: str) -> str:
        """Return the name of a participant or their group for all datasets."""
        if self.same_participants:
            return name
        return f"{self._prefixes[key]}-{name}"

    def subject_of(self, recording: BIDSPath) -> str:
        """Return a label of the participant, which is unique for all datasets."""
        name = self._participant(self.dataset_of(recording), recording.subject)
        return name.replace("-", "")

    def _merged(self, groups_of) -> dict[str, Members]:
        merged: dict[str, Members] = {}
        for key, ct in self.datasets.items():
            for joint_name, name, paths in groups_of(key, ct):
                rooted = [path.copy().update(root=ct.bids_root) for path in paths]
                if rooted:
                    merged.setdefault(joint_name, {})[key] = (name, rooted)
        return merged

    def groups(self) -> dict[str, Members]:
        """Return the selected groups, joined by their name."""

        def groups_of(key, ct):
            for scope, names in ct.get("selected_inputs").items():
                if not names or scope not in ct.scopes:
                    continue
                available = ct.get_group_by(scope)
                for name in names:
                    joint = self._participant(key, name) if scope == SUBJECT else name
                    yield joint, name, available.get(name, [])

        return self._merged(groups_of)

    def participants(self) -> dict[str, Members]:
        """Return the participants with their selected recordings.

        Only these are processed for each dataset.
        """

        def groups_of(key, ct):
            for name, paths in by_participant(ct.selected_recordings()).items():
                yield self._participant(key, name), name, paths

        return self._merged(groups_of)

    def pairs(self) -> dict[str, Members]:
        """Return the selected recordings which belong together in all datasets.

        These are of the same participant. Of several ones, the recording with the
        same task, session, run etc. is chosen. Recordings that fit to several ones
        equally well, or to none in a dataset, are left out.
        """
        if not self.same_participants or len(self.datasets) < 2:
            return {}
        first, *others = self.datasets
        found = {
            key: by_participant(ct.selected_recordings())
            for key, ct in self.datasets.items()
        }

        def match(recording, candidates):
            for entity in _PAIR_ENTITIES:
                value = getattr(recording, entity)
                candidates = [
                    c for c in candidates if getattr(c, entity) == value
                ] or candidates
            return candidates[0] if len(candidates) == 1 else None

        pairs = {}
        for subject, recordings in found[first].items():
            for recording in recordings:
                members = {first: (recording.basename, [recording])}
                for key in others:
                    partner = match(recording, found[key].get(subject, []))
                    # It must not fit better to another one.
                    if partner is None or match(partner, recordings) is not recording:
                        break
                    members[key] = (partner.basename, [partner])
                else:
                    pairs[recording.basename] = members
        return pairs

    def items(self, level: str) -> dict[str, Members]:
        """Return what nodes of a level run for."""
        if level == FILE:
            return self.pairs()
        if level == SUBJECT:
            return self.participants()
        groups = self.groups()
        if level == GROUP or not groups:
            return groups
        members = {}
        for key in self.datasets:
            paths = [
                p for group in groups.values() if key in group for p in group[key][1]
            ]
            if paths:
                members[key] = (ALL, list({p.basename: p for p in paths}.values()))
        return {ALL: members}

    def execution_items(self, level: str) -> dict[str, list[str]]:
        """Return the names of the items of a level by selection type."""
        names = list(self.items(level))
        return {ALL_DATASETS: names} if names else {}

    def selected_recordings(self) -> list[BIDSPath]:
        return [
            path for ct in self.datasets.values() for path in ct.selected_recordings()
        ]

    def selected_groups(self) -> dict[str, list[BIDSPath]]:
        return {name: members_of(group) for name, group in self.groups().items()}


def members_of(members: Members) -> list[BIDSPath]:
    """Return the recordings of all datasets of an item."""
    return [path for _, paths in members.values() for path in paths]
