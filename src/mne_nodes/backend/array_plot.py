"""The view of the plot node for arrays, and its code as a function of its own.

:func:`plot_array` draws arrays in pipelines. :func:`array_plot_code` writes a function
which draws the same without mne-nodes, for custom nodes and standalone scripts. Keep
both in step.
"""

import inspect
import json
import keyword
import re
import textwrap
from typing import Any

import numpy as np

ARRAY = "array"
ARRAY_VIEW = "plot_array"

_NUMBER = {"gui": "FloatGui", "default": None, "none_select": True, "decimals": 3}
_LIMITS = {"gui": "DualTupleGui", "default": None, "none_select": True}
_SCALE = {"gui": "ComboGui", "options": ["linear", "log", "symlog"]}
# Parameters which an input replaces have the name of the input in "replaced_by".
_TIME = {**_NUMBER, "replaced_by": "x"}
# The view in the format of the registry of views
ARRAY_META = {
    "title": "Lines",
    "module_name": __name__,
    "callable_name": ARRAY_VIEW,
    "argument": "y",
    "inputs": {
        "data": {"label": "y"},
        "x": {
            "optional": True,
            "accepted_ports": ["array", "ndarray", "times", "freqs"],
            "data_type": ARRAY,
        },
    },
    "parameters": {
        "title": {"gui": "StringGui", "default": ""},
        "xlabel": {"gui": "StringGui", "default": ""},
        "ylabel": {"gui": "StringGui", "default": ""},
        "labels": {"gui": "ListGui", "default": None, "none_select": True},
        "tmin": {**_TIME, "default": 0.0, "none_select": False},
        "tmax": _TIME,
        "tstep": {**_TIME, "min_val": 0.0, "step": 0.001},
        "transpose": {"gui": "BoolGui", "default": False, "advanced": True},
        "color": {
            "gui": "ColorGui",
            "default": None,
            "none_select": True,
            "advanced": True,
        },
        "linewidth": {
            "gui": "FloatGui",
            "default": 1.5,
            "min_val": 0.0,
            "advanced": True,
        },
        "linestyle": {
            "gui": "ComboGui",
            "options": ["-", "--", ":", "-.", "none"],
            "default": "-",
            "advanced": True,
        },
        "marker": {
            "gui": "ComboGui",
            "options": ["o", ".", "x", "+", "s", "^"],
            "default": None,
            "none_select": True,
            "advanced": True,
        },
        "alpha": {
            "gui": "FloatGui",
            "default": 1.0,
            "min_val": 0.0,
            "max_val": 1.0,
            "advanced": True,
        },
        "grid": {"gui": "BoolGui", "default": False, "advanced": True},
        "xlim": {**_LIMITS, "advanced": True},
        "ylim": {**_LIMITS, "advanced": True},
        "xscale": {**_SCALE, "default": "linear", "advanced": True},
        "yscale": {**_SCALE, "default": "linear", "advanced": True},
    },
}
_AXIS = ("tmin", "tmax", "tstep")
_STYLE = ("color", "linewidth", "linestyle", "marker", "alpha")
# Parameters of Axes.set, in the order they are set
_SET = ("title", "xlabel", "ylabel", "xscale", "yscale", "xlim", "ylim")


def plot_array(
    y,
    x=None,
    title="",
    xlabel="",
    ylabel="",
    labels=None,
    tmin=0.0,
    tmax=None,
    tstep=None,
    transpose=False,
    color=None,
    linewidth=1.5,
    linestyle="-",
    marker=None,
    alpha=1.0,
    grid=False,
    xlim=None,
    ylim=None,
    xscale="linear",
    yscale="linear",
):
    """Plot an array as line, or each row of an array with two dimensions.

    Parameters
    ----------
    y : array, shape (n_values,) or (n_lines, n_values)
        The values to plot. Each row of an array with two dimensions is a line.
    x : array, shape (n_values,) | None
        The positions of the values on the x-axis, e.g. times. If it is not
        connected, tmin, tmax and tstep define them.
    title : str
        The title of the plot.
    xlabel : str
        The label of the x-axis.
    ylabel : str
        The label of the y-axis.
    labels : list of str | None
        The names of the lines for the legend. None for no legend.
    tmin : float
        The position of the first value on the x-axis.
    tmax : float | None
        The position of the last value. None to get it from tstep.
    tstep : float | None
        The distance between two values. None to get it from tmax, or 1 without
        tmax. If both are set, they must match the number of values.
    transpose : bool
        Whether the lines are the columns of the array instead of its rows.
    color : color | None
        The color of all lines. None for a different color per line.
    linewidth : float
        The width of the lines.
    linestyle : str
        The style of the lines.
    marker : str | None
        The marker for each value. None for no markers.
    alpha : float
        The opacity of the lines from 0 to 1.
    grid : bool
        Whether to show a grid.
    xlim : tuple | None
        The limits of the x-axis. None to fit them to the data.
    ylim : tuple | None
        The limits of the y-axis. None to fit them to the data.
    xscale : str
        The scale of the x-axis.
    yscale : str
        The scale of the y-axis.

    Returns
    -------
    fig : matplotlib.figure.Figure
        The figure.
    """
    import matplotlib.pyplot as plt

    y = _numbers(y, "y")
    if y.ndim not in (1, 2):
        raise ValueError(
            f"Only arrays with one or two dimensions can be plotted, but y has the "
            f"shape {y.shape}. Select or average the data before."
        )
    if transpose:
        y = y.T
    n_values = y.shape[-1]
    if x is None:
        x = x_values(n_values, tmin, tmax, tstep)
    else:
        x = _numbers(x, "x")
        if x.shape != (n_values,):
            hint = ""
            if y.ndim == 2 and x.shape == (len(y),):
                hint = " Change 'transpose' to plot the other dimension of y."
            raise ValueError(
                f"x has the shape {x.shape}, but y has {n_values} values per line."
                f"{hint}"
            )
    n_lines = 1 if y.ndim == 1 else len(y)
    if labels and len(labels) != n_lines:
        raise ValueError(f"There are {len(labels)} labels for {n_lines} lines.")
    fig, ax = plt.subplots(layout="constrained")
    style = {"linewidth": linewidth, "linestyle": linestyle, "alpha": alpha}
    style |= {k: v for k, v in (("color", color), ("marker", marker)) if v is not None}
    lines = ax.plot(x, y.T, **style)
    ax.set(title=title, xlabel=xlabel, ylabel=ylabel, xscale=xscale, yscale=yscale)
    # Limits after the scales, which fit them again
    ax.set(**{k: v for k, v in (("xlim", xlim), ("ylim", ylim)) if v is not None})
    if grid:
        ax.grid(True)
    if labels:
        ax.legend(lines, labels)
    return fig


def _numbers(data, name: str) -> np.ndarray:
    """Return data as array, explaining what can't be plotted."""
    try:
        array = np.asarray(data)
    except ValueError:
        array = np.asarray(None)
    if array.dtype.kind not in "biuf" or array.ndim == 0:
        raise ValueError(
            f"{name} must be an array of numbers, but its type is "
            f"{type(data).__name__} (data type {array.dtype})."
        )
    return array


def x_values(n_values: int, tmin=0.0, tmax=None, tstep=None) -> np.ndarray:
    """Return the x-axis for a number of values, checking that it fits them.

    ``tmax`` can be the last value or the end behind it, as in ``numpy.arange``.
    """
    if tstep is not None and tstep <= 0:
        raise ValueError(f"tstep must be larger than 0, not {tstep}.")
    if tmax is not None and tmax <= tmin:
        raise ValueError(f"tmax ({tmax}) must be larger than tmin ({tmin}).")
    if tmax is None:
        return tmin + np.arange(n_values) * (1 if tstep is None else tstep)
    if tstep is None:
        return np.linspace(tmin, tmax, n_values)
    steps = (tmax - tmin) / tstep
    if min(abs(steps - n_values), abs(steps - n_values + 1)) > 0.01:
        raise ValueError(
            f"The x-axis from {tmin} to {tmax} in steps of {tstep} has "
            f"{int(steps + 0.01) + 1} values, but the data has {n_values}. Change "
            "tmin, tmax or tstep, or leave tmax or tstep empty."
        )
    return tmin + np.arange(n_values) * tstep


def _descriptions() -> dict[str, str]:
    """Return the docstring entries of the parameters of :func:`plot_array`."""
    section = (
        inspect.getdoc(plot_array).split("----------\n")[1].split("\n\nReturns")[0]
    )
    entries = re.split(r"\n(?=\w)", section)
    return {entry.split(" :")[0]: entry for entry in entries}


def argument_name(name: str, used: tuple[str, ...] = ()) -> str:
    """Return a name for an input of the generated function."""
    name = re.sub(r"\W", "_", name)
    reserved = {*inspect.signature(plot_array).parameters, "fig", "ax", "lines"}
    reserved |= {"np", "plt", "n_values", "style", *used}
    if not name.isidentifier() or keyword.iskeyword(name):
        name = "data"
    while name in reserved:
        name += "_data"
    return name


def _literal(value: Any) -> str:
    """Return the code of a value, with double quotes like the other code."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list | tuple):
        # Tuples, as lists are no safe default values
        items = [_literal(item) for item in value]
        return f"({items[0]},)" if len(items) == 1 else f"({', '.join(items)})"
    return repr(value)


def used_parameters(parameters: dict[str, Any], has_x: bool) -> dict[str, Any]:
    """Return the parameters which become arguments of the generated function."""
    left_out = {"y", "x", "transpose", "grid", *(_AXIS if has_x else ())}
    signature = inspect.signature(plot_array).parameters
    used = {
        key: value
        for key, value in parameters.items()
        if key in signature
        and key not in left_out
        and value != signature[key].default
        and value != []
    }
    # In the order of the original function
    return {key: used[key] for key in signature if key in used}


def array_plot_code(
    name: str, parameters: dict[str, Any], y: str = "y", x: str | None = None
) -> str:
    """Return the code of a function drawing the configured plot.

    Only the parameters used become arguments, with the configured values as defaults.

    Parameters
    ----------
    name : str
        The name of the function.
    parameters : dict
        The parameters of the plot node.
    y, x : str
        The arguments for the data. Without x, the parameters define the x-axis.
    """
    used = used_parameters(parameters, x is not None)
    transpose = parameters.get("transpose", False)
    arguments = [y, *([x] if x else [])]
    arguments += [f"{key}={_literal(value)}" for key, value in used.items()]
    signature = f"def {name}({', '.join(arguments)}):"
    if len(signature) > 88:
        inner = "".join(f"    {argument},\n" for argument in arguments)
        signature = f"def {name}(\n{inner}):"

    described = _descriptions()
    entries = [f"{y} : array, shape (n_values,) or (n_lines, n_values)"]
    entries[0] += "\n    The values to plot. Each row of a 2D array is a line."
    if transpose:
        entries = [f"{y} : array, shape (n_values,) or (n_values, n_lines)"]
        entries[0] += "\n    The values to plot. Each column of a 2D array is a line."
    if x:
        entries.append(
            f"{x} : array, shape (n_values,)\n    The positions on the x-axis."
        )
    entries += [described[key] for key in used]
    doc = '"""Plot an array as one or several lines.\n\nParameters\n----------\n'
    doc += "\n".join(entries)
    doc += '\n\nReturns\n-------\nfig : matplotlib.figure.Figure\n    The figure.\n"""'

    # Rows are lines in arrays, but columns in ax.plot
    values = y if transpose else f"np.transpose({y})"
    body = []
    axis = x
    if x is None:
        axis = "x"
        body += _axis_code(used, f"len({y})" if transpose else f"np.shape({y})[-1]")
    body.append('fig, ax = plt.subplots(layout="constrained")')
    plotted = [axis, values, *(f"{key}={key}" for key in _STYLE if key in used)]
    prefix = "lines = " if "labels" in used else ""
    body.append(f"{prefix}ax.plot({', '.join(plotted)})")
    if settings := [f"{key}={key}" for key in _SET if key in used]:
        body.append(f"ax.set({', '.join(settings)})")
    if parameters.get("grid"):
        body.append("ax.grid(True)")
    if "labels" in used:
        body.append("ax.legend(lines, labels)")
    body.append("return fig")
    function = textwrap.indent("\n".join([doc, *body]), "    ")
    return f"{signature}\n{function}\n"


def _axis_code(used: dict[str, Any], n_values: str) -> list[str]:
    """Return the code computing the x-axis like :func:`x_values`."""
    lines = [f"n_values = {n_values}"]
    if "tmax" in used and "tstep" not in used:
        start = "tmin" if "tmin" in used else "0"
        return [*lines, f"x = np.linspace({start}, tmax, n_values)"]
    if "tmax" in used:
        span = "(tmax - tmin)" if "tmin" in used else "tmax"
        lines += [
            f"steps = {span} / tstep",
            "if min(abs(steps - n_values), abs(steps - n_values + 1)) > 0.01:",
            '    raise ValueError(f"The x-axis does not fit {n_values} values.")',
        ]
    axis = "np.arange(n_values)"
    if "tstep" in used:
        axis += " * tstep"
    if "tmin" in used:
        axis = f"tmin + {axis}"
    return [*lines, f"x = {axis}"]


def array_plot_module(*args, **kwargs) -> str:
    """Return the code of :func:`array_plot_code` with its imports, as module."""
    code = array_plot_code(*args, **kwargs)
    imports = "import matplotlib.pyplot as plt\n"
    if "np." in code:
        imports += "import numpy as np\n"
    return f"{imports}\n\n{code}"


def custom_node_config(parameters: dict[str, Any], inputs: list[str]) -> dict[str, Any]:
    """Return the configuration of the generated function as node.

    ``parameters`` are those among its arguments.
    """
    metas = {}
    for name, value in parameters.items():
        meta = ARRAY_META["parameters"][name]
        left_out = ("advanced", "replaced_by")
        metas[name] = {k: v for k, v in meta.items() if k not in left_out}
        metas[name]["default"] = value
        if isinstance(value, list):
            # The default in the code is a tuple.
            metas[name] |= {"gui": "TupleGui", "default": tuple(value)}
    return {"inputs": {name: {} for name in inputs}, "parameters": metas}
