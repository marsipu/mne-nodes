"""Generate the mne-functions plugin configuration and the MNE registries.

The nodes are selected by the API placeholders in the script of the
mne-functions plugin (``mne_functions.py``), which must match the installed mne
version. Read/write functions are taken from the modules of the placeholders.
Default values and descriptions are omitted, since mne-nodes fills them in when
loading a plugin. Write the I/O registry and the views of the plot node with::

    python development/_generate_mne_config.py

The script is taken from the mne-functions repository checked out next to this
one. Its node configuration is written by the audit of mne-functions, which
generates it with :func:`generate` and leaves out nodes that fail.
"""

import argparse
import inspect
import json
import re
from collections import defaultdict
from importlib import import_module
from pathlib import Path

import docstring_parser
import mne

from mne_nodes.backend.api_metadata import (
    ApiMetadataBuilder,
    _accepted_names,
    _resolve_api_object,
    _wildcard_members,
    derive_class_aliases,
    generate_api_configs,
    parse_api_placeholders,
)
from mne_nodes.backend.data_types import CLASS_TYPES, NAMED_TYPES
from mne_nodes.backend.function_meta import compact_plugin_config
from mne_nodes.backend.function_parser import DEFAULT_TYPE_GUIS as default_type_guis
from mne_nodes.backend.function_parser import TYPE_DEFAULTS as type_defaults
from mne_nodes.backend.function_parser import suffix_for_ports as _suffix_for_ports
from mne_nodes.backend.io import TypedJSONEncoder
from mne_nodes.backend.io_registry import resolve_function_object
from mne_nodes.backend.plot_config import plot_registry

# The namespace of the plugin in generated pipelines, which outputs must not shadow
PLUGIN_CATEGORY = "mne_functions"

# Modules with read/write functions but without nodes
io_modules = {"mne.io.kit"}

group_functions = {"mne.grand_average"}

# These parameter names are always node inputs, regardless of documented type.
always_input_names = {"event_id", "subject"}

# Alternative port names not captured by the class aliases. List both directions.
hard_aliases = {"surfs": ["surfaces"], "surfaces": ["surfs"]}

# "SourceEstimate" is documented for all kinds of source estimates.
loose_types = {"sourceestimate": "stc"}

# Types missing or incomplete in the documentation, by argument or
# "function:argument" (or return value). "MNE-object" is the instance of a method.
_several_inst = "list of Raw | list of Epochs | list of Evoked"
documented_types = {
    # Figures are created by the nodes, which can't draw into those of others.
    "ax": "class",
    "axes": "class",
    "plot_compare_evokeds:axes": "'topo' | None",
    "add_list": _several_inst,
    "apply_dics_epochs:stc": "list of SourceEstimate",
    "apply_lcmv_epochs:stc": "list of SourceEstimate",
    "compute_source_psd_epochs:out": "list of SourceEstimate",
    "equalize_bads:insts_bads": _several_inst,
    "equalize_channels:equalized_instances": _several_inst,
    "GetEpochsMixin.drop:epochs": "MNE-object",
    "BaseEpochs.drop:epochs": "MNE-object",
    "ICA.plot_properties:fig": "list of Figure",
    "plot_ica_properties:fig": "list of Figure",
    "Label.get_vertices_used:label_verts": "array of int",
    "all_inst": "list of Evoked | list of AverageTFR | list of Spectrum",
    "concatenate_events:events": "list of events",
    "concatenate_raws:raws": "list of Raw",
    "epochs_list": "list of Epochs",
    "instances": _several_inst,
    "insts": _several_inst,
    "fit_dipole:trans": "path-like | Transform | None",
    "make_forward_dipole:bem": "path-like | ConductorModel",
    "make_forward_dipole:trans": "path-like | Transform | None",
    "pick_channels_cov:res": "Covariance",
    "pick_channels_forward:orig": "Forward",
    "pick_channels_forward:res": "Forward",
    "pick_info:res": "Info",
    "pick_types_forward:orig": "Forward",
    "pick_types_forward:res": "Forward",
    "plot_channel_labels_circle:labels": "dict of list of str",
    "plot_ch_adjacency:adjacency": "array | scipy.sparse.coo_array",
    "prepare_inverse_operator:orig": "InverseOperator",
    "restrict_forward_to_label:fwd_out": "Forward",
    "simulate_raw:trans": "path-like | Transform | None",
    # MNE's decorator removes the class from the name of the method
    "export_volume:trans": "path-like | Transform | None",
    "unify_bad_channels:insts": _several_inst,
}

# Settings to enter rather than to connect, though outputs have the same name
widget_names = {
    "ch_name",
    "ch_names",
    "colors",
    "conditions",
    "contours",
    "ids",
    "order",
    "reject",
    "sel",
    "titles",
    "units",
}

# Computed data to connect, though it is documented as array, dict or list
data_names = {
    "X",
    "a",
    "b",
    "brains",
    "bridged_idx",
    "chpi_amplitudes",
    "chpi_locs",
    "data",
    "ecg_source",
    "imdata",
    "points",
    "pval",
    "pvals",
    "qrs_times",
    "scalars",
    "scores",
    "ssd_sources",
    "surf",
    "surf_maps",
    "t_other",
    "t_raw",
    "triangles",
    "tris",
    "x",
    "x0",
    "y",
}

# Objects that can also be entered, e.g. as name of a montage or as position
value_names = {
    "annot",
    "base_image",
    "bg_img",
    "destination",
    "flash30",
    "flash5",
    "flash5_img",
    "montage",
    "restrict_vertices",
    "sensors",
    "sphere",
    "vertices",
}

# Legacy arguments, which raise an error together with their replacement
replaced_names = {"random_state": "rng", "seed": "rng"}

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
    loose_types=loose_types,
    documented_types=documented_types,
    widget_names=widget_names,
    replaced_names=replaced_names,
    data_names=data_names,
    value_names=value_names,
)
_accepted_aliases = _metadata._accepted_aliases
_accepted_names_from_type_name = _metadata._accepted_names_from_type_name
build_object_config = _metadata.build_object_config


def _selected_objects(placeholders):
    """Yield (name, object) of the selected functions and classes.

    Methods are left out, so that aliases are derived as for the API pages:
    from how functions and constructors name their arguments.
    """
    for placeholder in placeholders:
        name = placeholder.object_name.removesuffix(".*")
        if "." in name or name == "*":
            continue
        try:
            module = import_module(placeholder.module)
            obj, _ = _resolve_api_object(module, name)
        except (AttributeError, ImportError, ValueError):
            continue
        yield name, obj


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


def _io_candidates(module_names):
    """Yield (module_name, name, function) of public read/write functions.

    A function exposed by several modules is taken from the shortest module path
    that defines it, e.g. mne.io.read_fiducials rather than mne.coreg's import.
    """
    found = {}
    for module_name in module_names:
        module = import_module(module_name)
        for obj_name in _wildcard_members(module, "*"):
            # Raw file importers (read_raw_fif, read_raw_edf, ...) are handled
            # by the pipeline's dedicated raw-data import, not as generic I/O.
            if not obj_name.startswith(("read_", "write_")) or obj_name.startswith(
                "read_raw"
            ):
                continue
            obj = getattr(module, obj_name)
            defined = obj.__module__ == module_name or obj.__module__.startswith(
                f"{module_name}."
            )
            key = (module_name.count(".") - defined, module_name)
            if id(obj) not in found or key < found[id(obj)][0]:
                found[id(obj)] = key, (module_name, obj_name, obj)
    yield from sorted((entry for _, entry in found.values()), key=lambda e: e[:2])


def _collect_io_entries(module_names):
    """Collect the public read/write functions of the given modules.

    Not just mne itself is searched, since domain-specific I/O functions like
    mne.time_frequency.write_tfrs live in their own modules. Only functions
    taking a single fname/filename argument plus (for writers) a single object
    argument are considered; anything more ambiguous is skipped.
    """
    read_entries = []
    write_entries = []
    for module_name, obj_name, obj in _io_candidates(module_names):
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
        exact_saves = [
            name
            for name in sorted((save_methods or {}).get(port, ()))
            if port in _s_variants(config[name]["class_name"].lower())
        ]
        if len(exact_saves) == 1:
            return exact_saves[0], []
        candidates = [e for e in entries if port in e["aliases"]]
        candidates += [
            {
                "function": name,
                "primary_names": [],
                "aliases": [config[name]["class_name"].lower()],
            }
            for name in sorted((save_methods or {}).get(port, ()))
        ]
        # The kind of object is given by the classes among its names. Classes like
        # EvokedArray only create the data of another class.
        kinds = {
            frozenset(
                name.removesuffix("array") or name
                for name in e["primary_names"] + e["aliases"]
                if name in class_alias
            )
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


def _handles_class(entry, class_name):
    """Whether a function handles a class, e.g. not write_evokeds Epochs."""
    data_type = CLASS_TYPES.get(class_name, class_name.removesuffix("array"))
    types = {t for name in entry["primary_names"] for t in NAMED_TYPES.get(name, ())}
    return not types or data_type in types


def _build_io_ports(config, save_methods):
    """Map port names to the functions reading and writing their data.

    This covers every port used by the scraped functions plus all aliases of the
    read/write functions, so that other plugins can rely on the same names.
    Names standing for several data types are left out, so that the data type
    is taken from the connected port instead.
    """
    # A class's ".save" method is only used if no write_* function covers it
    # (e.g. Covariance.save is replaced by write_cov).
    save_methods = {
        alias: {
            name
            for name in names
            if not any(
                config[name]["class_name"].lower() in e["aliases"]
                and _handles_class(e, config[name]["class_name"].lower())
                and set(e["primary_names"])
                & set(_accepted_aliases(config[name]["class_name"].lower()))
                for e in io_write_entries
            )
        }
        for alias, names in save_methods.items()
        # A method saves a single object
        if not alias.endswith(("_list", "_lists"))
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


# Files of the FreeSurfer subject by the functions writing them, see "Files of a
# subject" in docs/source/development/freesurfer.md
SUBJECT_FILES = {
    # Only those needed by make_bem_model
    "make_watershed_bem": [
        "bem/inner_skull.surf",
        "bem/outer_skull.surf",
        "bem/outer_skin.surf",
    ]
}


def generate(script_path):
    """Return the function config, the I/O registry and a generation report.

    The nodes are selected by the API placeholders of the plugin script. The
    report has the selected objects that cannot be nodes with the reason
    (``skipped``), parameter types without a GUI by parameter names
    (``missing_types``) and the port aliases of classes (``aliases``).
    """
    placeholders = parse_api_placeholders(Path(script_path).read_text("utf-8"))
    if not placeholders:
        raise ValueError(f"{script_path} contains no API placeholders.")
    module_names = io_modules | {placeholder.module for placeholder in placeholders}
    # Aliases are derived from read/write functions too, e.g. "tfr" of write_tfrs
    class_alias.clear()
    class_alias.update(
        derive_class_aliases(
            [
                *_selected_objects(placeholders),
                *((name, obj) for _, name, obj in _io_candidates(module_names)),
            ]
        )
    )
    missing_types.clear()
    read_entries, write_entries = _collect_io_entries(module_names)
    io_read_entries[:] = read_entries
    io_write_entries[:] = write_entries

    config, skipped = generate_api_configs(
        placeholders, PLUGIN_CATEGORY, builder=_metadata, skip_unsupported=True
    )

    for name, files in SUBJECT_FILES.items():
        if name in config:
            config[name]["subject_files"] = files

    # Fallback for objects with no free write_* function (e.g. Epochs, saved via
    # Epochs.save()): map each class's accepted port names to "<Class>.save".
    save_methods = defaultdict(set)
    for key, cfg in config.items():
        if key.endswith(".save") and cfg.get("class_name"):
            aliases = _accepted_aliases(cfg["class_name"].lower())
            for alias in _expand_alias_variants(aliases):
                save_methods[alias].add(key)

    # Every read/write function needs its own config entry for its parameters,
    # reusing it if it is a node.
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
        if io_config_result is not None:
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
        "functions": compact_plugin_config(io_functions, versioned=False),
    }
    report = {
        "skipped": dict(sorted(skipped.items())),
        "missing_types": {
            type_name: sorted(names)
            for type_name, names in sorted(
                missing_types.items(), key=lambda item: len(item[1]), reverse=True
            )
        },
        "aliases": dict(sorted(class_alias.items())),
    }
    return config, registry, report


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=1, cls=TypedJSONEncoder) + "\n", encoding="utf-8"
    )
    print(f"Saved {path}")


def main(*, mne_nodes_dir: Path | None = None):
    """Write the MNE I/O registry and the views of the plot node of mne-nodes."""
    if mne_nodes_dir is None:
        mne_nodes_dir = Path(__file__).resolve().parents[3]
    repos_dir = mne_nodes_dir.parent
    parser = argparse.ArgumentParser(
        description="Generate the MNE registries of mne-nodes from mne-python."
    )
    parser.add_argument(
        "--script",
        type=Path,
        default=repos_dir
        / "mne-nodes_mne-functions"
        / "src"
        / "mne_nodes_mne_functions"
        / "mne_functions.py",
        help="The mne-functions plugin script with the API placeholders.",
    )
    resources = mne_nodes_dir / "src" / "mne_nodes" / "resources"
    parser.add_argument(
        "--io-registry",
        type=Path,
        default=resources / "mne_io.json",
        help="Output file of the I/O registry of mne-nodes.",
    )
    parser.add_argument(
        "--plot-registry",
        type=Path,
        default=resources / "mne_plots.json",
        help="Output file of the views of the plot node.",
    )
    args = parser.parse_args()

    config, registry, report = generate(args.script)
    _write_json(args.io_registry, registry)
    print(
        f"Generated {len(registry['functions'])} I/O functions and "
        f"{len(registry['ports'])} I/O ports with mne {mne.__version__}, from "
        f"{len(config)} nodes (skipped {len(report['skipped'])})."
    )
    plots, without_view = plot_registry(config)
    _write_json(args.plot_registry, plots)
    print(
        f"Generated {len(plots['views'])} views of {len(plots['types'])} types of "
        f"data. Functions without a view: {', '.join(without_view) or 'none'}."
    )


if __name__ == "__main__":
    main()
