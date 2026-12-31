"""Generate documentation screenshots and GIFs from TOML-configured scenarios.

Every screenshot starts from a fresh, disposable project described by the
``[project]`` table of the configuration file. Its ``steps`` then click, drag,
select or call into widgets before the capture is saved, optionally with
highlight rectangles and labels drawn on top. Every screenshot is taken once
per theme in ``themes``. With ``animation = true``, the steps are recorded as GIF. See
``docs/source/development/screenshots.md`` for the configuration format.

Run from the repository root::

    python -m development.screenshots --output docs/source/_static/screenshots/linux
"""

import argparse
import importlib
import json
import os
import sys
import time
import tomllib
import traceback
from collections import Counter
from collections.abc import Callable, Mapping
from fnmatch import fnmatch
from importlib.resources import files
from pathlib import Path
from shutil import copytree, ignore_patterns
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image
from qtpy.QtCore import QEventLoop, QObject, QPoint, QPointF, QRectF, QSizeF, Qt, QTimer
from qtpy.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QFontMetricsF,
    QImage,
    QKeySequence,
    QPainter,
    QPen,
    QPolygonF,
)
from qtpy.QtTest import QTest
from qtpy.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QGraphicsItem,
    QLayout,
    QMenu,
    QTabWidget,
    QWidget,
)
from shiboken6 import isValid

import mne_nodes
from mne_nodes.backend import controller as controller_module
from mne_nodes.backend.controller import Controller, default_config
from mne_nodes.backend.settings import Settings
from mne_nodes.gui.gui_theme import THEMES, app_font, set_app_font_size, set_app_theme
from mne_nodes.gui.gui_utils import mouseMove, mousePress, mouseRelease

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "docs" / "screenshots" / "screenshots.toml"
DEFAULT_OUTPUT = ROOT / "docs" / "source" / "_static" / "screenshots" / "linux"
BUTTONS = {
    "left": Qt.MouseButton.LeftButton,
    "right": Qt.MouseButton.RightButton,
    "middle": Qt.MouseButton.MiddleButton,
}
# Allowed options per step action; the action key itself holds the target.
ACTIONS = {
    "call": {"args", "kwargs", "store"},
    "create": {"args", "kwargs", "store"},
    "set": {"value"},
    "click": {"item", "button", "double"},
    "hover": {"item"},
    "drag": {"to", "by", "offset", "button", "release", "moves"},
    "select": {"item"},
    "menu": {"item", "offset", "search"},
    "node_picker": {"offset", "search"},
    "type": {"text"},
    "key": {"target"},
    "resize": {"size", "width", "height"},
    "wait": {"timeout"},
    "hold": {"caption"},
    "run": {"timeout"},
    "recipe": {"kwargs"},
}
HIGHLIGHT_KEYS = {
    "target",
    "item",
    "rect",
    "text",
    "color",
    "text_color",
    "fill",
    "width",
    "padding",
    "position",
}
SCREENSHOT_KEYS = {
    "name",
    "capture",
    "size",
    "window_size",
    "font_size",
    "steps",
    "highlights",
    "animation",
    "project",
}
# Milliseconds per frame of an animation while the mouse moves or text is typed
FRAME = 50
TYPE_FRAME = 90
CAPTION_HEIGHT = 44
RECIPES: dict[str, Callable[..., Any]] = {}


class ScreenshotError(RuntimeError):
    """A scenario could not be configured, performed or captured."""


def recipe(func: Callable[..., Any]) -> Callable[..., Any]:
    """Register a Python helper for states that TOML steps cannot express."""
    RECIPES[func.__name__] = func
    return func


def resolve_path(value: str | Path, base: Path) -> Path:
    """Resolve ``resource:`` paths and paths relative to the configuration."""
    value = str(value)
    if value.startswith("resource:"):
        resource = files("mne_nodes.resources") / value.removeprefix("resource:")
        return Path(str(resource))
    path = Path(value)
    return path if path.is_absolute() else base / path


def wait_until(condition: Callable[[], bool], timeout: float, message: str) -> None:
    """Process Qt events until ``condition`` is true or raise after timeout."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise ScreenshotError(message)
        QTest.qWait(50)


def find_item(view: QAbstractItemView, text: str):
    """Return the first model index in a view whose display text is ``text``."""
    model = view.model()
    matches = model.match(
        model.index(0, 0),
        Qt.ItemDataRole.DisplayRole,
        text,
        1,
        Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive,
    )
    if not matches:
        raise ScreenshotError(f"No item '{text}' in {type(view).__name__}.")
    return matches[0]


def item_rect(view: QAbstractItemView, text: str) -> QRectF:
    """Return the viewport rectangle of the whole row containing ``text``."""
    index = find_item(view, text)
    view.scrollTo(index)
    rect = QRectF(view.visualRect(index))
    column = 1
    # List models hide columnCount(), so follow the siblings while they exist.
    while (sibling := index.siblingAtColumn(column)).isValid():
        rect = rect.united(QRectF(view.visualRect(sibling)))
        column += 1
    return rect


def copy_participant(bids_root: Path, source: str, target: str) -> None:
    """Add a participant to a BIDS dataset with the recordings of another one."""
    copytree(bids_root / source, bids_root / target)
    for path in sorted((bids_root / target).rglob(f"{source}*")):
        if path.suffix in (".json", ".tsv", ".vhdr", ".vmrk"):
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace(source, target), encoding="utf-8")
        path.rename(path.with_name(path.name.replace(source, target)))
    participants = bids_root / "participants.tsv"
    lines = participants.read_text(encoding="utf-8").splitlines()
    row = next(line for line in lines if line.startswith(source))
    lines.append(row.replace(source, target))
    participants.write_text("\n".join(lines) + "\n", encoding="utf-8")


class PopupMenu(QMenu):
    """A context menu that stays open for the capture instead of blocking."""

    def exec(self, *args):
        """Show the menu and return without waiting for a selection."""
        self.popup(*args)


class Scenario:
    """A disposable project in which the steps of one screenshot are performed.

    Parameters
    ----------
    project : dict
        The ``[project]`` table of the configuration.
    shot : dict
        The ``[[screenshots]]`` entry to perform.
    base : Path
        Directory of the configuration file for relative paths.
    workdir : Path
        Temporary directory for settings, data and generated files.
    theme : str
        The application theme, e.g. ``"dark"``.
    """

    def __init__(
        self, project: dict, shot: dict, base: Path, workdir: Path, theme: str = "light"
    ):
        self.project = {**project, **shot.get("project", {})}
        self.theme = theme
        self.shot = shot
        self.base = base
        self.workdir = workdir
        self.aliases: dict[str, Any] = {}
        self.popups: list[QWidget] = []
        self.plots: list[QWidget] = []
        self.menu_actions: list[QAction] = []
        self.window = None
        self.controller = None
        # Images of an animation with their duration in ms, recorded from the first
        # "hold" step on.
        self.frames: list[tuple[QImage, int]] = []
        self.caption = ""
        self.cursor: QPoint | None = None
        self.pressed = False

    # ------------------------------------------------------------------
    # Project setup
    # ------------------------------------------------------------------
    def setup(self) -> None:
        """Create the project, its window and the configured node graph."""
        from mne_nodes.gui.main_window import MainWindow

        project = self.project
        os.environ["MNENODES_SETTINGS_DIR"] = str(self.workdir / "settings")
        settings = Settings()
        settings.set("first_start", False)
        settings.set("app_theme", self.theme)
        settings.set("keep_plots_open", False)
        settings.set("log_file_path", self.workdir / "mne_nodes.log")
        bids_root = self._copy_dataset("bids", project)
        settings.set("bids_root", bids_root)
        set_app_theme()
        set_app_font_size(self.shot.get("font_size", project.get("font_size", 12)))
        pipeline = self.workdir / "pipeline.json"
        config = {**default_config, "name": project.get("name", "Documentation")}
        pipeline.write_text(json.dumps(config), encoding="utf-8")
        self.controller = Controller(config_path=pipeline, settings=settings)
        for plugin in project.get("plugins", []):
            self.controller.load_plugin_path(resolve_path(plugin, self.base))
        for spec in project.get("imports", []):
            self._import_functions(spec)
        self._select_inputs(self.controller)
        self.window = MainWindow(self.controller)
        size = self.shot.get("window_size", project.get("window_size", [1800, 900]))
        self.window.setFixedSize(*size)
        self.window.menuBar().setNativeMenuBar(False)
        self.window.finalize_controller_setup()
        self._build_nodes()
        QTest.qWaitForWindowExposed(self.window)
        # Embedded node widgets resize once shown, which re-runs the auto-layout.
        QTest.qWait(200)
        viewer = self.window.viewer
        viewer.zoom_to_nodes()
        viewer.ensure_visible(viewer._combined_rect(viewer.nodes.values()))

    def _copy_dataset(self, folder: str, spec: dict) -> Path:
        """Copy the dataset, optionally with another name and more participants."""
        bids_root = self.workdir / folder
        copytree(
            resolve_path(self.project["dataset"], self.base),
            bids_root,
            # Test derivatives of tiny_bids are not shown
            ignore=ignore_patterns("test-data"),
        )
        if "dataset_name" in spec:
            path = bids_root / "dataset_description.json"
            description = json.loads(path.read_text(encoding="utf-8"))
            description["Name"] = spec["dataset_name"]
            path.write_text(json.dumps(description), encoding="utf-8")
        for number in range(11, 10 + spec.get("participants", 1)):
            copy_participant(bids_root, "sub-01", f"sub-{number}")
        return bids_root

    def _select_inputs(self, controller: Controller) -> None:
        for datatype, patterns in self.project.get("inputs", {}).items():
            items = controller.get_datatype_items(datatype)
            selected = [i for i in items if any(fnmatch(i, p) for p in patterns)]
            if not selected:
                raise ScreenshotError(f"No {datatype} recordings match {patterns}.")
            controller.input_selection_changed(selected, data_type=datatype)
        if groups := self.project.get("groups"):
            names = controller.get_all_datatype_items()["eeg"]
            controller.set(
                "custom_groups",
                {
                    group: [n for n in names if any(fnmatch(n, p) for p in patterns)]
                    for group, patterns in groups.items()
                },
            )
            controller.set("group_by", "custom")
            controller.input_selection_changed(list(groups), data_type="custom")

    def _import_functions(self, spec: dict) -> None:
        from mne_nodes.gui.function_widgets import FunctionImporter

        plugin = spec["plugin_name"]
        importer = FunctionImporter(
            code=resolve_path(spec["file"], self.base).read_text(encoding="utf-8"),
            plugin_name=plugin,
            destination_dir=self.workdir,
            on_saved=self.controller.load_plugin_path,
        )
        for function, changes in spec.get("functions", {}).items():
            importer.func_config[function].update(changes)
        if not importer.save():
            raise ScreenshotError(f"Could not import functions from {spec['file']}.")
        importer.deleteLater()

    def _build_nodes(self) -> None:
        viewer = self.window.viewer
        for index, spec in enumerate(self.project.get("further_datasets", [])):
            dataset = viewer.add_dataset(self._copy_dataset(f"bids-{index}", spec))
            self._select_inputs(dataset.ct)
            dataset.input_widget.update_widgets()
        for spec in self.project.get("nodes", []):
            view = {"view": spec["view"]} if "view" in spec else {}
            node = viewer.add_function_node(spec["function"], **view)
            for name, value in spec.get("parameters", {}).items():
                node.parameter_guis[name].value = self.value(value)
            if "position" in spec:
                node.setPos(*spec["position"])
        for connection in self.project.get("connections", []):
            source, _, destination = (p.strip() for p in connection.partition("->"))
            self.port("output", source).connect_to(self.port("input", destination))
        if self.project.get("auto_layout", True):
            viewer.auto_layout_nodes()

    def close(self) -> None:
        """Close all windows created by the scenario."""
        for plots in self.plots:
            plots.close()
        for popup in reversed(self.popups):
            if isValid(popup):
                popup.close()
        for value in self.aliases.values():
            if isinstance(value, QWidget) and value.isWindow():
                value.close()
                value.deleteLater()
        if self.window is not None:
            for process in self.window.console_dock.processes:
                try:
                    process.kill()
                    process.waitForFinished(5000)
                except RuntimeError:
                    pass
            self.window.close()
            self.window.deleteLater()
        QTest.qWait(50)

    # ------------------------------------------------------------------
    # Target resolution
    # ------------------------------------------------------------------
    def node(self, name: str):
        """Return a function node by name or an input node.

        ``input`` is that of the first dataset, ``input-1`` that of the next one.
        """
        viewer = self.window.viewer
        if name == "input":
            return viewer.input_node
        if name.startswith("input-"):
            return viewer.input_nodes[int(name.removeprefix("input-"))]
        if name not in viewer.function_nodes:
            raise ScreenshotError(f"No node '{name}' in the project.")
        return viewer.function_nodes[name]

    def port(self, direction: str, reference: str):
        """Return the ``input``/``output`` port referenced by ``node.port``."""
        node_name, _, port_name = reference.partition(".")
        port = getattr(self.node(node_name), direction)(port_name=port_name)
        if port is None:
            raise ScreenshotError(f"No {direction} port '{reference}'.")
        return port

    def roots(self) -> dict[str, Any]:
        """Return the named objects that target paths may start with."""
        return {
            "app": QApplication.instance(),
            "window": self.window,
            "controller": self.controller,
            "viewer": self.window.viewer,
            "popup": QApplication.activePopupWidget(),
            "workdir": self.workdir,
            **self.aliases,
        }

    def resolve(self, path: str) -> Any:
        """Resolve a target path such as ``window.console_dock``.

        Paths may start with ``node:<name>``, ``input:<node>.<port>`` or
        ``output:<node>.<port>`` to address node-graph items. Each further
        dot-separated segment is looked up as mapping key, attribute, list
        index, Qt object name or the text or title of a child widget, such as
        a button or a menu. A segment ending with ``()`` calls the resolved
        method without arguments.
        """
        kind, separator, rest = path.partition(":")
        if separator and kind in ("node", "input", "output"):
            parts = rest.split(".")
            if kind == "node":
                obj, segments = self.node(parts[0]), parts[1:]
            else:
                obj = self.port(kind, ".".join(parts[:2]))
                segments = parts[2:]
        else:
            head, *segments = path.split(".")
            roots = self.roots()
            if head in roots:
                obj = roots[head]
            else:
                from mne_nodes.gui.widget_registry import get_widget

                obj = get_widget(head)
                if obj is None:
                    raise ScreenshotError(f"Unknown target root '{head}' in '{path}'.")
        for segment in segments:
            obj = self._child(obj, segment, path)
        return obj

    @staticmethod
    def _child(obj: Any, segment: str, path: str) -> Any:
        call = segment.endswith("()")
        name = segment.removesuffix("()")
        if isinstance(obj, Mapping) and name in obj:
            value = obj[name]
        elif hasattr(obj, name):
            value = getattr(obj, name)
        elif isinstance(obj, list | tuple) and name.lstrip("-").isdigit():
            value = obj[int(name)]
        elif isinstance(obj, QObject) and obj.findChild(QObject, name) is not None:
            value = obj.findChild(QObject, name)
        else:
            value = next(
                (
                    child
                    for child in (
                        obj.findChildren(QWidget) if isinstance(obj, QWidget) else []
                    )
                    if any(
                        callable(label := getattr(child, attribute, None))
                        and label().replace("&", "") == name
                        for attribute in ("text", "title")
                    )
                ),
                None,
            )
            if value is None:
                raise ScreenshotError(f"Cannot resolve '{name}' in '{path}'.")
        return value() if call else value

    def value(self, value: Any) -> Any:
        """Resolve ``@target`` references and ``path:``/``resource:`` paths."""
        if isinstance(value, str):
            if value.startswith("@@"):
                return value[1:]
            if value.startswith("@"):
                return self.resolve(value[1:])
            if value.startswith("path:"):
                return resolve_path(value.removeprefix("path:"), self.base)
            if value.startswith("resource:"):
                return resolve_path(value, self.base)
            return value
        if isinstance(value, list):
            return [self.value(item) for item in value]
        if isinstance(value, dict):
            return {key: self.value(item) for key, item in value.items()}
        return value

    def event_position(self, obj: Any, item: str | None = None):
        """Return the widget receiving mouse events and the local position."""
        if isinstance(obj, QGraphicsItem):
            view = obj.scene().views()[0]
            position = view.mapFromScene(obj.sceneBoundingRect().center())
            return view.viewport(), position
        if not isinstance(obj, QWidget):
            raise ScreenshotError(f"{obj!r} is neither a widget nor a graph item.")
        if item is not None:
            if not isinstance(obj, QAbstractItemView):
                raise ScreenshotError("'item' requires an item view target.")
            rect = obj.visualRect(find_item(obj, item))
            return obj.viewport(), rect.center()
        if isinstance(obj, QAbstractScrollArea):
            return obj.viewport(), obj.viewport().rect().center()
        return obj, obj.rect().center()

    def global_rect(self, obj: Any, item: str | None = None) -> QRectF:
        """Return the screen rectangle of a widget, layout, view or graph item."""
        if isinstance(obj, QGraphicsItem):
            view = obj.scene().views()[0]
            rect = view.mapFromScene(obj.sceneBoundingRect()).boundingRect()
            widget = view.viewport()
        elif isinstance(obj, QWidget) and item is not None:
            if not isinstance(obj, QAbstractItemView):
                raise ScreenshotError("'item' requires an item view target.")
            rect = item_rect(obj, item).toRect()
            widget = obj.viewport()
        elif isinstance(obj, QWidget):
            rect, widget = obj.rect(), obj
        elif isinstance(obj, QLayout) and obj.parentWidget() is not None:
            rect, widget = obj.geometry(), obj.parentWidget()
        else:
            raise ScreenshotError(f"Cannot highlight {obj!r}.")
        proxy = widget.window().graphicsProxyWidget()
        if proxy is not None:
            # A widget embedded in a node follows the position and zoom of the node.
            view = proxy.scene().views()[0]
            rect.moveTo(widget.mapTo(widget.window(), rect.topLeft()))
            rect = view.mapFromScene(proxy.mapRectToScene(QRectF(rect))).boundingRect()
            widget = view.viewport()
        return QRectF(QPointF(widget.mapToGlobal(rect.topLeft())), QSizeF(rect.size()))

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------
    def run_step(self, step: dict) -> None:
        """Perform a single configured step."""
        actions = [action for action in ACTIONS if action in step]
        if len(actions) != 1:
            raise ScreenshotError(
                f"Each step needs exactly one action of {sorted(ACTIONS)}: {step}"
            )
        action = actions[0]
        unknown = set(step) - ACTIONS[action] - {action}
        if unknown:
            raise ScreenshotError(f"Unknown options {sorted(unknown)} for '{action}'.")
        getattr(self, f"_{action}")(step[action], step)
        QTest.qWait(20)

    def _call(self, target: str, step: dict) -> None:
        result = self.resolve(target)(
            *self.value(step.get("args", [])), **self.value(step.get("kwargs", {}))
        )
        if "store" in step:
            self.aliases[step["store"]] = result

    def _create(self, class_path: str, step: dict) -> None:
        module, _, name = class_path.rpartition(".")
        cls = getattr(importlib.import_module(module), name)
        if "store" not in step:
            raise ScreenshotError(f"'create' of {class_path} requires 'store'.")
        self.aliases[step["store"]] = cls(
            *self.value(step.get("args", [])), **self.value(step.get("kwargs", {}))
        )

    def _set(self, target: str, step: dict) -> None:
        owner_path, _, name = target.rpartition(".")
        owner = self.resolve(owner_path)
        value = self.value(step["value"])
        setter = getattr(owner, f"set{name[:1].upper()}{name[1:]}", None)
        if isinstance(owner, dict):
            owner[name] = value
        elif callable(getattr(owner, name, None)) and callable(setter):
            setter(value)
        else:
            setattr(owner, name, value)

    def _click(self, target: str, step: dict) -> None:
        widget, position = self.event_position(self.resolve(target), step.get("item"))
        button = BUTTONS[step.get("button", "left")]
        self._show_click(widget, position)
        mouseMove(widget=widget, pos=position)
        if step.get("double", False):
            QTest.mouseDClick(widget, button, pos=position)
        else:
            mousePress(widget=widget, pos=position, button=button)
            mouseRelease(widget=widget, pos=position, button=button)

    def _hover(self, target: str, step: dict) -> None:
        widget, position = self.event_position(self.resolve(target), step.get("item"))
        self._move_cursor(widget, position)
        mouseMove(widget=widget, pos=position)

    def _drag(self, target: str, step: dict) -> None:
        widget, start = self.event_position(self.resolve(target))
        if "to" in step:
            end_widget, end = self.event_position(self.resolve(step["to"]))
            end = widget.mapFromGlobal(end_widget.mapToGlobal(end))
        elif "by" in step:
            end = start + QPoint(*step["by"])
        else:
            raise ScreenshotError("'drag' requires 'to' or 'by'.")
        end += QPoint(*step.get("offset", [0, 0]))
        button = BUTTONS[step.get("button", "left")]
        self._move_cursor(widget, start)
        mouseMove(widget=widget, pos=start)
        self.pressed = True
        mousePress(widget=widget, pos=start, button=button)
        moves = max(1, step.get("moves", 10))
        for index in range(1, moves + 1):
            position = start + (end - start) * (index / moves)
            mouseMove(widget=widget, pos=position, button=button)
            self.cursor = widget.mapToGlobal(position)
            self._add_frame(FRAME)
        if step.get("release", True):
            mouseRelease(widget=widget, pos=end, button=button)
            self.pressed = False

    def _select(self, target: str, step: dict) -> None:
        obj = self.resolve(target)
        item = step.get("item")
        if isinstance(obj, QGraphicsItem):
            obj.setSelected(True)
        elif isinstance(obj, QAbstractItemView):
            index = find_item(obj, item)
            obj.setCurrentIndex(index)
            obj.scrollTo(index)
        elif isinstance(obj, QComboBox):
            if obj.findText(item) < 0:
                raise ScreenshotError(f"No combo-box entry '{item}' in '{target}'.")
            obj.setCurrentText(item)
        elif isinstance(obj, QTabWidget):
            texts = [obj.tabText(i).replace("&", "") for i in range(obj.count())]
            if item not in texts:
                raise ScreenshotError(f"No tab '{item}' in '{target}'.")
            obj.setCurrentIndex(texts.index(item))
        else:
            raise ScreenshotError(f"Cannot select in {type(obj).__name__}.")

    def _node_picker(self, target: str, step: dict) -> None:
        """Open the node picker on the canvas, in which ``search`` is typed."""
        viewer = self.resolve(target)
        widget, position = self.event_position(viewer)
        position += QPoint(*step.get("offset", [0, 0]))
        self._show_click(widget, position)
        picker = viewer.open_node_picker(widget.mapToGlobal(position))
        picker.search.setText(step.get("search", ""))
        self.popups.append(picker)

    def _menu(self, target: str, step: dict) -> None:
        """Open a menu-bar menu, or the context menu of a widget or graph item.

        For ports, this is the node picker, in which ``search`` is typed.
        """
        from mne_nodes.gui.node.node_picker import NodePicker

        obj = self.resolve(target)
        if isinstance(obj, QMenu):
            menu, bar = obj, self.window.menuBar()
            bar.setActiveAction(menu.menuAction())
            if not menu.isVisible():
                corner = bar.actionGeometry(menu.menuAction()).bottomLeft()
                menu.popup(bar.mapToGlobal(corner))
        else:
            widget, position = self.event_position(obj)
            position += QPoint(*step.get("offset", [0, 0]))
            event = QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, position, widget.mapToGlobal(position)
            )
            # Context menus block in exec(), so the application creates menus
            # that only pop up while the event is handled.
            modules = [
                module
                for name, module in list(sys.modules.items())
                if name.startswith("mne_nodes") and getattr(module, "QMenu", 0) is QMenu
            ]
            for module in modules:
                module.QMenu = PopupMenu
            try:
                QApplication.sendEvent(widget, event)
            finally:
                for module in modules:
                    module.QMenu = QMenu
            menu = QApplication.activePopupWidget()
            if isinstance(menu, NodePicker):
                self.popups.append(menu)
                menu.search.setText(step.get("search", ""))
                return
            if not isinstance(menu, QMenu):
                raise ScreenshotError(f"'{target}' did not open a context menu.")
        self.popups.append(menu)
        # Highlight the item, opening a submenu for every part of "Menu > Item".
        for text in filter(None, step.get("item", "").split(" > ")):
            actions = {a.text().replace("&", ""): a for a in menu.actions()}
            if text not in actions:
                raise ScreenshotError(f"No menu item '{text}', use {sorted(actions)}.")
            action = actions[text]
            menu.setActiveAction(action)
            submenu = action.menu()
            if submenu is not None:
                if not submenu.isVisible():
                    corner = menu.actionGeometry(action).topRight()
                    submenu.popup(menu.mapToGlobal(corner))
                menu = submenu
                self.popups.append(menu)
                # The submenu wrapper is only valid while its action is referenced.
                self.menu_actions.append(action)

    def _type(self, target: str, step: dict) -> None:
        widget = self.resolve(target)
        widget.setFocus()
        for character in step["text"]:
            QTest.keyClicks(widget, character)
            self._add_frame(TYPE_FRAME)

    def _key(self, sequence: str, step: dict) -> None:
        combination = QKeySequence(sequence)[0]
        widget = (
            self.resolve(step["target"])
            if "target" in step
            else QApplication.focusWidget() or self.window
        )
        QTest.keyClick(widget, combination.key(), combination.keyboardModifiers())
        # The mouse is not used here and would cover what the key changed.
        self.cursor = None

    def _resize(self, target: str, step: dict) -> None:
        widget = self.resolve(target)
        if "size" in step:
            widget.setFixedSize(*step["size"])
        if "width" in step:
            widget.setFixedWidth(step["width"])
        if "height" in step:
            widget.setFixedHeight(step["height"])

    def _wait(self, duration: int | str, step: dict) -> None:
        """Wait for milliseconds, or until a target path resolves to true."""
        if isinstance(duration, str):
            timeout = step.get("timeout", 30)
            message = f"'{duration}' was not true after {timeout} s."
            wait_until(lambda: bool(self.resolve(duration)), timeout, message)
        else:
            QTest.qWait(duration)

    def _hold(self, duration: int, step: dict) -> None:
        """Show the current state of an animation for milliseconds."""
        if not self.shot.get("animation"):
            raise ScreenshotError("'hold' requires 'animation = true'.")
        self.caption = step.get("caption", self.caption)
        # Let layouts and background checks settle.
        QTest.qWait(300)
        self._add_frame(duration, start=True)

    def _run(self, nodes: list[str], step: dict) -> None:
        self.controller.ensure_deriv_root(interactive=False)
        self.controller.ensure_subjects_dir(interactive=False)
        self.controller.flush()
        if self.frames:
            button = self.node(nodes[0]).start_button
            self._show_click(button, button.rect().center())
        dock = self.window.console_dock
        previous = list(dock.processes)
        if self.frames and nodes == ["input"]:
            # Like a click on Run, which leaves out what is up to date
            self.window.viewer.run_pipeline()
        else:
            self.window.viewer.start_nodes([self.node(name) for name in nodes])
        # An idle console is reused, so the number of processes can stay the same.
        started = [process for process in dock.processes if process not in previous]
        if not started:
            raise ScreenshotError(f"Starting {nodes} did not start a process.")
        process = started[0]
        console = process.console
        result = []
        process.allFinished.connect(lambda code, status: result.append(code))
        timeout = step.get("timeout", 120)

        def finished() -> bool:
            # An animation shows the progress of the run, but faster.
            self._add_frame(3 * FRAME, changed=True)
            return bool(result)

        if self.frames:
            dock.hide()
        wait_until(finished, timeout, f"{nodes} ran over {timeout} s.")
        if result[0] != 0:
            raise ScreenshotError(f"Pipeline failed:\n{console.toPlainText()}")
        wait_until(
            lambda: "Pipeline finished." in console.toPlainText(),
            10,
            "The console did not show the finished pipeline.",
        )

    def _recipe(self, name: str, step: dict) -> None:
        if name not in RECIPES:
            raise ScreenshotError(f"Unknown recipe '{name}', use {sorted(RECIPES)}.")
        RECIPES[name](self, **self.value(step.get("kwargs", {})))

    # ------------------------------------------------------------------
    # Animation
    # ------------------------------------------------------------------
    def _add_frame(
        self, duration: int, start: bool = False, changed: bool = False
    ) -> None:
        """Record the current state, if the animation started already.

        With ``changed``, it is only recorded if it differs from the last frame.
        """
        if not self.frames and not start:
            return
        widget = self.resolve(self.shot.get("capture", "window"))
        QTest.qWait(1)
        image = grab(widget)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Dialogs and menus are separate windows; draw them where they appear.
        for window in QApplication.topLevelWidgets():
            if window is widget.window() or not window.isVisible():
                continue
            if window in self.plots or window.windowType() in (
                Qt.WindowType.Dialog,
                Qt.WindowType.Popup,
            ):
                position = widget.mapFromGlobal(window.mapToGlobal(QPoint(0, 0)))
                painter.drawImage(position, grab(window))
                painter.setPen(QPen(QColor("#808080"), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(QRectF(QPointF(position), QSizeF(window.size())))
        if self.cursor is not None:
            position = QPointF(widget.mapFromGlobal(self.cursor))
            draw_cursor(painter, position, self.pressed)
        painter.end()
        image = add_caption(image, self.caption, self.theme)
        if self.frames and self.frames[-1][0] == image:
            if changed:
                return
            duration += self.frames.pop()[1]
        self.frames.append((image, duration))

    @staticmethod
    def _global_point(widget: QWidget, position: QPoint) -> QPoint:
        """Return the point on the screen, also for widgets embedded in a node."""
        proxy = widget.window().graphicsProxyWidget()
        if proxy is None:
            return widget.mapToGlobal(position)
        view = proxy.scene().views()[0]
        local = QPointF(widget.mapTo(widget.window(), position))
        return view.viewport().mapToGlobal(view.mapFromScene(proxy.mapToScene(local)))

    def _move_cursor(self, widget: QWidget, position: QPoint) -> None:
        """Move the drawn cursor smoothly to a position in a widget."""
        end = self._global_point(widget, position)
        if self.frames and self.cursor is not None:
            start = self.cursor
            for index in range(1, 11):
                # Slow at the start and the end
                part = index / 10
                self.cursor = start + (end - start) * (part * part * (3 - 2 * part))
                self._add_frame(FRAME)
        self.cursor = end

    def _show_click(self, widget: QWidget, position: QPoint) -> None:
        self._move_cursor(widget, position)
        self.pressed = True
        self._add_frame(3 * FRAME)
        self.pressed = False

    # ------------------------------------------------------------------
    # Capture
    # ------------------------------------------------------------------
    def capture(self) -> QImage:
        """Grab the capture target at logical size and draw highlights."""
        widget = self.resolve(self.shot.get("capture", "window"))
        if not isinstance(widget, QWidget):
            raise ScreenshotError(f"Capture target {widget!r} is not a widget.")
        if "size" in self.shot:
            if not widget.isWindow():
                raise ScreenshotError(
                    "'size' only applies to windows; use 'window_size' or a "
                    "'resize' step for child widgets."
                )
            widget.setFixedSize(*self.shot["size"])
        if not widget.isVisible():
            widget.show()
        QTest.qWaitForWindowExposed(widget.window())
        wait_until(lambda: widget.width() > 0, 10, "Capture target has no size.")
        QTest.qWait(200)
        size = [widget.width(), widget.height()]
        if "size" in self.shot and size != self.shot["size"]:
            raise ScreenshotError(f"Capture has size {size}, not {self.shot['size']}.")
        widget.repaint()
        image = grab(widget)
        # Errors while a painter is active would crash Qt instead of being reported.
        highlights = [
            (self.highlight_rect(spec, widget), spec)
            for spec in self.shot.get("highlights", [])
        ]
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Menus are separate windows; draw the open ones where they appear.
        for popup in self.popups:
            if not popup.isVisible():
                painter.end()
                raise ScreenshotError("A menu closed before the capture.")
            painter.drawImage(widget.mapFromGlobal(popup.pos()), grab(popup))
        for rect, spec in highlights:
            draw_highlight(painter, rect, spec)
        painter.end()
        return image

    def highlight_rect(self, spec: dict, widget: QWidget) -> QRectF:
        """Return the highlight rectangle in capture coordinates."""
        unknown = set(spec) - HIGHLIGHT_KEYS
        if unknown:
            raise ScreenshotError(f"Unknown highlight options {sorted(unknown)}.")
        if "rect" in spec:
            return QRectF(*spec["rect"])
        if "target" not in spec:
            raise ScreenshotError("A highlight needs 'target' or 'rect'.")
        rect = self.global_rect(self.resolve(spec["target"]), spec.get("item"))
        top_left = widget.mapFromGlobal(rect.topLeft().toPoint())
        return QRectF(QPointF(top_left), rect.size())


def grab(widget: QWidget) -> QImage:
    """Return the rendered widget scaled to its logical size."""
    image = widget.grab().toImage()
    if image.isNull():
        raise ScreenshotError("Qt returned an empty capture.")
    image = image.scaled(
        widget.size(),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    image.setDevicePixelRatio(1)
    return image


def draw_cursor(painter: QPainter, tip: QPointF, pressed: bool) -> None:
    """Draw a mouse cursor, with a ring around its tip while a button is pressed."""
    if pressed:
        painter.setPen(QPen(QColor("#e53935"), 3))
        painter.setBrush(QColor(229, 57, 53, 60))
        painter.drawEllipse(tip, 13, 13)
    outline = [(0, 0), (0, 20), (5, 16), (8, 23), (12, 21), (9, 14), (15, 14)]
    painter.setPen(QPen(QColor("white"), 1.5))
    painter.setBrush(QColor("black"))
    painter.drawPolygon(QPolygonF([tip + QPointF(x, y) for x, y in outline]))


def add_caption(image: QImage, text: str, theme: str) -> QImage:
    """Return the image with a line of text below it."""
    dark = theme == "dark"
    result = QImage(
        image.width(), image.height() + CAPTION_HEIGHT, QImage.Format.Format_RGB888
    )
    result.fill(QColor("#111318" if dark else "#ffffff"))
    painter = QPainter(result)
    painter.drawImage(0, 0, image)
    font = QApplication.font()
    font.setBold(True)
    font.setPixelSize(20)
    painter.setFont(font)
    painter.setPen(QColor("#ffffff" if dark else "#1b1e23"))
    box = QRectF(0, image.height(), image.width(), CAPTION_HEIGHT)
    if QFontMetricsF(font).horizontalAdvance(text) > box.width():
        painter.end()
        raise ScreenshotError(f"The caption is too long: '{text}'")
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return result


def save_animation(frames: list[tuple[QImage, int]], path: Path) -> None:
    """Save images with their duration in ms as an endlessly repeated GIF."""
    images = []
    for image, _ in frames:
        data = bytes(image.constBits())
        size = image.width(), image.height()
        images.append(
            Image.frombytes("RGB", size, data, "raw", "RGB", image.bytesPerLine())
        )
    # One palette with the most frequent colors for all frames, so that the plain
    # surfaces of the application keep their exact color and don't flicker.
    colors: Counter = Counter()
    for image in images[:: max(1, len(images) // 20)] + images[-1:]:
        colors.update(
            {rgb: n for n, rgb in image.getcolors(image.width * image.height)}
        )
    frequent = [rgb for rgb, _ in colors.most_common(255)]
    if len(colors) > 255:
        # Plots have many colors that are all rare, so a part is chosen for these.
        frequent = frequent[:160]
        rare = [rgb for rgb in colors if rgb not in set(frequent)]
        pixels = Image.new("RGB", (len(rare), 1))
        pixels.putdata(rare)
        reduced = pixels.quantize(95, method=Image.Quantize.MEDIANCUT)
        values = reduced.getpalette()[: 95 * 3]
        frequent += zip(values[::3], values[1::3], values[2::3], strict=True)
    palette = Image.new("P", (1, 1))
    palette.putpalette([value for rgb in frequent for value in rgb])
    images = [i.quantize(palette=palette, dither=Image.Dither.NONE) for i in images]
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=[duration for _, duration in frames],
        loop=0,
        optimize=False,
    )


def draw_highlight(painter: QPainter, rect: QRectF, spec: dict) -> None:
    """Draw a rounded highlight rectangle with an optional text label."""
    bounds = QRectF(painter.device().rect())
    color = QColor(spec.get("color", "#e53935"))
    padding = spec.get("padding", 6)
    rect = rect.adjusted(-padding, -padding, padding, padding)
    if "fill" in spec:
        painter.fillRect(rect, QColor(spec["fill"]))
    painter.setPen(QPen(color, spec.get("width", 3)))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(rect, 6, 6)
    text = spec.get("text")
    if not text:
        return
    font = QApplication.font()
    font.setBold(True)
    font.setPointSizeF(font.pointSizeF() + 1)
    painter.setFont(font)
    margin, gap = 8.0, 6.0
    flags = Qt.TextFlag.TextWordWrap
    max_width = min(420.0, bounds.width() - 2 * margin)
    text_rect = QFontMetricsF(font).boundingRect(
        QRectF(0, 0, max_width, bounds.height()), flags, text
    )
    box = QRectF(0, 0, text_rect.width() + 2 * margin, text_rect.height() + margin)
    position = spec.get("position", "bottom")
    above = rect.top() - gap - box.height()
    below = rect.bottom() + gap
    left = rect.left() - gap - box.width()
    right = rect.right() + gap
    # Flip to the opposite side if the label does not fit into the image.
    if position == "bottom":
        fits = below + box.height() <= bounds.bottom()
        box.moveTo(rect.left(), below if fits else above)
    elif position == "top":
        box.moveTo(rect.left(), above if above >= bounds.top() else below)
    elif position == "right":
        fits = right + box.width() <= bounds.right()
        box.moveTo(right if fits else left, rect.top())
    elif position == "left":
        box.moveTo(left if left >= bounds.left() else right, rect.top())
    elif position == "inside":
        box.moveTo(rect.left() + gap, rect.top() + gap)
    else:
        raise ScreenshotError(f"Unknown highlight position '{position}'.")
    box.moveLeft(min(max(box.left(), bounds.left()), bounds.right() - box.width()))
    box.moveTop(min(max(box.top(), bounds.top()), bounds.bottom() - box.height()))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(box, 5, 5)
    painter.setPen(QColor(spec.get("text_color", "#ffffff")))
    text_box = box.adjusted(margin, margin / 2, -margin, -margin / 2)
    painter.drawText(text_box, flags, text)


@recipe
def synthetic_coregistration(scenario: Scenario, widget) -> None:
    """Populate a CoregWidget with two synthetic recordings and a transform."""
    import mne
    from mne_bids import BIDSPath

    from mne_nodes.backend.coregistration import CoregGroup, CoregRecording

    info = mne.create_info(["EEG001"], 100, "eeg")
    info.set_montage(
        mne.channels.make_dig_montage(
            ch_pos={"EEG001": [0.0, 0.0, 0.09]},
            nasion=[0.0, 0.1, 0.0],
            lpa=[-0.08, 0.0, 0.0],
            rpa=[0.08, 0.0, 0.0],
            coord_frame="head",
        )
    )
    recordings = [
        CoregRecording(
            BIDSPath(
                root=scenario.workdir / "bids",
                subject="01",
                session="01",
                task="demo",
                run=run,
                datatype="eeg",
                suffix="eeg",
                extension=".fif",
                check=False,
            ),
            info.copy(),
        )
        for run in ("01", "02")
    ]
    trans = scenario.workdir / "demo_trans.fif"
    mne.write_trans(trans, mne.transforms.Transform("head", "mri"))
    recordings[0].existing_trans = trans
    widget.mri_subject.addItems(["", "sub-01"])
    recordings[1].existing_trans = trans
    widget._discovered([CoregGroup(recordings)])


@recipe
def data_console(scenario: Scenario, output, code: list[str]) -> None:
    """Open an output in the Python console and run code there."""
    scenario.controller.ensure_deriv_root(interactive=False)
    scenario.controller.ensure_subjects_dir(interactive=False)
    scenario.window.viewer.open_data_console(output)
    data_console = scenario.window.viewer.data_console
    console = data_console.console
    wait_until(data_console.waiting_variables, 120, "The code was not inserted.")
    console.execute()
    for line in code:
        wait_until(lambda: not console._executing, 60, "The console is busy.")
        console.execute(line)
    wait_until(lambda: not console._executing, 60, "The console is busy.")
    # Let the worker listing the saved outputs finish, which qWait would block.
    loop = QEventLoop()
    QTimer.singleShot(1000, loop.quit)
    loop.exec()


@recipe
def run_plots(scenario: Scenario, size: list[int], offset: list[int]) -> None:
    """Show the plots of the last run in the plot manager, above the window.

    Those of the run belong to its own process, so its code is executed again here.
    """
    import re

    import matplotlib.pyplot as plt

    from mne_nodes.backend.code_generation import CodeGenerator
    from mne_nodes.backend.pipeline_script import Pipeline
    from mne_nodes.backend.pipeline_utils import init_plotting
    from mne_nodes.backend.plot_collection import start_collection
    from mne_nodes.gui.plot_manager import PlotManager

    viewer = scenario.window.viewer
    sequence = viewer._planned_sequence(viewer.input_node)
    code = CodeGenerator(scenario.controller, sequence).code
    # The controller of the scenario replaces the one loaded from the pipeline file.
    code = re.sub(r"(?m)^pipeline = Pipeline\(.*\)$", "pass", code)
    plt.switch_backend("qtagg")
    init_plotting()
    start_collection()
    manager = PlotManager.instance()
    scenario.plots.append(manager)
    # The default font of the system differs between computers.
    manager.setFont(app_font(11))
    manager.open_window()
    manager.resize(*size)
    manager.move(scenario.window.mapToGlobal(QPoint(*offset)))
    scenario.controller.wait_for_plots = lambda: None
    exec(  # noqa: S102
        compile(code, "<run_plots>", "exec"),
        {"__name__": "run_plots", "pipeline": Pipeline(scenario.controller)},
    )
    # It would cover the plots.
    scenario.cursor = None
    if not manager.plots:
        raise ScreenshotError("The run did not show any plots.")
    QTest.qWait(500)


def load_config(path: Path) -> dict:
    """Load and minimally validate a screenshot configuration file."""
    with path.open("rb") as file:
        config = tomllib.load(file)
    if "project" not in config or "dataset" not in config["project"]:
        raise ScreenshotError(f"{path} needs a [project] table with 'dataset'.")
    names = [shot.get("name") for shot in config.get("screenshots", [])]
    if None in names or len(set(names)) != len(names):
        raise ScreenshotError("Every [[screenshots]] entry needs a unique 'name'.")
    for shot in config.get("screenshots", []):
        unknown = set(shot) - SCREENSHOT_KEYS
        if unknown:
            raise ScreenshotError(f"Unknown keys {sorted(unknown)} in {shot['name']}.")
    unknown = set(config["project"].get("themes", ["light"])) - set(THEMES)
    if unknown:
        raise ScreenshotError(f"Unknown themes {sorted(unknown)}, use {list(THEMES)}.")
    return config


def screenshot_path(output: Path, shot: dict, theme: str) -> Path:
    """Return the file of a screenshot, e.g. ``groups-dark.png`` in dark mode."""
    suffix = "" if theme == "light" else f"-{theme}"
    extension = "gif" if shot.get("animation") else "png"
    return output / f"{shot['name']}{suffix}.{extension}"


def _script_folder(controller: Controller) -> Path:
    folder = Path(controller.config_path).parent / "scripts"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def take_screenshot(
    config: dict, shot: dict, base: Path, output: Path, theme: str = "light"
) -> Path:
    """Perform one screenshot in a fresh project and save it as PNG or GIF."""
    workdir = TemporaryDirectory(prefix="mne-nodes-docs-", ignore_cleanup_errors=True)
    with workdir as tmp:
        scenario = Scenario(config["project"], shot, base, Path(tmp), theme)
        try:
            scenario.setup()
            for step in shot.get("steps", []):
                scenario.run_step(step)
            image = None if shot.get("animation") else scenario.capture()
        finally:
            scenario.close()
    path = screenshot_path(output, shot, theme)
    path.parent.mkdir(parents=True, exist_ok=True)
    if image is None:
        if not scenario.frames:
            raise ScreenshotError("An animation needs at least one 'hold' step.")
        save_animation(scenario.frames, path)
    elif not image.save(str(path), "PNG") or QImage(str(path)).isNull():
        raise ScreenshotError(f"Could not save screenshot: {path}")
    return path


def main(argv: list[str] | None = None) -> int:
    """Generate the configured documentation screenshots."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="Screenshots to take (default: all)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(os.environ.get("MNENODES_SCREENSHOT_DIR", DEFAULT_OUTPUT)),
    )
    parser.add_argument("--theme", choices=THEMES, help="Only this theme")
    parser.add_argument("--list", action="store_true", help="List screenshot names")
    args = parser.parse_args(argv)
    config_path = args.config.resolve()
    config = load_config(config_path)
    shots = config.get("screenshots", [])
    if args.list:
        print("\n".join(shot["name"] for shot in shots))
        return 0
    missing = set(args.names) - {shot["name"] for shot in shots}
    if missing:
        parser.error(f"Unknown screenshots: {', '.join(sorted(missing))}")
    selected = [s for s in shots if not args.names or s["name"] in args.names]

    os.environ["MNENODES_DEBUG"] = "false"
    mne_nodes.gui_mode = False
    # Only the configured plugins are shown and generated scripts stay temporary.
    controller_module.get_plugin_entry_points = list
    Controller.run_script_folder = property(_script_folder)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("mne-nodes")
    failures = 0
    themes = [args.theme] if args.theme else config["project"].get("themes", ["light"])
    for theme in themes:
        for shot in selected:
            try:
                path = take_screenshot(
                    config, shot, config_path.parent, args.output, theme
                )
            except Exception:  # noqa: BLE001
                # Report every failing scenario instead of stopping at the first.
                failures += 1
                print(f"FAILED {shot['name']} ({theme}):", file=sys.stderr)
                traceback.print_exc()
            else:
                print(f"Saved {path}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
