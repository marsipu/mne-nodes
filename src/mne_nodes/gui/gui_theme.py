"""Application theme: design tokens, palette and stylesheet.

All colors of the application come from the tokens of one theme. Qt widgets
get them through a palette and a stylesheet generated from the tokens. Painted
items like nodes, ports and pipes read them with :func:`theme_color`. The
Fusion style is the base on every platform, so the application looks the same
on Windows, macOS and Linux. For the same reason, its fonts are shipped with
mne-nodes (see :func:`app_font` and :func:`code_font`).

The stylesheet is set on the windows of mne-nodes with :func:`theme_window`, not
on the application, where it would also restyle windows of other packages, e.g.
the coregistration of MNE-Python. These windows only follow the light or dark
palette and keep the font of the system.

Users can override single tokens of the active theme with the ``theme_colors``
setting, e.g. ``{"accent": "#8a63d2"}``.
"""

import tempfile
from functools import cache
from importlib.resources import files
from pathlib import Path
from string import Template

import darkdetect
import qtawesome as qta
from qtpy.QtCore import QEvent, QPointF, Qt
from qtpy.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QPolygonF,
)
from qtpy.QtWidgets import QApplication, QProxyStyle, QStyle, QWidget

from mne_nodes import ismac, resources
from mne_nodes.backend.settings import Settings
from mne_nodes.gui import icons
from mne_nodes.logger import logger

THEMES: dict[str, dict[str, str]] = {
    "light": {
        # Application
        "window": "#f3f4f6",
        "surface": "#ffffff",
        "surface_alt": "#eceef2",
        "base": "#ffffff",
        "base_alt": "#f7f8fa",
        "hover": "#e4e7ec",
        "pressed": "#d7dbe2",
        "button": "#ffffff",
        "border": "#d3d7de",
        "border_strong": "#aeb4be",
        "text": "#1f2329",
        "text_muted": "#5d6470",
        "text_disabled": "#a5abb4",
        "accent": "#2f6fde",
        "accent_text": "#ffffff",
        "accent_soft": "#dce7fb",
        "selection": "#cfdefa",
        "link": "#2f6fde",
        "danger": "#cf3a3f",
        "warning": "#d07a1d",
        "success": "#2e9a55",
        "scrollbar": "#c3c8d0",
        # Node canvas
        "canvas": "#e9ebef",
        "canvas_grid": "#e0e3e8",
        "canvas_grid_major": "#d3d7de",
        "node": "#ffffff",
        "node_header": "#f4f5f8",
        "node_border": "#c9ced6",
        "node_text": "#1f2329",
        "port": "#8a909b",
        "pipe": "#8a909b",
    },
    "dark": {
        "window": "#1d1e21",
        "surface": "#25272b",
        "surface_alt": "#2d3035",
        "base": "#191a1d",
        "base_alt": "#1f2024",
        "hover": "#34373d",
        "pressed": "#3d4047",
        "button": "#2d3035",
        "border": "#3a3d44",
        "border_strong": "#50545d",
        "text": "#e2e4e8",
        "text_muted": "#999fa9",
        "text_disabled": "#5f646d",
        "accent": "#4a8ef0",
        "accent_text": "#ffffff",
        "accent_soft": "#243a5c",
        "selection": "#2b4670",
        "link": "#6ea6f5",
        "danger": "#e5534b",
        "warning": "#e0913a",
        "success": "#4fb374",
        "scrollbar": "#454951",
        "canvas": "#16171a",
        "canvas_grid": "#1d1e22",
        "canvas_grid_major": "#26282d",
        "node": "#26282d",
        "node_header": "#2f3238",
        "node_border": "#3c3f47",
        "node_text": "#e2e4e8",
        "port": "#7d838e",
        "pipe": "#7d838e",
    },
    "high_contrast": {
        "window": "#000000",
        "surface": "#0a0a0a",
        "surface_alt": "#1a1a1a",
        "base": "#000000",
        "base_alt": "#121212",
        "hover": "#2a2a2a",
        "pressed": "#3a3a3a",
        "button": "#000000",
        "border": "#b0b0b0",
        "border_strong": "#ffffff",
        "text": "#ffffff",
        "text_muted": "#d0d0d0",
        "text_disabled": "#8a8a8a",
        "accent": "#3ea6ff",
        "accent_text": "#000000",
        "accent_soft": "#0b2a45",
        "selection": "#0e4b80",
        "link": "#7cc4ff",
        "danger": "#ff6b6b",
        "warning": "#ffb347",
        "success": "#5fd38a",
        "scrollbar": "#9a9a9a",
        "canvas": "#000000",
        "canvas_grid": "#141414",
        "canvas_grid_major": "#262626",
        "node": "#0d0d0d",
        "node_header": "#1c1c1c",
        "node_border": "#bdbdbd",
        "node_text": "#ffffff",
        "port": "#c8c8c8",
        "pipe": "#c8c8c8",
    },
}

# Shipped in resources/fonts
FONT_FAMILY = "Source Sans 3"
CODE_FONT_FAMILY = "Source Code Pro"
FONT_LICENSES = {
    FONT_FAMILY: "source_sans_license.md",
    CODE_FONT_FAMILY: "source_code_pro_license.md",
}

_current: dict[str, str] = {}
_current_name = ""
_stylesheet = ""


def _get_auto_theme() -> str:
    detected_theme = darkdetect.theme()
    if detected_theme is None:
        logger.info("System theme detection failed. Using light theme.")
        return "light"
    return detected_theme.lower()


def resolve_theme_name(name: str | None = None) -> str:
    """Return the theme to use for *name*, the setting if None."""
    name = name or Settings().get("app_theme")
    if name == "auto":
        name = _get_auto_theme()
    return name if name in THEMES else "light"


def theme_tokens(name: str | None = None) -> dict[str, str]:
    """Return the tokens of a theme with the user's overrides applied."""
    tokens = dict(THEMES[resolve_theme_name(name)])
    overrides = Settings().get("theme_colors") or {}
    for token, color in overrides.items():
        if token in tokens and QColor.isValidColorName(color):
            tokens[token] = color
        else:
            logger.warning(f"Ignoring invalid theme color {token}: {color}")
    return tokens


def current_theme() -> dict[str, str]:
    """Return the tokens of the active theme."""
    if not _current:
        _current.update(theme_tokens())
    return _current


def current_theme_name() -> str:
    """Return the name of the active theme, e.g. 'dark'."""
    if not _current_name:
        return resolve_theme_name()
    return _current_name


def logo_path(name: str = "logo") -> str:
    """Return the path of the light or dark "logo" or simpler "icon"."""
    theme = "light" if current_theme_name() == "light" else "dark"
    return str(files(resources) / f"mne_nodes_{name}_{theme}.png")


def theme_color(token: str, alpha: float | None = None) -> QColor:
    """Return a theme token as QColor, optionally with an opacity of *alpha*."""
    color = QColor(current_theme()[token])
    if alpha is not None:
        color.setAlphaF(alpha)
    return color


def set_style_property(widget: QWidget, name: str, value) -> None:
    """Set a property the stylesheet selects on, e.g. 'invalid', and restyle."""
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def theme_window(widget: QWidget) -> None:
    """Style a window of mne-nodes and all its child widgets and dialogs.

    Needed for windows without a parent and for widgets embedded in the node
    graph. Others inherit the stylesheet from their parent.
    """
    if widget.property("themedWindow"):
        return
    widget.setProperty("themedWindow", True)
    widget.setStyleSheet(_stylesheet)


def _use_system_font(widget: QWidget, style: QStyle) -> None:
    """Give *widget* the system font if its window is not one of mne-nodes.

    Every widget needs it, since fonts are not inherited past a widget with its
    own stylesheet. Font properties the other package has set are kept.
    """
    root = widget
    while (parent := root.parentWidget()) is not None:
        root = parent
    if root.property("themedWindow"):
        return
    if not root.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
        # This can still be a widget of mne-nodes, which gets its parent later.
        root.installEventFilter(style)
        return
    widgets = [widget]
    if not root.property("systemFont"):
        root.setProperty("systemFont", True)
        widgets = [root, *root.findChildren(QWidget)]
    system_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    for item in widgets:
        # Widgets of other packages may use the name for something else (qtconsole).
        font = QWidget.font(item).resolve(system_font)
        # Only properties set explicitly replace those of the application font.
        font.setFamilies(font.families())
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF())
        else:
            font.setPixelSize(font.pixelSize())
        QWidget.setFont(item, font)


def get_palette(theme: str) -> QPalette:
    """Return a palette for a theme, used by widgets the stylesheet leaves out."""
    tokens = _current if theme == _current_name else theme_tokens(theme)
    color_roles = {
        "window": ["Window"],
        "text": ["WindowText", "Text", "ButtonText", "ToolTipText", "BrightText"],
        "base": ["Base"],
        "base_alt": ["AlternateBase"],
        "surface_alt": ["ToolTipBase"],
        "button": ["Button"],
        "accent": ["Highlight"],
        "accent_text": ["HighlightedText"],
        "text_muted": ["PlaceholderText"],
        "border_strong": ["Light", "Midlight"],
        "border": ["Mid", "Dark"],
        "canvas": ["Shadow"],
        "link": ["Link", "LinkVisited"],
    }
    palette = QPalette()
    for token, roles in color_roles.items():
        for role in roles:
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(tokens[token]))
    disabled = QPalette.ColorGroup.Disabled
    for role in ("WindowText", "Text", "ButtonText", "HighlightedText"):
        palette.setColor(
            disabled, getattr(QPalette.ColorRole, role), QColor(tokens["text_disabled"])
        )
    palette.setColor(disabled, QPalette.ColorRole.Highlight, QColor(tokens["border"]))
    return palette


# Line icons used by the stylesheet as polylines in a 16 x 16 box.
_ICON_LINES = {
    "chevron-down": [[(4, 6), (8, 10), (12, 6)]],
    "chevron-up": [[(4, 10), (8, 6), (12, 10)]],
    "chevron-right": [[(6, 4), (10, 8), (6, 12)]],
    "check": [[(3.5, 8.5), (6.5, 11.5), (12.5, 4.5)]],
    "dash": [[(4, 8), (12, 8)]],
    "close": [[(4.5, 4.5), (11.5, 11.5)], [(11.5, 4.5), (4.5, 11.5)]],
}


@cache
def _icon_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="mne-nodes-theme-"))


def _line_icon(name: str, color: str) -> str:
    """Draw a line icon in *color* and return its path for a stylesheet.

    The icons are drawn instead of loaded from SVG files, because Qt reads SVG
    images only with an optional plugin.
    """
    path = _icon_dir() / f"{name}-{color.strip('#')}.png"
    if not path.exists():
        scale = 3
        image = QImage(16 * scale, 16 * scale, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color), 1.8 * scale)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        for line in _ICON_LINES[name]:
            painter.drawPolyline(
                QPolygonF([QPointF(x * scale, y * scale) for x, y in line])
            )
        painter.end()
        image.save(str(path))
    return path.as_posix()


_STYLESHEET = Template("""
QMainWindow, QDialog { background: $window; }
QWidget { color: $text; }
QLabel, QCheckBox, QRadioButton { background: transparent; }
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled { color: $text_disabled; }
QLabel#mutedLabel, QLabel#paramLabel { color: $text_muted; }
QLabel#errorLabel { color: $danger; }
QLabel#edit_warning { color: $warning; }
QLabel#warningBanner {
    background: $warning_soft; border: 1px solid $warning; border-radius: 5px;
    padding: 3px 6px;
}
QLabel#countBadge {
    background: $danger; color: #ffffff; border-radius: 8px; min-width: 16px;
    min-height: 16px; font-weight: bold; padding: 0px 4px;
}
QFrame#chip {
    background: $surface_alt; border: 1px solid $border; border-radius: 10px;
}
QFrame#chip QToolButton { padding: 0px; }
QLabel#sectionTitle { font-weight: 600; padding: 2px 0px; }
QFrame#rowSeparator { background: $border; max-height: 1px; min-height: 1px; border: none; }
QToolTip {
    background: $surface_alt; color: $text; border: 1px solid $border;
    border-radius: 4px; padding: 4px 6px;
}

/* Menus and bars */
QMenuBar { background: $window; border-bottom: 1px solid $border; padding: 2px 4px; }
QMenuBar::item { background: transparent; padding: 4px 10px; border-radius: 4px; }
QMenuBar::item:selected, QMenuBar::item:pressed { background: $hover; }
QMenu {
    background: $surface; border: 1px solid $border; border-radius: 6px;
    padding: 4px;
}
QMenu::item { padding: 5px 24px 5px 26px; border-radius: 4px; }
QMenu::item:selected { background: $accent_soft; color: $text; }
QMenu::item:disabled { color: $text_disabled; }
QMenu::separator { height: 1px; background: $border; margin: 4px 8px; }
QMenu::indicator { width: 14px; height: 14px; left: 6px; }
QMenu::indicator:checked { image: url($icon_check_text); }
QMenu::right-arrow { image: url($icon_chevron_right); width: 12px; height: 12px; }
QStatusBar { background: $window; border-top: 1px solid $border; color: $text_muted; }
QStatusBar::item { border: none; }
QToolBar { background: $window; border: none; spacing: 2px; padding: 2px; }

/* Buttons */
QPushButton {
    background: $button; border: 1px solid $border; border-radius: 5px;
    padding: 4px 12px; min-height: 18px;
}
QPushButton:hover { background: $hover; border-color: $border_strong; }
QPushButton:pressed { background: $pressed; }
QPushButton:checked { background: $accent_soft; border-color: $accent; }
QPushButton:focus { border-color: $accent; }
QPushButton:disabled {
    background: $surface; color: $text_disabled; border-color: $border;
}
QPushButton:default, QPushButton[primary="true"] {
    background: $accent; color: $accent_text; border-color: $accent;
}
QPushButton:default:hover, QPushButton[primary="true"]:hover { border-color: $text; }
QPushButton[primary="true"]:disabled {
    background: $surface; color: $text_disabled; border-color: $border;
}
QLabel[warning="true"] { color: $warning; }
QPushButton[attention="true"] { border: 2px solid $warning; }
QToolButton {
    background: transparent; border: 1px solid transparent; border-radius: 5px;
    padding: 3px;
}
QToolButton:hover { background: $hover; }
QToolButton:pressed { background: $pressed; }
QToolButton:checked { background: $accent_soft; border-color: $accent; }
QToolButton:disabled { color: $text_disabled; }
QToolButton[popupMode="1"] { padding-right: 14px; }
QToolButton::menu-button { border: none; width: 14px; }
QToolButton::menu-indicator, QToolButton::menu-arrow {
    image: url($icon_chevron_down); width: 10px; height: 10px;
}

QFrame#nodePicker {
    background: $surface; border: 1px solid $border_strong; border-radius: 8px;
}
QToolButton#nodeCard {
    background: $button; border: 1px solid $border; border-radius: 6px; padding: 6px;
}
QToolButton#nodeCard:hover { background: $hover; border-color: $accent; }

/* Inputs */
QLineEdit, QAbstractSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: $base; border: 1px solid $border; border-radius: 5px;
    selection-background-color: $accent; selection-color: $accent_text;
}
QLineEdit, QAbstractSpinBox, QComboBox { padding: 3px 6px; min-height: 18px; }
QLineEdit:hover, QAbstractSpinBox:hover, QComboBox:hover,
QPlainTextEdit:hover, QTextEdit:hover { border-color: $border_strong; }
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus { border-color: $accent; }
QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled,
QPlainTextEdit:disabled, QTextEdit:disabled {
    background: $surface; color: $text_disabled; border-color: $border;
}
QLineEdit[invalid="true"], QAbstractSpinBox[invalid="true"] { border-color: $danger; }
QAbstractSpinBox { padding-right: 18px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
    subcontrol-origin: border; width: 16px; border: none;
    border-left: 1px solid $border; background: transparent;
}
QAbstractSpinBox::up-button {
    subcontrol-position: top right; border-top-right-radius: 5px;
}
QAbstractSpinBox::down-button {
    subcontrol-position: bottom right; border-bottom-right-radius: 5px;
}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {
    background: $hover;
}
QAbstractSpinBox::up-arrow { image: url($icon_chevron_up); width: 9px; height: 9px; }
QAbstractSpinBox::down-arrow {
    image: url($icon_chevron_down); width: 9px; height: 9px;
}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {
    image: url($icon_chevron_up_disabled);
}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {
    image: url($icon_chevron_down_disabled);
}
QComboBox { padding-right: 22px; }
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: center right; width: 20px;
    border: none;
}
QComboBox::down-arrow { image: url($icon_chevron_down); width: 10px; height: 10px; }
QComboBox::down-arrow:disabled { image: url($icon_chevron_down_disabled); }
QComboBox QAbstractItemView {
    background: $surface; border: 1px solid $border; border-radius: 0px;
    selection-background-color: $accent; selection-color: $accent_text;
    padding: 2px; outline: 0;
}
QCheckBox, QRadioButton { spacing: 6px; }
QCheckBox::indicator, QGroupBox::indicator, QAbstractItemView::indicator {
    width: 14px; height: 14px; border: 1px solid $border_strong;
    border-radius: 4px; background: $base;
}
QRadioButton::indicator {
    width: 14px; height: 14px; border: 1px solid $border_strong;
    border-radius: 8px; background: $base;
}
QCheckBox::indicator:hover, QRadioButton::indicator:hover,
QGroupBox::indicator:hover, QAbstractItemView::indicator:hover {
    border-color: $accent;
}
QCheckBox::indicator:checked, QGroupBox::indicator:checked,
QAbstractItemView::indicator:checked {
    background: $accent; border-color: $accent; image: url($icon_check_accent_text);
}
QCheckBox::indicator:indeterminate, QAbstractItemView::indicator:indeterminate {
    background: $accent; border-color: $accent; image: url($icon_dash_accent_text);
}
QRadioButton::indicator:checked {
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 $accent_text, stop:0.35 $accent_text, stop:0.45 $accent,
        stop:1 $accent);
    border-color: $accent;
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled,
QGroupBox::indicator:disabled, QAbstractItemView::indicator:disabled {
    background: $surface; border-color: $border;
}
QSlider::groove:horizontal { height: 4px; background: $border; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal {
    background: $base; border: 2px solid $accent; width: 10px; height: 10px;
    margin: -6px 0px; border-radius: 7px;
}
QSlider::groove:vertical { width: 4px; background: $border; border-radius: 2px; }
QSlider::add-page:vertical { background: $accent; border-radius: 2px; }
QSlider::handle:vertical {
    background: $base; border: 2px solid $accent; width: 10px; height: 10px;
    margin: 0px -6px; border-radius: 7px;
}
QProgressBar {
    background: $base; border: 1px solid $border; border-radius: 5px;
    text-align: center; min-height: 14px;
}
QProgressBar::chunk { background: $accent; border-radius: 4px; }

/* Containers */
QGroupBox {
    border: 1px solid $border; border-radius: 6px; margin-top: 1.4em;
    padding: 6px 6px 4px 6px;
}
QGroupBox::title {
    subcontrol-origin: margin; subcontrol-position: top left; left: 8px;
    padding: 0px 4px; color: $text_muted; font-weight: 600;
}
QTabWidget::pane {
    border: 1px solid $border; border-radius: 6px; top: -1px; background: $surface;
}
QTabBar { qproperty-drawBase: 0; }
QTabBar::tab {
    background: transparent; color: $text_muted; border: none;
    border-bottom: 2px solid transparent; padding: 5px 12px; margin-right: 2px;
}
QTabBar::tab:hover { color: $text; background: $hover; border-top-left-radius: 4px;
    border-top-right-radius: 4px; }
QTabBar::tab:selected { color: $text; border-bottom-color: $accent; }
QTabBar::tab:disabled { color: $text_disabled; }
QTabBar::close-button { image: url($icon_close); subcontrol-position: right; }
QTabBar::close-button:hover { background: $pressed; border-radius: 3px; }
QDockWidget { titlebar-close-icon: url($icon_close); }
QDockWidget::title {
    background: $window; padding: 6px 8px; border-bottom: 1px solid $border;
    text-align: left;
}
QDockWidget::close-button, QDockWidget::float-button {
    border: none; background: transparent; border-radius: 3px; padding: 1px;
}
QDockWidget::close-button:hover, QDockWidget::float-button:hover { background: $hover; }
QSplitter::handle { background: $border; }
QSplitter::handle:horizontal { width: 1px; }
QSplitter::handle:vertical { height: 1px; }
QMainWindow::separator { background: $border; width: 1px; height: 1px; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QGraphicsView { border: none; }

/* Lists, trees and tables */
QAbstractItemView {
    background: $base; alternate-background-color: $base_alt;
    border: 1px solid $border; border-radius: 6px; outline: 0;
    selection-background-color: $selection; selection-color: $text;
}
QAbstractItemView:disabled { color: $text_disabled; }
QAbstractItemView::item { padding: 2px 4px; }
QAbstractItemView::item:hover { background: $hover; }
QAbstractItemView::item:selected { background: $selection; color: $text; }
QAbstractItemView::item:disabled { color: $text_disabled; }
QTableView { gridline-color: $border; }
QTableView QTableCornerButton::section { background: $surface_alt; border: none; }
QTreeView::branch { background: transparent; }
QTreeView::branch:has-children:closed { image: url($icon_chevron_right); }
QTreeView::branch:has-children:open { image: url($icon_chevron_down); }
QHeaderView { background: transparent; border: none; }
QHeaderView::section {
    background: $surface_alt; color: $text_muted; font-weight: 600;
    border: none; border-right: 1px solid $border; border-bottom: 1px solid $border;
    padding: 4px 6px;
}
QHeaderView::section:last { border-right: none; }
QFrame#itemPanel {
    background: $base; border: 1px solid $border; border-radius: 6px;
}
QFrame#itemPanel > QAbstractItemView { border: none; border-radius: 0px; }
QFrame#itemToolBar {
    background: $surface_alt; border: none; border-top: 1px solid $border;
    border-bottom-left-radius: 6px; border-bottom-right-radius: 6px;
}
QFrame#itemToolBar[position="top"] {
    border-top: none; border-bottom: 1px solid $border;
    border-radius: 0px; border-top-left-radius: 6px; border-top-right-radius: 6px;
}
QFrame#itemToolBar QToolButton { padding: 2px 4px; }

/* Parameters */
QLabel#valuePreview {
    background: $base; border: 1px solid $border; border-radius: 5px;
    padding: 3px 6px; color: $text_muted; min-height: 18px;
}
QLabel#valuePreview:disabled { background: $surface; color: $text_disabled; }
QLabel#valuePreview[none="true"], QComboBox[none="true"] {
    color: $text_disabled;
}
QWidget#parameterPanel { background: transparent; }
QFrame#parameterRow { border: none; border-left: 2px solid transparent; }
QFrame#parameterRow[changed="true"] {
    border-left: 2px solid $warning; background: $warning_soft;
}
QFrame#parameterRow[selected="true"] {
    border-left: 2px solid $accent; background: $accent_soft;
}

/* Scroll bars */
QScrollBar:vertical { background: transparent; width: 11px; margin: 0px; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 0px; }
QScrollBar::handle {
    background: $scrollbar; border-radius: 3px; border: 2px solid transparent;
}
QScrollBar::handle:vertical { min-height: 28px; margin: 2px 3px; }
QScrollBar::handle:horizontal { min-width: 28px; margin: 3px 2px; }
QScrollBar::handle:hover { background: $border_strong; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
""")


def build_stylesheet(tokens: dict[str, str]) -> str:
    """Return the application stylesheet for the theme *tokens*."""
    values = dict(tokens)
    warning_soft = QColor(tokens["warning"])
    warning_soft.setAlphaF(0.12)
    values["warning_soft"] = (
        f"rgba({warning_soft.red()}, {warning_soft.green()}, "
        f"{warning_soft.blue()}, 0.12)"
    )
    icons = {
        "check_text": ("check", "text"),
        "check_accent_text": ("check", "accent_text"),
        "dash_accent_text": ("dash", "accent_text"),
        "chevron_down": ("chevron-down", "text_muted"),
        "chevron_down_disabled": ("chevron-down", "text_disabled"),
        "chevron_up": ("chevron-up", "text_muted"),
        "chevron_up_disabled": ("chevron-up", "text_disabled"),
        "chevron_right": ("chevron-right", "text_muted"),
        "close": ("close", "text_muted"),
    }
    for key, (icon, token) in icons.items():
        values[f"icon_{key}"] = _line_icon(icon, tokens[token])
    return _STYLESHEET.substitute(values)


class AppStyle(QProxyStyle):
    """Fusion with icons as high as a line of text, also with larger fonts."""

    _ICON_METRICS = frozenset(
        {
            QStyle.PixelMetric.PM_SmallIconSize,
            QStyle.PixelMetric.PM_ButtonIconSize,
            QStyle.PixelMetric.PM_ToolBarIconSize,
            QStyle.PixelMetric.PM_TabBarIconSize,
        }
    )

    def __init__(self):
        super().__init__("Fusion")

    def polish(self, target):
        """Keep the application font off windows of other packages."""
        if isinstance(target, QWidget):
            _use_system_font(target, self)
        return super().polish(target)

    def eventFilter(self, watched, event):
        """Set the font of windows polished before they were shown."""
        if event.type() == QEvent.Type.Show:
            watched.removeEventFilter(self)
            if watched.isWindow():
                _use_system_font(watched, self)
        return super().eventFilter(watched, event)

    def pixelMetric(self, metric, option=None, widget=None):
        """Grow the icon sizes with the font of the widget."""
        size = super().pixelMetric(metric, option, widget)
        if metric in self._ICON_METRICS:
            font = QApplication.font() if widget is None else QWidget.font(widget)
            size = max(size, QFontMetrics(font).height())
        return size

    def standardIcon(self, standard_icon, option=None, widget=None):
        """Draw the clear button of text fields with the icon set of the app."""
        if standard_icon == QStyle.StandardPixmap.SP_LineEditClearButton:
            return icons.icon("clear", color=theme_color("text_muted"))
        return super().standardIcon(standard_icon, option, widget)


# Qt owns the application style; this reference keeps its Python wrapper.
_app_style = None


def _restyle_windows() -> None:
    """Set the stylesheet again on all windows using it."""
    for widget in QApplication.topLevelWidgets():
        if widget.property("themedWindow"):
            widget.setStyleSheet(_stylesheet)


def set_app_theme() -> None:
    """Apply the theme from the settings to the application."""
    global _current_name, _app_style, _stylesheet
    app = QApplication.instance()
    # Fusion draws the same on every platform; the stylesheet builds on it.
    _app_style = AppStyle()
    app.setStyle(_app_style)
    _current_name = resolve_theme_name()
    _current.clear()
    _current.update(theme_tokens(_current_name))
    app.setPalette(get_palette(_current_name))
    _stylesheet = build_stylesheet(_current)
    _restyle_windows()
    # Cached icons keep the color of the theme they were first drawn in.
    qta.reset_cache()
    qta.set_defaults(color=_current["text"], color_disabled=_current["text_disabled"])
    # The small logo is used where the letters of the large one are not legible.
    app.setWindowIcon(QIcon(logo_path("icon")))


def set_plot_theme() -> None:
    """Apply the colors of the theme to the plot windows of a run.

    They belong to other packages, so they keep their fonts and layout.
    """
    app = QApplication.instance()
    app.setStyle("Fusion")
    app.setPalette(get_palette(resolve_theme_name()))


@cache
def _load_fonts() -> None:
    """Make the font files shipped with mne-nodes available to Qt."""
    for file in (files(resources) / "fonts").iterdir():
        if file.name.endswith(".ttf"):
            QFontDatabase.addApplicationFontFromData(file.read_bytes())


def font_license_text(family: str) -> str:
    """Return the license of a font shipped with mne-nodes."""
    path = files(resources) / "fonts" / FONT_LICENSES[family]
    return path.read_text(encoding="utf-8")


def font_points(size: float) -> float:
    """Return the points which look as large as *size* on Windows and Linux.

    macOS draws a point as one pixel instead of 4/3 pixels.
    """
    return size * 96 / 72 if ismac else size


def app_font(size: float, bold: bool = False) -> QFont:
    """Return the font of mne-nodes, the same one on every platform."""
    _load_fonts()
    font = QFont(FONT_FAMILY)
    font.setPointSizeF(font_points(size))
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def code_font(size: float) -> QFont:
    """Return the font with fixed width for code and console output."""
    _load_fonts()
    font = QFont(CODE_FONT_FAMILY)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSizeF(font_points(size))
    return font


def set_app_font_size(font_size=None):
    """Apply the font in the size from the settings to the application."""
    app = QApplication.instance()
    font = app_font(font_size or Settings().get("app_font_size"))
    app.setFont(font)
    # Widgets with a stylesheet only take a new font when they are styled again.
    _restyle_windows()


WELCOME_TOUR_STYLE = """
QWidget#WelcomeTourWidget {
    background-color: palette(base);
    border: 2px solid palette(highlight);
    border-radius: 12px;
}
QLabel#tourLabel {
    color: palette(text);
    font-size: 14px;
    font-weight: 600;
}
QPushButton {
    border-radius: 6px;
    padding: 7px 13px;
    min-width: 52px;
}
QPushButton#nextButton {
    background-color: palette(highlight);
    color: palette(highlighted-text);
    border-color: palette(highlight);
    font-weight: 700;
}
QPushButton#nextButton:disabled {
    background-color: palette(button);
    color: palette(mid);
    border-color: palette(mid);
}
"""
