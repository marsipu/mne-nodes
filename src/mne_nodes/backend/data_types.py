"""Data types of node ports, which decide what can be connected.

A port can name the data types it provides or accepts in ``types``, e.g.
``["raw", "epochs", "evoked"]`` for an argument ``inst``. Types are the names of
classes in lower case, ``array`` for NumPy arrays and the port name for other
values, e.g. ``chpi_locs`` for a dict. Two ports with types can be connected if
they have one in common. Ports without types are matched by their names and
``accepted_ports``. The type ``any`` fits to everything.

An output can be ``same_as`` an input, e.g. of a function returning the kind of
data it gets. Its type is then the type of the data connected to this input.
"""

from typing import Any

# The type of ports for data of any type
ANY = "any"

# Classes with the same kind of data, named after their most common one
CLASS_TYPES = {
    **dict.fromkeys(("raw", "baseraw", "rawarray", "rawkit", "rawfif"), "raw"),
    **dict.fromkeys(("epochs", "baseepochs", "epochsarray", "epochsfif"), "epochs"),
    "_basesourceestimate": "stc",
    **dict.fromkeys(("nifti1image", "mghimage", "spatialimage"), "spatialimage"),
    **dict.fromkeys(
        ("coo_array", "csr_array", "coo_matrix", "csr_matrix", "spmatrix"), "sparse"
    ),
}

# The types of ports with common names, also of ports without ``types``
NAMED_TYPES = {
    **dict.fromkeys(
        ("raw", "eeg", "meg", "ieeg", "nirs", "emptyroom", "raw_er"), ("raw",)
    ),
    **dict.fromkeys(("epochs", "epo"), ("epochs",)),
    **dict.fromkeys(("evoked", "ave"), ("evoked",)),
    "evokeds": ("evoked", "evokeds"),
    "inst": ("raw", "epochs", "evoked"),
    "events": ("events",),
    "event_id": ("event_id",),
    "info": ("info",),
    "annotations": ("annotations",),
    "ica": ("ica",),
    "proj": ("projection",),
    "projs": ("projections", "projection"),
    **dict.fromkeys(("cov", "noise_cov", "data_cov", "covariance"), ("covariance",)),
    **dict.fromkeys(("csd", "noise_csd"), ("crossspectraldensity",)),
    **dict.fromkeys(("tfr", "power"), ("averagetfr", "epochstfr", "rawtfr")),
    **dict.fromkeys(("spectrum", "psd"), ("spectrum", "epochsspectrum")),
    "montage": ("digmontage",),
    **dict.fromkeys(("trans", "transform"), ("transform",)),
    **dict.fromkeys(("src", "source_spaces", "sourcespaces"), ("sourcespaces",)),
    **dict.fromkeys(("bem", "conductor_model", "bem_solution"), ("conductormodel",)),
    **dict.fromkeys(("fwd", "forward"), ("forward",)),
    **dict.fromkeys(("inv", "inverse_operator"), ("inverseoperator",)),
    **dict.fromkeys(("stc", "source_estimate"), ("stc",)),
    "stcs": ("stc", "stcs"),
    **dict.fromkeys(("morph", "source_morph"), ("sourcemorph",)),
    "label": ("label",),
    "labels": ("labels", "label"),
    "dipole": ("dipole",),
    "dipoles": ("dipoles", "dipole"),
}


def ports_match(
    output: str, output_meta: dict[str, Any], input_: str, input_meta: dict[str, Any]
) -> bool:
    """Return whether an output of a node can be connected to an input.

    Parameters
    ----------
    output, input_ : str
        The names of the ports.
    output_meta, input_meta : dict
        Their metadata, of which ``types`` and ``accepted_ports`` are used.
    """
    ports = [(output, output_meta), (input_, input_meta)]
    typed = [(name, meta) for name, meta in ports if meta.get("types")]
    if any(ANY in meta["types"] for _, meta in typed):
        return True
    if len(typed) == 2:
        return not set(output_meta["types"]).isdisjoint(input_meta["types"])
    if input_meta.get("accepts_any"):
        # E.g. the contents of a report
        return True
    if any(
        not meta.get("accepted_ports") for _, meta in ports if not meta.get("types")
    ):
        # Without any restriction
        return True
    if not typed:
        return (
            output in input_meta["accepted_ports"]
            or input_ in output_meta["accepted_ports"]
        )
    name, meta = typed[0]
    other, other_meta = next(port for port in ports if not port[1].get("types"))
    accepted = {other, *other_meta["accepted_ports"]}
    types = {kind for port in accepted for kind in named_types(port)}
    if name in accepted or not types.isdisjoint(meta["types"]):
        return True
    return other.lower() not in NAMED_TYPES and other in meta.get("accepted_ports", [])


def named_types(name: str) -> tuple[str, ...]:
    """Return the data types a port name stands for."""
    return NAMED_TYPES.get(name.lower(), (CLASS_TYPES.get(name.lower(), name.lower()),))


def output_types(meta: dict[str, Any], input_types: dict[str, list]) -> list[str]:
    """Return the data types of an output, the most specific one first.

    ``input_types`` are the types of the data connected to the inputs. The list
    is empty if the type isn't known, e.g. of the same type as an input without
    connection.
    """
    if meta.get("same_as"):
        return list(input_types.get(meta["same_as"]) or [])
    return known_types(meta.get("types") or [])


def known_types(types: list[str]) -> list[str]:
    """Return data types without ``any``, which tells nothing about the data."""
    return [kind for kind in types if kind != ANY]


def list_type(data_type: str) -> str:
    """Return the data type of a list, e.g. ``labels`` for a list of labels."""
    return f"{data_type}{'_list' if data_type.endswith('s') else 's'}"
