"""Public entry points distinguish provider replies from transport status."""

import json

import httpx
import pytest
from test_model_agents import _openai_wire, _request

from eslams.agents import ModelProviderAgent, ProviderCallError
from eslams.cli import main
from eslams.provider_preflight import provider_models_result, provider_preflight


@pytest.mark.parametrize("provider", ["google", "gemini"])
def test_google_reports_structured_auth_error_in_discovery_preflight_and_run(
    monkeypatch,
    tmp_path,
    provider,
):
    monkeypatch.setenv("GEMINI_API_KEY", "offline-test")
    model = "gemini-2.5-flash"

    def response(*args, **kwargs):
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                            "reason": "API_KEY_INVALID",
                        }
                    ],
                }
            },
        )

    monkeypatch.setattr("eslams.provider_preflight.httpx.get", response)
    monkeypatch.setattr("eslams.agents.bounded_post", response)
    discovery = provider_models_result(provider)
    status = provider_preflight(provider, model, "tic-tac-toe", live=True)
    for result in [discovery, status]:
        assert not result["ok"]
        assert result["error"]["status_code"] == 400
        assert result["error"]["error_class"] == "provider_auth_failed"
    main(
        [
            "run",
            "--arena",
            "tic-tac-toe",
            "--agent",
            f"{provider}:{model}",
            "--expanded",
            "--output-dir",
            str(tmp_path),
        ]
    )
    receipt = json.loads(next(tmp_path.rglob("provider_receipts.jsonl")).read_text())
    assert receipt["outcome"] == "provider_auth_failed"
    assert receipt["status_code"] == 400


@pytest.mark.parametrize("details", [None, "API_KEY_INVALID", [{"reason": "INVALID_ARGUMENT"}]])
def test_other_google_400_responses_remain_request_errors(monkeypatch, details):
    monkeypatch.setenv("GEMINI_API_KEY", "offline-test")
    monkeypatch.setattr(
        "eslams.agents.bounded_post",
        lambda *a, **kw: httpx.Response(
            400, json={"error": {"message": "API_KEY_INVALID", "details": details}}
        ),
    )
    agent = ModelProviderAgent("gemini", "gemini-test", "GEMINI_API_KEY")
    with pytest.raises(ProviderCallError) as failure:
        agent.act(_request())
    assert failure.value.error_kind == "provider_request_rejected"


@pytest.mark.parametrize("code", [301, 302, 307, 308])
def test_only_final_success_reaches_inference_and_catalogue(monkeypatch, code):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test")
    monkeypatch.setattr("eslams.agents.bounded_post", lambda *a, **kw: httpx.Response(code))
    monkeypatch.setattr(
        "eslams.provider_preflight.httpx.get", lambda *a, **kw: httpx.Response(code)
    )
    agent = ModelProviderAgent("openai", "gpt-test", "OPENAI_API_KEY")
    with pytest.raises(ProviderCallError) as failure:
        agent.act(_request())
    assert failure.value.status_code == code
    assert agent.last_receipt["status_code"] == code
    assert agent.last_receipt["outcome"] != "ok"
    models = provider_models_result("openai")
    assert not models["ok"] and not models["models"]
    assert models["error"]["status_code"] == code


@pytest.mark.parametrize("code", [200, 400, 503])
def test_validated_request_id_fallbacks(monkeypatch, code):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test")
    headers = {
        "x-request-id": "unavailable value",
        "request-id": "fixture-id",
        "cf-aig-request-id": "unavailable value",
        "x-gateway-request-id": "fixture-gateway",
    }
    payload = _openai_wire('{"action":1}') if code == 200 else {"error": {"code": code}}
    monkeypatch.setattr(
        "eslams.agents.bounded_post",
        lambda *a, **kw: httpx.Response(code, headers=headers, json=payload),
    )
    agent = ModelProviderAgent("openai", "gpt-test", "OPENAI_API_KEY")
    if code == 200:
        assert agent.act(_request()).action == 1
    else:
        with pytest.raises(ProviderCallError):
            agent.act(_request())
    assert agent.last_receipt["request_id"] == "fixture-id"
    assert agent.last_receipt["gateway_request_id"] == "fixture-gateway"
