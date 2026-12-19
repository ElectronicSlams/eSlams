"""A local match must own its output before calling the first agent."""

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from eslams.agents import FunctionAgent
from eslams.artifacts import ArtifactValidator, reserve_artifact
from eslams.cli import main
from eslams.output_lock import output_lock
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("archive", [False, True])
def test_duplicate_run_fails_before_dispatch(tmp_path: Path, overwrite: bool, archive: bool):
    entered, release = threading.Event(), threading.Event()
    attempted = []

    def first(request):
        entered.set()
        assert release.wait(10)
        return request.legal_actions[0]

    def second(request):
        attempted.append(True)
        return request.legal_actions[0]

    def play(callback, packaged):
        return Runner().run(RunConfig(
            arena_id="tic-tac-toe", output_dir=tmp_path, run_id="shared", max_turns=1,
            agent_1=FunctionAgent(callback), archive=packaged, overwrite=overwrite,
        ))

    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(play, first, archive)
        try:
            assert entered.wait(5)
            for packaged in [archive, not archive]:
                with pytest.raises(FileExistsError, match=r"shared\.eslams.*in use"):
                    play(second, packaged)
            assert not attempted
        finally:
            release.set()
        result = running.result(timeout=5)
    assert ArtifactValidator().validate(result.artifact_path) == []
    assert not list(tmp_path.glob(".eslams-artifact-*"))


def test_cli_identifies_claimed_destination_without_starting_turn(tmp_path, capsys):
    args = [
        "run", "--arena", "tic-tac-toe", "--run-id", "shared", "--output-dir", str(tmp_path),
        "--agent", "first-legal", "--opponent", "first-legal", "--overwrite",
    ]
    with output_lock(tmp_path / ".shared.eslams.eslams-output.lock"):
        assert main(args) == 1
        message = capsys.readouterr().err
        assert "shared.eslams" in message and "in use" in message and "Traceback" not in message
        assert not (tmp_path / "shared.eslams.d").exists()
    assert main(args) == 0


def test_aborted_reservation_cannot_be_reused(tmp_path):
    output = tmp_path / "sample.eslams"
    with pytest.raises(KeyboardInterrupt), reserve_artifact(
        output, archive=True, overwrite=False,
    ) as write:
        raise KeyboardInterrupt
    with pytest.raises(RuntimeError, match="no longer active"):
        write(None)
    assert not list(tmp_path.glob(".eslams-artifact-*"))
    assert not output.exists()
    result = Runner().run(RunConfig(
        arena_id="tic-tac-toe", run_id="sample", output_dir=tmp_path, archive=True,
    ))
    assert result.artifact_path == output
