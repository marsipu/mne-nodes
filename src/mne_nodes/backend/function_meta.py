"""Default values and docstring descriptions for plugin function metadata.

Plugin configurations only need to store values that differ from the defaults
below. Descriptions can be omitted as well, since they are read from the
function's docstring when they are needed.
"""

import html
import inspect
import io
import re
from copy import deepcopy
from functools import cache
from html.parser import HTMLParser
from typing import Any

import docstring_parser

FUNCTION_DEFAULTS = {
    "inputs": {},
    "parameters": {},
    "outputs": {},
    "target": "file",
    "class_name": None,
    "sub_category": None,
}
PORT_DEFAULTS = {"optional": False}
PARAMETER_DEFAULTS = {"none_select": False}
# Names of parameters for the FreeSurfer directory, which the controller fills in
_SUBJECTS_DIR = re.compile(
    r"(fs_?|freesurfer_?)?subjects_?(dir|directory|folder|path|root)", re.IGNORECASE
)
# The end of a sentence, but not of e.g. and similar
_SENTENCE_END = re.compile(r"(?<!e\.g)(?<!i\.e)(?<!etc)(?<!cf)\.(?=\s+[^a-z]|$)")
# Raise it, with a migration on loading, when older plugin configs need one.
PLUGIN_FORMAT_VERSION = 1


# Additional output of plot nodes for reports, see ``offers_figures``
FIGURES = "figures"
# Data types of outputs which are figures
_FIGURE_TYPES = {"fig", "figs", "figure", "brain"}


# Folders with a page per function or class in the online documentation of packages,
# for nodes made from their API without an ``api_url`` of their own
API_URLS = {"mne": "https://mne.tools/stable/generated/"}


def api_url(name: str, func_meta: dict[str, Any]) -> str | None:
    """Return the address of a function in the documentation of its package.

    Only nodes made directly from the API of a package have one. The pages are named
    as by Sphinx autosummary, with methods on the page of their class.
    """
    module = func_meta.get("module_name")
    if not module or not (func_meta.get("api_reference") or func_meta.get("plot_node")):
        return None
    root = func_meta.get("api_url") or API_URLS.get(module.split(".")[0])
    if not root or not root.startswith(("https://", "http://")):
        return None
    name = func_meta.get("callable_name", name)
    owner, _, method = name.partition(".")
    anchor = f"#{module}.{name}" if method else ""
    return f"{root.rstrip('/')}/{module}.{owner}.html{anchor}"


def _is_figure(output: str, meta: dict[str, Any]) -> bool:
    """Whether an output is a figure by its name or an accepted port."""
    types = {
        data_type.lower() for data_type in (output, *meta.get("accepted_ports", []))
    }
    return not _FIGURE_TYPES.isdisjoint(types)


def offers_figures(name: str, func_meta: dict[str, Any]) -> bool:
    """Whether a node is a plot node, whose figures can be saved, hidden or reported.

    Plugins decide this with ``"plot"``. Otherwise, a function plots if its name
    contains "plot" or one of its outputs is a figure.
    """
    outputs = func_meta.get("outputs") or {}
    if (
        func_meta.get("report")
        or "command" in func_meta
        # It runs in another process.
        or func_meta.get("uses_freesurfer")
        # The output of the function itself has priority.
        or FIGURES in outputs
    ):
        return False
    if (plots := func_meta.get("plot")) is not None:
        return plots
    return "plot" in name.lower() or any(
        _is_figure(output, meta) for output, meta in outputs.items()
    )


def figure_outputs(name: str, func_meta: dict[str, Any]) -> list[str]:
    """Names of the outputs of a plot node which are figures, besides ``figures``."""
    if not offers_figures(name, func_meta):
        return []
    outputs = func_meta.get("outputs") or {}
    return [output for output, meta in outputs.items() if _is_figure(output, meta)]


def returns_only_plots(name: str, returned: list[str]) -> bool:
    """Whether a plot function returns nothing but its figures.

    They need no output, as plot nodes have the output ``figures``.
    """
    figures = all(output.lower() in _FIGURE_TYPES for output in returned)
    return "plot" in name.lower() and bool(returned) and figures


def is_subjects_dir(parameter_name: str) -> bool:
    """Whether a parameter is the FreeSurfer directory set in mne-nodes."""
    return _SUBJECTS_DIR.fullmatch(parameter_name) is not None


def pop_plugin_format(config: dict[str, Any]) -> bool:
    """Remove the format version from a loaded plugin config in place.

    Returns whether a newer version of mne-nodes saved the config.
    """
    version = config.pop("format_version", 1)
    return isinstance(version, int) and version > PLUGIN_FORMAT_VERSION


def expand_function_meta(func_meta: dict[str, Any]) -> dict[str, Any]:
    """Fill in omitted default values of a function's metadata in place."""
    for key, default in FUNCTION_DEFAULTS.items():
        func_meta.setdefault(key, deepcopy(default))
    for section in ("inputs", "outputs"):
        for port_name, port_meta in func_meta[section].items():
            for key, default in PORT_DEFAULTS.items():
                port_meta.setdefault(key, default)
            port_meta.setdefault("accepted_ports", [port_name])
    for param_meta in func_meta["parameters"].values():
        for key, default in PARAMETER_DEFAULTS.items():
            param_meta.setdefault(key, default)
    return func_meta


def compact_function_meta(func_meta: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a function's metadata without default values."""
    func_meta = deepcopy(func_meta)
    func_meta.pop("plugin", None)
    if not func_meta.get("description"):
        func_meta.pop("description", None)
    for section in ("inputs", "outputs"):
        for port_name, port_meta in func_meta.get(section, {}).items():
            _drop_defaults(port_meta, PORT_DEFAULTS)
            # Unset options, e.g. an empty suffix, are left out.
            for option in ("all_conditions", "all_routes", "list", "types", "same_as"):
                if not port_meta.get(option, True):
                    port_meta.pop(option)
            for key in [key for key, value in port_meta.items() if value is None]:
                port_meta.pop(key)
            if port_meta.get("accepted_ports") == [port_name]:
                port_meta.pop("accepted_ports")
    for param_meta in func_meta.get("parameters", {}).values():
        _drop_defaults(param_meta, PARAMETER_DEFAULTS)
        if not param_meta.get("description"):
            param_meta.pop("description", None)
    return _drop_defaults(func_meta, FUNCTION_DEFAULTS)


def expand_plugin_config(config: dict[str, Any]) -> dict[str, Any]:
    """Fill in omitted default values for every function of a plugin config.

    Invalid (non-dict) entries are left as they are for validation to report.
    """
    for func_meta in config.values():
        if isinstance(func_meta, dict):
            expand_function_meta(func_meta)
    return config


def compact_plugin_config(
    config: dict[str, Any], versioned: bool = True
) -> dict[str, Any]:
    """Return a copy of a plugin config without default values.

    A *versioned* copy starts with the format version, as plugin files do.
    """
    functions = {
        name: compact_function_meta(meta) if isinstance(meta, dict) else meta
        for name, meta in config.items()
        if name != "format_version"
    }
    if not versioned:
        return functions
    return {"format_version": PLUGIN_FORMAT_VERSION, **functions}


def _drop_defaults(meta: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    for key, default in defaults.items():
        if key in meta and meta[key] == default:
            meta.pop(key)
    return meta


@cache
def docstring_descriptions(obj: Any) -> dict[str, Any]:
    """Read the description of a function or class and its parameters.

    Returns a dict with the rich-text ``description`` of ``obj`` and a
    ``parameters`` dict mapping parameter names to their descriptions.
    """
    docstring = inspect.getdoc(obj)
    if not docstring:
        return {"description": "", "parameters": {}}
    doc = docstring_parser.parse(docstring)
    parameters = {}
    for meta in doc.meta:
        if "param" not in meta.args or not meta.arg_name:
            continue
        description = rst_to_qt_rich_text(meta.description)
        for name in meta.arg_name.split(","):
            parameters[name.strip()] = description
    return {
        "description": rst_to_qt_rich_text(
            doc.long_description or doc.short_description
        ),
        "parameters": parameters,
    }


@cache
def docstring_overview(obj: Any) -> str:
    """Return the summary, description, parameters and notes of ``obj`` as rich text."""
    docstring = inspect.getdoc(obj)
    if not docstring:
        return ""
    doc = docstring_parser.parse(docstring)
    texts = [doc.short_description, doc.long_description]
    names = [
        name.strip()
        for meta in doc.meta
        if "param" in meta.args and meta.arg_name
        for name in meta.arg_name.split(",")
    ]
    if names:
        texts.append("**Parameters:** " + ", ".join(f"``{name}``" for name in names))
    notes = [m.description for m in doc.meta if m.args[:1] == ["notes"]]
    if notes and notes[0]:
        texts.append(f"**Notes:** {notes[0]}")
    # Cross-references like :class:`~mne.Evoked` only work in Sphinx.
    role = re.compile(r":[\w:]+:`~?([^`<]+?)(?:\s*<[^`]*>)?`")
    texts = [role.sub(r"``\1``", text) for text in texts if text]
    return "".join(rst_to_qt_rich_text(text) for text in texts)


def plain_text(text: str) -> str:
    """Return a text, which can be rich text, in one line without markup."""
    text = re.sub(r"</?(?:p|br|li|div)\b[^>]*>", " ", text)
    return " ".join(html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", text)).split())


def first_sentence(text: str) -> str:
    """Return the first sentence of a text, which can be rich text, as plain text."""
    text = plain_text(text.partition("</p>")[0].strip().split("\n\n")[0])
    end = _SENTENCE_END.search(text)
    return text[: end.end()] if end else text


def docstring_summary(obj: Any) -> str:
    """Return the summary line of the docstring of ``obj`` as plain text."""
    docstring = inspect.getdoc(obj)
    if not docstring:
        return ""
    return " ".join((docstring_parser.parse(docstring).short_description or "").split())


@cache
def rst_to_qt_rich_text(text: str | None) -> str:
    """Convert a docstring fragment from reStructuredText to Qt rich text."""
    if not text:
        return ""
    from docutils.core import publish_parts
    from docutils.writers.html5_polyglot import Writer

    parts = publish_parts(
        text,
        writer=Writer(),
        settings_overrides={
            "halt_level": 6,
            "report_level": 5,
            "warning_stream": io.StringIO(),
        },
    )
    parser = _DocutilsHTMLToQtHTML()
    parser.feed(parts["html_body"])
    parser.close()
    return "".join(parser.output).strip()


class _DocutilsHTMLToQtHTML(HTMLParser):
    """Translate docutils CSS classes into markup supported by Qt rich text."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.output = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set(attrs.pop("class", "").split())
        if tag in {"main", "html", "head", "body"}:
            return
        if "literal" in classes:
            self.output.append(
                '<span style="font-family: Source Code Pro, monospace;">'
            )
        elif "literal-block" in classes:
            self.output.append("<pre>")
        else:
            self.output.append("<" + tag)
            for name, value in attrs.items():
                if value is not None:
                    escaped = value.replace("&", "&amp;").replace('"', "&quot;")
                    self.output.append(f' {name}="{escaped}"')
            self.output.append(">")

    def handle_endtag(self, tag):
        if tag in {"main", "html", "head", "body"}:
            return
        self.output.append(f"</{tag}>")

    def handle_data(self, data):
        self.output.append(data)

    def handle_entityref(self, name):
        self.output.append(f"&{name};")

    def handle_charref(self, name):
        self.output.append(f"&#{name};")
