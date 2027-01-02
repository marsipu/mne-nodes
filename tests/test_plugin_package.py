"""Distribution-ready saving and installed-plugin discovery/management."""

import base64
import json
import os
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from dataclasses import replace
from pathlib import Path
from shutil import copy2
from types import ModuleType
from unittest.mock import Mock

import pytest
from build import ProjectBuilder
from packaging.metadata import Metadata

import mne_nodes
from mne_nodes import plugin_check
from mne_nodes.backend import public_plugins
from mne_nodes.backend.controller import Controller
from mne_nodes.backend.package_utils import (
    find_plugin_entry_point,
    get_plugin_entry_points,
    package_commands,
    unload_plugin_modules,
)
from mne_nodes.backend.plugin_package import (
    PluginPackageMetadata,
    create_plugin_folder,
    create_plugin_package,
    find_plugin_config,
    get_plugin_source,
    has_distribution_prefix,
    missing_plugin_requirements,
)

CODE = "def transform(value, scale=2):\n    return value * scale\n"
CONFIG = {
    "transform": {"inputs": {}, "outputs": {}, "parameters": {}, "target": "file"}
}


@pytest.fixture
def package_metadata():
    return PluginPackageMetadata(
        distribution_name="mne-nodes_packaging-fixture",
        description='A plugin with "quoted" metadata.',
        author="Test contributors",
        author_email="test@example.org",
        repository_url="https://example.org/plugins",
        license_expression="BSD-3-Clause",
        dependencies=("mne>=1.10",),
    )


def _register(monkeypatch, tmp_path, distribution_name, entry_name, module_name):
    """Make a real importlib EntryPoint backed by temporary dist-info."""
    dist_info = tmp_path / f"{distribution_name.replace('-', '_')}-0.1.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: {distribution_name}\nVersion: 0.1.0\n",
        encoding="utf-8",
    )
    (dist_info / "entry_points.txt").write_text(
        f"[mne_nodes.plugins]\n{entry_name} = {module_name}\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    return find_plugin_entry_point(distribution_name, entry_name)


@pytest.mark.parametrize(
    "changes",
    [
        {"distribution_name": "invalid name"},
        {"version": "not-a-version"},
        {"description": ""},
        {"author": ""},
        {"license_expression": ""},
        {"license_expression": "not-an-spdx-license"},
        {"license_expression": "Apache-2.0", "license_text": ""},
        {"dependencies": ("not a requirement?",)},
        {"dependencies": ("example @ https://example.org/package.whl",)},
    ],
)
def test_invalid_metadata_does_not_create_files(tmp_path, package_metadata, changes):
    before = set(tmp_path.iterdir())
    with pytest.raises(ValueError):
        create_plugin_package(
            tmp_path,
            "packaging_fixture",
            CODE,
            CONFIG,
            replace(package_metadata, **changes),
        )
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("mne-nodes_example", True),
        ("MNE_Nodes-example", True),
        ("mne-nodes", False),
        ("mne-nodesexample", False),
        ("example_mne-nodes_example", False),
    ],
)
def test_distribution_prefix(name, expected):
    assert has_distribution_prefix(name) is expected


@pytest.mark.parametrize("license_expression", ["BSD-3-Clause", "MIT", "Apache-2.0"])
def test_project_metadata_and_resources(tmp_path, package_metadata, license_expression):
    info = replace(
        package_metadata,
        license_expression=license_expression,
        license_text="Custom license text"
        if license_expression == "Apache-2.0"
        else "",
    )
    config = create_plugin_package(tmp_path, "packaging_fixture", CODE, CONFIG, info)
    project = tomllib.loads((tmp_path / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["name"] == info.distribution_name
    assert project["project"]["version"] == "0.1.0"
    assert project["project"]["description"] == info.description
    assert project["project"]["license"] == license_expression
    assert project["project"]["license-files"] == ["LICENSE"]
    assert project["project"]["dependencies"] == ["mne-nodes", "mne>=1.10"]
    assert project["project"]["entry-points"]["mne_nodes.plugins"] == {
        "packaging_fixture": "mne_nodes_packaging_fixture"
    }
    assert json.loads(config.read_text(encoding="utf-8")) == {
        "format_version": 1,
        "transform": {},
    }
    assert (
        config.parent.joinpath("packaging_fixture.py").read_text(encoding="utf-8")
        == CODE
    )
    workflow = tmp_path / ".github" / "workflows" / "release.yml"
    workflow_text = workflow.read_text(encoding="utf-8")
    assert "gh release upload" in workflow_text
    # Without the author's opt-in, nothing is uploaded to PyPI.
    assert "if: vars.PUBLISH_TO_PYPI == 'true'" in workflow_text
    # Public plugins are only released if they pass the test.
    assert "uses: ./.github/workflows/test.yml" in workflow_text
    workflow_text = workflow.with_name("test.yml").read_text(encoding="utf-8")
    assert "mne_nodes.plugin_check" in workflow_text
    assert "workflow_call:" in workflow_text
    assert (
        "Custom license text" in (tmp_path / "LICENSE").read_text()
        if (license_expression == "Apache-2.0")
        else info.author in (tmp_path / "LICENSE").read_text()
    )


@pytest.mark.parametrize(
    "conflict", ["pyproject.toml", "README.md", "LICENSE", ".gitignore"]
)
def test_existing_project_is_never_overwritten(tmp_path, package_metadata, conflict):
    original = tmp_path / conflict
    original.write_text("original", encoding="utf-8")
    before = set(tmp_path.iterdir())
    with pytest.raises(FileExistsError):
        create_plugin_package(
            tmp_path, "packaging_fixture", CODE, CONFIG, package_metadata
        )
    assert original.read_text() == "original"
    assert set(tmp_path.iterdir()) == before


def test_package_build_install_and_entry_point_round_trip(
    ct, tmp_path, package_metadata, monkeypatch
):
    """Build from an sdist without Git, install a wheel and run its plugin."""
    source = tmp_path / "source"
    create_plugin_package(source, "packaging_fixture", CODE, CONFIG, package_metadata)
    artifacts = tmp_path / "dist"
    sdist = Path(ProjectBuilder(str(source)).build("sdist", str(artifacts)))
    unpacked = tmp_path / "unpacked"
    with tarfile.open(sdist) as archive:
        archive.extractall(unpacked, filter="data")
    (archive_root,) = unpacked.iterdir()
    sdist_metadata = Metadata.from_email((archive_root / "PKG-INFO").read_bytes())
    wheel = Path(ProjectBuilder(str(archive_root)).build("wheel", str(artifacts)))
    with zipfile.ZipFile(wheel) as archive:
        assert (
            "mne_nodes_packaging_fixture/packaging_fixture_config.json"
            in archive.namelist()
        )
        assert any(
            name.endswith(".dist-info/licenses/LICENSE") for name in archive.namelist()
        )
        wheel_metadata = archive.read(
            next(
                name
                for name in archive.namelist()
                if name.endswith(".dist-info/METADATA")
            )
        ).decode()
        assert "License-Expression: BSD-3-Clause" in wheel_metadata
        assert "Requires-Dist: mne-nodes" in wheel_metadata
        assert Metadata.from_email(wheel_metadata).version == sdist_metadata.version
    target = tmp_path / "installed"
    result = subprocess.run(
        package_commands("install", "--no-deps", "--target", str(target), str(wheel))[
            0
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    monkeypatch.syspath_prepend(str(target))
    module_name = "mne_nodes_packaging_fixture"
    assert module_name not in sys.modules
    registrations = get_plugin_entry_points()
    assert any(entry.name == "packaging_fixture" for entry in registrations)
    assert module_name not in sys.modules
    monkeypatch.setitem(sys.modules, module_name, None)
    sys.modules.pop(module_name)
    monkeypatch.setitem(sys.modules, f"{module_name}.packaging_fixture", None)
    sys.modules.pop(f"{module_name}.packaging_fixture")
    ct.load_plugin_entry_point(package_metadata.distribution_name, "packaging_fixture")
    plugin = ct.plugins["packaging_fixture"]
    assert plugin.transform(3) == 6
    saved_meta = ct.get("plugin_meta")["packaging_fixture"]
    assert saved_meta["plugin_type"] == "entry_point"
    assert saved_meta["distribution_name"] == package_metadata.distribution_name
    assert saved_meta["entry_point_name"] == "packaging_fixture"
    assert get_plugin_source(ct.plugin_paths("packaging_fixture")).installed
    ct.reload_plugins("packaging_fixture")
    assert ct.plugins["packaging_fixture"] is not plugin
    assert ct.plugins["packaging_fixture"].transform(3) == 6
    ct.disable_plugin("packaging_fixture")
    assert "packaging_fixture" not in ct.plugins
    ct.enable_plugin("packaging_fixture")
    assert ct.plugins["packaging_fixture"].transform(4) == 8
    ct.remove_plugin("packaging_fixture")
    ct.set_dict_value("plugin_meta", "packaging_fixture", saved_meta)
    ct.load_recent_plugins()
    assert ct.plugins["packaging_fixture"].transform(5) == 10


def test_missing_plugin_requirements(tmp_path, package_metadata):
    """The standalone application warns about packages it does not include."""
    code = (
        "import json\nimport helper\nimport numpy as np\n"
        "from not_installed_package.sub import f\n\n" + CODE
    )
    config = create_plugin_folder(tmp_path, "folder_fixture", code, CONFIG)
    (config.parent / "helper.py").write_text("", encoding="utf-8")
    assert find_plugin_config(tmp_path / "folder_fixture") == config
    # Standard library, local and installed modules are available.
    assert missing_plugin_requirements(config) == ["not_installed_package"]

    metadata = replace(
        package_metadata,
        dependencies=("numpy>=1", "numpy>=999", "not-installed-package"),
    )
    project = tmp_path / "project"
    config = create_plugin_package(project, "package_fixture", CODE, CONFIG, metadata)
    assert find_plugin_config(project) == config
    missing = missing_plugin_requirements(config)
    assert missing[0].startswith("numpy>=999 (available: ")
    assert missing[1:] == ["not-installed-package"]


def test_entry_point_lookup_and_validation(ct, tmp_path, monkeypatch):
    first = _register(monkeypatch, tmp_path, "first-dist", "shared", "first_module")
    second = _register(monkeypatch, tmp_path, "second-dist", "shared", "second_module")
    assert first.module == "first_module"
    assert second.module == "second_module"
    assert first.module not in sys.modules
    assert second.module not in sys.modules
    assert find_plugin_entry_point("FIRST_dist", "shared").module == "first_module"
    with pytest.raises(LookupError, match="found 0"):
        find_plugin_entry_point("absent", "shared")

    # Broken or non-module entry points must not be registered.
    _register(
        monkeypatch, tmp_path, "broken-dist", "broken", "missing_test_plugin_module"
    )
    before = ct.get("plugin_meta").copy()
    with pytest.raises(ModuleNotFoundError):
        ct.load_plugin_entry_point("broken-dist", "broken")
    assert ct.get("plugin_meta") == before
    (tmp_path / "nonmodule_plugin.py").write_text("VALUE = 42\n", encoding="utf-8")
    _register(
        monkeypatch, tmp_path, "nonmodule-dist", "nonmodule", "nonmodule_plugin:VALUE"
    )
    monkeypatch.setitem(sys.modules, "nonmodule_plugin", None)
    sys.modules.pop("nonmodule_plugin")
    with pytest.raises(TypeError, match="must reference a module"):
        ct.load_plugin_entry_point("nonmodule-dist", "nonmodule")
    assert "nonmodule" not in ct.plugins


@pytest.fixture
def installed_entry(tmp_path, monkeypatch):
    """Provide one real registration, without involving machine-installed plugins."""
    config = tmp_path / "discovery_plugin_config.json"
    config.write_text(json.dumps(CONFIG), encoding="utf-8")
    (tmp_path / "discovery_plugin.py").write_text(
        "from pathlib import Path\n"
        "PLUGIN_NAME = 'discovered'\n"
        f"CONFIG_PATH = Path({str(config)!r})\n"
        "def transform(value):\n    return value * 2\n",
        encoding="utf-8",
    )
    entry = _register(
        monkeypatch, tmp_path, "discovered-dist", "discovery-entry", "discovery_plugin"
    )
    monkeypatch.delitem(sys.modules, "discovery_plugin", raising=False)
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_plugin_entry_points", lambda: [entry]
    )
    yield entry
    sys.modules.pop("discovery_plugin", None)


def test_installed_plugin_discovery_respects_disable(settings, installed_entry):
    controller = Controller(settings=settings)
    assert controller.plugins["discovered"].transform(3) == 6
    meta = controller.get("plugin_meta")["discovered"]
    assert meta["distribution_name"] == "discovered-dist"
    assert meta["entry_point_name"] == "discovery-entry"
    assert controller.plugin_node_count("discovered") == 1
    controller.discover_installed_plugins()
    records = controller.installed_plugins.values()
    assert [r.get("plugin_name") for r in records].count("discovered") == 1
    controller.disable_plugin("discovered")
    controller.discover_installed_plugins()
    assert "discovered" not in controller.plugins
    restarted = Controller(settings=settings)
    assert "discovered" not in restarted.plugins
    assert "discovered" in restarted.get("plugin_meta")
    assert restarted.plugin_node_count("discovered") == 1
    restarted.enable_plugin("discovered")
    assert restarted.plugins["discovered"].transform(2) == 4


@pytest.mark.parametrize(
    ("name", "package", "test", "problem"),
    [
        ("mne-nodes_good", "mne-nodes_good", "mne_nodes.plugin_check", None),
        ("other", "mne-nodes_good", "mne_nodes.plugin_check", "repository 'other'"),
        ("mne-nodes_good", "other", "mne_nodes.plugin_check", "package 'other'"),
        ("mne-nodes_good", "mne-nodes_good", "pytest", "has not passed"),
        ("mne-nodes_good", "mne-nodes_good", None, "has not passed"),
    ],
)
def test_public_repositories_need_name_and_test(
    monkeypatch, name, package, test, problem
):
    """Only tested commits of public repositories with a valid name are installed."""
    url = f"https://github.com/owner/{name}"

    def fetch(path):
        if path.endswith(name):
            return {"name": name, "default_branch": "main", "html_url": url}
        if "/runs?" in path:
            return {"workflow_runs": [{"head_sha": "abc"}]} if test else None
        assert path.endswith("?ref=abc")
        text = test if "test.yml" in path else f"[project]\nname = '{package}'"
        return {"content": base64.b64encode(text.encode()).decode()}

    monkeypatch.setattr(public_plugins, "_fetch", fetch)
    source, found = public_plugins.find_tested_plugin(f"{url}.git")
    if problem is None:
        assert (source, found) == (f"git+{url}@abc", None)
    else:
        assert problem in found
    # Private repositories are not visible and not checked.
    monkeypatch.setattr(public_plugins, "_fetch", lambda path: None)
    assert public_plugins.find_tested_plugin(url) == (f"git+{url}", None)


def test_removed_plugin_stays_removed(ct, installed_entry, tmp_path):
    """Discovery adds an installed plugin again only if the user asks for it."""
    ct.load_recent_plugins()
    assert "discovered" in ct.plugins
    other = tmp_path / "other.json"
    ct.flush()
    other.write_bytes(ct.config_path.read_bytes())

    ct.remove_plugin("discovered")
    ct.discover_installed_plugins()
    assert "discovered" not in ct.plugins
    assert "discovered" not in ct.get("plugin_meta")
    ct.flush()
    removed_from = ct.config_path
    # Another pipeline keeps the plugin, also when switching between them.
    ct.load_config(other)
    assert "discovered" in ct.plugins
    ct.load_config(removed_from)
    assert "discovered" not in ct.plugins
    assert "transform" not in ct.function_meta

    ct.restore_plugin("discovered")
    assert ct.plugins["discovered"].transform(2) == 4
    # Loading the plugin from its folder adds it again as well.
    ct.remove_plugin("discovered")
    ct.load_plugin_path(tmp_path / "discovery_plugin_config.json")
    assert ct.get("removed_plugins") == []
    # Installing an uninstalled plugin again adds it, too.
    ct.remove_plugin("discovered", remember=False)
    ct.discover_installed_plugins()
    assert "discovered" in ct.plugins


def test_discovery_preserves_path_registration(ct, installed_entry, monkeypatch):
    ct.load_plugin_path(Path(sys.path[0]) / "discovery_plugin_config.json")
    original = ct.get("plugin_meta")["discovered"].copy()
    ct.discover_installed_plugins()
    assert ct.get("plugin_meta")["discovered"] == original

    # On a device without the plugin folder, its installed package is used.
    ct.settings.set("plugin_config", {})
    ct._unload_plugin_session("discovered")
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input",
        lambda *args, **kwargs: pytest.fail("The folder must not be requested."),
    )
    ct.load_recent_plugins()
    assert ct.plugins["discovered"].transform(3) == 6
    assert ct.get("plugin_meta")["discovered"]["plugin_type"] == "entry_point"


def test_installed_plugin_errors_do_not_block_others(
    ct, installed_entry, tmp_path, monkeypatch
):
    broken = _register(
        monkeypatch, tmp_path, "broken-dist", "broken-entry", "missing_plugin_code"
    )
    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_plugin_entry_points",
        lambda: [broken, installed_entry],
    )
    # Plugins from PyPI need a name with the prefix, those from folders don't.
    info = tmp_path / "discovered_dist-0.1.0.dist-info"
    (info / "INSTALLER").write_text("pip\n")
    ct.discover_installed_plugins()
    assert "discovered" not in ct.plugins
    record = ct.installed_plugins["discovered-dist:discovery-entry"]
    assert "doesn't start with" in record["error"]
    (info / "direct_url.json").write_text('{"url": "file:///plugin", "dir_info": {}}')
    ct.discover_installed_plugins()
    assert "discovered" in ct.plugins
    assert (
        "ModuleNotFoundError"
        in ct.installed_plugins["broken-dist:broken-entry"]["error"]
    )
    ct.flush()

    def broken_load(*args):
        raise ImportError("Plugin dependency missing")

    # A registered plugin failing at startup is reported, not raised.
    with monkeypatch.context() as patch:
        patch.setattr(Controller, "load_plugin_entry_point", broken_load)
        restarted = Controller(config_path=ct.config_path, settings=ct.settings)
    assert "discovered" not in restarted.plugins
    assert (
        "Plugin dependency missing"
        in restarted.installed_plugins["discovered-dist:discovery-entry"]["error"]
    )

    # A failed re-enable keeps the user's disabled choice.
    ct.disable_plugin("discovered")
    monkeypatch.setattr(ct, "load_recent_plugins", broken_load)
    with pytest.raises(ImportError, match="Plugin dependency missing"):
        ct.enable_plugin("discovered")
    assert "discovered" in ct.settings.get("disabled_plugins")


def test_module_plugin_reload_uses_import_name(ct, tmp_path, monkeypatch):
    plugin = ModuleType("test_import_module_name")
    config_path = tmp_path / "display_config.json"
    config_path.write_text(json.dumps(CONFIG), encoding="utf-8")
    plugin.__dict__.update(
        PLUGIN_NAME="display-name",
        CONFIG_PATH=config_path,
        PLUGIN_GITHUB="https://github.com/example/package",
        transform=lambda value: value,
    )
    monkeypatch.setitem(sys.modules, plugin.__name__, plugin)
    ct.load_plugin_module(plugin)
    assert ct.get("plugin_meta")["display-name"]["plugin_type"] == "module"
    ct.load_recent_plugins("display-name")
    assert ct.plugins["display-name"] is plugin


def test_local_package_relative_imports_and_reload(ct, tmp_path, package_metadata):
    config = create_plugin_package(
        tmp_path,
        "relative_fixture",
        "from .helper import scale\n\ndef transform(value):\n    return scale(value)\n",
        CONFIG,
        package_metadata,
    )
    helper = config.parent / "helper.py"
    helper.write_text("def scale(value):\n    return value * 2\n", encoding="utf-8")
    ct.load_plugin_path(config)
    assert ct.plugins["relative_fixture"].transform(3) == 6
    helper.write_text("def scale(value):\n    return value * 7\n", encoding="utf-8")
    ct.load_plugin_path(config)
    assert ct.plugins["relative_fixture"].transform(3) == 21
    previous = ct.plugins["relative_fixture"]
    helper.write_text("raise RuntimeError('broken update')\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="broken update"):
        ct.load_plugin_path(config)
    assert ct.plugins["relative_fixture"] is previous
    assert sys.modules[previous.__name__] is previous


def test_unload_plugin_modules_ignores_unwritable_bytecode(tmp_path, monkeypatch):
    """A read-only plugin source remains unloadable when cache deletion is denied."""
    module = ModuleType("readonly_plugin")
    module.__file__ = str(tmp_path / "readonly_plugin.py")
    monkeypatch.setitem(sys.modules, module.__name__, module)

    def deny_removal(_path):
        raise PermissionError("read-only cache")

    monkeypatch.setattr("mne_nodes.backend.package_utils.os.remove", deny_removal)

    unloaded = unload_plugin_modules(module.__name__)

    assert unloaded == {module.__name__: module}
    assert module.__name__ not in sys.modules


CHECKED_CODE = """from matplotlib import pyplot as plt


def scale(raw, factor=2.0):
    return raw.load_data().apply_function(lambda data: data * factor)


def plot_first_channel(raw):
    if not raw.get_data([0]).any():
        raise ValueError("no data")
    plt.plot(raw.get_data([0])[0])
    plt.show()


def unused(raw):
    return raw


def add_offset(raw, table):
    return raw.load_data().apply_function(lambda data: data + table["offset"])


def aggregate(raw):
    raise ValueError("Groups run")


def without_data(table):
    return table


def check_standard_data(epochs, evoked, noise_cov, ica, fwd):
    assert len(epochs) > 10 and evoked.nave == len(epochs)
    assert {"mag", "grad", "eeg"} <= set(epochs.get_channel_types())
    assert set(epochs.ch_names) == set(noise_cov.ch_names)
    assert ica.n_components_ == 5 and fwd["nsource"] > 10
"""
CHECKED_CONFIG = {
    "scale": {
        "inputs": {"raw": {}},
        "parameters": {"factor": {"gui": "FloatGui", "default": 2.0}},
        "outputs": {"raw": {}},
    },
    "plot_first_channel": {"inputs": {"raw": {}}},
    "unused": {"inputs": {"raw": {}}, "outputs": {"raw": {}}},
    "add_offset": {"inputs": {"raw": {}, "table": {}}, "outputs": {"raw": {}}},
    "aggregate": {"inputs": {"raw": {}}, "target": "group"},
    "without_data": {"inputs": {"table": {}}, "outputs": {"other": {}}},
    # Inputs with and without types
    "check_standard_data": {
        "inputs": {
            "epochs": {"types": ["epochs"]},
            "evoked": {},
            "noise_cov": {},
            "ica": {"types": ["ica"]},
            "fwd": {"types": ["forward"]},
        }
    },
}


def test_plugin_check(ct, qtbot, tmp_path, package_metadata, monkeypatch):
    """The standard test runs the pipelines of a plugin and keeps their plots."""
    from mne_nodes.gui.node.node_viewer import NodeViewer

    project = tmp_path / "project"
    config = create_plugin_package(
        project, "checked", CHECKED_CODE, CHECKED_CONFIG, package_metadata
    )
    # Registers the plugin like its installation, for other processes.
    info = project / "src" / "checked-0.1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {package_metadata.distribution_name}\n"
        "Version: 0.1.0\n"
    )
    (info / "entry_points.txt").write_text(
        "[mne_nodes.plugins]\nchecked = mne_nodes_checked\n"
    )
    ct.load_plugin_path(config)
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    viewer.load_active_graph()
    scale = viewer.add_function_node("scale")
    viewer.input_node.output(port_name="eeg").connect_to(scale.input(port_idx=0))
    viewer.store_graph()
    ct.set("bids_dataset_name", "tiny_bids")
    ct.flush()
    pipelines = project / "tests" / "pipelines"
    pipelines.mkdir(parents=True)
    copy2(ct.config_path, pipelines / "without_plot.json")
    plot = viewer.add_function_node("plot_first_channel")
    scale.output(port_name="raw").connect_to(plot.input(port_idx=0))
    viewer.store_graph()
    for name, factor in (("good", 2.0), ("failing", 0.0)):
        ct.set_parameter("factor", factor, "scale")
        ct.flush()
        copy2(ct.config_path, pipelines / f"{name}.json")
    (pipelines / "broken.json").write_text("{", encoding="utf-8")
    # Provides the table for one of the nodes from a file of the plugin
    (project / "tests" / "data").mkdir()
    (project / "tests" / "data" / "table.json").write_text('{"offset": 1}')
    (project / "tests" / "node_data.py").write_text(
        "import json\n"
        "from pathlib import Path\n\n\n"
        "def table():\n"
        "    path = Path(__file__).parent / 'data' / 'table.json'\n"
        "    return json.loads(path.read_text())\n\n\n"
        "def inputs(node):\n"
        "    return {'table': table} if node == 'add_offset' else {}\n"
    )
    # Plugins without pipelines pass, unless all nodes have to be tested.
    (tmp_path / "pyproject.toml").touch()
    assert plugin_check.main([str(tmp_path)]) == 0
    package_root = Path(mne_nodes.__file__).parents[1]
    paths = [project / "src", package_root, os.environ.get("PYTHONPATH", "")]
    output = tmp_path / "output"
    # The results of a stopped test are replaced by the next one.
    monkeypatch.setattr(plugin_check, "_start_app", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        plugin_check.main([str(project), "--output", str(output), "--all-nodes"])
    (output / "all-nodes.log").touch()
    result = subprocess.run(
        [
            *(sys.executable, "-m", "mne_nodes.plugin_check", project),
            *("--output", output, "--all-nodes"),
        ],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(map(str, paths))},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    summary = (output / "summary.md").read_text(encoding="utf-8")
    rows = {line.split()[1]: line for line in summary.splitlines() if "|" in line}
    assert "Passed" in rows["good"], result.stdout + result.stderr
    # Only plot nodes have to make plots.
    assert "Passed" in rows["without_plot"]
    assert "Nodes failed" in rows["failing"]
    assert "broken" in rows
    # Nodes in no pipeline are tested in one of their own.
    assert "| 4 | 0 | ❌ 2 nodes failed" in rows["all-nodes"]
    assert "- `aggregate`: ValueError: Groups run" in summary
    assert summary.rstrip().endswith("- `without_data`: No data for its input table")
    assert (output / "good.png").is_file()
    assert list((output / "plots" / "good").rglob("*_plot.png"))
    assert not (output / "plots" / "failing").exists()
