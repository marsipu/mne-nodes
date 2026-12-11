"""Run the smoke test with a frozen MNE-Nodes build.

Usage: ``python development/run_frozen_smoke.py [DIST_DIR]``. The output of each
check is printed, so failures are visible in CI logs.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

DEVELOPMENT_DIR = Path(__file__).resolve().parent


def frozen_executable(dist_dir: Path) -> Path:
    """Return the path of the frozen executable for this platform."""
    if sys.platform == "darwin":
        return dist_dir / "mne-nodes.app" / "Contents" / "MacOS" / "mne-nodes"
    name = "mne-nodes.exe" if sys.platform == "win32" else "mne-nodes"
    return dist_dir / "mne-nodes" / name


def run_check(*command: str, timeout: int = 300) -> str:
    """Run a command, print its output and fail on errors or timeouts."""
    print(f"$ {' '.join(command)}", flush=True)
    # Some bundled packages write log files to the working directory.
    with tempfile.TemporaryDirectory() as cwd:
        try:
            result = subprocess.run(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                # Pipeline runs from MNE-Nodes set this as well.
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            print(exc.stdout, exc.stderr, sep="\n", flush=True)
            sys.exit(f"Command timed out after {timeout} s")
    print(result.stdout, result.stderr, sep="\n", flush=True)
    if result.returncode != 0:
        sys.exit(f"Command failed with exit code {result.returncode}")
    return result.stdout


def main() -> None:
    """Check the version output and run the smoke script."""
    dist_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
    exe = str(frozen_executable(dist_dir.resolve()))
    version = run_check(exe, "--version", timeout=60)
    assert version.startswith("MNE-Nodes "), version
    run_check(exe, "--run-script", str(DEVELOPMENT_DIR / "frozen_smoke.py"))


if __name__ == "__main__":
    main()
