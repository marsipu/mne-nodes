"""Test error reporting without contacting GitHub or sharing private data."""

import ast
import json
import re
import sys
from importlib.metadata import Distribution
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from qtpy.QtCore import Qt, QTimer
from qtpy.QtGui import QFontInfo
from qtpy.QtWidgets import QApplication, QPushButton, QTextEdit, QWidget

import mne_nodes
from mne_nodes.backend import issue_reporting, system_info
from mne_nodes.backend.distribution_info import (
    license_name,
    license_texts,
    readme_sections,
)
from mne_nodes.backend.performance import Measurements, measurements_path
from mne_nodes.gui import dialogs
from mne_nodes.gui.dialogs import (
    ErrorDialog,
    ProgressDialog,
    error_dialog,
    issue_report_dialog,
)
from mne_nodes.gui.dialogs.about_dialog import (
    ABOUT_SECTIONS,
    AboutDialog,
    LicensesDialog,
)
from mne_nodes.gui.dialogs.issue_report_dialog import REPOSITORY, IssueReportDialog
from mne_nodes.gui.dialogs.system_info_dialog import SystemInfoDialog
from mne_nodes.gui.gui_theme import CODE_FONT_FAMILY, FONT_LICENSES
from mne_nodes.gui.widgets.misc_widgets import SimpleDialog


@pytest.mark.parametrize(
    "traceback",
    [
        '  File "/private/data.py", line 1, in <module>\n    fail()\n',
        '  File "/private/data.py", line 1\nValueError: <private & literal>\n',
    ],
)
def test_copy_traceback(qtbot, traceback):
    dialog = ErrorDialog(
        (ValueError, ValueError("<private & literal>"), traceback),
        title="Loading <data>",
    )
    qtbot.addWidget(dialog)
    assert dialog.windowTitle() == "Loading <data>"
    assert "<private & literal>" in dialog.display.toPlainText()
    assert dialog.traceback_text.count("ValueError: <private & literal>") == 1
    qtbot.mouseClick(dialog.copy_bt, Qt.LeftButton)
    assert QApplication.clipboard().text() == dialog.traceback_text
    assert "/private/data.py" in QApplication.clipboard().text()


def test_issue_diagnostics_are_opt_in(qtbot, monkeypatch):
    reports = []
    titles = []
    monkeypatch.setattr(
        error_dialog.IssueReportDialog,
        "exec",
        lambda self: (
            reports.append(self.report_edit.toPlainText()),
            titles.append(self.title_edit.text()),
        ),
    )
    monkeypatch.setattr(
        error_dialog, "collect_diagnostics", lambda ct: pytest.fail("Not opted in")
    )
    dialog = ErrorDialog(
        (
            "ValueError",
            "Failed to load C:\\private folder\\data.fif\ndetails",
            '  File "C:\\private folder\\data.py"\n',
        ),
        title="Failed to load /private/dataset.csv",
    )
    qtbot.addWidget(dialog)
    assert not dialog.include_diagnostics.isChecked()
    # Without diagnostics, the user confirms or cancels the report.
    answers = [None, False]
    monkeypatch.setattr(dialog, "_ask_diagnostics", lambda: answers.pop(0))
    qtbot.mouseClick(dialog.issue_bt, Qt.LeftButton)
    assert not reports
    qtbot.mouseClick(dialog.issue_bt, Qt.LeftButton)
    assert not answers
    assert len(reports) == 1
    assert "ValueError: Failed" in reports[0]
    # The issue title summarizes the error without private paths.
    assert titles[0].startswith("ValueError: Failed to load")
    assert "private" not in titles[0] and "details" not in titles[0]
    assert "Diagnostics" not in reports[0]
    assert "private" not in reports[0]

    controller = object()
    monkeypatch.setattr(
        error_dialog, "get_widget", lambda name: SimpleNamespace(controller=controller)
    )
    monkeypatch.setattr(
        error_dialog,
        "collect_diagnostics",
        lambda ct: (
            "opt-in summary" if ct is controller else pytest.fail("Wrong context")
        ),
    )
    dialog.include_diagnostics.setChecked(True)
    qtbot.mouseClick(dialog.issue_bt, Qt.LeftButton)
    qtbot.waitUntil(lambda: len(reports) == 2)
    assert "### Diagnostics\n\nopt-in summary" in reports[1]


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize(
    ("project_url", "repository"),
    [
        ("https://github.com/owner/plugin.git", "https://github.com/owner/plugin"),
        ("https://example.org/plugin", None),
    ],
)
def test_plugin_errors_go_to_the_plugin(
    qtbot, monkeypatch, tmp_path, registered, project_url, repository
):
    """Errors of plugins are never reported to mne-nodes."""
    folder = tmp_path / "src" / "my_plugin"
    folder.mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "my-plugin"\nurls = {{ Repository = "{project_url}" }}\n'
    )
    (folder / "my_plugin_config.json").write_text("{}")
    script = folder / "my_plugin.py"
    script.write_text("def fail(call, argument):\n    call(argument)\n")
    spec = spec_from_file_location("my_plugin", script)
    plugin = module_from_spec(spec)
    spec.loader.exec_module(plugin)
    controller = SimpleNamespace(
        plugins={"my_plugin": plugin} if registered else {}, _config={}
    )
    monkeypatch.setattr(
        error_dialog, "get_widget", lambda name: SimpleNamespace(controller=controller)
    )

    def error_of(call, argument):
        with pytest.raises(Exception) as info:
            plugin.fail(call, argument)
        return info.type, info.value, "Traceback"

    # The plugin called another package, here the standard library, wrongly.
    dialog = ErrorDialog(error_of(json.loads, "{"))
    qtbot.addWidget(dialog)
    assert dialog.origin.plugin == "my_plugin"
    assert dialog.repository == repository
    assert dialog.issue_bt.isHidden() is (repository is None)
    if repository is not None:
        urls = []
        monkeypatch.setattr(
            issue_report_dialog.QDesktopServices,
            "openUrl",
            lambda url: urls.append(url.toString()) or True,
        )
        report = IssueReportDialog("Report", repository=dialog.repository)
        qtbot.addWidget(report)
        report.open_issue()
        assert urls[0].startswith(f"{repository}/issues/new?")

    # An error in mne-nodes itself stays there, also if a plugin called it.
    dialog = ErrorDialog(error_of(issue_reporting._anonymize_report, None))
    qtbot.addWidget(dialog)
    assert dialog.origin is None and dialog.repository == REPOSITORY


def test_report_preview_and_browser(qtbot, monkeypatch):
    urls = []
    monkeypatch.setattr(
        issue_report_dialog.QDesktopServices,
        "openUrl",
        lambda url: urls.append(url.toString()) or True,
    )
    dialog = IssueReportDialog("Original report", title="ValueError: Failed")
    qtbot.addWidget(dialog)
    dialog.report_edit.setPlainText("Reviewed <traceback> & details\nsecond line")
    dialog.title_edit.setText("Reviewed title")
    # A description of what the user did is mandatory.
    dialog.description_edit.setPlainText(" \n")
    assert not dialog.open_bt.isEnabled()
    dialog.description_edit.setPlainText("Clicked <Run> & waited")
    qtbot.mouseClick(dialog.open_bt, Qt.LeftButton)
    parsed = urlparse(urls[0])
    assert parsed.scheme == "https"
    assert parsed.netloc == "github.com"
    assert parsed.path == "/marsipu/mne-nodes/issues/new"
    assert parse_qs(parsed.query)["title"] == ["Reviewed title"]
    assert parse_qs(parsed.query)["body"] == [QApplication.clipboard().text()]
    assert QApplication.clipboard().text() == (
        "### What I did\n\nClicked <Run> & waited\n\n"
        + dialog.report_edit.toPlainText()
    )


def test_error_dialog_layout(qtbot):
    dialog = ErrorDialog((ValueError, "<literal error>", "Traceback"))
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.error_summary.text() == "<literal error>"
    assert dialog.error_summary.textFormat() == Qt.TextFormat.PlainText
    assert dialog.display.isReadOnly()
    assert dialog.display.lineWrapMode() == QTextEdit.LineWrapMode.NoWrap
    assert QFontInfo(dialog.display.font()).family() == CODE_FONT_FAMILY
    # The buttons share one row; icons may make some 1 px taller.
    rows = {bt.geometry().center().y() for bt in (dialog.copy_bt, dialog.issue_bt)}
    assert len(rows) == 1
    assert dialog.copy_bt.width() < dialog.width() / 2


@pytest.mark.parametrize("ismac", [False, True])
def test_close_buttons(qtbot, monkeypatch, ismac):
    """Dialogs have a Close button only on macOS, where sheets lack a title bar."""
    monkeypatch.setattr(mne_nodes, "ismac", ismac)
    dialog = SimpleDialog(QWidget())
    qtbot.addWidget(dialog)
    dialog.open()
    buttons = [b for b in dialog.findChildren(QPushButton) if b.text() == "Close"]
    assert len(buttons) == ismac
    if ismac:
        buttons[0].click()
        assert not dialog.isVisible()


def test_dialogs_use_shared_close_button():
    """Each dialog can be closed on macOS, through the shared Close button only."""
    problems = []
    for path in Path(mne_nodes.__file__).parent.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if path.name != "gui_utils.py" and re.search(
            r'QPushButton\([^)]*"Close"|StandardButton\.Close', source
        ):
            problems.append(f"{path.name}: use add_close_button")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ClassDef) and any(
                getattr(base, "id", "") == "QDialog" for base in node.bases
            ):
                code = ast.get_source_segment(source, node)
                if "add_close_button(" not in code and "Cancel" not in code:
                    problems.append(f"{node.name}: no Close or Cancel button")
    assert not problems


@pytest.mark.parametrize("close_during_work", [False, True])
def test_diagnostics_worker_keeps_ui_responsive(qtbot, monkeypatch, close_during_work):
    from mne_nodes.gui.background_task import BackgroundTask

    started = Event()
    release = Event()
    threads = []
    reports = []
    main_thread = get_ident()

    def collect(controller):
        threads.append(get_ident())
        started.set()
        if not release.wait(timeout=5):
            raise TimeoutError("GUI did not respond during diagnostics collection")
        return "Worker diagnostics"

    dialog = ErrorDialog((ValueError, "Demo error", "Traceback"))
    qtbot.addWidget(dialog)
    dialog.include_diagnostics.setChecked(True)
    monkeypatch.setattr(error_dialog, "collect_diagnostics", collect)
    monkeypatch.setattr(
        IssueReportDialog,
        "exec",
        lambda self: reports.append(self.report_edit.toPlainText()),
    )

    def check_progress():
        if not started.is_set():
            return
        workers = dialog.findChildren(BackgroundTask)
        if not workers:
            return
        worker = workers[0]
        assert get_ident() == main_thread
        if close_during_work:
            assert not dialog.close()
            assert not worker.is_finished
            assert not reports
            assert not dialog.issue_bt.isEnabled()
        release.set()
        timer.stop()

    timer = QTimer(dialog)
    timer.setInterval(10)
    timer.timeout.connect(check_progress)
    timer.start()
    dialog.open_issue()
    assert not dialog.issue_bt.isEnabled()
    qtbot.waitUntil(lambda: len(reports) == 1, timeout=6000)
    timer.stop()
    assert threads and threads[0] != main_thread
    assert len(reports) == 1
    assert reports[0].endswith("### Diagnostics\n\nWorker diagnostics")
    assert dialog.issue_bt.isEnabled()


def test_diagnostics_worker_failure_is_shown(qtbot, monkeypatch):
    def fail(controller):
        raise RuntimeError("Demo collection failure")

    warnings = []
    dialog = ErrorDialog((ValueError, "Original error", "Traceback"))
    qtbot.addWidget(dialog)
    dialog.include_diagnostics.setChecked(True)
    monkeypatch.setattr(error_dialog, "collect_diagnostics", fail)
    monkeypatch.setattr(
        error_dialog.QMessageBox, "warning", lambda *args: warnings.append(args)
    )
    monkeypatch.setattr(
        IssueReportDialog, "exec", lambda self: pytest.fail("No incomplete report")
    )
    dialog.open_issue()
    qtbot.waitUntil(lambda: len(warnings) == 1)
    assert len(warnings) == 1
    assert warnings[0][1] == "Could not collect diagnostics"
    assert "Demo collection failure" in warnings[0][2]
    assert "Original error" in dialog.display.toPlainText()
    assert dialog.issue_bt.isEnabled()


@pytest.mark.parametrize("long_description", [False, True])
def test_long_report_clipboard_fallback(qtbot, monkeypatch, long_description):
    urls = []
    monkeypatch.setattr(
        issue_report_dialog.QDesktopServices,
        "openUrl",
        lambda url: urls.append(url.toString()) or True,
    )
    report = "Traceback\n" + "é" * 10000
    dialog = IssueReportDialog(report)
    qtbot.addWidget(dialog)
    description = "Clicked Run" * (1000 if long_description else 1)
    dialog.description_edit.setPlainText(description)
    dialog.open_issue()
    # The report is replaced by a hint, the title and a short description are kept.
    assert len(urls[0]) <= issue_report_dialog.MAX_URL_LENGTH
    query = parse_qs(urlparse(urls[0]).query)
    assert query["title"] == ["Error report"]
    assert query["body"][0].endswith(issue_report_dialog.PASTE_HINT)
    assert (description in query["body"][0]) != long_description
    clipboard = QApplication.clipboard().text()
    assert description in clipboard and clipboard.endswith(report)


def test_cancel_report_does_not_share(qtbot, monkeypatch):
    monkeypatch.setattr(
        issue_report_dialog.QDesktopServices,
        "openUrl",
        lambda url: pytest.fail("Cancelled report must not open browser"),
    )
    QApplication.clipboard().setText("Previous clipboard")
    dialog = IssueReportDialog("Unshared report")
    qtbot.addWidget(dialog)
    dialog.reject()
    assert QApplication.clipboard().text() == "Previous clipboard"


def test_browser_failure_retains_report(qtbot, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        issue_report_dialog.QDesktopServices, "openUrl", lambda url: False
    )
    monkeypatch.setattr(
        issue_report_dialog.QMessageBox,
        "warning",
        lambda *args: warnings.append(args[2]),
    )
    dialog = IssueReportDialog("Reviewed report")
    qtbot.addWidget(dialog)
    dialog.open_issue()
    assert QApplication.clipboard().text().endswith("Reviewed report")
    assert f"{REPOSITORY}/issues/new" in warnings[0]
    assert dialog.result() != dialog.DialogCode.Accepted


@pytest.mark.parametrize(
    "private",
    [
        "/home/other person/dataset/raw.fif",
        r"C:\Users\Someone Else\dataset\raw.fif",
        r"\\private-server\share\raw.fif",
        "~/dataset/raw.fif",
        "someone@example.org",
        "192.168.12.3",
        "https://private-server.example.org/dataset",
    ],
)
def test_report_redacts_paths_and_addresses(private):
    report = issue_reporting.anonymize_report(f'Failed to load "{private}"\nValueError')
    assert private not in report
    assert "ValueError" in report


def test_report_redacts_local_identity(monkeypatch):
    monkeypatch.setattr(issue_reporting.getpass, "getuser", lambda: "privateuser")
    monkeypatch.setattr(
        issue_reporting.socket, "gethostname", lambda: "private-machine"
    )
    report = issue_reporting.anonymize_report(
        "privateuser on private-machine; privateuser@example.org"
    )
    assert "privateuser" not in report
    assert "private-machine" not in report
    assert "example.org" not in report


def test_redaction_failure_omits_private_text(qtbot, monkeypatch):
    def fail():
        raise OSError("Private identity lookup failure")

    monkeypatch.setattr(issue_reporting.socket, "gethostname", fail)
    report = issue_reporting.anonymize_report("Private original error")
    assert "Report redaction failed (OSError)" in report
    assert "Private" not in report
    reports = []
    monkeypatch.setattr(
        error_dialog.IssueReportDialog,
        "exec",
        lambda self: reports.append(self.report_edit.toPlainText()),
    )
    dialog = ErrorDialog(("ValueError", "Private message", "Private traceback"))
    qtbot.addWidget(dialog)
    monkeypatch.setattr(dialog, "_ask_diagnostics", lambda: False)
    dialog.open_issue()
    assert "Private" not in reports[0]
    assert "Private traceback" in dialog.display.toPlainText()


def test_diagnostics_are_minimal_and_do_not_reload(monkeypatch):
    def sys_info(*, fid, check_version):
        assert check_version is False
        fid.write('Python: test\nExecutable: "/private/env/python"\n')

    monkeypatch.setattr(issue_reporting.mne, "sys_info", sys_info)
    controller = SimpleNamespace(
        plugins={
            "public_module": SimpleNamespace(__version__="1.2"),
            "private_plugin": SimpleNamespace(),
            "private_package": SimpleNamespace(),
        },
        _config={
            "plugin_meta": {
                # Installed from a package index.
                "public_module": {
                    "plugin_type": "entry_point",
                    "distribution_name": "packaging",
                },
                "private_plugin": {
                    "plugin_type": "path",
                    "script_path": "/private/script.py",
                },
                # E.g. installed from a local folder.
                "private_package": {
                    "plugin_type": "entry_point",
                    "distribution_name": "private-package",
                },
            },
            "name": "private pipeline",
            "bids_dataset_name": "private dataset",
        },
        _profile={
            "selected_inputs": {
                "eeg": ["private-subject"],
                "meg": ["private-run"],
                "ieeg": ["private-session"],
                "subject": ["private-subject"],
                "private-task": ["secret"],
            }
        },
        raw_datatypes=("eeg", "meg", "ieeg"),
        get=lambda *args: pytest.fail("Must not reload config"),
        get_dataset_name=lambda: pytest.fail("Must not scan dataset"),
    )
    report = issue_reporting.collect_diagnostics(controller)
    assert "Python: test" in report
    assert "public_module: 1.2" in report
    assert "custom plugin 2" in report
    assert "custom plugin 3" in report
    assert "- eeg: 1" in report
    assert "- meg: 1" in report
    assert "- ieeg: 1" in report
    assert "private" not in report
    assert "secret" not in report
    assert "Installation: standalone executable" not in report
    monkeypatch.setattr(issue_reporting.sys, "frozen", True, raising=False)
    report = issue_reporting.collect_diagnostics(controller)
    assert "Installation: standalone executable" in report


def test_diagnostic_failures_do_not_obscure_original_error(monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("Private system details")

    monkeypatch.setattr(issue_reporting.mne, "sys_info", fail)
    report = issue_reporting.collect_diagnostics()
    assert "System information unavailable (RuntimeError)" in report
    assert "no active pipeline" in report
    assert "Private" not in report
    report = issue_reporting.collect_diagnostics(SimpleNamespace())
    assert "Pipeline information unavailable" in report


def test_apply_parameters_discovers_recordings_with_analysis_copy(qtbot, monkeypatch):
    from types import SimpleNamespace

    from mne_nodes.gui.dialogs import parameter_history_dialog

    recordings = ["available"]

    class AnalysisController:
        def available_recordings(self):
            return recordings

    analysis_controller = AnalysisController()
    controller = SimpleNamespace(
        selected_recordings=list, analysis_copy=lambda: analysis_controller
    )
    viewer = QWidget()
    qtbot.addWidget(viewer)
    viewer.ct = controller
    called = {}

    def run(parent, function, **kwargs):
        called["controller"] = function.__self__
        called["parent"] = parent
        return function()

    monkeypatch.setattr(
        parameter_history_dialog, "BackgroundTask", SimpleNamespace(run=run)
    )
    monkeypatch.setattr(
        parameter_history_dialog,
        "RecordingSelectionWidget",
        lambda *args, **kwargs: QWidget(),
    )
    dialog = parameter_history_dialog.ApplyParametersDialog(viewer)
    # Delete the parent, not the dialog: deleting the dialog would release its
    # last reference to the viewer, deleting the dialog again from its parent.
    qtbot.addWidget(viewer)

    assert called == {"controller": analysis_controller, "parent": viewer}
    assert dialog.selector is not None


def test_dialog_exports_and_progress(qtbot):
    assert dialogs.ErrorDialog is error_dialog.ErrorDialog
    assert dialogs.ProgressDialog.__module__.endswith(".progress_dialog")
    assert dialogs.show_error_dialog is error_dialog.show_error_dialog
    parent = QWidget()
    qtbot.addWidget(parent)
    about = AboutDialog(parent)
    qtbot.addWidget(about)
    # The about dialog shows these README sections, so they must not be renamed.
    readme = Path(__file__).parents[1] / "README.md"
    sections = readme_sections(readme.read_text(encoding="utf-8"))
    assert all(sections.get(heading) for heading in ABOUT_SECTIONS)
    assert not any(line.lstrip().startswith("<") for line in sections[""].splitlines())
    # Licenses are read from the installed metadata, mne-nodes' own preselected.
    licenses = LicensesDialog(about)
    qtbot.waitUntil(lambda: licenses._task is None)
    assert "mne-nodes" in set(licenses.table.dataframe["Package"])
    assert "BSD 3-Clause License" in licenses.text.toPlainText()
    # The fonts shipped with mne-nodes are listed with their license.
    names = list(licenses.table.dataframe["Package"])
    for family in FONT_LICENSES:
        licenses.table.view.selectRow(names.index(f"{family} (font)"))
        assert "SIL OPEN FONT LICENSE" in licenses.text.toPlainText()
    progress = ProgressDialog("Loading", maximum=2, parent=parent)
    qtbot.addWidget(progress)
    progress.set_value(2)
    assert progress.progress_bar.value() == 2


def test_license_of_sparse_metadata(tmp_path, monkeypatch):
    """Licenses missing in the Python metadata are read from Conda or its title."""
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    licenses = tmp_path / "pkgs" / "info" / "licenses"
    licenses.mkdir(parents=True)
    (licenses / "Copyright.txt").write_text("Copyright (c) Someone")
    (tmp_path / "conda-meta").mkdir()
    for name, conda_license in (("pyside6", "LGPL-3.0-only"), ("vtk", "BSD-3-Clause")):
        record = {
            "version": "1.0",
            "license": conda_license,
            "extracted_package_dir": str(tmp_path / "pkgs"),
        }
        path = tmp_path / "conda-meta" / f"{name}-1.0-py314_0.json"
        path.write_text(json.dumps(record))

    def distribution(name, version="1.0", extra=""):
        folder = tmp_path / f"{name}-{version}.dist-info"
        folder.mkdir()
        metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{extra}"
        (folder / "METADATA").write_text(metadata)
        return Distribution.at(folder)

    pyside = distribution("PySide6")
    assert license_name(pyside) == "LGPL-3.0-only"
    # The LGPL and the GPL it extends are shown, also if the package lacks them.
    assert list(license_texts(pyside)) == [
        "LGPL-3.0.txt",
        "GPL-3.0.txt",
        "Copyright.txt",
    ]
    vtk = distribution("vtk")
    assert license_name(vtk) == "BSD-3-Clause"
    assert license_texts(vtk) == {"Copyright.txt": "Copyright (c) Someone"}
    # The GPL of the program ffmpeg is not mentioned in the metadata.
    ffmpeg = distribution("imageio-ffmpeg", extra="License: BSD-2-Clause\n")
    assert list(license_texts(ffmpeg)) == ["ffmpeg.txt", "GPL-3.0.txt"]
    # The Conda metadata of another version does not apply.
    assert license_name(distribution("vtk", "2.0")) == "Unknown"
    text = "License: BSD 3-Clause License\n        \n        Copyright (c) pybv\n"
    assert license_name(distribution("pybv", extra=text)) == "BSD 3-Clause License"


def test_system_info_dialog(qtbot, monkeypatch, tmp_path):
    """The dialog shows mne.sys_info by section and the measurements, if any."""

    def sys_info(*, fid, **_):
        fid.write(
            "Platform             Windows-11\n\nCore\n + mne               1.13.2\n"
            " + numpy             2.5.5 (OpenBLAS 0.3)\n\nNumerical (optional)\n"
            " - unavailable       python-picard, cupy\n"
        )

    monkeypatch.setattr(system_info.mne, "sys_info", sys_info)
    settings = SimpleNamespace(settings_path=tmp_path / "settings.json")

    def shown():
        dialog = SystemInfoDialog(settings)
        qtbot.addWidget(dialog)
        qtbot.waitUntil(lambda: dialog._task is None)
        return dialog

    dialog = shown()
    info = dialog.tree.model._data
    assert info["System"]["Platform"] == "Windows-11"
    assert info["Core"] == {"mne": "1.13.2", "numpy": "2.5.5 (OpenBLAS 0.3)"}
    assert info["Numerical (optional)"] == {"Not installed": "python-picard, cupy"}
    assert dialog.table.isHidden()

    Measurements(measurements_path(settings)).add(
        [
            {"function": "plugin.step", "seconds": seconds, "memory": 1024**3}
            for seconds in (1, 2, 6)
        ]
        # The start of a process has no memory.
        + [{"function": "(start)", "seconds": 5}]
    )
    dialog = shown()
    assert not dialog.table.isHidden()
    rows = dialog.table.dataframe.set_index("Function")
    assert list(rows.loc["plugin.step"]) == [3, 2, 1]


def test_show_error_dialog_without_application(monkeypatch):
    monkeypatch.setattr(error_dialog.QApplication, "instance", lambda: None)
    monkeypatch.setattr(
        error_dialog, "ErrorDialog", lambda *args, **kwargs: pytest.fail("No GUI")
    )
    error_dialog.show_error_dialog(("ValueError", "Failed", "Traceback"))


def test_conditions_dialog_keeps_event_id_changes(ct, qtbot):
    """Editing event IDs keeps the changes of events not shown and never fails
    while two events have the same name."""
    from mne_nodes.backend.events import discover_recording_event_ids
    from mne_nodes.gui.dialogs.conditions_dialog import ConditionsDialog

    hidden = {"hidden": {"name": "other", "value": 9}}
    ct.set(
        "conditions",
        [
            {
                "name": "Set",
                "recordings": {"mode": "entities"},
                "event_id": {},
                "event_id_changes": hidden,
                "conditions": {},
            }
        ],
    )
    dialog = ConditionsDialog(ct)
    qtbot.addWidget(dialog)
    recordings = [recording for recording, _, _ in discover_recording_event_ids(ct)]
    dialog._discovered([(recordings[0], {"a": 1, "b": 2}, {})])
    # The rules of earlier versions become the recordings they select.
    assert dialog.current_set["recordings"] == {
        "mode": "recordings",
        "recordings": [recordings[0].basename],
    }
    dialog.change_dataset_check.setChecked(True)
    # Renamed a to c and b to a, then the name of c is cleared.
    for event_id in ({"c": 1, "a": 2}, {"": 1, "a": 2}):
        dialog.event_ids.clear()
        dialog.event_ids.update(event_id)
        dialog._event_ids_edited()
        assert dialog.current_set["event_id_changes"] == {
            **hidden,
            "a": {"name": "c", "value": 1},
            "b": {"name": "a", "value": 2},
        }
    # Events become conditions of the same name, which never replace others.
    own = {"events": ["b"], "query": "x > 1"}
    dialog.current_set["conditions"]["a"] = own
    dialog.dataset_event_ids[recordings[0].basename] = {"a": 1, "b/c": 2}
    dialog._restore_dataset_ids()
    dialog.add_event_conditions(["a", "b/c"])
    assert dialog.current_set["conditions"] == {
        "a": own,
        "b/c": {"events": ["b/c"], "query": ""},
    }
