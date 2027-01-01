"""Saving, loading and error handling of custom function imports."""

import json
import sys

import pytest
from qtpy.QtCore import QMimeData, Qt, QUrl

from mne_nodes.backend.api_metadata import generate_api_configs, parse_api_placeholders
from mne_nodes.backend.plugin_package import PluginSource
from mne_nodes.gui.function_widgets import FunctionImporter, ParameterConfiguration
from mne_nodes.gui.gui_utils import is_function_import_mime
from mne_nodes.gui.parameter import BoolGui, CheckListGui, ComboGui, ListGui
from mne_nodes.gui.widgets.list_widgets import EditList
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog

CODE = "def transform(raw, scale=2):\n    result = raw * scale\n    return result\n"


@pytest.mark.parametrize("gui_class", [ComboGui, CheckListGui])
@pytest.mark.parametrize("existing_options", [None, ["first", "second"]])
def test_parameter_configuration_required_options(qtbot, gui_class, existing_options):
    """Required option sequences can be edited and reused by parameter GUIs."""
    config = {"gui": gui_class.__name__}
    if existing_options is not None:
        config["options"] = existing_options.copy()
    dialog = ParameterConfiguration("choice", config)
    qtbot.addWidget(dialog)
    widgets = {
        dialog.specific_gui_config_layout.itemAt(index)
        .widget()
        .name: dialog.specific_gui_config_layout.itemAt(index).widget()
        for index in range(dialog.specific_gui_config_layout.count())
    }
    assert "options" in widgets
    options = widgets["options"]
    assert isinstance(options, ListGui)
    assert not options.none_select
    assert options.value == (existing_options or [])
    assert "kwargs" not in widgets
    if gui_class is ComboGui:
        assert isinstance(widgets["editable"], BoolGui)
        assert widgets["editable"].value is False
    else:
        assert isinstance(widgets["one_check"], BoolGui)
        assert widgets["one_check"].value is False

    options.open_dialog()
    list_dialog = options.findChild(SimpleDialog)
    edit_list = list_dialog.findChild(EditList)
    row = edit_list.model.rowCount()
    edit_list.model.insertRow(row)
    assert edit_list.model.setData(
        edit_list.model.index(row, 0), "third", Qt.ItemDataRole.EditRole
    )
    list_dialog.close()
    expected_options = [*(existing_options or []), "third"]
    assert config["options"] == expected_options
    dialog.close()
    reopened = ParameterConfiguration("choice", config)
    qtbot.addWidget(reopened)
    assert (
        reopened.specific_gui_config_layout.itemAt(0).widget().value == expected_options
    )
    default = "third" if gui_class is ComboGui else []
    widget = gui_class(
        data={}, name="choice", options=config["options"], default=default
    )
    qtbot.addWidget(widget)
    assert list(widget.options) == config["options"]


@pytest.fixture
def importer_input(monkeypatch, tmp_path):
    """Supply a stable plugin name and destination without interactive prompts."""
    calls = []

    def user_input(prompt, input_type="string", **kwargs):
        calls.append(input_type)
        return tmp_path if input_type == "folder" else "custom_functions"

    monkeypatch.setattr("mne_nodes.gui.function_widgets.get_user_input", user_input)
    return calls


@pytest.fixture
def errors(monkeypatch):
    captured = []
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.ErrorDialog.open",
        lambda self: captured.append(self),
    )
    return captured


def _package_dir(root, plugin_name="custom_functions"):
    return root / plugin_name


def _importers(main_window):
    return main_window.findChildren(FunctionImporter)


def _discard_importers(main_window):
    for importer in _importers(main_window):
        # Avoid unsaved-change prompts during fixture cleanup.
        importer.func_config.clear()
        importer.close()


@pytest.mark.parametrize(
    "code", ["not Python code!", "import math\n", "def broken(:\n"]
)
def test_bad_code_reports_error(main_window, monkeypatch, qtbot, code):
    errors = []

    class ErrorCapture:
        def __init__(self, exception_tuple, parent, title):
            errors.append(exception_tuple)

        def open(self):
            pass

    monkeypatch.setattr("mne_nodes.gui.main_window.ErrorDialog", ErrorCapture)
    main_window.import_functions(code=code)
    assert len(errors) == 1
    qtbot.waitUntil(lambda: not _importers(main_window))


@pytest.mark.parametrize(
    "url", ["https://example.org/plugin.py", "file:///C:/plugin.json"]
)
def test_non_python_urls_are_not_code(url):
    mime = QMimeData()
    mime.setUrls([QUrl(url)])
    mime.setText(url)
    assert not is_function_import_mime(mime)


def test_text_plugin_save_preserves_module(qtbot, importer_input, tmp_path):
    code = (
        "import math\n\n"
        "def decorate(func):\n    return func\n\n"
        "@decorate\n"
        "def transform(raw, scale=2):\n"
        "    result = math.sqrt(raw) * scale\n"
        "    return result\n\n"
        "# Module-level code must not run during analysis.\n"
        "raise RuntimeError('not executed')\n"
    )
    importer = FunctionImporter(code=code)
    qtbot.addWidget(importer)
    assert importer_input == ["string"]
    importer.editors["transform"].setPlainText(
        importer.editors["transform"].toPlainText().replace("scale=2", "scale=3")
    )
    importer.reanalyze()
    assert importer.func_config["transform"]["parameters"]["scale"]["default"] == 3
    importer.save()
    script_path = _package_dir(tmp_path) / "custom_functions.py"
    config_path = _package_dir(tmp_path) / "custom_functions_config.json"
    assert importer.file_path == script_path
    assert script_path.read_text(encoding="utf-8") == code.replace("scale=2", "scale=3")
    assert "transform" in json.loads(config_path.read_text(encoding="utf-8"))
    assert importer_input == ["string", "folder"]
    importer.func_config.clear()
    importer.close()


def _replace(importer, old, new, count=-1):
    """Edit the source of the function ``transform``."""
    editor = importer.editors["transform"]
    editor.setPlainText(editor.toPlainText().replace(old, new, count))


def test_returned_figures_are_no_outputs(qtbot, importer_input):
    """Figures of plot functions only become outputs if they were configured."""
    code = (
        "def plot_raw(raw):\n    fig = raw.plot()\n    return fig\n\n\n"
        "def plot_mean(raw):\n    mean, fig = raw\n    return mean, fig\n\n\n"
        "def make_fig(raw):\n    fig = raw.plot()\n    return fig\n"
    )
    importer = FunctionImporter(code=code)
    qtbot.addWidget(importer)

    def outputs():
        return {name: list(c["outputs"]) for name, c in importer.func_config.items()}

    others = {"plot_mean": ["mean", "fig"], "make_fig": ["fig"]}
    assert outputs() == {"plot_raw": [], **others}
    importer.func_config["plot_raw"]["outputs"]["fig"] = {"accepted_ports": ["fig"]}
    importer.reanalyze()
    assert outputs() == {"plot_raw": ["fig"], **others}
    importer.func_config.clear()
    importer.close()


def test_optional_input_reanalysis(qtbot, importer_input):
    """Reanalysis keeps configured argument categories and parameter GUIs."""
    importer = FunctionImporter(code=CODE)
    qtbot.addWidget(importer)
    importer.move_item("scale")
    assert importer.func_config["transform"]["inputs"]["scale"]["optional"]
    importer.reanalyze()
    assert importer.func_config["transform"]["inputs"]["scale"]["optional"]
    _replace(importer, "scale=2", "scale")
    importer.reanalyze()
    assert not importer.func_config["transform"]["inputs"]["scale"]["optional"]

    # A configured parameter without a default, e.g. a ConditionGui, stays one,
    # also after reloading the plugin, which forgets moves made in the editor.
    importer.fixed_categories.clear()
    config = importer.func_config["transform"]
    del config["inputs"]["scale"]
    config["parameters"]["scale"] = {"gui": "ConditionGui", "default": []}
    importer.reanalyze()
    config = importer.func_config["transform"]
    assert "scale" not in config["inputs"]
    assert config["parameters"]["scale"]["gui"] == "ConditionGui"
    # A chosen GUI that holds the default is kept, otherwise replaced.
    _replace(importer, "scale", "scale=None", 1)
    importer.reanalyze()
    assert importer.func_config["transform"]["parameters"]["scale"]["gui"] == (
        "ConditionGui"
    )
    combo = {"gui": "ComboGui", "options": ["a", "b"], "editable": False}
    importer.func_config["transform"]["parameters"]["scale"] = combo.copy()
    _replace(importer, "scale=None", "scale='a'")
    importer.reanalyze()
    assert importer.func_config["transform"]["parameters"]["scale"] == {
        **combo,
        "default": "a",
    }
    _replace(importer, "scale='a'", "scale=2")
    importer.reanalyze()
    scale = importer.func_config["transform"]["parameters"]["scale"]
    assert scale["gui"] == "IntGui"
    assert "options" not in scale and "editable" not in scale
    # Options inferred for another GUI are dropped when the chosen one is kept.
    doc = '    """Scale.\n\n    Parameters\n    ----------\n    scale : int or str\n    """\n'
    _replace(importer, "    result", doc + "    result")
    importer.reanalyze()
    scale = importer.func_config["transform"]["parameters"]["scale"]
    assert scale["gui"] == "IntGui" and "types" not in scale
    importer.func_config.clear()
    importer.close()


def test_rename_and_code_checks(qtbot, importer_input, monkeypatch, tmp_path):
    """Renames keep the configuration, and code errors need a confirmation."""
    prompts = []
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.ask_user",
        lambda prompt, **kwargs: prompts.append(prompt) or False,
    )
    code = (
        CODE + "\n\ndef caller(raw):\n    output = transform(raw)\n    return output\n"
    )
    importer = FunctionImporter(code=code)
    qtbot.addWidget(importer)
    importer.func_config["transform"]["description"] = "Kept"
    importer._tab_selected(0)
    importer.rename_function("scaled")
    assert set(importer.func_config) == {"scaled", "caller"}
    assert importer.func_config["scaled"]["description"] == "Kept"
    assert "output = scaled(raw)" in importer.get_code()

    # Undefined names are saved only when confirmed.
    caller = importer.editors["caller"]
    caller.setPlainText(caller.toPlainText().replace("scaled(raw)", "unknown(raw)"))
    assert not importer.save()
    assert "undefined name 'unknown'" in prompts[-1]
    assert not _package_dir(tmp_path).exists()

    # Renaming in the code drops the configuration only when confirmed.
    scaled = importer.editors["scaled"]
    scaled.setPlainText(scaled.toPlainText().replace("def scaled", "def other"))
    importer.reanalyze()
    assert "scaled" in prompts[-1]
    assert importer.func_config["scaled"]["description"] == "Kept"
    importer.func_config.clear()
    importer.close()


def test_invalid_reanalysis_preserves_editor(qtbot, importer_input, errors):
    importer = FunctionImporter(code=CODE)
    qtbot.addWidget(importer)
    editor = importer.editors["transform"]
    editor.setPlainText("def broken(:")
    importer.reanalyze()
    assert len(errors) == 1
    assert importer.editors["transform"] is editor
    assert editor.toPlainText() == "def broken(:"
    importer.func_config.clear()
    importer.close()


def test_file_import_never_modifies_source(qtbot, tmp_path, importer_input):
    script = tmp_path / "encoded.py"
    original = ("# coding: latin-1\n# caf\xe9\n" + CODE).encode("latin-1")
    script.write_bytes(original)
    importer = FunctionImporter(file_path=script)
    qtbot.addWidget(importer)
    assert "caf\xe9" in importer.get_code()
    importer.editors["transform"].setPlainText(
        importer.editors["transform"].toPlainText().replace("scale=2", "scale=7")
    )
    importer.reanalyze()
    assert importer.save()
    assert script.read_bytes() == original
    assert (_package_dir(tmp_path, "encoded") / "encoded_config.json").is_file()
    saved_code = importer.file_path.read_text(encoding="utf-8")
    assert "# coding: utf-8" in saved_code
    assert "caf\xe9" in saved_code
    assert "scale=7" in saved_code
    assert importer.func_config["transform"]["parameters"]["scale"]["default"] == 7
    importer.close()


def test_loading_another_file_chooses_a_new_package_destination(
    qtbot, importer_input, tmp_path, monkeypatch
):
    sources = [tmp_path / "first.py", tmp_path / "second.py"]
    destinations = [tmp_path / "first_package", tmp_path / "second_package"]
    for source in sources:
        source.write_text(CODE, encoding="utf-8")
    choices = iter(destinations)
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.get_user_input",
        lambda *args, **kwargs: next(choices),
    )
    importer = FunctionImporter(file_path=sources[0])
    qtbot.addWidget(importer)
    assert importer.save()
    importer.load_file(sources[1])
    assert importer.save()
    for source, destination in zip(sources, destinations, strict=True):
        config = _package_dir(destination, source.stem) / f"{source.stem}_config.json"
        assert config.is_file()
        assert source.read_text(encoding="utf-8") == CODE
    importer.close()


# "json" and "mne" would replace library modules on import.
@pytest.mark.parametrize(
    "plugin_name", ["my-plugin", "two words", "1plugin", "class", "json", "mne"]
)
@pytest.mark.parametrize("source", ["text", "file"])
def test_invalid_plugin_names_cannot_be_saved(
    qtbot, monkeypatch, tmp_path, errors, plugin_name, source
):
    if source == "text":
        monkeypatch.setattr(
            "mne_nodes.gui.function_widgets.get_user_input",
            lambda *args, **kwargs: plugin_name,
        )
        importer = FunctionImporter(code=CODE)
    else:
        path = tmp_path / f"{plugin_name}.py"
        path.write_text(CODE, encoding="utf-8")
        importer = FunctionImporter(file_path=path)
    qtbot.addWidget(importer)

    assert not importer.save()
    assert len(errors) == 1
    assert not list(tmp_path.glob("*_config.json"))
    importer.func_config.clear()
    importer.close()


def test_unsaved_new_plugin_writes_nothing(qtbot, importer_input, tmp_path, errors):
    # An existing plugin folder is never overwritten.
    (tmp_path / "custom_functions").mkdir()
    (tmp_path / "custom_functions" / "notes.txt").write_text("original")

    def contents():
        return {p: p.is_file() and p.read_bytes() for p in tmp_path.iterdir()}

    before = contents()
    saved_paths = []
    importer = FunctionImporter(code=CODE, on_saved=saved_paths.append)
    qtbot.addWidget(importer)
    assert not importer.save()
    assert contents() == before
    assert saved_paths == []
    assert len(errors) == 1
    importer.func_config.clear()
    importer.close()


@pytest.mark.parametrize("source", ["text", "file"])
def test_saved_plugin_is_loaded_and_reloaded(
    main_window, importer_input, tmp_path, source
):
    if source == "file":
        path = tmp_path / "saved_file_plugin.py"
        path.write_text(CODE, encoding="utf-8")
        main_window.import_functions(file_path=path)
    else:
        main_window.import_functions(code="import math\n\n" + CODE)
    (importer,) = _importers(main_window)
    assert importer.save()
    assert "transform" in main_window.controller.function_meta
    node = main_window.viewer.add_function_node("transform")
    assert node.input(port_name="raw") is not None
    assert node.output(port_name="result") is not None

    # Re-saving reloads the updated code.
    plugin_name = importer.file_path.stem
    old_plugin = main_window.controller.plugins[plugin_name]
    assert old_plugin.transform(2) == 4
    editor = importer.editors["transform"]
    editor.setPlainText(editor.toPlainText().replace("scale=2", "scale=3"))
    importer.reanalyze()
    assert importer.save()
    updated_plugin = main_window.controller.plugins[plugin_name]
    assert updated_plugin is not old_plugin
    assert updated_plugin.transform(2) == 6
    assert "scale=3" in importer.file_path.read_text(encoding="utf-8")
    importer.func_config.clear()
    importer.close()


def test_explicit_package_api_import(
    main_window, importer_input, tmp_path, monkeypatch, errors, qtbot
):
    """Selected API objects are inspected only with consent and remain callable."""
    module = tmp_path / "selected_api.py"
    marker = tmp_path / "imported.txt"
    module.write_text(
        "from __future__ import annotations\n"
        "from pathlib import Path\n"
        "from os.path import join\n"
        f"Path({str(marker)!r}).write_text('imported')\n"
        "calls = []\n"
        "def scale(raw, factor=2, *, enabled=True):\n"
        '    """Scale data.\n\n'
        "    Parameters\n    ----------\n"
        "    raw : Raw\n        Data.\n"
        "    factor : int\n        Scale.\n"
        "    enabled : bool\n        Enable scaling.\n"
        "    Returns\n    -------\n"
        '    result : Raw\n        Scaled data.\n    """\n'
        "    calls.append((raw, factor, enabled))\n"
        "    return raw * factor if enabled else raw\n"
        "class Data:\n"
        '    """A data container."""\n'
        "    def __init__(self, value: int = 1):\n"
        "        self.value = value\n"
        "    def normalize(self, factor: float | None = None):\n"
        "        calls.append(('normalize', self.value, factor))\n"
        "        return self\n"
        "    def shift(data, offset: int = 1, n_jobs=None, epochs=None):\n"
        "        return data\n"
        "    def copy(self):\n"
        "        return self\n"
        "    @staticmethod\n"
        "    def create():\n"
        "        return Data()\n"
        "def default_data(data: Data = Data(), return_extra=False):\n"
        '    """Return data.\n\n'
        "    Parameters\n    ----------\n"
        "    data : Data\n        Data.\n"
        "    return_extra : bool\n        Return more.\n"
        "    Returns\n    -------\n"
        "    data : Data\n        The data.\n"
        '    extra : int\n        Only returned if ``return_extra`` is True.\n    """\n'
        "    return data\n"
        "def _hidden():\n"
        "    pass\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    code = (
        "# mne-nodes: selected_api:scale -> result\n"
        "# mne-nodes-category: data\n"
        "# mne-nodes-api-url: https://example.org/api/\n"
        "# mne-nodes: selected_api:Data\n"
        "# mne-nodes: selected_api:Data.normalize -> data\n"
        "# mne-nodes: selected_api:*\n"
        "# mne-nodes: selected_api:Data.*\n"
    )
    monkeypatch.setattr(
        "mne_nodes.gui.function_widgets.ask_user", lambda *a, **k: False
    )
    main_window.import_functions(code=code)
    assert not marker.exists()
    assert "selected_api" not in sys.modules
    assert not errors
    qtbot.waitUntil(lambda: not _importers(main_window))

    monkeypatch.setattr("mne_nodes.gui.function_widgets.ask_user", lambda *a, **k: True)
    main_window.import_functions(code=code)
    (importer,) = _importers(main_window)
    config = importer.func_config["scale"]
    assert set(config["inputs"]) == {"raw"}
    assert config["parameters"]["factor"]["default"] == 2
    assert config["parameters"]["enabled"]["default"] is True
    assert set(config["outputs"]) == {"result"}
    assert set(importer.func_config["Data"]["outputs"]) == {"data"}
    # Wildcards add public functions and methods, explicit entries take precedence
    assert set(importer.func_config) == {
        "scale",
        "Data",
        "Data.normalize",
        "Data.shift",
        "Data.copy",
        "default_data",
    }
    assert importer.func_config["scale"]["category"] == "custom_functions"
    assert importer.func_config["Data.shift"]["category"] == "data"
    assert importer.func_config["Data.shift"]["api_url"] == "https://example.org/api/"
    assert "api_url" not in config
    method = importer.func_config["Data.normalize"]
    assert set(method["inputs"]) == {"data"}
    assert set(method["outputs"]) == {"data"}
    assert method["parameters"]["factor"]["gui"] == "FloatGui"
    assert method["parameters"]["factor"]["none_select"]
    assert importer.func_config["default_data"]["inputs"]["data"]["optional"]
    # A receiver named like the class stays the instance input; untyped
    # options are inputs only if they name registered data types
    shift = importer.func_config["Data.shift"]
    assert set(shift["inputs"]) == {"data", "epochs"}
    assert shift["parameters"]["n_jobs"]["none_select"]
    # Values returned only on request are no outputs
    assert set(importer.func_config["default_data"]["outputs"]) == {"data"}
    assert importer.get_code() == code
    assert marker.exists()
    importer.reanalyze()
    importer.move_item("factor")
    importer.reanalyze()
    assert importer.func_config["scale"]["inputs"]["factor"]["optional"]
    importer.move_item("factor")
    importer.reanalyze()
    assert importer.func_config["scale"]["parameters"]["factor"]["default"] == 2
    with pytest.raises(ValueError, match="conflict"):
        importer.analyze_code("class Data:\n    pass\n" + code)
    assert importer.get_code() == code
    bad_source = tmp_path / "bad_api.py"
    bad_source.write_text("# mne-nodes: missing_package_for_mne_nodes:func\n")
    with pytest.raises(ModuleNotFoundError):
        importer.load_file(bad_source)
    assert importer.get_code() == code
    assert "scale" in importer.func_config
    # Arguments taking connected data or a value stay in both sections
    both = importer.func_config["scale"]
    both["inputs"]["factor"] = {"accepted_ports": ["factor"], "optional": True}
    merged = importer._merge_api_config(both, both)
    assert "factor" in merged["inputs"] and "factor" in merged["parameters"]
    both["inputs"].pop("factor")
    # Moving a function between wildcard and explicit placeholders keeps saving
    importer.analyze_code(code + "# mne-nodes: selected_api:Data.shift -> data\n")
    assert "api_placeholder" not in importer.func_config["Data.shift"]
    importer._validate_api_configs(importer.get_code())
    # A local wrapper replaces the metadata of a placeholder of the same name
    # Returns of the same value and early exits count as one, nested functions not
    wrapper = (
        "def scale(raw):\n    def helper():\n        return 1\n"
        "    if raw is None:\n        return\n"
        "    if raw:\n        return raw\n    return raw\n"
    )
    importer.analyze_code(wrapper + code.split("\n", 1)[1])
    assert "api_reference" not in importer.func_config["scale"]
    assert list(importer.func_config["scale"]["outputs"]) == ["raw"]
    importer.analyze_code(code)
    assert importer.func_config["Data.shift"]["api_placeholder"] == (
        "selected_api:Data.*"
    )
    importer._validate_api_configs(importer.get_code())
    editor = importer.editors["scale"]
    editor.setPlainText("# mne-nodes: selected_api:scale -> changed")
    assert not importer.save()
    assert not (tmp_path / "pyproject.toml").exists()
    editor.setPlainText("# mne-nodes: selected_api:scale -> result")
    importer.reanalyze()
    assert importer.save()
    ct = main_window.controller
    plugin = ct.plugins["custom_functions"]
    assert plugin.scale(3, factor=4) == 12
    assert isinstance(plugin.Data(3).normalize(), plugin.Data)
    from types import SimpleNamespace

    with pytest.raises(ValueError, match="conflicts"):
        ct._expose_plugin_functions(
            SimpleNamespace(scale=lambda raw: raw), {"scale": config}, None
        )
    # Selections under one attribute must refer to the same object
    with pytest.raises(ValueError, match="different objects"):
        ct._expose_plugin_functions(
            SimpleNamespace(),
            {
                "loads": {"api_reference": "json:loads", "module_name": "json"},
                "loads.x": {"api_reference": "pickle:loads.x", "module_name": "pickle"},
            },
            None,
        )
    # Missing packages make their functions unavailable, not the plugin
    missing = {"api_reference": "m:f", "module_name": "missing_package_for_mne_nodes"}
    assert ct._expose_plugin_functions(SimpleNamespace(), {"f": missing}, None) == ["f"]
    node = main_window.viewer.add_function_node("scale")
    assert node.input(port_name="raw") is not None
    assert node.output(port_name="result") is not None

    from mne_nodes.backend.code_generation import CodeGenerator
    from tests._test_utils import run_generated

    source = next(ct.bids_root.rglob("*_eeg.vhdr"))
    ct.set("selected_inputs", {"eeg": [source.name]})
    monkeypatch.setattr(ct, "load_raw", lambda *args, **kwargs: (3, {}))
    monkeypatch.setattr(ct, "wait_for_plots", lambda: None)
    monkeypatch.setattr(
        ct,
        "func_parameters",
        lambda name, connected=(): {
            "scale": {"factor": 4, "enabled": True},
            "Data": {"value": 7},
            "Data.normalize": {"factor": 2.0},
        }[name],
    )
    sequence = {
        "file": [
            {
                "name": "scale",
                "function_meta": ct.get_function_meta("scale"),
                "inputs": {"raw": ["tiny_bids"]},
                "input_ports": {"raw": ["raw"]},
                "dataset_inputs": ["raw"],
                "outputs": {"result": ["result"]},
                "checked": False,
            },
            {
                "name": "Data",
                "function_meta": ct.get_function_meta("Data"),
                "inputs": {},
                "outputs": {"data": ["data"]},
                "checked": False,
            },
            {
                "name": "Data.normalize",
                "function_meta": ct.get_function_meta("Data.normalize"),
                "inputs": {"data": ["Data"]},
                "input_ports": {"data": ["data"]},
                "outputs": {"data": []},
                "checked": False,
            },
        ]
    }
    run_generated(ct, CodeGenerator(ct, sequence))
    assert (3, 4, True) in sys.modules["selected_api"].calls
    assert ("normalize", 7, 2.0) in sys.modules["selected_api"].calls
    script_path = importer.file_path
    assert script_path is not None
    importer.func_config.clear()
    importer.close()
    source = PluginSource(
        script_path,
        script_path.with_name("custom_functions_config.json"),
        tmp_path,
        False,
    )
    reopened = FunctionImporter(source=source)
    qtbot.addWidget(reopened)
    reopened.reanalyze()
    assert set(reopened.func_config) == {
        "scale",
        "Data",
        "Data.normalize",
        "Data.shift",
        "Data.copy",
        "default_data",
    }
    assert reopened.save()
    reopened.close()

    assert not parse_api_placeholders('text = "# mne-nodes: selected_api:scale"\n')
    with pytest.raises(ValueError, match="positional-only"):
        generate_api_configs(parse_api_placeholders("# mne-nodes: math:sqrt\n"), "x")
    for invalid in (
        "# mne-nodes: invalid\n",
        "if x:\n    # mne-nodes: a:b\n    pass\n",
    ):
        with pytest.raises(ValueError, match="Invalid API placeholder"):
            parse_api_placeholders(invalid)
    with pytest.raises(ValueError, match="Invalid documented output"):
        generate_api_configs(
            parse_api_placeholders("# mne-nodes: selected_api:scale -> members\n"), "x"
        )
    with pytest.raises(ValueError, match="Output names"):
        parse_api_placeholders("# mne-nodes: selected_api:* -> data\n")
    _, skipped = generate_api_configs(
        parse_api_placeholders("# mne-nodes: selected_api:Data.*\n"), "x"
    )
    assert set(skipped) == {"selected_api:Data.create"}


def test_functions_needing_freesurfer_are_detected():
    """Only functions that never work without FreeSurfer run in its environment."""
    configs, _ = generate_api_configs(
        parse_api_placeholders(
            "# mne-nodes: mne.bem:make_watershed_bem\n"
            "# mne-nodes: mne.bem:make_scalp_surfaces\n"
            "# mne-nodes: mne:create_default_subject\n"
            # Needs it for one of its methods
            "# mne-nodes: mne:decimate_surface\n"
            "# mne-nodes: mne:make_bem_model\n"
        ),
        "x",
    )
    assert {name for name in configs if configs[name].get("uses_freesurfer")} == {
        "make_watershed_bem",
        "make_scalp_surfaces",
        "create_default_subject",
    }
    # Following nodes get the subject.
    assert list(configs["make_watershed_bem"]["outputs"]) == ["subject"]
    assert "subject" in configs["make_watershed_bem"]["inputs"]


def test_mne_api_generation_keeps_io_registry(tmp_path):
    """The MNE placeholders build node and derivative-I/O configurations."""
    from mne_nodes.backend.api_metadata import ApiMetadataBuilder
    from mne_nodes.backend.io_registry import find_io_function
    from mne_nodes.backend.mne_config import generate

    def example(event_id=None):
        """Example.

        Parameters
        ----------
        event_id : int | str
            Event selector.

        Attributes
        ----------
        event_id : dict
            Recorded events.
        """

    builder = ApiMetadataBuilder(always_input_names={"event_id"})
    _, meta = builder.build_object_config(
        example, module_name="example", category="example", sub_category=None
    )
    assert meta["inputs"]["event_id"]["types"] == ["event_id"]
    script = tmp_path / "mne_functions.py"
    script.write_text(
        "# mne-nodes-category: epochs\n"
        "# mne-nodes: mne:Epochs.*\n"
        "# mne-nodes: mne:Covariance.*\n"
        "# mne-nodes: mne:compute_covariance\n"
        "# mne-nodes: mne:grand_average\n"
        "# mne-nodes: mne:make_forward_solution\n"
        # Its argument "evoked" also accepts epochs
        "# mne-nodes: mne:make_field_map\n"
        "# mne-nodes: mne.preprocessing.ica:ICA.apply\n"
        "# mne-nodes: mne.epochs:equalize_epoch_counts\n"
        "# mne-nodes: mne.chpi:compute_chpi_locs\n"
        "# mne-nodes: mne.chpi:compute_head_pos\n",
        encoding="utf-8",
    )
    config, registry, _ = generate(script)
    assert config["grand_average"]["category"] == "epochs"
    assert config["grand_average"]["target"] == "group"
    # Ports have data types, arguments also taking a setting both port and widget
    ica = config["ICA.apply"]
    assert ica["inputs"]["inst"]["types"] == ["raw", "epochs", "evoked"]
    assert ica["outputs"]["out"]["same_as"] == "inst"
    forward = config["make_forward_solution"]
    assert forward["inputs"]["bem"]["types"] == ["conductormodel"]
    # Data is always connected, only settings can be entered instead
    assert not {"bem", "src", "info"} & {*forward["parameters"]}
    assert forward["parameters"]["trans"]["options"] == ["fsaverage"]
    assert "trans" in forward["inputs"]
    epochs = config["equalize_epoch_counts"]["inputs"]["epochs_list"]
    assert epochs["types"] == ["epochs", "epochs_list"] and epochs["list"]
    assert "random_state" not in config["equalize_epoch_counts"]["parameters"]
    assert config["compute_head_pos"]["inputs"]["chpi_locs"]["types"] == ["chpi_locs"]
    # Saving and loading is left to mne-nodes, not to nodes
    assert "Epochs.save" not in config
    assert registry["ports"]["epochs"]["read"] == "read_epochs"
    assert registry["ports"]["epochs"]["write"] == "Epochs.save"
    assert registry["ports"]["evoked"]["write"] == "write_evokeds"
    assert registry["ports"]["cov"]["write"] == "write_cov"
    assert registry["ports"]["covariance"]["write"] == "Covariance.save"
    assert "read_epochs" in registry["functions"]
    assert find_io_function("write", ["epochs"]).function == "Epochs.save"


def test_saved_plugin_load_failure_is_reported(
    main_window, importer_input, tmp_path, monkeypatch, errors
):
    def fail_load(path):
        raise ImportError("Plugin dependency missing")

    monkeypatch.setattr(main_window.controller, "load_plugin_path", fail_load)
    main_window.import_functions(code=CODE)
    (importer,) = _importers(main_window)
    assert not importer.save()
    assert (_package_dir(tmp_path) / "custom_functions_config.json").is_file()
    assert len(errors) == 1
    assert "transform" not in main_window.controller.function_meta
    _discard_importers(main_window)
