"""Window with an IPython console for the data of the pipeline."""

import os
import sys

import qtpy
from mne_bids import get_bids_path_from_fname
from qtpy.QtCore import QEvent, QSize, Qt, QTimer, Signal
from qtpy.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.console_data import ConsoleOutput, loading_code
from mne_nodes.backend.pipeline_script import node_identifier
from mne_nodes.gui.gui_theme import code_font, current_theme_name, theme_color
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widgets.list_widgets import CheckList
from mne_nodes.gui.widgets.tree_widgets import RecordingTreeWidget

# Matplotlib figures and windows of MNE-Python open next to the console.
_STARTUP_CODE = """\
from mne_nodes.backend import console_data as _console_data
_console_data.start_qt(get_ipython())
import matplotlib.pyplot as plt
import mne
import numpy as np
"""


def _kernel_manager():
    """Return the manager of a kernel in the Python environment of MNE-Nodes."""
    from jupyter_client.kernelspec import KernelSpec, KernelSpecManager
    from qtconsole.manager import QtKernelManager

    class SpecManager(KernelSpecManager):
        """Ignore installed kernels, which may belong to other environments."""

        def get_kernel_spec(self, kernel_name):
            # The standalone application runs "-m" like Python, see __main__.
            command = [sys.executable, "-m", "ipykernel_launcher"]
            return KernelSpec(
                argv=[*command, "-f", "{connection_file}", "--log-level=ERROR"],
                display_name="MNE-Nodes",
                language="python",
            )

    return QtKernelManager(kernel_spec_manager=SpecManager())


class DataSidebar(QWidget):
    """Choose which outputs to load and for which recordings or groups.

    It lists the outputs the user opened and those saved for all checked items.
    """

    # Emitted shortly after the checked recordings or groups may have changed
    selectionChanged = Signal()

    def __init__(self, ct, parent: QWidget | None = None):
        super().__init__(parent)
        self.ct = ct
        self.outputs: dict[str, ConsoleOutput] = {}
        # The checked variables, recordings and, by scope, groups
        self.variables: list[str] = []
        # The variables to list even if they are not saved
        self.opened: set[str] = set()
        self.recordings: list[str] = []
        self.groups: dict[str, list[str]] = {scope: [] for scope in ct.scopes}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        self.variable_list = CheckList([], self.variables, False, title="Variables")
        self.variable_list.setToolTip(
            "The outputs you opened and those saved for the checked recordings"
        )
        layout.addWidget(self.variable_list, 1)
        self.scope_cmbx = QComboBox()
        self.scope_cmbx.setToolTip("Load the data of recordings or of groups")
        self.scope_cmbx.addItem("Recordings", None)
        for scope in ct.scopes:
            self.scope_cmbx.addItem(f"Groups by {scope}", scope)
        self.scope_cmbx.setItemText(self.scope_cmbx.count() - 1, "Custom groups")
        layout.addWidget(self.scope_cmbx)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 3)
        self.recording_tree = RecordingTreeWidget([], self.recordings)
        self.pages.addWidget(self.recording_tree)
        self.group_list = CheckList([], [], ui_button_pos="bottom")
        self.pages.addWidget(self.group_list)
        self.load_button = QPushButton("Load data")
        self.load_button.setIcon(icon("load", color=theme_color("accent_text")))
        self.load_button.setProperty("primary", True)
        self.load_button.setToolTip(
            "Load the checked variables for the checked recordings or groups"
        )
        layout.addWidget(self.load_button, alignment=Qt.AlignmentFlag.AlignRight)
        self._selection_timer = QTimer(self, singleShot=True, interval=200)
        self._selection_timer.timeout.connect(self.selectionChanged)
        self.scope_cmbx.currentIndexChanged.connect(self._show_items)
        self.recording_tree.checkedChanged.connect(self.queue_update)
        self.group_list.checkedChanged.connect(self.queue_update)

    @property
    def scope(self) -> str | None:
        """The grouping of the groups to load, None for recordings."""
        return self.scope_cmbx.currentData()

    def set_recordings(self, names: list[str]) -> None:
        """Show the recordings of the dataset, dropping others from the selection."""
        self.recordings[:] = [name for name in self.recordings if name in set(names)]
        self.recording_tree.replace_data([get_bids_path_from_fname(n) for n in names])
        self._show_items()

    def select(self, scope: str | None, names: list[str]) -> None:
        """Check only these recordings or groups."""
        (self.recordings if scope is None else self.groups[scope])[:] = names
        self.scope_cmbx.setCurrentIndex(self.scope_cmbx.findData(scope))
        self._show_items()

    def queue_update(self, *_args) -> None:
        """Look for saved outputs again, e.g. after a run."""
        self._selection_timer.start()

    def stop_updates(self) -> None:
        """Don't look for saved outputs anymore, as the console closes."""
        self._selection_timer.stop()
        self.blockSignals(True)

    def _show_items(self, *_args) -> None:
        self.queue_update()
        self.pages.setCurrentIndex(int(self.scope is not None))
        if self.scope is None:
            self.recording_tree.replace_checked(self.recordings)
            return
        names = list(self.ct.get_group_by(self.scope))
        checked = self.groups[self.scope]
        checked[:] = [name for name in checked if name in names]
        self.group_list.replace_data(names)
        self.group_list.replace_checked(checked)

    def selection(self) -> dict[str, list[str]]:
        """Return the checked items like the selection of the input node."""
        if self.scope is not None:
            checked = self.groups[self.scope]
            return {self.scope: list(checked)} if checked else {}
        selected: dict[str, list[str]] = {}
        for name in self.recordings:
            datatype = get_bids_path_from_fname(name).datatype
            selected.setdefault(datatype, []).append(name)
        return selected

    def add_output(self, node: str, port: str, dataset: bool = False) -> str:
        """Add an output, if it is new, and return the name of its variable."""
        for variable, output in self.outputs.items():
            if (output.node, output.port) == (node, port):
                break
        else:
            variable = self._variable(node, port, dataset)
            self.outputs[variable] = ConsoleOutput(variable, node, port, dataset)
        self.opened.add(variable)
        if variable not in self.variables:
            self.variables.append(variable)
        self._show_variables()
        return variable

    def set_saved(self, saved: list[tuple[str, str, bool]]) -> None:
        """List saved outputs, given like for ``add_output``, unchecked at first."""
        listed = {
            (output.node, output.port): variable
            for variable, output in self.outputs.items()
        }
        available = {(node, port) for node, port, _ in saved}
        self.remove_outputs(
            [
                variable
                for source, variable in listed.items()
                if variable not in self.opened and source not in available
            ]
        )
        for node, port, dataset in saved:
            if (node, port) not in listed:
                variable = self._variable(node, port, dataset)
                self.outputs[variable] = ConsoleOutput(variable, node, port, dataset)
        self._show_variables()

    def _variable(self, node: str, port: str, dataset: bool) -> str:
        """Return the port name or, if it is taken, one with the node name."""
        if dataset and port in self.ct.raw_types:
            port = "raw"
        name = node_identifier(port)
        if name in self.outputs:
            name = node_identifier(node if port in node else f"{node}_{port}")
        base, index = name, 2
        while name in self.outputs:
            name, index = f"{base}_{index}", index + 1
        return name

    def remove_outputs(self, variables: list[str]) -> None:
        """Remove outputs, e.g. of deleted nodes. Their variables are kept."""
        for variable in variables:
            del self.outputs[variable]
            self.opened.discard(variable)
            if variable in self.variables:
                self.variables.remove(variable)
        self._show_variables()

    def _show_variables(self) -> None:
        self.variable_list.replace_data(list(self.outputs))
        self.variable_list.replace_checked(self.variables)


class DataConsole(QWidget):
    """An IPython console with its own process, which closes with the window.

    Parameters
    ----------
    ct : Controller
        The controller.
    parent : QWidget | None
        The window it belongs to.
    """

    def __init__(self, ct, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window)
        # Imported here, as only users of the console need it.
        from qtconsole.rich_jupyter_widget import RichJupyterWidget

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Python Console")
        self.setWindowIcon(icon("console"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.sidebar_button = QToolButton()
        self.sidebar_button.setIcon(icon("sidebar"))
        self.sidebar_button.setToolTip("Show or hide the data to load")
        self.sidebar_button.setCheckable(True)
        self.sidebar_button.setChecked(True)
        buttons.addWidget(self.sidebar_button)
        self.interrupt_button = QPushButton("Interrupt")
        self.interrupt_button.setIcon(icon("close"))
        self.interrupt_button.setToolTip("Stop the running code or loading data")
        self.interrupt_button.clicked.connect(self.interrupt)
        buttons.addWidget(self.interrupt_button)
        # What the console waits for while it can't print anything itself
        self.status = QLabel("Starting Python...")
        buttons.addWidget(self.status)
        buttons.addStretch()

        splitter = QSplitter()
        layout.addWidget(splitter, 1)
        self.sidebar = DataSidebar(ct)
        self.sidebar_button.toggled.connect(self.sidebar.setVisible)
        splitter.addWidget(self.sidebar)

        self.console = RichJupyterWidget()
        self.console.set_default_style(
            "linux" if current_theme_name() == "dark" else "lightbg"
        )
        self.console.font = code_font(12)
        # The first status of a kernel may arrive while it already loads data, and
        # the console would take it for a restart. The manager reports restarts.
        self.console._handle_status = lambda _message: None
        self.console.exit_requested.connect(self._close_when_executed)
        splitter.addWidget(self.console)
        splitter.setStretchFactor(1, 1)
        splitter.setCollapsible(0, False)

        self.kernel_manager = _kernel_manager()
        environment = {
            **os.environ,
            "QT_API": qtpy.API,
            "PYTHONIOENCODING": "utf-8",
            "FORCE_COLOR": "1",
        }
        self.kernel_manager.start_kernel(env=environment)
        self.kernel_client = self.kernel_manager.client()
        # Code to run once the kernel is ready, None afterwards
        self._pending: list[tuple[str, bool]] | None = []
        self.kernel_client.start_channels()
        self.kernel_client.iopub_channel.message_received.connect(self._kernel_ready)
        self.console.kernel_manager = self.kernel_manager
        self.console.kernel_client = self.kernel_client
        # The output of code run before the kernel is connected would be lost, so
        # wait for the first message, which also may be.
        self._ready_timer = QTimer(self)
        self._ready_timer.setInterval(500)
        self._ready_timer.timeout.connect(self.kernel_client.kernel_info)
        self._ready_timer.start()
        self.kernel_manager.kernel_restarted.connect(self._start_code)
        # What to load as soon as the console shows its prompt, if anything
        self._plan: dict = {}
        self._run_plan = True
        # The variables and the code inserted for them, which waits for Enter
        self._waiting: tuple[list[str], str] = [], ""
        self.console.executing.connect(self._code_started)
        self._load_timer = QTimer(self)
        self._load_timer.setInterval(100)
        self._load_timer.timeout.connect(self._load_at_prompt)
        self._load_timer.start()
        self._start_code()

    def event(self, event):
        """Look for new saved outputs when the user returns to the console."""
        if event.type() == QEvent.Type.WindowActivate:
            self.sidebar.queue_update()
        return super().event(event)

    def sizeHint(self) -> QSize:
        """Prefer 100 columns and 30 lines next to the sidebar."""
        metrics = self.console._control.fontMetrics()
        return QSize(
            metrics.horizontalAdvance("0" * 100) + self.sidebar.sizeHint().width() + 40,
            metrics.lineSpacing() * 30 + 40,
        )

    def showEvent(self, event):
        """Open at the preferred size, at most as large as allowed."""
        if not self.testAttribute(Qt.WidgetAttribute.WA_Resized):
            self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))
        super().showEvent(event)

    def _start_code(self) -> None:
        self.run(_STARTUP_CODE, silent=True)

    def _kernel_ready(self, _message) -> None:
        if self._pending is None:
            return
        self._ready_timer.stop()
        pending, self._pending = self._pending, None
        for code, silent in pending:
            self.run(code, silent=silent)

    def run(self, code: str, *, silent: bool = False) -> None:
        """Run code that the user didn't type and that prints nothing."""
        if self._pending is not None:
            self._pending.append((code, silent))
            return
        self.kernel_client.execute(code, silent=silent, store_history=False)

    def load_data(self, plan: dict, *, run: bool = True) -> None:
        """Load the data of a plan of ``plan_console_data`` as variables.

        With ``run=False``, the code is only inserted for the user to run it with
        Enter. If other code is running, this waits for it.
        """
        self._plan = plan
        self._run_plan = run
        if not self._load_timer.isActive():
            self.status.setText("Waiting for the running code...")
            self._load_timer.start()

    def _load_at_prompt(self) -> None:
        # The console can only be edited while it shows the prompt for new code.
        console = self.console
        if (
            self._pending is not None
            or console._control.isReadOnly()
            or console._reading
        ):
            return
        self._load_timer.stop()
        self.status.clear()
        plan, self._plan = self._plan, {}
        if not plan:
            return
        self.run(
            "from mne_nodes.backend.console_data import load_data, set_plan\n"
            f"set_plan({plan!r})\n"
            "del set_plan",
            silent=True,
        )
        typed = console.input_buffer
        if self._waiting[1] and typed.strip() == self._waiting[1]:
            typed = ""
        code = loading_code(plan)
        if not self._run_plan:
            variables = [output["variable"] for output in plan["outputs"]]
            self._waiting = variables, code
            console.input_buffer = f"{code}\n{typed}" if typed.strip() else code
            console._control.setFocus()
            self.status.setText(f"Press Enter to load {self._plan_text(plan)}")
            return
        self._waiting = [], ""
        # Run like typed code, as the console garbles the output of other code.
        console.execute(code)
        console.input_buffer = typed

    @staticmethod
    def _plan_text(plan: dict) -> str:
        """Describe what a plan loads, e.g. "epochs of 3 recordings"."""
        variables = ", ".join(output["variable"] for output in plan["outputs"])
        items = [name for names in plan["selection"].values() for name in names]
        if len(items) == 1:
            return f"{variables} of {items[0]}"
        kind = "groups" if plan["for_groups"] else "recordings"
        return f"{variables} of {len(items)} {kind}"

    def waiting_variables(self) -> list[str]:
        """Return the variables of the inserted code, if it still waits for Enter."""
        variables, code = self._waiting
        return variables if code and self.console.input_buffer.strip() == code else []

    def _code_started(self, _code) -> None:
        self._waiting = [], ""
        self.status.clear()

    def close_plots(self) -> None:
        """Close the plot windows of the console, after code that is running."""
        self.run(
            "from mne_nodes.backend.plot_windows import close_plot_windows\n"
            "close_plot_windows()\n"
            "del close_plot_windows",
            silent=True,
        )

    def _close_when_executed(self, _console) -> None:
        """Close the window on "exit" or "quit()".

        The console still shows a new prompt after requesting it, for which its
        widgets must exist.
        """
        self.console.executed.connect(lambda _message: QTimer.singleShot(0, self.close))

    def interrupt(self) -> None:
        """Interrupt the code running in the kernel."""
        self.kernel_manager.interrupt_kernel()

    def closeEvent(self, event):
        """End the process of the console."""
        self._ready_timer.stop()
        self._load_timer.stop()
        self.sidebar.stop_updates()
        self.kernel_client.stop_channels()
        self.kernel_manager.shutdown_kernel(now=True)
        super().closeEvent(event)
