"""Shared constants/helpers for deriving node metadata (BIDSPath suffixes,
parameter-GUI classes, input/parameter types) from function signatures and
docstrings. Used by the pipeline code generator, the GUI function importer,
and external plugin packages that auto-generate node configuration from
function/class docstrings (e.g. mne-nodes_mne).
"""

import inspect
import re
from ast import literal_eval
from collections.abc import Sequence
from copy import deepcopy
from types import NoneType, UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from numpy.typing import ArrayLike

# BIDSPath suffix for well-known MNE object/port types.
OBJECT_SUFFIXES = {
    "epochs": "epo",
    "evokeds": "ave",
    "events": "eve",
    "covariance": "cov",
    "cov": "cov",
    "noise_cov": "cov",
    "forward": "fwd",
    "fwd": "fwd",
    "inverse_operator": "inv",
    "inv": "inv",
    "stc": "stc",
    "sourceestimate": "stc",
    "transform": "trans",
    "sourcespaces": "src",
    "averagetfr": "tfr",
    "rawtfr": "tfr",
    "epochstfr": "tfr",
}

# Docstring type names (in lower case) normalized to a canonical type name.
TYPE_ALIASES = {
    **{name: name for name in ("int", "float", "bool", "str", "list", "tuple")},
    **dict.fromkeys(
        (
            "array",
            "array-like",
            "array_like",
            "arraylike",
            "ndarray",
            "np.ndarray",
            "numpy.ndarray",
            "numpy array",
            "1d array",
            "2d array",
            "bool array",
        ),
        "array",
    ),
    **dict.fromkeys(("list-like", "sequence", "iterable"), "list"),
    **dict.fromkeys(("dict", "dict-like", "dictionary"), "dict"),
    **dict.fromkeys(("string", "dtype", "numpy.dtype", "np.dtype"), "str"),
    **dict.fromkeys(("scalar", "np.inf", "numpy.inf", "inf"), "float"),
    **dict.fromkeys(("integer",), "int"),
    **dict.fromkeys(("boolean",), "bool"),
    **dict.fromkeys(
        ("path-like", "path_like", "path-line", "path", "pathlib.path"), "path"
    ),
    **dict.fromkeys(
        (
            "color",
            "color object",
            "matplotlib color",
            "matplotlib-style color",
            "matplotlib-style color code",
        ),
        "color",
    ),
    **dict.fromkeys(
        ("colormap", "matplotlib colormap", "matplotlib.colors.colormap"), "colormap"
    ),
    **dict.fromkeys(("callable", "function"), "callable"),
}

# Fallback default value for a parameter whose docstring/signature had none.
TYPE_DEFAULTS = {
    "int": 0,
    "float": 0.0,
    "bool": False,
    "str": "",
    "list": [],
    "dict": {},
    "tuple": (0, 0),
    "combo": "",
    "checklist": [],
    "slider": 0.0,
    "path": "",
    "slice": slice(0, 1),
    "colormap": "viridis",
}

# Populated lazily by __getattr__ below, since building it requires importing
# mne_nodes.gui.parameter (Qt widgets), which in turn imports the pipeline
# controller/code-generator; importing that eagerly here would create an
# import cycle for pipeline-only consumers (e.g. code_generation.py) that
# only need OBJECT_SUFFIXES/suffix_for_ports.
_DEFAULT_TYPE_GUIS = None


def _build_default_type_guis():
    from mne_nodes.gui.parameter import (
        ArrayGui,
        BoolGui,
        CallableGui,
        CheckListGui,
        ColorGui,
        ColormapGui,
        ComboGui,
        DataFrameGui,
        DateTimeGui,
        DictGui,
        DualTupleGui,
        FloatGui,
        IntGui,
        ListGui,
        MultiTypeGui,
        PathGui,
        SliceGui,
        StringGui,
        TupleGui,
    )

    return {
        "int": IntGui,
        "float": FloatGui,
        "str": StringGui,
        "bool": BoolGui,
        "list": ListGui,
        "dict": DictGui,
        "object": MultiTypeGui,
        "NoneType": MultiTypeGui,
        "tuple": TupleGui,
        "dual_tuple": DualTupleGui,
        "combo": ComboGui,
        "checklist": CheckListGui,
        "path": PathGui,
        "slice": SliceGui,
        "DataFrame": DataFrameGui,
        "array": ArrayGui,
        "color": ColorGui,
        "colormap": ColormapGui,
        "function": CallableGui,
        "callable": CallableGui,
        "datetime": DateTimeGui,
    }


def _get_default_type_guis():
    global _DEFAULT_TYPE_GUIS
    if _DEFAULT_TYPE_GUIS is None:
        _DEFAULT_TYPE_GUIS = _build_default_type_guis()
    return _DEFAULT_TYPE_GUIS


def __getattr__(name):
    """Lazily build DEFAULT_TYPE_GUIS on first access (see comment above)."""
    if name == "DEFAULT_TYPE_GUIS":
        return _get_default_type_guis()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def fallback_default(param_meta: dict[str, Any]) -> Any:
    """Return a value matching the widget of a parameter without a default."""
    from mne_nodes.gui import parameter

    if param_meta.get("none_select"):
        return None
    if param_meta["gui"] == "ComboGui" and param_meta.get("options"):
        return next(iter(param_meta["options"]))
    if param_meta.get("types"):
        type_name = param_meta["types"][0]
    else:
        data_type = parameter.gui_class(param_meta["gui"]).data_type
        type_name = (get_args(data_type) or (data_type,))[0].__name__.lower()
    return deepcopy(TYPE_DEFAULTS.get(type_name))


def suffix_for_ports(port_names):
    """Return the OBJECT_SUFFIXES value matching any of the given port names."""
    for port in port_names:
        if not port or not isinstance(port, str):
            continue
        stripped = port.rstrip("s")
        for key, suffix in OBJECT_SUFFIXES.items():
            if stripped == key.rstrip("s"):
                return suffix
    return None


def strip_shape_annotations(text):
    """Remove "(of/with) shape (...)" segments from a type description.

    Docstrings often annotate array types with their shape, e.g.
    "array, shape (n_samples, n_channels)" or "array-like of shape ``(2,)``".
    Since the dimensions use free-form names (not just digits) and may be
    wrapped in nested/mismatched brackets or rst markup (backticks), a plain
    regex can't reliably match them; a leftover fragment like "n_channels)"
    would otherwise be split off as a bogus type later on. This scans the
    text and drops each such segment using bracket-depth tracking.
    """
    open_brackets = "([{"
    close_brackets = ")]}"
    result = []
    i = 0
    n = len(text)
    while i < n:
        m = re.match(r"(?:of|with)?\s*shape\s*", text[i:], re.IGNORECASE)
        if m:
            j = i + m.end()
            # Skip markup/quote characters surrounding the shape, e.g. ``(...)``
            while j < n and text[j] in "`'\"= ":
                j += 1
            if j < n and text[j] in open_brackets:
                depth = 0
                k = j
                while k < n:
                    if text[k] in open_brackets:
                        depth += 1
                    elif text[k] in close_brackets:
                        depth -= 1
                        if depth == 0:
                            k += 1
                            break
                    k += 1
                while k < n and text[k] in "`'\"":
                    k += 1
                i = k
                continue
        result.append(text[i])
        i += 1
    return "".join(result)


def parse_type_hint(hint: Any) -> dict[str, Any]:
    """Parse a type hint like ``parse_docstring_type`` parses a documented type.

    Types without a widget are left out. Limits and the options of several choices are
    in ``type_kwargs``, the arguments of the widgets by type.
    """
    parsed = {
        "types": [],
        "options": [],
        "array_dtypes": {},
        "is_dual_tuple": False,
        "none_select": False,
        "type_kwargs": {},
    }
    _add_type_hint(hint, parsed)
    parsed["types"] = list(dict.fromkeys(parsed["types"]))
    parsed["options"] = list(dict.fromkeys(parsed["options"]))
    if parsed["options"]:
        parsed["types"].append("combo")
    if {"path", "str"} <= set(parsed["types"]):
        # Paths can usually be given as strings, too
        parsed["types"].remove("str")
    return parsed


def _add_type_hint(hint: Any, parsed: dict[str, Any]) -> None:
    """Add the types a type hint accepts to the result of ``parse_type_hint``."""
    types, origin, args = parsed["types"], get_origin(hint), get_args(hint)
    if hint is None or hint is NoneType:
        parsed["none_select"] = True
    elif hint == ArrayLike:
        types.append("array")
    elif origin in (Union, UnionType):
        for arg in args:
            _add_type_hint(arg, parsed)
    elif origin is Annotated:
        _add_type_hint(args[0], parsed)
        if args[0] in (int, float):
            limits = {}
            for extra in args[1:]:
                # E.g. of annotated-types. Exclusive limits are included, as the next
                # number is unknown.
                for name, keys in (
                    ("min_val", ("ge", "gt")),
                    ("max_val", ("le", "lt")),
                ):
                    for key in keys:
                        if (limit := getattr(extra, key, None)) is not None:
                            limits[name] = limit
            if limits:
                parsed["type_kwargs"][args[0].__name__] = limits
    elif origin is Literal:
        for value in args:
            if isinstance(value, str):
                parsed["options"].append(value)
            else:
                _add_type_hint(type(value), parsed)
    elif origin is tuple:
        types.append("tuple")
        parsed["is_dual_tuple"] = len(args) == 2 and all(
            {*(get_args(arg) or (arg,))} <= {int, float, NoneType} for arg in args
        )
    elif (
        inspect.isclass(origin)
        and issubclass(origin, Sequence)
        and args
        and get_origin(args[0]) is Literal
    ):
        types.append("checklist")
        parsed["type_kwargs"]["checklist"] = {"options": list(get_args(args[0]))}
    else:
        name = getattr(origin or hint, "__name__", None)
        kind = _normalize_type(name)[0] if name else None
        if kind in _get_default_type_guis() and kind != "object":
            types.append(kind)


def hint_config(
    hint: Any, replace: dict[str, str | None] | None = None
) -> dict[str, Any] | None:
    """Return the widget for the values of a type hint, as in a plugin configuration.

    Parameters
    ----------
    hint : Any
        The type hint, e.g. ``float | None`` or ``Literal["mean", "median"]``.
    replace : dict | None
        Types to offer another widget for, e.g. ``{"array": "list"}``, or None to leave
        them out.

    Returns
    -------
    config : dict | None
        The name of the widget as ``gui`` and its arguments, without a default value.
        None if there is no widget for the type.
    """
    parsed = parse_type_hint(hint)
    replaced = [(replace or {}).get(name, name) for name in parsed["types"]]
    types = [name for name in dict.fromkeys(replaced) if name is not None]
    if not types:
        return None
    config = parameter_config(types, parsed, inspect.Parameter.empty)
    del config["default"]
    return {**config, "none_select": parsed["none_select"]}


def parameter_config(
    types: list[str], parsed: dict[str, Any], default: Any, none_select: bool = False
) -> dict[str, Any]:
    """Return the configuration of the widget of a parameter.

    Parameters
    ----------
    types : list of str
        The types the widget should offer.
    parsed : dict
        The result of ``parse_docstring_type`` or ``parse_type_hint``.
    default : Any
        The default value, or ``inspect.Parameter.empty``.
    none_select : bool
        Whether None is possible, also if the parsed type doesn't tell it.
    """
    default_type_guis = _get_default_type_guis()
    options = parsed["options"]
    none_select = none_select or parsed["none_select"] or default is None
    # get rid of empty default
    if default is inspect.Parameter.empty:
        default = None if none_select else TYPE_DEFAULTS.get(types[0], None)
        if types == ["combo"] and not none_select:
            default = options[0]
        none_select = default is None or none_select
    # Widgets for strings with suggestions also hold other strings.
    types = list(types)
    kwargs = {}
    suggestions = next((t for t in ("colormap", "combo") if t in types), None)
    if suggestions is not None:
        if options:
            kwargs["options"] = options
        if suggestions == "combo" and "str" in types:
            kwargs["editable"] = True
        if (
            suggestions == "combo"
            and isinstance(default, str)
            and default not in options
        ):
            kwargs["options"] = [default, *options]
        drop = {"str", "combo", "colormap"} - {suggestions}
        types = [t for t in types if t not in drop]
    default, types = reconcile_default_type(default, types)
    type_kwargs = {**parsed.get("type_kwargs", {})}
    if kwargs:
        type_kwargs[suggestions] = kwargs
    for arr_type, dtype in parsed["array_dtypes"].items():
        if arr_type in types:
            type_kwargs[arr_type] = {"dtype": dtype}
    if len(types) > 1:
        config = {"types": types, "gui": "MultiTypeGui"}
        if type_kwargs:
            config["type_kwargs"] = type_kwargs
    else:
        gui_class = default_type_guis[types[0]]
        if types[0] == "tuple" and parsed["is_dual_tuple"]:
            gui_class = default_type_guis["dual_tuple"]
        config = {"gui": gui_class.__name__, **type_kwargs.get(types[0], {})}
    config.update({"default": default, "none_select": none_select})
    return config


def reconcile_default_type(default, types):
    """Align a default value's type with a list of accepted type names.

    Coerces numeric/list/tuple defaults toward an already-accepted type and
    stringifies non-serializable callables; otherwise the default's own type
    name is appended so it stays representable.
    """
    if default is not None and type(default).__name__ not in types:
        if isinstance(default, int) and "float" in types:
            default = float(default)
        elif isinstance(default, float) and "int" in types:
            if default.is_integer():
                default = int(default)
            else:
                # e.g. np.inf as limit of an integer
                types = [*types, "float"]
        elif isinstance(default, tuple) and "list" in types:
            default = list(default)
        elif isinstance(default, list) and "tuple" in types:
            default = tuple(default)
        elif isinstance(default, str) and {"path", "combo", "color", "colormap"} & {
            *types
        }:
            pass  # These widgets hold strings
        elif isinstance(default, list) and "checklist" in types:
            pass
        else:
            types = [*types, type(default).__name__]
    if callable(default) and not isinstance(default, type):
        default = getattr(default, "__name__", repr(default))
    return default, types


def split_top_level(text: str, separator: str) -> list[str]:
    """Split ``text`` at matches of a pattern outside of brackets and quotes."""
    pattern = re.compile(separator)
    parts = [""]
    depth = 0
    quote = None
    index = 0
    while index < len(text):
        char = text[index]
        match = pattern.match(text, index) if depth <= 0 and quote is None else None
        if match and match.end() > index:
            parts.append("")
            index = match.end()
            continue
        if quote is not None:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        else:
            depth += (char in "([{") - (char in ")]}")
        parts[-1] += char
        index += 1
    return parts


# Notes on values that don't change the type, e.g. "float in [0, 1]"
_VALUE_RANGE = re.compile(
    r"\s+(?:in|between|of)\s*[\[(]\s*-?[\d.]+\s*,[^\])]*[\])]"
    r"|\s+between\s+-?[\d.]+\s+and\s+-?[\d.]+"
    r"|,?\s*(?:>=|<=|≥|≤|>|<)\s*-?[\d.]+"
)
_LENGTH = re.compile(r"\s*(?:of|with)\s+length\s+(?:\d+|n_\w+)(?:\s+or\s+\d+)?")
# Descriptions of values a widget can't provide and which have alternatives
_UNSUPPORTED_TYPES = {
    "class",
    "cross-validation generator",
    "cross-validation object",
    "file-like",
    "generator",
    "numpy.random.Generator",
    "numpy.random.RandomState",
    "RandomState",
    "Generator",
    "sklearn.model_selection object",
}


def _literal_options(token: str) -> list[Any] | None:
    """Return the values of a quoted string, a number or a set of options."""
    if token.startswith("Literal["):
        token = token.removeprefix("Literal")
    if token[:1] == "{" and token[-1:] == "}":
        token = f"[{token[1:-1]}]"
    try:
        value = literal_eval(token)
    except (ValueError, SyntaxError):
        return None
    if isinstance(value, list):
        simple = (str, int, float, NoneType)
        return value if value and all(isinstance(v, simple) for v in value) else None
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return [value]
    return None


def _normalize_type(token: str) -> tuple[str, str | None]:
    """Return the canonical name of a type and of the elements it contains."""
    token = re.sub(r"\s*\((?:or\s+)?(?:None|generator)\)", "", token).strip()
    token = re.sub(r"^(?:an?|any|optional)\s+", "", token)
    if token.lower() in TYPE_ALIASES:
        return TYPE_ALIASES[token.lower()], None
    if token in ("True", "False"):
        return "bool", None
    if token.startswith("(") and token.endswith(")"):
        # e.g. "(colormap, bool)", unlike the rest of a shape like "(n, 4)"
        is_shape = re.search(r"\d|\bn_|\.\.", token)
        return ("" if is_shape else "tuple"), None
    if token.startswith("[") and token.endswith("]"):
        return "list", None
    match = re.match(
        r"(list|dict|tuple|sequence|iterable)\s*[\[(](.*)", token, re.IGNORECASE
    )
    if match:
        element = re.match(r"[\w.]*", match.group(2)).group(0)
        return TYPE_ALIASES[match.group(1).lower()], element or None
    # Containers, e.g. "list of int", "list (or generator) of X" or
    # "list with instances of X"
    match = re.match(
        r"(\d?d?\s?[\w.-]+(?:\s+array)?)\s*(?:\(or \w+\)\s*)?(?:of|with)\s+(.+)",
        token,
        re.IGNORECASE,
    )
    container = TYPE_ALIASES.get(match.group(1).lower()) if match else None
    if container in ("array", "list", "tuple", "dict"):
        return container, _normalize_type(match.group(2))[0] or None
    match = re.match(r"instances?\s+(?:of\s+)?(.+)", token)
    if match:
        token = match.group(1).strip()
    match = re.match(r":\w+:`~?([\w.]+)`", token)
    if match:
        token = match.group(1)
    # e.g. "Evoked object" or "(Vol|Mixed)SourceEstimate"
    token = re.sub(r"\s+(?:objects?|instances?)$", "", token)
    token = re.sub(r"^\([\w|]+\)(?=\w)", "", token)
    if token.startswith("matplotlib "):
        token = token.removeprefix("matplotlib ")
    token = token.lstrip("~")
    if token.lower() in TYPE_ALIASES:
        return TYPE_ALIASES[token.lower()], None
    if re.fullmatch(r"[\w.]+", token):
        token = token.rsplit(".", 1)[-1]
        return TYPE_ALIASES.get(token.lower(), token), None
    return token, None


def parse_docstring_type(type_name):
    """Parse a numpydoc-style parameter type description into normalized tokens.

    Returns a dict with:
      - types: list[str] of normalized primitive/container type names
      - options: list[str] literal string choices (also appends "combo" to types)
      - array_dtypes: {container_type: dtype} for numeric array/list types
      - elements: {container_type: list[str]} of the types in the containers
      - is_dual_tuple: whether the type describes a fixed 2-element tuple
      - is_data_array: whether an array has several dimensions of variable size,
        as data rather than settings have
      - is_fixed_array: whether an array has a fixed shape, e.g. (3,)
      - none_select: whether "None" is one of the accepted type tokens
      - default: a default value parsed from a "type (default X)" pattern, or
        `inspect.Parameter.empty` if none was found
    """
    result = {
        "types": [],
        "options": [],
        "array_dtypes": {},
        "elements": {},
        "is_dual_tuple": False,
        "is_data_array": False,
        "is_fixed_array": False,
        "none_select": False,
        "default": inspect.Parameter.empty,
    }
    if not type_name:
        return result
    text = type_name.translate(str.maketrans("‘’“”", "''\"\""))
    result["is_dual_tuple"] = bool(
        re.search(r"\btuple\s+of\s+length\s+2\b", text, re.IGNORECASE)
    )
    shapes = _array_shapes(text)
    result["is_data_array"] = any(
        len(shape) > 1 and not all(size.isdigit() for size in shape) for shape in shapes
    )
    result["is_fixed_array"] = bool(shapes) and all(
        size.isdigit() for shape in shapes for size in shape
    )
    text = _LENGTH.sub("", strip_shape_annotations(text))
    # Strip rst inline-code markup, e.g. "``'auto'``" -> "'auto'"
    text = _VALUE_RANGE.sub("", text.replace("``", ""))
    # "str, 'a' | 'b'" lists the possible strings, "str | 'auto'" doesn't.
    text = re.sub(r"^\s*str(?:ing)?\s*,\s*(?=[{\"'])", "", text)

    types = result["types"]
    options = result["options"]
    for token in split_top_level(text, r"\s*\|\s*|,?\s+or\s+|\s*,\s*"):
        token = token.strip().rstrip(".").strip()
        if ":`" not in token:
            token = token.strip("`").strip()
        # Get "type (default ***)" pattern
        match = re.match(r"(.+?)\s*\(default\s*([\w'\.]+)\)", token)
        if match:
            token = match.group(1)
            default = match.group(2)
            try:
                default = literal_eval(default)
            except (ValueError, SyntaxError):
                pass
            result["default"] = default
        token = token.removeprefix("or ").strip()
        if not token.strip("()[]") or token in _UNSUPPORTED_TYPES:
            continue
        if token == "None":
            result["none_select"] = True
            continue
        if re.search(r"\(or None\)", token):
            result["none_select"] = True
        values = _literal_options(token)
        if values is not None:
            for value in values:
                if value is None:
                    result["none_select"] = True
                elif isinstance(value, str):
                    options.append(value)
                else:
                    types.append(type(value).__name__)
            continue
        kind, element = _normalize_type(token)
        if kind and kind not in _UNSUPPORTED_TYPES:
            types.append(kind)
            if element:
                result["elements"].setdefault(kind, []).append(element)
            if kind == "array" and element in ("int", "float"):
                result["array_dtypes"][kind] = element
    result["options"] = list(dict.fromkeys(options))
    result["types"] = list(dict.fromkeys(types))
    if options:
        result["types"].append("combo")
    return result


def _array_shapes(text: str) -> list[list[str]]:
    """Return the dimensions of the array shapes in a type description."""
    shapes = []
    for match in re.finditer(r"shape[\s:=`]*([(\[].*)", text):
        shape = match.group(1)
        depth = 0
        for end, char in enumerate(shape):
            depth += (char in "([") - (char in ")]")
            if depth == 0:
                shape = shape[1:end]
                break
        shapes.append([d.strip() for d in re.split(r"[,\[\]]", shape) if d.strip()])
    return shapes
