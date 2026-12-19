from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import chess
import pytest

from eslams import RunConfig, Runner, UciChessAgent
from eslams.agents import AgentError, HttpAgent
from eslams.deadlines import ExecutionCancelled
from eslams.protocol import ActRequest, AgentIdentity, ArenaIdentity
from eslams.runner import RunResult


def _process_is_live(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        if stat[stat.rindex(")") + 2] == "Z":
            return False
    except (OSError, ValueError, IndexError):
        pass
    return True


def _wait_until_stopped(pid: int, seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _process_is_live(pid):
            return True
        time.sleep(0.05)
    return not _process_is_live(pid)


def _request(*, budget: int | None = None) -> ActRequest:
    return ActRequest(
        protocol_version="eslams-act-v2",
        run_id="uci-test",
        episode_id="episode",
        turn_id=0,
        arena=ArenaIdentity("chess", "1.2.0"),
        agent=AgentIdentity("uci-chess", "1.0.0"),
        active_player="player_1",
        observation={"fen": chess.STARTING_FEN, "san_history": []},
        legal_actions=["e2e4"],
        action_schema={},
        history=[],
        time_budget_ms=budget,
        memory_policy="current_observation_plus_public_history",
    )


def test_uci_is_explicit_and_local(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="absolute executable path"):
        UciChessAgent(Path("stockfish"))
    with pytest.raises(ValueError, match="positive integer"):
        UciChessAgent(Path(sys.executable), depth=0)
    engine = UciChessAgent(Path(sys.executable))
    for context in (
        {"arena_id": "tic-tac-toe"},
        {"arena_id": "chess", "environment": "remote"},
        {"arena_id": "chess", "execution_profile": "official_eval"},
    ):
        with pytest.raises(ValueError, match="local, unofficial chess"):
            Runner().run(RunConfig(agent_1=engine, output_dir=tmp_path, **context))
    with pytest.raises(ValueError, match="local agents on all seats"):
        Runner().run(RunConfig(
            arena_id="chess",
            agent_1=engine,
            agent_2=HttpAgent("https://example.invalid"),
            output_dir=tmp_path,
        ))
    with pytest.raises(AgentError, match="valid chess FEN"):
        engine.act(replace(_request(), observation={"fen": "malformed"}))


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("answer", ["e2e4", "e2e5", "d2d4", "hang", "no-handshake"])
def test_uci_protocol_and_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str):
    executable = tmp_path / "fake uci engine"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "assert 'OPENAI_API_KEY' not in os.environ\n"
        "pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "options = set()\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        f"        if {answer!r} == 'no-handshake':\n"
        "            time.sleep(60)\n"
        "        print('id name fixture')\n"
        "        print('option name Threads type spin default 2 min 1 max 8')\n"
        "        print('option name Hash type spin default 32 min 1 max 128')\n"
        "        print('uciok', flush=True)\n"
        "    elif line.startswith('setoption '):\n"
        "        options.add(line)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        assert line == 'go depth 4'\n"
        "        assert set(['setoption name Threads value 1',\n"
        "                    'setoption name Hash value 16']) <= options\n"
        f"        if {answer!r} == 'hang':\n"
        "            time.sleep(60)\n"
        f"        print('bestmove ' + {answer!r}, flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-secret")
    agent = UciChessAgent(executable, depth=4)
    if answer == "e2e4":
        assert agent.act(_request()).action == "e2e4"
    elif answer in {"hang", "no-handshake"}:
        with pytest.raises(TimeoutError, match="action deadline"):
            agent.act(_request(budget=750))
    else:
        with pytest.raises(AgentError, match="UCI engine"):
            agent.act(_request())
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_timeout_also_stops_the_engine_a_wrapper_started(tmp_path: Path) -> None:
    # A wrapper that runs the engine without exec keeps the real engine in a
    # grandchild process, which a transport close alone does not reach (#324).
    engine = tmp_path / "fake-hang"
    engine.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('engine-pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    wrapper = tmp_path / "wrap-hang"
    # The trailing command stops the shell from exec-ing the engine in place,
    # so the engine really runs as a grandchild.
    wrapper.write_text(f"#!/bin/sh\n'{engine}'\n: done\n", encoding="utf-8")
    wrapper.chmod(0o700)

    with pytest.raises(TimeoutError, match="action deadline"):
        UciChessAgent(wrapper, depth=4).act(_request(budget=750))

    pid = int((tmp_path / "engine-pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_async_caller_interrupt_stops_engine_promptly(tmp_path: Path) -> None:
    engine = tmp_path / "fake-hang"
    engine.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    agent = UciChessAgent(engine, depth=4)

    async def run_from_async_caller() -> None:
        agent.act(_request(budget=30_000))

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGINT)

    trigger = threading.Thread(target=interrupt_after_start)
    trigger.start()
    started = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            asyncio.run(run_from_async_caller())
    finally:
        trigger.join()
    assert time.monotonic() - started < 5
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("failure", ["operator_cancelled", "provider_timeout"])
def test_runner_waits_for_interrupted_uci_cleanup(tmp_path: Path, failure: str) -> None:
    executable = tmp_path / "engine"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    if line.strip() == 'uci':\n"
        "        print('uciok', flush=True)\n"
        "    elif line.strip() == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    cancelled = threading.Event()
    cleanup_finished = threading.Event()

    class ObservedCleanupAgent(UciChessAgent):
        async def _play(self, board: chess.Board) -> chess.Move | None:
            try:
                return await super()._play(board)
            finally:
                await asyncio.sleep(0.5)
                cleanup_finished.set()

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        cancelled.set()

    async def run_from_async_caller() -> RunResult:
        return Runner().run(RunConfig(
            arena_id="chess",
            agent_1=ObservedCleanupAgent(executable),
            output_dir=tmp_path / "runs",
            cancellation=cancelled if failure == "operator_cancelled" else None,
            time_budget_ms=750 if failure == "provider_timeout" else None,
        ))

    trigger = None
    if failure == "operator_cancelled":
        trigger = threading.Thread(target=interrupt_after_start)
        trigger.start()
    try:
        result = asyncio.run(run_from_async_caller())
        assert cleanup_finished.is_set()
        assert failure in result.score.invalid_reason_codes
        assert not result.score.match_valid_for_scoring
        pid = int((tmp_path / "pid").read_text())
        assert _wait_until_stopped(pid)
    finally:
        if trigger is not None:
            trigger.join()

@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_cleanup_helper_failure_still_closes_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = tmp_path / "fake-e2e4"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys\n"
        "pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        print('bestmove e2e4', flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    import eslams.chess_uci as chess_uci

    def failing_cleanup(transport: asyncio.SubprocessTransport) -> None:
        raise OSError("taskkill missing")

    monkeypatch.setattr(chess_uci, "_kill_engine_process_group", failing_cleanup)
    assert UciChessAgent(executable, depth=4).act(_request()).action == "e2e4"
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_async_caller_respects_custom_sigint_handler(tmp_path: Path) -> None:
    executable = tmp_path / "fake-hang"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    handler_called = threading.Event()
    cancelled = threading.Event()

    async def run_from_async_caller() -> RunResult:
        previous = signal.getsignal(signal.SIGINT)

        def custom_handler(signum: int, frame: object) -> None:
            handler_called.set()
            cancelled.set()

        signal.signal(signal.SIGINT, custom_handler)
        try:
            return Runner().run(RunConfig(
                arena_id="chess",
                agent_1=UciChessAgent(executable, depth=4),
                output_dir=tmp_path / "runs",
                cancellation=cancelled,
            ))
        finally:
            signal.signal(signal.SIGINT, previous)

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGINT)

    trigger = threading.Thread(target=interrupt_after_start)
    trigger.start()
    started = time.monotonic()
    try:
        result = asyncio.run(run_from_async_caller())
    finally:
        trigger.join()
    assert handler_called.is_set()
    assert time.monotonic() - started < 5
    assert "operator_cancelled" in result.score.invalid_reason_codes
    assert not result.score.match_valid_for_scoring
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM"])
def test_uci_caller_termination_signal_stops_engine(
    tmp_path: Path, signal_name: str,
) -> None:
    termination_signal = getattr(signal, signal_name)
    engine = tmp_path / "fake-hang"
    engine.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    caller = tmp_path / "caller.py"
    caller.write_text(
        "import asyncio, sys\n"
        "import chess\n"
        "from pathlib import Path\n"
        "from eslams import UciChessAgent\n"
        "from eslams.deadlines import action_deadline\n"
        "async def main():\n"
        "    with action_deadline(30_000):\n"
        "        UciChessAgent(Path(sys.argv[1]), depth=4)._play_sync(chess.Board())\n"
        "asyncio.run(main())\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [sys.executable, str(caller), str(engine)],
        cwd=tmp_path, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(0.01)
        pid = int((tmp_path / "pid").read_text())
        # Deliver the termination signal only to the caller process, as a job
        # control signal does after the engine detached into its own group.
        os.kill(process.pid, termination_signal)
        process.wait(timeout=5)
        assert process.returncode == -termination_signal
        assert _wait_until_stopped(pid)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if process.stderr is not None:
            process.stderr.close()

@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_async_caller_respects_returning_custom_sigterm_handler(tmp_path: Path) -> None:
    executable = tmp_path / "fake-hang"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    handler_called = threading.Event()
    cancelled = threading.Event()

    async def run_from_async_caller() -> RunResult:
        previous = signal.getsignal(signal.SIGTERM)

        def custom_handler(signum: int, frame: object) -> None:
            handler_called.set()
            cancelled.set()

        signal.signal(signal.SIGTERM, custom_handler)
        try:
            return Runner().run(RunConfig(
                arena_id="chess",
                agent_1=UciChessAgent(executable, depth=4),
                output_dir=tmp_path / "runs",
                cancellation=cancelled,
            ))
        finally:
            signal.signal(signal.SIGTERM, previous)

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGTERM)

    trigger = threading.Thread(target=interrupt_after_start)
    trigger.start()
    started = time.monotonic()
    try:
        result = asyncio.run(run_from_async_caller())
    finally:
        trigger.join()
    assert handler_called.is_set()
    assert time.monotonic() - started < 5
    assert "operator_cancelled" in result.score.invalid_reason_codes
    assert not result.score.match_valid_for_scoring
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM"])
def test_uci_async_caller_stops_when_saved_handler_cancels_task(
    tmp_path: Path, signal_name: str,
) -> None:
    termination_signal = getattr(signal, signal_name)
    executable = tmp_path / "fake-hang"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    handler_called = threading.Event()

    async def run_from_async_caller() -> None:
        task = asyncio.current_task()
        previous = signal.getsignal(termination_signal)

        def cancel_handler(signum: int, frame: object) -> None:
            handler_called.set()
            assert task is not None
            task.cancel()

        signal.signal(termination_signal, cancel_handler)
        try:
            UciChessAgent(executable, depth=4).act(_request(budget=30_000))
        finally:
            signal.signal(termination_signal, previous)

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), termination_signal)

    trigger = threading.Thread(target=interrupt_after_start)
    trigger.start()
    started = time.monotonic()
    try:
        with pytest.raises((ExecutionCancelled, asyncio.CancelledError)):
            asyncio.run(run_from_async_caller())
    finally:
        trigger.join()
    assert handler_called.is_set()
    assert time.monotonic() - started < 5
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_async_caller_stops_when_loop_handler_cancels_task(tmp_path: Path) -> None:
    executable = tmp_path / "fake-hang"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)

    async def run_from_async_caller() -> None:
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        assert task is not None
        previous = signal.getsignal(signal.SIGTERM)
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
        try:
            UciChessAgent(executable, depth=4).act(_request(budget=30_000))
        finally:
            loop.remove_signal_handler(signal.SIGTERM)
            signal.signal(signal.SIGTERM, previous)

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGTERM)

    trigger = threading.Thread(target=interrupt_after_start)
    trigger.start()
    started = time.monotonic()
    try:
        with pytest.raises((ExecutionCancelled, asyncio.CancelledError)):
            asyncio.run(run_from_async_caller())
    finally:
        trigger.join()
    assert time.monotonic() - started < 5
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGINT", "SIGHUP", "SIGTERM"])
def test_uci_async_caller_preserves_search_when_saved_handler_returns(
    tmp_path: Path, signal_name: str,
) -> None:
    termination_signal = getattr(signal, signal_name)
    executable = tmp_path / "fake-delayed-move"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(0.5)\n"
        "        print('bestmove e2e4', flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    handler_called = threading.Event()

    async def run_from_async_caller() -> str:
        previous = signal.getsignal(termination_signal)

        def reload_handler(signum: int, frame: object) -> None:
            handler_called.set()

        signal.signal(termination_signal, reload_handler)
        try:
            return UciChessAgent(executable, depth=4).act(_request()).action
        finally:
            signal.signal(termination_signal, previous)

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), termination_signal)

    trigger = threading.Thread(target=interrupt_after_start)
    trigger.start()
    try:
        assert asyncio.run(run_from_async_caller()) == "e2e4"
    finally:
        trigger.join()
    assert handler_called.is_set()
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_async_caller_respects_ignored_sigint(tmp_path: Path) -> None:
    executable = tmp_path / "fake-hang"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('id name fixture')\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)

    async def run_from_async_caller() -> None:
        previous = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            with pytest.raises(TimeoutError, match="action deadline"):
                UciChessAgent(executable, depth=4).act(_request(budget=750))
            assert signal.getsignal(signal.SIGINT) == signal.SIG_IGN
        finally:
            signal.signal(signal.SIGINT, previous)

    def interrupt_after_start() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGINT)

    trigger = threading.Thread(target=interrupt_after_start)
    trigger.start()
    try:
        asyncio.run(run_from_async_caller())
    finally:
        trigger.join()
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)
