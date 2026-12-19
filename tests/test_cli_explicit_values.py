"""Explicit CLI choices must not collapse to defaults or the current directory."""

import json
from pathlib import Path

import httpx
import pytest

from eslams.arena_transport import start_session
from eslams.cli import main


@pytest.mark.parametrize(
    "flag",
    [
        "--verification-level",
        "--eval-suite-version",
        "--runner-version",
        "--suite-id",
        "--suite-fingerprint",
        "--plan-hash",
        "--rate-card-id",
    ],
)
def test_empty_identifiers_rejected_before_output(tmp_path, capsys, flag):
    assert main(["run", flag, " ", "--output-dir", str(tmp_path)]) == 1
    assert flag in capsys.readouterr().err and not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "args",
    [
        ["run", "--output-dir"],
        ["schemas", "export", "--out"],
        ["core", "golden", "--out"],
        ["agent", "test", "--url", "http://localhost", "--output-dir"],
    ],
)
def test_empty_path_does_not_select_working_directory(monkeypatch, tmp_path, capsys, args):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as failure:
        main([*args, ""])
    assert failure.value.code == 2 and "path must not be empty" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("command", [["core", "golden"], ["bench", "arena-step"]])
def test_empty_game_list_is_an_error(command, capsys):
    assert main([*command, "--games", ""]) == 1
    assert "--games" in capsys.readouterr().err


def test_agent_test_expands_home_in_explicit_output(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))

    def post(url, *, json, **kwargs):
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"action": json["legal_actions"][0]}
        )

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    assert main(["agent", "test", "--url", "http://localhost/act", "--output-dir", "~/checks"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert Path(payload["artifact"]).parent == home / "checks"
    assert not (tmp_path / "~").exists() and not (tmp_path / "runs").exists()


@pytest.mark.parametrize("label", ["", None, False, 0, [], {}])
def test_arena_labels_and_variant_distinguish_absent_from_invalid(label):
    players = {"player_1": {"kind": "human", "label": label}, "player_2": {"kind": "model"}}
    with pytest.raises(ValueError, match="label"):
        start_session("tic-tac-toe", None, 1, players)
    del players["player_1"]["label"]
    with pytest.raises(ValueError, match="variant"):
        start_session("tic-tac-toe", "", 1, players)
