import json
import math
import os
import sys
from ast import literal_eval
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import ijson
import numpy as np
from rich.console import Console
from rich.markup import escape
from rich.progress import Progress

from mne_nodes.backend import process_log


def encode_tuples(input_dict: dict[str, Any]) -> dict[str, Any]:
    """Encode tuples in a dictionary, because JSON does not recognize them."""
    encoded_dict = input_dict.copy()
    for key, value in input_dict.items():
        if isinstance(value, dict):
            encoded_dict[key] = encode_tuples(value)
        else:
            if isinstance(value, tuple):
                encoded_dict[key] = {"tuple_type": value}

    return encoded_dict


datetime_format = "%d.%m.%Y %H:%M:%S"
date_format = "%d.%m.%Y"
time_format = "%H:%M:%S"


class TypedJSONEncoder(json.JSONEncoder):
    """Custom JSON Encoder to handle specific types like numpy arrays,
    datetime, etc. Dictionaries are expected to have string-keys."""

    def default(self, o: Any) -> Any:
        # Imported on demand, because pandas would delay the splash screen.
        pd = sys.modules.get("pandas")
        match o:
            case o if isinstance(o, np.integer):
                return int(o)
            case o if isinstance(o, np.floating):
                return float(o)
            case o if isinstance(o, np.ndarray):
                return {"numpy_array_type": o.tolist()}
            case o if pd is not None and isinstance(o, pd.DataFrame):
                return {
                    "dataframe_type": {
                        "columns": o.columns.tolist(),
                        "data": o.values.tolist(),
                        "index": o.index.tolist(),
                    }
                }
            case datetime():
                return {"datetime_type": o.strftime(datetime_format)}
            case time():
                return {"time_type": o.strftime(time_format)}
            case date():
                return {"date_type": o.strftime(date_format)}
            case set():
                return {"set_type": list(o)}
            case Path():
                return {"path_type": str(o)}
            case slice():
                return {
                    "slice_type": {"start": o.start, "stop": o.stop, "step": o.step}
                }
            case _:
                return super().default(o)

    @staticmethod
    def sanitize_special_floats(obj):
        """Recursively replace inf, -inf, and nan with typed dict sentinels."""
        if isinstance(obj, float):
            if math.isinf(obj):
                return {"special_float_type": "Infinity" if obj > 0 else "-Infinity"}
            if math.isnan(obj):
                return {"special_float_type": "NaN"}
            return obj

        elif isinstance(obj, dict):
            return {
                k: TypedJSONEncoder.sanitize_special_floats(v) for k, v in obj.items()
            }

        elif isinstance(obj, (list, tuple, set)):
            return [TypedJSONEncoder.sanitize_special_floats(v) for v in obj]

        return obj

    def encode(self, o: Any) -> str:
        # Also encode tuples (not captured by default())
        new_o = encode_tuples(o)
        new_o = self.sanitize_special_floats(new_o)
        return super().encode(new_o)

    def iterencode(self, o: Any, _one_shot: bool = False) -> Iterator[str]:
        # Also encode tuples (not captured by default())
        new_o = encode_tuples(o)
        new_o = self.sanitize_special_floats(new_o)
        return super().iterencode(new_o, _one_shot=_one_shot)


def type_json_hook(obj: dict[str, Any]) -> Any:
    # Convert keys if converted to string by json
    new_obj = {}
    for key, value in obj.items():
        if key.isidentifier() and key not in ("True", "False", "None"):
            # Most keys are names, for which parsing would be slow.
            literal_key = key
        else:
            try:
                literal_key = literal_eval(key)
            except (SyntaxError, ValueError):
                literal_key = key
        new_obj[literal_key] = value
    # Match type specifiers
    match new_obj:
        case {"special_float_type": "Infinity"}:
            return math.inf
        case {"special_float_type": "-Infinity"}:
            return -math.inf
        case {"special_float_type": "NaN"}:
            return math.nan
        case {"numpy_array_type": value}:
            return np.asarray(value)
        case {"datetime_type": value}:
            return datetime.strptime(value, datetime_format).replace(tzinfo=UTC)
        case {"date_type": value}:
            return datetime.strptime(value, date_format).replace(tzinfo=UTC).date()
        case {"time_type": value}:
            return datetime.strptime(value, time_format).replace(tzinfo=UTC).time()
        case {"tuple_type": value}:
            return tuple(value)
        case {"set_type": value}:
            return set(value)
        case {"path_type": value}:
            return Path(value)
        case {"slice_type": value}:
            return slice(value["start"], value["stop"], value["step"])
        case {"dataframe_type": value}:
            import pandas as pd

            return pd.DataFrame(
                data=value["data"], columns=value["columns"], index=value["index"]
            )
        case _:
            return new_obj


def load_json_progress(
    file_path: os.PathLike | str, progress_callback: Callable[[int], None]
) -> dict:
    """
    Load nested JSON using ijson, calling object_hook for each completed dict.

    Parameters
    ----------
    path : str
        JSON file path.
    progress_callback : callable
        Receives int when the percentage changes (assumes max value is 100).

    Returns
    -------
    dict or list
        Fully reconstructed JSON structure.
    """
    path = Path(file_path)
    file_size = max(path.stat().st_size, 1)

    with path.open("rb") as f:
        # Keep native JSON float behavior (float), not Decimal.
        parser = ijson.parse(f, use_float=True)

        stack = []
        current_key = None
        root = {}
        last_percentage = -1

        def _attach_to_parent(value: Any, key: Any) -> None:
            nonlocal root
            if not stack:
                root = value
                return

            parent = stack[-1]["value"]
            if isinstance(parent, list):
                parent.append(value)
            else:
                parent[key] = value

        for _, event, value in parser:
            percentage = int(f.tell() / file_size * 100)
            if percentage != last_percentage:
                progress_callback(percentage)
                last_percentage = percentage

            if event == "start_map":
                stack.append({"value": {}, "key": current_key})
                current_key = None

            elif event == "end_map":
                frame = stack.pop()
                obj = type_json_hook(frame["value"])
                _attach_to_parent(obj, frame["key"])
                current_key = None

            elif event == "start_array":
                stack.append({"value": [], "key": current_key})
                current_key = None

            elif event == "end_array":
                frame = stack.pop()
                _attach_to_parent(frame["value"], frame["key"])
                current_key = None

            elif event == "map_key":
                current_key = value

            else:
                # scalar value
                if not stack:
                    root = value
                else:
                    parent = stack[-1]["value"]
                    if isinstance(parent, list):
                        parent.append(value)
                    else:
                        parent[current_key] = value
                current_key = None

        if last_percentage != 100:
            progress_callback(100)
        return root


def load_json_ui(file_path, parent=None) -> dict:
    """Load a JSON file in a UI-response worker with status-bar progress.

    Parameters
    ----------
    file_path : str
        Path to the JSON file.

    Returns
    -------
    dict or list
        The loaded JSON data.
    """
    from mne_nodes.gui.background_task import BackgroundTask

    def read(worker_signals=None):
        if worker_signals is not None:
            worker_signals.pgbar_max.emit(100)
        return load_json_progress(
            file_path,
            worker_signals.pgbar_n.emit
            if worker_signals is not None
            else lambda value: None,
        )

    return BackgroundTask.run(
        parent, read, title=f"Loading JSON: {Path(file_path).name}"
    )


def load_json_console(file_path: os.PathLike) -> dict:
    """
    Load a JSON file with Rich progress output.

    GUI-captured output uses ANSI rendering, not the legacy Win32 console API.

    Parameters
    ----------
    file_path : os.PathLike
        Path to the JSON file.
    """
    gui_console = os.environ.get("MNE_NODES_GUI_CONSOLE") == "1"
    with Progress(
        console=Console(
            stderr=True,
            force_terminal=True if gui_console else None,
            legacy_windows=False if gui_console else None,
        ),
        disable=process_log.is_quiet() or process_log.is_status_shown(),
        redirect_stdout=False,
        redirect_stderr=False,
    ) as progress:
        task = progress.add_task(
            escape(f"Loading JSON file '{Path(file_path).name}'..."), total=100
        )
        return load_json_progress(
            file_path, lambda value: progress.update(task, completed=value)
        )


def load_json(file_path: os.PathLike | str, no_gui: bool = False) -> dict:
    from mne_nodes import gui_mode

    if gui_mode and not no_gui:
        return load_json_ui(file_path)
    else:
        return load_json_console(file_path)
