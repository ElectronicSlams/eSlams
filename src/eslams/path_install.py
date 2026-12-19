"""Install local outputs without discarding an unconfirmed destination."""

from __future__ import annotations

import ctypes
import errno
import os
import stat
import sys
from pathlib import Path
from uuid import uuid4


def entry(path: Path) -> os.stat_result | None:
    """Inspect the entry itself, including a dangling link."""
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def matches_entry(path: Path, expected: os.stat_result | None) -> bool:
    current = entry(path)
    if current is None or expected is None:
        return current is expected
    return os.path.samestat(current, expected)


def require_entry(path: Path, expected: os.stat_result | None) -> None:
    if not matches_entry(path, expected):
        raise FileExistsError(f"output changed during installation: {path}")


def _rename(source: Path, target: Path, *, swap: bool) -> bool:
    """Use native exchange/no-replace when available on the current filesystem."""
    if sys.platform not in {"linux", "darwin"}:
        return False
    libc = ctypes.CDLL(None, use_errno=True)
    left, right = os.fsencode(source.absolute()), os.fsencode(target.absolute())
    if b"\0" in left or b"\0" in right:
        raise ValueError("invalid output path")
    if sys.platform == "linux":
        rename = getattr(libc, "renameat2", None)
        if rename is None:
            return False
        # Absolute paths ignore dirfd. RENAME_EXCHANGE / RENAME_NOREPLACE.
        rename.argtypes = [
            ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint,
        ]
        result = rename(-100, left, -100, right, 2 if swap else 1)
    else:
        rename = getattr(libc, "renamex_np", None)
        if rename is None:
            return False
        # Darwin RENAME_SWAP / RENAME_EXCL.
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(left, right, 2 if swap else 4)
    if result == 0:
        return True
    code = ctypes.get_errno()
    if code in {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP}:
        return False
    raise OSError(code, os.strerror(code), str(target))


def move_new(source: Path, target: Path) -> None:
    """Keep an unrelated entry at the destination intact."""
    if _rename(source, target, swap=False):
        return
    if sys.platform == "win32":
        # Windows rename requires an absent destination.
        source.rename(target)
    elif not stat.S_ISDIR(source.lstat().st_mode):
        os.link(source, target, follow_symlinks=False)
        source.unlink()
    else:
        # Plain POSIX directory rename can replace an empty directory. Reserve
        # the name ourselves first. Nonempty destinations are never replaced.
        target.mkdir(mode=0o700)
        reserved = target.lstat()
        try:
            require_entry(target, reserved)
            source.rename(target)
        except BaseException:
            if matches_entry(target, reserved):
                target.rmdir()
            raise


def exchange(source: Path, target: Path) -> None:
    """Swap two names, retaining the outgoing entry for identity verification."""
    if _rename(source, target, swap=True):
        return
    temporary = source.with_name(f".old-{uuid4().hex}")
    move_new(target, temporary)
    try:
        move_new(source, target)
    except BaseException:
        move_new(temporary, target)
        raise
    move_new(temporary, source)


def install(
    source: Path, target: Path, previous: os.stat_result | None, incoming: os.stat_result,
) -> None:
    """Exchange a checked entry, restoring unexpected contents before returning."""
    require_entry(source, incoming)
    require_entry(target, previous)
    if previous is None:
        move_new(source, target)
        return
    exchange(source, target)
    try:
        require_entry(source, previous)
        require_entry(target, incoming)
    except BaseException:
        # Do not erase or recursively clean an unexpected entry. If another
        # writer also changed the new name, the displaced entry stays at source.
        require_entry(target, incoming)
        exchange(source, target)
        raise
