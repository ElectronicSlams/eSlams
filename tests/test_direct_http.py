"""Offline checks for Core's explicit outbound routing policy."""

import json

import httpx
import pytest
from test_model_agents import _openai_wire, _request

from eslams.agents import HttpAgent, ModelProviderAgent, ProviderCallError
from eslams.cli import main
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.provider_preflight import provider_models_live

MODEL = "gpt-5-mini"


def test_agent_and_inference_use_direct_client_options(monkeypatch):
    original = httpx.AsyncClient
    seen = []

    def handle(request):
        seen.append(request.url.host)
        payload = {"action": 0} if request.url.host == "localhost" else _openai_wire('{"action":0}')
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))

    def direct(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setenv("NO_PROXY", "[::1],localhost")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-value")
    monkeypatch.setattr(httpx, "AsyncClient", direct)
    assert HttpAgent("http://localhost:8000/act").act(_request()).action == 0
    assert ModelProviderAgent("openai", MODEL, "OPENAI_API_KEY").act(_request()).action == 0
    assert seen == ["localhost", "api.openai.com"]


def test_catalogue_cli_uses_direct_transport(monkeypatch, capsys):
    seen = []

    def get(url, **kwargs):
        seen.append((kwargs["trust_env"], kwargs["follow_redirects"]))
        return httpx.Response(200, json={"data": [{"id": MODEL}]})

    monkeypatch.setenv("OPENAI_API_KEY", "fixture-value")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example:8080")
    monkeypatch.setattr(httpx, "get", get)
    assert main(["providers", "models", "--provider", "openai", "--live"]) == 0
    assert seen == [(False, False)]
    captured = capsys.readouterr()
    assert MODEL in captured.out and "proxy.example" not in captured.out + captured.err


@pytest.mark.parametrize("tunnel", [False, True])
@pytest.mark.parametrize("kind", ["agent", "provider"])
def test_proxy_authentication_retains_status_and_never_retries(kind, tunnel, monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        if tunnel:
            raise httpx.ProxyError("407 Proxy Authentication Required")
        return httpx.Response(407, request=httpx.Request("POST", url), json={})

    monkeypatch.setenv("OPENAI_API_KEY", "fixture-value")
    monkeypatch.setattr("eslams.agents.bounded_post", post)
    selected = HttpAgent("https://agent.example/act") if kind == "agent" else ModelProviderAgent(
        "openai", MODEL, "OPENAI_API_KEY", runtime_config=ProviderRuntimeConfig(max_retries=2),
    )
    with pytest.raises(ProviderCallError, match="proxy authentication") as error:
        selected.act(_request())
    assert error.value.status_code == 407 and error.value.error_kind == "gateway_auth_failed"
    assert len(calls) == 1
    if kind == "provider":
        assert selected.last_receipt["outcome"] == "gateway_auth_failed"
        assert selected.last_receipt["usage_unavailable_reason"] == "proxy_auth_failed"
        assert selected.last_receipt["status_code"] == 407
        assert selected.last_receipt["usage"] == {}


def test_discovery_407_is_a_gateway_failure(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-value")
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(407))
    with pytest.raises(ProviderCallError) as error:
        provider_models_live("openai")
    assert error.value.status_code == 407 and error.value.error_kind == "gateway_auth_failed"
