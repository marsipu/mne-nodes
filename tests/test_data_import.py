"""Sample BIDS imports expose anatomy, segmentation and head-to-MRI transforms."""

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import mne
import nibabel as nib
import numpy as np
import pytest
from mne_bids import BIDSPath, read_raw_bids

from mne_nodes.backend import bids_conversion, data_import
from mne_nodes.backend.bids_conversion import RecordingImport, convert_recordings
from mne_nodes.backend.bids_editing import (
    RecordingLabels,
    dataset_recordings,
    relabel_recordings,
    remove_recordings,
)
from mne_nodes.backend.bids_mapping import (
    BIDSRecording,
    convert_run_labels,
    infer_bids_sessions,
    recordings_from_pattern,
)
from mne_nodes.backend.coregistration import trans_path
from mne_nodes.backend.example_datasets import EXAMPLE_DATASETS


def test_shared_bids_mapping_helpers():
    recordings = [
        BIDSRecording("01_rest_a", "old"),
        BIDSRecording("01_rest_b", "old"),
        BIDSRecording("unmatched", "old"),
    ]
    matched, skipped, entities = recordings_from_pattern(
        recordings, "{subject}_{task}_{run}"
    )
    assert skipped == ["unmatched"]
    assert entities == {"subject", "task", "run"}
    convert_run_labels(matched)
    date = datetime(2020, 1, 1, tzinfo=UTC)
    inferred = infer_bids_sessions(
        matched, {r.name: {"dig": None, "meas_date": date} for r in matched}
    )
    assert [(r.subject, r.task, r.session, r.run) for r in inferred] == [
        ("01", "rest", "01", "1"),
        ("01", "rest", "01", "2"),
    ]
    assert recordings[0].subject == "old"
    assert matched[0].session == ""


@pytest.mark.parametrize("datatype", ["meg", "eeg"])
def test_convert_recordings_preserves_sources_and_existing_dataset(
    tmp_path, monkeypatch, datatype
):
    source_dir = tmp_path / "originals"
    source_dir.mkdir()
    sources = []
    for index in range(3):
        extension = ".fif.gz" if index == 2 else ".fif"
        source = source_dir / f"source{index}-raw{extension}"
        channel = "MEG0111" if datatype == "meg" else "Fp1"
        kind = "mag" if datatype == "meg" else "eeg"
        raw = mne.io.RawArray(np.zeros((1, 200)), mne.create_info([channel], 100, kind))
        raw.set_annotations(mne.Annotations([0.5], [0.1], ["stimulus"]))
        raw.save(source)
        sources.append(source)
    original = {path: path.read_bytes() for path in sources}
    root = tmp_path / "bids"
    root.mkdir()
    first = RecordingImport(
        sources[0], "01", "rest", session="01", run="01", line_freq=50
    )
    with pytest.raises(ValueError):
        convert_recordings([], root)
    assert not list(root.iterdir())
    lock_path = root / ".mne-nodes-import.lock"
    lock_path.write_text("existing data", encoding="utf-8")
    with pytest.raises(FileExistsError):
        convert_recordings([first], root)
    assert lock_path.read_text(encoding="utf-8") == "existing data"
    lock_path.unlink()
    path = convert_recordings([first], root)[0]
    assert path.datatype == datatype
    with read_raw_bids(path) as raw:
        assert raw.info["line_freq"] == 50
        assert "stimulus" in raw.annotations.description
    participants = root / "participants.tsv"
    lines = participants.read_text(encoding="utf-8").splitlines()
    participants.write_text(
        "\n".join([lines[0] + "\tcustom", lines[1] + "\tkeep"]) + "\n", encoding="utf-8"
    )
    derivative = root / "derivatives" / "analysis" / "user-file.txt"
    derivative.parent.mkdir(parents=True)
    derivative.write_text("unchanged", encoding="utf-8")
    second = RecordingImport(
        sources[1], "01", "rest", session="01", run="02", line_freq=50
    )
    new_path = convert_recordings([second], root)[0]
    assert new_path.fpath.exists()
    assert participants.read_text(encoding="utf-8").splitlines()[1].endswith("\tkeep")
    assert derivative.read_text(encoding="utf-8") == "unchanged"
    assert {path: path.read_bytes() for path in sources} == original
    before = {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }
    duplicate = RecordingImport(sources[2], "01", "rest", session="01", run="1")
    with pytest.raises(FileExistsError):
        convert_recordings([duplicate], root)
    assert {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    } == before

    third = RecordingImport(sources[2], "02", "rest", line_freq=50)
    create_file = bids_conversion._create_file
    calls = 0

    def fail_after_one(source, target):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("Simulated publication failure")
        create_file(source, target)

    monkeypatch.setattr(bids_conversion, "_create_file", fail_after_one)
    with pytest.raises(OSError, match="Simulated publication failure"):
        convert_recordings([third], root)
    assert {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    } == before
    assert {path: path.read_bytes() for path in sources} == original
    assert not (root / "sub-02").exists()
    monkeypatch.setattr(bids_conversion, "_create_file", create_file)
    replace_metadata = bids_conversion._replace_metadata
    calls = 0

    def fail_after_update(source, target):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("Simulated metadata failure")
        replace_metadata(source, target)

    monkeypatch.setattr(bids_conversion, "_replace_metadata", fail_after_update)
    extra_run = RecordingImport(sources[2], "01", "rest", session="01", run="03")
    new_participant = RecordingImport(sources[0], "02", "rest")
    with pytest.raises(OSError, match="Simulated metadata failure"):
        convert_recordings([extra_run, new_participant], root)
    assert {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    } == before
    assert not (root / "sub-02").exists()


def test_import_selects_converted_recording(main_window, tmp_path, monkeypatch):
    """The input node can immediately use a newly converted source recording."""
    import mne_nodes
    from mne_nodes.gui.dialogs import recording_import_dialog
    from mne_nodes.gui.dialogs.recordings_dialog import RecordingsDialog

    monkeypatch.setattr(mne_nodes, "gui_mode", True)
    warnings = []
    monkeypatch.setattr(
        recording_import_dialog,
        "warning_message",
        lambda message, parent=None: warnings.append(message),
    )
    originals = tmp_path / "originals"
    (originals / "nested").mkdir(parents=True)
    source = originals / "nested" / "pp1_rest_1-raw.fif"
    raw = mne.io.RawArray(np.zeros((1, 200)), mne.create_info(["MEG0111"], 100, "mag"))
    raw.set_meas_date(datetime(2020, 1, 1, tzinfo=UTC))
    raw.save(source)
    (originals / "broken.fif").write_bytes(b"not a recording")
    (originals / "notes.bad").write_text("ignored", encoding="utf-8")
    root = tmp_path / "converted"
    root.mkdir()
    main_window.show_recordings("import")
    recordings_dialog = main_window.findChild(RecordingsDialog)
    dialog = recordings_dialog.importer
    dialog.destination.setText(str(root))
    # Unreadable files in a folder are skipped and reported, not fatal.
    dialog.add_sources([originals])
    assert [info.source for info in dialog.infos] == [source]
    assert len(warnings) == 1 and "broken.fif" in warnings[0]
    dialog.pattern.setText("{subject}_{task}_{run}-raw")
    dialog._apply_pattern()
    dialog._infer_sessions()
    dialog._import()
    assert not recordings_dialog.isVisible()
    controller = main_window.controller
    assert controller.bids_root == root
    selected = controller.selected_recordings()
    assert len(selected) == 1
    assert (selected[0].subject, selected[0].task, selected[0].session) == (
        "pp1",
        "rest",
        "01",
    )
    assert selected[0].fpath.is_file()
    assert main_window.viewer.input_node.output(port_name="meg").isEnabled()
    assert source.is_file()


def test_relabel_and_remove_recordings(main_window, tmp_path, monkeypatch):
    """Edited recordings keep their sidecars, results and selection."""
    from qtpy.QtCore import Qt

    import mne_nodes
    from mne_nodes.gui.dialogs import recording_editor_dialog
    from mne_nodes.gui.dialogs.recordings_dialog import RecordingsDialog

    monkeypatch.setattr(mne_nodes, "gui_mode", True)
    answer = Mock(return_value=True)
    monkeypatch.setattr(recording_editor_dialog, "ask_user", answer)
    monkeypatch.setattr(
        recording_editor_dialog, "ask_user_custom", lambda *a, **k: True
    )
    root = tmp_path / "relabel-bids"
    root.mkdir()
    recordings = []
    for run in (1, 2):
        source = tmp_path / f"run{run}-raw.fif"
        raw = mne.io.RawArray(np.zeros((1, 200)), mne.create_info(["Fp1"], 100, "eeg"))
        raw.set_annotations(mne.Annotations([0.5], [0.1], ["stimulus"]))
        raw.save(source)
        recordings.append(RecordingImport(source, "01", "rest", run=str(run)))
    first, second = convert_recordings(recordings, root)
    controller = main_window.controller
    controller.bids_root = root
    controller.set_selected_recordings([first, second])
    sidecar = first.copy().update(extension=".json").fpath
    sidecar.write_text(
        json.dumps({**json.loads(sidecar.read_text()), "Custom": "kept"}),
        encoding="utf-8",
    )
    result = first.copy().update(
        root=controller.ensure_deriv_root(), suffix="epo", check=False
    )
    result.fpath.parent.mkdir(parents=True)
    result.fpath.write_text("result", encoding="utf-8")
    result_sidecar = result.fpath.with_suffix(".json")
    result_sidecar.write_text(
        json.dumps({"Sources": [f"bids:raw:sub-01/eeg/{first.fpath.name}"]}),
        encoding="utf-8",
    )

    main_window.show_recordings("manage")
    recordings_dialog = main_window.findChild(RecordingsDialog)
    dialog = recordings_dialog.editor
    assert [path.fpath.name for path in dialog.recordings] == [
        first.fpath.name,
        second.fpath.name,
    ]
    model = dialog.table.model
    model.setData(model.index(0, 2), "02", Qt.ItemDataRole.EditRole)
    model.setData(model.index(0, 4), "a", Qt.ItemDataRole.EditRole)
    # Closing asks before it discards edits, and reading again keeps them.
    answer.return_value = False
    assert not recordings_dialog.close()
    dialog.reload()
    answer.return_value = True
    dialog._apply()
    moved = BIDSPath(
        subject="02",
        session="a",
        task="rest",
        run="1",
        datatype="eeg",
        suffix="eeg",
        extension=first.extension,
        root=root,
    )
    assert not first.fpath.exists() and not sidecar.exists()
    assert (
        json.loads(moved.copy().update(extension=".json").fpath.read_text())["Custom"]
        == "kept"
    )
    with read_raw_bids(moved) as raw:
        assert "stimulus" in raw.annotations.description
    assert {path.basename for path in controller.selected_recordings()} == {
        moved.basename,
        second.basename,
    }
    moved_result = moved.copy().update(root=result.root, suffix="epo", check=False)
    assert moved_result.fpath.read_text(encoding="utf-8") == "result"
    assert json.loads(moved_result.fpath.with_suffix(".json").read_text()) == {
        "Sources": [f"bids:raw:sub-02/ses-a/eeg/{moved.fpath.name}"]
    }

    names = [path.fpath.name for path in dialog.recordings]
    dialog.table.view.selectRow(names.index(moved.fpath.name))
    dialog._remove_selected()
    assert not moved.fpath.exists() and not moved_result.fpath.exists()
    assert not (root / "sub-02").exists()
    assert "sub-02" not in (root / "participants.tsv").read_text(encoding="utf-8")
    assert [path.basename for path in controller.selected_recordings()] == [
        second.basename
    ]
    assert second.fpath.is_file()


@pytest.fixture
def tiny_copy(tmp_path):
    """Copy the sources of the small dataset, which has sessions and MEG files."""
    return shutil.copytree(
        Path(__file__).parent / "tiny_bids",
        tmp_path / "bids",
        ignore=shutil.ignore_patterns("derivatives"),
    )


def test_relabel_recordings_moves_session_files(tiny_copy):
    """Relabelling leaves no remnants, unless information would be lost."""
    root = tiny_copy

    def relabel(subject, new_subject, session):
        recording = next(r for r in dataset_recordings(root) if r.subject == subject)
        labels = RecordingLabels(
            recording, new_subject, recording.task, session, recording.run or ""
        )
        relabel_recordings(root, [labels])
        return (root / "participants.tsv").read_text(encoding="utf-8")

    def sessions(subject):
        return root / f"sub-{subject}" / f"sub-{subject}_sessions.tsv"

    description = sessions("01").with_suffix(".json").read_bytes()
    participants = relabel("01", "03", "a")
    assert not (root / "sub-01").exists()
    assert "sub-01" not in participants and "sub-03\t29\tF" in participants
    text = sessions("03").read_text(encoding="utf-8")
    assert "ses-a\t2000" in text and "Parkinson" in text and "ses-eeg" not in text
    assert sessions("03").with_suffix(".json").read_bytes() == description

    meg = root / "sub-02" / "ses-meg" / "meg"
    calibration = {p.name: p.read_bytes() for p in meg.glob("*_acq-c*")}
    assert len(calibration) == 2
    assert "sub-02" not in relabel("02", "04", "b")
    assert not (root / "sub-02").exists()
    assert {p.name: p.read_bytes() for p in root.glob("sub-04/ses-b/meg/*_acq-c*")} == {
        name.replace("sub-02_ses-meg", "sub-04_ses-b"): content
        for name, content in calibration.items()
    }

    # The table of a removed session label has no other place.
    relabel("03", "05", "")
    assert "Parkinson" in sessions("03").read_text(encoding="utf-8")
    # Different values of an existing session are kept, too.
    sessions("05").write_text("session_id\tpathology\nses-b\tnone\n")
    sessions("04").write_text("session_id\tpathology\nses-b\tother\n")
    relabel("04", "05", "b")
    assert "none" in sessions("05").read_text(encoding="utf-8")
    assert "other" in sessions("04").read_text(encoding="utf-8")
    # An invalid table is kept, too, instead of stopping halfway.
    sessions("05").write_text("session_id\tpathology\nses-b\n")
    relabel("05", "06", "c")
    assert sessions("05").is_file()
    moved = {(path.subject, path.session) for path in dataset_recordings(root)}
    assert ("06", "c") in moved and ("05", "b") not in moved


def test_remove_recordings_leaves_no_remnants(tiny_copy):
    """Tables and sidecars forget removed recordings, but keep everything else."""
    root = tiny_copy
    recordings = {path.subject: path for path in dataset_recordings(root)}
    first, second = recordings["01"], recordings["02"]
    name = first.fpath.name
    other = f"bids:raw:sub-01/{name}"
    sidecar = second.copy().update(extension=".json").fpath
    content = json.loads(sidecar.read_text(encoding="utf-8"))
    references = {"AssociatedEmptyRoom": f"sub-01/{name}"}
    references["IntendedFor"] = [f"bids::sub-01/{name}", other]
    sidecar.write_text(json.dumps(content | references), encoding="utf-8")
    broken = root / "sub-02" / "broken.json"
    broken.write_text("{IntendedFor", encoding="utf-8")
    # A second session with an MRI keeps the participant.
    image = root / "sub-01" / "ses-mri" / "anat" / "sub-01_ses-mri_T1w.nii.gz"
    image.parent.mkdir(parents=True)
    image.touch()
    sessions = root / "sub-01" / "sub-01_sessions.tsv"
    with sessions.open("a", encoding="utf-8", newline="") as file:
        file.write("ses-mri\tn/a\tn/a\n")
    participants = root / "participants.tsv"
    # Saved plots are results, too.
    deriv_root = root / "derivatives" / "mne-nodes"
    plot = first.copy().update(
        root=deriv_root / "plots",
        suffix="plot",
        extension=".png",
        description="plotRaw",
        check=False,
    )
    plot.fpath.parent.mkdir(parents=True)
    plot.fpath.touch()

    remove_recordings(root, [first], deriv_root)
    assert not (deriv_root / "plots").exists()
    assert not first.directory.parent.exists() and image.is_file()
    text = sessions.read_text(encoding="utf-8")
    assert "ses-eeg" not in text and "ses-mri" in text
    assert "sub-01" in participants.read_text(encoding="utf-8")
    assert json.loads(sidecar.read_text(encoding="utf-8")) == content | {
        "IntendedFor": [other]
    }
    assert broken.read_text(encoding="utf-8") == "{IntendedFor"

    # Invalid tables don't stop the removal halfway.
    invalid = root / "sub-03" / "sub-03_sessions.tsv"
    third = second.copy().update(subject="03")
    third.directory.mkdir(parents=True)
    shutil.copyfile(second.fpath, third.fpath)
    invalid.write_text("session_id\tpathology\nses-meg\n")
    scans = third.directory.parent / "sub-03_ses-meg_scans.tsv"
    scans.write_text(f"filename\tacq_time\nmeg/{third.fpath.name}\n")
    # Neither does a write-protected sidecar.
    reference = {"AssociatedEmptyRoom": f"sub-03/{third.fpath.name}"}
    sidecar.write_text(json.dumps(reference), encoding="utf-8")
    sidecar.chmod(0o444)
    assert remove_recordings(root, [third]) == [third.fpath.name]
    sidecar.chmod(0o644)

    # The calibration files are kept until the last MEG recording is removed. Without
    # other data, the participant is removed with its tables.
    broken.unlink()
    calibration = list(second.directory.glob("*_acq-c*"))
    assert len(calibration) == 2
    last = second.copy().update(run="2")
    shutil.copyfile(second.fpath, last.fpath)
    remove_recordings(root, [second])
    assert all(path.is_file() for path in calibration)
    remove_recordings(root, [last])
    assert not (root / "sub-02").exists()
    text = participants.read_text(encoding="utf-8")
    assert "sub-02" not in text and "sub-01" in text


def test_convert_distinct_digitizations(tmp_path):
    """Runs with different digitizations keep separate coordinate sidecars."""
    root = tmp_path / "bids"
    root.mkdir()
    recordings = []
    for index in (1, 2):
        source = tmp_path / f"original{index}-raw.fif"
        raw = mne.io.RawArray(np.zeros((1, 200)), mne.create_info(["Fp1"], 100, "eeg"))
        raw.set_montage(
            mne.channels.make_dig_montage(
                ch_pos={"Fp1": [index * 0.01, 0.02, 0.07]}, coord_frame="head"
            )
        )
        raw.save(source)
        recordings.append(RecordingImport(source, "01", "rest", run=str(index)))
    paths = convert_recordings(recordings, root)
    assert {path.acquisition for path in paths} == {"coords01", "coords02"}
    for path in paths:
        assert path.fpath.is_file()
        assert list(path.directory.glob(f"*_acq-{path.acquisition}_*_electrodes.tsv"))
    with pytest.raises(FileExistsError):
        convert_recordings([recordings[0]], root)
    second_root = tmp_path / "second-bids"
    second_root.mkdir()
    convert_recordings([recordings[0]], second_root)
    with pytest.raises(FileExistsError):
        convert_recordings(recordings, second_root)

    before = b"participant_id\thand\nsub-01\tR\n"
    incoming = b"participant_id\thandedness\nsub-01\tL\n"
    with pytest.raises(ValueError, match="handedness"):
        bids_conversion._merge_tsv(
            before, incoming, root / "participants.tsv", "participant_id"
        )
    merged = bids_conversion._merge_tsv(
        before,
        incoming.replace(b"\tL\n", b"\tR\n"),
        root / "participants.tsv",
        "participant_id",
    )
    assert b"sub-01\tR" in merged


def test_convert_split_fif_selects_first_file(tmp_path, monkeypatch):
    """A split conversion returns a path that exists and can be selected."""
    source = tmp_path / "source-raw.fif"
    raw = mne.io.RawArray(
        np.zeros((4, 200_000)),
        mne.create_info([f"MEG{index:04}" for index in range(4)], 1000, "mag"),
    )
    raw.save(source, split_size="2MB", buffer_size_sec=1)
    root = tmp_path / "bids"
    root.mkdir()
    write = bids_conversion.write_raw_bids

    def write_unsplit_path(*args, **kwargs):
        path = write(*args, **kwargs).copy().update(split=None)
        args[0].save(
            path.fpath,
            split_size="2MB",
            split_naming="bids",
            buffer_size_sec=1,
            overwrite=True,
        )
        return path

    monkeypatch.setattr(bids_conversion, "write_raw_bids", write_unsplit_path)
    path = convert_recordings([RecordingImport(source, "01", "rest")], root)[0]
    assert path.split == "01"
    assert path.fpath.is_file()
    with mne.io.read_raw_fif(path.fpath) as converted:
        assert converted.n_times == raw.n_times
    with pytest.raises(FileExistsError):
        convert_recordings([RecordingImport(source, "01", "rest")], root)


@pytest.fixture
def sample_source(tmp_path):
    """Build a tiny sample-shaped MRI/FreeSurfer tree without dataset downloads."""
    root = tmp_path / "MNE-sample-data"
    subject = root / "subjects" / "sample"
    for folder in ("mri", "surf", "label", "bem"):
        (subject / folder).mkdir(parents=True)
        (subject / folder / "contents.txt").write_text(folder, encoding="utf-8")
    (subject / "bem" / "sample-head.fif").write_bytes(b"scalp")
    image = nib.MGHImage(np.zeros((4, 4, 4), dtype=np.float32), np.eye(4))
    nib.save(image, subject / "mri" / "T1.mgz")
    meg = root / "MEG" / "sample"
    meg.mkdir(parents=True)
    mne.write_trans(
        meg / "sample_audvis_raw-trans.fif", mne.transforms.Transform("head", "mri")
    )
    mne.write_trans(meg / "all-trans.fif", mne.transforms.Transform("meg", "head"))
    return root


@pytest.fixture
def sample_import(monkeypatch, sample_source):
    """Stub large raw/calibration conversion while retaining real MRI/trans I/O."""
    monkeypatch.setattr(
        data_import.mne.datasets.sample, "data_path", lambda: sample_source
    )
    monkeypatch.setattr(
        data_import.mne.io,
        "read_raw",
        lambda path: SimpleNamespace(info={"line_freq": None}),
    )

    def write_raw(*, bids_path, **kwargs):
        recording = bids_path.copy().update(suffix="meg", extension=".fif")
        recording.directory.mkdir(parents=True, exist_ok=True)
        recording.fpath.touch()
        recording.copy().update(extension=".json").fpath.write_text(
            "{}", encoding="utf-8"
        )

    monkeypatch.setattr(data_import, "write_raw_bids", write_raw)
    monkeypatch.setattr(data_import, "write_meg_calibration", Mock())
    monkeypatch.setattr(data_import, "write_meg_crosstalk", Mock())
    landmarks = mne.channels.make_dig_montage(
        lpa=[0.0, 1.0, 0.0],
        nasion=[1.0, 0.0, 0.0],
        rpa=[0.0, -1.0, 0.0],
        coord_frame="mri_voxel",
    )
    getter = Mock(return_value=landmarks)
    monkeypatch.setattr(data_import, "get_anat_landmarks", getter)
    return getter


@pytest.mark.parametrize("nested", [False, True])
def test_sample_import_exposes_anatomy_and_associated_outputs(
    ct, sample_source, sample_import, tmp_path, nested
):
    root = tmp_path / "sample-bids"
    freesurfer = root / "derivatives" / "freesurfer"
    if nested:
        freesurfer /= "subjects"
        freesurfer.mkdir(parents=True)
    data_import.load_sample_bids(root)
    ct.settings.set("bids_root", root)
    ct.settings.set("deriv_root", None)
    recording = BIDSPath(
        root=root,
        subject="01",
        session="01",
        task="audiovisual",
        run="1",
        datatype="meg",
        suffix="meg",
        extension=".fif",
    )
    subject = freesurfer / "sub-01"
    assert ct.subjects_dir == freesurfer
    assert ct.resolve_recording_subject(recording) == "sub-01"
    for folder in ("mri", "surf", "label", "bem"):
        assert (subject / folder / "contents.txt").read_text() == folder
    assert (subject / "bem" / "sub-01-head.fif").read_bytes() == b"scalp"
    assert (sample_source / "subjects" / "sample" / "bem" / "sample-head.fif").exists()
    assert not (subject / "bem" / "sample-head.fif").exists()
    image = root / "sub-01" / "ses-01" / "anat" / "sub-01_ses-01_T1w.nii.gz"
    assert nib.load(image).shape == (4, 4, 4)
    sidecar = image.with_name("sub-01_ses-01_T1w.json")
    assert "AnatomicalLandmarkCoordinates" in json.loads(sidecar.read_text())
    assert ct.find_recording_anat(recording).fpath == image
    expected = trans_path(recording, root / "derivatives" / "mne-nodes")
    assert ct.find_recording_trans(recording) == expected
    transform = mne.read_trans(expected)
    assert transform["from"] == mne.io.constants.FIFF.FIFFV_COORD_HEAD
    assert transform["to"] == mne.io.constants.FIFF.FIFFV_COORD_MRI
    ct.input_selection_changed([recording.basename], "meg")
    unavailable = ct.input_output_availability()
    assert "subject" not in unavailable
    assert "trans" not in unavailable
    assert "anat" not in unavailable
    assert sample_import.call_args.kwargs["fs_subject"] == "sample"


@pytest.mark.parametrize("missing", ["transform", "image", "reconstruction"])
def test_reimport_preserves_derivatives_and_detects_incomplete_cache(
    tmp_path, sample_source, sample_import, missing
):
    """Re-imports never overwrite user files; incomplete caches need an upgrade."""
    root = tmp_path / "sample-bids"
    data_import.load_sample_bids(str(root))
    assert data_import.sample_bids_has_anatomy(root)
    subject_file = (
        root / "derivatives" / "freesurfer" / "sub-01" / "mri" / "contents.txt"
    )
    subject_file.write_text("user reconstruction", encoding="utf-8")
    anatomy = root / "sub-01" / "ses-01" / "anat" / "sub-01_ses-01_T1w.nii.gz"
    anatomy.write_bytes(b"existing anatomy")
    transform = next((root / "derivatives" / "mne-nodes").rglob("*_trans.fif"))
    transform.write_bytes(b"existing transformation")
    sample_import.reset_mock()
    data_import.load_sample_bids(root)
    assert subject_file.read_text() == "user reconstruction"
    assert anatomy.read_bytes() == b"existing anatomy"
    assert transform.read_bytes() == b"existing transformation"
    sample_import.assert_not_called()
    paths = {
        "transform": transform,
        "image": anatomy,
        "reconstruction": (
            root / "derivatives" / "freesurfer" / "sub-01" / "label" / "contents.txt"
        ),
    }
    paths[missing].unlink()
    if missing == "reconstruction":
        paths[missing].parent.rmdir()
    assert not data_import.sample_bids_has_anatomy(root)


@pytest.mark.parametrize("failure", ["transform", "image", "reconstruction", "copy"])
def test_failed_sample_anatomy_copy_is_not_published(
    tmp_path, sample_source, monkeypatch, failure
):
    """Missing sources or copy failures leave no partial subject directory."""
    subject = sample_source / "subjects" / "sample"
    paths = {
        "transform": sample_source / "MEG" / "sample" / "sample_audvis_raw-trans.fif",
        "image": subject / "mri" / "T1.mgz",
        "reconstruction": subject / "label" / "contents.txt",
    }
    if failure == "copy":

        def fail_copy(source, destination):
            destination.mkdir()
            (destination / "partial").touch()
            raise OSError("Copy failed (sample)")

        monkeypatch.setattr(data_import, "copytree", fail_copy)
    else:
        paths[failure].unlink()
        if failure == "reconstruction":
            paths[failure].parent.rmdir()
    root = tmp_path / "bids"
    recording = BIDSPath(root=root, subject="01", session="01", datatype="meg")
    with pytest.raises((ValueError, FileNotFoundError, OSError), match="sample"):
        data_import._copy_sample_anatomy(
            sample_source, recording, mne.create_info([], 1)
        )
    freesurfer = root / "derivatives" / "freesurfer"
    assert not freesurfer.exists() or list(freesurfer.iterdir()) == []


@pytest.mark.parametrize("action", ["import-new", "controller-same"])
def test_clean_input_node_refresh_after_import_or_root_selection(
    settings, qtbot, tmp_path, sample_import, monkeypatch, action
):
    """Fresh settings and an empty pipeline must discover newly added anatomy."""
    from mne_nodes.backend.controller import Controller
    from mne_nodes.gui.main_window import MainWindow

    root = tmp_path / "raw-only"
    recording = BIDSPath(
        root=root,
        subject="01",
        session="01",
        task="audiovisual",
        run="1",
        datatype="meg",
        suffix="meg",
        extension=".fif",
    )
    recording.directory.mkdir(parents=True)
    recording.fpath.touch()
    (root / "dataset_description.json").write_text(
        '{"Name": "sample-dataset", "BIDSVersion": "1.7.0"}', encoding="utf-8"
    )
    assert settings.get("plugin_config") == {}
    assert settings.get("config_path") is None
    settings.set("bids_root", root)
    controller = Controller(settings=settings)
    controller.config_path = tmp_path / "clean_pipeline.json"
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.finalize_controller_setup()
    node = window.viewer.input_node
    metadata = node.output(port_name="info")
    assert "anat" in [port.name for port in node.outputs]
    controller.input_selection_changed([recording.basename], "meg")
    target = tmp_path / "sample-bids" if action.endswith("-new") else root
    target.mkdir(exist_ok=True)
    if action == "controller-same":
        data_import.load_sample_bids(target)
    monkeypatch.setattr(
        "mne_nodes.backend.controller.ask_user", lambda *args, **kwargs: True
    )
    if action == "import-new":
        monkeypatch.setattr(
            "mne_nodes.gui.dialogs.example_dataset_dialog.get_user_input",
            lambda *args, **kwargs: target,
        )
        from mne_nodes.gui.dialogs.recordings_dialog import RecordingsDialog

        # Use the real BackgroundTask dialog, not a mocked factory.
        monkeypatch.setattr("mne_nodes.gui_mode", True)
        window.show_recordings("examples")
        window.findChild(RecordingsDialog).examples.add("sample")
    else:
        controller.bids_root = target
    assert controller.bids_root == target
    assert window.viewer.input_node is node
    assert node.output(port_name="info") is metadata
    tabs = node.input_widget.tab_widget
    tab_names = [tabs.tabText(index) for index in range(tabs.count())]
    assert tab_names.count("anat") == 0
    assert [port.name for port in node.outputs].count("anat") == 1
    assert "subject" not in tab_names
    assert "trans" not in tab_names
    assert node.output(port_name="anat").isEnabled() == (target == root)
    assert "anat" not in controller.get("selected_inputs")
    if target == root:
        assert controller.get("selected_inputs")["meg"] == [recording.basename]
    else:
        assert not controller.get("selected_inputs")["meg"]
    # Re-selecting and restoring the graph must retain the associated anatomy port.
    controller.input_selection_changed([recording.basename], "meg")
    assert node.output(port_name="subject").isEnabled()
    assert node.output(port_name="trans").isEnabled()
    saved = window.viewer.to_dict()
    window.viewer.load_nodes(saved)
    restored = window.viewer.input_node
    assert restored.output(port_name="anat").isEnabled()
    tabs = restored.input_widget.tab_widget
    assert [tabs.tabText(index) for index in range(tabs.count())].count("anat") == 0


def test_eegbci_is_written_as_complete_bids_dataset(tmp_path, monkeypatch):
    """The motor data get standard channel names, events and one file per run."""
    eegbci = EXAMPLE_DATASETS["eegbci"]
    requested, failed = [], []

    def read_raw(file):
        info = mne.create_info(["Fc5.", "C3..", "Fp1."], 160.0, "eeg")
        raw = mne.io.RawArray(np.zeros((3, 480)), info)
        annotations = mne.Annotations([0, 1, 2], [1, 1, 1], ["T0", "T1", "T2"])
        return raw.set_annotations(annotations)

    def load_data(subject, run, **kwargs):
        if len(requested) == 1 and not failed:
            failed.append(True)
            raise ConnectionError
        requested.append((subject, run))
        return ["file"]

    monkeypatch.setattr(mne.datasets.eegbci, "load_data", load_data)
    monkeypatch.setattr(mne.io, "read_raw_edf", read_raw)
    root = tmp_path / "eegbci"
    assert not eegbci.is_complete(root)
    with pytest.raises(ConnectionError):
        eegbci.load(root)
    # An interrupted copy may be completed, a folder with other data not.
    assert not eegbci.is_complete(root)
    assert eegbci.can_write_to(root)
    assert not EXAMPLE_DATASETS["tiny"].can_write_to(root)
    requested.clear()
    eegbci.load(root)
    assert eegbci.is_complete(root)
    assert len(requested) == len(set(requested)) == 9
    recordings = BIDSPath(root=root, suffix="eeg", extension=".vhdr").match()
    assert len(recordings) == 9
    raw = read_raw_bids(recordings[0])
    assert raw.ch_names == ["FC5", "C3", "Fp1"]
    assert list(raw.annotations.description) == ["rest", "left", "right"]
    recordings[-1].fpath.unlink()
    assert not eegbci.is_complete(root)
