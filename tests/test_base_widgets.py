import pandas as pd
import pytest
from qtpy.QtCore import Qt

from tests._test_utils import toggle_checked_list_model

# Define widget groups for parameterized testing
list_widgets = [
    ("SimpleList", "list"),
    ("EditList", "list"),
    ("CheckList", "checklist"),
]

dict_widgets = [("SimpleDict", "dict"), ("EditDict", "dict")]

table_widgets = [("SimplePandasTable", "dataframe"), ("EditPandasTable", "dataframe")]

tree_widgets = [("TreeWidget", "tree_dict"), ("ShallowTreeWidget", "group_tree")]

checklist_widgets = [
    ("CheckList", "checklist"),
    ("ShallowTreeWidget", "group_tree"),
    ("CheckDictEditList", "checkdict"),
]


# Test data for different widget types
@pytest.fixture
def test_data():
    return {
        "list": ["item1", "item2", "item3"],
        "checklist": ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j"],
        "checkdict": ["item1", "item2", "item3"],
        "dict": {"key1": "value1", "key2": "value2", "key3": "value3"},
        "dataframe": pd.DataFrame({"A": [1, 2, 3], "B": [4, 5, 6], "C": [7, 8, 9]}),
        "tree_dict": {
            "level1_a": {"level2_a": "value_a", "level2_b": "value_b"},
            "level1_b": {"level2_c": {"level3_a": "deep_value"}, "level2_d": "value_d"},
        },
        "group_tree": {"group_a": ["item_a1", "item_a2"], "group_b": ["item_b1"]},
    }


@pytest.fixture
def new_test_data():
    return {
        "list": ["new1", "new2"],
        "checklist": ["x", "y", "z"],
        "checkdict": ["new1", "new2"],
        "dict": {"new_key1": "new_value1", "new_key2": "new_value2"},
        "dataframe": pd.DataFrame({"X": [10, 20], "Y": [30, 40]}),
        "tree_dict": {"new_level1": {"new_level2": "new_value"}},
        "group_tree": {"new_group": ["new_item"]},
    }


# Parameterized test for reference preservation and basic functionality
@pytest.mark.parametrize(
    "widget_name, data_type", list_widgets + dict_widgets + table_widgets + tree_widgets
)
def test_widget_reference_preservation(
    qtbot, widget_name, data_type, test_data, new_test_data
):
    """Test widget with reference preservation."""
    from mne_nodes.gui.widgets.dict_widgets import EditDict, SimpleDict
    from mne_nodes.gui.widgets.list_widgets import CheckList, EditList, SimpleList
    from mne_nodes.gui.widgets.pandas_widgets import EditPandasTable, SimplePandasTable
    from mne_nodes.gui.widgets.tree_widgets import ShallowTreeWidget, TreeWidget

    # Get the widget class
    widget_class = {
        "SimpleList": SimpleList,
        "EditList": EditList,
        "CheckList": CheckList,
        "SimpleDict": SimpleDict,
        "EditDict": EditDict,
        "SimplePandasTable": SimplePandasTable,
        "EditPandasTable": EditPandasTable,
        "TreeWidget": TreeWidget,
        "ShallowTreeWidget": ShallowTreeWidget,
    }[widget_name]

    # Create original data
    original_data = test_data[data_type]

    # Create the widget with our data (CheckList needs checked parameter)
    if widget_name == "CheckList":
        checked = []
        widget = widget_class(data=original_data, checked=checked)
        # Verify checked list reference is preserved
        assert widget.model._checked is checked
    elif widget_name == "ShallowTreeWidget":
        checked = []
        widget = widget_class(data=original_data, checked=checked)
        assert widget.model._checked is checked
    else:
        widget = widget_class(data=original_data)

    qtbot.addWidget(widget)

    # Verify initial data
    assert widget.model._data is original_data

    # Test replace_data method
    new_data = new_test_data[data_type]
    widget.replace_data(new_data)
    assert widget.model._data is new_data

    # Test content_changed method
    if data_type == "list":
        original_data.append("item4")
    elif data_type == "dict":
        original_data["key4"] = "value4"
    elif data_type == "dataframe":
        original_data.loc[3] = [10, 11, 12]
    elif data_type == "tree_dict":
        original_data["level1_c"] = "new_value"
    elif data_type == "group_tree":
        original_data["group_c"] = ["item_c1"]

    widget.replace_data(original_data)
    widget.content_changed()

    # Verify data was updated
    if data_type == "list":
        assert "item4" in widget.model._data
    elif data_type == "dict":
        assert "key4" in widget.model._data
        assert widget.model._data["key4"] == "value4"
    elif data_type == "dataframe":
        assert widget.model._data.shape[0] == 4
        assert widget.model._data.iloc[3, 0] == 10
        # Sorting keeps the DataFrame reference.
        widget.model.sort(0, Qt.SortOrder.DescendingOrder)
        assert widget.dataframe is original_data
        assert widget.dataframe.iloc[0, 0] == 10
        if widget_name == "EditPandasTable":
            # Text columns keep entered text instead of evaluating it.
            widget.dataframe = pd.DataFrame({"label": ["01"]}, dtype="string")
            widget.model.setData(
                widget.model.index(0, 0), "1", Qt.ItemDataRole.EditRole
            )
            assert widget.dataframe.iloc[0, 0] == "1"
    elif data_type == "tree_dict":
        assert "level1_c" in widget.model._data
        assert widget.model._data["level1_c"] == "new_value"
    elif data_type == "group_tree":
        assert "group_c" in widget.model._data
        assert widget.model._data["group_c"] == ["item_c1"]


# Parameterized test for CheckList and related widgets with checking functionality
@pytest.mark.parametrize("widget_name, data_type", checklist_widgets)
def test_checklist_functionality(qtbot, widget_name, data_type, test_data):
    """Test CheckList and related widgets with checking functionality."""
    from mne_nodes.gui.widgets.list_widgets import CheckDictEditList, CheckList
    from mne_nodes.gui.widgets.tree_widgets import ShallowTreeWidget

    # Get the widget class
    widget_classes = {
        "CheckList": CheckList,
        "ShallowTreeWidget": ShallowTreeWidget,
        "CheckDictEditList": CheckDictEditList,
    }
    widget_class = widget_classes[widget_name]

    # Create test data
    original_data = test_data[data_type]

    # Create the widget with appropriate parameters
    if widget_name == "CheckList":
        checked = []
        widget = widget_class(data=original_data, checked=checked)

        # Test basic reference preservation
        assert widget.model._data is original_data
        assert widget.model._checked is checked

        # Test select_all functionality
        widget.select_all()
        assert checked == original_data

        # Test clear_all functionality
        widget.clear_all()
        assert checked == []

        # Test individual item checking through model
        toggle_checked_list_model(widget.model, value=1, row=0)
        assert checked == [original_data[0]]

        toggle_checked_list_model(widget.model, value=0, row=0)
        assert checked == []

        toggle_checked_list_model(widget.model, value=1, row=1)
        assert checked == [original_data[1]]

        # Test replace_checked method
        new_checked = [original_data[2], original_data[3]]
        widget.replace_checked(new_checked)
        assert widget.model._checked is new_checked

    elif widget_name == "ShallowTreeWidget":
        checked = []
        widget = widget_class(data=original_data, checked=checked)
        widget.model.setData(
            widget.model.index(0, 0),
            Qt.CheckState.Checked,
            role=Qt.ItemDataRole.CheckStateRole,
        )
        assert checked == ["group_a"]
        widget.select_all()
        assert checked == ["group_a", "group_b"]
        widget.clear_all()
        assert checked == []
        # Group edits are reported, so the input node saves them.
        with qtbot.waitSignal(widget.dataChanged):
            widget.model.add_group("group_c")
        assert "group_c" in original_data

    elif widget_name == "CheckDictEditList":
        # For CheckDict widgets, we need a check_dict parameter
        check_dict = {"item1": "value1", "item3": "value3"}
        widget = widget_class(data=original_data, check_dict=check_dict)

        # Test basic reference preservation
        assert widget.model._data is original_data
        assert widget.model._check_dict is check_dict

        # Test replace_check_dict method
        new_check_dict = {"item2": "value2"}
        widget.replace_check_dict(new_check_dict)
        assert widget.model._check_dict is new_check_dict

    qtbot.addWidget(widget)


def test_edit_models_keep_data(qtbot):
    """Removing, adding and renaming rows changes only the intended entries."""
    from mne_nodes.gui.widget_models.dict_models import EditDictModel
    from mne_nodes.gui.widget_models.list_models import EditListModel
    from mne_nodes.gui.widgets.dict_widgets import EditDict

    items = ["a", "b", "a", "c"]
    EditListModel(items).removeRows(2, 1)
    assert items == ["a", "b", "c"]

    data = {"a": 1, "b": 2, "c": 3}
    model = EditDictModel(data)
    edit = Qt.ItemDataRole.EditRole
    # A renamed key must not overwrite another one, and keeps its position.
    assert not model.setData(model.index(0, 0), "b", edit)
    assert model.setData(model.index(0, 0), "x", edit)
    assert data == {"x": 1, "b": 2, "c": 3} and list(data) == ["x", "b", "c"]
    model.removeRows(0, 2)
    model.insertRows(0, 1)
    assert list(data) == ["", "c"]

    # Fixed rows, e.g. the dataset's event IDs, stay and new rows follow them.
    data = {"a": 1, "b": 2, "c": 3}
    widget = EditDict(data, fixed_rows=2)
    qtbot.addWidget(widget)
    assert not widget.model.flags(widget.model.index(1, 1))
    widget.set_fixed_rows(2, editable=True)
    widget.view.selectRow(0)
    widget.remove_row()
    widget.add_row()
    assert list(data) == ["a", "b", "", "c"]

    # Editable trees write edits back in place, also below renamed keys.
    from mne_nodes.gui.widget_models.tree_models import ShallowTreeModel, TreeModel

    tree = {"a": {"b": 1, "c": 2}, "d": 3}
    model = TreeModel(tree, editable=True)
    branch = model.index(0, 0)
    assert not model.setData(model.index(1, 0), "a", edit)
    assert model.setData(branch, "x", edit)
    assert model.setData(model.index(0, 1, branch), "5", edit)
    assert tree == {"x": {"b": 5, "c": 2}, "d": 3} and list(tree) == ["x", "d"]
    groups, checked = {"g1": ["i1"], "g2": []}, ["g1"]
    model = ShallowTreeModel(groups, checked, editable=True)
    assert model.setData(model.index(0, 0), "G1", edit)
    assert list(groups) == ["G1", "g2"] and checked == ["G1"]


def test_recording_tree_checks_by_branch():
    """Recordings nest in the chosen order, and a branch checks its recordings."""
    from mne_bids import BIDSPath

    from mne_nodes.backend.recording_selection import recording_tree
    from mne_nodes.gui.widget_models.tree_models import TreeModel

    recordings = [
        BIDSPath(subject=subject, task="rest", run=run, datatype="eeg")
        for subject in ["01", "02"]
        for run in ["1", "2"]
    ]
    names = [recording.basename for recording in recordings]
    tree = recording_tree(recordings, ["run", "subject"])
    assert tree == {
        "run-1": {"sub-01": names[0], "sub-02": names[2]},
        "run-2": {"sub-01": names[1], "sub-02": names[3]},
    }
    # A lone recording gets a short label, not its long file name.
    assert recording_tree(recordings[3:], ["run", "subject"]) == {"run-2": names[3]}
    assert recording_tree(recordings[:2], ["subject"], file_names=True) == {
        names[0]: names[0],
        names[1]: names[1],
    }
    # Recordings without an entity skip its level instead of a "no ..." label.
    acq = BIDSPath(subject="02", task="rest", acquisition="a", run="1", datatype="eeg")
    assert recording_tree([*recordings, acq], ["subject", "run", "acquisition"]) == {
        "sub-01": {"run-1": names[0], "run-2": names[1]},
        "sub-02": {
            "run-1": {"acq-a": acq.basename},
            names[2]: names[2],
            "run-2": names[3],
        },
    }

    checked = [names[0]]
    model = TreeModel(tree, checked=checked)
    role = Qt.ItemDataRole.CheckStateRole
    run_1, run_2 = model.index(0, 0), model.index(1, 0)
    assert model.data(run_1, role) == Qt.CheckState.PartiallyChecked
    assert model.setData(run_2, Qt.CheckState.Checked.value, role)
    assert sorted(checked) == sorted([names[0], names[1], names[3]])
    assert model.setData(run_1, Qt.CheckState.Unchecked.value, role)
    assert sorted(checked) == sorted([names[1], names[3]])
