"""FreeSurfer subject import and isolated native/WSL execution."""

import json
import os
import pickle
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from inspect import getmodule, unwrap
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory, TemporaryFile
from typing import Any

from mne_nodes import iswin
from mne_nodes.backend.execution import WorkerSignals
from mne_nodes.backend.function_meta import expand_plugin_config
from mne_nodes.backend.plugin_package import plugin_source_is_installed
from mne_nodes.logger import logger

NODES_PATH = Path(__file__).parents[1] / "resources" / "freesurfer_nodes.json"
# Images and surfaces shown in FreeView, with their options
_FREEVIEW_VOLUMES = {
    "mri/T1.mgz": "",
    "mri/aseg.mgz": ":colormap=lut:opacity=0.4:visible=0",
}
_FREEVIEW_SURFACES = {
    "surf/lh.white": ":edgecolor=yellow",
    "surf/rh.white": ":edgecolor=yellow",
    "surf/lh.pial": ":edgecolor=red",
    "surf/rh.pial": ":edgecolor=red",
    "bem/inner_skull.surf": ":color=blue:edgecolor=blue",
    "bem/outer_skull.surf": ":color=cyan:edgecolor=cyan",
    "bem/outer_skin.surf": ":color=255,170,127:edgecolor=255,170,127",
}


def freesurfer_nodes() -> dict[str, dict]:
    """Return the metadata of the built-in FreeSurfer nodes.

    They keep the name of the former plugin ``freesurfer``, so results saved with
    it stay valid.
    """
    nodes = expand_plugin_config(json.loads(NODES_PATH.read_text(encoding="utf-8")))
    return {
        name: {**meta, "plugin": "freesurfer", "builtin": True}
        for name, meta in nodes.items()
    }


def is_freesurfer_subject(path: Path) -> bool:
    """Return whether a folder has the subject structure used by MNE-Nodes."""
    return all((path / name).is_dir() for name in ("mri", "surf", "label"))


def find_freesurfer_subjects(source: Path) -> list[Path]:
    """List subject folders directly inside an existing subjects directory."""
    if not source.is_dir():
        raise NotADirectoryError(
            f"FreeSurfer source directory does not exist: {source}"
        )
    return sorted(
        (path for path in source.iterdir() if is_freesurfer_subject(path)),
        key=lambda path: path.name,
    )


def read_freesurfer_labels(subject: str, subjects_dir: Path) -> dict[str, list]:
    """Read the labels of a subject by parcellation.

    Labels of single ``.label`` files are listed under ``"Other"``. Files that
    cannot be read are left out with a warning.
    """
    import mne

    label_dir = subjects_dir / subject / "label"
    labels = {"Other": []}
    for path in sorted(label_dir.glob("?h.*.label")):
        try:
            labels["Other"].append(mne.read_label(path, subject))
        except (ValueError, OSError) as error:
            logger.warning(f"Label {path.name} could not be read: {error}")
    for parcellation in sorted({p.name[3:-6] for p in label_dir.glob("?h.*.annot")}):
        try:
            labels[parcellation] = mne.read_labels_from_annot(
                subject, parcellation, subjects_dir=subjects_dir, verbose="warning"
            )
        except (ValueError, RuntimeError, OSError) as error:
            logger.warning(f"Parcellation {parcellation} could not be read: {error}")
    return labels


def import_freesurfer_subjects(
    sources: list[Path], destination: Path, worker_signals: WorkerSignals
) -> list[Path]:
    """Copy subjects without overwriting existing data or exposing partial subjects.

    Each subject is staged inside the destination filesystem before being renamed.
    Cancellation takes effect between subjects. Completed subjects are retained if
    a later copy fails; the failed subject's temporary copy is cleaned up.
    """
    if not sources:
        raise ValueError("Select at least one FreeSurfer subject to import.")
    destination = destination.resolve()
    targets = {destination / source.name for source in sources}
    if len(targets) != len(sources):
        raise ValueError("Selected subjects must have unique folder names.")
    for source in sources:
        if not is_freesurfer_subject(source):
            raise ValueError(f"Expected mri, surf and label directories in {source}.")
        resolved = source.resolve()
        if destination.is_relative_to(resolved) or resolved.is_relative_to(destination):
            raise ValueError(f"Source and destination must not overlap: {source}.")
        target = destination / source.name
        if target.exists() or target.is_symlink():
            raise FileExistsError(
                f"Subject already exists: {target}. No existing subjects were replaced."
            )
    destination.mkdir(parents=True, exist_ok=True)
    worker_signals.pgbar_max.emit(len(sources))
    imported = []
    for number, source in enumerate(sources, 1):
        if worker_signals.was_canceled:
            break
        worker_signals.pgbar_text.emit(f"Copying FreeSurfer subject: {source.name}")
        with TemporaryDirectory(
            prefix=".mne-nodes-import-", dir=destination
        ) as staging:
            staged = Path(staging) / source.name
            shutil.copytree(source, staged)
            # Do not publish an incomplete or canceled subject as a usable import.
            if worker_signals.was_canceled:
                break
            target = destination / source.name
            if target.exists() or target.is_symlink():
                raise FileExistsError(f"Subject appeared during import: {target}.")
            staged.rename(target)
        imported.append(target)
        worker_signals.pgbar_n.emit(number)
    return imported


def delete_freesurfer_subjects(
    subjects: list[str],
    subjects_dir: Path,
    *,
    worker_signals: WorkerSignals | None = None,
) -> None:
    """Delete subjects from a subjects directory, but not the targets of links.

    Each subject is moved away first, so that a subject with files in use is kept
    as a whole and no partial subject is left behind.
    """
    paths = [subjects_dir / subject for subject in subjects]
    for path in paths:
        if path.parent != subjects_dir or not is_freesurfer_subject(path):
            raise ValueError(f"Not a FreeSurfer subject: {path}")
    worker_signals = worker_signals or WorkerSignals()
    worker_signals.pgbar_max.emit(len(paths))
    for number, path in enumerate(paths, 1):
        worker_signals.pgbar_text.emit(f"Deleting FreeSurfer subject: {path.name}")
        with TemporaryDirectory(prefix=".mne-nodes-delete-", dir=subjects_dir) as trash:
            path.rename(Path(trash) / path.name)
        worker_signals.pgbar_n.emit(number)


_DISCOVER = r"""
set -e
python=$1
fs=${FREESURFER_HOME:-}
if [ -z "$fs" ]; then
    if command -v recon-all >/dev/null 2>&1; then
        fs=$(cd "$(dirname "$(command -v recon-all)")/.." && pwd -P)
    fi
    if [ -z "$fs" ]; then
        for root in /usr/local/freesurfer /opt/freesurfer /Applications/freesurfer; do
            if [ -f "$root/SetUpFreeSurfer.sh" ]; then
                fs=$root
                break
            fi
            for candidate in "$root"/*; do
                if [ -f "$candidate/SetUpFreeSurfer.sh" ]; then fs=$candidate; fi
            done
            if [ -n "$fs" ]; then break; fi
        done
    fi
fi
if [ ! -f "$fs/SetUpFreeSurfer.sh" ]; then
    echo "FreeSurfer not found. Install FreeSurfer or set FREESURFER_HOME in your shell." >&2
    exit 2
fi
printf '\nMNE_NODES_FS=%s\n' "$fs"
if [ -n "$python" ]; then
    "$python" -c 'import mne' >&2
else
    candidates="$(command -v python 2>/dev/null || true)
$(command -v python3 2>/dev/null || true)"
    if [ -f "$HOME/.conda/environments.txt" ]; then
        while IFS= read -r env; do candidates="$candidates
$env/bin/python"; done < "$HOME/.conda/environments.txt"
    fi
    for root in "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/miniforge3" /opt/conda; do
        candidates="$candidates
$root/bin/python"
        for env in "$root"/envs/*; do candidates="$candidates
$env/bin/python"; done
    done
    while IFS= read -r candidate; do
        if [ -x "$candidate" ] && "$candidate" -c 'import mne' >/dev/null 2>&1; then
            python=$candidate
            break
        fi
    done <<< "$candidates"
fi
printf 'MNE_NODES_PYTHON=%s\n' "$python"
"""

# mri_convert needs a valid license, unlike e.g. mri_info or recon-all -version.
_TEST = r"""
export FREESURFER_HOME=$1
source "$FREESURFER_HOME/SetUpFreeSurfer.sh" >/dev/null 2>&1
for volume in "$FREESURFER_HOME"/subjects/sample-001.mgz \
    "$FREESURFER_HOME"/average/mni305.cor.mgz \
    "$FREESURFER_HOME"/subjects/fsaverage/mri/brainmask.mgz; do
    if [ -f "$volume" ]; then break; fi
done
folder=$(mktemp -d) || exit 1
trap 'rm -rf "$folder"' EXIT
mri_convert "$volume" "$folder/test.mgz" >&2
"""

_SETUP = r"""
set -e
export FREESURFER_HOME=$1
subjects=$2
shift 2
source "$FREESURFER_HOME/SetUpFreeSurfer.sh" >&2
export SUBJECTS_DIR=$subjects
exec "$@"
"""


@dataclass(frozen=True)
class FreeSurferRuntime:
    """Discovered paths in the execution OS, not necessarily the host OS."""

    fs_path: str
    python: str | None
    distribution: str | None = None


@dataclass(frozen=True)
class FreeSurferCheck:
    """A found FreeSurfer and the error of a test command, empty if it works."""

    runtime: FreeSurferRuntime
    error: str = ""


def _wsl_prefix(distribution: str | None) -> list[str]:
    return [
        "wsl.exe",
        *(["--distribution", distribution] if distribution else []),
        "--exec",
    ]


def _capture(command: list[str]) -> str:
    result = subprocess.run(
        command,
        # An interactive bash must not take over the terminal, see stream_subprocess.
        start_new_session=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"FreeSurfer setup failed ({result.returncode}):\n"
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout.strip()


def discover_freesurfer(distribution: str | None = None) -> FreeSurferRuntime:
    """Find FreeSurfer and a Python with MNE from the execution environment.

    Discovery is read-only. The interactive login shell supplies the same
    environment as a terminal, including .bashrc/Conda/FS_LICENSE on WSL.
    Standard installation locations are a fallback, not required settings.
    Linux/macOS use the current interpreter for Python calls.
    """
    prefix = _wsl_prefix(distribution) if iswin else []
    python = "" if iswin else sys.executable
    output = _capture([*prefix, "bash", "-lic", _DISCOVER, "mne-nodes", python])
    fields = dict(re.findall(r"^MNE_NODES_(FS|PYTHON)=(.*)$", output, re.MULTILINE))
    if not fields.get("FS"):
        raise RuntimeError(f"FreeSurfer discovery returned no installation:\n{output}")
    return FreeSurferRuntime(fields["FS"], fields.get("PYTHON") or None, distribution)


def check_freesurfer(distribution: str | None = None) -> FreeSurferCheck:
    """Find FreeSurfer and run a short command, which fails without a license.

    The command converts a volume of FreeSurfer to a temporary file.
    """
    runtime = discover_freesurfer(distribution)
    prefix = _wsl_prefix(distribution) if iswin else []
    try:
        _capture([*prefix, "bash", "-lic", _TEST, "mne-nodes", runtime.fs_path])
    except RuntimeError as error:
        return FreeSurferCheck(runtime, str(error))
    return FreeSurferCheck(runtime)


def _linux_path(value: str | Path, distribution: str | None) -> str:
    text = str(value)
    if PureWindowsPath(text).is_absolute():
        return _capture([*_wsl_prefix(distribution), "wslpath", "-a", "-u", text])
    return text


class ExternalError(RuntimeError):
    """An error of a function or command that ran in its own process.

    ``traceback`` is that of the other process. The traceback of this process only
    shows how mne-nodes started it.
    """

    def __init__(self, error: str, traceback: str = ""):
        super().__init__(f"{traceback}{error}".rstrip())
        self.error = error.rstrip()
        self.traceback = traceback


def stream_subprocess(command: Sequence[str], *, new_session: bool = False) -> None:
    """Stream all merged output and raise on a nonzero exit status.

    With ``new_session``, the command runs without the controlling terminal. An
    interactive bash with a terminal starts job control and stops its whole
    process group, including this process, while that group is in the background,
    e.g. after ``mne-nodes &``. The command's process group is stopped if
    streaming is interrupted, since Ctrl+C in the terminal no longer reaches it.
    """
    new_session = new_session and not iswin
    with subprocess.Popen(
        list(command),
        start_new_session=new_session,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    ) as process:
        if process.stdout is None:
            raise RuntimeError("Subprocess output pipe was not created.")
        try:
            for line in process.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
            returncode = process.wait()
        except BaseException:
            if new_session:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
            raise
    if returncode:
        raise subprocess.CalledProcessError(returncode, list(command))


def run_freesurfer_subprocess(
    command: Sequence[str | Path],
    subjects_dir: str | Path,
    *,
    distribution: str | None = None,
    runtime: FreeSurferRuntime | None = None,
) -> None:
    """Run argv after sourcing FreeSurfer in an isolated bash/WSL child.

    Arguments are never interpolated into shell code or modified in place.
    Windows absolute paths are translated by wslpath, including UNC paths.
    No MNE interpreter is required to run an executable such as recon-all.
    """
    if isinstance(command, (str, bytes)) or not command:
        raise ValueError("Command must be a nonempty argument sequence, not a string.")
    runtime = runtime or discover_freesurfer(distribution=distribution)
    stream_subprocess(
        _freesurfer_command(command, subjects_dir, runtime), new_session=True
    )


def _freesurfer_command(
    command: Sequence[str | Path], subjects_dir: str | Path, runtime: FreeSurferRuntime
) -> list[str]:
    """Return the argv running a command after FreeSurfer was set up."""
    argv = [str(arg) for arg in command]
    directory = str(subjects_dir)
    prefix = []
    if iswin:
        prefix = _wsl_prefix(runtime.distribution)
        directory = _linux_path(directory, runtime.distribution)
        argv = [_linux_path(arg, runtime.distribution) for arg in argv]
    return [
        *prefix,
        "bash",
        "-lic",
        _SETUP,
        "mne-nodes",
        runtime.fs_path,
        directory,
        *argv,
    ]


def freeview_command(
    subject: str, subjects_dir: Path, distribution: str | None = None
) -> list[str]:
    """Return the FreeView command for the existing images of a subject."""
    folder = subjects_dir / subject
    root = _linux_path(subjects_dir, distribution) if iswin else subjects_dir
    command = ["freeview"]
    for flag, files in (("-v", _FREEVIEW_VOLUMES), ("-f", _FREEVIEW_SURFACES)):
        found = [
            f"{root}/{subject}/{name}{options}"
            for name, options in files.items()
            if (folder / name).is_file()
        ]
        if found:
            command += [flag, *found]
    if len(command) == 1:
        raise FileNotFoundError(f"The subject {subject} has no images to show.")
    return command


def start_freeview(
    subject: str, subjects_dir: Path, distribution: str | None = None
) -> subprocess.Popen:
    """Open a subject in FreeView without waiting until its window is closed.

    Raises a RuntimeError with the output if FreeView ends with an error at once.
    """
    runtime = discover_freesurfer(distribution)
    command = _freesurfer_command(
        freeview_command(subject, subjects_dir, distribution), subjects_dir, runtime
    )
    with TemporaryFile("w+", encoding="utf-8", errors="replace") as output:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=not iswin,
            creationflags=subprocess.CREATE_NO_WINDOW if iswin else 0,
        )
        with suppress(subprocess.TimeoutExpired):
            if process.wait(timeout=5):
                output.seek(0)
                raise RuntimeError(
                    f"FreeView could not be opened:\n{output.read().strip()}"
                )
    return process


def run_freesurfer_function(
    function: Callable[..., Any],
    kwargs: dict[str, Any],
    subjects_dir: str | Path,
    *,
    runtime: FreeSurferRuntime,
) -> Any:
    """Execute an importable Python function in the FreeSurfer child environment.

    Trusted, private temporary pickle files preserve MNE/numpy results. The
    Local source modules are made importable in the child. Installed modules
    require compatible child dependencies. Qt objects, closures and live GUI
    state must not be passed.
    """
    from mne_nodes.backend._freesurfer_worker import ERROR_FILE, PathPickler

    function = unwrap(function)
    if "<locals>" in function.__qualname__:
        raise ValueError(
            "FreeSurfer functions must be importable module-level callables."
        )
    if not runtime.python:
        raise RuntimeError(
            "No Python with MNE was found in WSL. Install MNE in a Linux Conda "
            "environment. Activate it in your WSL shell startup to prioritize it."
        )

    def translate(path: str) -> str:
        return _linux_path(path, runtime.distribution) if iswin else path

    def translate_values(value: Any) -> Any:
        if isinstance(value, str) and iswin and PureWindowsPath(value).is_absolute():
            return translate(value)
        # Container subclasses such as MNE Info must retain their pickle protocol.
        if type(value) is dict:
            return {key: translate_values(item) for key, item in value.items()}
        if type(value) in (tuple, list):
            return type(value)(translate_values(item) for item in value)
        return value

    import_root = ""
    source = getattr(getmodule(function), "__file__", None)
    if source is not None:
        source_path = Path(source).resolve()
        if not source_path.is_relative_to(
            Path(sysconfig.get_path("stdlib")).resolve()
        ) and not plugin_source_is_installed(source_path):
            depth = len(function.__module__.split(".")) - 1
            if source_path.stem == "__init__":
                depth += 1
            import_root = translate(str(source_path.parents[depth]))

    worker = Path(__file__).with_name("_freesurfer_worker.py")
    with TemporaryDirectory(prefix="mne-nodes-freesurfer-") as directory:
        request = Path(directory) / "request.pkl"
        response = Path(directory) / "response.pkl"
        with request.open("wb") as stream:
            PathPickler(stream, translate).dump(
                (function.__module__, function.__qualname__, translate_values(kwargs))
            )
        command = [
            runtime.python,
            "-u",
            worker,
            request,
            response,
            "wsl" if iswin else "native",
            import_root,
        ]
        try:
            run_freesurfer_subprocess(command, subjects_dir, runtime=runtime)
        except subprocess.CalledProcessError:
            error_path = response.with_name(ERROR_FILE)
            if not error_path.is_file():
                # E.g. the environment could not be set up or Python crashed.
                raise
            error = json.loads(error_path.read_text(encoding="utf-8"))
            raise ExternalError(**error) from None
        with response.open("rb") as stream:
            return pickle.load(stream)
