import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QDialog, QMenu

from mne_nodes.backend.coregistration import CoregGroup, CoregRecording
from mne_nodes.backend.example_datasets import EXAMPLE_DATASETS
from mne_nodes.backend.io import type_json_hook
from mne_nodes.gui.dialogs.dataset_folders_dialog import DatasetFoldersDialog
from mne_nodes.gui.dialogs.freesurfer_coregistration_dialog import (
    FreeSurferDialog,
    ReconstructionsWidget,
)
from mne_nodes.gui.main_window import DOCUMENTATION_URL, MainWindow
from mne_nodes.gui.node.node_viewer import GraphState
from mne_nodes.gui.welcome_tour import WELCOME_CONFIG_PATH
from tests.conftest import copy_tiny_bids


@pytest.fixture(autouse=True)
def welcome_sample_loader(monkeypatch):
    """Keep GUI tour tests on tiny BIDS data; expose the real loader to its tests."""
    from mne_nodes.gui import welcome_tour

    loader = welcome_tour._ensure_welcome_dataset
    monkeypatch.setattr(
        welcome_tour, "_ensure_welcome_dataset", lambda *args, **kwargs: None
    )
    return loader


@pytest.fixture
def welcome_tour_enabled(ct, gui_mode):
    """Enable the first-run tour for tests that explicitly start it."""
    ct.settings.set("first_start", True)


def test_main_window_lifecycle(settings, qtbot, tmp_path):
    """Viewer loading waits for setup; closing old windows keeps replacements."""
    from mne_nodes.backend.controller import Controller
    from mne_nodes.gui.widget_registry import get_widget

    controller = Controller(settings=settings)
    bids_root = tmp_path / "bids"
    copy_tiny_bids(bids_root)
    settings.set("bids_root", bids_root)
    main_window = MainWindow(controller)
    qtbot.addWidget(main_window)
    assert get_widget("main_window") is main_window
    assert get_widget("viewer") is main_window.viewer

    assert main_window.viewer._input_node is None
    assert len(main_window.viewer.nodes) == 0

    main_window.finalize_controller_setup()
    assert main_window.viewer.input_node is not None
    assert main_window.viewer.input_node.scene() is main_window.viewer.scene()
    nodes = dict(main_window.viewer.nodes)
    main_window.finalize_controller_setup()
    assert main_window.viewer.nodes == nodes
    assert all(node.scene() is main_window.viewer.scene() for node in nodes.values())

    replacement = MainWindow(controller)
    qtbot.addWidget(replacement)
    main_window.close()
    assert get_widget("main_window") is replacement
    assert get_widget("viewer") is replacement.viewer
    replacement.resize(700, 600)
    replacement.close()
    assert get_widget("main_window") is None
    assert get_widget("viewer") is None

    restored = MainWindow(controller)
    qtbot.addWidget(restored)
    assert restored.size() == replacement.size()
    restored.close()


def test_documentation_action_opens_online_docs(main_window, monkeypatch):
    """The About menu opens the online documentation in the default browser."""
    opened_urls = []
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.QDesktopServices.openUrl",
        lambda url: opened_urls.append(url) or True,
    )
    about_menu_action = next(
        action
        for action in main_window.menuBar().actions()
        if action.text() == "&About"
    )
    documentation_action = next(
        action
        for action in about_menu_action.menu().actions()
        if action.text() == "&Documentation"
    )

    documentation_action.trigger()

    assert len(opened_urls) == 1
    assert opened_urls[0].toString() == DOCUMENTATION_URL


def test_settings_dialog(main_window, qtbot):
    """Editing TOML-defined preferences persists without changing other settings."""
    from qtpy.QtGui import QFontDatabase, QFontInfo, QPalette
    from qtpy.QtWidgets import (
        QApplication,
        QDialog,
        QFileDialog,
        QMainWindow,
        QPushButton,
    )

    from mne_nodes.backend.settings import Settings, settings_config
    from mne_nodes.gui.code_editor import HIGHLIGHT_COLORS, CodeEditor
    from mne_nodes.gui.dialogs.settings_dialog import SettingsDlg
    from mne_nodes.gui.gui_theme import (
        FONT_FAMILY,
        app_font,
        build_stylesheet,
        current_theme,
        get_palette,
    )

    editor = CodeEditor()
    qtbot.addWidget(editor)
    settings = main_window.settings
    settings.set("unrelated_setting", {"keep": [1, 2, 3]})
    settings.set("app_font_size", 15)
    settings.remove("console_word_wrap")
    previous = settings.settings_path.read_bytes()
    main_window.show_settings()
    dialog = main_window.settings_dialog
    assert set(dialog.widgets) == set(settings_config)
    assert settings.settings_path.read_bytes() == previous
    assert dialog.widgets["app_font_size"].value == 15
    assert dialog.widgets["console_word_wrap"].value is True

    values = {
        "app_theme": "dark",
        "app_font_size": 16,
        "pipe_layout": "straight",
        "console_word_wrap": False,
    }
    for name, value in values.items():
        dialog.widgets[name].value = value
    app = QApplication.instance()
    assert main_window.styleSheet() == build_stylesheet(current_theme())
    size = app_font(16).pointSize()
    assert app.font().pointSize() == size
    # The font is shipped, so that mne-nodes looks the same on every platform.
    assert QFontInfo(app.font()).family() == FONT_FAMILY
    assert "Semibold" in QFontDatabase.styles(FONT_FAMILY)
    # The new font applies at once, also in the nodes.
    assert dialog.widgets["app_font_size"].font().pointSize() == size
    for node in main_window.viewer.nodes.values():
        assert node._title_item.font().pointSize() == size + 2
        assert node.header_bar.font().pointSize() == size
        widget = node.widgets[0].widget()
        assert widget.height() >= widget.sizeHint().height()
    assert app.palette().color(QPalette.ColorRole.Window) == get_palette("dark").color(
        QPalette.ColorRole.Window
    )
    # Windows of other packages, e.g. MNE, keep their own style and font.
    assert not app.styleSheet()
    for polish_early in (False, True):
        foreign = QMainWindow()
        qtbot.addWidget(foreign)
        foreign.setCentralWidget(QPushButton("Fit"))
        if polish_early:
            foreign.adjustSize()
        foreign.show()
        assert foreign.centralWidget().font().pointSize() != size
    file_dialog = QFileDialog()
    qtbot.addWidget(file_dialog)
    file_dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
    file_dialog.show()
    button = file_dialog.findChild(QPushButton)
    assert button.font().pointSize() != size
    own = QDialog(main_window)
    own.show()
    assert own.font().pointSize() == size
    assert editor.highlighter.colors == HIGHLIGHT_COLORS["dark"]
    assert main_window.viewer.pipe_layout == "straight"
    dialog.close()

    restored_settings = Settings()
    restored = SettingsDlg(restored_settings)
    qtbot.addWidget(restored)
    for name, value in values.items():
        assert restored_settings.get(name) == value
        assert restored.widgets[name].value == value
    assert restored_settings.get("unrelated_setting") == {"keep": [1, 2, 3]}

    main_window.set_console_word_wrap(True)
    settings.set("wsl_distribution", "Ubuntu")
    main_window.show_settings()
    assert dialog.widgets["console_word_wrap"].value is True
    assert dialog.freesurfer.distribution.text() == "Ubuntu"
    dialog.close()


@pytest.mark.parametrize("case", ["local", "separate", "cancel", "missing_folder"])
@pytest.mark.parametrize("storage", ["deriv_root", "subjects_dir"])
def test_change_derivative_storage(main_window, monkeypatch, tmp_path, case, storage):
    """Storage switches roots; cancel or invalid input changes nothing."""
    ct = main_window.controller
    external = tmp_path / "separate-derivatives"
    external.mkdir()
    ct.ensure_deriv_root(False)
    ct.ensure_subjects_dir(False)
    if case == "local":
        setattr(ct, storage, external)
    previous = getattr(ct, storage)
    unchanged_storage = "subjects_dir" if storage == "deriv_root" else "deriv_root"
    unchanged = getattr(ct, unchanged_storage)
    folder = {"separate": external, "missing_folder": tmp_path / "missing"}.get(case)
    module = "mne_nodes.gui.dialogs.dataset_folders_dialog"
    monkeypatch.setattr(f"{module}.get_user_input", lambda *a, **k: folder)
    error_dialog = Mock()
    monkeypatch.setattr(f"{module}.ErrorDialog", error_dialog)
    main_window.show_dataset_folders()
    rows = main_window.findChild(DatasetFoldersDialog).rows
    if case == "local":
        rows.set_folder(storage, None)
    else:
        rows.choose(storage)
    expected = {
        "local": ct.bids_root
        / "derivatives"
        / ("mne-nodes" if storage == "deriv_root" else "freesurfer"),
        "separate": external,
    }.get(case, previous)
    assert getattr(ct, storage) == expected
    assert getattr(ct, unchanged_storage) == unchanged
    assert rows.edits[storage].text() == str(expected)
    assert error_dialog.called == (case == "missing_folder")

    # The FreeSurfer dialog links to the folders and shows changes afterwards.
    if case == "separate" and storage == "subjects_dir":
        main_window.show_freesurfer()
        freesurfer = main_window.findChild(FreeSurferDialog)
        for part in ("mri", "surf", "label"):
            (tmp_path / "other" / "sub-new" / part).mkdir(parents=True)
        freesurfer.reconstructions.location.clicked.emit()
        folders = freesurfer.findChild(DatasetFoldersDialog)
        folders.rows.set_folder(storage, tmp_path / "other")
        folders.close()
        assert freesurfer.reconstructions.subjects.model._data == ["sub-new"]
        opened = []
        monkeypatch.setattr(
            "mne_nodes.gui.dialogs.freesurfer_coregistration_dialog.start_freeview",
            lambda subject, **_kwargs: opened.append(subject) or Mock(),
        )
        monkeypatch.setattr(ReconstructionsWidget, "processes", [])
        freesurfer.reconstructions.open_freeview()
        assert opened == ["sub-new"]

        # Subjects are only deleted after a confirmation, others are kept.
        for part in ("mri", "surf", "label"):
            (tmp_path / "other" / "sub-other" / part).mkdir(parents=True)
        freesurfer.reload()
        answer = Mock(return_value=False)
        monkeypatch.setattr(
            "mne_nodes.gui.dialogs.freesurfer_coregistration_dialog.ask_user", answer
        )
        freesurfer.reconstructions.delete_button.click()
        assert (tmp_path / "other" / "sub-new").is_dir()
        answer.return_value = True
        freesurfer.reconstructions.delete_button.click()
        assert [p.name for p in (tmp_path / "other").iterdir()] == ["sub-other"]
        assert freesurfer.reconstructions.subjects.model._data == ["sub-other"]

        # Recordings of the previous dataset get no subject in another one.
        group = CoregGroup([CoregRecording(ct.available_recordings()[0], None)])
        freesurfer.coregistration._discovered([group])
        monkeypatch.setattr("mne_nodes.backend.controller.ask_user", lambda *a: True)
        ct.bids_root = external
        for part in ("mri", "surf", "label"):
            (ct.ensure_subjects_dir() / "sub-01" / part).mkdir(parents=True)
        freesurfer.reload()
        assert ct.get("coreg_subjects") == {}


def test_replacing_input_node_removes_previous_dataset(main_window):
    """Replacing the input must remove the old node, scene item and connections."""
    from mne_nodes.gui.node.input_node import InputNode

    viewer = main_window.viewer
    previous_node = viewer.input_node
    previous_id = previous_node.id
    node = viewer.add_input_node()

    assert viewer.input_node is node
    assert previous_id not in viewer.nodes
    assert previous_node not in viewer.scene().items()
    assert [item for item in viewer.nodes.values() if isinstance(item, InputNode)] == [
        node
    ]
    assert [item for item in viewer.scene().items() if isinstance(item, InputNode)] == [
        node
    ]


def test_restart_welcome_tour_action(ct, main_window, monkeypatch):
    """The menu action must start a tour even after the first session."""
    calls = []
    ct.settings.set("first_start", False)
    monkeypatch.setattr(
        main_window, "initialize_welcome_tour", lambda **kwargs: calls.append(kwargs)
    )
    about_menu = next(
        menu
        for menu in main_window.menuBar().findChildren(QMenu)
        if menu.title() == "&About"
    )
    action = next(
        action
        for action in about_menu.actions()
        if action.text() == "&Restart Welcome Tour"
    )
    action.trigger()
    assert calls == [{"force": True}]


def test_export_actions(main_window, monkeypatch, tmp_path):
    """The File menu exports Python, Jupyter notebooks, and project files."""
    import json
    import zipfile

    paths = iter(
        [
            tmp_path / "pipeline.py",
            tmp_path / "pipeline_jupyter",
            tmp_path / "pipeline_standalone.py",
            tmp_path / "pipeline_project.zip",
            tmp_path / "pipeline_locked.zip",
        ]
    )
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.get_user_input", lambda *args, **kwargs: next(paths)
    )
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.lock_environment",
        lambda plugin_meta: ("mne-nodes==1 --hash=sha256:abc\n", "{}"),
    )
    problems = []
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.export_problems",
        lambda controller, reproducible: problems,
    )
    warnings = []
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.raise_user_attention",
        lambda message, **kwargs: warnings.append(message),
    )

    def choose(export_format, comments=True, reproducible=False):
        """Choose ``export_format`` in the export dialog."""
        dialog = SimpleNamespace(
            exec=lambda: QDialog.DialogCode.Accepted,
            export_format=export_format,
            comments=comments,
            reproducible=reproducible,
        )
        monkeypatch.setattr(
            "mne_nodes.gui.main_window.ExportDialog", lambda parent: dialog
        )

    file_menu = next(
        menu
        for menu in main_window.menuBar().findChildren(QMenu)
        if menu.title() == "&File"
    )
    actions = {action.text(): action for action in file_menu.actions()}
    for export_format in ("script", "notebook", "standalone", "project"):
        choose(export_format, comments=export_format != "project")
        actions["&Export Pipeline..."].trigger()
    choose("project", reproducible=True)
    actions["&Export Pipeline..."].trigger()
    assert not warnings

    script = (tmp_path / "pipeline.py").read_text()
    notebook = json.loads((tmp_path / "pipeline_jupyter.ipynb").read_text())
    assert "pipeline = Pipeline(" in script
    assert notebook["nbformat"] == 4
    assert notebook["cells"]
    assert all(
        cell["cell_type"] in {"code", "markdown"} and cell["id"]
        for cell in notebook["cells"]
    )
    assert notebook["cells"][0]["cell_type"] == "markdown"
    notebook_code = "\n".join(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    )
    assert "pipeline = Pipeline(" in notebook_code
    with zipfile.ZipFile(tmp_path / "pipeline_project.zip") as archive:
        assert {"pipeline.py", "pipeline.json", "pyproject.toml"} <= set(
            archive.namelist()
        )
        project_script = archive.read("pipeline.py").decode()
        assert "project_root=project_root" in project_script
        assert "mne-nodes" in archive.read("pyproject.toml").decode()
    with zipfile.ZipFile(tmp_path / "pipeline_locked.zip") as archive:
        assert archive.read("environment.json") == b"{}"
        locked_script = archive.read("pipeline.py").decode()
        assert "verify_environment" in locked_script
    standalone = (tmp_path / "pipeline_standalone.py").read_text()
    assert "mne_nodes" not in standalone
    for code in (script, notebook_code, standalone, project_script):
        compile(code, "<exported-pipeline>", "exec")
    # The project was exported without comments.
    assert "# The functions of the pipeline's nodes" in script
    assert "# The functions of the pipeline's nodes" not in project_script

    # Expected problems, e.g. editable installs, are shown before choosing a file.
    problems.append("The package 'plugin' is installed from a local folder.")
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.get_user_input",
        lambda *args, **kwargs: pytest.fail("No file is chosen for a failed check."),
    )
    choose("project")
    actions["&Export Pipeline..."].trigger()
    assert len(warnings) == 1 and problems[0] in warnings[0]


def test_restart_welcome_tour_does_not_nest_active_tour(ct, main_window, monkeypatch):
    """Invoking the action during a tour must not replace its plugin snapshot."""
    from types import SimpleNamespace

    tour = SimpleNamespace(_finished=False, finish=lambda **kwargs: None)
    main_window.welcome_tour = tour

    def unexpected_start(*args, **kwargs):
        pytest.fail("An active tour must not be started again.")

    monkeypatch.setattr(
        "mne_nodes.gui.welcome_tour.start_welcome_tour", unexpected_start
    )
    main_window.restart_welcome_tour()
    assert main_window.welcome_tour is tour


def test_app_start(ct, main_window, qtbot, monkeypatch):
    """Test the application startup process with a controller and main
    window."""
    # Ensure the main window is created and visibl
    assert main_window.isVisible()

    # Verify the controller is set in the main window
    # (works because fixtuure scope is function)
    assert main_window.controller == ct

    # test rename
    ct.name = "test2"
    assert main_window.controller.name == "test2"

    # add node
    epoch_node = main_window.viewer.add_function_node("test_epochs")
    epoch_node.input(port_name="raw").connect_to(
        main_window.viewer.node(node_name="test_filter").output(port_name="raw")
    )

    # test proper closing
    config_path = ct.config_path
    ct.set("show_plots", False)
    main_window.close()
    with open(config_path) as f:
        config = json.load(f, object_hook=type_json_hook)
        assert config["name"] == "test2"
        assert config["show_plots"] is False

    # test re-opening and loading config
    new_main_window = MainWindow(ct)
    qtbot.addWidget(new_main_window)
    new_main_window.finalize_controller_setup()
    assert new_main_window.isVisible()
    assert new_main_window.controller.name == "test2"
    assert new_main_window.controller.get("show_plots") is False
    assert new_main_window.viewer.node(node_name="test_epochs") is not None

    # Closing a window whose setup failed keeps the saved graph.
    new_main_window.close()
    ct.load()
    saved_nodes = ct.get("node_config")
    failed_window = MainWindow(ct)
    qtbot.addWidget(failed_window)
    # Edits would be lost, so the graph is locked until it has loaded.
    assert not failed_window.viewer.isEnabled()
    failed_window.close()
    ct.load()
    assert ct.get("node_config") == saved_nodes
    # The graph is loaded once setup succeeds after choosing the BIDS root.
    retry_window = MainWindow(ct)
    qtbot.addWidget(retry_window)
    monkeypatch.setattr(
        "mne_nodes.gui.main_window.get_user_input", lambda *a, **k: ct.bids_root
    )
    retry_window.show_dataset_folders()
    retry_window.findChild(DatasetFoldersDialog).rows.choose("bids_root")
    assert retry_window.viewer.node(node_name="test_epochs") is not None
    # Save and Save As write the shown graph; Save As keeps it loaded.
    retry_window.viewer.add_function_node("test_evokeds")
    save_as_path = config_path.with_name("saved_as.json")
    for save in (ct.save_config, lambda: ct.save_config_as(save_as_path)):
        with open(save()) as f:
            saved = json.load(f, object_hook=type_json_hook)["node_config"]
        assert any(n["name"] == "test_evokeds" for n in saved["nodes"].values())
    assert retry_window.viewer.graph_loaded
    # A broken graph keeps its valid part instead of locking the canvas.
    nodes = retry_window.viewer.to_dict()["nodes"]
    retry_window.viewer.load_nodes({"nodes": nodes, "connections": None})
    assert retry_window.viewer.node(node_name="test_epochs") is not None
    # Broken nodes and connections are skipped and removed from the pipeline.
    broken = {"broken": {"name": "no_class"}, "not_a_dict": None}
    retry_window.viewer.load_nodes(
        {"nodes": nodes | broken, "connections": {"broken": None}}
    )
    assert retry_window.viewer.node(node_name="test_epochs") is not None
    assert not broken.keys() & ct.get("node_config")["nodes"].keys()
    # Unexpected load errors leave the graph locked and unsaved instead of crashing.
    with monkeypatch.context() as patch:
        patch.setattr(retry_window.viewer, "from_dict", lambda _: 1 / 0)
        retry_window.finalize_controller_setup(reload=True)
    assert retry_window.viewer.graph_state is GraphState.FAILED
    retry_window.viewer.load_nodes({"nodes": [], "connections": {}})
    assert retry_window.viewer.graph_loaded
    assert retry_window.viewer.node(node_name="test_epochs") is None
    # Switching pipelines unloads the graph, so it is not saved into the new file.
    ct._activate_config_path(config_path.with_name("other_pipeline.json"))
    assert not retry_window.viewer.graph_loaded


@pytest.mark.parametrize("relocate_sample", [False, True])
def test_welcome_tour_initializes_demo_and_tracks_input_node(
    settings,
    monkeypatch,
    tmp_path,
    qtbot,
    welcome_sample_loader,
    relocate_sample,
    gui_mode,
):
    """The real tour loads fresh demo state and follows its input node."""
    from mne_bids import BIDSPath

    from mne_nodes.backend.dataset_profile import profile_path
    from tests.conftest import create_test_controller

    monkeypatch.setattr(BIDSPath, "find_empty_room", lambda self: None)
    ct = create_test_controller(settings, tmp_path, monkeypatch)
    main_window = MainWindow(ct)
    qtbot.addWidget(main_window)
    main_window.finalize_controller_setup()
    ct.settings.set("first_start", True)
    recordings = main_window.viewer.input_node.input_widget.tab_widget.widget(0)
    selected = recordings.recordings[0].basename
    ct.input_selection_changed([selected], "eeg")
    previous_selection = ct.get("selected_inputs")
    previous_root = ct.bids_root
    monkeypatch.setattr(
        "mne_nodes.gui.welcome_tour.choose_example_dataset",
        lambda *args, **kwargs: "sample",
    )
    sample_root = tmp_path / "selected-sample"
    conversions = []
    if relocate_sample:
        from mne_nodes.gui import welcome_tour

        def write_sample(bids_root):
            conversions.append(bids_root)
            meg_dir = bids_root / "sub-01" / "ses-01" / "meg"
            meg_dir.mkdir(parents=True, exist_ok=True)
            (bids_root / "dataset_description.json").write_text(
                json.dumps({"Name": "sample-dataset"}), encoding="utf-8"
            )
            (meg_dir / "sub-01_ses-01_task-audiovisual_run-1_meg.fif").touch()
            _write_sample_anatomy(bids_root)

        cached_root = tmp_path / "cached-sample"
        write_sample(cached_root)
        conversions.clear()
        sample_root.mkdir()
        ct.settings.set("sample_bids_root", cached_root)
        monkeypatch.setattr(
            welcome_tour, "_ensure_welcome_dataset", welcome_sample_loader
        )
        _replace_sample_loader(monkeypatch, write_sample)
        monkeypatch.setattr(
            "mne_nodes.backend.controller.ask_user", lambda *args, **kwargs: False
        )

    def select_output_parent(message, input_type, **kwargs):
        assert input_type == "folder", "The tour must not ask for a pipeline name."
        if "bids-root" in message:
            return sample_root
        return tmp_path

    monkeypatch.setattr(
        "mne_nodes.backend.controller.get_user_input", select_output_parent
    )
    main_window.initialize_welcome_tour()
    tour = main_window.welcome_tour
    try:
        assert ct.settings.get("first_start") is False
        assert set(ct.plugins) == {"example_plugin"}
        assert "example_filter" in ct.function_meta
        assert tour.steps[0]["widget"] is main_window.viewer
        ct.ensure_ready()
        assert ct.name == "Welcome"
        assert ct.deriv_root == ct.bids_root / "derivatives" / "mne-nodes"
        if relocate_sample:
            assert conversions == [sample_root]
            assert ct.bids_root == sample_root
            assert ct.settings.get("sample_bids_root") == sample_root
            assert ct.get_dataset_name() == "sample-dataset"
            tabs = main_window.viewer.input_node.input_widget.tab_widget
            assert "meg" in [tabs.tabText(index) for index in range(tabs.count())]
        main_window.finalize_controller_setup()
        node = main_window.viewer.input_node
        assert node.scene() is main_window.viewer.scene()
        widget = node.input_widget
        assert widget.selected_inputs is ct.get("selected_inputs")
        assert widget.selected_inputs is not previous_selection
        for tab_index in range(widget.tab_widget.count() - 1):
            model = widget.tab_widget.widget(tab_index).recording_list.model
            for row in range(model.rowCount()):
                assert (
                    model.index(row, 0).data(Qt.ItemDataRole.CheckStateRole)
                    == Qt.CheckState.Unchecked
                )
        assert not any(ct.get("selected_inputs").values())
        assert not node.start_button.isEnabled()
        tour.show_step(1)
        assert tour.steps[1]["widget"]() is node
    finally:
        tour.finish(notify=False)
    # The sample replaced neither the user's dataset nor their selections.
    assert ct.bids_root == previous_root
    profile = json.loads(profile_path(previous_root).read_text(encoding="utf-8"))
    assert profile["selected_inputs"]["eeg"] == [selected]


def test_input_widget_refresh_uses_current_selection(ct, main_window):
    """Refreshing an existing widget must not reuse a previous pipeline's selection."""
    widget = main_window.viewer.input_node.input_widget
    filename = widget.tab_widget.widget(0).recordings[0].basename
    ct.input_selection_changed([filename], "eeg")
    previous_selection = widget.selected_inputs
    ct.set("selected_inputs", {"eeg": [], "subject": []})

    widget.update_widgets()

    assert widget.selected_inputs is ct.get("selected_inputs")
    assert widget.selected_inputs is not previous_selection
    assert (
        widget.tab_widget.widget(0)
        .recording_list.model.index(0, 0)
        .data(Qt.ItemDataRole.CheckStateRole)
        == Qt.CheckState.Unchecked
    )
    assert not main_window.viewer.input_node.start_button.isEnabled()

    # Selected groups can be removed, also if the tree shows another kind.
    ct.set("selected_inputs", {"subject": ["01"], "task": ["test"]})
    ct.set("group_by", "subject")
    widget.update_widgets()
    widget.group_chips.removeRequested.emit(("task", "test"))
    assert ct.get("selected_inputs")["task"] == []
    assert ct.get("selected_inputs")["subject"] == ["01"]
    widget.group_chips.removeRequested.emit(("subject", "01"))
    assert ct.get("selected_inputs")["subject"] == []
    assert widget.group_tree.get_checked() == []
    widget.group_tree.select_all()
    ct.get("selected_inputs")["task"].append("test")
    widget.clear_groups_button.click()
    assert not any(ct.get("selected_inputs").values())


@pytest.mark.parametrize("tour", [False, True])
def test_bids_root_switch_replaces_input_dataset_information(
    ct, main_window, monkeypatch, tmp_path, welcome_sample_loader, tour
):
    """An existing input node must display only the newly selected root's data."""
    node = main_window.viewer.input_node
    widget = node.input_widget
    old_filename = widget.tab_widget.widget(0).recordings[0].basename
    ct.input_selection_changed([old_filename], "eeg")
    ct.set("custom_groups", {"previous-group": [old_filename]})
    ct.set("group_by", "custom")
    widget.update_widgets()
    ct.settings.set("deriv_root", tmp_path / "previous-derivatives")

    root = tmp_path / "new-bids"
    meg_dir = root / "sub-01" / "ses-01" / "meg"
    meg_dir.mkdir(parents=True)
    filename = "sub-01_ses-01_task-audiovisual_run-1_meg.fif"
    (meg_dir / filename).touch()
    (root / "dataset_description.json").write_text(
        json.dumps({"Name": "sample-dataset"}), encoding="utf-8"
    )
    if tour:
        _write_sample_anatomy(root)
        ct.settings.set("sample_bids_root", root)
        welcome_sample_loader(ct, main_window, "sample")
    else:
        monkeypatch.setattr(
            "mne_nodes.backend.controller.ask_user", lambda *args, **kwargs: True
        )
        ct.bids_root = root

    assert main_window.viewer.input_node is node
    assert node.input_widget is widget
    assert node.name == "sample-dataset"
    assert ct.get("bids_dataset_name") == "sample-dataset"
    assert [
        widget.tab_widget.tabText(index) for index in range(widget.tab_widget.count())
    ] == ["meg", "Groups"]
    model = widget.tab_widget.widget(0).recording_list.model
    assert model.rowCount() == 1
    # A lone recording is labeled by its subject; the tooltip names its file.
    assert model.index(0, 0).data() == "sub-01"
    assert model.index(0, 0).data(Qt.ItemDataRole.ToolTipRole) == filename
    assert (
        model.index(0, 0).data(Qt.ItemDataRole.CheckStateRole)
        == Qt.CheckState.Unchecked
    )
    assert widget.group_tree.model.rowCount() == 0
    assert ct.get("custom_groups") == {}
    assert not any(ct.get("selected_inputs").values())
    assert ct.settings.get("deriv_root") is None
    assert not node.start_button.isEnabled()


@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("choice", ["restore", "new", "existing"])
def test_welcome_tour_finish_selects_user_pipeline(
    ct, main_window, monkeypatch, tmp_path, qtbot, welcome_tour_enabled, choice, cancel
):
    """Finish and Cancel discard the demo, then reopen the user's pipeline and
    dataset without asking, or on first start open normal pipeline setup."""
    from mne_nodes.backend.controller import default_config

    packaged_config = WELCOME_CONFIG_PATH
    packaged_bytes = packaged_config.read_bytes()
    previous_root = ct.bids_root
    recordings = main_window.viewer.input_node.input_widget.tab_widget.widget(0)
    selected = recordings.recordings[0].basename
    if choice == "restore":
        ct.input_selection_changed([selected], "eeg")
        previous_config = ct.config_path
    else:
        # On first start, no pipeline is open before the tour.
        ct._config_path = None
        ct.settings.set("config_path", None)
        previous_config = None
    user_config = tmp_path / "user_pipeline.json"
    if choice == "existing":
        user_config.write_text(
            json.dumps({**default_config, "name": "existing", "parameters": {"x": 2}}),
            encoding="utf-8",
        )
    monkeypatch.setattr(
        "mne_nodes.gui.welcome_tour.choose_example_dataset",
        lambda *args, **kwargs: "sample",
    )
    main_window.initialize_welcome_tour()
    tour = main_window.welcome_tour
    demo_config = ct.config_path
    assert demo_config != packaged_config
    assert ct.settings.get("config_path") == previous_config
    ct.set("parameters", {"demo": True})
    ct.set("selected_inputs", {"subject": ["demo"]})
    ct.save_config()
    assert json.loads(demo_config.read_text(encoding="utf-8"))["parameters"] == {
        "demo": True
    }
    assert packaged_config.read_bytes() == packaged_bytes

    prompts = []

    def choose_pipeline(*args, **kwargs):
        prompts.append(kwargs["buttons"])
        assert ct.config_path is None
        assert not main_window.viewer.nodes
        assert not tour.overlay.isVisible()
        assert not tour.widget.isVisible()
        assert not demo_config.exists()
        return choice == "new"

    monkeypatch.setattr("mne_nodes.backend.controller.ask_user_custom", choose_pipeline)
    monkeypatch.setattr(
        ct, "_prompt_pipeline_path", lambda message: ("new", user_config)
    )

    def select_path(*args, **kwargs):
        input_type = kwargs.get("input_type")
        if input_type is None and len(args) > 1:
            input_type = args[1]
        if input_type == "folder":
            return tmp_path
        return user_config

    monkeypatch.setattr("mne_nodes.backend.controller.get_user_input", select_path)
    if cancel:
        tour.show_step(2)
        assert not tour.widget.next_btn.isEnabled()
        qtbot.mouseClick(tour.widget.cancel_btn, Qt.MouseButton.LeftButton)
    else:
        tour.finish()

    assert "example_plugin" not in ct.plugins
    assert "example_filter" not in ct.function_meta
    assert ct.bids_root == previous_root
    if choice == "restore":
        assert prompts == []
        assert ct.config_path == previous_config
        assert ct.get("selected_inputs")["eeg"] == [selected]
    else:
        assert prompts == [("Create new", "Use existing")]
        assert ct.config_path == user_config
        assert ct.get("parameters") == ({} if choice == "new" else {"x": 2})
        assert not any(ct.get("selected_inputs").values())
        assert ct.name == choice
    assert ct.settings.get("config_path") == ct.config_path
    assert main_window.viewer.input_node.scene() is main_window.viewer.scene()
    assert main_window.viewer.input_node is not tour._target
    main_window.close()
    assert packaged_config.read_bytes() == packaged_bytes
    assert ct.config_path.is_file()


def test_welcome_tour_creation_and_connection_tasks(
    ct, main_window, monkeypatch, qtbot, welcome_tour_enabled
):
    """The real tour waits for node creation and a compatible port connection."""
    monkeypatch.setattr(
        "mne_nodes.gui.welcome_tour.choose_example_dataset",
        lambda *args, **kwargs: "sample",
    )
    main_window.initialize_welcome_tour()
    tour = main_window.welcome_tour
    completed = []
    tour.task_completed.connect(completed.append)
    viewer = main_window.viewer
    try:
        assert not viewer.function_nodes
        tour.show_step(2)
        assert not tour.widget.next_btn.isEnabled()
        assert tour._target is viewer.input_node.input_widget.graphicsProxyWidget()
        assert viewer.input_node.input_widget.isEnabled()
        selector = viewer.input_node.input_widget.tab_widget.widget(0)
        assert selector.recording_list.view.isEnabled()
        ct.input_selection_changed(["sub-01_task-test_eeg.fif"], "eeg")
        qtbot.waitUntil(lambda: tour.index == 3)
        assert completed == [2]
        assert not tour.widget.next_btn.isEnabled()
        node = viewer.add_function_node("example_filter")
        qtbot.waitUntil(lambda: tour.index == 4)
        assert completed == [2, 3]
        assert tour._target is node
        tour.next_step()
        assert tour.index == 5
        assert not tour.widget.next_btn.isEnabled()

        output = viewer.input_node.output(port_name="eeg")
        input_port = node.input(port_name="raw")
        output.connect_to(input_port)
        qtbot.waitUntil(lambda: tour.index == 6)
        assert completed == [2, 3, 5]
        assert tour._target is node.param_box.graphicsProxyWidget()
        assert tour.overlay.highlight_path == tour.compute_highlight_path(tour._target)
        assert not tour.widget.next_btn.isEnabled()
        lowpass = node.parameter_guis["lowpass"].param_widget
        assert lowpass.isEnabled()
        lowpass.lineEdit().selectAll()
        qtbot.keyClicks(lowpass.lineEdit(), "40")
        qtbot.wait(10)
        assert tour.index == 6
        assert lowpass.isEnabled()
        qtbot.keyClick(lowpass.lineEdit(), Qt.Key.Key_Return)
        qtbot.waitUntil(lambda: tour.index == 7)
        assert ct.parameter("lowpass", node.name) == 40
        assert completed == [2, 3, 5, 6]
        assert tour._target is viewer.input_node.input_widget.graphicsProxyWidget()
        assert viewer.input_node.start_button.isEnabled()
        assert node.start_button is None
        assert (
            viewer.mapFromScene(node.sceneBoundingRect()).boundingRect().isEmpty()
            is False
        )
    finally:
        tour.finish()


def test_closing_welcome_tour_does_not_save_packaged_pipeline(
    ct, main_window, monkeypatch, welcome_tour_enabled
):
    """Closing the application during the tour saves only its disposable copy."""
    packaged_config = WELCOME_CONFIG_PATH
    packaged_bytes = packaged_config.read_bytes()
    previous_config = ct.config_path
    monkeypatch.setattr(
        "mne_nodes.gui.welcome_tour.choose_example_dataset",
        lambda *args, **kwargs: "sample",
    )
    main_window.initialize_welcome_tour()
    assert "example_filter" in ct.function_meta
    main_window.viewer.add_function_node("example_filter")
    main_window.viewer.add_function_node("example_filter")
    ct.set("parameters", {"demo": True})
    main_window.close()
    assert packaged_config.read_bytes() == packaged_bytes
    assert ct.settings.get("config_path") == previous_config
    assert not main_window.welcome_tour._refresh_timer.isActive()
    assert main_window.welcome_tour.demo_directory is None
    assert "example_plugin" not in ct.plugins
    assert "example_filter" not in ct.function_meta
    assert not main_window.viewer.function_nodes


def test_welcome_plugin_restores_existing_session(ct, main_window):
    """Tour unloading restores collisions without changing device settings."""
    from types import ModuleType

    from mne_nodes.gui.welcome_tour import _load_welcome_plugin

    original = ModuleType("previous_example")
    ct.plugins["example_plugin"] = original
    metadata = {**ct.get_function_meta("test_filter"), "plugin": "example_plugin"}
    ct.function_meta["example_filter"] = metadata
    plugin_meta = {"example_plugin": {"plugin_type": "module"}}
    ct.set("plugin_meta", plugin_meta)
    plugin_settings = ct.settings.get("plugin_config", {}).copy()
    disabled_plugins = ct.settings.get("disabled_plugins", []).copy()
    cleanup = _load_welcome_plugin(ct)
    assert set(ct.plugins) == {"example_plugin"}
    assert set(ct.function_meta) == {"example_filter"}
    assert ct.get_default("lowpass", "example_filter") == 30
    cleanup()
    assert ct.plugins["example_plugin"] is original
    assert ct.function_meta["example_filter"] is metadata
    assert ct.get("plugin_meta") == {"example_plugin": {"plugin_type": "module"}}
    assert ct.settings.get("plugin_config", {}) == plugin_settings
    assert ct.settings.get("disabled_plugins", []) == disabled_plugins


@pytest.mark.parametrize("failure", [False, True])
def test_welcome_tour_decline_or_failure_keeps_session(
    ct, main_window, monkeypatch, welcome_tour_enabled, failure
):
    """Declining or failing to start the tour keeps the user's pipeline."""
    monkeypatch.setattr(
        "mne_nodes.gui.welcome_tour.choose_example_dataset",
        lambda *args, **kwargs: "sample" if failure else None,
    )
    previous_plugins = ct.plugins.copy()
    previous_functions = ct.function_meta.copy()
    previous_config = ct.config_path
    previous_settings_config = ct.settings.get("config_path")
    previous_bids_root = ct.bids_root
    if failure:

        def fail_tour(*args, **kwargs):
            raise RuntimeError("Tour construction failed")

        monkeypatch.setattr("mne_nodes.gui.welcome_tour.WelcomeTour", fail_tour)
        errors = []
        monkeypatch.setattr(
            "mne_nodes.gui.main_window.ErrorDialog",
            lambda *args: SimpleNamespace(exec=lambda: errors.append(args[0])),
        )
        # The About menu sets up the reopened pipeline, as startup does.
        main_window.restart_welcome_tour()
        assert "Tour construction failed" in str(errors[0])
        assert "example_plugin" not in ct.get("plugin_meta")
        assert main_window.viewer.graph_state is GraphState.LOADED
    else:
        main_window.initialize_welcome_tour()
    assert ct.config_path == previous_config
    assert ct.bids_root == previous_bids_root
    # Reopening the pipeline reloads its plugin modules.
    assert ct.plugins.keys() == previous_plugins.keys()
    assert ct.function_meta == previous_functions
    assert ct.settings.get("config_path") == previous_settings_config
    if failure:
        # A failure to reopen is shown too, instead of closing the app at startup.
        reopen = main_window._reopen_pipeline

        def reopen_and_fail(pipeline):
            reopen(pipeline)
            raise ValueError("Path None does not exist")

        monkeypatch.setattr(main_window, "_reopen_pipeline", reopen_and_fail)
        main_window.initialize_welcome_tour(force=True)
        assert "Path None does not exist" in str(errors[-1])


def _replace_sample_loader(monkeypatch, load):
    """Write the sample dataset with ``load`` instead of downloading it."""
    sample = replace(EXAMPLE_DATASETS["sample"], load=load)
    monkeypatch.setitem(EXAMPLE_DATASETS, "sample", sample)


def _write_sample_anatomy(root):
    """Add the auxiliary layout expected in a complete converted sample."""
    subject = root / "derivatives" / "freesurfer" / "sub-01"
    for name in ("mri", "surf", "label"):
        (subject / name).mkdir(parents=True, exist_ok=True)
    anatomy = root / "sub-01" / "ses-01" / "anat"
    anatomy.mkdir(parents=True, exist_ok=True)
    (anatomy / "sub-01_ses-01_T1w.nii.gz").touch()
    transform = root / "derivatives" / "mne-nodes" / "sub-01" / "ses-01" / "meg"
    transform.mkdir(parents=True, exist_ok=True)
    (transform / "sub-01_ses-01_task-audiovisual_run-1_trans.fif").touch()


@pytest.mark.parametrize(
    "available", ["current", "cached", "missing", "incomplete", "raw-only"]
)
def test_welcome_sample_reuses_or_loads_data(
    ct, monkeypatch, tmp_path, welcome_sample_loader, available
):
    """Only a complete converted dataset should skip the sample-data worker."""
    sample_root = tmp_path / "sample-bids"
    ct.settings.set("sample_bids_root", sample_root)
    ct.settings.set("deriv_root", tmp_path / "old-derivatives")
    ct.set("selected_inputs", {"eeg": ["old_file.vhdr"], "subject": ["old"]})
    ct.set("custom_groups", {"old-group": ["old_file.vhdr"]})
    calls = []

    def write_sample(bids_root):
        calls.append(bids_root)
        meg_dir = bids_root / "sub-01" / "ses-01" / "meg"
        meg_dir.mkdir(parents=True, exist_ok=True)
        (bids_root / "dataset_description.json").write_text(
            json.dumps({"Name": "sample-dataset"}), encoding="utf-8"
        )
        (meg_dir / "sub-01_ses-01_task-audiovisual_run-1_meg.fif").touch()
        _write_sample_anatomy(bids_root)

    if available in ("current", "cached", "raw-only"):
        write_sample(sample_root)
        calls.clear()
        if available == "raw-only":
            (
                sample_root / "sub-01" / "ses-01" / "anat" / "sub-01_ses-01_T1w.nii.gz"
            ).unlink()
    elif available == "incomplete":
        sample_root.mkdir()
        (sample_root / "dataset_description.json").write_text(
            json.dumps({"Name": "sample-dataset"}), encoding="utf-8"
        )
    if available == "current":
        ct.settings.set("bids_root", sample_root)

    _replace_sample_loader(monkeypatch, write_sample)
    welcome_sample_loader(ct, None, "sample")
    assert ct.bids_root == sample_root
    assert ct.settings.get("sample_bids_root") == sample_root
    if available != "current":
        assert not any(ct.get("selected_inputs").values())
        assert ct.get("custom_groups") == {}
        assert ct.settings.get("deriv_root") is None
        assert ct.get("bids_dataset_name") == "sample-dataset"
    assert len(calls) == (
        1 if available in ("missing", "incomplete", "raw-only") else 0
    )


@pytest.mark.parametrize("failure", ["error", "incomplete", "other-files"])
def test_example_dataset_failure_preserves_datasets(
    ct, monkeypatch, tmp_path, welcome_sample_loader, failure
):
    """Failed loading selects no broken dataset, and other data is not replaced."""
    previous_root = ct.bids_root
    root = tmp_path / "sample"
    ct.settings.set("sample_bids_root", root)
    calls = []

    def load(bids_root):
        calls.append(bids_root)
        if failure == "error":
            raise RuntimeError("Sample conversion failed")

    _replace_sample_loader(monkeypatch, load)
    if failure == "other-files":
        copy_tiny_bids(root)
    with pytest.raises(FileExistsError if failure == "other-files" else RuntimeError):
        welcome_sample_loader(ct, None, "sample")
    assert len(calls) == (failure != "other-files")
    assert ct.bids_root == previous_root
