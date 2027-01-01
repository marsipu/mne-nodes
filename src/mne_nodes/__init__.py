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

# Only PySide6 is supported, also if QT_API is set differently for other packages.
os.environ["QT_API"] = "pyside6"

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
