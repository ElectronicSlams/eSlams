"""Create private archive members while holding their parent directories."""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import BinaryIO

_RELATIVE_IO = (
    os.open in os.supports_dir_fd and os.mkdir in os.supports_dir_fd
    and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
)
_DIRECTORY = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_CREATE = (
    os.O_WRONLY | os.O_CREAT | os.O_EXCL
    | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
)


@contextmanager
def _windows_directory(path: Path) -> Iterator[None]:
    """Keep a real directory open without sharing delete/rename access."""
    if sys.platform != "win32":
        raise OSError("archive extraction requires directory-relative file creation")
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    # FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING,
    # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(str(path), 0x80, 3, None, 3, 0x02000000 | 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = path.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("archive extraction requires a real directory")
        yield
    finally:
        close(handle)


@contextmanager
def extraction_root(path: Path) -> Iterator[int | None]:
    """Open the destination once and hold it through the last write."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if _RELATIVE_IO:
        root = os.open(path, _DIRECTORY)
        try:
            yield root
        finally:
            os.close(root)
    else:
        with _windows_directory(path):
            yield None


@contextmanager
def _parent(
    root: Path, anchor: int | None, components: tuple[str, ...],
) -> Iterator[tuple[Path, int | None]]:
    if anchor is None:
        with ExitStack() as handles:
            path = root
            for component in components:
                path /= component
                path.mkdir(mode=0o700, exist_ok=True)
                handles.enter_context(_windows_directory(path))
            yield path, None
        return

    parent = os.dup(anchor)
    try:
        for component in components:
            with suppress(FileExistsError):
                os.mkdir(component, mode=0o700, dir_fd=parent)
            child = os.open(component, _DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        yield root, parent
    finally:
        os.close(parent)


@contextmanager
def member_output(
    root: Path, anchor: int | None, relative: str, *, directory: bool, attributes: int,
) -> Iterator[BinaryIO | None]:
    """Create only new members. Never import executable or non-owner permissions."""
    parts = tuple(relative.split("/"))
    with _parent(root, anchor, parts if directory else parts[:-1]) as (path, descriptor):
        if directory:
            yield None
            return
        mode = (attributes >> 16) & 0o777
        owner_mode = (mode & 0o600) if mode else 0o600
        if descriptor is None:
            fd = os.open(path / parts[-1], _CREATE, owner_mode)
        else:
            fd = os.open(parts[-1], _CREATE, owner_mode, dir_fd=descriptor)
        try:
            stream = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with stream:
            yield stream
