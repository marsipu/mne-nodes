"""Find the parts of a traceback that are colored in consoles and dialogs."""

import re

_FILE = re.compile(
    r'\s*File "(?P<file>.+)", line (?P<line>\d+)(?:, in (?P<function>.+))?$'
)
_MARKS = re.compile(r"\s*(?P<marks>[~^]*\^[~^]*)\s*$")
_HEADERS = (
    "Traceback (most recent call last)",
    "During handling of the above exception",
    "The above exception was the direct cause",
)


def traceback_parts(line: str) -> list[tuple[int, int, str]]:
    """Return the start, end and kind of the parts of a line of a traceback.

    The kinds are ``"file"``, ``"line"``, ``"function"``, ``"marks"`` below the code,
    ``"header"`` and ``"error"``. Lines of code have none.
    """
    if match := _FILE.match(line) or _MARKS.match(line):
        return [(*match.span(kind), kind) for kind in match.groupdict() if match[kind]]
    if line.startswith(_HEADERS):
        return [(0, len(line), "header")]
    if line.strip() and not line[0].isspace():
        return [(0, len(line), "error")]
    return []
