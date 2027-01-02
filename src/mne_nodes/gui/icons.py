"""Icons of the application, by meaning, from one icon set.

All icons are Material Design Icons from qtawesome. They are fonts, so they need
no image plugin and take the text color of the current theme. Change an entry
of ``ICONS`` to change the icon everywhere it is used.
"""

import qtawesome as qta
from qtpy.QtCore import QSize
from qtpy.QtGui import QFont, QFontMetrics, QIcon
from qtpy.QtWidgets import QApplication

ICONS = {
    # Files and pipelines
    "new": "mdi6.file-plus-outline",
    "open": "mdi6.folder-open-outline",
    "save": "mdi6.content-save-outline",
    "save_as": "mdi6.content-save-edit-outline",
    "export": "mdi6.export",
    "export_python": "mdi6.language-python",
    "export_notebook": "mdi6.notebook-outline",
    "export_project": "mdi6.folder-zip-outline",
    "export_standalone": "mdi6.script-text-play-outline",
    "file": "mdi6.file-outline",
    "folder": "mdi6.folder-outline",
    "browse": "mdi6.folder-search-outline",
    "load": "mdi6.file-import-outline",
    # Data
    "bids_root": "mdi6.folder-table-outline",
    "import": "mdi6.database-import-outline",
    "manage": "mdi6.database-edit-outline",
    "overview": "mdi6.table-eye",
    "browser": "mdi6.open-in-new",
    "sample": "mdi6.database-arrow-down-outline",
    "subjects": "mdi6.head-outline",
    "brain": "mdi6.brain",
    "freesurfer": "mdi6.head-cog-outline",
    "coregistration": "mdi6.axis-arrow",
    "conditions": "mdi6.tag-multiple-outline",
    "events": "mdi6.timeline-text-outline",
    # Pipeline and nodes
    "run": "mdi6.play",
    "run_all": "mdi6.play-box-multiple-outline",
    "stop": "mdi6.stop",
    "start": "mdi6.play-outline",
    "parameters": "mdi6.cog-outline",
    "save_results": "mdi6.content-save-outline",
    "show_plots": "mdi6.eye-outline",
    "overwrite": "mdi6.file-replace-outline",
    "created": "mdi6.creation",
    "conflicts": "mdi6.file-compare",
    # How a node processes one of several datasets
    "dataset_same": "mdi6.set-center",
    "dataset_own": "mdi6.set-right",
    "dataset_skip": "mdi6.debug-step-over",
    "dataset_joint": "mdi6.call-merge",
    "details": "mdi6.text-box-search-outline",
    # What a run does with a saved output, see gui/dialogs/run_plan_dialog.py
    "output_created": "mdi6.plus-circle",
    "output_updated": "mdi6.autorenew",
    "output_skipped": "mdi6.check-circle-outline",
    "apply": "mdi6.check-all",
    "console": "mdi6.console",
    "sidebar": "mdi6.dock-left",
    "node_code": "mdi6.code-tags",
    "node_plot": "mdi6.chart-line",
    "node_report": "mdi6.file-chart-outline",
    "auto_layout": "mdi6.sitemap-outline",
    # Plugins and code
    "plugin_import": "mdi6.code-braces",
    "plugin_add": "mdi6.puzzle-plus-outline",
    "plugins": "mdi6.puzzle-outline",
    "package": "mdi6.package-variant",
    "uninstall": "mdi6.package-variant-remove",
    "test": "mdi6.test-tube",
    "enable": "mdi6.power-plug-outline",
    "disable": "mdi6.power-plug-off-outline",
    "reanalyze": "mdi6.reload",
    "description": "mdi6.file-document-edit-outline",
    "move": "mdi6.swap-horizontal",
    "expand_all": "mdi6.expand-all-outline",
    "collapse_all": "mdi6.collapse-all-outline",
    "move_up": "mdi6.arrow-up",
    "move_down": "mdi6.arrow-down",
    "group_by": "mdi6.file-tree-outline",
    "file_names": "mdi6.label-outline",
    "regex": "mdi6.regex",
    "settings": "mdi6.cog-outline",
    # Editing
    "add": "mdi6.plus",
    "remove": "mdi6.minus",
    "delete": "mdi6.delete-outline",
    "edit": "mdi6.pencil-outline",
    "rename": "mdi6.form-textbox",
    "copy": "mdi6.content-copy",
    "close": "mdi6.close",
    "clear": "mdi6.close-circle-outline",
    "refresh": "mdi6.refresh",
    "reset": "mdi6.restore",
    "search": "mdi6.magnify",
    "auto": "mdi6.auto-fix",
    "assign": "mdi6.link-variant",
    "list": "mdi6.format-list-bulleted",
    "checklist": "mdi6.format-list-checks",
    "check_all": "mdi6.checkbox-multiple-marked-outline",
    "check_none": "mdi6.checkbox-multiple-blank-outline",
    "yes": "mdi6.check",
    "no": "mdi6.close",
    "table": "mdi6.table-edit",
    # Types of a parameter accepting several
    "type_int": "mdi6.numeric",
    "type_float": "mdi6.decimal",
    "type_bool": "mdi6.checkbox-marked-outline",
    "type_str": "mdi6.format-text",
    "type_list": "mdi6.code-brackets",
    "type_dict": "mdi6.code-braces",
    "type_tuple": "mdi6.code-parentheses",
    "type_combo": "mdi6.form-dropdown",
    "type_checklist": "mdi6.format-list-checks",
    "type_slider": "mdi6.tune-variant",
    "type_array": "mdi6.matrix",
    "type_path": "mdi6.file-outline",
    "type_slice": "mdi6.content-cut",
    "type_dataframe": "mdi6.table",
    "type_datetime": "mdi6.calendar",
    "type_color": "mdi6.palette-outline",
    "type_colormap": "mdi6.gradient-horizontal",
    "type_callable": "mdi6.function-variant",
    # About and messages
    "tour": "mdi6.map-marker-path",
    "documentation": "mdi6.book-open-variant",
    "github": "mdi6.github",
    "error": "mdi6.alert-circle-outline",
    "info": "mdi6.information-outline",
    "license": "mdi6.license",
    "system": "mdi6.desktop-tower-monitor",
}


def icon(name: str, **options) -> QIcon:
    """Return the icon for a meaning in ``ICONS`` or a qtawesome icon name.

    Keyword arguments, e.g. ``color``, are passed to ``qtawesome.icon``.
    """
    return qta.icon(ICONS.get(name, name), **options)


def icon_size(scale: float = 1.0, font: QFont | None = None) -> QSize:
    """Return an icon size of *scale* times the line height of *font*."""
    height = QFontMetrics(font or QApplication.font()).height()
    side = round(height * scale)
    return QSize(side, side)
