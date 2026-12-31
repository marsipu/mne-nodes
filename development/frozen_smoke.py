import subprocess
import sys
from importlib import import_module
from importlib.resources import files
from pathlib import Path

import mne
import numpy as np
import qtpy
from autoreject import get_rejection_threshold
from joblib import Parallel, delayed
from mne_icalabel import label_components
from qtpy.QtWidgets import QApplication

assert getattr(sys, "frozen", False)
assert mne.__version__
assert qtpy.API_NAME == "PySide6"
assert (files("mne_nodes.resources") / "settings.toml").is_file()
# The executable applies PYTHONIOENCODING itself, for pipeline output.
assert sys.stdout.encoding == "utf-8", sys.stdout.encoding

# Process pools (e.g. MNE's n_jobs) start helper processes with the executable.
assert Parallel(n_jobs=2)(delayed(abs)(-i) for i in range(4)) == [0, 1, 2, 3]

# The Python console starts its kernel with the executable.
kernel = [sys.executable, "-m", "ipykernel_launcher", "--version"]
assert subprocess.run(kernel, check=False, timeout=120).returncode == 0

# Parts under the GPL must not be bundled (see mne-nodes.spec).
bundled = [path.name for path in Path(sys._MEIPASS).rglob("*")]
gpl_parts = ("Qt6Charts", "QtCharts", "Qt6Quick3D", "QtQuick3D", "snirf-")
found = [name for name in bundled if name.removeprefix("lib").startswith(gpl_parts)]
assert not found, found

# Autoreject and ICLabel, which loads its network from a data file.
channels = ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4", "O1", "O2"]
data = np.random.default_rng(0).laplace(scale=1e-5, size=(len(channels), 4000))
raw = mne.io.RawArray(data, mne.create_info(channels, 256, "eeg"))
raw.set_montage("standard_1020").set_eeg_reference().filter(1, 100)
epochs = mne.make_fixed_length_epochs(raw, duration=1, preload=True)
assert get_rejection_threshold(epochs, random_state=0)["eeg"] > 0
ica = mne.preprocessing.ICA(5, method="infomax", fit_params={"extended": True})
labels = label_components(raw, ica.fit(raw), method="iclabel")["labels"]
assert len(labels) == 5, labels

app = QApplication([])

# Plugins may import any bundled package, so all of them must be complete.
modules_file = Path(sys._MEIPASS) / "bundled_modules.txt"
failed = {}
for module in modules_file.read_text(encoding="utf-8").split():
    try:
        import_module(module)
    except Exception as exc:  # noqa: BLE001
        failed[module] = f"{type(exc).__name__}: {exc}"
for module, error in failed.items():
    print(f"Could not import {module}: {error}")
assert not failed, f"{len(failed)} bundled modules cannot be imported"
