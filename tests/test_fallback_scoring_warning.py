"""Stderr warning when opt-in fallback decides a run (founder decision 2026-12-05).

F3 (#225, #226): ``eslams run`` still exits 0, prints a warning that the result
came from fallback and is not valid for scoring, and points at
``--require-scoring-valid`` (exit 1). Stdout and JSON stay the raw-board
``score.json`` top level with no published winner.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from eslams.agents import FunctionAgent, create_builtin_agent
from eslams.cli import main
from eslams.protocol import ActResponse

WARNING = "this result came from the fallback failure policy"


def _no_action(_request):
    return ActResponse(action=None)


def _illegal(_request):
    return ActResponse(action="not-a-legal-action")


@pytest.fixture
def failing_builtins(monkeypatch):
    def local_agent(name, *, seed):
        if name == "no-action":
            return FunctionAgent(_no_action, id="no-action")
        if name == "illegal-action":
            return FunctionAgent(_illegal, id="illegal-action")
        return create_builtin_agent(name, seed=seed)

    monkeypatch.setattr("eslams.runner.create_builtin_agent", local_agent)


def _run(tmp_path: Path, capsys, *extra: str, agent: str = "no-action", run_id: str = "warn-run"):
    code = main(
        [
            "run",
            "--arena",
            "tic-tac-toe",
            "--agent",
            agent,
            "--opponent",
            "first-legal",
            "--output-dir",
            str(tmp_path),
            "--run-id",
            run_id,
            *extra,
        ]
    )
    captured = capsys.readouterr()
    payload = json.loads(captured.out[captured.out.index("{") :])
    return code, payload, captured.err, captured.out


def _assert_warning(err: str) -> None:
    lines = [line for line in err.splitlines() if WARNING in line]
    assert len(lines) == 1
    line = lines[0]
    assert line.startswith("warning:")
    assert "not valid for scoring" in line
    assert "--require-scoring-valid" in line


def _assert_no_warning(err: str) -> None:
    assert WARNING not in err
    assert "--require-scoring-valid" not in err


@pytest.mark.parametrize(
    ("agent", "policy_flag"),
    [
        ("no-action", "--on-agent-error"),
        ("illegal-action", "--on-illegal-action"),
    ],
)
def test_fallback_result_warns_and_exits_zero(
    tmp_path, capsys, failing_builtins, agent, policy_flag
):
    code, payload, err, out = _run(tmp_path, capsys, policy_flag, "fallback", agent=agent)
    assert code == 0
    _assert_warning(err)
    assert WARNING not in out
    assert payload["summary"]["winner"] is None
    assert payload["summary"]["scoring_status"] == "excluded_invalid_run"
    assert payload["summary"]["match_valid_for_scoring"] is False
    assert payload["score"]["match_valid_for_scoring"] is False
    assert payload["score"]["metrics"]["scoring_status"] == "excluded_invalid_run"
    assert payload["score"]["fallback_action_count_by_player"]["player_1"] > 0
    # F1: the printed score object keeps the raw board result.
    assert payload["score"]["winner"] == payload["summary"]["board_winner"]
    assert payload["score"]["primary_score"] is not None
    assert payload["score"]["scores_by_player"]["player_1"] == payload["score"]["primary_score"]

    expanded = Path(payload["expanded_artifact"])
    score = json.loads((expanded / "scores/score.json").read_text(encoding="utf-8"))
    public = json.loads(
        (expanded / "public/public_result_summary.json").read_text(encoding="utf-8")
    )
    official = json.loads((expanded / "scores/official_result.json").read_text(encoding="utf-8"))
    assert score["winner"] == payload["score"]["winner"]
    assert score["primary_score"] == payload["score"]["primary_score"]
    assert score["metrics"]["scoring_status"] == "excluded_invalid_run"
    assert public["winner"] is None
    assert official["winner"] is None
    assert public["outcome"]["board_winner"] == score["winner"]


def test_no_move_fallback_keeps_raw_board_win(tmp_path, capsys, failing_builtins):
    code, payload, err, _out = _run(tmp_path, capsys, "--on-agent-error", "fallback")
    assert code == 0
    _assert_warning(err)
    assert "player_1:fallback_action_used" in err
    assert payload["score"]["winner"] == "player_1"
    assert payload["score"]["primary_score"] == 1.0
    assert payload["summary"]["winner"] is None
    assert payload["summary"]["board_winner"] == "player_1"


@pytest.mark.parametrize(
    ("agent", "policy_flag"),
    [
        ("no-action", "--on-agent-error"),
        ("illegal-action", "--on-illegal-action"),
    ],
)
def test_fallback_result_exits_one_with_require_scoring_valid(
    tmp_path, capsys, failing_builtins, agent, policy_flag
):
    code, payload, err, out = _run(
        tmp_path,
        capsys,
        policy_flag,
        "fallback",
        "--require-scoring-valid",
        agent=agent,
    )
    assert code == 1
    _assert_warning(err)
    assert WARNING not in out
    assert payload["summary"]["winner"] is None
    assert payload["score"]["winner"] == payload["summary"]["board_winner"]
    assert payload["score"]["primary_score"] is not None
    assert Path(payload["artifact"]).exists()


def test_valid_run_prints_no_fallback_warning(tmp_path, capsys):
    code, payload, err, _out = _run(tmp_path, capsys, agent="first-legal")
    assert code == 0
    assert payload["score"]["match_valid_for_scoring"] is True
    assert payload["summary"]["scoring_status"] == "scored"
    assert payload["summary"]["winner"] == payload["score"]["winner"]
    _assert_no_warning(err)


def test_unused_fallback_policy_prints_no_warning(tmp_path, capsys):
    code, payload, err, _out = _run(
        tmp_path, capsys, "--on-agent-error", "fallback", agent="first-legal"
    )
    assert code == 0
    assert payload["score"]["match_valid_for_scoring"] is True
    assert payload["score"]["fallback_action_count_by_player"] == {"player_1": 0, "player_2": 0}
    _assert_no_warning(err)


@pytest.mark.parametrize("policy", ["invalid-match", "forfeit"])
def test_non_fallback_invalid_run_prints_no_fallback_warning(
    tmp_path, capsys, failing_builtins, policy
):
    code, payload, err, _out = _run(tmp_path, capsys, "--on-agent-error", policy, run_id=policy)
    assert code == 0
    assert payload["summary"]["winner"] is None
    assert payload["score"]["match_valid_for_scoring"] is False
    assert payload["score"]["fallback_action_count_by_player"]["player_1"] == 0
    _assert_no_warning(err)


def test_invalid_match_require_scoring_valid_exits_one_without_fallback_warning(
    tmp_path, capsys, failing_builtins
):
    code, payload, err, _out = _run(
        tmp_path,
        capsys,
        "--on-agent-error",
        "invalid-match",
        "--require-scoring-valid",
    )
    assert code == 1
    assert payload["summary"]["winner"] is None
    assert payload["score"]["primary_score"] is not None
    _assert_no_warning(err)


def test_runner_result_json_fallback_warns_and_keeps_exit_codes(
    tmp_path, capsys, failing_builtins
):
    code, payload, err, out = _run(
        tmp_path,
        capsys,
        "--on-agent-error",
        "fallback",
        "--runner-result-json",
        run_id="job-fallback",
    )
    assert code == 0
    _assert_warning(err)
    assert WARNING not in out
    assert payload["validation_status"] == "valid"
    assert payload["scoring_eligible"] is False
    assert "summary" not in payload

    strict_code, strict_payload, strict_err, strict_out = _run(
        tmp_path,
        capsys,
        "--on-agent-error",
        "fallback",
        "--runner-result-json",
        "--require-scoring-valid",
        "--overwrite",
        run_id="job-fallback",
    )
    assert strict_code == 1
    _assert_warning(strict_err)
    assert WARNING not in strict_out
    assert strict_payload["scoring_eligible"] is False
