"""Regression tests for node placement and graph layout."""

from itertools import combinations

import pytest
from qtpy.QtCore import QEvent, QPointF, Qt
from qtpy.QtGui import QMouseEvent, QPainterPathStroker
from qtpy.QtWidgets import QApplication, QLabel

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


def _drag(viewer, node, dx, dy, modifiers=Qt.KeyboardModifier.NoModifier):
    """Drag a node with the mouse, holding *modifiers* only at the release."""
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    start = QPointF(viewer.mapFromScene(node.scenePos() + QPointF(60, 12)))
    end = QPointF(viewer.mapFromScene(node.scenePos() + QPointF(60 + dx, 12 + dy)))
    for event_type, pos, button, buttons, modifier in (
        (QEvent.Type.MouseButtonPress, start, left, left, None),
        (QEvent.Type.MouseMove, (start + end) / 2, none, left, None),
        (QEvent.Type.MouseMove, end, none, left, None),
        (QEvent.Type.MouseButtonRelease, end, left, none, modifiers),
    ):
        event = QMouseEvent(
            event_type,
            pos,
            QPointF(viewer.viewport().mapToGlobal(pos.toPoint())),
            button,
            buttons,
            modifier or Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(viewer.viewport(), event)


def test_drag_nodes(viewer):
    """Dragged nodes stay off others, and clicked nodes stay where they are."""
    viewer.resize(1200, 800)
    viewer.snap_nodes = False
    first, second = _node(viewer, "first"), _node(viewer, "second")
    first.setPos(100, 100)
    second.setPos(500, 100)
    # Stops next to the other node, and passes it if there is room behind it.
    _drag(viewer, first, 350, 0)
    assert not first.sceneBoundingRect().intersects(second.sceneBoundingRect())
    assert 100 < first.x() < second.x()
    _drag(viewer, first, 800 - first.x(), 0)
    assert first.x() == pytest.approx(800, abs=2)
    # Qt misses the end of a drag released with Alt. The next clicked node
    # jumped to the origin of the canvas.
    _drag(viewer, first, 0, 100, Qt.KeyboardModifier.AltModifier)
    viewer.clear_selection()
    _drag(viewer, second, 2, 0)
    assert second.pos() == QPointF(500, 100)


def test_resize_node(viewer):
    """A node which grows moves only the nodes it would cover."""
    nodes = [_node(viewer, name, (150, 80)) for name in ("grown", "below", "far")]
    grown, below, far = nodes
    grown.setPos(0, 0)
    below.setPos(0, grown.height + 30)
    far.setPos(-900, 700)
    grown.widgets[0].widget().setFixedSize(150, 300)
    QApplication.processEvents()
    assert grown.pos() == QPointF(0, 0)
    assert far.pos() == QPointF(-900, 700)
    assert not grown.sceneBoundingRect().intersects(below.sceneBoundingRect())


def test_route_between_close_nodes(viewer):
    """Routed pipes also find their way between nodes close to each other."""
    nodes = [_node(viewer, name) for name in ("source", "middle", "target")]
    source, middle, target = nodes
    x = 0
    for node in nodes:
        node.setPos(x, 0)
        x += node.width + 20
    _connect(source, target)
    _connect(middle, target)
    viewer.pipe_layout = "routed"
    assert _obstructions(viewer) == 0


def test_replace_direct_pipe(viewer):
    """A new node in between replaces the direct pipe to the same input."""
    source = _node(viewer, "source", outputs=("raw", "info"))
    middle = _node(viewer, "middle")
    target = _node(viewer, "target", inputs=("raw", "info"))
    raw, new = source.output(port_name="raw"), middle.output(port_name="raw")
    port_input = target.input(port_name="raw")
    _connect(source, target)
    _connect(source, target, "info", "info")
    viewer._connect(raw, middle.input(port_name="raw"))
    assert port_input.connected_ports == [raw]
    viewer._connect(new, port_input)
    assert port_input.connected_ports == [new]
    assert target.input(port_name="info").connected_ports
    # Added on purpose afterwards, e.g. to compare both.
    viewer._connect(raw, port_input)
    assert port_input.connected_ports == [new, raw]
