import builtins
import keyword
from typing import ClassVar

import darkdetect
from qtpy.QtCore import QEvent, QRect, QRegularExpression, QSize, Qt, Signal
from qtpy.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPalette,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from qtpy.QtWidgets import QPlainTextEdit, QTextEdit, QToolTip, QWidget

from mne_nodes.backend.settings import Settings
from mne_nodes.backend.traceback_parts import traceback_parts
from mne_nodes.gui.gui_theme import code_font, theme_color

# Color palettes for the syntax highlighter, inspired by common editor themes.
HIGHLIGHT_COLORS = {
    "light": {
        "keyword": "#0000ff",
        "builtin": "#267f99",
        "self": "#7f0055",
        "decorator": "#af00db",
        "definition": "#795e26",
        "number": "#098658",
        "string": "#a31515",
        "comment": "#008000",
        "current_line": "#e8f2ff",
        "error_line": "#ffd6d6",
        "warning_line": "#fff4ce",
    },
    "dark": {
        "keyword": "#569cd6",
        "builtin": "#4ec9b0",
        "self": "#c586c0",
        "decorator": "#dcdcaa",
        "definition": "#dcdcaa",
        "number": "#b5cea8",
        "string": "#ce9178",
        "comment": "#6a9955",
        "current_line": "#2a2d3a",
        "error_line": "#5a2a2a",
        "warning_line": "#4d4420",
    },
}


def resolve_theme(theme=None):
    """Resolve *theme* (``"light"``/``"dark"``/``"auto"``/``None``) to an actual theme."""
    if theme is None:
        theme = Settings().get("app_theme")
    if theme not in ("light", "dark"):
        try:
            detected = darkdetect.theme()
        except Exception:  # noqa: BLE001 - fall back to light theme on any failure
            detected = None
        theme = (detected or "light").lower()
        if theme not in ("light", "dark"):
            theme = "light"
    return theme


class PythonHighlighter(QSyntaxHighlighter):
    """Python syntax highlighter with a light and a dark color scheme."""

    _STATE_NONE = -1
    _STATE_TRIPLE_SINGLE = 1
    _STATE_TRIPLE_DOUBLE = 2

    _TRIPLE_SINGLE_RE = QRegularExpression(r"'''")
    _TRIPLE_DOUBLE_RE = QRegularExpression(r'"""')

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)
        self.colors = HIGHLIGHT_COLORS[resolve_theme(theme)]
        self._rules = []
        self._string_format = None
        self._build_rules()

    def set_theme(self, theme):
        """Switch the highlighter to *theme* (``"light"`` or ``"dark"``) and rehighlight."""
        self.colors = HIGHLIGHT_COLORS[resolve_theme(theme)]
        self._build_rules()
        self.rehighlight()

    def _format(self, color_key, bold=False, italic=False):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(self.colors[color_key]))
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        if italic:
            fmt.setFontItalic(True)
        return fmt

    def _build_rules(self):
        self._rules = []

        keyword_fmt = self._format("keyword", bold=True)
        for word in [*keyword.kwlist, "match", "case"]:
            self._rules.append((QRegularExpression(rf"\b{word}\b"), keyword_fmt, 0))

        builtin_fmt = self._format("builtin")
        builtin_names = sorted(
            name for name in dir(builtins) if not name.startswith("_")
        )
        for name in builtin_names:
            self._rules.append((QRegularExpression(rf"\b{name}\b"), builtin_fmt, 0))

        self_fmt = self._format("self", italic=True)
        self._rules.append((QRegularExpression(r"\b(self|cls)\b"), self_fmt, 0))

        decorator_fmt = self._format("decorator")
        self._rules.append((QRegularExpression(r"@\w+(\.\w+)*"), decorator_fmt, 0))

        definition_fmt = self._format("definition", bold=True)
        self._rules.append((QRegularExpression(r"\bdef\s+(\w+)"), definition_fmt, 1))
        self._rules.append((QRegularExpression(r"\bclass\s+(\w+)"), definition_fmt, 1))

        number_fmt = self._format("number")
        self._rules.append(
            (
                QRegularExpression(
                    r"\b0[xX][0-9A-Fa-f_]+\b|\b0[bB][01_]+\b|\b0[oO][0-7_]+\b|"
                    r"\b\d[\d_]*(\.\d[\d_]*)?([eE][+-]?\d+)?[jJ]?\b"
                ),
                number_fmt,
                0,
            )
        )

        string_fmt = self._format("string")
        self._string_format = string_fmt
        self._rules.append(
            (
                QRegularExpression(
                    r'(?i)[rbfu]{0,2}"(?:\\.|[^"\\])*"|[rbfu]{0,2}\'(?:\\.|[^\'\\])*\''
                ),
                string_fmt,
                0,
            )
        )

        # Comments last so they overwrite anything matched inside them.
        comment_fmt = self._format("comment", italic=True)
        self._rules.append((QRegularExpression(r"#[^\n]*"), comment_fmt, 0))

    def highlightBlock(self, text):
        for pattern, fmt, group in self._rules:
            it = pattern.globalMatch(text)
            while it.hasNext():
                match = it.next()
                start = match.capturedStart(group)
                length = match.capturedLength(group)
                if start >= 0 and length > 0:
                    self.setFormat(start, length, fmt)

        self.setCurrentBlockState(self._STATE_NONE)
        in_multiline = self._match_multiline(
            text, self._TRIPLE_DOUBLE_RE, self._STATE_TRIPLE_DOUBLE
        )
        if not in_multiline:
            self._match_multiline(
                text, self._TRIPLE_SINGLE_RE, self._STATE_TRIPLE_SINGLE
            )

    def _match_multiline(self, text, delimiter, state):
        if self.previousBlockState() == state:
            start = 0
            skip = 0
        else:
            match = delimiter.match(text)
            start = match.capturedStart()
            skip = match.capturedLength()

        while start >= 0:
            match = delimiter.match(text, start + skip)
            end = match.capturedStart()
            if end == -1:
                self.setCurrentBlockState(state)
                length = len(text) - start
            else:
                length = end - start + match.capturedLength()
            self.setFormat(start, length, self._string_format)
            next_match = delimiter.match(text, start + length)
            start = next_match.capturedStart()
            skip = next_match.capturedLength()

        return self.currentBlockState() == state


class TracebackHighlighter(PythonHighlighter):
    """Highlights the files, lines, code and message of a Python traceback."""

    _COLORS: ClassVar = {
        "file": "string",
        "line": "number",
        "function": "definition",
        "header": "comment",
    }

    def highlightBlock(self, text):
        parts = traceback_parts(text)
        if not parts:
            super().highlightBlock(text)
        # Code is only shown in part, so strings don't continue in the next line.
        self.setCurrentBlockState(self._STATE_NONE)
        for start, end, kind in parts:
            if kind in self._COLORS:
                fmt = self._format(self._COLORS[kind])
            else:
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(theme_color("danger")))
                if kind == "error":
                    fmt.setFontWeight(QFont.Weight.Bold)
            self.setFormat(start, end - start, fmt)


class _LineNumberArea(QWidget):
    """The margin of a :class:`CodeEditor` showing its line numbers."""

    def __init__(self, editor: "CodeEditor"):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.line_number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)


class CodeEditor(QPlainTextEdit):
    """A ``QPlainTextEdit`` with Python syntax highlighting and problem markers.

    Parameters
    ----------
    parent : QWidget | None
        The parent widget.
    theme : str | None
        ``"light"``, ``"dark"`` or ``None``/``"auto"`` to follow the application theme.
    line_numbers : bool
        Whether to show line numbers on the left side.
    """

    editingFinished = Signal()

    def __init__(self, parent=None, theme=None, line_numbers=False):
        super().__init__(parent)
        self._line_number_area = _LineNumberArea(self) if line_numbers else None
        self._first_line_number = 1
        self.setFont(code_font(12))
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self.highlighter = PythonHighlighter(self.document(), theme=theme)
        # Messages by line, each with whether it is an error
        self._problems: dict[int, list[tuple[bool, str]]] = {}
        self._focus_text = None
        self.cursorPositionChanged.connect(self._update_extra_selections)
        self._update_extra_selections()
        if self._line_number_area is not None:
            self.blockCountChanged.connect(self._update_line_number_width)
            self.updateRequest.connect(self._update_line_numbers)
            self._update_line_number_width()

    def line_number_width(self) -> int:
        """Return the width of the line number margin."""
        digits = len(str(self.blockCount() + self._first_line_number - 1))
        return 10 + self.fontMetrics().horizontalAdvance("9") * digits

    def set_first_line_number(self, number: int):
        """Number the lines from *number*, e.g. for a section of a file."""
        self._first_line_number = number
        if self._line_number_area is not None:
            self._update_line_number_width()
            self._line_number_area.update()

    def _update_line_number_width(self, *_args):
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _update_line_numbers(self, rect, dy):
        area = self._line_number_area
        if dy:
            area.scroll(0, dy)
        else:
            area.update(0, rect.y(), area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_line_number_width()

    def changeEvent(self, event):
        super().changeEvent(event)
        # Qt can send events before __init__ created the line number area.
        if (
            getattr(self, "_line_number_area", None) is not None
            and event.type() == QEvent.Type.FontChange
        ):
            self._update_line_number_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_line_number_area", None) is not None:
            rect = self.contentsRect()
            self._line_number_area.setGeometry(
                QRect(rect.left(), rect.top(), self.line_number_width(), rect.height())
            )

    def paint_line_numbers(self, event):
        """Paint the numbers of the visible lines into the line number margin."""
        area = self._line_number_area
        painter = QPainter(area)
        painter.fillRect(event.rect(), self.palette().color(QPalette.ColorRole.Window))
        painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
        block = self.firstVisibleBlock()
        top = round(
            self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        )
        height = self.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            bottom = top + round(self.blockBoundingRect(block).height())
            if block.isVisible() and bottom >= event.rect().top():
                painter.drawText(
                    0,
                    top,
                    area.width() - 5,
                    height,
                    Qt.AlignmentFlag.AlignRight,
                    str(block.blockNumber() + self._first_line_number),
                )
            block = block.next()
            top = bottom
        painter.end()

    def go_to_line(self, lineno: int):
        """Move the cursor to *lineno* (1-indexed) and show it at the top."""
        block = self.document().findBlockByNumber(max(lineno - 1, 0))
        self.setTextCursor(QTextCursor(block))
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(min(block.firstLineNumber(), scrollbar.maximum()))

    def set_theme(self, theme):
        """Switch the syntax highlighting to *theme* (``"light"`` or ``"dark"``)."""
        self.highlighter.set_theme(theme)
        self._update_extra_selections()

    def set_problems(self, problems):
        """Mark lines with errors or warnings, shown as tooltips of the lines.

        *problems* holds ``(lineno, message, error)`` tuples, *lineno* 1-indexed.
        """
        self._problems = {}
        for lineno, message, error in problems:
            self._problems.setdefault(lineno, []).append((error, message))
        self._update_extra_selections()

    def set_problem(self, lineno, message=""):
        """Mark *lineno* (1-indexed) as containing an error described by *message*."""
        self.set_problems([] if lineno is None else [(lineno, message, True)])

    def clear_problem(self):
        """Clear all problem markers."""
        self.set_problems([])

    def keyPressEvent(self, event):
        """Start a new line at the indentation of the current one."""
        if self.isReadOnly() or event.key() not in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            super().keyPressEvent(event)
            return
        cursor = self.textCursor()
        before = cursor.block().text()[: cursor.positionInBlock()]
        indent = before[: len(before) - len(before.lstrip())]
        # Indent the body of a block, e.g. of "def" or "if".
        if before.rstrip().endswith(":"):
            indent += "\t" if "\t" in indent else "    "
        cursor.insertText("\n" + indent)
        self.ensureCursorVisible()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip and self._problems:
            line = self.cursorForPosition(event.pos()).blockNumber() + 1
            if line in self._problems:
                text = "\n".join(message for _, message in self._problems[line])
                QToolTip.showText(event.globalPos(), text, self.viewport())
                return True
        return super().viewportEvent(event)

    def _update_extra_selections(self):
        selections = []
        colors = self.highlighter.colors

        current_selection = QTextEdit.ExtraSelection()
        current_selection.format.setBackground(QColor(colors["current_line"]))
        current_selection.format.setProperty(
            QTextFormat.Property.FullWidthSelection, True
        )
        current_selection.cursor = self.textCursor()
        current_selection.cursor.clearSelection()
        selections.append(current_selection)

        for lineno, problems in self._problems.items():
            block = self.document().findBlockByNumber(lineno - 1)
            if not block.isValid():
                continue
            error = any(is_error for is_error, _ in problems)
            problem_selection = QTextEdit.ExtraSelection()
            problem_selection.format.setBackground(
                QColor(colors["error_line" if error else "warning_line"])
            )
            problem_selection.format.setProperty(
                QTextFormat.Property.FullWidthSelection, True
            )
            problem_selection.cursor = QTextCursor(block)
            selections.append(problem_selection)

        self.setExtraSelections(selections)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._focus_text = self.toPlainText()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.toPlainText() != self._focus_text:
            self.editingFinished.emit()
