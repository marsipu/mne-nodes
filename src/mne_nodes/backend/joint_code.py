"""The code of a pipeline run with several datasets.

Each dataset has the loops of a run of its own, see :class:`CodeGenerator`. Those over
recordings are joined to one loop per stage, so that recordings of all datasets are
processed in parallel. The nodes using the datasets together run last::

    for recording, batch in pipeline.recordings_of_datasets([("", "eeg", [...])]):
        ...
    for group in pipeline.dataset("").groups("subject"):
        ...
    for group in together.groups("all datasets", [...]):
        evoked = group.load("average", "evoked", {"": "evoked:evoked", ...})
"""

import textwrap
from itertools import groupby

from mne_nodes.backend.code_generation import CodeGenerator, _Loop, _Statement
from mne_nodes.backend.joint_datasets import ALL_DATASETS
from mne_nodes.backend.pipeline_script import DATASET
from mne_nodes.backend.run_levels import FILE, LEVELS


class JointCodeGenerator(CodeGenerator):
    """Generates the loops of nodes using several datasets together.

    The nodes list in ``"input_datasets"`` the keys of the datasets of each source of
    an input, or None for the results of other nodes using them together.
    """

    def _level_inputs(self, level: str) -> dict[str, list[str]]:
        return self.ct.execution_items(level)

    def _loop_header(self, target, selection_type, items, planned):
        header = super()._loop_header(target, selection_type, items, True)
        return header.replace(" in pipeline.", " in together.", 1)

    def _reserved_names(self, item: str) -> set[str]:
        return {*super()._reserved_names(item), "together"}

    def _input_sources(self, node, parameter, descriptions):
        """Join the sources of different datasets.

        Sources of the same dataset are converging routes. The producer of joined
        sources is named after all of them.
        """
        sources = super()._input_sources(node, parameter, descriptions)
        joined: list[dict[str, tuple[str, str, str]]] = []
        result = []
        for ((producer, port), dataset), keys in zip(
            sources, node["input_datasets"][parameter], strict=True
        ):
            if keys is None:
                result.append(((producer, port), False))
                continue
            name = f"{DATASET}:{port}" if dataset else f"{producer}:{port}"
            found = next(
                (members for members in joined if members.keys().isdisjoint(keys)), None
            )
            if found is None:
                found = {}
                joined.append(found)
            found.update(dict.fromkeys(keys, (producer, port, name)))
        for members in joined:
            producers = "+".join(dict.fromkeys(p for p, *_ in members.values()))
            key = (producers, next(iter(members.values()))[1])
            self._members[key] = {k: name for k, (*_, name) in members.items()}
            result.append((key, False))
        return result

    def generate_code(self):
        # The data of each dataset by the name of joined sources
        self._members: dict[tuple[str, str], dict[str, str]] = {}
        code = super().generate_code()
        for loop in self.loops:
            loop.header = loop.header.replace(
                f"each selected recording of {ALL_DATASETS!r}",
                "the recordings of the datasets that belong together",
            )
        return code

    @staticmethod
    def is_figures(controller, producer, output):
        """Whether an output is the images of the figures a node shows."""
        producer = producer.split("+")[0]
        if producer.startswith("Input-"):
            return False
        return CodeGenerator.is_figures(controller, producer, output)

    @staticmethod
    def source_ports(node_info, parameter, producer, output):
        """Return the port and data types of a single source of an input."""
        producer = producer.split("+")[0]
        return CodeGenerator.source_ports(node_info, parameter, producer, output)

    def _source(self, key):
        members = self._members.get(key)
        return super()._source(key) if members is None else repr(members)

    def _level_argument(self, node, producer):
        return super()._level_argument(node, producer.split("+")[0])

    def _derivative_load(self, node, parameter, key, item, assign, statements):
        """Return the variable of the data of the datasets for an input."""
        members = self._members.get(key, {})
        if not any(name.startswith(f"{DATASET}:") for name in members.values()):
            return super()._derivative_load(
                node, parameter, key, item, assign, statements
            )
        kind = self.dataset_kind(self.ct, node["name"], parameter, key[1])
        variable = assign(key, kind or key[1])
        code = (
            f"{variable} = {item}.load({node['name']!r}, {parameter!r}, {members!r})\n"
        )
        statements.append(_Statement(code, node["name"], assigns=(variable,)))
        return variable


class DatasetsCodeGenerator(CodeGenerator):
    """Generates the script of a run with several datasets.

    Parameters
    ----------
    datasets : list of tuple
        The controller of each dataset with the node sequence to run for it.
    joint : tuple | None
        The :class:`JointController` and the sequence of nodes using the datasets
        together.
    """

    def __init__(self, datasets: list[tuple], joint: tuple | None = None):
        self.keys = [ct.dataset_key or "" for ct, _ in datasets]
        self.parts = [CodeGenerator(ct, sequence) for ct, sequence in datasets]
        self.joint = JointCodeGenerator(*joint) if joint is not None else None
        super().__init__(datasets[0][0], {})

    def generate_code(self) -> str:
        """Return the code with the loops of all datasets."""
        parts = [*self.parts, *([self.joint] if self.joint else [])]
        self._functions = {k: v for part in parts for k, v in part._functions.items()}
        self._uses_copy = any(part._uses_copy for part in parts)
        self._uses_routes = any(part._uses_routes for part in parts)
        self._matches_routes = any(part._matches_routes for part in parts)
        self.loops = [*self._merged_loops(), *(self.joint.loops if self.joint else [])]
        code = "".join(f"\n{loop.header}{loop.body}" for loop in self.loops)
        return f"{self._setup()}{code}\n{self._footer()}"

    @property
    def jupyter_notebook(self):
        """Notebooks are only made for a single dataset."""
        raise NotImplementedError

    def _build_header(self, *_args) -> str:
        path = str(self.ct.ensure_config_path(interactive=False))
        header = f"pipeline = Pipeline({path!r}, datasets={self.keys!r})\n"
        if self.joint is not None:
            header += f"together = pipeline.join({list(self.joint.ct.datasets)!r})\n"
        return header

    def _merged_loops(self) -> list[_Loop]:
        """Return the loops of the datasets, stage by stage.

        Those over recordings run as early as possible, to share the CPU cores.
        """
        stages = {
            key: [list(loops) for _, loops in groupby(part.loops, lambda x: x.stage)]
            for key, part in zip(self.keys, self.parts, strict=True)
        }
        merged = []
        while any(stages.values()):
            level = min(
                (loops[0][0].target for loops in stages.values() if loops),
                key=LEVELS.index,
            )
            ready = [
                (key, loop)
                for key, loops in stages.items()
                if loops and loops[0][0].target == level
                for loop in loops.pop(0)
            ]
            if level == FILE:
                merged.append(self._recordings_loop(ready))
                continue
            for key, loop in ready:
                header = loop.header.replace(
                    " in pipeline.", f" in pipeline.dataset({key!r}).", 1
                )
                merged.append(_Loop(0, level, "", loop.items, header, loop.body))
        return merged

    def _recordings_loop(self, loops: list[tuple[str, _Loop]]) -> _Loop:
        """Return one loop over the recordings of loops of all datasets."""
        batches = "".join(
            f"    ({key!r}, {loop.selection_type!r}, {loop.items!r}),\n"
            for key, loop in loops
        )
        header = (
            "# Process the recordings of all datasets.\n"
            "for recording, batch in pipeline.recordings_of_datasets([\n"
            f"{batches}]):\n"
        )
        bodies: dict[str, list[int]] = {}
        for index, (_, loop) in enumerate(loops):
            bodies.setdefault(loop.body, []).append(index)
        body = next(iter(bodies))
        if len(bodies) > 1:
            body = "".join(
                f"    if batch in {tuple(indices)!r}:\n{textwrap.indent(code, '    ')}"
                for code, indices in bodies.items()
            )
        items = [item for _, loop in loops for item in loop.items]
        return _Loop(0, FILE, "", items, header, body)
