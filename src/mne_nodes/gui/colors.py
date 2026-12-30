"""Datatype colors shared by ports, pipes, nodes and the input node's tabs.

Datatypes are grouped, e.g. ``raw`` and ``eeg`` both belong to "Raw". Each
group has a muted default color that users can change with the
``datatype_colors`` setting. Unknown or ambiguous datatypes keep the neutral
colors of the theme.
"""

from collections.abc import Iterable

from mne_nodes.backend.settings import Settings

DATATYPE_GROUPS: dict[str, tuple[str, ...]] = {
    "Raw": ("raw", "baseraw", "eeg", "meg", "ieeg", "nirs", "emptyroom", "raw_er"),
    "Events and info": ("info", "event_id", "events", "annotations", "metadata"),
    "Epochs": ("epochs", "baseepochs", "epochsarray", "epo"),
    "Evoked": ("evoked", "evokeds", "evokedarray", "ave"),
    "ICA and SSP": ("ica", "icas", "projs", "ssp", "proj"),
    "Covariance": ("covariance", "cov", "noise_cov", "data_cov", "csd"),
    "Spectra": (
        "crossspectraldensity",
        "averagetfr",
        "averagetfrarray",
        "rawtfr",
        "epochstfr",
        "epochstfrarray",
        "tfr",
        "power",
        "spectrum",
        "psd",
        "epochsspectrum",
    ),
    "Anatomy": (
        "subject",
        "subjects",
        "anat",
        "mri",
        "t1w",
        "t2w",
        "bem",
        "bemsolution",
        "bemmodel",
        "conductor_model",
        "sourcespaces",
        "source_spaces",
        "src",
    ),
    "Forward and inverse": (
        "trans",
        "transform",
        "forward",
        "fwd",
        "inverseoperator",
        "inverse_operator",
        "inv",
    ),
    "Source estimates": (
        "sourceestimate",
        "source_estimate",
        "stc",
        "stcs",
        "volsourceestimate",
        "vectorsourceestimate",
        "volvectorsourceestimate",
        "mixedsourceestimate",
        "mixedvectorsourceestimate",
        "sourcemorph",
        "source_morph",
        "morph",
        "labels",
        "label",
    ),
    "Groups": ("groups",),
}

# Muted hues of similar lightness, so that no datatype dominates.
DEFAULT_DATATYPE_COLORS: dict[str, str] = {
    "Raw": "#3fa7a0",
    "Events and info": "#8792a6",
    "Epochs": "#4f8fd6",
    "Evoked": "#8b7bd6",
    "ICA and SSP": "#c9a23f",
    "Covariance": "#b78a62",
    "Spectra": "#cf719a",
    "Anatomy": "#71a85b",
    "Forward and inverse": "#d6834a",
    "Source estimates": "#d0605c",
    "Groups": "#b565c4",
}

DATATYPE_GROUP_OF: dict[str, str] = {
    datatype: group
    for group, datatypes in DATATYPE_GROUPS.items()
    for datatype in datatypes
}


def datatype_colors() -> dict[str, str]:
    """Return the color of each datatype group, with the user's choices."""
    colors = dict(DEFAULT_DATATYPE_COLORS)
    custom = Settings().get("datatype_colors") or {}
    colors.update({group: color for group, color in custom.items() if group in colors})
    return colors


_colors_cache: dict[str, str] = {}


def refresh_datatype_colors() -> None:
    """Read the datatype colors again, e.g. after the setting changed."""
    _colors_cache.clear()
    _colors_cache.update(datatype_colors())


def datatype_group(datatype: str, accepted_datatypes: Iterable[str] = ()) -> str | None:
    """Return the group of a datatype or of aliases in one unambiguous group."""
    group = DATATYPE_GROUP_OF.get(datatype.lower())
    if group is not None:
        return group
    groups = {
        DATATYPE_GROUP_OF[alias.lower()]
        for alias in accepted_datatypes
        if alias.lower() in DATATYPE_GROUP_OF
    }
    return groups.pop() if len(groups) == 1 else None


def datatype_color(datatype: str, accepted_datatypes: Iterable[str] = ()) -> str | None:
    """Return the color of a datatype, or None if its group is unknown."""
    group = datatype_group(datatype, accepted_datatypes)
    if group is None:
        return None
    if not _colors_cache:
        refresh_datatype_colors()
    return _colors_cache[group]


_DATATYPE_ORDER = {datatype: index for index, datatype in enumerate(DATATYPE_GROUP_OF)}


def datatype_order(datatype: str) -> int:
    """Sort key ordering datatypes by their group, unknown datatypes last."""
    return _DATATYPE_ORDER.get(datatype.lower(), len(_DATATYPE_ORDER))
