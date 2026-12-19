"""Small FastAPI server wrapper for building /act agents."""

from __future__ import annotations

import asyncio
import time
from inspect import isawaitable, iscoroutinefunction
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from eslams.protocol import ActRequest, ActResponse, ProtocolError
from eslams.request_limits import (
    DEFAULT_REQUEST_BYTES,
    RequestBodyLimitMiddleware,
    RequestCapacity,
    RequestLease,
)


class AgentServer:
    def __init__(
        self,
        *,
        title: str = "eSlams Agent",
        agent_id: str = "custom-agent",
        version: str = "1",
        max_request_bytes: int = DEFAULT_REQUEST_BYTES,
        max_concurrent_requests: int = 32,
        max_in_flight_bytes: int | None = None,
    ) -> None:
        self.title = title
        self.agent_id = agent_id
        self.version = version
        self.app = FastAPI(title=title)
        pool = RequestCapacity(
            max_concurrent_requests,
            max_request_bytes * 8 if max_in_flight_bytes is None else max_in_flight_bytes,
        )
        self.app.add_middleware(
            RequestBodyLimitMiddleware, max_bytes=max_request_bytes, capacity=pool,
        )
        self._handler: Callable[[ActRequest], Any] | None = None
        self.app.post("/act")(self._act)
        self.app.get("/health")(self._health)

    def act(self, func: Callable[[ActRequest], Any]) -> Callable[[ActRequest], Any]:
        self._handler = func
        return func

    async def _health(self) -> dict[str, Any]:
        return {"status": "ok", "agent_id": self.agent_id, "version": self.version,
                "supported_protocol_versions": ["eslams-act-v1", "eslams-act-v2"]}

    async def _act(self, payload: dict[str, Any], http_request: Request) -> dict[str, Any]:
        handler = self._handler
        if handler is None:
            raise HTTPException(status_code=503, detail="No /act handler registered")
        lease: RequestLease = http_request.state.agent_request
        try:
            request = ActRequest.from_mapping(payload)
            budget = request.time_budget_ms
            try:
                deadline = lease.started + budget / 1000 if budget is not None else None
            except OverflowError as exc:
                raise ProtocolError("time_budget_ms exceeds host timer range") from exc

            def remaining() -> float | None:
                if deadline is None:
                    return None
                seconds = deadline - time.monotonic()
                if seconds <= 0:
                    raise HTTPException(status_code=504, detail="agent deadline expired")
                return seconds

            def call() -> Any:
                remaining()  # Includes time spent waiting for a thread.
                return handler(request)

            async def dispatch() -> Any:
                result = call() if iscoroutinefunction(handler) else await run_in_threadpool(call)
                return await result if isawaitable(result) else result

            timeout = remaining()
            lease.task = asyncio.create_task(dispatch())
            try:
                done, _ = await asyncio.wait({lease.task}, timeout=timeout)
                if not done:
                    raise HTTPException(status_code=504, detail="agent deadline expired")
                value = lease.task.result()
                remaining()
            finally:
                if iscoroutinefunction(handler) and not lease.task.done():
                    lease.task.cancel()
            if isinstance(value, ActResponse):
                response = value
            elif isinstance(value, dict):
                response = ActResponse.from_mapping(value)
            else:
                response = ActResponse(action=value)
            payload = ActResponse.from_mapping(response.to_dict()).to_dict()
            remaining()
            return payload
        except ProtocolError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def run(self, *, host: str = "127.0.0.1", port: int = 8000) -> None:
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("port must be an integer between 1 and 65535")
        import uvicorn

        uvicorn.run(self.app, host=host, port=port)
