"""Generate the views of the plot node from the plot functions of MNE-Python.

:func:`plot_registry` sorts the plot functions among the generated nodes by the type
of data they show. Types and titles are listed below, but functions missing there
are included too, so plot functions of later MNE versions need no changes.
"""

import inspect
import re
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

import mne

from mne_nodes.backend.function_meta import compact_plugin_config
from mne_nodes.backend.io_registry import resolve_function_object
from mne_nodes.backend.plot_views import DATA


@dataclass
class PlotType:
    """A type of data the plot node shows.

    ``classes`` provide plot methods, the first one having a method decides about its
    parameters. ``functions`` maps other plot functions to the argument for the data.
    ``ports`` are the names of outputs with this type besides the class names.
    """

    label: str
    classes: tuple[str, ...] = ()
    ports: tuple[str, ...] = ()
    functions: dict[str, str] = field(default_factory=dict)


TYPES = {
    "raw": PlotType("raw data", ("Raw",), ("raw", "raws")),
    "epochs": PlotType(
        "epochs", ("Epochs",), ("epochs", "epoch"), {"plot_gaze": "epochs"}
    ),
    "evoked": PlotType(
        "evoked data",
        ("Evoked",),
        ("evoked", "evokeds", "all_evoked"),
        {"plot_compare_evokeds": "evokeds", "plot_snr_estimate": "evoked"},
    ),
    "ica": PlotType("ICA", ("ICA",), ("ica", "icas")),
    "spectrum": PlotType(
        "spectra",
        ("Spectrum", "EpochsSpectrum", "SpectrumArray", "EpochsSpectrumArray"),
        ("spectrum", "all_spectrum"),
    ),
    "tfr": PlotType(
        "time-frequency data",
        (
            "AverageTFR",
            "EpochsTFR",
            "RawTFR",
            "BaseTFR",
            "AverageTFRArray",
            "EpochsTFRArray",
            "RawTFRArray",
        ),
        ("tfr", "tfrs", "all_tfr", "power", "itc", "epochs_tfr"),
    ),
    "covariance": PlotType(
        "covariance",
        ("Covariance",),
        ("cov", "covs", "noise_cov", "data_cov", "signal_cov"),
    ),
    "csd": PlotType(
        "cross-spectral density", ("CrossSpectralDensity",), ("csd", "noise_csd")
    ),
    "stc": PlotType(
        "source estimates",
        (
            "SourceEstimate",
            "VectorSourceEstimate",
            "VolSourceEstimate",
            "MixedSourceEstimate",
            "VolVectorSourceEstimate",
            "MixedVectorSourceEstimate",
        ),
        ("stc", "stcs"),
        {"plot_sparse_source_estimates": "stcs"},
    ),
    "dipole": PlotType("dipoles", ("Dipole",), ("dip", "dips", "dipoles")),
    "dipolefixed": PlotType("fixed dipoles", ("DipoleFixed",)),
    "forward": PlotType(
        "forward solution", ("Forward",), ("fwd", "fwds"), {"plot_alignment": "fwd"}
    ),
    "source_space": PlotType(
        "source space",
        ("SourceSpaces",),
        ("src", "source_space"),
        {"plot_alignment": "src"},
    ),
    "bem": PlotType(
        "head model", ("ConductorModel",), ("bem",), {"plot_alignment": "bem"}
    ),
    "trans": PlotType(
        "head-MRI transformation", (), ("trans",), {"plot_alignment": "trans"}
    ),
    "subject": PlotType(
        "FreeSurfer subject", (), ("subject",), {"plot_bem": "subject"}
    ),
    "info": PlotType("sensors", ("Info",), ("info",), {"plot_alignment": "info"}),
    "montage": PlotType("montage", ("DigMontage",), ("montage",)),
    "layout": PlotType("layout", ("Layout",), ("layout",)),
    "projs": PlotType(
        "projectors",
        ("Projection",),
        ("projs", "proj"),
        {"plot_projs_topomap": "projs", "plot_projs_joint": "projs"},
    ),
    "events": PlotType(
        "events",
        (),
        ("events", "ecg_events", "eog_events", "new_events"),
        {"plot_events": "events"},
    ),
    "adjacency": PlotType(
        "channel adjacency",
        (),
        ("adjacency", "ch_adjacency"),
        {"plot_ch_adjacency": "adjacency"},
    ),
    "head_pos": PlotType(
        "head positions", (), ("head_pos", "quats"), {"plot_head_positions": "pos"}
    ),
    "chpi_snrs": PlotType(
        "cHPI signal-to-noise ratio", (), ("chpi_snrs",), {"plot_chpi_snr": "snr_dict"}
    ),
    "bridged_electrodes": PlotType(
        "bridged electrodes",
        (),
        ("bridged_idx",),
        {"plot_bridged_electrodes": "bridged_idx"},
    ),
    "filter": PlotType("filter", (), ("filt", "iir_params"), {"plot_filter": "h"}),
    "calibration": PlotType("eye-tracking calibration", ("Calibration",)),
    "eogregression": PlotType("EOG regression", ("EOGRegression",)),
    "csp": PlotType("CSP", ("CSP",)),
    "spoc": PlotType("SPoC", ("SPoC",)),
    "spatial_filter": PlotType("spatial filter", ("SpatialFilter",), ("sp_filter",)),
}

# Views by title, those of a type in the order of the menu
TITLES = {
    "Raw.plot": "Signals",
    "Raw.plot_psd": "Power spectrum",
    "Raw.plot_psd_topomap": "Power spectrum as topomaps",
    "Raw.plot_psd_topo": "Power spectrum per sensor",
    "Raw.plot_sensors": "Sensor positions",
    "Raw.plot_projs_topomap": "Projectors as topomaps",
    "Epochs.plot_image": "Trials as image",
    "Epochs.plot": "Signals",
    "Epochs.plot_topo_image": "Trials as image per sensor",
    "Epochs.plot_psd": "Power spectrum",
    "Epochs.plot_psd_topomap": "Power spectrum as topomaps",
    "Epochs.plot_psd_topo": "Power spectrum per sensor",
    "Epochs.plot_drop_log": "Dropped epochs",
    "plot_gaze": "Gaze heatmap",
    "Epochs.plot_sensors": "Sensor positions",
    "Epochs.plot_projs_topomap": "Projectors as topomaps",
    "Evoked.plot_joint": "Time courses with topomaps",
    "Evoked.plot": "Time courses",
    "Evoked.plot_topomap": "Topomaps",
    "plot_compare_evokeds": "Compare conditions",
    "Evoked.plot_image": "Channels as image",
    "Evoked.plot_topo": "Time courses per sensor",
    "Evoked.plot_white": "Whitened time courses",
    "plot_snr_estimate": "Signal-to-noise ratio",
    "Evoked.plot_field": "Field lines in 3D",
    "Evoked.plot_psd": "Power spectrum",
    "Evoked.plot_psd_topomap": "Power spectrum as topomaps",
    "Evoked.plot_psd_topo": "Power spectrum per sensor",
    "Evoked.plot_sensors": "Sensor positions",
    "Evoked.plot_projs_topomap": "Projectors as topomaps",
    "ICA.plot_components": "Components as topomaps",
    "ICA.plot_sources": "Time courses of components",
    "ICA.plot_properties": "Properties of components",
    "ICA.plot_overlay": "Signals before and after",
    "ICA.plot_scores": "Scores of components",
    "Spectrum.plot": "Power spectrum",
    "Spectrum.plot_topomap": "Topomaps per frequency band",
    "Spectrum.plot_topo": "Power spectrum per sensor",
    "AverageTFR.plot": "Time-frequency image",
    "AverageTFR.plot_joint": "Time-frequency image with topomaps",
    "AverageTFR.plot_topomap": "Topomaps",
    "AverageTFR.plot_topo": "Time-frequency images per sensor",
    "Covariance.plot": "Matrix and eigenvalues",
    "Covariance.plot_topomap": "Topomaps",
    "CrossSpectralDensity.plot": "Matrix",
    "SourceEstimate.plot": "Activity on the cortex",
    "VectorSourceEstimate.plot": "Activity with directions",
    "VolSourceEstimate.plot": "Activity in MRI slices",
    "VolSourceEstimate.plot_3d": "Activity in the volume in 3D",
    "plot_sparse_source_estimates": "Sparse sources",
    "Dipole.plot_locations": "Locations",
    "Dipole.plot_amplitudes": "Amplitudes",
    "DipoleFixed.plot": "Time courses",
    "SourceSpaces.plot": "Sources in 3D",
    "plot_bem": "Head model on MRI slices",
    "Info.plot_sensors": "Sensor positions",
    "plot_alignment": "Alignment in 3D",
    "DigMontage.plot": "Sensor positions",
    "Layout.plot": "Sensor layout",
    "plot_projs_topomap": "Topomaps",
    "plot_projs_joint": "Topomaps with time courses",
    "plot_events": "Events over time",
    "plot_ch_adjacency": "Neighboring channels",
    "plot_head_positions": "Head positions",
    "plot_chpi_snr": "Signal-to-noise ratio",
    "plot_bridged_electrodes": "Bridged electrodes",
    "plot_filter": "Filter response",
    "Calibration.plot": "Calibration points",
    "EOGRegression.plot": "Weights as topomaps",
    "CSP.plot_patterns": "Patterns",
    "CSP.plot_filters": "Filters",
    "SPoC.plot_patterns": "Patterns",
    "SPoC.plot_filters": "Filters",
    "SpatialFilter.plot_patterns": "Patterns",
    "SpatialFilter.plot_filters": "Filters",
    "SpatialFilter.plot_scree": "Eigenvalues",
}

# Same methods of other classes without a view of their own
_SAME_VIEWS = {
    "MixedSourceEstimate.plot": "SourceEstimate.plot",
    "MixedVectorSourceEstimate.plot": "VectorSourceEstimate.plot",
    "VolVectorSourceEstimate.plot": "VolSourceEstimate.plot",
    "VolVectorSourceEstimate.plot_3d": "VolSourceEstimate.plot_3d",
    # Projectors come in lists, as the function takes them.
    "Projection.plot_topomap": "plot_projs_topomap",
    "plot_source_estimates": "SourceEstimate.plot",
    "plot_vector_source_estimates": "VectorSourceEstimate.plot",
    "plot_raw_psd": "Raw.plot_psd",
    "plot_epochs_psd_topomap": "Epochs.plot_psd_topomap",
    "plot_drop_log": "Epochs.plot_drop_log",
    "plot_sensors": "Info.plot_sensors",
    "plot_tfr_topomap": "AverageTFR.plot_topomap",
}

# Their data has no type of its own, or they add something to another plot.
_NO_VIEWS = {
    "Brain.plot_time_course",
    "Brain.plot_time_line",
    "ClickableImage.plot_clicks",
    "plot_arrowmap",
    "plot_brain_colorbar",
    "plot_channel_labels_circle",
    "plot_ideal_filter",
    "plot_topomap",
}

# Classes of data without views, whose methods are no nodes
_OTHER_CLASSES = {"inverseoperator"}

# Functions with a view which can't do everything they do, so they stay nodes
_PARTLY_COVERED = {
    # Take another image as background
    "VolSourceEstimate.plot",
    "VolVectorSourceEstimate.plot",
    "plot_volume_source_estimates",
    # Show several evoked data or dipoles in one plot
    "plot_dipole_amplitudes",
    "plot_dipole_locations",
    "plot_evoked_topo",
    # Have more parameters
    "VolVectorSourceEstimate.plot_3d",
    "plot_raw_psd",
    "plot_sensors",
}

# Set by mne-nodes, or only useful in code
_REMOVED = {
    "show",
    "block",
    "verbose",
    "axes",
    "ax",
    "fig",
    "figure",
    "figure_class",
    "fig_name",
    "fig_number",
    "subjects_dir",
    "cnorm",
    "epoch_colors",
    "bg_img",
}

# Values which the generated nodes take from other nodes, as they can be objects
_VALUES = {
    "cmap": {"gui": "StringGui"},
    "colormap": {"gui": "StringGui"},
    "mask_cmap": {"gui": "StringGui"},
    "contours": {"types": ["int", "array"], "gui": "MultiTypeGui"},
    "sphere": {"types": ["float", "array", "str"], "gui": "MultiTypeGui"},
    "estimate": {"gui": "ComboGui", "options": ["power", "amplitude"]},
    "opacity": {"gui": "FloatGui"},
    "timefreqs": {"gui": "ListGui"},
    "surfaces": {"types": ["str", "list", "dict"], "gui": "MultiTypeGui"},
}

# Parameters whose values are results of other nodes
_INPUTS = {
    "ICA.plot_scores": {"scores": ["scores"]},
    "plot_bridged_electrodes": {"ed_matrix": ["ed_matrix"]},
    "plot_ch_adjacency": {"ch_names": ["ch_names"]},
}

# Values of parameters needed to draw into the 3D figure of another plot
# The time viewer marks peaks with spheres of 4.5 mm, which would be 4.5 m here.
_NO_VIEWER = {"time_viewer": [False]}
# Inflated surfaces would not match the positions of the other plot.
_BRAIN = {"surface": ["white", "pial", "orig", "smoothwm"], **_NO_VIEWER}
_FIGURE_PARAMETERS = {
    "Dipole.plot_locations": {"mode": ["arrow", "sphere"]},
    "SourceEstimate.plot": _BRAIN,
    "VectorSourceEstimate.plot": _NO_VIEWER,
    "VolSourceEstimate.plot_3d": _BRAIN,
}
# Further arguments for this. Brains are in mm by default, but other plots in m.
_METERS = {"brain_kwargs": {"units": "m"}}
_FIGURE_ARGUMENTS = {
    "SourceEstimate.plot": _METERS,
    "VectorSourceEstimate.plot": _METERS,
    "VolSourceEstimate.plot_3d": _METERS,
}

# Inputs which only label the plot
_LABELS = {"Epochs.plot_drop_log": {"subject"}}

# Data shown together in one plot
_COMBINED = {"plot_compare_evokeds": ("all_conditions", "all_routes")}

# Parameters shown at once, others belong to "More parameters"
_MAIN = {
    "average",
    "band",
    "bands",
    "baseline",
    "ch_type",
    "clim",
    "colormap",
    "combine",
    "dB",
    "duration",
    "exclude",
    "fmax",
    "fmin",
    "gfp",
    "hemi",
    "initial_time",
    "kind",
    "method",
    "mode",
    "n_channels",
    "n_epochs",
    "orientation",
    "picks",
    "scalings",
    "sigma",
    "spatial_colors",
    "start",
    "stop",
    "surface",
    "surfaces",
    "time",
    "times",
    "tmax",
    "tmin",
    "views",
    "vlim",
}
# Views with fewer parameters show all of them.
_FEW_PARAMETERS = 6


def _title(name: str) -> str:
    """Return the title of a view, for new functions from their name."""
    if name in TITLES:
        return TITLES[name]
    words = re.sub(r"^plot_?", "", name.rsplit(".", 1)[-1]).replace("_", " ")
    return words.capitalize() or "Plot"


def _wrapped_functions(config: dict[str, Any]) -> dict[str, str]:
    """Map plot functions to the methods which only call them."""
    functions = [
        n for n in config if n.startswith("plot_") and not config[n]["class_name"]
    ]
    wrapped = {}
    for name, meta in config.items():
        if not meta["class_name"] or ".plot" not in name:
            continue
        source = inspect.getsource(inspect.unwrap(resolve_function_object(meta, name)))
        for function in functions:
            if re.search(rf"\b{function}\(", source):
                wrapped.setdefault(function, name)
    return wrapped


def _view(name: str, meta: dict[str, Any], argument: str) -> dict[str, Any]:
    """Return the metadata of a view from that of the generated node."""
    signature = inspect.signature(resolve_function_object(meta, name)).parameters
    inputs, parameters = {}, {}
    known_inputs = _INPUTS.get(name, {})
    figure = {}
    for port, port_meta in meta["inputs"].items():
        if port in ("fig", "figure") and "figure3d" in port_meta["accepted_ports"]:
            # It is connected to the input for the data.
            figure[port] = {**deepcopy(port_meta), "shared_with": DATA}
            continue
        if port in _REMOVED | _LABELS.get(name, set()) or port == argument:
            continue
        if port not in _VALUES:
            inputs[port] = deepcopy(port_meta)
            continue
        default = signature[port].default
        parameters[port] = {
            **deepcopy(_VALUES[port]),
            "default": default,
            "none_select": default is None,
        }
    for parameter, parameter_meta in meta["parameters"].items():
        if parameter in known_inputs:
            optional = signature[parameter].default is not inspect.Parameter.empty
            inputs[parameter] = {
                "accepted_ports": known_inputs[parameter],
                "optional": optional,
            }
        elif parameter not in _REMOVED and parameter != argument:
            parameters[parameter] = deepcopy(parameter_meta)
    # In the order of the function
    parameters = {key: parameters[key] for key in signature if key in parameters}
    if len(parameters) > _FEW_PARAMETERS and not _MAIN.isdisjoint(parameters):
        for parameter, parameter_meta in parameters.items():
            if parameter not in _MAIN:
                parameter_meta["advanced"] = True
    for parameter_meta in parameters.values():
        if "callable" in parameter_meta.get("types", []):
            # The first type is shown for None, writing code is rarely needed.
            parameter_meta["types"].sort(key=lambda name: name == "callable")
    data = {"optional": False, **dict.fromkeys(_COMBINED.get(name, ()), True)}
    view = {
        "title": _title(name),
        "module_name": meta["module_name"],
        "callable_name": name,
        "inputs": {DATA: data, **inputs, **figure},
        "parameters": parameters,
    }
    if name in _FIGURE_PARAMETERS:
        view["figure_parameters"] = _FIGURE_PARAMETERS[name]
    if name in _FIGURE_ARGUMENTS:
        view["figure_arguments"] = _FIGURE_ARGUMENTS[name]
    if meta["class_name"] is None:
        view["argument"] = argument
    return view


def plot_registry(config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return the views of the plot node and the plot functions without one.

    ``config`` has the generated nodes. The registry has the types of data with
    their views (``types``), the names of classes without views (``other``), the
    metadata of the views (``views``) and the nodes fully replaced by views (``covered``)
    as ``module:name``.
    """
    plots = {
        name: meta
        for name, meta in config.items()
        if re.search(r"(^|\.)plot", name) and name not in _NO_VIEWS
    }
    types = deepcopy(TYPES)
    listed = {name for kind in types.values() for name in kind.classes}
    for meta in plots.values():
        if (name := meta["class_name"]) and name not in listed:
            listed.add(name)
            types[name.lower()] = PlotType(name, (name,))
    replaced = {**_wrapped_functions(plots), **_SAME_VIEWS}
    views, kinds = {}, {}
    order = list(TITLES)
    for kind, plot_type in types.items():
        methods = {}
        found = {}
        for class_name in plot_type.classes:
            for name, meta in plots.items():
                if meta["class_name"] != class_name:
                    continue
                method = name.rsplit(".", 1)[-1]
                own = name in TITLES or method not in methods
                if name in _SAME_VIEWS or not own:
                    replaced.setdefault(name, methods.get(method))
                    continue
                methods.setdefault(method, name)
                found[name] = _view(name, meta, class_name.lower())
        for name, argument in plot_type.functions.items():
            if name in plots:
                # A function can show several types of data.
                shared = sum(name in t.functions for t in types.values()) > 1
                view = f"{name}:{kind}" if shared else name
                found[view] = _view(name, plots[name], argument)
        if not found:
            continue
        ranks = {
            view: order.index(meta["callable_name"])
            if meta["callable_name"] in TITLES
            else len(order)
            for view, meta in found.items()
        }
        ids = sorted(found, key=lambda view: (ranks[view], view))
        views.update({view: found[view] for view in ids})
        classes = [name.lower() for name in plot_type.classes]
        kinds[kind] = {
            "label": plot_type.label,
            "ports": list(dict.fromkeys([*plot_type.ports, *classes])),
            "views": ids,
        }
    shown = {view["callable_name"] for view in views.values()}
    with_view = {name for name in plots if name in shown or replaced.get(name) in shown}
    covered = with_view - _PARTLY_COVERED
    # Classes are nodes themselves, or have methods as nodes.
    names = {meta["class_name"] or name for name, meta in config.items()}
    classes = {name.lower() for name in names if name[:1].isupper()}
    known = {port for kind in kinds.values() for port in kind["ports"]}
    registry = {
        "mne_version": mne.__version__,
        "types": kinds,
        "other": sorted((classes | _OTHER_CLASSES) - known),
        "views": compact_plugin_config(views, versioned=False),
        "covered": sorted(f"{plots[name]['module_name']}:{name}" for name in covered),
    }
    return registry, sorted(set(plots) - with_view)
