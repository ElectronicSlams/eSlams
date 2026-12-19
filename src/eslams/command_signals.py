"""Scope termination handling to an active command on the main thread."""

from __future__ import annotations

import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import FrameType
from typing import Any


class CommandInterrupted(BaseException):
    """Unwind command resources without turning a signal into an agent error."""

    def __init__(self, number: int) -> None:
        self.number = number
        super().__init__(signal.Signals(number).name)


@dataclass
class _Stop:
    deferred: int = 0
    pending: int = 0

    def interrupt(self, number: int, frame: FrameType | None) -> None:
        # Once cleanup starts a second Ctrl-C must not interrupt it.
        if self.pending:
            return
        self.pending = number
        if not self.deferred:
            raise CommandInterrupted(number)


_active: ContextVar[_Stop | None] = ContextVar("command_stop", default=None)


@contextmanager
def defer_interrupts() -> Iterator[None]:
    """Complete a short install/rollback before surfacing a pending stop."""
    stop = _active.get()
    if stop is None or threading.current_thread() is not threading.main_thread() or stop.pending:
        yield
        return
    stop.deferred += 1
    try:
        yield
    finally:
        stop.deferred -= 1
    if not stop.deferred and stop.pending:
        raise CommandInterrupted(stop.pending)


@contextmanager
def command_signals() -> Iterator[None]:
    """Restore the embedding process's handlers and mask even on parsing errors."""
    if threading.current_thread() is not threading.main_thread() or _active.get() is not None:
        yield
        return
    stop = _Stop()
    token = _active.set(stop)
    saved: dict[int, Any] = {}
    change_mask = getattr(signal, "pthread_sigmask", None)
    prior_mask = None
    try:
        for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT", "SIGPIPE"):
            number = getattr(signal, name, None)
            if number is None:
                continue
            previous = signal.getsignal(number)
            if previous not in (signal.SIG_DFL, signal.SIG_IGN, signal.default_int_handler):
                continue  # A host application manages this signal.
            saved[number] = previous
            # Python writes must raise BrokenPipeError. Exec children regain
            # the default SIGPIPE disposition through subprocess.restore_signals.
            signal.signal(number, signal.SIG_IGN if name == "SIGPIPE" else stop.interrupt)
        if change_mask is not None:
            # Save before unblocking. Delivery of an already pending signal
            # can interrupt the call that unblocks it.
            prior_mask = change_mask(getattr(signal, "SIG_BLOCK", None), set())
            change_mask(getattr(signal, "SIG_UNBLOCK", None), set(saved))
        yield
    finally:
        if prior_mask is not None and change_mask is not None:
            change_mask(getattr(signal, "SIG_SETMASK", None), prior_mask)
        for number, previous in saved.items():
            signal.signal(number, previous)
        _active.reset(token)
