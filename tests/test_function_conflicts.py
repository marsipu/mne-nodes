"""Conflict choices, saved aliases and renaming functions in code."""

import json
from copy import deepcopy
from types import ModuleType
from unittest.mock import Mock

import pytest

from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.function_conflicts import rename_function_in_code
from mne_nodes.gui.dialogs.function_conflicts_dialog import FunctionConflictDialog
from tests._test_utils import run_generated


def _plugin(name, result):
    plugin = ModuleType(name)
    plugin.shared = Mock(return_value=result)
    return plugin


def _meta():
    return {
        "inputs": {},
        "outputs": {},
        "parameters": {},
        "class_name": None,
        "target": "file",
    }


def _load(ct, plugin):
    ct.load_plugin(plugin, plugin.__name__, {"config_path": {"shared": _meta()}})


@pytest.mark.parametrize("chosen", ["first", "second"])
def test_choices_persist_and_survive_reverse_load_order(ct, monkeypatch, chosen):
    monkeypatch.setattr("mne_nodes.gui_mode", True)
    resolver = Mock(return_value={"shared": chosen})
    monkeypatch.setattr(
        "mne_nodes.backend.controller.resolve_function_conflicts", resolver
    )
    first, second = _plugin("first", 1), _plugin("second", 2)
    _load(ct, first)
    _load(ct, second)
    resolver.assert_called_once_with({"shared": ("first", "second")})
    assert ct.get_plugin_from_function("shared") == chosen
    aliases = deepcopy(ct.get("function_aliases"))
    ct._unload_plugin_session("first")
    ct._unload_plugin_session("second")
    resolver.reset_mock()
    monkeypatch.setattr("mne_nodes.gui_mode", False)
    _load(ct, second)
    _load(ct, first)
    resolver.assert_not_called()
    assert ct.get("function_aliases") == aliases
    assert ct.get_plugin_from_function("shared") == chosen


def test_removing_the_chosen_plugin_restores_the_other_version(ct, monkeypatch):
    monkeypatch.setattr(
        "mne_nodes.backend.controller.resolve_function_conflicts",
        lambda conflicts: {"shared": "second"},
    )
    monkeypatch.setattr("mne_nodes.backend.controller.can_ask_user", lambda: True)
    first = _plugin("first", 1)
    _load(ct, first)
    _load(ct, _plugin("second", 2))
    monkeypatch.setattr(ct, "load_recent_plugins", lambda name: _load(ct, first))
    ct.remove_plugin("second")
    assert ct.get_plugin_from_function("shared") == "first"


def test_cancel_and_headless_conflicts_do_not_replace(ct, monkeypatch):
    first, second = _plugin("first", 1), _plugin("second", 2)
    _load(ct, first)
    monkeypatch.setattr("mne_nodes.gui_mode", False)
    with pytest.raises(ValueError, match="Unresolved function conflicts"):
        _load(ct, second)
    # An interactive terminal asks instead of the dialog.
    monkeypatch.setattr("mne_nodes.backend.controller.can_ask_user", lambda: True)
    answers = ["cancel"]
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    with pytest.raises(RuntimeError, match="cancelled"):
        _load(ct, second)
    assert ct.get_plugin_from_function("shared") == "first"
    assert "second" not in ct.plugins
    assert ct.get("function_aliases") == {}
    answers[:] = ["second"]
    _load(ct, second)
    assert not answers
    assert ct.get_plugin_from_function("shared") == "second"


def test_dialog_requires_a_choice_for_each_function(qtbot):
    dialog = FunctionConflictDialog(
        {"a": ("first", "third"), "b": ("second", "third"), "c": ("first", "third")}
    )
    qtbot.addWidget(dialog)
    assert dialog.options(1)[1:] == ["second", "third"]
    dialog.use_all("first")
    assert not dialog.ok_button.isEnabled()
    dialog.table.model.set_row(1, {"Use version of": "third"})
    assert dialog.ok_button.isEnabled()
    dialog.accept()
    assert dialog.choices == {"a": "first", "b": "third", "c": "first"}


def test_alias_generated_pipeline_calls_original(ct):
    """Aliases saved by earlier versions keep both functions."""
    ct.set("function_aliases", {"second": {"shared": "other_shared"}})
    _load(ct, _plugin("first", 1))
    plugin = _plugin("second", 2)
    _load(ct, plugin)
    ct.set("selected_inputs", {"eeg": [ct.get_datatype_items("eeg")[0]]})
    sequence = {
        "file": [
            {
                "name": "other_shared",
                "class": "FunctionNode",
                "inputs": {},
                "outputs": {},
                "checked": False,
                "function_meta": ct.get_function_meta("other_shared"),
            }
        ],
        "group": [],
    }
    ct.settings.set("keep_plots_open", False)
    run_generated(ct, CodeGenerator(ct, sequence))
    plugin.shared.assert_called_once()


def test_editor_rename_updates_references():
    """Renaming in the editor updates calls, but not attributes or docstrings."""
    code = (
        "__all__ = ['shared']\n\n"
        "def shared(n=2):  # café\n"
        "    return shared(n - 1) + 1 if n else 0\n\n"
        "def caller(module):\n"
        "    '''Calls shared.'''\n"
        "    return shared(), module.shared\n"
    )
    updated = rename_function_in_code(code, "shared", "renamed")
    namespace = {}
    exec(compile(updated, "<renamed>", "exec"), namespace)  # noqa: S102
    assert "shared" not in namespace
    assert namespace["renamed"](3) == 3
    assert namespace["__all__"] == ["renamed"]
    assert "'''Calls shared.'''" in updated and "module.shared" in updated
    assert "café" in updated
    # Another binding of the name would make the rename ambiguous.
    for binding in (
        "def bad(shared):\n    return 1\n",
        "def bad(a):\n    match a:\n        case shared:\n            return shared\n",
    ):
        with pytest.raises(ValueError, match="argument"):
            rename_function_in_code(f"{code}\n{binding}", "shared", "x")


def test_saved_alias_does_not_silently_hide_new_function(ct):
    ct.set("function_aliases", {"first": {"shared": "other"}})
    plugin = _plugin("first", 1)
    plugin.other = Mock()
    with pytest.raises(ValueError, match="Duplicate saved"):
        ct.load_plugin(
            plugin, "first", {"config_path": {"shared": _meta(), "other": _meta()}}
        )


def test_switching_plugin_refreshes_connected_nodes(nodeviewer, monkeypatch):
    ct = nodeviewer.ct
    monkeypatch.setattr("mne_nodes.gui_mode", True)
    monkeypatch.setattr(
        "mne_nodes.backend.controller.resolve_function_conflicts",
        lambda conflicts: {"test_filter": "replacement"},
    )
    node = next(
        node for node in nodeviewer.nodes.values() if node.name == "test_filter"
    )
    position = node.pos()
    eeg = nodeviewer.input_node.output(port_name="eeg")
    assert node.input(port_name="raw") in eeg.connected_ports
    metadata = deepcopy(ct.get_function_meta("test_filter"))
    plugin = ModuleType("replacement")
    plugin.test_filter = Mock()
    ct.load_plugin(plugin, "replacement", {"config_path": {"test_filter": metadata}})
    updated = next(
        node for node in nodeviewer.nodes.values() if node.name == "test_filter"
    )
    assert updated is not node
    assert updated.pos() == position
    assert updated.input(port_name="raw") in eeg.connected_ports


@pytest.mark.parametrize("chosen", ["conflict_first", "conflict_second"])
def test_choices_survive_new_controller_from_saved_pipeline(
    ct, monkeypatch, tmp_path, chosen
):
    from mne_nodes.backend.controller import Controller

    monkeypatch.setattr("mne_nodes.gui_mode", True)
    resolver = Mock(return_value={"shared": chosen})
    monkeypatch.setattr(
        "mne_nodes.backend.controller.resolve_function_conflicts", resolver
    )
    for name, result in (("conflict_first", 1), ("conflict_second", 2)):
        script = tmp_path / f"{name}.py"
        script.write_text(f"def shared():\n    return {result}\n", encoding="utf-8")
        config = tmp_path / f"{name}_config.json"
        config.write_text(json.dumps({"shared": _meta()}), encoding="utf-8")
        ct.load_plugin_path(config)
    ct.flush()
    expected = deepcopy(ct.get("function_aliases"))
    assert json.loads(ct.config_path.read_text())["function_aliases"] == expected
    monkeypatch.setattr("mne_nodes.gui_mode", False)
    resolver.reset_mock()
    reopened = Controller(config_path=ct.config_path, settings=ct.settings)
    assert reopened.get("function_aliases") == expected
    resolver.assert_not_called()
    assert reopened.get_plugin_from_function("shared") == chosen
