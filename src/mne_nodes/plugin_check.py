"""The standard test of plugins, which shows that their nodes work in mne-nodes.

It starts mne-nodes with the installed plugin, opens the example pipelines of the plugin
with a public dataset and runs them like the application. The plots of plot nodes
are saved, so that they can be looked at. Run it in the project folder of the plugin::

    python -m mne_nodes.plugin_check

The pipelines are files saved by mne-nodes in ``tests/pipelines``. Conditions, groups and
selected recordings are stored with a dataset, not in pipelines. To use them, copy
``code/mne-nodes/dataset.json`` of the dataset next to the pipelines.

With ``--all-nodes``, the nodes that are in none of these pipelines are tested too, in one
pipeline that grows by their matching inputs (see ``growing_pipeline``).

Plugins have to pass the test to be published, for others it is optional.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
import traceback
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns, rmtree
from tempfile import TemporaryDirectory

from packaging.utils import canonicalize_name

from mne_nodes.backend import run_status
from mne_nodes.backend.dataset_profile import PROFILE_NAME
from mne_nodes.backend.example_datasets import EXAMPLE_DATASETS, ExampleDataset
from mne_nodes.backend.function_meta import offers_figures
from mne_nodes.backend.io import TypedJSONEncoder, load_json
from mne_nodes.backend.plot_images import PLOTS_FOLDER
from mne_nodes.backend.plot_views import VIEW, is_plot_node_name
from mne_nodes.backend.provenance import SIDECAR_KEY
from mne_nodes.growing_pipeline import NODE_DATA_FILE, GrowingPipeline

PIPELINES_FOLDER = Path("tests", "pipelines")
OUTPUT_FOLDER = "plugin-check"
SUMMARY_NAME = "summary.md"
# The summary until the test has finished
UNFINISHED = "The test did not finish.\n"
# The name of the pipeline with the nodes that are in no example pipeline
ALL_NODES = "all-nodes"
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
        self.project = project
        self.output = output
        self.workdir = workdir
        self.timeout = timeout
        pyproject = tomllib.loads((project / "pyproject.toml").read_text("utf-8"))
        self.distribution = pyproject["project"]["name"]
        self.results: list[PipelineResult] = []
        # The nodes of the plugin and those the pipelines ran
        self.plugin_nodes: set[str] = set()
        self.tested_nodes: set[str] = set()
        # Why single nodes were not tested or failed, by node
        self.skipped_nodes: dict[str, str] = {}
        self.failed_nodes: dict[str, str] = {}

    def run(self, pipelines: list[Path], all_nodes: bool = False) -> bool:
        """Test all pipelines and return whether there was no problem.

        With ``all_nodes``, those in no pipeline are tested in one of their own.
        """
        for pipeline in pipelines:
            self._check(pipeline.stem, lambda r, p=pipeline: self._check_pipeline(p, r))
        if all_nodes:
            self._check(ALL_NODES, self._check_nodes)
        return all(result.problem is None for result in self.results)

    def _check(self, name: str, check: Callable[[PipelineResult], None]) -> None:
        """Run a check and add its result."""
        result = PipelineResult(name)
        self.results.append(result)
        print(f"\nTesting {name}...", flush=True)
        try:
            check(result)
        except CheckError as error:
            result.problem = str(error)
        except Exception as error:  # noqa: BLE001
            # The other pipelines still run and the summary is written.
            traceback.print_exc()
            result.problem = f"{type(error).__name__}: {error}"

    def _check_pipeline(self, pipeline: Path, result: PipelineResult) -> None:
        config = load_json(pipeline, no_gui=True)
        # Pipelines list all plugins of the author's device. The installed ones are
        # found anyway.
        for key in ("plugin_meta", "removed_plugins"):
            config.pop(key, None)
        dataset = self._dataset(config)
        profile = pipeline.with_name(PROFILE_NAME)
        ct = self._open(result, config, dataset, profile)
        arguments = self._prepare(ct, result)
        sys.stdout.flush()
        try:
            # Like the application, which runs pipelines in a process of their own
            failed = self._execute(ct, arguments)
        finally:
            result.n_plots = self._keep_plots(ct.deriv_root, result.name)
        if failed:
            raise CheckError("Nodes failed, see the output of the run.")
        self._check_plots(ct, result.plot_nodes)

    def _open(
        self,
        result: PipelineResult,
        config: dict,
        dataset: ExampleDataset,
        profile=None,
    ):
        """Return the controller of a pipeline with all recordings of a dataset."""
        from mne_nodes.backend.controller import Controller
        from mne_nodes.backend.settings import Settings

        result.dataset = dataset.title
        folder = self.workdir / result.name
        code_root = folder / "code"
        deriv_root = folder / "derivatives"
        for path in (code_root, deriv_root):
            path.mkdir(parents=True)
        config_path = folder / f"{result.name}.json"
        config_path.write_text(
            json.dumps(config, indent=4, cls=TypedJSONEncoder), encoding="utf-8"
        )
        if profile is not None and profile.is_file():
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
        return ct

    def _execute(self, ct, arguments: list[str], **options) -> int:
        """Run a prepared pipeline and return the exit code."""
        try:
            return subprocess.run(
                [sys.executable, *arguments],
                cwd=ct.deriv_root,
                stdin=subprocess.DEVNULL,
                env={**os.environ, "PYTHONUNBUFFERED": "1", **options.pop("env", {})},
                timeout=self.timeout * 60,
                check=False,
                **options,
            ).returncode
        except subprocess.TimeoutExpired as error:
            raise CheckError(
                f"The pipeline didn't finish within {self.timeout:g} minutes."
            ) from error

    def _check_plots(self, ct, plot_nodes: Iterable[str]) -> None:
        """Check that plot nodes saved plots."""
        if missing := set(plot_nodes) - self._plotted(ct.deriv_root):
            raise CheckError(
                f"These plot nodes saved no plots: {', '.join(sorted(missing))}"
            )

    def _check_nodes(self, result: PipelineResult) -> None:
        """Run the nodes that are in no pipeline in one that grows by their inputs."""
        from mne_nodes.backend.controller import default_config

        ct = self._open(result, default_config, EXAMPLE_DATASETS["tiny"])
        ct.settings.set("continue_on_error", True)
        # One recording is enough to see whether a node works.
        recordings = ct.available_recordings()[-1:]
        ct.set_selected_recordings(recordings)
        # Nodes for groups only run if one is selected.
        ct.set("custom_groups", {ALL_NODES: [r.basename for r in recordings]})
        ct.set("selected_inputs", {**ct.get("selected_inputs"), "custom": [ALL_NODES]})
        node_data = (self.project / NODE_DATA_FILE).resolve()
        with self._window(ct) as window:
            pipeline = GrowingPipeline(
                window.viewer,
                self.workdir / "node-data",
                node_data if node_data.is_file() else None,
            )
            starts = pipeline.grow(self.untested_nodes())
            self.skipped_nodes = {
                name: reason
                for name, reason in pipeline.skipped.items()
                if name in self.plugin_nodes
            }
            self.failed_nodes = {
                name: f"No data for its input {port}"
                for name, port in pipeline.missing.items()
            }
            result.nodes = pipeline.added
            if pipeline.added:
                sequence = window.viewer.get_node_sequence(starts)
                result.plot_nodes = self._save_plots(ct, sequence)
                arguments = ct.prepare_run(sequence)
                if arguments is None:
                    raise CheckError(
                        "The pipeline could not be prepared, see the output."
                    )
        if pipeline.added:
            self._run_nodes(ct, arguments, result)
        self.tested_nodes |= {*result.nodes, *self.skipped_nodes, *self.failed_nodes}
        if self.failed_nodes:
            raise CheckError(f"{len(self.failed_nodes)} nodes failed, see below.")
        self._check_plots(ct, result.plot_nodes)

    def _run_nodes(self, ct, arguments: list[str], result: PipelineResult) -> None:
        """Run the pipeline of all nodes and collect which of them failed."""
        log = self.output / f"{ALL_NODES}.log"
        messages = []
        try:
            with log.open("wb") as file:
                # The run reports failed nodes like to the application.
                env = {
                    run_status.CONSOLE_ENV: "1",
                    # Hundreds of windows would open otherwise.
                    "MPLBACKEND": os.environ.get("MPLBACKEND", "agg"),
                }
                code = self._execute(
                    ct, arguments, env=env, stdout=file, stderr=subprocess.STDOUT
                )
        finally:
            result.n_plots = self._keep_plots(ct.deriv_root, result.name)
            lines = log.read_bytes().splitlines(keepends=True)
            messages = [run_status.parse(line) for line in lines]
            log.write_bytes(
                b"".join(
                    line
                    for line, message in zip(lines, messages, strict=True)
                    if message is None
                )
            )
        errors = [m["run_error"] for m in messages if m and "run_error" in m]
        causes = {f"{e['step']} failed": e["error"] for e in errors if not e["skipped"]}
        for entry in errors:
            if entry["node"] in result.nodes:
                error = entry["error"]
                if entry["skipped"] and error in causes:
                    error = f"Skipped, as {error}: {causes[error]}"
                self.failed_nodes.setdefault(entry["node"], error)
        if not any(message.get("finished") for message in messages if message):
            raise CheckError(f"The run stopped with exit code {code}, see {log.name}.")
        started = {
            row.get("node") for m in messages if m for row in m.get("rows") or []
        }
        for name in result.nodes:
            if name not in started:
                self.failed_nodes.setdefault(name, "Did not run")
        result.plot_nodes = [n for n in result.plot_nodes if n not in self.failed_nodes]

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

    @contextmanager
    def _window(self, ct):
        """Open a pipeline in the main window, which does not appear on screen."""
        from qtpy.QtCore import Qt
        from qtpy.QtWidgets import QApplication

        from mne_nodes.gui.main_window import MainWindow

        window = MainWindow(ct)
        try:
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            window.resize(1800, 900)
            window.show()
            window.finalize_controller_setup()
            yield window
        finally:
            window.close()
            window.deleteLater()
            QApplication.processEvents()

    def _prepare(self, ct, result: PipelineResult) -> list[str]:
        """Open the pipeline in the main window and return how to run it."""
        from qtpy.QtWidgets import QApplication

        from mne_nodes.gui.node.node_viewer import MissingInputError

        with self._window(ct) as window:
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
            result.nodes = [n["name"] for level in sequence.values() for n in level]
            if idle := saved - set(result.nodes):
                raise CheckError(
                    "These nodes are not connected to the input node: "
                    f"{', '.join(sorted(idle))}"
                )
            result.plot_nodes = self._save_plots(ct, sequence)
            self.tested_nodes |= {self._function(ct, name) for name in result.nodes}
            arguments = ct.prepare_run(sequence)
            if arguments is None:
                raise CheckError("The pipeline could not be prepared, see the output.")
            return arguments

    @staticmethod
    def _save_plots(ct, sequence: dict) -> list[str]:
        """Let plot nodes save their plots instead of showing them, return their names."""
        plot_nodes = [
            node
            for level in sequence.values()
            for node in level
            if offers_figures(node["name"], ct.get_function_meta(node["name"]))
        ]
        for node in plot_nodes:
            node.update(save_figures=True, show_figures=False)
        return [node["name"] for node in plot_nodes]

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
        for title, nodes in (
            ("Failed nodes", self.failed_nodes),
            ("Skipped nodes", self.skipped_nodes),
        ):
            if nodes:
                lines += ["", f"{title}:", ""]
                for name, text in sorted(nodes.items()):
                    lines.append(f"- `{name}`: {' '.join(text.split())[:300]}")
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
    # Windows allows too few native windows for a pipeline with hundreds of nodes. The
    # runs still use them, e.g. for 3D figures.
    arguments = [sys.argv[0], "-platform", "offscreen"]
    app = QApplication.instance() or QApplication(arguments)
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
        help="Also test the nodes of the plugin that are in no pipeline.",
    )
    args = parser.parse_args(argv)
    if not (args.project / "pyproject.toml").is_file():
        parser.error(f"{args.project.resolve()} has no pyproject.toml.")
    folder = args.project / PIPELINES_FOLDER
    pipelines = [p for p in sorted(folder.glob("*.json")) if p.name != PROFILE_NAME]
    if not pipelines and not args.all_nodes:
        print(
            f"Nothing was tested, as there are no pipelines in {folder}. Save at least "
            "one there, which uses nodes of the plugin with an example dataset of "
            "mne-nodes."
        )
        # Personal plugins don't need the test.
        return 0
    summary_path = args.output / SUMMARY_NAME
    if args.output.exists():
        # Never delete the contents of another folder.
        if any(args.output.iterdir()) and not summary_path.is_file():
            parser.error(f"{args.output} contains other files.")
        rmtree(args.output)
    args.output.mkdir(parents=True)
    # Also marks the folder, so that the next test replaces it if this one is stopped.
    summary_path.write_text(UNFINISHED, encoding="utf-8")
    with TemporaryDirectory(
        prefix="mne-nodes-plugin-", ignore_cleanup_errors=True
    ) as workdir:
        _start_app(Path(workdir))
        check = PluginCheck(args.project, args.output, Path(workdir), args.timeout)
        passed = check.run(pipelines, args.all_nodes)
    summary = check.summary()
    summary_path.write_text(summary, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"\n{summary}\nThe plots are in {args.output.resolve()}.", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
