import importlib.metadata
import shutil
import sys
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from PyInstaller.utils.hooks import collect_all, copy_metadata


root = Path(SPECPATH)
datas = []
binaries = []
hiddenimports = []
for package in (
    "mne",
    "mne_nodes",
    "mne_bids",
    "pybv",
    "mne_qt_browser",
    "pyvistaqt",
    "PySide6",
):
    data, binary, imports = collect_all(package)
    datas.extend(data)
    binaries.extend(binary)
    hiddenimports.extend(imports)

pending = ["mne-nodes", "PySide6"]
metadata_names = set()
while pending:
    name = pending.pop()
    normalized_name = canonicalize_name(name)
    if normalized_name in metadata_names:
        continue
    dist = importlib.metadata.distribution(name)
    metadata_names.add(normalized_name)
    datas.extend(copy_metadata(dist.metadata["Name"]))
    for requirement in dist.requires or ():
        dependency = Requirement(requirement)
        if dependency.marker is None or dependency.marker.evaluate():
            pending.append(dependency.name)

uv = shutil.which("uv")
if uv is None:
    raise RuntimeError("The uv executable must be on PATH when building.")
binaries.append((uv, "tools"))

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
    BUNDLE(
        coll,
        name="mne-nodes.app",
        bundle_identifier="org.marsipu.mne-nodes",
        info_plist={"NSHighResolutionCapable": "True"},
    )
