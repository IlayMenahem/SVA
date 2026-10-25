"""Run the documentation examples of the bundled scripts as tests."""

from __future__ import annotations

import doctest
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import ledger
import proof_io
import record_run
import validate_proof


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Add every script module's docstring examples to the test suite.

    Args:
        loader: The unittest loader; unused.
        tests: The tests unittest already found in this module.
        pattern: The discovery pattern; unused.

    Returns:
        The tests, extended with one doctest suite per script module.
    """
    modules = (proof_io, ledger, validate_proof, record_run)
    tests.addTests(doctest.DocTestSuite(module) for module in modules)
    return tests
