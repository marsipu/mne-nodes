"""Generate the MNE I/O registry of mne-nodes from the installed mne."""

from pathlib import Path

from mne_nodes.backend.mne_config import main

if __name__ == "__main__":
    main(mne_nodes_dir=Path(__file__).resolve().parents[1])
