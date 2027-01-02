"""Safe editing, optional installation and Git initialization of plugins."""

import json
import shutil
import subprocess
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

import psutil
import pytest
from qtpy.QtWidgets import QDialog, QPushButton

from mne_nodes.backend.function_meta import expand_plugin_config
from mne_nodes.backend.package_utils import (
    install_local_plugin,
    install_pip_packages,
    package_commands,
    uninstall_pip_packages,
)
from mne_nodes.backend.plugin_package import (
    PluginPackageMetadata,
    PluginSource,
    copy_plugin_source,
    create_plugin_package,
    get_plugin_source,
    initialize_plugin_repository,
    plugin_source_is_installed,
)
from mne_nodes.gui.dialogs.plugin_manager import PluginManagerDlg
from mne_nodes.gui.dialogs.plugin_package_dialog import LocalPluginInstallDialog
from mne_nodes.gui.dialogs.plugin_test_dialog import PluginTestDialog
from mne_nodes.gui.dialogs.run_dialogs import ProcessDialog
from mne_nodes.gui.function_widgets import FunctionImporter

CODE = "def transform(value, scale=2):\n    result = value * scale\n    return result\n"
CONFIG = {
    "transform": {
        "inputs": {"value": {"accepted_ports": ["value"], "optional": False}},
        "outputs": {"result": {"accepted_ports": ["result"], "optional": False}},
        "parameters": {"scale": {"default": 2, "gui": "IntGui"}},
        "target": "file",
    }
}


@pytest.fixture
def info():
    return PluginPackageMetadata(
        distribution_name="mne-nodes_edit-fixture",
        description="Plugin editor fixture",
        author="Test contributors",
        license_expression="MIT",
    )


@pytest.fixture
def source(tmp_path, info):
    root = tmp_path / "plugin_project"
    config = create_plugin_package(root, "edit_fixture", CODE, CONFIG, info)
    return PluginSource(config.with_name("edit_fixture.py"), config, root, False)


@pytest.fixture
def errors(monkeypatch):
    captured = []
    for module in ("function_widgets", "dialogs.plugin_manager", "main_window"):
        monkeypatch.setattr(
            f"mne_nodes.gui.{module}.ErrorDialog.open",
            lambda self: captured.append(self.windowTitle()),
        )
    return captured


def _editors(manager):
    return manager.findChildren(FunctionImporter)


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is unavailable")
def test_git_initialization(tmp_path, info):
    root = tmp_path / "new_project"
    initialize_plugin_repository(root)

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
        )

    assert git("symbolic-ref", "--short", "HEAD").stdout.strip() == "main"
    assert git("remote").stdout == ""
    assert git("rev-parse", "--verify", "HEAD").returncode != 0
    # Calling it again must not rename an existing branch.
    initialize_plugin_repository(root, "different")
    assert git("symbolic-ref", "--short", "HEAD").stdout.strip() == "main"
    # Invalid branch names are rejected before any file is written.
    for branch in ["", "--bad", "bad..branch", "two words"]:
        with pytest.raises(ValueError, match="branch"):
            create_plugin_package(
                tmp_path / "project",
                "git_fixture",
                CODE,
                CONFIG,
                replace(info, initialize_git=True, initial_branch=branch),
            )
        assert not (tmp_path / "project").exists()


def test_failed_post_save_steps_keep_files_and_can_be_retried(
    qtbot, tmp_path, source, info, monkeypatch, errors
):
    calls = []

    def flaky(*args):
        calls.append(args)
        if len(calls) % 2:
            raise RuntimeError("Simulated failure")

    # Loading a new plugin folder fails once.
    importer = FunctionImporter(
        code=CODE,
        plugin_name="new_fixture",
        destination_dir=tmp_path / "plugins",
        on_saved=flaky,
    )
    qtbot.addWidget(importer)
    assert not importer.save()
    assert importer.file_path == tmp_path / "plugins" / "new_fixture" / "new_fixture.py"
    assert importer.file_path.is_file()
    assert importer.save()
    importer.func_config.clear()
    importer.close()

    # Reloading an edited plugin fails once.
    editor = FunctionImporter(source=source, on_saved=flaky)
    qtbot.addWidget(editor)
    editor.source_editor.setPlainText(CODE.replace("scale=2", "scale=4"))
    assert not editor.save()
    assert "scale=4" in source.script_path.read_text(encoding="utf-8")
    assert editor.save()
    assert len(calls) == 4
    assert len(errors) == 2
    editor.close()


@pytest.mark.parametrize("editable", [True, False])
def test_local_installation_mode(
    main_window, qtbot, tmp_path, source, info, monkeypatch, editable
):
    pip_calls = []
    monkeypatch.setattr(
        "mne_nodes.backend.package_utils.install_pip_packages",
        lambda arguments, **kwargs: pip_calls.append(arguments),
    )
    install_local_plugin(source.project_root, editable=editable)
    expected = [str(source.project_root.resolve())]
    if editable:
        expected.insert(0, "--editable")
    assert pip_calls == [expected]

    # Make Package copies a plugin folder into a project and installs it.
    ct = main_window.controller
    importer = FunctionImporter(
        code=CODE,
        plugin_name="folder_fixture",
        destination_dir=tmp_path / "plugins",
        on_saved=ct.load_plugin_path,
    )
    qtbot.addWidget(importer)
    assert importer.save()
    folder = tmp_path / "plugins" / "folder_fixture"
    assert sorted(path.name for path in folder.iterdir() if path.is_file()) == [
        "folder_fixture.py",
        "folder_fixture_config.json",
    ]
    importer.func_config.clear()
    importer.close()
    original = {path: path.read_bytes() for path in folder.iterdir() if path.is_file()}
    calls = []
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.install_local_plugin",
        lambda root, **kwargs: calls.append((root, kwargs["editable"])),
    )
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.request_package_metadata",
        lambda *args: replace(info, install_package=True, editable_install=editable),
    )
    project = tmp_path / "project"
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.get_user_input",
        lambda *args, **kwargs: project,
    )
    manager = PluginManagerDlg(main_window, ct)
    manager._make_package("folder_fixture")
    assert calls == [(project, editable)]
    config_path = ct.plugin_paths("folder_fixture")["config_path"]
    assert Path(config_path).is_relative_to(project / "src")
    assert ct.plugins["folder_fixture"].transform(3) == 6
    assert {
        path: path.read_bytes() for path in folder.iterdir() if path.is_file()
    } == original
    manager.close()


@pytest.mark.parametrize("exit_code", [0, 7])
@pytest.mark.parametrize("kind", ["pip", "local", "uninstall"])
def test_install_result_after_process_cleanup(
    qtbot, monkeypatch, tmp_path, kind, exit_code
):
    """Installation results remain available after Qt deletes the process."""

    def run_test_command(**kwargs):
        if kind == "uninstall":
            assert kwargs["commands"] == [
                (sys.executable, "-m", "pip", "uninstall", "-y", "example-plugin")
            ]
        kwargs["commands"] = [
            (sys.executable, "-c", f"import sys; sys.exit({exit_code})")
        ]
        kwargs["blocking"] = False
        dialog = ProcessDialog(**kwargs)
        qtbot.addWidget(dialog)
        with qtbot.waitSignal(dialog.process.destroyed, timeout=5000):
            pass
        dialog.close()
        return dialog

    monkeypatch.setattr(
        "mne_nodes.backend.package_utils.ProcessDialog", run_test_command
    )
    monkeypatch.setattr("mne_nodes.backend.package_utils.shutil.which", lambda _: None)
    if kind == "local":
        (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")

    def install():
        if kind == "local":
            return install_local_plugin(tmp_path)
        if kind == "uninstall":
            return uninstall_pip_packages(["example-plugin"])
        return install_pip_packages(["example-plugin"])

    if exit_code:
        operation = "uninstallation" if kind == "uninstall" else "installation"
        with pytest.raises(
            RuntimeError, match=f"{operation} failed with exit code {exit_code}"
        ):
            install()
    else:
        dialog = install()
        assert dialog.exit_code == 0


def test_uninstall_requires_package_names():
    """An empty request must not launch pip."""
    with pytest.raises(ValueError, match="No package names"):
        uninstall_pip_packages([])


def test_package_manager_uses_current_interpreter(monkeypatch):
    """Prefer uv, but preserve pip support when uv is not installed."""
    monkeypatch.setattr("mne_nodes.backend.package_utils.shutil.which", lambda _: "uv")
    assert package_commands("install", "example") == [
        ("uv", "pip", "install", "--python", sys.executable, "example")
    ]
    assert package_commands("uninstall", "example") == [
        ("uv", "pip", "uninstall", "--python", sys.executable, "example")
    ]
    monkeypatch.setattr("mne_nodes.backend.package_utils.shutil.which", lambda _: None)
    assert package_commands("uninstall", "example") == [
        (sys.executable, "-m", "pip", "uninstall", "-y", "example")
    ]
    # The standalone application cannot change its bundled packages.
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(RuntimeError, match="standalone application"):
        package_commands("install", "example")


def test_real_editable_install_links_source_without_changing_environment(
    source, tmp_path, info
):
    prefix = tmp_path / "isolated_prefix"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-build-isolation",
            "--prefix",
            str(prefix),
            "--editable",
            str(source.project_root),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (dist_info,) = prefix.rglob("*.dist-info")
    direct_url = json.loads((dist_info / "direct_url.json").read_text())
    assert direct_url["dir_info"]["editable"]
    code = (
        "import site, sys\n"
        "from pathlib import Path\n"
        "site.addsitedir(sys.argv[1])\n"
        "from mne_nodes.backend.package_utils import find_plugin_entry_point\n"
        "from mne_nodes.backend.plugin_package import plugin_source_is_installed\n"
        "plugin = find_plugin_entry_point(sys.argv[2], 'edit_fixture').load()\n"
        "assert plugin.SCRIPT_PATH.resolve() == Path(sys.argv[3]).resolve()\n"
        "assert not plugin_source_is_installed(plugin.SCRIPT_PATH)\n"
    )
    smoke = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            str(dist_info.parent),
            info.distribution_name,
            str(source.script_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert smoke.returncode == 0, smoke.stdout + smoke.stderr


@pytest.mark.parametrize("disabled", [False, True])
def test_edit_local_plugin_saves_and_reloads(main_window, source, errors, disabled):
    ct = main_window.controller
    ct.load_plugin_path(source.config_path)
    if disabled:
        ct.disable_plugin("edit_fixture")
    original_meta = ct.get("plugin_meta")["edit_fixture"].copy()
    manager = PluginManagerDlg(main_window, ct)
    manager._edit_plugin("edit_fixture")
    (editor,) = _editors(manager)
    editor.source_editor.setPlainText(CODE.replace("scale=2", "scale=8"))
    assert editor.save()
    editor.close()
    assert "scale=8" in source.script_path.read_text(encoding="utf-8")
    # Saving keeps the line endings of the file.
    assert b"\r\n" not in source.script_path.read_bytes()
    assert ct.get("plugin_meta")["edit_fixture"] == original_meta
    if disabled:
        assert "edit_fixture" not in ct.plugins
        assert "edit_fixture" in ct.settings.get("disabled_plugins")
    else:
        assert ct.plugins["edit_fixture"].transform(2) == 16
    # A missing source is reported instead of opening an editor.
    open_editors = len(_editors(manager))
    source.script_path.unlink()
    manager._edit_plugin("edit_fixture")
    assert len(errors) == 1
    assert len(_editors(manager)) == open_editors
    manager.close()


@pytest.mark.parametrize("installed", [False, True])
def test_manager_edit_action_matches_source(
    main_window, source, monkeypatch, installed
):
    """Only local/editable source has a direct Edit action."""
    ct = main_window.controller
    ct.load_plugin_path(source.config_path)
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.get_plugin_source",
        lambda *args: replace(source, installed=installed),
    )
    manager = PluginManagerDlg(main_window, ct)
    card = manager._make_row(
        "edit_fixture", ct.get("plugin_meta")["edit_fixture"], False
    )
    buttons = {button.text(): button for button in card.findChildren(QPushButton)}
    assert buttons["Edit..."].isEnabled() is not installed
    assert ("Copy to edit..." in buttons) is installed
    source.script_path.unlink()
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.get_plugin_source", get_plugin_source
    )
    unavailable = manager._make_row(
        "edit_fixture", ct.get("plugin_meta")["edit_fixture"], False
    )
    edit = next(
        button
        for button in unavailable.findChildren(QPushButton)
        if button.text() == "Edit..."
    )
    assert not edit.isEnabled()
    assert "missing" in edit.toolTip()
    card.deleteLater()
    unavailable.deleteLater()
    manager.close()


def test_manager_tests_plugin_project(main_window, qtbot, source, monkeypatch, errors):
    """The test needs an editable install, shows its summary and can be canceled."""
    ct = main_window.controller
    ct.load_plugin_path(source.config_path)
    manager = PluginManagerDlg(main_window, ct)
    installed = []
    answers = [False, True, True, True]
    module = "mne_nodes.gui.dialogs.plugin_manager"
    monkeypatch.setattr(f"{module}.ask_user", lambda *_, **__: answers.pop(0))
    monkeypatch.setattr(
        f"{module}.install_local_plugin", lambda root, **_: installed.append(root)
    )
    output = source.project_root / "plugin-check"
    # Stands in for the test, which a test of its own runs.
    code = (
        "import pathlib, sys; path = pathlib.Path(sys.argv[1]); path.mkdir(); "
        "(path / 'summary.md').write_text('- `transform`: broken'); sys.exit(1)"
    )
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_test_dialog.plugin_check_command",
        lambda _project, folder: (sys.executable, "-c", code, str(folder)),
    )
    manager._test_plugin("edit_fixture")
    assert not installed and not manager.findChildren(PluginTestDialog)
    manager._test_plugin("edit_fixture")
    assert installed == [source.project_root]
    (dialog,) = manager.findChildren(PluginTestDialog)
    qtbot.waitUntil(lambda: dialog.is_finished, timeout=10000)
    assert "did not pass" in dialog.status_label.text()
    assert "transform: broken" in dialog.tabs.currentWidget().toPlainText()
    dialog.close()
    # A test that stops early has no result.
    code = (
        "import pathlib, sys; from mne_nodes.plugin_check import UNFINISHED; "
        "pathlib.Path(sys.argv[1], 'summary.md').write_text(UNFINISHED); sys.exit(1)"
    )
    manager._test_plugin("edit_fixture")
    dialog = manager.findChildren(PluginTestDialog)[-1]
    qtbot.waitUntil(lambda: dialog.is_finished, timeout=30000)
    assert "could not be completed" in dialog.status_label.text()
    dialog.close()
    # Canceling also ends the pipeline and shows no summary of an earlier test.
    code = (
        "import pathlib, subprocess, sys, time; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; "
        "time.sleep(60)']); "
        "pathlib.Path(sys.argv[1], 'pid').write_text(f'{child.pid}.'); time.sleep(60)"
    )
    manager._test_plugin("edit_fixture")
    dialog = manager.findChildren(PluginTestDialog)[-1]
    pid_file = output / "pid"
    qtbot.waitUntil(
        lambda: pid_file.is_file() and pid_file.read_text().endswith("."), timeout=10000
    )
    child = psutil.Process(int(pid_file.read_text()[:-1]))
    dialog.cancel()
    qtbot.waitUntil(lambda: dialog.is_finished, timeout=10000)
    child.wait(10)
    assert dialog.tabs.count() == 1
    assert not errors
    dialog.close()
    manager.close()


@pytest.mark.parametrize("outcome", ["success", "cancel", "failure"])
@pytest.mark.parametrize(
    "registration", ["entry_point", "installed_path", "local_path", "broken"]
)
def test_manager_uninstalls_installed_distribution(
    main_window, source, monkeypatch, errors, outcome, registration
):
    """Uninstall is available for installed plugins, including failed imports."""
    ct = main_window.controller
    broken = registration == "broken"
    if not broken:
        ct.load_plugin_path(source.config_path)
        meta = ct.get("plugin_meta")["edit_fixture"]
        ct.set_dict_value(
            "plugin_meta",
            "edit_fixture",
            {
                **meta,
                "plugin_type": "entry_point"
                if registration == "entry_point"
                else "path",
            },
        )
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.plugin_source_is_installed",
        lambda path: registration == "installed_path",
    )
    record = {
        "distribution_name": "mne-nodes_edit-fixture",
        "entry_point_name": "edit_fixture",
        "module_name": "mne_nodes_edit_fixture",
        "version": "0.1.0",
    }
    if broken:
        record["error"] = "Import failed"
    else:
        record["plugin_name"] = "edit_fixture"
    identity = "mne-nodes-edit-fixture:edit_fixture"
    ct.installed_plugins = {identity: record}
    monkeypatch.setattr(ct, "discover_installed_plugins", lambda: None)
    questions = []

    def confirm(question, **kwargs):
        questions.append(question)
        return outcome != "cancel"

    monkeypatch.setattr("mne_nodes.gui.dialogs.plugin_manager.ask_user", confirm)
    calls = []

    def uninstall(packages, **kwargs):
        calls.append(packages)
        if outcome == "failure":
            raise RuntimeError("pip failed")

    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.uninstall_pip_packages", uninstall
    )
    manager = PluginManagerDlg(main_window, ct)
    card = manager._rows_layout.itemAt(manager._rows_layout.count() - 1).widget()
    buttons = {button.text(): button for button in card.findChildren(QPushButton)}
    assert buttons["Uninstall..."].isEnabled()
    buttons["Uninstall..."].click()
    assert len(questions) == 1
    assert record["distribution_name"] in questions[0]
    assert calls == ([] if outcome == "cancel" else [[record["distribution_name"]]])
    assert len(errors) == (1 if outcome == "failure" else 0)
    assert (identity in ct.installed_plugins) is (outcome != "success")
    if not broken:
        retained = outcome != "success" or registration == "local_path"
        assert ("edit_fixture" in ct.plugins) is retained
        assert ("edit_fixture" in ct.get("plugin_meta")) is retained
    assert source.script_path.is_file()
    manager.close()


def test_plugin_reload_refreshes_nodes_in_place(qtbot, main_window, source):
    ct = main_window.controller
    viewer = main_window.viewer
    funcs = ("consume", "keep", "drop")
    source.script_path.write_text(
        CODE + "".join(f"\n\ndef {fn}(result):\n    return result\n" for fn in funcs),
        encoding="utf-8",
    )
    sink = {
        "inputs": {"result": {"accepted_ports": ["result"]}},
        "outputs": {},
        "parameters": {},
        "target": "file",
    }
    config = {**CONFIG, **{fn: json.loads(json.dumps(sink)) for fn in funcs}}
    config["transform"] = json.loads(json.dumps(CONFIG["transform"]))
    config["transform"]["outputs"]["result"]["write"] = "write_evokeds"
    source.config_path.write_text(json.dumps(config), encoding="utf-8")
    ct.load_plugin_path(source.config_path)
    nodes = {fn: viewer.add_function_node(fn) for fn in ("transform", *funcs)}
    nodes["transform"].setChecked(True)
    out = nodes["transform"].port(port_type="out", port_name="result")
    for fn in funcs:
        out.connect_to(nodes[fn].port(port_type="in", port_name="result"))
    pos = nodes["transform"].pos()

    # Changed parameters, renamed input and a removed function.
    config["transform"]["parameters"]["offset"] = {"default": 1, "gui": "IntGui"}
    config["consume"]["inputs"] = {"data": {"accepted_ports": ["data"]}}
    del config["drop"]
    source.config_path.write_text(json.dumps(config), encoding="utf-8")
    ct.reload_plugins("edit_fixture")

    assert {"transform", "consume", "keep"} <= set(viewer.function_nodes)
    assert "drop" not in viewer.function_nodes
    transform = viewer.function_nodes["transform"]
    assert transform is not nodes["transform"]
    assert "offset" in transform.parameter_guis
    assert transform.pos() == pos
    assert transform.isChecked()
    assert viewer.function_nodes["keep"] is nodes["keep"]
    out = transform.port(port_type="out", port_name="result")
    assert [p.node.name for p in out.connected_ports] == ["keep"]
    assert viewer.function_nodes["consume"].port(port_name="data").connected_ports == []

    # A function renamed in the editor keeps its configuration and its nodes.
    ct.set_parameter("scale", 9, "transform")
    editor = FunctionImporter(
        source=source,
        on_saved=lambda _path: ct.reload_plugins("edit_fixture"),
        on_renamed=partial(ct.follow_renamed_functions, "edit_fixture"),
    )
    qtbot.addWidget(editor)
    editor.function_cmbx.setCurrentText("transform")
    editor.rename_function("scaled")
    assert "def scaled(" in editor.get_code()
    assert editor.func_config["scaled"]["outputs"]["result"]["write"] == "write_evokeds"
    assert editor.save()
    assert "def scaled(" in source.script_path.read_text(encoding="utf-8")
    assert "transform" not in viewer.function_nodes
    scaled = viewer.function_nodes["scaled"]
    assert scaled.pos() == pos and scaled.isChecked()
    out = scaled.port(port_type="out", port_name="result")
    assert [p.node.name for p in out.connected_ports] == ["keep"]
    assert ct.parameter("scale", "scaled") == 9

    # Disabling the plugin removes all of its nodes, also numbered ones.
    viewer.add_function_node("keep")
    assert "keep-1" in viewer.function_nodes
    ct.disable_plugin("edit_fixture")
    assert not {"scaled", "consume", "keep", "keep-1"} & set(viewer.function_nodes)


def test_editor_shows_only_the_selected_function(qtbot, source, monkeypatch):
    """Edits of a function keep the rest of the module, also with syntax errors."""
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.raise_user_attention", lambda *a, **k: None
    )
    second = "@staticmethod\ndef second(value):\n    return value\n"
    module = f"import math\n\n{CODE}\nLIMIT = math.pi\n\n{second}\n# end\n"
    source.script_path.write_text(module, encoding="utf-8")
    config = {**CONFIG, "second": CONFIG["transform"], "tool": {"command": ["tool"]}}
    for name in ("second", "tool"):
        config[name] = {**CONFIG["transform"], "parameters": {}, **config[name]}
    config["second"]["parameters"] = {}
    source.config_path.write_text(json.dumps(config), encoding="utf-8")
    editor = FunctionImporter(source=source)
    qtbot.addWidget(editor)
    assert set(editor.package_editors) == {source.script_path}
    code = editor.function_editor
    choose = editor.function_cmbx.setCurrentText
    assert code.toPlainText() + "\n" == CODE
    # Unfinished code doesn't get lost or mixed up with other functions.
    code.setPlainText(code.toPlainText() + "\n    x = (")
    choose("second")
    assert code.toPlainText() + "\n" == second
    assert not editor.save()
    assert editor.current_func == "transform"
    code.setPlainText(CODE.replace("scale=2", "scale=3") + "    # note")
    choose("second")
    code.setPlainText(second.replace("return value", "return  value").rstrip())
    # Commands have no code to edit.
    choose("tool")
    assert code.isReadOnly()
    assert editor.save()
    expected = module.replace("scale=2", "scale=3")
    expected = expected.replace("result\n\n", "result\n    # note\n\n")
    expected = expected.replace("return value", "return  value")
    assert source.script_path.read_text(encoding="utf-8") == expected
    editor.close()


def test_editor_saves_source_and_configuration(qtbot, source):
    original_config = source.config_path.read_bytes()
    editor = FunctionImporter(source=source)
    qtbot.addWidget(editor)
    assert editor.save()
    assert source.config_path.read_bytes() == original_config
    assert source.script_path.read_text(encoding="utf-8") == CODE
    editor.source_editor.setPlainText(CODE.replace("scale=2", "scale=7"))
    editor.reanalyze()
    assert editor.func_config["transform"]["parameters"]["scale"]["default"] == 7
    assert editor.save()
    # The configuration is saved with its format version, without default values.
    saved = json.loads(source.config_path.read_text())
    assert saved.pop("format_version") == 1
    assert "none_select" not in saved["transform"]["parameters"]["scale"]
    assert expand_plugin_config(saved) == editor.func_config
    editor.close()


def test_editor_uses_signature_defaults_for_moved_inputs(qtbot, source, monkeypatch):
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.ask_user_custom", lambda *a, **k: False
    )
    source.script_path.write_text(
        "def transform(value, scale=2, *, required, optional=None):\n"
        "    return value\n",
        encoding="utf-8",
    )
    config = json.loads(source.config_path.read_text(encoding="utf-8"))
    params = config["transform"]["parameters"]
    params["required"] = {"gui": "IntGui", "default": 0}
    params["optional"] = {"gui": "IntGui", "default": 0}
    config["imported"] = {
        "module_name": "other",
        "parameters": {"unknown": {"gui": "IntGui", "default": 0}},
    }
    source.config_path.write_text(json.dumps(config), encoding="utf-8")
    editor = FunctionImporter(source=source)
    qtbot.addWidget(editor)
    for name in ("scale", "required", "optional"):
        editor.move_item(name)
    inputs = editor.func_config["transform"]["inputs"]
    assert inputs["scale"]["optional"]
    assert not inputs["required"]["optional"]
    assert inputs["optional"]["optional"]
    editor.function_cmbx.setCurrentText("imported")
    editor.move_item("unknown")
    assert not editor.func_config["imported"]["inputs"]["unknown"]["optional"]
    editor.close()


@pytest.mark.parametrize("local_code", ["", CODE.replace("transform", "renamed")])
def test_editor_keeps_imported_function_configuration(
    qtbot, source, ct, local_code, monkeypatch
):
    prompts = []
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.ask_user",
        lambda prompt, **kwargs: prompts.append(prompt) or True,
    )
    source.script_path.write_text(
        "from math import sqrt\nsquare_root = sqrt\n" + local_code, encoding="utf-8"
    )
    config = {
        name: json.loads(json.dumps(CONFIG["transform"]))
        for name in ("sqrt", "square_root", "transform", "renamed")
    }
    config["cos"] = {**CONFIG["transform"], "module_name": "math"}
    config["upper"] = {
        **CONFIG["transform"],
        "module_name": "builtins",
        "class_name": "str",
    }
    source.config_path.write_text(json.dumps(config))
    editor = FunctionImporter(source=source)
    qtbot.addWidget(editor)
    editor.reanalyze()
    expected = {"sqrt", "square_root", "cos", "upper"}
    if local_code:
        expected.add("renamed")
    assert set(editor.func_config) == expected
    # Configurations of missing functions are only dropped when confirmed.
    assert len(prompts) == 1 and "transform" in prompts[0]
    editor.function_cmbx.setCurrentText("sqrt")
    assert editor.current_func == "sqrt"
    editor.func_config["sqrt"]["target"] = "group"
    assert editor.save()
    assert json.loads(source.config_path.read_text())["sqrt"]["target"] == "group"
    ct.load_plugin_path(source.config_path)
    functions = ct.get_matching_functions("value", {"accepted_ports": ["value"]}, "out")
    assert set(functions) >= expected and "transform" not in functions
    editor.close()


@pytest.mark.parametrize("invalid", ["source", "json", "external"])
def test_editor_writes_nothing_when_invalid_or_changed_externally(
    qtbot, source, errors, invalid, monkeypatch
):
    warnings = []
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.raise_user_attention",
        lambda message, *args, **kwargs: warnings.append(message),
    )
    editor = FunctionImporter(source=source)
    qtbot.addWidget(editor)
    editor.source_editor.setPlainText(CODE.replace("scale=2", "scale=5"))
    if invalid == "source":
        editor.source_editor.setPlainText("def broken(:")
    elif invalid == "json":
        editor.func_config["transform"] = []
    else:
        source.script_path.write_text("# external edit\n" + CODE, encoding="utf-8")
    originals = {
        path: path.read_bytes() for path in (source.script_path, source.config_path)
    }
    assert not editor.save()
    # Syntax errors are marked in the code and reported as a warning.
    assert (len(warnings), len(errors)) == ((1, 0) if invalid == "source" else (0, 1))
    assert all(path.read_bytes() == text for path, text in originals.items())
    editor._original.update(editor._existing_plugin_contents())
    editor.close()


def test_installed_sources_are_protected(qtbot, source, info, monkeypatch):
    with pytest.raises(ValueError, match="outside"):
        copy_plugin_source(source, source.script_path.parent / "copy", info)
    assert not (source.script_path.parent / "copy").exists()

    # Files inside the Python environment are never edited in place.
    with monkeypatch.context() as patch:
        patch.setattr(
            "mne_nodes.backend.plugin_package.sysconfig.get_path",
            lambda key: str(source.project_root),
        )
        assert plugin_source_is_installed(source.script_path)
        resolved = get_plugin_source(
            {"config_path": source.config_path, "script_path": source.script_path}
        )
        assert resolved.installed
        # Installed plugins open read-only.
        viewer = FunctionImporter(source=resolved)
        qtbot.addWidget(viewer)
        assert viewer.read_only
        assert all(editor.isReadOnly() for editor in viewer.package_editors.values())
        assert viewer.function_editor.isReadOnly()
        with pytest.raises(ValueError, match="viewed"):
            viewer._save_existing_plugin()
        with pytest.raises(ValueError, match="environment file"):
            FunctionImporter(source=source)

    # Distribution files are protected unless installed as editable.
    distribution_root = source.project_root
    dist = distribution_root / "edit_fixture-0.1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        "Metadata-Version: 2.4\nName: edit-fixture\nVersion: 0.1.0\n"
    )
    relative = source.script_path.relative_to(distribution_root).as_posix()
    (dist / "RECORD").write_text(f"{relative},,\n")
    monkeypatch.syspath_prepend(str(distribution_root))
    assert plugin_source_is_installed(source.script_path)
    (dist / "direct_url.json").write_text(
        json.dumps({"url": distribution_root.as_uri(), "dir_info": {"editable": True}})
    )
    assert not plugin_source_is_installed(source.script_path)


@pytest.mark.parametrize("disabled", [True, False])
def test_installed_plugin_edit_makes_local_copy_without_touching_original(
    main_window, source, tmp_path, info, monkeypatch, disabled
):
    helper = source.script_path.parent / "helper.py"
    helper.write_text("def multiply(value):\n    return value * 11\n")
    source.script_path.write_text(
        "from .helper import multiply\n\ndef transform(value):\n"
        "    return multiply(value)\n"
    )
    original_bytes = {
        path: path.read_bytes()
        for path in source.project_root.rglob("*")
        if path.is_file()
    }
    ct = main_window.controller
    ct.load_plugin_path(source.config_path)
    if disabled:
        ct.disable_plugin("edit_fixture")
    # Simulate the installed source while leaving the new copy local.
    original_meta = ct.get("plugin_meta")["edit_fixture"].copy()
    original_source = get_plugin_source(ct.plugin_paths("edit_fixture"))
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.get_plugin_source",
        lambda *args: replace(original_source, installed=True),
    )
    manager = PluginManagerDlg(main_window, ct)

    # Cancelling the copy leaves the registration unchanged.
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.ask_user", lambda *args, **kwargs: False
    )
    manager._edit_plugin("edit_fixture")
    assert not _editors(manager)
    assert ct.get("plugin_meta")["edit_fixture"] == original_meta

    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.ask_user", lambda *args, **kwargs: True
    )
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.request_package_metadata",
        lambda *args: info,
    )
    destination = tmp_path / "local_copy"
    monkeypatch.setattr(
        "mne_nodes.gui.dialogs.plugin_manager.get_user_input",
        lambda *args, **kwargs: destination,
    )
    manager._edit_plugin("edit_fixture")
    (editor,) = _editors(manager)
    assert editor.source.script_path.is_relative_to(destination)
    assert (editor.source.script_path.parent / "helper.py").is_file()
    assert editor.save()
    assert Path(ct.plugin_paths("edit_fixture")["config_path"]).is_relative_to(
        destination
    )
    if disabled:
        assert "edit_fixture" not in ct.plugins
        assert "edit_fixture" in ct.settings.get("disabled_plugins")
    else:
        assert ct.plugins["edit_fixture"].transform(2) == 22
    assert all(path.read_bytes() == content for path, content in original_bytes.items())
    editor.close()
    manager.close()


@pytest.mark.parametrize("editable", [None, True, False])
def test_load_config_path_installation_choice(
    main_window, source, monkeypatch, editable
):
    class Choice(LocalPluginInstallDialog):
        def exec(self):
            if editable is None:
                return QDialog.DialogCode.Rejected
            self.install_package.setChecked(True)
            self.editable_install.setChecked(editable)
            return QDialog.DialogCode.Accepted

    calls = []
    monkeypatch.setattr("mne_nodes.gui.main_window.LocalPluginInstallDialog", Choice)
    # Selecting the project folder finds the configuration in its package.
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.get_user_input",
        lambda *args, **kwargs: source.project_root,
    )
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.install_local_plugin",
        lambda root, **kwargs: calls.append((root, kwargs["editable"])),
    )
    main_window.load_plugin_path()
    if editable is None:
        assert not calls
        assert "edit_fixture" not in main_window.controller.plugins
    else:
        assert calls == [(source.project_root.resolve(), editable)]
        assert "edit_fixture" in main_window.controller.plugins
