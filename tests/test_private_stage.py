"""Exercise ordinary payload lifecycle and abrupt exits of owned test processes."""

import os
import shutil
import stat
import subprocess
import sys
import tempfile

import pytest

import eslams.private_stage as stages
from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.output import staged_directory
from eslams.private_stage import private_stage, recover_private_stages
from eslams.runner import RunConfig, Runner

_POSIX = pytest.mark.skipif(
    os.name != "posix" or not shutil.rmtree.avoids_symlink_attacks,
    reason="recovery requires POSIX advisory locks and fd-based removal",
)


def test_live_private_stage_is_not_recovered_or_exported(tmp_path):
    with private_stage(tmp_path) as first:
        (first / "draft").write_bytes(b"in progress")
        if os.name == "posix":
            assert stat.S_IMODE(first.stat().st_mode) == 0o700
            assert stat.S_IMODE((first.parent / "owner").stat().st_mode) == 0o600
        with staged_directory(tmp_path / "public") as second:
            assert second.parent != first.parent
            (second / "complete").write_bytes(b"done")
        assert (first / "draft").read_bytes() == b"in progress"
        assert [path.name for path in (tmp_path / "public").iterdir()] == ["complete"]
    assert not list(tmp_path.glob(".eslams-stage-*"))


def test_report_unproven_legacy_work_without_deleting_it(tmp_path, caplog):
    old = tmp_path / "proof.validate.abcdefgh"
    old.mkdir()
    (old / "draft").write_text("needs inspection")
    recover_private_stages(tmp_path)
    assert "manual cleanup" in caplog.text
    assert (old / "draft").read_text() == "needs inspection"


def test_an_incomplete_record_is_not_permission_to_delete(tmp_path):
    root = tmp_path / ".eslams-stage-v1-abcdefgh"
    payload = root / "payload"
    root.mkdir(mode=0o700)
    payload.mkdir(mode=0o700)
    (root / "owner").touch(mode=0o600)
    (payload / "note").write_text("unverified")
    recover_private_stages(tmp_path)
    assert (payload / "note").read_text() == "unverified"


@_POSIX
@pytest.mark.parametrize("operation", ["run", "validate", "publish", "replay"])
def test_next_command_recovers_only_its_abandoned_payload(tmp_path, operation, monkeypatch):
    result = Runner().run(RunConfig(
        arena_id="tic-tac-toe", run_id="test", output_dir=tmp_path, archive=True,
    ))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    script = '''
import os, sys, tempfile
from pathlib import Path
import eslams.artifacts as artifacts
from eslams.cli import main

root = Path(sys.argv[1])
tempfile.tempdir = str(root / "scratch")
action = sys.argv[2]
if action == "run":
    write = artifacts._write_artifact_directory
    def stop(build, directory):
        write(build, directory)
        os._exit(71)
    artifacts._write_artifact_directory = stop
elif action == "validate":
    extract = artifacts.extract_archive
    def stop(archive, directory):
        extract(archive, directory)
        os._exit(71)
    artifacts.extract_archive = stop
elif action == "publish":
    rename = Path.rename
    def stop(source, destination):
        if Path(destination).name == "bundle":
            os._exit(71)
        return rename(source, destination)
    Path.rename = stop
else:
    link = os.link
    def stop(source, destination, **kw):
        if Path(destination).name == "render.html":
            os._exit(71)
        return link(source, destination, **kw)
    os.link = stop
sys.exit(main(sys.argv[3:]))
'''
    args = {
        "run": ["run", "--arena", "tic-tac-toe", "--run-id", "next",
                "--output-dir", str(tmp_path)],
        "validate": ["validate", str(result.artifact_path)],
        "publish": ["publish", "export", "--kind", "uploaded-replay",
                    "--artifact", str(result.artifact_path), "--out", str(tmp_path / "bundle")],
        "replay": ["replay", str(result.artifact_path), "--output", str(tmp_path / "render.html")],
    }[operation]
    child = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), operation, *args],
        capture_output=True, timeout=30, check=False,
    )
    assert child.returncode == 71, child.stderr
    parent = scratch if operation == "validate" else tmp_path
    roots = list(parent.glob(".eslams-stage-v1-*"))
    assert len(roots) == 1 and list((roots[0] / "payload").iterdir())
    assert main(args) == 0
    assert not list(parent.glob(".eslams-stage-v1-*"))
    assert ArtifactValidator().validate(result.artifact_path) == []


@_POSIX
def test_stage_in_shared_unrestricted_parent_is_retained(tmp_path, caplog):
    public = tmp_path / "shared"
    public.mkdir()
    public.chmod(0o777)
    try:
        with private_stage(public) as stage:
            recover_private_stages(public)
            assert stage.exists() and "manual cleanup" in caplog.text
    finally:
        public.chmod(0o700)


@_POSIX
def test_recovery_never_sees_a_writer_before_the_lease_is_locked(tmp_path, monkeypatch):
    acquire = stages._lock
    seen = []

    def acquire_while_another_writer_scans(descriptor):
        monkeypatch.setattr(stages, "_lock", acquire)
        seen.extend(tmp_path.glob(".eslams-stage-v1-*/owner"))
        recover_private_stages(tmp_path)
        acquire(descriptor)

    monkeypatch.setattr(stages, "_lock", acquire_while_another_writer_scans)
    with private_stage(tmp_path) as payload:
        assert seen == []
        assert (payload.parent / "owner").is_file()
        recover_private_stages(tmp_path)
        assert payload.exists()
    assert not list(tmp_path.iterdir())


@_POSIX
def test_failed_lease_setup_removes_the_preparation_marker(tmp_path, monkeypatch):
    def fail(descriptor):
        raise OSError("fixture lock failed")

    monkeypatch.setattr(stages, "_lock", fail)
    with pytest.raises(OSError, match="fixture lock failed"), private_stage(tmp_path):
        pytest.fail("owner was published despite setup failure")
    assert not list(tmp_path.iterdir())


@_POSIX
def test_payload_without_published_owner_still_requires_inspection(tmp_path, caplog):
    root = tmp_path / ".eslams-stage-v1-abcdefgh"
    root.mkdir(mode=0o700)
    (root / "payload").mkdir(mode=0o700)
    recover_private_stages(tmp_path)
    assert "manual cleanup" in caplog.text
    assert (root / "payload").is_dir()
