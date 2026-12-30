"""Items of a pipeline run for nodes using the data of several datasets together.

They load the data through the items of the datasets, see ``pipeline_script``, and
join it: groups get one list with the data of all datasets, and recordings one route
per dataset. ``joint_datasets`` tells which items of the datasets belong together.
"""

from collections.abc import Iterator

from mne_bids import BIDSPath

from mne_nodes.backend.group_data import GroupData, GroupsData
from mne_nodes.backend.joint_datasets import ALL_DATASETS, Members, members_of
from mne_nodes.backend.pipeline_script import (
    DATASET,
    AllGroups,
    Group,
    Participant,
    Pipeline,
    PipelineItem,
    Recording,
    _Origin,
)
from mne_nodes.backend.routes import RouteResults
from mne_nodes.backend.run_errors import FailedResult
from mne_nodes.backend.run_levels import (
    ALL,
    FILE,
    GROUP,
    SUBJECT,
    by_participant,
    saved_as,
)


class JointPipeline(Pipeline):
    """The pipeline for nodes using the data of several datasets, see ``join``."""

    def _joint(self, level: str, cls: type, items=None) -> Iterator[PipelineItem]:
        """Process the items of a level one after another."""
        members = self.ct.items(level)
        items = list(members if items is None else items)

        def start(item, index, total, _groups):
            joint = cls(self, item, members[item])
            return self._start_item(joint, ALL_DATASETS, index, total)

        yield from self._groups(
            items, lambda: {name: members_of(m) for name, m in members.items()}, start
        )

    def recordings(self, selection_type=ALL_DATASETS, items=None):
        """Iterate over the pairs of recordings that belong together."""
        yield from self._joint(FILE, JointRecording, items)

    def participants(self, items=None):
        """Iterate over the participants with their recordings in all datasets."""
        yield from self._joint(SUBJECT, JointParticipant, items)

    def groups(self, selection_type=ALL_DATASETS, items=None):
        """Iterate over the selected groups with their recordings in all datasets."""
        yield from self._joint(GROUP, JointGroup, items)

    def all_groups(self):
        """Yield all selected groups of all datasets once."""
        yield from self._joint(ALL, JointAllGroups)


class _JointItem:
    """Joins the data that the items of several datasets load."""

    def _join_members(self, members: dict[str, PipelineItem]) -> None:
        # The item of each dataset by the key of the dataset
        self.members = members

    def load(self, node, input, source, **kwargs):
        """Load a result for an input.

        ``source`` is the name of a result of all datasets, or the names of the data
        of each dataset by its key. Data of a dataset is e.g. ``"dataset:eeg"``.
        """
        if isinstance(source, str):
            return super().load(node, input, source, **kwargs)
        loaded = {}
        for key, name in source.items():
            if key not in self.members:
                continue
            value = self._load_member(self.members[key], node, input, name, kwargs)
            if isinstance(value, FailedResult):
                return value
            loaded[key] = value
        if not loaded:
            return FailedResult("none of its recordings are in the connected datasets")
        return self._join(source, loaded, kwargs.get("level"))

    @staticmethod
    def _load_member(item: PipelineItem, node, input, name, kwargs):
        from mne_nodes.backend.code_generation import CodeGenerator

        producer, _, port = name.rpartition(":")
        if producer == DATASET:
            kind = CodeGenerator.dataset_kind(item.ct, node, input, port)
            if kind == "raw":
                return item.load_raw(port)
            if kind is not None:
                return getattr(item, f"load_{kind}")()
        return item.load(node, input, name, **kwargs)

    def _join(self, source: dict[str, str], loaded: dict, level: str | None):
        """Return the data of the datasets as one value, per route if it is."""
        routes = {
            key: value
            for key, value in loaded.items()
            if isinstance(value, RouteResults)
        }
        if not routes:
            return self._joined(source, loaded, level)
        names = dict.fromkeys(name for value in routes.values() for name in value)
        if len(routes) < len(loaded) or any(
            list(v) != list(names) for v in routes.values()
        ):
            raise ValueError("The datasets have data of different routes.")
        return RouteResults(
            {
                name: self._joined(
                    source,
                    {key: value[name] for key, value in loaded.items()},
                    level,
                    name,
                )
                for name in names
            }
        )

    def _joined(self, source, loaded, level, route=None):
        """Join the data of the datasets and record where it comes from."""
        sources = tuple(tuple(source[key].rsplit(":", 1)) for key in loaded)
        producer, port = sources[0]
        value, recordings = self._combined(source, loaded, level)
        types = []
        parts = []
        for key, data in loaded.items():
            origin = self.members[key].registry.get(data)
            types = types or origin.types
            parts.append((self.members[key].provenance, origin.name, key))
        origin = _Origin(
            producer,
            port,
            dataset=all(node == DATASET for node, _ in sources),
            types=types,
            route=route,
            recordings=recordings,
            sources=sources,
        )
        self.provenance.combine_datasets(origin.name, parts)
        self.registry.add(value, origin)
        return value

    def _combined(self, source, loaded, level) -> tuple:
        """Return one list with the data of all datasets, and its recordings."""
        result, recordings = [], []
        for key, value in loaded.items():
            item = self.members[key]
            producer = source[key].rpartition(":")[0]
            used = FILE if producer == DATASET else level or item._level(producer)
            listed = item._is_listed(used)
            result += value if listed else [value]
            if used == FILE:
                recordings += item.source
            elif used == SUBJECT and listed:
                recordings += [p[0] for p in by_participant(item.source).values()]
            else:
                recordings.append(item.source[0])
        return result, recordings

    def _with_recordings(self, value, origins):
        recordings = origins[0].recordings if len(origins) == 1 else None
        if (
            recordings is None
            or type(value) is not list
            or len(value) != len(recordings)
        ):
            return super()._with_recordings(value, origins)
        return GroupData(value, self._distinct(recordings))

    def _distinct(self, recordings: list[BIDSPath]) -> list[BIDSPath]:
        """Tell different participants with the same label in the datasets apart.

        Otherwise, e.g. ``average_subjects`` would average them.
        """
        datasets: dict[str, set] = {}
        for path in recordings:
            datasets.setdefault(path.subject, set()).add(self.ct.dataset_of(path))
        if self.ct.same_participants:
            return recordings
        return [
            path.copy().update(subject=self.ct.subject_of(path), check=False)
            if len(datasets[path.subject]) > 1
            else path
            for path in recordings
        ]

    def load_info(self):
        """Load the measurement info of the first dataset, e.g. for reports."""
        return next(iter(self.members.values())).load_info()

    def load_subject(self):
        """Load the FreeSurfer subject of the first dataset, e.g. for reports."""
        return next(iter(self.members.values())).load_subject()


class JointGroup(_JointItem, Group):
    """A group with recordings of several datasets."""

    member_type: type = Group

    def __init__(self, pipeline: JointPipeline, name: str, members: Members):
        super().__init__(pipeline, ALL_DATASETS, name, members_of(members))
        self._join_members(
            {
                key: self.member_type(pipeline.dataset(key), ALL_DATASETS, own, paths)
                for key, (own, paths) in members.items()
            }
        )

    def _results(self, level):
        if level == self.target:
            return {self.name: saved_as(level, self.name, self.source)}
        return joint_results(self.ct, level, self.source)


def joint_results(ct, level: str, sources: list[BIDSPath]) -> dict[str, BIDSPath]:
    """Return the joint recordings or participants with any of the recordings."""
    known = {str(path.fpath) for path in sources}
    return {
        name: saved_as(level, name, members_of(members))
        for name, members in ct.items(level).items()
        if any(str(path.fpath) in known for path in members_of(members))
    }


class JointParticipant(JointGroup):
    """A participant with all recordings in several datasets."""

    target = SUBJECT
    member_type = Participant
    plot_labels = Participant.plot_labels


class JointRecording(_JointItem, Recording):
    """The recordings of several datasets that belong together.

    Results are saved with the BIDS entities of the one of the first dataset.
    """

    def __init__(self, pipeline: JointPipeline, name: str, members: Members):
        self._sources = members_of(members)
        PipelineItem.__init__(self, pipeline, ALL_DATASETS, name, self._sources[0])
        self.recordings = self._sources
        self._join_members(
            {
                key: Recording(pipeline.dataset(key), paths[0].datatype, own)
                for key, (own, paths) in members.items()
            }
        )

    def _combined(self, source, loaded, level):
        if len(loaded) == 1:
            return next(iter(loaded.values())), None
        labels = self.ct.labels
        return RouteResults({labels[key]: value for key, value in loaded.items()}), None

    def _joined(self, source, loaded, level, route=None):
        value = super()._joined(source, loaded, level, route)
        if isinstance(value, RouteResults):
            whole = self.registry.get(value)
            for key, data in loaded.items():
                label = self.ct.labels[key]
                origin = _Origin(**{**vars(whole), "route": label})
                self.provenance.alias(origin.name, whole.name)
                self.registry.add(data, origin)
        return value


class JointAllGroups(_JointItem, AllGroups):
    """All selected groups of several datasets."""

    def __init__(self, pipeline: JointPipeline, _name: str, members: Members):
        groups = pipeline.ct.groups()
        super().__init__(pipeline, pipeline.ct.selected_groups())
        # Recordings of different datasets can have the same name.
        self.source = self.recordings = members_of(members)
        self._groups = [JointGroup(pipeline, name, m) for name, m in groups.items()]
        # The groups of single datasets by the name nodes get them with
        self._dataset_groups: dict[str, Group] = {}
        self._join_members(
            {
                key: AllGroups(
                    pipeline.dataset(key), pipeline.dataset(key).ct.selected_groups()
                )
                for key in members
            }
        )

    def load(self, node, input, source, **kwargs):
        """Load data for each group, or the results of all groups of each dataset."""
        if isinstance(source, str):
            return AllGroups.load(self, node, input, source, **kwargs)
        return super().load(node, input, source, **kwargs)

    def _combined(self, source, loaded, level) -> tuple:
        """Return the data by group, telling those with the same name apart."""
        if not all(isinstance(value, GroupsData) for value in loaded.values()):
            return super()._combined(source, loaded, level)
        names = [name for value in loaded.values() for name in value]
        result = GroupsData()
        for key, value in loaded.items():
            for name, data in value.items():
                label = name
                if names.count(name) > 1:
                    label = f"{name} ({self.ct.labels[key]})"
                result[label] = data
                self._dataset_groups[label] = next(
                    group for group in self.members[key]._groups if group.name == name
                )
        return result, None

    def _with_recordings(self, value, origins):
        if not isinstance(value, GroupsData):
            return super()._with_recordings(value, origins)
        groups = {group.name: group for group in self._groups} | self._dataset_groups
        return GroupsData(
            {
                name: groups[name]._with_recordings(data, origins)
                for name, data in value.items()
            }
        )
