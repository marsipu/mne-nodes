"""Tests of finding and adding nodes with the node picker."""

import pytest
from qtpy.QtCore import QPoint, Qt

from mne_nodes.backend.node_search import (
    NODE_USAGE,
    NodeEntry,
    node_entries,
    search_nodes,
)
from mne_nodes.backend.settings import Settings
from mne_nodes.gui.node.node_picker import NodePicker


def test_search_nodes(ct):
    """Better matches come first, then nodes used more often."""
    entries = [
        NodeEntry("Raw.savgol_filter", "Raw.savgol_filter", "raw", usage=0),
        NodeEntry("Epochs.filter", "Epochs.filter", "epochs", usage=1),
        NodeEntry("Raw.filter", "Raw.filter", "raw", usage=42),
        NodeEntry("Raw.crop", "Raw.crop", "raw", usage=41),
    ]

    def found(text):
        return [entry.title for entry in search_nodes(entries, text)]

    assert found("filt") == ["Raw.filter", "Epochs.filter", "Raw.savgol_filter"]
    assert found("raw filt") == ["Raw.filter", "Raw.savgol_filter"]
    assert found("crop") == ["Raw.crop"]
    assert not found("ica")
    # Only common nodes are suggested, and those without counts, e.g. of plugins.
    assert [e.title for e in entries if e.suggested] == ["Raw.filter", "Raw.crop"]

    # What the user adds often comes first.
    names = [entry.function for entry in node_entries(ct)]
    assert all(entry.suggested for entry in node_entries(ct))
    Settings().set(NODE_USAGE, {names[-1]: 2})
    assert node_entries(ct)[0].function == names[-1]


@pytest.mark.parametrize("port_type", ["out", "in"])
def test_code_node_of_port(nodeviewer, port_type):
    """Code added from a port is connected to it."""
    node = nodeviewer.add_function_node("test_epochs")
    port = (node.outputs if port_type == "out" else node.inputs)[0]
    nodeviewer._add_picked_node(port, None, NodeEntry("python_code", "Code", ""))
    (connected,) = port.connected_ports
    assert connected.node.name == "python_code"


def test_node_picker(nodeviewer, ct, qtbot):
    """The picker offers fitting nodes, which are added connected."""
    port = nodeviewer.input_node.output(port_name="eeg")
    ct.set_selected_recordings(ct.available_recordings())
    fitting = ct.get_matching_functions(port.name, port.port_meta(), "out")
    picker = nodeviewer.open_node_picker(QPoint(0, 0), port)
    assert {entry.function for entry in picker.entries} <= set(fitting)
    picker.search.setText("epochs")
    assert picker.list.get_current().value.function == "test_epochs"
    qtbot.keyClick(picker.search, Qt.Key.Key_Return)
    node = nodeviewer.function_nodes["test_epochs"]
    assert node.input(port_name="raw") in port.connected_ports
    assert Settings().get(NODE_USAGE) == {"test_epochs": 1}

    # On the canvas, Tab opens it and views of the plot node are found as well.
    qtbot.keyClick(nodeviewer, Qt.Key.Key_Tab)
    picker = nodeviewer.findChildren(NodePicker)[-1]
    picker.search.setText("evoked.plot_joint")
    qtbot.keyClick(picker.search, Qt.Key.Key_Return)
    assert nodeviewer.function_nodes["plot"].view == "Evoked.plot_joint"

    # Figures can't be plotted.
    figures = nodeviewer.add_function_node("test_plot_evokeds").output(
        port_name="figures"
    )
    picker = nodeviewer.open_node_picker(QPoint(0, 0), figures)
    picker.search.setText("evoked.plot_joint")
    assert picker.list.get_current() is None
