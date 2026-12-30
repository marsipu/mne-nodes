"""The datasets of a pipeline as nodes using them together see them."""

from mne_nodes.backend.joint_datasets import JointController


class JointView:
    """Takes the place of an input node for nodes using several datasets together.

    See ``NodeViewer.view_dataset`` and ``backend.joint_datasets``.

    Parameters
    ----------
    main : Controller
        The controller of the pipeline.
    input_nodes : list of InputNode
        The input nodes of the datasets.
    """

    id = "joint"
    name = "All datasets"

    def __init__(self, main, input_nodes: list) -> None:
        self.input_nodes = input_nodes
        self.ct = JointController(main, [node.ct for node in input_nodes])
        self._names = self._dataset_names(input_nodes)

    @staticmethod
    def _dataset_names(input_nodes: list) -> list[tuple]:
        return [(node.ct, node.ct.get("bids_dataset_name")) for node in input_nodes]

    def is_of(self, input_nodes: list) -> bool:
        """Whether these are still the datasets, with the same names."""
        return self._names == self._dataset_names(input_nodes)


def joined_sources(sources: dict) -> list[dict]:
    """Return the outputs an input gets, those of different datasets together.

    ``sources`` maps the outputs to the keys of their datasets, see
    ``NodeViewer.joint_sources``. Each group maps the datasets to their output, or
    None to that of a node using them together. Several groups are routes.
    """
    joined: list[dict] = []
    groups = []
    for source, keys in sources.items():
        if keys is None:
            joined.append({None: source})
            continue
        group = next((g for g in groups if g.keys().isdisjoint(keys)), None)
        if group is None:
            group = {}
            groups.append(group)
            joined.append(group)
        group.update(dict.fromkeys(keys, source))
    return joined
