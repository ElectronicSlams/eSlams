"""Core's package import and retry draws keep host-owned randomness intact."""

import random
import subprocess
import sys

import httpx
from test_model_agents import _request

from eslams import agents
from eslams.contracts.provider import ProviderRuntimeConfig


def test_fresh_import_preserves_sequence_and_public_names():
    subprocess.run([sys.executable, "-c", """
import random
random.seed(1729)
state = random.getstate()
import eslams
assert random.getstate() == state
assert not set(eslams.__all__).difference(dir(eslams))
from eslams.arena import registry
assert "tic-tac-toe" in registry.list()
from eslams import Runner, RunConfig, MockProviderAgent, UciChessAgent
from eslams.runner import Runner as Original
assert Runner is Original
assert all(getattr(eslams, name) is not None for name in eslams.__all__)
"""], check=True, timeout=30)


def test_normal_provider_retry_leaves_host_generator_unchanged(monkeypatch):
    monkeypatch.setenv("FIXTURE_API_KEY", "local-sample")
    waits = []
    responses = iter([
        httpx.Response(429, json={"error": {"code": 429}}),
        httpx.Response(200, json={
            "id": "second-try", "model": "sample",
            "choices": [{"finish_reason": "stop", "message": {"content": '{"action": 1}'}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }),
    ])
    monkeypatch.setattr(agents, "bounded_post", lambda *a, **kw: next(responses))
    monkeypatch.setattr(agents, "sleep_with_cancellation", waits.append)
    cfg = ProviderRuntimeConfig(max_retries=1, retry_backoff_ms=100, retry_jitter=True)
    agent = agents.ModelProviderAgent("openrouter", "sample", "FIXTURE_API_KEY", runtime_config=cfg)
    before = random.getstate()
    assert agent.act(_request()).action == 1
    assert random.getstate() == before
    assert len(waits) == 1 and 0.05 <= waits[0] <= 0.151
    assert len(agent.attempt_receipts) == 2
