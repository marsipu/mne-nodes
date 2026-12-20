"""Shared helpers for mapping original recordings to BIDS entities."""

import logging
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class BIDSRecording:
    """BIDS labels for an original recording."""

    name: str
    subject: str
    task: str = "task"
    session: str = ""
    run: str = ""


def digitizations_match(
    first: Sequence[Mapping[str, Any]] | None,
    second: Sequence[Mapping[str, Any]] | None,
) -> bool:
    """Compare ordered digitization points within one micrometre."""
    if not first or not second or len(first) != len(second):
        return False
    return all(
        all(left[key] == right[key] for key in ("kind", "ident", "coord_frame"))
        and np.allclose(left["r"], right["r"], rtol=0, atol=1e-6)
        for left, right in zip(first, second)
    )


def bids_label(name: str, default: str = "label") -> str:
    """Return a name as BIDS label in camel case, e.g. ``testFilter1``."""
    parts = [part for part in re.split(r"[^a-zA-Z0-9]+", name) if part] or [default]
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def validate_bids_label(value: str, label: str, optional: bool = False) -> None:
    """Validate an ASCII BIDS entity label."""
    if optional and not value:
        return
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9]+", value) is None:
        raise ValueError(f"{label} must contain only ASCII letters and digits.")


def convert_run_labels(recordings: Sequence[BIDSRecording]) -> None:
    """Map nonnumeric runs to unused positive integers within each entity group."""
    groups = defaultdict(list)
    for recording in recordings:
        validate_bids_label(recording.run, "run", optional=True)
        groups[(recording.subject, recording.session, recording.task)].append(recording)
    for group in groups.values():
        used = {int(recording.run) for recording in group if recording.run.isdigit()}
        labels = sorted(
            {
                recording.run
                for recording in group
                if recording.run and not recording.run.isdigit()
            }
        )
        mapping = {}
        number = 1
        for label in labels:
            while number in used:
                number += 1
            mapping[label] = str(number)
            number += 1
        for recording in group:
            recording.run = mapping.get(recording.run, recording.run)


def coordinate_acquisitions(
    entries: Sequence[tuple[str, str, str]], infos: Mapping[str, Mapping[str, Any]]
) -> dict[str, str]:
    """Separate distinct digitizations sharing a participant and session."""
    groups = defaultdict(list)
    for name, subject, session in entries:
        groups[(subject, session)].append(name)
    acquisitions = {}
    for names in groups.values():
        setups = {}
        for name in sorted(names):
            dig = infos[name]["dig"] or []
            signature = tuple(
                (
                    int(point["kind"]),
                    int(point["ident"]),
                    int(point["coord_frame"]),
                    tuple(float(value) for value in point["r"]),
                )
                for point in dig
            )
            setups.setdefault(signature, []).append(name)
        if len(setups) > 1:
            for index, setup_names in enumerate(setups.values(), 1):
                for name in setup_names:
                    acquisitions[name] = f"coords{index:02}"
    return acquisitions


def recordings_from_pattern(
    recordings: Sequence[BIDSRecording], pattern: str
) -> tuple[list[BIDSRecording], list[str], set[str]]:
    """Return matched recording copies, unmatched names and captured entities."""
    entities = ("subject", "session", "task", "run")
    if not pattern.strip():
        raise ValueError("Enter a filename pattern.")
    for entity in entities:
        pattern = pattern.replace("{" + entity + "}", f"(?P<{entity}>[A-Za-z0-9]+)")
    try:
        regex = re.compile(pattern)
    except re.error as error:
        raise ValueError(f"Invalid filename pattern: {error}") from error
    unknown = set(regex.groupindex) - set(entities)
    if unknown:
        raise ValueError(f"Unknown BIDS groups: {', '.join(sorted(unknown))}.")
    if not regex.groupindex:
        raise ValueError("Include at least one subject, session, task or run group.")
    derived = []
    unmatched = []
    for recording in recordings:
        match = regex.fullmatch(recording.name)
        if match is None:
            unmatched.append(recording.name)
        else:
            derived.append(
                replace(
                    recording,
                    **{
                        entity: value or ""
                        for entity, value in match.groupdict().items()
                    },
                )
            )
    if not derived:
        raise ValueError(f"Pattern did not match: {', '.join(unmatched)}.")
    return derived, unmatched, set(regex.groupindex)


def infer_bids_sessions(
    recordings: Sequence[BIDSRecording], infos: Mapping[str, Mapping[str, Any]]
) -> list[BIDSRecording]:
    """Fill blank sessions per subject using digitization, then recording dates."""
    derived = [replace(recording) for recording in recordings]
    subjects = defaultdict(list)
    for recording in derived:
        subjects[recording.subject].append(recording)
    for subject, members in subjects.items():
        if all(recording.session for recording in members):
            continue
        groups = []
        ordered = sorted(members, key=lambda recording: recording.name)
        for recording in ordered:
            dig = infos[recording.name]["dig"]
            if not dig:
                continue
            matches = [
                group
                for group in groups
                if digitizations_match(dig, infos[group[0].name]["dig"])
            ]
            if len(matches) > 1:
                raise ValueError(
                    f"Ambiguous digitization session for {recording.name}."
                )
            if matches:
                matches[0].append(recording)
            else:
                groups.append([recording])
        for recording in ordered:
            info = infos[recording.name]
            if info["dig"]:
                continue
            date = info["meas_date"]
            if date is None:
                if not recording.session:
                    raise ValueError(
                        f"Cannot infer session for {recording.name}: no digitization "
                        "or measurement date. Supply a session label."
                    )
                continue
            matches = [
                group
                for group in groups
                if any(
                    infos[item.name]["meas_date"] is not None
                    and infos[item.name]["meas_date"].date() == date.date()
                    for item in group
                )
            ]
            if len(matches) > 1:
                if not recording.session:
                    raise ValueError(
                        f"Multiple digitization sessions on the measurement date of "
                        f"{recording.name}. Supply a session label."
                    )
                continue
            if matches:
                matches[0].append(recording)
            else:
                groups.append([recording])
        used = {recording.session for recording in members if recording.session}
        number = 1
        for group in groups:
            missing = [recording for recording in group if not recording.session]
            if not missing:
                continue
            labels = {recording.session for recording in group if recording.session}
            if len(labels) > 1:
                raise ValueError(
                    f"Conflicting supplied sessions for subject {subject}; "
                    "supply sessions for the remaining recordings."
                )
            if labels:
                label = labels.pop()
            else:
                while f"{number:02}" in used:
                    number += 1
                label = f"{number:02}"
                used.add(label)
            for recording in missing:
                recording.session = label
                logger.info("Inferred BIDS session %s for %s", label, recording.name)
    return derived
