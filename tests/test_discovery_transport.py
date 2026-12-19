"""Live preflight with local HTTPX fixtures. No provider connection is made."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from eslams import deadlines, http_io
from eslams.cli import main
from eslams.provider_preflight import provider_models_result, provider_preflight


class Catalogue(httpx.AsyncByteStream):
    def __init__(self, pages):
        self.pages = pages
        self.consumed = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.pages:
            self.consumed += 1
            yield chunk

    async def aclose(self):
        self.closed = True


def configure(monkeypatch, handler):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setattr("eslams.agents.bounded_post", lambda *a, **kw: pytest.fail("inference"))
    native = httpx.AsyncClient
    monkeypatch.setattr(
        "eslams.http_io.httpx.AsyncClient",
        lambda **options: native(transport=httpx.MockTransport(handler), **options),
    )


@pytest.mark.parametrize("declared", [True, False])
@pytest.mark.parametrize("within_limit", [True, False])
def test_discovery_reads_bounded_catalogue_and_closes(monkeypatch, declared, within_limit):
    raw = b'{"data":[{"id":"example"}]}'
    stream = Catalogue([raw[:10], raw[10:]])

    def handler(request):
        assert request.method == "GET"
        assert request.headers["accept-encoding"] == "identity"
        headers = {"Content-Length": str(len(raw))} if declared else {}
        return httpx.Response(200, stream=stream, headers=headers)

    configure(monkeypatch, handler)
    monkeypatch.setattr(http_io, "MAX_RESPONSE_BYTES", len(raw) if within_limit else len(raw) - 1)
    status = provider_models_result("openai")
    assert stream.closed
    assert status["ok"] is within_limit
    assert status["models"] == (["example"] if within_limit else [])
    if declared and not within_limit:
        assert stream.consumed == 0


def test_preflight_uses_elapsed_deadline_for_discovery(monkeypatch, capsys):
    async def handler(request):
        await asyncio.sleep(2)
        pytest.fail("response should have been cancelled")

    configure(monkeypatch, handler)
    assert (
        main(
            [
                "providers",
                "preflight",
                "--provider",
                "openai",
                "--model",
                "gpt-5-mini",
                "--live",
                "--time-budget-ms",
                "200",
            ]
        )
        == 1
    )
    output = json.loads(capsys.readouterr().out)
    assert output["error"]["error_class"] == "provider_timeout"
    assert output["readiness"]["inference"] == "not_attempted"


def test_pagination_does_not_refresh_elapsed_budget(monkeypatch):
    now = [1.0]
    calls = []

    def handler(request):
        calls.append(request.method)
        now[0] += 0.6
        return httpx.Response(
            200,
            stream=Catalogue([b'{"models":[], "nextPageToken":"second"}']),
        )

    configure(monkeypatch, handler)
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    monkeypatch.setattr(deadlines, "time", SimpleNamespace(monotonic=lambda: now[0]))
    status = provider_preflight(
        "gemini",
        "gemini-2.5-flash",
        "tic-tac-toe",
        live=True,
        time_budget_ms=500,
    )
    assert calls == ["GET"]
    assert status["error"]["error_class"] == "provider_timeout"
    assert status["readiness"]["inference"] == "not_attempted"
