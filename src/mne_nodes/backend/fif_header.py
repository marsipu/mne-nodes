"""Read the measurement info of recordings, fast for FIF files."""

from pathlib import Path

import mne
from mne_bids import BIDSPath, read_raw_bids

from mne_nodes.logger import logger


def read_recording_info(recording: BIDSPath) -> mne.Info:
    """Read the measurement info of a recording, given with its dataset root."""
    if recording.extension in (".fif", ".fif.gz"):
        return read_fif_info(recording.fpath)
    with read_raw_bids(recording, extra_params={"preload": False}) as raw:
        return raw.info


def read_fif_info(path: Path) -> mne.Info:
    """Read the measurement info of a FIF file without scanning its data.

    ``mne.io.read_info`` visits each data buffer of files without a tag
    directory, which takes most of its time. It is used as a fallback, since the
    fast way needs private functions of MNE-Python.
    """
    if path.suffix != ".gz":
        try:
            return _read_header_info(path)
        except (
            ImportError,
            AttributeError,
            LookupError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as exc:
            logger.debug(f"Reading all tags of {path.name}: {exc}")
    return mne.io.read_info(path)


def _read_header_info(path: Path) -> mne.Info:
    """Read the info from the tags before the first data buffer."""
    from mne._fiff.constants import FIFF
    from mne._fiff.meas_info import read_meas_info
    from mne._fiff.tag import _read_tag_header
    from mne._fiff.tree import make_dir_tree

    with path.open("rb") as fid:
        tag = _read_tag_header(fid, 0)
        if tag is None or tag.kind != FIFF.FIFF_FILE_ID:
            raise ValueError("The file does not start with a file ID.")
        tags = []
        # The processing history follows the info block, so don't stop there.
        while tag is not None and tag.kind != FIFF.FIFF_DATA_BUFFER:
            tags.append(tag)
            position = tag.next_pos
            tag = None if position is None else _read_tag_header(fid, position)
        tree, _ = make_dir_tree(fid, tags)
        return read_meas_info(fid, tree)[0]
