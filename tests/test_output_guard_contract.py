"""Owned local guard fixtures and simulated storage errors."""

import errno
import os
import threading
from pathlib import Path

import pytest

import eslams.output_lock as guards
from eslams.output import staged_directory
from eslams.output_lock import output_lock


def test_guard_has_actionable_busy_diagnostics_and_a_new_claim_each_time(tmp_path):
    guard = tmp_path / ".result.eslams-output.lock"
    with output_lock(guard) as first:
        first.check()
        with pytest.raises(FileExistsError, match="in use") as error, output_lock(guard):
            pytest.fail("competing writer entered")
        assert guard.name in str(error.value)
        assert f"PID {os.getpid()}" in str(error.value)
    assert guard.read_bytes() == guards._MARKER
    with output_lock(guard) as second:
        assert second.marker != first.marker


def test_unknown_shape_is_refused_before_open(tmp_path):
    guard = tmp_path / ".result.eslams-output.lock"
    guard.mkdir()
    with pytest.raises(ValueError, match="regular file"), output_lock(guard):
        pytest.fail("opened unexpected guard")
    assert guard.is_dir()


def test_readonly_guard_explains_owner_recovery(tmp_path):
    guard = tmp_path / ".result.eslams-output.lock"
    with output_lock(guard):
        pass
    guard.chmod(0o444)
    try:
        with pytest.raises(PermissionError, match="ask the owner"), output_lock(guard):
            pytest.fail("unexpected write permission")
    finally:
        guard.chmod(0o600)
    assert guard.read_bytes() == guards._MARKER


def test_unconfirmed_guard_identity_cannot_install(tmp_path, monkeypatch):
    output = tmp_path / "result"
    guard = tmp_path / ".result.eslams-output.lock"
    original = os.path.samestat
    with pytest.raises(FileExistsError, match="guard changed"), staged_directory(output) as stage:
        (stage / "result").write_text("new")
        marker = guard.lstat()

        def unavailable(left, right):
            return False if original(marker, left) else original(left, right)

        monkeypatch.setattr(os.path, "samestat", unavailable)
    assert not output.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX fork")
def test_child_has_no_inherited_guard_handle(tmp_path):
    with output_lock(tmp_path / "guard") as claim:
        pid = os.fork()
        if not pid:
            try:
                os.fstat(claim.descriptor)
            except OSError as exc:
                os._exit(0 if exc.errno == errno.EBADF else 1)
            os._exit(2)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        claim.check()


@pytest.mark.skipif(os.name != "posix", reason="POSIX lock")
def test_abandoned_setup_alias_of_same_guard_is_reclaimed(tmp_path):
    guard = tmp_path / ".result.eslams-output.lock"
    with output_lock(guard):
        pass
    alias = tmp_path / f".{guard.name}.setup-previous"
    os.link(guard, alias)
    separate = tmp_path / ".eslams-guard-unrelated"
    separate.write_text("other")
    with output_lock(guard):
        assert not alias.exists()
    assert separate.read_text() == "other"


@pytest.mark.skipif(os.name != "posix", reason="POSIX lock")
def test_lock_error_explains_filesystem_requirement(tmp_path, monkeypatch):
    import fcntl

    def unsupported(*args):
        raise OSError(errno.ENOLCK, "simulated")

    monkeypatch.setattr(fcntl, "flock", unsupported)
    with pytest.raises(OSError, match="local filesystem"), output_lock(tmp_path / "guard"):
        pytest.fail("lock unavailable")
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(os.name != "posix", reason="POSIX lock")
def test_delayed_lock_returns_without_authorizing_the_writer(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    workers = []

    def delayed(_):
        workers.append(threading.current_thread())
        started.set()
        release.wait(3)

    monkeypatch.setattr(guards, "_LOCK_TIMEOUT", 0.2)
    monkeypatch.setattr(guards, "_exclusive", delayed)
    try:
        with pytest.raises(TimeoutError, match="timed out"), output_lock(tmp_path / "guard"):
            pytest.fail("delayed grant authorized a writer")
        assert started.is_set()
    finally:
        release.set()
        for worker in workers:
            worker.join(timeout=2)
            assert not worker.is_alive()
    assert not list(tmp_path.iterdir())


def test_close_warning_preserves_installed_result(tmp_path: Path, monkeypatch, caplog):
    guard = tmp_path / "guard"
    original = os.close
    with output_lock(guard) as claim:
        (tmp_path / "complete").write_text("done")

        def close(fd):
            original(fd)
            if fd == claim.descriptor:
                raise OSError(errno.EIO, "synthetic close error")

        monkeypatch.setattr(os, "close", close)
    monkeypatch.undo()
    assert "guard close failed" in caplog.text
    assert (tmp_path / "complete").read_text() == "done"
    assert guard.read_bytes() == guards._MARKER
    assert not list(tmp_path.glob(".eslams-guard-*"))
