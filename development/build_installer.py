"""Build the installer of the standalone application for this platform.

Usage: ``python development/build_installer.py [DIST_DIR] [--check]``.

Build the application first with ``development/build_standalone.py``. The
installer is written to DIST_DIR (default: ``dist``):

- Windows: ``mne-nodes-windows-setup.exe``, built with Inno Setup 6
- macOS: ``mne-nodes-macos-arm64.dmg``, built with hdiutil
- Linux: ``mne-nodes-linux-amd64.deb`` and ``mne-nodes-linux-x86_64.rpm``,
  built with nfpm

``--check`` installs the application, installs it again to test the upgrade,
runs it and uninstalls it. This replaces an installed MNE-Nodes on Windows and
Linux, so it is meant for CI.

On macOS, the disk image is signed if ``MACOS_CODESIGN_IDENTITY`` is set, and
notarized if ``APPLE_ID``, ``APPLE_TEAM_ID`` and ``APPLE_APP_PASSWORD`` are set.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from packaging.version import Version
from run_frozen_smoke import frozen_executable

ROOT = Path(__file__).resolve().parent.parent
INSTALLERS = ROOT / "development" / "installers"
WINDOWS_SETUP = "mne-nodes-windows-setup.exe"
MACOS_DMG = "mne-nodes-macos-arm64.dmg"
LINUX_DEB = "mne-nodes-linux-amd64.deb"
LINUX_RPM = "mne-nodes-linux-x86_64.rpm"
# Linux libraries that Qt needs and that are not bundled, because they must
# match the graphics drivers and display server of the system.
QT_LIBRARIES = {
    "libegl1": "libEGL.so.1",
    "libgl1": "libGL.so.1",
    "libopengl0": "libOpenGL.so.0",
    "libfontconfig1": "libfontconfig.so.1",
    "libxkbcommon-x11-0": "libxkbcommon-x11.so.0",
    "libxcb-cursor0": "libxcb-cursor.so.0",
    "libxcb-icccm4": "libxcb-icccm.so.4",
    "libxcb-image0": "libxcb-image.so.0",
    "libxcb-keysyms1": "libxcb-keysyms.so.1",
    "libxcb-randr0": "libxcb-randr.so.0",
    "libxcb-render-util0": "libxcb-render-util.so.0",
    "libxcb-shape0": "libxcb-shape.so.0",
    "libxcb-xfixes0": "libxcb-xfixes.so.0",
    "libxcb-xinerama0": "libxcb-xinerama.so.0",
}


def run(*command: str | Path, shown: str | None = None) -> None:
    """Print and run a command, stopping on errors.

    ``shown`` replaces the printed command, e.g. to hide passwords.
    """
    print(f"$ {shown or ' '.join(map(str, command))}", flush=True)
    subprocess.run(command, check=True)


def app_version(dist_dir: Path) -> str:
    """Return the version of the built application."""
    output = subprocess.run(
        [frozen_executable(dist_dir), "--version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    ).stdout
    return output.strip().removeprefix("MNE-Nodes ")


def package_version(version: str) -> str:
    """Return the version in the format of Debian and RPM packages.

    A tilde sorts pre-releases before their release, e.g. 0.2.0~rc1 < 0.2.0.
    """
    parsed = Version(version)
    result = parsed.base_version
    if parsed.pre:
        result += "~" + "".join(map(str, parsed.pre))
    if parsed.post is not None:
        result += f".post{parsed.post}"
    if parsed.dev is not None:
        result += f"~dev{parsed.dev}"
    if parsed.local:
        result += f"+{parsed.local}"
    return result


def find_iscc() -> Path:
    """Return the command-line compiler of Inno Setup."""
    if found := shutil.which("iscc"):
        return Path(found)
    bases = [
        os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"),
        os.environ.get("ProgramFiles", "C:/Program Files"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
    ]
    for base in filter(None, bases):
        for candidate in sorted(Path(base).glob("Inno Setup */ISCC.exe")):
            return candidate
    sys.exit("Inno Setup 6 is required: https://jrsoftware.org/isinfo.php")


def build_windows(dist_dir: Path, version: str) -> list[Path]:
    """Build the setup program with Inno Setup."""
    release = (*Version(version).release, 0, 0, 0)[:4]
    run(
        find_iscc(),
        "/Qp",
        f"/DAppVersion={version}",
        f"/DNumericVersion={'.'.join(map(str, release))}",
        f"/DDistDir={dist_dir / 'mne-nodes'}",
        f"/DOutputDir={dist_dir}",
        f"/DOutputName={Path(WINDOWS_SETUP).stem}",
        INSTALLERS / "mne-nodes.iss",
    )
    return [dist_dir / WINDOWS_SETUP]


def build_macos(dist_dir: Path) -> list[Path]:
    """Build a disk image to drag the application into Applications."""
    dmg = dist_dir / MACOS_DMG
    with tempfile.TemporaryDirectory() as staging:
        run("ditto", dist_dir / "mne-nodes.app", Path(staging) / "mne-nodes.app")
        (Path(staging) / "Applications").symlink_to("/Applications")
        create = ["hdiutil", "create", "-volname", "MNE-Nodes", "-srcfolder"]
        create += [staging, "-ov", "-format", "UDZO", dmg]
        # hdiutil sometimes fails with "Resource busy" on CI runners.
        for attempt in range(3):
            try:
                run(*create)
                break
            except subprocess.CalledProcessError:
                if attempt == 2:
                    raise
                time.sleep(10)
    if identity := os.environ.get("MACOS_CODESIGN_IDENTITY"):
        run("codesign", "--force", "--timestamp", "--sign", identity, dmg)
    apple_id = os.environ.get("APPLE_ID")
    team_id = os.environ.get("APPLE_TEAM_ID")
    password = os.environ.get("APPLE_APP_PASSWORD")
    if apple_id and team_id and password:
        notarize = ["xcrun", "notarytool", "submit", dmg, "--wait"]
        credentials = ["--apple-id", apple_id, "--team-id", team_id]
        run(
            *notarize,
            *credentials,
            "--password",
            password,
            shown=" ".join(map(str, [*notarize, *credentials, "--password", "***"])),
        )
        run("xcrun", "stapler", "staple", dmg)
    return [dmg]


def build_linux(dist_dir: Path, version: str) -> list[Path]:
    """Build Debian and RPM packages with nfpm."""
    nfpm = shutil.which("nfpm")
    if nfpm is None:
        sys.exit("nfpm is required: https://nfpm.goreleaser.com/install/")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = project["project"]
    author = project["authors"][0]
    config = {
        "name": "mne-nodes",
        "arch": "amd64",
        "platform": "linux",
        "version": package_version(version),
        "version_schema": "none",
        "section": "science",
        "priority": "optional",
        "maintainer": f"{author['name']} <{author['email']}>",
        "description": project["description"],
        "homepage": project["urls"]["Homepage"],
        "license": project["license"],
        "contents": [
            {
                "src": str(dist_dir / "mne-nodes"),
                "dst": "/opt/mne-nodes",
                "type": "tree",
            },
            {
                "src": "/opt/mne-nodes/mne-nodes",
                "dst": "/usr/bin/mne-nodes",
                "type": "symlink",
            },
            {
                "src": str(INSTALLERS / "mne-nodes.desktop"),
                "dst": "/usr/share/applications/mne-nodes.desktop",
            },
            {
                "src": str(INSTALLERS / "mne-nodes.png"),
                "dst": "/usr/share/icons/hicolor/256x256/apps/mne-nodes.png",
            },
        ],
        "overrides": {
            "deb": {"depends": list(QT_LIBRARIES)},
            # Library names work across RPM-based distributions.
            "rpm": {"depends": [f"{lib}()(64bit)" for lib in QT_LIBRARIES.values()]},
        },
    }
    packages = []
    with tempfile.TemporaryDirectory() as tmp:
        # JSON is valid YAML, which nfpm reads.
        config_file = Path(tmp) / "nfpm.yaml"
        config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")
        for packager, name in (("deb", LINUX_DEB), ("rpm", LINUX_RPM)):
            target = dist_dir / name
            run(nfpm, "package", "--config", config_file, "--packager", packager,
                "--target", target)  # fmt: skip
            packages.append(target)
    return packages


def check_version(executable: Path, version: str) -> None:
    """Fail unless the executable reports the expected version."""
    print(f"$ {executable} --version", flush=True)
    output = subprocess.run(
        [executable, "--version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    ).stdout.strip()
    print(output, flush=True)
    if output != f"MNE-Nodes {version}":
        sys.exit(f"Expected version {version}, got: {output}")


def check_windows(setup: Path, version: str) -> None:
    """Install, upgrade and uninstall with the setup program."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        target = Path(tmp) / "MNE-Nodes"
        for step in ("install", "upgrade"):
            log = Path(tmp) / f"{step}.log"
            run(setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                "/CURRENTUSER", f"/DIR={target}", f"/LOG={log}")  # fmt: skip
            check_version(target / "mne-nodes.exe", version)
        if "Uninstalling previous version" not in log.read_text(errors="replace"):
            sys.exit("The upgrade did not uninstall the previous version first.")
        run(target / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
        # The uninstaller continues in a copy of itself in the background.
        for _ in range(60):
            if not (target / "mne-nodes.exe").exists():
                return
            time.sleep(1)
        sys.exit("The uninstaller did not remove the application.")


def check_macos(dmg: Path, version: str) -> None:
    """Mount the disk image and run the application from it."""
    with tempfile.TemporaryDirectory() as mount:
        run("hdiutil", "attach", dmg, "-nobrowse", "-readonly", "-mountpoint", mount)
        try:
            app = Path(mount) / "mne-nodes.app"
            if Path(mount, "Applications").resolve() != Path("/Applications"):
                sys.exit("The disk image has no link to the Applications folder.")
            if os.environ.get("MACOS_CODESIGN_IDENTITY"):
                run("codesign", "--verify", "--deep", "--strict", app)
            check_version(app / "Contents" / "MacOS" / "mne-nodes", version)
        finally:
            run("hdiutil", "detach", mount)


def check_linux(deb: Path, version: str) -> None:
    """Install, upgrade and remove the Debian package."""
    sudo = [] if os.geteuid() == 0 else ["sudo"]
    apt = [*sudo, "apt-get", "install", "--yes"]
    # Install the libraries the package depends on from current package lists.
    run(*sudo, "apt-get", "update")
    run(*apt, deb.resolve())
    check_version(Path("/usr/bin/mne-nodes"), version)
    run(*apt, "--reinstall", deb.resolve())
    check_version(Path("/usr/bin/mne-nodes"), version)
    run(*sudo, "apt-get", "remove", "--yes", "mne-nodes")
    if Path("/opt/mne-nodes").exists():
        sys.exit("Removing the package left files in /opt/mne-nodes.")


def main() -> None:
    """Build the installer for this platform and optionally test it."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dist_dir", nargs="?", default="dist", type=Path)
    parser.add_argument(
        "--check", action="store_true", help="Install, upgrade and uninstall"
    )
    args = parser.parse_args()
    dist_dir = args.dist_dir.resolve()
    version = app_version(dist_dir)
    print(f"Building the installer of MNE-Nodes {version}", flush=True)
    if sys.platform == "win32":
        installers, check = build_windows(dist_dir, version), check_windows
    elif sys.platform == "darwin":
        installers, check = build_macos(dist_dir), check_macos
    else:
        installers, check = build_linux(dist_dir, version), check_linux
    if args.check:
        check(installers[0], version)
    print("Built " + ", ".join(str(installer) for installer in installers))


if __name__ == "__main__":
    main()
