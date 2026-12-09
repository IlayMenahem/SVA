"""Shared helpers of the proof-check tests."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CHECKER = "harness/proof-check"

sys.path.insert(0, str(REPO / CHECKER))
from batch import Job, run_batch, split_output, write_batch
from benchmark_tree import write_tree

TEST_REF = "test"
__all__ = ["Job", "split_output", "write_batch"]


def tree_of(paths: list[str]) -> str:
    """Write a git tree that holds the working-tree files under the given paths.

    Args:
        paths: Paths relative to the repository root; each keeps its path in the tree.

    Returns:
        The id of the new tree, kept as refs/proof-check/test.

    Raises:
        subprocess.CalledProcessError: If git fails.
    """
    return write_tree({path: REPO / path for path in paths}, TEST_REF)


def run_checks(host: str, tree: str, jobs: Sequence[Job]) -> list[str]:
    """Check a batch with run_check.sh and return what it printed for each job."""
    return run_batch(host, tree, jobs, REPO)
