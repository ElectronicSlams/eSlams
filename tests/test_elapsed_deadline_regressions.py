import asyncio
import json
import ssl
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from test_model_agents import _request

from eslams.agents import (
    RESPONSES_ENDPOINT,
    FunctionAgent,
    ModelProviderAgent,
    ProviderCallError,
    _credential_scope,
    _httpx_timeout,
    _post_json,
    _provider_semaphore,
    _runtime_scope,
)
from eslams.artifacts import ArtifactValidator
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.deadlines import action_deadline
from eslams.http_io import TotalTimeout, bounded_post
from eslams.runner import RunConfig, Runner


@contextmanager
def _server(mode, *, received=None):
    disconnected = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length", "0")))
            if received is not None:
                received.set()
            body = b'{"action":0}'
            try:
                if mode == "headers":
                    time.sleep(0.7)
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.send_header("x-request-id", "deadline-fixture-request")
                self.end_headers()
                if mode == "trickle":
                    for byte in body:
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        time.sleep(0.08)
                else:
                    self.wfile.write(body)
                    self.wfile.flush()
                if self.rfile.read(1) == b"":
                    disconnected.set()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                disconnected.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", disconnected
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


@pytest.mark.parametrize("mode", ["headers", "trickle"])
def test_total_http_deadline_cancels_slow_headers_and_trickled_body_in_worker(mode, monkeypatch):
    # This test checks closure of an established socket. Loading the trust store
    # can consume the entire deadline before a socket exists on a busy host.
    # Prepare it outside the timed invocation; retain real HTTPX and TCP I/O.
    original_client = httpx.AsyncClient
    trust_context = ssl.create_default_context()
    monkeypatch.setattr("eslams.http_io.httpx.AsyncClient",
                        lambda **kwargs: original_client(verify=trust_context, **kwargs))
    received = threading.Event()
    with _server(mode, received=received) as (url, disconnected):
        failures = []

        def invoke():
            start = time.monotonic()
            timeout = TotalTimeout(0.25, connect=2, read=2, deadline=start + 0.25)
            try:
                bounded_post(url, headers={}, json={}, timeout=timeout)
            except httpx.TimeoutException:
                failures.append(time.monotonic() - start)

        worker = threading.Thread(target=invoke)
        worker.start()
        worker.join(timeout=1)
        assert not worker.is_alive() and len(failures) == 1
        assert failures[0] < 0.8
        assert received.is_set(), "socket-closure test requires an observed HTTP request"
        # Cancellation closes the socket rather than just abandoning a read thread.
        assert disconnected.wait(1.5)


def test_total_deadline_during_client_setup_does_not_imply_server_received_request(monkeypatch):
    original_client = httpx.AsyncClient
    entered = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    received = threading.Event()

    class DelayedClient(original_client):
        def __init__(self, **kwargs):
            entered.set()
            assert release.wait(2)
            super().__init__(verify=False, **kwargs)  # Loopback HTTP only.

        async def __aexit__(self, *args):
            try:
                await super().__aexit__(*args)
            finally:
                closed.set()

    monkeypatch.setattr("eslams.http_io.httpx.AsyncClient", DelayedClient)
    with _server("headers", received=received) as (url, disconnected):
        failures = []

        def invoke():
            start = time.monotonic()
            timeout = TotalTimeout(0.25, connect=2, read=2, deadline=start + 0.25)
            try:
                bounded_post(url, headers={}, json={}, timeout=timeout)
            except httpx.TimeoutException:
                failures.append(time.monotonic() - start)

        worker = threading.Thread(target=invoke)
        worker.start()
        try:
            assert entered.wait(1)
            worker.join(timeout=1)
            assert not worker.is_alive() and len(failures) == 1 and failures[0] < 0.8
            assert not received.is_set()
            release.set()
            assert closed.wait(1)
            assert not received.is_set() and not disconnected.is_set()
        finally:
            release.set()
            worker.join(timeout=1)


def test_http_bridge_works_inside_an_existing_event_loop_and_after_cancelled_calls():
    with _server("fast") as (url, _):

        async def invoke():
            return bounded_post(url, headers={}, json={}, timeout=1).json()

        assert asyncio.run(invoke()) == {"action": 0}
        assert bounded_post(url, headers={}, json={}, timeout=1).json() == {"action": 0}


@pytest.mark.parametrize("mode", ["headers", "trickle"])
def test_provider_runtime_deadline_records_failed_attempt(monkeypatch, mode):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-local-key")
    with _server(mode) as (url, _):
        agent = ModelProviderAgent(
            "openai",
            "gpt-test",
            "OPENAI_API_KEY",
            runtime_config=ProviderRuntimeConfig(
                timeout_ms=250,
                read_timeout_ms=2000,
                max_retries=2,
                gateway_base_url=url,
                gateway_mode="generic_base_url",
            ),
        )
        start = time.monotonic()
        # Once headers arrive, the typed failure preserves their observed evidence.
        expected_error = ProviderCallError if mode == "trickle" else TimeoutError
        with pytest.raises(expected_error) as exc:
            agent.act(_request())
        assert time.monotonic() - start < 0.8
        if mode == "trickle":
            assert exc.value.error_kind == "provider_timeout"
            assert exc.value.status_code == 200
        receipt = agent.last_receipt
        assert receipt["outcome"] == "provider_timeout"
        assert receipt["status_code"] == (200 if mode == "trickle" else None)
        assert receipt["request_id"] == ("deadline-fixture-request" if mode == "trickle" else None)
        assert receipt["usage"] == {}
        assert receipt["pricing"]["status"] == "cost_unavailable"
        assert receipt["estimated_cost"]["status"] == "cost_unavailable"
        # Optional retries must not replay an attempt with unknown remote work.
        assert len(agent.attempt_receipts) == 1


@pytest.mark.parametrize(("now", "milliseconds"), [(1000.0, 12345), (202.0, 54321)])
def test_provider_runtime_deadline_respects_operator_limit_on_static_clock(
    monkeypatch, now, milliseconds,
):
    monkeypatch.setattr(time, "monotonic", lambda: now)
    runtime = ProviderRuntimeConfig(timeout_ms=milliseconds)
    assert 0 < _httpx_timeout(runtime).read <= milliseconds / 1000

    def post(url, *, headers, json, timeout):
        assert 0 < timeout.read <= milliseconds / 1000
        return httpx.Response(200, json={})

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    response = _post_json(
        "https://fixture.invalid", headers={}, payload={}, runtime_config=runtime,
        control_key="openai:deadline-fixture",
    )
    assert response.status_code == 200


def test_provider_runtime_deadline_bounds_queue_retry_waits(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-local-key")
    # A full concurrency slot cannot wait beyond the same elapsed attempt deadline.
    agent = ModelProviderAgent(
        "openai",
        "queue-fixture",
        "OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(timeout_ms=50),
    )
    with _credential_scope("fake-local-key"):
        scope = _runtime_scope("openai:queue-fixture", RESPONSES_ENDPOINT)
    semaphore = _provider_semaphore(agent.runtime_config, scope)
    semaphore.acquire()
    try:
        monkeypatch.setattr(
            "eslams.agents.bounded_post",
            lambda *a, **k: pytest.fail("queue should not issue a request"),
        )
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            agent.act(_request())
        assert time.monotonic() - start < 0.4
        assert agent.last_receipt["outcome"] == "provider_timeout"
    finally:
        semaphore.release()
    from eslams.agents import _sleep_before_retry

    with action_deadline(50), pytest.raises(TimeoutError, match="action deadline"):
        _sleep_before_retry(ProviderRuntimeConfig(retry_backoff_ms=100))


@pytest.mark.parametrize("worker_context", [True, False])
def test_runner_bounds_worker_and_no_alarm_calls_quarantines_late_actions(
    tmp_path, monkeypatch, worker_context
):
    import eslams.runner as runner_module

    release = threading.Event()
    entered = threading.Event()
    finished = threading.Event()
    calls = []

    def slow(request):
        calls.append(1)
        entered.set()
        try:
            if not release.wait(10):
                raise RuntimeError("test did not release the callback")
            request.observation["late-mutated"] = True
            return request.legal_actions[0]
        finally:
            finished.set()

    agent = FunctionAgent(slow)
    original_call_agent = runner_module._call_agent
    action_calls = []

    def observe_action(called_agent, request, **kwargs):
        start = time.monotonic()
        response, markers, latency_ms = original_call_agent(called_agent, request, **kwargs)
        if called_agent is agent:
            action_calls.append((time.monotonic() - start, response, markers))
        return response, markers, latency_ms

    monkeypatch.setattr(runner_module, "_call_agent", observe_action)
    if not worker_context:
        monkeypatch.setattr(runner_module, "_alarm_supported", lambda: False)
    results = []
    worker = None

    def run():
        results.append(
            Runner().run(
                RunConfig(
                    arena_id="tic-tac-toe",
                    agent_1=agent,
                    time_budget_ms=50,
                    output_dir=tmp_path / "first",
                )
            )
        )

    try:
        if worker_context:
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            worker.join(timeout=5)  # A test watchdog, not an artifact-writing SLA.
            assert not worker.is_alive()
        else:
            run()
        assert entered.is_set() and not finished.is_set()
        (result,) = results
        # Time only the real action call, not setup, scoring or artifact serialization.
        (action_call,) = action_calls
        elapsed, response, markers = action_call
        assert elapsed < 0.8
        assert response is not None and response.action is None
        assert {"timeout", "provider_timeout", "no_action"}.issubset(markers)
        assert "provider_timeout" in result.score.invalid_reason
        assert result.score.match_valid_for_scoring is False
        assert ArtifactValidator().validate_report(result.artifact_path).valid
        files = {
            path: path.read_bytes() for path in result.artifact_path.rglob("*") if path.is_file()
        }
        # Reusing an unfinished callback must not start another concurrent call.
        next_result = Runner().run(
            RunConfig(
                arena_id="tic-tac-toe",
                agent_1=agent,
                time_budget_ms=50,
                output_dir=tmp_path / "second",
            )
        )
        assert "provider_timeout" in next_result.score.invalid_reason and len(calls) == 1
        release.set()
        assert finished.wait(1)
        assert files == {path: path.read_bytes() for path in files}
        assert all(
            "late-mutated" not in text.decode("utf-8", errors="ignore") for text in files.values()
        )
        score = json.loads((result.artifact_path / "scores/score.json").read_text())
        assert not score["match_valid_for_scoring"]
    finally:
        release.set()
        if worker is not None:
            worker.join(timeout=5)
        if entered.is_set():
            finished.wait(1)
