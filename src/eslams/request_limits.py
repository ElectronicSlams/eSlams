"""Host-configurable ASGI body admission before JSON parsing or agent callbacks."""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_REQUEST_BYTES = 1024 * 1024


class RequestCapacity:
    """Per-app reservation pool. No waiting queue or cross-worker state."""

    def __init__(self, max_requests: int, max_bytes: int) -> None:
        for value in (max_requests, max_bytes):
            if type(value) is not int or value < 1:
                raise ValueError("request and byte capacity must be positive integers")
        self._lock = threading.Lock()
        self._available = max_requests
        self._bytes = max_bytes

    def reserve(self, size: int) -> RequestLease | None:
        with self._lock:
            if not self._available or size > self._bytes:
                return None
            self._available -= 1
            self._bytes -= size
        return RequestLease(self, size)

    def release(self, size: int) -> None:
        with self._lock:
            self._available += 1
            self._bytes += size


class RequestLease:
    """Keep late synchronous handlers charged until they actually return."""

    def __init__(self, pool: RequestCapacity, size: int) -> None:
        self.started = time.monotonic()
        self.task: asyncio.Task[Any] | None = None
        self._pool = pool
        self._size = size

    def close(self) -> None:
        if self.task is None:
            self._pool.release(self._size)
        elif self.task.done():
            self._finish(self.task)
        else:
            self.task.add_done_callback(self._finish)

    def _finish(self, task: asyncio.Task[Any]) -> None:
        if not task.cancelled():
            task.exception()  # Consume a late failure without emitting its payload.
        self._pool.release(self._size)


class RequestBodyLimitMiddleware:
    def __init__(
        self, app: ASGIApp, *, max_bytes: int = DEFAULT_REQUEST_BYTES,
        capacity: RequestCapacity | None = None,
    ) -> None:
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
            raise ValueError("max_request_bytes must be a positive host resource choice")
        self.app = app
        self.max_bytes = max_bytes
        self.capacity = capacity

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declarations = [v for k, v in scope.get("headers", []) if k.lower() == b"content-length"]
        declared: int | None = None
        if declarations:
            try:
                if len(declarations) != 1 or len(declarations[0]) > 32:
                    raise ValueError("invalid length")
                raw = declarations[0]
                if not raw or not raw.isdigit():
                    raise ValueError("invalid length")
                declared = int(raw)
            except ValueError:
                await self._reject(send, 400)
                return
            if declared > self.max_bytes:
                await self._reject(send, 413)
                return
        lease = None
        if self.capacity is not None:
            lease = self.capacity.reserve(self.max_bytes if declared is None else declared)
            if lease is None:
                await self._reject(send, 503)
                return
            scope.setdefault("state", {})["agent_request"] = lease
        try:
            await self._receive_body(scope, receive, send, declared)
        finally:
            if lease is not None:
                lease.close()

    async def _receive_body(
        self, scope: Scope, receive: Receive, send: Send, declared: int | None,
    ) -> None:
        admitted_body = bytearray()
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body = message.get("body", b"")
            if message["type"] != "http.request" or not isinstance(body, bytes):
                await self._reject(send, 400)
                return
            size += len(body)
            if size > self.max_bytes:
                await self._reject(send, 413)
                return
            if declared is not None and size > declared:
                await self._reject(send, 400)
                return
            admitted_body.extend(body)
            if not message.get("more_body", False):
                break
        if declared is not None and size != declared:
            await self._reject(send, 400)
            return
        delivered = False

        async def admitted_receive() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(admitted_body), "more_body": False}
            return await receive()

        await self.app(scope, admitted_receive, send)

    @staticmethod
    async def _reject(send: Send, status: int) -> None:
        body = (b'{"detail":"request body exceeds host byte admission policy"}' if status == 413
                else b'{"detail":"invalid request body framing"}')
        if status == 503:
            body = b'{"detail":"agent request capacity is occupied"}'
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
