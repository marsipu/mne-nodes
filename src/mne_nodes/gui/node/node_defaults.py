"""Geometry and behavior of the node graph. Colors come from the theme."""

from qtpy.QtCore import Qt

defaults = {
    "nodes": {
        "width": 180,
        "height": 64,
        "radius": 8.0,
        # Space around the title and between the body and its contents.
        "padding": 10,
        # Smallest distance to other nodes when nodes are dragged.
        "gap": 20,
        # Distance of port labels from the node border.
        "label_inset": 12,
        # Height of the colored line on top of nodes with a known datatype.
        "accent_height": 3.0,
    },
    "ports": {
        "size": 22,
        # Vertical distance between the centers of neighboring ports.
        "spacing": 24,
        "radius": 5.0,
        "highlight_scale": 1.35,
        "click_falloff": 15,
    },
    "pipes": {
        "width": 2.0,
        "highlight_width": 2.6,
        "style": Qt.PenStyle.SolidLine,
        "route_margin": 20,
        # Distance between parallel routed pipes sharing a channel.
        "padding": 8,
        # Distance between the lines of a pipe with data of several routes.
        "route_spacing": 4,
    },
    "viewer": {
        "grid_mode": "lines",
        "grid_size": 50,
        "zoom_min": -0.95,
        "zoom_max": 2.0,
        "pipe_layout": "curved",
    },
    "slicer": {"width": 1.5},
}
