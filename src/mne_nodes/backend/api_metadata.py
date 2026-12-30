"""Derive node metadata from documented Python API objects."""

import ast
import inspect
import io
import json
import keyword
import re
import textwrap
import tokenize
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import import_module
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

import docstring_parser

from mne_nodes.backend.data_types import ANY, CLASS_TYPES, NAMED_TYPES, list_type
from mne_nodes.backend.function_parser import DEFAULT_TYPE_GUIS as default_type_guis
from mne_nodes.backend.function_parser import TYPE_DEFAULTS as type_defaults
from mne_nodes.backend.function_parser import (
    parse_docstring_type,
    reconcile_default_type,
    split_top_level,
    strip_shape_annotations,
)
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.io_registry import io_port_names
from mne_nodes.gui.parameter import DualTupleGui
from mne_nodes.logger import logger

# Names of the generated pipeline script that outputs must not overwrite
RESERVED_NAMES = frozenset(
    {
        "Controller",
        "artifact_paths",
        "bids_root",
        "bp",
        "condition_base_path",
        "ct",
        "data_path",
        "deepcopy",
        "get_bids_path_from_fname",
        "group",
        "init_plotting",
        "item",
        "members",
        "mne_nodes",
        "project_root",
        "read_kwargs",
        "settings",
        "write_kwargs",
    }
)

_CONTAINERS = ("array", "dict", "list", "tuple")

_CONDITIONAL_RETURN = re.compile(
    r"only\s+(?:be\s+)?returned|returned\s+only|if\s+requested|^if\b.*\breturned\b",
    re.IGNORECASE | re.DOTALL,
)


def _returned_by_default(
    ret: docstring_parser.DocstringReturns, sig: inspect.Signature
) -> bool:
    """Whether a documented return value is returned with default parameters."""
    # e.g. colorer with return_colorer=False
    flag = sig.parameters.get(f"return_{ret.return_name}")
    if flag is not None and flag.default is False:
        return False
    description = ret.description or ""
    if not _CONDITIONAL_RETURN.search(description):
        return True
    # e.g. "Only returned if return_itc is True" with return_itc=True
    return any(
        sig.parameters[name].default is True
        for name in re.findall(r"\w+", description)
        if name in sig.parameters
    )


def _accepted_names(*names: str) -> list[str]:
    accepted = []
    for name in names:
        if name and name not in accepted:
            accepted.append(name)
    return accepted


def _extract_type_tokens(type_name: str | None) -> list[str]:
    """Split a docstring type string into raw class-name tokens.

    Only capitalized tokens (e.g. "Covariance", the X in "instance of X") are
    kept, since class names are commonly capitalized while primitive type
    keywords (int, str, array, ...) are not; this keeps the auto-derived
    aliases below from being polluted by generic type names. Tokens must also
    look like a single identifier, so junk like "None (default None)" (left
    over from stripping a "<type> (default ...)" annotation) is rejected
    instead of being kept as a bogus "class".
    """
    if not type_name:
        return []
    text = strip_shape_annotations(type_name)
    text = re.sub(r"(\w+)\s*of\s*length\s*\d+", r"\1", text)
    tokens = []
    for part in re.split(r"\s*\|\s*|\s+or\s+|,", text):
        part = part.strip().strip("`")
        match = re.match(r"instance of ([\w\.]+)", part)
        if match:
            part = match.group(1)
        else:
            part = part.split(" of ", 1)[-1].strip()
            default_match = re.match(r"^(\w+)\s*\(default", part)
            if default_match:
                part = default_match.group(1)
        part = part.rsplit(".", 1)[-1]
        if re.fullmatch(r"[A-Za-z_]\w*", part) and part[0].isupper() and part != "None":
            tokens.append(part)
    return tokens


def derive_class_aliases(objects: Iterable[tuple[str, object]]) -> dict[str, list[str]]:
    """Derive port aliases from selected classes and documented argument types."""
    aliases = defaultdict(set)
    for name, obj in objects:
        if inspect.isclass(obj):
            aliases.setdefault(name.lower(), set())
        elif not inspect.isfunction(obj):
            continue
        docstring = inspect.getdoc(obj)
        if not docstring:
            continue
        doc = docstring_parser.parse(docstring)
        for param in doc.params:
            if "param" not in param.args or not param.arg_name:
                continue
            for arg_name in param.arg_name.split(","):
                arg_name = arg_name.strip().lower()
                if not arg_name or not arg_name[0].isalpha():
                    continue
                for token in _extract_type_tokens(param.type_name):
                    key = token.lower()
                    if key and arg_name != key:
                        aliases[key].add(arg_name)
    return {key: sorted(names) for key, names in aliases.items()}


def class_data_types(cls: type) -> list[str]:
    """Return the data types of a class and its base classes, see ``data_types``."""
    types = []
    for base in cls.__mro__:
        name = base.__name__.lower()
        if name in CLASS_TYPES:
            types.append(CLASS_TYPES[name])
        elif not (
            name.startswith("_") or "mixin" in name or base.__module__ == "builtins"
        ):
            # Classes like SpectrumArray only create the data from an array.
            types.append(name.removesuffix("array") or name)
    return list(dict.fromkeys(types))


class ApiMetadataBuilder:
    """Build function metadata with configurable object and port aliases."""

    def __init__(
        self,
        *,
        class_alias: dict[str, list[str]] | None = None,
        io_read_entries: list[dict[str, Any]] | None = None,
        io_write_entries: list[dict[str, Any]] | None = None,
        hard_aliases: dict[str, list[str]] | None = None,
        always_input_names: set[str] | None = None,
        group_functions: set[str] | None = None,
        missing_types: dict[str, set[str]] | None = None,
        loose_types: dict[str, str] | None = None,
        documented_types: dict[str, str] | None = None,
        widget_names: set[str] | None = None,
        replaced_names: dict[str, str] | None = None,
        data_names: set[str] | None = None,
        value_names: set[str] | None = None,
    ) -> None:
        self.class_alias = class_alias if class_alias is not None else {}
        self.io_read_entries = io_read_entries if io_read_entries is not None else []
        self.io_write_entries = io_write_entries if io_write_entries is not None else []
        self.hard_aliases = hard_aliases if hard_aliases is not None else {}
        self.always_input_names = (
            always_input_names if always_input_names is not None else set()
        )
        self.group_functions = group_functions if group_functions is not None else set()
        self.missing_types = (
            missing_types if missing_types is not None else defaultdict(set)
        )
        # Classes documented for all classes with the same data type
        self.loose_types = loose_types if loose_types is not None else {}
        # Corrected type descriptions by argument or "function:argument"
        self.documented_types = documented_types if documented_types is not None else {}
        # Settings without an input, though outputs have the same name
        self.widget_names = widget_names if widget_names is not None else set()
        # Arrays and containers which are only connected, never entered, and
        # objects for which a value like a name or position can be entered
        self.data_names = data_names if data_names is not None else set()
        self.value_names = value_names if value_names is not None else set()
        # Legacy arguments that can't be passed together with their replacement
        self.replaced_names = replaced_names if replaced_names is not None else {}
        # The data types of classes, most specific first, see class_data_types
        self.class_types: dict[str, list[str]] = {}

    def _accepted_aliases(self, name):
        """Return class-derived and hardcoded aliases, keeping the port name first."""
        key = name.lower()
        return _accepted_names(
            key, *self.class_alias.get(key, []), *self.hard_aliases.get(key, [])
        )

    def _accepted_names_from_types(self, types):
        accepted = []
        for type_name in types:
            accepted_type = type_name.split(" of ", 1)[-1].strip()
            accepted_type = accepted_type.rsplit(".", 1)[-1]
            for name in self._accepted_aliases(accepted_type):
                if name not in accepted:
                    accepted.append(name)
        return accepted

    def _accepted_names_from_type_name(self, type_name):
        if not type_name:
            return []
        types = split_top_level(type_name, r"\s*\|\s*|\s+or\s+|,")
        return self._accepted_names_from_types([type.strip() for type in types])

    def _is_class_alias(self, name):
        """Whether name (case-insensitive) refers to a recognized class/alias."""
        key = name.lower()
        if key in self.class_alias:
            return True
        return any(key in aliases for aliases in self.class_alias.values())

    def _is_known_io_name(self, name):
        """Whether name matches a file_io read/write function's object alias."""
        key = name.lower()
        return any(
            key in entry["aliases"]
            for entry in self.io_read_entries + self.io_write_entries
        )

    def get_param_config(
        self,
        param: docstring_parser.DocstringParam,
        sig: inspect.Signature,
        obj_config: dict[str, Any],
    ) -> None:
        """Classify a parameter, honoring self.always_input_names before type heuristics."""
        # Skip parameters that don't have a valid name (e.g. *args, **kwargs)
        if not param.arg_name or not param.arg_name.isidentifier():
            return
        default = sig.parameters[param.arg_name].default
        optional = default is not inspect.Parameter.empty
        parsed = parse_docstring_type(param.type_name)
        # Only use the type description's default if the signature had none.
        if not optional:
            default = parsed["default"]
        group = obj_config["target"] == "group"
        port = self._input_config(param.arg_name, parsed, optional, group)
        types = self._widget_types(param.arg_name, parsed, port is not None)
        if port is not None:
            obj_config["inputs"][param.arg_name] = port
            types = self._entered_types(param.arg_name, port, types)
        elif param.type_name and optional and not types and parsed["none_select"]:
            # Documented as None only, e.g. "bw_method : None"
            types = ["int", "float", "str"]
        elif not types:
            if not param.type_name or not optional:
                obj_config["inputs"][param.arg_name] = {
                    "accepted_ports": _accepted_names(
                        param.arg_name,
                        *self.hard_aliases.get(param.arg_name.lower(), []),
                    ),
                    "optional": optional,
                }
            # Other values, e.g. a class, can't be set in mne-nodes.
            return
        if types:
            obj_config["parameters"][param.arg_name] = self._parameter_config(
                types, parsed, default, none_select=port is not None and not optional
            )

    def _entered_types(
        self, name: str, port: dict[str, Any], types: list[str]
    ) -> list[str]:
        """Return the types of values to enter for an argument that is an input.

        Data like a BEM solution is always connected, also if the function
        accepts its file. Only settings can be entered instead, e.g. "auto".
        """
        if name in self.data_names:
            return []
        if name in self.value_names or set(port.get("types", [])) <= {"array"}:
            return types
        return [t for t in types if t not in {"path", "str", *_CONTAINERS}]

    def _class_type(self, class_name: str) -> str:
        """Return the data type of a class documented for an argument."""
        name = class_name.lower()
        loose = self.loose_types.get(name)
        return loose or self.class_types.get(name, [CLASS_TYPES.get(name, name)])[0]

    def _named_types(self, name: str, parsed: dict[str, Any]) -> list[str]:
        """Return the types of data documented as a plain container, by its name.

        E.g. ``events`` are documented as array and a forward solution as dict.
        """
        name = name.lower()
        types = parsed["types"]
        if "str" in types or any(t not in default_type_guis for t in types):
            return []
        if name.endswith("events") and "array" in types:
            return ["events"]
        plain = [t for t in types if t in _CONTAINERS and t != "array"]
        # MNE-Python documents some of its classes as "list of dict".
        elements = [e for t in plain for e in parsed["elements"].get(t, [])]
        if not plain or any(element != "dict" for element in elements):
            return []
        if name in NAMED_TYPES:
            return list(NAMED_TYPES[name])
        if name in self.hard_aliases:
            return [name, *self.hard_aliases[name]]
        return [name] if name in self.class_types else []

    def _input_config(
        self, name: str, parsed: dict[str, Any], optional: bool, group: bool
    ) -> dict[str, Any] | None:
        """Return the port of an argument taking data of other nodes, if any."""
        types = parsed["types"]
        single = [t for t in types if t not in default_type_guis]
        contained = [
            element
            for elements in parsed["elements"].values()
            for element in elements
            if element not in default_type_guis and re.fullmatch(r"\w+", element)
        ]
        arrays = "array" in parsed["elements"].get("list", [])
        named = self._named_types(name, parsed)
        always = name in self.always_input_names and types != ["int"]
        data_types = [self._class_type(t) for t in single]
        if {"list", "tuple"} & {*types} and not parsed["elements"]:
            # E.g. "instance of Label | list"
            data_types += [list_type(data_type) for data_type in data_types]
        data_types += [
            data_type
            for t in contained
            for data_type in (self._class_type(t), list_type(self._class_type(t)))
        ]
        if always:
            data_types.append(name.lower())
        data_types += named
        as_list = bool(contained) and not single and "list" in types
        if arrays and parsed["is_data_array"] and types == ["list"]:
            as_list = True
            data_types.append("array")
        if "array" in types and "events" not in named and name not in self.widget_names:
            typed = any(t not in _CONTAINERS for t in types if t in default_type_guis)
            computed = not (optional or typed or parsed["is_fixed_array"])
            if parsed["is_data_array"] or computed:
                data_types.append("array")
        anything = "object" in types
        if not data_types and not anything:
            return None
        for t in {*single, *contained}:
            if t.lower() not in self.class_types:
                self.missing_types.setdefault(t, set()).add(name)
        config = {
            "accepted_ports": _accepted_names(
                name,
                *self.hard_aliases.get(name.lower(), []),
                *self._accepted_names_from_types([*single, *contained]),
            ),
            "optional": optional,
            "types": [ANY] if anything else list(dict.fromkeys(data_types)),
        }
        if as_list:
            # Connected data is passed as list, e.g. several evoked
            config.update({"list": True, "all_routes": True})
            # Groups get the data of several recordings anyway.
            config["all_conditions"] = not group
        return config

    def several_input(
        self, name: str, type_name: str | None, target: str
    ) -> dict[str, Any]:
        """Return the input for the data of an argument like ``*args``."""
        parsed = parse_docstring_type(type_name)
        classes = [t for t in parsed["types"] if t not in default_type_guis]
        types = [self._class_type(t) for t in classes]
        arrays = [*parsed["types"], *parsed["elements"].get("list", [])]
        if "array" in arrays and not types:
            types = ["array"]
        return {
            "accepted_ports": [name],
            "optional": False,
            "types": types or [ANY],
            "list": True,
            "all_routes": True,
            "all_conditions": target != "group",
        }

    def _widget_types(self, name: str, parsed: dict[str, Any], port: bool) -> list[str]:
        """Return the types of an argument that can be entered in a widget."""
        types = [t for t in parsed["types"] if t in default_type_guis and t != "object"]
        if not port:
            return types
        if name in self.always_input_names:
            return []
        classes = any(t not in default_type_guis for t in parsed["types"])

        def is_data(kind):
            elements = parsed["elements"].get(kind, [])
            if any(element not in default_type_guis for element in elements):
                return True
            if elements == ["array"] and parsed["is_data_array"]:
                return True
            if kind == "array":
                return parsed["is_data_array"] or name.lower().endswith("events")
            # E.g. the dict of a "dict | instance of Transform"
            plain = kind in ("list", "dict", "tuple", "DataFrame") and (
                not elements or elements == ["dict"]
            )
            return plain and (classes or bool(self._named_types(name, parsed)))

        return [t for t in types if not is_data(t)]

    def _parameter_config(
        self,
        types: list[str],
        parsed: dict[str, Any],
        default: Any,
        none_select: bool = False,
    ) -> dict[str, Any]:
        """Return the metadata of the widget of a parameter."""
        options = parsed["options"]
        none_select = none_select or parsed["none_select"] or default is None
        # get rid of empty default
        if default is inspect.Parameter.empty:
            default = None if none_select else type_defaults.get(types[0], None)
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
        type_kwargs = {suggestions: kwargs} if kwargs else {}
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
                gui_class = DualTupleGui
            config = {"gui": gui_class.__name__, **type_kwargs.get(types[0], {})}
        config.update({"default": default, "none_select": none_select})
        return config

    def _class_output(self, name: str) -> dict[str, Any]:
        """Return the output of a class, which is an instance of it."""
        return {
            "accepted_ports": self._accepted_aliases(name),
            "types": self.class_types.get(name, [name]),
        }

    def _own_type(self, class_name: str) -> dict[str, Any]:
        """Return the types of an output of a method with the data of its instance."""
        name = class_name.lower()
        config: dict[str, Any] = {"types": self.class_types.get(name, [name])}
        own = config["types"][0]
        if any(own in types[1:] for types in self.class_types.values()):
            # The method is also used by subclasses, e.g. of a base class.
            config["same_as"] = name
        return config

    def _output_config(
        self, name: str, class_name: str | None, inputs: dict[str, Any], type_name: str
    ) -> dict[str, Any]:
        """Return the port of a documented return value."""
        config: dict[str, Any] = {
            "accepted_ports": _accepted_names(
                name,
                *self._accepted_aliases(name),
                *self._accepted_names_from_type_name(type_name),
            )
        }
        if re.match(r"same (?:type )?as (?:the )?input", type_name):
            # The input of a method is not its instance, e.g. an ICA.
            typed = [i for i, port in inputs.items() if port.get("types")]
            source = typed[1 if class_name and len(typed) > 1 else 0] if typed else None
            if source is not None:
                config["types"] = list(inputs[source]["types"])
                config["same_as"] = source
            return config
        parsed = parse_docstring_type(type_name)
        classes = [t for t in parsed["types"] if t not in default_type_guis]
        types = []
        for token in classes:
            key = token.lower()
            if key in self.loose_types and len(classes) == 1:
                loose = self.loose_types[key]
                types.append(loose)
                types += [n for n, kinds in self.class_types.items() if loose in kinds]
            types += self.class_types.get(key, [CLASS_TYPES.get(key, key)])
        for elements in parsed["elements"].values():
            types += [
                list_type(self._class_type(element))
                for element in elements
                if element not in default_type_guis and re.fullmatch(r"\w+", element)
            ]
        plain = [t for t in parsed["types"] if t in default_type_guis]
        if plain and not types:
            named = self._named_types(name, parsed)
            # E.g. only a list for "evokeds", which can't be used as an evoked
            lists = {list_type(data_type) for data_type in named}
            named = [t for t in named if t in lists] or named
            types += named or [name.lower()]
            if "array" in plain and named != ["events"]:
                types.append("array")
        elif "array" in plain:
            types.append("array")
        if not types:
            return config
        config["types"] = list(dict.fromkeys(types))
        # E.g. raw, epochs or evoked for an argument taking any of them
        kinds = {self._class_type(token) for token in classes}
        if len(kinds) > 1:
            for source, port in inputs.items():
                if kinds <= {*port.get("types", [])}:
                    config["same_as"] = source
                    break
        return config

    def build_object_config(
        self,
        obj: Any,
        *,
        module_name: str,
        category: str,
        sub_category: str | None,
        class_name: str | None = None,
        allow_undocumented: bool = False,
    ) -> tuple[docstring_parser.Docstring, dict[str, Any]] | None:
        """Build metadata from an object's documented parameters and returns."""
        docstring = inspect.getdoc(obj)
        if not docstring and not allow_undocumented:
            return None
        doc = docstring_parser.parse(docstring or "")
        obj_config = {
            "inputs": {},
            "parameters": {},
            "outputs": {},
            "target": (
                "group"
                if f"{module_name}.{obj.__name__}" in self.group_functions
                else "file"
            ),
            "category": category,
            "sub_category": sub_category,
            "module_name": module_name,
            "class_name": class_name,
        }
        try:
            sig = inspect.signature(obj)
        except ValueError:
            print(f"Could not get signature for {module_name}. Skipping.")
            return None
        parameters = [param for param in doc.params if "param" in param.args]
        # add lower class-name as input if class_name is not None
        if class_name is not None:
            lower_name = class_name.lower()
            input_config = {
                "accepted_ports": _accepted_names(
                    lower_name, *self._accepted_aliases(lower_name)
                ),
                "optional": False,
                "types": self.class_types.get(lower_name, [lower_name])[:1],
            }
            obj_config["inputs"][lower_name] = input_config
            # change sub-category
            obj_config["sub_category"] = (
                f"{sub_category}.{lower_name}" if sub_category else lower_name
            )
        for param in parameters:
            # If multiple parameters are described in one line, split them.
            if not param.arg_name:
                continue
            for name in [name.strip() for name in param.arg_name.split(",")]:
                if (
                    name not in sig.parameters
                    or self.replaced_names.get(name) in sig.parameters
                ):
                    continue
                param_copy = docstring_parser.DocstringParam(
                    args=param.args,
                    is_optional=param.is_optional,
                    default=param.default,
                    arg_name=name,
                    type_name=self.documented_types.get(
                        f"{obj.__qualname__}:{name}",
                        self.documented_types.get(name, param.type_name),
                    ),
                    description=param.description,
                )
                self.get_param_config(param_copy, sig, obj_config)

        if inspect.isclass(obj):
            output_key = obj.__name__.lower()
            obj_config["outputs"][output_key] = self._class_output(output_key)
        else:
            # Values returned only on request at the end, e.g. with
            # return_residual=True, would not match the outputs of a call with
            # default parameters. Values before others are returned anyway,
            # e.g. as None.
            returns = list(doc.many_returns)
            while len(returns) > 1 and not _returned_by_default(returns[-1], sig):
                returns.pop()
            for ret in returns:
                # Set output name to class name if it is an instance of the class for methods
                if ret.return_name is None:
                    continue
                output_name = ret.return_name
                type_name = self.documented_types.get(
                    f"{obj.__qualname__}:{output_name}", ret.type_name or ""
                )
                # A method can document its instance only as "MNE-object".
                own = class_name is not None and type_name == "MNE-object"
                if class_name is not None and any(
                    x in ret.return_name.lower() for x in ["inst", "instance", "self"]
                ):
                    output_name = class_name.lower()
                    own = True
                config = self._output_config(
                    output_name, class_name, obj_config["inputs"], type_name
                )
                if own:
                    config.pop("same_as", None)
                    config.update(self._own_type(class_name))
                obj_config["outputs"][output_name] = config
        return doc, obj_config


@dataclass(frozen=True)
class ApiPlaceholder:
    """An explicitly selected API object and optional output names.

    ``object_name`` is a function, a class, ``Class.method``, ``*`` for all public
    functions of the module or ``Class.*`` for all public methods of a class.
    ``category`` is set by a preceding ``# mne-nodes-category:`` directive, and
    ``api_url``, the address of the documentation, by ``# mne-nodes-api-url:``.
    """

    module: str
    object_name: str
    outputs: tuple[str, ...] | None = None
    line: int = 0
    category: str | None = None
    api_url: str | None = None

    @property
    def name(self) -> str:
        """Return the configuration key, or the reference of a wildcard."""
        return self.reference if self.is_wildcard else self.object_name

    @property
    def reference(self) -> str:
        """Return the placeholder as ``module:object``."""
        return f"{self.module}:{self.object_name}"

    @property
    def is_wildcard(self) -> bool:
        """Whether the placeholder selects all public functions or methods."""
        return self.object_name.endswith("*")


def parse_api_placeholders(code: str) -> list[ApiPlaceholder]:
    """Find ``# mne-nodes: module:object`` directives at the start of lines.

    A ``# mne-nodes-category: name`` directive sets the node category of the
    placeholders following it, and ``# mne-nodes-api-url: address`` the address of
    their documentation.
    """
    placeholders = []
    seen = set()
    category = None
    api_url = None
    pattern = re.compile(
        r"mne-nodes:\s*([\w.]+):(\*|[\w.]+(?:\.\*)?)"
        r"(?:\s*->\s*([\w,\s]+))?\s*$"
    )
    for token in tokenize.generate_tokens(io.StringIO(code).readline):
        if token.type != tokenize.COMMENT:
            continue
        comment = token.string[1:].strip()
        if comment.startswith("mne-nodes-category:"):
            category = comment.removeprefix("mne-nodes-category:").strip()
            if not re.fullmatch(r"\w+", category) or token.start[1]:
                raise ValueError(f"Invalid category on line {token.start[0]}.")
            continue
        if comment.startswith("mne-nodes-api-url:"):
            api_url = comment.removeprefix("mne-nodes-api-url:").strip()
            if not re.fullmatch(r"https?://\S+", api_url) or token.start[1]:
                raise ValueError(f"Invalid API address on line {token.start[0]}.")
            continue
        if not comment.startswith("mne-nodes:"):
            continue
        match = pattern.fullmatch(comment)
        # Placeholders inside functions or classes would be edited in two tabs
        if not match or token.start[1]:
            raise ValueError(f"Invalid API placeholder on line {token.start[0]}.")
        module, object_name, output_text = match.groups()
        names = object_name.split(".")
        parts = [*module.split("."), *(names[:-1] if names[-1] == "*" else names)]
        if any(not p.isidentifier() or keyword.iskeyword(p) for p in parts):
            raise ValueError(f"Invalid API placeholder on line {token.start[0]}.")
        if len(object_name.split(".")) > 2:
            raise ValueError("Select *, a function, a class, Class.method or Class.*.")
        outputs = None
        if output_text is not None:
            if object_name.endswith("*"):
                raise ValueError(
                    f"Output names cannot be set for all functions on line "
                    f"{token.start[0]}; list a function separately to set them."
                )
            outputs = tuple(name.strip() for name in output_text.split(","))
            if any(
                not n.isidentifier() or keyword.iskeyword(n) for n in outputs
            ) or len(set(outputs)) != len(outputs):
                raise ValueError(f"Invalid output names on line {token.start[0]}.")
        placeholder = ApiPlaceholder(
            module, object_name, outputs, token.start[0], category, api_url
        )
        if placeholder.name in seen:
            raise ValueError(f"Duplicate API placeholder: {placeholder.name}.")
        seen.add(placeholder.name)
        placeholders.append(placeholder)
    return placeholders


def _resolve_api_object(module: Any, object_name: str) -> tuple[Any, str | None]:
    """Return a supported function, class or method and its class name."""
    parts = object_name.split(".")
    owner = getattr(module, parts[0])
    class_name = None
    if len(parts) == 2:
        if not inspect.isclass(owner):
            raise ValueError(f"{parts[0]} is not a class.")
        descriptor = inspect.getattr_static(owner, parts[1])
        if isinstance(descriptor, (staticmethod, classmethod)):
            raise ValueError("Static and class methods require a wrapper function.")
        obj = getattr(owner, parts[1])
        class_name = parts[0]
    else:
        obj = owner
    if (
        not (inspect.isfunction(obj) or inspect.isbuiltin(obj) or inspect.isclass(obj))
        or inspect.iscoroutinefunction(obj)
        or inspect.isgeneratorfunction(obj)
        or inspect.isasyncgenfunction(obj)
    ):
        raise ValueError(
            f"{object_name} is not a supported synchronous function "
            "or class; use a wrapper function."
        )
    return obj, class_name


def _belongs_to(obj: Any, package: str) -> bool:
    module_name = getattr(obj, "__module__", None) or ""
    return module_name == package or module_name.startswith(f"{package}.")


def _wildcard_members(module: Any, object_name: str) -> list[str]:
    """Return the names of the public functions or methods a wildcard selects.

    Without ``__all__``, functions imported into the module from other packages
    are left out. Methods are taken from the class and its base classes of the
    same package.
    """
    if object_name == "*":
        package = module.__name__.split(".")[0]
        names = getattr(module, "__all__", None)
        members = []
        for name in names if names is not None else dir(module):
            obj = getattr(module, name, None)
            if (
                not name.startswith("_")
                and (inspect.isfunction(obj) or inspect.isbuiltin(obj))
                and (names is not None or _belongs_to(obj, package))
            ):
                members.append(name)
        return members
    class_name = object_name.removesuffix(".*")
    cls = getattr(module, class_name)
    if not inspect.isclass(cls):
        raise ValueError(f"{class_name} is not a class.")
    package = cls.__module__.split(".")[0]
    methods = {}
    for owner in cls.__mro__:
        if owner is object or not _belongs_to(owner, package):
            continue
        for name, attribute in vars(owner).items():
            if not name.startswith("_") and name not in methods:
                methods[name] = attribute
    selected = []
    for name, attribute in methods.items():
        # Descriptors like mne's lazy docstrings of plot methods return a
        # function, scikit-learn's set_*_request methods one of scikit-learn
        function = getattr(cls, name, None)
        if isinstance(attribute, (staticmethod, classmethod)) or (
            inspect.isfunction(function) and _belongs_to(function, package)
        ):
            selected.append(f"{class_name}.{name}")
    return selected


def _annotation_type_name(annotation: Any) -> str | None:
    if annotation is inspect.Parameter.empty:
        return None
    if annotation is None or annotation is type(None):
        return "None"
    origin = get_origin(annotation)
    if origin in (Union, UnionType):
        names = [_annotation_type_name(arg) for arg in get_args(annotation)]
        return " | ".join(name for name in names if name) or None
    if origin is Literal:
        values = get_args(annotation)
        if all(isinstance(value, str) for value in values):
            return " | ".join(repr(value) for value in values)
        return None
    if origin in (list, tuple, dict):
        return origin.__name__
    if isinstance(annotation, type):
        return annotation.__name__
    return annotation if isinstance(annotation, str) else None


def _is_data_port(builder: ApiMetadataBuilder, param: inspect.Parameter) -> bool:
    """Whether an argument's name refers to a registered data type or class."""
    name = param.name.lower()
    return (
        name in io_port_names()
        or name in builder.always_input_names
        or name in builder.hard_aliases
        or builder._is_class_alias(name)
        or builder._is_known_io_name(name)
    )


def _always_called(function: Any) -> list[str]:
    """Return the names of functions that a function calls whatever its arguments.

    Branches are left out, except those for arguments that are None by default.
    """
    try:
        source = textwrap.dedent(inspect.getsource(function))
        statements = list(ast.parse(source).body[0].body)
    except (OSError, SyntaxError, AttributeError):
        return []
    defaults = {
        name
        for name, param in inspect.signature(function).parameters.items()
        if param.default is None
    }
    names = []
    while statements:
        statement = statements.pop(0)
        if isinstance(statement, ast.If):
            match statement.test:
                case ast.Compare(
                    left=ast.Name(id=name),
                    ops=[ast.Is()],
                    comparators=[ast.Constant(value=None)],
                ) if name in defaults:
                    statements[:0] = statement.body
            continue
        value = getattr(statement, "value", None)
        while isinstance(value, ast.Subscript | ast.Attribute):
            value = value.value
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            names.append(value.func.id)
    return names


def needs_freesurfer(function: Any, _checked: set | None = None) -> bool:
    """Whether a function of MNE-Python only works in a FreeSurfer environment.

    Such functions check for it at their start, directly or in a helper function.
    """
    checked = set() if _checked is None else _checked
    function = inspect.unwrap(function)
    if not inspect.isfunction(function) or function in checked:
        return False
    checked.add(function)
    if function.__module__.split(".")[0] != "mne":
        return False
    return function.__name__ == "_check_freesurfer_home" or any(
        needs_freesurfer(function.__globals__.get(name), checked)
        for name in _always_called(function)
    )


def _renamed(port: dict[str, Any], name: str, new_name: str) -> dict[str, Any]:
    """Return an output with another name, also as data type named after it."""
    port = {**port, "accepted_ports": [new_name]}
    if "types" in port:
        port["types"] = [new_name if t == name.lower() else t for t in port["types"]]
    return port


def _build_api_config(
    builder: ApiMetadataBuilder,
    module_name: str,
    name: str,
    obj: Any,
    class_name: str | None,
    outputs: tuple[str, ...] | None,
    category: str,
    node_category: str,
) -> dict[str, Any]:
    """Derive the node metadata of one API object or raise if unsupported.

    ``category`` is the plugin's category, whose namespace outputs must not
    shadow, ``node_category`` the category shown for the node.
    """
    signature = inspect.signature(obj)
    parameters = list(signature.parameters.values())
    if class_name:
        receiver = class_name.lower()
        if keyword.iskeyword(receiver):
            raise ValueError(
                f"{class_name} cannot be used as an instance input name; "
                "use a wrapper function."
            )
        if any(param.name == receiver for param in parameters[1:]):
            raise ValueError(
                f"{name} has an argument named {receiver!r}, "
                "which conflicts with its instance input; use a wrapper function."
            )
    try:
        hints = get_type_hints(obj.__init__ if inspect.isclass(obj) else obj)
    except (NameError, TypeError, AttributeError) as error:
        logger.debug(f"Could not resolve annotations for {name}: {error}")
        hints = {}
    for index, param in enumerate(parameters):
        if class_name and index == 0:
            continue
        if param.kind == inspect.Parameter.POSITIONAL_ONLY:
            raise ValueError(
                f"{name} has positional-only arguments; use a wrapper function."
            )
    result = builder.build_object_config(
        obj,
        module_name=module_name,
        category=node_category,
        # Submodules group nodes, e.g. mne.preprocessing.nirs in "nirs"
        sub_category=None
        if "." not in module_name or module_name.endswith(f".{node_category}")
        else module_name.rsplit(".", 1)[-1],
        class_name=class_name,
        allow_undocumented=True,
    )
    if result is None:
        raise ValueError(f"Cannot inspect {name}.")
    doc, config = result
    # The receiver is the synthetic instance input, which may share its name
    if class_name and parameters and parameters[0].name != class_name.lower():
        config["inputs"].pop(parameters[0].name, None)
        config["parameters"].pop(parameters[0].name, None)
    if inspect.isclass(obj):
        output_name = name.lower()
        config["outputs"] = {output_name: builder._class_output(output_name)}
    documented = {
        arg.strip(): item.type_name
        for item in doc.params
        if "param" in item.args and item.arg_name
        for arg in item.arg_name.split(",")
    }
    for index, param in enumerate(parameters):
        if class_name and index == 0:
            continue
        if param.kind is param.VAR_KEYWORD:
            # Entered as a dict, see ``call_arguments``
            config["parameters"][param.name] = {"gui": "DictGui", "default": {}}
            continue
        if param.kind is param.VAR_POSITIONAL:
            config["inputs"][param.name] = builder.several_input(
                param.name, documented.get(f"*{param.name}"), config["target"]
            )
            continue
        if not documented.get(param.name):
            config["inputs"].pop(param.name, None)
            config["parameters"].pop(param.name, None)
            type_name = _annotation_type_name(hints.get(param.name, param.annotation))
            optional = param.default is not inspect.Parameter.empty
            if not type_name and optional and param.default is not None:
                type_name = type(param.default).__name__
            elif not type_name and optional and not _is_data_port(builder, param):
                # Only names of registered data types become optional inputs
                type_name = "int | float | str | bool | None"
            type_name = builder.documented_types.get(param.name, type_name)
            doc_param = docstring_parser.DocstringParam(
                args=["param"],
                arg_name=param.name,
                type_name=type_name,
                is_optional=param.default is not inspect.Parameter.empty,
                default=None,
                description=None,
            )
            builder.get_param_config(doc_param, signature, config)
    if outputs is not None:
        # The placeholder selects or renames them, the documentation tells their type.
        documented_outputs = config["outputs"]
        if len(documented_outputs) == len(outputs):
            documented_outputs = {
                output: documented_outputs.get(output) or _renamed(port, name, output)
                for output, (name, port) in zip(
                    outputs, documented_outputs.items(), strict=True
                )
            }
        config["outputs"] = {
            output: documented_outputs.get(output, {"accepted_ports": [output]})
            for output in outputs
        }
    if class_name is None and needs_freesurfer(obj):
        config["uses_freesurfer"] = True
        if config["parameters"].pop("subject", None) is not None:
            config["inputs"]["subject"] = {
                "accepted_ports": ["subject"],
                "optional": False,
            }
        if outputs is None and not config["outputs"] and "subject" in config["inputs"]:
            # It writes files of the subject, which following nodes need.
            config["outputs"] = {"subject": {"accepted_ports": ["subject"]}}
    for output in config["outputs"]:
        if (
            not output.isidentifier()
            or keyword.iskeyword(output)
            or output.startswith("_")
            or output in {*RESERVED_NAMES, category}
        ):
            raise ValueError(
                f"Invalid documented output {output!r} in {name}; "
                "specify output names in the placeholder."
            )
    for param_name, param_config in config["parameters"].items():
        default = signature.parameters[param_name].default
        if default is not inspect.Parameter.empty:
            try:
                json.dumps({"default": default}, cls=TypedJSONEncoder)
            except (TypeError, ValueError) as error:
                raise ValueError(
                    f"Unsupported default for {name}."
                    f"{param_name}; use a wrapper function."
                ) from error
        if "types" in param_config:
            supported = {
                "int",
                "float",
                "bool",
                "str",
                "list",
                "dict",
                "tuple",
                "combo",
                "checklist",
                "slider",
                "array",
                "path",
                "slice",
                "dataframe",
                "datetime",
                "color",
                "colormap",
                "callable",
            }
            type_aliases = {
                "DataFrame": "dataframe",
                "function": "callable",
                "ndarray": "array",
                "PosixPath": "path",
                "WindowsPath": "path",
            }
            param_config["types"] = list(
                dict.fromkeys(
                    type_aliases.get(type_name, type_name)
                    for type_name in param_config["types"]
                )
            )
            if any(type_name not in supported for type_name in param_config["types"]):
                raise ValueError(
                    f"Unsupported parameter types for {name}."
                    f"{param_name}; use a wrapper function."
                )
        try:
            json.dumps(param_config, cls=TypedJSONEncoder)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"Unsupported default for {name}.{param_name}; use a wrapper function."
            ) from error
    config["api_reference"] = f"{module_name}:{name}"
    config["api_optional_arguments"] = [
        param.name
        for param in parameters
        if param.default is not inspect.Parameter.empty
    ]
    return config


def _match_ports(
    configs: dict[str, dict[str, Any]], widget_names: set[str], data_names: set[str]
) -> None:
    """Match the inputs of the selected functions with their outputs in place.

    Containers with the name of an output, e.g. a dict ``chpi_locs``, get an
    input in addition to their widget, or instead of it for ``data_names``, except
    ``widget_names``. Optional inputs
    for objects that no node provides, e.g. Matplotlib axes, are removed.
    """
    provided = {kind for kinds in NAMED_TYPES.values() for kind in kinds}
    provided.add(ANY)
    containers = {}
    for config in configs.values():
        for name, port in config["outputs"].items():
            types = port.get("types", [])
            provided.update(types)
            if name.lower() in types:
                containers.setdefault(name, []).extend(types)
    for config in configs.values():
        for name, param in list(config["parameters"].items()):
            guis = {t: default_type_guis[t].__name__ for t in _CONTAINERS}
            kinds = param.get("types") or [t for t in guis if guis[t] == param["gui"]]
            if (
                name in containers
                and name not in {*config["inputs"], *widget_names, *NAMED_TYPES}
                and kinds
                and all(kind in _CONTAINERS for kind in kinds)
            ):
                optional = name in config["api_optional_arguments"]
                config["inputs"][name] = {
                    "accepted_ports": [name],
                    "optional": optional,
                    "types": list(dict.fromkeys([name.lower(), *containers[name]])),
                }
                if name in data_names:
                    config["parameters"].pop(name)
                elif not optional:
                    param.update({"default": None, "none_select": True})
        for name, port in list(config["inputs"].items()):
            types = port.get("types")
            if types and port["optional"] and provided.isdisjoint(types):
                config["inputs"].pop(name)


def generate_api_configs(
    placeholders: list[ApiPlaceholder],
    category: str,
    worker_signals: Any = None,
    *,
    reserved: Iterable[str] = (),
    builder: ApiMetadataBuilder | None = None,
    skip_unsupported: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Import explicitly selected API objects and derive their node metadata.

    Wildcards select all public functions of a module or methods of a class.
    Names selected explicitly or listed in ``reserved`` (defined by the script)
    take precedence over them. Unsupported objects selected by a wildcard are
    skipped, explicitly selected ones too with ``skip_unsupported``, otherwise
    they raise. ``builder`` can add aliases and rules of a package; aliases
    derived from the selected objects are added to it. Nodes are put in the
    placeholder's category, else in ``category``.

    Returns the configurations by function name and the reasons why selected
    functions were skipped.

    Importing modules executes package code. Call only after user consent.
    """
    explicit = {entry.name for entry in placeholders if not entry.is_wildcard}
    reserved = set(reserved)
    selected = {}
    skipped = {}
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(placeholders))
    for index, placeholder in enumerate(placeholders):
        if worker_signals is not None:
            worker_signals.pgbar_text.emit(f"Importing {placeholder.module}")
        module = import_module(placeholder.module)
        if not placeholder.is_wildcard:
            try:
                obj, class_name = _resolve_api_object(module, placeholder.object_name)
            except (AttributeError, ValueError) as error:
                if not skip_unsupported:
                    raise
                skipped[placeholder.reference] = str(error)
            else:
                selected[placeholder.name] = (placeholder, obj, class_name)
        else:
            for name in _wildcard_members(module, placeholder.object_name):
                reference = f"{placeholder.module}:{name}"
                if name in explicit:
                    continue
                if name.split(".")[0] in reserved:
                    skipped[reference] = "The script defines this name."
                    continue
                try:
                    obj, class_name = _resolve_api_object(module, name)
                except ValueError as error:
                    skipped[reference] = str(error)
                    continue
                if name not in selected:
                    selected[name] = (placeholder, obj, class_name)
                elif selected[name][1] is not obj:
                    other = selected[name][0].module
                    skipped[reference] = f"{other}:{name} has the same name."
        if worker_signals is not None:
            worker_signals.pgbar_n.emit(index + 1)

    if builder is None:
        builder = ApiMetadataBuilder()
    # Aliases come from how functions and constructors name their arguments,
    # method documentation names them too loosely (e.g. "info" for an Evoked).
    derived = derive_class_aliases(
        (name, obj) for name, (_, obj, _) in selected.items() if "." not in name
    )
    for key, names in derived.items():
        builder.class_alias[key] = sorted({*builder.class_alias.get(key, []), *names})
    classes = [obj for _, obj, _ in selected.values() if inspect.isclass(obj)]
    for name in dict.fromkeys(placeholder.module for placeholder in placeholders):
        package = name.split(".")[0]
        classes += [
            obj
            for obj in vars(import_module(name)).values()
            if inspect.isclass(obj) and _belongs_to(obj, package)
        ]
    builder.class_types = {
        cls.__name__.lower(): class_data_types(cls) for cls in classes
    }
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(len(placeholders) + len(selected))
    configs = {}
    for index, (name, (placeholder, obj, class_name)) in enumerate(selected.items()):
        if worker_signals is not None:
            worker_signals.pgbar_text.emit(f"Analyzing {name}")
            worker_signals.pgbar_n.emit(len(placeholders) + index)
        try:
            config = _build_api_config(
                builder,
                placeholder.module,
                name,
                obj,
                class_name,
                placeholder.outputs,
                category,
                placeholder.category or category,
            )
        except (TypeError, ValueError) as error:
            if not placeholder.is_wildcard and not skip_unsupported:
                raise
            skipped[f"{placeholder.module}:{name}"] = str(error)
            continue
        if placeholder.api_url:
            config["api_url"] = placeholder.api_url
        if placeholder.is_wildcard:
            config["api_placeholder"] = placeholder.reference
        configs[name] = config
    _match_ports(configs, builder.widget_names, builder.data_names)
    for placeholder in placeholders:
        if placeholder.is_wildcard and not any(
            config.get("api_placeholder") == placeholder.reference
            for config in configs.values()
        ):
            raise ValueError(f"{placeholder.reference} selects no supported functions.")
    for reference, reason in skipped.items():
        logger.info(f"Skipped {reference}: {reason}")
    return configs, skipped
