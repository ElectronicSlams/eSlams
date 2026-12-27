"""Stage exports without deleting inputs or pre-existing output directories."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from eslams.output_lock import _exclusive, output_lock


@contextmanager
def staged_directory(output: Path, *, sources: Sequence[Path] = ()) -> Iterator[Path]:
    """Commit a completed export to a new directory on the same filesystem.

    Existing outputs are deliberately refused. The sibling lock prevents two
    Core exporters from racing to install the same destination. Cleanup owns
    only the lock and temporary directory created by this invocation.
    """
    if output.is_symlink():
        raise ValueError("output directory must not be a symlink")
    destination = output.resolve()
    cwd = Path.cwd().resolve()
    if cwd == destination or cwd.is_relative_to(destination):
        raise ValueError("output directory must not be the working directory or its ancestor")
    if (destination / ".git").exists():
        raise ValueError("output directory must not be a Git checkout")
    for source in sources:
        resolved = source.resolve()
        if destination.is_relative_to(resolved) or resolved.is_relative_to(destination):
            raise ValueError("output directory must be separate from every input path")
    _require_new_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_name(f".{destination.name}.eslams-output.lock")
    with output_lock(lock), tempfile.TemporaryDirectory(
        prefix=f".{destination.name}.eslams-output-", dir=destination.parent
    ) as temporary:
        staged = Path(temporary)
        yield staged
        _require_new_destination(destination)
        staged.rename(destination)


def _require_new_destination(path: Path, *, kind: str = "directory") -> None:
    if path.exists() or path.is_symlink():
        if kind == "file":
            raise FileExistsError(
                f"output file already exists: {path}; pass overwrite=True to replace it "
                "or choose a new output file"
            )
        raise FileExistsError(f"output already exists: {path}; choose a new output directory")


@contextmanager
def regular_input(path: Path) -> Iterator[BinaryIO]:
    """Refuse special files before reading and confirm the opened file."""
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"input must be a regular file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        current = os.fstat(stream.fileno())
        if not stat.S_ISREG(current.st_mode) or not os.path.samestat(info, current):
            raise ValueError(f"input file changed while opening: {path}")
        yield stream


def read_input_text(path: Path) -> str:
    with regular_input(path) as stream:
        return stream.read().decode("utf-8")


def _check_file(path: Path, *, overwrite: bool) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISDIR(info.st_mode):
        raise IsADirectoryError(f"output is a directory: {path}")
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("output file must not be a symlink")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("output must be a regular file with one link")
    if not overwrite:
        _require_new_destination(path, kind="file")
    if not info.st_mode & 0o222:
        raise PermissionError("output file is read-only")
    return info


def _private_parents(parent: Path) -> None:
    missing = []
    while not parent.exists() and parent != parent.parent:
        missing.append(parent)
        parent = parent.parent
    for path in reversed(missing):
        path.mkdir(mode=0o700, exist_ok=True)


@contextmanager
def _file_claim(path: Path, *, overwrite: bool) -> Iterator[os.stat_result | None]:
    guard = path.with_name(f".{path.name}.eslams-output.lock")
    with output_lock(guard):
        prior = _check_file(path, overwrite=overwrite)
        if prior is None or sys.platform == "win32":
            # On Windows the open destination itself would prevent replacement.
            yield prior
            return
        # Cooperate with POSIX clients that lock the current file as well.
        with regular_input(path) as current:
            _exclusive(current.fileno())
            if not os.path.samestat(prior, os.fstat(current.fileno())):
                raise FileExistsError("output file changed during acquisition")
            yield prior


@contextmanager
def staged_file(
    output: Path, *, overwrite: bool = False, sources: Sequence[Path] = ()
) -> Iterator[Path]:
    """Yield an owned temporary file and install it only after successful writing."""
    if output.is_symlink():
        raise ValueError("output file must not be a symlink")
    destination = output.resolve()
    for source in sources:
        resolved = source.resolve()
        if destination == resolved or (resolved.is_dir() and destination.is_relative_to(resolved)):
            raise ValueError("output file must be separate from every input path")
        if destination.exists() and resolved.exists() and destination.samefile(resolved):
            raise ValueError("output file must not alias an input file")
    if destination.name.endswith(".eslams-output.lock"):
        raise ValueError("output file must not replace an output guard")
    _check_file(destination, overwrite=overwrite)
    _private_parents(destination.parent)
    with _file_claim(destination, overwrite=overwrite) as prior:
        descriptor, name = tempfile.mkstemp(prefix=".eslams-output-", dir=destination.parent)
        os.close(descriptor)
        temporary = Path(name)
        try:
            yield temporary
            with temporary.open("r+b") as stream:
                os.fsync(stream.fileno())
            current = _check_file(destination, overwrite=overwrite)
            if prior is None:
                # An atomic link never replaces a newly appeared destination.
                os.link(temporary, destination)
            elif current is None or not os.path.samestat(prior, current):
                raise FileExistsError("output file changed during write")
            else:
                os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)


def write_text_file(
    output: Path, text: str, *, overwrite: bool = False, sources: Sequence[Path] = ()
) -> Path:
    """Install complete UTF-8/LF text, refusing input aliases and implicit overwrite."""
    with staged_file(output, overwrite=overwrite, sources=sources) as temporary, \
            temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    return output.resolve()
