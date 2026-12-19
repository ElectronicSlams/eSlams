"""Offline requests through the public registry updater entry point."""

import importlib.util
import json
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def updater(monkeypatch):
    source = Path(__file__).parents[1] / "scripts/update_provider_registry.py"
    spec = importlib.util.spec_from_file_location("fixture_update", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_records_from_provider_apis", lambda: [])
    return module


def transport(monkeypatch, replies):
    seen = []

    def handle(request):
        assert "authorization" not in request.headers
        seen.append(str(request.url))
        return replies.pop(0)

    @contextmanager
    def stream(method, url, *, headers, follow_redirects, trust_env, timeout):
        assert follow_redirects is False and trust_env is False
        with httpx.Client(
            transport=httpx.MockTransport(handle), follow_redirects=follow_redirects,
            trust_env=trust_env, timeout=timeout,
        ) as client, client.stream(method, url, headers=headers) as response:
            yield response

    monkeypatch.setattr(httpx, "stream", stream)
    return seen


def test_refresh_accepts_two_direct_json_responses(updater, monkeypatch, tmp_path):
    output = tmp_path / "new.json"
    seen = transport(monkeypatch, [httpx.Response(200, json={}), httpx.Response(200, json={})])
    assert updater.main(["--output", str(output)]) == 0
    assert seen == [updater.MODELS_DEV_URL, updater.LITELLM_URL]
    assert json.loads(output.read_text())["sources"] == ["models.dev", "litellm"]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_stops_before_snapshot_publication(status, updater, monkeypatch, tmp_path):
    output = tmp_path / "new.json"
    reply = httpx.Response(status, headers={"Location": "/catalogue"}, json={})
    seen = transport(monkeypatch, [httpx.Response(200, json={}), reply])
    with pytest.raises(ValueError, match="no snapshot written"):
        updater.main(["--output", str(output)])
    assert seen == [updater.MODELS_DEV_URL, updater.LITELLM_URL]
    assert reply.is_closed and not output.exists()


def test_public_source_limit_is_applied_before_merging_records(updater, monkeypatch, tmp_path):
    output = tmp_path / "new.json"
    monkeypatch.setattr(updater, "MAX_PUBLIC_BYTES", 4)
    seen = transport(monkeypatch, [httpx.Response(200, json={"fixtures": []})])
    with pytest.raises(ValueError, match="no snapshot written"):
        updater.main(["--output", str(output)])
    assert seen == [updater.MODELS_DEV_URL]
    assert not output.exists()
