"""Derive node metadata from documented Python API objects."""

import inspect
import io
import json
import keyword
import re
import tokenize
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import import_module
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

import docstring_parser

from mne_nodes.backend.function_parser import DEFAULT_TYPE_GUIS as default_type_guis
from mne_nodes.backend.function_parser import TYPE_DEFAULTS as type_defaults
from mne_nodes.backend.function_parser import (
    parse_docstring_type,
    reconcile_default_type,
    strip_shape_annotations,
)
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.gui.parameter import DualTupleGui
from mne_nodes.logger import logger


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
        types = re.split(r"\s*\|\s*|\s+or\s+|,", type_name)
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
        # Get default from inspection signature
        default = sig.parameters[param.arg_name].default
        optional = default is not inspect.Parameter.empty
        parsed = parse_docstring_type(param.type_name)
        types = parsed["types"]
        options = parsed["options"]
        array_dtypes = parsed["array_dtypes"]
        is_dual_tuple = parsed["is_dual_tuple"]
        # Only use the type description's default if the signature had none.
        if (
            default is inspect.Parameter.empty
            and parsed["default"] is not inspect.Parameter.empty
        ):
            default = parsed["default"]
        none_select = parsed["none_select"] or default is None
        # Non-primitive types (object references) are treated as node inputs.
        non_primitive = [t for t in types if t not in default_type_guis]
        # A name matching a known class/io/hard alias only forces a param into being an
        # input when its type isn't already a clean, GUI-backed primitive (e.g.
        # "DataFrame") or is a container commonly used for pipeline data (e.g.
        # array-typed "events"); this avoids sweeping in unrelated params that
        # merely share a name with an alias (e.g. Epochs' "proj" bool vs.
        # Projection's "proj"/"projs", or "metadata" vs. the DataFrame class).
        container_types = ("array", "dict", "list", "tuple")
        force_input = param.arg_name in self.always_input_names
        if not force_input and (
            not types or non_primitive or any(t in container_types for t in types)
        ):
            force_input = (
                self._is_class_alias(param.arg_name)
                or self._is_known_io_name(param.arg_name)
                or param.arg_name.lower() in self.hard_aliases
            )
        if force_input or len(types) == 0 or len(non_primitive) > 0:
            # Report only genuinely unrecognized types, not known object classes.
            for t in non_primitive:
                if not self._is_class_alias(t):
                    self.missing_types.setdefault(t, set()).add(param.arg_name)
            input_config = {
                "accepted_ports": _accepted_names(
                    param.arg_name,
                    *self.hard_aliases.get(param.arg_name.lower(), []),
                    *self._accepted_names_from_types(types),
                ),
                "optional": optional,
            }
            obj_config["inputs"][param.arg_name] = input_config
            return
        # get rid of empty default
        if default is inspect.Parameter.empty:
            default = type_defaults.get(types[0], None)
            none_select = default is None or none_select
        default, types = reconcile_default_type(default, types)
        # If types is "str" and "combo", then remove "str" and keep "combo"
        if len(types) == 2 and "str" in types and "combo" in types:
            types.remove("str")
        # Regular parameters with known types
        param_config = {}
        if len(types) > 1:
            param_config.update({"types": types, "gui": "MultiTypeGui"})
            type_kwargs = {}
            if len(options) > 0:
                type_kwargs["combo"] = {"options": options}
            for arr_type, dtype in array_dtypes.items():
                if arr_type in types:
                    type_kwargs[arr_type] = {"dtype": dtype}
            if type_kwargs:
                param_config["type_kwargs"] = type_kwargs
        else:
            gui_class = default_type_guis[types[0]]
            if types[0] == "tuple" and is_dual_tuple:
                gui_class = DualTupleGui
            param_config.update({"gui": gui_class.__name__})
            if len(options) > 0:
                param_config["options"] = options
            if types[0] in array_dtypes:
                param_config["dtype"] = array_dtypes[types[0]]

        param_config.update({"default": default, "none_select": none_select})
        obj_config["parameters"][param.arg_name] = param_config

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
                if name not in sig.parameters:
                    continue
                param_copy = docstring_parser.DocstringParam(
                    args=param.args,
                    is_optional=param.is_optional,
                    default=param.default,
                    arg_name=name,
                    type_name=param.type_name,
                    description=param.description,
                )
                self.get_param_config(param_copy, sig, obj_config)

        if inspect.isclass(obj):
            output_key = obj.__name__.lower()
            accepted = self._accepted_aliases(output_key)
            output_key = accepted[0]
            return_config = {"accepted_ports": accepted}
            obj_config["outputs"][output_key] = return_config
        else:
            for ret in doc.many_returns:
                # Set output name to class name if it is an instance of the class for methods
                if ret.return_name is None:
                    continue
                if class_name is not None and any(
                    x in ret.return_name.lower() for x in ["inst", "instance", "self"]
                ):
                    output_name = class_name.lower()
                else:
                    output_name = ret.return_name
                accepted = _accepted_names(
                    output_name,
                    *self._accepted_aliases(output_name),
                    *self._accepted_names_from_type_name(ret.type_name),
                )
                return_config = {"accepted_ports": accepted}
                obj_config["outputs"][output_name] = return_config
        return doc, obj_config


@dataclass(frozen=True)
class ApiPlaceholder:
    """An explicitly selected API object and optional output names."""

    module: str
    object_name: str
    outputs: tuple[str, ...] | None = None
    line: int = 0

    @property
    def name(self) -> str:
        """Return the configuration key used for this object."""
        return self.object_name


def parse_api_placeholders(code: str) -> list[ApiPlaceholder]:
    """Find standalone ``# mne-nodes: module:object`` directives in source."""
    placeholders = []
    seen = set()
    pattern = re.compile(
        r"mne-nodes:\s*([\w.]+):([\w.]+)"
        r"(?:\s*->\s*([\w,\s]+))?\s*$"
    )
    for token in tokenize.generate_tokens(io.StringIO(code).readline):
        if token.type != tokenize.COMMENT:
            continue
        comment = token.string[1:].strip()
        if not comment.startswith("mne-nodes:"):
            continue
        match = pattern.fullmatch(comment)
        if not match or token.line[: token.start[1]].strip():
            raise ValueError(f"Invalid API placeholder on line {token.start[0]}.")
        module, object_name, output_text = match.groups()
        parts = [*module.split("."), *object_name.split(".")]
        if any(not p.isidentifier() or keyword.iskeyword(p) for p in parts):
            raise ValueError(f"Invalid API placeholder on line {token.start[0]}.")
        if len(object_name.split(".")) > 2:
            raise ValueError("Select a function, class, or Class.method.")
        outputs = None
        if output_text is not None:
            outputs = tuple(name.strip() for name in output_text.split(","))
            if any(
                not n.isidentifier() or keyword.iskeyword(n) for n in outputs
            ) or len(set(outputs)) != len(outputs):
                raise ValueError(f"Invalid output names on line {token.start[0]}.")
        if object_name in seen:
            raise ValueError(f"Duplicate API placeholder: {object_name}.")
        seen.add(object_name)
        placeholders.append(
            ApiPlaceholder(module, object_name, outputs, token.start[0])
        )
    return placeholders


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


def generate_api_configs(
    placeholders: list[ApiPlaceholder], category: str, worker_signals: Any = None
) -> dict[str, dict[str, Any]]:
    """Import explicitly selected API objects and derive their node metadata.

    Importing modules executes package code. Call only after user consent.
    """
    resolved = []
    if worker_signals is not None:
        worker_signals.pgbar_max.emit(2 * len(placeholders))
    for index, placeholder in enumerate(placeholders):
        if worker_signals is not None:
            worker_signals.pgbar_text.emit(f"Importing {placeholder.module}")
        module = import_module(placeholder.module)
        parts = placeholder.object_name.split(".")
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
            not (
                inspect.isfunction(obj)
                or inspect.isbuiltin(obj)
                or inspect.isclass(obj)
            )
            or inspect.iscoroutinefunction(obj)
            or inspect.isgeneratorfunction(obj)
            or inspect.isasyncgenfunction(obj)
        ):
            raise ValueError(
                f"{placeholder.object_name} is not a supported synchronous function "
                "or class; use a wrapper function."
            )
        resolved.append((placeholder, obj, class_name))
        if worker_signals is not None:
            worker_signals.pgbar_n.emit(index + 1)

    builder = ApiMetadataBuilder(
        class_alias=derive_class_aliases((p.name, obj) for p, obj, _ in resolved)
    )
    configs = {}
    for index, (placeholder, obj, class_name) in enumerate(resolved):
        if worker_signals is not None:
            worker_signals.pgbar_text.emit(f"Analyzing {placeholder.object_name}")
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
                    f"{placeholder.object_name} has an argument named {receiver!r}, "
                    "which conflicts with its instance input; use a wrapper function."
                )
        try:
            hints = get_type_hints(obj.__init__ if inspect.isclass(obj) else obj)
        except (NameError, TypeError, AttributeError) as error:
            logger.warning(
                f"Could not resolve annotations for {placeholder.object_name}: {error}"
            )
            hints = {}
        for index, param in enumerate(parameters):
            if class_name and index == 0:
                continue
            if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                raise ValueError(
                    f"{placeholder.object_name} has positional-only arguments; "
                    "use a wrapper function."
                )
        result = builder.build_object_config(
            obj,
            module_name=placeholder.module,
            category=category,
            sub_category=None,
            class_name=class_name,
            allow_undocumented=True,
        )
        if result is None:
            raise ValueError(f"Cannot inspect {placeholder.object_name}.")
        doc, config = result
        if class_name and parameters:
            config["inputs"].pop(parameters[0].name, None)
            config["parameters"].pop(parameters[0].name, None)
        if inspect.isclass(obj):
            output_name = placeholder.name.lower()
            config["outputs"] = {
                output_name: {"accepted_ports": builder._accepted_aliases(output_name)}
            }
        documented = {
            name.strip(): item.type_name
            for item in doc.params
            if "param" in item.args and item.arg_name
            for name in item.arg_name.split(",")
        }
        for index, param in enumerate(parameters):
            if class_name and index == 0:
                continue
            if param.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                config["inputs"].pop(param.name, None)
                config["parameters"].pop(param.name, None)
                continue
            if not documented.get(param.name):
                config["inputs"].pop(param.name, None)
                config["parameters"].pop(param.name, None)
                type_name = _annotation_type_name(
                    hints.get(param.name, param.annotation)
                )
                if (
                    not type_name
                    and param.default is not inspect.Parameter.empty
                    and param.default is not None
                ):
                    type_name = type(param.default).__name__
                doc_param = docstring_parser.DocstringParam(
                    args=["param"],
                    arg_name=param.name,
                    type_name=type_name,
                    is_optional=param.default is not inspect.Parameter.empty,
                    default=None,
                    description=None,
                )
                builder.get_param_config(doc_param, signature, config)
        if placeholder.outputs is not None:
            config["outputs"] = {
                name: {"accepted_ports": [name]} for name in placeholder.outputs
            }
        for name in config["outputs"]:
            if (
                not name.isidentifier()
                or keyword.iskeyword(name)
                or name.startswith("_")
                or name in {"ct", "bp", "item", "group", category}
            ):
                raise ValueError(
                    f"Invalid documented output {name!r} in {placeholder.object_name}; "
                    "specify output names in the placeholder."
                )
        for param_name, param_config in config["parameters"].items():
            default = signature.parameters[param_name].default
            if default is not inspect.Parameter.empty:
                try:
                    json.dumps({"default": default}, cls=TypedJSONEncoder)
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        f"Unsupported default for {placeholder.object_name}."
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
                        type_aliases.get(name, name) for name in param_config["types"]
                    )
                )
                if any(name not in supported for name in param_config["types"]):
                    raise ValueError(
                        f"Unsupported parameter types for {placeholder.object_name}."
                        f"{param_name}; use a wrapper function."
                    )
            try:
                json.dumps(param_config, cls=TypedJSONEncoder)
            except (TypeError, ValueError) as error:
                raise ValueError(
                    f"Unsupported default for {placeholder.object_name}.{param_name}; "
                    "use a wrapper function."
                ) from error
        config["api_reference"] = f"{placeholder.module}:{placeholder.object_name}"
        config["api_optional_arguments"] = [
            param.name
            for param in parameters
            if param.default is not inspect.Parameter.empty
        ]
        configs[placeholder.name] = config
        if worker_signals is not None:
            worker_signals.pgbar_n.emit(len(placeholders) + index + 1)
    return configs
