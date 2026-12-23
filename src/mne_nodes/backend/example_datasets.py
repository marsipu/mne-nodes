"""Example datasets offered in the welcome tour and the BIDS menu."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from shutil import copy2

import mne
from mne_bids import BIDSPath, make_dataset_description, write_raw_bids

from mne_nodes.backend.data_import import load_sample_bids, sample_bids_has_anatomy
from mne_nodes.backend.io import load_json
from mne_nodes.backend.settings import Settings

# Bundled with the package, see the force-include table in pyproject.toml.
# Editable installs use the data of the tests instead.
TINY_BIDS_ROOTS = (
    Path(__file__).parents[1] / "resources" / "tiny_bids",
    Path(__file__).parents[3] / "tests" / "tiny_bids",
)
EEGBCI_SUBJECTS = (1, 2, 3)
# Opening and closing the left or right fist
EEGBCI_RUNS = (3, 7, 11)


@dataclass(frozen=True)
class ExampleDataset:
    """A public dataset that can be prepared as a BIDS dataset.

    Parameters
    ----------
    title : str
        Name shown to the user.
    description : str
        Contents of the dataset.
    size : str
        What has to be downloaded, shown unless the data is available.
    name : str
        Name in ``dataset_description.json``, which identifies the dataset.
    folder : str
        Default folder in ``~/mne_data``.
    load : callable
        Download the data, if necessary, and write it to a BIDS root.
    has_files : callable
        Whether a BIDS root contains all files of the dataset.
    is_downloaded : callable
        Whether ``load`` works without a download.
    has_anatomy : bool
        Whether a FreeSurfer subject and a head-to-MRI transformation are included.
    """

    title: str
    description: str
    size: str
    name: str
    folder: str
    load: Callable[[Path], None]
    has_files: Callable[[Path], bool]
    is_downloaded: Callable[[], bool]
    has_anatomy: bool = False

    @property
    def default_root(self) -> Path:
        """The folder used unless the user chooses another one."""
        return Path.home() / "mne_data" / self.folder

    def is_complete(self, root: Path | None) -> bool:
        """Whether the dataset was completely written to ``root``."""
        return (
            root is not None
            and _dataset_name(root) == self.name
            and self.has_files(root)
        )

    def can_write_to(self, root: Path) -> bool:
        """Whether ``root`` is empty or an earlier, maybe interrupted, copy.

        Folders with other data are refused, as their files could be replaced.
        """
        if (root / "dataset_description.json").is_file():
            # MNE-BIDS names a dataset " " until its description is written.
            return _dataset_name(root) in (self.name, " ")
        return not root.exists() or all(
            path.name.startswith(".") or path.name == "derivatives"
            for path in root.iterdir()
        )


def _dataset_name(root: Path) -> str | None:
    """Return the name in the description of a BIDS dataset, if there is one."""
    path = root / "dataset_description.json"
    return load_json(path, no_gui=True).get("Name") if path.is_file() else None


def _mne_data_folder(key: str) -> Path:
    """Return where MNE-Python looks for a dataset, without creating the folder."""
    folder = mne.get_config(key, mne.get_config("MNE_DATA"))
    return Path(folder or Path.home() / "mne_data").expanduser()


def _sample_is_downloaded() -> bool:
    raw = Path("MNE-sample-data", "MEG", "sample", "sample_audvis_raw.fif")
    return (_mne_data_folder("MNE_DATASETS_SAMPLE_PATH") / raw).is_file()


def _sample_has_files(root: Path) -> bool:
    recordings = (root / "sub-01" / "ses-01" / "meg").glob(
        "*task-audiovisual_run-1*_meg.fif"
    )
    return any(recordings) and sample_bids_has_anatomy(root)


def tiny_bids_source() -> Path | None:
    """Return the folder of the bundled tiny_bids dataset."""
    return next((root for root in TINY_BIDS_ROOTS if root.is_dir()), None)


def _tiny_bids_files() -> list[Path]:
    """Return the relative paths of tiny_bids, without the data for tests."""
    source = tiny_bids_source()
    if source is None:
        return []
    return [
        path.relative_to(source)
        for path in sorted(source.rglob("*"))
        if path.is_file()
        and path.relative_to(source).parts[0] not in ("derivatives", "code")
    ]


def load_tiny_bids(bids_root: str | Path) -> None:
    """Copy the bundled tiny_bids recordings to a BIDS root.

    Existing files are kept, as the user may have edited them.
    """
    source = tiny_bids_source()
    if source is None:
        raise FileNotFoundError(
            "The tiny BIDS dataset is missing in this installation."
        )
    for file in _tiny_bids_files():
        destination = Path(bids_root) / file
        if destination.exists():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        # An interrupted copy must not look like a complete file.
        partial = destination.with_name(f".{destination.name}.part")
        copy2(source / file, partial)
        partial.replace(destination)
    print("Tiny BIDS dataset successfully copied.")


def _eegbci_recording(root: str | Path, subject: int, run: int) -> BIDSPath:
    return BIDSPath(
        root=root,
        subject=f"{subject:02}",
        task="fists",
        run=str(EEGBCI_RUNS.index(run) + 1),
        datatype="eeg",
        suffix="eeg",
        extension=".vhdr",
    )


def _eegbci_items() -> list[tuple[int, int]]:
    return [(subject, run) for subject in EEGBCI_SUBJECTS for run in EEGBCI_RUNS]


def _eegbci_is_downloaded() -> bool:
    folder = _mne_data_folder("MNE_DATASETS_EEGBCI_PATH")
    folder = folder / "MNE-eegbci-data" / "files" / "eegmmidb" / "1.0.0"
    return all(
        (folder / f"S{subject:03}" / f"S{subject:03}R{run:02}.edf").is_file()
        for subject, run in _eegbci_items()
    )


def load_eegbci_bids(bids_root: str | Path) -> None:
    """Download EEG of fist movements of three subjects and write it as BIDS."""
    # MNE-Python 1.14 removes the name used by older versions.
    names = mne.channels.get_builtin_montages()
    montage = "colin27_1005" if "colin27_1005" in names else "standard_1005"
    for subject, run in _eegbci_items():
        print(f"Loading subject {subject}, run {run}...")
        file = mne.datasets.eegbci.load_data(subject, run, update_path=True)[0]
        raw = mne.io.read_raw_edf(file)
        mne.datasets.eegbci.standardize(raw)
        raw.set_montage(montage)
        raw.annotations.rename({"T0": "rest", "T1": "left", "T2": "right"})
        raw.info["line_freq"] = 60
        # Renamed channels are not stored in a copied EDF file.
        raw.load_data()
        write_raw_bids(
            raw,
            _eegbci_recording(bids_root, subject, run),
            format="BrainVision",
            allow_preload=True,
            overwrite=True,
        )
    # Written last, as the name marks a complete dataset
    make_dataset_description(
        path=bids_root,
        name="eegbci-motor",
        authors=["Gerwin Schalk", "Dennis J. McFarland", "Thilo Hinterberger"],
        data_license="ODC-By 1.0",
        references_and_links=[
            "https://doi.org/10.1109/TBME.2004.827072",
            "https://physionet.org/content/eegmmidb/1.0.0/",
        ],
        doi="doi:10.13026/C28G6P",
        overwrite=True,
    )
    print("EEG motor data successfully written to BIDS format.")


def _eegbci_has_files(root: Path) -> bool:
    return all(
        _eegbci_recording(root, subject, run).fpath.is_file()
        for subject, run in _eegbci_items()
    )


EXAMPLE_DATASETS = {
    "sample": ExampleDataset(
        title="MNE sample data",
        description="MEG and EEG of one participant with auditory and visual "
        "stimuli, an MRI and a FreeSurfer reconstruction for source analysis.",
        size="Large download, more than 1 GB",
        name="sample-dataset",
        folder="mne-nodes-sample-bids",
        load=load_sample_bids,
        has_files=_sample_has_files,
        is_downloaded=_sample_is_downloaded,
        has_anatomy=True,
    ),
    "eegbci": ExampleDataset(
        title="EEG motor data",
        description="EEG of three participants moving their left or right fist, "
        "with three runs each, e.g. to try group analyses.",
        size="Small download, about 25 MB",
        name="eegbci-motor",
        folder="mne-nodes-eegbci-bids",
        load=load_eegbci_bids,
        has_files=_eegbci_has_files,
        is_downloaded=_eegbci_is_downloaded,
    ),
    "tiny": ExampleDataset(
        title="Tiny BIDS data",
        description="Seconds of EEG and MEG of two participants, to try mne-nodes "
        "quickly. Too short for meaningful results.",
        size="No download",
        name="tiny_bids",
        folder="mne-nodes-tiny-bids",
        load=load_tiny_bids,
        has_files=lambda root: all(
            (root / file).is_file() for file in _tiny_bids_files()
        ),
        is_downloaded=lambda: tiny_bids_source() is not None,
    ),
}


def example_dataset_root(settings: Settings, key: str) -> Path:
    """Return the folder an example dataset was last written to, or its default.

    A dataset selected as BIDS root is used where it is.
    """
    dataset = EXAMPLE_DATASETS[key]
    bids_root = settings.get("bids_root")
    if bids_root is not None and dataset.is_complete(Path(bids_root)):
        return Path(bids_root)
    return Path(settings.get(f"{key}_bids_root", dataset.default_root))
