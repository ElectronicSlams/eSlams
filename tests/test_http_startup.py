"""Normal HTTP agent timing through the runner and command-line paths."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from test_model_agents import _request

from eslams import http_io, runner
from eslams.agents import HttpAgent
from eslams.cli import main
from eslams.deadlines import current_deadline

LOCAL = "http://127.0.0.1:8000/act"


def test_budget_and_trace_clock_start_after_transport_setup(monkeypatch):
    samples = []
    setup = [0.0]
    real_prepare = runner.prepare_agent_http

    def warm():
        assert current_deadline() is None
        real_prepare()
        setup[0] += 2.0

    def post(url, *, headers, json, timeout):
        samples.append((current_deadline(), threading.current_thread()))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"action": 0})

    monkeypatch.setattr(runner, "prepare_agent_http", warm)
    monkeypatch.setattr(runner, "time", SimpleNamespace(
        perf_counter=lambda: time.perf_counter() + setup[0],
    ))
    monkeypatch.setattr("eslams.agents.bounded_post", post)
    response, markers, latency = runner._call_agent(
        HttpAgent(LOCAL), _request(), time_budget_ms=1000,
    )
    assert response.action == 0 and markers == [] and latency < 1000
    assert setup == [2.0] and len(samples) == 1
    assert samples[0][0] is not None and samples[0][1] is not threading.main_thread()


def test_one_millisecond_deadline_is_clean_and_following_cli_call_works(
    tmp_path, monkeypatch, capsys,
):
    async def slow(self, request):
        await asyncio.sleep(0.1)
        return httpx.Response(200, stream=httpx.ByteStream(b'{"action":0}'))

    def forbid_alarm(*args):
        pytest.fail("HTTP actions must not install SIGALRM")

    monkeypatch.setattr(runner, "_agent_time_limit", forbid_alarm)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", slow)
    http_io._warm_for_process.cache_clear()
    result, markers, _ = runner._call_agent(HttpAgent(LOCAL), _request(), time_budget_ms=1)
    assert "timeout" in markers and result.metadata["error_kind"] == "provider_timeout"

    async def fast(self, request):
        body = json.loads(await request.aread())
        data = json.dumps({"action": body["legal_actions"][0]}).encode()
        return httpx.Response(200, stream=httpx.ByteStream(data))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fast)
    monkeypatch.chdir(tmp_path)
    assert main(["run", "--arena", "tic-tac-toe", "--agent", LOCAL,
                 "--max-turns", "1", "--time-budget-ms", "1000"]) == 0
    captured = capsys.readouterr()
    assert "Exception ignored" not in captured.err
    assert json.loads(captured.out)["artifact"]
