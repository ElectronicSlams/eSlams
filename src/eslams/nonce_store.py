"""Atomic replay admission backends; never store request bodies or credentials."""
from __future__ import annotations

import math
import sqlite3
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


# Empty identifiers are outside the accepted nonce domain. Keep one metadata
# entry for the highest expiry removed from each bounded cache. It is never
# part of user capacity. Do not prune merely because the clock advanced.
_RETIRED = ""
_mapping_lock = threading.Lock()


def claim_in_mapping(
    entries: dict[str, float], nonce: str, *, expires_at: float, now: float, max_entries: int,
) -> bool:
    """Atomically maintain a bounded caller-owned mapping and its retirement time."""
    _validate_claim(nonce, expires_at, now)
    with _mapping_lock:
        return _claim_locked(entries, nonce, expires_at, now, max_entries)


def _claim_locked(
    entries: dict[str, float], nonce: str, expires_at: float, now: float, max_entries: int,
) -> bool:
    retired = entries.get(_RETIRED, -math.inf)
    if expires_at <= retired or entries.get(nonce, -math.inf) >= now:
        return False
    count = len(entries) - int(_RETIRED in entries)
    if nonce not in entries and count >= max_entries:
        expired = [key for key, expiry in entries.items() if key and expiry < now]
        if count - len(expired) >= max_entries:
            raise NonceStoreError("replay protection capacity is occupied")
        entries[_RETIRED] = max(retired, max(entries[key] for key in expired))
        for key in expired:
            del entries[key]
    entries[nonce] = expires_at
    return True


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
            return _claim_locked(self._entries, nonce, expires_at, now, self.max_entries)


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

    def claim(self, nonce: str, *, expires_at: float, now: float) -> bool:
        _validate_claim(nonce, expires_at, now)
        try:
            with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db:
                db.execute("CREATE TABLE IF NOT EXISTS runner_nonces "
                           "(nonce TEXT PRIMARY KEY, expires_at REAL NOT NULL)")
                db.execute("BEGIN IMMEDIATE")
                try:
                    known = dict(db.execute(
                        "SELECT nonce, expires_at FROM runner_nonces WHERE nonce IN (?, ?)",
                        (nonce, _RETIRED),
                    ))
                    retired = known.get(_RETIRED, -math.inf)
                    if expires_at <= retired or known.get(nonce, -math.inf) >= now:
                        db.commit()
                        return False
                    count = db.execute("SELECT COUNT(*) FROM runner_nonces").fetchone()[0]
                    count -= int(_RETIRED in known)
                    if nonce not in known and count >= self.max_entries:
                        self._retire_expired(db, now, retired, count)
                    db.execute("INSERT OR REPLACE INTO runner_nonces VALUES (?, ?)",
                               (nonce, expires_at))
                    db.commit()
                    return True
                except BaseException:
                    db.rollback()
                    raise
        except sqlite3.Error as exc:
            raise NonceStoreError("replay protection database is unavailable") from exc

    def _retire_expired(
        self, db: sqlite3.Connection, now: float, retired: float, count: int,
    ) -> None:
        # Run within the same immediate transaction as the claim. A second
        # worker must never see the deletion without its retirement record.
        last, expired = db.execute(
            "SELECT MAX(expires_at), COUNT(*) FROM runner_nonces "
            "WHERE nonce != ? AND expires_at < ?", (_RETIRED, now),
        ).fetchone()
        if last is None or count - expired >= self.max_entries:
            raise NonceStoreError("replay protection capacity is occupied")
        db.execute("INSERT OR REPLACE INTO runner_nonces VALUES (?, ?)",
                   (_RETIRED, max(retired, last)))
        db.execute("DELETE FROM runner_nonces WHERE nonce != ? AND expires_at < ?",
                   (_RETIRED, now))
