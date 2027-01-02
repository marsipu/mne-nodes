import inspect
import typing
from collections import UserDict
from collections.abc import Callable, Sequence
from pathlib import Path
from shutil import copytree
from typing import Any, Literal
from unittest.mock import MagicMock

import mne
import numpy as np
import pandas as pd
import pytest
from numpy.testing import assert_allclose
from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QApplication,
    QGraphicsScene,
    QGraphicsView,
    QLineEdit,
    QToolButton,
)

from mne_nodes.gui import parameter
from mne_nodes.gui.parameter import Param
from mne_nodes.gui.parameter.callable_gui import CallableGui, evaluate_function_code
from mne_nodes.gui.widget_registry import screen_position
from mne_nodes.widgets import FormParameter, ParameterForm, ParameterSource, hint_config

gui_mapping = {
    "IntGui": "int",
    "FloatGui": "float",
    "StringGui": "string",
    "MultiTypeGui": "multi_type",
    "BoolGui": "bool",
    "DualTupleGui": "dual_tuple",
    "TupleGui": "tuple",
    "ComboGui": "combo",
    "ListGui": "list",
    "CheckListGui": "check_list",
    "DictGui": "dict",
    "SliderGui": "slider",
    "ColorGui": "color",
    "ColorDictGui": "color_dict",
    "PathGui": "path",
    "ArrayGui": "array",
    "SliceGui": "slice",
    "DataFrameGui": "dataframe",
    "CallableGui": "callable",
    "DateTimeGui": "datetime",
}

gui_kwargs = {
    "none_select": True,
    "min_val": -40,
    "max_val": 100,
    "step": 0.1,
    "return_integer": False,
    "unit": "ms",
    "options": ["a", "b", "c"],
    "keys": "DictGui",
    "editable": True,
}


@pytest.mark.parametrize(
    ("data_type", "loaded", "expected"),
    [
        (float, 3, 3.0),
        (int, 3.0, 3),
        (int, -3.0, -3),
        (tuple, [1, "a"], (1, "a")),
        (list, (1, "a"), [1, "a"]),
        (tuple, [], ()),
        (list, (), []),
        (Path, "data", Path("data")),
        (str, Path("data"), "data"),
        (float | str, 3, 3.0),
        (tuple | dict, [1, "a"], (1, "a")),
        (int | float, 3, 3),
        (tuple | list, [1, "a"], [1, "a"]),
        (Path | str, "data", "data"),
    ],
)
def test_param_load_neighboring_types(qtbot, data_type, loaded, expected):
    """Loading and reloading preserve values by converting neighboring types."""
    data = {"value": loaded}
    gui = Param(data=data, name="value")
    qtbot.addWidget(gui)
    gui.data_type = data_type
    gui.read_param()

    assert gui.value == expected
    assert type(gui.value) is type(expected)


@pytest.mark.parametrize(
    ("data_type", "loaded", "default"),
    [
        (int, 3.5, 7),
        (int, float("nan"), 7),
        (int, float("inf"), 7),
        (int, float("-inf"), 7),
        (float, 10**400, 7.0),
        (float, True, 7.0),
        (bool, 1, False),
        (float, "3", 7.0),
        (list, "abc", []),
        (dict, [("key", "value")], {}),
        (Path, 3, Path("default")),
        (float, None, 7.0),
    ],
)
def test_param_load_incompatible_types(qtbot, caplog, data_type, loaded, default):
    """Unsafe or unrelated conversions still fall back with a warning."""
    gui = Param(data={"value": loaded}, name="value", default=default)
    qtbot.addWidget(gui)
    gui.data_type = data_type
    gui.read_param()

    assert gui.value == default
    assert type(gui.value) is type(default)
    assert "Using default value" in caplog.text


@pytest.mark.parametrize(
    ("gui_class", "loaded", "expected", "kwargs"),
    [
        (parameter.FloatGui, 3, 3.0, {}),
        (parameter.FloatGui, None, None, {"none_select": True}),
        (parameter.IntGui, 3.0, 3, {}),
        (parameter.ListGui, (1, 2), [1, 2], {}),
        (parameter.TupleGui, [1, 2], (1, 2), {}),
        (parameter.DualTupleGui, [1, 2], (1, 2), {}),
        # Single elements and the whole pair can be None
        (parameter.DualTupleGui, [None, 0.3], (None, 0.3), {}),
        (parameter.DualTupleGui, None, None, {"none_select": True}),
        (parameter.IntGui, None, None, {"none_select": True}),
        (parameter.ComboGui, None, None, {"none_select": True, "options": ["a"]}),
        (parameter.PathGui, "data", Path("data"), {}),
        (parameter.StringGui, Path("data"), "data", {}),
        (parameter.MultiTypeGui, 3, 3.0, {"types": ["float", "str"]}),
        (parameter.MultiTypeGui, [1, 2], (1, 2), {"types": ["tuple"]}),
        (parameter.MultiTypeGui, "data", Path("data"), {"types": ["float", "path"]}),
        (
            parameter.MultiTypeGui,
            Path("data"),
            Path("data"),
            {"types": ["str", "path"]},
        ),
        # Strings that aren't code are not taken for a function
        (parameter.MultiTypeGui, "mean", "mean", {"types": ["callable", "combo"]}),
    ],
)
def test_widget_load_neighboring_types(qtbot, gui_class, loaded, expected, kwargs):
    """Concrete widgets display and save converted values rather than defaults."""
    data = {"value": loaded}
    gui = gui_class(data=data, name="value", **kwargs)
    qtbot.addWidget(gui)

    assert gui.value == expected
    if gui.inline_none or gui_class is parameter.DualTupleGui:
        # Values shown in the widget, also None, are read back unchanged
        gui._on_widget_changed()
        assert gui.value == expected
    assert type(gui.value) is type(expected)
    gui._set_param()
    assert data["value"] == expected
    assert type(data["value"]) is type(expected)


@pytest.mark.parametrize(
    ("types", "loaded", "expected"),
    [
        (["int", "float"], 3, 3.0),
        (["float", "int"], 3.0, 3),
        (["list", "tuple"], [1, 2], (1, 2)),
        (["tuple", "list"], (1, 2), [1, 2]),
        (["str", "path"], "data", Path("data")),
        (["path", "str"], Path("data"), "data"),
        (["float", "int"], 3.5, 0),
    ],
)
def test_multitype_switch_neighboring_types(qtbot, types, loaded, expected):
    """Switching neighboring types converts the current value and persists it."""
    data = {"value": loaded}
    gui = parameter.MultiTypeGui(data=data, name="value", types=types)
    qtbot.addWidget(gui)
    gui.change_type(1)

    assert gui.value == expected
    assert type(gui.value) is type(expected)
    assert data["value"] == expected
    assert type(data["value"]) is type(expected)


def test_multitype_other_values(qtbot):
    """Clearing a value in a node and values of another type don't fail."""
    data = {"value": (1.0, 2.0)}
    gui = parameter.MultiTypeGui(
        data=data, name="value", types=["tuple", "dict"], none_select=True
    )
    view = QGraphicsView()
    qtbot.addWidget(view)
    scene = QGraphicsScene(view)
    view.setScene(scene)
    proxy = scene.addWidget(gui)
    view.show()
    QApplication.processEvents()
    # Menus open at the widget, also in a zoomed view.
    view.scale(2, 2)
    corner = view.mapFromScene(proxy.mapToScene(gui.rect().bottomRight()))
    corner = view.viewport().mapToGlobal(corner)
    assert screen_position(gui, gui.rect().bottomRight()) == corner
    # Qt crashed when its clear button was removed by its own click in a graphics view.
    clear = gui.param_widget.findChild(QLineEdit).findChild(QToolButton)
    center = clear.mapTo(gui, clear.rect().center())
    position = view.mapFromScene(proxy.mapToScene(center))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert data["value"] == (None, 2.0)
    gui.value = None
    gui.change_type(1)
    gui.value = (3.0, 4.0)
    assert gui.param_type == "tuple" and data["value"] == (3.0, 4.0)


def _check_param(gui, gui_name, value):
    if gui_name == "ArrayGui":
        assert_allclose(gui.value, value), f"Expected {value}, got {gui.value}"
    elif gui_name == "DataFrameGui":
        assert gui.value.equals(value), f"Expected {value}, got {gui.value}"
    elif gui_name == "CallableGui":
        expected_func, _ = evaluate_function_code(value)
        assert gui.value() == expected_func(), (
            f"Expected {expected_func()}, got {gui.value()}"
        )
    else:
        assert gui.value == value, f"Expected {value}, got {gui.value}"


@pytest.mark.parametrize("gui_name", list(gui_mapping.keys()))
def test_param_gui_round_trip(qtbot, gui_name, parameter_values, parameter_values_alt):
    """Each widget loads, stores, clears and clamps its parameter value."""
    gui_class = getattr(parameter, gui_name)
    gui_parameters = list(inspect.signature(gui_class).parameters) + list(
        inspect.signature(Param).parameters
    )
    kwargs = {key: value for key, value in gui_kwargs.items() if key in gui_parameters}
    parameters = {key: parameter_values[value] for key, value in gui_mapping.items()}
    gui = gui_class(data=parameters, name=gui_name, **kwargs)
    qtbot.addWidget(gui)
    _check_param(gui, gui_name, parameters[gui_name])

    new_param = parameter_values_alt[gui_mapping[gui_name]]
    gui.value = new_param
    _check_param(gui, gui_name, new_param)
    gui.value = None
    assert parameters[gui_name] is None

    if "max_val" in gui_parameters:
        size = 2 if gui_name == "DualTupleGui" else 1

        def as_value(number):
            return (number,) * size if size == 2 else number

        gui.value = as_value(1000)
        assert parameters[gui_name] == as_value(kwargs["max_val"])
        gui.value = as_value(-1000)
        assert parameters[gui_name] == as_value(kwargs["min_val"])
    if gui_name in ("IntGui", "FloatGui"):
        # Without limits, values like defaults of mne functions are kept
        values = [2048, -1] + ([float("inf"), 1e-6] if gui_name == "FloatGui" else [])
        data = {f"value{index}": value for index, value in enumerate(values)}
        for key, value in data.items():
            gui = gui_class(data=data, name=key)
            qtbot.addWidget(gui)
            assert gui.value == value


def test_array_gui_value_conversion(qtbot):
    """ArrayGui applies dtype, evaluates expressions and rejects bad input."""
    data = {"arr": np.zeros((2, 2), dtype=float)}
    gui = parameter.ArrayGui(data=data, name="arr", dtype=int)
    qtbot.addWidget(gui)
    assert gui.value.dtype == np.dtype(int)
    assert gui._table_model.setData(gui._table_model.index(0, 0), "3.7")
    assert gui.value[0, 0] == 3
    gui._expr_edit.setText("np.array([[1.8, 2.2]])")
    gui._on_expr_changed()
    assert_allclose(gui.value, np.array([[1, 2]]))
    assert gui.value.dtype == np.dtype(int)
    for text in ("array([1, 2])", "1, 2"):
        gui._expr_edit.setText(text)
        gui._on_expr_changed()
        assert gui.value.tolist() == [1, 2]

    gui = parameter.ArrayGui(data=data, name="arr", none_select=True)
    qtbot.addWidget(gui)
    gui.set_param("np.ones((4, 5))")
    assert_allclose(gui.value, np.ones((4, 5)))
    gui.value = "np.ones((2, 3))"
    assert_allclose(gui.value, np.ones((2, 3)))
    gui.value = "not_a_valid_expression("
    assert gui.value is None
    gui = parameter.ArrayGui(data=data, name="arr", none_select=False)
    qtbot.addWidget(gui)
    gui.value = "not_a_valid_expression("
    assert_allclose(gui.value, np.empty((0, 0)))

    with pytest.raises(ValueError, match="at most 10 dimensions"):
        parameter.ArrayGui(data={"arr": np.zeros((1,) * 11)}, name="arr")


def test_evaluate_function_code():
    func, error = evaluate_function_code("def foo(x):\n    return x + 1\n")
    assert error is None
    assert func(2) == 3

    func, error = evaluate_function_code("def broken(:\n")
    assert func is None
    assert "Syntax error" in error

    func, error = evaluate_function_code("x = 1\n")
    assert func is None
    assert "No top-level function" in error

    func, error = evaluate_function_code("")
    assert func is None
    assert "No code entered" in error

    func, error = evaluate_function_code(
        "def foo(x):\n    return x + 1\n\n\ndef bar(x):\n    return x * 2\n"
    )
    assert func is None
    assert "Only one function/class definition is allowed" in error


def test_callable_gui_stores_code(qtbot):
    """Valid code is evaluated and persisted; broken code stores None."""
    data = {"func": "def foo(x):\n    return x + 1\n"}
    gui = CallableGui(data=data, name="func", none_select=True)
    qtbot.addWidget(gui)
    assert gui.value(1) == 2

    gui.editor.setPlainText("def bar(x):\n    return x * 2\n")
    gui._on_widget_changed()
    assert gui.value(3) == 6
    assert data["func"] == "def bar(x):\n    return x * 2\n"

    gui.editor.setPlainText("def broken(:\n")
    gui._on_widget_changed()
    assert gui.value is None
    assert data["func"] is None


def test_label_gui(qtbot, ct, tmp_path, monkeypatch):
    """The label dialog opens, keeps labels unknown to the subject and reopens."""
    subjects = Path(__file__).parent / "tiny_bids/derivatives/test-data/subjects"
    subject_dir = tmp_path / "subjects" / "fsaverage"
    for name in ("label", "surf"):
        copytree(subjects / "fsaverage" / name, subject_dir / name)
    (subject_dir / "mri").mkdir()
    mne.Label([0, 1], hemi="lh", subject="fsaverage").save(
        subject_dir / "label" / "lh.custom.label"
    )
    ct.subjects_dir = subject_dir.parent
    gui = parameter.LabelGui(
        data=ct, name="conditions", function_name="test_evokeds", default=[]
    )
    qtbot.addWidget(gui)
    gui.show()
    gui.value = ["lh.custom-lh", "insula-lh", "missing-lh", "insula-lh"]
    from mne_nodes.gui.parameter import label_picker

    monkeypatch.setattr(label_picker, "LabelPicker", MagicMock())

    for closing in ("reject", "hide"):
        gui.show()
        gui.show_dialog()
        dialog = gui._dialog
        assert not dialog.isModal()
        qtbot.waitUntil(lambda dialog=dialog: bool(dialog.labels))
        # The brain window opens after a message and only once.
        label_picker.LabelPicker.reset_mock()
        dialog._open_picker()
        dialog._open_picker()
        assert not dialog.busy_overlay.isHidden()
        qtbot.waitUntil(lambda dialog=dialog: dialog.picker is not None)
        assert dialog.busy_overlay.isHidden()
        dialog.picker.show_selected.assert_called_with(dialog.selected)
        dialog.picker.isclosed.return_value = False
        dialog._open_picker()
        label_picker.LabelPicker.assert_called_once()
        dialog.picker.show_window.assert_called_once()
        dialog.picker.isclosed.return_value = True
        # Labels read for a subject that is no longer chosen are ignored.
        dialog._labels_loaded("previous", {})
        assert dialog.subject == "fsaverage"
        # Duplicates of earlier versions are removed.
        assert len(dialog.selected) == len(set(dialog.selected))
        # Labels of other parcellations stay selected and are not doubled.
        for name in ("Other", "aparc"):
            dialog.parcellation_cmbx.setCurrentIndex(
                dialog.parcellation_cmbx.findData(name)
            )
        assert {"lh.custom-lh", "missing-lh"} <= set(dialog.selected)
        assert "insula-lh" in dialog.available
        dialog.filter.setText("insula")
        assert dialog.available == ["insula-lh", "insula-rh"]
        dialog.available_list.clear_all()
        assert "insula-lh" not in dialog.selected
        assert "missing-lh" in dialog.selected
        dialog.available_list.select_all()
        dialog._toggle_label("insula-rh")
        dialog._toggle_label(closing)
        if closing == "hide":
            dialog.selected_list.clear_all()
            assert dialog.selected == []
            dialog._toggle_label(closing)
        dialog.reject() if closing == "reject" else gui.hide()
        assert gui._dialog is None
        if closing == "reject":
            assert gui.value == ["lh.custom-lh", "missing-lh", "insula-lh", "reject"]
    assert gui.value == ["hide"]


@pytest.mark.native_window
def test_label_picker(qtbot, monkeypatch):
    """Clicks on the brain report the label there, dragging it does not."""
    import pyvista

    from mne_nodes.gui.parameter.label_picker import LabelPicker
    from tests.conftest import tiny_derivatives_root

    # Set in CI, where brains would not be interactive then
    monkeypatch.setattr(pyvista, "OFF_SCREEN", False)
    subjects_dir = tiny_derivatives_root / "subjects"
    labels = mne.read_labels_from_annot("fsaverage", subjects_dir=subjects_dir)
    clicked = []
    with mne.viz.use_3d_backend("pyvistaqt"):
        picker = LabelPicker("fsaverage", subjects_dir, "inflated", clicked.append)
    picker.set_labels("aparc", labels)
    picker.show_surface("white")
    picker.set_labels("aparc", labels)
    picker.show_view("lateral", hemi="lh")
    interactor = picker.plotter.iren.interactor
    width, height = interactor.GetRenderWindow().GetSize()
    center = (width // 2, height // 2)

    def click(start, end):
        interactor.SetEventInformation(*start)
        interactor.InvokeEvent("LeftButtonPressEvent")
        interactor.SetEventInformation(*end)
        interactor.InvokeEvent("LeftButtonReleaseEvent")

    click(center, (center[0] + 40, center[1]))
    click((1, 1), (1, 1))
    assert clicked == []
    click(center, center)
    assert len(clicked) == 1 and clicked[0].endswith("-lh")
    # Changing the labels replaces them, and changing back shows the same again.
    picker.show_selected(clicked)
    before = picker.screenshot()
    picker.set_labels("one label", labels[:1])
    picker.show_selected(clicked)
    assert [len(annots) for annots in picker._annots.values()] == [1, 1]
    assert not np.array_equal(picker.screenshot(), before)
    picker.set_labels("aparc", labels)
    picker.show_selected(clicked)
    assert_allclose(picker.screenshot(), before, atol=2)
    window = picker.plotter.window()
    window.showMinimized()
    picker.show_window()
    assert not window.isMinimized()
    picker.close()
    assert picker.isclosed()


def test_path_gui_folders(qtbot, monkeypatch):
    """Parameters named like a folder ask for one; canceling keeps the value."""
    from mne_nodes.gui.parameter import path_gui

    chosen = ["folder", ""]
    monkeypatch.setattr(
        path_gui.compat, "getexistingdirectory", lambda *args: chosen.pop(0)
    )
    gui = parameter.PathGui(data={}, name="output_dir", default=None, none_select=True)
    qtbot.addWidget(gui)
    for _ in range(2):
        gui._pick_path()
        assert gui.value == Path("folder")
    assert not chosen
    gui = parameter.PathGui(data={}, name="fname", default=None, none_select=True)
    qtbot.addWidget(gui)
    assert gui.pick_mode == "file"


def test_parameter_form(qtbot):
    """The form edits a dictionary with the widgets for type hints."""
    hints = {
        "l_freq": float | None,
        "method": Literal["mean", "median"] | str,
        "ch_types": Sequence[Literal["eeg", "mag"]],
        "window": tuple[float | None, float | None],
        "tags": pd.DataFrame | dict[str, int],
        "other": Callable | None,
    }
    defaults = [None, "mean", ["eeg"], (None, 0.0), {}, None]
    configs = {
        name: {**hint_config(hint), "default": default}
        for (name, hint), default in zip(hints.items(), defaults, strict=True)
    }
    assert [config["gui"] for config in configs.values()] == [
        "FloatGui",
        "ComboGui",
        "CheckListGui",
        "DualTupleGui",
        "MultiTypeGui",
        "CallableGui",
    ]
    assert configs["l_freq"]["none_select"] and configs["method"]["editable"]
    assert hint_config(Any) is None
    assert hint_config(vars(typing)["List"])["gui"] == "ListGui"
    assert hint_config(list | str, {"list": None})["gui"] == "StringGui"

    # Any mutable mapping can hold the values, not only a dictionary.
    data = UserDict({"l_freq": 1.0, "unknown": "kept"})
    sections = [("Filter",), ("Filter",), ("Data", "Sensors"), *[("Data", "Time")] * 3]
    parameters = [
        FormParameter(name, section, summary=f"About {name}")
        for name, section in zip(configs, sections, strict=True)
    ]
    form = ParameterForm(parameters, ParameterSource(data, configs))
    qtbot.addWidget(form)
    assert list(form.rows) == ["l_freq", "method"]
    with qtbot.waitSignal(form.parameterChanged):
        form.rows["method"].field.value = "median"
    assert data["method"] == "median"
    form.show_changed()
    assert list(form.rows) == ["l_freq", "method"]
    form.rows["method"].reset()
    form.search.setText("about window")
    form.rows["window"].field.value = (None, 1.0)
    assert data == {"l_freq": 1.0, "unknown": "kept", "window": (None, 1.0)}
