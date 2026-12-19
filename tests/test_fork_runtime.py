"""Verify process-local execution resources with an offline HTTP transport."""

import multiprocessing
import sys
import weakref

import httpx
import pytest

from eslams import agents, deadlines, http_io


@pytest.mark.skipif(sys.platform != "linux", reason="exercises Linux fork semantics")
def test_first_child_request_uses_fresh_runtime(monkeypatch):
    client = httpx.AsyncClient

    def transport(request):
        stream = httpx.ByteStream(b'{"action":1}')
        return httpx.Response(200, request=request, stream=stream)

    def offline(**options):
        return client(transport=httpx.MockTransport(transport), **options)

    def request():
        return http_io.bounded_post(
            "https://example.invalid/act", headers={}, json={}, timeout=2,
        ).json()

    monkeypatch.setattr(httpx, "AsyncClient", offline)
    assert request() == {"action": 1}
    original = http_io._network_loop()
    capacity = http_io._NETWORK_CAPACITY
    gates = weakref.WeakValueDictionary()
    monkeypatch.setattr(agents, "_PROVIDER_SEMAPHORES", gates)
    semaphore = agents._provider_semaphore(None, "local-test")
    agent = object()
    monkeypatch.setitem(deadlines._CALLS, id(agent), agent)

    def run_child():
        assert http_io._NETWORK_LOOP is None
        assert request() == {"action": 1}
        assert http_io._network_loop() is not original
        assert http_io._NETWORK_CAPACITY is not capacity
        assert isinstance(agents._PROVIDER_SEMAPHORES, weakref.WeakValueDictionary)
        assert agents._PROVIDER_SEMAPHORES is not gates
        assert agents._provider_semaphore(None, "local-test") is not semaphore
        deadlines.ensure_agent_available(agent)
        assert deadlines.call_in_thread(agent, lambda: 3, 2) == 3

    child = multiprocessing.get_context("fork").Process(target=run_child)
    child.start()
    try:
        child.join(10)
        assert child.exitcode == 0
    finally:
        if child.is_alive():
            child.terminate()
            child.join(5)
        child.close()
    assert http_io._network_loop() is original
    assert request() == {"action": 1}
    assert agents._provider_semaphore(None, "local-test") is semaphore
    with pytest.raises(TimeoutError, match="quarantined"):
        deadlines.ensure_agent_available(agent)
