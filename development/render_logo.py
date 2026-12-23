"""Render the images of the logo from the SVG files in ``development/logo``.

Usage: ``python development/render_logo.py``.

The images are committed, because Qt reads SVG files only with an optional
plugin and the installers need other formats. The icon of the application is a
simpler drawing, which stays recognizable at the size of the taskbar.

The SVG files show the dark node. The light node for the light theme is made from
them by replacing colors. The installers and the website use the dark ones.
"""

import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "development" / "logo" / "mne-nodes.svg"
ICON = ROOT / "development" / "logo" / "mne-nodes-icon.svg"
RESOURCES = ROOT / "src" / "mne_nodes" / "resources"
INSTALLERS = ROOT / "development" / "installers"
DOCS = ROOT / "docs" / "source" / "_static"
# Colors of the light node by those of the dark one
LIGHT_COLORS = {
    # Body, header, border and controls of the node
    "#26282d": "#ffffff",
    "#363a42": "#eceef2",
    "#626874": "#aeb4be",
    "#999fa9": "#8a909b",
    # The brightest colors of the gradients, which are hard to see on white
    "#00ffff": "#00c3ee",
    "#00e5ff": "#00c3ee",
    "#ffd0d8": "#e58fb4",
    "#ffeb05": "#ffc100",
}
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def render(path: Path, size: int, light: bool = False) -> QImage:
    """Return an SVG file as a square image."""
    svg = path.read_text(encoding="utf-8")
    if light:
        for dark_color, light_color in LIGHT_COLORS.items():
            svg = svg.replace(dark_color, light_color)
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return image


def png_bytes(image: QImage) -> bytes:
    """Return the image encoded as PNG."""
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def write_ico(path: Path) -> None:
    """Write a Windows icon that contains the icon in all ``ICO_SIZES``."""
    images = [png_bytes(render(ICON, size)) for size in ICO_SIZES]
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in zip(ICO_SIZES, images, strict=True):
        # A size of 256 is stored as 0.
        side = size % 256
        entries += struct.pack("<4B2H2I", side, side, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path.write_bytes(struct.pack("<3H", 0, 1, len(images)) + entries + b"".join(images))


def main() -> None:
    """Write all images of the logo."""
    for theme in ("light", "dark"):
        light = theme == "light"
        logo, icon = render(LOGO, 512, light), render(ICON, 256, light)
        logo.save(str(RESOURCES / f"mne_nodes_logo_{theme}.png"))
        icon.save(str(RESOURCES / f"mne_nodes_icon_{theme}.png"))
    render(LOGO, 256).save(str(DOCS / "mne-nodes-logo.png"))
    render(ICON, 256).save(str(DOCS / "mne-nodes-icon.png"))
    render(ICON, 256).save(str(INSTALLERS / "mne-nodes.png"))
    write_ico(INSTALLERS / "mne-nodes.ico")


if __name__ == "__main__":
    main()
