import importlib.metadata
import importlib.util
import os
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


def bundled_distributions(requirements):
    """Return the installed distributions that the requirements depend on."""
    distributions = {}
    visited = set()
    pending = [Requirement(requirement) for requirement in requirements]
    while pending:
        requirement = pending.pop()
        name = canonicalize_name(requirement.name)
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
with_sources = {"mne", "mne-nodes", "mne-bids", "mne-qt-browser", "pyvistaqt"}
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
        datas.extend(data)
        binaries.extend(binary)
        hiddenimports.extend(imports)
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
    excludes=["tkinter", "mne.tests", "scipy.tests", "matplotlib.tests"],
    noarchive=False,
)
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
