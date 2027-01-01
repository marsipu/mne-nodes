"""The standard test of plugins, which shows that their nodes work in mne-nodes.

It starts mne-nodes with the installed plugin, opens the example pipelines of the plugin
with a public dataset and runs them like the application. The plots of plot nodes
are saved, so that they can be looked at. Run it in the project folder of the plugin::

    python -m mne_nodes.plugin_check

The pipelines are files saved by mne-nodes in ``tests/pipelines``. Conditions, groups and
selected recordings are stored with a dataset, not in pipelines. To use them, copy
``code/mne-nodes/dataset.json`` of the dataset next to the pipelines.

The test is optional for personal plugins. Those in the planned plugin index
have to pass it with ``--all-nodes``, so that each of their nodes is known to work.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
import traceback
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns, rmtree
from tempfile import TemporaryDirectory

from packaging.utils import canonicalize_name

from mne_nodes.backend.dataset_profile import PROFILE_NAME
from mne_nodes.backend.example_datasets import EXAMPLE_DATASETS, ExampleDataset
from mne_nodes.backend.function_meta import offers_figures
from mne_nodes.backend.io import TypedJSONEncoder, load_json
from mne_nodes.backend.plot_images import PLOTS_FOLDER
from mne_nodes.backend.plot_views import VIEW, is_plot_node_name
from mne_nodes.backend.provenance import SIDECAR_KEY

PIPELINES_FOLDER = Path("tests", "pipelines")
OUTPUT_FOLDER = "plugin-check"
# Settings of the test, which never uses those of the user
TEST_SETTINGS = {
    "first_start": False,
    "app_theme": "light",
    "keep_plots_open": False,
    "plot_manager": False,
    "plot_dpi": 150,
}


class CheckError(Exception):
    """The plugin doesn't meet a requirement of the test."""


@dataclass
class PipelineResult:
    """What the test of a pipeline found."""

    name: str
    dataset: str = ""
    nodes: list[str] = field(default_factory=list)
    plot_nodes: list[str] = field(default_factory=list)
    n_plots: int = 0
    problem: str | None = None


class PluginCheck:
    """Runs the example pipelines of an installed plugin with public data.

    Parameters
    ----------
    project : Path
        The project folder of the plugin, which contains its ``pyproject.toml``.
    output : Path
        The folder for the plots and the summary.
    workdir : Path
        A temporary folder for settings, data and results.
    timeout : float
        After how many minutes a pipeline is stopped, e.g. as a node waits for input.
    """

    def __init__(self, project: Path, output: Path, workdir: Path, timeout: float):
        self.output = output
        self.workdir = workdir
        self.timeout = timeout
        pyproject = tomllib.loads((project / "pyproject.toml").read_text("utf-8"))
        self.distribution = pyproject["project"]["name"]
        self.results: list[PipelineResult] = []
        # The nodes of the plugin and those the pipelines ran
        self.plugin_nodes: set[str] = set()
        self.tested_nodes: set[str] = set()

    def run(self, pipelines: list[Path]) -> bool:
        """Test all pipelines and return whether there was no problem."""
        for pipeline in pipelines:
            result = PipelineResult(pipeline.stem)
            self.results.append(result)
            print(f"\nTesting {pipeline.name}...", flush=True)
            try:
                self._check_pipeline(pipeline, result)
            except CheckError as error:
                result.problem = str(error)
            except Exception as error:  # noqa: BLE001
                # The other pipelines still run and the summary is written.
                traceback.print_exc()
                result.problem = f"{type(error).__name__}: {error}"
        return all(result.problem is None for result in self.results)

    def _check_pipeline(self, pipeline: Path, result: PipelineResult) -> None:
        from mne_nodes.backend.controller import Controller
        from mne_nodes.backend.settings import Settings

        config = load_json(pipeline, no_gui=True)
        dataset = self._dataset(config)
        result.dataset = dataset.title
        folder = self.workdir / pipeline.stem
        code_root = folder / "code"
        deriv_root = folder / "derivatives"
        for path in (code_root, deriv_root):
            path.mkdir(parents=True)
        # Pipelines list all plugins of the author's device. The installed ones are
        # found anyway.
        for key in ("plugin_meta", "removed_plugins"):
            config.pop(key, None)
        config_path = folder / pipeline.name
        config_path.write_text(
            json.dumps(config, indent=4, cls=TypedJSONEncoder), encoding="utf-8"
        )
        profile = pipeline.with_name(PROFILE_NAME)
        if profile.is_file():
            copy2(profile, code_root)
        settings = Settings()
        # Folders of another pipeline would have to be confirmed.
        settings.set("config_path", config_path)
        settings.set("bids_root", self._load(dataset))
        settings.set("deriv_root", deriv_root)
        settings.set("code_root", code_root)
        ct = Controller(config_path=config_path, settings=settings)
        self._check_plugin(ct)
        ct.ensure_ready(interactive=False)
        if not ct.selected_recordings():
            ct.set_selected_recordings(ct.available_recordings())
        arguments = self._prepare(ct, result)
        sys.stdout.flush()
        try:
            # Like the application, which runs pipelines in a process of their own
            process = subprocess.run(
                [sys.executable, *arguments],
                cwd=deriv_root,
                stdin=subprocess.DEVNULL,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
                timeout=self.timeout * 60,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise CheckError(
                f"The pipeline didn't finish within {self.timeout:g} minutes."
            ) from error
        finally:
            result.n_plots = self._keep_plots(deriv_root, pipeline.stem)
        if process.returncode:
            raise CheckError("Nodes failed, see the output of the run.")
        if missing := set(result.plot_nodes) - self._plotted(deriv_root):
            raise CheckError(
                f"These plot nodes saved no plots: {', '.join(sorted(missing))}"
            )

    @staticmethod
    def _dataset(config: dict) -> ExampleDataset:
        """Return the public dataset the pipeline was saved with."""
        name = config.get("bids_dataset_name") or EXAMPLE_DATASETS["sample"].name
        for dataset in EXAMPLE_DATASETS.values():
            if dataset.name == name:
                return dataset
        titles = ", ".join(dataset.title for dataset in EXAMPLE_DATASETS.values())
        raise CheckError(
            f"The pipeline was saved with the dataset {name!r}. Use one of the "
            f"example datasets of mne-nodes: {titles}."
        )

    def _load(self, dataset: ExampleDataset) -> Path:
        """Write the dataset to a new folder, as nodes can add files to it."""
        root = self.workdir / dataset.folder
        if not root.exists():
            root.mkdir()
            dataset.load(root)
        return root

    def _check_plugin(self, ct) -> None:
        """Check that the installed plugin was loaded."""
        records = [
            record
            for record in ct.installed_plugins.values()
            if canonicalize_name(record["distribution_name"])
            == canonicalize_name(self.distribution)
        ]
        if not records:
            raise CheckError(
                f"{self.distribution} is not installed or has no entry point for "
                "mne-nodes."
            )
        for record in records:
            name = record.get("plugin_name")
            if "error" in record or name not in ct.plugins:
                reason = record.get("error", "see the output")
                raise CheckError(f"The plugin could not be loaded: {reason}")
            others = ct.io_override_functions()
            self.plugin_nodes |= {
                function
                for function, meta in ct.function_meta.items()
                if meta.get("plugin") == name and function not in others
            }

    def _prepare(self, ct, result: PipelineResult) -> list[str]:
        """Open the pipeline in the main window and return how to run it."""
        from qtpy.QtCore import Qt
        from qtpy.QtWidgets import QApplication

        from mne_nodes.gui.main_window import MainWindow
        from mne_nodes.gui.node.node_viewer import MissingInputError

        window = MainWindow(ct)
        try:
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            window.resize(1800, 900)
            window.show()
            window.finalize_controller_setup()
            viewer = window.viewer
            saved = {
                node["name"]
                for node in ct.get("node_config")["nodes"].values()
                if node["class"] not in ("InputNode", "DatasetNode")
            }
            if lost := saved - viewer.function_nodes.keys():
                raise CheckError(
                    f"These nodes could not be loaded: {', '.join(sorted(lost))}. If "
                    "they belong to another plugin, it has to be a dependency."
                )
            QApplication.processEvents()
            viewer.zoom_to_nodes()
            viewer.grab().save(str(self.output / f"{result.name}.png"))
            try:
                sequence = viewer.get_node_sequence(viewer.run_starts())
            except MissingInputError as error:
                raise CheckError(str(error)) from error
            nodes = [node for level in sequence.values() for node in level]
            result.nodes = [node["name"] for node in nodes]
            if idle := saved - set(result.nodes):
                raise CheckError(
                    "These nodes are not connected to the input node: "
                    f"{', '.join(sorted(idle))}"
                )
            for node in nodes:
                if offers_figures(node["name"], ct.get_function_meta(node["name"])):
                    node["save_figures"] = True
                    node["show_figures"] = False
                    result.plot_nodes.append(node["name"])
                self.tested_nodes.add(self._function(ct, node["name"]))
            arguments = ct.prepare_run(sequence)
            if arguments is None:
                raise CheckError("The pipeline could not be prepared, see the output.")
            return arguments
        finally:
            window.close()
            window.deleteLater()
            QApplication.processEvents()

    @staticmethod
    def _function(ct, node: str) -> str | None:
        """Return the function of a node, for the plot node that of its view."""
        if is_plot_node_name(node):
            return ct.get("parameters").get(node, {}).get(VIEW)
        return re.sub(r"-\d+$", "", node)

    @staticmethod
    def _plotted(deriv_root: Path) -> set[str]:
        """Return the nodes that saved plots, which are named in the sidecars."""
        sidecars = (deriv_root / PLOTS_FOLDER).rglob("*.json")
        contents = [json.loads(path.read_text(encoding="utf-8")) for path in sidecars]
        return {
            content[SIDECAR_KEY]["Function"]
            for content in contents
            if SIDECAR_KEY in content
        }

    def _keep_plots(self, deriv_root: Path, name: str) -> int:
        """Copy the plots to the output folder and return their number."""
        plots = deriv_root / PLOTS_FOLDER
        if not plots.is_dir():
            return 0
        kept = self.output / PLOTS_FOLDER / name
        # Without the processing history of each plot
        copytree(plots, kept, ignore=ignore_patterns("*.json"))
        return sum(path.is_file() for path in kept.rglob("*"))

    def untested_nodes(self) -> list[str]:
        """Return the nodes of the plugin that no pipeline ran."""
        return sorted(self.plugin_nodes - self.tested_nodes)

    def summary(self) -> str:
        """Return the results as Markdown."""
        lines = [
            f"## Plugin check of {self.distribution}",
            "",
            f"With mne-nodes {version('mne-nodes')} and MNE-Python {version('mne')}.",
            "",
            "| Pipeline | Dataset | Nodes | Plots | Result |",
            "| --- | --- | ---: | ---: | --- |",
        ]
        for result in self.results:
            # Lines and bars would break the table.
            problem = " ".join((result.problem or "").split()).replace("|", "\\|")
            lines.append(
                f"| {result.name} | {result.dataset} | {len(result.nodes)} | "
                f"{result.n_plots} | {f'❌ {problem}' if problem else '✅ Passed'} |"
            )
        if untested := self.untested_nodes():
            names = ", ".join(f"`{name}`" for name in untested)
            lines += ["", f"Nodes of the plugin in no pipeline: {names}"]
        return "\n".join(lines) + "\n"


def _start_app(workdir: Path) -> None:
    """Create the application like when it starts, without asking the user."""
    from qtpy.QtWidgets import QApplication

    import mne_nodes
    from mne_nodes.backend.settings import Settings
    from mne_nodes.gui.gui_theme import set_app_font_size, set_app_theme
    from mne_nodes.logger import init_logging

    os.environ["MNENODES_SETTINGS_DIR"] = str(workdir / "settings")
    settings = Settings()
    for key, value in TEST_SETTINGS.items():
        settings.set(key, value)
    settings.set("log_file_path", workdir / "mne_nodes.log")
    mne_nodes.gui_mode = False
    # Questions, which nobody answers, raise an error instead of waiting.
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("mne-nodes")
    init_logging()
    set_app_theme()
    set_app_font_size()


def main(argv: list[str] | None = None) -> int:
    """Test a plugin and return the exit code."""
    parser = argparse.ArgumentParser(
        prog="python -m mne_nodes.plugin_check", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument(
        "project",
        nargs="?",
        type=Path,
        default=Path(),
        help="Project folder of the plugin, by default the current folder.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(OUTPUT_FOLDER),
        help=f"Folder for the plots, by default {OUTPUT_FOLDER}. Its contents are "
        "replaced.",
    )
    parser.add_argument(
        "--timeout", type=float, default=30, help="Minutes per pipeline, 30 by default."
    )
    parser.add_argument(
        "--all-nodes",
        action="store_true",
        help="Fail if a node of the plugin is in no pipeline, as for the plugin index.",
    )
    args = parser.parse_args(argv)
    if not (args.project / "pyproject.toml").is_file():
        parser.error(f"{args.project.resolve()} has no pyproject.toml.")
    folder = args.project / PIPELINES_FOLDER
    pipelines = [p for p in sorted(folder.glob("*.json")) if p.name != PROFILE_NAME]
    if not pipelines:
        print(
            f"Nothing was tested, as there are no pipelines in {folder}. Save at least "
            "one there, which uses nodes of the plugin with an example dataset of "
            "mne-nodes."
        )
        # Personal plugins don't need the test.
        return 1 if args.all_nodes else 0
    summary_path = args.output / "summary.md"
    if args.output.exists():
        # Never delete the contents of another folder.
        if any(args.output.iterdir()) and not summary_path.is_file():
            parser.error(f"{args.output} contains other files.")
        rmtree(args.output)
    args.output.mkdir(parents=True)
    with TemporaryDirectory(
        prefix="mne-nodes-plugin-", ignore_cleanup_errors=True
    ) as workdir:
        _start_app(Path(workdir))
        check = PluginCheck(args.project, args.output, Path(workdir), args.timeout)
        passed = check.run(pipelines)
    if args.all_nodes and check.untested_nodes():
        passed = False
    summary = check.summary()
    summary_path.write_text(summary, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"\n{summary}\nThe plots are in {args.output.resolve()}.", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
