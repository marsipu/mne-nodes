"""Standalone child entry point; requires only stdlib plus callable dependencies."""

import importlib
import json
import pickle
import subprocess
import sys
import traceback
from pathlib import Path

ERROR_FILE = "error.json"


class PathPickler(pickle.Pickler):
    """Reconstruct pathlib values using the receiving OS's concrete Path class."""

    def __init__(self, stream, translate):
        super().__init__(stream, protocol=4)
        self.translate = translate

    def reducer_override(self, obj):
        if isinstance(obj, Path):
            return Path, (self.translate(str(obj)),)
        return NotImplemented


def main() -> None:
    """Load a private request, invoke the callable and persist its result."""
    request, response, mode, import_root = sys.argv[1:]
    if import_root:
        sys.path.insert(0, import_root)
    with open(request, "rb") as stream:
        module, qualname, kwargs = pickle.load(stream)
    function = importlib.import_module(module)
    for part in qualname.split("."):
        function = getattr(function, part)
    result = function(**kwargs)

    def translate(path):
        if mode == "wsl":
            return subprocess.check_output(
                ["wslpath", "-a", "-w", path], text=True
            ).strip()
        return path

    with open(response, "wb") as stream:
        PathPickler(stream, translate).dump(result)


def describe_error(error: BaseException) -> dict[str, str]:
    """Return an error and its traceback without the frames of this file."""
    summary = traceback.TracebackException.from_exception(error)
    # The file of this script is not known anymore when Python handles an error.
    # Wrappers of MNE's decorators have no source code to show.
    hidden = (main.__code__.co_filename, "<decorator-gen")
    summary.stack = traceback.StackSummary.from_list(
        [frame for frame in summary.stack if not frame.filename.startswith(hidden)]
    )
    message = "".join(summary.format_exception_only())
    text = "".join(summary.format())
    return {"error": message, "traceback": text.removesuffix(message)}


def save_error(error_type, error, error_traceback) -> None:
    """Save an uncaught error, which the calling process shows."""
    error_path = Path(sys.argv[2]).with_name(ERROR_FILE)
    error_path.write_text(json.dumps(describe_error(error)), encoding="utf-8")


if __name__ == "__main__":
    sys.excepthook = save_error
    main()
