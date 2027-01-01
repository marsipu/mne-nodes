import ast
import inspect
import io
import json
import tokenize
from collections.abc import Callable
from copy import deepcopy
from functools import partial
from importlib import import_module
from os import PathLike
from os.path import isfile
from pathlib import Path
from textwrap import dedent
from typing import get_type_hints

import docstring_parser
from qtpy.QtCore import Qt, QTimer
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.api_metadata import (
    ApiPlaceholder,
    generate_api_configs,
    parse_api_placeholders,
)
from mne_nodes.backend.code_checks import CodeProblem, check_python_code
from mne_nodes.backend.exception_handling import get_exception_tuple
from mne_nodes.backend.function_conflicts import new_name_error, rename_function_in_code
from mne_nodes.backend.function_meta import (
    compact_plugin_config,
    docstring_descriptions,
    expand_plugin_config,
    pop_plugin_format,
    returns_only_plots,
)
from mne_nodes.backend.function_parser import (
    DEFAULT_TYPE_GUIS,
    parse_docstring_type,
    split_type_hint,
)
from mne_nodes.backend.io import TypedJSONEncoder, type_json_hook
from mne_nodes.backend.io_registry import (
    find_io_function,
    io_function_names,
    io_functions,
    resolve_function_object,
)
from mne_nodes.backend.plugin_package import (
    FunctionSource,
    PluginSource,
    create_plugin_folder,
    normalize_source_encoding,
    plugin_source_is_installed,
    validate_plugin_name,
)
from mne_nodes.backend.run_levels import LEVELS
from mne_nodes.gui import parameter
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.code_editor import CodeEditor
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import (
    ask_user,
    ask_user_custom,
    get_user_input,
    raise_user_attention,
)
from mne_nodes.gui.gui_theme import app_font, code_font
from mne_nodes.gui.icons import icon
from mne_nodes.gui.parameter import (
    BoolGui,
    CallableGui,
    CheckListGui,
    ColorDictGui,
    ColorGui,
    ComboGui,
    ConditionGui,
    DataFrameGui,
    DateTimeGui,
    DictGui,
    DualTupleGui,
    FloatGui,
    IntGui,
    LabelGui,
    ListGui,
    MultiTypeGui,
    Param,
    PathGui,
    SliceGui,
    SliderGui,
    StringGui,
    TupleGui,
)
from mne_nodes.gui.widgets.search_combobox import SearchComboBox
from mne_nodes.logger import logger

parameter_guis = [
    IntGui,
    FloatGui,
    StringGui,
    BoolGui,
    DualTupleGui,
    ComboGui,
    ListGui,
    CheckListGui,
    ConditionGui,
    DictGui,
    SliderGui,
    MultiTypeGui,
    LabelGui,
    ColorGui,
    ColorDictGui,
    PathGui,
    SliceGui,
    DataFrameGui,
    CallableGui,
    DateTimeGui,
    TupleGui,
]

default_type_guis = DEFAULT_TYPE_GUIS


class ApiAnalysisCancelled(Exception):
    """The user cancelled the analysis, e.g. declined to import a package."""


def _open_utf8(path: Path):
    """Open a text file as UTF-8, keeping track of its line endings."""
    return path.open(encoding="utf-8")


def _lines(text: str) -> list[str]:
    """Split *text* into lines like Python reads source files, with endings."""
    return io.StringIO(text, newline="").readlines()


def _own_returns(func: ast.FunctionDef) -> list[ast.Return]:
    """Return the return statements of *func* without those of nested functions."""
    returns = []
    nodes = list(func.body)
    while nodes:
        node = nodes.pop()
        if isinstance(node, ast.Return):
            returns.append(node)
        elif not isinstance(
            node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
        ):
            nodes.extend(ast.iter_child_nodes(node))
    return returns


class TitleLabel(QLabel):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setFont(app_font(13, bold=True))
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)


class DescriptionEditor(BaseDialog):
    def __init__(self, function_config, parent):
        super().__init__(parent)
        self.function_config = function_config
        # Initialize Layout
        layout = QGridLayout(self)
        layout.addWidget(TitleLabel("Editor (Markdown)"), 0, 0)
        self.editor = QTextEdit()
        self.editor.textChanged.connect(self._update_viewer)
        layout.addWidget(self.editor, 1, 0)
        layout.addWidget(TitleLabel("Viewer"), 0, 1)
        self.viewer = QTextEdit()
        self.viewer.setReadOnly(True)
        layout.addWidget(self.viewer, 1, 1)
        footer = QHBoxLayout()
        footer.addStretch()
        self.add_close_button(footer)
        layout.addLayout(footer, 2, 0, 1, 2)
        # Initialize text if existing
        if "description" in function_config:
            self.editor.setPlainText(function_config["description"])
        self.setMinimumSize(600, 300)

    def _update_viewer(self):
        text = self.editor.toPlainText()
        self.viewer.setMarkdown(text)
        self.function_config["description"] = text


class Editor(CodeEditor):
    """Python editor with line numbers for plugin code."""

    def __init__(self, parent=None):
        super().__init__(parent, line_numbers=True)
        self.setFont(code_font(10))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self.setMinimumSize(600, 400)


class DataConfiguration(BaseDialog):
    def __init__(self, data_name, configuration, is_input=True, parent=None):
        super().__init__(parent)
        if is_input:
            self.setWindowTitle(f"Configure Input: {data_name}")
        else:
            self.setWindowTitle(f"Configure Output: {data_name}")
        layout = QVBoxLayout(self)
        layout.addWidget(
            BoolGui(
                data=configuration,
                name="optional",
                none_select=False,
                groupbox_layout=False,
            )
        )
        layout.addWidget(
            ListGui(
                data=configuration,
                name="accepted_ports",
                alias="Accepted connections",
                none_select=False,
                groupbox_layout=False,
                show_edit_bt=False,
            )
        )
        layout.addWidget(
            ListGui(
                data=configuration,
                name="types",
                alias="Data types",
                default=[],
                none_select=False,
                groupbox_layout=False,
                show_edit_bt=False,
                description="The types of data, e.g. raw or epochs. If given, they "
                "decide what can be connected instead of the names.",
            )
        )
        layout.addWidget(
            StringGui(
                data=configuration,
                name="suffix",
                alias="Suffix (optional) for BIDSPath",
                none_select=True,
                groupbox_layout=False,
            )
        )
        if is_input:
            layout.addWidget(
                BoolGui(
                    data=configuration,
                    name="all_conditions",
                    alias="Get all conditions at once",
                    default=False,
                    none_select=False,
                    groupbox_layout=False,
                    description="Get the data of all conditions together, e.g. "
                    "for a comparison plot, instead of running once per condition.",
                )
            )
            layout.addWidget(
                BoolGui(
                    data=configuration,
                    name="all_routes",
                    alias="Get all routes at once",
                    default=False,
                    none_select=False,
                    groupbox_layout=False,
                    description="Get the data of all routes converging on this "
                    "input together, e.g. to compare them, instead of running once "
                    "per route.",
                )
            )
            layout.addWidget(
                BoolGui(
                    data=configuration,
                    name="list",
                    alias="Get the data as a list",
                    default=False,
                    none_select=False,
                    groupbox_layout=False,
                    description="Get a list of the connected data, also of a single "
                    "one, e.g. for functions combining several evoked.",
                )
            )
        layout.addWidget(
            StringGui(
                data=configuration,
                name="extension",
                alias="File extension (optional), e.g. .h5",
                none_select=True,
                groupbox_layout=False,
            )
        )
        self.data_name = data_name
        self.configuration = configuration
        self.kind = "read" if is_input else "write"
        io_layout = QHBoxLayout()
        io_layout.addWidget(
            ComboGui(
                data=configuration,
                name=self.kind,
                alias="Load Function" if is_input else "Save Function",
                options=io_function_names(self.kind),
                editable=True,
                none_select=True,
                groupbox_layout=False,
                description="Leave empty to use the built-in mne function for "
                "this data, or enter a function of the plugin.",
            )
        )
        parameters_bt = QPushButton(icon("parameters"), "Parameters…")
        parameters_bt.clicked.connect(self._open_io_parameters)
        io_layout.addWidget(parameters_bt, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(io_layout)
        self.add_close_button(layout)

    def _open_io_parameters(self):
        candidates = [self.data_name, *self.configuration.get("accepted_ports", [])]
        match = find_io_function(
            self.kind, candidates, self.configuration.get(self.kind)
        )
        if match is None:
            raise_user_attention(
                f"No function to {'load' if self.kind == 'read' else 'save'} "
                f"'{self.data_name}' was found. Select one first.",
                message_type="info",
                parent=self,
            )
            return
        IOParameters(
            match.function, self.configuration, f"{self.kind}_kwargs", parent=self
        ).open()


class IOParameters(BaseDialog):
    """Edit the extra arguments passed to the read/write function of a port.

    For a built-in mne function, its parameters can be added one by one with
    their parameter widget. For other functions, the arguments are edited as a
    dictionary.
    """

    def __init__(self, function_name, configuration, key, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Parameters for {function_name}")
        self.kwargs = configuration.setdefault(key, {})
        func_meta = io_functions().get(function_name, {})
        function = resolve_function_object(func_meta, function_name)
        self.descriptions = docstring_descriptions(function)["parameters"]
        self.parameters = {
            name: meta
            for name, meta in func_meta.get("parameters", {}).items()
            if "fname" not in name and name != "filename"
        }
        layout = QVBoxLayout(self)
        if not self.parameters:
            layout.addWidget(DictGui(data=configuration, name=key, alias="Arguments"))
            self.add_close_button(layout)
            return
        add_layout = QHBoxLayout()
        self.parameter_cmbx = QComboBox()
        add_layout.addWidget(self.parameter_cmbx, stretch=1)
        add_bt = QPushButton(icon("add"), "Add")
        add_bt.clicked.connect(lambda: self._add(self.parameter_cmbx.currentText()))
        add_layout.addWidget(add_bt)
        layout.addLayout(add_layout)
        self.param_layout = QVBoxLayout()
        layout.addLayout(self.param_layout)
        layout.addStretch()
        self.add_close_button(layout)
        for name in list(self.kwargs):
            self._add(name)
        self._update_options()

    def _add(self, name):
        if name not in self.parameters:
            return
        meta = deepcopy(self.parameters[name])
        self.kwargs.setdefault(name, meta.get("default"))
        gui = getattr(parameter, meta.pop("gui"))
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(
            gui(
                data=self.kwargs,
                name=name,
                groupbox_layout=False,
                description=self.descriptions.get(name),
                **meta,
            ),
            stretch=1,
        )
        remove_bt = QPushButton(icon("close"), "")
        remove_bt.setToolTip("Remove argument")
        remove_bt.clicked.connect(lambda: self._remove(name, row))
        row_layout.addWidget(remove_bt)
        self.param_layout.addWidget(row)
        self._update_options()

    def _remove(self, name, row):
        self.kwargs.pop(name, None)
        row.deleteLater()
        self._update_options()

    def _update_options(self):
        self.parameter_cmbx.clear()
        self.parameter_cmbx.addItems(
            [name for name in self.parameters if name not in self.kwargs]
        )


class ParameterConfiguration(BaseDialog):
    def __init__(self, param_name, configuration, parent=None):
        super().__init__(parent)
        self.config = configuration
        self.setWindowTitle(f"Configure Parameter: {param_name}")
        layout = QVBoxLayout(self)
        # GUI selection
        selection_layout = QHBoxLayout()
        selection_layout.addWidget(TitleLabel("Select GUI:"))
        gui_cmbx = QComboBox()
        gui_cmbx.addItems([gui.__name__ for gui in parameter_guis])
        gui_cmbx.currentTextChanged.connect(self.update_gui_config)
        selection_layout.addWidget(gui_cmbx)
        layout.addLayout(selection_layout)
        # GUI config
        excluded_params = ["function_name", "parent_widget", "groupbox_layout"]
        layout.addWidget(TitleLabel("GUI Configuration"))
        base_params = {
            name: {"default": param.default, "annotation": param.annotation}
            for name, param in inspect.signature(Param).parameters.items()
            if param.default != inspect.Parameter.empty and name not in excluded_params
        }
        for name, param in base_params.items():
            gui = self._get_type_gui(name, param)
            if gui is not None:
                layout.addWidget(gui)
        # Specific GUI config
        self.specific_label = TitleLabel("Specific GUI Configuration")
        layout.addWidget(self.specific_label)
        self.specific_label.hide()
        self.specific_gui_config_layout = QVBoxLayout()
        layout.addLayout(self.specific_gui_config_layout)
        # Included in the sizes update_gui_config sets
        self.add_close_button(layout)
        # Initialize with appropriate gui
        gui_name = configuration.get("gui") or (
            default_type_guis.get(
                type(self.config.get("default")).__name__, StringGui
            ).__name__
            if self.config.get("default") is not None
            else "StringGui"
        )
        gui_cmbx.setCurrentText(gui_name)

    def _get_type_gui(self, name, param):
        # Get type for gui configuration items
        if param["annotation"] is inspect.Parameter.empty:
            logger.warning(f"No type annotation for parameter '{name}'. Skipping.")
            return None
        types, none_select = split_type_hint(param["annotation"])
        gui_type = types[0]
        if gui_type == "Sequence":
            gui_type = "list"
        default = param["default"]
        if default is inspect.Parameter.empty:
            default = [] if gui_type == "list" else None
        gui = default_type_guis.get(gui_type, MultiTypeGui)(
            data=self.config,
            name=name,
            default=default,
            none_select=none_select,
            groupbox_layout=False,
        )
        return gui

    def update_gui_config(self, gui_name):
        self.config["gui"] = gui_name
        # Remove existing specific gui config widgets
        while self.specific_gui_config_layout.count():
            widget = self.specific_gui_config_layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        # Add new specific gui config widgets
        gui_class = globals()[gui_name]
        config_items = {
            name: {"default": param.default, "annotation": param.annotation}
            for name, param in inspect.signature(gui_class).parameters.items()
            if param.kind
            in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        }
        if len(config_items) == 0:
            self.specific_label.hide()
        else:
            self.specific_label.show()
            for name, param in config_items.items():
                gui = self._get_type_gui(name, param)
                if gui is not None:
                    self.specific_gui_config_layout.addWidget(gui)
        # Recalculate Dialog size
        if self.layout() is not None:
            self.adjustSize()
            self.setMinimumSize(self.sizeHint())
            self.resize(self.sizeHint())


# ToDo: Function Categories
class FunctionImporter(BaseDialog):
    """Analyze Python functions and save them as a plugin folder.

    ``on_saved`` receives the saved configuration path, allowing the application
    to load the plugin. Before, ``on_renamed`` receives the functions renamed
    since the last save, by old name, so that the project can follow them.
    Standalone importers only write files by default.
    ``plugin_name`` and ``destination_dir`` can preselect the save destination.
    ``source`` opens an existing local plugin in place. Only the code of the
    selected function is shown, with its configuration; the rest of the module is
    kept. Installed plugins are opened read-only. ``function`` limits the importer to
    one function of the plugin: only its code and configuration are shown, also
    if it is defined in another file.
    """

    EDIT_WARNING = (
        "Changes are saved to the plugin's files on this device. Until you release "
        "a new version of the plugin, they exist only here; other devices keep "
        "running the released code."
    )

    def __init__(
        self,
        code: str | None = None,
        file_path: str | PathLike | None = None,
        allow_exec: bool = False,
        parent: QWidget | None = None,
        *,
        on_saved: Callable[[Path], None] | None = None,
        plugin_name: str | None = None,
        destination_dir: Path | None = None,
        source: PluginSource | None = None,
        register_on_save: bool = False,
        function: FunctionSource | None = None,
        on_renamed: Callable[[dict[str, str]], None] | None = None,
    ):
        super().__init__(parent)
        self.source = source
        self.function = function
        # Installed plugins can only be viewed.
        self.read_only = source is not None and source.installed
        self._read_only_paths: set[Path] = set()
        self._newlines: dict[Path, str] = {}
        self._original: dict[Path, str] = {}
        self.package_editors: dict[Path, QPlainTextEdit] = {}
        # Lines of a file shown in its editor instead of the whole file.
        self._sections: dict[Path, tuple[int, int]] = {}
        # Encoding and text with original line endings of these files.
        self._raw: dict[Path, tuple[str, str]] = {}
        # The whole module of a plugin. It is not shown, only the lines of the
        # selected function are, in function_editor.
        self.source_editor: QPlainTextEdit | None = None
        self.function_editor: Editor | None = None
        # First and last line (exclusive) of functions in source_editor
        self._function_sections: dict[str, tuple[int, int]] = {}
        # The function shown in function_editor, None if it has no code there
        self._shown_function: str | None = None
        self._syncing_code = False
        self._reload_pending = register_on_save
        # Check code parameter
        # Attributes
        self._file_path: Path | None = None
        self._created_file = False
        self._destination_dir = destination_dir
        self._pkg_dir = destination_dir
        self._plugin_name = plugin_name
        self._source_code = ""
        self._function_lines = {}
        self._tab_functions: dict[str, list[str]] = {}
        self._optional_arguments = {}
        self.plugin_config = {}
        self.func_config = {}
        self.current_func = None
        self.editors = {}
        self.allow_exec = allow_exec
        self._on_saved = on_saved
        self._on_renamed = on_renamed
        self.fixed_categories = {}
        # New names of functions renamed since the last save, by original name
        self._renames: dict[str, str] = {}
        # Names bound in the code and API analysis of the last code analysis
        self._prepared_api = None
        # Check the code shortly after typing pauses.
        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.setInterval(500)
        self._check_timer.timeout.connect(self.check_code)
        # UI
        layout = QHBoxLayout(self)
        self.setWindowTitle("Import Function")
        # Init code editor tabs
        tab_layout = QVBoxLayout()
        if self.read_only:
            hint = QLabel(
                "This plugin is installed in the Python environment and can "
                "only be viewed. To change it, use Copy to edit... in "
                "Plugins > Manage Plugins."
            )
            hint.setWordWrap(True)
            tab_layout.addWidget(hint)
        elif source is not None:
            hint = QLabel(
                "Edits overwrite the local files of the plugin. Saving reloads "
                "enabled plugins and executes their module code; disabled "
                "plugins stay disabled."
            )
            hint.setWordWrap(True)
            tab_layout.addWidget(hint)
            warning = QLabel(self.EDIT_WARNING)
            warning.setObjectName("edit_warning")
            warning.setWordWrap(True)
            tab_layout.addWidget(warning)
        # Load button
        load_bt = QPushButton(icon("load"), "Load File")
        load_bt.clicked.connect(self._load_file_clicked)
        load_bt.setEnabled(source is None)
        api_bt = QPushButton(icon("package"), "Add Package API...")
        api_bt.setEnabled(function is None)
        api_bt.clicked.connect(self._add_api_clicked)
        source_layout = QHBoxLayout()
        source_layout.addWidget(load_bt)
        source_layout.addWidget(api_bt)
        source_layout.addStretch()
        tab_layout.addLayout(source_layout)
        # Selects the function of a plugin source or of a wildcard placeholder
        # Shown before it is in the layout, it would open as a window otherwise.
        self.function_row = QWidget(self)
        self.function_cmbx = SearchComboBox()
        self.function_cmbx.setToolTip("Choose a function or type to search for it")
        self.function_cmbx.currentIndexChanged.connect(self.update_config)
        self.function_cmbx.setEnabled(function is None)
        self.rename_button = QPushButton(self.function_row)
        self.rename_button.setIcon(icon("rename"))
        self.rename_button.setSizePolicy(
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum
        )
        self.rename_button.setToolTip(
            "Rename the function in the code and keep its configuration"
        )
        self.rename_button.clicked.connect(lambda: self.rename_function())
        # A function shown alone may be called from code that is not shown.
        self.rename_button.setVisible(not self.read_only and function is None)
        function_layout = QHBoxLayout(self.function_row)
        function_layout.setContentsMargins(0, 0, 0, 0)
        function_label = TitleLabel("Function")
        function_label.setSizePolicy(
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum
        )
        function_layout.addWidget(function_label)
        function_layout.addWidget(self.function_cmbx, stretch=1)
        function_layout.addWidget(self.rename_button)
        self.function_row.setVisible(source is not None)
        tab_layout.addWidget(self.function_row)
        # Tab widget
        self.tab_widget = QTabWidget()
        self.tab_widget.tabBarClicked.connect(self._tab_selected)
        self.tab_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        tab_layout.addWidget(self.tab_widget)
        layout.addLayout(tab_layout)
        # Reanalyze button
        bt_layout = QHBoxLayout()
        bt_layout.addStretch()
        analyze_bt = QPushButton(icon("reanalyze"), "Re-analyze Code")
        analyze_bt.clicked.connect(self.reanalyze)
        bt_layout.addWidget(analyze_bt)
        dsc_bt = QPushButton(icon("description"), "Change Function Description")
        dsc_bt.clicked.connect(self.change_description)
        bt_layout.addWidget(dsc_bt)
        save_bt = QPushButton(icon("save"), "Save")
        self.save_button = save_bt
        save_bt.setEnabled(not self.read_only)
        save_bt.clicked.connect(self.save)
        bt_layout.addWidget(save_bt)
        self.add_close_button(bt_layout)
        tab_layout.addLayout(bt_layout)
        # Init configuration
        config_layout = QFormLayout()
        config_layout.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint
        )
        layout.addLayout(config_layout)
        self.config_layout = config_layout
        # Add target combobox
        self.target_cmbx = QComboBox()
        self.target_cmbx.addItems(LEVELS)
        self.target_cmbx.setToolTip(
            "file: once per recording\n"
            "subject: once per participant, with a list of the data of all recordings\n"
            "group: once per selected group, with a list of the data of its recordings\n"
            "all: once for all selected groups, with a dict of their data by group"
        )
        self.target_cmbx.currentTextChanged.connect(self.target_cmbx_changed)
        config_layout.addRow("target", self.target_cmbx)
        self.freesurfer_checkbox = QCheckBox("Run in FreeSurfer environment")
        self.freesurfer_checkbox.toggled.connect(self._freesurfer_changed)
        config_layout.addRow("FreeSurfer", self.freesurfer_checkbox)
        # Inputs Configuration
        self.inputs_layout = QFormLayout()
        self.inputs_layout.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint
        )
        config_layout.addRow("Inputs", self.inputs_layout)
        # Outputs Configuration
        self.outputs_layout = QFormLayout()
        self.outputs_layout.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint
        )
        config_layout.addRow("Outputs", self.outputs_layout)
        # Parameter configuration
        self.parameter_layout = QFormLayout()
        self.parameter_layout.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint
        )
        config_layout.addRow("Parameters", self.parameter_layout)

        # Analyze the code if given and populate the UI
        if source is not None:
            self._load_plugin_source()
        elif code is not None:
            self.analyze_code(code)
        elif file_path is not None:
            self.load_file(file_path)

    @property
    def plugin_name(self) -> str:
        if self.file_path is not None:
            plugin_name = Path(self.file_path).stem
        else:
            if self._plugin_name is None:
                self._plugin_name = get_user_input(
                    "How do you want to name this new plugin?",
                    cancel_allowed=False,
                    parent=self,
                )
            plugin_name = self._plugin_name
        if not isinstance(plugin_name, str):
            raise TypeError("A plugin name must be a string.")
        return plugin_name

    @property
    def file_path(self) -> Path | None:
        return self._file_path

    @file_path.setter
    def file_path(self, value):
        if value is not None and isfile(value):
            self._file_path = Path(value)

    def pkg_dir(self) -> Path:
        """Get the destination directory for the plugin."""
        if self._pkg_dir is None:
            directory = get_user_input(
                "Select the folder in which to create the plugin folder.",
                input_type="folder",
                cancel_allowed=False,
                parent=self,
            )
            if directory is None:
                raise ValueError("A plugin destination directory is required.")
            self._pkg_dir = Path(directory)
        return self._pkg_dir

    def load_file(self, file_path: PathLike | str | None = None):
        if file_path is None:
            input_file_path = get_user_input(
                "Select File to load",
                "file",
                file_filter="Python Files (*.py)",
                parent=self,
            )
            if input_file_path:
                file_path = input_file_path
            else:
                return
        with tokenize.open(file_path) as f:
            code = f.read()
        function_defs = self._parse_functions(code)
        prepared = self._prepare_api(code, function_defs, Path(file_path).stem)
        config_path = Path(file_path).with_name(f"{Path(file_path).stem}_config.json")
        config = {}
        if config_path.is_file():
            with open(config_path, encoding="utf-8") as f:
                config = json.load(f, object_hook=type_json_hook)
            pop_plugin_format(config)
            expand_plugin_config(config)
            logger.info(f"Successfully loaded config from {config_path}")
        self.file_path = file_path
        self._created_file = False
        self._pkg_dir = self._destination_dir
        # Reset state from any previously loaded file, otherwise stale
        # function/parameter configs can leak into the newly loaded file.
        self.plugin_config = {}
        self.func_config = config
        self.fixed_categories = {}
        self.current_func = None
        self.analyze_code(code, prepared_api=prepared)

    def _load_file_clicked(self):
        try:
            self.load_file()
        except ApiAnalysisCancelled:
            return
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not load Python functions."
            ).open()

    def _add_api_clicked(self):
        reference = get_user_input(
            "Enter module:function, module:Class or module:Class.method, "
            "optionally followed by -> output names separated by commas.\n\n"
            "module:* adds all public functions of a module, module:Class.* all "
            "public methods of a class.",
            parent=self,
        )
        if reference is None:
            return
        try:
            if "\n" in reference or "\r" in reference:
                raise ValueError("An API entry must be on one line.")
            code = self.get_code()
            if code and not code.endswith("\n"):
                code += "\n"
            self.analyze_code(f"{code}# mne-nodes: {reference}\n")
        except ApiAnalysisCancelled:
            return
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not add package API."
            ).open()

    def _confirm_api_import(self, placeholders: list[ApiPlaceholder]) -> None:
        modules = ", ".join(sorted({entry.module for entry in placeholders}))
        if not ask_user(
            f"Analyzing API placeholders imports these modules: {modules}.\n\n"
            "Importing executes package initialization code. Continue only if "
            "you trust these packages.",
            parent=self,
        ):
            raise ApiAnalysisCancelled()

    @staticmethod
    def _parse_functions(
        code: str, *, allow_empty: bool = False
    ) -> list[ast.FunctionDef]:
        tree = ast.parse(code)
        function_defs = [
            node for node in tree.body if isinstance(node, ast.FunctionDef)
        ]
        if not function_defs and not allow_empty and not parse_api_placeholders(code):
            raise ValueError("The code contains no top-level Python functions.")
        return function_defs

    @staticmethod
    def _argument_defaults(func: ast.FunctionDef) -> dict[str, ast.expr]:
        args = func.args.posonlyargs + func.args.args
        defaults = {
            arg.arg: default
            for arg, default in zip(
                args[len(args) - len(func.args.defaults) :], func.args.defaults
            )
        }
        defaults.update(
            (arg.arg, default)
            for arg, default in zip(func.args.kwonlyargs, func.args.kw_defaults)
            if default is not None
        )
        return defaults

    @staticmethod
    def _updated_gui(config: dict, gui_name: str | None) -> dict:
        """Apply an inferred gui, keeping a configured one that holds the default.

        Type hints and docstrings describe the values a function receives, not
        necessarily the chosen widget, e.g. one of the conditions of a
        ConditionGui. Options the used gui does not take, e.g. those of a
        replaced combo box or those inferred for another gui, are dropped.
        """
        current = getattr(parameter, config.get("gui") or "", None)
        inferred = getattr(parameter, gui_name or "", None)
        if inferred is None or (
            current is not None and current.accepts(config.get("default"))
        ):
            gui = current
        else:
            gui, config = inferred, {**config, "gui": gui_name}
        if gui is None:
            return config
        accepted = {"gui"} | {
            name
            for cls in gui.__mro__
            if issubclass(cls, Param)
            for name in inspect.signature(cls.__init__).parameters
        }
        return {key: value for key, value in config.items() if key in accepted}

    @staticmethod
    def _merge_api_config(previous: dict, generated: dict) -> dict:
        """Keep user choices for arguments still present in the selected API."""
        merged = {**previous}
        merged["inputs"] = {}
        merged["parameters"] = {}
        optional = set(generated["api_optional_arguments"])
        for section in ("inputs", "parameters"):
            for name, metadata in generated[section].items():
                # An argument in both sections takes connected data or a value.
                sections = (section, "inputs", "parameters")
                old_section = next(
                    (key for key in sections if name in previous[key]), section
                )
                chosen = deepcopy(previous[old_section].get(name, metadata))
                if old_section == section == "parameters":
                    chosen = {**deepcopy(metadata), **chosen}
                if old_section == "inputs":
                    chosen["optional"] = name in optional
                merged[old_section][name] = chosen
        merged["outputs"] = {
            name: deepcopy(previous["outputs"].get(name, metadata))
            for name, metadata in generated["outputs"].items()
        }
        # Where the API places the node follows the placeholder
        for key in ("category", "sub_category", "api_optional_arguments"):
            merged[key] = generated[key]
        if "uses_freesurfer" in generated:
            merged.setdefault("uses_freesurfer", generated["uses_freesurfer"])
        # A function may move between a wildcard and an explicit placeholder
        merged.pop("api_placeholder", None)
        if "api_placeholder" in generated:
            merged["api_placeholder"] = generated["api_placeholder"]
        return merged

    @staticmethod
    def _bound_names(code: str, function_defs: list[ast.FunctionDef]) -> set[str]:
        """Return the functions, imports and variables defined by the module."""
        function_names = {func.name for func in function_defs}
        for node in ast.parse(code).body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                function_names.update(
                    alias.asname or alias.name.split(".")[0] for alias in node.names
                )
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                function_names.update(
                    name.id
                    for target in targets
                    for name in ast.walk(target)
                    if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store)
                )
        return function_names

    def _prepare_api(self, code, function_defs, category):
        placeholders = parse_api_placeholders(code)
        function_names = self._bound_names(code, function_defs)
        bindings = function_names | {
            node.name
            for node in ast.parse(code).body
            if isinstance(node, (ast.ClassDef, ast.AsyncFunctionDef))
        }
        duplicates = {
            entry.name
            for entry in placeholders
            if entry.object_name.split(".")[0] in bindings
        }
        if duplicates:
            raise ValueError(
                f"API placeholders conflict with source names: {sorted(duplicates)}."
            )
        generated, skipped = {}, {}
        if placeholders:
            self._confirm_api_import(placeholders)
            # Packages may set up Qt or matplotlib on import, which must happen
            # on the GUI thread, so only the analysis runs in the worker.
            for module in dict.fromkeys(entry.module for entry in placeholders):
                import_module(module)
            generated, skipped = BackgroundTask.run(
                self,
                generate_api_configs,
                title="Analyzing package APIs",
                dialog=True,
                placeholders=placeholders,
                category=category,
                reserved=bindings,
            )
        return function_names, placeholders, generated, skipped

    def analyze_code(self, code, *, prepared_api=None, confirm_removal=False):
        """Update the configuration from the functions of *code*.

        With *confirm_removal*, the user confirms that the configuration of
        functions missing from the code is dropped, otherwise
        :class:`ApiAnalysisCancelled` is raised.
        """
        # Analyze the code to extract inputs and parameters
        function_defs = self._parse_functions(code, allow_empty=self.source is not None)
        if prepared_api is None:
            prepared_api = self._prepare_api(code, function_defs, self.plugin_name)
        function_names, placeholders, generated, skipped = prepared_api
        function_names.update(generated)
        function_names.update(
            name
            for name, config in self.func_config.items()
            if not config.get("api_reference")
            and (
                config.get("module_name")
                or config.get("class_name")
                or "command" in config
            )
        )
        # API metadata of names no longer selected is dropped, e.g. when a
        # local wrapper of the same name replaces a placeholder.
        kept = {
            name: config
            for name, config in self.func_config.items()
            if name in function_names
            and (not config.get("api_reference") or name in generated)
        }
        removed = [name for name in self.func_config if name not in kept]
        if (
            confirm_removal
            and removed
            and not ask_user(
                f"These functions are no longer in the code: {', '.join(removed)}."
                "\n\nTheir configuration will be lost. To rename a function and "
                "keep its configuration, cancel, restore its name in the code and "
                "rename it with the pencil button.\n\nContinue?",
                parent=self,
            )
        ):
            raise ApiAnalysisCancelled()
        self._prepared_api = (set(function_names), placeholders, generated, {})
        self.func_config = kept
        self._source_code = code
        self._function_lines = {}
        self._tab_functions = {}
        self._optional_arguments = {}
        if self.source is None:
            self.clear_editor_tabs()
        elif self.source_editor is not None and code != self.get_code():
            self.source_editor.setPlainText(code)
        code_lines = code.splitlines()
        for placeholder in placeholders:
            names = sorted(
                name
                for name, config in generated.items()
                if name == placeholder.name
                or config.get("api_placeholder") == placeholder.reference
            )
            for name in names:
                new_config = generated[name]
                old_config = self.func_config.get(name)
                if (
                    old_config
                    and old_config.get("api_reference") == new_config["api_reference"]
                ):
                    new_config = self._merge_api_config(old_config, new_config)
                self.func_config[name] = new_config
                self._optional_arguments[name] = set(
                    new_config["api_optional_arguments"]
                )
            if self.source is None:
                # One tab per placeholder line, which may select several functions
                tab = placeholder.name
                editor = self._checked_editor()
                editor.setPlainText(code_lines[placeholder.line - 1])
                self.editors[tab] = editor
                self.tab_widget.addTab(editor, tab)
                self._function_lines[tab] = (placeholder.line - 1, placeholder.line)
                self._tab_functions[tab] = names
        namespace = {}
        if self.allow_exec:
            try:
                exec(code, globals=namespace)  # noqa: S102
            except Exception:  # noqa: BLE001
                exc_tuple = get_exception_tuple()
                ErrorDialog(
                    exc_tuple, self, "There was an error executing the code."
                ).open()
        for func in function_defs:
            fixed = self.fixed_categories.get(
                func.name, {"inputs": [], "parameters": []}
            )
            if func.name not in self.func_config:
                self.func_config[func.name] = {
                    "inputs": {},
                    "parameters": {},
                    "outputs": {},
                    "target": "file",
                    "category": self.plugin_name,
                    "sub_category": None,
                    "description": "",
                    "module_name": None,
                    "class_name": None,
                    "uses_freesurfer": False,
                }
            start_line = (
                min([func.lineno] + [node.lineno for node in func.decorator_list]) - 1
            )
            end_line = func.end_lineno
            self._function_lines[func.name] = (start_line, end_line)
            func_code = "\n".join(code.splitlines()[start_line:end_line])

            # Create a new tab with an editor for the function code
            if self.source is None:
                editor = self._checked_editor()
                self.editors[func.name] = editor
                editor.setPlainText(func_code)
                self.tab_widget.addTab(editor, func.name)
                self._tab_functions[func.name] = [func.name]

            # Extract inputs and parameters from function arguments
            args = func.args.args
            defaults_by_name = self._argument_defaults(func)
            self._optional_arguments[func.name] = set(defaults_by_name)

            # Configure inputs
            input_config = self.func_config[func.name]["inputs"]
            param_config = self.func_config[func.name]["parameters"]
            # Configured parameters stay parameters, also without a default
            inputs = [
                a.arg
                for a in args
                if a.arg not in fixed["parameters"]
                and (
                    (a.arg not in defaults_by_name and a.arg not in param_config)
                    or a.arg in fixed["inputs"]
                    or a.arg in input_config
                )
            ]
            # Add missing input-configurations
            for new_input in [ip for ip in inputs if ip not in input_config]:
                input_config[new_input] = {"accepted_ports": [new_input]}
            for input_name in inputs:
                input_config[input_name]["optional"] = input_name in defaults_by_name
            # Remove old input-configurations
            for old_input in [ipc for ipc in input_config if ipc not in inputs]:
                logger.info(
                    f"Input '{old_input}' no longer present in function '{func.name}'. Removing from configuration."
                )
                del input_config[old_input]

            # Configure parameters
            parameters = [
                a.arg
                for a in args
                if (a.arg not in inputs or a.arg in param_config)
                and a.arg not in fixed["parameters"]
            ]
            # Add fixed parameters moved from inputs
            parameters += fixed["parameters"]
            # Remove old parameters if they are not longer present
            for old_param in [p for p in param_config if p not in parameters]:
                logger.info(
                    f"Parameter '{old_param}' no longer present in function '{func.name}'. Removing from configuration."
                )
                del param_config[old_param]

            # Get type-hints from function definition if exec is allowed
            type_hints = {}
            if func.name in namespace:
                type_hints.update(get_type_hints(namespace[func.name]))

            # Parse the docstring (AST-only, no exec needed) to fill in
            # descriptions and, absent a type hint, guess a parameter's type.
            docstring = ast.get_docstring(func)
            doc = docstring_parser.parse(docstring) if docstring else None
            doc_params = {dp.arg_name: dp for dp in doc.params} if doc else {}
            if doc is not None and not self.func_config[func.name].get("description"):
                self.func_config[func.name]["description"] = (
                    doc.long_description or doc.short_description or ""
                )

            # Update parameter configuration
            for p in parameters:
                if p not in param_config:
                    param_config[p] = {"description": ""}
                doc_param = doc_params.get(p)
                if not param_config[p].get("description") and doc_param is not None:
                    param_config[p]["description"] = doc_param.description or ""

                gui_name = None
                if p in type_hints:
                    # Type-hints from the function if exec allowed
                    types, none_select = split_type_hint(type_hints[p])
                    if none_select:
                        param_config[p]["none_select"] = True
                    if len(types) > 1:
                        gui_name = MultiTypeGui.__name__
                        param_config[p]["types"] = types
                    else:
                        gui_name = default_type_guis[types[0]].__name__
                elif doc_param is not None and doc_param.type_name:
                    # Fall back to the type documented in the docstring
                    parsed = parse_docstring_type(doc_param.type_name)
                    if parsed["none_select"]:
                        param_config[p]["none_select"] = True
                    doc_types = [t for t in parsed["types"] if t in default_type_guis]
                    if len(doc_types) > 1:
                        gui_name = MultiTypeGui.__name__
                        param_config[p]["types"] = doc_types
                    elif len(doc_types) == 1:
                        gui_name = default_type_guis[doc_types[0]].__name__
                try:
                    default = ast.literal_eval(defaults_by_name[p])
                except (KeyError, TypeError, ValueError):
                    logger.warning(
                        f"Could not evaluate default value for parameter '{p}' in function '{func.name}'. Default and the gui type need to be set manually."
                    )
                else:
                    # Only fall back to the default's own type when neither a
                    # type hint nor the docstring already resolved a gui.
                    if gui_name is None:
                        gui_name = default_type_guis[type(default).__name__].__name__
                    if default is None:
                        param_config[p]["none_select"] = True
                    param_config[p]["default"] = default
                param_config[p] = self._updated_gui(param_config[p], gui_name)

            # Extract outputs from return statement
            # A bare return or `return None` ends a function early without a result
            returns = [
                r
                for r in _own_returns(func)
                if r.value is not None
                and not (isinstance(r.value, ast.Constant) and r.value.value is None)
            ]
            early_exit = len(returns) < len(_own_returns(func))
            if len(returns) == 0:
                logger.info(
                    f"No return statements found in function '{func.name}'. No outputs will be registered and this node will be a dead end."
                )
            elif len({ast.dump(r.value) for r in returns}) > 1 or (
                early_exit and isinstance(returns[0].value, ast.Tuple)
            ):
                raise_user_attention(
                    f"The return statements of function '{func.name}' differ, so its outputs are not updated. Return the same names everywhere; a bare return is only possible with a single output.",
                    "warning",
                    self,
                )
            else:
                ret = returns[0]
                new_outputs = []
                values = ret.value.elts if isinstance(ret.value, ast.Tuple) else []
                names = [v.id for v in values or [ret.value] if isinstance(v, ast.Name)]
                configured = self.func_config[func.name]["outputs"]
                # Outputs of earlier configurations are kept, as pipelines use them.
                if (
                    returns_only_plots(func.name, names)
                    and len(names) == max(len(values), 1)
                    and not set(names) & set(configured)
                ):
                    configured.clear()
                    continue
                if isinstance(ret.value, ast.Tuple):
                    for op in ret.value.elts:
                        if not isinstance(op, ast.Name):
                            raise_user_attention(
                                f"Return value in function '{func.name}' is not a name. Only constant return values are supported currently.",
                                "warning",
                                self,
                            )
                            continue
                        if op.id not in self.func_config[func.name]["outputs"]:
                            self.func_config[func.name]["outputs"][op.id] = {
                                "accepted_ports": [op.id]
                            }
                        new_outputs.append(op.id)

                elif isinstance(ret.value, ast.Name):
                    if ret.value.id not in self.func_config[func.name]["outputs"]:
                        self.func_config[func.name]["outputs"][ret.value.id] = {
                            "accepted_ports": [ret.value.id]
                        }
                    new_outputs.append(ret.value.id)
                else:
                    raise_user_attention(
                        f"Return value in function '{func.name}' is not a name or tuple of names. Only constant return values are supported currently.",
                        "warning",
                        self,
                    )
                # Remove old configs
                for op_config in [
                    opc
                    for opc in self.func_config[func.name]["outputs"]
                    if opc not in new_outputs
                ]:
                    self.func_config[func.name]["outputs"].pop(op_config)

        # Update parameter configuration
        if self.source is not None:
            self._refresh_functions()
        else:
            self._tab_selected(self.tab_widget.currentIndex())
        self.check_code()
        if skipped:
            self._report_skipped_api(skipped)

    def _report_skipped_api(self, skipped: dict[str, str]) -> None:
        lines = [f"{reference}: {reason}" for reference, reason in skipped.items()]
        if len(lines) > 15:
            lines = [*lines[:15], f"... and {len(lines) - 15} more (see the log)."]
        raise_user_attention(
            "These functions selected with * are skipped. List them separately "
            "with output names or use a wrapper function:\n\n" + "\n".join(lines),
            "info",
            self,
        )

    def clear_editor_tabs(self):
        # Clear editor tabs
        for idx in range(self.tab_widget.count()):
            widget = self.tab_widget.widget(idx)
            widget.deleteLater()
        self.tab_widget.clear()
        self.editors.clear()

    def _selected_function(self) -> str | None:
        """Return the function whose configuration is shown, if any."""
        if self.current_func not in self.func_config:
            current_index = self.tab_widget.currentIndex()
            if current_index < 0:
                return None
            self._tab_selected(current_index)
        return self.current_func if self.current_func in self.func_config else None

    def change_description(self):
        function_name = self._selected_function()
        if function_name is not None:
            DescriptionEditor(self.func_config[function_name], self).open()

    def rename_function(self, new_name: str | None = None) -> None:
        """Rename the selected function in the code and keep its configuration."""
        old_name = self._selected_function()
        if old_name is None:
            return
        if not self._renamable(old_name):
            raise_user_attention(
                "Only functions defined in the code of this plugin can be renamed.",
                "info",
                self,
            )
            return
        if new_name is None:
            new_name = get_user_input(
                f"New name for {old_name}:", parent=self, text=old_name
            )
            if new_name is None:
                return
            new_name = new_name.strip()
        error = new_name_error(old_name, new_name, set(self.func_config))
        if error is None:
            try:
                code = rename_function_in_code(self.get_code(), old_name, new_name)
            except SyntaxError as syntax_error:
                error = f"Fix the syntax error first: {syntax_error.msg}."
            except ValueError as value_error:
                error = str(value_error)
        if error is not None:
            raise_user_attention(
                f"Could not rename {old_name}: {error}", "warning", self
            )
            return
        self.func_config = {
            new_name if name == old_name else name: value
            for name, value in self.func_config.items()
        }
        for mapping in (self.fixed_categories, self._optional_arguments):
            if old_name in mapping:
                mapping[new_name] = mapping.pop(old_name)
        original = next(
            (key for key, value in self._renames.items() if value == old_name), old_name
        )
        self._renames[original] = new_name
        if original == new_name:
            del self._renames[original]
        self.current_func = new_name
        if self.source is not None:
            self.source_editor.setPlainText(code)
            self._refresh_functions()
            return
        names, placeholders, generated, skipped = self._prepared_api
        names = (names - {old_name}) | {new_name}
        self.analyze_code(code, prepared_api=(names, placeholders, generated, skipped))
        for index in range(self.tab_widget.count()):
            if new_name in self._tab_functions.get(self.tab_widget.tabText(index), []):
                self.tab_widget.setCurrentIndex(index)
                self._tab_selected(index)
                self.function_cmbx.setCurrentText(new_name)
                break

    def _renamable(self, function_name: str) -> bool:
        """Whether the function is defined in the code of this plugin."""
        config = self.func_config[function_name]
        return not (
            any(
                config.get(key)
                for key in ("api_reference", "module_name", "class_name")
            )
            or "command" in config
        )

    def _checked_editor(self) -> "Editor":
        """Create a code editor whose code is checked while typing."""
        editor = Editor()
        editor.textChanged.connect(self._check_timer.start)
        return editor

    def _code_problems(self) -> list[tuple[CodeEditor, int, CodeProblem]]:
        """Return the problems by editor and line in it, as shown in the editor."""
        found = []
        if self.source is None:
            code, firsts = self._assembled_code()
            problems = check_python_code(code)
            for editor, first in firsts:
                found.extend(
                    (editor, problem.lineno - first + 1, problem)
                    for problem in problems
                    if 0 <= problem.lineno - first < editor.blockCount()
                )
            return found
        if self.function_editor is not None:
            return [] if self.read_only else self._function_problems()
        for path, editor in self.package_editors.items():
            if not isinstance(editor, CodeEditor) or path in self._read_only_paths:
                continue
            start = self._sections.get(path, (0, 0))[0]
            found.extend(
                (editor, problem.lineno - start, problem)
                for problem in check_python_code(self._file_text(path), str(path))
                if 0 < problem.lineno - start <= editor.blockCount()
            )
        return found

    def check_code(self) -> list[tuple[CodeEditor, int, CodeProblem]]:
        """Mark the problems of the code in its editors and return them."""
        self._check_timer.stop()
        found = self._code_problems()
        editors = [*self.editors.values(), *self.package_editors.values()]
        editors.append(self.function_editor)
        for editor in editors:
            if isinstance(editor, CodeEditor):
                editor.set_problems(
                    [
                        (line, problem.message, problem.error)
                        for problem_editor, line, problem in found
                        if problem_editor is editor
                    ]
                )
        return found

    def _confirm_code_errors(self) -> bool:
        """Report errors of the code and return whether to save it anyway."""
        errors = [
            (editor, line, problem)
            for editor, line, problem in self.check_code()
            if problem.error
        ]
        if not errors:
            return True
        lines = [
            f"{self.tab_widget.tabText(max(self.tab_widget.indexOf(editor), 0))}, "
            f"line {problem.lineno if self.source is not None else line}: "
            f"{problem.message}"
            for editor, line, problem in errors
        ]
        if len(lines) > 10:
            lines = [*lines[:10], f"... and {len(lines) - 10} more."]
        if self.function_editor is not None:
            self._go_to_source_line(errors[0][2].lineno)
        else:
            self.tab_widget.setCurrentWidget(errors[0][0])
            errors[0][0].go_to_line(errors[0][1])
        message = "The code has errors, marked in red:\n\n" + "\n".join(lines)
        if any(problem.syntax for _, _, problem in errors):
            raise_user_attention(
                f"{message}\n\nFix them before saving.", "warning", self
            )
            return False
        return bool(
            ask_user(
                f"{message}\n\nThey fail when the code runs. Save anyway?", parent=self
            )
        )

    def _sync_functions(self) -> None:
        """Re-analyze the code if functions with a configuration are missing."""
        code = self._analysis_code() if self.source is not None else self.get_code()
        names = self._bound_names(code, self._parse_functions(code, allow_empty=True))
        # Functions not defined in the code are configured otherwise.
        names.update(name for name in self.func_config if not self._renamable(name))
        if set(self.func_config) - names:
            self.analyze_code(code, confirm_removal=True)

    def reanalyze(self):
        # Get code from editors
        code = self.get_code()
        try:
            if self.source is not None:
                for path in self.package_editors:
                    if path.suffix == ".py":
                        self._check_syntax(path, self._file_text(path))
            if self.source is not None:
                code = self._analysis_code()
            self._parse_functions(code, allow_empty=self.source is not None)
            self.analyze_code(code, confirm_removal=True)
        except ApiAnalysisCancelled:
            return
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(), self, "Could not analyze Python functions."
            ).open()

    @staticmethod
    def _populate_config(config_items, layout, config_slot, move_slot=None):
        # Remove existing entries
        while layout.rowCount() > 0:
            layout.removeRow(0)
        # Add entries
        for item in config_items:
            bt_layout = QHBoxLayout()
            if move_slot is not None:
                move_bt = QPushButton()
                move_bt.setSizePolicy(
                    QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum
                )
                move_bt.setIcon(icon("move"))
                move_bt.setToolTip("Move between inputs and parameters")
                move_bt.clicked.connect(partial(move_slot, item))
                bt_layout.addWidget(move_bt)
            ip_bt = QPushButton()
            ip_bt.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
            ip_bt.setIcon(icon("settings"))
            ip_bt.setToolTip("Configure")
            ip_bt.clicked.connect(partial(config_slot, item))
            bt_layout.addWidget(ip_bt)
            layout.addRow(item, bt_layout)

    def _tab_selected(self, idx: int) -> None:
        """Offer the functions of the selected tab, if it is a script tab."""
        if self.source is None:
            names = []
            if 0 <= idx < self.tab_widget.count():
                names = self._tab_functions.get(self.tab_widget.tabText(idx), [])
            current = [
                self.function_cmbx.itemText(i)
                for i in range(self.function_cmbx.count())
            ]
            if names != current:
                self.function_cmbx.blockSignals(True)
                self.function_cmbx.clear()
                self.function_cmbx.addItems(names)
                self.function_cmbx.blockSignals(False)
            self.function_row.setVisible(bool(names))
        self.update_config()

    def update_config(self, *_):
        """Show the configuration of the function selected in the combobox."""
        function_name = self.function_cmbx.itemText(self.function_cmbx.currentIndex())
        if function_name not in self.func_config:
            return
        self.current_func = function_name
        if self.function_editor is not None:
            self._show_function_code(function_name)
        self.rename_button.setEnabled(self._renamable(function_name))
        # Update target
        target = self.func_config[self.current_func].get("target", "file")
        self.target_cmbx.setCurrentText(target)
        self.freesurfer_checkbox.setChecked(
            self.func_config[self.current_func].get("uses_freesurfer", False)
        )
        # Update inputs
        self._populate_config(
            self.func_config[self.current_func]["inputs"],
            self.inputs_layout,
            self.input_configuration,
            self.move_item,
        )
        # Update outputs (without move_button)
        self._populate_config(
            self.func_config[self.current_func]["outputs"],
            self.outputs_layout,
            self.output_configuration,
        )
        # Update parameters
        self._populate_config(
            self.func_config[self.current_func]["parameters"],
            self.parameter_layout,
            self.param_configuration,
            self.move_item,
        )

    def get_code(self):
        if self.source is not None:
            return self._file_text(self.source.script_path)
        return self._assembled_code()[0]

    def _assembled_code(self) -> tuple[str, list[tuple[CodeEditor, int]]]:
        """Return the code with the edited tabs and the first line of each tab."""
        lines = self._source_code.splitlines(keepends=True)
        parts, firsts, previous = [], [], 0
        for name, (start, end) in sorted(
            self._function_lines.items(), key=lambda item: item[1][0]
        ):
            parts.extend(lines[previous:start])
            firsts.append((self.editors[name], sum(p.count("\n") for p in parts) + 1))
            parts.append(self.editors[name].toPlainText() + "\n")
            previous = end
        parts.extend(lines[previous:])
        return "".join(parts), firsts

    def move_item(self, item):
        """Move item between inputs and parameters."""
        class_name = self.func_config[self.current_func].get("class_name")
        if class_name and item == class_name.lower():
            raise_user_attention(
                "The instance used by a method must remain an input.", "warning", self
            )
            return
        if self.current_func not in self.fixed_categories:
            self.fixed_categories[self.current_func] = {"inputs": [], "parameters": []}
        if item in self.func_config[self.current_func]["inputs"]:
            # Remove from input configuration
            self.func_config[self.current_func]["inputs"].pop(item)
            # Add to parameter configuration
            self.func_config[self.current_func]["parameters"].setdefault(item, {})
            # Set to fixed container to avoid reset on reanalyze
            if item in self.fixed_categories[self.current_func]["inputs"]:
                # If changed before from (origin) parameters
                self.fixed_categories[self.current_func]["inputs"].remove(item)
            else:
                # If origin input and changed to parameters
                self.fixed_categories[self.current_func]["parameters"].append(item)
        elif item in self.func_config[self.current_func]["parameters"]:
            # Remove from configuration
            self.func_config[self.current_func]["parameters"].pop(item)
            # Add to input configuration
            optional_args = self._optional_arguments.get(self.current_func, set())
            self.func_config[self.current_func]["inputs"][item] = {
                "accepted_ports": [item],
                "optional": item in optional_args,
            }
            if item in self.fixed_categories[self.current_func]["parameters"]:
                # If changed before from (origin) inputs
                self.fixed_categories[self.current_func]["parameters"].remove(item)
            else:
                # If origin parameter and changed to inputs
                self.fixed_categories[self.current_func]["inputs"].append(item)
        self.update_config()

    def target_cmbx_changed(self, text):
        if self.current_func in self.func_config:
            self.func_config[self.current_func]["target"] = text

    def _freesurfer_changed(self, checked: bool) -> None:
        if self.current_func in self.func_config:
            self.func_config[self.current_func]["uses_freesurfer"] = checked

    def input_configuration(self, input_name):
        config = self.func_config[self.current_func]["inputs"][input_name]
        DataConfiguration(input_name, config, is_input=True, parent=self).open()

    def output_configuration(self, output_name):
        config = self.func_config[self.current_func]["outputs"][output_name]
        DataConfiguration(output_name, config, is_input=False, parent=self).open()

    def param_configuration(self, param_name):
        # Passing the configuration dict works since ParameterWidgets will fill
        # the existing container.
        config = self.func_config[self.current_func]["parameters"][param_name]
        ParameterConfiguration(param_name, config, parent=self).open()

    def _get_config_path(self):
        if self.source is not None:
            return self.source.config_path
        if self.file_path is not None:
            return Path(self.file_path).with_name(f"{self.plugin_name}_config.json")

    def _refresh_functions(self) -> None:
        selected = self.current_func
        self.function_cmbx.blockSignals(True)
        self.function_cmbx.clear()
        function = self.function
        if function is not None and function.name in self.func_config:
            self.function_cmbx.addItem(function.name)
        else:
            self.function_cmbx.addItems(self.func_config)
        if selected in self.func_config:
            self.function_cmbx.setCurrentText(selected)
        self.function_cmbx.blockSignals(False)
        self.update_config()

    def _load_plugin_source(self) -> None:
        source = self.source
        if source is None:
            raise ValueError("An existing plugin source is required.")
        action = "View" if self.read_only else "Edit"
        function = self.function
        if function is None:
            self.setWindowTitle(f"{action} Plugin: {source.script_path.stem}")
        else:
            self.setWindowTitle(f"{action} Function: {function.name}")
            self._sections[function.path] = (function.start, function.end)
        self.file_path = source.script_path
        paths = [source.script_path, source.config_path]
        # A function may be defined in another module, e.g. of a library.
        if function is not None and function.path != source.script_path:
            paths.insert(1, function.path)
            if not function.editable:
                self._read_only_paths.add(function.path)
        if self.read_only:
            self._read_only_paths.update(paths)
        for path in paths:
            if path not in self._read_only_paths and plugin_source_is_installed(path):
                raise ValueError(f"Cannot edit installed environment file '{path}'.")
            open_text = tokenize.open if path.suffix == ".py" else _open_utf8
            with open_text(path) as stream:
                text = stream.read()
                newlines = stream.newlines
            self._newlines[path] = newlines if isinstance(newlines, str) else "\n"
            self._original[path] = text
            if path in self._sections:
                with path.open("rb") as stream:
                    encoding, _lines_read = tokenize.detect_encoding(stream.readline)
                with path.open(encoding=encoding, newline="") as stream:
                    self._raw[path] = (encoding, stream.read())
            if path == source.config_path:
                self.func_config = json.loads(text, object_hook=type_json_hook)
                if isinstance(self.func_config, dict) and pop_plugin_format(
                    self.func_config
                ):
                    raise_user_attention(
                        "A newer version of mne-nodes saved this plugin. Saving it "
                        "here may drop settings this version does not know.",
                        "warning",
                        self,
                    )
                if not isinstance(self.func_config, dict) or not all(
                    isinstance(value, dict) for value in self.func_config.values()
                ):
                    raise ValueError(
                        "Plugin configuration must map function names to objects."
                    )
                expand_plugin_config(self.func_config)
                continue
            # Only the function's file is shown when limited to a function.
            if function is not None and path != function.path:
                continue
            if function is None:
                self._add_function_editor(path, text)
                continue
            editor = self._checked_editor()
            title = path.name
            if path in self._sections:
                start, end = self._sections[path]
                text = "".join(_lines(text)[start:end]).removesuffix("\n")
                editor.set_first_line_number(start + 1)
                title = f"{function.name} ({path.name})"
            editor.setPlainText(text)
            editor.setToolTip(str(path))
            read_only = path in self._read_only_paths
            editor.setReadOnly(read_only)
            self.package_editors[path] = editor
            if read_only:
                title = f"{title} (read-only)"
            self.tab_widget.addTab(editor, title)
            if path == source.script_path:
                self.source_editor = editor
        functions = self._parse_functions(self._analysis_code(), allow_empty=True)
        self._optional_arguments = {
            func.name: set(self._argument_defaults(func)) for func in functions
        }
        self._optional_arguments.update(
            (name, set(config["api_optional_arguments"]))
            for name, config in self.func_config.items()
            if "api_optional_arguments" in config
        )
        self._saved_config = json.dumps(
            self.func_config, sort_keys=True, cls=TypedJSONEncoder
        )
        if function is not None and function.name in self.func_config:
            self.current_func = function.name
        self._refresh_functions()
        self.check_code()

    def _add_function_editor(self, path: Path, text: str) -> None:
        """Keep the module at *path* and add an editor for one of its functions."""
        self.source_editor = QPlainTextEdit(self)
        self.source_editor.hide()
        self.source_editor.setPlainText(text)
        self.source_editor.setReadOnly(self.read_only)
        self.source_editor.textChanged.connect(self._source_code_changed)
        self.package_editors[path] = self.source_editor
        self.function_editor = self._checked_editor()
        self.function_editor.setToolTip(str(path))
        self.function_editor.textChanged.connect(self._function_code_edited)
        self.tab_widget.addTab(self.function_editor, path.name)
        self.tab_widget.tabBar().hide()
        self._function_sections = self._find_functions()

    def _find_functions(self) -> dict[str, tuple[int, int]]:
        """Return the lines of the configured functions in the plugin's module.

        These are those of the function, of the class of a method, or of the
        placeholder of a package API. Code with syntax errors has none.
        """
        code = self.source_editor.toPlainText()
        try:
            tree = ast.parse(code)
            placeholders = parse_api_placeholders(code)
        except (SyntaxError, ValueError):
            return {}
        definitions = {
            node.name: (
                min(n.lineno for n in (node, *node.decorator_list)) - 1,
                node.end_lineno,
            )
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        }
        apis = {entry.reference: (entry.line - 1, entry.line) for entry in placeholders}
        found = {}
        for name, config in self.func_config.items():
            reference = config.get("api_placeholder") or config.get("api_reference")
            section = (
                apis.get(reference)
                or definitions.get(name)
                or definitions.get(config.get("class_name"))
            )
            if section is not None:
                found[name] = section
        return found

    def _show_function_code(self, name: str) -> None:
        """Show the code of a function, or why there is none."""
        # The lines are still known if the code has a syntax error by now.
        self._function_sections.update(self._find_functions())
        section = self._function_sections.get(name)
        self._shown_function = None if section is None else name
        if section is None:
            config = self.func_config[name]
            origin = f"runs the command {' '.join(map(str, config.get('command', [])))}"
            if "command" not in config:
                origin = f"is imported from {config.get('module_name') or 'a package'}"
            text = f"# {name} {origin}, so it has no code here."
        else:
            start, end = section
            lines = _lines(self.source_editor.toPlainText())
            text = "".join(lines[start:end]).removesuffix("\n")
            self.function_editor.set_first_line_number(start + 1)
        self.function_editor.setReadOnly(self.read_only or section is None)
        if text != self.function_editor.toPlainText():
            self._syncing_code = True
            self.function_editor.setPlainText(text)
            self._syncing_code = False
        self.check_code()

    def _source_code_changed(self) -> None:
        """Show the changed code of the module, unless it comes from the editor."""
        if self._syncing_code:
            return
        self._function_sections = self._find_functions() or self._function_sections
        if self.current_func in self.func_config:
            self._show_function_code(self.current_func)

    def _function_code_edited(self) -> None:
        """Put the edited function into the module and move those following it."""
        if self._syncing_code or self._shown_function is None:
            return
        start, end = self._function_sections[self._shown_function]
        lines = _lines(self.source_editor.toPlainText())
        text = self.function_editor.toPlainText()
        if end < len(lines) or lines[end - 1].endswith("\n"):
            text += "\n"
        shift = self.function_editor.blockCount() - (end - start)
        self._syncing_code = True
        self.source_editor.setPlainText("".join([*lines[:start], text, *lines[end:]]))
        self._syncing_code = False
        # Methods of one class or functions of one placeholder share their lines.
        self._function_sections = {
            name: (first, last + shift)
            if first == start
            else (first + shift, last + shift)
            if first > start
            else (first, last)
            for name, (first, last) in self._function_sections.items()
        }

    def _go_to_source_line(self, lineno: int) -> None:
        """Show the function containing a line of the module, if there is one."""
        for name, (start, end) in self._function_sections.items():
            if start < lineno <= end:
                self.function_cmbx.setCurrentText(name)
                self.function_editor.go_to_line(lineno - start)
                return

    def _function_problems(self) -> list[tuple[QPlainTextEdit, int, CodeProblem]]:
        """Return the problems of the module, those shown with the function editor."""
        start, end = self._function_sections.get(self._shown_function, (0, 0))
        path = self.source.script_path
        return [
            (self.function_editor, problem.lineno - start, problem)
            if start < problem.lineno <= end
            else (self.source_editor, problem.lineno, problem)
            for problem in check_python_code(self._file_text(path), str(path))
        ]

    def _file_text(self, path: Path) -> str:
        """Return the text of *path* with the changes made in its editor."""
        editor = self.package_editors.get(path)
        if editor is None:
            return self._original[path]
        if path not in self._sections:
            return editor.toPlainText()
        start, end = self._sections[path]
        lines = _lines(self._original[path])
        section = "".join(lines[start:end])
        text = editor.toPlainText() + ("\n" if section.endswith("\n") else "")
        return "".join(lines[:start]) + text + "".join(lines[end:])

    def _analysis_code(self) -> str:
        """Return the plugin code, with the function if it is in another file."""
        code = self.get_code()
        function = self.function
        if function is None or function.path == self.source.script_path:
            return code
        editor = self.package_editors[function.path]
        return code + "\n\n" + dedent(editor.toPlainText()) + "\n"

    def _write_section(self, path: Path, text: str) -> None:
        """Write the function's new lines of *text* into the file at *path*.

        The other lines keep their bytes, including line endings and encoding.
        """
        encoding, raw = self._raw[path]
        start, end = self._sections[path]
        raw_lines = _lines(raw)
        new_lines = _lines(text)
        new_lines = new_lines[start : len(new_lines) - (len(raw_lines) - end)]
        first = raw_lines[start] if start < len(raw_lines) else "\n"
        ending = first[len(first.rstrip("\r\n")) :] or "\n"
        new_lines = [
            line.removesuffix("\n") + ending if line.endswith("\n") else line
            for line in new_lines
        ]
        raw = "".join(raw_lines[:start] + new_lines + raw_lines[end:])
        path.write_bytes(raw.encode(encoding))
        self._raw[path] = (encoding, raw)

    def _check_syntax(self, path: Path, text: str) -> None:
        """Raise a syntax error of ``text`` and mark its line in the editor."""
        editor = self.package_editors.get(path)
        try:
            ast.parse(text, filename=str(path))
        except SyntaxError as error:
            if editor is self.source_editor and self.function_editor is not None:
                self._go_to_source_line(error.lineno or 1)
            elif isinstance(editor, CodeEditor):
                # Count from the first line shown in the editor.
                lineno = (error.lineno or 1) - self._sections.get(path, (0, 0))[0]
                lineno = min(max(lineno, 1), editor.blockCount())
                self.tab_widget.setCurrentWidget(editor)
                editor.set_problem(lineno, f"{error.msg}")
                editor.go_to_line(lineno)
            raise
        if isinstance(editor, CodeEditor):
            editor.clear_problem()

    def _existing_plugin_contents(self) -> dict[Path, str]:
        if self.source is None:
            raise ValueError("An existing plugin source is required.")
        contents = {path: self._file_text(path) for path in self.package_editors}
        config = json.dumps(self.func_config, sort_keys=True, cls=TypedJSONEncoder)
        contents[self.source.config_path] = (
            self._original[self.source.config_path]
            if config == self._saved_config
            else json.dumps(
                compact_plugin_config(self.func_config), indent=1, cls=TypedJSONEncoder
            )
        )
        return contents

    def _existing_plugin_dirty(self) -> bool:
        return self._reload_pending or any(
            text != self._original[path]
            for path, text in self._existing_plugin_contents().items()
        )

    def _validate_api_configs(self, code: str) -> None:
        placeholders = parse_api_placeholders(code)
        expected = {
            entry.name: entry.reference
            for entry in placeholders
            if not entry.is_wildcard
        }
        configured = {
            name: config["api_reference"]
            for name, config in self.func_config.items()
            if config.get("api_reference")
        }
        wildcards = {entry.reference for entry in placeholders if entry.is_wildcard}
        expanded = {
            config["api_placeholder"]
            for config in self.func_config.values()
            if config.get("api_placeholder")
        }
        explicit = {
            name: reference
            for name, reference in configured.items()
            if not self.func_config[name].get("api_placeholder")
        }
        categories = {
            entry.reference: entry.category or self.plugin_name
            for entry in placeholders
        }
        if (
            expected != explicit
            or wildcards != expanded
            or any(
                entry.outputs is not None
                and list(entry.outputs) != list(self.func_config[entry.name]["outputs"])
                for entry in placeholders
            )
            or any(
                categories[config.get("api_placeholder", config["api_reference"])]
                != config["category"]
                for name, config in self.func_config.items()
                if name in configured
            )
        ):
            raise ValueError("Re-analyze the API placeholders before saving.")
        for name in configured:
            for param_name, metadata in self.func_config[name]["parameters"].items():
                if not metadata.get("gui") or "default" not in metadata:
                    raise ValueError(
                        f"Configure parameter '{param_name}' of '{name}' before saving."
                    )

    def _save_existing_plugin(self) -> Path:
        source = self.source
        if source is None:
            raise ValueError("An existing plugin source is required.")
        if self.read_only:
            raise ValueError("Installed plugins can only be viewed.")
        contents = self._existing_plugin_contents()
        for path, text in contents.items():
            if path.suffix == ".py":
                self._check_syntax(path, text)
                # Function edits keep the encoding of the rest of the file.
                if path not in self._sections:
                    contents[path] = normalize_source_encoding(text)
        self._validate_api_configs(self.get_code())
        if not isinstance(self.func_config, dict) or not all(
            isinstance(value, dict) for value in self.func_config.values()
        ):
            raise ValueError("Plugin configuration must map function names to objects.")
        changed = {
            path: text
            for path, text in contents.items()
            if text != self._original[path]
        }
        for path in changed:
            if path in self._read_only_paths or plugin_source_is_installed(path):
                raise ValueError(f"Cannot edit installed environment file '{path}'.")
            open_text = tokenize.open if path.suffix == ".py" else _open_utf8
            with open_text(path) as stream:
                current = stream.read()
            if current != self._original[path]:
                raise RuntimeError(
                    f"'{path}' changed outside this editor. Reopen it before saving."
                )
        for path, text in changed.items():
            # Keep the line endings of the file, e.g. for version control.
            if path in self._sections:
                self._write_section(path, text)
            else:
                newline = self._newlines.get(path, "\n")
                with path.open("w", encoding="utf-8", newline=newline) as stream:
                    stream.write(text)
            if path in self._sections:
                start, _end = self._sections[path]
                lines = self.package_editors[path].blockCount()
                self._sections[path] = (start, start + lines)
            elif path in self.package_editors:
                self.package_editors[path].setPlainText(text)
            self._original[path] = text
            self._reload_pending = True
        self._saved_config = json.dumps(
            self.func_config, sort_keys=True, cls=TypedJSONEncoder
        )
        return source.config_path

    def save_config(self) -> Path:
        """Write the plugin configuration and return its path."""
        save_path = self._get_config_path()
        if save_path is None:
            raise ValueError("A plugin destination directory is required.")
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(
                compact_plugin_config(self.func_config),
                f,
                indent=1,
                cls=TypedJSONEncoder,
            )
            logger.info(f"Saved config to {save_path}")
        return save_path

    def save(self) -> bool:
        """Save the plugin, displaying errors and reporting whether it succeeded."""
        try:
            if not self._confirm_code_errors():
                return False
            self._sync_functions()
            if self.source is not None:
                config_path = self._save_existing_plugin()
            elif not self.func_config:
                raise ValueError("Load Python functions before saving a plugin.")
            else:
                plugin_name = self.plugin_name
                validate_plugin_name(plugin_name)
                code = normalize_source_encoding(self.get_code())
                ast.parse(code)
                self._validate_api_configs(code)
            if self.source is None and not self._created_file:
                config_path = create_plugin_folder(
                    self.pkg_dir(), plugin_name, code, self.func_config
                )
                self.file_path = config_path.with_name(f"{plugin_name}.py")
                self._created_file = True
            elif self.source is None:
                file_path = self.file_path
                if file_path is None:
                    raise ValueError("The saved plugin source path is missing.")
                file_path.write_text(code, encoding="utf-8")
                config_path = self.save_config()
        except ApiAnalysisCancelled:
            return False
        except Exception:  # noqa: BLE001
            ErrorDialog(
                get_exception_tuple(),
                self,
                "Could not save plugin changes."
                if self.source is not None
                else "Could not save the plugin.",
            ).open()
            return False
        if self._on_saved is not None and (self.source is None or self._reload_pending):
            renames, self._renames = self._renames, {}
            try:
                if renames and self._on_renamed is not None:
                    self._on_renamed(renames)
                self._on_saved(config_path)
            except Exception:  # noqa: BLE001
                ErrorDialog(
                    get_exception_tuple(),
                    self,
                    "Plugin files were saved, but could not be reloaded."
                    if self.source is not None
                    else "The plugin was saved, but could not be loaded.",
                ).open()
                return False
        self._reload_pending = False
        return True

    def closeEvent(self, event):
        if self.source is not None:
            if not self.read_only and self._existing_plugin_dirty():
                answer = ask_user_custom(
                    "Save plugin changes before closing?",
                    buttons=["Save and Close", "Discard Changes"],
                    parent=self,
                )
                if answer is None or (answer and not self.save()):
                    event.ignore()
                    return
            event.accept()
            return
        if not self.func_config:
            event.accept()
            return
        # Check for mandatory configuration items
        warning_msg = "The following mandatory configuration items are missing:\n"
        ok = True
        for func_name, func_config in self.func_config.items():
            # Check function
            if len(func_config.get("inputs", [])) == 0:
                logger.warning(f"Function '{func_name}' has no inputs defined.")
                ok = False
            # Check parameters
            for param_name, param_config in func_config["parameters"].items():
                if "default" not in param_config:
                    warning_msg += f"Parameter '{param_name}' in function '{func_name}' has no default value defined.\n"
                    ok = False
        if ok:
            # Check if configuration was saved
            config_path = self._get_config_path()
            if config_path is not None and isfile(config_path):
                with open(config_path) as f:
                    loaded_config = json.load(f, object_hook=type_json_hook)
                same = json.dumps(
                    compact_plugin_config(loaded_config),
                    sort_keys=True,
                    cls=TypedJSONEncoder,
                ) == json.dumps(
                    compact_plugin_config(self.func_config),
                    sort_keys=True,
                    cls=TypedJSONEncoder,
                )
                if same:
                    event.accept()
                    return
            ans = ask_user_custom(
                "You have unsaved config-changes, to you want to save them before closing?",
                buttons=["Save and Quit", "Quit without saving"],
            )
            if ans and not self.save():
                event.ignore()
                return
            event.accept()
        else:
            warning_msg += "Do you want to close anyway?"
            ans = ask_user(warning_msg, parent=self)
            if ans:
                event.accept()
            else:
                event.ignore()
