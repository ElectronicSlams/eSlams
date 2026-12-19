"""Normal offline responses containing synthetic private and public labels."""

from __future__ import annotations

import json
from urllib.parse import quote

import httpx
import pytest
from test_model_agents import _request

from eslams.agents import HttpAgent, ModelProviderAgent, ProviderCallError
from eslams.providers.action_privacy import validate_provider_action_text
from eslams.public_replay import export_public_replay, validate_public_replay
from eslams.reply_privacy import clean_fields, marker_matcher
from eslams.runner import RunConfig, Runner

LABEL = "synthetic-training-label"
PUBLIC = "ordinary move selected"


def test_http_action_keeps_public_data_across_runner_and_export(monkeypatch, tmp_path):
    def respond(url, *, json, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"action": json["legal_actions"][0], "public_explanation": LABEL,
                  "metadata": {"note": LABEL, "summary": PUBLIC, "api_key": "private-field"}},
        )

    monkeypatch.setattr("eslams.agents.bounded_post", respond)
    agent = HttpAgent("https://agent.invalid/act", bearer_token=LABEL)
    response = agent.act(_request())
    assert response.action == 0 and response.public_explanation == "[REDACTED]"
    assert response.metadata == {"note": "[REDACTED]", "summary": PUBLIC}
    run = Runner().run(RunConfig(arena_id="tic-tac-toe", agent_1=agent, output_dir=tmp_path))
    public = export_public_replay(run.artifact_path, tmp_path / "public")
    for directory in (run.expanded_path, public):
        data = b"\n".join(path.read_bytes() for path in directory.rglob("*") if path.is_file())
        assert LABEL.encode() not in data and b"private-field" not in data
        if directory == run.expanded_path:
            assert b"[REDACTED]" in data
    assert validate_public_replay(public)["valid"]


@pytest.mark.parametrize("provider", ["openai", "anthropic", "google", "openrouter", "bedrock"])
def test_native_diagnostics_keep_action_and_accounting(monkeypatch, provider):
    monkeypatch.setenv("FIXTURE_API_KEY", LABEL)
    monkeypatch.setenv("OTHER_API_KEY", "secondary-training-label")
    monkeypatch.setenv("HTTPS_PROXY", "https://demo:synthetic-route@proxy.invalid")

    def respond(self, api_key, prompt):
        text = json.dumps({"action": 1, "public_explanation": LABEL})
        return text, {
            "status_code": 200, "outcome": "ok", "request_id": "synthetic-route",
            "pricing": {"note": "secondary-training-label", "source": "fixture"},
            "usage": {"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
        }

    monkeypatch.setattr(ModelProviderAgent, "_call_provider", respond)
    agent = ModelProviderAgent(provider, "fixture-model", "FIXTURE_API_KEY")
    result = agent.act(_request())
    assert result.action == 1 and result.public_explanation == "[REDACTED]"
    assert result.metadata["raw_action_text"] == "[REDACTED]"
    assert agent.last_receipt["request_id"] is None
    assert agent.last_receipt["pricing"] == {"source": "fixture", "note": "[REDACTED]"}
    assert agent.last_receipt["usage"]["total_tokens"] == 3
    data = json.dumps([result.to_dict(), agent.attempt_receipts])
    for private in (LABEL, "synthetic-route", "secondary-training-label"):
        assert private not in data


def test_shared_action_inspector_checks_decoded_labels():
    label = "fixture label"
    data = {"action": 1, "public_explanation": quote(label)}
    with pytest.raises(ProviderCallError, match="credential material"):
        validate_provider_action_text(
            json.dumps(data), {label}, {}, provider="fixture", model="local",
        )
    data["public_explanation"] = PUBLIC
    validate_provider_action_text(json.dumps(data), {label}, {}, provider="fixture", model="local")


def test_public_identifier_and_current_invocation_are_distinct():
    label = "sample-key-index-released"
    data = {"request_id": label, "summary": "key-synthetic-sample"}
    assert clean_fields(data, marker_matcher(set())) == {
        "request_id": label, "summary": "[REDACTED]",
    }
    assert clean_fields(data, marker_matcher({label}))["request_id"] is None
