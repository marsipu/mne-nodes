import importlib
import os
import subprocess
import sys
import tempfile
import zipfile
from importlib import metadata
from pathlib import Path


def _write_plugin_wheel(path: Path) -> None:
    distribution = "mne_nodes_frozen_smoke"
    dist_info = f"{distribution}-0.1.0.dist-info"
    files = {
        f"{distribution}.py": "VALUE = 42\n",
        f"{dist_info}/METADATA": (
            "Metadata-Version: 2.3\n"
            "Name: mne-nodes-frozen-smoke\n"
            "Version: 0.1.0\n"
            "Requires-Python: >=3.11\n"
            "Requires-Dist: mne-nodes\n"
        ),
        f"{dist_info}/WHEEL": (
            "Wheel-Version: 1.0\n"
            "Generator: mne-nodes\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ),
        f"{dist_info}/entry_points.txt": (
            "[mne_nodes.plugins]\nfrozen_smoke = mne_nodes_frozen_smoke\n"
        ),
    }
    record_path = f"{dist_info}/RECORD"
    files[record_path] = "".join(f"{name},,\n" for name in files)
    files[record_path] += f"{record_path},,\n"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)


assert getattr(sys, "frozen", False)
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    os.environ["MNENODES_SETTINGS_DIR"] = str(root / "settings")
    from mne_nodes.backend.package_utils import (
        find_plugin_entry_point,
        package_commands,
    )
    from mne_nodes.backend.plugin_runtime import (
        activate_plugin_packages,
        plugin_package_dir,
    )

    wheel = root / "mne_nodes_frozen_smoke-0.1.0-py3-none-any.whl"
    _write_plugin_wheel(wheel)
    for command in package_commands("install", str(wheel)):
        subprocess.run(command, check=True)

    activate_plugin_packages()
    entry_point = find_plugin_entry_point("mne-nodes-frozen-smoke", "frozen_smoke")
    assert entry_point.load().VALUE == 42
    target_names = {
        distribution.metadata["Name"]
        for distribution in metadata.distributions(path=[str(plugin_package_dir())])
    }
    assert "mne-nodes-frozen-smoke" in target_names
    assert "mne-nodes" not in target_names

    for command in package_commands("uninstall", "mne-nodes-frozen-smoke"):
        subprocess.run(command, check=True)
    importlib.invalidate_caches()
    assert not any(
        entry.dist is not None and entry.dist.name == "mne-nodes-frozen-smoke"
        for entry in metadata.entry_points(group="mne_nodes.plugins")
    )
