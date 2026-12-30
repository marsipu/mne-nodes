"""Application dialogs, with backwards-compatible imports."""

from .error_dialog import ErrorDialog, show_error_dialog
from .progress_dialog import ProgressDialog

__all__ = ["ErrorDialog", "ProgressDialog", "show_error_dialog"]
