"""Build the standalone application locally and run the smoke test.

Usage: ``python development/build_standalone.py [--skip-smoke]``. Requires uv.

The build runs in its own environment (``build/freeze-venv``), which contains
only mne-nodes and the "freeze" dependency group. PyInstaller bundles what is
installed there, so the result matches the CI build and does not depend on the
packages of your development environment.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / "build" / "freeze-venv"
# Keep in sync with .github/workflows/build_executable.yml.
PYTHON_VERSION = "3.14"


def run(*command: str | Path) -> None:
    """Print and run a command in the repository root, stopping on errors."""
    print(f"$ {' '.join(map(str, command))}", flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def venv_has_python_version() -> bool:
    """Return whether the build environment uses ``PYTHON_VERSION``."""
    config = VENV / "pyvenv.cfg"
    if not config.exists():
        return False
    for line in config.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "version_info":
            return value.strip().startswith(f"{PYTHON_VERSION}.")
    return False


def main() -> None:
    """Create the build environment, build the application and test it."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--skip-smoke", action="store_true", help="Do not run the smoke test"
    )
    args = parser.parse_args()

    if shutil.which("uv") is None:
        sys.exit("uv is required: https://docs.astral.sh/uv/")
    scripts = "Scripts" if sys.platform == "win32" else "bin"
    python = VENV / scripts / ("python.exe" if sys.platform == "win32" else "python")
    if not python.exists() or not venv_has_python_version():
        run("uv", "venv", "--clear", VENV, "--python", PYTHON_VERSION)
    # Reinstall mne-nodes, so the current source is bundled.
    run(
        "uv", "pip", "install", "--python", python, ".", "--group", "freeze",
        "--reinstall-package", "mne-nodes",
    )  # fmt: skip
    run(python, "-m", "PyInstaller", "--noconfirm", "--clean", "mne-nodes.spec")
    if not args.skip_smoke:
        run(sys.executable, ROOT / "development" / "run_frozen_smoke.py", "dist")
    print(f"Built standalone application in {ROOT / 'dist'}")


if __name__ == "__main__":
    main()
