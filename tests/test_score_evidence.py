import json

import pytest

from eslams.arenas.tic_tac_toe import TicTacToeArena
from eslams.artifacts import ArtifactValidator
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("score", [True, False, 10**400, float("inf"), float("nan")])
def test_custom_scores_must_be_finite_numbers_for_every_seat(monkeypatch, tmp_path, score):
    monkeypatch.setattr(
        TicTacToeArena,
        "score",
        lambda self, state: {
            "player_1": 0,
            "player_2": score,
        },
    )
    with pytest.raises(ValueError, match="score for player_2"):
        Runner().run(RunConfig(arena_id="tic-tac-toe", output_dir=tmp_path))
    assert not list(tmp_path.rglob("score.json"))


@pytest.mark.parametrize("name", ["fallback_action_count_by_player", "agent_error_count_by_player"])
@pytest.mark.parametrize(
    "counts", [(1, -1), (2**63, -(2**63)), (False, 0), (2**64, 0), (2**64 - 1, 1)]
)
def test_official_validation_checks_each_count_and_its_sum(tmp_path, name, counts):
    result = Runner().run(RunConfig(arena_id="tic-tac-toe", output_dir=tmp_path))
    path = result.artifact_path / "scores/score.json"
    score = json.loads(path.read_text(encoding="utf-8"))
    score[name] = {"player_1": counts[0], "player_2": counts[1]}
    path.write_text(json.dumps(score), encoding="utf-8")
    report = ArtifactValidator().validate_report(result.artifact_path, profile="official_case")
    assert not report.valid
    assert any(f"official_case {name}" in error for error in report.errors)
