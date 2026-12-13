"""Offline direct-agent admission using synthetic assistant replies."""

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_provider_wire_v06 import PROVIDER_CASES, _agent, _fixture, _request

from eslams.agents import ProviderCallError
from eslams.model_actions import InvalidModelAction, parse_provider_move

VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/provider/one_visible_move.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("row", VECTORS, ids=lambda row: row["name"])
def test_one_visible_move_via_agent(monkeypatch, row):
    provider, model, key, fixture = next(
        case for case in PROVIDER_CASES if case[0] == row["provider"]
    )
    payload = {**_fixture(fixture), **row["body"]}
    calls = 0

    def post(*args, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=payload)

    monkeypatch.setenv(key, "synthetic-test-value")
    monkeypatch.setattr("eslams.agents.bounded_post", post)
    agent = _agent(provider, model, key)
    request = replace(
        _request(arena_id="chess"),
        legal_actions=["e7e5", "c7c5"],
        action_schema={"type": "string"},
    )
    if row["outcome"] == "ok":
        assert agent.act(request).action == "c7c5"
    else:
        with pytest.raises(ProviderCallError) as error:
            agent.act(request)
        assert error.value.error_kind == row["outcome"]
        assert "c7c5" not in str(error.value)
    assert calls == 1
    assert agent.last_receipt["status_code"] == 200
    assert agent.last_receipt["usage"]["input_tokens"] == 12


def test_conflicting_legal_tokens_and_invalid_protocol_fields_fail_closed():
    for text in (
        '{"action":"1"}',
        '{"action_id":1}',
        '{"action":1,"confidence":2}',
        '{"action":1,"public_explanation":42}',
    ):
        with pytest.raises(InvalidModelAction, match="schema_mismatch"):
            parse_provider_move(text, [1, "1"])


def test_xai_requires_one_completed_message_even_if_two_fragments_parse():
    from eslams.providers.xai import response_text

    single = {"object": "response", **VECTORS[0]["body"]}
    assert response_text(single, model="fixture") == '{"action":"c7c5"}'
    split = next(row["body"] for row in VECTORS if row["name"] == "two messages")
    with pytest.raises(ProviderCallError) as error:
        response_text({"object": "response", **split}, model="fixture")
    assert error.value.error_kind == "provider_response_schema_mismatch"


def test_reasoning_exhaustion_before_visible_text_is_not_a_bad_move(monkeypatch):
    provider, model, key, fixture = next(case for case in PROVIDER_CASES if case[0] == "openai")
    payload = {
        **_fixture(fixture),
        "status": "incomplete",
        "incomplete_details": {"reason": "max_output_tokens"},
        "output": [{"type": "reasoning"}],
        "usage": {
            "input_tokens": 12,
            "output_tokens": 512,
            "output_tokens_details": {"reasoning_tokens": 512},
            "total_tokens": 524,
        },
    }
    calls = 0

    def post(*args, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=payload)

    monkeypatch.setenv(key, "synthetic-test-value")
    monkeypatch.setattr("eslams.agents.bounded_post", post)
    agent = _agent(provider, model, key)
    with pytest.raises(ProviderCallError) as error:
        agent.act(_request())
    assert error.value.error_kind == "provider_output_truncated"
    assert calls == 1
    assert agent.last_receipt["finish_status"] == "incomplete"
    assert agent.last_receipt["finish_reason"] == "max_output_tokens"
    assert agent.last_receipt["usage"]["output_tokens"] == 512
