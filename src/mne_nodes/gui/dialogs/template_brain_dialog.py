"""Dialog to assign a template brain to participants."""

from qtpy.QtCore import QSize, Signal
from qtpy.QtWidgets import (
    QComboBox,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from mne_nodes.backend.exception_handling import ExceptionTuple, gui_error
from mne_nodes.backend.template_brain import (
    FSAVERAGE,
    ParticipantBrains,
    fetch_fsaverage,
    fsaverage_is_unreadable,
)
from mne_nodes.gui.background_task import BackgroundTask
from mne_nodes.gui.base_dialog import BaseDialog
from mne_nodes.gui.dialogs import ErrorDialog
from mne_nodes.gui.dialogs.user_interaction import ask_user, raise_user_attention
from mne_nodes.gui.gui_utils import DIALOG_MAX_SCREEN_SHARE, fit_to_window
from mne_nodes.gui.widgets.list_widgets import CheckList


def _participant_text(participant: ParticipantBrains) -> str:
    """Describe the recordings and the current brains of a participant."""
    count = len(participant.assignments)
    default = f"{participant.own} (own)" if participant.own else "no brain"
    brains = sorted(
        {
            default if name in (None, "", participant.own) else name
            for name in participant.assignments.values()
        }
    )
    text = ", ".join(brains)
    if participant.unresolved and brains != ["no brain"]:
        text += ", not available for all recordings"
    recordings = "recording" if count == 1 else "recordings"
    return f"sub-{participant.label} ({count} {recordings}): {text}"


class TemplateBrainDialog(BaseDialog):
    """Assign a brain to all recordings of participants."""

    close_button = False
    # Emits what was done
    assigned = Signal(str)

    def __init__(
        self, controller, participants: list[ParticipantBrains], parent=None
    ) -> None:
        super().__init__(parent)
        self.ct = controller
        self.available = controller.get_datatype_items("subject")
        self.participants = {_participant_text(p): p for p in participants}
        self.checked = [text for text, p in self.participants.items() if p.unresolved]
        self.setWindowTitle("Assign template brain")
        layout = QVBoxLayout(self)
        description = QLabel(
            "Use another brain for participants, e.g. if they have no FreeSurfer "
            "reconstruction of their own. Source locations are then less accurate. "
            "An own reconstruction is kept and used again if you remove the "
            "assignment."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        brains = QHBoxLayout()
        brains.addWidget(QLabel("Brain to assign:"))
        self.brain = QComboBox()
        self.needs_fsaverage = FSAVERAGE not in self.available
        text = f"{FSAVERAGE} (will be downloaded)" if self.needs_fsaverage else ""
        self.brain.addItem(text or FSAVERAGE, FSAVERAGE)
        for name in self.available:
            if name != FSAVERAGE:
                self.brain.addItem(name, name)
        self.brain.addItem("None (remove the assignment)", None)
        brains.addWidget(self.brain, 1)
        layout.addLayout(brains)
        self.download = QLabel(
            "fsaverage needs about 760 MB. It is downloaded, unless MNE-Python already "
            "did, and copied into the FreeSurfer subjects directory of this dataset. "
            "This can't be interrupted."
        )
        self.download.setWordWrap(True)
        layout.addWidget(self.download)
        self.list = CheckList(
            list(self.participants), self.checked, title="Participants"
        )
        self.list.checkedChanged.connect(self._update_widgets)
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.assign_button = QPushButton("Assign")
        buttons.addButton(self.assign_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.assign)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.brain.currentIndexChanged.connect(self._update_widgets)
        self._update_widgets()
        self.resize(fit_to_window(self, DIALOG_MAX_SCREEN_SHARE))

    def sizeHint(self) -> QSize:
        """Leave space for the list of participants."""
        return super().sizeHint().expandedTo(QSize(560, 460))

    def _update_widgets(self, _changed=None) -> None:
        brain = self.brain.currentData()
        self.download.setVisible(self.needs_fsaverage and brain == FSAVERAGE)
        self.assign_button.setText("Remove" if brain is None else "Assign")
        self.assign_button.setEnabled(bool(self.checked))

    def assign(self) -> None:
        """Assign the brain to the checked participants."""
        brain = self.brain.currentData()
        participants = [self.participants[text] for text in self.checked]
        if not self._confirm_trans(participants, brain):
            return
        if brain is not None and not self._provide(brain):
            return
        recordings = [name for p in participants for name in p.assignments]
        with gui_error():
            self.ct.assign_subject(recordings, brain)
            self.accept()
            self.assigned.emit(
                f"Removed the assignments of {len(recordings)} recording(s)."
                if brain is None
                else f"Assigned {brain} to {len(recordings)} recording(s). This "
                "does not create transformations: next, run Automatic coregistration "
                "for each group."
            )

    def _confirm_trans(
        self, participants: list[ParticipantBrains], brain: str | None
    ) -> bool:
        """Warn about transformations that belong to another brain."""
        outdated = [
            f"sub-{p.label}"
            for p in participants
            if p.has_trans
            # Without any brain, the transformation is not used.
            and (brain or p.own)
            and {name or p.own for name in p.assignments.values()} != {brain or p.own}
        ]
        return not outdated or bool(
            ask_user(
                "These participants already have a transformation, which was made for "
                f"another MRI and is wrong for {brain or 'their own'}: "
                f"{', '.join(outdated)}.\n\n"
                "It is not deleted. Run the coregistration again for these "
                "participants before using it. Change the brain now?",
                parent=self,
            )
        )

    def _provide(self, brain: str) -> bool:
        """Copy fsaverage into the dataset if necessary, return if it worked."""
        if brain != FSAVERAGE or not self.needs_fsaverage:
            return True
        with gui_error():
            subjects_dir = self.ct.ensure_subjects_dir()
            if fsaverage_is_unreadable(subjects_dir):
                raise_user_attention(
                    f"{subjects_dir / FSAVERAGE} exists, but can't be used as a "
                    "FreeSurfer subject. It may be a link created by FreeSurfer in "
                    "WSL, which Windows can't read. Replace it with a copy of the "
                    "folder it links to, or remove it, and try again.",
                    parent=self,
                )
                return False
            result = BackgroundTask(
                self,
                fetch_fsaverage,
                title="Getting fsaverage",
                dialog=True,
                subjects_dir=subjects_dir,
            ).wait()
            if not isinstance(result, ExceptionTuple):
                return True
            # Without a connection or enough space, which is no bug.
            if isinstance(result[1], OSError):
                raise_user_attention(
                    "fsaverage could not be downloaded or copied. Check the internet "
                    "connection and the free disk space. No brain was assigned.\n\n"
                    f"{result[1]}",
                    parent=self,
                )
            else:
                ErrorDialog(result, parent=self).exec()
        return False
