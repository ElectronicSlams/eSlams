from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path

import chess
import pytest

from eslams import RunConfig, Runner, UciChessAgent
from eslams.agents import AgentError, HttpAgent
from eslams.deadlines import ExecutionCancelled, action_deadline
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
        Runner().run(
            RunConfig(
                arena_id="chess",
                agent_1=engine,
                agent_2=HttpAgent("https://example.invalid"),
                output_dir=tmp_path,
            )
        )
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
        return Runner().run(
            RunConfig(
                arena_id="chess",
                agent_1=ObservedCleanupAgent(executable),
                output_dir=tmp_path / "runs",
                cancellation=cancelled if failure == "operator_cancelled" else None,
                time_budget_ms=750 if failure == "provider_timeout" else None,
            )
        )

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
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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
            return Runner().run(
                RunConfig(
                    arena_id="chess",
                    agent_1=UciChessAgent(executable, depth=4),
                    output_dir=tmp_path / "runs",
                    cancellation=cancelled,
                )
            )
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
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_caller_termination_signal_stops_engine(
    tmp_path: Path,
    signal_name: str,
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
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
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
def test_uci_no_loop_callback_termination_signal_stops_engine(tmp_path: Path) -> None:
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
        "import asyncio, os, signal, sys\n"
        "from pathlib import Path\n"
        "import chess\n"
        "from eslams import UciChessAgent\n"
        "from eslams.deadlines import action_deadline\n"
        "original_play = UciChessAgent._play\n"
        "async def wrapped_play(self, board):\n"
        "    loop = asyncio.get_running_loop()\n"
        "    async def trigger():\n"
        "        pid_file = Path(sys.argv[2]) / 'pid'\n"
        "        while not pid_file.exists():\n"
        "            await asyncio.sleep(0.01)\n"
        "        loop.call_soon(os.kill, os.getpid(), signal.SIGTERM)\n"
        "    trigger_task = asyncio.create_task(trigger())\n"
        "    try:\n"
        "        return await original_play(self, board)\n"
        "    finally:\n"
        "        trigger_task.cancel()\n"
        "UciChessAgent._play = wrapped_play\n"
        "with action_deadline(30_000):\n"
        "    UciChessAgent(Path(sys.argv[1]), depth=4)._play_sync(chess.Board())\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [sys.executable, str(caller), str(engine), str(tmp_path)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        process.wait(timeout=5)
        assert process.returncode == -signal.SIGTERM
        pid = int((tmp_path / "pid").read_text())
        assert _wait_until_stopped(pid)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if process.stderr is not None:
            process.stderr.close()


@pytest.mark.skipif(sys.platform != "linux", reason="parent-death cleanup runs on Linux CI")
def test_uci_worker_thread_termination_signal_stops_engine(tmp_path: Path) -> None:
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
        "import asyncio, sys, threading\n"
        "import chess\n"
        "from pathlib import Path\n"
        "from eslams import UciChessAgent\n"
        "from eslams.deadlines import action_deadline\n"
        "def worker():\n"
        "    async def main():\n"
        "        with action_deadline(30_000):\n"
        "            UciChessAgent(Path(sys.argv[1]), depth=4)._play_sync(chess.Board())\n"
        "    asyncio.run(main())\n"
        "thread = threading.Thread(target=worker)\n"
        "thread.start()\n"
        "thread.join()\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [sys.executable, str(caller), str(engine)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(0.01)
        pid = int((tmp_path / "pid").read_text())
        # The worker thread cannot install Python handlers; the kernel must
        # kill the engine when the default SIGTERM ends the caller process.
        os.kill(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
        assert process.returncode == -signal.SIGTERM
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
            return Runner().run(
                RunConfig(
                    arena_id="chess",
                    agent_1=UciChessAgent(executable, depth=4),
                    output_dir=tmp_path / "runs",
                    cancellation=cancelled,
                )
            )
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
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_stops_when_saved_handler_cancels_task(
    tmp_path: Path,
    signal_name: str,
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
def test_uci_no_loop_sync_caller_preserves_search_when_saved_handler_returns(
    tmp_path: Path,
) -> None:
    engine = tmp_path / "fake-search"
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
        "        time.sleep(0.4)\n"
        "        print('bestmove e2e4', flush=True)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    caller = tmp_path / "caller.py"
    caller.write_text(
        "import pathlib, signal, sys\n"
        "import chess\n"
        "from pathlib import Path\n"
        "from eslams import UciChessAgent\n"
        "from eslams.deadlines import action_deadline\n"
        "def reload_handler(signum, frame):\n"
        "    pathlib.Path('hup').write_text('1')\n"
        "signal.signal(signal.SIGHUP, reload_handler)\n"
        "with action_deadline(30_000):\n"
        "    move = UciChessAgent(Path(sys.argv[1]), depth=4)._play_sync(chess.Board())\n"
        "print(move.uci(), flush=True)\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [sys.executable, str(caller), str(engine)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(0.01)
        pid = int((tmp_path / "pid").read_text())
        os.kill(process.pid, signal.SIGHUP)
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, stderr
        assert (tmp_path / "hup").read_text() == "1"
        assert stdout.strip() == "e2e4"
        assert _wait_until_stopped(pid)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGINT", "SIGHUP", "SIGTERM"])
def test_uci_async_caller_preserves_search_when_saved_handler_returns(
    tmp_path: Path,
    signal_name: str,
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
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_dispatches_loop_signal_once(
    tmp_path: Path,
    signal_name: str,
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
    handler_calls: list[int] = []

    async def run_from_async_caller() -> str:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def reload_handler() -> None:
            handler_calls.append(1)

        loop.add_signal_handler(termination_signal, reload_handler)
        try:
            action = UciChessAgent(executable, depth=4).act(_request()).action
            assert len(handler_calls) == 1
            await asyncio.sleep(0.05)
            assert len(handler_calls) == 1
            return action
        finally:
            loop.remove_signal_handler(termination_signal)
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
    assert handler_calls == [1]
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_async_caller_dispatches_overlapping_loop_signals_once(tmp_path: Path) -> None:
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
    hup_calls: list[int] = []
    term_calls: list[int] = []

    async def run_from_async_caller() -> str:
        loop = asyncio.get_running_loop()
        previous_hup = signal.getsignal(signal.SIGHUP)
        previous_term = signal.getsignal(signal.SIGTERM)

        def reload_handler() -> None:
            hup_calls.append(1)

        def shutdown_handler() -> None:
            term_calls.append(1)

        loop.add_signal_handler(signal.SIGHUP, reload_handler)
        loop.add_signal_handler(signal.SIGTERM, shutdown_handler)
        try:
            action = UciChessAgent(executable, depth=4).act(_request()).action
            await asyncio.sleep(0.05)
            return action
        finally:
            loop.remove_signal_handler(signal.SIGHUP)
            loop.remove_signal_handler(signal.SIGTERM)
            signal.signal(signal.SIGHUP, previous_hup)
            signal.signal(signal.SIGTERM, previous_term)

    def interrupt_with_both() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        # SIGTERM's wakeup byte precedes SIGHUP's, but Python dispatches
        # SIGHUP's handler first because signal numbers run low to high.
        os.kill(os.getpid(), signal.SIGTERM)
        os.kill(os.getpid(), signal.SIGHUP)

    trigger = threading.Thread(target=interrupt_with_both)
    trigger.start()
    try:
        assert asyncio.run(run_from_async_caller()) == "e2e4"
    finally:
        trigger.join()
    assert hup_calls == [1]
    assert term_calls == [1]
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_keeps_signal_callback_disposition_change(
    tmp_path: Path,
    signal_name: str,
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
    removed: list[bool] = []

    async def run_from_async_caller() -> str:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def reload_handler() -> None:
            loop.remove_signal_handler(termination_signal)
            removed.append(True)

        loop.add_signal_handler(termination_signal, reload_handler)
        try:
            action = UciChessAgent(executable, depth=4).act(_request()).action
            assert signal.getsignal(termination_signal) == signal.SIG_DFL
            return action
        finally:
            loop.remove_signal_handler(termination_signal)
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
    assert removed == [True]
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_dispatches_loop_signal_in_captured_context(
    tmp_path: Path,
    signal_name: str,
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
    scope: ContextVar[object | None] = ContextVar("scope", default=None)
    registration_scope = object()
    action_scope = object()
    observed: list[object | None] = []

    async def run_from_async_caller() -> str:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def reload_handler() -> None:
            observed.append(scope.get())

        token = scope.set(registration_scope)
        try:
            loop.add_signal_handler(termination_signal, reload_handler)
        finally:
            scope.reset(token)
        try:
            token = scope.set(action_scope)
            try:
                action = UciChessAgent(executable, depth=4).act(_request()).action
            finally:
                scope.reset(token)
            return action
        finally:
            loop.remove_signal_handler(termination_signal)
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
    assert observed == [registration_scope]
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_serializes_repeated_loop_signals(
    tmp_path: Path,
    signal_name: str,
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
    handler_calls: list[int] = []
    first_call_started = threading.Event()
    allow_first_call_to_finish = threading.Event()

    async def run_from_async_caller() -> str:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def reload_handler() -> None:
            handler_calls.append(1)
            if len(handler_calls) == 1:
                first_call_started.set()
                assert allow_first_call_to_finish.wait(5)

        loop.add_signal_handler(termination_signal, reload_handler)
        try:
            action = UciChessAgent(executable, depth=4).act(_request()).action
            await asyncio.sleep(0.05)
            return action
        finally:
            loop.remove_signal_handler(termination_signal)
            signal.signal(termination_signal, previous)

    def interrupt_twice() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), termination_signal)
        if first_call_started.wait(5):
            os.kill(os.getpid(), termination_signal)
            time.sleep(0.1)
        allow_first_call_to_finish.set()

    trigger = threading.Thread(target=interrupt_twice)
    trigger.start()
    try:
        assert asyncio.run(run_from_async_caller()) == "e2e4"
    finally:
        allow_first_call_to_finish.set()
        trigger.join()
    assert handler_calls == [1, 1]
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_reports_loop_signal_exceptions(
    tmp_path: Path,
    signal_name: str,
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
    reported: list[dict[str, object]] = []

    async def run_from_async_caller() -> str:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def capture_exception(
            _loop: asyncio.AbstractEventLoop,
            context: dict[str, object],
        ) -> None:
            reported.append(context)

        def failing_handler() -> None:
            raise RuntimeError("reload failed")

        loop.set_exception_handler(capture_exception)
        loop.add_signal_handler(termination_signal, failing_handler)
        try:
            return UciChessAgent(executable, depth=4).act(_request()).action
        finally:
            loop.remove_signal_handler(termination_signal)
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
    assert any(
        isinstance(context.get("exception"), RuntimeError)
        and str(context["exception"]) == "reload failed"
        for context in reported
    )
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


@pytest.mark.skipif(
    os.name != "posix" or getattr(asyncio.Task, "cancelling", None) is None,
    reason="requires POSIX signals and Task.cancelling",
)
@pytest.mark.parametrize("signal_name", ["SIGINT", "SIGHUP", "SIGTERM"])
def test_uci_async_caller_ignores_historical_cancellation_count(
    tmp_path: Path,
    signal_name: str,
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
        task = asyncio.current_task()
        assert task is not None
        previous = signal.getsignal(termination_signal)

        def reload_handler(signum: int, frame: object) -> None:
            handler_called.set()

        signal.signal(termination_signal, reload_handler)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(0)
        assert task.cancelling() == 1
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


@pytest.mark.skipif(
    os.name != "posix" or not hasattr(signal, "siginterrupt"),
    reason="requires POSIX signals and siginterrupt",
)
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_preserves_loop_signal_restart_policy(
    tmp_path: Path,
    signal_name: str,
) -> None:
    import ctypes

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
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def reload_handler() -> None:
            handler_called.set()

        loop.add_signal_handler(termination_signal, reload_handler)
        try:
            action = UciChessAgent(executable, depth=4).act(_request()).action
            assert action == "e2e4"
            read_fd, write_fd = os.pipe()
            try:

                def signal_then_write() -> None:
                    time.sleep(0.1)
                    os.kill(os.getpid(), termination_signal)
                    time.sleep(0.1)
                    os.write(write_fd, b"x")

                writer = threading.Thread(target=signal_then_write)
                writer.start()
                libc = ctypes.CDLL(None, use_errno=True)
                libc.read.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
                libc.read.restype = ctypes.c_ssize_t
                buffer = ctypes.create_string_buffer(1)
                ctypes.set_errno(0)
                bytes_read = libc.read(read_fd, buffer, 1)
                errno = ctypes.get_errno()
                writer.join()
                assert bytes_read == 1, f"read returned {bytes_read}, errno {errno}"
                assert buffer.raw == b"x"
            finally:
                os.close(read_fd)
                os.close(write_fd)
            return action
        finally:
            loop.remove_signal_handler(termination_signal)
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
@pytest.mark.parametrize("signal_name", ["SIGHUP", "SIGTERM", "SIGQUIT"])
def test_uci_async_caller_respects_replacement_after_stale_loop_entry(
    tmp_path: Path,
    signal_name: str,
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
    replacement_calls: list[int] = []
    disposition_changed = threading.Event()

    async def run_from_async_caller() -> tuple[str, str]:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def replacement(signum: int, frame: object) -> None:
            replacement_calls.append(signum)

        def reload_handler() -> None:
            signal.signal(termination_signal, replacement)
            disposition_changed.set()

        loop.add_signal_handler(termination_signal, reload_handler)
        try:
            first = UciChessAgent(executable, depth=4).act(_request()).action
            second = UciChessAgent(executable, depth=4).act(_request()).action
            return first, second
        finally:
            loop.remove_signal_handler(termination_signal)
            signal.signal(termination_signal, previous)

    def interrupt_each_action() -> None:
        pid_path = tmp_path / "pid"
        deadline = time.monotonic() + 5
        while not pid_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        first_pid = pid_path.read_text()
        os.kill(os.getpid(), termination_signal)
        assert disposition_changed.wait(5)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                current_pid = pid_path.read_text()
            except FileNotFoundError:
                current_pid = ""
            if current_pid and current_pid != first_pid:
                break
            time.sleep(0.01)
        os.kill(os.getpid(), termination_signal)

    trigger = threading.Thread(target=interrupt_each_action)
    trigger.start()
    try:
        assert asyncio.run(run_from_async_caller()) == ("e2e4", "e2e4")
    finally:
        trigger.join()
    assert replacement_calls == [termination_signal]


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_async_caller_restores_handler_when_installation_interrupted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = tmp_path / "fake-e2e4"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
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

    async def run_from_async_caller() -> None:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(signal.SIGINT)
        loop.add_signal_handler(signal.SIGINT, lambda: None)
        loop_handler = signal.getsignal(signal.SIGINT)
        original_siginterrupt = signal.siginterrupt
        calls = 0

        def failing_siginterrupt(signum: int, flag: bool) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise KeyboardInterrupt
            original_siginterrupt(signum, flag)

        monkeypatch.setattr(signal, "siginterrupt", failing_siginterrupt)
        try:
            with pytest.raises(KeyboardInterrupt):
                UciChessAgent(executable, depth=4).act(_request())
            assert signal.getsignal(signal.SIGINT) is loop_handler
        finally:
            loop.remove_signal_handler(signal.SIGINT)
            signal.signal(signal.SIGINT, previous)

    asyncio.run(run_from_async_caller())


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_uci_async_caller_keeps_forwarding_after_loop_reregistration(
    tmp_path: Path,
) -> None:
    termination_signal = signal.SIGTERM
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
    handler_calls: list[int] = []
    first_called = threading.Event()

    async def run_from_async_caller() -> str:
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(termination_signal)

        def second_handler() -> None:
            handler_calls.append(2)

        def first_handler() -> None:
            handler_calls.append(1)
            loop.add_signal_handler(termination_signal, second_handler)
            first_called.set()

        loop.add_signal_handler(termination_signal, first_handler)
        try:
            action = UciChessAgent(executable, depth=4).act(_request()).action
            assert handler_calls == [1, 2]
            return action
        finally:
            loop.remove_signal_handler(termination_signal)
            signal.signal(termination_signal, previous)

    def interrupt_twice() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), termination_signal)
        assert first_called.wait(5)
        time.sleep(0.05)
        os.kill(os.getpid(), termination_signal)

    trigger = threading.Thread(target=interrupt_twice)
    trigger.start()
    try:
        assert asyncio.run(run_from_async_caller()) == "e2e4"
    finally:
        trigger.join()
    assert handler_calls == [1, 2]
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


def test_dispatch_clears_deferred_handles_when_callback_aborts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    def abort() -> None:
        raise KeyboardInterrupt

    class _Handle:
        _callback = staticmethod(abort)

    class _Loop:
        pass

    loop = _Loop()
    monkeypatch.setattr(chess_uci, "_loop_signal_entry", lambda _signum: (loop, _Handle()))
    monkeypatch.setattr(
        chess_uci,
        "_consume_loop_signal_delivery",
        lambda _loop, _signum: None,
    )
    chess_uci._deferred_loop_signals.clear()
    chess_uci._deferred_loop_signals.append((loop, _Handle(), signal.SIGTERM))
    chess_uci._loop_signal_dispatch_active = False
    try:
        with pytest.raises(KeyboardInterrupt):
            chess_uci._dispatch_loop_signal(signal.SIGTERM, True)
        assert chess_uci._deferred_loop_signals == []
        assert chess_uci._loop_signal_dispatch_active is False
    finally:
        chess_uci._deferred_loop_signals.clear()
        chess_uci._loop_signal_dispatch_active = False


def _reset_loop_signal_state(module: object) -> None:
    module._forwarded_loop_signals.clear()
    for name in (
        "_suppressed_loop_deliveries",
        "_drained_forwarded_signals",
        "_preinstalled_loop_signals",
    ):
        value = getattr(module, name, None)
        if value is not None:
            value.clear()
    module._deferred_loop_signals.clear()
    module._loop_installed_handlers.clear()
    module._loop_signal_dispatch_active = False


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_dispatch_suppresses_one_delivery_for_coalesced_wakeup_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    calls: list[str] = []

    def callback(tag: str) -> None:
        calls.append(tag)

    class _Handle:
        def __init__(self, tag: str) -> None:
            self._callback = staticmethod(lambda: callback(tag))

    class _Loop:
        pass

    handles = {signal.SIGHUP: _Handle("hup"), signal.SIGTERM: _Handle("term")}
    loop = _Loop()
    monkeypatch.setattr(
        chess_uci,
        "_loop_signal_entry",
        lambda signum: (loop, handles[signum]) if signum in handles else None,
    )
    drained = {signal.SIGHUP: [signal.SIGTERM, signal.SIGTERM]}
    monkeypatch.setattr(
        chess_uci,
        "_consume_loop_signal_delivery",
        lambda _loop, signum: drained.pop(signum, []),
    )
    _reset_loop_signal_state(chess_uci)
    try:
        chess_uci._forwarded_loop_signals.update({signal.SIGHUP, signal.SIGTERM})
        assert chess_uci._dispatch_loop_signal(signal.SIGHUP, True) is True
        # asyncio schedules one callback per wakeup byte, so both drained TERM
        # bytes dispatch their callbacks directly.
        assert calls == ["hup", "term", "term"]
        # Python coalesces the pending TERM handler invocation into one
        # delivery; that delivery is suppressed. The next TERM invocation is a
        # real delivery and must dispatch again.
        assert chess_uci._dispatch_loop_signal(signal.SIGTERM, True) is True
        assert calls == ["hup", "term", "term"]
        assert chess_uci._dispatch_loop_signal(signal.SIGTERM, True) is True
        assert calls == ["hup", "term", "term", "term"]
    finally:
        _reset_loop_signal_state(chess_uci)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_dispatch_preinstalled_wakeup_byte_runs_without_suppression_credit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    calls: list[str] = []

    class _Handle:
        def __init__(self, tag: str) -> None:
            self._callback = staticmethod(lambda: calls.append(tag))

    class _Loop:
        pass

    handles = {signal.SIGHUP: _Handle("hup"), signal.SIGTERM: _Handle("term")}
    loop = _Loop()
    monkeypatch.setattr(
        chess_uci,
        "_loop_signal_entry",
        lambda signum: (loop, handles[signum]) if signum in handles else None,
    )
    monkeypatch.setattr(
        chess_uci,
        "_consume_loop_signal_delivery",
        lambda _loop, _signum: [],
    )
    _reset_loop_signal_state(chess_uci)
    try:
        chess_uci._forwarded_loop_signals.update({signal.SIGHUP, signal.SIGTERM})
        chess_uci._preinstalled_loop_signals.append(signal.SIGTERM)
        assert chess_uci._dispatch_loop_signal(signal.SIGHUP, True) is True
        assert calls == ["hup", "term"]
        # The pre-installation TERM byte has no pending native handler
        # invocation, so it must not leave a credit for the next real TERM.
        assert chess_uci._suppressed_loop_deliveries == set()
        assert chess_uci._dispatch_loop_signal(signal.SIGTERM, True) is True
        assert calls == ["hup", "term", "term"]
    finally:
        _reset_loop_signal_state(chess_uci)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_capture_preinstalled_wakeup_bytes_keeps_forwarded_only() -> None:
    import eslams.chess_uci as chess_uci

    class _Socket:
        def __init__(self, data: bytes) -> None:
            self.data = bytearray(data)

        def recv(self, count: int) -> bytes:
            if not self.data:
                raise BlockingIOError
            chunk = bytes(self.data[:count])
            del self.data[:count]
            return chunk

    class _Loop:
        def __init__(self, data: bytes) -> None:
            self._ssock = _Socket(data)
            self.processed: list[bytes] = []

        def _process_self_data(self, data: bytes) -> None:
            self.processed.append(bytes(data))

    loop = _Loop(bytes([signal.SIGTERM, signal.SIGUSR1, 0]))
    _reset_loop_signal_state(chess_uci)
    try:
        chess_uci._capture_preinstalled_loop_signals(loop, {signal.SIGTERM})
        assert chess_uci._preinstalled_loop_signals == [signal.SIGTERM]
        assert loop.processed == [bytes([signal.SIGUSR1, 0])]
    finally:
        _reset_loop_signal_state(chess_uci)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_dispatch_checks_suppression_before_draining_more_wakeup_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    calls: list[str] = []
    processed: list[bytes] = []

    def callback(tag: str) -> None:
        calls.append(tag)

    class _Handle:
        def __init__(self, tag: str) -> None:
            self._callback = staticmethod(lambda: callback(tag))

    class _Loop:
        def _process_self_data(self, data: bytes) -> None:
            processed.append(bytes(data))

    handles = {
        signal.SIGHUP: _Handle("hup"),
        signal.SIGTERM: _Handle("term"),
        signal.SIGUSR1: _Handle("usr1"),
    }
    loop = _Loop()
    monkeypatch.setattr(
        chess_uci,
        "_loop_signal_entry",
        lambda signum: (loop, handles[signum]) if signum in handles else None,
    )
    consumed: list[int] = []

    def consume(_loop: object, signum: int) -> list[int]:
        consumed.append(signum)
        if signum == signal.SIGHUP:
            return [signal.SIGTERM]
        if signum == signal.SIGTERM:
            return [signal.SIGUSR1]
        return []

    monkeypatch.setattr(chess_uci, "_consume_loop_signal_delivery", consume)
    _reset_loop_signal_state(chess_uci)
    try:
        chess_uci._forwarded_loop_signals.update({signal.SIGHUP, signal.SIGTERM})
        assert chess_uci._dispatch_loop_signal(signal.SIGHUP, True) is True
        assert calls == ["hup", "term"]
        # TERM's later delivery is suppressed without reading the USR1 byte
        # that follows it, so the loop can still dispatch USR1 on resume.
        assert chess_uci._dispatch_loop_signal(signal.SIGTERM, True) is True
        assert consumed == [signal.SIGHUP]
        assert processed == []
    finally:
        _reset_loop_signal_state(chess_uci)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_non_main_caller_cleanup_preserves_active_loop_signal_state(
    tmp_path: Path,
) -> None:
    import eslams.chess_uci as chess_uci

    executable = tmp_path / "fake-move"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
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
    agent = UciChessAgent(executable, depth=4)
    _reset_loop_signal_state(chess_uci)
    chess_uci._forwarded_loop_signals.update({signal.SIGTERM})
    chess_uci._suppressed_loop_deliveries.add(signal.SIGHUP)
    errors: list[BaseException] = []

    async def call_from_worker() -> None:
        with action_deadline(10_000):
            assert agent._play_sync(chess.Board()) == chess.Move.from_uci("e2e4")

    def worker() -> None:
        try:
            asyncio.run(call_from_worker())
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    try:
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=10)
        assert not thread.is_alive()
        assert errors == []
        assert chess_uci._forwarded_loop_signals == {signal.SIGTERM}
        assert chess_uci._suppressed_loop_deliveries == {signal.SIGHUP}
    finally:
        _reset_loop_signal_state(chess_uci)


def _process_state(pid: int) -> str | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return stat[stat.rindex(")") + 2]
    except (OSError, ValueError, IndexError):
        return None


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_job_control_forwards_cont_when_caller_ignores_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    state = chess_uci._EngineGroupState()
    state.pid = 4321
    previous = {signal.SIGTSTP: signal.SIG_DFL, signal.SIGCONT: signal.SIG_IGN}
    installed: dict[int, object] = {}
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(chess_uci.signal, "getsignal", lambda sig: previous[sig])
    monkeypatch.setattr(
        chess_uci.signal,
        "signal",
        lambda sig, handler: installed.__setitem__(sig, handler),
    )
    monkeypatch.setattr(chess_uci.os, "killpg", lambda pid, sig: calls.append((pid, sig)))
    previous_handlers: dict[int, object] = {}
    installed_handlers: dict[int, object] = {}
    chess_uci._install_job_control_handlers(state, previous_handlers, installed_handlers)
    assert signal.SIGCONT in installed_handlers
    handler = installed_handlers[signal.SIGCONT]
    assert callable(handler)
    handler(signal.SIGCONT, None)
    assert calls == [(4321, signal.SIGCONT)]


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_job_control_resumes_engine_after_non_suspending_tstp_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    state = chess_uci._EngineGroupState()
    state.pid = 4322
    handled: list[int] = []

    def previous_handler(signum: int, frame: object) -> None:
        handled.append(signum)

    previous = {signal.SIGTSTP: previous_handler, signal.SIGCONT: signal.SIG_DFL}
    installed: dict[int, object] = {}
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(
        chess_uci.signal, "getsignal", lambda sig: installed.get(sig, previous[sig])
    )
    monkeypatch.setattr(
        chess_uci.signal,
        "signal",
        lambda sig, handler: installed.__setitem__(sig, handler),
    )
    monkeypatch.setattr(chess_uci.os, "killpg", lambda pid, sig: calls.append((pid, sig)))
    previous_handlers: dict[int, object] = {}
    installed_handlers: dict[int, object] = {}
    chess_uci._install_job_control_handlers(state, previous_handlers, installed_handlers)
    handler = installed_handlers[signal.SIGTSTP]
    assert callable(handler)
    handler(signal.SIGTSTP, None)
    assert handled == [signal.SIGTSTP]
    assert (4322, signal.SIGTSTP) in calls
    assert calls[-1] == (4322, signal.SIGCONT)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_job_control_preserves_disposition_change_from_saved_tstp_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    state = chess_uci._EngineGroupState()
    state.pid = 4323
    installed: dict[int, object] = {}
    calls: list[tuple[int, int]] = []

    def previous_handler(signum: int, frame: object) -> None:
        chess_uci.signal.signal(signum, chess_uci.signal.SIG_IGN)

    previous = {signal.SIGTSTP: previous_handler, signal.SIGCONT: signal.SIG_DFL}
    monkeypatch.setattr(
        chess_uci.signal, "getsignal", lambda sig: installed.get(sig, previous[sig])
    )
    monkeypatch.setattr(
        chess_uci.signal,
        "signal",
        lambda sig, handler: installed.__setitem__(sig, handler),
    )
    monkeypatch.setattr(chess_uci.os, "killpg", lambda pid, sig: calls.append((pid, sig)))
    previous_handlers: dict[int, object] = {}
    installed_handlers: dict[int, object] = {}
    chess_uci._install_job_control_handlers(state, previous_handlers, installed_handlers)
    handler = installed_handlers[signal.SIGTSTP]
    assert callable(handler)
    handler(signal.SIGTSTP, None)
    assert installed[signal.SIGTSTP] == signal.SIG_IGN
    assert calls == [(4323, signal.SIGTSTP), (4323, signal.SIGCONT)]
    chess_uci._restore_signal_handlers(previous_handlers, installed_handlers, set())
    assert installed[signal.SIGTSTP] == signal.SIG_IGN


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_job_control_preserves_loop_restart_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    async def probe() -> None:
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGCONT, lambda: None)
        try:
            calls: list[tuple[int, bool]] = []
            original_siginterrupt = signal.siginterrupt

            def record_siginterrupt(signum: int, flag: bool) -> None:
                calls.append((signum, flag))
                original_siginterrupt(signum, flag)

            monkeypatch.setattr(signal, "siginterrupt", record_siginterrupt)
            state = chess_uci._EngineGroupState()
            previous_handlers: dict[int, object] = {}
            installed_handlers: dict[int, object] = {}
            restartable_signals: set[int] = set()
            chess_uci._install_job_control_handlers(
                state,
                previous_handlers,
                installed_handlers,
                restartable_signals,
            )
            assert signal.SIGCONT in restartable_signals
            assert (signal.SIGCONT, False) in calls
            calls.clear()
            chess_uci._restore_signal_handlers(
                previous_handlers,
                installed_handlers,
                restartable_signals,
            )
            assert (signal.SIGCONT, False) in calls
        finally:
            loop.remove_signal_handler(signal.SIGCONT)

    asyncio.run(probe())


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals")
def test_dispatch_rearms_forwarding_for_each_drained_signal_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import eslams.chess_uci as chess_uci

    calls: list[str] = []

    class _Handle:
        def __init__(self, tag: str) -> None:
            self._callback = staticmethod(lambda: calls.append(tag))

    class _Loop:
        pass

    handles = {signal.SIGHUP: _Handle("hup"), signal.SIGTERM: _Handle("term")}
    loop = _Loop()
    monkeypatch.setattr(
        chess_uci,
        "_loop_signal_entry",
        lambda signum: (loop, handles[signum]) if signum in handles else None,
    )
    drained = {signal.SIGHUP: [signal.SIGTERM]}
    monkeypatch.setattr(
        chess_uci,
        "_consume_loop_signal_delivery",
        lambda _loop, signum: drained.pop(signum, []),
    )
    rearmed: list[tuple[int, object, bool]] = []
    monkeypatch.setattr(
        chess_uci,
        "_keep_loop_signal_forwarding",
        lambda signum, installed, loop_owned: rearmed.append((signum, installed, loop_owned)),
    )
    term_handler = object()
    _reset_loop_signal_state(chess_uci)
    try:
        chess_uci._forwarded_loop_signals.update({signal.SIGHUP, signal.SIGTERM})
        chess_uci._loop_installed_handlers[signal.SIGTERM] = term_handler
        assert chess_uci._dispatch_loop_signal(signal.SIGHUP, True) is True
        assert calls == ["hup", "term"]
        assert rearmed == [(signal.SIGTERM, term_handler, True)]
    finally:
        _reset_loop_signal_state(chess_uci)
        chess_uci._loop_installed_handlers.clear()


@pytest.mark.skipif(
    os.name != "posix" or not Path("/proc/self/stat").exists(),
    reason="requires POSIX signals and /proc",
)
def test_uci_posix_job_control_suspends_and_resumes_engine(tmp_path: Path) -> None:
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
        "        pathlib.Path('engine.pid').write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    caller = tmp_path / "caller.py"
    caller.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "from eslams import UciChessAgent\n"
        "from eslams.protocol import ActRequest, AgentIdentity, ArenaIdentity\n"
        "request = ActRequest(\n"
        "    protocol_version='eslams-act-v2',\n"
        "    run_id='job-control',\n"
        "    episode_id='episode',\n"
        "    turn_id=0,\n"
        "    arena=ArenaIdentity('chess', '1.2.0'),\n"
        "    agent=AgentIdentity('uci-chess', '1.0.0'),\n"
        "    active_player='player_1',\n"
        "    observation={\n"
        "        'fen': 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1',\n"
        "        'san_history': [],\n"
        "    },\n"
        "    legal_actions=['e2e4'],\n"
        "    action_schema={},\n"
        "    history=[],\n"
        "    time_budget_ms=6000,\n"
        "    memory_policy='current_observation_plus_public_history',\n"
        ")\n"
        "try:\n"
        "    UciChessAgent(Path(sys.argv[1]), depth=4).act(request)\n"
        "except TimeoutError:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [sys.executable, str(caller), str(engine)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        preexec_fn=os.setpgrp,
    )
    engine_pid: int | None = None
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / "engine.pid").exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(0.01)
        engine_pid = int((tmp_path / "engine.pid").read_text())
        # Suspending the foreground job must also stop the detached engine.
        os.killpg(process.pid, signal.SIGTSTP)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if _process_state(process.pid) in {"T", "t"} and _process_state(engine_pid) in {
                "T",
                "t",
            }:
                break
            time.sleep(0.01)
        assert _process_state(process.pid) in {"T", "t"}
        assert _process_state(engine_pid) in {"T", "t"}
        # Continuing the foreground job must resume the engine too.
        os.killpg(process.pid, signal.SIGCONT)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if _process_state(process.pid) not in {"T", "t", "Z", None} and _process_state(
                engine_pid
            ) not in {"T", "t", None}:
                break
            time.sleep(0.01)
        assert _process_state(process.pid) not in {"T", "t", "Z", None}
        assert _process_state(engine_pid) not in {"T", "t", None}
        process.wait(timeout=10)
        stderr = process.stderr.read().decode() if process.stderr is not None else ""
        assert process.returncode == 0, stderr
        assert _wait_until_stopped(engine_pid)
    finally:
        if process.poll() is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=5)
        if engine_pid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(engine_pid, signal.SIGKILL)
        if process.stderr is not None:
            process.stderr.close()


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX script and PID checks")
def test_uci_startup_deadline_reaps_engine_before_transport_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = tmp_path / "slow-start"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    original_popen = chess.engine.UciProtocol.popen

    async def delayed_popen(*args: object, **kwargs: object):
        transport, protocol = await original_popen(*args, **kwargs)
        deadline = time.monotonic() + 5
        while not (tmp_path / "pid").exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            # Cancellation cleanup closes the transport before waiting; this
            # SIGKILLs the supervisor unless it already handled pipe EOF.
            transport.close()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(protocol.returncode, timeout=5)
            raise
        return transport, protocol

    monkeypatch.setattr(
        chess.engine.UciProtocol,
        "popen",
        staticmethod(delayed_popen),
    )
    started = time.monotonic()
    with pytest.raises(TimeoutError, match="action deadline"):
        UciChessAgent(executable, depth=4).act(_request(budget=400))
    assert time.monotonic() - started < 3
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX pipe and signal checks")
def test_read_supervisor_child_pid_keeps_buffered_second_record() -> None:
    import eslams.chess_uci as chess_uci

    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, b"111\n222\n")
        os.close(write_fd)
        write_fd = -1
        assert chess_uci._read_supervisor_child_pid(read_fd) == 222
    finally:
        if write_fd != -1:
            os.close(write_fd)
        os.close(read_fd)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX signals and script checks")
def test_uci_cleanup_reaps_engine_when_caller_blocks_sigterm(tmp_path: Path) -> None:
    engine = tmp_path / "fake-e2e4"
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
        "        print('bestmove e2e4', flush=True)\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    caller = tmp_path / "caller.py"
    caller.write_text(
        "import signal, sys\n"
        "from pathlib import Path\n"
        "import chess\n"
        "from eslams import UciChessAgent\n"
        "from eslams.deadlines import action_deadline\n"
        "signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})\n"
        "with action_deadline(10_000):\n"
        "    move = UciChessAgent(Path(sys.argv[1]), depth=4)._play_sync(chess.Board())\n"
        "print(move.uci(), flush=True)\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.run(
        [sys.executable, str(caller), str(engine)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert process.returncode == 0, process.stderr
    assert process.stdout.strip() == "e2e4", process.stdout + process.stderr
    pid = int((tmp_path / "pid").read_text())
    assert _wait_until_stopped(pid)


@pytest.mark.skipif(sys.platform != "linux", reason="subreaper check runs on Linux CI")
def test_uci_search_cleanup_leaves_no_zombie_under_subreaper(tmp_path: Path) -> None:
    engine = tmp_path / "fake-e2e4"
    engine.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if line == 'uci':\n"
        "        print('uciok', flush=True)\n"
        "    elif line == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        print('bestmove e2e4', flush=True)\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    caller = tmp_path / "caller.py"
    caller.write_text(
        "import asyncio, ctypes, os, sys\n"
        "from pathlib import Path\n"
        "import chess\n"
        "from eslams import UciChessAgent\n"
        "from eslams.deadlines import action_deadline\n"
        "libc = ctypes.CDLL(None, use_errno=True)\n"
        "assert libc.prctl(36, 1, 0, 0, 0) == 0\n"
        "async def main():\n"
        "    with action_deadline(10_000):\n"
        "        UciChessAgent(Path(sys.argv[1]), depth=4)._play_sync(chess.Board())\n"
        "asyncio.run(main())\n"
        "try:\n"
        "    pid, _ = os.waitpid(-1, os.WNOHANG)\n"
        "except ChildProcessError:\n"
        "    print('clean', flush=True)\n"
        "else:\n"
        "    print(f'zombie:{pid}', flush=True)\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.run(
        [sys.executable, str(caller), str(engine)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert process.returncode == 0, process.stderr
    assert process.stdout.strip() == "clean", process.stdout + process.stderr
