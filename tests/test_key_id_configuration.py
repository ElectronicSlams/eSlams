import json

import pytest

from eslams.arena_transport import SessionSecretError, require_session_secret, start_session
from eslams.cli import main
from eslams.contracts.security import RunnerAuthConfigError, load_runner_auth_config, valid_key_id

PLAYERS = {seat: {"kind": "human"} for seat in ("player_1", "player_2")}
PRIVATE = "RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY"
SIGNING_ID = "RUNNER_ARTIFACT_SIGNING_KEY_ID"
SESSION_ID = "ESLAMS_ARENA_SESSION_KEY_ID"
REQUEST_ID = "ESLAMS_RUNNER_REQUEST_KEY_ID"


def test_key_ids_have_one_portable_representation():
    assert valid_key_id("runner.one_2-local") and valid_key_id("a" * 128)
    for value in ("", "a" * 129, "name with space", "key\n", "a\x7f", "a\udcff", "café"):
        assert not valid_key_id(value)


@pytest.mark.usefixtures("arena_session_env")
def test_session_id_rejected_before_start_with_named_cli_message(monkeypatch, capsys):
    monkeypatch.setenv(SESSION_ID, "unsupported name")
    with pytest.raises(SessionSecretError, match=SESSION_ID):
        require_session_secret()
    with pytest.raises(SessionSecretError, match=SESSION_ID):
        start_session("tic-tac-toe", None, 1, PLAYERS)
    result = main(["arena", "start", "--game", "tic-tac-toe", "--seed", "1",
                   "--players-json", json.dumps(PLAYERS)])
    output = capsys.readouterr()
    assert result != 0 and SESSION_ID in output.err
    assert "unsupported name" not in output.err and "Traceback" not in output.err
    assert "session_state" not in output.out


@pytest.mark.parametrize("previous", [True, False])
def test_runner_checks_current_and_previous_ids(monkeypatch, previous):
    monkeypatch.setenv("ESLAMS_RUNNER_REQUEST_SECRET", "current-test-fixture-" * 2)
    monkeypatch.setenv("ESLAMS_RUNNER_REQUEST_SECRET_PREVIOUS", "earlier-test-fixture-" * 2)
    monkeypatch.setenv(REQUEST_ID, "runner-one")
    monkeypatch.setenv(REQUEST_ID + "_PREVIOUS", "runner-two")
    assert load_runner_auth_config().mode == "signed"
    name = REQUEST_ID + ("_PREVIOUS" if previous else "")
    monkeypatch.setenv(name, "unsupported name")
    with pytest.raises(RunnerAuthConfigError, match=name):
        load_runner_auth_config()


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_signing_placeholder_fails_before_output(monkeypatch, tmp_path, capsys, blank):
    monkeypatch.setenv(PRIVATE, blank)
    monkeypatch.setenv(SIGNING_ID, "")
    result = main(["run", "--arena", "tic-tac-toe", "--agent", "first-legal",
                   "--opponent", "first-legal", "--output-dir", str(tmp_path)])
    error = capsys.readouterr().err
    assert result != 0 and f"{PRIVATE} is empty" in error and "Traceback" not in error
    assert not list(tmp_path.iterdir())
