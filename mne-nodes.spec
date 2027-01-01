import importlib.metadata
import importlib.util
import os
import re
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version
from PyInstaller.utils.hooks import collect_all, copy_metadata

root = Path(SPECPATH)
pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
bundle_group = pyproject["dependency-groups"]["bundle"]
installers = root / "development" / "installers"

# Parts that are only available under the GPL are left out, since the application
# as a whole might have to follow it. Neither mne-nodes nor MNE uses them.
gpl_distributions = {"snirf"}
# See https://doc.qt.io/qt-6/licensing.html
gpl_qt_modules = re.compile(
    "CanvasPainter|Charts|DataVisualization|Graphs|HttpServer|Lottie|NetworkAuth"
    "|QmlCompiler|Quick3D|Timeline|VirtualKeyboard|WaylandCompositor"
    # The importers of Quick 3D
    "|assetimporters",
    re.IGNORECASE,
)
# Developer tools, and the library and plugins of Designer
qt_tools = re.compile(
    r"designer|/(assistant|balsam|balsamui|linguist|lrelease|lupdate|qmlcachegen"
    r"|qmlformat|qmlimportscanner|qmllint|qmlls|qmltyperegistrar|qsb|rcc|svgtoqml"
    r"|uic)(\.exe)?$",
    re.IGNORECASE,
)


def is_gpl_qt(path):
    """Return whether a path in the bundle belongs to a GPL-only part of Qt."""
    path = Path(path).as_posix()
    # The macOS bundle also has Qt libraries outside the PySide6 folder.
    return bool(re.search(r"PySide6/|(^|/)(lib)?Qt", path)) and bool(
        gpl_qt_modules.search(path) or qt_tools.search(path)
    )


def bundled_distributions(requirements):
    """Return the installed distributions that the requirements depend on."""
    distributions = {}
    visited = set()
    pending = [Requirement(requirement) for requirement in requirements]
    while pending:
        requirement = pending.pop()
        name = canonicalize_name(requirement.name)
        if name in gpl_distributions:
            continue
        extras = {""} | {canonicalize_name(extra) for extra in requirement.extras}
        if {(name, extra) for extra in extras} <= visited:
            continue
        visited |= {(name, extra) for extra in extras}
        try:
            dist = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError as exc:
            raise RuntimeError(
                f"'{requirement.name}' must be installed to build the bundle. "
                "Install the 'freeze' dependency group first."
            ) from exc
        distributions[name] = dist
        for dependency in map(Requirement, dist.requires or ()):
            if any(
                dependency.marker is None or dependency.marker.evaluate({"extra": e})
                for e in extras
            ):
                pending.append(dependency)
    return distributions


def is_test_module(name):
    """Skip test suites of bundled packages."""
    return any(part in ("tests", "conftest") for part in name.split("."))


distributions = bundled_distributions(["mne-nodes", *bundle_group])
modules_by_distribution = {}
for module, names in importlib.metadata.packages_distributions().items():
    for name in names:
        modules_by_distribution.setdefault(canonicalize_name(name), set()).add(module)
# Editable installs do not map their modules to the distribution.
modules_by_distribution.setdefault("mne-nodes", set()).add("mne_nodes")

datas = []
binaries = []
hiddenimports = []
bundled_modules = []
# Keep the source of these packages, e.g. to show function code in the GUI.
with_sources = {
    "autoreject",
    "mne",
    "mne-bids",
    "mne-icalabel",
    "mne-nirs",
    "mne-nodes",
    "mne-qt-browser",
    "pyvistaqt",
}
for name, dist in sorted(distributions.items()):
    # Metadata makes versions and plugin entry points discoverable.
    datas.extend(copy_metadata(dist.metadata["Name"]))
    for module in sorted(modules_by_distribution.get(name, ())):
        # Metadata may list names that are no importable modules.
        if (
            module.startswith("__")
            or is_test_module(module)
            or not module.isidentifier()
            or importlib.util.find_spec(module) is None
        ):
            continue
        bundled_modules.append(module)
        data, binary, imports = collect_all(
            module,
            include_py_files=name in with_sources,
            filter_submodules=lambda module_name: not is_test_module(module_name),
            # The applications at the top level of PySide6 (Assistant, Designer and
            # Linguist) are developer tools, which break the signature on macOS.
            exclude_datas=["**/tests/**", "*.app"],
        )
        # These are pairs of the source and the folder in the bundle.
        datas.extend(
            (src, dest) for src, dest in data if not is_gpl_qt(Path(dest, Path(src).name))
        )
        binaries.extend(
            (src, dest)
            for src, dest in binary
            if not is_gpl_qt(Path(dest, Path(src).name))
        )
        hiddenimports.extend(
            name for name in imports if not is_gpl_qt(name.replace(".", "/"))
        )
# The smoke test imports every bundled module from this list.
modules_file = Path(workpath) / "bundled_modules.txt"
modules_file.parent.mkdir(parents=True, exist_ok=True)
modules_file.write_text("\n".join(sorted(set(bundled_modules))), encoding="utf-8")
datas.append((str(modules_file), "."))

analysis = Analysis(
    [str(root / "src" / "mne_nodes" / "__main__.py")],
    pathex=[str(root / "src")],
    binaries=list(dict.fromkeys(binaries)),
    datas=list(dict.fromkeys(datas)),
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "mne.tests", "scipy.tests", "matplotlib.tests", *gpl_distributions],
    noarchive=False,
)
# PyInstaller also collects the plugins of Qt and the libraries they need.
analysis.binaries = [entry for entry in analysis.binaries if not is_gpl_qt(entry[0])]
analysis.datas = [entry for entry in analysis.datas if not is_gpl_qt(entry[0])]
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="mne-nodes",
    console=False,
    upx=False,
    icon=str(installers / "mne-nodes.ico"),
)
coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="mne-nodes",
)
if sys.platform == "darwin":
    # Fail if signing fails. macOS reports downloaded applications with an invalid
    # signature as damaged and does not offer to open them anyway.
    os.environ["PYINSTALLER_STRICT_BUNDLE_CODESIGN_ERROR"] = "1"
    # macOS expects up to three numbers as the version of an application.
    release = Version(importlib.metadata.version("mne-nodes")).base_version
    BUNDLE(
        coll,
        name="mne-nodes.app",
        icon=str(installers / "mne-nodes.png"),
        bundle_identifier="org.marsipu.mne-nodes",
        version=release,
        info_plist={
            "CFBundleDisplayName": "MNE-Nodes",
            "CFBundleName": "MNE-Nodes",
            "CFBundleVersion": release,
            "NSHighResolutionCapable": "True",
        },
    )
