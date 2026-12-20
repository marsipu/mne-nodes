"""Regression tests for node placement and graph layout."""

from itertools import combinations

import pytest
from qtpy.QtCore import QPointF
from qtpy.QtGui import QPainterPathStroker
from qtpy.QtWidgets import QLabel

from mne_nodes.gui.node.base_node import BaseNode
from mne_nodes.gui.node.node_viewer import NodeViewer
from mne_nodes.gui.widget_registry import widget_registry


@pytest.fixture
def viewer(ct, qtbot):
    """Provide an empty viewer without fitting its contents."""
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    yield viewer
    widget_registry().unregister("viewer", viewer)


def _node(viewer, name, size=None, inputs=("raw",), outputs=("raw",)):
    node = BaseNode(
        viewer.ct,
        name=name,
        ports=[
            {"name": port, "port_type": port_type, "multi_connection": True}
            for port_type, ports in (("in", inputs), ("out", outputs))
            for port in ports
        ],
    )
    if size is not None:
        label = QLabel(name)
        label.setFixedSize(*size)
        node.add_widget(label)
    return viewer.add_node(node)


def _connect(source, target, output="raw", port_input="raw"):
    source.output(port_name=output).connect_to(target.input(port_name=port_input))


def _pipes(viewer):
    return [
        pipe
        for pipe in viewer.all_pipes()
        if pipe.input_port is not None and pipe.output_port is not None
    ]


def _obstructions(viewer):
    stroker = QPainterPathStroker()
    stroker.setWidth(2)
    return sum(
        stroker.createStroke(pipe.path()).intersects(node.sceneBoundingRect())
        for pipe in _pipes(viewer)
        for node in viewer.nodes.values()
        if node not in (pipe.input_port.node, pipe.output_port.node)
    )


GRAPHS = {
    "sizes": (
        {"fwd": (350, 240), "src": (90, 40)},
        {},
        [
            ("raw", "filter"),
            ("filter", "epochs"),
            ("epochs", "evoked"),
            ("src", "fwd"),
            ("bem", "fwd"),
            ("fwd", "inv"),
            ("epochs", "inv"),
            ("inv", "stc"),
            ("evoked", "stc"),
        ],
    ),
    # A long pipe ending at a lower port of its target passes a middle node.
    "long pipe": (
        {
            "input": (480, 600),
            "filter": (230, 110),
            "epochs": (250, 70),
            "evoked": (270, 70),
            "cov": (250, 70),
            "stc": (200, 60),
        },
        {
            "input": ((), ("raw", "info")),
            "fwd": (("info",), ("fwd",)),
            "stc": (("evoked", "cov", "fwd"), ("stc",)),
        },
        [
            ("input", "filter"),
            ("filter", "epochs"),
            ("epochs", "evoked"),
            ("epochs", "cov"),
            ("input", "fwd", "info", "info"),
            ("evoked", "stc", "raw", "evoked"),
            ("cov", "stc", "raw", "cov"),
            ("fwd", "stc", "fwd", "fwd"),
        ],
    ),
}


@pytest.mark.parametrize("graph", GRAPHS)
def test_auto_layout(viewer, graph):
    """Auto-layout yields a stable, left-to-right, non-overlapping graph."""
    sizes, ports, connections = GRAPHS[graph]
    names = dict.fromkeys(name for pair in connections for name in pair[:2])
    nodes = {
        name: _node(viewer, name, sizes.get(name), *ports.get(name, ()))
        for name in names
    }
    for source, target, *port_names in connections:
        _connect(nodes[source], nodes[target], *port_names)
    for index, node in enumerate(nodes.values()):
        node.setPos(index * 37 % 500, index * 613 % 1700)
    viewer.auto_layout_nodes()
    for pipe in _pipes(viewer):
        out_pos = pipe.output_port.sceneBoundingRect().center()
        assert pipe.input_port.sceneBoundingRect().center().x() > out_pos.x()
    for first, second in combinations(nodes.values(), 2):
        assert not first.sceneBoundingRect().intersects(second.sceneBoundingRect())
    assert _obstructions(viewer) == 0
    positions = [QPointF(node.pos()) for node in nodes.values()]
    viewer.auto_layout_nodes()
    assert [node.pos() for node in nodes.values()] == positions


def test_snap_dropped_nodes(viewer):
    """Dropped nodes snap to straight pipes, otherwise to the grid."""
    source, target = _node(viewer, "source"), _node(viewer, "target")
    _connect(source, target)
    output = source.output(port_name="raw")
    port_input = target.input(port_name="raw")
    grid = viewer.scene().grid_size

    def drop(node, x, y):
        viewer._press_node_positions = {n: n.pos() for n in viewer.nodes.values()}
        viewer._nodes_moving = True
        node.setPos(x, y)
        viewer._finish_node_move()

    source.setPos(0, 0)
    drop(target, 310, output.scenePos().y() - port_input.pos().y() + 12)
    assert port_input.scenePos().y() == output.scenePos().y()
    assert target.pos().x() == 300
    drop(target, 420, 500)
    assert (target.pos().x() % grid, target.pos().y() % grid) == (0, 0)
