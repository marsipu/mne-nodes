"""Generate the tiny_bids dataset and its test derivatives.

All data come from the MNE-Python testing dataset and fsaverage, as distributed
by MNE-Python. The EEG recording of sub-01 is made like the tiny_bids dataset of
MNE-BIDS, from ``montage/bv_dig_test.vhdr`` and ``montage/captrak_coords.bvct``
of the testing dataset, with a galvanic skin response and a temperature channel
added and resampled from 5000 Hz to 500 Hz.

The MEG and EEG recording of sub-02 is cut from
``MEG/sample/sample_audvis_trunc_raw.fif`` of the testing dataset, a truncated
version of the MNE sample dataset: auditory and visual stimuli recorded with a
Neuromag Vectorview system and 60 EEG channels. 6 s with 9 stimuli are kept and
resampled to 150 Hz. The fine-calibration and crosstalk files of the MGH system
come from ``SSS`` of the testing dataset. The empty-room recording is a
stand-in, not an empty-room measurement: the MEG of the first second of the
same recording, before the stimuli.

``derivatives/test-data`` holds a decimated copy of FreeSurfer's fsaverage, as
distributed by MNE-Python (``mne.datasets.fetch_fsaverage``), and derivatives
of sub-02, whose head is coregistered to fsaverage. The surfaces keep the 2562
vertices per hemisphere of the icosahedron of order 4, which fsaverage's
surfaces start with, and the volumes are downsampled to 4 mm voxels. It also
holds short recordings of other systems and modalities from the testing dataset,
in FIF format: continuous head position indicator (cHPI) signals of a Neuromag
system, the cHPI channels of a CTF system, NIRx fNIRS and EyeLink eye tracking
with its calibration.

Run from the repository root with the testing dataset downloaded::

    python tests/tiny_bids/code/make_tiny_bids_dataset.py
"""

import json
import shutil
from datetime import date
from pathlib import Path

# mne 1.13 reads CapTrak files without importing it
import defusedxml.ElementTree  # noqa: F401
import mne
import nibabel as nib
import numpy as np
from mne.bem import _get_ico_map
from mne.surface import _get_ico_surface
from mne_bids import (
    BIDSPath,
    mark_channels,
    read_raw_bids,
    write_meg_calibration,
    write_meg_crosstalk,
    write_raw_bids,
)
from scipy.spatial import ConvexHull

tiny_bids_root = Path(__file__).resolve().parents[1]
out_dir = tiny_bids_root / "derivatives" / "test-data"
subjects_dir = out_dir / "subjects"
readme = tiny_bids_root / "README"
subject = "fsaverage"
basename = "sub-02_ses-meg_task-audvis"
meg_path = BIDSPath(
    subject="02", session="meg", task="audvis", datatype="meg", root=tiny_bids_root
)
# fsaverage's surfaces start with the vertices of an order-4 icosahedron
n_vertices = 2562
surfaces = ("white", "pial", "inflated", "sphere", "sphere.reg")


def testing_data_path():
    """Return the path of the downloaded MNE testing dataset."""
    testing = Path(mne.datasets.testing.data_path(download=False))
    if not (testing / "MEG").is_dir():
        # An older version of the testing dataset provides the same files
        testing = Path(mne.get_config("MNE_DATA", "~/mne_data")).expanduser()
        testing = testing / "MNE-testing-data"
    if not (testing / "MEG").is_dir():
        raise RuntimeError("Download the testing dataset first.")
    return testing


def make_eeg_recording(testing):
    """Write the EEG recording of sub-01, as in the tiny_bids dataset of MNE-BIDS."""
    raw = mne.io.read_raw_brainvision(
        testing / "montage" / "bv_dig_test.vhdr", preload=True
    )
    # 500 Hz instead of 5000 Hz, a tenth of the size
    raw.resample(500)
    raw.set_channel_types({"ECG": "ecg", "HEOG": "eog", "VEOG": "eog"})
    raw.set_montage(
        mne.channels.read_dig_captrak(testing / "montage" / "captrak_coords.bvct")
    )
    raw.info["line_freq"] = 50
    raw.info["subject_info"] = {
        "id": 1,
        "last_name": "Musterperson",
        "first_name": "Maxi",
        "middle_name": "Luka",
        "birthday": date(1970, 10, 20),
        "sex": 2,
        "hand": 3,
    }
    info = mne.create_info(
        ["GSR", "Temperature"], raw.info["sfreq"], ["gsr", "temperature"]
    )
    info["line_freq"] = raw.info["line_freq"]
    info["subject_info"] = raw.info["subject_info"]
    with info._unlock():
        info["lowpass"] = raw.info["lowpass"]
        info["highpass"] = raw.info["highpass"]
    data = np.tile([[2.1e-6], [36.5]], len(raw.times))
    raw.add_channels([mne.io.RawArray(data, info, first_samp=raw.first_samp)])
    raw.set_annotations(None)
    eeg_path = BIDSPath(
        subject="01",
        session="eeg",
        task="rest",
        datatype="eeg",
        suffix="eeg",
        extension=".vhdr",
        root=tiny_bids_root,
    )
    write_raw_bids(
        raw,
        eeg_path,
        # At 0 and 0.2 s
        events=np.array([[0, 0, 1], [100, 0, 2]]),
        event_id={"start_experiment": 1, "show_stimulus": 2},
        format="BrainVision",
        allow_preload=True,
        overwrite=True,
    )
    mark_channels(
        eeg_path,
        ch_names=["C3", "C4", "PO10", "GSR", "Temperature"],
        status=["good", "good", "bad", "good", "good"],
        descriptions=[
            "resected",
            "resected",
            "continuously flat",
            "left index finger",
            "left ear",
        ],
    )
    sessions = tiny_bids_root / "sub-01" / "sub-01_sessions"
    sessions.with_suffix(".tsv").write_text(
        "session_id\tacq_time\tpathology\n"
        "ses-eeg\t2000-01-01T12:00:00.000000Z\tParkinson's disease\n",
        encoding="utf-8",
    )
    sessions_description = {
        "acq_time": {
            "Description": "date of the first acquisition of the session",
            "TermURL": "https://tools.ietf.org/html/rfc3339#section-5.6",
        },
        "pathology": {"Description": "Disease state of the subject when applicable"},
    }
    sessions.with_suffix(".json").write_text(
        json.dumps(sessions_description, indent=4) + "\n", encoding="utf-8"
    )


def make_meg_recording(testing):
    """Write the MEG recording of sub-02 and the empty-room stand-in."""
    raw = mne.io.read_raw_fif(
        testing / "MEG" / "sample" / "sample_audvis_trunc_raw.fif"
    )
    raw.info["line_freq"] = 60
    with raw.info._unlock():
        # The raw cHPI coil signals would take 3 MB in each file
        for coil in raw.info["hpi_meas"][0]["hpi_coils"]:
            coil["epoch"] = None
    events = mne.find_events(raw)
    start = (events[0, 0] - raw.first_samp) / raw.info["sfreq"] - 0.2
    recording = raw.copy().crop(start, start + 6).load_data()
    events = mne.find_events(recording)
    recording, events = recording.resample(150, events=events)
    event_id = {
        "Auditory/Left": 1,
        "Auditory/Right": 2,
        "Visual/Left": 3,
        "Visual/Right": 4,
        "Smiley": 5,
        "Button": 32,
    }
    write_raw_bids(
        recording,
        meg_path,
        events=events,
        event_id=event_id,
        format="FIF",
        allow_preload=True,
        overwrite=True,
    )
    write_meg_calibration(testing / "SSS" / "sss_cal_mgh.dat", meg_path)
    write_meg_crosstalk(testing / "SSS" / "ct_sparse_mgh.fif", meg_path)

    empty_room = raw.copy().crop(0, 1).pick(["meg", "stim"]).load_data()
    empty_room.resample(150).del_proj()
    empty_room.info["subject_info"] = None
    date_str = empty_room.info["meas_date"].strftime("%Y%m%d")
    write_raw_bids(
        empty_room,
        BIDSPath(
            subject="emptyroom",
            session=date_str,
            task="noise",
            datatype="meg",
            root=tiny_bids_root,
        ),
        format="FIF",
        allow_preload=True,
        overwrite=True,
    )


def make_other_recordings(testing):
    """Write short recordings of other systems and modalities as FIF files."""
    # 1 s of a Neuromag recording with 5 cHPI coils, which is enough to fit a
    # head position. It was recorded with internal active shielding (MaxShield).
    raw = mne.io.read_raw_fif(
        testing / "SSS" / "test_move_anon_raw.fif", allow_maxshield=True
    )
    raw.crop(0, 1).pick(["meg", "stim", "chpi"]).load_data()
    with raw.info._unlock():
        for measurement in raw.info["hpi_meas"]:
            for coil in measurement["hpi_coils"]:
                coil["epoch"] = None
    raw.save(out_dir / "chpi_raw.fif", overwrite=True)
    # 1 s of a CTF recording with its reference and cHPI channels, at 150 Hz
    ctf = mne.io.read_raw_ctf(testing / "CTF" / "testdata_ctf_mc.ds").crop(0, 1)
    ctf.pick(
        [
            ctf.ch_names[pick]
            for pick in mne.pick_types(ctf.info, meg=True, ref_meg=True)
        ]
        + [name for name in ctf.ch_names if name.startswith("HLC")]
    )
    ctf.load_data().resample(150)
    ctf.save(out_dir / "ctf_raw.fif", overwrite=True)
    # An evoked response of an EGI system, e.g. to export it to MFF
    evoked = mne.read_evokeds_mff(testing / "EGI" / "test_egi_evoked.mff", 0)
    evoked.save(out_dir / "egi_ave.fif", overwrite=True)
    # An averaging configuration of MNE-C
    shutil.copy(testing / "MEG" / "sample" / "audvis.ave", out_dir / "audvis.ave")
    nirs = mne.io.read_raw_nirx(
        testing / "NIRx" / "nirscout" / "nirx_15_2_recording_w_short"
    )
    nirs.load_data().save(out_dir / "nirs_raw.fif", overwrite=True)
    # 10 s of eye tracking with blinks and the calibration of the left eye,
    # with the screen of a typical setup
    eyelink = testing / "eyetrack" / "test_eyelink.asc"
    eye = mne.io.read_raw_eyelink(eyelink).crop(0, 10).load_data()
    eye.save(out_dir / "eyetrack_raw.fif", overwrite=True)
    calibration = mne.preprocessing.eyetracking.read_eyelink_calibration(
        eyelink,
        screen_size=(0.53, 0.3),
        screen_distance=0.9,
        screen_resolution=(1920, 1080),
    )[0]
    calibration = {
        key: value.tolist() if isinstance(value, np.ndarray) else value
        for key, value in calibration.items()
    }
    (out_dir / "eyetrack_calibration.json").write_text(
        json.dumps(calibration, indent=1) + "\n", encoding="utf-8"
    )


def _decimated_tris(sphere_rr):
    """Triangulate the first vertices of a sphere with outward normals."""
    rr = sphere_rr[:n_vertices] / np.linalg.norm(
        sphere_rr[:n_vertices], axis=1, keepdims=True
    )
    tris = ConvexHull(rr).simplices
    normals = np.cross(rr[tris[:, 1]] - rr[tris[:, 0]], rr[tris[:, 2]] - rr[tris[:, 0]])
    inward = np.sum(normals * rr[tris[:, 0]], axis=1) < 0
    tris[inward] = tris[inward][:, ::-1]
    return tris


def _downsample_mri(source, target, nearest):
    """Save an MRI volume with 4 mm voxels, block-averaged or nearest."""
    image = nib.load(source)
    data = np.asanyarray(image.dataobj)
    factor = 4
    if nearest:
        small = data[
            factor // 2 :: factor, factor // 2 :: factor, factor // 2 :: factor
        ]
        offset = factor // 2
    else:
        shape = np.array(data.shape) // factor
        small = (
            data[: shape[0] * factor, : shape[1] * factor, : shape[2] * factor]
            .reshape(shape[0], factor, shape[1], factor, shape[2], factor)
            .mean(axis=(1, 3, 5))
        )
        offset = (factor - 1) / 2
    scale = np.diag([factor, factor, factor, 1.0])
    scale[:3, 3] = offset
    affine = image.affine @ scale
    nib.save(nib.MGHImage(small.astype(data.dtype), affine), target)


def make_subject(fsaverage_dir):
    """Write the decimated fsaverage subject."""
    subject_dir = subjects_dir / subject
    for folder in ("surf", "label", "bem", "mri/transforms"):
        (subject_dir / folder).mkdir(parents=True, exist_ok=True)
    for hemi in ("lh", "rh"):
        sphere_rr, _ = mne.read_surface(fsaverage_dir / "surf" / f"{hemi}.sphere")
        tris = _decimated_tris(sphere_rr)
        for surface in surfaces:
            rr, _, volume_info = mne.read_surface(
                fsaverage_dir / "surf" / f"{hemi}.{surface}", read_metadata=True
            )
            mne.write_surface(
                subject_dir / "surf" / f"{hemi}.{surface}",
                rr[:n_vertices],
                tris,
                volume_info=volume_info,
                overwrite=True,
            )
        for morph_data in ("curv", "sulc"):
            values = nib.freesurfer.read_morph_data(
                fsaverage_dir / "surf" / f"{hemi}.{morph_data}"
            )
            nib.freesurfer.write_morph_data(
                subject_dir / "surf" / f"{hemi}.{morph_data}", values[:n_vertices]
            )
        labels, ctab, names = nib.freesurfer.read_annot(
            fsaverage_dir / "label" / f"{hemi}.aparc.annot"
        )
        nib.freesurfer.write_annot(
            subject_dir / "label" / f"{hemi}.aparc.annot",
            labels[:n_vertices],
            ctab,
            names,
        )
    # BEM surfaces decimated from order-5 to order-4 icosahedra as by
    # mne.make_bem_model, the scalp is the head surface too
    ico5 = _get_ico_surface(5)
    ico4 = _get_ico_surface(4)
    vertices = _get_ico_map(ico5, ico4)
    for surface in ("inner_skull", "outer_skull", "outer_skin", "brain"):
        rr, tris, volume_info = mne.read_surface(
            fsaverage_dir / "bem" / f"{surface}.surf", read_metadata=True
        )
        if not np.array_equal(tris, ico5["tris"]):
            raise RuntimeError(f"{surface} is no order-5 icosahedron.")
        mne.write_surface(
            subject_dir / "bem" / f"{surface}.surf",
            rr[vertices],
            ico4["tris"],
            volume_info=volume_info,
            overwrite=True,
        )
    head = mne.make_bem_model(subject, ico=None, subjects_dir=subjects_dir)[-1]
    head["id"] = mne.io.constants.FIFF.FIFFV_BEM_SURF_ID_HEAD
    mne.write_bem_surfaces(subject_dir / "bem" / "fsaverage-head.fif", head)
    for name in ("fiducials", "trans"):
        shutil.copy(
            fsaverage_dir / "bem" / f"fsaverage-{name}.fif",
            subject_dir / "bem" / f"fsaverage-{name}.fif",
        )
    for volume, nearest in (
        ("T1", False),
        ("brain", False),
        ("aseg", True),
        ("aparc+aseg", True),
    ):
        _downsample_mri(
            fsaverage_dir / "mri" / f"{volume}.mgz",
            subject_dir / "mri" / f"{volume}.mgz",
            nearest,
        )
    shutil.copy(
        fsaverage_dir / "mri" / "transforms" / "talairach.xfm",
        subject_dir / "mri" / "transforms" / "talairach.xfm",
    )


def make_derivatives():
    """Write the derivatives of the MEG recording of sub-02."""
    raw = read_raw_bids(meg_path, verbose=False).load_data()
    empty_room = read_raw_bids(meg_path.find_empty_room(), verbose=False)
    events, event_id = mne.events_from_annotations(raw)
    mne.write_events(out_dir / f"{basename}_eve.fif", events, overwrite=True)
    projs = mne.compute_proj_raw(empty_room, n_grad=1, n_mag=1, n_eeg=0)
    mne.write_proj(out_dir / f"{basename}_proj.fif", projs, overwrite=True)

    stimuli = {key: value for key, value in event_id.items() if "/" in key}
    epochs = mne.Epochs(
        raw, events, stimuli, tmin=-0.1, tmax=0.2, baseline=(None, 0), preload=True
    )
    epochs.save(out_dir / f"{basename}_epo.fif", overwrite=True)
    mne.write_evokeds(
        out_dir / f"{basename}_ave.fif",
        [epochs[condition].average() for condition in ("Auditory", "Visual")],
        overwrite=True,
    )
    # A full covariance of all channels would take 0.5 MB
    cov = mne.compute_covariance(epochs, tmax=0, method="shrunk").as_diag()
    cov.save(out_dir / f"{basename}_cov.fif", overwrite=True)
    ica = mne.preprocessing.ICA(n_components=5, random_state=0)
    ica.fit(raw.copy().filter(1, None, verbose=False), picks="mag")
    ica.save(out_dir / f"{basename}_ica.fif", overwrite=True)

    coreg = mne.coreg.Coregistration(raw.info, subject, subjects_dir, fiducials="auto")
    coreg.fit_fiducials(verbose=False)
    coreg.fit_icp(n_iterations=20, verbose=False)
    mne.write_trans(out_dir / f"{basename}_trans.fif", coreg.trans, overwrite=True)

    # The BEM solution (15 MB) and inverse operators are quick to compute. The
    # volume source space holds an empty interpolator of all MRI voxels (1 MB),
    # so its forward solution is not stored too.
    bem_dir = subjects_dir / subject / "bem"
    model = mne.make_bem_model(subject, ico=3, subjects_dir=subjects_dir)
    mne.write_bem_surfaces(bem_dir / "fsaverage-ico3-bem.fif", model, overwrite=True)
    bem = mne.make_bem_solution(model)
    src = mne.setup_source_space(
        subject, "oct3", subjects_dir=subjects_dir, add_dist=False
    )
    src.save(bem_dir / "fsaverage-oct3-src.fif", overwrite=True)
    vol_src = mne.setup_volume_source_space(
        subject, pos=30.0, bem=bem, subjects_dir=subjects_dir, add_interpolator=False
    )
    vol_src.save(bem_dir / "fsaverage-vol30-src.fif", overwrite=True)
    fwd = mne.make_forward_solution(raw.info, coreg.trans, src, bem)
    mne.write_forward_solution(out_dir / f"{basename}_fwd.fif", fwd, overwrite=True)


README = """\
Origin
------
All recordings come from the MNE-Python testing dataset
(https://github.com/mne-tools/mne-testing-data).

sub-01 is an EEG recording made like the tiny_bids test dataset of MNE-BIDS
(https://github.com/mne-tools/mne-bids, mne_bids/tests/data/tiny_bids), from
montage/bv_dig_test.vhdr and montage/captrak_coords.bvct of the testing dataset,
with a galvanic skin response and a temperature channel added, resampled to
500 Hz.

sub-02 is a short MEG and EEG recording cut from the MNE sample dataset, as
contained in MEG/sample/sample_audvis_trunc_raw.fif of the testing dataset,
with the fine-calibration and crosstalk files of SSS/. sub-emptyroom is a
stand-in for an empty-room recording, cut from the same recording.

derivatives/test-data holds small derivatives of sub-02, a decimated copy of
the fsaverage subject of FreeSurfer (https://surfer.nmr.mgh.harvard.edu), as
distributed by MNE-Python, and short recordings of other systems and modalities
from the testing dataset, for the tests of mne-nodes and its plugins. See
derivatives/test-data/README.md.

The dataset is generated by code/make_tiny_bids_dataset.py from the testing dataset version in
dataset_description.json. The update workflow of mne-nodes regenerates them when
MNE-Python uses a new version.

References
----------
Appelhoff, S., Sanderson, M., Brooks, T., Vliet, M., Quentin, R., Holdgraf, C., \
Chaumon, M., Mikulan, E., Tavabi, K., Höchenberger, R., Welke, D., Brunner, C., \
Rockhill, A., Larson, E., Gramfort, A. and Jas, M. (2019). MNE-BIDS: Organizing \
electrophysiological data into the BIDS format and facilitating their analysis. \
Journal of Open Source Software 4: (1896). https://doi.org/10.21105/joss.01896

Fischl, B. (2012). FreeSurfer. NeuroImage, 62(2), 774-781. \
https://doi.org/10.1016/j.neuroimage.2012.01.021

Gramfort, A., Luessi, M., Larson, E., Engemann, D. A., Strohmeier, D., \
Brodbeck, C., Parkkonen, L., Hämäläinen, M. S. (2014). MNE software for \
processing MEG and EEG data. NeuroImage, 86, 446-460. \
https://doi.org/10.1016/j.neuroimage.2013.10.027

Niso, G., Gorgolewski, K. J., Bock, E., Brooks, T. L., Flandin, G., Gramfort, A., \
Henson, R. N., Jas, M., Litvak, V., Moreau, J., Oostenveld, R., Schoffelen, J., \
Tadel, F., Wexler, J., Baillet, S. (2018). MEG-BIDS, the brain imaging data \
structure extended to magnetoencephalography. Scientific Data, 5, 180110. \
https://doi.org/10.1038/sdata.2018.110

Pernet, C. R., Appelhoff, S., Gorgolewski, K. J., Flandin, G., Phillips, C., \
Delorme, A., Oostenveld, R. (2019). EEG-BIDS, an extension to the brain imaging \
data structure for electroencephalography. Scientific Data, 6, 103. \
https://doi.org/10.1038/s41597-019-0104-8
"""


def write_descriptions(testing_version):
    """Write the README and dataset descriptions with their sources."""
    readme.write_text(README, encoding="utf-8")
    description_path = tiny_bids_root / "dataset_description.json"
    description = json.loads(description_path.read_text(encoding="utf-8"))
    description["Name"] = "tiny_bids"
    description["Authors"] = [
        "The MNE-Python developers",
        "The MNE-BIDS developers",
        "The mne-nodes developers",
    ]
    # The monthly update workflow regenerates the dataset if this version
    # differs from the testing dataset of mne
    description["SourceDatasets"] = [
        {
            "URL": "https://github.com/mne-tools/mne-testing-data",
            "Version": testing_version,
        }
    ]
    description_path.write_text(
        json.dumps(description, indent=4) + "\n", encoding="utf-8"
    )
    derivatives_description = {
        "Name": "tiny_bids test derivatives",
        "BIDSVersion": "1.9.0",
        "DatasetType": "derivative",
        "GeneratedBy": [
            {
                "Name": "make_tiny_bids_dataset.py",
                "Description": "Small derivatives for the tests of mne-nodes",
            }
        ],
        "SourceDatasets": [
            {"URL": "../../"},
            {"URL": "https://surfer.nmr.mgh.harvard.edu"},
        ],
    }
    (out_dir / "dataset_description.json").write_text(
        json.dumps(derivatives_description, indent=4) + "\n", encoding="utf-8"
    )


def main():
    """Generate the dataset and its derivatives from scratch."""
    testing = testing_data_path()
    fsaverage_dir = Path(mne.datasets.fetch_fsaverage(verbose=False))
    # Keep this script and the README of the derivatives
    for path in [*tiny_bids_root.iterdir(), *out_dir.glob("*")]:
        if path.name not in ("code", "derivatives", "README.md"):
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    make_eeg_recording(testing)
    make_meg_recording(testing)
    make_other_recordings(testing)
    make_subject(fsaverage_dir)
    make_derivatives()
    version = (testing / "version.txt").read_text(encoding="utf-8").strip()
    write_descriptions(version)


if __name__ == "__main__":
    main()
