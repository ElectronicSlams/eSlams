"""Keep one command's stream failures separate from its operation status."""

from __future__ import annotations

import argparse
import errno
import json
import os
import select
import stat
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Protocol

_WRITING = threading.RLock()


def _after_fork() -> None:
    global _WRITING
    _WRITING = threading.RLock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


@contextmanager
def _record_lock(fd: int) -> Iterator[None]:
    """Coordinate long writes by cooperating processes on supported FIFOs."""
    if sys.platform == "linux" and stat.S_ISFIFO(os.fstat(fd).st_mode):
        import fcntl

        try:
            fcntl.lockf(fd, fcntl.LOCK_EX)
        except OSError as exc:
            if exc.errno not in {errno.EINVAL, errno.ENOLCK, errno.ENOTSUP, errno.ESPIPE}:
                raise
        else:
            try:
                yield
            finally:
                fcntl.lockf(fd, fcntl.LOCK_UN)
            return
    yield


def _send(stream: IO[str] | None, message: str) -> None:
    if stream is None:
        raise OSError(errno.EBADF, "closed output descriptor")
    with _WRITING:
        if sys.platform == "win32" or (
            stream is not sys.__stdout__ and stream is not sys.__stderr__
        ) or stream.isatty():
            stream.write(message)
            stream.flush()
            return
        # Keep text and its newline in one syscall for pipe-sized rows.
        # Direct writes leave no bytes for interpreter shutdown to retry.
        stream.flush()
        fd = stream.fileno()
        with _record_lock(fd):
            encoding = getattr(stream, "encoding", None) or "utf-8"
            errors = getattr(stream, "errors", None) or "strict"
            remaining = memoryview(message.encode(encoding, errors))
            while remaining:
                written = os.write(fd, remaining)
                if written <= 0:
                    raise OSError("incomplete console write")
                remaining = remaining[written:]


def _destination(args: argparse.Namespace) -> str | None:
    if args.command == "init":
        return "runs/ and agents/"
    if args.command == "run":
        return str(args.output_dir)
    if args.command == "agent" and args.agent_command == "test":
        return "runs/protocol-tests"
    if args.command == "replay" and args.artifact != "validate-public":
        return str(args.output or Path(args.artifact).parent)
    if args.command == "models" and args.models_command == "update":
        return str(args.output)
    if args.command == "bench" and args.json is not None:
        return str(args.json)
    if getattr(args, "out", None) is not None:
        return str(args.out)
    return None


def _check_sink() -> None:
    stream = sys.stdout
    if stream is None or getattr(stream, "closed", False):
        raise OSError(errno.EBADF, "closed stdout")
    if stream is not sys.__stdout__ or sys.platform == "win32":
        return
    fd = stream.fileno()
    info = os.fstat(fd)
    if stat.S_ISCHR(info.st_mode):
        os.write(fd, b"")
    if hasattr(select, "poll") and stat.S_ISFIFO(info.st_mode):
        poll = select.poll()
        poll.register(fd, select.POLLOUT)
        if any(mask & (select.POLLERR | select.POLLHUP | select.POLLNVAL)
               for _, mask in poll.poll(0)):
            raise BrokenPipeError(errno.EPIPE, "closed reader")


@dataclass
class CommandOutput:
    failure: OSError | ValueError | None = None
    diagnostic_failed: bool = False
    destination: str | None = None
    refused: bool = False
    identity: str = ""

    def flush(self, *, diagnostic: bool = False) -> None:
        stream = sys.stderr if diagnostic else sys.stdout
        if stream is None:
            return
        try:
            stream.flush()
        except (ValueError, OSError) as error:
            self._failed(error, diagnostic)

    def _failed(self, error: OSError | ValueError, diagnostic: bool) -> None:
        if diagnostic:
            self.diagnostic_failed = True
        elif self.failure is None:
            self.failure = error

    def send(self, message: str, *, diagnostic: bool = False) -> None:
        if diagnostic:
            self.flush()
            if self.diagnostic_failed:
                return
            if self.identity:
                message = message.rstrip("\n") + " " + self.identity + "\n"
        elif self.failure is not None:
            return
        try:
            _send(sys.stderr if diagnostic else sys.stdout, message)
        except (OSError, ValueError) as error:
            self._failed(error, diagnostic)

    def finish(self, status: int) -> int:
        self.flush()
        if self.failure is not None:
            if self.refused:
                self.send("error: stdout unavailable. No work started.\n", diagnostic=True)
            elif self.destination is not None:
                target = json.dumps(self.destination)
                self.send(
                    f"error: lost stdout confirmation. Check {target} before retrying.\n",
                    diagnostic=True,
                )
            elif isinstance(self.failure, BrokenPipeError):
                return status
            else:
                self.send("error: cannot write to stdout.\n", diagnostic=True)
            return status or 1
        return status


_ACTIVE: ContextVar[CommandOutput | None] = ContextVar("cli_output", default=None)


@contextmanager
def command_output() -> Iterator[CommandOutput]:
    state = CommandOutput()
    token = _ACTIVE.set(state)
    try:
        yield state
    finally:
        state.flush()
        state.flush(diagnostic=True)
        _ACTIVE.reset(token)


def prepare_output(args: argparse.Namespace) -> bool:
    state = _ACTIVE.get()
    if state is None:
        return True
    state.destination = _destination(args)
    if args.command == "run":
        state.identity = (
            f"run_id={json.dumps(args.run_id)} seed={args.seed} "
            f"case_id={json.dumps(args.case_id)} pid={os.getpid()}"
        )
    try:
        _check_sink()
    except (OSError, ValueError) as error:
        state.failure = error
        if state.destination is not None:
            state.refused = True
            return False
        # No validation or scoring result is needed to end a listing.
        if args.command in {"catalogue", "models", "arenas"}:
            return False
    return True


def record_output(path: Path) -> None:
    state = _ACTIVE.get()
    if state is not None:
        state.destination = str(path)


def emit(value: object, *, diagnostic: bool = False) -> None:
    (_ACTIVE.get() or CommandOutput()).send(str(value) + "\n", diagnostic=diagnostic)


class _Writer(Protocol):
    def write(self, text: str, /) -> object: ...


class ConsoleParser(argparse.ArgumentParser):
    def _print_message(self, message: str, file: _Writer | None = None) -> None:
        if message:
            if file is not None and file is not sys.stdout and file is not sys.stderr:
                file.write(message)
            else:
                (_ACTIVE.get() or CommandOutput()).send(message, diagnostic=file is sys.stderr)
