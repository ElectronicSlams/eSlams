"""Copy bounded artifact inputs once before validating or projecting them."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from eslams.zip_extract import DEFAULT_ARCHIVE_LIMITS, portable_member_path

_WINDOWS = os.name == "nt"
_READ = (
    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NONBLOCK", 0)
)
_DIRECTORY = _READ | getattr(os, "O_DIRECTORY", 0)
_RELATIVE = (
    os.open in os.supports_dir_fd and os.scandir in os.supports_fd
    and os.stat in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW")
)


@dataclass(frozen=True)
class ArtifactSnapshot:
    """One private copy, held only for the duration of a read operation."""

    original: Path
    root: Path
    source: Path


ArtifactSource = Path | ArtifactSnapshot


class SnapshotError(ValueError):
    """An expanded tree cannot supply a stable regular-file inventory."""


class DirectoryReplaced(SnapshotError):
    """An expanded artifact was exchanged for a different generation."""


class _ChangedDuringCopy(SnapshotError):
    """An entry no longer matches its original descriptor or metadata."""


def _same(
    before: os.stat_result, after: os.stat_result, *, path_and_handle: bool = False,
) -> None:
    # On Windows the path API can expose creation time in st_ctime while
    # fstat reports change time. Executable suffix bits are path-specific too.
    # Compare those fields within each API on both sides of the copy.
    mixed = path_and_handle and _WINDOWS
    if (
        not os.path.samestat(before, after)
        or before.st_size != after.st_size
        or stat.S_IFMT(before.st_mode) != stat.S_IFMT(after.st_mode)
        or before.st_mtime_ns != after.st_mtime_ns
        or (not mixed and before.st_mode != after.st_mode)
        or (not mixed and before.st_ctime_ns != after.st_ctime_ns)
    ):
        raise _ChangedDuringCopy("artifact changed during snapshot")


def _require_regular(info: os.stat_result, *, directory: bool = False) -> None:
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise SnapshotError("artifact members must be regular files or directories, never symlinks")


@dataclass(frozen=True)
class _Entry:
    path: Path
    info: os.stat_result
    parent: int | None = None
    ancestors: tuple[_Entry, ...] = ()

    def confirm(self) -> None:
        if self.parent is not None:
            _same(self.info, os.stat(self.path.name, dir_fd=self.parent, follow_symlinks=False))
        else:
            # Path-only platforms also recheck each parent before reading bytes.
            for directory in self.ancestors:
                _same(directory.info, directory.path.lstat())
            _same(self.info, self.path.lstat())

    @contextmanager
    def descriptor(self, *, directory: bool = False) -> Iterator[int]:
        _require_regular(self.info, directory=directory)
        flags = _DIRECTORY if directory else _READ
        if self.parent is None:
            fd = os.open(self.path, flags)
        else:
            fd = os.open(self.path.name, flags, dir_fd=self.parent)
        try:
            opened = os.fstat(fd)
            _same(self.info, opened, path_and_handle=True)
            self.confirm()
            yield fd
            _same(opened, os.fstat(fd))
            self.confirm()
        finally:
            os.close(fd)

    def copy_to(self, target: Path, limit: int) -> None:
        remaining = self.info.st_size
        if remaining > limit:
            raise SnapshotError("artifact exceeds the snapshot byte limit")
        with self.descriptor() as descriptor:
            target.touch(mode=0o600, exist_ok=False)
            with target.open("wb") as stream:
                while remaining:
                    block = os.read(descriptor, min(remaining, 64 * 1024))
                    if not block:
                        raise _ChangedDuringCopy("artifact changed during snapshot")
                    stream.write(block)
                    remaining -= len(block)
                if os.read(descriptor, 1):
                    raise _ChangedDuringCopy("artifact changed during snapshot")


def copy_archive(source: Path, destination: Path) -> None:
    entry = _Entry(source, source.lstat())
    if entry.info.st_size > DEFAULT_ARCHIVE_LIMITS.archive_bytes:
        raise ValueError("artifact archive exceeds the compressed-byte limit")
    entry.copy_to(destination, DEFAULT_ARCHIVE_LIMITS.archive_bytes)


def copy_expanded(source: Path, destination: Path, initial: os.stat_result) -> None:
    """Walk real directories and copy files through checked open descriptors."""
    limits = DEFAULT_ARCHIVE_LIMITS
    count = total = 0

    def visit(directory: _Entry, target: Path, parent: int | None) -> None:
        nonlocal count, total
        directory.confirm()
        with os.scandir(parent if parent is not None else directory.path) as entries:
            for entry in entries:
                count += 1
                if count > limits.members:
                    raise SnapshotError("artifact exceeds the member-count limit")
                path = directory.path / entry.name
                relative = path.relative_to(source).as_posix()
                portable_member_path(relative)
                info = (os.stat(entry.name, dir_fd=parent, follow_symlinks=False)
                        if parent is not None else path.lstat())
                member = _Entry(path, info, parent, directory.ancestors + (directory,))
                output = target / entry.name
                if stat.S_ISDIR(info.st_mode):
                    _require_regular(info, directory=True)
                    output.mkdir(mode=0o700)
                    if _RELATIVE:
                        with member.descriptor(directory=True) as child:
                            visit(member, output, child)
                    else:
                        visit(member, output, None)
                else:
                    _require_regular(info)
                    if info.st_nlink != 1:
                        raise SnapshotError("artifact member must be a single-link regular file")
                    total += info.st_size
                    if total > limits.total_bytes:
                        raise SnapshotError("artifact exceeds the total byte limit")
                    member.copy_to(output, limits.member_bytes)
        directory.confirm()

    root = _Entry(source, initial)
    _require_regular(root.info, directory=True)
    try:
        if _RELATIVE:
            with root.descriptor(directory=True) as fd:
                visit(root, destination, fd)
        else:
            visit(root, destination, None)
    except (FileNotFoundError, _ChangedDuringCopy) as exc:
        # A normal overwrite can displace the entire tree while a member is
        # being read. An edit within the same directory is still an error.
        try:
            current = source.lstat()
        except FileNotFoundError:
            current = None
        if current is None or (
            stat.S_ISDIR(current.st_mode) and not os.path.samestat(initial, current)
        ):
            raise DirectoryReplaced("expanded artifact replaced during snapshot") from exc
        raise
    except (ValueError, RecursionError) as exc:
        raise SnapshotError(str(exc)) from exc
