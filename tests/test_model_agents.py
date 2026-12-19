from __future__ import annotations

import json
import threading
import time
from contextlib import suppress
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from eslams.agents import (
    HttpAgent,
    MockProviderAgent,
    ModelProviderAgent,
    ProviderCallError,
    _extract_json,
)
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.protocol import ActRequest, AgentIdentity, ArenaIdentity
from eslams.provider_preflight import provider_preflight
from eslams.providers.capabilities import ModelCapabilities


def _request() -> ActRequest:
    return ActRequest(
        protocol_version="eslams-act-v1",
        run_id="run_test",
        episode_id="episode_001",
        turn_id=1,
        arena=ArenaIdentity(id="connect-four", version="1.0.0"),
        agent=AgentIdentity(id="openai-test", version="gpt-test"),
        active_player="player_1",
        observation={"board": [], "you_are": "player_1"},
        legal_actions=[0, 1, 2],
        action_schema={"type": "integer"},
        history=[],
        time_budget_ms=30_000,
        memory_policy="current_observation_plus_public_history",
    )


def _openai_wire(
    text: str,
    *,
    response_id: str = "resp_123",
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": response_id,
        "output": [
            {"id": "reasoning_123", "type": "reasoning", "summary": []},
            {
                "id": "message_123",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            },
        ],
    }
    if usage is not None:
        payload["usage"] = usage
    return payload


def test_json_extraction_strips_only_complete_code_fences():
    payload = '```json\n{"action": "use `backtick`"}\n```'

    assert _extract_json(payload) == {"action": "use `backtick`"}
    assert _extract_json('{"action": "literal`"}') == {"action": "literal`"}


def test_openai_model_agent_parses_legal_json_action(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert url == "https://api.openai.com/v1/responses"
        assert headers["Authorization"] == "Bearer test-key"
        assert json["model"] == "gpt-test"
        assert "reasoning" not in json
        return httpx.Response(
            200,
            json=_openai_wire(
                ('{"action": "2", "confidence": 0.9, "public_explanation": "Creates a threat."}'),
                usage={"input_tokens": 10, "output_tokens": 8},
            ),
            headers={"x-request-id": "req_123"},
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    response = ModelProviderAgent(
        provider="openai",
        model="gpt-test",
        api_key_env="OPENAI_API_KEY",
    ).act(_request())

    assert response.action == 2
    assert response.confidence == 0.9
    assert response.metadata["provider_receipt"]["provider_response_id"] == "resp_123"
    assert response.metadata["provider_receipt"]["schema_version"] == "eslams.provider.receipt.v2"
    assert response.metadata["provider_receipt"]["usage"]["input_tokens"] == 10
    assert response.metadata["provider_receipt"]["usage"]["total_tokens"] == 18
    assert response.metadata["provider_receipt"]["estimated_cost"]["status"] == "cost_unavailable"
    assert "raw_output_preview" not in response.metadata["provider_receipt"]
    assert "api_key_env" not in response.metadata["provider_receipt"]


def test_http_agent_preserves_provider_receipt_metadata(monkeypatch):
    receipt = {
        "schema_version": "eslams.provider.receipt.v1",
        "provider": "openai",
        "model": "gpt-test",
        "outcome": "ok",
        "usage": {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
        "estimated_cost": {"status": "cost_unavailable"},
    }

    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert url == "https://agent.example/act"
        assert headers["content-type"] == "application/json"
        assert json["protocol_version"] == "eslams-act-v1"
        return httpx.Response(
            200,
            json={
                "action": 1,
                "confidence": 0.8,
                "metadata": {"provider_receipt": receipt},
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = HttpAgent(url="https://agent.example/act")
    response = agent.act(_request())

    assert response.action == 1
    assert response.metadata["provider_receipt"]["usage"]["total_tokens"] == 5
    assert agent.last_receipt is not None
    assert agent.last_receipt["schema_version"] == "eslams.provider.receipt.v2"
    assert agent.last_receipt["provider"] == "openai"
    assert agent.last_receipt["model"] == "gpt-test"
    assert agent.last_receipt["usage"]["total_tokens"] == 5
    assert agent.attempt_receipts == [agent.last_receipt]


def test_http_agent_recursively_redacts_sensitive_endpoint_metadata(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "action": 1,
                "metadata": {
                    "provider_receipt": {
                        "provider": "openai",
                        "model": "gpt-test",
                        "outcome": "ok",
                        "pricing_provenance": {
                            "authorization": "Bearer receipt-secret",
                            "source": "gateway",
                        },
                    }
                },
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)
    agent = HttpAgent(
        url="https://agent.example/act",
        endpoint_metadata={
            "region": "eu-west-2",
            "authorization": "Bearer top-secret",
            "nested": {
                "x-api-key": "nested-secret",
                "X-Amz-Signature": "signature-secret",
                "safe": "visible",
                "items": [
                    {"access_token": "list-secret", "route": "primary"},
                    "https://example.test/path?api_key=query-secret&mode=fast",
                    "https://url-user:url-pass@example.test/path",
                    "https://example.test/path?mode=fast;X-Amz-Signature=query-signature",
                    "https://example.test/callback#access_token=fragment-secret",
                    "Bearer inline-secret",
                ],
            },
        },
    )

    response = agent.act(_request())
    serialized = json.dumps(response.metadata["provider_receipt"], sort_keys=True)

    assert "top-secret" not in serialized
    assert "nested-secret" not in serialized
    assert "signature-secret" not in serialized
    assert "list-secret" not in serialized
    assert "query-secret" not in serialized
    assert "url-user" not in serialized
    assert "url-pass" not in serialized
    assert "query-signature" not in serialized
    assert "fragment-secret" not in serialized
    assert "inline-secret" not in serialized
    assert "receipt-secret" not in serialized
    assert response.metadata["provider_receipt"]["endpoint_metadata"]["region"] == "eu-west-2"
    assert response.metadata["provider_receipt"]["endpoint_metadata"]["nested"]["safe"] == (
        "visible"
    )


def test_openai_gpt5_explicit_operator_reasoning_effort(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert url == "https://api.openai.com/v1/responses"
        assert headers["Authorization"] == "Bearer test-key"
        assert json["model"] == "gpt-5-mini"
        assert json["reasoning"] == {"effort": "minimal"}
        return httpx.Response(
            200,
            json=_openai_wire(
                '{"action": 1, "confidence": 0.8}',
                usage={"input_tokens": 10, "output_tokens": 8},
            ),
            headers={"x-request-id": "req_123"},
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    response = ModelProviderAgent(
        provider="openai",
        model="gpt-5-mini",
        api_key_env="OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(reasoning="enabled", reasoning_effort="minimal"),
    ).act(_request())

    assert response.action == 1


def test_openai_registry_can_select_none_reasoning_effort(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert url == "https://api.openai.com/v1/responses"
        assert json["model"] == "gpt-5.4-mini"
        assert json["reasoning"] == {"effort": "none"}
        return httpx.Response(
            200,
            json=_openai_wire('{"action": 1}'),
            headers={"x-request-id": "req_123"},
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    response = ModelProviderAgent(
        provider="openai",
        model="gpt-5.4-mini",
        api_key_env="OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(reasoning="enabled", reasoning_effort="none"),
    ).act(_request())

    assert response.action == 1


def test_gemini_model_agent_receipt_does_not_include_key(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert "gemini-test:generateContent" in url
        assert headers["x-goog-api-key"] == "gemini-key"
        assert json["generationConfig"] == {}
        return httpx.Response(
            200,
            json={
                "responseId": "gemini-response",
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"action": 1, "confidence": 0.8, '
                                        '"public_explanation": "Takes center."}'
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 7},
            },
        )

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = ModelProviderAgent(
        provider="gemini",
        model="gemini-test",
        api_key_env="GEMINI_API_KEY",
    )
    response = agent.act(_request())

    assert response.action == 1
    assert agent.last_receipt is not None
    assert "gemini-key" not in str(agent.last_receipt)


def test_google_provider_uses_gemini_endpoint_and_configurable_thinking(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert "gemini-thinking:generateContent" in url
        assert headers["x-goog-api-key"] == "gemini-key"
        assert json["generationConfig"] == {
            "thinkingConfig": {"thinkingBudget": 256},
        }
        return httpx.Response(
            200,
            json={
                "responseId": "google-response",
                "candidates": [{"content": {"parts": [{"text": '{"action": 1}'}]}}],
                "usageMetadata": {
                    "promptTokenCount": 11,
                    "candidatesTokenCount": 7,
                    "thoughtsTokenCount": 3,
                    "cachedContentTokenCount": 2,
                },
            },
        )

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = ModelProviderAgent(
        provider="google",
        model="gemini-thinking",
        api_key_env="GEMINI_API_KEY",
        runtime_config=ProviderRuntimeConfig(
            gemini_thinking_budget=256,
            reasoning="enabled",
        ),
    )
    agent.capabilities = ModelCapabilities(
        provider="google",
        model="gemini-thinking",
        game_agent_supported=True,
        supports_reasoning=True,
        supports_google_thinking_config=True,
        max_output_tokens=8192,
    )

    response = agent.act(_request())

    assert response.action == 1
    assert agent.last_receipt["provider"] == "google"
    assert agent.last_receipt["usage"]["cached_input_tokens"] == 2
    assert agent.last_receipt["usage"]["reasoning_tokens"] == 3


def test_gemma_model_agent_omits_thinking_config(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert "gemma-3-27b-it:generateContent" in url
        assert json["generationConfig"] == {}
        return httpx.Response(
            200,
            json={
                "responseId": "gemma-response",
                "candidates": [{"content": {"parts": [{"text": '{"action": 2}'}]}}],
            },
        )

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    response = ModelProviderAgent(
        provider="gemini",
        model="gemma-3-27b-it",
        api_key_env="GEMINI_API_KEY",
    ).act(_request())

    assert response.action == 2


def test_anthropic_model_agent_sends_thinking_budget(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert url == "https://api.anthropic.com/v1/messages"
        assert headers["x-api-key"] == "anthropic-key"
        assert json["max_tokens"] == 4096
        assert json["thinking"] == {"type": "enabled", "budget_tokens": 1024}
        return httpx.Response(
            200,
            json={
                "id": "msg_123",
                "content": [{"type": "text", "text": '{"action": 2}'}],
                "usage": {
                    "input_tokens": 12,
                    "output_tokens": 4,
                    "cache_creation_input_tokens": 1,
                    "cache_read_input_tokens": 2,
                },
            },
        )

    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = ModelProviderAgent(
        provider="anthropic",
        model="claude-thinking",
        api_key_env="ANTHROPIC_API_KEY",
        max_output_tokens=4096,  # Explicit operator policy, never the framework default.
        runtime_config=ProviderRuntimeConfig(
            reasoning_budget_tokens=1024,
            reasoning="enabled",
        ),
    )
    agent.capabilities = ModelCapabilities(
        provider="anthropic",
        model="claude-thinking",
        game_agent_supported=True,
        supports_reasoning=True,
        max_output_tokens=8192,
    )

    response = agent.act(_request())

    assert response.action == 2
    assert agent.last_receipt["usage"]["cached_input_tokens"] == 3


def test_provider_agent_uses_generic_gateway_base_url(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        assert url == "https://gateway.example/v1/responses"
        assert isinstance(timeout, httpx.Timeout)
        assert timeout.connect == timeout.pool == 2.0
        assert 11.9 < timeout.read <= 12.0
        assert timeout.write == timeout.read
        return httpx.Response(
            200,
            json=_openai_wire('{"action": 1}'),
            headers={"x-gateway-request-id": "gw_123"},
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = ModelProviderAgent(
        provider="openai",
        model="gpt-test",
        api_key_env="OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(
            timeout_ms=12_000,
            connect_timeout_ms=2_000,
            read_timeout_ms=12_000,
            gateway_base_url="https://gateway.example",
            gateway_mode="generic_base_url",
        ),
    )
    response = agent.act(_request())

    assert response.action == 1
    assert agent.last_receipt is not None
    assert agent.last_receipt["gateway_mode"] == "generic_base_url"
    assert agent.last_receipt["gateway_request_id"] == "gw_123"


def test_provider_agent_retries_and_records_every_attempt(monkeypatch):
    calls = {"count": 0}

    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, json={"error": {"code": 429}})
        return httpx.Response(
            200,
            json=_openai_wire(
                '{"action": 1}',
                response_id="resp_retry",
                usage={"input_tokens": 4, "output_tokens": 1},
            ),
            headers={"x-request-id": "req_retry"},
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = ModelProviderAgent(
        provider="openai",
        model="gpt-test",
        api_key_env="OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=1, retry_backoff_ms=0),
    )
    response = agent.act(_request())

    assert response.action == 1
    assert calls["count"] == 2
    assert [receipt["attempt"] for receipt in agent.attempt_receipts] == [1, 2]
    assert [receipt["outcome"] for receipt in agent.attempt_receipts] == [
        "provider_rate_limited",
        "ok",
    ]


def test_provider_agent_does_not_retry_non_rate_limited_4xx(monkeypatch):
    calls = {"count": 0}

    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(400, text="bad request")

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = ModelProviderAgent(
        provider="openai",
        model="gpt-test",
        api_key_env="OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=2, retry_backoff_ms=0),
    )

    with pytest.raises(ProviderCallError):
        agent.act(_request())

    assert calls["count"] == 1
    assert agent.last_receipt["outcome"] == "provider_request_rejected"
    assert agent.last_receipt["status_code"] == 400


def test_provider_agent_retries_429_and_honors_retry_after(monkeypatch):
    calls = {"count": 0}
    sleeps: list[float] = []

    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, json={"error": {"code": 429}}, headers={"Retry-After": "2"})
        return httpx.Response(
            200,
            json=_openai_wire('{"action": 1}', response_id="resp_429"),
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)
    monkeypatch.setattr("eslams.agents.time.sleep", lambda seconds: sleeps.append(seconds))

    agent = ModelProviderAgent(
        provider="openai",
        model="gpt-test",
        api_key_env="OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=1, retry_backoff_ms=0),
    )

    response = agent.act(_request())

    assert response.action == 1
    assert calls["count"] == 2
    assert sleeps == [2.0]
    assert [receipt["outcome"] for receipt in agent.attempt_receipts] == [
        "provider_rate_limited",
        "ok",
    ]


def test_provider_receipt_extracts_nested_usage_and_prices_cost(monkeypatch):
    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json=_openai_wire(
                '{"action": 1}',
                response_id="resp_usage",
                usage={
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "input_tokens_details": {"cached_tokens": 25},
                    "output_tokens_details": {"reasoning_tokens": 5},
                },
            ),
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)

    agent = ModelProviderAgent(
        provider="openai",
        model="gpt-priced",
        api_key_env="OPENAI_API_KEY",
    )
    agent.capabilities = ModelCapabilities(
        provider="openai",
        model="gpt-priced",
        game_agent_supported=True,
        pricing={
            "input_cost_per_token": 0.001,
            "output_cost_per_token": 0.002,
            "cache_read_input_token_cost": 0.00025,
            "output_cost_per_reasoning_token": 0.003,
            "currency": "USD",
            "source": "test-pricing",
        },
    )

    response = agent.act(_request())
    receipt = response.metadata["provider_receipt"]

    assert receipt["usage"]["cached_input_tokens"] == 25
    assert receipt["usage"]["reasoning_tokens"] == 5
    assert receipt["pricing"]["status"] == "ok"
    assert receipt["estimated_cost"]["status"] == "ok"
    # Reasoning tokens are already included in OpenAI output tokens and must not
    # be billed a second time.
    assert receipt["estimated_cost"]["cost_usd"] == 0.12125


def test_provider_agent_applies_rate_limit(monkeypatch):
    sleeps: list[float] = []
    now = {"value": 100.0}

    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json=_openai_wire('{"action": 1}', response_id="resp_rate"),
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)
    monkeypatch.setattr("eslams.agents.time.monotonic", lambda: now["value"])
    monkeypatch.setattr("eslams.agents.time.sleep", lambda seconds: sleeps.append(seconds))

    agent = ModelProviderAgent(
        provider="openai",
        model="gpt-rate-test",
        api_key_env="OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(
            rate_limit_per_minute=60,
            gateway_base_url="https://gateway-rate.example",
        ),
    )
    agent.act(_request())
    agent.act(_request())

    assert sleeps == [1.0]


def test_provider_agent_honors_concurrency_limit(monkeypatch):
    lock = threading.Lock()
    entered = {"current": 0, "max": 0}
    first_entered = threading.Event()
    release_first = threading.Event()

    def fake_post(
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: Any,
    ) -> httpx.Response:
        with lock:
            entered["current"] += 1
            entered["max"] = max(entered["max"], entered["current"])
            is_first = entered["current"] == 1 and not first_entered.is_set()
        first_entered.set()
        if is_first:
            release_first.wait(timeout=2)
        with lock:
            entered["current"] -= 1
        return httpx.Response(
            200,
            json=_openai_wire('{"action": 1}', response_id="resp_concurrency"),
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("eslams.agents.bounded_post", fake_post)
    runtime_config = ProviderRuntimeConfig(
        concurrency_limit=1,
        gateway_base_url="https://gateway-concurrency.example",
    )
    agents = [
        ModelProviderAgent(
            provider="openai",
            model="gpt-concurrency-test",
            api_key_env="OPENAI_API_KEY",
            runtime_config=runtime_config,
        )
        for _ in range(2)
    ]
    threads = [threading.Thread(target=agent.act, args=(_request(),)) for agent in agents]

    threads[0].start()
    assert first_entered.wait(timeout=2)
    threads[1].start()
    time.sleep(0.05)
    assert entered["max"] == 1
    release_first.set()
    for thread in threads:
        thread.join(timeout=2)
        assert not thread.is_alive()


def test_provider_preflight_skips_api_check_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    payload = provider_preflight("openai", "gpt-5-mini", "tic-tac-toe")

    assert payload["ok"] is True
    assert payload["preflight_mode"] == "configuration_only"
    assert payload["checks"]["arena_available"] is True
    assert payload["checks"]["api_key_configured"] is False
    assert payload["receipt_shape"]["schema_version"] == "eslams.provider.receipt.v2"


def test_configuration_preflight_does_not_claim_unknown_model_availability(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    payload = provider_preflight("openai", "not-in-registry", "tic-tac-toe")

    assert payload["preflight_mode"] == "configuration_only"
    assert payload["checks"]["registry_entry"] is False
    assert payload["ok"] is True
    assert payload["model_availability"] == "unverified"
    assert payload["readiness"]["inference"] == "not_attempted"


def test_mock_provider_scenarios_emit_safe_receipts():
    request = _request()
    scenarios = {
        "success": "ok",
        "missing_usage": "ok",
        "parse_error": "action_response_unparseable",
        "timeout": "provider_timeout",
        "provider_error": "provider_unavailable",
        "gateway_auth_failed": "gateway_auth_failed",
    }

    for scenario, outcome in scenarios.items():
        agent = MockProviderAgent(scenario=scenario)
        with suppress(Exception):
            agent.act(request)

        assert agent.last_receipt is not None
        assert agent.last_receipt["schema_version"] == "eslams.provider.receipt.v2"
        assert agent.last_receipt["outcome"] == outcome
        assert agent.last_receipt["estimated_cost"]["status"] == "cost_unavailable"
        assert "raw_output_preview" not in agent.last_receipt
        assert "api_key_env" not in agent.last_receipt


@pytest.mark.parametrize(("provider", "model"), [
    ("openai", "gpt-test"), ("relace", "relace-test"), ("morph", "morph-kimik31"),
])
def test_shared_provider_rejects_pending_legal_action(monkeypatch, provider, model):
    monkeypatch.setenv("ESLAMS_FIXTURE_KEY", "fixture-opaque-active-credential")
    response = {"status_code": 202, "outcome": "ok", "request_id": "fixture-pending-request"}
    calls = []

    def provider_response(self, api_key, prompt):
        calls.append(self.provider)
        return '{"action": 1}', response

    monkeypatch.setattr(ModelProviderAgent, "_call_provider", provider_response)
    agent = ModelProviderAgent(
        provider, model, "ESLAMS_FIXTURE_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=2, action_repair_attempts=1),
    )

    with pytest.raises(ProviderCallError) as failure:
        agent.act(_request())

    assert failure.value.error_kind == "provider_pending"
    assert failure.value.status_code == 202
    assert calls == [provider]
    assert agent.last_receipt["request_id"] == "fixture-pending-request"
    assert agent.last_receipt["outcome"] == "provider_pending"
    assert len(agent.attempt_receipts) == 1
    assert response["outcome"] == "ok"


@pytest.mark.parametrize("encoding", ["plain", "escaped_prose", "nested_explanation"])
def test_shared_native_provider_rejects_echoed_active_credential(monkeypatch, encoding):
    credential = "fixture-opaque-active-credential"
    monkeypatch.setenv("ESLAMS_FIXTURE_KEY", credential)
    escaped = "".join(f"\\u{ord(character):04x}" for character in credential)
    if encoding == "escaped_prose":
        text = escaped + '\n{"action": 1}'
    else:
        explanation = credential if encoding == "plain" else escaped
        text = json.dumps({"action": 1, "public_explanation": explanation})

    def provider_response(self, api_key, prompt):
        return text, {"status_code": 200, "outcome": "ok"}

    monkeypatch.setattr(ModelProviderAgent, "_call_provider", provider_response)
    agent = ModelProviderAgent("relace", "relace-test", "ESLAMS_FIXTURE_KEY")

    with pytest.raises(ProviderCallError) as failure:
        agent.act(_request())

    assert failure.value.error_kind == "provider_response_schema_mismatch"
    assert credential not in str(failure.value)
    assert len(agent.attempt_receipts) == 1


@pytest.mark.parametrize(("provider", "model", "raw_expected"), [
    ("openai", "gpt-test", True), ("relace", "relace-test", False),
])
def test_shared_diagnostics_expose_raw_output_only_for_legacy_providers(
    monkeypatch, provider, model, raw_expected,
):
    monkeypatch.setenv("ESLAMS_FIXTURE_KEY", "fixture-opaque-active-credential")
    text = '{"action": 1, "public_explanation": "Fixture answer."}'

    def provider_response(self, api_key, prompt):
        return text, {"status_code": 200, "outcome": "ok"}

    monkeypatch.setattr(ModelProviderAgent, "_call_provider", provider_response)
    result = ModelProviderAgent(provider, model, "ESLAMS_FIXTURE_KEY").act(_request())

    assert result.action == 1
    assert result.public_explanation == "Fixture answer."
    assert result.metadata.get("raw_action_text") == (text if raw_expected else None)


@pytest.mark.parametrize("encoding", ["url", "double_url", "url_json", "repeated_escape"])
def test_shared_native_provider_checks_canonical_alias_with_custom_key(monkeypatch, encoding):
    canonical = "opaque/alternate+fixture:key"
    monkeypatch.setenv("RELACE_API_KEY", canonical)
    monkeypatch.setenv("ESLAMS_FIXTURE_KEY", "opaque-configured-key")
    if encoding in {"url", "double_url"}:
        explanation = quote(canonical, safe="")
        if encoding == "double_url":
            explanation = quote(explanation, safe="")
    else:
        explanation = "".join(f"\\u{ord(character):04x}" for character in canonical)
        if encoding == "url_json":
            explanation = quote(quote(explanation, safe=""), safe="")
        else:
            for _ in range(3):
                explanation = explanation.replace("\\", "\\\\")

    def provider_response(self, api_key, prompt):
        assert api_key == "opaque-configured-key"
        return json.dumps({"action": 1, "public_explanation": explanation}), {
            "status_code": 200, "outcome": "ok",
        }

    monkeypatch.setattr(ModelProviderAgent, "_call_provider", provider_response)
    agent = ModelProviderAgent("relace", "relace-test", "ESLAMS_FIXTURE_KEY")

    with pytest.raises(ProviderCallError) as failure:
        agent.act(_request())

    assert failure.value.error_kind == "provider_response_schema_mismatch"
    assert canonical not in str(failure.value)


def test_shared_native_provider_scrubs_receipt_ids_and_secondary_markers(monkeypatch):
    canonical = "opaque/alternate+fixture:key"
    unrelated = "unrelated-openai-fixture-value"
    monkeypatch.setenv("RELACE_API_KEY", canonical)
    monkeypatch.setenv("OPENAI_API_KEY", unrelated)
    monkeypatch.setenv("ESLAMS_FIXTURE_KEY", "opaque-configured-key")
    receipt = {
        "status_code": 200,
        "outcome": "ok",
        "model_identity_source": "provider_response",
        "locked_model_id": "".join(f"\\u{ord(character):04x}" for character in canonical),
        "request_id": "opaque%2Falternate%2Bfixture%3Akey",
        "gateway_request_id": "gateway-opaque-configured-key",
        "provider_response_id": "unrelated-generation",
    }

    def provider_response(self, api_key, prompt):
        return json.dumps({"action": 1, "public_explanation": unrelated}), receipt

    monkeypatch.setattr(ModelProviderAgent, "_call_provider", provider_response)
    result = ModelProviderAgent("relace", "relace-test", "ESLAMS_FIXTURE_KEY").act(_request())
    published = result.metadata["provider_receipt"]

    assert result.action == 1
    assert result.public_explanation == "[REDACTED]"
    assert unrelated not in json.dumps(result.to_dict())
    assert published["request_id"] is None
    assert published["gateway_request_id"] is None
    assert published["locked_model_id"] is None
    assert published["model_identity_source"] is None
    assert published["provider_response_id"] == "unrelated-generation"
    assert receipt["request_id"] == "opaque%2Falternate%2Bfixture%3Akey"


def test_shared_provider_redacts_error_without_replaying_observed_work(monkeypatch):
    canonical = "opaque/alternate+fixture:key"
    encoded = "opaque%2Falternate%2Bfixture%3Akey"
    monkeypatch.setenv("RELACE_API_KEY", canonical)
    monkeypatch.setenv("ESLAMS_FIXTURE_KEY", "opaque-configured-key")
    calls = []

    def provider_response(self, api_key, prompt):
        calls.append(1)
        try:
            raise ValueError(canonical)
        except ValueError as cause:
            raise ProviderCallError(
                f"native response {encoded}",
                status_code=429,
                error_kind="provider_rate_limited",
                retry_permitted=True,
                receipt={"status_code": 429, "provider_response_id": encoded},
            ) from cause

    monkeypatch.setattr(ModelProviderAgent, "_call_provider", provider_response)
    agent = ModelProviderAgent(
        "relace", "relace-test", "ESLAMS_FIXTURE_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=2, action_repair_attempts=1),
    )

    with pytest.raises(ProviderCallError) as failure:
        agent.act(_request())

    assert len(calls) == 1
    assert failure.value.error_kind == "provider_rate_limited"
    assert failure.value.receipt["provider_response_id"] is None
    assert failure.value.retry_permitted is False
    assert failure.value.__suppress_context__
    assert encoded not in str(failure.value)
    assert agent.last_receipt["provider_response_id"] is None
