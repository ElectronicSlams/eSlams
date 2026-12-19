"""Native URL construction through normal model and catalogue entry points."""

from urllib.parse import unquote, urlsplit

import httpx
import pytest
from test_provider_wire_v06 import PROVIDER_CASES, _fixture, _request

from eslams.agents import ModelProviderAgent
from eslams.provider_preflight import provider_preflight
from eslams.providers import load_provider_registry
from eslams.providers.bedrock import converse_endpoint
from eslams.providers.endpoint_models import model_segment


def test_all_shipped_gemini_and_bedrock_names_form_a_single_component():
    registry = load_provider_registry()
    for provider in ("google", "bedrock"):
        records = registry.list_models(provider=provider)
        assert records
        for record in records:
            part = model_segment(record.model, bedrock=provider == "bedrock")
            assert unquote(part) == record.model
            assert not set(part).intersection("/?#")
    assert converse_endpoint("amazon.nova-micro-v1:0").endswith("/amazon.nova-micro-v1:0/converse")


@pytest.mark.parametrize("provider", ["gemini", "bedrock"])
def test_message_dispatch_uses_one_encoded_model_component(provider, monkeypatch):
    name = "catalogue/sample:0" if provider == "bedrock" else "catalogue/sample"
    calls = []
    fixture = next(item[3] for item in PROVIDER_CASES if item[0] == provider)

    def post(url, **kwargs):
        calls.append(urlsplit(url))
        return httpx.Response(200, json=_fixture(fixture))

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    monkeypatch.setenv("FIXTURE_KEY", "offline-fixture")
    response = ModelProviderAgent(provider, name, "FIXTURE_KEY").act(_request())
    assert response.action in _request().legal_actions
    assert len(calls) == 1 and not calls[0].query and not calls[0].fragment
    if provider == "bedrock":
        assert calls[0].path == "/model/catalogue%2Fsample:0/converse"
        assert response.metadata["provider_receipt"]["locked_model_id"] == name
    else:
        assert calls[0].path == "/v1beta/models/catalogue%2Fsample:generateContent"


@pytest.mark.parametrize("provider", ["google", "gemini", "bedrock"])
@pytest.mark.parametrize("name", ["", "two words", ".", "sample\t"])
def test_unsupported_syntax_is_reported_before_dispatch(monkeypatch, provider, name):
    monkeypatch.setattr("eslams.agents.bounded_post", lambda *a, **kw: pytest.fail("dispatch"))
    with pytest.raises(ValueError, match="model"):
        ModelProviderAgent(provider, name, "FIXTURE")
    with pytest.raises(ValueError, match="model"):
        provider_preflight(provider, name, "tic-tac-toe")
