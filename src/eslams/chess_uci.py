"""Local chess agent for an explicitly trusted UCI executable."""

from __future__ import annotations

import asyncio
import contextlib
import os
import select
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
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
    "eslams_uci_caller_stop",
    default=None,
)
_loop_signal_dispatch_active: bool = False
_deferred_loop_signals: list[tuple[object, object, int]] = []
_forwarded_loop_signals: set[int] = set()
_loop_installed_handlers: dict[int, object] = {}
_suppressed_loop_deliveries: set[int] = set()
_preinstalled_loop_signals: list[int] = []


class _EngineGroupState:
    """Process group of the engine owned by the current synchronous caller."""

    def __init__(self) -> None:
        self.pid: int | None = None


_ENGINE_GROUP: ContextVar[_EngineGroupState | None] = ContextVar(
    "eslams_uci_engine_group",
    default=None,
)


_POSIX_SUPERVISOR = r"""
import os, select, signal, subprocess, sys
executable = sys.argv[1]
watch_fd = int(sys.argv[2])
pid_fd = int(sys.argv[3])
try:
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
except (AttributeError, OSError):
    pass
stopping = False
def request_stop(signum, frame):
    global stopping
    stopping = True
signal.signal(signal.SIGTERM, request_stop)
try:
    os.write(pid_fd, (str(os.getpid()) + "\n").encode())
except OSError:
    pass
if sys.version_info >= (3, 11):
    child = subprocess.Popen([executable], process_group=0)
else:
    child = subprocess.Popen([executable], preexec_fn=os.setpgrp)
try:
    os.write(pid_fd, (str(child.pid) + "\n").encode())
except OSError:
    pass
try:
    os.close(pid_fd)
except OSError:
    pass
def stop_child():
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        os.waitpid(child.pid, 0)
    except OSError:
        pass
while True:
    try:
        pid, status = os.waitpid(child.pid, os.WNOHANG)
    except ChildProcessError:
        os._exit(1)
    if pid:
        if os.WIFEXITED(status):
            os._exit(os.WEXITSTATUS(status))
        signum = os.WTERMSIG(status)
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
        os._exit(128 + signum)
    if stopping:
        stop_child()
        os._exit(1)
    try:
        ready, _, _ = select.select([watch_fd], [], [], 0.05)
    except InterruptedError:
        continue
    if not ready:
        continue
    try:
        data = os.read(watch_fd, 1)
    except OSError:
        data = b""
    if not data:
        stop_child()
        os._exit(1)
"""


def _read_pid_lines(fd: int, count: int, deadline: float) -> list[int]:
    data = bytearray()
    pids: list[int] = []
    while len(pids) < count:
        while b"\n" in data and len(pids) < count:
            line, _, rest = data.partition(b"\n")
            data[:] = rest
            try:
                pids.append(int(bytes(line)))
            except ValueError:
                return []
        if len(pids) >= count:
            break
        wait = deadline - time.monotonic()
        if wait <= 0:
            break
        try:
            ready, _, _ = select.select([fd], [], [], wait)
        except (OSError, ValueError):
            break
        if not ready:
            break
        try:
            chunk = os.read(fd, 64)
        except OSError:
            break
        if not chunk:
            break
        data.extend(chunk)
    return pids


def _read_pid_line(fd: int, deadline: float) -> int | None:
    pids = _read_pid_lines(fd, 1, deadline)
    return pids[0] if pids else None


def _read_supervisor_child_pid(fd: int) -> int | None:
    """Read the engine process-group id sent by the POSIX supervisor."""
    deadline = time.monotonic() + 1.0
    pids = _read_pid_lines(fd, 2, deadline)
    return pids[1] if len(pids) >= 2 else None


def _wait_for_supervisor_exit(pid: int, timeout: float) -> bool:
    """Wait until the supervisor has killed and reaped its engine and exited."""
    if not (hasattr(os, "waitid") and hasattr(os, "WNOWAIT")):
        time.sleep(min(0.05, timeout))
        return False
    deadline = time.monotonic() + timeout
    flags = os.WEXITED | os.WNOHANG | os.WNOWAIT
    while True:
        try:
            info = os.waitid(os.P_PID, pid, flags)
        except ChildProcessError:
            return True
        except OSError:
            return False
        if info is not None:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def _signal_engine_group(state: _EngineGroupState | None, signum: int) -> None:
    if os.name != "posix" or state is None:
        return
    pid = state.pid
    if not isinstance(pid, int) or pid <= 0:
        return
    with contextlib.suppress(OSError, ValueError):
        os.killpg(pid, signum)


def _install_job_control_handlers(
    engine_group: _EngineGroupState,
    previous_handlers: dict[int, object],
    installed_handlers: dict[int, object],
    restartable_signals: set[int] | None = None,
) -> None:
    """Forward terminal stop/continue signals to the engine process group.

    The engine runs in its own process group (``setpgrp=True``), so a terminal
    Ctrl-Z or job-control continuation reaches only the caller. Forward both
    signals to the engine group so it stops and resumes with the caller instead
    of outliving a suspension while the caller's deadline polling is stopped.
    """
    if os.name != "posix":
        return
    for name in ("SIGTSTP", "SIGCONT"):
        candidate = getattr(signal, name, None)
        if candidate is None:
            continue
        sig = candidate
        try:
            previous = signal.getsignal(sig)
        except (OSError, ValueError):
            continue
        # SIGCONT resumes a stopped process even when the caller ignores it, and
        # the detached engine must resume with the caller too. SIGTSTP stays
        # skipped when ignored: no stop happens, so there is nothing to forward.
        if previous == signal.SIG_IGN and name != "SIGCONT":
            continue
        if name == "SIGTSTP":

            def suspend(
                signum: int,
                frame: object,
                _previous: object = previous,
            ) -> None:
                _signal_engine_group(engine_group, signum)
                if callable(_previous):
                    try:
                        _previous(signum, frame)
                    finally:
                        try:
                            still_owned = signal.getsignal(signum) is suspend
                        except (OSError, ValueError):
                            still_owned = False
                        if still_owned:
                            with contextlib.suppress(OSError, ValueError):
                                signal.signal(signum, suspend)
                        # This runs when the saved handler returns, which happens
                        # without suspension when the handler does not stop the
                        # caller (even if it also changes the disposition). Resume
                        # the engine unless the caller stayed stopped (in that
                        # case SIGCONT forwarding handles it).
                        resume_signal = getattr(signal, "SIGCONT", None)
                        if resume_signal is not None:
                            _signal_engine_group(engine_group, resume_signal)
                    return
                try:
                    # Restore the default stop so this process really suspends,
                    # then reinstall forwarding when SIGCONT resumes it.
                    signal.signal(signum, signal.SIG_DFL)
                    os.kill(os.getpid(), signum)
                finally:
                    with contextlib.suppress(OSError, ValueError):
                        signal.signal(signum, suspend)
                    # An orphaned caller keeps running after the self-signal
                    # (the kernel ignores default SIGTSTP for it); resume the
                    # engine so it does not stay stopped while the caller polls.
                    resume_signal = getattr(signal, "SIGCONT", None)
                    if resume_signal is not None:
                        _signal_engine_group(engine_group, resume_signal)

            handler = suspend
        else:

            def resume(
                signum: int,
                frame: object,
                _previous: object = previous,
            ) -> None:
                _signal_engine_group(engine_group, signum)
                if callable(_previous):
                    _previous(signum, frame)

            handler = resume
        previous_handlers[sig] = previous
        installed_handlers[sig] = handler
        loop_owned = _loop_signal_handle(sig, previous) is not None
        try:
            signal.signal(sig, handler)
        except (OSError, ValueError):
            previous_handlers.pop(sig, None)
            installed_handlers.pop(sig, None)
            continue
        if loop_owned:
            if restartable_signals is not None:
                restartable_signals.add(sig)
            if hasattr(signal, "siginterrupt"):
                with contextlib.suppress(OSError, ValueError):
                    signal.siginterrupt(sig, False)


def _restore_signal_handlers(
    previous_handlers: dict[int, object],
    installed_handlers: dict[int, object],
    restartable_signals: set[int],
) -> None:
    for sig, previous in previous_handlers.items():
        try:
            current_handler = signal.getsignal(sig)
        except (OSError, ValueError):
            continue
        if current_handler is not installed_handlers.get(sig):
            continue
        with contextlib.suppress(OSError, ValueError):
            signal.signal(sig, previous)
        if sig in restartable_signals and hasattr(signal, "siginterrupt"):
            with contextlib.suppress(OSError, ValueError):
                signal.siginterrupt(sig, False)


def _is_loop_signal_dispatcher(handler: object) -> bool:
    """Return whether a native handler is asyncio's loop signal dispatcher."""
    if handler is None:
        return False
    try:
        from asyncio import unix_events
    except ImportError:
        return False
    return handler is getattr(unix_events, "_sighandler_noop", None)


def _loop_signal_entry(signum: int) -> tuple[object, object] | None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    handlers = getattr(loop, "_signal_handlers", None)
    if not isinstance(handlers, dict):
        return None
    handle = handlers.get(signum)
    if handle is None:
        return None
    return loop, handle


def _loop_signal_handle(
    signum: int,
    native_handler: object,
) -> tuple[object, object] | None:
    if not _is_loop_signal_dispatcher(native_handler):
        return None
    return _loop_signal_entry(signum)


def _capture_preinstalled_loop_signals(
    loop: object,
    forwarded_signals: set[int],
) -> None:
    """Drain wakeup bytes queued before forwarding was installed.

    Bytes for forwarded loop-owned signals are held so their callbacks can be
    dispatched without granting a suppression credit that belongs to a later
    native handler invocation. All other bytes go back to the loop's own
    signal processing immediately.
    """
    wakeup_socket = getattr(loop, "_ssock", None)
    recv = getattr(wakeup_socket, "recv", None)
    if recv is None:
        return
    preinstalled: list[int] = []
    others = bytearray()
    try:
        while True:
            byte = recv(1)
            if not byte:
                break
            if byte[0] in forwarded_signals:
                preinstalled.append(byte[0])
            else:
                others.extend(byte)
    except (BlockingIOError, InterruptedError, OSError):
        pass
    if preinstalled:
        _preinstalled_loop_signals.extend(preinstalled)
    if others:
        process_data = getattr(loop, "_process_self_data", None)
        if callable(process_data):
            process_data(bytes(others))


def _flush_preinstalled_loop_signals() -> None:
    if not _preinstalled_loop_signals:
        return
    signals = bytes(_preinstalled_loop_signals)
    _preinstalled_loop_signals.clear()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    process_data = getattr(loop, "_process_self_data", None)
    if callable(process_data):
        process_data(signals)


def _consume_loop_signal_delivery(loop: object, signum: int) -> list[int]:
    """Remove the wakeup byte that would dispatch this signal a second time.

    Return the other signals whose wakeup bytes were drained first so the
    caller can forward those loop-owned signals directly instead of scheduling
    them for a second delivery.
    """
    wakeup_socket = getattr(loop, "_ssock", None)
    recv = getattr(wakeup_socket, "recv", None)
    if recv is None:
        return []
    pending = bytearray()
    try:
        while True:
            byte = recv(1)
            if not byte:
                break
            if byte[0] == signum:
                break
            pending.extend(byte)
    except (BlockingIOError, InterruptedError, OSError):
        pass
    return list(pending)


def _run_loop_signal_handler(loop: object, handle: object) -> None:
    """Invoke a loop signal callback with asyncio's context and error handling."""
    callback = getattr(handle, "_callback", None)
    if callback is None:
        return
    args = getattr(handle, "_args", ())
    context = getattr(handle, "_context", None)
    try:
        if context is not None:
            context.run(callback, *args)
        else:
            callback(*args)
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as exc:
        report = getattr(loop, "call_exception_handler", None)
        if callable(report):
            report(
                {
                    "message": f"Exception in callback {handle!r}",
                    "exception": exc,
                    "handle": handle,
                }
            )
        else:
            raise


def _dispatch_loop_signal(signum: int, loop_owned: bool) -> bool:
    """Run the loop's signal callback directly while the loop is blocked."""
    global _loop_signal_dispatch_active
    if not loop_owned:
        return False
    found = _loop_signal_entry(signum)
    if found is None:
        return False
    loop, handle = found
    if getattr(handle, "_callback", None) is None:
        return True
    # A direct dispatch of this signal from an earlier drained wakeup byte
    # already ran its loop callback. Consume the matching Python-level
    # delivery here without draining further socket bytes, which may belong
    # to signals that still need to reach the loop.
    if signum in _suppressed_loop_deliveries:
        _suppressed_loop_deliveries.remove(signum)
        return True
    drained = _consume_loop_signal_delivery(loop, signum) or ()
    pending_entries: list[tuple[object, object, int]] = []
    unhandled = bytearray()
    preinstalled = list(_preinstalled_loop_signals)
    _preinstalled_loop_signals.clear()
    for other in preinstalled:
        other_found = _loop_signal_entry(other)
        if (
            other in _forwarded_loop_signals
            and other_found is not None
            and getattr(other_found[1], "_callback", None) is not None
        ):
            # A pre-installation byte still represents a real signal and runs
            # its callback, but no native handler invocation stays pending for
            # it, so it must not grant a suppression credit.
            pending_entries.append((other_found[0], other_found[1], other))
            continue
        if other:
            unhandled.append(other)
    for other in drained:
        if other in _forwarded_loop_signals:
            other_found = _loop_signal_entry(other)
            if other_found is not None and getattr(other_found[1], "_callback", None) is not None:
                # asyncio schedules one callback per wakeup byte, so each
                # drained byte must run its callback. Python may coalesce the
                # pending native handler invocation for the same signal, so
                # one suppression credit per signal covers that delivery.
                pending_entries.append((other_found[0], other_found[1], other))
                _suppressed_loop_deliveries.add(other)
                continue
        unhandled.append(other)
    process_data = getattr(loop, "_process_self_data", None)
    if unhandled and callable(process_data):
        process_data(unhandled)
    if _loop_signal_dispatch_active:
        _deferred_loop_signals.append((loop, handle, signum))
        _deferred_loop_signals.extend(pending_entries)
        return True
    _loop_signal_dispatch_active = True
    try:
        _run_loop_signal_handler(loop, handle)
        _deferred_loop_signals.extend(pending_entries)
        while _deferred_loop_signals:
            pending_loop, pending_handle, pending_signum = _deferred_loop_signals.pop(0)
            _run_loop_signal_handler(pending_loop, pending_handle)
            _keep_loop_signal_forwarding(
                pending_signum,
                _loop_installed_handlers.get(pending_signum),
                pending_signum in _forwarded_loop_signals,
            )
    finally:
        _deferred_loop_signals.clear()
        _loop_signal_dispatch_active = False
    return True


def _keep_loop_signal_forwarding(
    signum: int,
    installed_handler: object,
    loop_owned: bool,
) -> None:
    """Keep forwarding after a loop callback re-registers the same signal.

    ``loop.add_signal_handler`` replaces the temporary OS handler with
    asyncio's native no-op dispatcher. While the synchronous caller is blocked
    in ``future.result()``, the loop cannot run that dispatcher, so reinstall
    our forwarding handler when the updated disposition is still loop-owned.
    """
    if not loop_owned or installed_handler is None:
        return
    try:
        current = signal.getsignal(signum)
    except (OSError, ValueError):
        return
    if current is installed_handler or not _is_loop_signal_dispatcher(current):
        return
    try:
        signal.signal(signum, installed_handler)  # type: ignore[arg-type]
    except (OSError, ValueError):
        return
    if hasattr(signal, "siginterrupt"):
        with contextlib.suppress(OSError, ValueError):
            signal.siginterrupt(signum, False)


class _CallerInterrupted(Exception):
    """The synchronous caller that owns this action was interrupted."""


class _TerminationSignal(KeyboardInterrupt):
    """A POSIX termination signal interrupted the synchronous caller.

    asyncio.Handle._run re-raises KeyboardInterrupt instead of logging and
    discarding it, so a signal delivered during a non-task callback still
    reaches the outer cleanup path and the saved disposition.
    """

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
                capture_output=True,
                check=False,
            )
        return
    # Ask the supervisor to kill the engine group and reap its child before
    # it exits. Killing the supervisor first leaves the engine adopted by a
    # subreaper caller as an unreaped zombie (#324 follow-up).
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except PermissionError:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGTERM)


def _task_cancellation_count(task: object | None) -> int:
    """Read a task's cancellation request count, including on Python 3.10."""
    if task is None:
        return 0
    cancelling = getattr(task, "cancelling", None)
    if callable(cancelling):
        return int(cancelling())
    if getattr(task, "_must_cancel", False):
        return 1
    waiter = getattr(task, "_fut_waiter", None)
    if waiter is not None and getattr(waiter, "cancelled", lambda: False)():
        return 1
    return 0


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
        engine_group = _EngineGroupState()
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            previous_handlers: dict[int, object] = {}
            installed_handlers: dict[int, object] = {}
            restartable_signals: set[int] = set()
            termination_signal: int | None = None
            token = _ENGINE_GROUP.set(engine_group)
            try:
                if threading.current_thread() is threading.main_thread():
                    _install_job_control_handlers(
                        engine_group,
                        previous_handlers,
                        installed_handlers,
                        restartable_signals,
                    )
                    if os.name == "posix":
                        for name in ("SIGHUP", "SIGTERM", "SIGQUIT"):
                            candidate = getattr(signal, name, None)
                            if candidate is None:
                                continue
                            sig = candidate
                            try:
                                previous = signal.getsignal(sig)
                            except (OSError, ValueError):
                                continue
                            if previous == signal.SIG_IGN:
                                continue

                            def terminate(
                                signum: int,
                                frame: object,
                                _previous: object = previous,
                            ) -> None:
                                if callable(_previous):
                                    _previous(signum, frame)
                                    check_cancelled()
                                    return
                                _signal_engine_group(engine_group, signum)
                                raise _TerminationSignal(signum)

                            previous_handlers[sig] = previous
                            installed_handlers[sig] = terminate
                            try:
                                signal.signal(sig, terminate)
                            except (OSError, ValueError):
                                previous_handlers.pop(sig, None)
                                installed_handlers.pop(sig, None)
                try:
                    return asyncio.run(self._play(board))
                except _TerminationSignal as exc:
                    termination_signal = exc.signum
            finally:
                _restore_signal_handlers(
                    previous_handlers,
                    installed_handlers,
                    restartable_signals,
                )
                _ENGINE_GROUP.reset(token)
            if termination_signal is not None:
                previous = previous_handlers.get(
                    termination_signal,
                    getattr(signal, "SIG_DFL", None),
                )
                _resume_termination(termination_signal, previous)
            return None

        # A synchronous library caller may already own the thread's event loop.
        # Join this worker so even a cancelled run waits for the engine to exit.
        # The engine has its own process group, so terminal SIGINT reaches only
        # the caller. Forward that interruption to the worker and its engine
        # instead of leaving the search running until the action deadline.
        stop = threading.Event()
        context = copy_context()
        caller_task = asyncio.current_task()
        initial_cancelling = _task_cancellation_count(caller_task)

        def has_new_cancellation() -> bool:
            return _task_cancellation_count(asyncio.current_task()) > initial_cancelling

        def run_play() -> chess.Move | None:
            token = _CALLER_STOP.set(stop)
            group_token = _ENGINE_GROUP.set(engine_group)
            try:
                return asyncio.run(self._play(board))
            finally:
                _ENGINE_GROUP.reset(group_token)
                _CALLER_STOP.reset(token)

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(context.run, run_play)
        previous_handlers: dict[int, object] = {}
        installed_handlers: dict[int, object] = {}
        restartable_signals: set[int] = set()
        termination_signal: int | None = None
        try:
            if threading.current_thread() is threading.main_thread():
                signal_specs = [signal.SIGINT]
                if os.name == "posix":
                    for name in ("SIGHUP", "SIGTERM", "SIGQUIT"):
                        candidate = getattr(signal, name, None)
                        if candidate is not None:
                            signal_specs.append(candidate)
                try:
                    running_loop = asyncio.get_running_loop()
                except RuntimeError:
                    running_loop = None
                if running_loop is not None:
                    owned: set[int] = set()
                    for sig in signal_specs:
                        try:
                            current_handler = signal.getsignal(sig)
                        except (OSError, ValueError):
                            continue
                        if _loop_signal_handle(sig, current_handler) is not None:
                            owned.add(sig)
                    _capture_preinstalled_loop_signals(running_loop, owned)
                for sig in signal_specs:
                    try:
                        previous = signal.getsignal(sig)
                    except (OSError, ValueError):
                        continue
                    if previous == signal.SIG_IGN:
                        continue
                    loop_owned = _loop_signal_handle(sig, previous) is not None
                    if sig == signal.SIGINT:

                        def interrupt(
                            signum: int,
                            frame: object,
                            _previous: object = previous,
                            _loop_owned: bool = loop_owned,
                        ) -> None:
                            if callable(_previous):
                                try:
                                    if not _dispatch_loop_signal(signum, _loop_owned):
                                        _previous(signum, frame)
                                    else:
                                        _keep_loop_signal_forwarding(
                                            signum,
                                            installed_handlers.get(signum),
                                            _loop_owned,
                                        )
                                    check_cancelled()
                                    if not has_new_cancellation():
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
                            signum: int,
                            frame: object,
                            _previous: object = previous,
                            _loop_owned: bool = loop_owned,
                        ) -> None:
                            if callable(_previous):
                                # Let a saved handler or event-loop callback run first.
                                # A reload handler may return without requesting
                                # cancellation, in which case the search continues.
                                try:
                                    if not _dispatch_loop_signal(signum, _loop_owned):
                                        _previous(signum, frame)
                                    else:
                                        _keep_loop_signal_forwarding(
                                            signum,
                                            installed_handlers.get(signum),
                                            _loop_owned,
                                        )
                                    check_cancelled()
                                    if not has_new_cancellation():
                                        return
                                    # Cancellation was requested; stop the engine before
                                    # the blocked future.result() waits for the deadline.
                                    raise ExecutionCancelled("execution cancelled by caller")
                                except BaseException:
                                    stop.set()
                                    raise
                            stop.set()
                            raise _TerminationSignal(signum)

                        handler = terminate
                    previous_handlers[sig] = previous
                    installed_handlers[sig] = handler
                    if loop_owned:
                        restartable_signals.add(sig)
                    try:
                        signal.signal(sig, handler)
                    except (OSError, ValueError):
                        previous_handlers.pop(sig, None)
                        installed_handlers.pop(sig, None)
                        restartable_signals.discard(sig)
                        _loop_installed_handlers.pop(sig, None)
                        continue
                    if loop_owned:
                        _forwarded_loop_signals.add(sig)
                        _loop_installed_handlers[sig] = handler
                    if loop_owned and hasattr(signal, "siginterrupt"):
                        with contextlib.suppress(OSError, ValueError):
                            signal.siginterrupt(sig, False)
                _install_job_control_handlers(
                    engine_group,
                    previous_handlers,
                    installed_handlers,
                    restartable_signals,
                )
            try:
                while not future.done():
                    try:
                        return future.result(timeout=0.05)
                    except FutureTimeoutError:
                        pass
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
            _restore_signal_handlers(
                previous_handlers,
                installed_handlers,
                restartable_signals,
            )
            # Only the main-thread invocation that installed signal handlers
            # owns the shared forwarding state. A concurrent action that ran on
            # another thread must not clear the active caller's bookkeeping.
            if installed_handlers:
                _forwarded_loop_signals.clear()
                _loop_installed_handlers.clear()
                _suppressed_loop_deliveries.clear()
            _flush_preinstalled_loop_signals()
            executor.shutdown(wait=True)
        if termination_signal is not None:
            previous = previous_handlers.get(
                termination_signal,
                getattr(signal, "SIG_DFL", None),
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
        command = [str(self.executable)]
        popen_kwargs: dict[str, object] = {
            "env": env,
            "cwd": self.executable.parent,
            "stderr": subprocess.DEVNULL,
            "setpgrp": True,
        }
        death_write_fd: int | None = None
        death_read_fd: int | None = None
        pid_write_fd: int | None = None
        pid_read_fd: int | None = None
        engine_pid: int | None = None
        try:
            if os.name == "posix":
                # A supervisor owns the engine process group and watches a pipe
                # held by this process. When this process dies (for example from
                # SIGTERM in a worker thread, where Python handlers cannot run),
                # the pipe closes and the supervisor kills the whole group,
                # including engine descendants started by a non-exec wrapper.
                death_read_fd, death_write_fd = os.pipe()
                pid_read_fd, pid_write_fd = os.pipe()
                command = [
                    sys.executable,
                    "-I",
                    "-c",
                    _POSIX_SUPERVISOR,
                    str(self.executable),
                    str(death_read_fd),
                    str(pid_write_fd),
                ]
                popen_kwargs["pass_fds"] = (death_read_fd, pid_write_fd)
            try:
                popen_task = asyncio.ensure_future(
                    chess.engine.UciProtocol.popen(command, **popen_kwargs)
                )
                supervisor_pid: int | None = None
                try:
                    done, _ = await asyncio.wait(
                        {popen_task},
                        timeout=remaining_seconds(deadline),
                    )
                except BaseException:
                    # On startup interruption, close the watch pipe and let the
                    # supervisor kill and reap the engine group before
                    # cancelling transport startup, as on the deadline path.
                    if death_write_fd is not None:
                        if pid_read_fd is not None:
                            supervisor_pid = _read_pid_line(
                                pid_read_fd,
                                time.monotonic() + 0.25,
                            )
                        with contextlib.suppress(OSError):
                            os.close(death_write_fd)
                        death_write_fd = None
                    if supervisor_pid is not None and os.name == "posix":
                        _wait_for_supervisor_exit(supervisor_pid, 2.0)
                    popen_task.cancel()
                    with contextlib.suppress(BaseException):
                        await popen_task
                    raise
                if not done:
                    # Close the watch pipe, then let the supervisor kill and
                    # reap the engine group before cancelling transport startup.
                    # Cancelling first runs transport.close(), which can SIGKILL
                    # the supervisor before it handles the pipe EOF, leaving the
                    # detached engine holding its stdout open.
                    if death_write_fd is not None:
                        if pid_read_fd is not None:
                            supervisor_pid = _read_pid_line(
                                pid_read_fd,
                                time.monotonic() + 0.25,
                            )
                        with contextlib.suppress(OSError):
                            os.close(death_write_fd)
                        death_write_fd = None
                    if supervisor_pid is not None and os.name == "posix":
                        _wait_for_supervisor_exit(supervisor_pid, 2.0)
                    popen_task.cancel()
                    with contextlib.suppress(BaseException):
                        await popen_task
                    raise TimeoutError
                transport, engine = popen_task.result()
                if pid_write_fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(pid_write_fd)
                    pid_write_fd = None
                if pid_read_fd is not None:
                    engine_pid = _read_supervisor_child_pid(pid_read_fd)
            except BaseException:
                if death_write_fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(death_write_fd)
                    death_write_fd = None
                raise
        finally:
            for fd in (death_read_fd, pid_read_fd, pid_write_fd):
                if fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(fd)
        group_state = _ENGINE_GROUP.get()
        if group_state is not None:
            if isinstance(engine_pid, int) and engine_pid > 0:
                group_state.pid = engine_pid
            else:
                process = transport.get_extra_info("subprocess")
                pid = getattr(process, "pid", None)
                if isinstance(pid, int) and pid > 0:
                    group_state.pid = pid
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
                try:
                    # Let the supervisor kill and reap the engine before closing
                    # the transport: close() kills its direct child immediately.
                    try:
                        with contextlib.suppress(TimeoutError, asyncio.TimeoutError):
                            await asyncio.wait_for(
                                asyncio.shield(engine.returncode),
                                timeout=3.0,
                            )
                    finally:
                        # Cancellation while waiting must still close the
                        # transport and release the watch-pipe descriptor.
                        transport.close()
                        if death_write_fd is not None:
                            with contextlib.suppress(OSError):
                                os.close(death_write_fd)
                            death_write_fd = None
                        if group_state is not None:
                            group_state.pid = None
                    await engine.returncode
                finally:
                    await asyncio.gather(search, return_exceptions=True)

    async def _search(
        self,
        engine: chess.engine.UciProtocol,
        board: chess.Board,
    ) -> chess.Move | None:
        await engine.initialize()
        options = {"Threads": 1, "Hash": 16}
        await engine.configure(
            {name: value for name, value in options.items() if name in engine.options}
        )
        result = await engine.play(board, chess.engine.Limit(depth=self.depth), ponder=False)
        return result.move
