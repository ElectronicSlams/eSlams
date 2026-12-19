"""Small in-process checks for admission, deadlines and capacity release."""

import asyncio
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from test_model_agents import _request

from eslams.agent import AgentServer
from eslams.request_limits import RequestBodyLimitMiddleware, RequestCapacity


@pytest.mark.parametrize("requests,capacity", [(1, 32), (4, 8)])
def test_saturation_rejects_before_buffering_and_returns_capacity(requests, capacity):
    async def exercise():
        pool = RequestCapacity(requests, capacity)
        dispatched = asyncio.Event()
        resume = asyncio.Event()

        async def handler(scope, receive, send):
            await receive()
            dispatched.set()
            await resume.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def request(body, *, read_allowed):
            statuses = []

            async def receive():
                assert read_allowed
                return {"type": "http.request", "body": body}

            async def send(message):
                if message["type"] == "http.response.start":
                    statuses.append(message["status"])

            scope = {"type": "http", "headers": [(b"content-length", str(len(body)).encode())]}
            await middleware(scope, receive, send)
            return statuses

        middleware = RequestBodyLimitMiddleware(handler, max_bytes=16, capacity=pool)
        first = asyncio.create_task(request(b"123456", read_allowed=True))
        await asyncio.wait_for(dispatched.wait(), 2)
        try:
            assert await request(b"456", read_allowed=False) == [503]
        finally:
            resume.set()
        assert await first == [200]
        assert await request(b"456", read_allowed=True) == [200]

    asyncio.run(exercise())


def test_agent_async_deadline_cancels_wait_and_preserves_health():
    async def exercise():
        stopped = asyncio.Event()
        server = AgentServer(max_concurrent_requests=2)

        @server.act
        async def choose(request):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://agent.invalid",
        ) as client:
            payload = replace(_request(), time_budget_ms=200).to_dict()
            response = await client.post("/act", json=payload)
            assert response.status_code == 504
            await asyncio.wait_for(stopped.wait(), 2)
            assert (await client.get("/health")).status_code == 200

    asyncio.run(exercise())


def test_late_sync_work_keeps_its_slot():
    async def exercise():
        started, resume, returned = (threading.Event() for _ in range(3))
        server = AgentServer(max_concurrent_requests=1)

        @server.act
        def choose(request):
            started.set()
            assert resume.wait(3)
            returned.set()
            return 0

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://agent.invalid",
        ) as client:
            payload = replace(_request(), time_budget_ms=250).to_dict()
            try:
                response = await client.post("/act", json=payload)
                assert response.status_code == 504 and started.is_set()
                assert (await client.post("/act", json=payload)).status_code == 503
            finally:
                resume.set()
            assert await asyncio.to_thread(returned.wait, 2)
            for _ in range(100):
                response = await client.post("/act", json=_request().to_dict())
                if response.status_code != 503:
                    break
                await asyncio.sleep(0.005)
            assert response.status_code == 200 and response.json()["action"] == 0

    asyncio.run(exercise())


@pytest.mark.parametrize("parameters", [
    {"max_concurrent_requests": False}, {"max_in_flight_bytes": -1},
    {"max_concurrent_requests": 1.5}, {"max_in_flight_bytes": 0},
])
def test_invalid_admission_policy(parameters):
    with pytest.raises(ValueError):
        AgentServer(**parameters)


def test_expired_input_never_dispatches(monkeypatch):
    async def exercise():
        server = AgentServer()
        server.act(lambda request: pytest.fail("expired request dispatched"))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://agent.invalid",
        ) as client:
            request = replace(_request(), time_budget_ms=1000)
            response = await client.post("/act", json=request.to_dict())
            assert response.status_code == 504

    clock = SimpleNamespace(monotonic=lambda: time.monotonic() + 10)
    monkeypatch.setattr("eslams.agent.server.time", clock)
    asyncio.run(exercise())
