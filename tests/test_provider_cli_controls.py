"""Operator flags must reach provider calls through the CLI and runner."""

import json

import httpx
import pytest
from test_model_agents import _openai_wire

from eslams.cli import main


def test_cli_requires_and_forwards_anthropic_limit(monkeypatch, tmp_path, capsys):
    model = "unlisted-model"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "local-fixture")
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return httpx.Response(
            200,
            json={
                "id": "msg_example",
                "content": [{"type": "text", "text": '{"action": 2}'}],
                "usage": {"input_tokens": 11, "output_tokens": 7},
            },
        )

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    command = ["providers", "preflight", "--provider", "anthropic", "--model", model]
    assert main(command) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["readiness"]["configuration_ready"]
    assert "--max-output-tokens" in result["error"]["message"]
    choice = ["--max-output-tokens", "512"]
    assert main(command + choice) == 0
    assert json.loads(capsys.readouterr().out)["readiness"]["configuration_ready"]
    run = [
        "run",
        "--arena",
        "tic-tac-toe",
        "--agent",
        "anthropic:" + model,
        "--max-turns",
        "1",
        "--output-dir",
        str(tmp_path),
    ]
    assert main(run) == 1
    assert not sent and not list(tmp_path.iterdir())
    assert main(run + choice) == 0
    assert [payload["max_tokens"] for payload in sent] == [512]


def test_retry_controls_reach_opponent_and_official_runs_refuse_them(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("OPENAI_API_KEY", "local-fixture")
    sent = []
    sleeps = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        if len(sent) == 1:
            return httpx.Response(429, json={"error": {"code": 429}})
        return httpx.Response(200, json=_openai_wire('{"action": 1}'))

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    monkeypatch.setattr("eslams.agents.random.uniform", lambda low, high: 1.0)
    monkeypatch.setattr("eslams.agents.sleep_with_cancellation", sleeps.append)
    run = [
        "run",
        "--arena",
        "tic-tac-toe",
        "--agent",
        "first-legal",
        "--opponent",
        "openai:gpt-test",
        "--max-turns",
        "2",
        "--max-retries",
        "1",
        "--retry-backoff-ms",
        "750",
        "--output-dir",
        str(tmp_path),
        "--expanded",
    ]
    assert main([*run, "--execution-profile", "official_eval"]) == 1
    assert not sent and not list(tmp_path.iterdir())
    assert "official_eval" in capsys.readouterr().err
    assert main(run) == 0
    assert len(sent) == 2 and sleeps == [0.75]
    path = next(tmp_path.rglob("provider_receipts.jsonl"))
    outcomes = [json.loads(line)["outcome"] for line in path.read_text().splitlines()]
    assert outcomes == ["provider_rate_limited", "ok"]


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--reasoning-effort", "invalid"),
        ("--max-retries", "-1"),
        ("--max-output-tokens", "1_2"),
        ("--retry-backoff-ms", "999999999999"),
    ],
)
def test_invalid_controls_fail_before_output(flag, value, tmp_path):
    with pytest.raises(SystemExit) as error:
        main(["run", "--output-dir", str(tmp_path), flag, value])
    assert error.value.code == 2
    assert not list(tmp_path.iterdir())
