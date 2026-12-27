"""Exercise single-file writers through their public entry points."""

import errno
import importlib.util
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from eslams import bench
from eslams.cli import main
from eslams.eval_runtime import (
    CheckpointWriteError,
    ResumeCheckpointRecord,
    ResumeInvariant,
    append_progress_event,
    load_resume_checkpoint,
    write_resume_checkpoint,
)
from eslams.hashing import sha256_file
from eslams.official import merge_official_results
from eslams.output import staged_file, write_text_file
from eslams.output_lock import output_lock
from eslams.planning import battlefield_plan
from eslams.replay import _write_replay
from eslams.runner import RunConfig, Runner


def _guard(path: Path) -> Path:
    return path.with_name(f".{path.name}.eslams-output.lock")


def _bench(path: Path) -> list[str]:
    return ["arena-step", "--games", "tic-tac-toe", "--iterations", "1", "--json", str(path)]


def _registry_script():
    source = Path(__file__).resolve().parents[1] / "scripts/update_provider_registry.py"
    spec = importlib.util.spec_from_file_location("registry_fixture", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_both_benchmarks_require_explicit_replacement(tmp_path, capsys):
    output = tmp_path / "bench.json"
    with pytest.raises(SystemExit):
        main(["bench", "arena-step", "--help"])
    help_text = capsys.readouterr().out
    assert "--json PATH" in help_text and "benchmark JSON to PATH" in help_text
    output.write_text("previous")
    assert main(["bench", *_bench(output)]) == 1
    with pytest.raises(SystemExit) as error:
        bench.main(_bench(output))
    assert error.value.code == 2 and output.read_text(encoding="utf-8") == "previous"
    assert main(["bench", *_bench(output), "--overwrite"]) == 0
    assert bench.main([*_bench(output), "--overwrite"]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["iterations"] == 1


def test_guard_precedes_expensive_work(tmp_path, monkeypatch, capsys):
    output = tmp_path / "new.json"
    updater = _registry_script()

    def unexpected(*args, **kwargs):
        pytest.fail("busy destination reached the producer")

    monkeypatch.setattr("eslams.cli.arena_step_benchmark", unexpected)
    monkeypatch.setattr(updater, "_snapshot", unexpected)
    with output_lock(_guard(output)):
        assert main(["bench", *_bench(output)]) == 1
        with pytest.raises(SystemExit):
            updater.main(["--output", str(output), "--skip-public"])
        with pytest.raises(FileExistsError, match="in use"):
            write_text_file(output, "new", overwrite=True)
    diagnostic = capsys.readouterr().err
    assert "in use" in diagnostic and "Traceback" not in diagnostic
    assert not output.exists()


def test_checkpoint_and_progress_observe_shared_writer(tmp_path):
    output = tmp_path / "snapshot.json"
    write_resume_checkpoint(output, [])
    with staged_file(output, overwrite=True) as pending:
        pending.write_bytes(b"pending")
        assert load_resume_checkpoint(output)["records"] == []
        with pytest.raises(CheckpointWriteError, match="in use"):
            write_resume_checkpoint(output, [])
        with pytest.raises(FileExistsError, match="in use"):
            append_progress_event(output, {"step": 1})
        pending.write_bytes(output.read_bytes())
    assert load_resume_checkpoint(output)["records"] == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX file lock")
def test_respects_existing_file_lock(tmp_path):
    import fcntl

    output = tmp_path / "checkpoint.json"
    write_resume_checkpoint(output, [])
    with output.open("r+b") as existing:
        fcntl.flock(existing, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(CheckpointWriteError, match="in use"):
            write_resume_checkpoint(output, [])
        with pytest.raises(FileExistsError, match="in use"):
            append_progress_event(output, {"step": 1})


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EFBIG])
def test_flush_failure_keeps_complete_prior_outputs(tmp_path, monkeypatch, code):
    root = tmp_path / "runs"
    Runner().run(RunConfig(arena_id="tic-tac-toe", output_dir=root))
    output = tmp_path / "results.json"
    write_resume_checkpoint(output, [])
    original = output.read_bytes()

    def fail(_):
        raise OSError(code, "simulated flush failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail)
        assert main(["bench", *_bench(output), "--overwrite"]) == 1
        with pytest.raises(OSError, match="flush failure"):
            merge_official_results(root, output)
        with pytest.raises(CheckpointWriteError, match="flush failure"):
            write_resume_checkpoint(output, [])
        with pytest.raises(OSError, match="flush failure"):
            append_progress_event(output, {"step": 1})
    assert output.read_bytes() == original
    assert load_resume_checkpoint(output)["records"] == []
    append_progress_event(output, {"step": 2})
    rows = output.read_text(encoding="utf-8").splitlines()
    assert json.loads(rows[-1]) == {"step": 2}


def test_interrupted_registry_refresh_is_retryable(tmp_path, monkeypatch):
    updater = _registry_script()
    output = tmp_path / "new.json"
    args = ["--output", str(output), "--skip-public"]
    monkeypatch.setattr("eslams.provider_credentials.provider_key", lambda key: None)
    original = Path.write_text

    def cancel(path, *args, **kwargs):
        original(path, "partial")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", cancel)
        with pytest.raises(KeyboardInterrupt):
            updater.main(args)
    assert not output.exists()
    assert updater.main(args) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["models"]


def test_progress_repairs_missing_delimiter_and_refuses_damaged_tail(tmp_path):
    plan = battlefield_plan(pairs=["builtin:first-legal"],
                            arenas=["tic-tac-toe"])
    source = tmp_path / "plan.json"
    source.write_text(json.dumps(plan))
    output = tmp_path / "progress.jsonl"
    output.write_text('{"event":1}\n{"event":2}')
    args = ["plan", "progress", "--plan", str(source), "--out", str(output)]
    assert main(args) == 0
    rows = [json.loads(row) for row in output.read_text(encoding="utf-8").splitlines()]
    assert rows[:2] == [{"event": 1}, {"event": 2}]
    assert rows[2]["plan_hash"] == plan["plan_hash"]
    before = output.read_bytes()
    assert main(args) == 0
    assert output.read_bytes() == before
    output.write_bytes(before.rstrip(b"\n"))
    assert main(args) == 0
    assert output.read_bytes() == before
    assert main([*args, "--completed-cases", "1"]) == 0
    assert len(output.read_bytes().splitlines()) == 4
    output.write_bytes(b'{"event":')
    assert main(args) == 1
    assert output.read_bytes() == b'{"event":'


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_private_checkpoint_and_typed_readonly_error(tmp_path):
    output = tmp_path / "new" / "deep" / "resume.json"
    model = "builtin:first-legal"
    plan = battlefield_plan(pairs=[model], arenas=["tic-tac-toe"])
    result = Runner().run(RunConfig(
        arena_id="tic-tac-toe", agent_1="first-legal", agent_2="first-legal",
        output_dir=tmp_path / "runs", run_id="sample", archive=True,
    ))
    invariant = ResumeInvariant(
        case_id=plan["shards"][0]["case_ids"][0],
        artifact_digest=sha256_file(result.artifact_path),
        model_id=model,
        suite_fingerprint=plan["suite_fingerprint"],
        runner_version=plan["runner_version"],
        plan_hash=plan["plan_hash"],
    )
    record = ResumeCheckpointRecord(invariant, str(result.artifact_path))
    previous = os.umask(0)
    try:
        write_resume_checkpoint(output, [record])
    finally:
        os.umask(previous)
    assert load_resume_checkpoint(output)["records"] == [record.to_dict()]
    for parent in [output.parent, output.parent.parent]:
        assert stat.S_IMODE(parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    output.chmod(0o400)
    with pytest.raises(CheckpointWriteError, match="read-only"):
        write_resume_checkpoint(output, [])


def test_config_and_output_reject_special_file_metadata(tmp_path, monkeypatch, capsys):
    file = tmp_path / "config.json"
    file.write_text("{}")
    original = Path.stat

    def metadata(path, *args, **kwargs):
        if path == file:
            return SimpleNamespace(st_mode=stat.S_IFIFO)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", metadata)
    assert main(["core", "step", "--request", str(file)]) == 1
    assert main(["plan", "public-match", "--request", str(file)]) == 1
    assert main(["bench", *_bench(file), "--overwrite"]) == 1
    assert capsys.readouterr().err.count("regular file") == 3


def test_direct_replay_fixture_creates_parent_and_embedded_writer_has_no_guard(tmp_path):
    destination = tmp_path / "examples" / "preview.html"
    assert _write_replay(destination, [{"run_id": "preview"}]) == destination
    assert _guard(destination).is_file()
    assert destination.read_text(encoding="utf-8").startswith("<!doctype html>")
    artifact = Runner().run(RunConfig("tic-tac-toe", output_dir=tmp_path / "runs"))
    assert (artifact.expanded_path / "replay/index.html").is_file()
    assert not list(artifact.expanded_path.rglob("*.eslams-output.lock"))
