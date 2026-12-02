"""
Authors: Martin Schulz <dev@mgschulz.de>
License: BSD 3-Clause
GitHub: https://github.com/marsipu/mne-nodes
"""

from qtpy.QtCore import Qt

defaults = {
    "nodes": {
        "width": 160,
        "height": 60,
        "color": (23, 32, 41, 255),
        "missing_input_color": (180, 45, 45, 100),
        "selected_color": (255, 255, 255, 30),
        "border_color": (74, 84, 85, 255),
        "dirty_border_color": (255, 120, 40, 255),
        "selected_border_color": (254, 207, 42, 255),
        "text_color": (255, 255, 255, 180),
    },
    "ports": {
        "size": 22,
        "color": (49, 115, 100, 255),
        "border_color": (29, 202, 151, 255),
        "active_color": (14, 45, 59, 255),
        "active_border_color": (107, 166, 193, 255),
        "hover_color": (17, 43, 82, 255),
        "hover_border_color": (136, 255, 35, 255),
        "highlight_scale": 1.2,
        "accept_color": (31, 76, 44, 255),
        "accept_border_color": (95, 235, 135, 255),
        "reject_color": (82, 30, 30, 255),
        "reject_border_color": (232, 99, 99, 255),
        "click_falloff": 15,
    },
    "pipes": {
        "width": 1.2,
        "color": (175, 95, 30, 255),
        "disabled_color": (200, 60, 60, 255),
        "active_color": (70, 255, 220, 255),
        "highlight_color": (232, 184, 13, 255),
        "style": Qt.PenStyle.SolidLine,
        "route_margin": 20,
        # Distance between parallel routed pipes sharing a channel.
        "padding": 8,
    },
    "viewer": {
        "background_color": (35, 35, 35),
        "grid_mode": "lines",
        "grid_size": 50,
        "grid_color": (45, 45, 45),
        "zoom_min": -0.95,
        "zoom_max": 2.0,
        "pipe_layout": "curved",
    },
    "slicer": {"width": 1.5, "color": (255, 50, 75)},
}
