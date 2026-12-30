import os
import sys

from mne_nodes.backend.current_call import (
    current_condition,
    current_group,
    current_recording,
)
from mne_nodes.backend.group_data import average_subjects, by_subject

__all__ = [
    "average_subjects",
    "by_subject",
    "current_condition",
    "current_group",
    "current_recording",
]

# Use PySide6 even if other Qt bindings (e.g. PyQt5) are installed.
# A QT_API set by the user (e.g. "pyqt6") takes precedence.
os.environ.setdefault("QT_API", "pyside6")

# Global variables to check the platform
ismac = sys.platform.startswith("darwin")
iswin = sys.platform.startswith("win32")
islin = not ismac and not iswin

# Variable to store gui/headless mode, should not be imported directly
# but accessed via mne_nodes.gui_mode
gui_mode = True


# Check if running in debug mode
def debug_mode():
    return os.environ.get("MNENODES_DEBUG", "false") == "true"
