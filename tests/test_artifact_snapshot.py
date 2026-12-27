"""Fixture-only checks for stable validation, projection and cleanup."""

import errno
import json
import os
import shutil
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import eslams.artifact_snapshot as snapshot
import eslams.artifacts as artifacts
from eslams.artifact_inputs import select_artifacts
from eslams.artifacts import ArtifactValidator, open_artifact
from eslams.cli import main
from eslams.hashing import sha256_file
from eslams.official import merge_official_results
from eslams.publication_export import export_publication_bundle, validate_publication_bundle
from eslams.runner import RunConfig, Runner
from eslams.runner_result import runner_job_result_from_artifact


def _run(tmp_path: Path, archive: bool = True):
    return Runner().run(
        RunConfig(arena_id="tic-tac-toe", seed=8, output_dir=tmp_path / "runs", archive=archive)
    )


@pytest.mark.parametrize("archive", [False, True])
def test_view_is_private_temporary_and_report_preserves_original(tmp_path, archive):
    source = _run(tmp_path, archive).artifact_path
    with open_artifact(source) as root:
        assert root != source and not root.is_relative_to(source)
        assert (root / "manifest.json").is_file()
        if os.name == "posix":
            assert stat.S_IMODE(root.parent.stat().st_mode) == 0o700
    assert not root.parent.exists()
    report = ArtifactValidator().validate_report(source)
    assert report.valid and report.artifact == str(source.resolve())
    if archive:
        assert report.archive_sha256 == sha256_file(source)
        assert report.artifact_size_bytes == source.stat().st_size


@pytest.mark.parametrize("archive", [False, True])
def test_projections_reuse_the_selected_snapshot(tmp_path, monkeypatch, archive):
    source = _run(tmp_path, archive).artifact_path
    counter = []
    original = artifacts._materialize

    def observe(path: Path):
        view = original(path)
        if path.resolve() == source.resolve():
            counter.append(view.root)
        return view

    monkeypatch.setattr(artifacts, "_materialize", observe)
    bundle = export_publication_bundle(
        kind="uploaded-replay", artifact=source, output_dir=tmp_path / "bundle"
    )
    assert validate_publication_bundle(bundle)["valid"]
    # One inventory pass and one private projection, independent of receipt count.
    assert len(counter) == 2
    proof = json.loads((bundle / "proof_index.jsonl").read_text())
    public = bundle / proof["public_replay_path"] / "manifest.json"
    assert json.loads(public.read_text())["source_artifact_id"] == proof["artifact_id"]
    merged = merge_official_results(source.parent, tmp_path / "merge.json")
    assert len(counter) == 4
    assert json.loads(merged.read_text())["rows"][0]["artifact_id"] == proof["artifact_id"]
    result = runner_job_result_from_artifact(
        artifact_path=source, artifact_uri="local:fixture", job_id="fixture"
    )
    assert result.artifact_key == proof["artifact_id"] and len(counter) == 5
    assert main(["replay", str(source), "--output", str(tmp_path / "view.html")]) == 0
    assert len(counter) == 6
    assert not any(path.exists() for path in counter)


def test_mismatched_selection_is_refused_before_projection(tmp_path):
    selected, = select_artifacts(artifact=_run(tmp_path).artifact_path)
    mismatch = replace(selected, report=replace(selected.report, artifact_id="different"))
    with pytest.raises(ValueError, match="changed since selection"), mismatch.open():
        pytest.fail("unverified projection")


def test_descriptor_pressure_is_reported_as_io_failure(tmp_path, monkeypatch):
    source = _run(tmp_path).artifact_path
    original = Path.open

    def unavailable(self, mode="r", *args, **kwargs):
        if self.name == "source.eslams" and mode == "rb":
            raise OSError(errno.EMFILE, "fixture descriptor pressure")
        return original(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unavailable)
    with pytest.raises(OSError) as exc:
        ArtifactValidator().validate_report(source)
    assert exc.value.errno == errno.EMFILE


def test_cleanup_error_prevents_success_from_api_and_cli(tmp_path, monkeypatch, capsys):
    source = _run(tmp_path).artifact_path
    original = shutil.rmtree

    def unavailable(path, *args, **kwargs):
        original(path, *args, **kwargs)
        if Path(path).name.startswith(".eslams-validate-"):
            raise OSError(errno.EMFILE, "synthetic cleanup failure")

    monkeypatch.setattr(shutil, "rmtree", unavailable)
    with (
        pytest.raises(OSError, match="cannot remove private artifact snapshot"),
        open_artifact(source) as root,
    ):
        assert root.is_dir()
    assert main(["validate", str(source), "--summary-json"]) == 1
    output = capsys.readouterr()
    assert "cannot remove private artifact snapshot" in output.err
    assert "Traceback" not in output.err and not output.out


@pytest.mark.skipif(os.name != "posix", reason="directory-relative I/O")
def test_expanded_member_reads_are_relative_to_open_directories(tmp_path, monkeypatch):
    source = _run(tmp_path, archive=False).artifact_path
    original = os.open
    files = set()

    def observe(path, flags, *args, **kwargs):
        if path in {"manifest.json", "public_result_summary.json"}:
            assert kwargs.get("dir_fd") is not None
            assert flags & os.O_NOFOLLOW
            files.add(path)
        return original(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", observe)
    assert ArtifactValidator().validate_report(source).valid
    assert files == {"manifest.json", "public_result_summary.json"}


def test_windows_snapshot_compares_change_time_within_each_api(monkeypatch):
    monkeypatch.setattr(snapshot, "_WINDOWS", True)
    info = {"st_ino": 15, "st_dev": 1, "st_size": 1024, "st_mode": stat.S_IFREG, "st_mtime_ns": 80}
    path = SimpleNamespace(**info, st_ctime_ns=42)
    handle = SimpleNamespace(**info, st_ctime_ns=85)
    snapshot._same(path, handle, path_and_handle=True)
    with pytest.raises(snapshot.SnapshotError):
        snapshot._same(handle, SimpleNamespace(**info, st_ctime_ns=86))
    with pytest.raises(snapshot.SnapshotError):
        snapshot._same(path, SimpleNamespace(**info, st_ctime_ns=45))
    handle.st_ino += 1
    with pytest.raises(snapshot.SnapshotError):
        snapshot._same(path, handle, path_and_handle=True)


def _expanded_run(folder, seed):
    return Runner().run(RunConfig(
        arena_id="tic-tac-toe", run_id="example", seed=seed,
        output_dir=folder, archive=False,
    )).artifact_path


def test_reader_restarts_on_replacement_and_discards_partial_stage(tmp_path, monkeypatch):
    current = _expanded_run(tmp_path / "current", 8)
    ready = _expanded_run(tmp_path / "next", 9)
    expected = ArtifactValidator().validate_report(ready)
    original = artifacts.copy_expanded
    stages = []

    def install(source, destination, initial):
        if not stages:
            (destination / "partial").touch()
            current.rename(tmp_path / "previous")
            ready.rename(current)
        else:
            assert not stages[0].exists()
            assert not list(destination.iterdir())
        stages.append(destination)
        original(source, destination, initial)

    monkeypatch.setattr(artifacts, "copy_expanded", install)
    report = ArtifactValidator().validate_report(current)
    assert expected.valid and report.valid and report.artifact_id == expected.artifact_id
    assert len(stages) == 2
    assert not any(stage.exists() for stage in stages)


def test_validate_expanded_through_a_brief_install_gap(tmp_path, monkeypatch, capsys):
    current = _expanded_run(tmp_path / "current", 8)
    waiting = current.rename(tmp_path / "waiting")
    waits = []

    def complete_install(delay):
        waits.append(delay)
        waiting.rename(current)

    monkeypatch.setattr(artifacts, "time", SimpleNamespace(sleep=complete_install))
    assert main(["validate", str(current), "--summary-json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"]
    assert waits == [0.002]


def test_expanded_handoffs_are_bounded(tmp_path, monkeypatch):
    source = _expanded_run(tmp_path / "current", 8)
    stages = []
    waits = []

    def handoff(path, destination, initial):
        stages.append(destination)
        raise snapshot.DirectoryReplaced("expanded artifact replaced during snapshot")

    monkeypatch.setattr(artifacts, "time", SimpleNamespace(sleep=waits.append))
    monkeypatch.setattr(artifacts, "copy_expanded", handoff)
    report = ArtifactValidator().validate_report(source)
    assert not report.valid and report.errors == ["expanded artifact replaced during snapshot"]
    assert len(stages) == 3 and waits == [0.002, 0.02]
    assert not any(stage.exists() for stage in stages)


def test_member_read_error_inside_same_directory_surfaces_immediately(tmp_path, monkeypatch):
    source = _expanded_run(tmp_path / "current", 8)
    seen = []

    def unavailable(self, target, limit):
        seen.append(target)
        raise FileNotFoundError("fixture member unavailable")

    monkeypatch.setattr(snapshot._Entry, "copy_to", unavailable)
    with pytest.raises(FileNotFoundError, match="fixture member unavailable"):
        ArtifactValidator().validate_report(source)
    assert len(seen) == 1
