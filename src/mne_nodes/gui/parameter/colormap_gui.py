"""Parameter GUI for choosing a colormap."""

from collections.abc import Sequence
from typing import Any

from .combo_gui import ComboGui


class ColormapGui(ComboGui):
    """Choose a Matplotlib colormap by its name, or type the name of another one.

    Parameters
    ----------
    options : Sequence[str]
        Values the function accepts besides colormaps, e.g. ``"auto"``.
    """

    def __init__(self, options: Sequence[str] = (), **kwargs: Any):
        # Imported here, since Matplotlib is slow to import.
        from matplotlib import colormaps

        names = sorted(colormaps, key=str.lower)
        super().__init__(options=[*options, *names], editable=True, **kwargs)
