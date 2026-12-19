"""Local SQLite admission checks using temporary application data."""

import errno
import os
import stat
from pathlib import Path

import pytest

from eslams.nonce_store import NonceStoreError, SQLiteNonceStore


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_private_creation_and_reopen_without_changing_umask(tmp_path: Path):
    file = tmp_path / "sample #1.sqlite"
    previous = os.umask(0)
    try:
        assert SQLiteNonceStore(file).claim("one", now=1, expires_at=3)
    finally:
        assert os.umask(previous) == 0
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert SQLiteNonceStore(file).claim("two", now=1, expires_at=3)


def test_store_keeps_its_first_absolute_path(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = SQLiteNonceStore("sample.sqlite")
    assert store.claim("one", now=1, expires_at=3)
    destination = tmp_path / "next"
    destination.mkdir()
    monkeypatch.chdir(destination)
    assert store.claim("two", now=1, expires_at=3)
    assert list(destination.iterdir()) == []


def test_unconfirmed_identity_is_a_typed_failure(tmp_path: Path, monkeypatch):
    store = SQLiteNonceStore(tmp_path / "sample.sqlite")
    assert store.claim("one", now=1, expires_at=3)
    monkeypatch.setattr(os.path, "samestat", lambda *_: False)
    with pytest.raises(NonceStoreError, match="identity changed"):
        store.claim("two", now=1, expires_at=3)


def test_storage_permission_error_has_no_database_path(tmp_path: Path, monkeypatch):
    file = tmp_path / "sample.sqlite"
    store = SQLiteNonceStore(file)
    original = os.open

    def readonly(path, *args, **kwargs):
        if path == file:
            raise OSError(errno.EROFS, "read-only", str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", readonly)
    with pytest.raises(NonceStoreError, match="unavailable") as caught:
        store.claim("one", now=1, expires_at=3)
    assert str(file) not in str(caught.value)
    assert not file.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
@pytest.mark.parametrize("mode", [0o400, 0o644])
def test_existing_permissions_are_preserved_on_refusal(tmp_path: Path, mode: int):
    file = tmp_path / "sample.sqlite"
    file.touch()
    file.chmod(mode)
    with pytest.raises(NonceStoreError, match="private, writable file"):
        SQLiteNonceStore(file).claim("one", now=1, expires_at=3)
    assert stat.S_IMODE(file.stat().st_mode) == mode
    assert file.read_bytes() == b""
