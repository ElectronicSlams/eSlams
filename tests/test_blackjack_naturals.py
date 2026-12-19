import json
from pathlib import Path

import pytest

from eslams.arenas.strategic_games import BlackjackArena, _blackjack_outcome
from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.native_artifact import verify_native_replay
from eslams.native_rounds_demo import NativeProfile, NativeRoundArena, run_native_match


@pytest.mark.parametrize(("seed", "reason", "score"), [
    (26, "player_natural", 1), (172, "player_natural", 1),
    (147, "dealer_natural", 0), (315, "dealer_natural", 0), (2962, "both_natural", 0.5),
])
def test_naturals_settle_without_player_actions(seed, reason, score):
    arena = BlackjackArena()
    state = arena.initial_state(seed)
    assert state.turn == 0 and state.terminal
    assert state.outcome["reason"] == reason
    assert state.outcome["winner"] is None and state.outcome["success"] == (score == 1)
    assert state.scores == {"player_1": score}
    assert len(state.public_state["dealer_hand"]) == 2
    assert arena.legal_actions_for(state, "player_1") == []
    for action in ("hit", "stand"):
        with pytest.raises(ValueError, match="illegal blackjack action"):
            arena.apply_action(state, "player_1", action)


def test_natural_beats_a_longer_21_in_either_direction():
    assert _blackjack_outcome([11, 10], [2, 8, 11])["winner"] == "player_1"
    assert _blackjack_outcome([2, 8, 11], [10, 11])["winner"] == "dealer"
    assert _blackjack_outcome([2, 8, 11], [10, 5, 6])["winner"] is None


def test_blackjack_cli_archives_a_deal_with_no_decision(tmp_path, capsys):
    assert main(["run", "--arena", "blackjack", "--seed", "26", "--agent", "first-legal",
                 "--output-dir", str(tmp_path)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["score"]["metrics"]["turns"] == 0
    assert result["score"]["match_valid_for_scoring"] is True
    assert result["score"]["primary_score"] == 1
    assert ArtifactValidator().validate_report(Path(result["artifact"])).valid


def test_native_consecutive_naturals_need_no_fake_action(monkeypatch):
    arena = NativeRoundArena(NativeProfile("blackjack"), "natural-fixture")
    deals = iter([26, 147, 2962])
    monkeypatch.setattr(arena.rules, "initial_state", lambda _: BlackjackArena().initial_state(
        next(deals)
    ))
    result = run_native_match(arena, {"player_1": lambda _: pytest.fail("unexpected decision")})
    replay = verify_native_replay(result.contents)
    assert result.completed == 3 and result.score == (3,)
    assert all(row["global_action_index"] == row["round_turn"] == 0 for row in replay.events)
    assert [row["kind"] for row in replay.events] == [
        "round_opened", "round_settled", "round_opened", "round_settled",
        "round_opened", "round_settled", "match_finalized",
    ]
    assert [row["utility"] for row in replay.events if row["kind"] == "round_settled"] == [
        [2], [0], [1]
    ]
