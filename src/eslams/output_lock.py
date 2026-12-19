"""Crash-released local output guards with identity checks at installation."""

from __future__ import annotations

import errno
import logging
import os
import re
import stat
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

_MARKER = b"eslams.output-lock.v2\n"
_OWNER = re.compile(rb"pid=([0-9]{1,20}) started=([0-9TZ:-]{20}) id=[a-f0-9]{32}\n")
_LOCK_TIMEOUT = 1.0
_LIVE: set[int] = set()
_LIFETIME = threading.RLock()
_LOG = logging.getLogger(__name__)


def _after_fork() -> None:
    # A duplicated descriptor refers to the same locked open-file description.
    # Close the child's copy without unlocking the parent's copy.
    for descriptor in _LIVE:
        with suppress(OSError):
            os.close(descriptor)
    _LIVE.clear()
    _LIFETIME.release()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=_LIFETIME.acquire, after_in_parent=_LIFETIME.release, after_in_child=_after_fork,
    )


def _close(descriptor: int) -> None:
    try:
        with _LIFETIME:
            _LIVE.discard(descriptor)
            os.close(descriptor)
    except OSError as exc:
        # A close error does not undo an installed output. Never retry close,
        # because a descriptor number may already have been recycled.
        _LOG.warning("output guard close failed (errno %s), inspect the output", exc.errno)


def _exclusive(descriptor: int) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
            raise FileExistsError("output is in use by another writer") from exc
        raise OSError(exc.errno, "output locking failed, use a local filesystem "
                      "with native advisory locks") from exc


def _acquire_lock(descriptor: int) -> None:
    if sys.platform == "win32":
        _exclusive(descriptor)
        return
    # Some mounts stall inside a nominally nonblocking flock. The worker owns
    # a duplicate until the call completes, even if the caller times out.
    with _LIFETIME:
        duplicate = os.dup(descriptor)
        _LIVE.add(duplicate)
    done = threading.Event()
    errors: list[BaseException] = []

    def attempt() -> None:
        try:
            _exclusive(duplicate)
        except BaseException as exc:
            errors.append(exc)
        finally:
            _close(duplicate)
            done.set()

    worker = threading.Thread(target=attempt, daemon=True, name="eslams-output-lock")
    try:
        worker.start()
    except RuntimeError:
        _close(duplicate)
        raise
    if not done.wait(_LOCK_TIMEOUT):
        raise TimeoutError("output lock timed out, check local filesystem locking support")
    if errors:
        raise errors[0]


def _read_owner(descriptor: int) -> bytes:
    os.lseek(descriptor, len(_MARKER), os.SEEK_SET)
    return os.read(descriptor, 128)


def _existing(path: Path) -> int:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("output guard must not be a symlink")
    if (not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("output guard must be a regular file")
    flags = (
        os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    )
    try:
        if not info.st_mode & 0o222:
            raise PermissionError
        with _LIFETIME:
            descriptor = os.open(path, flags)
            _LIVE.add(descriptor)
    except PermissionError as exc:
        raise PermissionError(
            f"output guard {path.name!r} requires read and write access, ask the owner "
            "to check for active writers and grant access without replacing it"
        ) from exc
    try:
        if not os.path.samestat(info, os.fstat(descriptor)):
            raise FileExistsError("output guard changed during acquisition")
        try:
            _acquire_lock(descriptor)
        except FileExistsError as exc:
            detail = ""
            with suppress(OSError):
                owner = _OWNER.fullmatch(_read_owner(descriptor))
                if owner:
                    detail = f", holder PID {int(owner[1])} since {owner[2].decode('ascii')}"
            raise FileExistsError(f"output {path.name!r} is in use{detail}") from exc
        os.lseek(descriptor, 0, os.SEEK_SET)
        marker = os.read(descriptor, len(_MARKER))
        prior = _read_owner(descriptor)
        if marker != _MARKER or (prior and not _OWNER.fullmatch(prior)):
            raise FileExistsError(
                f"legacy or unrecognized output guard: {path}; verify old writers have stopped "
                "before operator-managed recovery; it will not be removed automatically"
            )
        _check_guard_links(path, descriptor)
        return descriptor
    except BaseException:
        _close(descriptor)
        raise


def _check_guard_links(path: Path, descriptor: int) -> None:
    """Recognize only leftover setup aliases of this already locked inode."""
    info = os.fstat(descriptor)
    if info.st_nlink == 1:
        return
    prefixes = (f".{path.name}.setup-", ".eslams-guard-")
    aliases = []
    for other in path.parent.iterdir():
        if other != path and other.name.startswith(prefixes):
            with suppress(FileNotFoundError):
                if os.path.samestat(info, other.lstat()):
                    aliases.append(other)
    if len(aliases) + 1 != info.st_nlink:
        raise ValueError("output guard has an unrecognized hard link")
    if sys.platform != "win32":
        for alias in aliases:
            if os.path.samestat(info, alias.lstat()):
                alias.unlink()


def _write(descriptor: int, data: bytes) -> None:
    offset = 0
    while offset < len(data):
        count = os.write(descriptor, data[offset:])
        if count <= 0:
            raise OSError("output guard marker write failed")
        offset += count


def _acquire(path: Path) -> tuple[int, Path | None]:
    try:
        return _existing(path), None
    except FileNotFoundError:
        pass
    with _LIFETIME:
        descriptor, name = tempfile.mkstemp(prefix=".eslams-guard-", dir=path.parent)
        _LIVE.add(descriptor)
    temporary = Path(name)
    try:
        _write(descriptor, _MARKER)
        os.fsync(descriptor)
        _acquire_lock(descriptor)
        try:
            os.link(temporary, path)
        except FileExistsError:
            _close(descriptor)
            descriptor = -1
            temporary.unlink(missing_ok=True)
            return _existing(path), None
        if sys.platform != "win32":
            temporary.unlink()
            return descriptor, None
        return descriptor, temporary
    except BaseException:
        if descriptor >= 0:
            _close(descriptor)
        temporary.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class OutputClaim:
    path: Path
    descriptor: int
    pid: int
    marker: bytes

    def check(self) -> None:
        try:
            if (self.pid == os.getpid()
                    and os.path.samestat(self.path.lstat(), os.fstat(self.descriptor))
                    and self.marker == _read_owner(self.descriptor)):
                return
        except OSError as exc:
            raise FileExistsError("output guard identity could not be confirmed") from exc
        raise FileExistsError("output guard changed, stop competing writers before retrying")


@contextmanager
def output_lock(path: Path) -> Iterator[OutputClaim]:
    """Guard one name. Keep the canonical inode even when no writer is active."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path = path.absolute()
    descriptor, temporary = _acquire(path)
    pid = os.getpid()
    try:
        started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        owner = f"pid={pid} started={started} id={uuid4().hex}\n".encode("ascii")
        os.lseek(descriptor, len(_MARKER), os.SEEK_SET)
        _write(descriptor, owner)
        os.ftruncate(descriptor, len(_MARKER) + len(owner))
        claim = OutputClaim(path, descriptor, pid, owner)
        claim.check()
        yield claim
        claim.check()
    finally:
        if pid == os.getpid():
            try:
                os.ftruncate(descriptor, len(_MARKER))
            except OSError as exc:
                _LOG.warning("output guard owner cleanup failed (errno %s)", exc.errno)
            finally:
                _close(descriptor)
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
