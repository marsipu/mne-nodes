import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import mne
import qtpy
from qtpy.QtWidgets import QApplication

assert getattr(sys, "frozen", False)
assert mne.__version__
assert qtpy.API_NAME == "PySide6"
assert (files("mne_nodes.resources") / "settings.toml").is_file()

QApplication([])

uv_name = "uv.exe" if sys.platform == "win32" else "uv"
uv = Path(sys._MEIPASS) / "tools" / uv_name
subprocess.run([str(uv), "--version"], check=True, capture_output=True, text=True)
