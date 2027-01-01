"""Export pipeline code that runs without mne-nodes.

The script imports the functions of the nodes from their packages and calls the
MNE functions loading and saving data itself. What mne-nodes looks up when a
pipeline runs is written into the script: parameters, recordings, groups, event
IDs, paths and the conditions nodes select. Results are saved to a folder set at
the top of the script, without provenance.

Data per route or condition is a dict in the script. Routes are known when
exporting, so the code of each route is written out; conditions can differ
between recordings, so nodes run per condition in a dict comprehension.
"""

import ast
import importlib.metadata
import inspect
import json
import math
import re
import sys
import textwrap
from functools import cached_property
from importlib import import_module
from pathlib import Path

from mne_nodes.backend.array_plot import ARRAY_VIEW, array_plot_code
from mne_nodes.backend.bids_mapping import bids_label
from mne_nodes.backend.code_generation import CodeGenerator, ExportError, _Statement
from mne_nodes.backend.code_node import CODE, code_function
from mne_nodes.backend.conditions import (
    ALL_TRIALS,
    Condition,
    condition_parameter,
    route_conditions,
)
from mne_nodes.backend.coregistration import find_trans
from mne_nodes.backend.function_calls import call_arguments
from mne_nodes.backend.function_meta import FIGURES
from mne_nodes.backend.html_report import REPORT_SUFFIX
from mne_nodes.backend.io_registry import resolve_function_object
from mne_nodes.backend.parameter_functions import function_parameters
from mne_nodes.backend.pipeline_script import DATASET, node_identifier
from mne_nodes.backend.plot_views import DATA, VIEW, figure_input, receiver_input
from mne_nodes.backend.report_contents import contents_code
from mne_nodes.backend.routes import member_names, route_names
from mne_nodes.backend.run_levels import ALL, SUBJECT

# Code lines wrap at this length.
WIDTH = 88

# Helper functions of the script, added if it uses them, in this order
HELPERS = {
    "bids_path": '''
def bids_path(recording, root=BIDS_ROOT):
    """Return the BIDS path of a recording by its file name."""
    return get_bids_path_from_fname(recording).update(root=root)
''',
    "read_raw": '''
def read_raw(recording, preload=True):
    """Load a recording, with its events renamed as in mne-nodes."""
    raw = read_raw_bids(
        bids_path(recording), extra_params={"preload": preload}, verbose=False
    )
    renamed = RENAMED_EVENTS.get(recording, {})
    present = set(raw.annotations.description)
    raw.annotations.rename({old: new for old, new in renamed.items() if old in present})
    return raw
''',
    "read_raw_plain": '''
def read_raw(recording, preload=True):
    """Load a recording."""
    return read_raw_bids(
        bids_path(recording), extra_params={"preload": preload}, verbose=False
    )
''',
    "read_event_id": '''
def read_event_id(recording):
    """Return the event IDs of a recording, else those of its annotations."""
    if EVENT_IDS.get(recording):
        return EVENT_IDS[recording]
    return mne.events_from_annotations(read_raw(recording, preload=False))[1]
''',
    "read_events": '''
def read_events(recording):
    """Return the events of a recording from its annotations."""
    raw = read_raw(recording, preload=False)
    return mne.events_from_annotations(raw, event_id=read_event_id(recording))[0]
''',
    "result_path": '''
def result_path(recording, **entities):
    """Return the file of a result of a recording in RESULTS_ROOT.

    ``entities`` are the BIDS entities of the result, e.g. its suffix.
    """
    path = bids_path(recording, RESULTS_ROOT).update(check=False, **entities)
    path.mkdir(exist_ok=True)
    return path.fpath
''',
    "label": '''
def label(key):
    """Return a route or condition for file names, e.g. 'AuditoryLeft'."""
    parts = re.split(r"[^A-Za-z0-9]+", key)
    return "".join(part[:1].upper() + part[1:] for part in parts)
''',
    "save_each": '''
def save_each(data, write, recording, **entities):
    """Save a result per route or condition, one file each.

    A JSON file at the path of the result lists the files, for load_each.
    """

    def save(value, description):
        if isinstance(value, dict):
            return {key: save(v, description + label(key)) for key, v in value.items()}
        path = result_path(recording, **{**entities, "description": description})
        write(value, path)
        return path.name

    files = save(data, entities["description"])
    listing = result_path(recording, **{**entities, "extension": ".json"})
    listing.write_text(json.dumps(files, indent=2), encoding="utf-8")
''',
    "load_each": '''
def load_each(read, recording, **entities):
    """Load a result saved per route or condition with save_each."""
    listing = result_path(recording, **{**entities, "extension": ".json"})

    def load(files):
        if isinstance(files, dict):
            return {key: load(value) for key, value in files.items()}
        return read(listing.parent / files)

    return load(json.loads(listing.read_text(encoding="utf-8")))
''',
    "regroup": '''
def regroup(members):
    """Return results of group members per route or condition as lists.

    Members without a route or condition are left out of its list.
    """
    if not members or not isinstance(members[0], dict):
        return members
    keys = dict.fromkeys(key for member in members for key in member)
    return {key: regroup([m[key] for m in members if key in m]) for key in keys}
''',
    "all_routes": '''
def all_routes(data):
    """Return the data of all routes and conditions in one dict.

    Conditions of several routes are named after the route, e.g.
    'compute_evoked-1/auditory'.
    """
    names = [name for conditions in data.values() for name in conditions]
    unique = len(names) == len(set(names)) and not set(names) & set(data)
    return {
        name if unique else f"{route}/{name}": value
        for route, conditions in data.items()
        for name, value in conditions.items()
    }
''',
    "as_list": '''
def as_list(data):
    """Return data as a list, also that of several routes or conditions."""
    if type(data) is dict:
        return [item for value in data.values() for item in as_list(value)]
    return list(data) if type(data) in (list, tuple) else [data]
''',
    "figure_3d": '''
def figure_3d(plot):
    """Return the 3D figure of a plot to draw into, e.g. of a brain or field map."""
    while isinstance(plot, list):
        plot = plot[0]
    # Only field maps can be drawn into brains in mm, which are passed themselves.
    if not hasattr(plot, "_renderer") or getattr(plot, "_units", "m") == "mm":
        return plot
    return plot._renderer.scene()
''',
    "unzip": '''
def unzip(results, count):
    """Return the outputs of a node run per route or condition, a dict each."""
    if not isinstance(results, dict):
        return results
    parts = {key: unzip(value, count) for key, value in results.items()}
    return tuple({key: part[i] for key, part in parts.items()} for i in range(count))
''',
    "once": '''
# Results of nodes that run once per subject
SUBJECT_RESULTS = {}


def once(node, function, **kwargs):
    """Run a node once for the same inputs, e.g. a subject, and reuse its result."""
    key = (node, repr(kwargs))
    if key not in SUBJECT_RESULTS:
        SUBJECT_RESULTS[key] = function(**kwargs)
    return deepcopy(SUBJECT_RESULTS[key])
''',
}
HELPERS |= {
    "with_images": '''
class Images(list):
    """Images of the figures of a plot, for reports."""


# Images for reports of groups, by node and recording
IMAGES = {}


def with_images(n_results, plot, *args, **kwargs):
    """Return the results of a plot function and images of its figures."""
    before = plt.get_fignums()
    result = plot(*args, **kwargs)
    figures = [plt.figure(n) for n in plt.get_fignums() if n not in before]
    for figure in result if isinstance(result, list | tuple) else [result]:
        if not any(figure is known for known in figures):
            figures.append(figure)
    images = Images()
    for figure in figures:
        if hasattr(figure, "savefig"):
            file = BytesIO()
            figure.savefig(file, dpi=120)
            file.seek(0)
            images.append(plt.imread(file))
        elif hasattr(figure, "_renderer") or hasattr(figure, "plotter"):
            # A brain, a field map or another 3D figure
            figure = getattr(figure, "_renderer", figure)
            images.append(figure.plotter.screenshot())
        elif type(figure).__name__ == "MNEQtBrowser":
            # The report takes the image.
            images.append(figure)
    if n_results == 0:
        return images
    return (result, images) if n_results == 1 else (*result, images)
''',
    "route_conditions": f"\n{inspect.getsource(route_conditions)}",
    "add_to_report": f'''
{contents_code()}

def add_to_report(report, title, data, recordings=(), **options):
    """Add a result to a report, per route, condition and recording of a group."""
    if isinstance(data, dict):
        parts = data.items()
    elif (
        isinstance(data, list) and recordings and len(data) == len(recordings)
    ):
        parts = zip([Path(recording).stem for recording in recordings], data)
        recordings = ()
    else:
        try:
            if type(data).__name__ != "Images":
                add_data(report, title, data, **options)
            elif data:
                report.add_figure(data, title)
        except Exception as error:
            # The other contents are still shown.
            print(f"{{title}} is missing in the report: {{error!r}}")
            report.add_html(f"<p>This could not be shown: {{error}}</p>", title)
        return
    for name, part in parts:
        add_to_report(report, f"{{title}}: {{name}}", part, recordings, **options)
''',
}
# The helpers each helper uses
HELPER_USES = {
    "read_raw": ("bids_path",),
    "read_event_id": ("read_raw",),
    "read_events": ("read_raw", "read_event_id"),
    "result_path": ("bids_path",),
    "save_each": ("result_path", "label"),
    "load_each": ("result_path",),
}
# Values per recording: the name of their table, the name of their only value
# if it is the same for all recordings, and a comment
TABLES = {
    "event_ids": ("EVENT_IDS", "EVENT_ID", "The event IDs"),
    "subjects": ("SUBJECTS", "SUBJECT", "The FreeSurfer subjects"),
    "trans": ("TRANS", "TRANS_FILE", "The head-to-MRI transformations"),
    "empty_rooms": ("EMPTY_ROOMS", "EMPTY_ROOM", "The empty-room recordings"),
    "anatomy": ("ANATOMY", "ANATOMY_FILE", "The anatomical images"),
}


def path_literal(path) -> str:
    """Return the code of a path, as raw string if possible."""
    text = str(path)
    if '"' not in text and not text.endswith("\\"):
        return f'Path(r"{text}")'
    return f"Path({text!r})"


def literal(value) -> str:
    """Return the code of a value, e.g. of a parameter, in one line.

    Raises ValueError for values that have no code, e.g. data objects.
    """
    if isinstance(value, str):
        # JSON strings are Python strings, in double quotes.
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Path):
        return path_literal(value)
    if isinstance(value, Condition):
        options = {"events": value.events, "query": value.query}
        arguments = [literal(value.name)]
        arguments += [f"{key}={literal(v)}" for key, v in options.items() if v]
        return f"Condition({', '.join(arguments)})"
    if isinstance(value, float) and not math.isfinite(value):
        return f"float({str(value)!r})"
    if isinstance(value, list | tuple):
        items = [literal(item) for item in value]
        if isinstance(value, list):
            return f"[{', '.join(items)}]"
        return f"({items[0]},)" if len(items) == 1 else f"({', '.join(items)})"
    if isinstance(value, dict):
        items = ", ".join(f"{literal(k)}: {literal(v)}" for k, v in value.items())
        return f"{{{items}}}"
    if type(value).__module__ == "numpy" and hasattr(value, "item"):
        return literal(value.item())
    text = repr(value)
    try:
        same = eval(text, {"__builtins__": {}}) == value
    except (SyntaxError, NameError, TypeError, ValueError):
        same = False
    if not same:
        raise ValueError(f"No code for the value {text}.")
    return text


def pretty(value, indent=0) -> str:
    """Return the code of a value, with one item per line if it is too long.

    ``indent`` is the column the code starts at.
    """
    text = literal(value)
    if indent + len(text) <= WIDTH or not isinstance(value, list | tuple | dict):
        return text
    if isinstance(value, dict):
        items = [
            f"{literal(key)}: {pretty(item, indent + 6 + len(literal(key)))}"
            for key, item in value.items()
        ]
        brackets = "{}"
    else:
        items = [pretty(item, indent + 4) for item in value]
        brackets = "[]" if isinstance(value, list) else "()"
    return block(brackets, items)


def block(brackets: str, items: list[str]) -> str:
    """Return items in brackets, one per line, e.g. those of a dict."""
    inner = "".join(textwrap.indent(f"{item},", "    ") + "\n" for item in items)
    return f"{brackets[0]}\n{inner}{brackets[1]}"


def format_call(function: str, arguments: list[str], indent: int, prefix="") -> str:
    """Return a call, with one argument per line if it is too long.

    ``indent`` is the indentation of the call's line in the script, ``prefix``
    the code before the call on its line, e.g. ``"evoked = "``.
    """
    line = f"{prefix}{function}({', '.join(arguments)})"
    if not arguments or "\n" not in line and indent + len(line) <= WIDTH:
        return line
    return prefix + function + block("()", arguments)


def per_recording(expression: str, indent: int) -> str:
    """Return a list of an expression for each recording of a group."""
    line = f"[{expression} for recording in recordings]"
    if "\n" not in line and indent + len(line) <= WIDTH:
        return line
    loop = textwrap.indent(expression, "    ")
    return f"[\n{loop}\n    for recording in recordings\n]"


def nest(code: str) -> str:
    """Return code indented by one level, except its first line."""
    return textwrap.indent(code, "    ").strip()


class StandaloneCodeGenerator(CodeGenerator):
    """Generate a pipeline script that runs without mne-nodes.

    Parameters
    ----------
    controller : Controller
        The controller of the pipeline.
    node_sequence : dict
        The nodes to run, see ``NodeViewer.get_node_sequence``.
    results_root : str | Path | None
        The folder of the results, by default one in the dataset's derivatives
        named after the pipeline.
    comments : bool
        Whether a comment starts the code of each node.

    Raises
    ------
    ExportError
        If the pipeline uses what the standalone export doesn't support, e.g.
        FreeSurfer commands, or values of the dataset are missing.
    """

    # Loading data again reads its file again.
    reload_dataset = False

    def __init__(self, controller, node_sequence, results_root=None, comments=True):
        self.results_root = results_root
        self._helpers: set[str] = set()
        self._modules: set[str] = set()
        self._from_imports: dict[tuple[str, str], str] = {}
        self._import_roots: dict[str, None] = {}
        self._callables: dict[str, str] = {}
        # Code of functions written into the script
        self._embedded: list[str] = []
        self._node_code: list[str] = []
        self._tables: dict[str, dict] = {key: {} for key in TABLES}
        self._lookups: set[str] = set()
        self._renamed_events: dict[str, dict] = {}
        # Node name -> constant and conditions per recording or group
        self._conditions: dict[str, tuple[str, dict]] = {}
        self._recordings: dict[str, list] = {}
        self._groups: dict[str, dict] = {}
        # Routes and whether data is per condition, by node output
        self._shapes: dict[tuple, tuple[list | None, bool]] = {}
        self._subject_level: set[tuple] = set()
        self._uses_deepcopy = False
        self._problems: list[str] = []
        # Outputs saved to files and plot nodes whose images reports of groups show
        self._saved: set[tuple[str, str]] = set()
        self._group_images: set[str] = set()
        self._uses_subjects_dir = False
        super().__init__(controller, node_sequence, comments=comments)

    @cached_property
    def _installed_modules(self) -> dict[str, list[str]]:
        """Top-level modules of installed packages, read once as it takes seconds."""
        return importlib.metadata.packages_distributions()

    def generate_code(self):
        """Convert the node sequence to the code of a standalone script."""
        new_levels = [
            node["name"]
            for level in (SUBJECT, ALL)
            for node in self.node_sequence.get(level, [])
        ]
        if new_levels:
            raise ExportError(
                f"The standalone export doesn't support nodes that run per subject or "
                f"once for all groups yet: {', '.join(new_levels)}"
            )
        self._find_saved()
        for nodes in self.node_sequence.values():
            for node in nodes:
                if node.get("function_meta") is None:
                    continue
                name = node["name"]
                meta = self.ct.get_function_meta(name)
                if "command" in meta or meta.get("uses_freesurfer"):
                    self._problems.append(
                        f"The node '{name}' runs FreeSurfer or a command, which the "
                        "standalone export doesn't support yet."
                    )
                elif meta.get("report"):
                    self._callables[name] = "add_to_report"
                elif meta.get("plot_node") and "callable_name" not in meta:
                    self._problems.append(f"Choose a view for the node '{name}'.")
                elif meta.get("callable_name") == ARRAY_VIEW:
                    # Its function is part of mne-nodes.
                    function = f"draw_{node_identifier(name)}"
                    self._callables[name] = function
                    parameters = self.ct.func_parameters(name)
                    x = "x" if node["inputs"].get("x") else None
                    self._embedded.append(array_plot_code(function, parameters, "y", x))
                elif meta.get("code_node"):
                    self._callables[name] = function = f"run_{node_identifier(name)}"
                    code = self.ct.parameter(CODE, name)
                    try:
                        ports = list(meta["inputs"]), list(meta["outputs"])
                        added = code_function(function, code, *ports)
                    except (SyntaxError, ValueError) as error:
                        self._problems.append(
                            f"The code of '{name}' can't be exported: {error}"
                        )
                    else:
                        self._node_code.append(added)
                elif receiver_input(meta) is None:
                    self._callables[name] = self._function_reference(name, meta)
        code = super().generate_code()
        if self._problems:
            raise ExportError("\n".join(dict.fromkeys(self._problems)))
        # A table with the same value for all recordings is one value.
        replaced = {
            table: single
            for key, (table, single, _) in TABLES.items()
            if self._collapsed(key)
        }
        replaced |= {
            table: table
            for table, values in self._conditions.values()
            if self._uniform(values)
        }
        for table, single in replaced.items():
            for variable in ("recording", "recordings[0]", "group"):
                code = code.replace(f"{table}[{variable}]", single)
        return code

    def _find_saved(self) -> None:
        """Find what is kept for groups: saved results and images for reports."""
        for node in self.node_sequence.get("file", []):
            if node["checked"]:
                outputs = node.get("save_outputs", node["outputs"])
                self._saved |= {(node["name"], output) for output in outputs}
        for node in self.node_sequence.get("group", []):
            for parameter, producers in node["inputs"].items():
                ports = node["input_ports"].get(parameter, [])
                self._group_images |= {
                    producer
                    for producer, port in zip(producers, ports)
                    if self.is_figures(self.ct, producer, port)
                }

    @staticmethod
    def _uniform(values: dict) -> bool:
        return bool(values) and len({repr(value) for value in values.values()}) == 1

    def _collapsed(self, key: str) -> bool:
        """Whether a table is written as its only value, the same for all."""
        # The helper reading event IDs looks them up by recording.
        if key == "event_ids" and "read_event_id" in self._helpers:
            return False
        return key in self._lookups and self._uniform(self._tables[key])

    def _use(self, helper: str) -> None:
        """Add a helper function and those it uses to the script."""
        for used in HELPER_USES.get(helper, ()):
            self._use(used)
        self._helpers.add(helper)

    def _reserved_names(self, item: str) -> set[str]:
        constants = {name for names in TABLES.values() for name in names[:2]}
        return {
            *constants,
            *HELPERS,
            *self._callables.values(),
            *self._from_imports.values(),
            *(
                f"{node_identifier(name).upper()}_CONDITIONS"
                for name in self._functions
            ),
            "BIDS_ROOT",
            "RESULTS_ROOT",
            "SUBJECTS_DIR",
            "RECORDINGS",
            "GROUPS",
            "RENAMED_EVENTS",
            "SUBJECT_RESULTS",
            "IMAGES",
            "Images",
            "BytesIO",
            "report",
            "Condition",
            "Path",
            "deepcopy",
            "dataclass",
            "field",
            "mne",
            "os",
            "re",
            "sys",
            "json",
            "np",
            "plt",
            "get_bids_path_from_fname",
            "read_raw_bids",
            "recording",
            "recordings",
            "group",
            "condition",
            "route",
            "data",
        }

    # Imports #####################################################################
    def _function_reference(self, name: str, meta: dict) -> str:
        """Return the code naming the function of a node, importing it."""
        attribute = meta.get("callable_name", self.base_func_name(name))
        plugin = self.ct.plugins.get(meta.get("plugin"))
        function = resolve_function_object(meta, attribute, plugin)
        if function is None:
            self._problems.append(f"The function of the node '{name}' is not found.")
            return node_identifier(name)
        modules = [
            meta.get("module_name"),
            getattr(function, "__module__", None),
            getattr(plugin, "__name__", None),
        ]
        return self._reference(function, attribute.split(".")[-1], modules)

    def _reference(self, function, attribute: str, modules) -> str:
        """Return the code naming ``function``, the ``attribute`` of a module.

        MNE's functions are named from ``mne``, e.g. ``mne.read_epochs``. Others
        are imported from the first of ``modules`` providing them, local plugins
        from their folder.
        """
        for module_name in dict.fromkeys(m for m in modules if m):
            try:
                module = sys.modules.get(module_name) or import_module(module_name)
            except ImportError:
                continue
            if getattr(module, attribute, None) is function:
                break
        else:
            self._problems.append(f"The function '{attribute}' can't be imported.")
            return attribute
        top = module_name.split(".")[0]
        if top == "mne":
            self._modules.add("mne")
            return f"{module_name}.{attribute}"
        key = (module_name, attribute)
        if key not in self._from_imports:
            used = set(self._from_imports.values())
            alias, number = attribute, 2
            while alias in used:
                alias, number = f"{attribute}_{number}", number + 1
            self._from_imports[key] = alias
            if top not in self._installed_modules:
                path = Path(sys.modules[top].__file__)
                root = path.parents[1] if path.name == "__init__.py" else path.parent
                self._import_roots[str(root)] = None
        return self._from_imports[key]

    def _io_reference(self, match) -> tuple[str | None, str | None]:
        """Return the method name, or the code naming the function, of I/O."""
        meta = self.ct.io_meta_for(match)
        if meta.get("class_name"):
            return match.function.split(".")[-1], None
        if not match.builtin:
            return None, self._function_reference(match.function, meta)
        function = resolve_function_object(meta, match.function)
        return None, self._reference(function, match.function, [meta["module_name"]])

    # Loops #######################################################################
    def _begin_loop(self, target, selection_type, items):
        self._target = target
        self._selection_type = selection_type
        if target == "group":
            groups = self.ct.get_group_by(selection_type)
            self._items = {
                group: [path.basename for path in groups.get(group, [])]
                for group in items
            }
        else:
            self._items = {item: [item] for item in items}

    def _loop_header(self, target, selection_type, items, planned):
        if target == "group":
            self._groups.setdefault(selection_type, {}).update(self._items)
            return (
                f"for group, recordings in GROUPS[{literal(selection_type)}].items():\n"
            )
        recordings = self._recordings.setdefault(selection_type, [])
        recordings += [item for item in items if item not in recordings]
        return f"for recording in RECORDINGS[{literal(selection_type)}]:\n"

    def _members(self) -> list[str]:
        """Return the recordings of the current loop."""
        return [member for members in self._items.values() for member in members]

    def _bake(self, key: str, compute) -> str:
        """Add the value of each recording of the loop to a table.

        Returns the code of the value for ``recording``.
        """
        for member in self._members():
            if member in self._tables[key]:
                continue
            try:
                self._tables[key][member] = compute(member)
            except (FileNotFoundError, ValueError) as error:
                self._problems.append(str(error))
        self._lookups.add(key)
        return f"{TABLES[key][0]}[recording]"

    # Data of the dataset #########################################################
    def _dataset_code(self, kind, port, target, item):
        expression = self._dataset_expression(kind)
        if target == "group":
            return per_recording(expression, 4 + len(kind) + 3)
        return expression

    def _dataset_expression(self, kind: str) -> str:
        """Return the code loading data of the dataset for ``recording``."""
        ct = self.ct
        if kind in ("raw", "info", "events", "event_id"):
            # Events renamed in the condition sets, for read_raw
            for member in self._members():
                if member not in self._renamed_events:
                    self._renamed_events[member] = ct._changed_event_id(member)[1]
        if kind in ("raw", "info"):
            self._use("read_raw")
            return (
                "read_raw(recording)"
                if kind == "raw"
                else ("read_raw(recording, preload=False).info")
            )
        if kind in ("events", "event_id"):
            lookup = self._bake("event_ids", ct.event_id)
            if kind == "events":
                self._use("read_events")
                return "read_events(recording)"
            if all(self._tables["event_ids"].values()):
                return lookup
            self._use("read_event_id")
            return "read_event_id(recording)"
        if kind == "raw_er":
            self._use("read_raw")
            lookup = self._bake(
                "empty_rooms",
                lambda member: (
                    ct.resolve_empty_room(ct.recording_path(member)).basename
                ),
            )
            return f"read_raw({lookup})"
        if kind == "trans":
            root = ct.ensure_deriv_root(interactive=False)
            others = ct.other_derivative_roots()

            def trans(member):
                path = find_trans(ct.recording_path(member), root, others)
                if path is None:
                    raise FileNotFoundError(f"No transformation for {member}.")
                return str(path)

            self._modules.add("mne")
            return f"mne.read_trans({self._bake('trans', trans)})"
        if kind == "subject":
            return self._bake(
                "subjects",
                lambda member: ct.resolve_recording_subject(ct.recording_path(member)),
            )
        if kind == "anat":
            lookup = self._bake(
                "anatomy", lambda member: str(ct.load_anat(ct.recording_path(member)))
            )
            return f"Path({lookup})"
        raise ValueError(f"Unknown data of the dataset: {kind}")

    # Saved results ###############################################################
    def _path_arguments(self, fields: dict, recording: str) -> list[str]:
        """Return the arguments of ``result_path`` for a result."""
        self._use("result_path")
        arguments = [recording]
        if self._target == "group":
            arguments.append("subject=group")
        return arguments + [f"{key}={literal(value)}" for key, value in fields.items()]

    def _derivative_load(self, node, parameter, key, item, assign, statements):
        name = node["name"]
        in_report = self.ct.get_input_meta(name, parameter).get("accepts_any")
        if in_report:
            if self.is_figures(self.ct, *key):
                variable = assign(key, FIGURES)
                images = f"IMAGES.get(({literal(key[0])}, recording), Images())"
                code = self._assignment(variable, per_recording(images, 4))
                statements.append(_Statement(code, name, assigns=(variable,)))
                return variable
            if key not in self._saved:
                self._problems.append(
                    f"Turn on Save for '{key[1]}' of '{key[0]}', which the report "
                    f"'{name}' shows for groups."
                )
                return None
            # Each source is read by its own type.
            node = {**node, "input_ports": {parameter: [key[1]]}}
        match, fields, load_name = self.resolve_read(self.ct, name, parameter, node)
        if match is None:
            return None
        if key[0] != DATASET:
            fields = self.saved_fields(self.ct, fields, key[0], key[1])
        shape = self._shapes.get(
            key, (None, parameter in node.get("condition_inputs", []))
        )
        method, reader = self._io_reference(match)
        if method is not None:
            self._problems.append(f"Reading with '{match.function}' isn't supported.")
            return None
        kwargs = dict(self.ct.get_input_meta(name, parameter).get("read_kwargs") or {})
        if match.function.endswith("read_evokeds") and load_name == "evoked":
            kwargs.setdefault("condition", 0)
        options = [f"{k}={literal(v)}" for k, v in kwargs.items()]
        # Results of groups are those of their recordings, with "recording".
        arguments = [
            argument
            for argument in self._path_arguments(fields, "recording")
            if argument != "subject=group"
        ]
        variable = assign(key, load_name)
        group = self._target == "group"
        indent = 8 if group else 4 + len(variable) + 3
        if shape[0] or shape[1]:
            self._use("load_each")
            read = f"lambda path: {reader}(path, {', '.join(options)})"
            expression = format_call(
                "load_each", [read if options else reader, *arguments], indent
            )
        else:
            path = format_call("result_path", arguments, indent + len(reader) + 1)
            expression = format_call(reader, [path, *options], indent)
        # Reports show the results of each recording.
        if group and (shape[0] or shape[1]) and not in_report:
            self._use("regroup")
            expression = per_recording(expression, 4 + len(variable) + 11)
            expression = format_call("regroup", [expression], 4, f"{variable} = ")
            expression = expression.removeprefix(f"{variable} = ")
        elif group:
            expression = per_recording(expression, 4 + len(variable) + 3)
        self._shapes[key] = shape
        code = self._assignment(variable, expression)
        statements.append(_Statement(code, name, assigns=(variable,)))
        return variable

    @staticmethod
    def _assignment(variable: str, expression: str) -> str:
        """Return an assignment, wrapping a long expression in parentheses."""
        line = f"{variable} = {expression}"
        if "\n" in expression or len(line) + 4 <= WIDTH:
            return line + "\n"
        return f"{variable} = (\n{textwrap.indent(expression, '    ')}\n)\n"

    def _save_statement(self, node, output, outputs, input_types, item):
        name = node["name"]
        match, fields = self.resolve_write(self.ct, name, output, node, input_types)
        if match is None:
            return None
        variable = outputs[list(node["outputs"]).index(output)]
        shape = self._shapes.get((name, output), (None, False))
        meta = self.ct.io_meta_for(match)
        kwargs = dict(self.ct.get_output_meta(name, output).get("write_kwargs") or {})
        if "overwrite" in meta.get("parameters", {}):
            kwargs = {"overwrite": True, **kwargs}
        options = [f"{k}={literal(v)}" for k, v in kwargs.items()]
        method, writer = self._io_reference(match)
        anchor = "recordings[0]" if self._target == "group" else "recording"
        arguments = self._path_arguments(fields, anchor)
        if shape[0] or shape[1]:
            self._use("save_each")
            if method is not None:
                call = f"data.{method}({', '.join(['path', *options])})"
            else:
                call = f"{writer}({', '.join(['path', 'data', *options])})"
            write = f"lambda data, path: {call}"
            return format_call("save_each", [variable, write, *arguments], 4) + "\n"
        path = format_call("result_path", arguments, 8)
        if method is not None:
            return format_call(f"{variable}.{method}", [path, *options], 4) + "\n"
        return format_call(writer, [path, variable, *options], 4) + "\n"

    # Node calls ##################################################################
    def _call_code(
        self, n, node_sources, arguments, outputs, remaining, pending, target
    ):
        name = n["name"]
        meta = self.ct.get_function_meta(name)
        if meta.get("report"):
            return self._report_code(name, node_sources, arguments)
        receiver = receiver_input(meta)
        images = any(self.is_figures(self.ct, name, output) for output in n["outputs"])
        if name not in self._callables and receiver not in arguments:
            if receiver is not None:
                self._problems.append(
                    f"Connect the input '{receiver}' of '{name}' to export it."
                )
            return f"pass  # {name} isn't supported by the standalone export\n"
        selecting = condition_parameter(meta)
        inputs = {
            parameter: self._input(
                parameter,
                node_sources[parameter],
                variables,
                meta["inputs"].get(parameter, {}),
                pending,
                n.get("matched_routes", {}).get(parameter),
            )
            for parameter, variables in arguments.items()
        }
        routed = [value["routes"] for value in inputs.values() if value["routes"]]
        routes = routed[0] if routed else None
        if any(value != routes for value in routed):
            self._problems.append(
                f"The inputs of '{name}' come from different routes, which the "
                "standalone export doesn't support."
            )
        per_condition = [v for v in inputs.values() if v["conditions"]]
        conditions = bool(per_condition or selecting)
        for output in n["outputs"]:
            self._shapes[(name, output)] = (routes, conditions)
        subject_level = (
            not routes
            and not conditions
            and receiver is None
            and not images
            and bool(outputs)
            and bool(node_sources)
            and all(
                key in self._subject_level
                or (key[0] == DATASET and key[1] in ("subject", "anat"))
                for members in node_sources.values()
                for key, _ in members
            )
        )
        if subject_level:
            self._subject_level.update((name, output) for output in n["outputs"])
        parameters = self._parameters(name, meta, selecting, arguments)
        # The key of a condition in the inputs and the code of the conditions
        key, source = None, None
        if selecting is not None:
            key = "condition.name"
            source = self._selection(name, selecting, bool(per_condition))
            split = next((v["source"] for v in inputs.values() if v["routes"]), None)
            if split is not None and not per_condition:
                self._use("route_conditions")
                selected = source

                def source(route):
                    """Return the code of the conditions which the route has."""
                    others = ", ".join(split(r) for r in routes if r != route)
                    return (
                        f"route_conditions({selected(route)}, [{split(route)}], "
                        f"[{others}])"
                    )
        elif conditions:
            key = "condition"
            source = per_condition[0]["source"]

        def call(route, last_route, indent, prefix=""):
            """Return the call of the node for a route, per condition if any."""
            values = {
                parameter: value["leaf"](route, key, last_route)
                for parameter, value in inputs.items()
            }
            if meta.get("plot_node") and receiver is None and DATA in values:
                values = {meta["argument"]: values.pop(DATA), **values}
            if (figure := figure_input(meta)) in values:
                self._use("figure_3d")
                values[figure] = f"figure_3d({values[figure]})"
                for argument, value in meta.get("figure_arguments", {}).items():
                    values[argument] = literal(value)
            if selecting is not None:
                values[selecting] = "condition"
            if receiver is not None:
                method = self.base_func_name(meta.get("callable_name", name))
                function = f"{values.pop(receiver)}.{method.split('.')[-1]}"
            else:
                function = self._callables[name]
            args = self._arguments(name, meta, {**values, **parameters})
            if subject_level:
                self._use("once")
                function, args = "once", [literal(name), function, *args]
            if images:
                self._use("with_images")
                function, args = "with_images", [str(len(outputs) - 1), function, *args]
            return format_call(function, args, indent, prefix)

        def available(route):
            """Return the condition of the input that the node also selects."""
            if selecting is not None and per_condition:
                return f"condition.name in {per_condition[0]['source'](route)}"
            return None

        def loop(route):
            """Return the loop of a comprehension over the conditions."""
            text = f"for condition in {source(route)}"
            return f"{text} if {available(route)}" if available(route) else text

        def result(route, last_route, indent, prefix=""):
            """Return the code of the node's results for a route."""
            if not conditions:
                return call(route, last_route, indent, prefix)
            item = call(route, last_route, indent + 4, f"{key}: ")
            return f"{prefix}{{\n    {nest(item)}\n    {loop(route)}\n}}"

        if not outputs:
            code = ""
            for index, route in enumerate(routes or [None]):
                last = routes is None or index == len(routes) - 1
                if conditions and available(route):
                    code += (
                        f"for condition in {source(route)}:\n"
                        f"    if {available(route)}:\n"
                        f"        {nest(nest(call(route, last, 12)))}\n"
                    )
                elif conditions:
                    code += f"{loop(route)}:\n    {nest(call(route, last, 8))}\n"
                else:
                    code += call(route, last, 4) + "\n"
            return code
        target_code = ", ".join(outputs)
        keep = ""
        if images and target == "file" and name in self._group_images:
            keep = f"IMAGES[{literal(name)}, recording] = {outputs[-1]}\n"
        if not routes and not conditions:
            return call(None, True, 4, f"{target_code} = ") + "\n" + keep
        if routes:
            entries = [
                result(route, i == len(routes) - 1, 8, f"{literal(route)}: ")
                for i, route in enumerate(routes)
            ]
            expression = block("{}", entries)
        else:
            expression = result(None, True, 4)
        if len(outputs) > 1:
            self._use("unzip")
            expression = f"unzip({expression}, {len(outputs)})"
        return self._assignment(target_code, expression) + keep

    def _report_code(self, name, node_sources, arguments) -> str:
        """Return the code writing a report with the contents of a report node."""
        ct = self.ct
        self._use("add_to_report")
        self._modules.add("mne")
        parameters = ct.func_parameters(name)
        group = self._target == "group"
        recording = "recordings[0]" if group else "recording"
        title = "Path(recording).stem"
        if parameters["title"]:
            title = literal(parameters["title"])
        elif group:
            title = f'f"{self._selection_type.capitalize()} {{group}}"'
        code = f'report = mne.Report(title={title}, verbose="warning")\n'
        contents = [
            (key, dataset, variable)
            for parameter, variables in arguments.items()
            for (key, dataset), variable in zip(
                node_sources[parameter], variables, strict=True
            )
        ]
        labels = member_names([key for key, *_ in contents])
        for label, (key, dataset, variable) in zip(labels, contents, strict=True):
            values = [
                "report",
                literal(f"Dataset: {key[1]}" if dataset else label),
                variable,
            ]
            # Results of group nodes belong to the group, not to its recordings.
            if group and (dataset or ct.function_target(key[0]) != "group"):
                values.append("recordings")
            values += self._report_options(key, dataset, recording)
            if not parameters["raw_psd"]:
                values.append("raw_psd=False")
            code += format_call("add_to_report", values, 4) + "\n"
        label = bids_label(f"group_{name}" if group else name, "node")
        fields = {"suffix": REPORT_SUFFIX, "extension": ".html", "description": label}
        path = format_call("result_path", self._path_arguments(fields, recording), 8)
        # Many reports would open as many tabs.
        opens = parameters["open_report"] and len(self._items) == 1
        options = [path, "overwrite=True", f"open_browser={opens}"]
        # The script contains all parameters.
        code += 'report.add_code(Path(__file__), "Processing")\n'
        return code + format_call("report.save", options, 4) + "\n"

    def _report_options(self, key, dataset: bool, recording: str) -> list[str]:
        """Return the arguments with what a report needs to show some types of data."""
        if self.is_figures(self.ct, *key):
            return []
        types = [key[1]]
        if not dataset:
            meta = self.ct.get_output_meta(*key)
            types += meta.get("accepted_ports") or []
        types = " ".join(types).lower()
        options = []
        if re.search("cov|trans|event", types):
            info = self._dataset_expression("info")
            options.append(
                f"info=lambda: {info.replace('(recording', f'({recording}')}"
            )
        if re.search("trans|stc|source|fwd|forward|inv", types):
            self._uses_subjects_dir = True
        if re.search("trans|stc|source", types):
            try:
                for member in self._members():
                    self.ct.resolve_recording_subject(self.ct.recording_path(member))
            except FileNotFoundError:
                return options
            subject = self._dataset_expression("subject")
            options.append(f"subject=lambda: {subject.replace('recording', recording)}")
        return options

    def _input(
        self, parameter, members, variables, meta, pending, matched=None
    ) -> dict:
        """Describe the data of an input.

        ``matched`` maps the names of its routes to those of another input.

        Returns a dict with the routes the node runs for (``routes``), whether
        it runs per condition of the input (``conditions``), the code of the
        data per route and condition (``leaf``) and of its conditions
        (``source``).
        """
        shapes = [self._shapes.get(key, (None, False)) for key, _ in members]
        # 3D figures can't be copied, and plots are drawn into the same one.
        figures = bool(meta.get("shared_with"))
        later = not figures and any(pending[key] > 0 for key, _ in members)
        has_conditions = shapes[0][1]
        if any(conditions != has_conditions for _, conditions in shapes):
            self._problems.append(
                f"The routes of the input '{parameter}' differ in conditions, "
                "which the standalone export doesn't support."
            )
        if len(members) > 1:
            # Converging routes are named as in mne-nodes, see routes().
            labels = member_names([key for key, _ in members])
            names = route_names(
                [(label, routes) for label, (routes, _) in zip(labels, shapes)]
            )
            codes = [
                code
                for variable, (routes, _) in zip(variables, shapes, strict=True)
                for code in (
                    [f"{variable}[{literal(r)}]" for r in routes]
                    if routes
                    else [variable]
                )
            ]
            route_code = dict(zip([name for name, _ in names], codes, strict=True))
        elif shapes[0][0]:
            route_code = {r: f"{variables[0]}[{literal(r)}]" for r in shapes[0][0]}
        else:
            route_code = None
        if matched:
            route_code = {new: route_code[old] for old, new in matched.items()}
        all_routes = route_code is not None and bool(meta.get("all_routes"))
        all_conditions = bool(meta.get("all_conditions"))
        runs_routes = route_code is not None and not all_routes
        # Combined routes of data per condition still run per condition.
        runs_conditions = has_conditions and not all_conditions

        def data(route):
            if all_routes:
                if len(members) == 1:
                    return variables[0]
                entries = ", ".join(f"{literal(r)}: {c}" for r, c in route_code.items())
                return f"{{{entries}}}"
            return route_code[route] if route_code is not None else variables[0]

        def leaf(route, condition, last_route):
            code = data(route)
            if all_routes and has_conditions:
                if all_conditions:
                    self._use("all_routes")
                    code = f"all_routes({code})"
                else:
                    code = (
                        f"{{route: data[{condition}] for route, data in "
                        f"{code}.items() if {condition} in data}}"
                    )
            elif runs_conditions:
                code = f"{code}[{condition}]"
            # Data used later, or by the next route, is passed as a copy.
            if later or (not figures and not runs_routes and not last_route):
                self._uses_deepcopy = True
                code = f"deepcopy({code})"
            if meta.get("list"):
                self._use("as_list")
                code = f"as_list({code})"
            return code

        def source(route):
            if all_routes:
                return (
                    f"dict.fromkeys(c for data in {data(route)}.values() for c in data)"
                )
            return data(route)

        return {
            "routes": list(route_code) if runs_routes else None,
            "conditions": runs_conditions,
            "leaf": leaf,
            "source": source,
        }

    def _function(self, name: str, meta: dict):
        """Return the function of a node."""
        attribute = meta.get("callable_name", self.base_func_name(name))
        plugin = self.ct.plugins.get(meta.get("plugin"))
        return resolve_function_object(meta, attribute, plugin)

    def _arguments(self, name: str, meta: dict, values: dict[str, str]) -> list[str]:
        """Return the code of the arguments, by position if the function needs it."""
        if meta.get("callable_name") == ARRAY_VIEW or meta.get("code_node"):
            return [f"{key}={value}" for key, value in values.items()]
        is_method = receiver_input(meta) is not None
        positional, keywords = call_arguments(
            self._function(name, meta), values, is_method
        )
        return [
            *(f"{'*' * unpack}{values[key]}" for key, unpack in positional),
            *(f"{key}={value}" for key, value in keywords.items()),
        ]

    def _parameter_function(self, name: str, parameter: str, code: str) -> str:
        """Write the function of a parameter into the script and return its call.

        It is wrapped, as several nodes may define functions of the same name.
        """
        function = f"make_{node_identifier(name)}_{parameter}"
        definition = next(
            node.name
            for node in ast.parse(code).body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        )
        try:
            added = code_function(function, code, [], [definition])
        except (SyntaxError, ValueError) as error:
            self._problems.append(
                f"The function '{parameter}' of '{name}' can't be exported: {error}"
            )
        else:
            # Both runs of a node in several datasets use the same function.
            if added not in self._node_code:
                self._node_code.append(added)
        return f"{function}()"

    def _parameters(
        self, name: str, meta: dict, selecting, connected
    ) -> dict[str, str]:
        """Return the code of the parameters that differ from their default."""
        if meta.get("callable_name") == ARRAY_VIEW or meta.get("code_node"):
            # They are written into its function.
            return {}
        function = self._function(name, meta)
        try:
            signature = inspect.signature(function).parameters
        except (TypeError, ValueError):
            signature = {}
        code = {}
        parameters = self.ct.func_parameters(name, connected)
        try:
            positional, keywords = call_arguments(function, parameters)
        except ValueError as error:
            self._problems.append(f"{name}: {error}")
            return {}
        parameters = {**{key: parameters[key] for key, _ in positional}, **keywords}
        functions = function_parameters(meta, parameters)
        for key, value in parameters.items():
            if key == selecting or (key == VIEW and meta.get("plot_node")):
                continue
            if key in functions:
                code[key] = self._parameter_function(name, key, functions[key])
                continue
            default = getattr(signature.get(key), "default", inspect.Parameter.empty)
            try:
                if default is not inspect.Parameter.empty and bool(default == value):
                    continue
            except (TypeError, ValueError):
                pass
            try:
                code[key] = literal(value)
            except ValueError:
                self._problems.append(
                    f"The parameter '{key}' of '{name}' can't be written as code: "
                    f"{value!r}."
                )
        return code

    def _selection(self, name, selecting, per_condition):
        """Return the code of the conditions a node selects, per route.

        The conditions of each recording or group are written into the script.
        After nodes selecting conditions, a node without a selection gets all
        conditions defined, and runs for those of its input.
        """
        ct = self.ct
        table = f"{node_identifier(name).upper()}_CONDITIONS"
        values = self._conditions.setdefault(name, (table, {}))[1]
        entries = ct.func_parameters(name).get(selecting) or []
        for item, members in self._items.items():
            paths = [ct.recording_path(member) for member in members]
            available = None
            if per_condition and not entries:
                defined = {ALL_TRIALS: None}
                for path in paths:
                    defined.update(dict.fromkeys(ct.conditions(path)))
                available = list(defined)
            recordings = paths if self._target == "group" else paths[0]
            values[item] = ct.selected_conditions(
                name, selecting, recordings, available
            )
        variable = "group" if self._target == "group" else "recording"
        return lambda route: f"{table}[{variable}]"

    # Setup #######################################################################
    def _setup(self) -> str:
        ct = self.ct
        lines = [
            f"# This code was generated by mne-nodes from the pipeline {ct.name!r}.\n",
            "# It runs without mne-nodes: parameters, recordings and conditions are\n",
            "# those at export. Results are saved to RESULTS_ROOT.\n\n",
        ]
        helpers = self._ordered_helpers()
        standard = [
            ("import json", {"save_each", "load_each"} & set(helpers)),
            ("import os", self._needs_subjects_dir()),
            ("import re", "label" in helpers),
            ("import sys", self._import_roots),
            ("from copy import deepcopy", self._uses_deepcopy or "once" in helpers),
            ("from dataclasses import dataclass, field", self._conditions),
            ("from io import BytesIO", "with_images" in helpers),
            ("from pathlib import Path", True),
        ]
        lines += [f"{line}\n" for line, used in standard if used]
        lines.append("\n")
        if self._plots() or self._embedded or "with_images" in helpers:
            lines.append("import matplotlib.pyplot as plt\n")
        if "mne" in self._modules or {"read_event_id", "read_events"} & set(helpers):
            lines.append("import mne\n")
        if any("np." in code for code in self._embedded):
            lines.append("import numpy as np\n")
        bids = [
            name
            for name, helper in (
                ("get_bids_path_from_fname", "bids_path"),
                ("read_raw_bids", "read_raw"),
            )
            if helper in self._helpers
        ]
        if bids:
            lines.append(f"from mne_bids import {', '.join(bids)}\n")
        if self._import_roots:
            lines.append("\n# Local plugins are imported from their folders.\n")
            lines += [
                f"sys.path.insert(0, {path_literal(root)[5:-1]})\n"
                for root in self._import_roots
            ]
        modules: dict[str, list[str]] = {}
        for (module, attribute), alias in self._from_imports.items():
            name = attribute if alias == attribute else f"{attribute} as {alias}"
            modules.setdefault(module, []).append(name)
        if modules:
            lines.append("\n")
        for module, names in modules.items():
            line = f"from {module} import {', '.join(names)}\n"
            if len(line) > WIDTH + 1:
                inner = "".join(f"    {name},\n" for name in names)
                line = f"from {module} import (\n{inner})\n"
            lines.append(line)
        lines += ["\n", *self._constants()]
        if self._plots():
            lines.append("\n# Show figures without stopping the script.\nplt.ion()\n")
        for helper in helpers:
            lines.append("\n" + HELPERS[helper])
        lines += [f"\n\n{code}" for code in (*self._embedded, *self._node_code)]
        # Two blank lines follow functions.
        return "".join(lines) + (
            "\n" if helpers or self._embedded or self._node_code else ""
        )

    def _needs_subjects_dir(self) -> bool:
        return bool(
            self._tables["subjects"]
            or self._tables["anatomy"]
            or self._uses_subjects_dir
        )

    def _ordered_helpers(self) -> list[str]:
        """Return the helpers used, each after those it uses."""
        helpers = [helper for helper in HELPERS if helper in self._helpers]
        if "read_raw" in helpers and not any(self._renamed_events.values()):
            helpers[helpers.index("read_raw")] = "read_raw_plain"
        return helpers

    def _plots(self) -> bool:
        """Whether figures stay open at the end, like mne-nodes keeps them."""
        return bool(self.ct.settings.get("keep_plots_open")) and any(
            "plot" in name for name in self._functions
        )

    def _constants(self) -> list[str]:
        """Return the paths, recordings and other values of the script."""
        ct = self.ct
        results = self.results_root
        if results is None:
            label = re.sub(r"[^A-Za-z0-9._-]+", "-", ct.name).strip("-")
            results = ct.bids_root / "derivatives" / f"{label or 'pipeline'}-standalone"
        lines = [
            f"BIDS_ROOT = {path_literal(ct.bids_root)}\n",
            "# The results of this script, apart from those of mne-nodes\n",
            f"RESULTS_ROOT = {path_literal(results)}\n",
        ]
        if self._needs_subjects_dir():
            subjects_dir = (
                ct.subjects_dir or ct.bids_root / "derivatives" / "freesurfer"
            )
            lines += [
                "# The FreeSurfer subjects, for MNE's functions\n",
                f"SUBJECTS_DIR = {path_literal(subjects_dir)}\n",
                'os.environ["SUBJECTS_DIR"] = str(SUBJECTS_DIR)\n',
            ]

        def constant(comment, name, value):
            lines.append(f"\n# {comment}\n{name} = {pretty(value, len(name) + 3)}\n")

        if self._recordings:
            constant("The recordings, by data type", "RECORDINGS", self._recordings)
        if self._groups:
            constant("The groups and their recordings", "GROUPS", self._groups)
        renamed = {k: v for k, v in self._renamed_events.items() if v}
        if "read_raw" in self._helpers and renamed:
            constant("Events renamed for mne-nodes", "RENAMED_EVENTS", renamed)
        for key, (table, single, comment) in TABLES.items():
            values = self._tables[key]
            if key not in self._lookups or not values:
                continue
            if self._collapsed(key):
                constant(
                    f"{comment} of all recordings", single, next(iter(values.values()))
                )
            else:
                constant(f"{comment}, by recording", table, values)
        if self._conditions:
            lines.append("\n\n" + inspect.getsource(Condition) + "\n")
            for name, (table, values) in self._conditions.items():
                if self._uniform(values):
                    value = next(iter(values.values()))
                    constant(f"The conditions {name} runs for", table, value)
                else:
                    constant(f"The conditions {name} runs for, by item", table, values)
        return lines

    def _footer(self) -> str:
        if not self._plots():
            return ""
        return (
            "# Keep the figures open until they are closed.\nplt.ioff()\nplt.show()\n"
        )
