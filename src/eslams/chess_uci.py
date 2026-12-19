"""Local chess agent for an explicitly trusted UCI executable."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from pathlib import Path

import chess
import chess.engine

from eslams.agents import AgentError
from eslams.arenas.chess import board_from_fen_and_history
from eslams.deadlines import (
    ExecutionCancelled,
    action_deadline,
    check_cancelled,
    current_deadline,
    remaining_seconds,
)
from eslams.protocol import ActRequest, ActResponse

_CALLER_STOP: ContextVar[threading.Event | None] = ContextVar(
    "eslams_uci_caller_stop", default=None,
)


def _has_loop_signal_handler(signum: int) -> bool:
    """Whether the running asyncio loop owns a handler for this signal."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    handlers = getattr(loop, "_signal_handlers", None)
    return isinstance(handlers, dict) and signum in handlers


class _CallerInterrupted(Exception):
    """The synchronous caller that owns this action was interrupted."""


class _TerminationSignal(BaseException):
    """A POSIX termination signal interrupted the synchronous caller."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


def _resume_termination(signum: int, previous_handler: object) -> None:
    """Run the caller's saved disposition after engine cleanup finishes."""
    if callable(previous_handler):
        previous_handler(signum, None)
        return
    if previous_handler == signal.SIG_IGN:
        return
    if hasattr(signal, "SIG_DFL"):
        signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
    raise SystemExit(128 + signum)


def _kill_engine_process_group(transport: asyncio.SubprocessTransport) -> None:
    """Kill the engine and anything it started, not only the direct child (#324).

    The engine is launched with ``setpgrp=True``, so it leads its own process
    group. A wrapper script that runs the engine without ``exec`` therefore
    keeps the real engine in the same group, and closing the transport alone
    would leave that engine running.
    """
    process = transport.get_extra_info("subprocess")
    pid = getattr(process, "pid", None)
    if not isinstance(pid, int) or pid <= 0:
        return
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True, check=False,
            )
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    except PermissionError:
        # A group whose leader has already exited can refuse the group signal.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)


@dataclass(frozen=True)
class UciChessAgent:
    """Launch a fresh local engine for each turn, without a shell or provider environment."""

    executable: Path
    depth: int = 8
    id: str = field(default="uci-chess", init=False)
    version: str = field(default="1.0.0", init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.depth, int) or isinstance(self.depth, bool) or self.depth < 1:
            raise ValueError("UCI search depth must be a positive integer")
        executable = Path(self.executable)
        if not executable.is_absolute():
            raise ValueError("UCI engine requires an explicit absolute executable path")
        executable = executable.resolve()
        if (
            not executable.is_file()
            or not os.access(executable, os.X_OK)
            or (os.name == "nt" and executable.suffix.lower() != ".exe")
        ):
            raise ValueError("UCI engine path must identify a local executable file")
        object.__setattr__(self, "executable", executable)

    def act(self, request: ActRequest) -> ActResponse:
        if request.arena.id != "chess":
            raise AgentError("UCI engine supports only the chess arena")
        fen = request.observation.get("fen")
        if not isinstance(fen, str):
            raise AgentError("UCI engine requires a valid chess FEN")
        try:
            board = board_from_fen_and_history(fen, request.observation.get("san_history"))
        except ValueError:
            raise AgentError("UCI engine requires a valid chess FEN") from None
        if not board.is_valid() or board.is_game_over():
            raise AgentError("UCI engine requires a valid, actionable chess position")
        try:
            with action_deadline(min(30_000, request.time_budget_ms or 30_000)):
                move = self._play_sync(board)
        except (TimeoutError, asyncio.TimeoutError):
            raise TimeoutError("UCI engine exceeded the action deadline") from None
        except (chess.engine.EngineError, OSError):
            raise AgentError("UCI engine could not produce a move") from None
        if move is None or move not in board.legal_moves or move.uci() not in request.legal_actions:
            raise AgentError("UCI engine returned no legal move")
        return ActResponse(action=move.uci(), metadata={"uci_search_depth": self.depth})

    def _play_sync(self, board: chess.Board) -> chess.Move | None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self._play(board))

        # A synchronous library caller may already own the thread's event loop.
        # Join this worker so even a cancelled run waits for the engine to exit.
        # The engine has its own process group, so terminal SIGINT reaches only
        # the caller. Forward that interruption to the worker and its engine
        # instead of leaving the search running until the action deadline.
        stop = threading.Event()
        context = copy_context()

        def run_play() -> chess.Move | None:
            token = _CALLER_STOP.set(stop)
            try:
                return asyncio.run(self._play(board))
            finally:
                _CALLER_STOP.reset(token)

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(context.run, run_play)
        previous_handlers: dict[int, object] = {}
        termination_signal: int | None = None
        if threading.current_thread() is threading.main_thread():
            signal_specs = [signal.SIGINT]
            if os.name == "posix":
                for name in ("SIGHUP", "SIGTERM"):
                    candidate = getattr(signal, name, None)
                    if candidate is not None:
                        signal_specs.append(candidate)
            for sig in signal_specs:
                try:
                    previous = signal.getsignal(sig)
                except (OSError, ValueError):
                    continue
                if previous == signal.SIG_IGN:
                    continue
                if sig == signal.SIGINT:
                    def interrupt(
                        signum: int, frame: object, _previous: object = previous,
                    ) -> None:
                        if callable(_previous):
                            if _has_loop_signal_handler(signum):
                                stop.set()
                                raise KeyboardInterrupt
                            try:
                                _previous(signum, frame)
                                check_cancelled()
                                task = asyncio.current_task()
                                if task is None or getattr(task, "cancelling", lambda: 0)() == 0:
                                    return
                            except BaseException:
                                stop.set()
                                raise
                            stop.set()
                            raise KeyboardInterrupt
                        stop.set()
                        raise KeyboardInterrupt
                    handler = interrupt
                else:
                    def terminate(
                        signum: int, frame: object, _previous: object = previous,
                    ) -> None:
                        if callable(_previous):
                            # A handler registered on the event loop is not
                            # dispatched while future.result() blocks the loop.
                            # Stop the engine instead of waiting for it to run.
                            if _has_loop_signal_handler(signum):
                                stop.set()
                                raise ExecutionCancelled("execution cancelled by caller")
                            # Let a saved handler run first. A reload handler may
                            # return without requesting cancellation, in which
                            # case the search must continue undisturbed.
                            _previous(signum, frame)
                            try:
                                check_cancelled()
                                task = asyncio.current_task()
                                if task is None or getattr(task, "cancelling", lambda: 0)() == 0:
                                    return
                                # The saved handler cancelled the asyncio task and
                                # returned. Stop the engine before the blocked
                                # future.result() can wait for the deadline.
                                raise ExecutionCancelled("execution cancelled by caller")
                            except BaseException:
                                stop.set()
                                raise
                        stop.set()
                        raise _TerminationSignal(signum)
                    handler = terminate
                try:
                    signal.signal(sig, handler)
                    previous_handlers[sig] = previous
                except (OSError, ValueError):
                    continue
        try:
            try:
                return future.result()
            except _TerminationSignal as exc:
                stop.set()
                termination_signal = exc.signum
            except _CallerInterrupted:
                stop.set()
                raise KeyboardInterrupt from None
            except BaseException:
                stop.set()
                raise
        finally:
            for sig, previous in previous_handlers.items():
                with contextlib.suppress(OSError, ValueError):
                    signal.signal(sig, previous)
            executor.shutdown(wait=True)
        if termination_signal is not None:
            previous = previous_handlers.get(
                termination_signal, getattr(signal, "SIG_DFL", None),
            )
            _resume_termination(termination_signal, previous)
            check_cancelled()
        return None

    async def _play(self, board: chess.Board) -> chess.Move | None:
        deadline = current_deadline()
        assert deadline is not None
        stop = _CALLER_STOP.get()
        remaining_seconds(deadline)
        if stop is not None and stop.is_set():
            raise _CallerInterrupted("UCI engine action interrupted by caller")
        # Windows process creation requires SYSTEMROOT on some hosts.
        env = {key: os.environ[key] for key in ("SYSTEMROOT",) if key in os.environ}
        transport, engine = await asyncio.wait_for(
            chess.engine.UciProtocol.popen(
                [str(self.executable)], env=env, cwd=self.executable.parent,
                stderr=subprocess.DEVNULL, setpgrp=True,
            ),
            timeout=remaining_seconds(deadline),
        )
        search = asyncio.create_task(self._search(engine, board))
        try:
            while True:
                # Poll for cooperative cancellation as well as the elapsed deadline.
                timeout = min(0.05, remaining_seconds(deadline))
                if stop is not None and stop.is_set():
                    remaining_seconds(deadline)
                    raise _CallerInterrupted("UCI engine action interrupted by caller")
                done, _ = await asyncio.wait({search}, timeout=timeout)
                if done:
                    result = search.result()
                    remaining_seconds(deadline)
                    return result
        finally:
            search.cancel()
            # Closing a subprocess transport kills the direct child only, so kill
            # the whole engine group first: a wrapper script would otherwise leave
            # the real engine running. Then await the transport's exit even if the
            # process-tree helper itself fails (for example taskkill is absent).
            try:
                _kill_engine_process_group(transport)
            except Exception:
                pass
            finally:
                transport.close()
                try:
                    await engine.returncode
                finally:
                    await asyncio.gather(search, return_exceptions=True)

    async def _search(
        self, engine: chess.engine.UciProtocol, board: chess.Board,
    ) -> chess.Move | None:
        await engine.initialize()
        options = {"Threads": 1, "Hash": 16}
        await engine.configure({name: value for name, value in options.items()
                                if name in engine.options})
        result = await engine.play(board, chess.engine.Limit(depth=self.depth), ponder=False)
        return result.move
