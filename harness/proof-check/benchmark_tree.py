#!/usr/bin/env python3
"""Write a git tree that holds a benchmark for run_check.sh, and keep it under a ref.

    benchmark_tree.py NAME DEST=SOURCE [DEST=SOURCE]...

NAME     the tree is kept alive as refs/proof-check/NAME
DEST     path in the tree
SOURCE   local file or directory copied there (.git and __pycache__ are left out)

The repository's index, branches and working tree are not touched. Prints the tree id.
This script decides nothing about a verdict: what a tree holds can be listed with
`git ls-tree -r <tree>`, and every verdict names the tree it was checked against.

Example:
    benchmark_tree.py lrgmin-hard harness/proof-check=harness/proof-check \
        data/custom/lrgmin-hard=data/custom/lrgmin-hard
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REF_PREFIX = "refs/proof-check/"
LEFT_OUT = shutil.ignore_patterns(".git", "__pycache__")
MINIMUM_ARGUMENTS = 2
EXIT_USAGE = 2


def git(arguments: list[str], env: dict[str, str] | None = None) -> str:
    """Run git in the current repository and return its standard output, stripped.

    Args:
        arguments: The git subcommand and its arguments.
        env: The environment of the command; the current one when None.

    Returns:
        The standard output without surrounding whitespace.

    Raises:
        subprocess.CalledProcessError: If git exits with a nonzero status.
    """
    done = subprocess.run(
        ["git", *arguments], env=env, check=True, stdout=subprocess.PIPE
    )

    return done.stdout.decode().strip()


def stage(mapping: dict[str, Path], root: Path) -> None:
    """Copy each source to its destination under root.

    Args:
        mapping: Destination path in the tree -> local file or directory.
        root: The directory that becomes the tree's root.

    Raises:
        OSError: If a source cannot be read or a destination already exists.
    """
    for dest, source in mapping.items():
        target = root / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, ignore=LEFT_OUT, symlinks=True)
        else:
            shutil.copy2(source, target)


def write_tree(mapping: dict[str, Path], name: str) -> str:
    """Write the tree described by mapping and point refs/proof-check/<name> at it.

    Args:
        mapping: Destination path in the tree -> local file or directory.
        name: The name of the ref that keeps the tree.

    Returns:
        The id of the tree.

    Raises:
        OSError: If a source cannot be copied.
        subprocess.CalledProcessError: If git fails.
    """
    git_dir = git(["rev-parse", "--absolute-git-dir"])
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch) / "root"
        root.mkdir()
        stage(mapping, root)
        env = {
            **os.environ,
            "GIT_DIR": git_dir,
            "GIT_WORK_TREE": str(root),
            "GIT_INDEX_FILE": str(Path(scratch) / "index"),
        }
        git(["add", "--force", "--all", "."], env)
        tree = git(["write-tree"], env)

    commit = git(["commit-tree", tree, "-m", f"proof-check benchmark tree: {name}"])
    git(["update-ref", REF_PREFIX + name, commit])

    return tree


def main(arguments: list[str]) -> int:
    """Build the tree named on the command line and print its id.

    Args:
        arguments: The command-line arguments after the program name.

    Returns:
        The exit status: 0, or 2 for a usage error.
    """
    pairs = [word.partition("=") for word in arguments[1:]]
    if len(arguments) < MINIMUM_ARGUMENTS or not all(sep for _, sep, _ in pairs):
        print(__doc__, file=sys.stderr)

        return EXIT_USAGE

    mapping = {dest: Path(source) for dest, _, source in pairs}
    print(write_tree(mapping, arguments[0]))

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
