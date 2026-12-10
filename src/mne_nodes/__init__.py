import os
import sys

# PySide6 is the supported Qt binding, so an incompatible one (e.g. PyQt5) that
# happens to be installed in the environment is not picked by qtpy.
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
