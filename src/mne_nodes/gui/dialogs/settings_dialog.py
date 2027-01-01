"""Application settings dialog built from the packaged TOML configuration."""

from functools import partial

from qtpy.QtCore import QSize, Signal
from qtpy.QtWidgets import QDialog, QLabel, QTabWidget, QVBoxLayout, QWidget

from mne_nodes.backend.parallel_run import available_cores
from mne_nodes.backend.settings import Settings, settings_config
from mne_nodes.gui.colors import DEFAULT_DATATYPE_COLORS
from mne_nodes.gui.dialogs.freesurfer_dialogs import FreeSurferSetupWidget
from mne_nodes.gui.gui_utils import add_close_button, fit_to_window
from mne_nodes.gui.parameter import (
    BoolGui,
    ColorDictGui,
    ComboGui,
    FloatGui,
    IntGui,
    Param,
    align_titles,
)

_SETTING_WIDGETS: dict[str, type[Param]] = {
    "BoolGui": BoolGui,
    "ColorDictGui": ColorDictGui,
    "ComboGui": ComboGui,
    "FloatGui": FloatGui,
    "IntGui": IntGui,
}


class SettingsDlg(QDialog):
    """Edit device-specific settings, saving changes immediately."""

    setting_changed = Signal(str, object)

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.widgets: dict[str, Param] = {}
        layout = QVBoxLayout(self)
        notice = QLabel(
            "Changes are saved immediately. Settings marked below require a restart."
        )
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.tabs = tabs = QTabWidget()
        layout.addWidget(tabs)
        tab_layouts: dict[str, QVBoxLayout] = {}
        for name, details in settings_config.items():
            tab = details["tab"]
            if tab not in tab_layouts:
                content = QWidget()
                tab_layouts[tab] = QVBoxLayout(content)
                tabs.addTab(content, tab)
            content_layout = tab_layouts[tab]
            kwargs = details.get("gui_kwargs", {}).copy()
            source = details.get("options_source")
            if source == "datatype_groups":
                kwargs["keys"] = list(DEFAULT_DATATYPE_COLORS)
                kwargs["fallback_colors"] = DEFAULT_DATATYPE_COLORS
            elif source == "cpu_cores":
                kwargs["special_value_text"] = f"Automatic ({available_cores()})"
            elif source is not None:
                raise ValueError(f"Unknown settings options source: {source}")
            description = details["description"]
            if details.get("restart_required", False):
                description += " Restart required."
            widget = _SETTING_WIDGETS[details["gui_type"]](
                data=settings,
                name=name,
                default=settings.default(name),
                alias=details["alias"],
                description=description,
                parent_widget=content_layout.parentWidget(),
                groupbox_layout=False,
                **kwargs,
            )
            widget.paramChanged.connect(partial(self.setting_changed.emit, name))
            self.widgets[name] = widget
            content_layout.addWidget(widget)
        for content_layout in tab_layouts.values():
            content_layout.addStretch()
            align_titles(
                content_layout.itemAt(index).widget()
                for index in range(content_layout.count() - 1)
            )
        self.freesurfer = FreeSurferSetupWidget(settings)
        tabs.addTab(self.freesurfer, "FreeSurfer")
        add_close_button(self, layout)
        self.resize(fit_to_window(self, preferred=QSize(550, 650)))

    def read_settings(self) -> None:
        """Reload values that may have changed through other application controls."""
        for widget in self.widgets.values():
            widget.read_param()
            widget._update_gui()
        self.freesurfer.read_settings()
