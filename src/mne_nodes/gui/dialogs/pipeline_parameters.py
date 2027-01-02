"""The window with the parameters of all nodes of a pipeline."""

from collections import Counter

from qtpy.QtCore import QSize, Qt, QTimer
from qtpy.QtWidgets import QVBoxLayout, QWidget

from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.gui_theme import set_style_property
from mne_nodes.gui.gui_utils import fit_to_window
from mne_nodes.gui.node.function_node import NodeParameters
from mne_nodes.gui.parameter.parameter_form import (
    FormParameter,
    ParameterForm,
    ParameterSource,
)

# Width of the window in characters, which leaves space for the nodes beside it
_CHARACTERS = 140


class PipelineParameters(ParameterSource):
    """The parameters of all nodes, named ``<node>/<parameter>``."""

    can_link = True

    def __init__(self, viewer):
        super().__init__({}, {})
        nodes = viewer.ordered_function_nodes()
        titles = Counter(node.title for node in nodes)
        self.nodes = {node.name: NodeParameters(node) for node in nodes}
        #: The heading of each node
        self.sections = {
            node.name: node.title
            if titles[node.title] == 1
            else f"{node.title} ({node.name})"
            for node in nodes
        }

    @staticmethod
    def key(node_name: str, name: str) -> str:
        """Return the name of a parameter in the form."""
        return f"{node_name}/{name}"

    def split(self, key: str) -> tuple[NodeParameters, str]:
        """Return the parameters of the node and the name of the parameter."""
        node_name, name = key.split("/", 1)
        return self.nodes[node_name], name

    def form_parameters(self) -> list[FormParameter]:
        """Return the parameters with the nodes as sections."""
        return [
            FormParameter(
                self.key(node_name, p.name),
                (self.sections[node_name],),
                p.summary,
                p.description,
                p.title or p.name,
            )
            for node_name, source in self.nodes.items()
            for p in source.form_parameters()
        ]

    def create_field(self, name: str) -> QWidget:
        """Return the same widget as in the node."""
        source, name = self.split(name)
        return source.create_field(name)

    def is_changed(self, name: str) -> bool:
        """Whether a value differs from the default."""
        source, name = self.split(name)
        return source.is_changed(name)

    def reset(self, name: str) -> None:
        """Use the default value again."""
        source, name = self.split(name)
        source.reset(name)

    def links(self, name: str) -> list[str] | None:
        """Return the parameters which change with this one."""
        source, name = self.split(name)
        return source.links(name)

    def edit_links(self, name: str, parent: QWidget) -> None:
        """Let the user choose the linked parameters."""
        source, name = self.split(name)
        source.edit_links(name, parent)


class PipelineParametersDialog(BaseDialog):
    """Edit the parameters of all nodes, and show in the view where they are.

    Parameters
    ----------
    viewer : NodeViewer
        The view with the nodes.
    parent : QWidget
        The main window.
    """

    def __init__(self, viewer, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Pipeline parameters")
        self.viewer = viewer
        self.form: ParameterForm | None = None
        #: The name of the selected parameter in the form
        self.selected: str | None = None
        self._layout = QVBoxLayout(self)
        # Several nodes can change at once, e.g. when a pipeline is opened.
        self._rebuild_timer = QTimer(self)
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.timeout.connect(self.rebuild)
        viewer.ParametersReplaced.connect(self._rebuild_timer.start)
        viewer.ParameterChanged.connect(self._node_changed)
        viewer.ParameterLinksChanged.connect(self._links_changed)
        self.finished.connect(lambda _result: viewer.highlight_parameter(None))
        self.rebuild()
        for node in viewer.selected_nodes()[:1]:
            if node.name in self.source.nodes:
                self.form.show_section((self.source.sections[node.name],))

    def sizeHint(self) -> QSize:
        """Return a size which leaves space for the nodes."""
        metrics = self.fontMetrics()
        return QSize(
            metrics.averageCharWidth() * _CHARACTERS, metrics.lineSpacing() * 40
        )

    def rebuild(self) -> None:
        """Show the current nodes, and the same page as before if it still exists."""
        previous = self.form
        self.source = PipelineParameters(self.viewer)
        self.form = ParameterForm(self.source.form_parameters(), self.source)
        if previous is None:
            self._layout.addWidget(self.form)
        else:
            self._layout.replaceWidget(previous, self.form)
            previous.hide()
            previous.deleteLater()
            self.form.show_page_of(previous)
        self.form.parameterChanged.connect(self._parameter_changed)
        self.form.parameterSelected.connect(self.select)
        self.form.pageChanged.connect(self._mark_rows)
        if self.selected not in self.form.parameters:
            self.select(None)
        self._mark_rows()

    def select(self, name: str | None) -> None:
        """Mark a parameter here and in its node, which is moved into view."""
        self.selected = name
        self._mark_selected()
        if name is None:
            self.viewer.highlight_parameter(None)
            return
        source, parameter = self.source.split(name)
        covered = self.frameGeometry() if self.isVisible() else None
        self.viewer.highlight_parameter(source.node, parameter, covered)

    def _mark_selected(self) -> None:
        for name, row in self.form.rows.items():
            set_style_property(row, "selected", name == self.selected)

    def _mark_rows(self) -> None:
        """Show the state of the parameters as in the nodes."""
        for name, row in self.form.rows.items():
            source, parameter = self.source.split(name)
            source.mark_row(parameter, row)
        self._mark_selected()

    def _parameter_changed(self, name: str) -> None:
        source, parameter = self.source.split(name)
        source.node.show_changed_value(parameter)

    def _node_changed(self, node, parameter: str) -> None:
        """Show a value which was changed here, in the node or by a link."""
        source = self.source.nodes.get(node.name)
        if source is None or source.node is not node:
            # The window is about to be rebuilt.
            return
        name = self.source.key(node.name, parameter)
        self.form.update_value(name)
        if (row := self.form.rows.get(name)) is not None:
            source.mark_row(parameter, row)

    def _links_changed(self) -> None:
        for row in self.form.rows.values():
            row.update_state()

    def setVisible(self, visible: bool) -> None:
        """Open at the right of the main window, beside the nodes."""
        window = self.parentWidget()
        moved = self.testAttribute(Qt.WidgetAttribute.WA_Moved)
        if visible and window is not None and not moved:
            size = fit_to_window(self)
            area = window.screen().availableGeometry()
            frame = window.frameGeometry().intersected(area)
            x = max(frame.right() - size.width() - 20, area.left())
            y = max(frame.center().y() - size.height() // 2, area.top() + 40)
            # Before it is shown, see center_on_parent
            self.setGeometry(x, y, size.width(), size.height())
        super().setVisible(visible)
