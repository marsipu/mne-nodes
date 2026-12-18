"""Show which saved outputs a run creates, updates or skips, per recording."""

from qtpy.QtCore import QSize, Qt
from qtpy.QtGui import QIcon
from qtpy.QtWidgets import QDialog, QHeaderView, QLabel, QPushButton, QVBoxLayout

from mne_nodes.backend.selection_analysis import RunPlan
from mne_nodes.gui.gui_theme import theme_color
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.icons import icon
from mne_nodes.gui.widget_registry import dialog_parent
from mne_nodes.gui.widgets.tree_widgets import TreeWidget

# Label, summary and theme color of each status of a saved output in a run plan
OUTPUT_STATUS = {
    "updated": ("Update", "to update", "warning"),
    "created": ("New", "new", "success"),
    "skipped": ("Skipped", "skipped", "text_muted"),
}


def output_status_icon(status: str) -> QIcon:
    """Return the colored symbol of a status of a planned output."""
    return icon(f"output_{status}", color=theme_color(OUTPUT_STATUS[status][2]))


class RunPlanDialog(QDialog):
    """List the saved outputs of a run plan with their status, per recording."""

    def __init__(self, plan: RunPlan, parent=None) -> None:
        super().__init__(dialog_parent(parent))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Planned derivatives")
        layout = QVBoxLayout(self)
        description = QLabel(
            "Saved outputs of the selected inputs: new outputs are created, "
            "outputs with changed parameters or inputs are updated and unchanged "
            "outputs are skipped. Only outputs with Save turned on are listed."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        items = {}
        for output in plan.outputs:
            name = f"{output.scope}: {output.item}" if output.scope else output.item
            items.setdefault(name, []).append(output)
        data = {}
        for name, outputs in items.items():
            summary = ", ".join(
                f"{count} {words}"
                for status, (_, words, _) in OUTPUT_STATUS.items()
                if (count := sum(output.status == status for output in outputs))
            )
            data[f"{name} ({summary})"] = [
                [
                    OUTPUT_STATUS[output.status][0],
                    output.node,
                    output.output,
                    output.path.name,
                    f"Renamed from {output.legacy.name}" if output.legacy else "",
                ]
                for output in outputs
            ]
        self.tree = TreeWidget(
            data,
            headers=["Recording / status", "Node", "Output", "File", "Note"],
            parent=self,
            item_counts=False,
            icons={
                label: output_status_icon(status)
                for status, (label, _, _) in OUTPUT_STATUS.items()
            },
        )
        self.tree.view.header().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        layout.addWidget(self.tree, stretch=1)
        if not plan.outputs:
            layout.addWidget(
                QLabel("No saved outputs are planned for the selected inputs.")
            )
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        layout.addWidget(close)
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Prefer showing all columns and some rows of the tree."""
        view = self.tree.view
        columns = sum(
            max(view.sizeHintForColumn(column), view.header().sectionSizeHint(column))
            for column in range(view.model().columnCount())
        )
        hint = super().sizeHint()
        return QSize(max(hint.width(), columns + 80), max(hint.height(), 420))
