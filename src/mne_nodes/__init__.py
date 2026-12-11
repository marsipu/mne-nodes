import os
import sys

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
