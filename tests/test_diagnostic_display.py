"""Offline expectations for diagnostics and displayed URLs."""

from __future__ import annotations

import json
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient
from test_model_agents import _request

from eslams.agents import FunctionAgent, ProviderCallError, _sanitize_receipt_value
from eslams.cli import main
from eslams.contracts.provider import no_secret_examples, provider_receipt_validation_errors
from eslams.runner import RunConfig, Runner

LABEL = "private-training-label"
ENDPOINT = f"https://demo:{LABEL}@example.invalid/act?mode=fast&auth={LABEL}#sig={LABEL}"
DISPLAY = "https://example.invalid/act?mode=fast&auth=[REDACTED]#sig=[REDACTED]"


def test_http_cli_display_keeps_transport_separate(monkeypatch, tmp_path, capsys):
    seen = []

    def respond(url, *, json, **kwargs):
        seen.append(url)
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"action": json["legal_actions"][0]})

    monkeypatch.setattr("eslams.agents.bounded_post", respond)
    assert main(["agent", "publish", "--url", ENDPOINT, "--name", "sample"]) == 0
    out, err = capsys.readouterr()
    assert LABEL not in out + err
    assert json.loads(out)["connection"]["endpoint"] == DISPLAY

    args = ["run", "--agent", ENDPOINT, "--arena", "tic-tac-toe", "--max-turns", "1",
            "--output-dir", str(tmp_path)]
    assert main(args) == 0
    out, err = capsys.readouterr()
    assert LABEL not in out + err and DISPLAY in err
    assert seen == [ENDPOINT]
    artifact = json.loads(out)["artifact"]
    assert main(["runner", "result", "--artifact", artifact,
                 "--artifact-uri", ENDPOINT, "--job-id", "sample"]) == 0
    out, err = capsys.readouterr()
    assert LABEL not in out + err and json.loads(out)["artifact_uri"] == DISPLAY
    assert main(args + ["--runner-result-json", "--artifact-uri", ENDPOINT]) == 0
    out, err = capsys.readouterr()
    assert LABEL not in out + err and json.loads(out)["artifact_uri"] == DISPLAY


@pytest.mark.parametrize("field", ["password", "passwd", "pwd", "privateKey", "credential",
                                    "authHeader", "accessKey", "Cookie", "Set-Cookie"])
def test_agent_error_projection(field, tmp_path, monkeypatch, capsys):
    message = json.dumps({field: LABEL})

    def fail(request):
        raise ValueError(message)

    for text in (message, repr({field: LABEL}), f"{field}={LABEL}"):
        assert LABEL not in str(ProviderCallError(text))
        assert "[REDACTED]" in str(ProviderCallError(text))
    run = Runner().run(RunConfig(arena_id="tic-tac-toe", agent_1=FunctionAgent(fail, id="sample"),
                                 max_turns=1, output_dir=tmp_path))
    recorded = (run.expanded_path / "logs/errors.jsonl").read_text()
    assert LABEL not in recorded and "[REDACTED]" in recorded
    monkeypatch.setattr("eslams.cli._main", fail)
    assert main(["run"]) == 1
    out, err = capsys.readouterr()
    assert LABEL not in out + err and "[REDACTED]" in err


@pytest.mark.parametrize("text", [f"Authorization: Basic {LABEL}", f"Bearer {LABEL}",
                                  f"Could not contact {ENDPOINT}"])
def test_error_labels(text):
    assert LABEL not in str(ProviderCallError(text))
    assert "[REDACTED]" in str(ProviderCallError(text))


@pytest.mark.parametrize("value", [
    f"See {ENDPOINT} for status",
    f"https://example.invalid/next?next={quote(ENDPOINT, safe='')}",
    *[f"https://example.invalid/status?{key}={LABEL}" for key in ("sig", "auth", "session", "jwt")],
])
def test_writer_and_validator_agree_on_url_fields(value):
    receipt = no_secret_examples()["eslams.provider.receipt.v2"]
    public = "Status at https://example.invalid/status?mode=fast&region=west"
    receipt["endpoint_metadata"] = {"note": value, "more": public}
    assert any("URL" in error for error in provider_receipt_validation_errors(receipt))
    cleaned = _sanitize_receipt_value(receipt)
    assert LABEL not in json.dumps(cleaned)
    assert cleaned["endpoint_metadata"]["more"] == public
    assert provider_receipt_validation_errors(cleaned) == []


def test_cli_sample_server_settings(monkeypatch, capsys):
    calls = []

    def serve(app, **options):
        calls.append(options)
        with TestClient(app) as client:
            response = client.post("/act", params={"mode": LABEL}, json=_request().to_dict())
            assert response.status_code == 200 and response.json()["action"] == 0

    monkeypatch.setattr("uvicorn.run", serve)
    assert main(["agent", "serve"]) == 0
    assert calls[0]["access_log"] is False
    out, err = capsys.readouterr()
    assert LABEL not in out + err
