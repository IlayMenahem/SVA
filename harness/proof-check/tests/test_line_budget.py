"""The code a reader must check to trust a verdict stays under the line budget."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
LINE_BUDGET = 250
TRUSTED_FILES = (
    "harness/proof-check/check.tcl",
    "harness/proof-check/run_check.sh",
    "harness/proof-check/remote_check.sh",
    "harness/proof-check/setup_lrgmin.tcl",
    "harness/riscv-formal/common.tcl",
)


def docstring_lines(source: str) -> set[int]:
    """The line numbers that belong to docstrings in Python source.

    Args:
        source: The text of a Python module.

    Returns:
        The 1-based numbers of every line of a module, class or function docstring.

    Example:
        >>> sorted(docstring_lines('def f():\\n    "doc"\\n    return 1\\n'))
        [2]
    """
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    lines: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, owners)
            and ast.get_docstring(node, clean=False) is not None
        ):
            first = node.body[0]
            lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))

    return lines


def code_lines(path: Path) -> int:
    """Count the lines of a Tcl, shell or Python file that are code.

    Args:
        path: The file to count.

    Returns:
        The number of lines that are not blank, not a comment and not in a docstring.
    """
    source = path.read_text()
    docs = docstring_lines(source) if path.suffix == ".py" else set()
    numbered = enumerate(source.splitlines(), start=1)

    return sum(
        1
        for number, line in numbered
        if number not in docs and line.strip() and not line.lstrip().startswith("#")
    )


class LineBudgetTest(unittest.TestCase):
    def test_trusted_code_fits_the_budget(self) -> None:
        counts = {name: code_lines(REPO / name) for name in TRUSTED_FILES}

        self.assertLess(sum(counts.values()), LINE_BUDGET, counts)


if __name__ == "__main__":
    unittest.main()
