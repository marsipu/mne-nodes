"""Popup to find and add a node by typing or from a short list."""

from qtpy.QtCore import QEvent, QPoint, QSize, Qt, Signal
from qtpy.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.backend.code_node import CODE_NODE
from mne_nodes.backend.node_search import (
    BUILTIN_NODES,
    REPORT_NODE,
    NodeEntry,
    by_category,
    search_nodes,
)
from mne_nodes.backend.plot_views import PLOT_NODE
from mne_nodes.gui.colors import datatype_color
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_models.list_models import ListEntry
from mne_nodes.gui.widgets.list_widgets import EntryList

BUILTIN_ICONS = {
    CODE_NODE: "node_code",
    PLOT_NODE: "node_plot",
    REPORT_NODE: "node_report",
}
# Rows of the list visible without scrolling
_ROWS = 10
# More matches are not shown, as typing another letter is faster than scrolling.
_MAX_MATCHES = 100


class NodePicker(QFrame):
    """Offer nodes to add in a popup of constant size.

    Without a search, it lists the suggested nodes and, if asked for, all.

    Parameters
    ----------
    ct : Controller
        The controller.
    entries : list of NodeEntry
        The nodes to offer, the most useful ones first.
    builtin : list of str
        The names of the built-in nodes to offer above the list.
    views : list of NodeEntry
        The views of the plot node, which are only found by typing.
    data : str | None
        The name of the data the nodes are for, None for any.
    console : str | None
        The tooltip of the button opening the Python console, None for no button.
    parent : QWidget | None
        The widget it belongs to.
    """

    # The NodeEntry the user decided for
    chosen = Signal(object)
    console_requested = Signal()

    def __init__(
        self,
        ct,
        entries: list[NodeEntry],
        builtin: list[str],
        views: list[NodeEntry],
        data: str | None = None,
        console: str | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("nodePicker")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.ct = ct
        self.entries = entries
        self.suggested = [entry for entry in entries if entry.suggested]
        cards = [NodeEntry(name, BUILTIN_NODES[name], "") for name in builtin]
        self._searched = [*cards, *entries, *views]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self.search = QLineEdit()
        self.search.setPlaceholderText(
            "Search nodes" if data is None else f"Search nodes for {data}"
        )
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        self.search.textChanged.connect(self.update_list)
        layout.addWidget(self.search)

        self.cards = QWidget()
        card_layout = QHBoxLayout(self.cards)
        card_layout.setContentsMargins(0, 0, 0, 0)
        for card in cards:
            button = self._add_card(BUILTIN_ICONS[card.function], card.title)
            button.setToolTip(ct.get_summary(card.function))
            button.clicked.connect(lambda _=False, card=card: self._choose(card))
        if console is not None:
            button = self._add_card("console", "Console")
            button.setToolTip(console)
            button.clicked.connect(self._open_console)
        layout.addWidget(self.cards)

        self.label = QLabel()
        self.label.setObjectName("mutedLabel")
        layout.addWidget(self.label)
        self.list = EntryList()
        self.list.chosen.connect(self._choose)
        layout.addWidget(self.list, 1)
        self.all_button = QToolButton()
        self.all_button.setText(f"Show all {len(entries)}")
        self.all_button.setToolTip("Also list rarely used nodes, by category")
        self.all_button.setCheckable(True)
        self.all_button.toggled.connect(self._show_all)
        layout.addWidget(self.all_button, alignment=Qt.AlignmentFlag.AlignLeft)
        # Not before it is in the layout, else it opens as a window of its own.
        self.all_button.setHidden(len(self.suggested) == len(entries))
        self.update_list()

    def _add_card(self, icon_name: str, text: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("nodeCard")
        button.setIcon(icon(icon_name))
        button.setIconSize(QSize(24, 24))
        button.setText(text)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # The buttons share the row equally.
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.cards.layout().addWidget(button, 1)
        return button

    def sizeHint(self) -> QSize:
        """Stay at one size, no matter how many nodes there are."""
        metrics = self.fontMetrics()
        height = _ROWS * (metrics.height() + 10) + 190
        return QSize(max(360, metrics.averageCharWidth() * 58), height)

    def open_at(self, pos: QPoint) -> None:
        """Open with the top left corner at a global position, inside the screen."""
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        size = self.sizeHint().boundedTo(area.size())
        self.setFixedSize(size)
        x = min(pos.x(), area.right() - size.width())
        y = min(pos.y(), area.bottom() - size.height())
        self.move(max(x, area.left()), max(y, area.top()))
        self.show()
        self.search.setFocus()

    def update_list(self) -> None:
        """List the nodes matching the search, else those suggested or all."""
        text = self.search.text().strip()
        self.cards.setHidden(bool(text))
        if text:
            matches = search_nodes(self._searched, text)[:_MAX_MATCHES]
            self.label.setText("Matches" if matches else "No node matches")
            rows = [self._row(entry) for entry in matches]
        elif self.all_button.isChecked() or not self.suggested:
            self.label.setText("All nodes" if self.entries else "No nodes for this")
            rows = []
            for category, entries in by_category(self.entries).items():
                rows.append(ListEntry(category, heading=True))
                rows += [self._row(entry, detail=False) for entry in entries]
        else:
            self.label.setText("Suggested")
            rows = [self._row(entry) for entry in self.suggested]
        self.list.replace_data(rows)

    def _show_all(self) -> None:
        # The button is about the list without a search.
        self.search.clear()
        self.update_list()
        self.search.setFocus()

    def _row(self, entry: NodeEntry, detail: bool = True) -> ListEntry:
        outputs = self.ct.function_meta[entry.function].get("outputs", {})
        colors = (
            datatype_color(name, meta.get("types") or meta.get("accepted_ports") or ())
            for name, meta in outputs.items()
        )
        return ListEntry(
            entry.title,
            entry,
            entry.category if detail else "",
            next((color for color in colors if color is not None), None),
            lambda: (
                self.ct.view_tooltip(entry.view)
                if entry.view is not None
                else self.ct.get_summary(entry.function)
            ),
        )

    def _choose(self, entry: NodeEntry) -> None:
        self.close()
        self.chosen.emit(entry)

    def _open_console(self) -> None:
        self.close()
        self.console_requested.emit()

    def eventFilter(self, watched, event):
        """Control the list with the keyboard while typing."""
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            steps = {
                Qt.Key.Key_Down: 1,
                Qt.Key.Key_Up: -1,
                Qt.Key.Key_PageDown: _ROWS,
                Qt.Key.Key_PageUp: -_ROWS,
            }
            if event.key() in steps:
                self.list.move_current(steps[event.key()])
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                current = self.list.get_current()
                if current is not None and not current.heading:
                    self._choose(current.value)
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.close()
                return True
        return super().eventFilter(watched, event)
