"""FreeSurfer execution contracts without requiring a FreeSurfer installation."""

import json
import os
import pickle
import shutil
import subprocess
import sys
from importlib import import_module
from pathlib import Path
from types import ModuleType

import pytest
from mne_bids import get_bids_path_from_fname

from mne_nodes.backend import freesurfer
from mne_nodes.backend._freesurfer_worker import PathPickler
from mne_nodes.backend.code_generation import CodeGenerator
from mne_nodes.backend.execution import build_command
from mne_nodes.backend.pipeline_script import Pipeline
from mne_nodes.backend.subject_files import SubjectFiles, expected_up_to_date


@pytest.fixture
def external_plugin(ct):
    """Keep core routing tests independent of optional plugin installations."""
    plugin = ModuleType("test_external_plugin")
    plugin.PLUGIN_NAME = "external_test"
    plugin.CONFIG_PATH = {
        "recon-all": {
            "command": ["recon-all"],
            "command_args": {
                "subject": "-s",
                "all": "-all",
                "t1": "-i",
                "extra_args": None,
            },
            "uses_freesurfer": True,
            "inputs": {"subject": {"accepted_ports": ["subject"]}},
            "parameters": {},
            "outputs": {},
            "class_name": None,
            "target": "file",
        },
        "make_watershed_bem": {
            "module_name": "mne.bem",
            "uses_freesurfer": True,
            "inputs": {"subject": {"accepted_ports": ["subject"]}},
            "parameters": {"subjects_dir": {"gui": "PathGui", "default": None}},
            "outputs": {},
            "class_name": None,
            "target": "file",
        },
    }
    ct.load_plugin_module(plugin)
    return plugin


def test_stream_failure_and_invalid_commands(capsys):
    """Drain output of failing processes and reject non-sequence commands."""
    with pytest.raises(subprocess.CalledProcessError) as error:
        freesurfer.stream_subprocess(
            [
                sys.executable,
                "-c",
                "import sys; print('first'); print('last', file=sys.stderr); sys.exit(7)",
            ]
        )
    assert error.value.returncode == 7
    output = capsys.readouterr().out
    assert "first" in output and "last" in output
    for command in ([], "recon-all"):
        with pytest.raises(ValueError, match="nonempty argument sequence"):
            freesurfer.run_freesurfer_subprocess(command, "subjects")


def test_wsl_argv_and_paths_are_not_shell_interpolated(monkeypatch):
    monkeypatch.setattr(freesurfer, "iswin", True)
    calls = []

    def capture(argv):
        calls.append(argv)
        return (
            "/mnt/c/subjects with spaces" if argv[-1].endswith("spaces") else argv[-1]
        )

    monkeypatch.setattr(freesurfer, "_capture", capture)
    streamed = []
    monkeypatch.setattr(
        freesurfer, "stream_subprocess", lambda argv, **kwargs: streamed.append(argv)
    )
    command = ["tool", "-i", r"C:\subjects with spaces", "$(touch SHOULD_NOT_EXIST)"]
    original = command.copy()
    runtime = freesurfer.FreeSurferRuntime("/opt/fs", None, "Ubuntu")
    freesurfer.run_freesurfer_subprocess(
        command, r"C:\subjects with spaces", runtime=runtime
    )
    assert command == original
    argv = streamed[0]
    assert argv[:4] == ["wsl.exe", "--distribution", "Ubuntu", "--exec"]
    assert argv[-4:] == [
        "tool",
        "-i",
        "/mnt/c/subjects with spaces",
        "$(touch SHOULD_NOT_EXIST)",
    ]
    assert all(call[4:7] == ["wslpath", "-a", "-u"] for call in calls)
    assert runtime.python is None  # Commands need no Linux Python.


@pytest.mark.parametrize("windows", [False, True])
def test_discovery_uses_environment_and_distro(monkeypatch, windows):
    """Discover runtime paths via the platform shell and surface setup errors."""
    monkeypatch.setattr(freesurfer, "iswin", windows)
    original_capture = freesurfer._capture
    calls = []

    def capture(argv):
        calls.append(argv)
        return "setup chatter\nMNE_NODES_FS=/opt/fs\nMNE_NODES_PYTHON=/env/bin/python"

    monkeypatch.setattr(freesurfer, "_capture", capture)
    runtime = freesurfer.discover_freesurfer(distribution="Ubuntu")
    assert runtime == freesurfer.FreeSurferRuntime(
        "/opt/fs", "/env/bin/python", "Ubuntu"
    )
    # A test command shows e.g. a missing license, still returning what was found.
    assert freesurfer.check_freesurfer("Ubuntu").error == ""

    def without_license(argv):
        if freesurfer._TEST in argv:
            raise RuntimeError("FreeSurfer license file not found")
        return capture(argv)

    monkeypatch.setattr(freesurfer, "_capture", without_license)
    check = freesurfer.check_freesurfer("Ubuntu")
    assert check.runtime == runtime and "license" in check.error
    assert calls[0][-2:] == ["mne-nodes", "" if windows else sys.executable]
    if windows:
        assert calls[0][:4] == ["wsl.exe", "--distribution", "Ubuntu", "--exec"]
    else:
        assert calls[0][:2] == ["bash", "-lic"]
    monkeypatch.setattr(
        freesurfer.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 2, "", "missing FS"),
    )
    monkeypatch.setattr(freesurfer, "_capture", original_capture)
    with pytest.raises(RuntimeError, match="missing FS"):
        freesurfer.discover_freesurfer()


@pytest.mark.skipif(sys.platform == "win32", reason="Native bash setup test")
def test_native_setup_isolated_and_arguments_literal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(freesurfer, "iswin", False)
    home = tmp_path / "fake FS"
    home.mkdir()
    (home / "SetUpFreeSurfer.sh").write_text(
        "export MNE_NODES_TEST_FS=ready\nexport SUBJECTS_DIR=wrong\n"
    )
    runtime = freesurfer.FreeSurferRuntime(str(home), sys.executable)
    freesurfer.run_freesurfer_subprocess(
        [
            sys.executable,
            "-c",
            (
                "import os,sys; print(os.environ['MNE_NODES_TEST_FS']); "
                "print(os.environ['SUBJECTS_DIR']); print(sys.argv[1]); "
                "print('own session:', os.getsid(0) == os.getpid())"
            ),
            "$(echo INJECTION)",
        ],
        tmp_path / "subjects with spaces",
        runtime=runtime,
    )
    output = capsys.readouterr().out
    assert "ready" in output
    assert str(tmp_path / "subjects with spaces") in output
    assert "$(echo INJECTION)" in output
    # Without a terminal, the interactive bash can't stop a backgrounded app.
    assert "own session: True" in output
    assert "MNE_NODES_TEST_FS" not in os.environ


def test_python_worker_result_and_path_pickling(tmp_path, monkeypatch):
    import mne

    monkeypatch.setattr(freesurfer, "iswin", False)
    monkeypatch.setattr(
        freesurfer,
        "run_freesurfer_subprocess",
        lambda command, *args, **kwargs: freesurfer.stream_subprocess(command),
    )
    runtime = freesurfer.FreeSurferRuntime("unused", sys.executable)
    result = freesurfer.run_freesurfer_function(
        json.loads, {"s": '{"value": [1, 2]}'}, tmp_path, runtime=runtime
    )
    assert result == {"value": [1, 2]}
    info = mne.create_info(["MEG001", "MEG002"], 1000, "mag")
    info["bads"] = ["MEG002"]
    result = freesurfer.run_freesurfer_function(
        mne.pick_info, {"info": info, "sel": [0, 1]}, tmp_path, runtime=runtime
    )
    assert isinstance(result, mne.Info)
    assert result["bads"] == ["MEG002"]
    package = tmp_path / "local_fs_fixture"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "helper.py").write_text(
        "from dataclasses import dataclass\n"
        "@dataclass\n"
        "class Payload:\n"
        "    value: int\n",
        encoding="utf-8",
    )
    (package / "functions.py").write_text(
        "from .helper import Payload\n"
        "def transform(payload):\n"
        "    return payload.value\n"
        "def fail():\n"
        "    raise ValueError('no surfaces')\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    function = import_module("local_fs_fixture.functions").transform
    payload = import_module("local_fs_fixture.helper").Payload(42)
    assert (
        freesurfer.run_freesurfer_function(
            function, {"payload": payload}, tmp_path, runtime=runtime
        )
        == 42
    )
    # Errors arrive with the traceback of the function only.
    function = import_module("local_fs_fixture.functions").fail
    with pytest.raises(freesurfer.ExternalError) as error:
        freesurfer.run_freesurfer_function(function, {}, tmp_path, runtime=runtime)
    assert error.value.error == "ValueError: no surfaces"
    assert "in fail" in error.value.traceback
    assert "_freesurfer_worker" not in str(error.value)
    path_file = tmp_path / "paths.pkl"
    with path_file.open("wb") as stream:
        PathPickler(stream, lambda text: text + "-translated").dump(tmp_path)
    with path_file.open("rb") as stream:
        assert pickle.load(stream) == Path(str(tmp_path) + "-translated")


def test_command_arguments():
    metadata = {
        "command": ["tool"],
        "command_args": {
            "subject": "-s",
            "enabled": "-all",
            "off": "-off",
            "optional": "-i",
            "repeated": "-v",
            "extra": None,
        },
    }
    assert build_command(
        metadata,
        {
            "subject": "a subject",
            "enabled": True,
            "off": False,
            "optional": None,
            "repeated": [1, 2],
            "extra": ["--x", "literal;value"],
        },
    ) == [
        "tool",
        "-s",
        "a subject",
        "-all",
        "-v",
        "1",
        "-v",
        "2",
        "--x",
        "literal;value",
    ]
    with pytest.raises(ValueError, match="No command argument mapping"):
        build_command(metadata, {"typo": 1})


def test_command_nodes_pipeline_and_roundtrip(qtbot, ct, monkeypatch, external_plugin):
    from mne_nodes.gui.node.function_node import CommandNode
    from mne_nodes.gui.node.node_viewer import NodeViewer

    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    node = viewer.add_function_node("recon-all")
    duplicate = viewer.add_function_node("recon-all")
    assert isinstance(node, CommandNode)
    assert ct.get_function_meta(duplicate.name)["command"] == ["recon-all"]
    saved = viewer.to_dict()
    viewer.from_dict(saved)
    assert all(isinstance(item, CommandNode) for item in viewer.function_nodes.values())

    bp = next(iter(ct.get("selected_inputs").get("eeg", [])), None)
    if bp is None:
        ct.set("selected_inputs", {"eeg": ["placeholder"]})
    description, _ = viewer.function_nodes["recon-all"].get_description()
    description["inputs"] = {"subject": ["Input"]}
    code = CodeGenerator(ct, {"file": [description]}).code
    assert "    nodes.recon_all(subject=subject)\n" in code
    compile(code, "<command-pipeline>", "exec")
    # Node names that are no Python names are spelled with underscores.
    nodes = Pipeline(ct).nodes
    assert (nodes.recon_all.name, nodes.recon_all_1.name) == (node.name, duplicate.name)


def test_builtin_recon_all_reconstructs_the_anatomy(ct, monkeypatch, tmp_path):
    """The built-in node gets the subject from the T1 image and never repeats it."""
    image = tmp_path / "sub-01_T1w.nii.gz"
    commands = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.run_freesurfer_subprocess",
        lambda argv, *args, **kwargs: commands.append(argv),
    )
    monkeypatch.setattr(ct, "freesurfer_runtime", lambda: None)
    parameters = ct.func_parameters("recon-all")
    assert ct.execute_external("recon-all", anat=image, **parameters) == "sub-01"
    assert commands == [["recon-all", "-s", "sub-01", "-i", str(image), "-all"]]
    with pytest.raises(ValueError, match="requires 'anat'"):
        ct.execute_external("recon-all")
    # A finished reconstruction from elsewhere is used as it is.
    files = ct.get_function_meta("recon-all")["subject_files"]
    folder = tmp_path / "sub-01"
    assert not expected_up_to_date(folder, "recon-all", parameters, files)
    for name in files:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).touch()
    assert expected_up_to_date(folder, "recon-all", parameters, files)


def test_plugin_replaces_builtin_recon_all(ct, external_plugin):
    """Plugins providing the node, as the former FreeSurfer plugin, take its place."""
    assert ct.get_plugin_from_function("recon-all") == "external_test"
    ct.remove_plugin("external_test")
    assert ct.get_function_meta("recon-all")["bids_subject_from"] == "anat"
    assert "make_watershed_bem" not in ct.function_meta


def test_freeview_shows_existing_files(tmp_path, monkeypatch):
    monkeypatch.setattr(freesurfer, "_linux_path", lambda path, _: "/subjects")
    monkeypatch.setattr(freesurfer, "iswin", True)
    with pytest.raises(FileNotFoundError, match="no images"):
        freesurfer.freeview_command("sub-01", tmp_path)
    for name in ("mri/T1.mgz", "surf/lh.pial"):
        path = tmp_path / "sub-01" / name
        path.parent.mkdir(parents=True)
        path.touch()
    assert freesurfer.freeview_command("sub-01", tmp_path) == [
        "freeview",
        "-v",
        "/subjects/sub-01/mri/T1.mgz",
        "-f",
        "/subjects/sub-01/surf/lh.pial:edgecolor=red",
    ]


def test_controller_routes_commands_and_python(ct, monkeypatch, external_plugin):
    runtime = freesurfer.FreeSurferRuntime("/fs", "/python")
    monkeypatch.setattr(ct, "freesurfer_runtime", lambda: runtime)
    commands = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.run_freesurfer_subprocess",
        lambda argv, *args, **kwargs: commands.append(argv),
    )
    ct.execute_external("recon-all", subject="sample", all=True, t1=None, extra_args=[])
    assert commands == [["recon-all", "-s", "sample", "-all"]]
    calls = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.run_freesurfer_function",
        lambda function, kwargs, *args, **options: calls.append((function, kwargs)),
    )
    ct.execute_external("make_watershed_bem", subject="sample", subjects_dir="ignored")
    assert calls[0][0].__name__ == "make_watershed_bem"
    assert calls[0][1]["subjects_dir"] == ct.subjects_dir
    ct.get_function_meta("make_watershed_bem")["outputs"] = {"subject": {}}
    assert ct.execute_external("make_watershed_bem", subject="sample") == "sample"
    # The FreeSurfer directory is that of the dataset, whatever a pipeline stored.
    parameters = ct.get_function_meta("make_watershed_bem")["parameters"]
    parameters["fs_subjects_dir"] = {"gui": "PathGui", "default": None}
    for name in ("subjects_dir", "fs_subjects_dir"):
        ct.set_parameter(name, "elsewhere", "make_watershed_bem")
        assert ct.parameter(name, "make_watershed_bem") == ct.subjects_dir

    # Plain commands pass outputs through only after a successful run.
    metadata = ct.get_function_meta("recon-all")
    metadata["uses_freesurfer"] = False
    metadata["outputs"] = {"subject": {}, "t1": {}}
    commands = []
    monkeypatch.setattr(
        "mne_nodes.backend.controller.stream_subprocess", commands.append
    )
    assert ct.execute_external("recon-all", subject="sample", t1="image.nii") == (
        "sample",
        "image.nii",
    )
    with pytest.raises(ValueError, match="outputs must name supplied arguments"):
        ct.execute_external("recon-all", subject="sample")
    assert len(commands) == 1

    def fail(argv):
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr("mne_nodes.backend.controller.stream_subprocess", fail)
    with pytest.raises(freesurfer.ExternalError, match="recon-all ended"):
        ct.execute_external("recon-all", subject="sample", t1="image.nii")


@pytest.mark.skipif(
    os.environ.get("MNENODES_TEST_FREESURFER") != "1",
    reason="Opt-in integration test needs FreeSurfer, MNE and a valid license",
)
def test_real_watershed_temporary_subject(tmp_path):
    """Verify actual surfaces, not just a successful subprocess exit code."""
    import mne

    runtime = freesurfer.discover_freesurfer()
    source = f"{runtime.fs_path}/subjects/fsaverage/mri/T1.mgz"
    if freesurfer.iswin:
        source = freesurfer._capture(
            [*freesurfer._wsl_prefix(runtime.distribution), "wslpath", "-w", source]
        )
    subjects = tmp_path / "subjects with spaces"
    mri_dir = subjects / "smoke" / "mri"
    mri_dir.mkdir(parents=True)
    shutil.copy2(source, mri_dir / "T1.mgz")
    freesurfer.run_freesurfer_subprocess(
        ["mri_convert", "--version"], subjects, runtime=runtime
    )
    result = freesurfer.run_freesurfer_function(
        mne.bem.make_watershed_bem,
        {"subject": "smoke", "subjects_dir": subjects, "show": False},
        subjects,
        runtime=runtime,
    )
    assert result is None
    for surface in ("inner_skull", "outer_skull", "outer_skin"):
        output = subjects / "smoke" / "bem" / f"{surface}.surf"
        vertices, triangles = mne.read_surface(output)
        assert vertices.shape[0] > 0 and vertices.shape[1] == 3
        assert triangles.shape[0] > 0 and triangles.shape[1] == 3


def test_subject_files_up_to_date(qtbot, ct, monkeypatch, external_plugin):
    """Nodes only writing files of a subject run again only if something changed."""
    from mne_nodes.gui.node.function_node import FunctionNode
    from mne_nodes.gui.node.node_viewer import NodeViewer

    name = "make_watershed_bem"
    meta = ct.get_function_meta(name)
    meta["outputs"] = {"subject": {"accepted_ports": ["subject"]}}
    meta["parameters"].update(
        overwrite={"gui": "BoolGui", "default": False},
        volume={"gui": "StringGui", "default": "T1"},
    )
    path = get_bids_path_from_fname(next(ct.bids_root.rglob("*_eeg.vhdr")))
    folder = ct.ensure_subjects_dir(False) / "shared"
    for part in ("mri", "surf", "label"):
        (folder / part).mkdir(parents=True)
    ct.set("coreg_subjects", {path.basename: "shared"})
    ct.set("selected_inputs", {"eeg": [path.basename]})
    surface = folder / "bem.surf"
    surface.write_text("edited by hand")
    calls = []

    def watershed(function, kwargs, *args, **options):
        if surface.exists() and not kwargs["overwrite"]:
            raise freesurfer.ExternalError("already exists")
        calls.append(kwargs["volume"])
        surface.write_text(f"{kwargs['volume']} {len(calls)}")
        if kwargs["volume"] == "broken":
            raise freesurfer.ExternalError("broken")

    monkeypatch.setattr(
        "mne_nodes.backend.controller.run_freesurfer_function", watershed
    )
    monkeypatch.setattr(ct, "freesurfer_runtime", lambda: None)

    def run(**kwargs):
        pipeline = Pipeline(ct)
        for recording in pipeline.recordings("eeg", [path.basename]):
            node = pipeline.nodes.make_watershed_bem
            assert node(subject=recording.load_subject(), **kwargs) == "shared"
        return len(calls)

    # Files mne-nodes did not write are only replaced on request.
    for _ in range(2):
        with pytest.raises(freesurfer.ExternalError, match="already exists"):
            run()
    # If the node declares them, it is skipped and they are used.
    meta["subject_files"] = ["{subject}.done", "bem.surf"]
    (folder / "shared.done").touch()
    assert run() == run() == 0
    assert expected_up_to_date(folder, name, {}, meta["subject_files"])
    assert surface.read_text() == "edited by hand"
    assert run(force=True) == 1
    assert run() == 1
    assert run(force=True) == 2
    ct.set_parameter("volume", "brain", name)
    assert not expected_up_to_date(folder, name, ct.func_parameters(name))
    assert run() == run() == 3
    # Also expected when estimating the time of a run
    assert expected_up_to_date(folder, name, ct.func_parameters(name))
    surface.unlink()
    assert run() == run() == 4
    # A failed run leaves files that are not up to date.
    ct.set_parameter("volume", "broken", name)
    with pytest.raises(freesurfer.ExternalError, match="broken"):
        run()
    ct.set_parameter("volume", "brain", name)
    assert run() == run() == 6
    # If only some of the declared files exist, it writes them without being asked.
    shutil.rmtree(folder / "mne-nodes")
    (folder / "shared.done").unlink()
    assert run() == run() == 7
    # Files of others are also outdated after a new reconstruction.
    shutil.rmtree(folder / "mne-nodes")
    (folder / "shared.done").touch()
    files = SubjectFiles(folder, name, {}, {}, ["recon-all"], meta["subject_files"])
    assert files.exist_unrecorded() and not files.outdated()
    record = folder / "mne-nodes" / "recon-all.json"
    record.parent.mkdir()
    record.write_text("{}")
    later = surface.stat().st_mtime + 10
    os.utime(record, (later, later))
    assert files.outdated() and not files.exist_unrecorded()

    # The button replaces the parameter of the function, also in older pipelines.
    ct.set_parameter("overwrite", True, name)
    viewer = NodeViewer(ct)
    qtbot.addWidget(viewer)
    # As loading a pipeline does, since new nodes start with the defaults
    node = viewer.add_function_node(node=FunctionNode(ct, name=name))
    assert node.overwrite_files and "overwrite" not in node.parameter_guis
    assert ct.parameter("overwrite", name) is False
    for checked in (True, False):
        node.files_button.setChecked(checked)
        viewer.from_dict(viewer.to_dict())
        node = viewer.function_nodes[name]
        assert node.overwrite_files is checked
        description, _ = node.get_description()
        description["inputs"] = {"subject": ["Input"]}
        code = CodeGenerator(ct, {"file": [description]}).code
        assert ("force=True" in code) is checked
