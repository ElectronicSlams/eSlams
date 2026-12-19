import json
import threading
from types import SimpleNamespace

import httpx
import pytest
from test_provider_wire_v06 import _fixture

from eslams.agents import (
    MAX_HTTP_ATTEMPT_RECEIPTS,
    HttpAgent,
    MockProviderAgent,
    ModelProviderAgent,
)
from eslams.artifacts import ArtifactValidator
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.runner import RunConfig, Runner


def timings(result):
    data = json.loads((result.artifact_path / "timings/timings.json").read_text())
    return [row["latency_ms"] for row in data["provider_receipts"]]


def test_reused_mock_does_not_transfer_receipts_to_precancelled_run(tmp_path):
    agent = MockProviderAgent()
    first = Runner().run(RunConfig("tic-tac-toe", agent_1=agent, output_dir=tmp_path / "first"))
    assert first.score.aggregate_usage["receiptCount"] > 0
    previous = agent.attempt_receipts.copy()
    stop = threading.Event()
    stop.set()
    second = Runner().run(
        RunConfig("tic-tac-toe", agent_1=agent, cancellation=stop, output_dir=tmp_path / "second")
    )
    assert not second.score.match_valid_for_scoring
    assert second.score.aggregate_usage["receiptCount"] == 0
    assert timings(second) == []
    assert agent.attempt_receipts == previous
    assert (second.artifact_path / "receipts/provider_receipts.jsonl").read_text() == ""
    assert ArtifactValidator().validate(second.artifact_path) == []


def test_retry_durations_exclude_the_wait_and_preserve_submillisecond_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    times = iter([0, 400_000, 90_000_000, 94_900_000, 250_000_000, 257_200_000])
    monkeypatch.setattr("eslams.agents.time", SimpleNamespace(perf_counter_ns=lambda: next(times)))
    statuses = iter([429, 429, 200])

    def post(*args, **kwargs):
        status = next(statuses)
        data = (
            _fixture("openai_responses_success.json") if status == 200 else {"error": {"code": 429}}
        )
        return httpx.Response(status, json=data)

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    native = ModelProviderAgent(
        "openai",
        "gpt-test",
        "OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=2, retry_backoff_ms=0),
    )
    result = Runner().run(
        RunConfig(
            "tic-tac-toe", agent_1=native, output_dir=tmp_path, max_turns=1, time_budget_ms=1000
        )
    )
    assert timings(result) == [0, 4, 7]
    assert [r["latency_ms"] for r in native.attempt_receipts] == [0, 4, 7]
    assert ArtifactValidator().validate(result.artifact_path) == []


def run_http(tmp_path, monkeypatch, rows):
    def post(url, **kwargs):
        return httpx.Response(
            200,
            json={"action": 0, "metadata": {"attempt_receipts": rows}},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    agent = HttpAgent(url="https://fixture.invalid/act", provider="openai", model="gpt-test")
    return Runner().run(RunConfig("tic-tac-toe", agent_1=agent, max_turns=1, output_dir=tmp_path))


@pytest.mark.parametrize(
    "rows",
    [
        [{"attempt_index": 1}, {"attempt_index": 1}],
        [{"attempt_index": 2}],
        [{"attempt_index": 1}, {"attempt_index": 3}],
        [{"attempt_index": "1"}],
        [{"attempt_index": True}],
        [{"attempt": 2, "attempt_index": 1}],
        [{"request_id": "same"}, {"request_id": "same"}],
        [{"provider_response_id": "same"}, {"provider_response_id": "same"}],
        [{"latency_ms": -1}],
        ["invalid"],
        {"attempt_index": 1},
    ],
)
def test_invalid_agent_batches_lead_to_diagnostic_artifact(tmp_path, monkeypatch, rows):
    result = run_http(tmp_path, monkeypatch, rows)
    assert result.score.match_valid_for_scoring is False
    assert "provider_response_schema_mismatch" in result.score.invalid_reason_codes
    assert result.score.aggregate_usage["receiptCount"] == 0
    assert timings(result) == []
    assert ArtifactValidator().validate(result.artifact_path) == []


def test_remote_multi_attempt_without_latency_does_not_invent_timing(tmp_path, monkeypatch):
    rows = [{"outcome": "provider_rate_limited", "latency_ms": 0}, {"outcome": "ok"}]
    result = run_http(tmp_path, monkeypatch, rows)
    assert timings(result) == [0, None]
    assert ArtifactValidator().validate(result.artifact_path) == []


def test_callback_attempt_limit_publishes_once_or_not_at_all(tmp_path, monkeypatch):
    sizes = []
    publish = HttpAgent._publish_receipts

    def observe(agent, rows):
        sizes.append(len(rows))
        publish(agent, rows)

    monkeypatch.setattr(HttpAgent, "_publish_receipts", observe)
    limit = MAX_HTTP_ATTEMPT_RECEIPTS
    rows = [{"attempt_index": number} for number in range(1, limit + 1)]
    allowed = run_http(tmp_path / "allowed", monkeypatch, rows)
    assert sizes == [limit]
    assert allowed.score.aggregate_usage["receiptCount"] == limit
    assert ArtifactValidator().validate(allowed.artifact_path) == []
    refused = run_http(tmp_path / "refused", monkeypatch, [*rows, {"attempt_index": limit + 1}])
    assert sizes == [limit]
    assert refused.score.aggregate_usage["receiptCount"] == 0
    assert "provider_response_schema_mismatch" in refused.score.invalid_reason_codes
    assert ArtifactValidator().validate(refused.artifact_path) == []
