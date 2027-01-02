import json

from mne_nodes.backend.derivative_cleanup import find_results, trash_results


def test_find_and_trash_results(tmp_path, monkeypatch):
    folder = tmp_path / "sub-01" / "meg"
    folder.mkdir(parents=True)
    prefix = "sub-01_task-rest_desc-"

    def save(name, **fields):
        (folder / name).write_text(json.dumps({"MNENodes": fields}))

    # Split FIF data, a manifest with its conditions and files of other tools
    names = ["filterRaw_raw.fif", "filterRaw_raw-1.fif", "filterRaw_trans.fif"]
    names += ["epochsA_epo.fif"]
    for name in names:
        (folder / f"{prefix}{name}").write_text("data")
    save(f"{prefix}filterRaw_raw.json", Function="filter_raw")
    save(
        f"{prefix}epochs_epo.json",
        Function="epochs",
        Conditions={"A": f"{prefix}epochsA_epo.fif"},
    )
    save(f"{prefix}epochsA_epo.json", Function="epochs")

    epochs, raw = find_results(tmp_path)
    assert raw.recording == "sub-01_task-rest"
    assert (raw.kind, len(raw.files)) == ("filter_raw (raw)", 2)
    assert (len(epochs.files), len(epochs.sidecars)) == (1, 2)

    # Data which can't be moved keeps its sidecar, so that it stays listed
    monkeypatch.setattr(
        "mne_nodes.backend.derivative_cleanup._trash",
        lambda file: file.suffix != ".fif",
    )
    assert len(trash_results([epochs], tmp_path)) == 1
    assert len(find_results(tmp_path)) == 2
    monkeypatch.setattr(
        "mne_nodes.backend.derivative_cleanup._trash",
        lambda file: not file.exists() or not file.unlink(),
    )
    assert not trash_results(find_results(tmp_path), tmp_path)
    assert [path.name for path in folder.iterdir()] == [f"{prefix}filterRaw_trans.fif"]
