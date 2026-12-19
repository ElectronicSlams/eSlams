"""Recover interrupted Core workspaces without guessing from a PID or age."""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_PREFIX = ".eslams-stage-v1-"
_STAGE = re.compile(r"\.eslams-stage-v1-[a-z0-9_]{8}")
_LEGACY = re.compile(
    r"(?:.+\.validate\.|\.eslams-(?:validate|artifact|output)-|\..+\.eslams-output-)"
    r"[a-z0-9_]{8}"
)
_LOG = logging.getLogger(__name__)


def _record(root: Path, directory: os.stat_result, payload: os.stat_result) -> bytes:
    return (
        f"eslams-stage-v1 {root.name} {directory.st_dev} {directory.st_ino} "
        f"{payload.st_dev} {payload.st_ino}\n"
    ).encode("ascii")


def _lock(descriptor: int) -> None:
    if sys.platform != "win32" and os.name == "posix":
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _private(info: os.stat_result) -> bool:
    getuid = getattr(os, "geteuid", None)
    return (
        getuid is not None and info.st_uid == getuid()
        and not (info.st_mode & 0o077)
        and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    )


def _recover(root: Path) -> bool:
    """Return false for an unverifiable stage. Never recover a live lease."""
    if os.name != "posix" or not shutil.rmtree.avoids_symlink_attacks:
        return False
    directory = root.lstat()
    if not _private(directory) or not stat.S_ISDIR(directory.st_mode):
        return False
    parent = root.parent.stat()
    if not (parent.st_mode & stat.S_ISVTX) and (
        parent.st_uid != directory.st_uid or parent.st_mode & 0o022
    ):
        return False
    owner, payload = root / "owner", root / "payload"
    # Writers publish the locked owner before creating any payload. A scanner
    # can see a new, still-empty root in the gap between those operations.
    try:
        data = payload.lstat()
    except FileNotFoundError:
        return True
    marker = owner.lstat()
    if not (_private(marker) and stat.S_ISREG(marker.st_mode) and marker.st_nlink == 1):
        return False
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(owner, flags)
    try:
        try:
            _lock(descriptor)
        except BlockingIOError:
            return True  # A live writer owns this stage.
        if not os.path.samestat(marker, os.fstat(descriptor)):
            return False
        if not _private(data) or not stat.S_ISDIR(data.st_mode):
            return False
        if os.read(descriptor, 512) != _record(root, directory, data):
            return False
        if not all(os.path.samestat(path.lstat(), expected) for path, expected in (
            (root, directory), (owner, marker), (payload, data),
        )):
            return False
        # Never recurse through a guessed workspace name. Remove only the
        # recorded unpublished payload. Extra entries are left for review.
        if sys.version_info >= (3, 11):
            handle = os.open(root, flags | getattr(os, "O_DIRECTORY", 0))
            try:
                if not os.path.samestat(os.fstat(handle), directory):
                    return False
                shutil.rmtree("payload", dir_fd=handle)
            finally:
                os.close(handle)
        else:
            shutil.rmtree(payload)
        if os.path.samestat(marker, owner.lstat()):
            owner.unlink()
        root.rmdir()
        return True
    finally:
        os.close(descriptor)


def recover_private_stages(parent: Path) -> None:
    """Look only in the parent currently in use. Report unverified remnants."""
    uncertain = 0
    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                if _STAGE.fullmatch(entry.name):
                    try:
                        uncertain += int(not _recover(Path(entry.path)))
                    except FileNotFoundError:
                        # A concurrent cleanup can retire the lease. Report a
                        # surviving payload if its ownership record is missing.
                        uncertain += int((Path(entry.path) / "payload").is_dir())
                    except OSError:
                        uncertain += 1
                elif _LEGACY.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                    uncertain += 1
    except OSError:
        _LOG.warning("unable to check for interrupted Core stages")
        return
    if uncertain:
        _LOG.warning(
            "found %d possible Core stages without verified ownership or lock state. "
            "Check for active writers before manual cleanup.", uncertain,
        )


@contextmanager
def private_stage(parent: Path | None = None) -> Iterator[Path]:
    """Keep a private lease outside the payload so it is never published."""
    parent = Path(tempfile.gettempdir()) if parent is None else parent
    recover_private_stages(parent)
    root = Path(tempfile.mkdtemp(prefix=_PREFIX, dir=parent))
    directory = root.lstat()
    owner, payload = root / "owner", root / "payload"
    preparing = root / "preparing" if os.name == "posix" else owner
    lease = None
    data = None
    try:
        flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        # A concurrent recovery scan can otherwise take the newly created
        # file's lock before this writer has had a chance to acquire it.
        lease = os.open(preparing, flags, 0o600)
        _lock(lease)
        if preparing != owner:
            preparing.rename(owner)
        payload.mkdir(mode=0o700)
        data = payload.lstat()
        record = _record(root, directory, data)
        if os.write(lease, record) != len(record):
            raise OSError("incomplete private stage ownership record")
        yield payload
    finally:
        try:
            if not os.path.samestat(root.lstat(), directory):
                raise OSError("private stage changed during cleanup")
            # Finish payload cleanup before retiring the record. A writer
            # killed during cleanup must leave a recoverable private copy.
            if data is not None and payload.exists():
                if not os.path.samestat(payload.lstat(), data):
                    raise OSError("private payload changed during cleanup")
                shutil.rmtree(payload)
            if lease is not None:
                marker = owner if owner.exists() else preparing
                if os.path.samestat(marker.lstat(), os.fstat(lease)):
                    if sys.platform == "win32":
                        os.close(lease)
                        lease = None
                    marker.unlink()
            root.rmdir()
        finally:
            if lease is not None:
                os.close(lease)
