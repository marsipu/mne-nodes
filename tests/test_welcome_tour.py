from pathlib import Path
from shutil import copy2

import pytest
from qtpy.QtCore import QRectF
from qtpy.QtGui import QPainterPath

from mne_nodes.gui.welcome_tour import start_welcome_tour


@pytest.mark.parametrize("dataset", ["sample", "tiny"])
def test_welcome_tour_runs_through_all_steps(
    main_window, monkeypatch, tmp_path, dataset
):
    """The tour shows every step and restores the user's state when finished."""
    ct = main_window.controller
    previous_plugins = ct.plugins.copy()
    previous_functions = ct.function_meta.copy()
    previous_settings = ct.settings._load()
    monkeypatch.setattr(
        "mne_nodes.gui.welcome_tour.choose_example_dataset",
        lambda *args, **kwargs: dataset,
    )
    if dataset == "sample":
        monkeypatch.setattr(
            "mne_nodes.gui.welcome_tour._ensure_welcome_dataset",
            lambda *args, **kwargs: None,
        )
    else:
        # The bundled dataset is copied, as the open copy is incomplete.
        (ct.bids_root / "participants.tsv").unlink()
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
        root = tmp_path / "home" / "mne_data" / "mne-nodes-tiny-bids"
        previous_settings["tiny_bids_root"] = root
        # An edited copy is completed, keeping the edited file.
        root.mkdir(parents=True)
        copy2(ct.bids_root / "dataset_description.json", root)
        (root / "participants.tsv").write_text("edited", encoding="utf-8")
    tour = start_welcome_tour(ct, main_window)
    assert tour is not None
    if dataset == "tiny":
        assert ct.bids_root == root
        assert (root / "participants.tsv").read_text(encoding="utf-8") == "edited"
        assert not (root / "derivatives" / "test-data").exists()
        recordings = main_window.viewer.input_node.input_widget.tab_widget
        assert {recordings.tabText(i) for i in range(recordings.count())} >= {
            "eeg",
            "meg",
        }
    directory = Path(tour.demo_directory.name)
    try:
        for index in range(len(tour.steps)):
            tour.show_step(index)
            assert tour.index == index
        # Thin strips around a window-filling target must not clip the panel.
        path = QPainterPath()
        path.addRect(QRectF(main_window.rect().adjusted(0, 40, 0, -40)))
        tour._move_widget_into_window(path)
        panel = tour.widget
        assert panel.height() >= panel.size_for_width(panel.width()).height()
        assert main_window.rect().contains(panel.geometry())
    finally:
        tour.finish(notify=False)
    assert tour._finished
    assert not directory.exists()
    assert ct.plugins == previous_plugins
    assert ct.function_meta == previous_functions
    assert ct.settings._load() == previous_settings
