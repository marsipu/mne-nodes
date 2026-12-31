import json
import subprocess
import sys
from datetime import UTC, datetime
from os import environ, mkdir
from os.path import isdir
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import pytest

import mne_nodes
from mne_nodes.logger import init_logging, logger

test_parameters = {
    "int": 2,
    "float": 5.3,
    "string": "postcentral-lh",
    "multi_type": 42,
    "bool": True,
    "dual_tuple": (3.4, 5),
    "tuple": (1, 454.33, "postcentral-lh", True),
    "combo": "b",
    "list": [1, 454.33, "postcentral-lh", True],
    "check_list": ["postcentral-lh", "insula-lh"],
    "dict": {"A": "B", "C": 58.144, "D": [1, 2, 3, 4], "E": {"A": 1, "B": 2}, 1: 123},
    "slider": 5,
    "color": "#98765432",
    "color_dict": {"C": "#98765432", 3: "#97867564"},
    "path": Path().home(),
    "array": np.arange(180).reshape(2, 3, 3, 10),
    "slice": slice(1, 10, 2),
    "dataframe": pd.DataFrame({"A": [1, 2, 3], "B": [4, 5, 6]}),
    "callable": "def foo():\n    return 42\n",
    "datetime": datetime(2000, 1, 1, 12, 0, 0, tzinfo=UTC),
}

alternative_test_parameters = {
    "int": 5,
    "float": 8.45,
    "string": "precentral-lh",
    "multi_type": 32,
    "bool": False,
    "dual_tuple": (2, 55.1),
    "tuple": (33, 2234.33, "precentral-lh", False),
    "combo": "c",
    "list": [33, 2234.33, "precentral-lh", False],
    "check_list": ["precentral-lh", "insula-rh"],
    "dict": {"B": "V", "e": 11.333, 5: [65, 3, 11], "F": {"C": 1, "D": 2}, 2: 456},
    "slider": 2,
    "color": "#12345678",
    "color_dict": {"A": "#12345678", "B": "#13243546"},
    "path": Path().home() / "test_path",
    "array": np.arange(24).reshape(2, 3, 4),
    "slice": slice(2, 20, 3),
    "dataframe": pd.DataFrame({"X": [10, 20], "Y": [30, 40]}),
    "callable": "def bar():\n    return 99\n",
    "datetime": datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC),
}

tiny_bids_root = Path(__file__).parent / "tiny_bids"
# Derivatives of tiny_bids for tests, see tiny_bids/derivatives/test-data/README.md
tiny_derivatives_root = tiny_bids_root / "derivatives" / "test-data"


def copy_tiny_bids(bids_root: Path) -> None:
    """Copy the tiny_bids recordings without the derivatives for tests."""
    copytree(
        tiny_bids_root,
        bids_root,
        dirs_exist_ok=True,
        ignore=lambda folder, names: (
            ["test-data"] if Path(folder).name == "derivatives" else []
        ),
    )


# Set to "1" to show test windows instead of rendering them offscreen.
NATIVE_WINDOWS = "MNENODES_TEST_NATIVE_WINDOWS"


def pytest_configure(config: pytest.Config) -> None:
    """Isolate settings and logging before test modules are collected."""
    from mne_nodes.backend.settings import Settings

    directory = TemporaryDirectory(prefix="mne-nodes-pytest-")
    environment = pytest.MonkeyPatch()
    previous_handlers = set(logger.handlers)
    previous_level = logger.level
    previous_filters = list(logger.filters)

    def cleanup():
        for handler in list(logger.handlers):
            if handler not in previous_handlers:
                logger.removeHandler(handler)
                handler.close()
        logger.setLevel(previous_level)
        logger.filters[:] = previous_filters
        environment.undo()
        directory.cleanup()

    config.add_cleanup(cleanup)
    config.addinivalue_line(
        "markers", "gui_mode: enable application GUI routing for this test"
    )
    environment.setattr(mne_nodes, "gui_mode", False)
    environment.setenv("MNENODES_SETTINGS_DIR", directory.name)
    environment.setenv("MNENODES_DEBUG", "true")
    # Tests of plot windows need the Qt backend.
    environment.delenv("MPLBACKEND", raising=False)
    config.addinivalue_line(
        "markers", "native_window: needs native windows, e.g. for VTK rendering"
    )
    # Render windows offscreen, also in subprocesses, so tests don't take focus.
    if environ.get(NATIVE_WINDOWS) != "1" and not environ.get("QT_QPA_PLATFORM"):
        environment.setenv("QT_QPA_PLATFORM", "offscreen")
    Settings().set("log_file_path", Path(directory.name) / "mne_nodes.log")
    init_logging(debug_mode=True)


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run native-window tests in a child process with the native Qt platform."""
    if (
        pyfuncitem.get_closest_marker("native_window") is None
        or environ.get("QT_QPA_PLATFORM") != "offscreen"
    ):
        return None
    env = {**environ, NATIVE_WINDOWS: "1"}
    env.pop("QT_QPA_PLATFORM")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", pyfuncitem.nodeid],
        check=False,
        cwd=pyfuncitem.config.rootpath,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        pytest.fail(f"Native-window run failed:\n{result.stdout}\n{result.stderr}")
    return True


@pytest.fixture(autouse=True)
def application_gui_mode(request, monkeypatch):
    """Keep application routing headless unless a test explicitly opts in."""
    enabled = request.node.get_closest_marker("gui_mode") is not None
    monkeypatch.setattr(mne_nodes, "gui_mode", enabled)


@pytest.fixture
def gui_mode(application_gui_mode, monkeypatch):
    """Opt into application dialogs and welcome-tour behavior for a GUI test."""
    monkeypatch.setattr(mne_nodes, "gui_mode", True)


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch, application_gui_mode):
    """Protect implicit Settings users and give each test a clean startup state."""
    from mne_nodes.backend.settings import Settings

    monkeypatch.setenv("MNENODES_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setenv("SUBJECTS_DIR", environ.get("SUBJECTS_DIR", ""))
    if not environ["SUBJECTS_DIR"]:
        monkeypatch.delenv("SUBJECTS_DIR")
    monkeypatch.setattr("mne_nodes.backend.controller.get_plugin_entry_points", list)
    settings = Settings()
    settings.set("log_file_path", tmp_path / "mne_nodes.log")
    return settings


@pytest.fixture
def settings(isolated_settings):
    """Fixture to create Settings with a temporary settings directory."""
    settings = isolated_settings
    settings.set("first_start", False)
    return settings


# ToDo: Create a dummy function-configuration and parameterss
def create_test_controller(settings, tmp_path, monkeypatch):
    """Create a test controller with deterministic user-interaction patches.

    This helper is reusable from test modules that need to create a Controller
    with the same mocked setup as the `ct` fixture.
    """
    from mne_nodes.backend.controller import Controller

    # Simulate user input for tests that still prompt interactively.
    def dummy_user_input(*args, **kwargs):
        input_type = kwargs.get("input_type")
        if input_type is None and len(args) > 1:
            input_type = args[1]
        if input_type == "string":
            return "test"
        if input_type == "folder":
            return tmp_path
        if input_type in ("file", "file_new"):
            return tmp_path / "test_config.json"
        raise RuntimeError(f"Unknown input type: '{input_type}' for dummy function")

    # Monkeypatch needs to be set on controller-module, since its already imported
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user_custom", lambda *args, **kwargs: True
    )
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user", lambda *args, **kwargs: True
    )
    monkeypatch.setattr("mne_nodes.backend.controller.get_user_input", dummy_user_input)
    monkeypatch.setattr(
        "mne_nodes.backend.controller.raise_user_attention",
        lambda *args, **kwargs: None,
    )
    # add bids_root to settings
    bids_root = tmp_path / "bids"
    copy_tiny_bids(bids_root)
    settings.set("bids_root", bids_root)

    # Create Controller
    controller = Controller(settings=settings)
    controller.config_path = tmp_path / "test_config.json"
    controller.set("name", "test")
    controller.ensure_ready(required=("config_path",), interactive=False)
    validation_functions_config = (
        Path(__file__).parent / "validation_functions_config.json"
    )
    controller.load_plugin_path(validation_functions_config)

    return controller


@pytest.fixture
def ct(qtbot, tmp_path, monkeypatch, settings):
    """Fixture to create a Controller with temporary config, data and subjects
    directories."""
    return create_test_controller(
        settings=settings, tmp_path=tmp_path, monkeypatch=monkeypatch
    )


@pytest.fixture
def agg_backend(monkeypatch):
    """Create Matplotlib figures without windows, also in subprocesses."""
    import matplotlib.pyplot as plt

    backend = plt.get_backend()
    monkeypatch.setenv("MPLBACKEND", "agg")
    plt.switch_backend("agg")
    yield
    plt.close("all")
    plt.switch_backend(backend)


@pytest.fixture
def parameter_values():
    """Fixture to provide a dictionary of parameter values."""
    return test_parameters


@pytest.fixture
def parameter_values_alt():
    """Fixture to provide alternative parameter values."""
    return alternative_test_parameters


def _add_nodes(viewer):
    # Create nodes
    in_node = viewer.add_input_node()
    func_node = viewer.add_function_node("test_filter")

    # Establish connection
    in_node.output(port_name="eeg").connect_to(func_node.input(port_name="raw"))

    viewer.auto_layout_nodes()
    viewer.zoom_to_nodes()


def _add_complex_nodes(viewer):
    # Create nodes
    in_node = viewer.add_input_node()
    filter_node = viewer.add_function_node("test_filter")
    epochs_node = viewer.add_function_node("test_epochs")
    evokeds_node = viewer.add_function_node("test_evokeds")
    plot_node = viewer.add_function_node("test_plot_evokeds")

    # Connect the nodes
    in_node.output(port_idx=0).connect_to(filter_node.input(port_name="raw"))
    filter_node.output(port_name="raw").connect_to(epochs_node.input(port_name="raw"))
    epochs_node.output(port_name="epochs").connect_to(
        evokeds_node.input(port_name="epochs")
    )
    evokeds_node.output(port_name="evokeds").connect_to(
        plot_node.input(port_name="evokeds")
    )

    # ToDo Next: Add source space nodes

    viewer.auto_layout_nodes()
    viewer.zoom_to_nodes()


@pytest.fixture
def nodeviewer(qtbot, ct):
    # Lazy import to avoid optional dependency issues when this fixture is unused
    from mne_nodes.gui.node.node_viewer import NodeViewer

    viewer = NodeViewer(ct)
    _add_nodes(viewer)
    qtbot.addWidget(viewer)

    return viewer


@pytest.fixture
def main_window(ct, qtbot):
    # Lazy import to avoid optional dependency issues when this fixture is unused
    from mne_nodes.gui.main_window import MainWindow

    mw = MainWindow(ct)
    mw.finalize_controller_setup()
    _add_nodes(mw.viewer)
    qtbot.addWidget(mw)

    return mw


@pytest.fixture
def test_code():
    """Fixture to provide a simple test code."""
    return (
        "def test_func1(a):\n    "
        "print('This is a test function')\n    "
        "return a ** 2\n"
        "\n"
        "def test_func2(b):\n    "
        "print('This is another test function')\n    "
        "return b + 1\n"
        "\n"
    )


@pytest.fixture
def test_script(tmp_path, test_code):
    """Fixture to create a temporary Python script with test code."""
    test_module_path = tmp_path / "test_package"
    if not isdir(test_module_path):
        mkdir(test_module_path)
    test_script_path = test_module_path / "test_module.py"
    with open(test_script_path, "w") as f:
        f.write(test_code)

    return test_script_path


@pytest.fixture
def test_plugin_config(tmp_path, test_script):
    """Fixture to create a temporary JSON configuration file for the test
    module."""
    from mne_nodes.backend.io import TypedJSONEncoder

    # Generate test configuration file
    test_config = {
        "test_func1": {
            "group": "Test",
            "plugin": "test_module",
            "thread-safe": True,
            "plot": False,
            "inputs": {"a": {"accepted_ports": ["int"], "optional": False}},
            "outputs": {"a_squared": {"accepted_ports": ["int"], "optional": False}},
            "target": "file",
            "parameters": {
                "a": {
                    "alias": "A",
                    "Group": "Test",
                    "default": 2,
                    "unit": "s",
                    "description": "This is a test parameter",
                    "gui": "IntGui",
                    "min_val": 0,
                },
                "b": {
                    "alias": "B",
                    "Group": "Test",
                    "default": 3,
                    "unit": "s",
                    "description": "This is another test parameter",
                    "gui": "FloatGui",
                    "min_val": 0.0,
                },
            },
        },
        "test_func2": {
            "group": "Test",
            "plugin": "test_module",
            "thread-safe": True,
            "plot": False,
            "inputs": {"b": {"accepted_ports": ["int"], "optional": False}},
            "outputs": {"b_plus_one": {"accepted_ports": ["int"], "optional": False}},
            "target": "file",
            "parameters": {
                "c": {
                    "alias": "C",
                    "Group": "Test",
                    "default": 4,
                    "unit": "s",
                    "description": "This is a test parameter",
                    "gui": "IntGui",
                    "min_val": 0,
                },
                "d": {
                    "alias": "D",
                    "Group": "Test",
                    "default": 5,
                    "unit": "s",
                    "description": "This is another test parameter",
                    "gui": "FloatGui",
                    "min_val": 0.0,
                },
            },
        },
    }
    test_config_path = test_script.parent / "test_module_config.json"
    with open(test_config_path, "w") as f:
        json.dump(test_config, f, indent=4, cls=TypedJSONEncoder)

    return test_config_path


@pytest.fixture
def make_plugin(tmp_path):
    """Fixture that returns a factory for creating minimal file-based plugins.

    The factory creates a ``<plugin_name>.py`` script and a matching
    ``<plugin_name>_config.json`` inside *plugin_dir* and returns
    ``(config_path, script_path)``.  Both files are written only once per
    unique *plugin_dir* / *plugin_name* combination.

    Example
    -------
    >>> def test_something(make_plugin, tmp_path):
    ...     config_path, script_path = make_plugin(tmp_path / "myplugin", "myplugin")
    """

    def _factory(plugin_dir: Path, plugin_name: str):
        plugin_dir = Path(plugin_dir)
        plugin_dir.mkdir(parents=True, exist_ok=True)
        script_path = plugin_dir / f"{plugin_name}.py"
        config_path = plugin_dir / f"{plugin_name}_config.json"
        script_path.write_text(
            "def plugin_func(value):\n    return value + 1\n", encoding="utf-8"
        )
        config_path.write_text(
            json.dumps(
                {
                    "plugin_func": {
                        "inputs": {},
                        "outputs": {},
                        "parameters": {},
                        "target": "file",
                    }
                }
            ),
            encoding="utf-8",
        )
        return config_path, script_path

    return _factory


@pytest.fixture
def basic_functions():
    return (
        "def test_function(a, b=1, c='test', d=[1,2,3]):\n"
        "    '''\n"
        "    This is a test function that adds two numbers and has other types as args.\n"
        "    '''\n"
        "    result = a + b\n"
        "    print(f'Parameters: c={c}, d={d}')\n"
        "    return result\n\n"
        "def another_function(x, flag=True):\n"
        "    '''\n"
        "    This function multiplies x by 2 if flag is True, else by 3.\n"
        "    '''\n"
        "    if flag:\n"
        "        product = x * 2\n"
        "    else:\n"
        "        product = x * 3\n"
        "    return product\n"
    )


@pytest.fixture
def basic_functions_alt():
    return (
        "def test_function(a, b=1, c='test', d=[1,2,3], e={'a': 1}):\n"
        "    '''\n"
        "    This is a test function that adds two numbers and has other types as args.\n"
        "    '''\n"
        "    result = a + b\n"
        "    print(f'Parameters: c={c}, d={d}')\n"
        "    return result\n\n"
        "def another_function(x, flag=True):\n"
        "    '''\n"
        "    This function multiplies x by 2 if flag is True, else by 3.\n"
        "    '''\n"
        "    if flag:\n"
        "        product = x * 2\n"
        "    else:\n"
        "        product = x * 3\n"
        "    return product\n"
    )


@pytest.fixture
def test_function():
    return (
        "def complex_function(raw, highpass=1, lowpass=40):\n"
        "    '''\n"
        "    This is a filter function from mne.\n"
        "    '''\n"
        "    import mne\n\n"
        "    # Apply a bandpass filter to the raw data\n"
        "    raw = mne.filter.filter_data(raw.info['sfreq'], highpass, lowpass)\n"
        "    return raw\n"
    )
