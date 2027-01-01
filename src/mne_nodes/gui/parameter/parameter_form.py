"""A form for many parameters with sections, a search and descriptions."""

from collections import Counter
from collections.abc import Iterable, MutableMapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from qtpy.QtCore import QSize, Qt, Signal
from qtpy.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.gui.gui_theme import app_font
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_models.list_models import ListEntry
from mne_nodes.gui.widgets.list_widgets import EntryList

from .param import icon_button, keep_space

# The entry of the sections which lists all changed parameters
CHANGED = ("Changed",)
# Width of the fields in characters
_FIELD_CHARACTERS = 34
# Width of a form without sections in characters
_FORM_CHARACTERS = 110
# The most parameters found by a search which are shown
_MAX_FOUND = 40
# Forms with fewer parameters have no search
_MIN_SEARCHED = 8


@dataclass(frozen=True)
class FormParameter:
    """A parameter in a ``ParameterForm``.

    Parameters
    ----------
    name : str
        The name, which is the key of the value.
    title : str
        The name shown to the user, by default ``name``.
    section : tuple of str
        The headings above the parameter. The list of sections shows the first two,
        the others are headings on the page.
    summary : str
        A sentence shown below the name, as rich text.
    description : str
        The complete description as rich text, if it tells more than the summary.
    """

    name: str
    section: tuple[str, ...] = ()
    summary: str = ""
    description: str = ""
    title: str = ""


class ParameterSource:
    """The values of a ``ParameterForm``, by default those of a dictionary.

    Derive from it to read and write the values elsewhere.

    Parameters
    ----------
    data : MutableMapping
        The values by name. Parameters with their default can be missing.
    configs : dict
        The widgets of the parameters by name, as in the configuration of a plugin,
        e.g. ``{"gui": "IntGui", "default": 2, "min_val": 1}``. ``hint_config``
        returns them for type hints.
    """

    #: Whether parameters can be linked, so that they change together
    can_link = False

    def __init__(self, data: MutableMapping[str, Any], configs: dict[str, dict]):
        self.data = data
        self.configs = configs

    def create_field(self, name: str) -> QWidget:
        """Return the field for a value.

        It needs a signal ``paramChanged`` with the value, like those of ``Param``.
        """
        from mne_nodes.gui import parameter

        config = deepcopy(self.configs[name])
        gui = parameter.gui_class(config.pop("gui"))
        return gui(
            data=self.data, name=name, groupbox_layout=False, show_title=False, **config
        )

    def set_value(self, name: str, value: Any) -> bool:
        """Store a value entered in a field and return whether this changed anything.

        A ``ValueError`` is shown below the field. The widgets of mne-nodes store their
        value in the dictionary themselves, so there is nothing left to do.
        """
        return True

    def is_changed(self, name: str) -> bool:
        """Whether a value differs from the default."""
        default = self.configs[name].get("default")
        return repr(self.data.get(name, default)) != repr(default)

    def can_reset(self, name: str) -> bool:
        """Whether the button to use the default is shown."""
        return self.is_changed(name)

    def reset(self, name: str) -> None:
        """Use the default value again."""
        self.data.pop(name, None)

    def problem(self, name: str) -> str | None:
        """Return why a value is not valid, which is shown below its field."""
        return None

    def links(self, name: str) -> list[str] | None:
        """Return the titles of the linked parameters, None if it can't have any."""
        return None

    def edit_links(self, name: str, parent: QWidget) -> None:
        """Let the user choose the linked parameters."""


class ParameterRow(QFrame):
    """A parameter with its summary, the field for its value and a reset button."""

    #: Emitted with the name after the value was changed.
    changed = Signal(str)
    #: Emitted with the name when the row is clicked beside its field.
    clicked = Signal(str)

    def __init__(self, parameter: FormParameter, source: ParameterSource):
        super().__init__()
        self.setObjectName("parameterRow")
        self.parameter = parameter
        self.source = source
        self.field: QWidget | None = None
        self._layout = layout = QGridLayout(self)
        layout.setContentsMargins(6, 6, 0, 6)
        layout.setHorizontalSpacing(16)
        layout.setVerticalSpacing(2)
        layout.setColumnStretch(0, 1)

        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title = QLabel(parameter.title or parameter.name)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        texts.addWidget(self.title)
        if parameter.summary:
            summary = self._text(parameter.summary)
            summary.setObjectName("mutedLabel")
            texts.addWidget(summary)
        texts.addStretch()
        layout.addLayout(texts, 0, 0)

        self._value = QWidget()
        self._value_layout = QVBoxLayout(self._value)
        self._value_layout.setContentsMargins(0, 0, 0, 0)
        self._value_layout.setSpacing(2)
        self._problem = QLabel()
        self._problem.setObjectName("errorLabel")
        self._problem.setWordWrap(True)
        self._value_layout.addWidget(self._problem)

        self._links = QLabel()
        self._links.setObjectName("mutedLabel")
        self._links.setTextFormat(Qt.TextFormat.PlainText)
        self._links.setWordWrap(True)
        self._value_layout.addWidget(self._links)

        buttons = QHBoxLayout()
        buttons.setSpacing(0)
        self.link_button = icon_button(
            "assign", "Link with other parameters, so that they change together"
        )
        self.link_button.clicked.connect(
            lambda: self.source.edit_links(self.parameter.name, self)
        )
        self.link_button.setVisible(False)
        if source.can_link:
            keep_space(self.link_button)
            buttons.addWidget(self.link_button)
        else:
            self.link_button.setParent(self)
        self.reset_button = icon_button("reset", "Use the default", self.reset)
        self.description_button = icon_button(
            "info", "Show the complete description", self._show_description
        )
        self.description_button.setCheckable(True)
        self.description_button.setVisible(bool(parameter.description))
        for button in (self.reset_button, self.description_button):
            keep_space(button)
            buttons.addWidget(button)
        layout.addLayout(buttons, 0, 2, Qt.AlignmentFlag.AlignTop)
        self._description: QLabel | None = None
        self.show_value()

    def mousePressEvent(self, event) -> None:
        """Tell that the row was clicked."""
        super().mousePressEvent(event)
        self.clicked.emit(self.parameter.name)

    @staticmethod
    def _text(text: str) -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setWordWrap(True)
        label.setOpenExternalLinks(True)
        return label

    def _show_description(self, shown: bool) -> None:
        if self._description is None:
            self._description = self._text(self.parameter.description)
            self._description.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextBrowserInteraction
            )
            self._description.setContentsMargins(12, 6, 0, 6)
            self._layout.addWidget(self._description, 1, 0, 1, 3)
        self._description.setVisible(shown)

    @property
    def wide(self) -> bool:
        """Whether the field is below the texts and takes the whole width."""
        return getattr(self.field, "wide", False)

    def show_value(self) -> None:
        """Create the field for the current value."""
        if self.field is not None:
            self.field.hide()
            # It can be the sender of the signal which led here
            self.field.deleteLater()
        self.field = self.source.create_field(self.parameter.name)
        self.field.paramChanged.connect(self._value_changed)
        self._value_layout.insertWidget(0, self.field)
        if self.wide:
            self._layout.addWidget(self._value, 2, 0, 1, 3)
            self._layout.setRowStretch(2, 1)
        else:
            width = self.fontMetrics().averageCharWidth() * _FIELD_CHARACTERS
            self._value.setFixedWidth(max(width, self.field.minimumSizeHint().width()))
            self._layout.addWidget(self._value, 0, 1, Qt.AlignmentFlag.AlignTop)
        policy = self.sizePolicy()
        # Rows only grow to show more of e.g. code
        vertical = (
            QSizePolicy.Policy.Expanding if self.wide else QSizePolicy.Policy.Maximum
        )
        policy.setVerticalPolicy(vertical)
        self.setSizePolicy(policy)
        self.update_state()

    def _value_changed(self, value: Any) -> None:
        try:
            changed = self.source.set_value(self.parameter.name, value)
        except ValueError as error:
            self._show_problem(str(error))
            return
        if changed:
            self.update_state()
            self.changed.emit(self.parameter.name)

    def reset(self) -> None:
        """Use the default value again."""
        self.source.reset(self.parameter.name)
        self.show_value()
        self.changed.emit(self.parameter.name)

    def update_state(self) -> None:
        """Show whether the value is changed and valid."""
        name = self.parameter.name
        font = self.title.font()
        font.setBold(self.source.is_changed(name))
        self.title.setFont(font)
        self.reset_button.setVisible(self.source.can_reset(name))
        self._show_problem(self.source.problem(name))
        links = self.source.links(name) if self.source.can_link else None
        self.link_button.setVisible(links is not None)
        self._links.setText(f"Linked with {', '.join(links)}" if links else "")
        self._links.setVisible(bool(links))

    def reload_value(self) -> None:
        """Show the current value, after it was changed elsewhere."""
        if (reload := getattr(self.field, "reload_param", None)) is None:
            self.show_value()
        else:
            reload()
            self.update_state()

    def _show_problem(self, problem: str | None) -> None:
        self._problem.setText(problem or "")
        self._problem.setVisible(bool(problem))


class ParameterForm(QWidget):
    """Edit many parameters, with a list of sections and a search.

    Forms with one section have no list and those with few parameters no search.

    Parameters
    ----------
    parameters : Iterable of FormParameter
        The parameters in the order in which they are shown.
    source : ParameterSource
        Where the values come from and where they are stored.
    parent : QWidget | None
        The parent widget.
    """

    #: Emitted with the name of a parameter after the user changed its value.
    parameterChanged = Signal(str)
    #: Emitted with the name of a parameter when the user clicks it or its field.
    parameterSelected = Signal(str)
    #: Emitted after other rows are shown, e.g. those of another section.
    pageChanged = Signal()

    def __init__(
        self,
        parameters: Iterable[FormParameter],
        source: ParameterSource,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.parameters = {parameter.name: parameter for parameter in parameters}
        self.source = source
        #: The shown rows by name
        self.rows: dict[str, ParameterRow] = {}
        self._sections = list(
            dict.fromkeys(p.section[:2] for p in self.parameters.values())
        )
        self._section = self._sections[0] if self._sections else ()

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self._show_page)
        self.sections = EntryList()
        self.sections.chosen.connect(self.show_section)
        self.sections.view.selectionModel().currentChanged.connect(self._row_selected)
        self.scroll_area = QScrollArea()
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(8)
        side_layout.addWidget(self.search)
        side_layout.addWidget(self.sections)
        if self.has_sections:
            layout = QHBoxLayout(self)
            layout.setSpacing(16)
            side.setFixedWidth(self.fontMetrics().averageCharWidth() * 40)
        else:
            layout = QVBoxLayout(self)
            self.sections.hide()
            self.search.setVisible(len(self.parameters) >= _MIN_SEARCHED)
            side.setVisible(not self.search.isHidden())
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(side)
        layout.addWidget(self.scroll_area, stretch=1)
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self.refresh()

    @property
    def has_sections(self) -> bool:
        """Whether the parameters are divided into sections."""
        return len(self._sections) > 1

    def sizeHint(self) -> QSize:
        """Return the size for lines of descriptions which are easy to read."""
        metrics = self.fontMetrics()
        width, height = metrics.averageCharWidth(), metrics.lineSpacing()
        if self.has_sections:
            return QSize(width * 165, height * 40)
        page = self.scroll_area.widget()
        preferred = width * _FORM_CHARACTERS
        content = page.sizeHint().height()
        if page.hasHeightForWidth():
            content = page.heightForWidth(preferred)
        if any(row.wide for row in self.rows.values()):
            # E.g. to write code
            content = max(content, height * 30)
        if not self.search.isHidden():
            content += self.search.sizeHint().height() + 12
        return QSize(preferred + 20, min(content, height * 40))

    def refresh(self) -> None:
        """Show the current values, after they were changed elsewhere."""
        self._show_sections()
        self._show_page()

    def commit(self) -> None:
        """Take over a value which is still being typed, e.g. before closing."""
        widget = self.focusWidget()
        if isinstance(widget, QAbstractSpinBox):
            # Losing the focus is not enough if the window is in the background
            widget.interpretText()
        elif isinstance(widget, QLineEdit) and widget is not self.search:
            widget.editingFinished.emit()

    def changed_parameters(self) -> list[FormParameter]:
        """Return the parameters whose value differs from the default."""
        return [
            p for name, p in self.parameters.items() if self.source.is_changed(name)
        ]

    def update_value(self, name: str) -> None:
        """Show the value of a parameter, after it was changed elsewhere."""
        if name in self.rows:
            self.rows[name].reload_value()
        self._show_sections()

    def show_page_of(self, other: "ParameterForm") -> None:
        """Show the same section or search as another form, if it exists here."""
        if other._section == CHANGED or other._section in self._sections:
            self._section = other._section
        self.search.setText(other.search.text())
        self._show_page()

    def _focus_changed(self, _previous, widget: QWidget | None) -> None:
        """Select the parameter whose field the user enters."""
        while widget is not None and not isinstance(widget, ParameterRow):
            widget = widget.parentWidget()
        if widget is not None and self.rows.get(widget.parameter.name) is widget:
            self.parameterSelected.emit(widget.parameter.name)

    def _row_changed(self, name: str) -> None:
        self._show_sections()
        self.parameterSelected.emit(name)
        self.parameterChanged.emit(name)

    def _show_sections(self) -> None:
        """List the sections with the number of changed parameters."""
        if not self.has_sections:
            return
        counts = Counter(p.section[:2] for p in self.changed_parameters())
        entries = [
            ListEntry(CHANGED[0], CHANGED, detail=str(counts.total() or "")),
            ListEntry("", heading=True),
        ]
        # Sections without subsections are below a common heading, except at the start
        previous = None
        for section in self._sections:
            heading = section[0] if len(section) > 1 else "Other"
            if heading == "Other" and previous is None:
                heading = None
            if heading not in (previous, None):
                entries.append(ListEntry(heading, heading=True))
            previous = heading
            title = section[-1] if section else "General"
            entries.append(ListEntry(title, section, detail=str(counts[section] or "")))
        model = self.sections.model
        if [entry.value for entry in model._data] == [entry.value for entry in entries]:
            # Only the numbers can differ, so the selection stays
            model._data[:] = entries
            self.sections.view.viewport().update()
        else:
            selection = self.sections.view.selectionModel()
            selection.blockSignals(True)
            self.sections.replace_data(entries)
            selection.blockSignals(False)
        self._select_section()

    def _select_section(self) -> None:
        """Mark the shown section in the list, or none during a search."""
        view = self.sections.view
        view.selectionModel().blockSignals(True)
        view.clearSelection()
        if not self.search.text().strip():
            for row, entry in enumerate(self.sections.model._data):
                if not entry.heading and entry.value == self._section:
                    view.setCurrentIndex(self.sections.model.index(row, 0))
        view.selectionModel().blockSignals(False)
        view.viewport().update()

    def _row_selected(self, current, _previous) -> None:
        """Show the section chosen with the keyboard."""
        entry = self.sections.model.getData(current)
        if entry is not None and not entry.heading:
            self.show_section(entry.value)

    def show_section(self, section: tuple[str, ...]) -> None:
        """Show the parameters of a section, or ``CHANGED`` for the changed ones."""
        if section == self._section and not self.search.text():
            return
        self._section = section
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._show_page()

    def show_changed(self) -> None:
        """Show the changed parameters, if there are sections."""
        if self.has_sections:
            self.show_section(CHANGED)

    def find(self, text: str) -> list[FormParameter]:
        """Return the parameters with all words in the name or description.

        Those with the words in the name are first.
        """
        words = text.lower().split()
        found = [
            p
            for p in self.parameters.values()
            if all(
                word in f"{p.name} {p.title} {p.summary} {p.description}".lower()
                for word in words
            )
        ]
        return sorted(found, key=lambda p: not all(w in p.name.lower() for w in words))

    def _shown_parameters(self) -> tuple[str, str, list[FormParameter]]:
        """Return the title, a note and the parameters of the page."""
        if text := self.search.text().strip():
            found = self.find(text)
            title = f"{len(found)} found" if found else "Nothing found"
            note = ""
            if len(found) > _MAX_FOUND:
                note = f"The first {_MAX_FOUND} are shown."
            return title, note, found[:_MAX_FOUND]
        if self._section == CHANGED and self.has_sections:
            changed = self.changed_parameters()
            note = "All values are the defaults. Choose a section to change them."
            return CHANGED[0], "" if changed else note, changed
        parameters = [
            p for p in self.parameters.values() if p.section[:2] == self._section
        ]
        title = self._section[-1] if self._section else ""
        return title, "", parameters

    def _show_page(self) -> None:
        """Show the parameters of the section, or those found by a search."""
        title, note, parameters = self._shown_parameters()
        self._select_section()
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 12, 12)
        layout.setSpacing(0)
        if title:
            heading = QLabel(title)
            heading.setFont(app_font(self.font().pointSizeF() + 3, bold=True))
            layout.addWidget(heading)
            layout.addSpacing(6)
        if note:
            label = QLabel(note)
            label.setObjectName("mutedLabel")
            label.setWordWrap(True)
            layout.addWidget(label)
        self.rows = {}
        in_section = not self.search.text().strip() and self._section != CHANGED
        subsection = section = ()
        for parameter in parameters:
            if in_section and parameter.section[2:] != subsection:
                subsection = parameter.section[2:]
                label = QLabel(subsection[-1] if subsection else "")
                label.setObjectName("sectionTitle")
                layout.addSpacing(14)
                layout.addWidget(label)
            elif self.has_sections and not in_section and parameter.section != section:
                # Parameters of several sections are on the page.
                section = parameter.section
                label = QLabel(" \u203a ".join(section))
                label.setObjectName("sectionTitle")
                layout.addSpacing(14)
                layout.addWidget(label)
            elif self.rows:
                line = QFrame()
                line.setObjectName("rowSeparator")
                layout.addWidget(line)
            row = ParameterRow(parameter, self.source)
            row.changed.connect(self._row_changed)
            row.clicked.connect(self.parameterSelected)
            layout.addWidget(row, stretch=int(row.wide))
            self.rows[parameter.name] = row
        if not any(row.wide for row in self.rows.values()):
            layout.addStretch()
        previous = self.scroll_area.takeWidget()
        if previous is not None:
            previous.hide()
            # A signal of one of its widgets can have led here
            previous.deleteLater()
        self.scroll_area.setWidget(page)
        self.scroll_area.verticalScrollBar().setValue(0)
        self.pageChanged.emit()
