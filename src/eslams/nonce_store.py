"""Atomic replay admission backends; never store request bodies or credentials."""
from __future__ import annotations

import math
import os
import sqlite3
import stat
import sys
import threading
from contextlib import closing
from pathlib import Path
from typing import Protocol


class NonceStoreError(ValueError):
    """Replay protection is unavailable; callers must fail closed."""


class NonceStore(Protocol):
    def claim(self, nonce: str, *, expires_at: float, now: float) -> bool:
        """Atomically retain a fresh nonce, or return false for a replay."""
        ...


def _validate_claim(nonce: str, expires_at: float, now: float) -> None:
    if not isinstance(nonce, str) or not 1 <= len(nonce) <= 256:
        raise NonceStoreError("invalid replay identifier")
    for value in (expires_at, now):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            raise NonceStoreError("invalid replay lifetime")
    if expires_at < now:
        raise NonceStoreError("replay lifetime has already expired")


class MemoryNonceStore:
    """Bounded atomic single-process backend; not shared across worker processes."""

    def __init__(self, max_entries: int = 10000) -> None:
        if isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1:
            raise ValueError("max_entries must be positive")
        self.max_entries = max_entries
        self._entries: dict[str, float] = {}
        self._lock = threading.Lock()

    def claim(self, nonce: str, *, expires_at: float, now: float) -> bool:
        _validate_claim(nonce, expires_at, now)
        with self._lock:
            self._entries = {key: expiry for key, expiry in self._entries.items() if expiry >= now}
            if nonce in self._entries:
                return False
            if len(self._entries) >= self.max_entries:
                raise NonceStoreError("replay protection capacity is occupied")
            self._entries[nonce] = expires_at
            return True


_DATABASE_SETUP = threading.Lock()


def _check_database_file(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    if directory:
        valid = stat.S_ISDIR(info.st_mode)
    else:
        valid = stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        valid = False
    if sys.platform != "win32":
        forbidden = 0o022 if directory else 0o077
        valid = (valid and info.st_uid == os.geteuid() and not info.st_mode & forbidden
                 and bool(info.st_mode & stat.S_IWUSR))
    if not valid:
        raise NonceStoreError("replay protection database is unavailable: "
                              "use a private, writable file in a trusted directory")
    return info


class SQLiteNonceStore:
    """Shared-file atomic replay protection for workers on one host.

    A multi-host deployment needs its own atomic NonceStore implementation;
    do not infer distributed safety from a local file or network filesystem.
    The operator owns the database path, retention capacity and filesystem.
    """

    def __init__(self, path: str | Path, max_entries: int = 10000) -> None:
        if isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1:
            raise ValueError("max_entries must be positive")
        if str(path) == ":memory:":
            raise ValueError("use MemoryNonceStore for process-local replay protection")
        self.path = str(path)
        self.max_entries = max_entries
        self._file = Path(path).absolute()
        self._parent: os.stat_result | None = None
        self._identity: os.stat_result | None = None

    def _require_identity(self) -> None:
        parent = _check_database_file(self._file.parent, directory=True)
        current = _check_database_file(self._file)
        if (self._parent is None or not os.path.samestat(parent, self._parent)
                or self._identity is None or not os.path.samestat(current, self._identity)):
            raise NonceStoreError("replay protection database is unavailable: identity changed")

    def _prepare(self) -> None:
        # Serialize initial creation within a process. Closing a separate descriptor
        # for an existing SQLite file could release its process-wide record locks.
        with _DATABASE_SETUP:
            if self._identity is None:
                self._parent = _check_database_file(self._file.parent, directory=True)
                try:
                    descriptor = os.open(
                        self._file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600,
                    )
                except FileExistsError:
                    self._identity = _check_database_file(self._file)
                else:
                    try:
                        self._identity = os.fstat(descriptor)
                    finally:
                        os.close(descriptor)
            self._require_identity()

    def claim(self, nonce: str, *, expires_at: float, now: float) -> bool:
        _validate_claim(nonce, expires_at, now)
        try:
            self._prepare()
            with closing(sqlite3.connect(
                self._file.as_uri() + "?mode=rw", uri=True, timeout=10, isolation_level=None,
            )) as db:
                self._require_identity()
                db.execute("BEGIN IMMEDIATE")
                try:
                    db.execute("CREATE TABLE IF NOT EXISTS runner_nonces "
                               "(nonce TEXT PRIMARY KEY, expires_at REAL NOT NULL)")
                    db.execute("DELETE FROM runner_nonces WHERE expires_at < ?", (now,))
                    exists = db.execute(
                        "SELECT 1 FROM runner_nonces WHERE nonce = ?", (nonce,),
                    ).fetchone()
                    if exists:
                        self._require_identity()
                        db.commit()
                        return False
                    count = db.execute("SELECT COUNT(*) FROM runner_nonces").fetchone()[0]
                    if count >= self.max_entries:
                        raise NonceStoreError("replay protection capacity is occupied")
                    db.execute("INSERT INTO runner_nonces VALUES (?, ?)", (nonce, expires_at))
                    self._require_identity()
                    db.commit()
                    self._require_identity()
                    return True
                except BaseException:
                    db.rollback()
                    raise
        except (sqlite3.Error, OSError, UnicodeError) as exc:
            raise NonceStoreError("replay protection database is unavailable") from exc
