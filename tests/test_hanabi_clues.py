from collections import Counter

import pytest

from eslams.arenas.advanced_cards import HanabiArena
from eslams.catalogue import game_catalogue_rows


def test_compact_hanabi_uses_two_copies_of_each_card():
    arena = HanabiArena()
    expected = Counter({f"{color}{rank}": 2 for color in "RB" for rank in range(1, 4)})
    for seed in range(40):
        state = arena.initial_state(seed)
        assert state.public_state["deck_count"] == 4
        private = state.private_state_by_player
        assert len(private["player_1"]["hand"]) == len(private["player_2"]["hand"]) == 4
        cards = private["player_1"]["hand"] + private["player_2"]["hand"]
        assert Counter(cards + private["player_1"]["deck"]) == expected
    row = next(row for row in game_catalogue_rows() if row["game_id"] == "hanabi")
    assert "12-card deck" in row["help"]["objective"]
    assert "zero" in row["help"]["scoringSummary"]


@pytest.mark.parametrize(("seed", "missing"), [(2, "3"), (37, "B")])
def test_hint_must_match_at_least_one_visible_card_and_mark_all(seed, missing):
    arena = HanabiArena()
    state = arena.initial_state(seed)
    first, second = arena.players
    visible = arena.observation_for(state, first)["visible_partner_hand"]
    expected = {f"hint:{second}:{feature}" for card in visible for feature in card}
    legal = arena.legal_actions_for(state, first)
    assert {token for token in legal if token.startswith("hint:")} == expected
    assert f"hint:{second}:{missing}" not in legal
    with pytest.raises(ValueError, match="illegal hanabi action"):
        arena.apply_action(state, first, f"hint:{second}:{missing}")
    assert state.public_state["clues"] == 8
    for move in expected:
        hinted = arena.apply_action(state, first, move)
        assert hinted.public_state["clues"] == 7
        clue = move.split(":")[-1]
        assert arena.observation_for(hinted, second)["own_hints"] == [
            [clue] if clue in card else [] for card in visible
        ]


def _play(actions):
    arena = HanabiArena()
    state = arena.initial_state(0)
    for action in actions.split():
        state = arena.apply_action(state, state.active_player, action)
    return state


def test_last_life_ends_with_zero_team_score_and_preserves_visible_progress():
    state = _play("play:0 play:0 play:0 play:3")
    assert state.terminal and state.outcome["reason"] == "lives_exhausted"
    assert state.public_state["fireworks"] == {"R": 1, "B": 0}
    assert state.outcome["winner"] is None and state.outcome["team_success"] is False
    assert state.outcome["cooperative_score"] == 0
    assert state.scores == {"player_1": 0.0, "player_2": 0.0}


def test_stack_completion_restores_one_clue_without_exceeding_eight():
    before = _play("hint:player_2:R play:3 play:1")
    assert before.public_state["clues"] == 7
    after = _play("hint:player_2:R play:3 play:1 play:0")
    assert after.public_state["fireworks"]["B"] == 3
    assert after.public_state["clues"] == 8
    full = _play("play:0 play:1 play:2")
    assert full.public_state["fireworks"]["R"] == 3
    assert full.public_state["clues"] == 8
