"""Only signal disposable, offline command processes controlled by this test."""

import json
import os
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from eslams import cli
from eslams.artifacts import ArtifactValidator, read_member
from eslams.command_signals import CommandInterrupted
from eslams.runner import RunConfig, Runner


def test_plain_keyboard_interrupt_becomes_a_single_cli_line(monkeypatch, capsys):
    def interrupt(argv):
        raise KeyboardInterrupt

    previous = signal.getsignal(signal.SIGINT)
    monkeypatch.setattr(cli, "_main", interrupt)
    assert cli.main(["arenas"]) == 130
    assert capsys.readouterr().err.splitlines() == ["interrupted (SIGINT)"]
    assert signal.getsignal(signal.SIGINT) is previous


def test_cli_leaves_host_handlers_and_worker_threads_alone(monkeypatch):
    previous = signal.getsignal(signal.SIGINT)
    seen = []

    def host(signum, frame):
        pytest.fail("unexpected interrupt")

    def observe(argv):
        seen.append(signal.getsignal(signal.SIGINT))
        return 0

    signal.signal(signal.SIGINT, host)
    try:
        monkeypatch.setattr(cli, "_main", observe)
        assert cli.main([]) == 0
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(cli.main, []).result(timeout=5) == 0
        assert seen == [host, host]
    finally:
        signal.signal(signal.SIGINT, previous)


def test_agent_serve_graceful_termination_returns_success_without_binding(monkeypatch):
    def completed(app, **kwargs):
        assert kwargs["timeout_graceful_shutdown"] == 5
        raise CommandInterrupted(signal.SIGTERM)

    monkeypatch.setattr("uvicorn.run", completed)
    assert cli.main(["agent", "serve"]) == 0


def _command(tmp_path: Path, script: str, name: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _SETUP + script, str(tmp_path), name],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 128 + getattr(signal, name), result.stderr
    assert result.stderr.splitlines()[-1] == f"interrupted ({name})"
    assert "Traceback" not in result.stderr


_SETUP = """
import os, signal, subprocess, sys, tempfile
from pathlib import Path
import eslams.artifacts as artifacts
from eslams import cli
root = Path(sys.argv[1])
sig = getattr(signal, sys.argv[2])
tempfile.tempdir = str(root)
"""
_POSIX = pytest.mark.skipif(os.name != "posix", reason="POSIX signal masks and HUP")


@_POSIX
@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM"])
def test_ignored_and_blocked_parent_is_restored_after_child_exec(tmp_path, name):
    _command(tmp_path, '''
signal.signal(sig, signal.SIG_IGN)
signal.pthread_sigmask(signal.SIG_BLOCK, {sig})

def launch(argv):
    assert sig not in signal.pthread_sigmask(signal.SIG_BLOCK, set())
    assert signal.getsignal(signal.SIGPIPE) == signal.SIG_IGN
    child = subprocess.run([
        sys.executable, "-c",
        "import signal,sys; s=int(sys.argv[1]); "
        "assert s not in signal.pthread_sigmask(signal.SIG_BLOCK,set()); "
        "assert signal.getsignal(s) != signal.SIG_IGN", str(int(sig)),
    ], timeout=10)
    assert child.returncode == 0
    signal.raise_signal(sig)

cli._main = launch
result = cli.main([])
assert signal.getsignal(sig) == signal.SIG_IGN
assert sig in signal.pthread_sigmask(signal.SIG_BLOCK, set())
sys.exit(result)
''', name)


@_POSIX
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT", "SIGQUIT"])
def test_signal_during_install_leaves_a_matching_archive_and_directory(tmp_path, name):
    Runner().run(RunConfig(
        run_id="proof", arena_id="tic-tac-toe", output_dir=tmp_path, archive=True,
    ))
    _command(tmp_path, '''
replace = os.replace

def complete(source, target):
    replace(source, target)
    if Path(source).name == "payload.eslams.d":
        signal.raise_signal(sig)

os.replace = complete
sys.exit(cli.main(["run", "--arena", "connect-four", "--run-id", "proof",
                   "--output-dir", str(root), "--overwrite", "--archive"]))
''', name)
    artifacts = [tmp_path / "proof.eslams", tmp_path / "proof.eslams.d"]
    for output in artifacts:
        assert ArtifactValidator().validate(output) == []
    first, second = [json.loads(read_member(path, "manifest.json")) for path in artifacts]
    assert first == second
    assert not list(tmp_path.glob("*.setup-*"))
    assert not list(tmp_path.glob(".eslams-artifact-*"))


@_POSIX
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_double_signal_during_extraction_unwinds_private_copy(tmp_path, name):
    result = Runner().run(RunConfig(
        run_id="proof", arena_id="tic-tac-toe", output_dir=tmp_path, archive=True,
    ))
    before = set(tmp_path.iterdir())
    _command(tmp_path, '''
extract = artifacts.extract_archive

def interrupt(source, target):
    extract(source, target)
    try:
        signal.raise_signal(sig)
    finally:
        signal.raise_signal(signal.SIGINT)
        assert (target / "manifest.json").is_file()

artifacts.extract_archive = interrupt
sys.exit(cli.main(["validate", str(root / "proof.eslams")]))
''', name)
    assert set(tmp_path.iterdir()) == before
    assert ArtifactValidator().validate(result.artifact_path) == []


@_POSIX
def test_termination_during_run_closes_staging_and_guards(tmp_path):
    _command(tmp_path, '''
write = artifacts._write_artifact_directory

def interrupt(build, directory):
    write(build, directory)
    signal.raise_signal(sig)

artifacts._write_artifact_directory = interrupt
sys.exit(cli.main(["run", "--arena", "tic-tac-toe", "--run-id", "proof",
                   "--output-dir", str(root), "--archive"]))
''', "SIGTERM")
    assert all(path.name.endswith(".eslams-output.lock") for path in tmp_path.iterdir())


@_POSIX
def test_signal_as_thread_start_returns_is_not_an_agent_crash(tmp_path):
    _command(tmp_path, '''
import threading
original = threading.Thread.start

def interrupt(worker):
    original(worker)
    if worker.name == "eslams-agent-action":
        worker.join(timeout=2)
        assert not worker.is_alive()
        signal.raise_signal(sig)

threading.Thread.start = interrupt
sys.exit(cli.main(["run", "--arena", "tic-tac-toe", "--agent", "first-legal",
                   "--opponent", "first-legal", "--output-dir", str(root)]))
''', "SIGINT")
    assert not list(tmp_path.iterdir())


@_POSIX
def test_termination_during_publication_removes_private_stage(tmp_path):
    Runner().run(RunConfig(
        run_id="proof", arena_id="tic-tac-toe", output_dir=tmp_path, archive=True,
    ))
    before = set(tmp_path.iterdir())
    _command(tmp_path, '''
rename = Path.rename

def interrupt(source, target):
    if Path(target).name == "public":
        assert (source / "proof_index.jsonl").is_file()
        signal.raise_signal(sig)
    return rename(source, target)

Path.rename = interrupt
sys.exit(cli.main(["publish", "export", "--kind", "uploaded-replay",
                   "--artifact", str(root / "proof.eslams"), "--out", str(root / "public")]))
''', "SIGTERM")
    added = set(tmp_path.iterdir()) - before
    assert all(path.name.endswith(".eslams-output.lock") for path in added)
