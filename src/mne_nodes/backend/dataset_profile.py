"""The settings mne-nodes keeps with a BIDS dataset, its dataset profile.

Input selections, conditions, the conditions each node selects, custom groups
and FreeSurfer-subject mappings depend on the recordings of a dataset, not on a
pipeline. They are stored with the dataset in ``code/mne-nodes/dataset.json``,
so that they travel with it and stay the same for every pipeline used with it.
BIDS leaves the ``code`` folder to tools and doesn't validate its contents. The
recordings themselves are never changed. If the dataset can't be written, the
user chooses another code folder for them. The file stores::

    {
        "format_version": 1,
        "conditions": [...],  # see conditions.py
        "custom_groups": {"group": ["sub-01_task-a_eeg.vhdr"]},
        "coreg_subjects": {"sub-01_task-a_eeg.vhdr": "fsaverage"},
        "selected_inputs": {"eeg": ["sub-01_task-a_eeg.vhdr"]},
        "condition_choices": {"<node>": {"<parameter>": ["left"]}},
    }

Pipeline files of earlier versions stored these settings themselves. They are
moved to the profile of their dataset when the pipeline is opened with it.
"""

import json
import os
from pathlib import Path
from typing import Any

PROFILE_FORMAT_VERSION = 1
PROFILE_NAME = "dataset.json"
# Settings older pipeline files stored themselves
DATASET_KEYS = ("conditions", "custom_groups", "coreg_subjects", "selected_inputs")


def profile_path(bids_root: str | os.PathLike) -> Path:
    """Return the path of the dataset profile in the code folder of a dataset."""
    return Path(bids_root) / "code" / "mne-nodes" / PROFILE_NAME


def read_profile(folder: str | os.PathLike) -> tuple[dict[str, Any], str | None]:
    """Return the profile in a code folder, empty if it has none.

    The second value is the reason the profile couldn't be read, if so.
    """
    path = Path(folder) / PROFILE_NAME
    if not path.is_file():
        return {}, None
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return {}, str(error)
    if not isinstance(profile, dict):
        return {}, "The file does not contain dataset settings."
    profile.pop("format_version", None)
    return profile, None


def profile_text(profile: dict[str, Any]) -> str:
    """Return the file content of a profile."""
    return json.dumps({"format_version": PROFILE_FORMAT_VERSION, **profile}, indent=4)


def write_profile(folder: str | os.PathLike, profile: dict[str, Any]) -> None:
    """Write the profile to a code folder at once, never leaving it half written.

    Raises ``OSError`` if the folder can't be written, e.g. if it is read-only.
    """
    path = Path(folder) / PROFILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(profile_text(profile), encoding="utf-8")
    os.replace(tmp_path, path)


def merge_legacy_config(
    profile: dict[str, Any], config: dict[str, Any], condition_parameters: dict
) -> bool:
    """Move the dataset settings of an older pipeline config to the profile.

    Settings the profile has already are kept, so that it is never overwritten.
    ``condition_parameters`` names the parameter selecting conditions by node,
    whose values move to the profile too. Returns whether the config changed.
    """
    changed = False
    for key in DATASET_KEYS:
        if key in config:
            value = config.pop(key)
            changed = True
            if value and key not in profile:
                profile[key] = value
    choices = profile.setdefault("condition_choices", {})
    for node, parameter in condition_parameters.items():
        node_parameters = config.get("parameters", {}).get(node, {})
        if parameter in node_parameters:
            value = node_parameters.pop(parameter)
            changed = True
            choices.setdefault(node, {}).setdefault(parameter, value)
    if not choices:
        profile.pop("condition_choices")
    return changed
