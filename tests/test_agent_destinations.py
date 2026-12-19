"""Exercise agent routing in-process without listeners, DNS or live traffic."""

from __future__ import annotations

import asyncio
import ipaddress
import json

import httpx
import pytest
from test_model_agents import _request

from eslams import agent_http
from eslams.agents import HttpAgent, ProviderCallError
from eslams.cli import main


@pytest.mark.parametrize("token", ["", "two words", "café", "trailing ", 1, False])
def test_configuration_errors_identify_the_bearer_field(token, monkeypatch):
    monkeypatch.setattr("eslams.agents.bounded_post", lambda *a, **kw: pytest.fail("dispatch"))
    with pytest.raises(ValueError, match="bearer token"):
        HttpAgent("https://agent.example/act", bearer_token=token)


def test_updated_token_is_checked_again_before_act(monkeypatch):
    selected = HttpAgent("https://agent.example/act", bearer_token="fixture-value")
    assert "fixture-value" not in repr(selected)
    selected.bearer_token = "blank value"
    monkeypatch.setattr("eslams.agents.bounded_post", lambda *a, **kw: pytest.fail("dispatch"))
    with pytest.raises(ValueError, match="bearer token"):
        selected.act(_request())


def test_remote_agents_require_https_before_cli_run(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("eslams.agents.bounded_post", lambda *a, **kw: pytest.fail("dispatch"))
    assert main(["agent", "test", "--url", "http://agent.example/act"]) != 0
    assert "require HTTPS" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


@pytest.fixture
def observed(monkeypatch):
    records = []

    async def send(self, request):
        records.append((
            request.url.host, request.headers["host"], request.extensions["sni_hostname"],
            request.headers.get("authorization"),
        ))
        body = json.loads(await request.aread())
        data = json.dumps({"action": body["legal_actions"][0]}).encode()
        return httpx.Response(200, stream=httpx.ByteStream(data), request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    return records


@pytest.mark.parametrize(("name", "address"), [
    ("localhost", "127.0.0.1"), ("127.0.0.1", "127.0.0.1"), ("[::1]", "::1"),
])
def test_local_agent_test_cli_keeps_host_and_needs_no_dns(
    name, address, observed, tmp_path, monkeypatch, capsys,
):
    monkeypatch.chdir(tmp_path)
    assert main(["agent", "test", "--url", f"http://{name}:8000/act"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"]
    assert observed == [(address, f"{name}:8000", name.strip("[]"), None)]


def test_agent_uses_one_address_and_preserves_original_hostname(observed, monkeypatch):
    lookups = []

    async def resolve(self, name, port, **kwargs):
        lookups.append((name, port))
        return [(0, 0, 0, "", ("192.0.2.7", 443))]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolve)
    fixture_ip = ipaddress.ip_address("192.0.2.7")
    assert not agent_http._public(fixture_ip)
    monkeypatch.setattr(agent_http, "_public", lambda address: address == fixture_ip)
    selected = HttpAgent("https://agent.example/act", bearer_token="fixture-value")
    request = _request()
    assert selected.act(request).action == request.legal_actions[0]
    assert lookups == [("agent.example", 443)]
    assert observed == [("192.0.2.7", "agent.example", "agent.example", "Bearer fixture-value")]


@pytest.mark.parametrize("records", [[], [(0, 0, 0, "", ("192.0.2.12", 443))]])
def test_unavailable_public_destination_never_reaches_the_transport(records, observed, monkeypatch):
    async def resolve(self, *args, **kwargs):
        return records

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolve)
    selected = HttpAgent("https://agent.example/act")

    with pytest.raises(ProviderCallError, match="transport"):
        selected.act(_request())
    assert not observed
