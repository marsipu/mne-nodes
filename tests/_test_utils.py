from contextlib import contextmanager

from qtpy.QtCore import Qt

from mne_nodes.backend.streams import init_streams
from mne_nodes.gui.console import ConsoleWidget, MainConsoleWidget
from mne_nodes.logger import init_logging


def toggle_checked_list_model(model, value=1, row=0, column=0):
    value = Qt.CheckState.Checked if value else Qt.CheckState.Unchecked
    model.setData(model.index(row, column), value, Qt.ItemDataRole.CheckStateRole)


@contextmanager
def create_console(qtbot, main_std=True):
    # Initialize streams and logging
    # Putting stream initialization into a fixture doesn't initialize the streams

    if main_std:
        init_streams()
        init_logging()
        # Create console widget
        console = MainConsoleWidget()
    else:
        console = ConsoleWidget()
    qtbot.addWidget(console)
    try:
        yield console
    finally:
        console.stop_streams()


def run_generated(ct, generator, notebook=False):
    """Run generated pipeline code with ``ct`` instead of loading its file.

    Returns the namespace of the run, e.g. with its ``pipeline``.
    """
    import json
    import re

    from mne_nodes.backend.pipeline_script import Pipeline

    if notebook:
        cells = json.loads(generator.jupyter_notebook)["cells"]
        blocks = ["".join(c["source"]) for c in cells if c["cell_type"] == "code"]
    else:
        blocks = [generator.code]
    namespace = {"__name__": "__main__"}
    for code in blocks:
        # The generated header loads the pipeline file.
        code = re.sub(r"(?m)^pipeline = Pipeline\(.*\)$", "pass", code)
        if "pipeline" not in namespace:
            namespace["pipeline"] = Pipeline(ct)
        exec(compile(code, "<generated pipeline>", "exec"), namespace)  # noqa: S102
    return namespace
