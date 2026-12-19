"""Bind relative file names to the working directory at an operation's entry."""
from __future__ import annotations

from pathlib import Path


def capture_paths(*paths: Path) -> tuple[Path, ...]:
    if all(path.is_absolute() for path in paths):
        return paths
    try:
        cwd = Path.cwd()
    except FileNotFoundError as error:
        raise ValueError("current working directory is unavailable. Use absolute paths.") from error
    return tuple(cwd / path if not path.is_absolute() else path for path in paths)


def contains_working_directory(destination: Path) -> bool:
    """Retain the live directory guard when an absolute destination is available."""
    try:
        cwd = Path.cwd()
    except FileNotFoundError:
        # A removed directory is unreachable from the current filesystem tree.
        if not destination.is_absolute():
            raise
        return False
    return cwd.resolve().is_relative_to(destination.resolve())
