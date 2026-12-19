"""Exercise command-line contracts at the entry point, without external calls."""
import errno
import json

import pytest
from fastapi.testclient import TestClient

from eslams.cli import main
from eslams.nonce_store import NonceStoreError, SQLiteNonceStore


@pytest.mark.parametrize(("args", "expected"), [
    (["validate", "--bogus-xyz"], "--bogus-xyz"),
    (["--versoin"], "--versoin"),
    (["arena", "smoke"], "--all"),
    (["replay", "validate-public"], "validate-public requires"),
    (["run", "--max-tur", "2"], "--max-tur"),
    (["agent", "test", "--ur"], "--ur"),
    (["native", "run", "--aren"], "--aren"),
])
def test_cli_usage_identifies_problem(args, expected, capsys):
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert "usage: eslams" in out.err and "error:" in out.err and expected in out.err


def test_cli_usage_in_json_mode(capsys):
    with pytest.raises(SystemExit) as error:
        main(["arena", "smoke", "--json"])
    assert error.value.code == 2
    payload = json.loads(capsys.readouterr().err)
    assert "--all" in payload["error"]
    assert "arena smoke" in payload["usage"]


def test_cli_input_errors_and_overwrite_guidance(tmp_path, capsys):
    args = ["run", "--arena", "tic-tac-toe", "--output-dir", str(tmp_path), "--run-id", "one"]
    assert main([*args, "--agent", "nosuch"]) == 1
    assert "error: unknown built-in agent 'nosuch'" in capsys.readouterr().err
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    assert main(["core", "prompt", "--game", "gomoku", "--state", str(state)]) == 1
    assert "--state is missing required field 'state_id'" in capsys.readouterr().err
    assert main(args) == 0
    assert main(args) == 1
    assert capsys.readouterr().err.count("--overwrite") == 1


def test_output_and_path_diagnostics(monkeypatch, capsys):
    assert main(["validate", "invalid\x00path"]) == 1
    assert "artifact contains a null character" in capsys.readouterr().err
    with pytest.raises(NonceStoreError):
        SQLiteNonceStore("invalid\x00path").claim("fixture", expires_at=20, now=10)

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "unavailable", "internal-temp-name")

    monkeypatch.setattr("eslams.cli.export_schemas", full)
    assert main(["schemas", "export", "--out", "dest"]) == 1
    message = capsys.readouterr().err
    assert "disk space" in message and "internal-temp-name" not in message


@pytest.mark.parametrize(("args", "expected"), [
    (["arena", "start"], "catalogue variant"),
    (["agent", "test"], "8000/act"),
    (["agent", "publish"], "8000/act"),
    (["run"], "interruptions always stop"),
])
def test_cli_help_matches_the_contract(args, expected, capsys):
    with pytest.raises(SystemExit) as error:
        main([*args, "--help"])
    assert error.value.code == 0
    assert expected in " ".join(capsys.readouterr().out.split())


def test_documented_action_endpoint_with_sample_server(monkeypatch, tmp_path, capsys):
    apps = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: apps.append(app))
    assert main(["agent", "serve"]) == 0
    with TestClient(apps[0]) as client:
        def post(url, *, json, headers, timeout):
            return client.post(url, json=json, headers=headers)

        monkeypatch.setattr("eslams.agents.bounded_post", post)
        assert main(["agent", "test", "--url", "http://127.0.0.1:8000/act"]) == 0
        assert json.loads(capsys.readouterr().out)["ok"]


def test_only_effective_seats_are_constructed_and_reported(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("eslams.agents.bounded_post", lambda **kw: pytest.fail("network"))
    assert main([
        "run", "--arena", "bridge", "--output-dir", str(tmp_path),
        "--agent", "mistral:", "--opponent", "uci:missing",
        "--seat-agent", "player_1=random", "--seat-agent", "player_2=first-legal",
        "--seat-agent", "player_3=openai:fixture", "--seat-agent", "player_4=openai:fixture",
        "--max-turns", "1",
    ]) == 0
    message = capsys.readouterr().err
    assert "player_3=openai:fixture player_4=openai:fixture" in message
    assert "player_3, player_4: missing credentials" in message
    assert message.count("missing credentials") == 1 and "mistral" not in message


@pytest.mark.parametrize(("agent", "kind", "failure"), [
    ("openai:fixture", "ModelProviderAgent", "provider failure: openai:fixture"),
    ("random", "RandomAgent", "agent failure: random"),
])
def test_failed_agent_label_uses_the_effective_seat(
    agent, kind, failure, monkeypatch, tmp_path, capsys,
):
    def timeout(*args):
        raise TimeoutError("fixture timeout")

    monkeypatch.setattr(f"eslams.agents.{kind}.act", timeout)
    assert main(["run", "--arena", "tic-tac-toe", "--agent", agent,
                 "--output-dir", str(tmp_path), "--on-agent-error", "fallback"]) == 0
    out = capsys.readouterr()
    assert failure in out.err and "None:None" not in out.err
    payload = json.loads(out.out)
    assert payload["provider_error"]["player_id"] == "player_1"
    assert not payload["summary"]["match_valid_for_scoring"]
    assert not any(payload["score"]["fallback_action_count_by_player"].values())
