"""Local path helpers shared by the uploader and the manifest builder."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

SKIPPED_NAMES = frozenset({"jgproj", "__pycache__", ".DS_Store", ".git"})


def walk_files(path: Path) -> list[Path]:
    """path itself if it is not a directory, else every file below it, sorted, skipping
    prover projects, caches and VCS metadata."""
    if not path.is_dir():
        return [path]
    files: list[Path] = []
    for root, dirs, names in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_NAMES)
        files += [
            Path(root) / name for name in sorted(names) if name not in SKIPPED_NAMES
        ]
    return files


def display_path(path: Path, cwd: Path) -> str:
    """Path relative to cwd when it lies below cwd, else absolute."""
    absolute = path if path.is_absolute() else cwd / path
    try:
        return absolute.relative_to(cwd).as_posix()
    except ValueError:
        return absolute.as_posix()


def require_relative(path: str) -> str:
    """A path that stays inside the directory it is relative to, in POSIX form."""
    posix = PurePosixPath(path)
    if posix.is_absolute() or ".." in posix.parts or not posix.parts:
        raise ValueError(
            f"path must be relative and inside the working directory: {path}"
        )
    return posix.as_posix()


def confined(path: str | Path, cwd: Path) -> Path:
    """A local path with its symlinks followed, checked to lie inside cwd.

    jgu may run outside an agent's sandbox, so it must never read or write a file that the
    agent could not reach itself: every local path it is given goes through this check.

    Args:
        path: A path, absolute or relative to cwd.
        cwd: The directory jgu was started in.

    Returns:
        The resolved path.

    Raises:
        ValueError: If the resolved path is neither cwd nor below it.
    """
    root = cwd.resolve()
    resolved = (root / path).resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"path leaves the working directory: {path}")

    return resolved
