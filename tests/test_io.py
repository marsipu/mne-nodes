import json
import subprocess
import sys
from datetime import UTC, date, datetime, time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mne_nodes.backend.io import (
    TypedJSONEncoder,
    date_format,
    datetime_format,
    load_json,
    load_json_progress,
    time_format,
    type_json_hook,
)
from mne_nodes.backend.settings import Settings, settings_config


def test_json_serialization(parameter_values):
    """Test if JSON serialization works as expected."""
    # Add nested dict with possible extra types
    # ToDo: Add ParameterGui for array (nested TableView)
    parameter_values.update(
        {
            "array": np.array([[1, 2, 3], [4, 5, 6]]),
            "date": date(2000, 1, 1),
            "time": time(12, 30, 15),
        }
    )
    serialized = json.dumps(parameter_values, indent=4, cls=TypedJSONEncoder)
    deserialized = json.loads(serialized, object_hook=type_json_hook)
    # Check if the deserialized values match the original ones
    for key, value in parameter_values.items():
        assert key in deserialized, f"Key {key} not found in deserialized JSON"
        if isinstance(value, np.ndarray):
            np.testing.assert_allclose(deserialized[key], value)
        elif isinstance(value, pd.DataFrame):
            assert deserialized[key].equals(value), (
                f"Value mismatch for key {key}: {deserialized[key]} != {value}"
            )
        else:
            assert deserialized[key] == value, (
                f"Value mismatch for key {key}: {deserialized[key]} != {value}"
            )
        # Check if the type is preserved
        assert isinstance(deserialized[key], type(value)), (
            f"Type mismatch for key {key}"
        )


def test_settings(parameter_values):
    """Test if (Q)Settings work as expected.

    qtbot is needed to initialize the QApplication.
    """
    settings = Settings()
    for name, details in settings_config.items():
        assert settings.default(name) == details["default"]
        settings.remove(name)
        assert settings.get(name) == details["default"]
    for k, v in parameter_values.items():
        if k not in ["int", "float", "string", "bool", "tuple", "path"]:
            continue
        settings.set(k, v)
        value = settings.get(k)
        # Check if the value is set correctly
        assert value == v, f"Expected {v} for key {k}, got {value}"
        # Check if the type is preserved
        assert isinstance(value, type(v)), f"Type mismatch for key {k}"
        # Check if unsupported types raise an error (e.g. for dicts)
        with pytest.raises(TypeError):
            settings.set("unsupported_type", Settings)
        # Check, if None is handled correctly
        settings.set("none_type", None)
        assert settings.get("none_type") is None, "Expected None for 'none_type' key"


_SETTINGS_WRITER = """
import sys
from mne_nodes.backend.settings import Settings

settings = Settings()
for value in range(20):
    settings.set(sys.argv[1], value)
    assert settings.get(sys.argv[1]) == value
"""


def test_settings_lock_multi_process(tmp_path, monkeypatch):
    """Concurrent processes writing settings must not lose each other's keys."""
    monkeypatch.setenv("MNENODES_SETTINGS_DIR", str(tmp_path))
    keys = [f"concurrent_key_{idx}" for idx in range(4)]
    processes = [
        subprocess.Popen([sys.executable, "-c", _SETTINGS_WRITER, key]) for key in keys
    ]
    for proc in processes:
        assert proc.wait(timeout=60) == 0, (
            f"Settings writer exited with {proc.returncode}"
        )
    stored = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert {key: stored.get(key) for key in keys} == dict.fromkeys(keys, 19)


def _assert_no_none_keys(value):
    if isinstance(value, dict):
        assert None not in value
        for nested in value.values():
            _assert_no_none_keys(nested)
    elif isinstance(value, list):
        for nested in value:
            _assert_no_none_keys(nested)


@pytest.mark.parametrize("gui_loading", [False, True])
def test_load_json_progress(tmp_path, qtbot, monkeypatch, gui_loading):
    """Native JSON values (incl. nulls) and typed special values are restored."""
    native = {
        "int": 7,
        "float": 1.25,
        "string": "hello",
        "bool": True,
        "none": None,
        "list": [1, 2.5, "x", False, None],
        "parameters": {"plot_raw": {"scalings": None, "title": None}},
        "nested": [{"a": None}, {"b": [1, None, 3]}],
        "outer": {"first": {"x": 1}, "second": {"y": None}, "third": {"z": {"k": 42}}},
    }
    special = {
        "tuple": {"tuple_type": [1, 2, 3]},
        "set": {"set_type": [1, 2, 3]},
        "path": {"path_type": str(Path("some") / "relative" / "path.txt")},
        "datetime": {
            "datetime_type": datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC).strftime(
                datetime_format
            )
        },
        "date": {"date_type": date(2024, 1, 2).strftime(date_format)},
        "time": {"time_type": time(3, 4, 5).strftime(time_format)},
        "array": {"numpy_array_type": [[1, 2], [3, 4]]},
    }
    file_path = tmp_path / "config.json"
    file_path.write_text(json.dumps(native | special), encoding="utf-8")

    progress_values = []
    if gui_loading:
        monkeypatch.setattr("mne_nodes.gui_mode", True)
        loaded = load_json(file_path)
    else:
        loaded = load_json_progress(file_path, progress_values.append)
        assert progress_values[-1] == 100
        assert len(progress_values) <= 101
    _assert_no_none_keys(loaded)
    for key, value in native.items():
        assert loaded[key] == value
        assert type(loaded[key]) is type(value)
    expected = {
        "tuple": (1, 2, 3),
        "set": {1, 2, 3},
        "path": Path("some") / "relative" / "path.txt",
        "datetime": datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC),
        "date": date(2024, 1, 2),
        "time": time(3, 4, 5),
    }
    for key, value in expected.items():
        assert loaded[key] == value
        assert isinstance(loaded[key], type(value))
    np.testing.assert_array_equal(loaded["array"], np.array([[1, 2], [3, 4]]))
    assert isinstance(loaded["array"], np.ndarray)


def test_load_json_console_forces_terminal_progress_for_gui_process(
    monkeypatch, tmp_path
):
    """Piped GUI progress contains ANSI styles rather than Win32 console output."""
    monkeypatch.setenv("MNE_NODES_GUI_CONSOLE", "1")
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    file_path = tmp_path / "config.json"
    file_path.write_text('{"loaded": true}', encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from pathlib import Path; "
                "from mne_nodes.backend.io import load_json_console; "
                "assert load_json_console(Path(sys.argv[1])) == {'loaded': True}"
            ),
            str(file_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )

    assert "Loading JSON file 'config.json'" in result.stderr
    assert "100%" in result.stderr
    assert "\x1b[" in result.stderr
    assert "\u2501" in result.stderr
