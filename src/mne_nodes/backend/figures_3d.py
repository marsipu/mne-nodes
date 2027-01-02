"""3D figures of MNE-Python as data of a pipeline, which other plots are drawn into."""

from copy import deepcopy

from mne_nodes.logger import logger

_CLASSES = {"Figure3D", "Brain", "EvokedField"}


def is_figure_3d(value) -> bool:
    """Whether a value is a 3D figure of MNE, or an object controlling one."""
    return any(
        cls.__name__ in _CLASSES and cls.__module__.startswith("mne.viz")
        for cls in type(value).__mro__
    )


def figures_in(value, _depth: int = 3) -> list:
    """Return the 3D figures in a value, also in lists and dictionaries."""
    if is_figure_3d(value):
        return [value]
    if not _depth or not isinstance(value, dict | list | tuple):
        return []
    items = value.values() if isinstance(value, dict) else value
    return [figure for item in items for figure in figures_in(item, _depth - 1)]


def copy_data(value):
    """Return a deep copy, with the same 3D figures, as windows can't be copied.

    Other data that can't be copied is returned itself.
    """
    try:
        return deepcopy(value, {id(figure): figure for figure in figures_in(value)})
    except MemoryError:
        raise
    except Exception as error:  # noqa: BLE001
        # Any class can fail to be copied, which must not stop the run.
        logger.warning(
            f"{type(value).__name__} can't be copied, so nodes share it: {error}"
        )
        return value


def scene(figure):
    """Return the figure itself of a brain or field map."""
    return figure._renderer.scene() if hasattr(figure, "_renderer") else figure


def is_open(figure) -> bool:
    """Whether a 3D figure was not closed yet."""
    return not getattr(scene(figure).plotter, "_closed", False)


def figure_window(figure):
    """Return the Qt window of a 3D figure, None without one."""
    return getattr(scene(figure).plotter, "app_window", None)
