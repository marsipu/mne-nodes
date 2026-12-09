import sys
from importlib import import_module
from importlib.resources import files
from pathlib import Path

import mne
import qtpy
from qtpy.QtWidgets import QApplication

assert getattr(sys, "frozen", False)
assert mne.__version__
assert qtpy.API_NAME == "PySide6"
assert (files("mne_nodes.resources") / "settings.toml").is_file()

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
