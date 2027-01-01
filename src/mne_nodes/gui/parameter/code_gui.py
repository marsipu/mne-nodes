import ast
from typing import Any

from qtpy.QtWidgets import QVBoxLayout

from mne_nodes.gui.code_editor import CodeEditor

from .param import Param


class CodeGui(Param):
    """Parameter GUI for Python code, which is stored as text and not run."""

    data_type = str
    wide = True

    def __init__(self, **kwargs: Any):
        super().__init__(**{**kwargs, "show_title": False})
        self.editor = CodeEditor(line_numbers=True)
        self.editor.setMinimumSize(360, 160)
        self.editor.textChanged.connect(self._on_widget_changed)
        layout = QVBoxLayout()
        layout.addWidget(self.editor)
        self.init_ui(layout)

    def _set_widget_value(self, value):
        if self.editor.toPlainText() != value:
            self.editor.setPlainText(value)
        try:
            ast.parse(value)
        except (SyntaxError, ValueError) as error:
            line = getattr(error, "lineno", None) or 1
            self.editor.set_problem(line, f"{type(error).__name__}: {error}")
        else:
            self.editor.clear_problem()

    def _get_widget_value(self):
        return self.editor.toPlainText()
