"""Generate the mne-nodes plugin configurations from the mne-python API.

The public API is taken from the API documentation pages (``doc/api/*.rst``) of
an mne-python checkout, which must match the installed mne version. Run e.g.::

    python development/_generate_mne_config.py --api-dir ../mne-python/doc/api

By default, the function configuration is written to the mne-functions
repository checked out next to this one, and the registry of read/write
functions to the resources of mne-nodes. Default values and descriptions are
omitted, since mne-nodes fills them in when loading a plugin.
"""

import argparse
import importlib
import inspect
import json
import re
from collections import defaultdict
from pathlib import Path

import docstring_parser
import mne

from mne_nodes.backend.api_metadata import (
    ApiMetadataBuilder,
    _accepted_names,
    derive_class_aliases,
)
from mne_nodes.backend.function_meta import compact_plugin_config
from mne_nodes.backend.function_parser import DEFAULT_TYPE_GUIS as default_type_guis
from mne_nodes.backend.function_parser import TYPE_DEFAULTS as type_defaults
from mne_nodes.backend.function_parser import suffix_for_ports as _suffix_for_ports
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.io_registry import resolve_function_object

group_functions = {"mne.grand_average"}

# These parameter names are always node inputs, regardless of documented type.
always_input_names = {"event_id", "subject"}

# Alternative port names not captured by the class aliases. List both directions.
hard_aliases = {"surfs": ["surfaces"], "surfaces": ["surfs"]}

exclude_categories = [
    "connectivity",
    "creating_from_arrays",
    "logging",
    "misc",
    "python_reference",
    "realtime",
    "file_io",
    "reading_raw_data",
]

# State shared by the helpers below, filled by generate().
class_alias = {}
io_read_entries = []
io_write_entries = []
missing_types = defaultdict(set)

_metadata = ApiMetadataBuilder(
    class_alias=class_alias,
    io_read_entries=io_read_entries,
    io_write_entries=io_write_entries,
    hard_aliases=hard_aliases,
    always_input_names=always_input_names,
    group_functions=group_functions,
    missing_types=missing_types,
)
_accepted_aliases = _metadata._accepted_aliases
_accepted_names_from_type_name = _metadata._accepted_names_from_type_name
build_object_config = _metadata.build_object_config


def _iter_api_objects(api_objects):
    """Yield (module_name, object_name, object) for importable API entries."""
    for plugin_name, obj_list in api_objects.items():
        for obj_item in obj_list:
            sub_modules = obj_item.split(".")[:-1]
            obj_name = obj_item.split(".")[-1]
            module_name = ".".join([plugin_name] + sub_modules)
            try:
                module = importlib.import_module(module_name)
                obj = getattr(module, obj_name)
            except (ImportError, AttributeError):
                continue
            yield module_name, obj_name, obj


def _collect_object_aliases(objects):
    """Derive object port aliases from how parameters are actually named.

    For every documented parameter whose type resolves to a class name (e.g.
    "instance of Covariance"), the parameter's own arg_name is recorded as an
    alias of that class (e.g. Covariance -> {"cov", "noise_cov"}), instead of
    hand-maintaining a table that easily gets out of sync (and is compared
    case-sensitively) with the actual class names.
    """
    return derive_class_aliases(
        (name, obj)
        for module_dict in objects.values()
        for _, name, obj in _iter_api_objects(module_dict)
    )


def parse_rst_functions(path):
    """Map module names to the objects listed in a page's autosummary blocks."""
    module_pattern = re.compile(r"\.\.\s*(?:current|auto)module::\s*([\w\.]+)")
    module = None
    in_autosummary = False
    functions = defaultdict(list)
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        match = module_pattern.match(stripped)
        if match:
            module = match.group(1)
            in_autosummary = False
        elif stripped.startswith(".. autosummary::"):
            in_autosummary = module is not None
        elif stripped and not line.startswith(" "):
            in_autosummary = False
        elif in_autosummary and stripped[:1].isalpha():
            functions[module].append(stripped)
    return dict(functions)


def _s_variants(name):
    """Return name plus its singular/plural counterpart (e.g. "surf"/"surfs")."""
    if name.endswith("s"):
        return (name, name[:-1])
    return (name, name + "s")


def _expand_alias_variants(names):
    """Expand a list of alias names with their singular/plural counterparts."""
    expanded = []
    for name in names:
        for variant in _s_variants(name):
            if variant not in expanded:
                expanded.append(variant)
    return expanded


def _collect_io_entries(api_dir):
    """Collect read/write functions from every API page.

    Not just file_io.rst is searched, since domain-specific I/O functions like
    mne.time_frequency.write_tfrs live in their own category file. Only
    functions taking a single fname/filename argument plus (for writers) a
    single object argument are considered; anything more ambiguous is skipped.
    """
    read_entries = []
    write_entries = []
    seen = set()
    for rst_path in sorted(Path(api_dir).glob("*.rst")):
        for module_name, obj_name, obj in _iter_api_objects(
            parse_rst_functions(rst_path)
        ):
            if not obj_name.startswith(("read_", "write_")):
                continue
            # Raw file importers (read_raw_fif, read_raw_edf, ...) are handled
            # by the pipeline's dedicated raw-data import, not as generic I/O.
            if obj_name.startswith("read_raw"):
                continue
            if (obj_name, module_name) in seen:
                continue
            seen.add((obj_name, module_name))
            entry = _io_entry(obj, obj_name, module_name)
            if entry is not None:
                is_read = obj_name.startswith("read_")
                (read_entries if is_read else write_entries).append(entry)
    return read_entries, write_entries


def _io_entry(obj, obj_name, module_name):
    if not inspect.isfunction(obj):
        return None
    docstring = inspect.getdoc(obj)
    if not docstring:
        return None
    doc = docstring_parser.parse(docstring)
    try:
        sig = inspect.signature(obj)
    except ValueError:
        return None
    fname_param = next(
        (p for p in sig.parameters if "fname" in p.lower() or p.lower() == "filename"),
        None,
    )
    if fname_param is None:
        return None
    var_kinds = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    required = [
        p
        for p, v in sig.parameters.items()
        if v.default is inspect.Parameter.empty and v.kind not in var_kinds
    ]
    if fname_param not in required:
        return None
    if obj_name.startswith("read_"):
        # Only accept functions with a single required (fname) param. Some
        # functions (e.g. read_events) conditionally return extra values (via
        # a kwarg like return_event_id); use the first documented return as
        # the primary object.
        if len(required) != 1 or not doc.many_returns:
            return None
        return_name = doc.many_returns[0].return_name
        if not return_name or "," in return_name:
            return None
        primary_names = _expand_alias_variants([return_name])
        aliases = _expand_alias_variants(
            _accepted_names(
                return_name,
                *_accepted_aliases(return_name),
                *_accepted_names_from_type_name(doc.many_returns[0].type_name),
            )
        )
    else:
        # Only accept functions taking exactly one object besides fname.
        if len(required) != 2:
            return None
        object_param = next(p for p in required if p != fname_param)
        primary_names = _expand_alias_variants([object_param])
        aliases = _expand_alias_variants(
            _accepted_names(object_param, *_accepted_aliases(object_param))
        )
    return {
        "function": obj_name,
        "primary_names": primary_names,
        "aliases": aliases,
        "obj": obj,
        "module_name": module_name,
    }


def should_skip_object(doc):
    skip_phrases = [
        "Direct class instantiation is discouraged",
        "This class should usually not be instantiated directly",
        "This class should not be instantiated directly",
        "This class is generally not meant to be instantiated directly",
        "Direct class instantiation is not supported",
        "should be instantiated with",
    ]
    return any(d in str(doc.description) for d in skip_phrases)


def iter_public_class_methods(cls):
    seen = set()
    for owner_cls in cls.__mro__:
        if owner_cls is object:
            continue
        # Only include methods declared on classes that belong to mne.
        if not owner_cls.__module__.startswith("mne"):
            continue
        for method_name, method_obj in owner_cls.__dict__.items():
            if method_name.startswith("_") or method_name in seen:
                continue
            if isinstance(method_obj, (staticmethod, classmethod)):
                method_obj = method_obj.__func__
            if inspect.isfunction(method_obj):
                seen.add(method_name)
                yield method_name, method_obj


def _build_function_configs(objects, progress=None):
    config = {}
    for category, module_dict in objects.items():
        for plugin_name, obj_list in module_dict.items():
            m_split = plugin_name.split(".")
            if len(m_split) == 1 or m_split[-1] == category:
                sub_category = None
            else:
                sub_category = m_split[-1]
            items = progress(obj_list, desc=category) if progress else obj_list
            for obj_item in items:
                sub_modules = obj_item.split(".")[:-1]
                obj_name = obj_item.split(".")[-1]
                module_name = ".".join([plugin_name] + sub_modules)
                module = importlib.import_module(module_name)
                obj = getattr(module, obj_name)
                if not inspect.isfunction(obj) and not inspect.isclass(obj):
                    print(f"Skipping {obj_item}: not a function or class.")
                    continue
                obj_config_result = build_object_config(
                    obj,
                    module_name=module_name,
                    category=category,
                    sub_category=sub_category,
                )
                if obj_config_result is None:
                    continue
                doc, obj_config = obj_config_result
                if should_skip_object(doc):
                    print(f"Skipping {obj_item}: direct instantiation is discouraged.")
                else:
                    config[obj_name] = obj_config

                if inspect.isclass(obj):
                    for method_name, method_obj in iter_public_class_methods(obj):
                        method_config_result = build_object_config(
                            method_obj,
                            module_name=module_name,
                            category=category,
                            sub_category=sub_category,
                            class_name=obj_name,
                        )
                        if method_config_result is not None:
                            config[f"{obj_name}.{method_name}"] = method_config_result[
                                1
                            ]
    return config


def _is_port_name(name):
    """Whether a name can be a data port, excluding plain type words."""
    generic = {*default_type_guis, *type_defaults, "ndarray", "none", "object"}
    return name.isidentifier() and name.lower() not in generic


def _io_function(port, entries, config, save_methods=None):
    """Find the function reading or writing the data of a port name.

    Functions named after their returned or written object (e.g. "evoked" for
    read_evokeds) are used first. Otherwise, all functions (and ``.save``
    methods) the port name is an alias of must handle the same kind of object,
    since a name like "inst" or "all_inst" stands for several data types.
    Functions inherited by several classes (e.g. AverageTFR.save and
    AverageTFRArray.save) count once. Among several functions for the same
    object, those of mne's own file formats are preferred (e.g. read_evokeds
    over read_evokeds_mff).

    Returns the function name and its primary names, or None.
    """
    candidates = [e for e in entries if port in e["primary_names"]]
    if not candidates:
        candidates = [e for e in entries if port in e["aliases"]]
        candidates += [
            {
                "function": name,
                "primary_names": [],
                "aliases": [config[name]["class_name"].lower()],
            }
            for name in sorted((save_methods or {}).get(port, ()))
        ]
        # The kind of object is given by the classes among its names.
        kinds = {
            frozenset(n for n in e["primary_names"] + e["aliases"] if n in class_alias)
            for e in candidates
        }
        objects = {
            id(resolve_function_object(config[e["function"]], e["function"]))
            for e in candidates
        }
        if len(kinds) > 1 and len(objects) > 1:
            return None
    if not candidates:
        return None
    native = [
        e for e in candidates if _file_extension(e["function"], config[e["function"]])
    ]
    chosen = min(native or candidates, key=lambda e: len(e["function"]))
    return chosen["function"], chosen["primary_names"]


def _build_io_ports(config, save_methods):
    """Map port names to the functions reading and writing their data.

    This covers every port used by the scraped functions plus all aliases of the
    read/write functions, so that other plugins can rely on the same names.
    Names standing for several data types are left out, so that the data type
    is taken from the connected port instead.
    """
    # A class's ".save" method is only used if no write_* function covers it
    # (e.g. Covariance.save is replaced by write_cov).
    covered = {n for e in io_write_entries for n in e["primary_names"] + e["aliases"]}
    save_methods = {
        alias: {
            name for name in names if config[name]["class_name"].lower() not in covered
        }
        for alias, names in save_methods.items()
    }
    read_ports = {e for entry in io_read_entries for e in entry["aliases"]}
    write_ports = {e for entry in io_write_entries for e in entry["aliases"]}
    write_ports.update(save_methods)
    for obj_config in config.values():
        for input_cfg in obj_config["inputs"].values():
            read_ports.update(input_cfg.get("accepted_ports", []))
        for output_cfg in obj_config["outputs"].values():
            write_ports.update(output_cfg.get("accepted_ports", []))

    ports = defaultdict(dict)
    for kind, kind_ports, entries, saves in (
        ("read", read_ports, io_read_entries, None),
        ("write", write_ports, io_write_entries, save_methods),
    ):
        for port in sorted(filter(_is_port_name, kind_ports)):
            found = _io_function(port, entries, config, saves)
            if found is None:
                continue
            function, primary_names = found
            ports[port][kind] = function
            suffix = _suffix_for_ports([port]) or _suffix_for_ports(primary_names)
            if suffix:
                ports[port].setdefault("suffix", suffix)
    # The writer's file format decides the extension, else the reader's.
    for entry in ports.values():
        for kind in ("write", "read"):
            if kind in entry:
                extension = _file_extension(entry[kind], config[entry[kind]])
                if extension:
                    entry["extension"] = extension
                    break
    return dict(sorted(ports.items()))


def _file_extension(func_name, func_config):
    """Return the file extension documented for the fname of a read/write function.

    Only the native FIF and HDF5 formats are recognized, preferring FIF.
    Functions with other or undocumented formats return None.
    """
    obj = resolve_function_object(func_config, func_name)
    doc = docstring_parser.parse(inspect.getdoc(obj) or "")
    text = " ".join(
        param.description or ""
        for param in doc.params
        if "fname" in param.arg_name.lower() or param.arg_name.lower() == "filename"
    )
    patterns = {".fif": r"\.fif\b|\bFIF\b", ".h5": r"\.h5\b|\bHDF5\b"}
    for extension, pattern in patterns.items():
        if re.search(pattern, text, re.IGNORECASE):
            return extension
    return None


def generate(api_dir, *, progress=None):
    """Scrape the mne API and return the function config and the I/O registry."""
    api_dir = Path(api_dir)
    if not api_dir.is_dir():
        raise FileNotFoundError(f"mne-python API docs not found at {api_dir}.")
    # Group functions by API category
    objects = {
        path.stem: parse_rst_functions(path)
        for path in sorted(api_dir.glob("*.rst"))
        if path.stem not in exclude_categories
    }
    class_alias.clear()
    class_alias.update(_collect_object_aliases(objects))
    missing_types.clear()
    read_entries, write_entries = _collect_io_entries(api_dir)
    io_read_entries[:] = read_entries
    io_write_entries[:] = write_entries

    config = _build_function_configs(objects, progress=progress)

    # Fallback for objects with no free write_* function (e.g. Epochs, saved via
    # Epochs.save()): map each class's accepted port names to "<Class>.save".
    save_methods = defaultdict(set)
    for key, cfg in config.items():
        if key.endswith(".save") and cfg.get("class_name"):
            aliases = _accepted_aliases(cfg["class_name"].lower())
            for alias in _expand_alias_variants(aliases):
                save_methods[alias].add(key)

    # Every read/write function needs its own config entry for its parameters,
    # reusing it if present via its domain category (e.g. read_cov/write_cov
    # under "covariance").
    for entry in io_read_entries + io_write_entries:
        obj_name = entry["function"]
        if obj_name in config:
            continue
        io_config_result = build_object_config(
            entry["obj"],
            module_name=entry["module_name"],
            category="file_io",
            sub_category=None,
        )
        if io_config_result is not None and not should_skip_object(io_config_result[0]):
            config[obj_name] = io_config_result[1]

    ports = _build_io_ports(config, save_methods)
    # Read/write functions are used by mne-nodes for loading and saving data, not
    # as nodes, so only what is needed to call them is kept.
    io_names = {entry["function"] for entry in io_read_entries + io_write_entries}
    io_names.update(name for names in save_methods.values() for name in names)
    io_functions = {
        name: {
            key: cfg[key]
            for key in ("parameters", "module_name", "class_name")
            if key in cfg
        }
        for name, cfg in sorted(config.items())
        if name in io_names
    }
    for name in io_functions:
        config.pop(name)
    registry = {
        "mne_version": mne.__version__,
        "ports": ports,
        "functions": compact_plugin_config(io_functions),
    }
    return config, registry


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=1, cls=TypedJSONEncoder) + "\n", encoding="utf-8"
    )
    print(f"Saved {path}")


def main(*, mne_nodes_dir: Path | None = None):
    """Run the MNE configuration generation command."""
    from tqdm import tqdm

    if mne_nodes_dir is None:
        mne_nodes_dir = Path(__file__).resolve().parents[3]
    repos_dir = mne_nodes_dir.parent
    parser = argparse.ArgumentParser(
        description="Generate the mne-nodes plugin configurations from mne-python."
    )
    parser.add_argument(
        "--api-dir",
        type=Path,
        default=repos_dir / "mne-python" / "doc" / "api",
        help="The doc/api folder of an mne-python checkout.",
    )
    parser.add_argument(
        "--functions-out",
        type=Path,
        default=repos_dir
        / "mne-nodes_mne-functions"
        / "src"
        / "mne_nodes_mne_functions",
        help="Output folder for the mne-functions configuration and reports.",
    )
    parser.add_argument(
        "--io-registry",
        type=Path,
        default=mne_nodes_dir / "src" / "mne_nodes" / "resources" / "mne_io.json",
        help="Output file of the I/O registry of mne-nodes.",
    )
    args = parser.parse_args()

    config, registry = generate(args.api_dir, progress=tqdm)
    _write_json(
        args.functions_out / "mne_functions_config.json", compact_plugin_config(config)
    )
    _write_json(args.io_registry, registry)
    # Reports to spot-check alias associations and unrecognized types.
    _write_json(
        args.functions_out / "object_aliases.json", dict(sorted(class_alias.items()))
    )
    missing = sorted(missing_types.items(), key=lambda item: len(item[1]), reverse=True)
    # Sorted for reproducible reports
    _write_json(
        args.functions_out / "missing_types.json",
        {type_name: sorted(names) for type_name, names in missing},
    )
    # The update workflow of mne-functions compares this with new mne releases.
    (args.functions_out / "mne_version.txt").write_text(
        f"{mne.__version__}\n", encoding="utf-8"
    )
    print(
        f"Scraped {len(config)} functions, {len(registry['functions'])} I/O "
        f"functions and {len(registry['ports'])} I/O ports."
    )


if __name__ == "__main__":
    main()
