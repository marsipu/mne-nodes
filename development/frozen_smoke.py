import sys
from importlib.resources import files

import mne
import qtpy
from qtpy.QtWidgets import QApplication

assert getattr(sys, "frozen", False)
assert mne.__version__
assert qtpy.API_NAME == "PySide6"
assert (files("mne_nodes.resources") / "settings.toml").is_file()

QApplication([])
