"""Static checks of Python code, e.g. of plugins edited in the application."""

import ast
from dataclasses import dataclass

from pyflakes import messages
from pyflakes.checker import Checker

# Findings that fail when the code runs. Other findings only hint at mistakes.
ERROR_MESSAGES = (
    messages.UndefinedName,
    messages.UndefinedLocal,
    messages.UndefinedExport,
)


@dataclass(frozen=True)
class CodeProblem:
    """A problem found in a line (1-indexed) of the checked code.

    Errors fail when the code runs, syntax errors already when it is loaded.
    """

    lineno: int
    message: str
    error: bool
    syntax: bool = False


def check_python_code(code: str, filename: str = "<plugin>") -> list[CodeProblem]:
    """Find syntax errors, undefined names and likely mistakes without running code.

    A syntax error is the only problem returned, as the code cannot be analyzed
    further.
    """
    try:
        # Compiling also finds errors the parser accepts, e.g. return outside
        # of a function. Nothing is executed.
        compile(code, filename, "exec", dont_inherit=True)
    except SyntaxError as error:
        return [CodeProblem(error.lineno or 1, error.msg, True, syntax=True)]
    checker = Checker(ast.parse(code, filename=filename), filename=filename)
    problems = [
        CodeProblem(
            message.lineno,
            message.message % message.message_args,
            isinstance(message, ERROR_MESSAGES),
        )
        for message in checker.messages
    ]
    return sorted(problems, key=lambda problem: (problem.lineno, not problem.error))
